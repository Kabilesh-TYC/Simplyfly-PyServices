# PRD: A different wait before each reminder

| | |
|---|---|
| Version | 1.3 · 2026-12-22 |
| Status | Approved (user, 2026-12-22). |
| Scope | The Settings page sets each reminder's own wait (for example 2 days, then 1 day, then 7 days) instead of one wait for all of them. One data-only migration (`0013`). |
| Decision | **B113** (`decisions.md`). |
| Supersedes | The parts listed in §11. Older documents are not edited; where they disagree with this one, this one wins. |

---

## 1. Goal

Today two settings describe the reminders: "Remind every" (`reminders.interval_days`, 7) and "Reminders per request"
(`reminders.max_per_cycle`, 3). Every reminder waits the same number of days.

User (2026-12-22): with 3 reminders there must be three different waits. The default is 2 reminders, after 2 days and
then 1 day.

After this change one list holds them. `[2, 1, 7]` means:

| | Goes out | Days after the request |
|---|---|---|
| Request | | 0 |
| Reminder 1 | 2 days after the request | 2 |
| Reminder 2 | 1 day after reminder 1 | 3 |
| Reminder 3 | 7 days after reminder 2 | 10 |

The number of entries is the number of reminders, so the count and the waits cannot disagree.

### 1.1 Not in scope

- Waits per airport (`interval_days_override` is about the next request, not reminders, and is unchanged).
- Waits in hours, a fixed time of day, or a different text per reminder.
- "Automatic reminders" on / off, the sending window, the limits, `mailing.no_response_retry_days` and "Ask each
  airport again every": unchanged.

---

## 2. Settings

### 2.1 Changes to the catalogue

| Where | Change |
|---|---|
| `settings_defs.py` | `reminders.interval_days` is removed from the catalogue. |
| `settings_defs.py` | `reminders.max_per_cycle` is removed from the catalogue. |
| `settings_defs.py` | `reminders.after_max` description: "7 days after the last reminder: close the cycle as `no_response`; also pause the airport; or keep sending reminders." |

One key takes their place, between `reminders.enabled` and `reminders.after_max`:

| Key | Type | Default | Constraints | Group | Meaning |
|---|---|---|---|---|---|
| `reminders.schedule_days` | int_list | `[2, 1]` | 1–90, max_items=10 | mailing | Days to wait before each reminder, counted from when the cycle's last request or reminder was sent or failed; one entry per reminder (manual reminders count). |

The default list is new (user, 2026-12-22; it was 3 reminders, 7 days apart). The limits (1–90 days, at most
10 reminders) are today's.

**The final wait is fixed at 7 days** (user, 2026-12-22): `FINAL_WAIT_DAYS = 7` in `jobs/scheduler.py`. It is the time
between a cycle's last email and its closing, which `reminders.interval_days` (default 7) also set until now. It is not a
setting and not on the page.

### 2.2 The `int_list` type (`core/settings_registry.py`)

A list of integers, each within `min`–`max`, at most `max_items` (a new optional `SettingDef` field). Values may repeat
and the list may be empty. Error texts, never holding the value: "must be a list of integers", "each number must be
between 1 and 90", "must have at most 10 entries". `GET /settings/options` gives `maxItems` for keys that have it and
leaves it out otherwise, as `min` and `max`.

---

## 3. Rules

`sent` is the cycle's `reminders_sent`; `schedule` is the list.

**Limit** (`reminder_limit_applies`, the one place this is decided):

```python
sent >= len(schedule) and (after_max != "keep_reminding" or not schedule)
```

**Wait before the next reminder** (`reminder_wait_days`, new; called only when the limit does not apply):

```python
schedule[min(sent, len(schedule) - 1)]
```

