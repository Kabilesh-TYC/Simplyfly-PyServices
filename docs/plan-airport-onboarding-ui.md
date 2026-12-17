# Plan: standalone onboarding app (`airport-onboarding-ui`) with a Node-compatible login

Status: **draft for review**. Nothing is built yet. Date: 2026-12-15.

## 1. Goal

Run airport onboarding as its own app, separate from simplyfly.aero, and be able to put it back inside simplyfly.aero
at any time **by configuration, not by rewriting**.

The rule behind every choice below: **the new app talks to its backend exactly the way SimplyFly's frontend talks to
Node.** The same login endpoints, the same token format, the same cookie and the same encrypted responses. Whichever
backend sits behind the login (Node or PyServices), the UI cannot tell the difference.

What stays as it is:

- SimplyFly's `Backend/` and `Frontend/` (the other team's code): **no changes**.
- The onboarding pages inside simplyfly.aero keep working on Node login, against the same PyServices and the same data.
- PyServices stays **one** repo and **one** database. There is no fork. Every change below only adds.

## 2. The three ways it can run

| Mode | Frontend | Who logs people in | PyServices `AUTH_SOURCE` |
|---|---|---|---|
| **A. Standalone (target)** | `airport-onboarding-ui` | PyServices (its own admin accounts) | `local` |
| **B. Standalone, Node login** (first milestone, and a fallback) | `airport-onboarding-ui` | Node | `node` |
| **C. Back inside simplyfly.aero** | SimplyFly `Frontend/` (unchanged) | Node | `node` |

Switching between them:

- **A ↔ B:** change `VITE_API_URL` in the UI build (PyServices or Node) and `AUTH_SOURCE` in PyServices' `.env`.
- **→ C:** nothing to build. The module in SimplyFly's `Frontend/` never left. Stop serving the standalone app.

## 3. Part A: the new frontend repo `airport-onboarding-ui`

### 3.1 Location and stack

- Repo `airport-onboarding-ui`, checked out at `D:\SimplyFly\airport-onboarding-ui`, local until a GitHub remote is
  created. It is excluded from the SimplyFly repo locally (`.git/info/exclude`), as PyServices is.
- The same versions as SimplyFly's frontend, so the module copies across unchanged:
  React 19, react-dom 19, react-router-dom 7, antd 5, react-hot-toast 2, lucide-react, framer-motion 12, axios 1,
  crypto-js 4, Tailwind 4 (`@tailwindcss/vite`), Vite 6, TypeScript 5.7, ESLint 9.
  These are the only packages the module uses. None of SimplyFly's other packages come along (socket.io, jspdf,
  Google Vision and so on).

### 3.2 What is copied unchanged (same paths as in SimplyFly)

| From SimplyFly `Frontend/src/` | Why |
|---|---|
| `modules/onboarding/` (71 files, about 16k lines, its own CSS) | The whole module, layout unchanged |
| `pyservices/client.ts` | The PyServices API client (Bearer token, refresh on `401 {"error":"expired token"}`) |
| `service/axios.ts` | Node's client: in-memory access token, a single refresh queue, `setOnAuthFailure` |
| `service/crypto.ts` | `encryptRequest` / `decryptResponse` (crypto-js AES) |
| `context/AuthService.ts` | `UserLogin`, `UserLogOut`, `fetchCurrentUser`, `RefreshToken` |
| `images/LOGO.png` | The module's one asset |

Copying these unchanged is what makes it swappable: a fix made in either repo applies to the other as a plain file copy.

### 3.3 What is written new (small)

- **`context/Auth/AuthProvider.tsx` (slim version).** SimplyFly's version (343 lines) also handles socket.io, alerts,
  countries and documents. Ours keeps the **same context shape** (`user` / role, `login`, `logout`, loading state)
  and the same login and profile flow (`decryptResponse(res.data)` → `{accessToken, role, id}`), and leaves the rest out.
- **Pages:** `/login`, plus forgot password (`/forgot` → OTP → new password), using the same calls as SimplyFly.
- **Shell:** `App.tsx` / router with `/login` and `/onboarding/*` (the module), and `/` → `/onboarding`. A top bar with
  the logo, user and logout. No "Back to SimplyFly" link: one condition in `OnboardingApp.tsx`, driven by an env flag,
  so the module file stays the same in both repos.
- **Env:** `VITE_API_URL` (the login backend), `VITE_PYSERVICES_URL`, `VITE_API_SECRET_KEY`, `VITE_NODE_ENV`.

