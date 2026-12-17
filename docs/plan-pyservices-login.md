# Plan: Python login in PyServices, with a dev switch between Node and Python login

Status: **draft for review**. Nothing is built yet. Date: 2026-12-16.
This plan replaces §4 (Part B) of `plan-airport-onboarding-ui.md`, and adds the switch.

## 1. Goal

`Frontend-onboarding` can sign in through **Node** (today) or through **PyServices** (new), chosen by **one env key on
each side**, and switched back at any time. The UI code, including every file copied from SimplyFly, stays the same
for both. Only the address the sign-in calls go to changes.

The switch is **only the env keys**, one per side. There are no scripts or command flags for it: change the key,
restart. The frontend needs no new key: both backends follow the same login contract, so the UI only needs to know
*where* to sign in, which is the existing `VITE_API_URL`.

| | Node login | Python login |
|---|---|---|
| Frontend `.env` (`Frontend-onboarding`) | `VITE_API_URL=http://localhost:3100` | `VITE_API_URL=http://localhost:8080/api/v1` |
| PyServices `.env` | `AUTH_SOURCE=node` | `AUTH_SOURCE=local` |
| Sign-in calls go to | Node, `localhost:3100` | PyServices, `localhost:8080/api/v1` |
| Accounts come from | Node's `Admins` table | PyServices' `core_admins` table |
| Node must be running | yes | **no** |

The same two keys work in development and production. After changing one, restart that side (Vite reads `.env` at
start; PyServices reads it at start).

## 2. What Python login copies from Node, and what it deliberately doesn't

Read from `Backend/controllers/loginController.js`, `utils/jwtUtils.js`, `routes/userRoute.js` (`refresh-token`),
`routes/loginRoute.js`, `controllers/forgot.js`, `controllers/otpController.js`, `service/otpService.js`, and
`modals/Admins.js`.

### 2.1 Copied exactly (same requests, responses, status codes and messages)

| Endpoint, under `/api/v1` | Behaviour |
|---|---|
| `POST /user/login` `{email, password}` | 422 `{success:false, errors}` on invalid input; 403 `{success:false, message:"Invalid email or password"}`; 200 `{success:true, message:"Login successful", data: enc({accessToken, role})}`, and sets the `refreshToken` cookie |
| `POST /auth/refresh-token` (cookie) | 403 `Refresh token is required` / `Invalid refresh token` / `Refresh token not found` / `Refresh token expired`; 200 `{success:true, message:"Token refreshed successfully", accessToken}` |
| `GET /user/profile` (cookie) | 403 `Unauthorized` / `Invalid refresh token` (and clears the cookie); 200 `{success:true, data: enc({role, accessToken, id})}` |
| `GET /user/logout` | Deletes the stored refresh token, clears the cookie, 204 |
| `POST /user/forgot` `{email}` | 200 `{success:true, message:"OTP sent to Registered email"}`; a 6-digit OTP by email, valid **5 minutes** |
| `POST /user/verify` `{email, otp}` | 200 `{success:true, message:"OTP verified"}`; otherwise 400 |
| `POST /user/update` `{email, newPassword}` | Node's password rules (8+ characters, upper, lower, digit, special; same messages); 200 `{success:true, message:"Password updated successfully"}` |

The technical details that have to match:

- **JWT:** HS256 only. Claims `{userId: string, type: "access" | "refresh"}`. Access token 15 minutes, refresh token 7
  days. PyServices' existing token check (`core/auth.py`) already reads this format.
- **Cookie:** `refreshToken`, httpOnly, `secure` outside development, `sameSite=lax`, `path=/`, `maxAge` 30 days.
  One stored refresh token per user; a new login replaces it.
- **Encrypted `data`:** crypto-js `AES.encrypt(JSON, passphrase)`, which is the OpenSSL format (`Salted__` plus salt,
  key and IV from EVP_BytesToKey with MD5, AES-256-CBC, base64). Written in Python in `core/node_crypto.py`. The key
  is **`API_SECRET_KEY`, the same value as Node's** and the UI's `VITE_API_SECRET_KEY`, so one key works in both modes.
