# End-to-end test plan: airport onboarding

| | |
|---|---|
| Written | 2026-12-25 |
| Status | **Main test finished, 2026-12-25 8:30 pm.** Not tested: wrong-password message (3.3, ask the user), an answer from a non-contact (9.7, 9.8), a reply in free words for AI (9.6), inbox look (7.3), Zoho (9.11), a second superadmin (3.8). Next: fix the bugs, then clean-up (14.3). |
| Versions | PyServices `b154e37`, migration 0016 · Frontend-onboarding `738074f` |
| Where | The live test site, through the in-app browser: `https://airport-intelligence-simplyfly.tychons.com` (API `https://simplyfly-py.tychons.com`) |
| Who | Claude does every step except those marked **User** |

Why the live site: it is empty, and its mailbox and worker are the real ones. The local worker must stay off, or both
would read the same mailbox.

## 1. Rules while testing

- Email only to **kabilesh.j@tychons.com**: the user's decision of 2026-12-25, so no further question before sending
  (about 15 emails). The one exception is the bounce test (section 11), to an address in the user's own domain that does
  not exist: `no-such-mailbox-e2e@tychons.com`, approved by the user on 2026-12-25, two emails at most.
- "Send emails" **stays on** (user, 2026-12-25). So a new airport's first request goes out at once, outside sending hours
  too: check its recipient before switching its automatic mailing on. Do not import real airports during the test.
- Answer the hosted form by hand in the browser, as an airport would, and only **after 2 reminders** were sent (user).
- Only the test airports `TSTA` and `TSTB`, with made-up answers and bank details. Never open or change real airports.
- Never type a password, a client secret or a key. The user signs in, and creates accounts.
- Write down each setting before changing it and put it back after (section 14).
- No code changes while testing. A bug is written into `e2e-issues.md` with its steps, and fixed only after the user says so.
- Result per step: `PASS`, `FAIL` (what happened), `BLOCKED` (why) or `SKIPPED` (why). Never mark a step PASS from the
  code alone.
- What was sent and saved stays in History, which cannot be deleted. That is accepted for this test site.

## 2. Before starting