### 3.4 Done when

- `npm run build` and `npm run lint` pass.
- In **mode B** (Node login): log in with an existing SimplyFly admin, use every onboarding page, log out. Token
  refresh after 15 minutes works.

## 4. Part B: PyServices, a login copied from Node

> **Replaced by `plan-pyservices-login.md`** (2026-12-16), which adds the switch between Node and Python login and
> leaves out flaws found in Node's password reset. The text below is kept for history.

### 4.1 What we copy (read from Node's code)

Sources: `Backend/controllers/loginController.js`, `Backend/utils/jwtUtils.js`, `Backend/routes/userRoute.js`
(`refresh-token`), `Backend/routes/loginRoute.js`, `Backend/controllers/forgot.js`, `Backend/middlewares/authMiddleware.js`,
`Backend/modals/Admins.js`.

| Endpoint (under `/api/v1`) | Node behaviour, copied as-is |
|---|---|
| `POST /user/login` `{email, password}` | 422 on invalid input; 403 `{success:false, message:"Invalid email or password"}`; 200 `{success:true, message:"Login successful", data: enc({accessToken, role})}`, and sets the `refreshToken` cookie |
| `POST /auth/refresh-token` (cookie) | 403 `Refresh token is required / Invalid refresh token / Refresh token not found / Refresh token expired`; 200 `{success:true, message:"Token refreshed successfully", accessToken}` |
| `GET /user/profile` (cookie) | 403 `Unauthorized` / `Invalid refresh token` (cookie cleared); 200 `{success:true, data: enc({role, accessToken, id})}` |
| `GET /user/logout` | Deletes the stored refresh token, clears the cookie, 204 |
| `POST /user/forgot`, `/user/verify`, `/user/update` | Email → 6-digit OTP → new password; the same validation messages and the same password rules (8+ characters, upper, lower, digit, special) |

The details that have to match:

- **JWT:** HS256 only. Claims `{userId: string, type: "access" | "refresh"}`. Access token 15 minutes, refresh token 7 days.
  Separate secrets `ACCESS_TOKEN_SECRET` / `REFRESH_TOKEN_SECRET` (PyServices already has `ACCESS_TOKEN_SECRET`).
- **Cookie:** `refreshToken`, httpOnly, `secure` in production, `sameSite=lax`, `path=/`, `maxAge` 30 days.
  Node's cookie outlives its 7-day token. We copy that as it is.
- **One stored refresh token per user.** A new login replaces it.
- **Encrypted `data`:** crypto-js `AES.encrypt(JSON, passphrase)` is the OpenSSL format (`Salted__` + salt, key and IV
  from EVP_BytesToKey with MD5, AES-256-CBC, base64). Written in Python in `core/node_crypto.py` and tested against
  values produced by crypto-js itself. The key is `API_SECRET_KEY` and must equal the UI's `VITE_API_SECRET_KEY`.
  This key ships in the UI bundle, so it is compatibility, not security. Security comes from HTTPS.