| Situation | What happens |
|---|---|
| Reminders left in the list | The next one is due `schedule[sent]` days after the cycle's newest request or reminder ended (`_ended_at`, B57: sent, failed or unknown). |
| A reminder failed | It counts as sent, and the next one waits its full time from the failure. Today the wait counts from the last email that was *sent*, so the next reminder is already due and goes out within minutes. |
| No email of the cycle was sent | No reminder, as today; see "Every email of the cycle failed". |
| List used up, "close" or "close and pause" | No more reminders. The cycle is closed 7 days after its newest email ended. |
| List used up, "keep sending reminders" | Reminders go on, each after the **last** wait of the list. The cycle is not closed. |
| Empty list | No reminders, automatic or by hand, whatever "after the last reminder" says. The cycle is closed 7 days after the request. |
| Every email of the cycle failed | Cancelled as "request not delivered" 7 days after the newest one ended (B17, B57; it used `interval_days`). |
| A reminder sent by hand (M7) | Counts as the next entry. After one by hand on day 1, the next automatic one is reminder 2 and waits reminder 2's days, from the reminder sent by hand. |
| The list is changed while a cycle is open | The new list applies at the scheduler's next run (every 5 minutes): the cycle's `sent` is looked up in the new list. A cycle that already had as many reminders as the new list has entries is at its limit, and is closed (and its airport paused, if chosen) after the final wait. |

The waits are minimums. A reminder due outside the sending window waits for it: with 1 day after a Friday email and
Monday–Friday sending, the reminder goes on Monday.

---

## 4. Where it is used

| File | Change |
|---|---|
| `jobs/scheduler.py: reminder_limit_applies` | §3. |
| `jobs/scheduler.py: reminder_wait_days` | New, §3. |
| `jobs/scheduler.py: _next_send` | When the newest request / reminder ended (`_ended_at`) + `reminder_wait_days(...)`; still none when no email of the cycle was sent. |
| `jobs/scheduler.py: _reminder_limit_reached`, `_never_delivered` | `FINAL_WAIT_DAYS` instead of `reminders.interval_days`. |
| `services/status.py` (`max_reminders_reached`) | Calls `reminder_limit_applies`. It has its own copy of the rule today, which would miss the empty list. |
| `services/mailing.py` (reminder by hand) | No change: it already calls `reminder_limit_applies` (409 `max_reminders`). |

No table changes. `reminders_sent` and `last_reminder_at` keep their meaning.

---

## 5. Migration `0013_reminder_schedule` (data only)

Reads the stored rows of module `onboarding` in `core_settings`: interval `I` (else 7), maximum `M` (else 3), and
`reminders.after_max`.

- Neither `reminders.interval_days` nor `reminders.max_per_cycle` stored: nothing to do; the
  new default `[2, 1]` applies.
- Otherwise:
  - `reminders.schedule_days` = `I` repeated `M` times. With `M` = 0 it is `[]`, except with `keep_reminding`, where it
    is `[I]`: today that combination reminds every `I` days without end, and `[I]` keeps doing so.
  - It is stored only when it differs from its default, with a new id (UUIDv7) and the `created_by` / `updated_by` of
    the old interval row, or of the maximum row when only that one is stored.
  - The two old rows are deleted.

So the waits between emails that somebody chose stay as they are (the wait before closing becomes 7 days), and an installation that never changed them moves to 2 reminders after 2 and
1 days, for open cycles too (§10, R4). No history entry is written (as `0012`); the old
keys' history stays.

**Downgrade:** the first entry (or 7 when the list is empty) becomes `interval_days`, the number of
entries `max_per_cycle`; the new row is deleted. Not stored: nothing to do. An empty list with
`keep_reminding` also sets `reminders.after_max` back to `no_response`, because the old code would remind without end.
Different waits are lost; the docstring says so.

---

## 6. API

`GET /settings`, `GET /settings/options` and `PATCH /settings` keep their shapes: two keys go, one comes, the type
`int_list` and `maxItems` are new. A page left open from before the update that saves an old key gets 422
`validation_failed` ("unknown setting"), as for any unknown key. Permission as today: `mailing_settings.edit`.

---

## 7. Settings page (Frontend-onboarding)

The Reminders card, in this order:

| Row | Control |
|---|---|
| Automatic reminders | Unchanged. |
| **Reminders per request** — "Reminders sent by hand count too." | Number box, 0 to `maxItems`: the number of entries in the list. |
| **Remind after** — "Each wait is counted from the email before it." | One days box per reminder. |
| After the last reminder | Unchanged. |

User (2026-12-22): the number of reminders comes first, and below it one box per reminder.

```
Reminders per request        [ 2 ] reminders

Remind after                 Reminder 1   [ 2 ] days
                             Reminder 2   [ 1 ] days
```

Both rows show and edit the one setting `reminders.schedule_days`; the number is the length of the list and is not
stored (`components/ReminderScheduleEditor.tsx`, the control for `int_list`).

