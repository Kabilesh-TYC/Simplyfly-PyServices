# PRD: Picking the day of an airport's next email

| | |
|---|---|
| Version | 1.0 · 2026-12-22 |
| Status | Approved (user, 2026-12-22). |
| Scope | On the airport page a person picks the day the next reminder or revalidation request goes out. One new column (migration `0014`). |
| Decision | **B114** (`decisions.md`). |
| Supersedes | §7. Older documents are not edited; where they disagree with this one, this one wins. |

---

## 1. Goal

"Next email" on the airport page shows `next_send_due_at`, which the scheduler works out again on every run. A person can
now pick that day from a calendar, for a reminder and for a request alike, and the worker sends on it.

It is for one email. The interval ("Revalidation on", `interval_days_override`) and the reminder waits (B113) stay as they
are and decide every later date.

---

## 2. Data (migration `0014_next_send_manual`)

`onboarding_airport_mailing.next_send_manual TINYINT(1) NOT NULL DEFAULT 0`: `next_send_due_at` was picked by a person.
No new table and no second date. Downgrade drops the column; picked days become automatic again.

---

## 3. Rules

**`recalculate_airport`** works out the automatic date as before, then:

- picked, and an email of the same kind is still planned: the picked date stays;
- otherwise the automatic date is stored and the mark is cleared.

So a picked day is dropped when that email is no longer due: the airport answered, the request was closed or cancelled,
every reminder of the list was used, or automatic mailing or reminders were switched off.

| Event | The picked day |
|---|---|
| The email is queued, by the scheduler or by hand (reminder, new cycle) | Cleared; the next date is automatic, counted from this email. |
| The airport's own interval is changed | Cleared: the last edit wins. |
| A setting is changed (waits, interval, window) | Kept. |
| The airport is paused, sending is off, a limit is reached, or the day became a day off | Kept; the email waits as any due email does. |

---

## 4. API

`PATCH /airports/{id}/mailing` (§9.2, permission `airport_mailing.edit`) takes `nextSendOn`: a local date, or `null` for
back to automatic. It is applied after the other keys of the same request.

- The time is the start of the sending window on that day (now, when the window is already open today).
- 422 `validation_failed` (`nextSendOn`): not a sending day, a day off, in the past, today with the window already over, or
  more than 730 days ahead.
- 409 `wrong_state`: no next email is planned, so there is no day to change. `null` is always accepted.
- History: `next_send_due_at` old → new, on the airport's timeline with the reason. Dates the worker sets stay unrecorded.

`AirportMailing` gains `nextSendManual`, and for the calendar `sendingDays` (`mailing.window_days`) and `daysOff`
(`mailing.blackout_dates`): people who may edit an airport's mailing may not be allowed to read the settings.

---

## 5. Airport page

A Change button at the right of "Next email" opens a popup like the one of "Revalidation on": "Automatic, from Settings" or "On"
with a calendar (days that cannot be chosen are greyed out), and an optional reason. A picked day shows "set by hand"
after it. No button when nothing is planned or without the permission.

In the "Revalidation on" popup the date choice is off while the next request's day was picked by hand: it counts from the
automatic date.

---

## 6. Tests

- A picked reminder and a picked request: not queued before, queued on the day; the next date automatic again.
- Kept over scheduler runs and setting changes; dropped on every event of §3.
- Every refusal of §4; the window start, today inside the window; history; back to automatic.
- Migration up and down.

---

## 7. What this supersedes

| Document | Section | Now |
|---|---|---|
| `prd-database.md` | §8.3 (columns of `onboarding_airport_mailing`), §10.6 ("Not recorded: `next_send_*`") | §2; a person's change is recorded (§4) |
| `prd-api.md` | §4.3 (`AirportMailing`), §9.2 | §4 |
| `prd-api.md` | §23.2 step 3 | §3 |