| # | Step | Expected | Result |
|---|---|---|---|
| 2.1 | Run the full backend suite locally: `uv run pytest -m "not db"` beside one `uv run pytest -m db` | All pass | PASS: 748 + 1519 passed, 3 skipped |
| 2.2 | `ruff check`, `ruff format --check`, `tsc -b`, `eslint`, `vite build` | Clean | PASS (1 eslint warning in `Login.tsx`) |
| 2.3 | Live `/api/v1/health` | `ok` for database, nodeAdmins and worker | PASS |
| 2.4 | "Send emails" is on, and no airport but the test ones exists | On (user's decision) | PASS |
| 2.5 | **User:** confirm the local worker is not running | | PASS: no worker or API process found on this PC |

## 3. Sign-in and access

| # | Step | Expected | Result |
|---|---|---|---|
| 3.1 | Open an inner page signed out | Login page, then back to the app after signing in (**User** signs in) | PASS; after signing in the Dashboard opens (built that way; the page asked for is not remembered) |
| 3.2 | Refresh every page, wait past the access token's life | Still signed in, no error | PASS for reloads; token expiry not waited for |
| 3.3 | Wrong password once (**User**) | One plain message; no hint whether the email exists | |
| 3.4 | Log out | Login page; the Back button shows no data | PASS in the same tab, Back shows no data. Other tabs: bug 28 |
| 3.5 | **User:** Access → Add admin (a second address of theirs) | Listed as admin; sign-in works | PASS: created by the user (Kabilesh J, kabilesh.j). Starts without onboarding access. Sign-in PASS. Copy message: bug 27 |
| 3.6 | Permissions: switch one off and on for that admin, change a default | Saved, tagged as different from the default, in History | PASS: onboarding access on, Send reminders off and on, Add and edit airports on; each with a reason and a Changed tag. Changing a default for all admins: not tried |
| 3.7 | **User:** sign in as that admin | Only allowed pages and buttons; no Access page, no superadmin-only settings | PASS: no Access, Settings, AI usage, Exports or Import, not in the menu and not by address; no Delete, Pause or mailing switches |
| 3.8 | Superadmins: confirm and revoke the second account | Asked for a reason; the last superadmin cannot be removed | PARTLY: Remove asks for a reason (opened and cancelled). Not tried: a second superadmin, and removing the last one live, which the backend suite covers |
| 3.9 | "Forgot Password?" | Known gap: does not work with this login. Record what the page says | As known: Send OTP says only "Not found." for any address (bug 29) |

## 4. Settings

| # | Step | Expected | Result |
|---|---|---|---|
| 4.1 | Mail provider card | Provider, mailbox and "in use" shown; the secret is never shown | PASS |
| 4.2 | Test connection | Success toast within a minute | PASS |
| 4.3 | Change one setting of each kind (switch, number, choice, days, dates, text), then Undo | Marked "Not saved"; Undo restores it | PASS (dates not tried) |
| 4.4 | Save one with a reason; then Reset to default | Confirmation shows old and new; History has both with the reason | PASS |
| 4.5 | A value out of range | Plain message with the setting's name; no API words | FAIL: bug 3 (`25:99` alone is fine) |
| 4.6 | Reminders per request 2 → 3 → 0 → 2, type a two-digit number | Boxes follow; 0 says no reminders are sent | PASS |
| 4.7 | Template preview: each email, newest and an older version | Opens; nothing is sent | PASS: web form newest and version 1 read; the other three opened only |
| 4.8 | Everything put back | Same values as before | PASS: all back at default, 7:20 pm; Send emails left on |

## 5. Airports and recipients

| # | Step | Expected | Result |
|---|---|---|---|
| 5.1 | Add `TSTA` with automatic mailing **off** | Airport page opens | PASS |
| 5.2 | Add it again; add one with a wrong ICAO code | Refused with a plain message, nothing created | PASS |
| 5.3 | Edit the details; edit the same airport in a second tab with the old copy | Saved; the second tab is told someone else changed it | PASS |
| 5.4 | Add the recipient (To); add the same address again; a wrong address | Added; the others refused | PASS |
| 5.5 | Edit, To ↔ CC, do not contact and back, delete a second recipient | Each shown at once and in History | PASS |
| 5.6 | List: search, sort, every filter, paging, deleted airports | Right rows; filters stay in the address bar | PASS (paging not tested: 3 airports; deleted list only seen empty) |
| 5.7 | Delete `TSTB`, then restore it | Gone, then back with mailing paused | PASS |
| 5.8 | Import an Excel with 2 made-up airports (`TSTB` changed, `TSTC` new): preview, decide per row, apply | Preview matches the file; only chosen rows change. *Never tested before* | PASS |
| 5.9 | Import a file with mistakes; cancel an import | Row errors named; cancel changes nothing | PASS, with bugs 9 and 10 |

## 6. Third-party vendors

| # | Step | Expected | Result |
|---|---|---|---|
| 6.1 | Add one per list; a row without email and phone | Saved; refused with a message | PASS |
| 6.2 | Add bank details; IFSC too short; holder missing | Saved and masked; refused with a message | PASS |
| 6.3 | Eye button on each value | Full value, hidden again after 30 seconds, look recorded in History | Reveal and hide PASS; History FAIL: bug 4 |
| 6.4 | Replace, Remove, Undo, Keep the saved ones | As labelled; the old number never appears in the form | PASS |
| 6.5 | As the admin without "Show full bank details" (3.7) | Masked only, no bank buttons, cannot delete that vendor | PASS: masked, no eye, no bank buttons, the vendor with bank details cannot be removed (says why), the full number is not in the page |
| 6.6 | Remove a vendor | Gone from the card, kept in History | PASS |

## 7. Sending (real email)

The main run, in this order: request (7.2) → reminder 1 and 2 (8.5) → one more past the limit (8.6) → fill the form by hand
(section 9) → review (section 10).

| # | Step | Expected | Result |
|---|---|---|---|
| 7.1 | Mailing card of `TSTA` before its first email | Right state; no sending-window note without reason. The "switched off in Settings" note is not tested, as sending stays on | PASS once the server was set up; before that FAIL: bug 2 |
| 7.2 | Start a cycle now | "Sending now…", then the last-sent time by itself; status Awaiting answer | PASS: `TSTA`'s first request went out by itself (scheduler, 7:08 pm); by hand on `TSTB` and `TSTC` |
| 7.3 | **User:** check the inbox | Arrived, not in spam, looks right on phone and desktop | |
| 7.4 | Emails page and the email's own page | Sent, right recipient, preview opens | PASS, numbering: bug 18; preview read for the follow-up only |
| 7.5 | Form link in the email (web form template) | Starts with `https://simplyfly-py.tychons.com/f/` and opens the form | PASS (`TSTA`, last reminder) |
| 7.6 | One request with each template: reply, web form, Zoho | Right content in each | Web form (`TSTA`, `TSTB`) and reply (`TSTC`) sent; content to be checked in the inbox. Zoho BLOCKED: no form link |
| 7.7 | Pause with a date and a reason, then resume | Shown on the card; nothing sent while paused | PASS, but nothing was due while paused |
| 7.8 | Cancel a cycle | Closed with its reason; next email planned | PASS: cancelled before it was sent, the waiting email was withdrawn; bug 23 |

## 8. Next email and reminders

| # | Step | Expected | Result |
|---|---|---|---|
| 8.1 | After a request: reminders at the default | Right dates, days without sending skipped | PASS in the popup; the card shows a Sunday: bug 19 |
| 8.2 | Popup: custom list, 3 reminders, days and dates | Days and dates follow each other; saved; "Own reminders (days)" in History | PASS |
| 8.3 | Pick a day for the next email, then Back to automatic | "set by hand", then the automatic date | PASS |
| 8.4 | Calendar | Past days, weekends, days off, and today after hours cannot be picked | PASS for past days and the weekend |
| 8.5 | Send reminders by hand until the list is used up | Counted; then "Nothing planned / All reminders sent" | PASS |
| 8.6 | One more past the limit | Warning first, then sent | PASS |
| 8.7 | Revalidation: default, days, date | Card and list show the new date | Days and default PASS; date needs a confirmed answer |
| 8.8 | Leave one reminder due the next sending day (1 day) | The worker sends it by itself. *Needs a second day; never seen live* | OPEN: all reminders of `TSTA` are used up. Automatic sending itself was seen with 7.2 |

## 9. The airport answers

| # | Step | Expected | Result |
|---|---|---|---|
| 9.1 | After 2 reminders, from the link in the last email: hosted form, fill every question with made-up values, on desktop and phone width | Progress count right; rows add and remove | PASS: 14 of 14 filled at desktop width; phone width checked for overflow and looks only |
| 9.2 | Phone: 13 digits, `+91` pasted, leading 0, another country | Kept to the right 10 digits; no cap for other countries | PASS on the Manual Entry form (same form); bug 12 |
| 9.3 | IFSC sample and a wrong IFSC; wrong email; PDF over 5 MB; a `.txt` file | Sample shown; each refused beside its box | PASS on the Manual Entry form (same form); bug 13 |
| 9.4 | Submit: affirmation, then the thank-you page | Reference shown; answers in Review queue | PASS |
| 9.5 | Open the link again; a made-up link | Used-link page; "Form not found" | Made-up link PASS. The airport's link can be used again by design; bug 22 |
| 9.6 | **User:** reply to the request by email with answers and an attachment | Matched to `TSTA`, read into answers, attachment opens | Three replies on `TSTC`: matched, read by the rules, 12 answers each; files fetched (3 and 2). Outlook reply PASS; Gmail reply FAIL: bug 25. Files on the answers page: bug 26. Answers in free words (AI): OPEN |
| 9.7 | **User:** forward the request to a colleague (own second address) as the email explains | Forward email arrives; the colleague's answer is flagged "not a contact"; Add as contact works | PASS: second address added as CC ("Forwarded contact"), the forward sent at 7:39 pm, and that colleague's answer came in for review. First try with the sender's own address: bug 21. An answer from an address that is no contact: OPEN |
| 9.8 | **User:** a reply from an unrelated address | Under Replies "To match"; Match and Ignore both work | Match and Ignore PASS on the old Graph test email. A reply from an unrelated address: OPEN |
| 9.9 | Fetch now on Replies | Mailbox time updates | PASS |
| 9.10 | Manual Entry on the airport page, with and without a reply | Saved as confirmed answers; the cycle closes | PASS without a reply (7 saves), for an open request (it closed), and from a reply twice, the second time with its files (one put under Slot format). Bugs 14 to 17. Name mismatch: BLOCKED (no bank check service). 2-hour expiry not waited for |
| 9.11 | Zoho Forms: a submission, then Match to an airport | Listed and matched. **User** submits the Zoho form; BLOCKED without a form link. *Never tested before* | BLOCKED: no Zoho form link |

## 10. Review and bank checks

| # | Step | Expected | Result |
|---|---|---|---|
| 10.1 | Open an answer set | Every answer, contact and file; low-confidence marks | PASS; low-confidence marks need an emailed reply |
| 10.2 | Correct an answer; confirm | New version is current; next revalidation planned | PASS: corrected, version 1, revalidation 23 Feb 2027 |
| 10.3 | Second set for the same airport | Changes against the current one are marked | PASS: changed, unchanged and same account marked right |
| 10.4 | Reject one with a reason | Request open again; current answers unchanged. *Never tested before* | PASS twice: before a confirmed set (request open again) and after (version 1 stays, revalidation date kept) |
| 10.5 | Ask for missing answers (follow-up): approve one, discard one | Approved one is sent; its answers come in | PASS: one discarded, one approved and sent; a note with a bank number refused. The answer to it: OPEN |
| 10.6 | Bank account: IFSC lookup, manual result, name mismatch accepted with a reason | Status and History right | FAIL: bugs 5 and 6 |
| 10.7 | Bank notice: approve one, discard one | Approved one is sent, discarded one is not | BLOCKED: no bank check can find a problem yet (bug 5) |
| 10.8 | Eye buttons on the airport's bank values | As 6.3 | PASS (30-second hide not timed here; History: bug 4) |

## 11. Bounces

On `TSTB`, so `TSTA` is not disturbed. Address: `no-such-mailbox-e2e@tychons.com` (must not exist; if tychons.com accepts
mail for any name, nothing bounces and the user picks another). Two real bounces at most.

| # | Step | Expected | Result |
|---|---|---|---|
| 11.1 | `TSTB` with two To addresses: kabilesh.j and the dead one. Start a cycle | One email, sent to both | PASS |
| 11.2 | Wait for the bounce, then Fetch now | Under Replies as a bounce, matched to `TSTB`; not listed as an answer | PASS after the fix `89ab0ba` (second bounce, 10:12 pm): "Bounced email", matched to `TSTB`, Ignored. First bounce: FAIL, bug 20 |
| 11.3 | Recipients card | The dead address is marked bounced with the reason; kabilesh.j is not. Mailing goes on | PASS after the fix: marked "Bounced" with a reason (its wording: bug 30); kabilesh.j not marked |
| 11.4 | Dashboard "Not delivered, last 7 days", the email's page, History | Counted once; bounced address named; change made by System | PASS after the fix: Dashboard "1 address still bouncing"; the email says "Partly bounced" and names the address; History: changed by System |
| 11.5 | Send a reminder | Goes to kabilesh.j only | Not sent. From the airport page: only kabilesh.j "Will be emailed", the dead address "Bounced" |
| 11.6 | Clear the bounce mark, make the dead address the only To, send a reminder | Second bounce | PASS after the fix: sent as a new request with the dead address as the only To, kabilesh.j as CC |
| 11.7 | After it: Mailing card | Paused by itself, "No To recipient"; nothing planned goes out; Send reminder is refused with a plain reason | PASS by a real bounce: paused by itself, "No usable To recipient", reminder button off |
| 11.8 | Make kabilesh.j a To again | The pause ends by itself | PASS by a real bounce: the pause ended at once |
| 11.9 | Setting "When no main address works" = send to the CC addresses; dead address as To, kabilesh.j as CC | Not paused; the email goes to kabilesh.j. Setting put back after | PASS (same way): the reminder went to kabilesh.j only |

## 12. Dashboard, History, exports, AI usage

| # | Step | Expected | Result |
|---|---|---|---|
| 12.1 | Dashboard numbers against the lists | Equal; every View link opens the right filtered page | PASS: the tiles and links open the right lists; bugs 20 and 23 change two numbers |
| 12.2 | History: filters, one change in detail | Every action of this test is there with who and why; sensitive values masked | FAIL: bugs 4, 7 and 8 |
| 12.3 | Restore an old value (preview, then restore) | Preview right; value back; restore recorded | Contacts PASS (Contact changes → Restore selected, new version). Other old values have no restore button (API only) |
| 12.4 | Exports: airports, recipients, answers, emails, history; bank with its password. Ask before downloading | Files open; bank file needs the password; recorded | PASS: 9 files read in the page and compared with the site; bank details masked in the answers file. The bank file needs a reason, is encrypted and shows its password once; it was not opened with the password |
| 12.5 | AI usage | Loads; a reply read by AI is counted (only if an AI key is set) | Loads PASS and counted the call, first call failed (bug 24). After the user set a new OpenAI key: PASS at 7:57 pm, cost $0.0001. That email held no answers, so reading answers written in free words is OPEN |

## 13. Whole-app checks

| # | Step | Expected | Result |
|---|---|---|---|
| 13.1 | Every page at phone, tablet and desktop width | Nothing cut off or overlapping | FAIL at phone width: bug 11. Tablet and desktop PASS |
| 13.2 | Console and network on every page | No errors but the 403 before signing in | PASS |
| 13.3 | Error messages met on the way | Plain words; no codes, field names or server names | FAIL: bugs 1 and 3 |
| 13.4 | API without signing in: one address of each group | 403, no data | PASS: 29 addresses, all 403 |
| 13.5 | Public pages: wrong, used and expired links | Same kind of answer, nothing about the inside | Wrong and used links PASS; expired not waited for |
| 13.6 | Airport's form and emails | No vendor data anywhere | PASS for the form; the follow-up email read has none |

## 14. Clean-up

| # | Step | Result |
|---|---|---|
| 14.1 | "Send emails" left on (user); ask again before real airports are imported | Left on |
| 14.2 | Every changed setting back to its noted value | DONE: all at default, checked 7:40 pm |
| 14.3 | Ask the user, then delete the test airports and remove the test admin | |
| 14.4 | Report: counts of PASS / FAIL / BLOCKED / SKIPPED, and the bug list | |

Settings noted before changing (name → value), all put back at 7:20 pm:

- Sending stops at → 17:00 (default); was 23:00 for the test. Sending starts at was stored
  with it as 10:00 (its default).
- How airports answer → By replying to the email (default); was Through our web form link for `TSTA` and `TSTB`.

State left behind: `TSTA` is up to date (version 1), automatic mailing on, revalidation 23 Feb 2027. `TSTB` is up to date, automatic mailing
off, the dead address set to Do not contact. `TSTC` is up to date, automatic mailing off, with the user's second address as CC.
The browser helpers are removed.

## 15. Bugs found

Moved to [`e2e-issues.md`](e2e-issues.md), with the same numbers ("bug 20" above is issue 20 there).

## 16. Not testable here, covered by the backend suite

Closing after 7 days without an answer, the daily and hourly limits, clean-up of old data, changing the encryption key,
two jobs at once, and every date rule longer than a day.
