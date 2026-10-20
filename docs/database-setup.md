# Database setup: what you need on a fresh clone

Follow this top to bottom on every new machine or instance. The details behind each step are in `README.md`
("Database (MySQL)").

## 1. The picture

There are **three PyServices databases**. Node's database is a fourth, and PyServices only reads six columns from it.

| Database | What it is | Who uses it |
|---|---|---|
| `pyservices` | The real PyServices data | The app (uvicorn) and Alembic |
| `pyservices_test` | A throwaway copy. Every `uv run pytest` wipes and rebuilds it | Tests only (local machines) |
| `pyservices_test_node` | A fake Node `Admins` table, so tests never touch Node | Tests only (local machines) |
| `simplyfly` (Node's) | Node's own database. PyServices reads `Admins` (6 columns) for logins | The app, read-only |

There are **three MySQL logins**, one per job:

| `.env` key | Logs in as | Used by | Allowed to |
|---|---|---|---|
| `DATABASE_URL` | `pyservices_app` | The app, on every request | Read and write rows in `pyservices`, read 6 columns of Node's `Admins`. Cannot create or drop tables |
| `MIGRATION_DATABASE_URL` | `root` (an administrator) | `uv run alembic upgrade head` only | Create and change tables and triggers |
| `TEST_DATABASE_URL` | `pyservices_test` | `uv run pytest` only | Anything, but only in the two test databases |

The app and Alembic point at the same database but use different logins on purpose. The app never gets the right
to drop tables. Only Alembic, which you run by hand, uses root.

## 2. Create the databases and logins (once per MySQL server, as root)

Open MySQL Workbench or `mysql -u root -p`. On Windows, if `mysql` isn't on the PATH, run
`& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p` in PowerShell. Choose the two passwords
here; you'll put them into `.env` in step 3.

```sql
-- The real database and the app login (data only, no table changes).
CREATE DATABASE IF NOT EXISTS pyservices CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER IF NOT EXISTS 'pyservices_app'@'localhost' IDENTIFIED BY '<app password>';
GRANT SELECT, INSERT, UPDATE, DELETE ON pyservices.* TO 'pyservices_app'@'localhost';

-- Logins: six columns of Node's Admins table, read-only. Use Node's database name (its DB_NAME).
GRANT SELECT (userId, firstName, lastName, email, role, deletedAt) ON `simplyfly`.`Admins` TO 'pyservices_app'@'localhost';

-- Test databases and the test login (local machines only, NEVER on a server).
CREATE DATABASE IF NOT EXISTS pyservices_test      CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS pyservices_test_node CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER IF NOT EXISTS 'pyservices_test'@'localhost' IDENTIFIED BY '<test password>';
GRANT ALL PRIVILEGES ON pyservices_test.*      TO 'pyservices_test'@'localhost';
GRANT ALL PRIVILEGES ON pyservices_test_node.* TO 'pyservices_test'@'localhost';
GRANT SUPER ON *.* TO 'pyservices_test'@'localhost';  -- tests recreate the history triggers

-- Check.
SHOW GRANTS FOR 'pyservices_app'@'localhost';
SHOW GRANTS FOR 'pyservices_test'@'localhost';
```

These grants only give access. They do **not** create any PyServices tables; step 4 does that.

## 3. Fill in `.env` (next to `pyproject.toml`)

Copy `.env.example` to `.env` and set at least these keys:

```
DATABASE_URL=mysql+pymysql://pyservices_app:<app password>@127.0.0.1:3306/pyservices?charset=utf8mb4
MIGRATION_DATABASE_URL=mysql+pymysql://root:<root password>@127.0.0.1:3306/pyservices?charset=utf8mb4
TEST_DATABASE_URL=mysql+pymysql://pyservices_test:<test password>@127.0.0.1:3306/pyservices_test?charset=utf8mb4
TEST_NODE_DB_NAME=pyservices_test_node
NODE_DB_NAME=simplyfly
ACCESS_TOKEN_SECRET=<same value as ACCESS_TOKEN_SECRET in Node's Backend/.env>
ENCRYPTION_KEYS=<see below>
HMAC_KEYS=<see below>
```

- **Passwords in URLs:** the characters `@ : / ? # %` must be URL-encoded (`@` becomes `%40`). In the SQL of step 2
  you write them as they are.
- **`NODE_DB_NAME`:** the grant in step 2 lets the app read Node's table, and this key tells it which database to
  look in. Without it, every logged-in request returns 500 (`ConfigMissing: NODE_DB_NAME`).
- **`ENCRYPTION_KEYS` and `HMAC_KEYS`:** generate them once per instance with the commands in `.env.example`.
  - Bank details, sensitive history values and stored files in the database are encrypted with these keys.
  - **Losing them makes that data unreadable for good.** Back them up in two safe places and never commit them.
  - A copy of the database is useless without the same keys.

## 4. Create the tables (Alembic)

```
uv run alembic upgrade head
```

This creates 28 tables and 6 history triggers in `pyservices`, using `MIGRATION_DATABASE_URL` (root). Run it:

- once on a fresh instance;
- again whenever you pull code that adds a file under `migrations/versions/`. Running it when nothing is new is
  harmless.

You don't run it for the test database: `uv run pytest` builds `pyservices_test` itself on every run.

## 5. Check it works

```
uv run pytest                                                        # all green; database tests not skipped
uv run uvicorn pyservices.main:create_app --factory --reload --port 8080
```

At start-up, the log must **not** show `node_admins_schema_unreadable`. Then:

- `GET /api/v1/health` reports `database` and `nodeAdmins` as ok. `worker` stays failing until the worker
  process exists (milestone MS4), so a 503 caused only by `worker` is expected for now.
- `GET /api/v1/me` with a Node access token of a live admin returns your name and permissions.

## 6. Day to day

| You want to… | Run | Uses |
|---|---|---|
| Start the API | `uv run uvicorn pyservices.main:create_app --factory --reload --port 8080` | `DATABASE_URL` |
| Run the tests | `uv run pytest` | `TEST_DATABASE_URL` (wiped every run) |
| Apply new migrations after a pull | `uv run alembic upgrade head` | `MIGRATION_DATABASE_URL` |
| Make yourself superadmin in PyServices | `uv run pyservices superadmins confirm <your Node userId> --reason "…"` (needs Node role `superadmin`) | `DATABASE_URL` |

## 7. On a server (not your machine)

- Do step 2 **without** the test part. Use the production Node database name, the host the app connects from
  instead of `localhost`, and strong passwords.
- The server's `.env` holds `DATABASE_URL` (the app login) and **no** `MIGRATION_DATABASE_URL`, `TEST_DATABASE_URL`
  or root password.
- The database administrator runs the migration before each new release starts:
  `uv run alembic -x url="mysql+pymysql://<admin>:<password>@<host>:3306/pyservices?charset=utf8mb4" upgrade head`

## 8. Errors you may see

| Error | Cause | Fix |
|---|---|---|
| `ConfigMissing: NODE_DB_NAME` (500 on `/me`, `node_admins_schema_unreadable` at start-up) | `NODE_DB_NAME` not in `.env` | Add `NODE_DB_NAME=simplyfly` (Node's database name) and restart |
| `ConfigMissing: MIGRATION_DATABASE_URL` from Alembic | Key not in `.env` | Add it (step 3), or pass `-x url="…"` |
| `ConfigMissing: DATABASE_URL` | Key not in `.env` | Add it (step 3) |
| Health `worker` fails with `ProgrammingError` | Tables don't exist yet | `uv run alembic upgrade head` |
| Health `worker` fails, but tables exist | No worker process yet (MS4) | Expected for now |
| Health `nodeAdmins` fails / every login is 403 | Missing grant on Node's `Admins`, or wrong `NODE_DB_NAME` | Step 2 grant; check the name with ``SHOW TABLES FROM `simplyfly` LIKE 'admins';`` |
| `Access denied for user …` | Wrong password in the URL, or a special character not URL-encoded | Fix the URL; `ALTER USER … IDENTIFIED BY '…'` resets a password |
| Alembic: "table already exists" | A previous migration stopped part-way | README, "If a migration stopped part-way" |
| Database tests all skipped | `TEST_DATABASE_URL` empty | Fill it in (step 3) |
| `401 {"error":"expired token"}` | The Node access token expired | Log in to Node again |