- A higher number adds boxes at the end with the last box's days (2 when there are none).
- A lower number removes boxes from the end. The other boxes keep their days.
- The number takes effect on Enter, on leaving the box or with its arrows, not on each key: typing "10" over "3" would
  otherwise pass through "1" and drop two waits. An emptied number box or days box goes back to its last value.
- 0: the "Remind after" row shows "No reminders are sent."
- "Default" / "Changed …", "Not saved", Undo, Reset to default and errors are shown once, on the "Remind after" row.
- Changes go through the page's existing "Not saved" / Undo / Save bar with its reason, like every other key.
- `settingValueText` shows the list as "after 2, 1, 7 days" (the confirmation, "was …" and the default), "No reminders"
  when empty.

**History labels:** History takes a setting's name from the same label list as the page and falls back to the key in
words, so old changes of the removed keys would read "Interval days" and "Max per cycle". `historyLabels.ts` gets a
small map of removed keys: "Remind every", "Reminders per request", and "Folders to read" (`inbox.folders`, removed by
B111, which reads "Folders" today).

---

## 8. Build order

1. **Backend:** the `int_list` type, the catalogue, §3 and §4, migration `0013`, tests.
2. **Frontend:** the editor, the labels, the history map.

Deploy both together: stop the worker, migrate, deploy the API and the page, start the worker (§10, R1).

---

## 9. Tests

- **Rules:** each reminder of `[2, 1, 7]` due on days 2, 3 and 10, and not a day early; every row of the §3 table,
  including a reminder by hand in between, a list shortened and lengthened while a cycle is open, and the empty list
  with each `after_max` choice.
- **One rule:** the airport status `max_reminders_reached`, the 409 of a reminder by hand and the scheduler agree for
  each `after_max` choice and for the empty list.
- **Defaults:** with nothing stored, reminders are due on days 2 and 3 and the cycle closes on day 10. Existing tests
  that rely on 3 reminders 7 days apart set `[7, 7, 7]` and otherwise pass unchanged.
- **Failed reminder:** with `[2, 1, 7]`, reminder 1 failing on day 2 makes reminder 2 due on day 3, not at once; the same
  for `unknown`.
- **`int_list`:** valid, empty and repeated values; a boolean, a fraction, a text, out of range and too many entries.
- **Migration:** nothing stored; only one of the two; both; `M` = 0 with and without `keep_reminding`; values equal to
  the defaults; downgrade.
- **Catalogue:** the PRD table test (`tests/db/test_settings.py`) also reads §2.1 of this document (removed, added and
  reworded keys, `max_items`).
- **Page** (in the browser): raise and lower the number, type a two-digit number, 0, change a wait, undo, reset and save; the confirmation text; an old "Remind every"
  change in History.

---

## 10. Risks

| # | Risk | Handling |
|---|---|---|
| R1 | A worker still running the old code after the migration finds no stored rows and uses 7 days / 3 reminders. | Stop the worker before migrating (§8). |
| R2 | Shortening a wait makes many airports due at once. | The daily and hourly limits and the sending window spread them, as for any other due email. |
| R3 | Shortening the list ends the reminders of airports that already had that many: they are closed, and paused if chosen, after the final wait. | Intended (§3). The confirmation shows the old and the new list. |
| R4 | Where the old settings were never changed, the new default makes airports waiting 2 days or more due at once after the update. | As R2. |

---

## 11. What this supersedes

| Document | Section | Now |
|---|---|---|
| `prd-database.md` | §11: `reminders.interval_days`, `reminders.max_per_cycle`, the text of `reminders.after_max` | §2.1 |
| `prd-api.md` | §23.2 steps 2, 2a and 3 (`reminders.interval_days`, `reminders.max_per_cycle`) | §3 |
| `prd-api.md` | §4.2 (`max_reminders_reached`), §9.8 (409 `max_reminders`) | The limit rule of §3 |
| `prd-api.md` | §17 (setting types) | `int_list`, `maxItems` (§2.2) |
| `prd-api.md` | §23.2 step 3 (a reminder counts from `max(sent_at)`) | From when the newest one ended (§3) |
| `decisions.md` | B17, B57 (the wait before a cycle is closed or cancelled) | Same rules with the fixed 7 days (§2.1) |
