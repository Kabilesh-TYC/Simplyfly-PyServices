# Issue log: end-to-end test of airport onboarding

| | |
|---|---|
| Found | 2026-12-25, on the live test site, following [`e2e-test-plan.md`](e2e-test-plan.md) (step numbers below are from there) |
| Versions | PyServices `b154e37`, migration 0016 · Frontend-onboarding `738074f` |
| Count | 30: 6 High (5 fixed), 9 Medium (2 fixed), 15 Low (2 fixed) |
| Status | **Open** unless the row says otherwise. Change a row's status when it is fixed: `fixed` + commit, `won't fix` + reason |

Every issue was seen on the site, except where a row says "from the code". "Decide" marks behaviour that follows an
earlier decision, so changing it needs a new entry in `decisions.md`.

- **High:** data lost or wrong without a sign, emails to dead addresses, or a needed feature missing. Fix before real airports.
- **Medium:** misleads people or needs a workaround.
- **Low:** wording or looks.

## High

| # | Step | Where | Issue | How to repeat | Status |
|---|---|---|---|---|---|
| 20 | 11.2 | API: `jobs/inbox_reader.py`, `_store` | **Bounces read through Microsoft Graph are taken for automatic replies.** The raw bounce is a standard one (`multipart/report; report-type=delivery-status`, failed address with `Status: 5.4.1`, our Message-ID), and `matching.py` handles it. But bounce or not is decided from Graph's separate header list, before the raw message is fetched, and not checked again; without `Content-Type` in that list the same message becomes an automatic reply (reproduced locally; what Graph really sent is not seen). The address is not marked, the airport is not paused, the Dashboard says 0, and it would keep being emailed. Manual Entry offers the report as a reply | Send to an address that does not exist, Fetch now | fixed, `89ab0ba`; seen working on the live site 2026-12-25 |
| 25 | 9.6 | API: `jobs/parsing.py`, `reply_text`, `cut_quoted` | **Replies from Gmail lose values.** Gmail breaks long lines in the plain-text copy of the email, and the reader takes that copy and reads each line alone: "…, 98765" / "00022" lost the ATC phone, "Test Handling Ltd," / "reply.gha@…" lost the organisation's name. Both are marked high confidence. The HTML copy of the same email has every line whole. Tried with realistic answers to every question (lines over about 77 characters): also phones of AOCC, security and SATCO contacts (one cut to "+91 98765" and kept), names of GHA, catering and MRO, a bank account holder and branch cut short, and an account written on one line dropped; 8 of 14 cases wrong, none marked for checking. "By replying to the email" is the live setting. One more case with a made-up quote (not seen live): when Gmail also breaks its "On … <address> wrote:" line, the quote is not cut there and our own reply address is saved as a contact of the last question | Send the `TSTC` test reply from Gmail | fixed, `b9c1468` (B120); seen working on the live site 2026-12-26, with Gmail's broken "On … wrote:" line too |
| 26 | 9.6, 10.1 | UI: `AnswerSetSections.tsx`, `sliceOf` | **Files sent with an email reply do not show on the answers page.** Files without a question are filtered out, and a reply's files never have one. They show only on the reply's page and in Manual Entry | Review a reply with attachments | fixed, Frontend-onboarding `d1e07fc`: listed in an Attachments card; seen working on the live site 2026-12-25; also on the reply's page and the airport page, `95b4046`, seen working 2026-12-26 |
| 15 | 9.10 | API and form | **The slot format document drops out of the current answers at the next save.** The form neither shows it nor warns; the old version keeps it. Decide: a form replaces the whole set today (B36); cheques are carried over (B78) | Attach a file to Slot format, save; Manual Entry again, save | fixed, `7754235`, Frontend-onboarding `54fa17e` (B121); seen working on the live site 2026-12-26 |
| 4 | 6.3, 12.2 | UI: `History.tsx`; API: `services/history_views.py` | **Views of bank details never show in History**, also with "Also show records created and data viewed" on. The API leaves out views unless asked for them by name, and no page shows the bank access log. They are recorded (from the code) | Use an eye button, then History with the switch on | fixed, Frontend-onboarding `1c4cca1` (B125); seen working locally 2026-12-29 |
| 6 | 10.6 | UI | **No button to record a bank check.** Settings says a person records the result; only the API can (`POST /bank-accounts/{id}/manual-validation`) | Open an answer set's bank account | open |

## Medium

| # | Step | Where | Issue | How to repeat | Status |
|---|---|---|---|---|---|
| 2 | 7.1 | API: `jobs/scheduler.py`; UI: Mailing card, Dashboard | **No reason is shown when the server's setup blocks sending.** The page says "Request on …" and the Dashboard shows the scheduler as "Succeeded", but nothing is queued. Only while the server's `.env` is incomplete | Leave a company detail out of `.env`, automatic mailing on | open |
| 28 | 3.4 | UI: `AuthProvider.tsx` | Security: Log out works only in its own tab. Another open tab kept showing data and loaded History; its access token lives up to 15 minutes | Open two tabs, log out in one, use the other | open |
| 29 | 3.9 | UI: login page | "Forgot Password?" is offered but does not exist on this server: Send OTP answers "Not found.", as if the address were unknown | Login page → Forgot Password? | open |
| 22 | 9.5 | Form | The thank-you page says to open the link again and send the answers once more if anything changes, but the form opens empty until a set is confirmed. An airport that sends only its correction leaves its other answers blank | Submit, open the link again before the review | fixed (B126); seen working locally 2026-12-29 |
| 21 | 9.7 | API: `services/forwarding.py`; UI | When a forward cannot be done, the sender is not told. Seen with the sender's own address; from the code also for a wrong address or the limit. The reply's page then says "No email address was found in the message", though one was typed | Forward to a Colleague with your own address | open |
| 16 | 9.10, 10.1 | UI: `AnswerSetSections.tsx` | The answers page says "None attached" for the cheque of a kept account; the airport page shows it (`earlierAttachments` is not used here) | Keep an account that has a cheque, save, open the answers | fixed, Frontend-onboarding `54fa17e` (B121); seen working on the live site 2026-12-26 |
| 3 | 4.5 | API: `core/settings_registry.py`, `_check_window`; UI | Stop time before start time: the message appears under **Sending starts at**, not the changed row, and reads "must be before mailing.window_end" | Sending stops at = 09:00, Save | open |
| 9 | 5.9 | API: `services/imports.py` | A wrong email address in the Excel file gets no warning in the preview (`wrong@@x`). From the code: it is dropped, and with no other address the airport becomes not contactable | Import a row with a wrong address | open |
| 11 | 13.1 | UI | At 375 px wide, Emails, Bank notices, AI usage and Access are wider than the screen (Access by 383 px) | Open them on a phone | open |

## Low

| # | Step | Where | Issue | How to repeat | Status |
|---|---|---|---|---|---|
| 14 | 9.10 | API and form | **An empty form (0 of 14 answered) can be saved and confirmed.** The airport then shows "Up to date" with everything "Not answered". Decide: every question is optional today (D4) | Manual Entry on an airport without answers, save at once | fixed, B128 (was High: the airport's own form still waits for review, and it can be entered again) |
| 5 | 10.6 | UI, and server setup | Without an IFSC list every bank account shows a red "Check failed" and a bank warning, with no reason given | Save any account | open |
| 24 | 12.5 | UI: AI usage, reply page | A failed AI read shows only "Failed", never why. It works since the server's OpenAI key was replaced | Let an AI read fail | open |
| 1 | 7.2 | UI: `AirportDetail.tsx`, `START_ERRORS` | "Start a cycle now" shows the server setting's name (`ONBOARDING_WEBSITE_URL`) when a company detail is missing: its list of plain messages has no line for `company_details_missing`. Send reminder and follow-ups have one. Only while the server's `.env` is incomplete | As issue 2, then Start a cycle now | open |
| 12 | 9.2 | Form and API | An Indian phone number with 5 digits is accepted and saved; the vendors card asks for 10 | Type 98765 as a phone number | open |
| 23 | 7.8 | UI, API | An email withdrawn by Cancel cycle shows as "Could not be sent" and counts in red as "Not delivered". Decide: withdrawn emails count as failed today (B71) | Start a cycle, cancel it at once | open |
| 18 | 7.4 | UI | The Emails page numbers reminders one too high: the first is "Reminder 2" | Send a reminder | open |
| 19 | 8.1 | UI: `MailingCard.tsx` | The card says "Reminder on 27 Dec 2026", a Sunday without sending; the popup says 28 Dec, the day it can go | A reminder due on a weekend | open |
| 8 | 9.10, 12.2 | API: `services/manual_entry.py`, `AFFIRMATION` | History says "Entered by hand from the airport's reply" although "Not from an email" was chosen | Manual Entry without a reply | open |
| 7 | 12.2 | UI: `historyLabels.ts` | A raw name is shown: "Answer set: answers.landing_parking_restrictions" | Save a parking restriction, open History | open |
| 10 | 5.9 | UI: `Import.tsx` | A cancelled import is listed as "1 added", though nothing was saved | Cancel an import | open |
| 13 | 9.3 | Form: `form.js` | "Please correct the 2 fields marked in red" stays after the mistakes are corrected, behind the confirm dialog | Submit with mistakes, correct them, submit | open |
| 17 | 9.10 | Form: `form.css` | Phone boxes in the organisation rows cut the number off ("987650" of 9876500003) at about 1,000 px wide | Open the form in a narrow window | open |
| 27 | 3.5 | UI: `AddAdminModal.tsx` | When the browser blocks copying, the message says to select the password and copy it, but it is hidden as dots. It should say to press the eye first | Add admin → Generate → Copy in the desktop app's browser | open |
| 30 | 11.6 | UI: `bounce.ts` | The reason shown for a mailbox that does not exist is "Their mail server refused the email (blocked by their rules or taken as spam)": Microsoft 365 answers an unknown address with `550 5.4.1 Recipient address rejected: Access denied`; `5.4.1` is not in the list of codes, so the words "access denied" decide. A reader would look for a spam problem instead of a wrong address | Email an address that does not exist at a Microsoft 365 domain | fixed, Frontend-onboarding `d1e07fc`: the part in brackets is removed; seen working on the live site 2026-12-25 |

## Server setup, not code

| Setting | State | Needed for |
|---|---|---|
| `ONBOARDING_CIN`, `ONBOARDING_GSTIN`, `ONBOARDING_CONTACT_PHONE` | Look like sample values (seen in an email preview) | Real values before real airports: they are printed in every request |
| `IFSC_DATA_FILE` | Not set | Bank checks (issue 5) |
| `ONBOARDING_WEBSITE_URL`, `OPENAI_API_KEY` | Fixed on 2026-12-25 | Sending, AI reading |

## Not tested

The wrong-password message, an answer from an address that is not a contact, AI reading answers in free words, a second
superadmin, Zoho Forms (no form link), a name mismatch on a bank account (no bank check service).