- **Passwords:** bcrypt, cost 10 (Node's), so hashes move between Node and PyServices in either direction.
- **Unknown email at login:** a bcrypt check still runs, so the response takes the same time (as Node does).

### 2.2 Not copied: flaws found in Node's code

These are kept out of Python login. Requests and responses keep the same shape, so the copied UI page works unchanged.

| Node today | Python login |
|---|---|
| **`/user/update` changes any account's password given only the email.** It never checks that an OTP was verified, so anyone who knows an admin's email can take over the account. | `/user/update` works only if **this email verified an OTP in the last 10 minutes**, and that verification is used up by the update. Otherwise 403 `{success:false, message:"Verify the OTP first"}`. |
| `/user/verify` deletes **the whole OTP table** (`truncate: true`), cancelling everyone else's codes. | Only that email's code is used up. |
| `/user/forgot` answers 404 `User not found!` for an unknown email, which reveals who has an account. | Always 200 with the same message. An email is sent only if the account exists. |
| No limit on login attempts or OTP guesses. | 10 failed logins in 15 minutes lock that email for 15 minutes (same 403 message). An OTP allows 5 tries. A login rate limit is also set in Apache. |
| Refresh tokens stored in plain text. | Stored as SHA-256 hashes (PyServices rule S4). Behaviour is the same. |

**Raise with the Node team** (their code, not ours): the `/user/update` takeover and the OTP table wipe are security
problems on simplyfly.aero today.

### 2.3 Not needed

Node's customer accounts (`UserAccount`), their first-login password change, and their login logs. Python login is for
onboarding admins only (`admin`, `superadmin`).

## 3. PyServices changes

### 3.1 The switch: `AUTH_SOURCE = node | local`

- A new `.env` setting `AUTH_SOURCE`, default `node`, so nothing changes until it is switched. It is infrastructure,
  not a business rule, so it lives in `.env`, not in `core_settings`.
- PyServices logs which login is active at startup (`auth_source=node` / `local`).
- **`node`:** exactly today's behaviour. `NodeAdminDirectory`, Node's `ACCESS_TOKEN_SECRET`, Node's `Admins` table.
  **Python login is fully off:**
  - The `/user/*` and `/auth/refresh-token` routes are **not mounted**, so they answer the app's ordinary 404, the same
    as any unknown path. Nothing shows that a Python login exists or which mode is active. (In
    `ENVIRONMENT=development` only, the startup log says so.)
  - `core_admins`, the refresh tokens and the OTPs are **never read**. No code path reaches them. The tables stay in
    the database, so switching back loses nothing.
  - The `LOCAL_*` secrets are **not loaded**. They may be absent from `.env`.
  - A token issued by Python login is **refused**: it was signed with the local secret, not Node's.
- **`local`:** a new `LocalAdminDirectory` with the **same methods** as `NodeAdminDirectory` (`lookup_live`,
  `lookup_any`, `list_live`, `check_schema`, `clear_cache`, `bound`), reading `core_admins`. The login endpoints are
  on. `current_user`, permissions, superadmins, the Access page and History work unchanged, because they only see
  the directory. **Node is fully off:** Node's database is never read (`NODE_DB_NAME` is not needed), and a token
  issued by Node is refused, because it was signed with Node's secret, not the local one.
- **Separate secrets per mode**, so the two logins can never accept each other's tokens:
  | Mode | Keys read | Keys ignored |
  |---|---|---|
  | `node` | `ACCESS_TOKEN_SECRET` (= Node's), `NODE_DB_NAME` | `LOCAL_ACCESS_TOKEN_SECRET`, `LOCAL_REFRESH_TOKEN_SECRET` |
  | `local` | `LOCAL_ACCESS_TOKEN_SECRET`, `LOCAL_REFRESH_TOKEN_SECRET` | `ACCESS_TOKEN_SECRET`, `NODE_DB_NAME` |

  `API_SECRET_KEY` (the shared response-encryption key) is used in `local` mode only. In `node` mode Node does the
  encrypting. Startup refuses to run in `local` mode if a `LOCAL_*` key is missing, shorter than 32 characters, or
  **equal to `ACCESS_TOKEN_SECRET`** (which would let a Node token through).

### 3.2 User IDs stay the same across the switch

Superadmin rows (`core_superadmins.admin_user_id`), per-admin permission switches and history all store the user ID.
Admins copied from Node into `core_admins` **keep their Node `userId`**, so after switching, the same person is still
superadmin, keeps their permissions, and their history stays theirs. Switching back to Node needs nothing.

### 3.3 Database (migration `0009`, new tables only)

| Table | Columns |
|---|---|
| `core_admins` | `user_id` VARCHAR(255) unique (Node's format), `first_name`, `last_name`, `email` unique (lowercased, as Node normalises it), `password_hash` (bcrypt), `role` (`admin` / `superadmin`), `deleted_at`, the standard columns |
| `core_refresh_tokens` | `user_id` unique, `token_hash`, `expires_at` |
| `core_password_otps` | `email`, `otp_hash`, `expires_at` (5 minutes), `attempts`, `verified_at`, `used_at` |
| `core_login_failures` | `email`, `failed_at` (for the lockout). Pruned during login itself: each failed login deletes that email's rows older than a day. There is no core clean-up job to hand it to (the clean-up job belongs to the onboarding module) |

Changes to `core_admins` go through the change-history service. Passwords, OTPs and tokens are never recorded,
logged or returned.

### 3.4 Code layout

- `pyservices/core/local_auth/`: `router.py` (the endpoints in §2.1, mounted at `/api/v1`, outside any module),
  `service.py` (login, refresh, OTP, lockout), `tokens.py` (JWT issue and verify), `directory.py`
  (`LocalAdminDirectory`).
- `pyservices/core/node_crypto.py`: crypto-js-compatible encrypt and decrypt.
- `core/auth.py`: chooses the directory and the secrets by `AUTH_SOURCE`. The rest is unchanged.
- `main.create_app`: mounts the `local_auth` router **only when `AUTH_SOURCE=local`**.
- The login routes **validate the raw JSON themselves** and answer in Node's shapes. They don't use `CamelModel` or the
  app's error handlers (see §7, points 6 and 7).
- OTP emails are sent through the existing mailer, from a new plain template.

### 3.5 CLI: `uv run pyservices admins …`

| Command | Does |
|---|---|
| `create --email … --first-name … --last-name … --role admin\|superadmin` | A new account with a temporary password (shown once) and a new user ID (a UUID string; Node's IDs are plain strings too). It does **not** confirm superadmins: that stays the existing `pyservices superadmins confirm` (see §7, point 5) |
| `set-password --email …` | A new temporary password |
| `delete --email …` / `list` | Soft delete / list |
| `import-node` | Copies Node's `Admins` rows **with `userId` and bcrypt hash**, so people keep their password. Node's `userId` has **no unique constraint** (`Admins.js`, `unique: true` is commented out), so rows with a blank or repeated `userId` or email are skipped and listed, never guessed. Locally this can read your own Node database directly. On the server our database user can read only six columns of `Admins`, not `password`, so there it reads an export file of those rows. |

### 3.6 CORS and cookies in development

- `FRONTEND_URL=http://localhost:5174` already turns on CORS with credentials (`core/http.py`). The refresh cookie
  reaches PyServices through the axios client's `withCredentials`.
- Browsers keep cookies **per host, not per port**, so Node (3100) and PyServices (8080) on `localhost` share the
  `refreshToken` cookie. After switching, the old backend's cookie fails the other's check, and the UI simply shows
  the login page. **Sign in again after each switch.** This is expected.

### 3.7 Rules this changes (decision `B104` in `docs/decisions.md`)

These recorded rules are lifted **only for the `/user/*` and `/auth/refresh-token` endpoints**: Bearer-only (the
refresh token is a cookie), and plain JSON (`data` is encrypted). "Node only for login" becomes "Node or PyServices,
by `AUTH_SOURCE`". The PRD (`prd-api.md`) gets a new section for the endpoint contract, and `README.md` gets the
settings and the CLI.

## 4. Frontend changes (`Frontend-onboarding`)

**No new key and no code change for the switch.** The copied `service/axios.ts` already reads `VITE_API_URL`, the
sign-in address:

- **`.env`:** `VITE_API_URL` (Node's address or PyServices' `/api/v1`), `VITE_PYSERVICES_URL`, and
  `VITE_API_SECRET_KEY` (one key for both).
- **A small badge in development only** ("Login: Node" / "Login: Python") at the corner of the login page and the
  app. It shows Python when `VITE_API_URL` is PyServices' address (`VITE_PYSERVICES_URL`), so it needs no key of its
  own. Not shown in production builds.
- `.env.example` and the README updated.

## 5. Tests (PyServices)

- Every response in §2.1, exactly: status, body and cookie attributes, compared against Node's code.
- crypto-js compatibility both ways, with fixed values produced by crypto-js.
- Our JWTs pass Node's checks, and Node-shaped JWTs pass ours. Hashes made by Node's bcrypt (`$2b$10$…`) verify.
- §2.2: `/user/update` without a verified OTP → 403; a verification works once; 10 minutes later it's refused;
  another email's OTP is untouched; unknown email at forgot → 200 and no email; lockout and OTP tries.
- The switch: `node` → the login routes are not mounted (plain 404, identical to an unknown path), `core_admins` is
  never queried, a locally signed token is refused, and today's tests pass unchanged; `local` → Node's database is
  never queried, a Node-signed token is refused, and the same user ID keeps superadmin status, permissions and history.
- Startup in `local` mode refuses a missing, short, or Node-equal `LOCAL_*` secret, with a clear message that never
  prints the value.

## 6. Order and effort

| Step | Work | Effort |
|---|---|---|
| 1 | `core/node_crypto.py` and its compatibility tests | 0.5 day |
| 2 | `AUTH_SOURCE`, `LocalAdminDirectory`, migration `0009` | 1 day |
| 3 | Login, refresh, profile, logout, cookie, lockout | 1.5 days |
| 4 | Forgot, verify, update (OTP by email, the §2.2 protections) | 1 day |
| 5 | CLI `admins …` including `import-node` | 0.5–1 day |
| 6 | Frontend dev-only badge (`VITE_API_URL` is the switch already) | 0.25 day |
| 7 | Decision B104, PRD and README | 0.5 day |

About **5–6 days**. Done when the same admin can sign in with Node's `VITE_API_URL` + `AUTH_SOURCE=node` and with PyServices'
`VITE_API_URL` + `AUTH_SOURCE=local`, sees the same permissions and history both ways, and neither mode accepts the
other's tokens.

## 7. Checked against the current code (2026-12-16)

Every point below comes from reading PyServices as it is today. They are folded into the steps in §6.

**What already fits:**

1. **One swap point.** Every admin lookup goes through the `NodeAdmins` dependency, `get_node_admins` →
   `app_node_admins` (`core/auth.py:49-83`). It is used by `current_user`, the Access page and superadmins
   (`routers/permissions.py`), the dashboard (`routers/dashboard.py`), user names on airports (`routers/airports.py`),
   and the manual entry form (`routers/public_form.py:100`). Returning a `LocalAdminDirectory` from that one function
   switches all of them. It must return the **same `NodeAdmin` record type**, because `permissions.py` and
   `services/dashboard.py` are typed on it.
2. **The superadmin rule is unchanged:** a role of `superadmin` counts only with a confirmed `core_superadmins` row
   (`core/auth.py:133`). That works the same with roles from `core_admins`.
3. **No 415 trouble:** `ApiRoute` (`core/http.py`) demands JSON only on routes with a body. Login, forgot, verify and
   update get JSON from axios. Refresh, profile and logout have no body.
4. **CORS with credentials** already exists for `FRONTEND_URL` (`core/http.py:405-417`), including `GET` for logout.
   `FRONTEND_URL` must be `http://localhost:5174` in development. **`Cache-Control: no-store`** is already added to every
   response, which is right for token responses.
5. **The frontend's refresh** reads `data.accessToken` (`service/axios.ts:102`), which matches the planned
   `/auth/refresh-token` response.

**Gaps the plan missed, now added:**

1. **`app_node_admins` requires `NODE_DB_NAME`** (`core/auth.py:58-60`). In `local` mode it must build the local
   directory and never ask for `NODE_DB_NAME`. *(Step 2.)*
2. **The worker won't start in `local` mode.** `worker.py:47` lists `NODE_DB_NAME` in `REQUIRED_KEYS`, yet no job reads
   Node. The required keys become: `NODE_DB_NAME` only in `node` mode. *(Step 2.)*
3. **The health check and the startup check read Node.** `GET /health` reports `checks.nodeAdmins` from
   `check_schema()` (`main.py:108`, PRD API §5.1), and startup logs the same (`main.py:133`). In `local` mode they
   check `core_admins` instead. The field keeps its name `nodeAdmins`, so the health contract doesn't change; the PRD
   says it means "the active admin directory". *(Step 2.)*
4. **Tests override `get_node_admins`** with a fake directory. `local` mode tests do the same with the local one, and
   the existing tests stay as they are. *(Step 2.)*
5. **The existing superadmin CLI is Node-only.** `pyservices superadmins list|confirm|revoke` (`core/cli.py:141-160`)
   builds a `NodeAdminDirectory` from `NODE_DB_NAME` directly. It must use the active directory, so in `local` mode the
   first superadmin is confirmed with the same command as today. The new `admins create` doesn't confirm superadmins
   itself, so there aren't two ways to do it. *(Step 5.)*

**Details the plan got wrong, now fixed:**

6. **The app's error format isn't Node's.** The global handlers (`core/http.py:232-313`) answer
   `{"error", "message", "code"}`, and body validation answers a PyServices 422. Node answers `{success:false, message}`
   or `{success:false, errors:[…]}`. So the login routes read and check the JSON body themselves, and catch their own
   errors to answer `500 {success:false, message:"An error occurred during login. Please try again later."}` as Node
   does. Only the "not mounted" 404 in `node` mode uses the app's normal format, on purpose, so it looks like any
   unknown path. *(Steps 3 and 4.)*
7. **The usual request models would change passwords.** `CamelModel` request bodies trim every string and turn `""`
   into null (`core/http.py`, `_normalise`). A password with a leading or trailing space would be altered and never
   match its Node hash. The login routes don't use `CamelModel`. The email is trimmed and lowercased, as Node does;
   the password is used exactly as sent. *(Steps 3 and 4.)*

**Found while checking, not part of this plan:**

- **Stored IP addresses are never deleted.** `core/history.py:318` writes `delete_after` on `core_change_set_ips`, but
  no job deletes those rows. It only matters once `privacy.record_ip` is switched on (it is off), but the promised
  `privacy.ip_retention_days` isn't enforced. It needs a small fix of its own.

