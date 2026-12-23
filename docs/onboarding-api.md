# PyServices — Onboarding API

Status: **design complete (all groups), not yet built** · Updated: 2026-10-05

> **For building, use [`prd-api.md`](prd-api.md) (v2)** — the full contract (every field, error, side effect and the
> worker algorithms). This document is the design summary; where they differ, the PRD wins.

Decisions behind this document are in [`decisions.md`](decisions.md) (section 9, API); tables are in
[`onboarding-data-model.md`](onboarding-data-model.md).

---

## 1. Conventions

| Topic | Rule |
|---|---|
| Base path | `/api/v1`. Module endpoints under `/api/v1/onboarding/…`; only `/api/v1/health` and `/api/v1/me` are global. nginx routes exactly `/api/v1/` to PyServices. |
| Auth | `Authorization: Bearer <Node access token>` (never cookies). Missing or invalid → `403`; expired → `401 {"error":"expired token"}`. Only `Admins` rows with role `admin` / `superadmin`. |
| JSON | camelCase field names and query parameters; identifier values (setting and permission keys) keep their own form. Plain JSON — no envelope, no body encryption. |
| Ids and times | UUID strings. Times ISO 8601 UTC with `Z`. Date-only values `YYYY-MM-DD`, meaning that date in Asia/Kolkata. "Today" / "this month" are Asia/Kolkata. |
| Lists | `page` (from 1) and `limit` (1–100, default 50). Response `{items, total, page, limit, totalPages}`. Sort with `sort=<field>` or `sort=-<field>`. Multi-value filters are comma lists. |
| Errors | `{"error": "…", "message": "…", "code"?: "…", "details"?: […], "requestId"?: "…"}`; `error` and `message` hold the same text. Validation `details`: `[{"field": "icaoCode", "message": "…"}]` (camelCase field paths). |
| Status codes | 200 · 201 created · 202 queued (worker does the work) · 400 bad input · 401 expired token · 403 not allowed · 404 not found · 409 conflict (stale `lockVersion`, wrong state, duplicate) · 413 file too large · 422 validation · 429 rate limit (public form, nginx) · 503 health check failing |
| Edits | Every edit sends the `lockVersion` it read; stale → 409 `code: "stale"`. Where a reason is needed it is `reason` in the body. |
| Actions | State changes are `POST …/{id}/<action>` (`delete`, `restore`, `confirm`, …), each with its own permission check and history entry. |
| Slow work | No SMTP, IMAP, bank provider or AI call inside a request: the API queues a row and returns 202 with its id. |
| Users | `createdBy` / `updatedBy` / similar are `{"userId": "…", "name": "…"}`, names looked up from Node's `Admins` through the granted columns (cached); `null` = done by the system. |
| Transport | **HTTPS only** for every call (TLS 1.2+, HSTS, HTTP redirected); nginx → uvicorn over localhost or TLS. Sensitive data never in URLs (query strings, paths other than ids) or logs. No extra encryption layer on top of HTTPS (A29). |
| Headers | If the frontend ends up on another domain, CORS exposes `X-Request-ID` and `X-Export-Password` (`Access-Control-Expose-Headers`). Every response carries `X-Request-ID`. Identity, permission and bank responses send `Cache-Control: no-store`. |
| Docs | OpenAPI / Swagger only in development. |

---

## 2. Group 1 — Platform

### `GET /api/v1/health`

No login. 200 when every check passes, otherwise 503. Only `ok` / `fail` per check — no error text (public).

```json
{ "status": "ok", "version": "0.4.0", "checks": { "database": "ok", "nodeAdmins": "ok", "worker": "ok" } }
```

- `database`: a trivial query on the PyServices database.
- `nodeAdmins`: the 6 granted `Admins` columns are readable (Node changes its schema with `sequelize.sync()`).
- `worker`: the scheduler has a `succeeded` run in `core_job_runs` within the last 15 minutes.

### `GET /api/v1/me`

Any admin. **Identity only** — no permissions, no settings. `Cache-Control: no-store`.

```json
{
  "userId": "…", "firstName": "Asha", "lastName": "R", "email": "…",
  "role": "admin", "nodeRole": "superadmin", "superadminConfirmed": false
}
```

