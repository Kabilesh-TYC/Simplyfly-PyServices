# `apache/simplyfly-py.conf` and `simplyfly-py-le-ssl.conf`: the Apache site

The VM's Apache already serves `simplyfly.tychons.com`, `simplyfly-backend.tychons.com` and the two dev sites, each
from two files in `/etc/apache2/sites-available/`: `<name>.conf` for port 80 and `<name>-le-ssl.conf` for port 443
(the name certbot gives the HTTPS copy it writes). These two files add one more site, for
`simplyfly-py.tychons.com`, the same way, and change none of theirs (P14, P15, P17). They are installed in step 6 of
[`../README.md`](../README.md). Together they have three parts: the log formats (part 1, at the top of each file),
the HTTP site (part 2, `simplyfly-py.conf`) and the HTTPS site (part 3, `simplyfly-py-le-ssl.conf`).

## 1. The access-log formats

Both files define the formats they use (defining the same one twice is harmless):

```apache
LogFormat "%h %t \"%m %U %H\" %>s %B %Dus" pyservices_path
LogFormat "%h %t \"%m [token path masked] %H\" %>s %B %Dus" pyservices_masked
```

Apache writes one line per request to an access log. These lines define what goes in it:

| Code | Meaning | Example |
|---|---|---|
| `%h` | The caller's IP address | `49.37.12.8` |
| `%t` | Date and time | `[05/Nov/2026:11:02:13 +0000]` |
| `%m` | Method | `GET`, `POST` |
| `%U` | The path only, without the query string | `/api/v1/onboarding/replies` |
| `%H` | Protocol | `HTTP/1.1` |
| `%>s` | Response status | `200`, `404` |
| `%B` | Response size in bytes | `5312` |
| `%D` | Time taken, in microseconds | `48211us` |

Why not Apache's standard format:

- **No query string.** Admin searches such as `/replies?from=someone@airport.in` carry email addresses, which would
  land in the log. `%U` leaves the query string out.
- **No Referer or User-Agent.** A page opened from an airport's form link can send that link, with its token, as
  the Referer of the next requests.
- **A masked format for token paths.** A form link is `/api/v1/onboarding/public/forms/<token>`; anyone who copied
  the token from a log could open and submit that airport's form. `pyservices_masked` writes
  `[token path masked]` instead of the path (see part 3 for when it is used).

## 2. The HTTP site (port 80): `simplyfly-py.conf`

```apache
<VirtualHost *:80>
    ServerName simplyfly-py.tychons.com
    DocumentRoot /var/www/html
    RewriteEngine On
    RewriteCond %{REQUEST_URI} !^/\.well-known/acme-challenge/
    RewriteRule ^ https://simplyfly-py.tychons.com%{REQUEST_URI} [R=301,L]
    SetEnvIf Request_URI "^/api/v1/onboarding/public/(forms|manual-entries)/" token_path
    ErrorLog ${APACHE_LOG_DIR}/simplyfly-py-error.log
    CustomLog ${APACHE_LOG_DIR}/simplyfly-py-access.log pyservices_path env=!token_path
    CustomLog ${APACHE_LOG_DIR}/simplyfly-py-access.log pyservices_masked env=token_path
</VirtualHost>
```

- `<VirtualHost *:80>` handles plain `http://` requests.
- `ServerName`: Apache serves several sites on one port and tells them apart by the host name in the request; this
  block answers only `simplyfly-py.tychons.com`.
- The rewrite rule answers every request with `301 Moved Permanently` to the same address on `https://`, so
  nothing is served unencrypted.
- **The one exception** is `/.well-known/acme-challenge/`. Every 60–90 days Let's Encrypt checks that we still own
  the domain by fetching a small file that certbot puts in `/var/www/html/.well-known/acme-challenge/`, over plain
  HTTP. If that were redirected too, the renewal could fail. `DocumentRoot /var/www/html` is where it is served
  from.
- A form link opened over plain `http://` is logged on port 80 before it is redirected, so this part masks token
  paths too, the same way as part 3 ("Which log format is used").
- `ErrorLog` and `CustomLog` keep this site's logs separate from the other sites':
  `/var/log/apache2/simplyfly-py-error.log` and `simplyfly-py-access.log`.

## 3. The HTTPS site (port 443): `simplyfly-py-le-ssl.conf`

The whole site is wrapped in `<IfModule mod_ssl.c>`, like the other sites' HTTPS files: if Apache's SSL module were
ever switched off, Apache skips the block instead of refusing to start.