- **Passwords:** bcrypt, cost 10 (Node's default), so hashes can be moved between the two in either direction.
- **The rest of the PyServices API is unchanged:** Bearer header only, plain JSON, `401 {"error":"expired token"}`.

### 4.2 Where a user comes from: `AUTH_SOURCE = node | local`

PyServices already looks admins up through one class, `NodeAdminDirectory` (`core/node_admins.py`), with
`lookup_live`, `lookup_any`, `list_live`, `check_schema`, `clear_cache` and `bound`.

- **New `LocalAdminDirectory`** with the **same methods**, reading our own table. `current_user`, permissions,
  superadmins, the Access page and History keep working with no change.
- **`AUTH_SOURCE` in `.env`** (infrastructure, not a business rule) picks the directory and the secrets. In `node`
  mode, the secrets equal Node's and the `/user/*` login endpoints are switched off (404), because Node does the login.
- **User IDs are kept across a swap.** `core_superadmins.admin_user_id`, the per-admin permission switches and
  history actors all store the user ID. Users moved between Node and PyServices **keep their `userId`** (a string, as
  in Node), so nothing has to be remapped.

### 4.3 Database (migration `0009`, new tables only)

| Table | Columns |
|---|---|
| `core_admins` | `user_id` VARCHAR(255) unique (Node's format), `first_name`, `last_name`, `email` unique (stored lowercased, as Node normalises it), `password_hash` (bcrypt), `role` (`admin` / `superadmin`), `deleted_at`, the standard columns |
| `core_refresh_tokens` | `user_id` unique, `token_hash` (SHA-256; Node stores the raw token, but the behaviour is the same), `expires_at` |
| `core_password_otps` | `user_id`, `otp_hash`, `expires_at`, `attempts`, `used_at` |

Changes to `core_admins` go through the change-history service, like everything else. Passwords and OTPs are never
recorded or logged.

### 4.4 CLI (`uv run pyservices admins …`)

- `create`: a new admin or superadmin, with a temporary password. The first superadmin is confirmed in
  `core_superadmins`.
- `set-password`, `delete`, `list`.
- `import-node`: copies rows from Node's `Admins` table **with their `userId` and bcrypt hash**, so people keep their
  password. Our database user can read only six columns of `Admins` and not `password`. So either the import runs
  once with a temporary grant, or it reads an export file of those rows. The same in reverse (`export-node`) makes
  the way back possible.

### 4.5 Extras beyond Node, which don't change the contract

- **Lockout:** after 10 failed logins in 15 minutes, further logins for that email get the **same** 403 message for
  15 minutes.
- **Login rate limit** on the `/user/login` path in Apache.
- **OTP:** 10 minutes, 5 attempts, sent by email through our existing mailer.

### 4.6 Rules this changes (decision `B104` in `docs/decisions.md`)

These recorded rules are lifted **only for the `/user/*` and `/auth/refresh-token` endpoints**:

1. "Auth is the Bearer header only, never cookies": the refresh token is a cookie, as in Node.
2. "Plain JSON, no body encryption": `data` is encrypted, as in Node.
3. "Never read or write Node's database, except the login lookup": unchanged in `node` mode. `import-node` is a manual,
   one-off command, not part of the app.

The PRD (`prd-api.md`, a new §3.x "Node-compatible login") and `README.md` get the endpoint contract and the settings.

### 4.7 Tests

- Every response in §4.1, byte for byte: status, body and cookie attributes.
- crypto-js compatibility: decrypt crypto-js output, and encrypt something crypto-js can decrypt (fixed vectors in
  the tests).
- JWTs we issue pass Node's checks, and Node-shaped JWTs pass ours.
- bcrypt hashes made by Node's `bcrypt` (`$2b$10$…`) verify.
- `node` ↔ `local`: the same user ID keeps superadmin status, permissions and history.
- Lockout and the OTP rules.

## 5. Part C: hosting

- **One domain for the UI and the API (same origin):** the UI's static build at `/`, PyServices at `/api/v1`. The
  refresh cookie is then first-party and no CORS is needed. The domain name is the user's choice (DNS and
  certificate through IT).
- New Apache site file, and `VITE_*` values for the production build, in `PyServices/deploy/`.
- The current live setup (simplyfly.tychons.com and simplyfly-py.tychons.com) is not touched.

## 6. Order and effort

| Step | Work | Effort | Result |
|---|---|---|---|
| 1 | Set up `airport-onboarding-ui`, copy the files in §3.2, write §3.3 | 1–2 days | Standalone app running in **mode B** |
| 2 | `core/node_crypto.py` and its compatibility tests | 0.5 day | Encrypted `data` matches crypto-js |
| 3 | Migration `0009`, `LocalAdminDirectory`, `AUTH_SOURCE` | 1 day | PyServices knows its own admins |
| 4 | Login, refresh, profile and logout endpoints, cookie, lockout | 1.5 days | **Mode A** login works |
| 5 | Forgot password (OTP by email) | 1 day | Password reset works |
| 6 | CLI `admins …` including `import-node` / `export-node` | 0.5–1 day | Accounts can be created and moved |
| 7 | Decision B104, PRD and README updates | 0.5 day | Documented |
| 8 | Apache site and production build | 0.5 day plus IT | Online on its own domain |

About **1.5 weeks** in total. Step 1 can start straight away.

## 7. Not in this plan

- The third-party organisations section and the forwarding limit of 5 (the Thursday items). They are built in
  PyServices and the module as usual, and appear in both UIs.
- Supporting more countries (one deployment per country later, if needed).
- Login for anyone other than onboarding admins (Node's customer accounts are not copied).

## 8. Points still open (ours to decide)

1. The domain or subdomain for the standalone app.
2. How `import-node` reads the password hashes: a one-off database grant, or an export file of those rows.
3. Whether people keep their simplyfly.aero passwords (import) or get new accounts (CLI `create`).
