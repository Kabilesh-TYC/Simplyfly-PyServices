# PRD: Mail through a Microsoft 365 mailbox (Microsoft Graph), switchable with Gmail

| | |
|---|---|
| Version | 1.2 · 2026-12-21 (v1.1: reviewed against the code and Microsoft's documentation, §15; v1.2: the Node team's app registration and the `AZURE_*` keys, §16) |
| Status | Commits 1–4 built (refactor, dashboard filter, Graph sending, Graph reading). Commit 5 (docs and UI text) not built. The gate (§11.2) passed on 2026-12-21. |
| Scope | Sending and reading onboarding mail through a Microsoft 365 work mailbox with the Microsoft Graph API, beside the existing Gmail SMTP + IMAP path, chosen by one `.env` key. One migration (`0011`). |
| Resolves | Open item **O12** (`decisions.md`): "Move sending and reply reading to an Office 365 mailbox on SimplyFly's domain". Decision **B108**. |
| Supersedes | The parts of `prd-api.md`, `prd-database.md` and `decisions.md` listed in §13. Those documents are not edited; where they disagree with this one, this one wins. |

---

## 1. Goal

PyServices can send onboarding emails and read the replies through **either** Gmail (today) **or** a Microsoft 365
mailbox, and can be switched back at any time. The switch is **one `.env` key** plus the "Folders read" setting,
then a restart of the API and the worker (§8):

| | Gmail (today) | Microsoft 365 (new) |
|---|---|---|
| `MAIL_BACKEND` | `smtp` | `graph` |
| Sending | SMTP `smtp.gmail.com:587`, app password | Graph `sendMail`, app-only OAuth token |
| Reading replies | IMAP `imap.gmail.com:993`, app password | Graph delta query, same token |
| Folders read (`inbox.folders` setting) | `[Gmail]/All Mail`, `[Gmail]/Spam` | `inbox`, `junkemail` |
| Mailbox | `SMTP_USERNAME` / `IMAP_USERNAME` | `AZURE_MAILBOX` |

`MAIL_BACKEND=file` (the default) is unchanged: emails are written as `.eml` files and nothing is read.

Nothing outside the mail adapters knows which provider is in use. The sender job talks to the `Mailer` interface; the
inbox reader talks to a new `InboxSource` interface (§6). Adding a third provider later means one class per side and
one more `MAIL_BACKEND` value.

### 1.1 Why Graph, not SMTP/IMAP with OAuth

- Microsoft 365 removed password sign-in for IMAP in October 2022, and it cannot be turned back on. For SMTP,
  password sign-in is switched off by default for existing tenants from the end of December 2026, and Microsoft will
  announce its final removal in the second half of 2027. Either route therefore needs OAuth.
- SMTP/IMAP with OAuth (XOAUTH2) needs the same app registration **plus** SMTP AUTH turned back on for the mailbox and
  extra Exchange PowerShell set-up, and it is the route Microsoft keeps discouraging.
- Graph is Microsoft's supported route: one token for sending and reading, HTTPS only, and a standard "what is new
  since last time" call (delta query).
- SimplyFly's Node backend already sends through Graph (its `AZURE_*` settings), so the company's tenant has done this
  set-up before. PyServices uses **its own** app registration, limited to its own mailbox (§3).

### 1.2 Not in scope

- Graph change notifications (webhooks). The mailbox is read as today: the worker's inbox job runs every 60 seconds
  and reads the mailbox when `inbox.check_interval_minutes` is due (default 60, at least 5; R1). That needs no public
  endpoint.
- Moving Node's mail. Node is another team's code (`CLAUDE.md`).
- Attachments on outgoing emails. Our emails have none (`OutgoingEmail` has no attachment field).

---

## 2. Microsoft Graph facts this design relies on (checked 2026-12-21)

Checked against Microsoft's documentation. "Not documented" items are proven by the live gate (§11.2) before the
Graph classes are built.