### The certificate

```apache
SSLEngine on
SSLCertificateFile    /etc/letsencrypt/live/simplyfly-py.tychons.com/fullchain.pem
SSLCertificateKeyFile /etc/letsencrypt/live/simplyfly-py.tychons.com/privkey.pem
Include /etc/letsencrypt/options-ssl-apache.conf
```

- `SSLEngine on` makes this an HTTPS site.
- The two files are the certificate and its private key, which certbot creates in step 5.
- **A certificate of its own** (the paths above, preferred) or **the shared one**: the VM has one certificate,
  `simplyfly.tychons.com`, that covers the four existing names. `simplyfly-py.tychons.com` can be added to it
  instead; then both paths become `/etc/letsencrypt/live/simplyfly.tychons.com/…`. Both work. A separate one is
  preferred because names on one certificate are renewed together: if any one of them fails Let's Encrypt's check at
  renewal, the renewal fails for all of them, and the live sites' certificate would expire with ours.
- `options-ssl-apache.conf` is certbot's shared settings file, already used by the other sites: TLS 1.2 and 1.3
  only, weak ciphers off. The PRD requires TLS 1.2 or newer.

### HSTS

```apache
Header always set Strict-Transport-Security "max-age=31536000"
```

Every response tells the browser to use only HTTPS for this site for a year (31,536,000 seconds). After the first
visit, the browser turns any `http://` link into `https://` itself, so later visits never send an unencrypted
request that someone on the network could intercept. It needs Apache's `headers` module, which was off on the VM;
step 6 turns it on with `a2enmod headers`.

### Forwarding to the API

```apache
ProxyRequests Off
ProxyPreserveHost On
RequestHeader set X-Forwarded-Proto "https"
ProxyPass        / http://127.0.0.1:8080/
ProxyPassReverse / http://127.0.0.1:8080/
```

| Directive | What it does |
|---|---|
| `ProxyRequests Off` | Apache only forwards to our API; it never acts as an open proxy that strangers could use to reach other sites. |
| `ProxyPreserveHost On` | The API sees the real host name `simplyfly-py.tychons.com`, not `127.0.0.1`. |
| `RequestHeader set X-Forwarded-Proto "https"` | Tells the API that the visitor used HTTPS, so any address it builds starts with `https://`. |
| `ProxyPass / http://127.0.0.1:8080/` | The forwarding itself: every request to this site goes to uvicorn on port 8080 of the same machine (free on the VM). |
| `ProxyPassReverse` | If the API answers with a redirect to `http://127.0.0.1:8080/…`, Apache rewrites it to the public address, which the browser can reach. |

Apache's proxy module also adds `X-Forwarded-For` with the visitor's real IP address by itself. The API service
trusts that header from Apache only ([api-service.md](api-service.md)), so the app sees the real visitor, not
`127.0.0.1`.

### Upload limits

```apache
LimitRequestBody 6291456
<Location /api/v1/onboarding/webhooks/zoho-forms>
    LimitRequestBody 27262976
</Location>
```

- 6 MB (6 × 1024 × 1024 bytes) for every request: enough for a cancelled-cheque scan in the airport form, and it
  stops someone filling the disk with huge uploads.
- 26 MB on the Zoho webhook only, because Zoho sends a whole form entry with all its files in one request (B73).

Both numbers come from `docs/prd-api.md` §28.4 and the Zoho Forms section of the main `README.md`.

### Which log format is used

```apache
SetEnvIf Request_URI "^/api/v1/onboarding/public/(forms|manual-entries)/" token_path
ErrorLog ${APACHE_LOG_DIR}/simplyfly-py-error.log
CustomLog ${APACHE_LOG_DIR}/simplyfly-py-access.log pyservices_path   env=!token_path
CustomLog ${APACHE_LOG_DIR}/simplyfly-py-access.log pyservices_masked env=token_path
```

`SetEnvIf` marks a request whose path starts with a form link or a manual-entry link, the two kinds that carry a
token. Unmarked requests are logged with the path, marked ones masked. Both go to the same file, so the log still
shows that the request happened, its status and its duration, never the token.

## Not in this file

Rate limiting. nginx's `limit_req` (slowing down someone sending hundreds of requests a second) has no built-in
Apache equivalent; it is a known gap, recorded in P14, to add with `mod_evasive` or `mod_qos` if needed.
