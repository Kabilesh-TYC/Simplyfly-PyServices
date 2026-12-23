# PRD: An airport's own reminders

| | |
|---|---|
| Version | 1.0 · 2026-12-23 |
| Status | Approved (user, 2026-12-23). |
| Scope | The "Next email" popup of the airport page also sets how many reminders this airport gets and when each goes out, by days or on a calendar. One new column (migration `0015`). |
| Decision | **B116** (`decisions.md`). |
| Supersedes | §7. Older documents are not edited; where they disagree with this one, this one wins. |

---

## 1. Goal

The reminder waits (`reminders.schedule_days`, B113) are one list for every airport. User (2026-12-23): the airport page
must offer the same inputs, the number of reminders and one box for each, and a calendar beside every box.

An airport can now have its own list. It stays for the airport's later requests too, until somebody goes back to the
default, as its own interval does ("Revalidation on").

**Dates are kept as days.** A date picked for a reminder is stored as the days after the email before it, so the gaps
stay as chosen when an email goes out late or by hand, and the list can repeat for later requests. The one fixed date is
the next email's (B114), unchanged.

### 1.1 Not in scope

"Automatic reminders" on / off and "After the last reminder" stay settings for every airport, and so does the 7 days
before a request is closed.

---

## 2. Data (migration `0015_airport_reminders`)

`onboarding_airport_mailing.reminder_days_override JSON NULL`: the airport's own list, in the form of
`reminders.schedule_days` (whole numbers of 1–90, at most 10, may be empty = no reminders); `NULL` = the setting.
Downgrade drops the column; every airport follows the setting again.

---

## 3. Rules

The airport's list is `reminder_days_override` when it is not `NULL`, else `reminders.schedule_days`
(`reminder_schedule` in `jobs/scheduler.py`, the one place this is decided). Every rule of B113 then applies to that list:
the wait before each reminder, the limit (scheduler, `max_reminders_reached`) and the closing. A reminder by hand has no
limit (B117).

| Event | What happens |
|---|---|
| The list is changed while a request awaits an answer | It applies at once: reminders already sent count, the next one uses its own entry. |
| It becomes no longer than the reminders already sent | No more automatic reminders; the request closes 7 days after its last email. |
| It is made longer after every reminder was sent | The next one is due, counted from the last email. |
| The setting is changed | An airport with its own list is not affected. |
| A day was picked for the next email (B114) | It stays, unless that email is no longer due. The popup shows both, so neither drops the other. |

---

## 4. API

`PATCH /airports/{id}/mailing` (§9.2, permission `airport_mailing.edit`) takes `reminderDaysOverride`: the list, or `null`
for the setting. It is applied before `nextSendOn`, so one request can lengthen the list and pick the new reminder's day.
422 `validation_failed` outside the limits of §2. History: the field `reminder_days_override`, restorable as
`interval_days_override`.

`AirportMailing` gains:

| Field | Meaning |
|---|---|
| `reminderDaysOverride` | The airport's own list, or `null`. |
| `reminderDaysDefault` | The value of `reminders.schedule_days`: people who may edit an airport's mailing may not be allowed to read the settings. |
| `remindersSentAt` | One entry per reminder of the request awaiting an answer, oldest first: when it was sent, `null` when it was not (failed, or still waiting). Empty when no request awaits an answer. |
| `remindersCountFrom` | What the next reminder's days count from: when that request's newest email ended. `null` when no reminder could follow: no such request, one of its emails is still waiting, none was sent, or reminders or the airport's mailing are off. |

---

## 5. Airport page

The Change button of "Next email" shows whenever mailing may be edited, also when nothing is planned: the popup then holds
only the reminders.

```
When should the next request go out?
( ) Automatic, from Settings
(•) On [ 10 Feb 2027 ]

Reminders
( ) Default from Settings
(•) Custom for this airport
Reminders per request   [ 2 ] reminders
Reminder 1   [ 2 ] days   or on [ 12 Feb 2027 ]
Reminder 2   [ 1 ] days   or on [ 13 Feb 2027 ]

Reason (optional)
```

- The inputs are the Settings page's (`components/ReminderScheduleEditor.tsx`).
- Days and date are two views of one value: a date sets the days, days move the date, and an earlier email's change moves
  every later date. A reminder that would fall on a day without sending shows the next sending day.
- Cannot be picked: days without sending, days not after the email before, more than 90 days after it.
- No dates (days only) when it is not known when the email before goes out.
- A reminder already sent shows its date and has no inputs.
- When the next email is a reminder, there is no question at the top: its calendar is the one in its row. A date picked
  there is this email's fixed day (B114), also with "Default from Settings", where it is for this email only; in a custom
  list it sets the days too. Typing days, or "Back to automatic", removes it. Only a reminder past the end of the list
  ("keep sending reminders") has the question at the top.
- One Save sends only what changed.
- History calls the field "Own reminders (days)".

---

## 6. Tests

- The airport's list is used in place of the setting for the wait, the limit, the
  `max_reminders_reached` blocker and the closing; an empty list; another airport is not affected.
- Changed while a request is open: longer after the last reminder, shorter than those sent.
- With a picked day: kept; both in one request; dropped when the reminder is no longer due.
- Refusals, history, restore, back to the setting, the four response fields in every state of §4.
- Migration up and down.

---

## 7. What this supersedes

| Document | Section | Now |
|---|---|---|
| `prd-reminder-schedule.md` | §1.1 ("Waits per airport" not in scope), §3 (the list) | §3 |
| `prd-next-email-date.md` | §5 (no button when nothing is planned) | §5 |
| `prd-database.md` | §8.3 (columns of `onboarding_airport_mailing`) | §2 |
| `prd-api.md` | §4.3 (`AirportMailing`), §9.2, §15.5 (restorable fields) | §4 |