| # | Fact | Status | Source |
|---|---|---|---|
| G1 | `POST /users/{mailbox}/sendMail` accepts a whole MIME message: `Content-Type: text/plain`, body = base64 of the MIME. Answers **202 Accepted** with an empty body: it returns **no** message id. Bad base64 → 400. The sent message is saved in Sent Items. | Documented | [user-sendmail](https://learn.microsoft.com/en-us/graph/api/user-sendmail) |
| G2 | 202 means accepted, not delivered. Delivery failures arrive later as bounce (NDR) emails in the sending mailbox's Inbox, exactly like Gmail. | Documented | [things to know about send mail](https://learn.microsoft.com/en-us/graph/outlook-things-to-know-about-send-mail) |
| G3 | Whether Exchange keeps the Message-ID, In-Reply-To, References and Reply-To we put in the MIME. Microsoft only says transport copies the MIME "more or less intact", and the Exchange format spec allows the server to overwrite the Message-ID. Custom `X-` headers have been seen dropped (Q&A). We use none. | **Not documented** → gate | [send MIME](https://learn.microsoft.com/en-us/graph/outlook-send-mime-message), [MS-OXCMAIL](https://learn.microsoft.com/en-us/openspecs/exchange_server_protocols/ms-oxcmail/1ce0f861-39ef-476f-9548-4b5e49ed4f68) |
| G4 | No size limit is documented for a plain MIME `sendMail`. Microsoft answers on Q&A give about 4 MB (413 above). Our emails are HTML of at most 90 000 bytes (API §23.3 step f) with no attachments, far below. | Not documented, not needed | [Q&A](https://learn.microsoft.com/en-us/answers/questions/1824204/graph-api-user-sendmail-request-size-limit) |
| G5 | `GET /users/{mailbox}/mailFolders/{folder}/messages/delta` lists changes page by page (`@odata.nextLink`) and ends a round with `@odata.deltaLink`, the bookmark for next time. `$select` and `Prefer: odata.maxpagesize` are supported. `$filter` allows only `receivedDateTime ge/gt {value}` (at most 5 000 messages then). **The order is not guaranteed.** Query options go on the first request only; the links carry them. Whether `internetMessageHeaders` works in a delta `$select` is not documented. | Documented | [message-delta](https://learn.microsoft.com/en-us/graph/api/message-delta), [delta query for messages](https://learn.microsoft.com/en-us/graph/delta-query-messages) |
| G6 | A delta round also returns `@removed` entries (a message deleted **or moved out** of the folder) and messages whose read/unread state changed. The same change can come back again (replays). | Documented | [message-delta](https://learn.microsoft.com/en-us/graph/api/message-delta), [delta query overview](https://learn.microsoft.com/en-us/graph/delta-query-overview) |
| G7 | Two ways a bookmark stops working: (a) **410 Gone** with a `Location` header (a reset after Microsoft's maintenance); (b) the bookmark expired (no fixed lifetime): a 4xx with a code such as `syncStateNotFound`. Both mean "start over with a full read". | Documented | [delta query overview](https://learn.microsoft.com/en-us/graph/delta-query-overview) |
| G8 | Header `Prefer: IdType="ImmutableId"` keeps a message's id the same when it moves between folders of the mailbox (not into the archive mailbox). It works with delta. It must be sent on every request. | Documented | [immutable ids](https://learn.microsoft.com/en-us/graph/outlook-immutable-id) |
| G9 | `GET …/messages/{id}/$value` returns the raw MIME. `GET …/messages/{id}?$select=internetMessageHeaders` returns its headers (only with `$select`). | Documented | [get MIME](https://learn.microsoft.com/en-us/graph/outlook-get-mime-message), [message-get](https://learn.microsoft.com/en-us/graph/api/message-get) |
| G10 | A message has **no** size property. (MAPI's `PidTagMessageSize` can be read as an extended property, but it is not the MIME size.) | Documented | [message resource](https://learn.microsoft.com/en-us/graph/api/resources/message) |
| G11 | Well-known folder names work in the URL, in any language: `inbox`, `junkemail`, `sentitems`, … | Documented | [mailFolder](https://learn.microsoft.com/en-us/graph/api/resources/mailfolder) |
| G12 | Application permissions: `Mail.Send` for sending; `Mail.Read` for reading. The docs list `Mail.ReadBasic.All` as the least privileged for delta, but it gives no body and no `$value`, so it is **not enough**. `Mail.ReadWrite` is not needed: we never change a message. | Documented | [message-delta](https://learn.microsoft.com/en-us/graph/api/message-delta), [application RBAC](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac) |
| G13 | Exchange **RBAC for Applications** limits an app to chosen mailboxes and replaces Application Access Policies. If the same permission is **also** granted in Entra ID, the grants add up and the app can reach every mailbox. `Test-ServicePrincipalAuthorization` shows only the Exchange side, not Entra grants. Changes take 30 minutes to 2 hours. | Documented | [application RBAC](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac) |
| G14 | Token: `POST https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token`, client credentials, scope `https://graph.microsoft.com/.default`. Response has `expires_in` (about 1 hour), no refresh token. The app proves itself with a **certificate** (a signed client assertion) or a **client secret**. Microsoft recommends a certificate and says secrets should not be used in production. A secret lasts at most 24 months. | Documented | [client credentials flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-client-creds-grant-flow), [certificate credentials](https://learn.microsoft.com/en-us/entra/identity-platform/certificate-credentials), [add credentials](https://learn.microsoft.com/en-us/entra/identity-platform/how-to-add-credentials) |
| G15 | Throttling: **429** with `Retry-After`. Per app per mailbox: 10 000 requests / 10 min and **4 at a time**, shared by sending and reading. Exchange Online sending: 30 messages a minute, 10 000 recipients a day per mailbox. Mail from a `*.onmicrosoft.com` address: 100 outside recipients a day **per organisation** (NDR 5.7.236). | Documented | [throttling limits](https://learn.microsoft.com/en-us/graph/throttling-limits), [Exchange Online limits](https://learn.microsoft.com/en-us/office365/servicedescriptions/exchange-online-service-description/exchange-online-limits) |
| G16 | Plus-addressing is on by default and can be turned off (`DisablePlusAddressInRecipients`). Mail to `mailbox+tag@domain` is delivered to `mailbox@domain`. Whether the delivered copy keeps `+tag` in its To header is not documented (normally the header is left as the sender wrote it). | Partly documented → gate | [plus addressing](https://learn.microsoft.com/en-us/exchange/recipients-in-exchange-online/plus-addressing-in-exchange-online) |
| G17 | A shared mailbox needs no licence (up to 50 GB). App-only `sendMail` and delta on a shared mailbox work according to Microsoft Q&A, not an official page. | Not documented → gate | [Q&A](https://learn.microsoft.com/en-us/answers/questions/5448837/best-way-to-send-emails-from-a-custom-app-using-a) |
| G18 | Bounces to outside senders come from `postmaster@<domain>`; Exchange's own bounces to our mailbox come from a `MicrosoftExchange…@` address. Graph's examples show them as `multipart/report`. | Partly documented → live check | [NDRs in Exchange Online](https://learn.microsoft.com/en-us/troubleshoot/exchange/email-delivery/ndr/non-delivery-reports-in-exchange-online) |

---

## 3. What the client's IT sets up (once)

The admin needs the **Organization Management** role group in Exchange Online (or Exchange Administrator in Entra ID).

1. **A mailbox on SimplyFly's own domain**, for example `onboarding@simplyfly.aero`. A shared mailbox is fine and
   needs no licence; **block sign-in** on its user account (a shared mailbox has an enabled account with an unknown
   password by default). Not a `*.onmicrosoft.com` address (G15).
2. **Plus-addressing on** for the organisation (G16). Check: `Get-OrganizationConfig | Format-List
   DisablePlusAddressInRecipients` shows `False`. Every request asks the airport to reply to
   `mailbox+onb-<token>@domain`, and forward requests go to `+onb-<token>-fwd` addresses (`core/addressing.py`). With
   plus-addressing off, every reply bounces.
3. **An app registration** in Entra ID (for example "PyServices onboarding mail") with a **certificate** (recommended,
   G14) or a client secret. Note the tenant ID and the client (application) ID.
   - Certificate: we generate the key pair on the server (`openssl req -x509 -newkey rsa:2048 -nodes -days 730 …`);
     IT uploads only the public certificate (`.cer` / `.pem`) to the app registration. The private key never leaves
     the server.
   - Secret: IT creates it and hands it over (step 6).
   - Either way, put the expiry date in the team calendar: it must be renewed before then, or sending and reading stop.
4. **Do not grant `Mail.Send` or `Mail.Read` in Entra ID** (no API permissions, no admin consent). Granting them there
   would give the app every mailbox in the company (G13). If the app registration was created with any `Mail.*`
   permission, remove it and its consent.
5. **RBAC for Applications in Exchange Online PowerShell** (G13). Take both IDs from **Enterprise applications**, not
   from App registrations:
   1. `New-ServicePrincipal -AppId <application id> -ObjectId <enterprise application object id> -DisplayName "PyServices onboarding mail"`
   2. `New-ManagementScope -Name "PyServices mailbox" -RecipientRestrictionFilter "PrimarySmtpAddress -eq '<mailbox>'"`
   3. `New-ManagementRoleAssignment -App <application id> -Role "Application Mail.Send" -CustomResourceScope "PyServices mailbox"`
   4. `New-ManagementRoleAssignment -App <application id> -Role "Application Mail.Read" -CustomResourceScope "PyServices mailbox"`
   5. Check with `Test-ServicePrincipalAuthorization -Identity <application id> -Resource <mailbox>` (should be in
      scope), and with another mailbox (should not be). This does not show Entra grants, so step 4 is checked
      separately in the Entra portal (the app's API permissions list has no `Mail.*`).

   Changes take 30 minutes to 2 hours to apply.
6. **Hand over** the tenant ID, client ID, mailbox address and (secret route only) the secret privately. They go into
   PyServices' `.env` on the server only, never into git, chat or email threads that are kept.

SPF, DKIM and DMARC for the domain are normally already set when the domain runs on Microsoft 365; IT confirms it.

---

## 4. Settings (`core/config.py`, `.env.example`)

| Key | Type | Default | Notes |
|---|---|---|---|
| `MAIL_BACKEND` | `file` \| `smtp` \| `graph` | `file` | `graph` is new (the `Literal` in `config.py` gains it). Also picks the inbox source (§6). |
| `AZURE_TENANT_ID` | str | not set | Directory (tenant) ID. |
| `AZURE_CLIENT_ID` | str | not set | Application (client) ID. |
| `AZURE_CERTIFICATE_PATH` | path | not set | PEM file with the certificate and its private key (unencrypted, readable only by the service user). Recommended. |
| `AZURE_CLIENT_SECRET` | `SecretStr` | not set | The other way in. Never logged, never returned, never in an exception text. |
| `AZURE_MAILBOX` | str | not set | The mailbox address. Sends from it and reads it. |
| `AZURE_TIMEOUT_SECONDS` | float | `30` | Per HTTP request. |

All new keys are optional in `Settings` and checked where they are used (`MailerNotConfiguredError` / the reader's
"not configured" path), as every other key (DB PRD B16), so existing tests that build `Settings(_env_file=None, …)`
keep working. Exactly one of `AZURE_CERTIFICATE_PATH` and `AZURE_CLIENT_SECRET` is needed.

Derived values:

- `Settings.mailbox_address` (**new**): `AZURE_MAILBOX` when `MAIL_BACKEND=graph`, else `IMAP_USERNAME` (which
  defaults to `SMTP_USERNAME`, unchanged). Replaces the direct reads of `settings.imap_username` in `worker.py`
  (`inbox_reader_has_work`) and the inbox reader (`self.mailbox`), and is used by the dashboard and `GET /inbox` (§9).
  `core/imap.py: open_imap` keeps reading the IMAP keys (it is inside `ImapSource`).
- `Settings.sender_address` (**exists**, `mail_from_address or smtp_username`): gains the graph branch —
  `AZURE_MAILBOX` when `graph` (v1.2: `MAIL_FROM_ADDRESS` stays Gmail's and is not read), else `MAIL_FROM_ADDRESS`,
  else `SMTP_USERNAME`. `Settings.sender_address_keys` names the keys behind it for "not configured" messages. Its users are unchanged: `From`
  (`mailer.py`), the dev route, the reply address (`services/emails.py: reply_address`) and the forward exclusion
  (`inbox_reader.py`).

`check_settings` (start-up, API and worker) adds two rules, in its existing style (a `ValueError` naming keys, never
their values):

- ~~With `MAIL_BACKEND=graph`, `MAIL_FROM_ADDRESS` must be empty or equal to `AZURE_MAILBOX` (any case).~~ Dropped
  in v1.2: Graph mode sends from `AZURE_MAILBOX` and never reads `MAIL_FROM_ADDRESS`. (Original reason: the app is
  limited to that one mailbox (§3), so any other From address would be refused by Exchange on every send.
- `AZURE_CERTIFICATE_PATH` and `AZURE_CLIENT_SECRET` are not both set.

**Dependency:** `httpx` moves from the `dev` group to the main dependencies (today it is there only for the test
client). Certificate sign-in uses `pyjwt` and `cryptography`, which are already main dependencies. No Microsoft SDK
and no `msal`: the token call is one form POST (§5.1).

---

## 5. Sending: `GraphMailer` (`core/graph.py`, `core/mailer.py`)

### 5.1 Token (`core/graph.py`)

`GraphAuth(tenant_id, client_id, credential, timeout)`:

- `token() -> str`: POST the token endpoint (G14) with `grant_type=client_credentials`, `client_id`,
  `scope=https://graph.microsoft.com/.default` and either
  - **certificate**: `client_assertion_type=urn:ietf:params:oauth:client-assertion-type:jwt-bearer` and
    `client_assertion` = a JWT signed RS256 with the private key; header `x5t#S256` = the certificate's SHA-256
    thumbprint (base64url); claims `aud` = the token endpoint URL, `iss` = `sub` = client ID, `jti` = a new UUID,
    `nbf` / `iat` = now, `exp` = now + 10 minutes. The PEM is read once when `GraphAuth` is built; or
  - **secret**: `client_secret`.
- Keeps the token in memory and fetches a new one 5 minutes before `expires_in` runs out. `forget()` drops it; the
  mailer and the source call it after a 401, so a revoked token is not reused until it expires. Thread-safe with a
  lock.
- **One per process:** `get_graph_auth(settings)` returns a process-wide `GraphAuth`, built on first use and cached
  per (tenant, client, credential). `get_mailer` and `get_inbox_source` both use it, so the worker's mailer (built
  once, `worker.py`), the inbox reader (a new source each run) and the dev route (a new mailer each request) share
  one token.
- Failures raise `GraphAuthError(kind, status)`, a subclass of `MailerError`, where `kind` is `unreachable` (any
  `httpx.TransportError`: connection, timeout, protocol) or `refused` (any 4xx/5xx answer: wrong or expired
  credential, unknown tenant). The text holds the kind and the HTTP status only, never the response body (it can name
  the tenant or app), the assertion or the secret.

`GraphClient(auth, mailbox, timeout)`: one `httpx.Client` with base URL `https://graph.microsoft.com/v1.0/users/{mailbox}`,
the `Authorization: Bearer` header from `auth.token()` on every request, and `Prefer: IdType="ImmutableId"` on every
request (G8). It never logs a URL with a delta token, a header value, or a body.

### 5.2 `GraphMailer.send(email) -> message_id`

Meets the existing `Mailer` protocol (`send(email: OutgoingEmail) -> str`); `get_mailer(settings)` returns it for
`MAIL_BACKEND=graph`, and raises nothing at build time (a missing key surfaces as `MailerNotConfiguredError` on the
first send, as `SmtpMailer` does today).

1. Missing `AZURE_TENANT_ID` / `AZURE_CLIENT_ID` / `AZURE_MAILBOX`, or neither credential →
   `MailerNotConfiguredError("MAIL_BACKEND=graph needs AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_MAILBOX and AZURE_CERTIFICATE_PATH or AZURE_CLIENT_SECRET.")`.
2. Build the MIME with the **existing** `build_message(email, MAIL_FROM_NAME, sender_address)`: the same From, To, Cc,
   Subject, Date, Message-ID (exactly the given value, B9), Reply-To, text and HTML parts as the SMTP path.
3. `POST /sendMail` with `Content-Type: text/plain` and the base64 of `msg.as_bytes(policy=SMTP)` (G1).
4. 202 → success, return `email.message_id` (G1: Graph returns none of its own). Logged as today (`sent email <id>
   to <n> recipient(s)`, recipient count and domains only).

**Only two exception types ever leave `send`:** `MailerNotConfiguredError` and `MailSendError`. It catches
`GraphAuthError` and every `httpx` exception and maps them by §5.3. This matters: the sender job treats any other
exception as "outcome unknown" (`sender.py`, B31), so a token outage that escaped as `GraphAuthError` would mark one
email `unknown` on every run.

### 5.3 Failures → `MailSendError`

`MailSendError` keeps its meaning for the sender job (API §23.3); two things change so it is not SMTP-only:

- `smtp_code` → **`code`**: the SMTP reply code for `SmtpMailer`, the HTTP status for `GraphMailer`, `None` when there
  was no answer, or when the answer cannot prove the email was not sent (the 5xx rows below). The sender's log field
  `smtp_code` becomes `code`. `SmtpMailer`'s own log event names stay; `GraphMailer` logs `graph_send_failed`.
- Its text `"SMTP {stage} failed (…)"` becomes `"send {stage} failed (…)"` (the dev route returns it in its 502).
- `stage`, `temporary`, `error_class` are unchanged. The mailer sets `temporary` itself, so the sender job never looks
  at the code's number range.

| What happened | `stage` | `code` | `temporary` | Sender job (API §23.3, unchanged) |
|---|---|---|---|---|
| Token: `GraphAuthError(unreachable)` | `connect` | None | yes | Not the email's fault: requeued, attempt not counted, run stops |
| Token: `GraphAuthError(refused)` (wrong/expired credential, unknown tenant) | `login` | HTTP status | no | Not the email's fault: requeued, run stops |
| `sendMail` not sent at all: `httpx.ConnectError`, `ConnectTimeout`, `PoolTimeout` | `connect` | None | yes | Not the email's fault |
| `sendMail` 401 or 403 (permission missing, RBAC not applied yet), 404 (mailbox not found) | `login` | status | no | Not the email's fault (after a 401, `auth.forget()`) |
| `sendMail` 429 (throttled) or 503 (service unavailable) | `connect` | status | yes | Not the email's fault: Exchange refused the request |
| `sendMail` other 4xx (400 bad request, 413 too large) | `data` | status | no | `failed` |
| `sendMail` 500, 502, 504 | `data` | None | yes | **`unknown`**, never retried automatically (B9: the request reached Exchange, which may have sent it). `error_class` = `HTTP500` / `HTTP502` / `HTTP504`. |
| Any other `httpx.TransportError` once the request started (`WriteTimeout`, `WriteError`, `ReadTimeout`, `ReadError`, `RemoteProtocolError`, `LocalProtocolError`, …) | `data` | None | yes | **`unknown`** (B9) |

`Retry-After` is not slept on: the run stops and the worker's next sender run (60 s later) tries again.

### 5.4 Error text stored on the email (`onboarding_emails.last_error`)

New texts start with `send` instead of `smtp` (the provider is no longer always SMTP):

| Before | After |
|---|---|
| `smtp temporary: <code or Class>` | `send temporary: <code or Class>` |
| `smtp <stage>: <code or Class>` | `send <stage>: <code or Class>` |
| `smtp <code>` | `send <code>` |
| `smtp outcome unknown: <Class>` | `send outcome unknown: <Class>` |

Rows written before keep their `smtp …` text. The frontend (`EmailDetail.tsx: errorWords`) reads **both** prefixes.
As today, `last_error` never holds the server's text, an address, a token or the secret.

---

## 6. Reading replies: the `InboxSource` interface

### 6.1 Today

`jobs/inbox_reader.py` already takes the connection as a swap point (`run(..., connect: Connect = open_imap)`; tests
pass a fake), but the reader itself works in IMAP terms: it calls `examine`, compares `UIDVALIDITY`, searches UIDs,
stores `last_seen_uid`, checks `RFC822.SIZE` and writes `imap_uidvalidity` / `imap_uid` on stored rows. A Graph
mailbox has none of these.

### 6.2 The interface (`core/inbox.py`)

The IMAP-specific steps move into the source; the reader only sees "new messages since a bookmark".

```python
@dataclass(frozen=True)
class NewMessage:
    ref: str                      # IMAP: the UID; Graph: the immutable message id
    cursor_after: str | None      # the folder's bookmark once this message is handled
    imap_uidvalidity: int | None  # written on the stored row; None for Graph
    imap_uid: int | None          # written on the stored row; None for Graph

@dataclass(frozen=True)
class Batch:
    messages: list[NewMessage]  # in the provider's order (IMAP: ascending UID), at most `limit`
    end_cursor: str | None      # the bookmark when every message of the batch is handled

OVER_SIZE = object()            # fetch_message: over max_bytes, not downloaded (TOO_LARGE is taken: the error text)

class InboxUnavailable(Exception):
    """An outage (connection, timeout, throttling, sign-in): the folder stops without advancing."""
    def __init__(self, error_class: str) -> None:  # the original exception's class, recorded as today
        ...

class InboxSource(Protocol):
    received_via: str  # "imap" / "graph", written on each stored row
    def new_messages(self, folder: str, cursor: str | None, limit: int) -> Batch: ...
    def fetch_headers(self, folder: str, ref: str) -> bytes | None: ...           # None: the message is gone
    def fetch_message(self, folder: str, ref: str, max_bytes: int) -> bytes | object | None: ...  # bytes, OVER_SIZE or None
    def close(self) -> None: ...

def get_inbox_source(settings: Settings) -> InboxSource: ...  # by MAIL_BACKEND: graph → GraphSource, else ImapSource
```

- `cursor=None` means "read the last 30 days" (B10), on first use and after a reset.
- The reader keeps everything that is not provider-specific: the state row per mailbox and folder, relevance,
  de-duplication by `message_id`, storing, matching, bounces, forward requests, the processing phase, the folder
  done / failed bookkeeping and the summary. After each message it stores `cursor_after` (today: `last_seen_uid = uid`,
  also after that one message failed), so an outage mid-folder resumes from the last handled message. When the batch
  is done it stores `end_cursor`.
- `OUTAGE_ERRORS` becomes `(InboxUnavailable, OSError, OperationalError, InterfaceError)`. Each source turns **all** of
  its own outage errors into `InboxUnavailable` (IMAP: `imaplib.IMAP4.abort`; Graph: §6.4). This is required, not
  tidy-up: any other exception is that one message's failure and the bookmark moves past it (B10, B33), so an
  unmapped outage would skip messages for good.
- Folder `last_error` and the `inbox_folder_failed` log keep the original class name: for `InboxUnavailable` the
  reader records its `error_class` (`abort`, `OSError`, `ConnectTimeout`, `HTTP429`, …), not `InboxUnavailable`. The
  Replies page shows it.
- `run(..., connect=get_inbox_source)`; the `Connect` type becomes `Callable[[Settings], InboxSource]`.
- The "mailbox not configured" log names `AZURE_MAILBOX` with `graph`, `IMAP_USERNAME` otherwise.

### 6.3 `ImapSource` (today's behaviour, moved, `core/imap.py`)

Wraps the existing `ImapClient` and does exactly what API §23.4 steps 1–4 do today:

- Cursor text: `"<uidvalidity>:<last uid>"`, either side may be empty (for example `"812:"` after a first read that
  found nothing). Parsing a malformed cursor → treated as `None` (read 30 days; repeats are skipped by `message_id`).
- `new_messages`: EXAMINE the folder; a stored UIDVALIDITY that differs from the folder's → read 30 days
  (`UID SEARCH SINCE`), else `UID SEARCH UID <last+1>:*`; ascending; at most `limit` (500); each `cursor_after` =
  `"<uidvalidity>:<uid>"`; `imap_uidvalidity` / `imap_uid` filled.
- `fetch_headers` fetches the header fields and `RFC822.SIZE` in one command, as today, and keeps the size for that
  UID; `fetch_message` checks the kept size and returns `OVER_SIZE` without downloading. No extra round trip.
- EXAMINE and `BODY.PEEK` only: never marks anything read (unchanged).

### 6.4 `GraphSource` (`core/graph.py`)

Uses the shared `GraphAuth` (§5.1) and a `GraphClient`. Only `GET` requests: nothing in the mailbox is ever changed.

- **`new_messages(folder, cursor, limit)`**:
  - `cursor=None` → `GET /mailFolders/{folder}/messages/delta?$select=id&$filter=receivedDateTime ge {now − 30 days}`
    with `Prefer: odata.maxpagesize=50` (G5; the options go on this first request only). Else `GET <cursor>` (a
    stored `nextLink` or `deltaLink`, absolute URLs from Graph; only `https://graph.microsoft.com/` URLs are
    accepted, anything else is treated as `None`).
  - Follows `@odata.nextLink` until `@odata.deltaLink` or `limit` messages. The order inside a round is Graph's (not
    guaranteed, G5); nothing in the reader depends on order.
  - Skips `@removed` entries (G6). Changed-only entries (read/unread) and replays come back with their id and are
    handled like any other: the reader finds their `message_id` already stored, or not relevant, and moves on.
  - Bookmarks: each message's `cursor_after` is the URL of the page it came from, except the last message of a page,
    whose `cursor_after` is that page's `nextLink` (or `deltaLink`). `end_cursor` = the `cursor_after` of the last
    message returned (so when `limit` stops mid-page it is that page's own URL, and the rest of the page is read next
    time), or the `deltaLink` when the round ended. A message is never skipped, and a restart re-reads at most one
    page (repeats are skipped by `message_id`). Re-requesting a page URL is proved in the gate (§11.2).
  - Bookmark no longer valid (G7): **410 Gone**, or a 4xx with code `syncStateNotFound`, `syncStateInvalid` or
    `resyncRequired` → start again with `cursor=None` once in the same call.
- **`fetch_headers(folder, ref)`**: `GET /messages/{ref}?$select=internetMessageHeaders` → the headers rebuilt as
  `Name: value` lines, with any CR or LF inside a value replaced by a space (a stray line break would end the header
  block early), joined with `\r\n` and encoded UTF-8; `matching.parse_headers` reads them as it reads IMAP headers.
  404 → `None` (gone).
- **`fetch_message(folder, ref, max_bytes)`**: `GET /messages/{ref}/$value`, streamed; stops and returns `OVER_SIZE`
  once more than `max_bytes` (25 MiB) have arrived (G10: there is no size to check first). 404 → `None`.
- **Outages** → `InboxUnavailable(error_class)`: **every** `httpx.TransportError` (connection, timeouts, protocol
  and read errors), 401/403 (sign-in or permission; `auth.forget()` after a 401), 429, 5xx, and `GraphAuthError`. A
  wrong folder name (404 on the folder) is simply that folder's failure, as any folder error is today.
- **Folders**: the `inbox.folders` setting holds Graph's well-known names, `inbox` and `junkemail` (G11). Sent mail
  is in `sentitems`, so it is not read. A reply moved to another folder (by a mailbox rule) is not read, as with Gmail today (only the configured folders are read).

A later saving, if the gate shows `internetMessageHeaders` works inside a delta `$select`: ask for the headers in the
delta call and skip `fetch_headers`. Not needed for correctness.

### 6.5 Stored rows (`onboarding_inbound_emails`)

As today (API §23.4 step 5) except: `received_via='graph'`, `mailbox = AZURE_MAILBOX`, `folder` = the setting's name
(`inbox` / `junkemail`), `imap_uidvalidity` and `imap_uid` NULL. Duplicates are prevented by the existing unique
`message_id` (`uq_onboarding_inbound_emails_message_id`).

---

## 7. Database: migration `0011_mail_providers`

Two tables change. No new table: what differs between providers is one value per folder, the bookmark, so one
general column replaces the two IMAP-only ones.

### 7.1 `onboarding_inbox_state`

| Change | Detail |
|---|---|
| Add `read_cursor TEXT NULL` | The folder's bookmark (§6). TEXT because a Graph `deltaLink` can be long. Not named `cursor`: `CURSOR` is a reserved word in MySQL. |
| Fill it | `read_cursor = CONCAT(COALESCE(uidvalidity, ''), ':', COALESCE(last_seen_uid, ''))` where either is not NULL; else NULL. Gmail carries on exactly where it stopped (no 30-day re-read). |
| Drop `uidvalidity`, `last_seen_uid` | Read from `read_cursor` by `ImapSource` from now on. No API response contains them (`InboxFolder` has mailbox, folder, times, failures and `last_error`). |

Unchanged: `mailbox`, `folder`, `last_checked_at`, `last_success_at`, `last_error`, `consecutive_failures`, the
standard columns and `uq_onboarding_inbox_state_mailbox_folder (mailbox, folder)`. A new mailbox or folder simply
gets new rows on first use, as today.

### 7.2 `onboarding_inbound_emails`

| Change | Detail |
|---|---|
| `ck_oie_received_via` | `received_via IN ('imap','webhook')` → `received_via IN ('imap','webhook','graph')` (MySQL: drop the CHECK, add it again). |

No column changes. The `imap_*` columns stay for IMAP rows; on Graph rows they are NULL, which the unique key
`uq_onboarding_inbound_emails_imap (mailbox, folder, imap_uidvalidity, imap_uid)` allows any number of times.

### 7.3 Downgrade

Adds `uidvalidity` and `last_seen_uid` back, filled from `read_cursor` when it has the IMAP form (`<digits or
empty>:<digits or empty>`), else NULL (a Graph folder is then read from 30 days back, if ever read by IMAP); drops
`read_cursor`; puts the old CHECK back. It **refuses** while any `received_via='graph'` row exists (the old CHECK
would reject them), with a message saying so. Neither table has history triggers.

### 7.4 Models and docs

`OnboardingInboxState.read_cursor` replaces `uidvalidity` / `last_seen_uid`; the `received_via` CHECK in
`OnboardingInboundEmail.__table_args__`; `docs/pyservices-schema.dbml` updated with the migration.

---

## 8. Switching over (runbook)

From Gmail to Microsoft 365, on a server where migration `0011` has run:

1. IT has finished §3, including the RBAC check, and at least 2 hours have passed since the role assignments.
2. **Stop `pyservices-worker` first.** Otherwise the running worker reads the new folder names through Gmail IMAP
   (`inbox` exists there, `junkemail` fails) and leaves stray state rows.
3. In PyServices' `.env`: `MAIL_BACKEND=graph` and the `AZURE_*` keys (certificate path or secret). Leave
   `MAIL_FROM_ADDRESS` and the `SMTP_*` keys as they are: Graph mode does not read them, and switching back needs them.
4. Settings page → "Folders read" → `inbox`, `junkemail` (a normal settings change, recorded in History).
5. Restart `pyservices-api`, start `pyservices-worker`.
6. Dashboard → Inbox card shows a check within a minute (the new mailbox has no state rows, so it is due at once);
   Replies → Inbox shows the two folders with no failures.
7. Send a reminder to the TEST airport and reply to it; the reply appears matched on TEST.

**Emails already sent from Gmail:** an airport may still reply to the old Gmail `+onb-` address. Keep the Gmail
mailbox forwarding to the new mailbox for at least one request cycle (Gmail → Settings → Forwarding). The forwarded
reply keeps its `To` with the `+onb-` token and its `In-Reply-To`, and token matching does not look at the base
address, so it still matches.

**Switching back:** the same steps in reverse — stop the worker, `MAIL_BACKEND=smtp`, "Folders read" back to the
Gmail names, start. The Gmail folders resume from their stored bookmarks.

---

## 9. Other changes

| Where | Change | Why |
|---|---|---|
| `services/dashboard.py: _inbox` | The "worst folder" is chosen only among rows of the **current** mailbox (`mailbox_address`) and the folders **currently** in `inbox.folders`. `_inbox(session)` gains the app `Settings` and the onboarding settings as arguments. | Today it picks from every row ever created, so after a switch, or after changing "Folders read", old rows stay on the card for good. Fixes Gmail too. |
| `services/replies.py: inbox_folders` (`GET /inbox`) | The same filter; the router passes the two settings in. | Same reason. |
| `modules/onboarding/settings_defs.py` | `inbox.folders` description: "Mailbox folders read for replies and bounces. Gmail: [Gmail]/All Mail, [Gmail]/Spam. Microsoft 365: inbox, junkemail." Default unchanged. | It said "IMAP folders". |
| `modules/onboarding/dev_router.py` | `SendTestEmailResponse.backend` becomes `Literal["file", "smtp", "graph"]`. Hints name `MAIL_FROM_ADDRESS` or the mailbox for the backend in use, not `SMTP_USERNAME` only. | Without it, `POST /test-email` answers 500 **after** the email was sent. |
| `services/emails.py: reply_address` | Its "not configured" message names the keys for the backend in use. | Correct hints. |
| `worker.py` | `inbox_reader_has_work(..., mailbox=settings.mailbox_address)`; the inbox reader gets `connect=get_inbox_source`. | §4, §6. |
| `tests/conftest.py` | An autouse guard that fails any real `httpx` request (patch `httpx.HTTPTransport.handle_request`); `TestClient` and `httpx.MockTransport` use their own transports and are not affected. | Tests never touch the network; today only SMTP and IMAP are blocked. |
| `.env.example`, `README.md` | The `graph` backend, its keys, a short version of §3 and §8. | Operators. |
| Frontend `EmailDetail.tsx` | `errorWords` reads `smtp …` and `send …`. | §5.4. |
| Frontend `Replies.tsx`, `ReplyDetail.tsx` | `folderName`: `[Gmail]/All Mail` → "All Mail" (as now), `inbox` → "Inbox", `junkemail` → "Junk Email". | Readable folder names. |

Unchanged on purpose: the matching rules (`+onb-` token, In-Reply-To, References, sender), bounce detection
(`mailer-daemon` / `postmaster` senders or `multipart/report; report-type=delivery-status`; Exchange's own bounces come
from a `MicrosoftExchange…` address, so the report check is the one that recognises them, G18), parsing, AI,
retention, the inbox cadence (`inbox.check_interval_minutes`) and every API response shape apart from the dev route's
`backend` value.

---

## 10. Rules kept

- No secret, private key, assertion, token, delta link, header value, address or body in logs, exceptions,
  `last_error`, job summaries or API responses. Recipients are logged as a count and domains only (as `SmtpMailer`).
- `AZURE_CLIENT_SECRET` and the certificate's private key live only on the server (`.env` / the PEM file).
- Tests never touch the network: Graph is tested with `httpx.MockTransport`, behind the `httpx` guard (§9); nothing
  real is sent.
- One Message-ID per email for its whole life (B9), whichever provider sends it.
- The reader never changes the mailbox (no mark-read, no move, no delete).

---

## 11. Build order

### 11.1 Commits

| # | Commit | Needs IT's values? |
|---|---|---|
| 1 | **Provider-neutral refactor.** `core/inbox.py` (§6.2), `ImapSource` (§6.3), the reader on `InboxSource`, migration `0011` (§7), `mailbox_address` / `sender_address` (§4), `MailSendError.code` and its neutral text, `send …` error texts (§5.4) with the frontend reading both, the `httpx` test guard. Gmail behaviour unchanged; the existing tests keep passing after their renames. | No |
| 2 | **Dashboard and Inbox list filter** (§9). | No |
| — | **Gate** (§11.2). | Yes |
| 3 | **Graph sending**: settings keys, `core/graph.py` (`GraphAuth` with certificate and secret, `get_graph_auth`, `GraphClient`), `GraphMailer`, `get_mailer` branch, `check_settings` rules, the dev route's `backend`, `httpx` to main dependencies. | No to build, yes to try |
| 4 | **Graph reading**: `GraphSource`, `get_inbox_source` branch. | No to build, yes to try |
| 5 | **Docs and UI text**: `.env.example`, README, settings description, folder names in the frontend. | No |

Commits 1 and 2 can be built and released on Gmail before IT is ready.

### 11.2 Gate: prove the undocumented points before commits 3 and 4

A throwaway script in the scratchpad (never committed), run once with IT's values against the real mailbox (a
shared mailbox if that is what IT made, G17):

1. Sign in with the certificate (or secret); a token comes back.
2. Send one email from the mailbox to **its own `+onb-test` address** with our MIME: a known Message-ID,
   In-Reply-To, References and Reply-To.
3. Read it back from `inbox` (`$value` and `$select=internetMessageHeaders`) and from `sentitems`:
   - the four headers are byte for byte ours (G3);
   - the To header still holds `+onb-test` (G16);
   - `internetMessageHeaders` includes `Content-Type`, To, Cc and Message-ID.
4. Delta on `inbox` with a small `odata.maxpagesize`: request a `nextLink` twice and get the same page; try
   `$select=id,internetMessageHeaders` (the §6.4 saving).
5. With another mailbox's address: sending and reading are refused (the RBAC scope works, G13).

If Exchange replaces our Message-ID, stop and decide before building further. Token matching would still work, but
In-Reply-To matching and bounce matching rely on our Message-ID. The fallback then is to create the message as a
draft from our MIME, send the draft, and store the Message-ID Exchange gave it (read from Sent Items); that changes
B9 and needs its own decision. If the To header loses `+onb-test`, matching falls back to In-Reply-To / References,
which works only if the Message-ID survives.

### 11.3 Tests (all offline)

- `GraphAuth`: certificate assertion (header `x5t#S256`, claims, RS256 verifiable with the public key) and secret
  form; caches the token, renews 5 minutes before expiry, `forget()`; `unreachable` / `refused`; the secret, the key
  and the assertion never appear in an exception text or a log record; `get_graph_auth` returns the same object.
- `GraphMailer`: the MIME sent is what `build_message` builds (same Message-ID, Reply-To, Cc); every row of the §5.3
  table; nothing but `MailSendError` / `MailerNotConfiguredError` leaves `send` (a `GraphAuthError` and each `httpx`
  error class); `MailerNotConfiguredError` for each missing key.
- `GraphSource`: paging with `nextLink` / `deltaLink`; `limit` stops mid-page and `end_cursor` re-reads that page;
  `@removed` skipped; 410 and `syncStateNotFound` → one 30-day restart; headers rebuilt (a value with CR/LF stays one
  header); `OVER_SIZE` over the limit; 404 → gone; every outage class → `InboxUnavailable` with its class name; the
  `Prefer: IdType="ImmutableId"` header on every request; a non-Graph cursor URL ignored.
- `ImapSource`: the existing IMAP tests moved onto it (UIDVALIDITY change, first read, 500 cap, PEEK only, the size
  kept from the header fetch, `imap_uidvalidity` / `imap_uid` on stored rows).
- Inbox reader with a fake `InboxSource`: per-message bookmark, outage stops without advancing and records the
  original class name, one bad message does not block, `received_via` from the source.
- Migration `0011` up and down on a copy with IMAP state rows (bookmark kept); down refused with a `graph` row.
- Sender job: the renamed field and `send …` texts; the not-the-email's-fault rows with Graph errors; a 504 → `unknown`.
- Dev route: `backend="graph"` in the response.
- Dashboard / `GET /inbox`: rows of an old mailbox and of a removed folder are not shown.

### 11.4 Live checks (dummy airports only, after commit 4)

1. **TEST**: send a reminder; check its headers in the received copy; reply; the reply matches TEST.
2. **TEST**: use the Forward to a Colleague button; the forward request is recognised by its `-fwd` address.
3. **WRNG**: send to its bad address; Exchange's bounce is recognised (G18) and the recipient is marked bounced.
4. Switch back to Gmail and forward again, to prove the switch both ways.

---

## 12. Risks and open points

| # | Risk | Handling |
|---|---|---|
| R1 | Exchange rewrites our Message-ID (G3, not documented). | The gate (§11.2) runs before the Graph classes are built; the fallback is named there. |
| R2 | Plus-addressing turned off, or the `+tag` not kept in To (G16). | IT checklist §3 step 2; gate step 3; live check §11.4 step 1. |
| R3 | The certificate or secret expires. | Sign-in fails → emails stay queued (not their fault, §5.3) and the inbox shows failures on the dashboard; nothing is lost. IT renews; calendar reminder (§3 step 3). |
| R4 | Exchange's bounce format differs from Gmail's. | Detection uses the standard report format (G18); live check §11.4 step 3. |
| R5 | Replies still going to the old Gmail address after the switch. | Gmail forwarding for one request cycle (§8). |
| R6 | Graph throttling: 4 requests at a time per mailbox, shared by sending and reading (G15). | The sender and the inbox reader each make one request at a time, so at most 2–3 run together; a 429 requeues without counting an attempt, and the reader stops the folder and resumes next check. |
| R7 | Someone "tightens" the permission to `Mail.ReadBasic.All` (G12) or adds `Mail.*` in Entra (G13). | §3 says why both are wrong; the gate's step 5 shows the scope works. |
| R8 | A sending limit is hit (G15: 5.7.236 from an `onmicrosoft.com` address; a tenant-wide outside-recipient limit, mostly on trial tenants). The resulting bounce would mark a good address as bounced. | Send only from the company domain on a paid tenant (§3 step 1); our volume is far below the limits. |

---

## 13. What this supersedes in the older documents

Those documents are not edited. Read these sections with this PRD:

| Document | Section | Now |
|---|---|---|
| `prd-api.md` | §2 "Code layout", its Configuration paragraph (Gmail only, `IMAP_*` keys) | §1, §4 |
| `prd-api.md` | §23.3 step g (`last_error` texts `smtp …`, `smtp_code`) | §5.3, §5.4 |
| `prd-api.md` | §23.4 steps 1–5 (IMAP terms: `uidvalidity`, `last_seen_uid`, `RFC822.SIZE`, `received_via='imap'`) | §6 |
| `prd-api.md` | §24.3 "Mailer rework" (`MailSendError.smtp_code`, its "SMTP …" text) | §5.3 |
| `prd-api.md` | §6.1 `inbox` (worst folder of all rows), §14.8 `GET /inbox` (all rows) | §9 |
| `prd-database.md` | §8.8 `ck_oie_received_via`, §8.9 `onboarding_inbox_state` | §7 |
| `prd-database.md` | §11 `inbox.folders` description | §9 |
| `decisions.md` | E1 (Gmail "for now"), O12 | Decision **B108**; O12 marked resolved. |
| `decisions.md` | R1 ("IMAP positions"), B10 (UIDVALIDITY change → 30-day read), B33 (the outage list names `imaplib.IMAP4.abort`) | Same rules in provider terms: a bookmark per folder (§6.2, §7); an invalid bookmark → 30-day read (§6.3, §6.4); outages are `InboxUnavailable` from either source (§6.2). |
| `decisions.md` | B9 (lost during or after the data → `unknown`) | Kept, and applied to Graph: a 5xx other than 503 or a lost connection after the request started → `unknown` (§5.3). |

---

## 14. Checked against the current code (2026-12-21)

- `core/mailer.py`: `Mailer` is a `Protocol` with `send(email) -> str`; `SmtpMailer`, `FileMailer`,
  `get_mailer(settings)` by `MAIL_BACKEND` (`Literal["file", "smtp"]` in `core/config.py`); `MailSendError(stage,
  smtp_code, temporary, error_class)` with the text "SMTP {stage} failed …"; `build_message` builds the full MIME, so
  the Graph path reuses it.
- `core/config.py`: `sender_address` exists (`mail_from_address or smtp_username`); `check_settings` raises a
  `ValueError` naming the key and runs at API and worker start.
- `worker.py`: the mailer is built once per process (`get_mailer(settings)`), and the inbox reader's `has_work` gets
  `mailbox=settings.imap_username`. The inbox job runs every 60 s; the mailbox is read when
  `inbox.check_interval_minutes` is due.
- `jobs/sender.py`: decisions use `stage`, `temporary` and whether a code exists (`NOT_THE_EMAILS_FAULT = ("connect",
  "tls", "login", "mail_from")`; `data` with no code → `unknown`); any exception other than `MailSendError` /
  `MailerNotConfiguredError` → `unknown` (B31); `last_error` texts start with `smtp`.
- `jobs/inbox_reader.py`: `connect: Connect = open_imap` injection; `self.mailbox = settings.imap_username`;
  `OUTAGE_ERRORS` includes `imaplib.IMAP4.abort`; any other error is that message's failure and `last_seen_uid`
  still advances; `RFC822.SIZE` (fetched with the headers) checked against 25 MiB; de-duplication by `message_id`
  before fetching the body; `received_via="imap"` and `imap_uidvalidity` / `imap_uid` on stored rows; folder
  `last_error` = the exception's class name; processing is a separate phase that reads the database.
- `dev_router.py`: `SendTestEmailResponse.backend: Literal["file", "smtp"]`; its 502 returns `str(MailSendError)`.
- `models.py`: `onboarding_inbox_state` has `uidvalidity`, `last_seen_uid`, unique `(mailbox, folder)`;
  `onboarding_inbound_emails` has unique `message_id`, `ck_oie_received_via IN ('imap','webhook')`, nullable `imap_*`.
  Neither table has history triggers (`0001_initial.py`). Migration head: `0010`.
- `services/dashboard.py: _inbox` and `services/replies.py: inbox_folders` take only the session and read every state
  row with no mailbox or folder filter.
- `core/addressing.py: plus_address` builds the `+onb-` reply addresses; `jobs/matching.py` matches on `+onb-` in
  To / Cc / Delivered-To / X-Original-To (any base address), then In-Reply-To / References; `parse_headers` uses
  `BytesHeaderParser(policy=default)`.
- `settings_defs.py`: `inbox.folders` default `["[Gmail]/All Mail", "[Gmail]/Spam"]`, "IMAP folders …";
  `inbox.check_interval_minutes` default 60, min 5.
- `pyproject.toml`: `httpx` is only in the `dev` group today; `pyjwt` and `cryptography` are main dependencies.
- `tests/conftest.py` blocks `smtplib.SMTP` and IMAP connections only.
- Frontend: `EmailDetail.tsx` parses `smtp …` error texts (the only place); `Replies.tsx` / `ReplyDetail.tsx` tidy
  only Gmail folder names; no screen shows `uidvalidity`, `last_seen_uid` or `received_via`.

---

## 15. Changes in v1.1 (review of 2026-12-21)

| Where | Change | Why |
|---|---|---|
| §5.2, §5.3 | `GraphMailer.send` lets only `MailSendError` / `MailerNotConfiguredError` out; `GraphAuthError` is a `MailerError`; every `httpx` error class mapped. | Any other exception makes the sender mark the email `unknown` (B31): a token outage would have cost one email per run. |
| §5.3 | 500 / 502 / 504 → `unknown`, not requeued. | B9: the request reached Exchange, which may have sent it; a retry could send twice. |
| §6.2, §6.4 | Every Graph transport error → `InboxUnavailable`. | Any other error moves the bookmark past the message: messages would be skipped for good. |
| §6.4 | `end_cursor` when `limit` stops mid-page = that page's URL, not its `nextLink`. | The rest of the page would have been skipped. |
| §6.2 | `NewMessage` carries `imap_uidvalidity` / `imap_uid`; `InboxUnavailable` carries the class name; `OVER_SIZE` instead of `TOO_LARGE`. | Stored IMAP rows and their unique key need them; the Replies page shows the class; the name was taken. |
| §5.1 | `get_graph_auth` shares one token per process; `forget()` after a 401. | The planned signatures could not share it. |
| §3, §4, §5.1 | Certificate sign-in added and recommended; secret still allowed. | Microsoft says secrets should not be used in production (G14). |
| §3 | IDs from Enterprise applications; block sign-in on a shared mailbox; checks for plus-addressing and Entra grants. | Microsoft's RBAC page (G13). |
| §2 | G1, G3–G8, G12, G15 corrected; G16–G18 added. | Microsoft's documentation. |
| §9 | Dev route `backend` Literal; `httpx` test guard; settings passed to `_inbox` / `inbox_folders`. | A 500 after sending; tests must not reach the network; the filter needs them. |
| §1.2, §9 | The inbox is read every `inbox.check_interval_minutes` (default 60), not every 60 s. | The code. |
| §8 | Stop the worker before changing "Folders read". | It would read the new names through Gmail. |
| §11.2 | Gate also checks the `+tag` in To, the header list, re-reading a page, the shared mailbox and the RBAC scope. | Not documented by Microsoft. |
| §13 | R1, B10, B33, B9 listed. | They are restated in provider terms. |

---

## 16. Changes in v1.2 (IT's values, 2026-12-21; B109)

| Where | Change | Why |
|---|---|---|
| §3 | IT did **not** make a new app registration: PyServices uses the one the Node backend already uses (`Backend/config/graph.js`), with a client secret. Node reads five group mailboxes through it (`routes/mailRoute.js`), so the app most likely holds `Mail.Read` granted in Entra ID for every mailbox, the opposite of §3 step 4. Whether it also holds `Mail.Send` is not known (Node sends through SMTP). Accepted for now (B109); the §11.2 send shows whether `Mail.Send` is there. | IT's answer. |
| §3 | The mailbox is the address Node sends from (Node's `EMAIL_USER`), not a new mailbox. | User's choice (B109). |
| §4 and everywhere | Keys renamed `GRAPH_*` → `AZURE_*` (`AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`, `AZURE_CERTIFICATE_PATH`, `AZURE_MAILBOX`, `AZURE_TIMEOUT_SECONDS`). | The same names Node uses for the same app; IT handed them over under these names. |
| §4 | Graph mode sends from `AZURE_MAILBOX` and ignores `MAIL_FROM_ADDRESS`; the `MAIL_FROM_ADDRESS` = mailbox check is dropped. | Gmail and Graph keep their own keys side by side, so switching is `MAIL_BACKEND` alone (user). |
| §5.1 | `httpx`'s own INFO logs are turned off (warnings only). | It logs every request URL: the mailbox address now, delta links in commit 4. |
| §6.1 | Until commit 4, `get_inbox_source` with `MAIL_BACKEND=graph` raised `InboxUnavailable("GraphReadingNotBuilt")`. Removed in commit 4. | Otherwise the reader would have read the Gmail account and stored it under the Microsoft mailbox's name. |
| §9, matching | **A bounce is stored only when it is ours (B110):** our `+onb-` tag or one of our Message-IDs in its headers, or one of our Message-IDs in its bounced original (`message/rfc822` / `text/rfc822-headers`). Other bounces are skipped (counted in `messagesSkipped`). Applies to Gmail too. A bounce over 25 MiB (no body to check) is stored as before. | The mailbox is shared with Node, whose bounces land in it; they would have shown as unmatched bounces in Replies and the dashboard. |
| §6.4 | The delta call asks for `id,internetMessageHeaders` (the gate showed it works); `fetch_headers` uses those and asks Graph only when they did not come. Another 4xx (a wrong folder, a bad request) raises `GraphRequestError` (status and Graph's error code only): that folder's or message's failure. A bookmark that is not a `https://graph.microsoft.com/` URL is ignored (30-day read). | One request less per message; the rest as §6.4. |
| §11.2 | Gate run on 2026-12-21 against avex@simplyfly.aero: token, `sendMail` (Mail.Send present), delivery to `+onb-test`, Message-ID / In-Reply-To / References kept, `+onb-test` kept in To, header list readable, copy in Sent Items, headers in a delta `$select`, a `nextLink` read twice gives the same page. Reply-To kept as an address; Exchange adds the address again as a display name (`"a@b" <a@b>`), harmless. Step 5 (RBAC scope) not applicable: the shared Node app is not scoped (B109). | Proven before relying on it. |