- `role` is the role PyServices applies; `nodeRole` is the role in Node. A Node superadmin without an active
  `core_superadmins` row has `role: "admin"`, `superadminConfirmed: false` (the screen can say "ask a confirmed
  superadmin").

### `GET /api/v1/onboarding/my-permissions`

Any admin. What the current user may do in this module; the frontend uses it to show or hide buttons.
`Cache-Control: no-store`.

```json
{
  "permissions": ["view", "history.view", "answers.review", "replies.match", "reminders.send", "bank_notices.approve"],
  "superadminCapabilities": []
}
```

- `permissions`: catalogue keys without the `onboarding.` prefix (superadmin: all of them).
- `superadminCapabilities`: for confirmed superadmins only — `permissions.manage`, `superadmins.manage`,
  `bank.export_full`, `jobs.run`. They are not catalogue permissions and can never be granted to admins.

### `GET /api/v1/onboarding/meta`

`view`. Fixed option lists that are **not settings values** (settings values are only in the settings endpoint, group 13). Each option has a `value` and a display `label`.

```json
{
  "questionnaireVersion": "v3",
  "questions": [ { "section": "1", "key": "ppr_mandatory", "number": "1.4", "label": "…", "answerType": "yes_no" } ],
  "operatorTypes": [ { "value": "aai", "label": "AAI" }, { "value": "private", "label": "Private" } ],
  "designations": [ { "value": "apd", "label": "Airport Director (APD)" } ],
  "mailRoles": [ { "value": "to", "label": "To" }, { "value": "cc", "label": "CC" }, { "value": "none", "label": "Not included" } ],
  "answerStatuses": [ { "value": "awaiting_answer", "label": "Awaiting answer" } ],
  "mailingStates": [ { "value": "scheduled", "label": "Scheduled" } ]
}
```

(Lists shortened here; the endpoint returns every value.)

---

## 3. Group 2 — Dashboard

### `GET /api/v1/onboarding/dashboard`

`view`. Computed live. A block the user has no permission for is **left out** (not shown as zero).

```json
{
  "generatedAt": "2026-10-05T06:12:00Z",
  "mailing": {
    "enabled": true,
    "today": { "date": "2026-10-05", "addressesSent": 42, "dailyLimit": 150 },
    "windowOpen": true, "nextWindowAt": null,
    "queued": 3, "unknown": 0, "failedLast7Days": 1, "bouncedRecipients": 2, "pausedAirports": 4
  },
  "airports": {
    "total": 203,
    "byAnswerStatus": { "neverAsked": 150, "awaitingAnswer": 40, "inReview": 5, "upToDate": 3, "noResponse": 2, "notContactable": 3 }
  },
  "review": { "needsReview": 5, "oldestSubmittedAt": "…", "bankWarnings": 2, "bankNoticesAwaitingApproval": 1 },
  "replies": { "unmatched": 2 },
  "inbox": { "lastCheckAt": "…", "lastSuccessAt": "…", "consecutiveFailures": 0 },
  "jobs": [ { "job": "scheduler", "lastRunAt": "…", "lastStatus": "succeeded" } ],
  "aiSpend": { "month": "2026-10", "spentUsd": 1.23, "spentInr": 108.24, "budgetUsd": 10 },
  "bankValidationSpend": { "month": "2026-10", "spentInr": 0, "budgetInr": 0 }
}
```

| Block | Needs |
|---|---|
| everything not listed below | `view` |
| `aiSpend` | `ai_spend.view` |
| `bankValidationSpend` | `bank.validate` |
| `jobs` | confirmed superadmin |

`today`, `month` and `windowOpen` are computed in `mailing.timezone` (Asia/Kolkata).

---

## 4. Group 3 — Airports

### Calculated statuses

Not stored; calculated per airport, used for filters and display. The first matching rule wins.

| `answerStatus` | Rule |
|---|---|
| `not_contactable` | `email_contactable = false` |
| `in_review` | an answer set of the airport is `needs_review` |
| `awaiting_answer` | the open cycle is `awaiting_answer` |
| `up_to_date` | a current (confirmed) answer set and no open cycle |
| `no_response` | the latest cycle is `no_response` |
| `never_asked` | otherwise |

| `mailingState` | Rule |
|---|---|
| `deleted` | `deleted_at` set |
| `inactive` | `is_active = false` |
| `not_contactable` | `email_contactable = false` |
| `off` | `auto_mailing_enabled = false` |
| `paused` | `paused_until` in the future |
| `no_recipient` | no **usable** `to` recipient (live, not `do_not_contact`, role `to`, no uncleared bounce — group 4) |
| `scheduled` | `next_send_due_at` set (with `nextSendKind`) |
| `idle` | otherwise |

The global switch (`mailing.enabled`) is not part of `mailingState`; screens show it as a banner.

### Endpoints

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/airports` | `view` | List |
| `GET /onboarding/airports/facets` | `view` | Counts for the filter dropdowns |
| `GET /onboarding/airports/{id}` | `view` | One airport in full |
| `POST /onboarding/airports` | `airports.edit` | Add an airport |
| `PATCH /onboarding/airports/{id}` | `airports.edit` | Edit |
| `POST /onboarding/airports/{id}/delete` | `records.delete` | Soft delete |
| `POST /onboarding/airports/{id}/restore` | `records.delete` | Restore |

### `GET /onboarding/airports`

| Query | Meaning |
|---|---|
| `q` | Contains-search over ICAO, IATA, name and city |
| `icaoCode` | Exact ICAO |
| `state`, `operatorType`, `answerStatus`, `mailingState` | Comma lists |
| `isActive`, `emailContactable` | `true` / `false` |
| `deleted` | `exclude` (default) · `only` (needs `records.delete`) |
| `sort` | `icaoCode` (default) · `name` · `state` · `lastConfirmedAt` · `nextSendDueAt`; `-` for descending |
| `page`, `limit` | Paging |

Item:

```json
{
  "id": "…", "icaoCode": "VOMM", "iataCode": "MAA", "name": "Chennai International", "city": "Chennai",
  "state": "Tamil Nadu", "operatorType": "aai", "operatorName": "AAI", "isActive": true, "emailContactable": true,
  "answerStatus": "awaiting_answer", "lastConfirmedAt": null,
  "mailing": { "state": "scheduled", "nextSendDueAt": "…", "nextSendKind": "reminder", "pausedUntil": null },
  "recipients": { "to": 1, "cc": 1, "bounced": 0 },
  "deletedAt": null
}
```

### `GET /onboarding/airports/facets`

Same filters as the list (except paging and sort); returns counts per `state`, `operatorType`, `answerStatus` and
`mailingState`, so dropdowns show only values that exist.

### `GET /onboarding/airports/{id}`

Every airport column, plus:

```json
{
  "lockVersion": 3,
  "mailing": { "state": "scheduled", "autoMailingEnabled": true, "intervalDaysOverride": null, "pausedUntil": null,
               "pauseReason": null, "pauseSource": null, "nextSendDueAt": "…", "nextSendKind": "reminder",
               "lastSentAt": "…", "lockVersion": 2 },
  "currentAnswerSet": { "id": "…", "versionNumber": 2, "confirmedAt": "…" },
  "openCycle": { "id": "…", "cycleNumber": 3, "purpose": "revalidation", "status": "awaiting_answer",
                 "startedAt": "…", "remindersSent": 1 },
  "recipients": { "to": 1, "cc": 1, "bounced": 0 },
  "createdAt": "…", "createdBy": null, "updatedAt": "…", "updatedBy": { "userId": "…", "name": "Asha R" },
  "deletedAt": null, "deletedBy": null
}
```

Deleted airports are returned only to users with `records.delete`; otherwise 404.

### `POST /onboarding/airports`

```json
{
  "icaoCode": "VOXX", "iataCode": null, "name": "…", "operatorName": "…", "operatorType": "state_govt",
  "state": "…", "city": "…", "atcSatcoApplicable": null, "emailContactable": true, "notContactableReason": null,
  "isActive": true,
  "recipients": [ { "name": "…", "designation": "apd", "email": "apd@example.org", "phone": null, "mailRole": "to" } ],
  "mailing": { "autoMailingEnabled": false }
}
```

- ICAO and IATA are trimmed and uppercased before validation (`vomm` → `VOMM`); the database stays strict.
- `atcSatcoApplicable` omitted or `null` → the default from `operatorType`.
- `recipients` is optional, so the airport has addresses before its first email.
- `mailing` is optional and needs `airport_mailing.edit`. Without it, automatic mailing is on when there is a
  usable `to` recipient, and the scheduler sends the first email right away (decision M4).
- Airport, mailing row and recipients are created in **one change set**.
- 409 `code: "icao_exists"` when a live airport has the ICAO; 409 `code: "airport_deleted"` with
  `details: {"airportId": "…"}` when a deleted one has it — the screen offers **Restore** instead.
  409 `code: "iata_exists"` for a duplicate IATA.
- 201 with the full airport (as `GET /{id}`) and a `Location` header.

### `PATCH /onboarding/airports/{id}`

Body: `lockVersion` (required), any editable fields, optional `reason`.

- **ICAO cannot be changed** (it is the airport's unique identity). A wrong ICAO is fixed by deleting the airport
  and adding it again.
- **IATA can be filled in once while it is empty** (52 airports have none); after that it cannot be changed.
- Editable: `name`, `operatorName`, `operatorType`, `state`, `city`, `atcSatcoApplicable`, `emailContactable`,
  `notContactableReason` (required when `emailContactable` is false), `isActive`.
- Mailing fields are not edited here (group 5).
- 409 `stale` on an old `lockVersion`. Returns the full airport.

### `POST /onboarding/airports/{id}/delete`

Body: `{ "lockVersion": 3, "reason": "…" }` (reason required).

- 409 `code: "email_sending"` while one of the airport's emails is `sending`.
- The open cycle becomes `cancelled` with `cancel_reason = "airport deleted"`, whatever its status (the "only while
  `awaiting_answer`" rule applies to the admin's cancel action, not to deletion).
- Answer sets still `needs_review` are rejected by the system ("airport deleted"); bank validation emails still
  `awaiting_approval` become `discarded` ("airport deleted").
- The airport's `queued` emails become `failed` with `last_error = "withdrawn: airport deleted"` (`failed` is final;
  the sender only retries rows that are still `queued`).
- Recipients are kept and hidden with the airport.
- All of it is one change set. Returns the airport (with `deletedAt`).

### `POST /onboarding/airports/{id}/restore`

Body: `{ "lockVersion": 4, "reason": "…" }` (reason required).

- The airport comes back with **mailing paused until resumed**: `pause_code = "restored"`, `paused_until = NULL`,
  `pause_source = "system"`, `pause_reason` = the reason text. An admin with `airport_mailing.edit` resumes it (group 5).
- One change set. Returns the full airport.

---

## 5. Group 4 — Recipients

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/airports/{id}/recipients` | `view` | The airport's recipients; `deleted=include` also shows removed ones (needs `records.delete`) |
| `POST /onboarding/airports/{id}/recipients` | `airports.edit` | Add a recipient |
| `PATCH /onboarding/recipients/{id}` | `airports.edit` | Edit name, designation, phone |
| `POST /onboarding/recipients/{id}/mail-role` | `airport_mailing.edit` | Set To / CC / not included |
| `POST /onboarding/recipients/{id}/do-not-contact` | `airport_mailing.edit` | Switch do-not-contact on or off |
| `POST /onboarding/recipients/{id}/clear-bounce` | `airport_mailing.edit` | Mark a bounced address as working again |
| `POST /onboarding/recipients/{id}/delete` | `records.delete` | Soft delete |

Recipient:

```json
{
  "id": "…", "airportId": "…", "name": "R. Kumar", "designation": "apd", "designationOther": null,
  "email": "apd@example.org", "phone": null, "mailRole": "to",
  "doNotContact": false, "doNotContactReason": null,
  "bounce": { "bouncedAt": null, "reason": null, "count": 0 },
  "usable": true, "source": "excel_import", "lockVersion": 1, "deletedAt": null
}
```

`usable` (calculated) = live, not `doNotContact`, `mailRole` not `none`, and no uncleared bounce.

### `POST /onboarding/airports/{id}/recipients`

```json
{ "name": "…", "designation": "terminal_manager", "designationOther": null, "email": "tm@example.org",
  "phone": null, "mailRole": "cc" }
```

- `mailRole` is optional; setting it needs `airport_mailing.edit`. Default: `apd` → `to`, others → `cc`.
- `designationOther` is required when `designation` is `other`.
- 409 `code: "recipient_exists"` if the address is already live on this airport (compared lowercased and trimmed).
- If the address is also live on another airport, the recipient is still created and the response adds
  `"warnings": [{"code": "email_used_by_other_airport", "icaoCodes": ["VOXX"]}]` (one person may run two
  airports, but it weakens matching replies by sender).
- 201 with the recipient.

### `PATCH /onboarding/recipients/{id}`

Body: `lockVersion`, any of `name`, `designation`, `designationOther`, `phone`, optional `reason`.
**The email address cannot be changed**: a corrected address is a new recipient, and the old one is deleted or set
to `none`. This keeps "who received which email" exact (same rule as the Excel import).

### `POST /onboarding/recipients/{id}/mail-role`

`{ "mailRole": "to" | "cc" | "none", "lockVersion": 1, "reason": "…" }` (reason optional).

### `POST /onboarding/recipients/{id}/do-not-contact`

`{ "doNotContact": true, "reason": "…", "lockVersion": 1 }` — reason required when switching on.

### `POST /onboarding/recipients/{id}/clear-bounce`

`{ "reason": "…", "lockVersion": 1 }` — clears `bouncedAt` / `bounceReason`; `bounceCount` is kept.

### `POST /onboarding/recipients/{id}/delete`

`{ "reason": "…", "lockVersion": 1 }`. Soft delete; the same address can later be added again as a new recipient.

### Rules for every recipient change

- Each change is one change set in the history.
- **No usable `to` left:** the airport is paused by the system (`pause_source = "system"`,
  `pause_code = "no_to_recipient"`, until resumed), or — if `bounce.no_to_action = use_cc` — CC recipients are used
  as To.
- **A usable `to` again:** a pause with `pause_code = "no_to_recipient"` is lifted
  automatically. Other pauses ("restored", admin pauses) are never lifted automatically.
- Addresses are resolved **when the sender takes the email** (that is when `onboarding_email_recipients` rows are
  written), so a change made while an email is queued applies to it.

---

## 6. Group 5 — Airport mailing

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/airports/{id}/mailing` | `view` | Mailing settings, state and blockers |
| `PATCH /onboarding/airports/{id}/mailing` | `airport_mailing.edit` | Automatic mailing on/off, interval override |
| `POST /onboarding/airports/{id}/mailing/pause` | `airport_mailing.edit` | Pause |
| `POST /onboarding/airports/{id}/mailing/resume` | `airport_mailing.edit` | Resume |
| `GET /onboarding/airports/{id}/cycles` | `view` | Cycles, newest first |
| `GET /onboarding/cycles/{id}` | `view` | One cycle with its emails |
| `POST /onboarding/airports/{id}/cycles` | `airport_mailing.edit` | **Start a new cycle now** |
| `POST /onboarding/cycles/{id}/cancel` | `airport_mailing.edit` | Cancel the open cycle |
| `POST /onboarding/airports/{id}/send-reminder` | `reminders.send` | Send a reminder now |

### `GET /onboarding/airports/{id}/mailing`

```json
{
  "autoMailingEnabled": true, "intervalDaysOverride": null, "effectiveIntervalDays": 60,
  "pausedUntil": null, "pauseReason": null, "pauseSource": null,
  "nextSendDueAt": "…", "nextSendKind": "reminder", "lastSentAt": "…",
  "state": "scheduled",
  "blockers": [ { "code": "outside_window", "until": "2026-10-06T04:30:00Z" } ],
  "lockVersion": 2
}
```

`blockers` says why nothing goes out right now: `mailing_disabled` (global switch) · `inactive` · `not_contactable` ·
`auto_off` · `paused` · `no_to_recipient` · `outside_window` · `blackout_date` · `daily_limit_reached` ·
`max_reminders_reached`. Empty when the next send can go out as soon as it is due.

### `PATCH /onboarding/airports/{id}/mailing`

`{ "autoMailingEnabled": true, "intervalDaysOverride": null, "lockVersion": 2, "reason": "…" }` — `intervalDaysOverride`
`null` = global default, otherwise 1–730. `next_send_due_at` is recalculated. Switching automatic mailing on for an
airport that was never asked makes the first email due now (decision M4).

### `POST /onboarding/airports/{id}/mailing/pause`

`{ "until": "2026-11-01" | null, "reason": "…", "lockVersion": 2 }` — resumes at 00:00 Asia/Kolkata on `until`;
`null` = until resumed (`paused_until = NULL`). `pause_code = "admin"`, `pause_source = "admin"`; the reason goes to
`pause_reason`.

### `POST /onboarding/airports/{id}/mailing/resume`

`{ "lockVersion": 3, "reason": "…" }` (reason optional). Clears the pause (any source). A send that fell due during
the pause becomes due now (the sending window still applies).

### `GET /onboarding/airports/{id}/cycles` and `GET /onboarding/cycles/{id}`

Cycle: `id`, `cycleNumber`, `purpose`, `status`, `startedAt`, `closedAt`, `remindersSent`, `lastReminderAt`,
`closingAnswerSetId`, `cancelReason`, `emailCount`, `lockVersion`. The single-cycle response adds its emails
(list items as in group 6).

### `POST /onboarding/airports/{id}/cycles` — start a new cycle now

`{ "reason": "…" }` (required). For one airport only — never a batch.

- Creates a cycle (`first_request` if the airport was never asked, otherwise `revalidation`) and queues its request
  email, which the sender sends right away, **ignoring the sending window** but counting towards the daily limit
  (same treatment as a manual reminder, M7).
- Allowed even when the airport's automatic mailing is off; automatic reminders in that cycle still follow
  `autoMailingEnabled`.
- 409 when: an open cycle exists (`cycle_open`); the airport is deleted, inactive or not contactable
  (`not_mailable`); it is paused (`paused` — resume first); no usable `to` (`no_to_recipient`); the global switch is
  off (`mailing_disabled`); the daily limit is reached (`daily_limit`).
- 202 `{ "cycleId": "…", "emailId": "…" }`.

### `POST /onboarding/cycles/{id}/cancel`

`{ "reason": "…", "lockVersion": 1 }` (reason required).

- Only while the cycle is `awaiting_answer`; otherwise 409 `wrong_state` (an answer set waiting for review must be
  reviewed first).
- Queued emails of the cycle become `failed` with `last_error = "withdrawn: cycle cancelled"` (refused with 409
  `email_sending` while one is `sending`).
- The next automatic cycle starts one interval after the cancel date; "start a new cycle now" can start one sooner.

### `POST /onboarding/airports/{id}/send-reminder`

`{ "reason": "…" }` (optional). Queues a reminder in the open cycle; the sender sends it right away, ignoring the
window, counting towards `reminders.max_per_cycle` and the daily limit (M7). 202 `{ "emailId": "…" }`.

409 codes: `no_open_cycle` (no cycle `awaiting_answer`) · `max_reminders` · `daily_limit` · `mailing_disabled` ·
`paused` · `no_to_recipient` · `already_queued` (a reminder of this cycle is already `queued` or `sending`; also stops
double clicks).

---

## 7. Group 6 — Emails

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/emails` | `view` | List |
| `GET /onboarding/emails/{id}` | `view` | One email in full |
| `GET /onboarding/emails/{id}/preview` | `view` | Re-rendered email |
| `POST /onboarding/emails/{id}/mark-sent` | `airport_mailing.edit` | Resolve an `unknown` email as sent |
| `POST /onboarding/emails/{id}/requeue` | `airport_mailing.edit` | Queue an `unknown` or `failed` email again |

Approving and discarding bank validation notices are in group 8.

### `GET /onboarding/emails`

| Query | Meaning |
|---|---|
| `airportId`, `cycleId` | Exact |
| `kind`, `status`, `triggeredBy` | Comma lists |
| `hasBounces` | `true` / `false` |
| `sentFrom`, `sentTo` | `YYYY-MM-DD` (Asia/Kolkata), inclusive |
| `sort` | `-createdAt` (default) · `createdAt` · `sentAt` · `-sentAt` |
| `page`, `limit` | Paging |

Item:

```json
{
  "id": "…", "airport": { "id": "…", "icaoCode": "VOMM", "name": "…" },
  "cycleId": "…", "kind": "reminder", "sequenceInCycle": 2, "status": "sent", "subject": "…",
  "templateKey": "reply", "templateVersion": "1",
  "triggeredBy": { "type": "admin", "user": { "userId": "…", "name": "Asha R" } },
  "queuedAt": "…", "sentAt": "…", "failedAt": null, "attemptCount": 1,
  "recipients": { "to": 1, "cc": 1, "bounced": 0 }
}
```

### `GET /onboarding/emails/{id}`

The list item plus: `recipients` (each `role`, `emailAddress`, `recipientId`, `bouncedAt`, `bounceReason`),
`answerSetId` (notices), `approvedBy` / `approvedAt`, `discardedBy` / `discardedAt` / `discardReason`, `messageId`,
`linkExpiresAt`, `sendingStartedAt`, `lastError`, `htmlSizeBytes`, `settingsSnapshot`, `lockVersion`.

### `GET /onboarding/emails/{id}/preview`

Re-renders `template_key` + `template_version` + `render_context`; tokens and the `+onb-` address appear as `••••`,
bank notices show the account masked. `Content-Type: text/html; charset=utf-8` with
`Content-Security-Policy: sandbox; default-src 'none'; img-src data: https:; style-src 'unsafe-inline'`.
`?format=text` returns the plain-text part.

### `POST /onboarding/emails/{id}/mark-sent`

`{ "reason": "…", "lockVersion": 1 }` — only for `unknown` (after someone checked Gmail's Sent folder); 409
`wrong_state` otherwise.

### `POST /onboarding/emails/{id}/requeue`

`{ "reason": "…", "lockVersion": 1 }` — for `unknown` or `failed`; back to `queued`, through the sending window and
limits again. 409 `wrong_state` for other statuses, `not_mailable` when the airport is deleted or the cycle is no
longer open (for request and reminder emails). 202 `{ "emailId": "…" }`.

---

## 8. Group 7 — Answers and review

### Shape of answers

Answers are a **list keyed by question** (not one JSON field per database column), so question keys keep their own
form and each answer carries its parse source and confidence:

```json
{
  "answers": [ { "questionKey": "ppr_mandatory", "value": true, "source": "rules", "confidence": "high" } ],
  "contacts": [ { "category": "gha", "position": 1, "organizationName": "…", "contactPerson": "…",
                  "email": "…", "phone": "…" } ],
  "bankAccounts": [ "masked, see group 8" ],
  "extraAnswers": { }
}
```

The question catalogue (sections, keys, labels, answer types, from `questions.py`) is returned by
`GET /onboarding/meta` as `questions`; screens render answer sets from it, so a new question needs no frontend change.

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/answer-sets` | `view` | Review queue and search |
| `GET /onboarding/answer-sets/{id}` | `view` | One set, with the comparison |
| `PATCH /onboarding/answer-sets/{id}` | `answers.review` (+ `bank.reveal` for bank fields) | Corrections during review |
| `POST /onboarding/answer-sets/{id}/confirm` | `answers.review` | Confirm |
| `POST /onboarding/answer-sets/{id}/reject` | `answers.review` | Reject |
| `GET /onboarding/airports/{id}/answers` | `view` | The airport's current data |
| `GET /onboarding/airports/{id}/answer-sets` | `view` | All submissions and versions of the airport |
| `POST /onboarding/airports/{id}/answer-sets` | `answers.edit` (+ `bank.reveal` for bank fields) | Admin edit |

### `GET /onboarding/answer-sets`

| Query | Meaning |
|---|---|
| `status` | Comma list; default `needs_review` |
| `airportId`, `channel`, `parseMethod` | Filters |
| `hasBankWarnings`, `hasLowConfidence` | `true` / `false` |
| `submittedFrom`, `submittedTo` | `YYYY-MM-DD` (Asia/Kolkata) |
| `sort` | `submittedAt` (default, oldest first) · `-submittedAt` |
| `page`, `limit` | Paging |

Item:

```json
{
  "id": "…", "airport": { "id": "…", "icaoCode": "VOMM", "name": "…" }, "status": "needs_review",
  "channel": "email_reply", "parseMethod": "rules_ai", "versionNumber": null,
  "submittedAt": "…", "submittedByEmail": "apd@example.org",
  "flags": { "bankWarnings": 1, "lowConfidenceFields": 3, "dataChangedSinceArrival": false,
             "bankValidationPending": 0, "bankNoticeAwaitingApproval": false }
}
```

`dataChangedSinceArrival` = `based_on_answer_set_id` is no longer the airport's current set.

### `GET /onboarding/answer-sets/{id}?compareTo=current|previous|{answerSetId}`

The set (metadata, `answers`, `contacts`, masked `bankAccounts`, `extraAnswers`, `attachments`, `cycleId`, `emailId`,
`inboundEmailId`, review fields, `lockVersion`) plus `comparison` (default `compareTo=current`):

```json
"comparison": {
  "against": "current", "againstAnswerSetId": "…",
  "answers": [ { "questionKey": "ppr_mandatory", "current": false, "received": true, "changed": true } ],
  "contacts": [ { "category": "gha", "changed": true, "current": [ ], "received": [ ] } ],
  "bankAccounts": [ { "purpose": "bank_aai_ans", "position": 1, "sameAccount": false,
                      "changedFields": [ "accountNumber", "accountHolder" ] } ]
}
```

- Bank comparison never returns values: `sameAccount` from the HMAC, `changedFields` computed server-side.
- The raw submission is not returned; the original reply is in group 10.

### `PATCH /onboarding/answer-sets/{id}`

Only while `needs_review`.

```json
{ "lockVersion": 2,
  "answers": [ { "questionKey": "ppr_mandatory", "value": false } ],
  "contacts": { "gha": [ { "organizationName": "…", "contactPerson": null, "email": "…", "phone": null } ] },
  "bankAccounts": [ { "purpose": "bank_aai_ans", "position": 1, "accountNumber": "…", "ifsc": "…" } ],
  "reason": "…" }
```

- `contacts` replaces the whole list of each category sent.
- `bankAccounts` needs `bank.reveal` as well (a value one cannot see cannot be corrected sensibly). A changed
  account number or IFSC starts a new automatic validation.
- Changed fields get `source = "admin"` in `field_meta`; every correction is recorded in the history.
- Returns the set (masked).

### `POST /onboarding/answer-sets/{id}/confirm`

```json
{ "lockVersion": 3, "bankMismatchAcks": [ { "bankAccountId": "…", "reason": "…" } ],
  "acknowledgeDataChanged": true, "reason": "…" }
```

- Only from `needs_review` (409 `wrong_state`).
- 409 `mismatch_ack_required` (with `details` listing the accounts) while a `name_mismatch` account has no
  acknowledgement; the acknowledgement is stored in `mismatch_ack_*`.
- 409 `data_changed` when `dataChangedSinceArrival` and `acknowledgeDataChanged` is not `true`.
- **Late answers** (D14): a set whose cycle is no longer open is reviewed normally; confirming it closes the open
  cycle, if any, and the next interval counts from this confirmation.
- **Not blocking:** `queued` / `pending` validations (the result is written to the confirmed set later; a notice is drafted if
  it fails) and `invalid` results (a warning; the validation notice to the airport is drafted as usual, V4).
- One transaction: lock the airport row, `version_number = MAX + 1`, `confirmed`, `current_answer_set_id`,
  `last_confirmed_at`, cycle closed with `closing_answer_set_id`, next request due one interval later (M3).

### `POST /onboarding/answer-sets/{id}/reject`

`{ "lockVersion": 3, "reviewNote": "…" }` (note required). The cycle returns to `awaiting_answer` (reminders resume);
the set's files get `delete_after` = +180 days again.

### `GET /onboarding/airports/{id}/answers` and `GET /onboarding/airports/{id}/answer-sets`

The current set in the same shape as `GET /answer-sets/{id}` (without `comparison`), or 404
`no_current_answers`. The list returns every set of the airport (items as in the queue), newest first.

### `POST /onboarding/airports/{id}/answer-sets` — admin edit

```json
{ "basedOnAnswerSetId": "…", "answers": [ ], "contacts": { }, "bankAccounts": [ ], "reason": "…",
  "closeOpenCycle": false }
```

- Creates an `admin_edit` set, confirmed on save. Anything not sent is copied from the current set (bank values
  copied encrypted).
- 409 `stale` when `basedOnAnswerSetId` is no longer the current set.
- `bankAccounts` needs `bank.reveal` as well.
- `closeOpenCycle` (default `false`): `true` closes the open cycle with this set, e.g. answers received by phone.
- 201 with the new set.

---

## 9. Group 8 — Bank

### Masking

| Field | Shown as |
|---|---|
| Account number | Last 4: `••••4321` |
| IFSC | Bank code only: `SBIN0••••••` |
| Account holder | Initials: `R•••• K••••` |
| Billing email | First letter + domain: `a•••@example.org` |
| Bank and branch, fee description | In full (they do not identify the account) |

Masked account:

```json
{
  "id": "…", "purpose": "bank_aai_ans", "position": 1,
  "accountHolder": "R•••• K••••", "bankBranch": "State Bank of India, Anna Salai", "accountNumber": "••••4321",
  "ifsc": "SBIN0••••••", "billingEmail": "a•••@example.org", "feeDescription": null,
  "validation": { "status": "name_mismatch", "nameMatchScore": 62, "ifscBank": "State Bank of India",
                  "ifscBranch": "Anna Salai", "validatedAt": "…", "carriedOver": false, "mismatchAck": null },
  "alsoUsedBy": [ { "icaoCode": "VOXX", "answerSetId": "…" } ]
}
```

`alsoUsedBy`: other airports with the same `IFSC|account_number` HMAC.

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/bank-accounts/{id}` | `view` | Masked account |
| `POST /onboarding/bank-accounts/{id}/reveal` | `bank.reveal` | Show one field |
| `GET /onboarding/bank-accounts/{id}/validations` | `view` | Every check |
| `POST /onboarding/bank-validations/{id}/reveal` | `bank.reveal` | Show the name at bank / provider reference |
| `POST /onboarding/bank-accounts/{id}/validate` | `bank.validate` | Run a check now |
| `POST /onboarding/bank-accounts/{id}/manual-validation` | `bank.validate` | Record a result by hand |
| `GET /onboarding/bank-notices` | `view` | Validation emails to airports |
| `POST /onboarding/bank-notices/{emailId}/approve` | `bank_notices.approve` | Approve a notice |
| `POST /onboarding/bank-notices/{emailId}/discard` | `bank_notices.approve` | Discard a notice |
| `POST /onboarding/webhooks/bank-validation/{provider}` | provider signature | Asynchronous provider result |

### Reveal

`POST /bank-accounts/{id}/reveal` `{ "field": "accountNumber" }` — field one of `accountNumber`, `ifsc`,
`accountHolder`, `billingEmail` (bank/branch and fee description are already shown in full). Returns
`{ "field": "accountNumber", "value": "…", "hideAfterSeconds": 30 }` with `Cache-Control: no-store`; logged as
`viewed` (bank access log, group 11). `POST /bank-validations/{id}/reveal` works the same for `nameAtBank` and
`providerReference`.

### Validations

- `GET /bank-accounts/{id}/validations`: `method`, `provider`, `status`, `nameMatchScore`, `ifscBank`, `ifscBranch`,
  `costInr`, `triggeredBy`, `requestedAt`, `completedAt`, `errorCode` — names masked.
- `POST /bank-accounts/{id}/validate` `{ "method": "ifsc_lookup" | "provider", "reason": "…" }` → 202
  `{ "validationId": "…" }`. 409 `validation_pending`, `no_provider` (`bank_validation.provider = none`),
  `budget_reached`.
- `POST /bank-accounts/{id}/manual-validation` `{ "status": "valid" | "invalid" | "name_mismatch", "reason": "…" }`
  → 201. Database only. Also allowed on confirmed sets (their validation columns stay editable).

### Bank notices

- `GET /bank-notices?status=awaiting_approval` (comma list; default `awaiting_approval`): items as in group 6 plus
  `answerSetId` and the account's purpose; preview via `GET /emails/{id}/preview`.
- `approve` `{ "lockVersion": 1 }` → `queued`, 202; it goes out within the sending window and limits (not
  immediately). 409 `not_mailable` when the airport is deleted or has no usable `to`.
- `discard` `{ "reason": "…", "lockVersion": 1 }`.

### Webhook

`POST /onboarding/webhooks/bank-validation/{provider}` — no login. The provider's adapter verifies the signature and
updates the pending `onboarding_bank_validations` row **within the request** (database work only — there is no
webhook table, and no external call is made); the worker then drafts any notice. Invalid signature → 403. Unknown
reference → 200 with a warning log line, so the provider does not retry forever. Rate-limited in nginx.

---

## 10. Group 9 — Files

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/attachments/{id}` | `view` | Metadata |
| `GET /onboarding/attachments/{id}/download` | `view`, or `bank.reveal` for bank questions | Download |
| `POST /onboarding/attachments/{id}/assign` | `answers.review` | Link to an answer set and a question |

Attachment:

```json
{ "id": "…", "originalFilename": "cheque.pdf", "contentType": "application/pdf", "sizeBytes": 183422,
  "scanStatus": "not_scanned", "source": "email_attachment", "questionKey": null,
  "answerSetId": "…", "inboundEmailId": "…", "deleteAfter": null, "contentDeleted": false, "lockVersion": 1 }
```

### `GET /onboarding/attachments/{id}/download`

- **Permission:** an attachment assigned to a bank question (`bank_aai_ans`, `bank_landing_parking_housing`,
  `other_agency_fees`) needs `bank.reveal` and is logged in the bank access log; every other attachment needs
  `view`. Every download is recorded in the history.
- Decrypted and streamed through the API: `Content-Disposition: attachment; filename*=UTF-8''…`,
  `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`. `?inline=true` (PDF, PNG, JPEG only) shows it in the
  browser under `Content-Security-Policy: sandbox`.
- 410 `content_deleted` after retention; 409 `infected` once virus scanning exists (`not_scanned` files are served).

### `POST /onboarding/attachments/{id}/assign`

`{ "answerSetId": "…", "questionKey": "slot_format" | null, "lockVersion": 1, "reason": "…" }` — only while the answer
set is `needs_review`; `answerSetId` must be the set read from the same reply. Assigning to a bank
question restricts later downloads to `bank.reveal`.

### Not possible yet

Admins cannot upload attachments: `onboarding_attachments.source` allows only `form_upload` and
`email_attachment`. Attaching documents received by phone or post to an admin edit needs a later migration.

---

## 11. Group 10 — Replies

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/replies` | `view` | List (metadata only) |
| `GET /onboarding/replies/{id}` | `view` | One reply: headers, matching, answer set, attachments |
| `GET /onboarding/replies/{id}/body` | `answers.review` | The full text of the reply |
| `GET /onboarding/replies/{id}/raw` | `answers.review` | The original `.eml` |
| `POST /onboarding/replies/{id}/assign` | `replies.match` | Link to an airport, or move to another airport |
| `POST /onboarding/replies/{id}/ignore` | `replies.match` | Ignore |
| `POST /onboarding/replies/{id}/reprocess` | `replies.match` | Read the reply again |
| `GET /onboarding/inbox` | `view` | Inbox reader state per folder |

There is **no manual `.eml` upload**: replies are read only from the mailbox.

### `GET /onboarding/replies`

| Query | Meaning |
|---|---|
| `matchStatus` | Comma list; default `unmatched,ambiguous` (the work queue) |
| `processingStatus`, `kind` | Comma lists |
| `airportId`, `from` | Exact |
| `receivedFrom`, `receivedTo` | `YYYY-MM-DD` (Asia/Kolkata) |
| `page`, `limit`, `sort` | `-receivedAt` (default) · `receivedAt` |

Item:

```json
{ "id": "…", "receivedAt": "…", "kind": "reply", "fromAddress": "apd@example.org", "fromName": "…",
  "subject": "…", "matchStatus": "matched", "matchedBy": "token",
  "airport": { "id": "…", "icaoCode": "VOMM", "name": "…" }, "matchedEmailId": "…",
  "processingStatus": "answer_set_created", "answerSetId": "…", "attachmentCount": 1, "contentDeleted": false }
```

### `GET /onboarding/replies/{id}`

The item plus `toAddresses` (the `+onb-` token shown as `••••`), `ccAddresses`, `messageId`, `inReplyTo`,
`folder`, `matchedByUser`, `processingError`, `parseMethod`, `rulesFieldsFound`,
`aiCall` (`provider`, `model`, tokens, `estimatedCostUsd`), `attachments`, `skippedAttachments`, `lockVersion`.

### `GET /onboarding/replies/{id}/body` and `/raw`

- Everyone with `answers.review` sees the **full, unmasked** text (it may contain bank details). `?format=html`
  returns the HTML part sanitised (no scripts, no remote images) instead of the text part.
- Every read is recorded in the bank access log. `Cache-Control: no-store`.
- `/raw` returns the decrypted `.eml` as a download.
- 410 `content_deleted` after the 180-day retention.

### `POST /onboarding/replies/{id}/assign`

`{ "airportId": "…", "emailId": "…" | null, "reason": "…", "lockVersion": 1 }` → 202. Works for unmatched,
ambiguous, ignored **and already matched** replies (moving a wrong link):

| The reply's answer set | What happens |
|---|---|
| none | The reply is linked (`matched_by = "admin"`) and processed for the new airport. |
| `needs_review` | That set is **rejected** with the note "reply moved to <ICAO>"; the reply is linked to the new airport and processed again, giving a new set for review. |
| `confirmed` | The link is moved and the reply processed again for the new airport. The confirmed set stays with the old airport (confirmed sets are never changed); the response carries `warnings: [{"code": "confirmed_answer_set_stays", "airportId": "…", "answerSetId": "…"}]` so the admin can restore that airport's previous version (group 11). |
| `rejected` | As for "none". |

The old airport's cycle returns to `awaiting_answer` if it was waiting for this set's review; the new airport's
open cycle (if any) becomes `answer_received`. Everything is one change set.

### `POST /onboarding/replies/{id}/ignore`

`{ "reason": "…", "lockVersion": 1 }` — `match_status = ignored`. Undone by assigning it.

### `POST /onboarding/replies/{id}/reprocess`

`{ "kind": "reply" | null, "reason": "…", "lockVersion": 1 }` → 202. For a parse failure, after switching AI on, or
when an auto-reply was really an answer (`kind`). 409 `answer_set_exists` while its answer set is
`needs_review` (reject it first).

### `GET /onboarding/inbox`

Per mailbox and folder: `lastCheckedAt`, `lastSuccessAt`, `consecutiveFailures`, `lastError`. "Check now" is in the
jobs group.

---

## 12. Group 11 — History

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/history` | `history.view` | Activity feed |
| `GET /onboarding/airports/{id}/timeline` | `history.view` | One airport's timeline |
| `GET /onboarding/change-sets/{id}` | `history.view` | One change set with its field changes |
| `POST /onboarding/field-changes/{id}/reveal` | `bank.reveal` | Show a sensitive old/new value |
| `POST /onboarding/restore/preview` | `history.restore` | What a restore would change |
| `POST /onboarding/restore` | `history.restore` | Restore |
| `GET /onboarding/history/bank-access` | `bank_access_log.view` | Bank access log |

### Feed and timeline

Filters: `actorUserId`, `actorType`, `source`, `airportId`, `entityType`, `occurredFrom` / `occurredTo`. Access
entries (reveals, downloads, reply reads, exports) are left out unless `source=access`. Newest first.

```json
{ "id": "…", "occurredAt": "…", "actor": { "type": "admin", "userId": "…", "name": "Asha R", "role": "admin" },
  "source": "admin_edit", "reason": "…", "timeline": { "type": "airport", "id": "…", "label": "VOMM" },
  "related": { "type": "answer_set", "id": "…" }, "restoreOf": null, "fieldChangeCount": 3,
  "summary": [ "Recipient apd@…: mailRole to → cc" ] }
```

The timeline returns the same items for one airport (its recipients, mailing, cycles and answer sets included).

### `GET /onboarding/change-sets/{id}`

The item plus its field changes:

```json
{ "id": "…", "entityType": "onboarding_recipients", "entityId": "…", "entityLabel": "VOMM: R. Kumar",
  "field": "mail_role", "action": "changed", "oldValue": "to", "newValue": "cc",
  "isSensitive": false, "restorable": true }
```

Sensitive values are returned masked (group 8 rules). `POST /field-changes/{id}/reveal` `{ "which": "old" | "new" }`
shows one, logged, `no-store`.

### Restore

`POST /restore/preview` and `POST /restore` take the same body:

- single fields: `{ "fieldChangeIds": ["…"], "expectedLockVersion": 4, "reason": "…" }` — those fields back to their
  old values;
- whole record: `{ "entityType": "onboarding_airports", "entityId": "…", "asOfChangeSetId": "…",
  "expectedLockVersion": 4, "reason": "…" }` — the record as it was after that change set.

Rules:

- Needs only `history.restore`.
- Restorable: airports and recipients (not their fixed fields: ICAO, a set IATA, a recipient's email), airport
  mailing settings, global settings, permissions.
- Answers: confirmed sets are never changed; restoring to version N creates a new `admin_edit` set from version N
  (bank values copied encrypted).
- Not restorable (409 `not_restorable`): email, cycle and reply statuses; access entries.
- The same validation as a normal edit; 409 `stale` on `expectedLockVersion`.
- Saved as a new change set (`source = restore`, `restore_of_change_set_id`). The preview returns the field list
  with current and restored values, without saving.

### `GET /onboarding/history/bank-access`

Every bank reveal, bank-question attachment download, reply body/raw read and export: who, when, airport, account
or reply, field. Never the values. Filters: `actorUserId`, `airportId`, `occurredFrom` / `occurredTo`.

---

## 13. Group 12 — Permissions and superadmins

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/permissions/catalog` | `permissions.manage` | All permission keys |
| `GET /onboarding/permissions/defaults` | `permissions.manage` | Defaults in force |
| `PATCH /onboarding/permissions/defaults` | `permissions.manage` | Change defaults |
| `GET /onboarding/admins` | `permissions.manage` | Admins from Node |
| `GET /onboarding/admins/{userId}/permissions` | `permissions.manage` | One admin's effective permissions |
| `PATCH /onboarding/admins/{userId}/permissions` | `permissions.manage` | Set or remove overrides |
| `GET /onboarding/superadmins` | `superadmins.manage` | Confirmed / revoked superadmins |
| `POST /onboarding/superadmins/{userId}/confirm` | `superadmins.manage` | Confirm |
| `POST /onboarding/superadmins/{userId}/revoke` | `superadmins.manage` | Revoke |

`permissions.manage` and `superadmins.manage` are confirmed-superadmin capabilities (see `/my-permissions`).

- **Catalogue:** `key`, `label`, `description`, `adminDefault`, `alwaysOn`, `group`.
- **Defaults:** `PATCH` `{ "changes": [ { "key": "bank.reveal", "allowed": false, "lockVersion": 1 | null } ],
  "reason": "…" }`; `view` cannot be set to `false`. `GET` shows each key's value and whether it comes from the
  database or the code.
- **Admins:** live rows of Node's `Admins` (the 6 granted columns): `userId`, `name`, `email`, `nodeRole`, `role`
  (effective), `superadminConfirmed`, `overrideCount`, `lastActivityAt` (from the history). Filter `q`.
- **One admin:** per key `allowed` and `source` (`admin` override · `default` · `code` · `superadmin` · `always_on`).
- **Overrides:** `PATCH` `{ "changes": [ { "key": "bank.reveal", "allowed": true | false | null } ], "reason": "…" }`;
  `null` removes the override (the row is deleted; the history records it as `removed`), so the admin follows the
  default again. Overrides matter for admins and for unconfirmed Node superadmins; confirmed superadmins have
  everything.
- **Superadmins:** the list shows each row with its current Node role (a confirmed superadmin who is no longer a
  Node superadmin is flagged). `confirm` `{ "reason": "…" }` needs a live Node superadmin; `revoke`
  `{ "reason": "…", "lockVersion": 1 }`; revoking the last confirmed superadmin → 409 `last_superadmin` (the command
  line can still fix that case).

---

## 14. Group 13 — Settings

**Superadmins, plus admins a superadmin has granted a settings permission.** By default admins hold none of the
three settings permissions and get 403. An admin who holds one sees and changes **only the keys of that group**:

| Keys | Permission (grantable, default off) |
|---|---|
| `mailing.enabled` | `mailing.toggle` |
| `mailing.*` (other), `reminders.*`, `bounce.*`, `template.active`, `inbox.*` | `mailing_settings.edit` |
| `ai.*` | `ai_settings.edit` |
| `bank_validation.*`, `privacy.*` | confirmed superadmin only (not grantable) |

Screens that need a setting's effect get it elsewhere: the dashboard shows whether mailing is on, `blockers`
(group 5) explain why an airport is not mailed, and times are always displayed in Asia/Kolkata (P10).

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/settings` | superadmin or a settings permission | Current values (only the keys the user may see) |
| `GET /onboarding/settings/options` | superadmin or a settings permission | Definitions: type, range or allowed values, default, group, description (same keys) |
| `PATCH /onboarding/settings` | per key, as above | Change values; a key outside the user's groups → 403 for the whole request |

- Values: `[{ "key": "mailing.daily_limit", "value": 150, "isDefault": true, "updatedAt": null, "updatedBy": null,
  "lockVersion": null }]`.
- `PATCH` `{ "changes": [ { "key": "mailing.daily_limit", "value": 120, "lockVersion": null },
  { "key": "reminders.max_per_cycle", "reset": true, "lockVersion": 2 } ], "reason": "…" }` — all or nothing;
  invalid values → 422 with `details` per key; `reset` returns a key to its code default (the row is removed and the
  history records it).
- After a change: the scheduler applies new intervals and windows on its next run. With `mailing.enabled = false`
  no new emails are queued, and emails already `queued` wait without being sent until mailing is on again.
- `template.active` offers `link` and `reply` only (`form` is dropped).

---

## 15. Group 14 — AI usage and bank validation spend

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/ai/usage?month=2026-10` | `ai_spend.view` | Month totals |
| `GET /onboarding/ai/calls` | `ai_spend.view` | One line per call |
| `GET /onboarding/bank-validation/usage?month=2026-10` | `bank.validate` | Paid bank checks |

- AI usage: `month`, `provider`, `model`, `calls`, `succeeded`, `errors`, `skippedBudget`, `inputTokens`,
  `cachedInputTokens`, `outputTokens`, `estimatedCostUsd`, `estimatedCostInr`, `budgetUsd`, `budgetLeftUsd`,
  `byDay: [{date, calls, costUsd}]`, `byModel: […]`. Months in Asia/Kolkata.
- AI calls: `occurredAt`, `provider`, `model`, `status`, tokens, `estimatedCostUsd`, `maskedValuesCount`,
  `durationMs`, `related` (the reply). **Never the content.** Filters `month`, `status`.
- Bank validation usage: `month`, `checks`, `byStatus`, `costInr`, `budgetInr`, `budgetLeftInr`.

---

## 16. Group 15 — Excel import

All endpoints need `import.upload`. One import in progress at a time.

| Method and path | Purpose |
|---|---|
| `POST /onboarding/imports` | Upload and preview |
| `GET /onboarding/imports` | List |
| `GET /onboarding/imports/{id}` | One import with its counts |
| `GET /onboarding/imports/{id}/rows` | Rows with differences and decisions |
| `PATCH /onboarding/imports/{id}/rows/{rowId}` | Decide a row's conflicts |
| `POST /onboarding/imports/{id}/decide-all` | Decide every open conflict at once |
| `POST /onboarding/imports/{id}/preview` | Rebuild the preview |
| `POST /onboarding/imports/{id}/apply` | Apply |
| `POST /onboarding/imports/{id}/cancel` | Cancel |
| `GET /onboarding/imports/{id}/file` | Download the uploaded file |

- **Upload:** `multipart/form-data`, one `.xlsx`, ≤ 5 MB, stored encrypted. Read and previewed in the request
  (209 rows); 201 with the import (`preview_ready`). 409 `import_in_progress` while another import is open.
- **Rows:** filters `sheet` (`airports` · `changes`), `action` (`add` · `update` · `unchanged` · `skip` · `conflict`),
  paging. Each row: `excelRow`, `icaoCode`, `action`, `skipReason`, `diffs: [{field, excelValue, currentValue,
  decision}]`, `airportId`.
- **Decisions:** `PATCH` `{ "decisions": { "name": "use_excel", "city": "keep_current" } }`; `decide-all`
  `{ "decision": "keep_current" }`. Only while `preview_ready`.
- **Rebuild preview:** recomputes rows and the fingerprint (kept decisions where the row still matches).
- **Apply:** `{ "reason": "…", "startMailing": false }` — **`startMailing` is chosen on every apply** (checkbox
  "Start mailing for new airports"): `true` follows M4 (first email right away, within the daily limit); `false` adds
  new airports with automatic mailing off. Database work only, done in the request as one change set; returns the
  import with its final counts. 409 `decisions_missing` (a conflict without a decision), `data_changed` (the
  fingerprint no longer matches — rebuild the preview).
- **Cancel:** `{ "reason": "…" }`.

---

## 17. Group 16 — Exports

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /onboarding/exports/{dataset}?format=csv\|xlsx&…` | `data.export` (+ `history.view` for `history`) | Masked export |
| `POST /onboarding/exports/bank` | confirmed superadmin (`bank.export_full`) | Full bank details |

- Datasets: `airports`, `recipients`, `answers` (current data per airport), `emails`, `history`; the dataset's list
  filters apply. **Bank values always masked** (group 8 rules). Generated in the request.
- **Full bank export:** `{ "airportIds": ["…"] | null, "reason": "…" }` → a **password-protected `.xlsx`**. The
  password is random, generated per export, returned once in the `X-Export-Password` response header for the screen
  to show after the download, and never stored or logged. `Cache-Control: no-store`.
- Every export is recorded (`exported`); bank exports also in the bank access log, with the row count.
- File names use the Asia/Kolkata date: `onboarding-airports-2026-10-05.xlsx`.
- Cells starting with `=`, `+`, `-` or `@` get a leading `'` (no formula injection in Excel).

---

## 18. Group 17 — Public form (`link` template)

The airport's form page is **served by PyServices itself** (a simple server-rendered page, no React), on the same
origin as its API — no frontend dependency, no CORS. No login: the token in the link is the key.

| Method and path | Purpose |
|---|---|
| `GET /onboarding/public/forms/{token}` | The form page (HTML). The link in the email points to the same page at `/f/{token}` (B115) |
| `GET /onboarding/public/forms/{token}/data` | The form's data (JSON) |
| `POST /onboarding/public/forms/{token}/files` | Upload one file |
| `POST /onboarding/public/forms/{token}` | Submit |

- **Data:** airport `name` and `icaoCode`, `questionnaireVersion`, `questions`, `prefill` (current answers and
  contacts), `bankAccounts` shown only as `{purpose, position, accountEnding: "4321"}` with "keep or replace" (A5),
  `expiresAt`. Unknown token → 404; expired → 410 `link_expired`.
- **Files:** one file per request, PDF / PNG / JPEG (type checked from the content), ≤ 5 MB → `{ "fileId": "…" }`.
  The file is stored under the link's email (`form-uploads/<email_id>/…`); a submission may only reference files
  uploaded through a link of the same email (otherwise 422).
  Stored encrypted; files never used in a submission are deleted after 1 day (`core_files.delete_after`).
- **Submit:** JSON `{ "answers": [ … ], "contacts": { … }, "bankAccounts": [ { "purpose": "bank_aai_ans",
  "position": 1, "keepCurrent": true } | { …new values… } ], "files": [ { "fileId": "…", "questionKey": "…" } ] }`.
  Creates a `hosted_form` answer set (`needs_review`), the raw submission stored encrypted, the cycle becomes
  `answer_received`, bank validation starts for new or changed accounts. 201 `{ "reference": "…", "receivedAt": "…" }`.
- **A second submission** through a link of the same airport while the earlier one is still
  `needs_review` **replaces** it: the earlier set is rejected by the system with the note "replaced by a newer
  submission". Already reviewed submissions are not touched.
- **Security:** rate limits in nginx; `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, strict
  `Content-Security-Policy` (own scripts and styles only); the token is masked in every log; the page never shows
  stored bank values.

---

## 19. Group 18 — Dev (already built)

Unchanged, development only (`ENVIRONMENT=development` and `DEV_API_KEY`), never in production:

- `POST /onboarding/test-email` (`X-Dev-Key`)
- `POST` / `GET /onboarding/test-email/submissions/{token}`, `GET /onboarding/test-email/submissions` (`X-Dev-Key`)

---

## 20. Jobs

All need a **confirmed superadmin** (`jobs.run`).

| Method and path | Purpose |
|---|---|
| `GET /onboarding/jobs` | Each job: last run, result, next scheduled run, queued manual run |
| `GET /onboarding/jobs/runs` | Run history; filters `job`, `status`, paging |
| `GET /onboarding/jobs/runs/{id}` | One run (to poll a requested run) |
| `POST /onboarding/jobs/{job}/run` | Run now |

- Jobs: `scheduler`, `sender`, `inbox_reader`, `bank_validation`, `retention_cleanup`, `reencryption`.
- `POST …/run` `{ "reason": "…" }` → 202 `{ "runId": "…" }`; if a manual run of that job is already queued, that run
  is returned instead of a second one. The worker runs it under the job's lock (P9).
- Run: `id`, `job`, `runTrigger`, `requestedBy`, `status`, `requestedAt` (= `created_at`), `startedAt`, `finishedAt`, `summary`,
  `error`.

