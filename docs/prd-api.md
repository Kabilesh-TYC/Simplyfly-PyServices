# PRD — PyServices onboarding API and worker (build specification)

| | |
|---|---|
| Version | 2.3 · 2026-10-07 · replaces 2.1 (2026-10-06); 2.2.1 = request transactions and the connection pool (B19); 2.3 = several answers per question (B20); 2.3.1 = MS1 wiring against the built DB layer (B24), no endpoint change; 2.3.2 = MS1 review (B25); 2.3.3 = MS2 details (B26); 2.3.4 = MS2 review (B27); 2.3.5 = MS3 details (B28); 2.3.6 = MS3 review (B29); 2.3.7 = MS4 details (B30); 2.3.8 = MS4 review (B31); 2.3.9 = MS5 details (B32); 2.3.10 = MS5 review (B33); 2.3.11 = MS6 details (B34); 2.3.12 = MS6 review (B35); 2.3.13 = MS6 review, logic (B36); 2.3.14 = MS6 fix review (B37); 2.3.15 = review screen fields (B38); 2.3.16 = alsoUsedBy scope (B39); 2.3.17 = MS7 details (B40); 2.3.18 = MS8 details (B41); 2.3.19 = MS9 details (B42); 2.3.20 = onboarding module and access (B43); 2.3.21 = MS12 access gate (B44); 2.3.22 = operations pages in the module (B45); 2.3.23 = airport editing in the module (B46); 2.3.24 = history in the module (B47); 2.3.25 = airport-scoped history reads (B48); 2.3.26 = emails and exports in the module (B49); 2.3.27 = airports and cycles in the module (B50); 2.3.28 = OpenAI as the default AI provider (B51) and the AI usage page (B52); 2.3.29 = bank value reveal in the module (B53); 2.3.30 = one connection per request for Node lookups (B54) and the import apply re-check (B55); 2.3.31 = DB review fixes (B56-B65); 2.3.32 = forward to a colleague (B66); 2.3.33 = the forward email template (B67); 2.3.34 = company details checked before queueing, preview errors (B70); 2.3.35 = the weekly activity grid (B71); 2.3.36 = email previews as sandboxed HTML (B72); 2.3.37 = Zoho Forms (B73); 2.3.38 = three email templates (B74); 2.3.39 = follow-up on answers (B75); 2.3.40 = the hosted form redesigned, a cheque per bank account (B78); 2.3.41 = why a reply was ignored (B84); 2.3.42 = the airports XLSX export as the master list (B87); 2.3.43 = form submissions in the replies list (B88); 2.3.44 = answers entered on the hosted form by a person (B89); 2.3.45 = a manual entry for the request the airport did not answer (B90); 2.3.46 = the affirmation asked on submit (B91); 2.3.47 = the thank-you note (B92); 2.3.48 = no question list in the link and Zoho emails (B93); 2.3.49 = a version setting per request template (B94); 2.3.50 = a preview per template version (B95); 2.3.51 = no question list in the reply and forward emails (B96); 2.3.52 = no One-time / Every 60 days cards (B97); 2.3.53 = justified paragraphs (B98); 2.3.54 = the "Other ways to respond" box (B99); 2.3.55 = the forward callout (B100); 2.3.56 = Forward to a Colleague in the web form and Zoho emails (B101); 2.3.57 = answers from an address that is not a contact (B102); 2.3.58 = emails that read well as plain text (B103); 2.3.59 = the short form link `/f/{token}` (B115) |
| Status | Approved design — **build exactly as written** |
| Scope | HTTP API under `/api/v1` (platform + onboarding module, 18 groups + jobs), the worker process and its six jobs, the hosted form page, the sample admin view |
| Depends on | [`prd-database.md`](prd-database.md) v2.3.3 — tables (§7–§9 there), core services (§10 there), setting catalogue (§11), permission catalogue (§12). Referenced below as **DB §n**. |
| Reasons | [`decisions.md`](decisions.md). This document plus the DB PRD is everything needed to build; no other document is required. |

### Changes in v2.3.59 (2026-12-23, decision B115; no schema change)

- §21, §24.3: the form link in emails is `{PUBLIC_BASE_URL}/f/{form_token}`. The four §21 endpoints answer at
  `/f/{token}` as well as at `/api/v1/onboarding/public/forms/{token}`, which emails sent before still use. The token
  is unchanged (43 characters). `Module.root_router` mounts these routes outside `/api/v1`; nothing else is there.
- §28 item 4: the proxy also routes `/f/` to PyServices and masks it in its access log.

### Changes in v2.3.58 (2026-11-04, decision B103; no schema change)

- §24.3: the newest templates (reply 4, forward 3, link 3, `zoho` 2, `forward_link` 1, `forward_zoho` 1) get a text
  part laid out for reading (with the reply draft as an answer block in reply 4 and forward 3), the fallback lines
  under their buttons, and no preheader. Older versions are unchanged.

### Changes in v2.3.57 (2026-11-03, decision B102; no schema change)

- §4.5: `AnswerSetFlags.submittedByUnknown` (bool): `submitted_by_email` is set and is not the address (any case) of a
  live recipient of the set's airport. Read live, so adding the address as a recipient (§8.2) clears it. The module
  shows "Not a contact" next to the sender with "Add as contact" (`airports.edit`; §8.2 with the address filled in).
- §24.3: the forward point of `partials/other_ways.html.j2` adds "Please use this button rather than your mail app's
  Forward." (reply 4, forward 3, link 3, zoho 2, forward_link 1, forward_zoho 1).

### Changes in v2.3.56 (2026-11-03, decision B101; no schema change)

- §24.1, §24.3: link 3 and `zoho` 2 have the "Forward to a Colleague" button beside "Submit Airport Details"
  (`partials/forward_pair.html.j2`, a `mailto:` to the email's reply address with `-fwd`, as B66) and the "Other ways
  to respond" box with its forward point only. They now need the reply address (the sender always passes it).
- §24.1, B66: the forward email is the same kind as the email whose button was used
  (`forward_template_for`): a web form email or its forward → new template `forward_link` 1 (link 3 with the
  forwarded-by note and the B100 callout; its button opens the colleague's own hosted form), a Zoho Forms email or its
  forward → new template `forward_zoho` 1 (zoho 2 likewise; `render_context.zohoFormUrl` set, `?ref=` its own reply
  token) while `zoho_forms.form_url` is usable, anything else → `forward`. The hosted form and the Zoho webhook already
  accept forward emails (§21, §21a). No version setting for the two new templates (one version each).

### Changes in v2.3.55 (2026-11-03, decision B100; no schema change)

- §24.3: in forward 3 the callout above the buttons reads "As the concerned Point of Contact, please supply this
  information through the button below without delay." (`letter_intro` with `as_point_of_contact`); the other emails
  keep the letter's "We strongly compel you to direct this to the concerned Point of Contact…".

### Changes in v2.3.54 (2026-11-03, decision B99; no schema change)

- §24.3: in reply 4 and forward 3 the hint lines under the buttons and the Zoho line are one box,
  `partials/other_ways.html.j2`: "Other ways to respond" with "Reply button: opens an email with the questions ready to
  fill in.", "Not the right person? Press Forward to a Colleague, add their email and send. We will write to them
  directly." and, only when `zoho_form_url` is set, "Prefer a web form? Fill in the online form instead." (draft
  wording, client approval needed).

### Changes in v2.3.53 (2026-11-03, decision B98; no schema change)

- §24.1, §24.3-§24.5: every paragraph, heading, callout, notice and the signature are justified in link 3, `zoho` 2,
  reply 4 and forward 3, and in the new versions `bank_notice` 2 and `answers_followup` 2 (`TEMPLATES`; their text
  parts are unchanged). Older versions keep their alignment.

### Changes in v2.3.52 (2026-11-03, decision B97; no schema change)

- §24.3: link 3, `zoho` 2, reply 4 and forward 3 leave out the two cards "One-time · comprehensive data collection"
  and "Every 60 days · a brief automated revalidation email" at the top of the letter's closing
  (`partials/letter_outro.html.j2` with `no_stat_cards`); the paragraph that says the same stays. Older versions keep
  them.

### Changes in v2.3.51 (2026-11-03, decision B96; no schema change)

- §24.1, §24.3: reply 4 and forward 3 = the previous versions without the question list and its answer boxes, as
  B93 did for link and Zoho: the banking note stays under the buttons, the letter points at the reply, and the hint
  reads "Or simply press Reply and type your answers." Both buttons stay. DB §11: the version settings offer them.

### Changes in v2.3.50 (2026-11-03, decision B95; no schema change)

- §10, §10.6: `GET /templates/{key}/versions/{version}/preview` (`view`): a template version for a sample airport,
  rendered and served as §10.3 previews are; the module's Settings page shows it beside each version setting.

### Changes in v2.3.49 (2026-11-03, decision B94; no schema change)

- §24.1: `template_version` = `chosen_version(template_key, settings)`: the setting `template.version.<key>` (DB §11:
  reply, link, zoho, forward) when it names a released version, else the newest (`latest`, and bank notice / answers
  follow-up, which have no setting). Setting a released version rolls new emails back to it; emails already queued
  keep theirs. `settings_snapshot` holds every `template.*` value.

### Changes in v2.3.48 (2026-11-03, decision B93; no schema change)

- §24.1: `link` 3 and `zoho` 2 = the previous versions without the question list (the form asks the questions):
  the banking note stays under the first button, and the letter's two sentences that pointed at the list point at
  the form. New requests and reminders use them; link 2 and zoho 1 keep rendering as sent.

### Changes in v2.3.47 (2026-10-30, decision B92; no schema change)

- §21.4: on 201 the page replaces the form with a thank-you note (the airport, the reference, when received).

### Changes in v2.3.46 (2026-10-30, decision B91; no schema change)

- §21.4: the body takes `affirmed: bool` (true, else 422 `affirmed`, before any other effect): the airport confirms
  its answers are correct and complete. The page asks for it in a dialog once the inputs pass their checks (§21b.2
  likewise, with its own wording, instead of the card always shown).

### Changes in v2.3.45 (2026-10-30, decision B90; migration `0008`, DB §8.18)

- §21b.1: `GET …/manual-entry/replies` also returns `awaitingCycle` (the airport's open cycle while
  `awaiting_answer`, else null); `POST …/manual-entry` takes `cycleId?` (that cycle; not with `inboundEmailId`).
- §21b token lookup: a link for a cycle → 409 `request_closed` once the cycle no longer awaits an answer.
- §21b.2: the page names the request; §21b.4: a set for the cycle is linked to it and closes it; answers from a
  reply close the open cycle as before; answers from neither leave it open.

### Changes in v2.3.44 (2026-10-29, decision B89; migration `0007`, DB §8.18)

- New §21b: a person with `answers.review` enters an airport's answers on the hosted form from the airport page.
  §21b.1 `GET /airports/{id}/manual-entry/replies` (the replies whose answers are still to be entered) and
  `POST /airports/{id}/manual-entry` (a single-use link, 2 hours, optional reply); §21b.2 the page, framed by
  the admin app only; §21b.3 uploads and previews of the link's files and the reply's files; §21b.4 save: the set
  `admin_edit` / `manual` confirmed at once, the reply's sets waiting for review replaced, its files moved.
- Bank details change there only with `bank.reveal`; name mismatches keep or need an acknowledgement (as §11.9).

### Changes in v2.3.43 (2026-10-29, decision B88; no schema change)

- §14.1 `GET /replies` lists what airports send by every channel: inbound emails, hosted form submissions (their
  `hosted_form` answer sets) and Zoho Forms deliveries (§21a), newest first together; new query `source`.
- §4.8 `ReplyListItem`: `source`, `zohoStatus`, `zohoError`, `replaced`; `kind`, `fromAddress` and
  `processingStatus` may be null (a form's row).
- §6.1 `replies.unmatched` also counts the Zoho deliveries to assign (`unmatched`, `failed`).

### Changes in v2.3.42 (2026-10-29, decision B87; no schema change)

- §20.1 `airports` with `format=xlsx`: the master list's layout (the §19.2 airports sheet), which the import
  reads back; CSV unchanged.

### Changes in v2.3.41 (2026-10-29, decision B84; no schema change)

- §4.8 `ReplyDetail.ignored`: who ignored the reply, when and the reason (§14.6), read from that change set.

### Changes in v2.3.40 (2026-10-26, decision B78; DB PRD v2.3.13, migration `0006`)

- §21.1: the page redesigned (cards; a question's contacts or files shown only on Yes; "none available" / "not
  applicable" as checkboxes; the inputs of each contact category; add and remove rows; keep / replace / remove for an
  existing account; a cheque input per account; checks in the browser; errors next to the input).
- §21.4: `files[].position` — the bank account of a bank question's file. §21a: a Zoho file's `_<n>` is its account.
- §4.8 `Attachment.bankPosition`; §13.3 `bankPosition` in the body; §4.5 `AnswerSet.earlierAttachments`.

### Changes in v2.3.39 (2026-10-20, decision B75; DB PRD v2.3.11, migration `0005`)

- §11.10-§11.13 (new): follow-ups on answers — `POST` / `GET /answer-sets/{id}/followups`,
  `POST /followups/{emailId}/approve`, `POST /followups/{emailId}/discard`.
- §4.4 / §10.1: email kind `answers_followup`. §21a.1 step 4: Zoho `ref` matches it too. §23.3: its addresses (step
  4c) and its place in `send_order`. §24.1-§24.5: template `answers_followup` v1, its `render_context` and wording.
- §25 tests, §26 the answer-set page's Follow-ups card.

### Changes in v2.3.38 (2026-10-20, decision B74; no schema change)

- §24.1-§24.3: template `zoho` v1 — `template.active` chooses `reply`, `link` or `zoho`; only `zoho` emails get
  `render_context.zohoFormUrl` and link to Zoho (B73's extra line is no longer used).
- §9.6 / §9.8: 409 `zoho_form_url_missing` with `template.active = zoho` and no usable `zoho_forms.form_url`.
  §23.2 step 4: nothing queued meanwhile, one WARNING `scheduler_zoho_form_url_missing` per run.

### Changes in v2.3.37 (2026-10-16, decision B73; DB PRD v2.3.9, migration `0004`)

- §21a (new): Zoho Forms — `POST /webhooks/zoho-forms` (secret header, multipart, stored first, matched by the email's
  reply token in `ref`, answer set `zoho_form` / `form`) and `GET /zoho-submissions`, `GET /zoho-submissions/{id}`,
  `POST /zoho-submissions/{id}/assign`.
- §24.1-§24.3: template versions reply 3, forward 2, link 2 with the Zoho Forms link (setting `zoho_forms.form_url`);
  `render_context.zohoFormUrl`.
- §5.4: channel `zoho_form` labelled "Zoho Forms". §6.2: `answersSubmitted` counts `zoho_form` too. §23.8: retention
  step 3a. §23.9: re-encryption of the Zoho payloads. §2: `ZOHO_FORMS_WEBHOOK_SECRET`.

### Changes in v2.3.36 (2026-10-14, decision B72; Frontend only, no endpoint or schema change)

- §10.3, §26: the module shows email and bank-notice previews as rendered HTML in a sandboxed `srcdoc` iframe (with a
  "Text" toggle), no longer only as text. Reply bodies (§14) stay text only.

### Changes in v2.3.35 (2026-10-14, decision B71; new endpoint, no schema change)

- §6.2 (new): `GET /dashboard/week?from=YYYY-MM-DD` — one local week (Monday to Sunday in `mailing.timezone`), six
  activity rows with a count per day and a total, for the dashboard's weekly grid.

### Changes in v2.3.34 (2026-10-14, decision B70; no schema change)

- §9.6 / §9.8: last check → 409 `company_details_missing` when an `ONBOARDING_*` company detail the email needs is not
  set or not valid (the message names the settings, never values); nothing is created.
- §23.2 step 4: with a company detail missing nothing is queued (the send stays due); one warning per run.
- §10.3: a stored `render_context` without a value the template needs → 409 `cannot_render` (names the fields), not 500.

### Changes in v2.3.33 (2026-10-13, decision B67; no schema change)

- §24.1 / §24.2 / §24.3: forward emails use template `forward` v1 (reply v2 plus a note after the greeting naming
  who asked us to write); `render_context.forwardedBy`.

### Changes in v2.3.32 (2026-10-13, decision B66; DB PRD v2.3.8, migration `0003`)

- §24.1 / §24.3: reply template version 2 with a "Forward to a Colleague" button (a draft to the reply address
  with `-fwd` on its tag).
- §23.4.1 / §23.4.4: such a message is a `forward_request`; the inbox reader adds each typed address as a CC
  recipient (source `forwarded`) and queues a `forward` email to it.
- §23.3: a `forward` goes to its recipient only; withdrawn when that recipient is not usable.
- §4: `Recipient.source` `forwarded` + `sourceInboundEmailId`; `EmailListItem.kind` `forward`;
  `EmailDetail.forward`; `ReplyDetail.forwardResult`. §10.5 requeue and §14.5 assign rules for the new kinds.

### Changes in v2.3.31 (2026-10-13, decisions B56-B65; no endpoint or schema change)

- §23.7 / §23.1: a referenced provider check without a callback ends `error` `no_callback` after 24 h (B56).
- §23.2: the reminder limit counts from when the newest request / reminder ended (B57).
- §10.5: requeue of a request / reminder needs an `awaiting_answer` cycle with nothing else queued (B58).
- §15.1, §15.3, §20.1: the deleted-airport rule applies to every history read (B59).
- §19.3: decisions bump the import's `lock_version` (B60).
- §19.5: an address moved between the APD and TM columns moves the recipient (B61).
- §14.5: assign clears `ai_call_id` (B62).
- §17: a window edit stores both window keys (B63).
- §23.3: candidates page past skipped emails (B64); commit 2 locks only the email, follow-ups apart (B65).

### Changes in v2.3.30 (2026-10-12, decisions B54, B55; no endpoint or schema change)

- §3.6: Node `Admins` lookups made during a request run on the request's session (DB §10.10 `bound`), so a request
  never holds a second pooled connection (B54).
- §19.5: the apply transaction locks the airports of the `update` / `conflict` rows in id order and computes the
  fingerprint again; a difference → rollback, import back to `preview_ready`, 409 `data_changed` (B55).
- §25: tests for both (MS20).

### Changes in v2.3.29 (2026-10-09, decision B53; no endpoint or schema change)

- §26: bank values on the answer-set page can be revealed with `bank.reveal` (§12.2); hidden again on a second click, silently after 30 seconds, or when the page is left.

### Changes in v2.3.28 (2026-10-09, decisions B51, B52; no endpoint or schema change)

- AI defaults `openai` / `gpt-4o-mini` (DB §11 v2.3.5, MS19a).
- §26: AI usage page (MS19).
- §28 item 9 and §29 O18, O19: findings of the e2e mail test.

### Changes in v2.3.27 (2026-10-09, decision B50; Frontend only, no endpoint or schema change)

- §26: add, delete and restore airports; start and cancel cycles in the module (MS18).

### Changes in v2.3.26 (2026-10-09, decision B49; Frontend only, no endpoint or schema change)

- §26: an Emails page and exports in the module (MS17).

### Changes in v2.3.25 (2026-10-09, decision B48; read side only, no schema change)

- §4.8 `ChangeSetItem.actionCounts`; §15.1 filter `actions`; airport scope for §15.1 (`airportId`), §15.2 and
  §15.3 (`?airportId=`). Stored history is unchanged.

### Changes in v2.3.24 (2026-10-09, decision B47; Frontend only, no endpoint or schema change)

- §26: read-only history in the module, on the airport page and as a History page (MS15).

### Changes in v2.3.23 (2026-10-09, decision B46; Frontend only, no endpoint or schema change)

- §26: editing the airport, its recipients and its mailing on the airport detail page (MS14).

### Changes in v2.3.22 (2026-10-09, decision B45; Frontend only, no endpoint or schema change)

- §26: Import, Settings, Replies and Bank notices pages in the onboarding module (MS13).

### Changes in v2.3.21 (2026-10-09, decision B44; MS12 access gate, DB PRD v2.3.4 drops two CHECKs)

- §3.2 **Access gate**: every logged-in onboarding route needs `view`, enforced once on the router.
- §5.3 `/my-permissions` needs no `view`; `permissions` is empty without it.
- §6.1 `superadmins.awaitingConfirmation` for confirmed superadmins.
- §16: `view` may be set to `false` (defaults and overrides); `alwaysOn` is `false` for every key.
- DB §12: `view` admin default ❌, not always on; migration `0002_view_grantable` drops `ck_cpd_view_always_on`
  and `ck_cap_view_always_on`.

### Changes in v2.3.20 (2026-10-09, decision B43; Frontend module and access, no schema change)

- §26 rewritten: the onboarding module in its own tab, the Access page, `view` shown as the access switch.
- N6 (superadmin confirmation) stays. `view` becomes the access gate (off by default, required by every
  onboarding endpoint except the public form) and the dashboard gets a waiting-superadmin count: specified
  with MS12 (PyServices); until then `view` stays always on.

### Changes in v2.3.19 (2026-10-09, decision B42; MS9 details and MS8 review, no schema change)

- §15.1 / §15.3 / §15.4: query `module` (`onboarding` default, `core`); module `core` change sets (settings,
  permissions, superadmins) are shown to confirmed superadmins only.
- §15.3 `restorable`: a `core_admin_permissions` row is restorable only while its override row exists.
- §15.5: a restored pause is an admin pause (it goes through `pause_mailing`).
- §20.2: `airportIds` and `reason` rules; the `exported` row's exact details.
- §14.7: reprocess clears `ai_call_id`.
- §23.5 / §23.6: the AI call between two transactions; the unit of AI filling is the question; no price or no key →
  `error` row, no call.

### Changes in v2.3.18 (2026-10-09, decision B41; MS8 details and MS7 review, no endpoint or schema change)

- §15.5: a restore goes through the record's own edit service (its validation and side effects); pause columns are
  restored together; an answer-set restore copies version N's content, bank accounts included.
- §17: `bank_validation.provider` choices are computed from the provider registry.
- §23.1 `has_work` (bank_validation): an interrupted provider check counts as work.
- §23.7 step 6: adding an account to a notice awaiting approval bumps the notice's `lock_version`.

### Changes in v2.3.17 (2026-10-09, decision B40; MS7 details, no endpoint or schema change)

- §23.7 step 2 / step 6 / §23.1 `has_work`: a removed account's check ends `error` `account_removed` (DB §8.13)
  without a call, and the account never gets a notice; nor does an account of a deleted airport.
- §23.7 step 3 / step 6: the follow-up row and the notice only for a validation that is still the account's latest.
- §23.7 step 5 / §12.6 / §12.10: a result written to the account clears `mismatch_ack_*` (B37).
- §12.5 / §12.6: 409 `wrong_state` for a removed account; §12.6 ends the account's other `queued` validations
  `superseded`.
- §12.5 / §23.7 step 4 "this month": local month of `mailing.timezone` by `requested_at`, as §6 `bankValidationSpend`.
- §12.10 is mounted without the login dependency; §24.1 `queue_email` takes `bank_notice`.

### Changes in v2.3.16 (2026-10-09, decision B39; no endpoint or schema change)

- `alsoUsedBy` (§4.7) ignores rejected answer sets and deleted airports.

### Changes in v2.3.15 (2026-10-09, decision B38; two additive response fields, no schema change)

- `Comparison.refreshOnConfirm` (§4.5): the questions confirm will take from the current set (B36/B37).
- `BankAccountMasked.meta` (§4.7): the account's `field_meta` entry (source, confidence).

### Changes in v2.3.14 (2026-10-09, decision B37; MS6 fix review, no endpoint or schema change)

- §11.5 (B36 refresh): for email replies a question the reply left empty is refreshed too, not only one with
  carried values.

### Changes in v2.3.13 (2026-10-08, decision B36; MS6 review, no endpoint or schema change)

- §11.5 / §11.9: confirming ends the system's "no response" pause; parts carried over from an older current set are
  refreshed from the airport's current set before confirming.
- §6: `bouncedRecipients` counts live airports only.

### Changes in v2.3.12 (2026-10-08, decision B35; MS6 review, no endpoint or schema change)

- §11.9: mismatch acknowledgements also cover a based-on account that the request changes (copied or sent), so an
  account in `name_mismatch` can be edited.

### Changes in v2.3.11 (2026-10-08, decision B34; written before MS6, no endpoint or schema change)

- §11.4: how a bank correction changes an existing account, when §23.7 step 1 runs again (also for a new holder name,
  B14), and what happens to the account's older validations.
- §11.6: the reject endpoint recalculates the airport's next send.
- §11.9: which cycle an admin-edit set gets, its `field_meta`, acks and raw payload; who builds `BankAccountMasked`.

### Changes in v2.3.10 (2026-10-08, decision B33; MS5 review, no endpoint or schema change)

- Inbox reader: every error of one message except an outage skips that message; only the outage errors stop the
  folder (§23.4 step 5).
- Carry-over works per question, never per answer key or contact category (§23.5).

### Changes in v2.3.9 (2026-10-08, decision B32; written before MS5, no endpoint or schema change)

- Which milestone builds the shared pieces of §23.5 / §23.7 step 1 / §11.1, and how they behave before MS7 and MS9
  (§23.5).

### Changes in v2.3.8 (2026-10-08, decision B31; MS4 review, no endpoint or schema change)

- Sender: a failure before the server saw the message for a reason outside the email (connect, TLS, login, MAIL FROM,
  mailer or reply address not configured) puts the email back to `queued` without using an attempt and stops the run
  (§23.3).
- §9.6 on a deleted airport → 404 (B26), not `not_mailable`.

### Changes in v2.3.7 (2026-10-08, decision B30; written before MS4, no endpoint or schema change)

- The worker runs only the jobs built so far; the others are added by their milestones (§23.1).
- `bank_notice` joins `TEMPLATES` with its files in MS7; the HTML-to-text helper is built once in MS4 (§24.1, §24.3).
- Preview placeholders bypass the context's address and URL validation; the dev test-email route passes a
  `message_id` (§24.3, §22).

### Changes in v2.3.6 (2026-10-08, decision B29; MS3 review, no endpoint or schema change)

- The preview fingerprint also covers the ICAOs and IATAs the file uses, so an airport added, deleted or given an IATA
  after the preview gives 409 `data_changed` instead of a `failed` apply (§19.2 step 8).

### Changes in v2.3.5 (2026-10-08, decision B28; written before MS3, no endpoint or schema change)

- Import `counts` defined; Excel recipients' designation and name; the stored email sets an import compares (§19, §19.2,
  §19.5).
- Required and too-long airport cells → `skip`; IATA uniqueness includes deleted airports and repeats in the file;
  one address in both email columns → APD only (§19.2).
- Changes-sheet ICAO resolution and deleted airports; parse-error texts; `GET /imports/{id}/file` logging (§19, §19.1,
  §19.2).

### Changes in v2.3.4 (2026-10-08, decision B27; MS2 review, no endpoint or schema change)

- Restorable fields of airports and recipients = the fields a person edits through §7.5 / §8.3–§8.5 (§15.5).
- §8.3–§8.6 on a deleted recipient → 409 `wrong_state`; `warnings` omitted when there is none (§8).
- System pauses of §8.8 and §7.7 do not bump the mailing row's `lockVersion`; §7.6 history rows listed (§7.6, §8.8).

### Changes in v2.3.3 (2026-10-08, decision B26; written before MS2, no endpoint or schema change)

- `daily_limit_reached` blocker condition written out (§4.2).
- `ChangeSetItem.summary` lines for rows without an old or new value (§4.8).
- A deleted airport: reads 404 without `records.delete`, writes 404 for everyone except delete / restore (§7.3).
- `notContactableReason` is cleared when an airport becomes contactable (§7.5).
- `restorable` written out (§15.3).

### Changes in v2.3.2 (2026-10-08, decision B25; MS1 review, no endpoint change)

- 422 messages: the exact rule that keeps input out of them, and client dict keys masked in `field` (§3.1).
- Check order: content type (415) and JSON syntax (400) come before the permission check; field validation (422)
  after it (§3.2).

### Changes in v2.3.1 (2026-10-08, decision B24; written before MS1, no endpoint or schema change)

- `current_user` takes its session as `DbSession`: with the default scope FastAPI would open a second session for the
  same request (verified on FastAPI 0.142.1). Wiring of the Node directory, the token secret, the `Actor` and the
  permission service written out (§3.2).
- Dev-only routes keep their `{"error": …}` body; 405 `method_not_allowed`; a request that matches no route logs
  `route: null` (§3.3, §3.7).
- Start-up checks run in the app's lifespan (`check_settings`, then `check_schema`); health checks never raise (§5.1).

### Changes in v2.3 (2026-10-07)

Decision B20 (several answers per question). The reply email (`template.active` = `reply`, E3) is the default, so the
rules parser of §23.5 is the main way answers arrive; it must never lose or mix values.

- Bank questions 4.1 and 4.2 accept up to 3 accounts each (4.3 stays ≤ 10); positions follow the airport's order, no
  account is preferred (§4.6, §11.1; DB `ck_oba_position`).
- Parser: in every bank question a repeated `account holder name`, or a sub-field that already has a value, starts
  the next account, so two accounts are never mixed (§23.5 rule 4).
- Parser: every email and phone on a contact line is kept — several values give several contacts with the same
  organisation (was: first email and first phone only) (§23.5 rule 5).
- One billing email per account: a value with several addresses keeps the first valid one, `field_meta` `low` (§23.5
  rule 6); a repeated billing email stays on its account; an account without holder name and account number is
  dropped (rule 4). A line split into several contacts is flagged `low` (the email–phone pairing is a guess) (rule 5).
- Carry-over of bank accounts is per purpose: a reply with any account for a purpose copies none of the current
  accounts of that purpose (§23.5, B13).
- A reviewer removes a wrong account with `removeBankAccountIds` (PATCH §11.4; admin edit §11.9). The account is
  marked removed, never deleted — its validations hold the bank spend (DB §8.13).
- Meta: `multipleAccounts: bool` → `maxAccounts: int?` (3, 3, 10), so the form knows how many accounts to offer (§5.4).
- Tests: §25 "v2.3 rules".

### Changes in v2.2.1 (2026-10-07)

Decision B19 (DB2 review of connection pooling); no DDL change.

- Every route takes its session as `DbSession` (`Depends(get_session, scope="function")`, DB §10.1): the commit runs
  before the response is sent, so a failed commit is answered 409 / 500, never 200; `fastapi>=0.121.1` (§2, §3.3, §3.6).
- Streaming responses read their data before the route returns; the session is closed while they stream (§3.6).
- `get_session_factory` removed: import apply's failure path rolls back and writes `failed` on the same session, then
  returns 200 normally (§19.5, §25).
- No free database connection within 10 s → 503 `busy` (§3.3). Go-live: test trigger creation before migrating;
  pool sizing stays O17 (§28, §29).

### Changes in v2.2 (2026-10-07)

Review of v2.1; decisions B9–B17 in `decisions.md`.

- B9 Sending: tokens and Message-ID fixed per email and reused on every attempt; a timeout or lost connection during
  or after the message data → `unknown` (never retried automatically); the mailer reports a structured `MailSendError`,
  does not retry by itself and uses the given Message-ID; `FakeMailer` for tests (§2, §10.5, §23.3, §24.1, §24.3, §25).
- B10 Inbox reader: first read of a folder covers the last 30 days; a real `UIDVALIDITY` change re-reads 30 days; one
  bad message is logged and skipped, never blocking the folder; folders without a state row count as work; fresh
  (non-reply) mail is not stored — stated; reply token lowercased before hashing (§23.1, §23.4).
- B11 Concurrency and paid calls: one lock order (airport → cycle → email → answer set) for API and worker; scheduler
  isolates each airport; MySQL duplicate-key / deadlock errors map to 409; provider and AI calls happen only after a
  commit; an older bank result never overwrites a newer one (§3.3, §3.4, §3.6, §7.6, §9, §23.2, §23.3, §23.5–§23.7).
- B12 History: contacts recorded per field; validation status path `bank_status.<purpose>.<position>` (not sensitive);
  masking of every sensitive history value defined; shortened values and `deleted_at`/`deleted_by` never restorable;
  settings-restore wording fixed (§4.8, §11.4, §11.5, §15.4, §15.5, §23.7).
- B13 A reply that answers only part of the questionnaire: the rest is filled from the airport's current set,
  marked `carried` (§4.5, §23.5).
- B14 Bank carry-over needs the same account holder name (§23.7).
- B15 MySQL 8.4 LTS for production (§28, §29).
- B16 Optional `.env` keys; separate-transaction sessions from `get_session_factory`; job tests on the test
  connection; email validator ASCII-only, ≤ 254, fixed error text; 422 details never echo input (§2, §3.1, §19.5, §25).
- B17 Smaller rules: airport delete uses the normal reject helper and cancels in the allowed order; queued validations
  of rejected sets are withdrawn; a rejected set returns its cycle to `awaiting_answer` only when no other set of that
  cycle waits for review; a cycle whose request never went out is cancelled after `reminders.interval_days`; scheduler
  reminders get `sequence_in_cycle`; `use_cc` respected by `mailingState` and the `no_to_recipient` blocker; retention
  keeps reply content while its set is in review; `retention_cleanup` retries a failed day at most hourly; `Date`
  values use `mailing.timezone`; §9.2 first-send rule left to the scheduler; AI masking covers grouped and
  letter-digit numbers (§0, §4.2, §7.6, §9.2, §11.6, §23.1, §23.2, §23.6–§23.8).

### Changes in v2.1 (2026-10-06)

- B2 Restore of settings / permission / superadmin changes needs a confirmed superadmin: 403 `superadmin_required` (§3.3, §15.5).
- B3 No airport staff data in history columns: airport actor without name/email; display label; Excel change-log reason fixed, texts sensitive; unmapped change-log field → `excel_description` only + preview warning (§4.8, §19.2, §19.5, §21.4, §23.5, F14).
- B4 Excel conflicts default `keep_current`; `decisions_missing` removed; import mainly a one-time seed (§3.4, §19).
- B5 Confirm and admin edit record answer differences (§11.5 step 11, §11.9).
- B6 Unrecognised operator → decidable `operator_type` in the preview; mapping tokens listed, matched as whole words (§19.2–§19.5).
- B7 Bank results in history: only carry-overs and notice-producing results; scheduler records business events only (§23.2, §23.7).
- B8 Questionnaire module per version (§2, §10.3, §23.5, §24.2–§24.4).
- A29/P3/P6 Transport, routing, log and Swagger rules (§3.7, §28). H5/S7 S3 IAM + SSE, `privacy.record_ip` (§28).
- E3 Template key never drives logic (§24.1). E1 Gmail SMTP details (§2, §24.3). E6 rules for `bank_notice` (§24.4).
- V1 `ManualVerifier` and the `BankVerifier` interface (§12.5, §12.6, §23.7). R6 `aiSkippedBudget` flag + filter (§4.5, §11.2).
- Same-file import warning `same_file_already_imported` (§19.1). H3 Master-file import expectation (§19.5, MS3, §25). M7 Manual reminder daily-limit formula (§9.6, §9.8).
- "For now, build" per open item (§29).
- AI settings wiring (§23.6). Form upload `FileService.save` call (§21.3). Inbound row values (§23.4). ASCII contact emails in the parser (§23.5).
- Validate refused when validation is off (§12.5). Health `version` (§5.1). F16, F17, typed `expectedLockVersion` (§0.1, §15.5).
- Notice approve needs a usable To (§12.8). Airport-restore reason ≤ 255 (§3.1). Job run has no body; import cancel writes a change set (§3.6, §19.6, §22).
- Permission override `lockVersion` (§16). Milestones renamed MS1–MS10 (§0, §26–§28). DB F3/F7 references (§23.1, §24.1).
- Form intro text source (§5.4, §21.1). Dev routes listed (§22). `AnswerItem.questionKey` note (§4.5). No DB changes for API convenience (§0). Tests (§25).

---

## 0. How to use this document (agents read first)

1. **Follow it literally**: paths, field names, types, status codes, error codes, side effects and algorithms are
   requirements. Do not add endpoints, fields or behaviour that are not here; do not leave any out.
2. **Do not ask the user about anything specified here.** If something is genuinely missing or contradictory, stop and
   report the section numbers.
3. Build milestone by milestone ([§27](#27-milestones)); each milestone's tests must pass before the next starts.
4. Repository rules from `CLAUDE.md` apply (never read `.env`, never log secrets, no network in tests except the
   local MySQL test database, `uv add`, ruff 120, commit only when asked).
5. Notation in this document:
   - Module paths are written **relative to `/api/v1/onboarding`**: `GET /airports` means
     `GET /api/v1/onboarding/airports`. Global paths are written in full (`/api/v1/health`, `/api/v1/me`).
   - Schemas use `name: type` lines. `T?` = the key is **always present** and may be `null`. Keys are never omitted
     unless the text says "omitted when …". `Id` = UUID string; `DateTime` = `"2026-10-05T06:12:00.123Z"`
     (`clock.iso_z`); `Date` = `"YYYY-MM-DD"` meaning that local date in the zone of setting `mailing.timezone` (default Asia/Kolkata;
     every Date input and output, filter and pause date uses that one zone, B17); `int`, `number`, `bool`, `string`.
   - "Change set (source X, timeline airport)" = record through `ChangeRecorder` (DB §10.6) with that source and
     `timeline=("airport", airport_id)`.
   - Milestones are **MS1–MS10** (§27); `M1`–`M11` are mailing decision ids in `decisions.md`, not milestones.
6. **Never change the DB model for API convenience** (A12). If the API seems to need a schema change, use the existing
   columns and statuses; a real need is a later migration with a new decision.

### 0.1 Details fixed by this specification

| # | Detail |
|---|---|
| F8 | **All** `/api/v1` responses carry `Cache-Control: no-store` (simpler and stricter than per-endpoint). |
| F9 | Email detail lists its addresses as `addresses` (the list item keeps the counts in `recipients`). |
| F10 | Reminders reuse the request template with the subject prefixed `Reminder: `; template versions are a code map `TEMPLATES[template_key][version] → file` (version `"1"` = today's files). |
| F11 | Bank validation notice: new template `bank_notice` v1 with the draft wording in §24.4 (to be approved by the client before `mailing.enabled` is switched on; a wording change = version 2). |
| F12 | Excel import: all rows of an ICAO that appears more than once in the file are skipped; an IATA that is invalid or already used by another airport is imported as empty with a warning in the row's `rawValues._warnings`. |
| F13 | The airport timeline shows change sets whose timeline is the airport **or** that contain field changes of the airport, its recipients or its mailing row (so one import change set appears on every airport it touched). |
| F14 | Excel "Changes" sheet email fields, descriptions and new-entry texts are recorded as sensitive history values (`onboarding_airports`: `apd_email`, `terminal_manager_email`, `excel_description`, `excel_new_value` in `SENSITIVE_FIELDS`; pseudo-fields used only by the change-log import, §19.5). |
| F15 | `answerSetId` on a reply = the newest answer set created from it. |
| F16 | `Meta.questions[].section` is an `int` (the section number) and `answerTypes` a `string[]` — deliberate (one question can take several answer kinds). |
| F17 | Excel apply writes **one** change set for the airports sheet plus **one per Changes-sheet row** — deliberate: each change-log row is its own history entry on its airport's timeline. |

---

## 1. Goal and users

**Goal:** email about 209 Indian airports automatically on a configurable schedule; read their replies (or form
submissions); turn them into answers (rules first, AI fallback with masking); check bank accounts; let people review
and confirm every answer with an unchangeable history; give superadmins control and admins only what they are granted.

**Success measures (proposed, to confirm with the client):** ≥ 70 % of contactable airports confirmed within 3 months
of go-live · ≥ 90 % of replies matched automatically · ≥ 85 % of answer fields read correctly before review · < 1 % of
emails `failed`/`unknown` · 0 bank values exposed outside the permitted endpoints.

| User | Uses |
|---|---|
| Confirmed superadmin | Everything, plus settings, permissions, superadmins, full bank export, jobs |
| Admin | Dashboard, review, reply matching, reminders, notice approval; more only if granted |
| Airport staff | Receive emails; reply, or use the hosted form (token link, no login) |
| Bank provider | Webhook (once a provider is chosen) |
| Ops | Health check, worker, logs |

**Out of scope:** any Node change; production admin screens (only the sample view, §26); inbound mail webhooks; virus
scanning; admin attachment upload; manual `.eml` upload; in-app notifications.

---

## 2. Code layout (create exactly these; existing files are extended, not replaced)

```
pyproject.toml                         # + dependencies below
pyservices/main.py                     # + middleware, error handlers, /api/v1/me, health checks
pyservices/core/auth.py                # token verification, current_user, permission dependencies   (§3.2)
pyservices/core/http.py                # request-id + access-log middleware, error handlers, Page model, camel base models (§3)
pyservices/core/mailer.py              # existing; reworked: caller's Message-ID, cc/reply_to, no internal retry, MailSendError (§24.3)
pyservices/core/imap.py                # IMAP client wrapper (imaplib, read-only)                     (§23.4)
pyservices/core/ai/__init__.py, base.py, anthropic.py, openai.py, fake.py, masking.py                  (§23.6)
pyservices/worker.py                   # worker entry point and loop                                 (§23.1)
pyservices/modules/onboarding/
  router.py                            # includes the group routers below
  routers/platform.py, dashboard.py, airports.py, recipients.py, mailing.py, emails.py, answers.py, bank.py,
          files.py, replies.py, history.py, permissions.py, settings.py, usage.py, imports.py, exports.py,
          public_form.py, jobs.py, zoho_forms.py (B73, §21a)
  schemas/  (pydantic request/response models, one file per router)
  services/ airports.py, recipients.py, mailing.py, status.py, emails.py, answers.py, bank.py, replies.py,
            history_views.py, restore.py, imports.py, exports.py, public_form.py, dashboard.py, zoho_forms.py
  jobs/     scheduler.py, sender.py, inbox_reader.py, parsing.py, matching.py, bank_validation.py,
            retention.py, reencryption.py
  bank/     base.py (BankVerifier, VerificationResult), manual.py, fake.py, ifsc.py (IfscLookup)
  questions/__init__.py                # CURRENT = v3; get(version: str) -> module (KeyError for unknown); re-exports CURRENT's names
  questions/v3.py                      # today's questions.py moved here unchanged; + QUESTIONNAIRE_VERSION = "v3" and QUESTION_STORAGE (§4.6)
  templates/email/bank_notice.html.j2, bank_notice.txt.j2                                              (§24.4)
  templates/public/form.html.j2, static/public/form.js, static/public/form.css                         (§21)
tests/api/…  tests/jobs/…              # see §25
```

Configuration (`core/config.py` + `.env.example`, values never logged). **Already exist:** `ENVIRONMENT`,
`FRONTEND_URL`, `PUBLIC_BASE_URL`, `DEV_API_KEY`, `MAIL_BACKEND`, `SMTP_*`, `MAIL_FROM_NAME`, `MAIL_FROM_ADDRESS`,
`MAIL_FILE_DIR`, `ONBOARDING_*` (company details, class `OnboardingSettings` in `modules/onboarding/settings.py`).
**Add:** the DB PRD §3 keys and `IMAP_HOST` (default `imap.gmail.com`), `IMAP_PORT` (993), `IMAP_USERNAME`,
`IMAP_PASSWORD` (both default to the SMTP values), `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `IFSC_DATA_FILE` (optional
path), `ZOHO_FORMS_WEBHOOK_SECRET` (B73, §21a.1: `SecretStr`, at least 32 printable ASCII characters without
spaces, checked by `check_settings`; not set = the Zoho webhook answers 404). Every new key is optional in `Settings` and checked where it is used (`ConfigMissing`, DB §3, B16), so existing
code and tests that build `Settings(_env_file=None, …)` without them keep working.

Questionnaire versions (D13 as refined by B8): one module per version under `questions/` (`v3.py` today); a wording
change adds `v4.py` and moves `CURRENT`; a released module is never edited or removed. New answer sets, `/meta` and the
form use `questions.CURRENT`; anything re-rendered from a stored email (§10.3, §24.3) uses
`questions.get(render_context.questionnaireVersion)`. Email templates do **not** use version folders: they use the
version map `TEMPLATES` (F10, §24.1) — this supersedes D13's `templates/<template>/v<N>/` wording.

Mail (E1, for now): Gmail SMTP `smtp.gmail.com:587` with STARTTLS, account `postsmtp23@gmail.com`, sender name
`SIMPLYFLY.AERO` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `MAIL_FROM_ADDRESS`, `MAIL_FROM_NAME`); the Gmail app
password only in `.env` (`SMTP_PASSWORD`), never logged or written anywhere else. Every send goes through the
`core/mailer.py` `Mailer` interface (SMTP and file mailers), so a move to Office 365 (O12) is a configuration/adapter
change only.

FastAPI floor (B19; set in DB phase 3, DB §2): `fastapi>=0.121.1`, needed by `DbSession` (§3.6).

Dependencies to add: `uv add "pyjwt>=2.9" "openpyxl>=3.1" "msoffcrypto-tool>=5.4" "anthropic>=0.40" "openai>=1.55"
"nh3>=0.2"` (`nh3` sanitises reply HTML, `msoffcrypto-tool` password-protects the full bank export).

---

## 3. Conventions (apply to every endpoint)

### 3.1 Request and response format

- JSON only (except uploads `multipart/form-data`, downloads, the form page and the email preview). Requests with
  another content type on a JSON endpoint → 415 `unsupported_media_type`.
- Field names and query parameters are **camelCase**; Python/DB are snake_case. Base classes in `core/http.py`:
  `CamelModel(BaseModel)` with `ConfigDict(alias_generator=to_camel, populate_by_name=True)`; request models add
  `extra="forbid"` (unknown fields → 422). Responses are serialised `by_alias=True`. Identifier **values** (setting
  keys, permission keys, question keys, status values) keep their own form (`mailing.daily_limit`, `slot_format`).
- **Input normalisation (all request strings):** trim; `""` → `null`; required strings that end up `null` → 422.
  ICAO/IATA/IFSC uppercased; emails trimmed (case kept, compared lowercased).
- Email address rule: `core.validators.EmailAddress` (exists today; **extend it**, B16): ASCII only, at most 254
  characters, and its error message is the fixed text `invalid email address` — it never contains the input. Phone rule:
  `^\+?[0-9 ()\-]{6,19}$` (≤ 20 characters in total). Reason rule: 1–2000 characters (`reason`, `reviewNote`),
  **except** reasons stored in shorter columns: pause, cycle-cancel, do-not-contact and airport-restore (copied into
  `pause_reason`, §7.7) reasons ≤ 255; notice discard,
  mismatch acknowledgement and superadmin reasons ≤ 500 (422 above).
- **422 details never echo input** (B16): each entry is built from the field location and a fixed message only;
  pydantic's `input`, `ctx` and `url` are dropped, so no address, name or bank value appears in an error body or log.
  The message (B25): our own `ValueError` texts (validators raise fixed texts only); pydantic's full message for the
  types built from our schema or limits (`missing`, `extra_forbidden`, `literal_error`, `enum`, `string_too_short`,
  `string_too_long`, `string_pattern_mismatch`, `greater_than`, `greater_than_equal`, `less_than`,
  `less_than_equal`, `too_short`, `too_long`); for every other type the part before the first comma (`uuid_parsing`
  quotes input characters after it). In `field`, a path part that does not match `^[A-Za-z0-9_]{1,80}$` (e.g. an
  email used as a dict key) is shown as `•••`.
- `extraAnswers` (where accepted): object of ≤ 20 keys matching `^[a-z0-9_]{1,80}$`, values string ≤ 500, bool or
  null; never bank data.
- Times out: `DateTime` UTC with `Z`. Date filters `xFrom`/`xTo` are `Date`, inclusive, converted with
  `clock.day_bounds_utc` in `mailing.timezone`.
- Money: JSON numbers (`costInr`, `estimatedCostUsd`), rounded to 2 / 6 decimals.

### 3.2 Authentication and permissions (`core/auth.py`)

```python
def current_user(request: Request, session: DbSession) -> AuthUser      # the route's own session (§3.6, B24)
def require(permission: str) -> Callable[..., AuthUser]              # e.g. Depends(require("answers.review"))
def require_any(*permissions: str) -> Callable[..., AuthUser]
def require_superadmin() -> Callable[..., AuthUser]                  # confirmed superadmin only
```

`current_user` steps, exactly:

1. Header `Authorization: Bearer <token>` (case-insensitive scheme). Missing/other scheme → **403**. Cookies are never
   read.
2. `jwt.decode(token, ACCESS_TOKEN_SECRET, algorithms=["HS256"], options={"require": ["exp"]})`.
   `ExpiredSignatureError` → **401 with body exactly `{"error":"expired token"}`** (no other keys). Any other error → 403.
3. Payload must have `userId` of type `str` and `type == "access"`, else 403.
4. `NodeAdminDirectory.lookup_live(userId)` (DB §10.10): `None` → 403; `role` not `admin`/`superadmin` → 403.
5. `superadmin_confirmed` = `core_superadmins` row with `admin_user_id = userId AND active = TRUE`.
6. Build `AuthUser` (DB §10.9); store on `request.state.user` (the access log reads `user_id`). The request's
   `Actor` = `Actor(type="admin", user_id, name=display_name, email, role, ip=request.client.host)`.

`require(p)` → `PermissionService.has(user, p)` else 403. `require_superadmin()` → `user.role == "superadmin"` else 403.

**Access gate (B44):** `view` is the onboarding access switch (DB §12: off by default for admins, grantable, a
confirmed superadmin always has it). `modules/onboarding/router.py` includes every group router that needs a login
through one gated router with `dependencies=[Depends(require("view"))]`, so **every** logged-in onboarding route
needs `view` in addition to its own permission (403 `forbidden` without it, after the 401/403 of `current_user`).
Not gated: `GET /my-permissions` (§5.3; the Frontend asks it to decide whether to show the module), the routes
without a login (`public_form.router` §21, `bank.webhook_router` §12.10), the platform routes outside the module
(`/health`, `/me`) and the development-only `dev_router`. `/meta` keeps its own `require("view")`. The gate adds
no query of its own beyond the request's cached `PermissionService`.
The permission check runs **before** any body processing or database change, except that the content type
(415) and the JSON syntax (400) are checked first: FastAPI reads the body before it runs dependencies, and neither
check reveals anything (B25). Body field validation (422) comes after the permission check.

**Wiring (B24):**
- `get_node_admins(request: Request) -> NodeAdminDirectory` is a dependency (tests override it): one directory per
  app, kept on `app.state.node_admins`, built on first use from `get_engine()` and `NODE_DB_NAME` of
  `app.state.settings` (`ConfigMissing("NODE_DB_NAME")` when not set), so its 60 s cache is shared by all requests.
- `ACCESS_TOKEN_SECRET` is read from `request.app.state.settings`; not set → `ConfigMissing` → 500 (§3.3).
- Step 6 stores the `Actor` on `request.state.actor`; routes pass it to `ChangeRecorder` (DB §10.6).
- `Module` (`core/module.py`) gains `permissions: tuple[PermissionDef, ...] = ()`; the onboarding module passes
  `ONBOARDING_PERMISSIONS` (DB §12). `require` and `require_any` take `module: str = "onboarding"` as a keyword
  (`require_superadmin` needs no module); checks use one `PermissionService(session, module, app.state.modules[module].permissions)`
  per module per request (kept on `request.state`), so every check in a request shares its cache (DB §10.9).

### 3.3 Errors

Body for every error except the expired token:

```json
{ "error": "…", "message": "…", "code": "…", "details": [], "requestId": "…" }
```

`error` and `message` hold the same human-readable text (safe: no secrets, values or personal data). `code` always
present. `details` present only where listed (validation, some conflicts). `requestId` always present.

| Status | `code` | When |
|---|---|---|
| 400 | `bad_request` | Malformed JSON, invalid path id format |
| 401 | — | Expired token (exact Node body) |
| 403 | `forbidden` | Not logged in, invalid token, missing permission |
| 403 | `superadmin_required` | Restore (preview) of a settings, permission or superadmin change by a user who is not a confirmed superadmin (§15.5) |
| 404 | `not_found` | Unknown id, or a deleted airport for users without `records.delete`, or another module's record |
| 404 | `no_current_answers` | `GET /airports/{id}/answers` when the airport has no confirmed set |
| 405 | `method_not_allowed` | A known path called with another method (B24) |
| 409 | see each endpoint | Conflicts and wrong states (complete list in §3.4) |
| 410 | `content_deleted`, `link_expired` | Retention removed the content; expired form link |
| 413 | `file_too_large` | Upload above its limit |
| 415 | `unsupported_media_type` | Wrong content type |
| 422 | `validation_failed` | Body/query validation; `details: [{"field": "recipients.0.email", "message": "…"}]` (camelCase dotted path; query params by name) |
| 422 | `invalid_settings` | Settings change; `details: [{"field": "<setting key>", "message": "…"}]` |
| 429 | — | nginx rate limit (not produced by the app) |
| 500 | `internal_error` | Unhandled exception (logged with the request id; body never contains the exception text) |
| 503 | — | Health check failing (health body, §5.1) |
| 503 | `busy` | No database connection free within `pool_timeout` (`sqlalchemy.exc.TimeoutError`, DB §10.1); message "The server is busy. Try again shortly." (B19) |

Domain exceptions (DB §10.14) map exactly: `StaleRecord` → 409 `stale`; `WrongState` → 409 `wrong_state`; `NotFound` →
404 `not_found`; `PlaintextTooLong`, `InvalidBankValue`, `UnknownPermission`, `PermissionInvalid` → 422
`validation_failed` with `details: [{field, message}]`; `SettingInvalid`/`SettingsInvalid` → 422 `invalid_settings`;
`FileTooLarge` → 413 `file_too_large`; `FileContentDeleted` → 410 `content_deleted`; `DecryptionFailed`, `BlobMissing`
→ 500 `internal_error` (logged with the request id). `ConfigMissing` → 500 `internal_error` (logged with the key name).
`details` is always an **array**. A path that matches no route → 404 `not_found` in this format. **Dev-only routes**
(`ENVIRONMENT=development` only, P6; `ApiError` in `core/errors.py`) keep their `{"error": "…"}` body; they still get
`X-Request-ID` and `Cache-Control: no-store` (B24).

**Database races (B11)** — a uniqueness or locking error that the endpoint's own checks did not catch (two requests at
the same moment) never becomes a 500. This also covers the request commit: it runs in the `DbSession` dependency before
the response is sent (§3.6, B19), so a commit that fails gets these mappings (any other commit error → 500), never
a 200. `IntegrityError` with MySQL error 1062: the key name is read from the server
message (`… for key '<table>.<key>'`; the duplicated value in that message is never logged or returned) and mapped:
`uq_onboarding_airports_icao` → `icao_exists`, `uq_onboarding_airports_iata` → `iata_exists`,
`uq_onboarding_recipients_live_email` → `recipient_exists`, `uq_onboarding_cycles_one_open` → `cycle_open`,
`uq_onboarding_imports_one_open` → `import_in_progress`; any other key → 409 `conflict`. `OperationalError` 1213
(deadlock) or 1205 (lock wait timeout) → 409 `conflict`. The message of `conflict` is "The record was changed at the
same time. Reload and try again." The transaction is rolled back first.

### 3.4 Conflict codes (409)

`stale` (lockVersion out of date) · `wrong_state` · `icao_exists` · `airport_deleted` (`details: [{"airportId": …}]`) ·
`iata_exists` (IATA uniqueness includes deleted airports) · `email_sending` · `recipient_exists` · `cycle_open` · `not_mailable` · `paused` · `no_to_recipient` ·
`mailing_disabled` · `daily_limit` · `no_open_cycle` · `max_reminders` · `already_queued` ·
`mismatch_ack_required` (`details: [{"bankAccountId": …}]`) · `data_changed` · `validation_pending` · `no_provider` ·
`budget_reached` · `answer_set_exists` · `not_restorable` · `last_superadmin` · `not_node_superadmin` ·
`import_in_progress` · `infected` · `conflict` (race fallback, §3.3). (403 codes: `forbidden`, `superadmin_required` — §3.3.)

### 3.5 Lists

Query `page` (int ≥ 1, default 1), `limit` (1–100, default 50), `sort` (one of the endpoint's values; `-` prefix =
descending). Response `Page<T>`: `{ "items": T[], "total": int, "page": int, "limit": int, "totalPages": int }`
(`totalPages = ceil(total / limit)`, 0 when empty). Comma-list filters accept values separated by `,`; unknown values →
422. Every list has a deterministic tie-breaker `id` ascending.

### 3.6 Edits and actions

- Every edit of an existing record sends `lockVersion` (int); stale → 409 `stale`. Loaded `FOR UPDATE`, checked and
  bumped with `locking.check_and_bump` (DB §10.7).
- **No `lockVersion`** (they only add rows or change counters/background columns): send-reminder, start cycle,
  bank validate / manual validation, import uploads, decisions, decide-all, rebuild and cancel, job run, reveals.
  Import decisions and job runs write no change set (operational data); import cancel writes one (§19.6).
- State changes are `POST /…/{id}/<action>`; each checks its permission, runs in **one transaction**, and records
  **one change set**.
- **Sessions (B19):** every route takes its session as `DbSession` (DB §10.1; `Depends(get_session,
  scope="function")`), never `Depends(get_session)` with the default scope, whose commit would run after the response
  is sent. One request = one session = one connection; there is no second session inside a request. Node `Admins`
  lookups (§3.2, display names, admin lists) run on that session too (`get_node_admins` binds the directory to it,
  DB §10.10, B54); only code without a request session (health, start-up check, CLI) uses the engine.
- **Streaming responses** (downloads, exports): the session is closed when the route function returns, so a route
  loads and decrypts everything it streams before returning; the response body never reads the database.
- No SMTP, IMAP, AI or bank-provider call inside a request: such actions write a queued row and return **202** with
  its id.
- **Lock order (B11, DB §8.10):** every transaction that changes an airport's mailing row, cycles, emails or answer
  sets first locks the airport row (`SELECT … FROM onboarding_airports WHERE id = :id FOR UPDATE`), then the cycle,
  then the emails (`FOR UPDATE`), then the answer sets, and runs its checks **after** taking the locks. This applies to
  §7.5–§7.7, §8 (recipient changes run §8.8 on the airport), §9.2–§9.8, §10.4, §10.5, §11.4–§11.9, §12.5–§12.9, §13.3,
  §14.5–§14.7, §21.4, and to the worker (scheduler per airport §23.2, sender per email §23.3, inbox reader and parser
  per reply §23.4–§23.5, bank worker per account §23.7).

### 3.7 Headers, middleware, logging

- `X-Request-ID`: incoming value used if it matches `^[A-Za-z0-9-]{8,64}$`, else a new `uuid4().hex`; echoed on every
  response and in error bodies.
- `Cache-Control: no-store` on every response (F8). Downloads add `X-Content-Type-Options: nosniff`.
- CORS: only if `FRONTEND_URL` is a different origin (O13): allow exactly that origin, `Allow-Credentials: true`,
  methods `GET, POST, PATCH, OPTIONS`, headers `Authorization, Content-Type, X-Request-ID`, expose `X-Request-ID,
  X-Export-Password, Content-Disposition`. Never `*`.
- Access log: one JSON line per request — `ts, level, msg="request", requestId, method, route` (the **route
  template**, e.g. `/api/v1/onboarding/public/forms/{token}`, never the raw path), `status, durationMs, userId`.
  A request that matches no route logs `route: null` (B24).
  Never: query strings, bodies, headers, tokens.
- Swagger/OpenAPI at `/api/v1/docs` (and its schema) only when `ENVIRONMENT=development`; otherwise not mounted (P6).
- **Routing (P3):** nginx routes exactly the prefix `/api/v1/` to PyServices (never `/api/`, which Node's frontend
  pages use); Node keeps its routes and must not add any under `/api/v1/`.
- **Transport (A29):** HTTPS only, TLS 1.2 or newer; HTTP → HTTPS `301` redirect; `Strict-Transport-Security:
  max-age=31536000` set by nginx; uvicorn binds `127.0.0.1` only (nginx → uvicorn over localhost). Bank values, reply
  text and secrets never travel in URLs (the form-link token in the path is the only token in a URL); nothing sensitive
  in any log. `GET /replies?from=` and `GET /admins?q=` carry email addresses in the query string, so the nginx
  access-log format for `/api/v1/` logs `$uri` (path without query, form-token path masked, §28), and the app log
  uses the route template (above).

### 3.8 Users in responses

`UserRef { userId: string, name: string? }` — name = `NodeAdminDirectory.lookup_any(userId).display_name` (cached),
`null` if not found. A `null` `UserRef` means "done by the system".

---

## 4. Shared schemas

### 4.1 Basic

```
AirportRef      { id: Id, icaoCode: string, name: string }
Page<T>         { items: T[], total: int, page: int, limit: int, totalPages: int }
Option          { value: string, label: string }
RecipientCounts { to: int, cc: int, bounced: int }     # usable To, usable CC, live recipients with an uncleared bounce
```

### 4.2 Calculated statuses (`services/status.py`, used by lists, filters, detail and dashboard)

`answerStatus` — first matching rule wins:

| Value | Rule |
|---|---|
| `not_contactable` | `email_contactable = FALSE` |
| `in_review` | the airport has an answer set with `status = 'needs_review'` |
| `awaiting_answer` | the open cycle has `status = 'awaiting_answer'` |
| `up_to_date` | `current_answer_set_id IS NOT NULL` and no open cycle |
| `no_response` | the newest cycle (highest `cycle_number`) has `status = 'no_response'` |
| `never_asked` | otherwise |

`mailingState` — first matching rule wins:

| Value | Rule |
|---|---|
| `deleted` | `deleted_at IS NOT NULL` |
| `inactive` | `is_active = FALSE` |
| `not_contactable` | `email_contactable = FALSE` |
| `off` | `auto_mailing_enabled = FALSE` |
| `paused` | paused (DB §8.3) |
| `no_recipient` | no usable `to` recipient (DB §8.4), unless `bounce.no_to_action = 'use_cc'` and a usable `cc` recipient exists (B17) |
| `scheduled` | `next_send_due_at IS NOT NULL` |
| `idle` | otherwise |

Both are computed in SQL for lists (subqueries / `EXISTS`) so that filtering and paging happen in the database.

`blockers` (per airport, why nothing would go out now; order as listed; empty = would go out when due):
`mailing_disabled` (setting `mailing.enabled` false) · `inactive` · `not_contactable` · `auto_off` · `paused`
(`until` = `paused_until`) · `no_to_recipient` (same rule as `no_recipient` above, so `use_cc` airports with a usable
CC are not blocked) · `outside_window` (`until` = next window opening, UTC) ·
`blackout_date` (`until` = next non-blackout window opening) · `daily_limit_reached` (today's counted addresses + the airport's usable addresses > `mailing.daily_limit`, the count of §9.6; `until` = next local midnight, B26) ·
`max_reminders_reached` (open cycle `awaiting_answer`, `reminders_sent >= max_per_cycle`, `after_max <> keep_reminding`).
`Blocker { code: string, until: DateTime? }`.

### 4.3 Airports and recipients

```
AirportListItem {
  id: Id, icaoCode: string, iataCode: string?, name: string, city: string, state: string,
  operatorType: string, operatorName: string, isActive: bool, emailContactable: bool,
  answerStatus: string, lastConfirmedAt: DateTime?,
  mailing: { state: string, nextSendDueAt: DateTime?, nextSendKind: "request"|"reminder"?, pausedUntil: DateTime?, pauseCode: string? },
  recipients: RecipientCounts, deletedAt: DateTime?
}
Airport {                                   # detail
  …all AirportListItem keys except "mailing"…,
  notContactableReason: string?, atcSatcoApplicable: bool, source: "excel_import"|"manual", sourceImportId: Id?,
  mailing: AirportMailing,
  currentAnswerSet: { id: Id, versionNumber: int, confirmedAt: DateTime }?,     # confirmedAt = reviewed_at
  openCycle: Cycle?,
  createdAt: DateTime, createdBy: UserRef?, updatedAt: DateTime, updatedBy: UserRef?, deletedBy: UserRef?,
  lockVersion: int
}
AirportMailing {
  autoMailingEnabled: bool, intervalDaysOverride: int?, effectiveIntervalDays: int,
  pausedUntil: DateTime?, pauseCode: string?, pauseReason: string?, pauseSource: "admin"|"system"?,
  nextSendDueAt: DateTime?, nextSendKind: string?, lastSentAt: DateTime?,
  state: string, blockers: Blocker[], lockVersion: int
}
Recipient {
  id: Id, airportId: Id, name: string?, designation: "apd"|"terminal_manager"|"other", designationOther: string?,
  email: string, phone: string?, mailRole: "to"|"cc"|"none", doNotContact: bool, doNotContactReason: string?,
  bounce: { bouncedAt: DateTime?, reason: string?, count: int },
  usable: bool, source: "excel_import"|"manual"|"forwarded", sourceInboundEmailId: Id?,   # B66
  createdAt: DateTime, updatedAt: DateTime, lockVersion: int,
  deletedAt: DateTime?
}
```

### 4.4 Cycles and emails

```
Cycle {
  id: Id, airportId: Id, cycleNumber: int, purpose: "first_request"|"revalidation",
  status: "awaiting_answer"|"answer_received"|"closed"|"no_response"|"cancelled",
  startedAt: DateTime, closedAt: DateTime?, remindersSent: int, lastReminderAt: DateTime?,
  closingAnswerSetId: Id?, cancelReason: string?, emailCount: int, lockVersion: int
}
CycleDetail = Cycle + { emails: EmailListItem[] }          # oldest first
EmailListItem {
  id: Id, airport: AirportRef, cycleId: Id?, answerSetId: Id?,
  kind: "request"|"reminder"|"bank_validation_notice"|"forward"|"answers_followup",   # answers_followup: B75
  sequenceInCycle: int?, status: string, subject: string, templateKey: string, templateVersion: string,
  triggeredBy: { type: "system"|"admin", user: UserRef? },
  queuedAt: DateTime?, sentAt: DateTime?, failedAt: DateTime?, attemptCount: int,
  recipients: RecipientCounts,                             # to/cc = rows written; bounced = rows with bounced_at
  createdAt: DateTime
}
EmailDetail = EmailListItem + {
  addresses: [{ id: Id, role: "to"|"cc", emailAddress: string, recipientId: Id?, bouncedAt: DateTime?, bounceReason: string? }],
  approvedBy: UserRef?, approvedAt: DateTime?, discardedBy: UserRef?, discardedAt: DateTime?, discardReason: string?,
  messageId: string, linkExpiresAt: DateTime, sendingStartedAt: DateTime?, lastError: string?,
  htmlSizeBytes: int?, settingsSnapshot: object, lockVersion: int,
  forward: { recipientId: Id, inboundEmailId: Id }?           # B66: kind forward only
}
```

### 4.5 Answers

```
AnswerItem   { questionKey: AnswerKey, value: bool|string|null, source: "form"|"rules"|"ai"|"admin"|"carried"?, confidence: "high"|"low"? }
Contact      { category: ContactCategory, position: int, organizationName: string?, contactPerson: string?, email: string?, phone: string? }
AnswerSetFlags { bankWarnings: int, lowConfidenceFields: int, dataChangedSinceArrival: bool, bankValidationPending: int, bankNoticeAwaitingApproval: bool, aiSkippedBudget: bool, submittedByUnknown: bool }
AnswerSetListItem {
  id: Id, airport: AirportRef, status: "needs_review"|"confirmed"|"rejected", channel: string, parseMethod: string,
  versionNumber: int?, submittedAt: DateTime?, submittedByEmail: string?, cycleId: Id?,
  reviewedAt: DateTime?, reviewedBy: UserRef?, flags: AnswerSetFlags, createdAt: DateTime
}
AnswerSet = AnswerSetListItem + {
  questionnaireVersion: string, emailId: Id?, inboundEmailId: Id?, basedOnAnswerSetId: Id?,
  answers: AnswerItem[],              # always the 9 AnswerKeys, in the order of §4.6
  contacts: Contact[],                # ordered by category (order of §4.6), then position
  contactMeta: { [category]: { source, confidence } },
  bankAccounts: BankAccountMasked[],  # ordered by purpose (order of §4.6), then position
  extraAnswers: object, attachments: Attachment[],
  earlierAttachments: Attachment[],  # B78: cheques of unchanged accounts, on the set they came with (below)
  reviewNote: string?, updatedAt: DateTime, lockVersion: int,
  comparison: Comparison?             # only on GET /answer-sets/{id}
}
Comparison {
  against: "current"|"previous"|"answer_set", againstAnswerSetId: Id?,
  answers: [{ questionKey, current: any, received: any, changed: bool }],
  contacts: [{ category, changed: bool, current: Contact[], received: Contact[] }],
  bankAccounts: [{ purpose, position, sameAccount: bool?, changedFields: string[] }],  # never values
  refreshOnConfirm: QuestionKey[]     # B38: questions confirm replaces with the current set's values (§11.5, B36/B37),
                                      # §4.6 order; empty unless the set is needs_review and based on an older set
}
```

Flags: `bankWarnings` = accounts with `validation_status IN ('invalid','name_mismatch','error')`;
`lowConfidenceFields` = `field_meta` entries with `confidence = 'low'`; `dataChangedSinceArrival` = status
`needs_review` and `based_on_answer_set_id` is not the airport's `current_answer_set_id` (both NULL counts as equal);
`bankValidationPending` = accounts `queued`/`pending`; `bankNoticeAwaitingApproval` = a notice email for this set in
`awaiting_approval`; `aiSkippedBudget` = the set's inbound email has `ai_call_id` pointing to a `core_ai_calls` row with
`status = 'skipped_budget'` (AI fallback was needed but skipped for the monthly budget; always false for form and admin
sets).

`earlierAttachments` (B78): a file belongs to one set only, so an account kept (`keepCurrent`) or carried over keeps
its cheque on the set it came with. For each live account with an HMAC and no attachment of its own at its position:
the based-on sets, newest first (at most 50), while the account at the same purpose and position there is live and
has the same HMAC; the first such set's attachments of that question and position. Download as any attachment (§13.2,
`bank.reveal`).

`source = "carried"` (B13; also in `contactMeta` and per bank account in `field_meta`): the reply did not answer this
part, so it was copied from the airport's current set when the set was created (§23.5).

`AnswerItem.questionKey` holds an **answer key** (§4.6), not always a question key: four answer keys differ from their
question key — `atc_satco_not_applicable` (question `atc_satco_contacts`), `gha_none_available` (`gha_contacts`),
`catering_none_available` (`catering_contacts`), `mro_none_available` (`mro_contacts`); the other five equal their
question key.

Comparison: `current` = the airport's current set; `previous` = for a confirmed set version N the confirmed set
N − 1, otherwise `based_on_answer_set_id`; `{answerSetId}` = that set (same airport, else 404). No comparable set →
`againstAnswerSetId: null` and every `current` null/empty. `changed` compares normalised values (trimmed strings,
lowercased emails, digits-only phones); contact lists are compared in position order. `sameAccount` = equal `account_hmac` (null if either is missing);
`changedFields` = names among `accountHolder, bankBranch, accountNumber, ifsc, billingEmail, feeDescription` whose
decrypted values differ (computed server-side, values never returned).

### 4.6 Questionnaire mapping (`questions/v3.py` `QUESTION_STORAGE`, served by `GET /meta`)

`AnswerKey` order: `slot_format, slot_followup, ppr_mandatory, landing_parking_restrictions, atc_satco_not_applicable,
security_team_required, gha_none_available, catering_none_available, mro_none_available` (types: `landing_parking_restrictions`
text ≤ 500, all others yes/no).

| # | Question key | Answer keys | Contact categories | Bank purpose | Attachments |
|---|---|---|---|---|---|
| 1.1 | `slot_format` | `slot_format` | — | — | yes |
| 1.2 | `slot_request_emails` | — | `slot_request` (email required) | — | no |
| 1.3 | `slot_followup` | `slot_followup` | `slot_followup` (phone required) | — | no |
| 1.4 | `ppr_mandatory` | `ppr_mandatory` | — | — | no |
| 2.1 | `aocc_contacts` | — | `aocc` | — | no |
| 2.2 | `landing_parking_restrictions` | `landing_parking_restrictions` | — | — | no |
| 2.3 | `atc_satco_contacts` | `atc_satco_not_applicable` | `atc`, `satco` | — | no |
| 2.4 | `security_team_required` | `security_team_required` | `security_org` | — | no |
| 3.1 | `gha_contacts` | `gha_none_available` | `gha` | — | no |
| 3.2 | `catering_contacts` | `catering_none_available` | `catering` | — | no |
| 3.3 | `mro_contacts` | `mro_none_available` | `mro` | — | no |
| 4.1 | `bank_aai_ans` | — | — | `bank_aai_ans` (≤ 3) | yes |
| 4.2 | `bank_landing_parking_housing` | — | — | `bank_landing_parking_housing` (≤ 3) | yes |
| 4.3 | `other_agency_fees` | — | — | `other_agency_fees` (many, ≤ 10) | yes |

Limits: ≤ 10 contacts per category; ≤ 3 accounts each for `bank_aai_ans` and `bank_landing_parking_housing`, ≤ 10
`other_agency_fees` accounts (B20). Account positions follow the airport's order; none is marked preferred. Bank questions are the "bank questions" for
attachment permissions (§13).

### 4.7 Bank

Masking (DB §10.5): account number `••••4321`; IFSC `SBIN0••••••`; holder `R•••• K••••`; billing email
`a•••@example.org`; bank/branch and fee description in full.

```
BankAccountMasked {
  id: Id, purpose: string, position: int,
  accountHolder: string?, bankBranch: string?, accountNumber: string?, ifsc: string?, billingEmail: string?, feeDescription: string?,
  validation: { status: string, method: string?, nameMatchScore: int?, ifscBank: string?, ifscBranch: string?,
                validatedAt: DateTime?, carriedOver: bool, mismatchAck: { by: UserRef, at: DateTime, reason: string }? },
  alsoUsedBy: [{ airportId: Id, icaoCode: string, answerSetId: Id }],   # same account_hmac on other live airports' needs_review or confirmed sets (B39), max 10, newest first
  meta: { source: "form"|"rules"|"ai"|"admin"|"carried", confidence: "high"|"low" }?   # B38: field_meta `bank.<purpose>.<position>`
}
BankValidation {
  id: Id, method: string, provider: string?, status: string, nameAtBank: string?,   # masked like a holder name
  nameMatchScore: int?, ifscBank: string?, ifscBranch: string?, providerReference: string?,   # "••••" when present
  errorCode: string?, costInr: number?, triggeredBy: { type: string, user: UserRef? },
  requestedAt: DateTime, completedAt: DateTime?
}
```

`validation.method`/`carriedOver` come from the latest validation (`carriedOver` = method `carry_over`).

### 4.8 Files, replies, history, admin

```
Attachment {
  id: Id, originalFilename: string, contentType: string, sizeBytes: int, scanStatus: string,
  source: "form_upload"|"email_attachment"|"zoho_upload", questionKey: string?,
  bankPosition: int?,  # B78: the account of a bank question's attachment (DB §8.15)
  answerSetId: Id?, inboundEmailId: Id?,
  deleteAfter: DateTime?, contentDeleted: bool, createdAt: DateTime, lockVersion: int
}
ReplyListItem {
  id: Id, source: "email"|"web_form"|"zoho_form",        # B88: id of the inbound email, answer set or Zoho delivery
  receivedAt: DateTime, kind: string?, fromAddress: string?, fromName: string?, subject: string?,
  matchStatus: string, matchedBy: string?, airport: AirportRef?, matchedEmailId: Id?, processingStatus: string?,
  answerSetId: Id?, attachmentCount: int, contentDeleted: bool,
  zohoStatus: string?, zohoError: string?,                # B88: a Zoho delivery's status and error (§21a.2)
  replaced: bool                                          # B88: a form's set replaced by a newer submission (A33)
}
ReplyDetail = ReplyListItem + {
  toAddresses: string[], ccAddresses: string[],           # "+onb-<token>" shown as "+onb-••••"
  messageId: string, inReplyTo: string?, folder: string?, matchedByUser: UserRef?, processingError: string?,
  parseMethod: string?, rulesFieldsFound: int?,
  aiCall: { provider, model, status, inputTokens: int?, outputTokens: int?, estimatedCostUsd: number? }?,
  attachments: Attachment[], skippedAttachments: [{ filename: string, sizeBytes: int, reason: string }],
  answerSets: [{ id: Id, status: string, createdAt: DateTime }], lockVersion: int,
  forwardResult: { refused: "forwarding_off"|"airport_not_mailable"|"no_open_cycle"|"no_address"|null,
                   addresses: [{ address: string, outcome: "forwarded"|"already_recipient"|"invalid"|"limit_reached",
                                 recipientId: Id?, emailId: Id? }] }?   # B66: kind forward_request only
  ignored: { reason: string?, at: DateTime, by: UserRef? }?   # B84: while matchStatus is ignored, from the §14.6
                                                              # change set that set it (by null: the system)
}
ChangeSetItem {
  id: Id, occurredAt: DateTime, actor: { type: string, userId: string?, name: string?, role: string? },   # airport: see below
  source: string, reason: string?, timeline: { type: string, id: Id, label: string }?, related: { type: string, id: Id }?,
  restoreOf: Id?, fieldChangeCount: int, summary: string[]       # ≤ 5 lines "<label>: <field> <old> → <new>", sensitive values "••••"
  actionCounts: { added: int, changed: int, removed: int, viewed: int, exported: int }   # B48; airport-scoped like the count
}
FieldChange {
  id: Id, entityType: string, entityId: Id, entityLabel: string?, field: string?, action: string,
  oldValue: any, newValue: any, isSensitive: bool, restorable: bool    # sensitive values masked, table below
}
JobRun { id: Id, job: string, runTrigger: "schedule"|"manual", requestedBy: UserRef?, status: string,
         requestedAt: DateTime, startedAt: DateTime?, finishedAt: DateTime?, summary: object?, error: string? }
```

`timeline.label` = the airport's ICAO.

`summary` (B26): the first five field changes of the change set in recording order, one line each,
`<entityLabel>: <field> <old> → <new>`; a missing side (`added`, `removed`) is shown as `—`; a row without a field is
`<entityLabel>: <action>`; values as in `FieldChange` (sensitive ones masked, table below).

**Masking of sensitive history values** (B12; in `FieldChange`, `ChangeSetItem.summary` and restore previews; the
last path segment, or the field, decides; DB §10.5 functions):

| Field | Shown as |
|---|---|
| `name`, `contact_person`, `account_holder`, `name_at_bank` | `mask_name` |
| `email`, `billing_email`, `submitted_by_email`, `apd_email`, `terminal_manager_email` | `mask_email` |
| `phone` | `mask_phone` |
| `account_number` | `mask_account_number` |
| `ifsc` | `mask_ifsc` |
| `organization_name`, `bank_branch`, `fee_description` | in full (organisation / bank names, as in §4.7) |
| anything else (`excel_description`, `excel_new_value`, `provider_reference`, …) | `••••` |

A truncated value (DB §10.6 rule 4) is masked the same way; its reveal (§15.4) adds `truncated: true`.

Airport actor (B3): change sets with `actor_type = 'airport'` store no `actor_user_id`, `actor_name` or `actor_email`.
`actor.name` is computed for display from `source` + related answer set: channel `email_reply` → `"Airport reply"`,
`hosted_form` → `"Airport web form"`; `userId`/`role` null. The sender's address is read from the related answer set
(`submitted_by_email`) or its reply (`from_address`) — ordinary, erasable rows — never from the history.

---

## 5. Group 1 — Platform

### 5.1 `GET /api/v1/health`

No login. **200** when all checks are `ok`, else **503**; same body either way:

```
Health { status: "ok"|"fail", version: string, checks: { database: "ok"|"fail", nodeAdmins: "ok"|"fail", worker: "ok"|"fail" } }
```

- `version` = `importlib.metadata.version("pyservices")` (the `pyproject.toml` package version).
- `database`: `SELECT 1` on the app engine.
- `nodeAdmins`: `NodeAdminDirectory.check_schema()`.
- `worker`: a `core_job_runs` row with `job='scheduler'`, `status='succeeded'`, `finished_at` within the last 15 min.
- No error text, ever. The existing `{"status":"ok"}` health route is replaced by this one.
- Each check catches every error (including `ConfigMissing` when `DATABASE_URL` or `NODE_DB_NAME` is not set) and
  reports `fail`; a failure is logged with the error's class name only.
- Start-up, in the app's lifespan (B23, B24): first `check_settings(app.state.settings)` (DB §3) — its `ValueError`
  stops the start (the message names the key only); then `check_schema()` through `get_node_admins`; on any failure
  (including `ConfigMissing`) log `ERROR node_admins_schema_unreadable` (the app still starts).

### 5.2 `GET /api/v1/me`

Any logged-in admin (`current_user`). **200**:

```
Me { userId: string, firstName: string?, lastName: string?, email: string?, role: "admin"|"superadmin",
     nodeRole: "admin"|"superadmin", superadminConfirmed: bool }
```

### 5.3 `GET /my-permissions`

Any logged-in admin; **not** behind the access gate (§3.2). **200** `{ permissions: string[], superadminCapabilities:
string[] }` — `permissions` = keys without the `onboarding.` prefix the user has, sorted, and **empty when the user
lacks `view`** (B44: the other keys mean nothing without access; `PermissionService.allowed_keys` returns the empty
set then, `effective` is unchanged so §16 still shows each stored value); `superadminCapabilities` = DB §10.9
`capabilities(user)`.

### 5.4 `GET /meta`

`view`. **200**:

```
Meta {
  questionnaireVersion: "v3",
  sections: [{ number: int, title: string, intro: string? }],
  questions: [{ section: int, number: string, key: string, label: string, shortLabel: string, answerTypes: string[],
                answerKeys: string[], contactCategories: string[], bankPurpose: string?, maxAccounts: int?,
                attachments: bool }],
  answerKeys: [{ key: string, label: string, type: "yes_no"|"text", maxLength: int?, question: string }],
  contactCategories: Option[], bankPurposes: Option[], operatorTypes: Option[], designations: Option[],
  mailRoles: Option[], answerStatuses: Option[], mailingStates: Option[], blockerCodes: Option[],
  emailKinds: Option[], emailStatuses: Option[], cyclePurposes: Option[], cycleStatuses: Option[],
  answerSetStatuses: Option[], channels: Option[], parseMethods: Option[], validationStatuses: Option[],
  matchStatuses: Option[], processingStatuses: Option[], replyKinds: Option[], historySources: Option[], jobs: Option[]
}
```

`maxAccounts` = the account limit of the question's bank purpose (§4.6: 3 for 4.1 and 4.2, 10 for 4.3), null for other questions (B20).
`sections`, `questions` and `questionnaireVersion` come from `questions.CURRENT` (labels verbatim; `intro` =
the section's intro text in that module, used verbatim by the form page §21.1) plus `QUESTION_STORAGE` (§4.6);
`section`/`answerTypes` shapes per F16. Each option list contains
**every** value of its source, in that order: `validationStatuses` ← `ck_oba_validation_status` (includes
`not_validated`); `parseMethods` ← `ck_oas_parse_method`; `answerStatuses`, `mailingStates`, `blockerCodes` ← §4.2;
`jobs` ← `ck_cjr_job`; every other list ← the CHECK of the column of the same meaning. Labels (exact):

- answerKeys: `slot_format` "Specific slot format required", `slot_followup` "Slot approval follow-up needed",
  `ppr_mandatory` "PPR mandatory", `landing_parking_restrictions` "Landing / parking restrictions",
  `atc_satco_not_applicable` "ATC / SATCO not applicable", `security_team_required` "Approved security team required",
  `gha_none_available` "No approved GHAs", `catering_none_available` "No approved catering providers",
  `mro_none_available` "No approved MRO providers".
- contactCategories: Slot request email, Slot follow-up phone, AOCC, ATC, SATCO, Security organisation, Ground
  handling agency, Catering provider, MRO provider. bankPurposes: "AAI & ANS charges", "Landing, parking & housing
  charges", "Other agency fees".
- operatorTypes: AAI, Private, State government, Public sector, Defence, Civil–defence joint, Other. designations:
  "Airport Director (APD)", "Terminal Manager", "Other". mailRoles: To, CC, "Not included".
- channels: `zoho_form` "Zoho Forms" (B73; the others use the rule below).
- All other labels: the value with `_` replaced by a space and the first letter capitalised (`awaiting_answer` →
  "Awaiting answer").

---

## 6. Group 2 — Dashboard

### 6.1 `GET /dashboard`

`view`. Computed live. **200**:

```
Dashboard {
  generatedAt: DateTime,
  mailing: { enabled: bool, today: { date: Date, addressesSent: int, dailyLimit: int }, windowOpen: bool,
             nextWindowAt: DateTime?, queued: int, unknown: int, failedLast7Days: int, bouncedRecipients: int,
             pausedAirports: int },
  airports: { total: int, byAnswerStatus: { neverAsked, awaitingAnswer, inReview, upToDate, noResponse, notContactable: int } },
  review: { needsReview: int, oldestSubmittedAt: DateTime?, bankWarnings: int, bankNoticesAwaitingApproval: int },
  replies: { unmatched: int },                    # match_status IN ('unmatched','ambiguous') + Zoho deliveries to assign (B88)
  inbox: { lastCheckAt: DateTime?, lastSuccessAt: DateTime?, consecutiveFailures: int },   # worst folder
  jobs: [{ job: string, lastRunAt: DateTime?, lastStatus: string? }],                      # omitted when not a confirmed superadmin
  superadmins: { awaitingConfirmation: int },                                               # omitted when not a confirmed superadmin (B44)
  aiSpend: { month: "YYYY-MM", spentUsd: number, spentInr: number, budgetUsd: number },     # omitted without ai_spend.view
  bankValidationSpend: { month: "YYYY-MM", spentInr: number, budgetInr: number }            # omitted without bank.validate
}
```

`awaitingConfirmation` = live Node admins (`NodeAdminDirectory.list_live()`) with role `superadmin` and no
`core_superadmins` row with `active = TRUE` (the *waiting* rows of the Access page, §26).

Definitions: `addressesSent` = count of `onboarding_email_recipients` of emails with status `sending`/`sent`/`unknown`
whose `sending_started_at` is in today (local); `windowOpen` per §23.3 window rule; `queued`/`unknown` = email counts;
`failedLast7Days` = emails `failed_at` in the last 7×24 h; `bouncedRecipients` = live recipients of live airports with `bounced_at` (B36);
`pausedAirports` = live airports paused; `airports.total` = live airports; `bankWarnings` = accounts with warnings in
`needs_review` sets; `spentUsd` = sum of `estimated_cost_usd` this local month; `spentInr` = `spentUsd × ai.usd_to_inr`;
bank spend = sum of `cost_inr` of validations requested this local month.

### 6.2 `GET /dashboard/week` (B71)

`view`. Computed live; separate from §6.1 so moving between weeks does not reload the dashboard. Query: `from` = Date
(optional; any day, snapped to the Monday of its week; without it the current local week; a future week is allowed and
gives zeros); not a `YYYY-MM-DD` date → 422. **200**:

```
DashboardWeek {
  from: Date,                 # the Monday
  to: Date,                   # the Sunday
  today: Date,                # the local today (the client marks it and stops its "next" arrow)
  timezone: string,           # mailing.timezone
  days: [Date × 7],           # Monday to Sunday
  rows: [{ key: string, counts: [int × 7], total: int }]   # counts[i] is days[i]; total = sum of counts
}
```

Days are local days in `mailing.timezone` (`clock.day_bounds_utc`), so an email sent at 23:30 IST on a Monday
(18:00 UTC) counts on Monday and one sent at 00:10 IST on Tuesday (Monday 18:40 UTC) on Tuesday. Rows, always all six
in this order:

| key | counts | on the local day of |
|---|---|---|
| `requestsSent` | `onboarding_emails` kind `request`, status `sent` | `sent_at` |
| `remindersSent` | kind `reminder`, status `sent` | `sent_at` |
| `emailsFailed` | emails of any kind with `failed_at` set, whatever their status now | `failed_at` |
| `repliesReceived` | `onboarding_inbound_emails` kind `reply` or `forward_request` (not `auto_reply`, `bounce`, `other`), any match status | `received_at` |
| `answersSubmitted` | answer sets with channel `hosted_form`, `email_reply` or `zoho_form` (from the airport, B73; not `admin_edit`), any status | `submitted_at` |
| `answersConfirmed` | answer sets with status `confirmed` (review confirm, admin edit, restore) | `reviewed_at` |

Data of deleted airports (`deleted_at` set) is left out of every row; inbound emails matched to no airport still
count. `emailsFailed` counts a failure on the day it happened even when the email was queued again (§10.5, which keeps
`failed_at`) and later sent, so that email is in `emailsFailed` on its failure day and in its sent row on its sending
day; an email that failed again counts once, on its latest failure (`failed_at` is overwritten), as in
`failedLast7Days` (§6.1). For a parsed reply `submitted_at` is the reply's `received_at` (§23.5). Every confirmation
sets `reviewed_at` (`answers._confirm`, §11.5; an admin edit or restore is confirmed at once) and a confirmed set never
changes status, so each confirmed version counts once. The retention job (§23.8) only blanks contents and never deletes
these rows, so old weeks keep their counts.

One grouped query per row over the week's UTC range, the local day found in SQL from the eight day bounds. Indexes:
`ix_onboarding_emails_sent` (both sent rows), `ix_onboarding_inbound_emails_match` (every `match_status` listed,
`received_at` range), `ix_onboarding_answer_sets_status_submitted` (every status listed, `submitted_at` range; for
`answersConfirmed` the `confirmed` rows, then `reviewed_at`). `failed_at` has no index, so `emailsFailed` reads the
whole `onboarding_emails` table, as `failedLast7Days` already does (B71).

---

## 7. Group 3 — Airports

| Method and path | Permission |
|---|---|
| `GET /airports` | `view` |
| `GET /airports/facets` | `view` |
| `GET /airports/{id}` | `view` |
| `POST /airports` | `airports.edit` |
| `PATCH /airports/{id}` | `airports.edit` |
| `POST /airports/{id}/delete` | `records.delete` |
| `POST /airports/{id}/restore` | `records.delete` |

### 7.1 `GET /airports`

Query: `q` (contains, case-insensitive, over ICAO, IATA, name, city; 1–100 chars) · `icaoCode` (exact) · `state`,
`operatorType`, `answerStatus`, `mailingState` (comma lists) · `isActive`, `emailContactable` (`true`/`false`) ·
`deleted` = `exclude` (default) | `only` (requires `records.delete`, else 403) · `sort` = `icaoCode` (default) | `name` |
`state` | `lastConfirmedAt` | `nextSendDueAt` (± prefix; NULLs last) · `page`, `limit`.
**200** `Page<AirportListItem>`.

### 7.2 `GET /airports/facets`

Same filters as the list except `page`, `limit`, `sort`. **200**
`{ state: [{value, count}], operatorType: [...], answerStatus: [...], mailingState: [...] }` — counts under the other
filters, values with count 0 omitted, sorted by value.

### 7.3 `GET /airports/{id}`

**200** `Airport`. A deleted airport → 404 unless the user has `records.delete`.

**Deleted airports in every `/airports/{id}/…` endpoint (B26):** reads (§7.3, §8.1, §9.1, §9.5, §15.2) → 404 unless
the user has `records.delete`; writes (§7.5, §8.2–§8.7, §9.2–§9.4, §9.6–§9.8) → 404 for everyone (the airport and its
recipients are hidden), except §7.6 (409 `wrong_state`) and §7.7. `GET /cycles/{id}` and `POST /cycles/{id}/cancel`
follow the cycle's airport.

### 7.4 `POST /airports`

Body:

| Field | Type | Req | Rules |
|---|---|---|---|
| `icaoCode` | string | yes | uppercased; `^[A-Z]{4}$` |
| `iataCode` | string? | no | uppercased; `^[A-Z]{3}$` |
| `name` | string | yes | ≤ 200 |
| `operatorName` | string | yes | ≤ 255 |
| `operatorType` | string | yes | operator type value |
| `state` | string | yes | ≤ 100 |
| `city` | string | yes | ≤ 150 |
| `atcSatcoApplicable` | bool? | no | null/omitted → default from operator type (DB §8.2) |
| `emailContactable` | bool | yes | |
| `notContactableReason` | string? | if `emailContactable` false | ≤ 255 |
| `isActive` | bool | no | default true |
| `recipients` | RecipientCreate[] | no | ≤ 10; same rules as §8.2; duplicate emails inside the list → 422 |
| `mailing` | `{ autoMailingEnabled: bool }` | no | needs `airport_mailing.edit` |

**201** `Airport`, header `Location: /api/v1/onboarding/airports/{id}`.
**Errors:** 409 `icao_exists` (live airport) · 409 `airport_deleted` with `details: [{"airportId": "…"}]` (deleted
airport with that ICAO) · 409 `iata_exists` (also when a deleted airport holds the IATA) · 422 · 403 (incl. `mailing`/`mailRole` without `airport_mailing.edit`).
**Effects (one transaction):**
1. Insert airport (`source='manual'`), mailing row, recipients (`source='manual'`, default roles per DB §8.4).
2. `auto_mailing_enabled` = `mailing.autoMailingEnabled` if sent, else `true` when a usable `to` recipient exists,
   else `false`. If enabled and the airport is contactable, active and has a usable `to`: `next_send_due_at = now`,
   `next_send_kind = 'request'` (first email right away; the scheduler queues it on its next run).
3. One change set (source `admin_edit`, timeline airport): `added` for airport, mailing and each recipient.

### 7.5 `PATCH /airports/{id}`

Body: `lockVersion` (req) + any of `iataCode`, `name`, `operatorName`, `operatorType`, `state`, `city`,
`atcSatcoApplicable`, `emailContactable`, `notContactableReason`, `isActive`; optional `reason`.
Rules: `icaoCode` in the body → 422 "ICAO cannot be changed"; `iataCode` only when the stored value is NULL, else 422
"IATA cannot be changed"; `notContactableReason` required when the result has `emailContactable = false`; when the result has `emailContactable = true`, `not_contactable_reason` is set to NULL (recorded as `changed`, B26).
**200** `Airport`. **Errors:** 404 · 409 `stale` · 409 `iata_exists` · 422.
**Effects:** one change set (`admin_edit`) with `changed` per field; if `emailContactable` or `isActive` changed, the
scheduler re-evaluates on its next run (no immediate mail).

### 7.6 `POST /airports/{id}/delete`

Body `{ lockVersion: int, reason: string }`. **200** `Airport` (with `deletedAt`).
**Errors:** 404 · 409 `stale` · 409 `wrong_state` (already deleted) · 409 `email_sending` (an email of the airport is
`sending`).
**Effects (one transaction, lock order §3.6 — airport, cycle, emails `FOR UPDATE` (the `email_sending` check runs
after the lock), answer sets; one change set `admin_edit` with the reason):**
1. `deleted_at/by` set.
2. Answer sets `needs_review` → rejected through `reject_answer_set(set, "airport deleted", user, recorder)` (§11.6:
   attachments `delete_after = now + 180 days`; an `answer_received` cycle goes back to `awaiting_answer`). Their
   `queued` bank validations are withdrawn by the bank worker (§23.7 step 2).
3. Open cycle (now `awaiting_answer`) → `cancelled`, `cancel_reason='airport deleted'`, `closed_at=now` (DB §8.5:
   cancel only from `awaiting_answer`, which step 2 guarantees).
4. Notices `awaiting_approval` → `discarded`, `discard_reason='airport deleted'`.
5. Emails `queued` → `failed`, `failed_at=now`, `last_error='withdrawn: airport deleted'`.
6. Mailing: `next_send_due_at/kind` cleared. Recipients untouched (hidden with the airport).

### 7.7 `POST /airports/{id}/restore`

Body `{ lockVersion: int, reason: string }`. **200** `Airport`. **Errors:** 404 · 409 `stale` · 409 `wrong_state`
(not deleted).
**Effects:** `deleted_at/by` cleared; mailing paused: `pause_code='restored'`, `paused_until=NULL`,
`pause_source='system'`, `pause_reason=<reason>`; one change set (`admin_edit`).

---

## 8. Group 4 — Recipients

| Method and path | Permission |
|---|---|
| `GET /airports/{id}/recipients` | `view` (`deleted=include` needs `records.delete`) |
| `POST /airports/{id}/recipients` | `airports.edit` (+ `airport_mailing.edit` if `mailRole` sent) |
| `PATCH /recipients/{id}` | `airports.edit` |
| `POST /recipients/{id}/mail-role` | `airport_mailing.edit` |
| `POST /recipients/{id}/do-not-contact` | `airport_mailing.edit` |
| `POST /recipients/{id}/clear-bounce` | `airport_mailing.edit` |
| `POST /recipients/{id}/delete` | `records.delete` |

§8.3–§8.6 on a deleted recipient → 409 `wrong_state` (as §8.7, B27). All recipient endpoints return 404 when the
recipient's airport is deleted (except the list with
`deleted=include`, which still requires the airport to be visible to the user).

### 8.1 `GET /airports/{id}/recipients`

Query `deleted` = `exclude` (default) | `include`. **200** `{ items: Recipient[] }` (not paged; order: `mailRole` to,
cc, none, then `createdAt`).

### 8.2 `POST /airports/{id}/recipients`

Body `RecipientCreate`: `name` string? ≤ 150 · `designation` (req) · `designationOther` (req when `other`, ≤ 100) ·
`email` (req) · `phone` string? · `mailRole` optional (default `to` for `apd`, else `cc`).
**201** `Recipient` + `warnings: [{"code": "email_used_by_other_airport", "icaoCodes": ["VOXX"]}]` (omitted when
there is no warning, B27) (the
address is live on another live airport). **Errors:** 404 · 409 `recipient_exists` · 422.
**Effects:** insert; change set (`admin_edit`); then **§8.8 rules**.

### 8.3 `PATCH /recipients/{id}`

Body `lockVersion` + any of `name`, `designation`, `designationOther`, `phone`; optional `reason`. `email` in the body
→ 422 "email cannot be changed". **200** `Recipient`. Effects: change set; §8.8 rules (designation does not change
`mailRole`).

### 8.4 `POST /recipients/{id}/mail-role`

Body `{ mailRole: "to"|"cc"|"none", lockVersion: int, reason: string? }`. **200** `Recipient`. Effects: change set;
§8.8.

### 8.5 `POST /recipients/{id}/do-not-contact`

Body `{ doNotContact: bool, reason: string? (required when true), lockVersion: int }`. Turning off clears
`do_not_contact_reason`. **200** `Recipient`. Effects: change set; §8.8.

### 8.6 `POST /recipients/{id}/clear-bounce`

Body `{ reason: string, lockVersion: int }`. 409 `wrong_state` when `bounced_at` is NULL. Clears `bounced_at`,
`bounce_reason` (keeps `bounce_count`). **200** `Recipient`. Effects: change set; §8.8.

### 8.7 `POST /recipients/{id}/delete`

Body `{ reason: string, lockVersion: int }`. 409 `wrong_state` if already deleted. Soft delete. **200** `Recipient`.
Effects: change set; §8.8.

### 8.8 Rules after every recipient change (same transaction)

1. Count usable `to` recipients of the airport.
2. **None left** and the airport is live, active, contactable and not already paused:
   - `bounce.no_to_action = pause_airport` → pause: `pause_code='no_to_recipient'`, `paused_until=NULL`,
     `pause_source='system'`, `pause_reason='No usable To recipient'`; recorded in the same change set.
   - `use_cc` → nothing (the sender uses CC recipients as To).
3. **At least one** usable `to` and `pause_code = 'no_to_recipient'` → pause cleared (all four columns NULL); recorded.
   Other pause codes are never lifted automatically.
4. Addresses for queued emails are resolved when the sender takes them, so no email row is changed here.

The system pauses of rule 2 / rule 3 and of §7.7 do not bump the mailing row's `lock_version` (system changes, DB
§8.3); they are recorded in the change set (B27). §7.6 records: the airport's `deleted_at` / `deleted_by`, the
rejections (§11.6), the cycle's `status` / `cancel_reason` / `closed_at`, and each discarded notice's `status` /
`discard_reason`; withdrawn queued emails and the cleared `next_send_*` are not recorded (DB §10.6).

---

## 9. Group 5 — Airport mailing and cycles

| Method and path | Permission |
|---|---|
| `GET /airports/{id}/mailing` | `view` |
| `PATCH /airports/{id}/mailing` | `airport_mailing.edit` |
| `POST /airports/{id}/mailing/pause` | `airport_mailing.edit` |
| `POST /airports/{id}/mailing/resume` | `airport_mailing.edit` |
| `GET /airports/{id}/cycles` | `view` |
| `GET /cycles/{id}` | `view` |
| `POST /airports/{id}/cycles` | `airport_mailing.edit` |
| `POST /cycles/{id}/cancel` | `airport_mailing.edit` |
| `POST /airports/{id}/send-reminder` | `reminders.send` |

### 9.1 `GET /airports/{id}/mailing` → **200** `AirportMailing`.

### 9.2 `PATCH /airports/{id}/mailing`

Body `{ autoMailingEnabled?: bool, intervalDaysOverride?: int|null (1–730), lockVersion: int, reason?: string }`.
**200** `AirportMailing`. Effects: change set; then `scheduler.recalculate_airport(airport_id)` (§23.2 step 3) in the
same transaction (B17: the first date of an airport never asked comes only from §23.2 step 3 rule 2 — `now`, or
`last_confirmed_at + I` when it already has confirmed answers).

### 9.3 `POST /airports/{id}/mailing/pause`

Body `{ until: Date|null, reason: string, lockVersion: int }`. `until` must be after today (local) else 422.
Sets `pause_code='admin'`, `pause_source='admin'`, `pause_reason=reason`, `paused_until` = `local_midnight_utc(until)`
or NULL. Replaces any existing pause. **200** `AirportMailing`. Change set.

### 9.4 `POST /airports/{id}/mailing/resume`

Body `{ lockVersion: int, reason?: string }`. 409 `wrong_state` when not paused. Clears the four pause columns (any
code); recalculates (a send that fell due is due now; window still applies). **200** `AirportMailing`. Change set.

### 9.5 `GET /airports/{id}/cycles` → **200** `{ items: Cycle[] }` newest first. `GET /cycles/{id}` → **200** `CycleDetail`.

### 9.6 `POST /airports/{id}/cycles` — start a new cycle now

Body `{ reason: string }`. First locks the airport row (§3.6); the checks run after the lock, so two clicks or a
click racing the scheduler give one cycle and one 409 `cycle_open`. Checks in this order → 409: `not_mailable` (inactive or not contactable; a deleted airport → 404, B26/B31) ·
`cycle_open` · `paused` · `no_to_recipient` (no usable `to` and `bounce.no_to_action = pause_airport`, or no usable
recipient at all) · `mailing_disabled` · `daily_limit` (today's addresses — To + CC of emails in
`sending`/`sent`/`unknown` with `sending_started_at` since local midnight — + the airport's usable addresses >
`mailing.daily_limit`) · `company_details_missing` (B70: an `ONBOARDING_*` company detail of the email is not set or
not valid — blank, a placeholder, `websiteUrl` not an http(s) URL; the message names the settings, never values).
**Effects (one transaction):** create cycle (`cycle_number` = max + 1, `purpose` = `first_request` if the airport has
no cycle else `revalidation`, `status='awaiting_answer'`, `started_at=now`); queue a request email (§24.1, `sequence_in_cycle = 1`) with
`triggered_by='admin'`, user id, `ignoreWindow=true`; mailing `next_send_due_at/kind` cleared; change set
(`admin_edit`, related email). **202** `{ cycleId: Id, emailId: Id }`.

### 9.7 `POST /cycles/{id}/cancel`

Body `{ reason: string, lockVersion: int }`. Locks airport, cycle, then the cycle's emails `FOR UPDATE` (§3.6). 409
`wrong_state` unless `awaiting_answer`; 409 `email_sending` if an email of the cycle is `sending`. Effects: `cancelled`, `cancel_reason`, `closed_at=now`; queued emails of the cycle → `failed`
(`withdrawn: cycle cancelled`); recalculate (next request = cancel date + interval). **200** `Cycle`. Change set.

### 9.8 `POST /airports/{id}/send-reminder`

Body `{ reason?: string }`. First locks the airport row, then the open cycle (§3.6); the checks run after the locks,
so two clicks queue one reminder and `reminders_sent` never passes the limit. Checks → 409: `mailing_disabled` · `paused` · `no_open_cycle` (no cycle `awaiting_answer`) ·
`already_queued` (a request/reminder of that cycle is `queued` or `sending`) · `max_reminders`
(`reminders_sent >= reminders.max_per_cycle` and `after_max <> keep_reminding`) · `no_to_recipient` · `daily_limit`
(same count as §9.6: addresses (To + CC) of emails in `sending`/`sent`/`unknown` whose `sending_started_at` is since
local midnight in `mailing.timezone`, + this reminder's usable addresses, > `mailing.daily_limit`) ·
`company_details_missing` (as §9.6, B70). A manual reminder
counts towards the max reminders and the daily/hourly limits (M7).
Effects: queue reminder (§24.1, `sequence_in_cycle` = count of the cycle's request/reminder emails + 1,
`ignoreWindow=true`, `triggered_by='admin'`); cycle `reminders_sent += 1`, `last_reminder_at = now`; change set.
**202** `{ emailId: Id }`.

---

## 10. Group 6 — Emails

| Method and path | Permission |
|---|---|
| `GET /emails` | `view` |
| `GET /emails/{id}` | `view` |
| `GET /emails/{id}/preview` | `view` |
| `POST /emails/{id}/mark-sent` | `airport_mailing.edit` |
| `POST /emails/{id}/requeue` | `airport_mailing.edit` |
| `GET /templates/{key}/versions/{version}/preview` | `view` |

### 10.1 `GET /emails`

**B75 (v2.3.39):** `kind` also takes `answers_followup`; §10.5 requeue of one has no cycle check.

**B66 (v2.3.32):** `kind` also takes `forward`. §10.5 requeue of a `forward`: its cycle must be `awaiting_answer`
(409 `not_mailable`), without the `already_queued` check (a forward never blocks or is blocked by a request /
reminder).

Query: `airportId`, `cycleId` · `kind`, `status`, `triggeredBy` (comma lists) · `hasBounces` (bool) · `sentFrom`,
`sentTo` (Date) · `sort` = `-createdAt` (default) | `createdAt` | `sentAt` | `-sentAt` · paging. Emails of deleted
airports are included only for users with `records.delete`. **200** `Page<EmailListItem>`.

### 10.2 `GET /emails/{id}` → **200** `EmailDetail`.

### 10.3 `GET /emails/{id}/preview`

Re-renders `TEMPLATES[template_key][template_version]` with `render_context` and the questionnaire
`questions.get(render_context.questionnaireVersion)` (request/reminder), the form URL and reply address replaced by
`••••` placeholders (`https://••••`, `••••@••••`), bank notices with masked account values. **200**
`text/html; charset=utf-8` with header `Content-Security-Policy: sandbox; default-src 'none'; img-src data: https:;
style-src 'unsafe-inline'`. `?format=text` → `text/plain` (the text part). Nothing is logged as access. A stored
`render_context` without a value the template needs → 409 `cannot_render`, naming the fields (B70).
The module (§26) shows this HTML in an `<iframe sandbox="">` through `srcdoc`, with the same policy minus `sandbox` as a
`<meta http-equiv="Content-Security-Policy">` first in `<head>` (a header does not reach `srcdoc`), and keeps
`format=text` as a "Text" toggle (B72).

### 10.4 `POST /emails/{id}/mark-sent`

Body `{ reason: string, lockVersion: int }`. Only `unknown` (else 409 `wrong_state`). Sets `sent`, `sent_at =
sending_started_at`; mailing `last_sent_at` updated if later; recalculate. **200** `EmailDetail`. Change set.

### 10.5 `POST /emails/{id}/requeue`

**B58 (v2.3.31):** For a `request` / `reminder`: the airport, the email's cycle and the email are locked in the §3.6 order; 409 `not_mailable` unless the cycle is `awaiting_answer` (an `answer_received` cycle is no longer mailed); 409 `already_queued` (the §9.8 message) when another request / reminder of the cycle is `queued` or `sending`. Other kinds are unchanged.

Body `{ reason: string, lockVersion: int }`. Only `unknown` or `failed` (else 409 `wrong_state`). 409 `not_mailable`
when the airport is deleted, or (request/reminder) the cycle is not open. Sets `queued`, `queued_at=now`,
`last_error=NULL`, `settings_snapshot.ignoreWindow=false`. The email keeps its tokens and `message_id` (DB F3, B9),
so a copy that did arrive earlier keeps working and the airport may receive the same email twice. **202**
`{ emailId: Id }`. Change set.

### 10.6 `GET /templates/{key}/versions/{version}/preview` (B95)

`key` = `reply` | `link` | `zoho` | `forward` (the templates with a `template.version.*` setting, DB §11); `version` =
a version in `TEMPLATES[key]` or `latest` (the newest). Anything else → 404 `not_found`. Renders that version as §10.3
renders a stored request (a forward for `forward`) from a context built like §24.2 for a sample airport: `airportName`
"Sample Airport", `icaoCode` "XXXX", `recipientName` "Airport Director" (forward: "Sir/Madam", `forwardedBy`
"Airport Director"), the server's company details (the `samples.SAMPLE` value for each one not set), the current
questionnaire, `https://••••` / `••••@••••` for the form, Zoho and reply links. Same responses as §10.3 (HTML with the
`Content-Security-Policy` header, `?format=text`). Nothing is stored or logged as access.

---

## 11. Group 7 — Answers and review

| Method and path | Permission |
|---|---|
| `GET /answer-sets` | `view` |
| `GET /answer-sets/{id}` | `view` |
| `PATCH /answer-sets/{id}` | `answers.review` (+ `bank.reveal` if `bankAccounts` sent) |
| `POST /answer-sets/{id}/confirm` | `answers.review` |
| `POST /answer-sets/{id}/reject` | `answers.review` |
| `GET /airports/{id}/answers` | `view` |
| `GET /airports/{id}/answer-sets` | `view` |
| `POST /airports/{id}/answer-sets` | `answers.edit` (+ `bank.reveal` if `bankAccounts` sent) |

### 11.1 Shared input shapes

```
AnswerInput   { questionKey: AnswerKey, value: bool|string|null }       # string only for landing_parking_restrictions (≤ 500)
ContactInput  { organizationName?: string (≤ 200), contactPerson?: string (≤ 150), email?: Email, phone?: Phone }
ContactsInput { [category: ContactCategory]: ContactInput[] }            # ≤ 10 per category; positions = list order (1…)
BankInput     { purpose, position: int, keepCurrent?: bool,
                accountHolder?: string, bankBranch?: string, accountNumber?: string, ifsc?: string,
                billingEmail?: Email, feeDescription?: string }
```

Contact rules: email or phone required (422); `slot_request` requires email; `slot_followup` requires phone. Bank
rules: `position` 1–3 for `bank_aai_ans` / `bank_landing_parking_housing`, 1–10 for `other_agency_fees` (B20); `accountNumber` normalised (DB §10.4) 1–20 chars; `ifsc`
normalised and valid; names/branch/fee description ≤ 800 UTF-8 bytes; `feeDescription` only for `other_agency_fees`;
`keepCurrent: true` must not be combined with value fields and copies the encrypted values of the current set's
account with the same purpose/position (422 if none).

### 11.2 `GET /answer-sets`

Query: `status` (comma list, default `needs_review`) · `airportId` · `channel`, `parseMethod` (comma lists) ·
`hasBankWarnings`, `hasLowConfidence`, `aiSkippedBudget` (bool, filters on the flag of the same name) · `submittedFrom`, `submittedTo` (Date) · `sort` = `submittedAt`
(default, oldest first) | `-submittedAt` | `createdAt` | `-createdAt` · paging. Sets of deleted airports excluded.
**200** `Page<AnswerSetListItem>`.

### 11.3 `GET /answer-sets/{id}`

Query `compareTo` = `current` (default) | `previous` | `<answerSetId>`. **200** `AnswerSet` with `comparison` (§4.5).
The raw payload is never returned.

### 11.4 `PATCH /answer-sets/{id}` — corrections during review

Body `{ lockVersion: int, answers?: AnswerInput[], contacts?: ContactsInput, bankAccounts?: BankInput[],
removeBankAccountIds?: Id[], extraAnswers?: object, reason?: string }`. Only while `needs_review` (409 `wrong_state`).
`removeBankAccountIds`: live accounts of this set (another id → 422).
**Effects (one transaction):** answers updated per key; each category present in `contacts` replaced entirely (rows
deleted and re-inserted — allowed while `needs_review`); first each account in `removeBankAccountIds` is marked
removed (`removed_at`, `removed_by_user_id`; never deleted, its validations stay — DB §8.13; `removed` rows
`bank.<purpose>.<position>.*`, sensitive), then each `bankAccounts` entry replaces/creates the live account at
purpose/position (encrypt, HMAC) — so one call can remove an account and fill its position again; an entry for a position
that has a live account changes that row in place (its validations stay with it): fields sent replace the stored value
(`null` clears it), fields not sent stay as they are (the reviewer sees masked values only), `keepCurrent` copies as
§11.1; a position without a live account gets a new row (fields not sent empty) (B34). §23.7 step 1 runs again (a/b/c,
step a against the set's `based_on_answer_set_id`, carry-over recorded in this change set) for a new account and when
the account number, IFSC **or holder name** changed (B14: the name decides `name_mismatch`); the account's earlier
validations still `queued`, or `manual` and `pending`, then end `error`, `error_code='superseded'`, `completed_at=now`
(routine, not recorded, B7); a `provider` validation already `pending` (call in flight) is left, and its result is
stored on that validation only because it is no longer the latest (MS7);
`field_meta[key] = {source: "admin", confidence: "high"}` for every changed key; answer set `lock_version` bumped;
change set (`admin_edit`, related answer set) with one `changed` per field (`answers.<key>`,
`contacts.<category>.<position>.<field>`, `bank.<purpose>.<position>.<field>` — contacts and bank sensitive; DB §10.6
rule 7). **200** `AnswerSet` (without `comparison`).

### 11.5 `POST /answer-sets/{id}/confirm`

Body `{ lockVersion: int, bankMismatchAcks?: [{ bankAccountId: Id, reason: string }], acknowledgeDataChanged?: bool,
reason?: string }`.
**Errors (in this order):** 409 `wrong_state` (not `needs_review`) · 409 `stale` · 409 `mismatch_ack_required`
(`details` = accounts with status `name_mismatch` not acknowledged in this request or earlier) · 409 `data_changed`
(`dataChangedSinceArrival` and `acknowledgeDataChanged` is not `true`).
**Transaction (READ COMMITTED, exact order):**
1. `SELECT … FROM onboarding_airports WHERE id = :airport FOR UPDATE`.
2. Load the set `FOR UPDATE`; re-check status and `lockVersion`.
3. `SELECT MAX(version_number) FROM onboarding_answer_sets WHERE airport_id = :airport FOR UPDATE` → `n`.
4. Store acknowledgements (`mismatch_ack_by_user_id/at/reason`).
5. Set `status='confirmed'`, `version_number = (n or 0) + 1`, `reviewed_by_user_id`, `reviewed_at=now`, bump.
6. Airport: `current_answer_set_id = set`, `last_confirmed_at = now`.
7. Cycle: if the airport has an open cycle → `closed`, `closed_at=now`, `closing_answer_set_id = set` (late answers
   close the open cycle too). If the set's own cycle is a different, already closed cycle, it is left unchanged.
8. Mailing: `scheduler.recalculate_airport` (next request = now + effective interval when anchor `confirmed`).
9. Attachments of the set: `core_files.delete_after = NULL`.
10. Change set (`review_confirmed`, timeline airport, related answer set): `changed status`, `version_number`, airport
    `current_answer_set_id`, acks, **plus the answer differences** (B5, step 11).
11. **Answer differences** (same recorder; so the airport timeline reads field, old → new, who, when): flatten the
    previous current set (the airport's `current_answer_set_id` read in step 1, before step 6) and the confirmed set to
    `{field path: value}` with the answer-set paths `answers.<key>`, `contacts.<category>.<position>.<field>` (one
    value per contact field, B12), `bank.<purpose>.<position>.<field>` (decrypted, field without `_enc`),
    `extra_answers.<key>`; then
    `recorder.diff("onboarding_answer_sets", <confirmed set id>, "<ICAO>: answers v<N>", before, after)` → one
    `changed` row per differing path (`contacts.*`, `bank.*` sensitive → values only in secrets). No previous current
    set → `recorder.added(...)` of the confirmed set's non-null paths instead. The `added` rows written at submission
    (§23.5) stay as they are.
Not blocking: `queued`/`pending`/`invalid`/`error`/`skipped_budget` validations. **200** `AnswerSet`.

**Also on confirm (B36; §11.5 and §11.9, same transaction and change set):**
- **Carried parts are refreshed** (before step 5, only when the set's `based_on_answer_set_id` is not the airport's
  current set read in step 1): every question (§4.6 row, the B33 unit) the airport did not answer — its `field_meta` entries are
  all `carried`, or, for `channel='email_reply'`, it has no entry at all (B37: empty in the reply and in the old set;
  a reviewer's correction or clearing leaves an `admin` entry, so it is kept) — is
  replaced by the current set's values for that question (answer key, contacts of all its categories, live accounts
  copied with encrypted values and HMAC, validation via §23.7 step 1; none there → empty), still `carried`/`high`;
  recorded as `changed` / `removed` / `added` rows on the set. A question a reviewer corrected (`admin`) or the
  airport answered is kept. Reason: the airport never answered a carried part, so it must not undo a newer
  confirmed change (a staff correction by admin edit would otherwise be reverted silently).
- **A "no response" pause ends:** `pause_code='no_response'` with `pause_source='system'` (§23.2 step 2) → the four
  pause columns are cleared before step 8, recorded in this change set. The airport has answered; otherwise it stays
  paused with `paused_until = NULL` and is never asked again. Manual pauses and other codes stay.

### 11.6 `POST /answer-sets/{id}/reject`

Body `{ lockVersion: int, reviewNote: string }`. Only `needs_review`. Effects: `rejected`, `review_note`, reviewer,
bump; the set's cycle (if `answer_received`) → `awaiting_answer` (reminders resume, scheduler recalculates);
attachments of the set: `delete_after = now + 180 days`; change set (`review_rejected`); then
`scheduler.recalculate_airport` (B34; the endpoint calls it after `reject_answer_set`, which does not). **200**
`AnswerSet`.

**Every rejection** (this endpoint, airport delete §7.6, reply reassignment §14.5, newer form submission §21.4) goes
through one helper `reject_answer_set(set, note, reviewer_user_id | None, recorder)`: status, note, reviewer, cycle back
to `awaiting_answer` when it was `answer_received` for this set **and no other `needs_review` set of that cycle remains**
(B17 — otherwise reminders would restart while an answer still waits for review), attachments `delete_after = now + 180
days`.

### 11.10 `POST /answer-sets/{id}/followups` — draft a follow-up (B75, `answers.review`)

Body `{ items: [{ questionKey: string, position?: int, problem: "not_answered"|"invalid_format"|"unclear"|"file_missing"
}] (1–30), note?: string (≤ 500 characters, trimmed, empty → none), reason?: string }`.
Rules (422 `validation_failed`, field named, input never echoed): `questionKey` a question of the set's questionnaire
(`QUESTION_STORAGE` of `questions.get(set.questionnaire_version)`); `position` only for a bank question, 1 … its
`max_accounts`; no item twice (same key and position); the note holds no bank details — an IFSC-like value
(`[A-Za-z]{4}0[A-Za-z0-9]{6}`) or 9 or more digits in a row (spaces and dashes between them allowed) → 422 `note`
(the note is stored in `render_context`, JSON, D1). The items are checked before the 409s below.
**Errors (in this order):** 404 (unknown set, deleted airport, B26) · 409 `wrong_state` "Only the airport's current
confirmed answers can be followed up." (set not `confirmed` or not the airport's `current_answer_set_id`) · 409
`followup_pending` "A follow-up on these answers is waiting for approval." (an `answers_followup` of this set in
`awaiting_approval`) · 409 `company_details_missing` (B70) · 409 `zoho_form_url_missing` (B74, `template.active = zoho`).
**Effects (one transaction; lock order §3.6 the airport, then the set):** `queue_email(kind="answers_followup")`
(§24.1: no cycle, `answer_set_id`, `awaiting_approval`, `triggered_by='admin'`, `ignoreWindow=false`); change set
`admin_edit` (reason), timeline the airport, related the email: one `added_record` on the email,
`"<ICAO>: answers_followup email"`, summary `{answerSetId, questions: [keys]}` (no note, no address).
**201** `EmailDetail`.

### 11.11 `GET /answer-sets/{id}/followups` — `view`

**200** `{ items: (EmailListItem & { plannedAddresses: { to: string[], cc: string[] }? })[] }`: the set's
`answers_followup` emails, newest first (all statuses). `plannedAddresses` = the addresses §23.3 step 4c would use
now, for a follow-up `awaiting_approval` or `queued` (its addresses are written only when it is sent); else null.

### 11.12 `POST /followups/{emailId}/approve` — `answers.review`

Body `{ lockVersion: int }`. 404 unless the email is an `answers_followup`; 409 `wrong_state` unless
`awaiting_approval`; 409 `wrong_state` "Newer answers of the airport were confirmed after this follow-up was drafted:
discard it." (its set is no longer the airport's `current_answer_set_id`); 409 `wrong_state` "The person who answered can no longer
be emailed (or now can): discard this follow-up and draft it again." (whether the submitter is usable, §23.3 step 4c,
differs from `render_context.toSubmitter`: the greeting was written for the other case); 409 `not_mailable` "The airport cannot be
emailed: it is deleted, inactive or not contactable, or there is no usable address." (airport deleted, inactive or not contactable; or no usable submitter (§23.3 step 4c) and
no usable To — with `use_cc` a usable CC is enough). Effects as §12.8: `queued`, `queued_at=now`,
`approved_by_user_id/at`, `ignoreWindow=false`; change set. **202** `{ emailId: Id }`.

### 11.13 `POST /followups/{emailId}/discard` — `answers.review`

Body `{ reason: string, lockVersion: int }`. Only `awaiting_approval`. Effects as §12.9. **200** `EmailDetail`.

An answer to a follow-up arrives as a new answer set through the usual channel (reply token, form token, Zoho `ref`),
`email_id` = the follow-up, no cycle from the email (a reply or Zoho entry takes the airport's open cycle, as for a
notice; the form none); it is reviewed normally (D14, B13).

### 11.7 `GET /airports/{id}/answers` → **200** `AnswerSet` (the current set, no `comparison`) or 404 `no_current_answers`.

### 11.8 `GET /airports/{id}/answer-sets` → **200** `{ items: AnswerSetListItem[] }`, newest first (all statuses).

### 11.9 `POST /airports/{id}/answer-sets` — admin edit

Body `{ basedOnAnswerSetId: Id|null, answers?: AnswerInput[], contacts?: ContactsInput, bankAccounts?: BankInput[],
extraAnswers?: object, reason: string, closeOpenCycle?: bool (default false), bankMismatchAcks?: [{ bankAccountId: Id,
reason: string }], removeBankAccountIds?: Id[] }` (`removeBankAccountIds`: live accounts of the based-on set that are not
copied, B20; another id → 422) (acks refer to the based-on set's account ids and are copied to the new accounts; 409
`mismatch_ack_required` as §11.5).
409 `stale` when `basedOnAnswerSetId` ≠ the airport's current set (null = the airport has none). 404 for a deleted
airport.
**Effects (one transaction):** new set `channel='admin_edit'`, `parse_method='manual'`, `submitted_at=now`,
`based_on_answer_set_id`; everything not sent is copied from the based-on set (answers, contacts, live bank accounts not in
`removeBankAccountIds`, with
their encrypted values and HMAC; their validation via §23.7 step 1); `field_meta` source
`admin` for sent keys; then **confirmed exactly as §11.5 steps 1–9**, except step 7 closes the open cycle only when
`closeOpenCycle` is true. New/changed bank accounts start validation (§23.7). **One** change set, source `admin_edit`
(§11.5 step 10's separate `review_confirmed` change set is not used), containing the set's `added` rows, the
confirmation rows and the answer differences of §11.5 step 11 (against the based-on set).
**201** `AnswerSet`.

**Build notes (B34):** admin edit uses `create_answer_set` (§23.5, built in MS5) with **no cycle**: the set's
`cycle_id` is NULL and its step 2 does not run; with `closeOpenCycle` the open cycle is closed in step 7
(`closing_answer_set_id` = the new set). Answer keys, contact categories and accounts copied from the based-on set keep
its `field_meta` entries; sent ones get `{source: "admin", confidence: "high"}`. **Acks (B35):** the new account at a
based-on account's purpose/position keeps that account's `mismatch_ack_*` when its account number, IFSC and holder
name are unchanged (whether copied or sent with other changes, e.g. a new billing email); an ack in the request may
name any live based-on account not in `removeBankAccountIds` and is stored on the new account at that account's
purpose/position (any other id → 422); `mismatch_ack_required` `details` name these based-on account ids (a new
position without a based-on account: the new account's id, acknowledged on a later edit). `raw_payload` = the request body as received (JSON), encrypted
like every channel (DB §8.10). MS6 builds the whole `AnswerSet` response, including `BankAccountMasked` (§4.7: DB
§10.5 masking, `validation` from the latest validation, `alsoUsedBy`) and `attachments` (the MS5 `Attachment` view);
MS7 reuses the bank view for §12.

---

## 12. Group 8 — Bank

| Method and path | Permission |
|---|---|
| `GET /bank-accounts/{id}` | `view` |
| `POST /bank-accounts/{id}/reveal` | `bank.reveal` |
| `GET /bank-accounts/{id}/validations` | `view` |
| `POST /bank-validations/{id}/reveal` | `bank.reveal` |
| `POST /bank-accounts/{id}/validate` | `bank.validate` |
| `POST /bank-accounts/{id}/manual-validation` | `bank.validate` |
| `GET /bank-notices` | `view` |
| `POST /bank-notices/{emailId}/approve` | `bank_notices.approve` |
| `POST /bank-notices/{emailId}/discard` | `bank_notices.approve` |
| `POST /webhooks/bank-validation/{provider}` | provider signature (no login) |

### 12.1 `GET /bank-accounts/{id}` → **200** `BankAccountMasked`.

### 12.2 `POST /bank-accounts/{id}/reveal`

Body `{ field: "accountNumber"|"ifsc"|"accountHolder"|"billingEmail" }`. **200**
`{ field: string, value: string?, hideAfterSeconds: 30 }`. Effects: change set (`access`, timeline airport) with
`viewed` on `onboarding_answer_bank_accounts`, field = snake_case field name. Committed even though it is a GET-like
action.

### 12.3 `GET /bank-accounts/{id}/validations` → **200** `{ items: BankValidation[] }` newest first.

### 12.4 `POST /bank-validations/{id}/reveal`

Body `{ field: "nameAtBank"|"providerReference" }`. Same response and logging as §12.2 (entity
`onboarding_bank_validations`).

### 12.5 `POST /bank-accounts/{id}/validate`

Body `{ method: "ifsc_lookup"|"provider", reason: string }`. Errors 409: `wrong_state` with message "bank validation is
switched off" (`bank_validation.enabled = false`, any method; or `method = ifsc_lookup` and
`bank_validation.ifsc_lookup = false`) · `validation_pending` (a validation of the
account is `queued`/`pending`, including a `manual` `pending` row — record it with §12.6) · `no_provider` (`provider` requested and `bank_validation.provider = none`) ·
`budget_reached` (`provider` and the price is null or this month's spend + price > budget) · 422 when the account has no account number or
IFSC · 409 `wrong_state` "the bank account was removed" when the account has `removed_at` (B40; checked first). "This month" = the local month of `mailing.timezone`, summing `cost_inr` by `requested_at` (as §6 `bankValidationSpend`, B40). Effects: insert validation (`status='queued'`, `triggered_by='admin'`, user, `requested_at=now`, `provider` =
setting for provider method); account `validation_status='queued'`, `latest_validation_id`; change set. **202**
`{ validationId: Id }`. Allowed on confirmed sets (validation columns stay editable).

### 12.6 `POST /bank-accounts/{id}/manual-validation`

Body `{ status: "valid"|"invalid"|"name_mismatch", reason: string }`. Effects: if the account's latest validation is
a `manual` row in `pending` (written by `ManualVerifier`, §23.7) → that row gets `status`, `completed_at=now`; else a
new validation row `method='manual'`, `status`, `requested_at = completed_at = now`, `triggered_by='admin'`, admin user (it becomes the latest); account `validation_status`, `latest_validation_id`, `validated_at`; if
status in `bank_validation.notice_on` → draft a notice (§23.7 step 6); change set. **201** `BankValidation`.
B40: 409 `wrong_state` "the bank account was removed" when the account has `removed_at`. Before the row is written, the account's other validations still `queued` end `error`, `error_code='superseded'`, `completed_at=now` (as B34; a person's result replaces a check not yet run, so it is never paid for or applied later); a `provider` `pending` call in flight is left (its result stays on its own row, B11). The account's `mismatch_ack_*` are cleared (B37: an ack belongs to the result it acknowledged).

### 12.7 `GET /bank-notices`

Query `status` comma list (default `awaiting_approval`; allowed `awaiting_approval, queued, sending, sent, failed,
unknown, discarded`) · `airportId` · paging · `sort` = `-createdAt` (default) | `createdAt`. **200**
`Page<EmailListItem & { answerSetId: Id, purposes: string[] }>` (`purposes` from `render_context.accounts`).

### 12.8 `POST /bank-notices/{emailId}/approve`

Body `{ lockVersion: int }`. 404 unless the email is a notice; 409 `wrong_state` unless `awaiting_approval`; 409
`not_mailable` (airport deleted, inactive or not contactable; or no usable **To** recipient — with
`bounce.no_to_action = 'use_cc'`, a usable CC recipient is enough, as the sender then uses CC as To, §23.3 step 4c). Effects: `status='queued'`,
`queued_at=now`, `approved_by_user_id/at`; `ignoreWindow=false`; change set. **202** `{ emailId: Id }`.

### 12.9 `POST /bank-notices/{emailId}/discard`

Body `{ reason: string, lockVersion: int }`. Only `awaiting_approval`. Effects: `discarded`, `discarded_by/at`,
`discard_reason`; change set. **200** `EmailDetail`.

### 12.10 `POST /webhooks/bank-validation/{provider}`

No login (B40: its router is mounted without the login dependency, under `/api/v1/onboarding/webhooks/`). `provider` must be a registered adapter with `handle_callback` (else 404). The adapter verifies the signature
from the raw body and headers (invalid → 403, nothing written). It returns `(reference, VerificationResult)`. The
handler loads validations with `status='pending'` and `provider=:provider`, decrypts `provider_reference_enc` to find
the match (pending rows are few); none → 200 `{ "status": "ignored" }` and a WARNING log `bank_webhook_unknown_reference`
(no reference value logged). Match → write the result exactly as §23.7 step 5 (database only, same transaction; the account is updated only while
its `latest_validation_id` is this validation, B11) and
return 200 `{ "status": "ok" }`. Notice drafting is left to the worker (§23.7 step 6 runs for results without a notice).

---

## 13. Group 9 — Files

| Method and path | Permission |
|---|---|
| `GET /attachments/{id}` | `view` |
| `GET /attachments/{id}/download` | `view`; `bank.reveal` when `questionKey` is a bank question (§4.6) |
| `POST /attachments/{id}/assign` | `answers.review` |

### 13.1 `GET /attachments/{id}` → **200** `Attachment`.

### 13.2 `GET /attachments/{id}/download`

Query `inline` (bool, default false; `true` allowed only for `application/pdf`, `image/png`, `image/jpeg`, else 422).
**200** the decrypted bytes, `Content-Type` = stored type, `Content-Disposition: attachment; filename*=UTF-8''<pct-encoded
name>` (or `inline` + `Content-Security-Policy: sandbox`), `X-Content-Type-Options: nosniff`. Errors: 410
`content_deleted`; 409 `infected` when `scan_status='infected'`. Effects: change set (`access`, timeline airport when
known) with `viewed` on `onboarding_attachments` (field `download`); bank-question downloads appear in the bank access
log (§15.6).

### 13.3 `POST /attachments/{id}/assign`

Body `{ answerSetId: Id, questionKey: string|null, bankPosition?: int|null, lockVersion: int, reason?: string }`.
`questionKey` must be a question key with `attachments: true` (§4.6). `bankPosition` (B78) only with a bank
question (4.1-4.3) and 1-3 (1-10 for `other_agency_fees`), else 422 `bankPosition`; left out = NULL. The answer set must be `needs_review` (409 `wrong_state`) and must have
the same `inbound_email_id` as the attachment (form uploads: the same set) else 422. Effects: set the three columns;
`core_files.delete_after = NULL` (set in review); change set. **200** `Attachment`.

---

## 14. Group 10 — Replies

| Method and path | Permission |
|---|---|
| `GET /replies` | `view` |
| `GET /replies/{id}` | `view` |
| `GET /replies/{id}/body` | `answers.review` |
| `GET /replies/{id}/raw` | `answers.review` |
| `POST /replies/{id}/assign` | `replies.match` |
| `POST /replies/{id}/ignore` | `replies.match` |
| `POST /replies/{id}/reprocess` | `replies.match` |
| `GET /inbox` | `view` |

### 14.1 `GET /replies`

**B66 (v2.3.32):** `kind` also takes `forward_request`. §14.5 assign of a `forward_request` → 409 `wrong_state`
(it names colleagues, not answers); §14.7 reprocess without `kind` handles it again as a forward request (the
limit and the existing recipients still apply), with `kind: "reply"` it is read as a reply.

Query `matchStatus` (comma list, default `unmatched,ambiguous`) · `processingStatus`, `kind` (comma lists) ·
`airportId` · `from` (exact, compared normalised) · `receivedFrom`, `receivedTo` · `sort` = `-receivedAt` (default) |
`receivedAt` · paging. **200** `Page<ReplyListItem>`.

**B88 (v2.3.43): every way an airport answers.** The list also holds hosted form submissions and Zoho Forms
deliveries, ordered with the emails by their time (a form set's `submittedAt`, a delivery's `receivedAt`; tie-breaker
`id`). Query `source` (comma list of `email`, `web_form`, `zoho_form`; default all). Per source:

- `email`: as above.
- `web_form`: every `hosted_form` answer set, `matchStatus` `matched` (the form link's token, `matchedBy` `token`),
  `answerSetId` the set itself, `fromAddress` its `submitted_by_email`, `replaced` when the system rejected it as
  "replaced by a newer submission" (A33), `attachmentCount` its attachments.
- `zoho_form`: every delivery; `matchStatus` `unmatched` while it is `unmatched` or `failed` (a person assigns it,
  §21a.4), else `matched` (`answer_set_created`, `no_answers`); `matchedBy` `ref` / `admin`, `fromAddress` the typed
  "Your email", `zohoStatus` / `zohoError` as §21a.2, `attachmentCount` its stored files, `contentDeleted` once its
  payload is gone without an answer set (H4), `replaced` as for the form. Never a value of the payload.
- Forms have no `kind`, `processingStatus` or `subject` (null): `kind` or `processingStatus` in the query leaves them
  out. `from` compares a form's typed address normalised; `airportId`, `receivedFrom`/`receivedTo` and the deleted
  airport rule apply to all. A form row opens its answer set (§11.3) or, without one, the delivery (§21a.3).

### 14.2 `GET /replies/{id}` → **200** `ReplyDetail`.

### 14.3 `GET /replies/{id}/body`

Query `format` = `text` (default) | `html`. **200** `text/plain; charset=utf-8` (decrypted text body; if none, text
extracted from the HTML) or `text/html; charset=utf-8` (HTML sanitised with `nh3`: no scripts, no event handlers, no
remote images — `img` tags removed — links kept with `rel="noopener noreferrer"`) with `Content-Security-Policy:
sandbox; default-src 'none'; style-src 'unsafe-inline'`. 410 `content_deleted`. Effects: change set (`access`) `viewed`
on `onboarding_inbound_emails`, field `body`.

### 14.4 `GET /replies/{id}/raw` → the decrypted `.eml` as `message/rfc822` download (`reply-<id>.eml`); 410 after
retention; logged like §14.3 with field `raw`.

### 14.5 `POST /replies/{id}/assign`

**B62 (v2.3.31):** Assign also sets `ai_call_id = NULL` (recorded with the other columns), as §14.7 reprocess does: the new airport's parse records its own call. Before this, a reassigned AI-parsed reply ended `failed` ("interrupted") on the next run.

Body `{ airportId: Id, emailId: Id|null, reason: string, lockVersion: int }`. The airport must be live (404); `emailId`
must belong to that airport (422). Allowed for any `match_status` and `kind` `reply`/`auto_reply`/`other` (409
`wrong_state` for `bounce`).
**Effects (one transaction):**
1. Newest answer set from this reply: `needs_review` → `rejected` with note `reply moved to <ICAO>` (cycle of the old
   airport back to `awaiting_answer` if it was `answer_received` for that set); `confirmed` → unchanged, response gets
   `warnings: [{"code": "confirmed_answer_set_stays", "airportId": …, "answerSetId": …}]`.
2. Reply: `match_status='matched'`, `matched_by='admin'`, `matched_by_user_id`, `matched_airport_id`,
   `matched_email_id`, `kind='reply'` (if it was `other` or `auto_reply`), `processing_status='received'`,
   `processing_error=NULL`.
3. Change set (`admin_edit`, timeline new airport, related inbound email).
4. The inbox reader job processes it on its next tick (§23.4 step 7). **202** `ReplyDetail` (+ `warnings` when
   applicable).

### 14.6 `POST /replies/{id}/ignore`

Body `{ reason: string, lockVersion: int }`. 409 `answer_set_exists` while its newest answer set is `needs_review`.
Sets `match_status='ignored'`, `processing_status='ignored'`. **200** `ReplyDetail`. Change set. Undone by assign.
While ignored, `ReplyDetail.ignored` gives that change set's reason, time and person (B84): the newest
`core_field_changes` row of the reply's `match_status` whose new value is `ignored`.

### 14.7 `POST /replies/{id}/reprocess`

Body `{ kind?: "reply"|null, reason: string, lockVersion: int }`. 409 `answer_set_exists` while its newest set is
`needs_review`; 410 `content_deleted`; 409 `wrong_state` when not matched. Sets `kind` if given,
`processing_status='received'`, `ai_call_id = NULL` (B42: the new parse records its own call; the old `core_ai_calls` row keeps its `related` reply). **202** `ReplyDetail`. Change set.

### 14.8 `GET /inbox` → **200** `{ items: [{ mailbox, folder, lastCheckedAt, lastSuccessAt, consecutiveFailures,
lastError }] }` (`lastError` is a safe class/category text, §23.4).

---

## 15. Group 11 — History

| Method and path | Permission |
|---|---|
| `GET /history` | `history.view` |
| `GET /airports/{id}/timeline` | `history.view` |
| `GET /change-sets/{id}` | `history.view` |
| `POST /field-changes/{id}/reveal` | `bank.reveal` |
| `POST /restore/preview` | `history.restore` |
| `POST /restore` | `history.restore` |
| `GET /history/bank-access` | `bank_access_log.view` |

### 15.1 `GET /history`

**B59 (v2.3.31):** The deleted-airport rule of §15.2 / §7.3 applies to every history read. §15.1 with `airportId`: the airport must be visible (deleted → 404 without `records.delete`). §15.1 without `airportId`, without `records.delete`: change sets whose timeline is a deleted airport are left out. §15.3 without `airportId`, without `records.delete`: a change set whose timeline is a deleted airport → 404. §20.1 `history` export: as §15.1. Known limit: a change set with no timeline (an import apply) still lists the field changes of an airport deleted later.

Query `actorUserId` · `actorType` · `source` (comma list; `access` included only when explicitly listed) · `airportId`
(timeline rule F13) · `entityType` · `occurredFrom`, `occurredTo` · paging · sort fixed newest first.
Module = `onboarding`. **200** `Page<ChangeSetItem>`.
**B48:** `actions` (comma list of `added, changed, removed, viewed, exported`; unknown → 422) keeps change sets with at least one field change of those actions. **Airport scope:** with `airportId` (and always on §15.2), a change set whose timeline is **not** that airport (e.g. an import, F13) is reduced to the field changes of the airport row, its recipients (live or deleted) and its mailing row: `fieldChangeCount`, `actionCounts`, `summary` (its first five in-scope rows) and the `actions` filter use only those rows. A change set whose timeline is the airport keeps all its rows.
**B42:** query `module` = `onboarding` (default) | `core` (else 422). `core` = the change sets of module `core` (settings §17, permissions and superadmins §16, their restores) and needs a confirmed superadmin (403 `superadmin_required`); the other filters apply as written (`airportId` matches none of them). §15.3 and §15.4 on a `core` change set or field change: confirmed superadmin, else 404. `GET /exports/history` takes the same `module`.

### 15.2 `GET /airports/{id}/timeline` → same as §15.1 with `airportId = id` (F13). Works for deleted airports when
the user has `records.delete`.

### 15.3 `GET /change-sets/{id}` → **200** `ChangeSetItem + { fieldChanges: FieldChange[] }`.

**B59 (v2.3.31):** without `airportId` and without `records.delete`, a change set whose timeline is a deleted airport → 404 (§15.1).

**B48:** optional `airportId`: the airport scope of §15.1 for the item and `fieldChanges` (the airport must be visible to the user as in §7.3, else 404; a change set outside the airport's timeline (F13) → 404). Without it, unchanged.

`restorable` (B26) = this field change could be restored by `fieldChangeIds` now (§15.5), i.e. all of:
- the value was not truncated (DB §10.6 rule 4);
- `onboarding_airports`, `onboarding_recipients`, `onboarding_airport_mailing`: action `changed` and a field §15.5
  allows (`added` / `removed` rows of these records belong to their create / delete endpoints, B12); `iata_code` only
  when its `old_value` is not NULL and the airport's current `iata_code` is NULL;
- `core_settings`, `core_admin_permissions`, `core_permission_defaults`: action `changed`, `added` or `removed`; a `core_admin_permissions` row only while its override row (`entity_id`) still exists (B42: the admin is known only from that row);
- everything else (answer sets — restored as a whole by `asOfChangeSetId` —, `core_superadmins`, `viewed`,
  `exported`) → false.
The user's own rights do not change it (the restore endpoints check them).

### 15.4 `POST /field-changes/{id}/reveal`

Body `{ which: "old"|"new" }`. Only sensitive field changes (else 422). **200** `{ value: any, truncated: bool,
hideAfterSeconds: 30 }` (`truncated` = the stored value was shortened, DB §10.6 rule 4; `value` is then the shortened
text).
Logged as `access`/`viewed` on `core_field_changes`.

### 15.5 `POST /restore/preview` and `POST /restore`

Body (one of; `expectedLockVersion: int | null` — the record's current `lockVersion`, `null` only for settings and
permission rows, below; `null` for any other entity → 422):
- `{ fieldChangeIds: Id[] (1–50), expectedLockVersion: int|null, reason: string }` — those fields back to their
  `old_value` (all must belong to one entity, else 422);
- `{ entityType: string, entityId: Id, asOfChangeSetId: Id, expectedLockVersion: int|null, reason: string }` — the
  record's restorable fields as they were right after that change set (replay of field changes up to it).

**Who (B2):** `history.restore` is enough for business records (A27). When the entity is `core_settings`,
`core_admin_permissions`, `core_permission_defaults` or `core_superadmins`, the user must **also** be a confirmed
superadmin, else 403 `superadmin_required` (checked first, before any other rule; applies to preview and restore).

Restorable (B27: the fields a person edits, never columns other flows own such as `current_answer_set_id`,
`last_confirmed_at`, `source`, `source_import_id`, the bounce columns): `onboarding_airports` (`iata_code`, `name`,
`operator_name`, `operator_type`, `state`, `city`, `atc_satco_applicable`, `email_contactable`,
`not_contactable_reason`, `is_active`; `iata_code` only back to a non-null value when currently NULL),
`onboarding_recipients` (`name`, `designation`, `designation_other`, `phone`, `mail_role`, `do_not_contact`,
`do_not_contact_reason`),
`onboarding_airport_mailing` (`auto_mailing_enabled`, `interval_days_override`, pause columns), `core_settings`,
`core_admin_permissions` and `core_permission_defaults` (these three by `fieldChangeIds` only, below). Deletion and
restore of airports and recipients go only through their own endpoints (§7.6, §7.7, §8.7; `records.delete`, restored
pause), never through history (B12). A field change whose stored value was **truncated** (DB §10.6 rule 4) is never
restorable. Answer sets: `entityType='onboarding_answer_sets'`, `asOfChangeSetId` = the change set
that confirmed version N → creates an `admin_edit` set copying version N (as §11.9 with `basedOnAnswerSetId` = current).
Settings and permission rows are restored **by `fieldChangeIds` only** (their row may have been deleted by a reset): the key gets the old value, or is reset when the old value was the default/absent; `expectedLockVersion` is `null` for them. Answer-set restores accept `bankMismatchAcks` as §11.9. `core_superadmins` changes are not restorable (use §16 confirm/revoke). Everything else → 409 `not_restorable`.
Validation as a normal edit (422), 409 `stale` on `expectedLockVersion`.
**B41 build notes.** (1) A business-record restore applies the restored values through the record's own edit service with the restore change set's recorder: `services/airports.update_airport` (§7.5), `services/recipients.update_recipient` / `set_mail_role` / `set_do_not_contact` (§8.3, §8.4, §8.5; §8.8 runs as there), `services/mailing.update_mailing` / `pause_mailing` / `resume_mailing` (§9; `recalculate_airport` runs as there) — the same 422s, the same `lock_version` check (`expectedLockVersion`) and the same side effects as the edit; preview runs the same validation without saving. (2) The four pause columns are one value: restoring any of them restores all four as they were (from the same change set), as a pause (code set) or a resume (all NULL); a selection that would leave them inconsistent → 422. (3) Answer-set restore: the new `admin_edit` set copies version N's answers, contacts and live bank accounts (encrypted values, HMAC, `field_meta`), based on the current set; the current set's accounts not in version N are removed; §23.7 step 1 and acks as §11.9 with B35 (an account equal to the current set's account at that position keeps its ack; others need `bankMismatchAcks`, else 409 `mismatch_ack_required`); one change set `source='restore'` with the rows §11.9 writes. Version N = a `confirmed` set of the airport (else 409 `not_restorable`). **B42:** a restored pause goes through `pause_mailing`, so it is an admin pause by the restoring person (a restore is a person's act).
- preview → **200** `{ entityType, entityId, fields: [{ field, current, restored }] }` (sensitive values masked);
  nothing saved.
- restore → applies; change set `source='restore'`, `restore_of_change_set_id` = the change set of the (first) field
  change or `asOfChangeSetId`, reason required. **200** `{ changeSetId: Id }`. Restoring a recipient's role or a
  deletion runs §8.8.

### 15.6 `GET /history/bank-access`

Query `actorUserId`, `airportId`, `occurredFrom`, `occurredTo`, paging. Returns `access`/`exported` change sets whose
field changes concern bank accounts, bank validations, bank-question attachments, reply bodies/raw, sensitive history
reveals, or bank exports. **200** `Page<{ id, occurredAt, actor, airport: AirportRef?, what: "bank_reveal"|
"validation_reveal"|"attachment_download"|"reply_body"|"reply_raw"|"history_reveal"|"bank_export", entityId: Id,
field: string?, rowCount: int? }>`. Never values.

---

## 16. Group 12 — Permissions and superadmins

| Method and path | Permission |
|---|---|
| `GET /permissions/catalog` | superadmin |
| `GET /permissions/defaults` | superadmin |
| `PATCH /permissions/defaults` | superadmin |
| `GET /admins` | superadmin |
| `GET /admins/{userId}/permissions` | superadmin |
| `PATCH /admins/{userId}/permissions` | superadmin |
| `GET /superadmins` | superadmin |
| `POST /superadmins/{userId}/confirm` | superadmin |
| `POST /superadmins/{userId}/revoke` | superadmin |

(superadmin = confirmed superadmin, capabilities `permissions.manage` / `superadmins.manage`.) Permission keys in all
bodies and responses are **without** the `onboarding.` prefix (stored with it).

- `GET /permissions/catalog` → `{ items: [{ key, label, description, adminDefault, alwaysOn, group }] }` (DB §12 order).
- `GET /permissions/defaults` → `{ items: [{ key, allowed, source: "database"|"code", lockVersion: int? }] }`.
- `PATCH /permissions/defaults` body `{ changes: [{ key, allowed: bool|null, lockVersion: int|null }], reason: string }`
  (`null` deletes the default row → code default); all-or-nothing; `view` may be false (B44); unknown key → 422; stale → 409. Change set `permissions`. **200** as GET.
- `GET /admins` query `q` (name/email contains) → `{ items: [{ userId, name, email, nodeRole, role,
  superadminConfirmed, overrideCount, lastActivityAt }] }` from `NodeAdminDirectory.list_live()`; `lastActivityAt` =
  newest change set by that user.
- `GET /admins/{userId}/permissions` → `{ userId, role, items: [{ key, allowed, source, lockVersion: int? }] }`
  (`lockVersion` of the override row, `null` when there is none; 404 if not a live admin).
- `PATCH /admins/{userId}/permissions` body `{ changes: [{ key, allowed: bool|null, lockVersion: int|null }], reason:
  string }`; `null` `allowed` deletes the override; `lockVersion` = the override row's version, `null` = no override
  row yet. Mismatch (row exists but `null` sent, row missing but a number sent, or a different number) → 409 `stale`;
  all-or-nothing. Target must be a live Node admin (404). Change set `permissions`. **200** as GET.
- `GET /superadmins` → `{ items: [{ userId, name, active, reason, nodeRole: string?, flagged: bool, updatedAt,
  updatedBy, lockVersion }] }` — `nodeRole` null when not a live Node admin; `flagged` = active and `nodeRole` is not
  `superadmin`.
- `POST /superadmins/{userId}/confirm` body `{ reason, lockVersion?: int }` (required when a row exists) → 409 `not_node_superadmin` unless a live Node superadmin;
  upsert active; change set `superadmins`. **200** item.
- `POST /superadmins/{userId}/revoke` body `{ reason, lockVersion }` → 409 `last_superadmin` if it is the only active
  row; 409 `wrong_state` if not active. **200** item.

---

## 17. Group 13 — Settings

**B63 (v2.3.31):** A PATCH that sets (not resets) `mailing.window_start` or `mailing.window_end` stores **both** window keys: the one not sent is created with its effective value when it has no row (recorded `added`, same change set), inserting `window_start` before `window_end`. Two concurrent window edits on a fresh install then collide on `uq_core_settings_module_key` (or a deadlock) → 409 `conflict`, instead of both passing the check against the defaults and storing an inverted window (which stops all sending).

Who: a confirmed superadmin sees and changes every key. An admin holding `mailing.toggle`, `mailing_settings.edit` or
`ai_settings.edit` sees and changes **only the keys of that group** (DB §11 `group`: `mailing_toggle` →
`mailing.toggle`, `mailing` → `mailing_settings.edit`, `ai` → `ai_settings.edit`; `superadmin` → nobody but
superadmins). An admin with none of the three → 403 on all three endpoints.

| Method and path | Response |
|---|---|
| `GET /settings` | `{ items: [{ key, value, isDefault: bool, updatedAt: DateTime?, updatedBy: UserRef?, lockVersion: int? }] }` — visible keys only, catalogue order |
| `GET /settings/options` | `{ items: [{ key, type, default, min?, max?, choices?, nullable, group, description }] }` — visible keys only (`min`/`max`/`choices` omitted when not set) |
| `PATCH /settings` | body `{ changes: [{ key, value?: any, reset?: bool, lockVersion: int|null }], reason: string }` → **200** as `GET /settings` |

`PATCH` rules: any key outside the user's groups → 403 for the whole request (nothing written); unknown key → 422;
`value` and `reset` mutually exclusive; validation errors → 422 `invalid_settings` with all errors; stale → 409; one
change set (`settings`). After a change the worker uses new values on its next tick; `mailing.enabled = false` stops
queuing and sending (queued emails wait). `bank_validation.provider` choices = `none` + registered adapters (`fake`
only when `ENVIRONMENT=development`). B41: the choices are computed from `bank.provider_registry` (settings validation and `GET /settings/options` both use them); a stored provider that is no longer registered is shown as stored and makes the job end its checks `error` `provider_unavailable` (MS7).

---

## 18. Group 14 — AI usage and bank validation spend

| Method and path | Permission | Response |
|---|---|---|
| `GET /ai/usage?month=YYYY-MM` | `ai_spend.view` | `{ month, provider, model, calls, succeeded, errors, skippedBudget, inputTokens, cachedInputTokens, outputTokens, estimatedCostUsd, estimatedCostInr, budgetUsd, budgetLeftUsd, byDay: [{ date, calls, costUsd }], byModel: [{ provider, model, calls, costUsd }] }` |
| `GET /ai/calls` | `ai_spend.view` | `Page<{ id, occurredAt, provider, model, status, inputTokens, cachedInputTokens, outputTokens, estimatedCostUsd, maskedValuesCount, durationMs, related: { type, id }? }>`; filters `month`, `status`; newest first |
| `GET /bank-validation/usage?month=YYYY-MM` | `bank.validate` | `{ month, checks, byStatus: { [status]: int }, byMethod: { [method]: int }, costInr, budgetInr, budgetLeftInr }` |

`month` defaults to the current local month; boundaries via `clock.month_bounds_utc` in `mailing.timezone`.
`provider`/`model` = current settings. Never content.

---

## 19. Group 15 — Excel import

The Excel import is **mainly the one-time initial seed** of the 209 airports (B4). Re-import is supported but rare;
keep it simple: PyServices values win by default, nothing is ever deleted.

All endpoints `import.upload`.

| Method and path | Purpose |
|---|---|
| `POST /imports` | Upload + preview (multipart field `file`) |
| `GET /imports` | List (`Page<Import>`, newest first) |
| `GET /imports/{id}` | `Import` |
| `GET /imports/{id}/rows` | `Page<ImportRow>`; filters `sheet`, `action` (comma list) |
| `PATCH /imports/{id}/rows/{rowId}` | Change conflict decisions / the operator type of one row |
| `POST /imports/{id}/decide-all` | Set every conflict decision |
| `POST /imports/{id}/preview` | Rebuild the preview |
| `POST /imports/{id}/apply` | Apply |
| `POST /imports/{id}/cancel` | Cancel |
| `GET /imports/{id}/file` | Download the uploaded file (logged as `access`) |

```
Import { id, status, sheetFormatVersion, file: { id, originalFilename, sizeBytes }, uploadedBy: UserRef?, uploadedAt: DateTime,
         appliedBy: UserRef?, appliedAt: DateTime?, cancelledBy: UserRef?, cancelledAt: DateTime?,
         counts: { total, added, updated, unchanged, skipped, conflicts: int },
         changesSheetRows: int, changesSheetImported: bool, changeSetId: Id?, error: string?,
         warnings: [{ code: "same_file_already_imported", importId: Id, appliedAt: DateTime }], lockVersion: int }
ImportRow { id, sheet: "airports"|"changes", excelRow: int, icaoCode: string?, action: string, skipReason: string?,
            diffs: [{ field, excelValue, currentValue, decision: string? }], airportId: Id?, rawValues: object }
```

`diffs[].decision`: `"use_excel"` / `"keep_current"` for compared fields; for the `operator_type` entry (B6, §19.2
step 5) one of the operator types `aai, private, state_govt, psu, defence, civil_defence_joint, other`. `warnings` is
computed on read (§19.1), empty when none.
`counts` cover the airports sheet only: `total` = its data rows, then one count per `action` (`conflicts` = rows with
action `conflict`); `changesSheetRows` = the Changes-sheet rows. Apply keeps the preview counts (B28).

`GET /imports/{id}/file` returns the stored bytes (`FileService.read`), `Content-Type` = the stored content type,
`Content-Disposition: attachment` with the original filename, and writes a change set `source='access'` (timeline NULL,
related `("import", id)`, no reason) with one `viewed` row on `onboarding_imports` (the import's id, field `file`) (B28).

### 19.1 Upload and preview (`POST /imports`)

`multipart/form-data`, one field `file`, `.xlsx` only (sniffed, else 422), ≤ 5 MiB (413). 409 `import_in_progress` if
an import is `uploaded`/`preview_ready`/`applying`. Stores the file (`FileService.save`, purpose `excel_import`), inserts
the import (`uploaded`), builds the preview (§19.2) in the request, sets `preview_ready` and the fingerprint. **201**
`Import`. On a parse error: `status='failed'`, `error` = safe text, **201** still returned (the screen shows the error).
Safe texts only, never cell contents (B28): `The workbook cannot be read.`, `Missing column: <header>` (the expected header text),
`Missing column in the Changes sheet: <header>`, `Unsupported sheet format.` (any other parse exception).
**Same-file warning:** when the stored file's `core_files.sha256` equals the `sha256` of the file of an earlier
import with `status='applied'`, `warnings` contains `{"code": "same_file_already_imported", "importId": <newest such
import>, "appliedAt": …}`. Not blocking.

### 19.2 Parsing rules (sheet format `2026-10-v1`)

**Airports sheet** = the sheet named `Airports & Landing Strips` (else the first sheet). Header row = the first row
(within the first 10) whose first cell is `Serial Number`. Columns by exact header text:
`ICAO Code`, `IATA Code`, `Airport Name`, `Name of Airport Operator`, `State in which airport is located`,
`City in which the airport is located`, `Email ID of APD`, `Email ID of Terminal Manager` (missing column → import
`failed`, error names the column). Empty rows are ignored. For each row, `excel_row` = the 1-based sheet row number,
`raw_values` = the eight cells as strings (`null` for empty), `icao_code` = the trimmed cell cut to 10 characters.
**Required cells (B28):** after step 1, a row whose `Airport Name`, `Name of Airport Operator`, `State in which airport
is located` or `City in which the airport is located` is empty after trimming → `skip` "missing <header>"; longer than
its column (name 200, operator name 255, state 100, city 150) → `skip` "<header> too long". A row skipped for its ICAO
keeps that reason; a skipped row still counts for the duplicate rule of step 1.

1. ICAO: trim, uppercase. Not `^[A-Z]{4}$` → `skip` "invalid ICAO". Appears more than once in the file → every such
   row `skip` "duplicate ICAO in file" (F12).
2. IATA: trim, uppercase; `None`/`N/A`/empty → NULL; not `^[A-Z]{3}$` → NULL + warning; used by another row of the file
   or by another airport → NULL + warning (`rawValues._warnings`). "Another row": an IATA on more than one row of
   the file → NULL + warning on every such row; "another airport": any airport other than the row's own, live or
   **deleted** (the unique key covers both) (B28).
3. Emails (APD, Terminal Manager): split the cell on `,`, `;`, `/`, whitespace; keep parts matching the email rule; a
   cell with no valid address (e.g. `N/A (Military Base)`) gives no recipient. The email rule =
   `core.validators.validate_email_address`; addresses compared lower-cased and trimmed (as `email_normalized`),
   repeats dropped; an address in both columns stays only in APD (B28).
4. `email_contactable` = at least one valid address in either column; when false, `not_contactable_reason` = the APD
   cell text (≤ 255), or `No email address in the master list`.
5. Operator type from the trimmed `Name of Airport Operator` (same mapping as DB §8.2; first rule that matches wins).
   Tokens match **case-insensitively as whole words**, never as substrings: "contains `T`" = `T` with no letter or
   digit directly before or after it (`(?<![A-Za-z0-9])` + `re.escape(T)` + `(?![A-Za-z0-9])`, `re.IGNORECASE`), so
   `HAL` does not match `Bhalla`, `State` not `Statesman`, `AAI` not `KAAI`, `SAIL` not `GUJSAIL`; "starts with" = the
   same match at position 0. Token groups:
   **JOINT_DEFENCE** = `IAF`, `Air Force`, `Navy`, `INS`, `Coast Guard`; **DEFENCE** = JOINT_DEFENCE + `Army`, `Defence`;
   **AAI** = `AAI`, `Airports Authority`; **STATE** = `Govt`, `Government`, `MADC`, `GUJSAIL`, `KSIIDC`, `PSCA`,
   `APADCL`, `State`; **PSU** = `SAIL`, `HAL`, `NLC`, `BPCL`, `ONGC`, `Limited (PSU)`; **PRIVATE** = `Ltd`, `Limited`,
   `Private`, `GMR`, `Adani`, `BIAL`, `CIAL`, `Tata`, `MIAL`, `DIAL`, `HIAL`. A **civil token** ("a private/state
   operator") = any AAI, STATE or PRIVATE token, anywhere in the text.
   1. a JOINT_DEFENCE token **and** a civil token → `civil_defence_joint`;
   2. a DEFENCE token and no civil token → `defence`;
   3. contains `Airports Authority of India`, or the whole text equals `AAI` → `aai`;
   4. starts with `Govt` / `Government`, or contains `MADC`, `GUJSAIL`, `KSIIDC`, `PSCA`, `APADCL` or `State` →
      `state_govt`;
   5. a PSU token → `psu`;
   6. a PRIVATE token → `private`;
   7. otherwise → `other`.
   `atc_satco_applicable` from the result (`defence`, `civil_defence_joint` → true). **Unrecognised (B6):** an `add` row
   whose result is `other` gets a decidable diff entry `{"field": "operator_type", "excelValue": <operator text>,
   "currentValue": null, "decision": "other"}`; the person may set `decision` to any operator type (§19.3); untouched
   it stays `other`. (Existing airports' operator type is never changed by an import.)
6. **New ICAO** (no airport, live or deleted) → `add`. **ICAO of a deleted airport** → `skip` "airport is deleted —
   restore it first". **Existing live airport** → compare `name`, `operator_name`, `state`, `city`, `iata_code` (only
   when stored NULL), APD and TM email sets:
   - equal → `unchanged`;
   - a field differs and the field was changed in PyServices (a `core_field_changes` row for that airport and field
     whose change set source is not `excel_import`) → `conflict` with a diff entry, `decision: "keep_current"` (B4:
     the PyServices value wins by default; the row is flagged as `conflict` in the preview and a person may switch
     single fields to `use_excel`, §19.3);
   - otherwise → `update` with diff entries `decision: "use_excel"`. Email-set changes are always `update`.
   **Email sets (B28):** the stored APD set = `email_normalized` of the airport's live recipients with
   `designation='apd'` and `mail_role <> 'none'`; TM set likewise with `terminal_manager`. A column's set changed
   when the file column has an address that is no live recipient of the airport (any designation or role), or the
   stored set has an address not in the file column. Diff entries `apd_emails` / `terminal_manager_emails`,
   `excelValue` / `currentValue` = sorted address lists, `decision: "use_excel"` (not decidable, §19.3).
7. **Changes sheet** (`Changes`, header row = first row whose first cell is `S.No`; columns `S.No`, `Airport Name`,
   `ICAO / IATA`, `State`, `Change Type`, `Field / Column Changed`, `Previous Value`, `New Value`, `Description /
   Reason`; sheet missing → no changes rows; a column missing → import `failed`): each row `add` when its ICAO (text before ` / ` in
   `ICAO / IATA`, trimmed and uppercased; the whole cell when there is no ` / `) is on an airports-sheet row that is
   not `skip`, or is a live airport (a deleted airport → `skip` "airport is deleted — restore it first"), else
   `skip` "airport not found" (B28); all rows `skip` "change log already
   imported" when any applied import has `changes_sheet_imported = TRUE`. An `add` row whose `Field / Column Changed`
   is outside the §19.5 step 4 mapping (and not `All Fields (New Entry)`) gets the warning "field not mapped — recorded
   as description only" in `rawValues._warnings`.
8. Counts and `preview_fingerprint` = SHA-256 of the canonical JSON (sorted keys) of all rows' `raw_values` plus, for
   every existing airport touched, its compared values and `lock_version`. **B29:** "touched" = every airport (live or
   deleted) whose ICAO is on a row of either sheet, with its id, `deleted_at`, compared values, email sets and
   `lock_version`; plus, for every ICAO of either sheet and every IATA of the airports sheet, the id of the airport that
   holds it (null when none). So an airport added with a file ICAO or IATA, deleted, or restored after the preview makes
   apply answer 409 `data_changed` (rebuild) instead of failing on a unique key or writing the change log onto a
   deleted airport.

### 19.3 Decisions

**B60 (v2.3.31):** `PATCH /imports/{id}/rows/{rowId}` and `POST /imports/{id}/decide-all` bump the import's `lock_version` (they still take no `lockVersion`), so an apply sent with the version its sender loaded gets 409 `stale` after anyone else's decision. The module's import page reloads the import and its rows after each decision (so it shows every decision and holds the matching version) and, on a `stale` apply, says the decisions changed and reloads.

`PATCH /imports/{id}/rows/{rowId}` body `{ decisions?: { [field]: "use_excel"|"keep_current" }, operatorType?: string }`
(at least one key; `decisions` fields must be compared diff fields of a `conflict` row; `operatorType` only for a row
with an `operator_type` entry (§19.2 step 5), value one of the operator types; 422 otherwise);
`POST /imports/{id}/decide-all` body `{ decision: "use_excel"|"keep_current" }` sets every compared conflict field of the
import (the `operator_type` entries are not touched). Both only while `preview_ready` (409 `wrong_state`).
**200** `ImportRow` / `Import`. No change set (operational data, §3.6).

### 19.4 Rebuild preview (`POST /imports/{id}/preview`)

Only `preview_ready`. Re-runs §19.2 on the stored file; keeps a decision (including an `operator_type` choice) when the
same row/field has the same excel and current values; new conflicts start at `keep_current`. **200** `Import`.

### 19.5 Apply (`POST /imports/{id}/apply`)

**B61 (v2.3.31), step 2:** Step 2 email changes, before the `mail_role='none'` rule: an address in a file column of designation D (`apd` / `terminal_manager`) that is a live recipient with the **other** of these two designations, `mail_role <> 'none'`, and is not in the file column of its own designation → the recipient is moved: `designation = D`, `mail_role` = D's default (`apd` → `to`, `terminal_manager` → `cc`), recorded `changed`, bumped. The `none` rule then leaves it alone. Before this, the moved address was set to `none` and never mailed again although the file still lists it. Recipients with another designation or `mail_role='none'` (an admin's choice) are never moved.

Body `{ reason: string, startMailing: bool, lockVersion: int }`. 409 `wrong_state` unless `preview_ready`; 409
`data_changed` (fingerprint differs — rebuild). Conflicts never block (each has a decision, default `keep_current`).
Status `applying` in its own short transaction, then **one transaction**, which first locks the import, then the
airport of every `update` / `conflict` row **in id order** (`FOR UPDATE`, deleted ones included), and computes the
fingerprint again (B55). A difference → `session.rollback()`, the import back to `preview_ready` (committed on the
same session), 409 `data_changed`; nothing of steps 1-5 is written. Otherwise:
1. `add` rows: insert airport (`source='excel_import'`, `source_import_id`; `operator_type` = the row's
   `operator_type` decision when present, else the mapped type), mailing row, recipients (APD → `to`,
   TM → `cc`, `source='excel_import'`, `source_import_id`, `designation` `apd` / `terminal_manager`, `name` NULL, one
   recipient per address of §19.2 step 3; history rows as §7.4: `added` for the airport, its mailing row and its
   recipients) (B28). Mailing `auto_mailing_enabled = startMailing AND` a usable `to` exists; when
   true and contactable: `next_send_due_at = now`, kind `request`.
2. `update`/`conflict` rows: apply the `use_excel` fields (`keep_current` fields stay); email changes: new address → new recipient (APD `to`,
   TM `cc`); an address no longer in the file → that recipient `mail_role='none'` (not deleted). Then §8.8 per airport.
   Email changes in detail (B28): a file address that is no live recipient of the airport → new recipient (as step
   1); a stored-set address (§19.2 step 6) not in the file column → `mail_role='none'`; a file address that already
   is a live recipient → unchanged.
3. One change set `source='excel_import'`, `related=("import", id)`, reason = request reason, with all field changes
   (timeline null; airports find it through F13). No field change at all → no change set, `change_set_id` NULL
   (B28).
4. Changes sheet `add` rows: one change set per row (F17), `source='excel_import'`, timeline airport, related
   `("import", id)`, `occurred_at = now`, reason **exactly** `From Excel change log (original date unknown)` (fixed
   text, no sheet text — B3); field changes on the airport (`onboarding_airports`, the airport's id):
   field from `Field / Column Changed` mapped (`IATA Code`→`iata_code`, `Airport Name`→`name`, `Name of Airport Operator`→`operator_name`,
   `State…`→`state`, `City…`→`city`, `Email ID of APD`→`apd_email`, `Email ID of Terminal Manager`→
   `terminal_manager_email` (sensitive, F14)) → `changed` with old = `Previous Value`, new = `New Value`;
   `All Fields (New Entry)` → `recorder.added("onboarding_airports", id, label, {"excel_new_value": <New Value>})`
   (sensitive, F14; not `added_record`, whose value would be stored in clear). `Description / Reason`, when not empty →
   `recorder.added(..., {"excel_description": <text>})` in the same change set (sensitive, F14). A `Field / Column
   Changed` value outside this mapping (and not `All Fields (New Entry)`) → **no** field change on a real column; the
   row is recorded only as `excel_description` (sensitive), text = `<Field / Column Changed>: <Previous Value> → <New
   Value>`, then ` — <Description / Reason>` when not empty (one `excel_description` row, not two). ICAO = text before
   ` / ` in `ICAO / IATA`. Set `changes_sheet_imported = TRUE`.
5. Import `applied`, counts, `applied_by/at`, `change_set_id`.
Airports missing from the file are left alone (never deleted, paused or changed).
On any other exception: `session.rollback()`, load the import again, set `failed` with `error` = exception class name on the
**same** session and **return** normally (B19): `DbSession` then commits the `failed` status. Raising instead would
roll the status back too. **200** `Import`.

**Expected result for the master file (H3):** 209 data rows on the airports sheet; skipped — every row of the
duplicate ICAOs `VOKN`, `VEPU`, `VOHS`, `VIKG` ("duplicate ICAO in file") and the invalid ICAOs `VAHJR`, `VEKQI`
("invalid ICAO"); all other rows `add` on a first import.

### 19.6 Cancel (`POST /imports/{id}/cancel`)

Body `{ reason: string }`. Allowed for `uploaded`/`preview_ready`, and for `applying` whose `updated_at` is older than
30 minutes (a crashed apply; nothing was committed because apply is one transaction); else 409 `wrong_state`. Sets
`cancelled`, `cancelled_by/at`. Change set `source='excel_import'`, timeline NULL, related `("import", id)`, reason =
request reason, one `changed` row on `onboarding_imports` (field `status`, old → `cancelled`). **200** `Import`.

---

## 20. Group 16 — Exports

| Method and path | Permission |
|---|---|
| `GET /exports/{dataset}` | `data.export` (+ `history.view` for `history`) |
| `POST /exports/bank` | confirmed superadmin (`bank.export_full`) |

### 20.1 `GET /exports/{dataset}?format=csv|xlsx&…`

**B59 (v2.3.31):** the `history` dataset follows the §15.1 deleted-airport rule.

`dataset` ∈ `airports` (filters of §7.1), `recipients` (`airportId`, `deleted`), `answers` (current answers of live
airports; one row per airport, contacts joined as `org / person / email / phone` lines per category, bank accounts
**masked**), `emails` (filters of §10.1), `history` (filters of §15.1). Max 50 000 rows (422 above). Generated in the
request. **200** file: CSV UTF-8 with BOM, or XLSX (openpyxl); `Content-Disposition: attachment;
filename="onboarding-<dataset>-<local date>.<ext>"`. Every cell starting with `=`, `+`, `-`, `@`, tab or CR gets a
leading `'`. Effects: change set `access` with `exported` (entity `export`, details `{dataset, format, rowCount,
filters}`).

**B87 (v2.3.42):** `airports` with `format=xlsx` is the master list (sheet format `2026-10-v1`, §19.2) instead
of the list's columns: one sheet `Airports & Landing Strips`; row 1 the merged title `MASTER DATABASE OF INDIAN
AIRPORTS & LANDING STRIPS`; row 2 the headers `Serial Number`, `ICAO Code`, `IATA Code`, `Airport Name`, `Name of
Airport Operator`, `State in which airport is located`, `City in which the airport is located`, `Email ID of APD`,
`Email ID of Terminal Manager`, `Email ID of Other Recipients` (frozen, with a filter); one row per airport of the
§7.1 filters, by state then name, numbered from 1. IATA empty → `None`. The email columns hold the live
recipients of designation `apd`, `terminal_manager` and `other` with `mail_role <> 'none'` (the sets §19.2
compares), one address per line; an airport with no APD and no terminal manager address gets its
`not_contactable_reason` in both of those columns. The last column is for reading only (the import ignores it).
No `Changes` sheet, so importing the file back changes nothing. CSV keeps the list's columns.

### 20.2 `POST /exports/bank`

Body `{ airportIds: Id[]|null, reason: string }` (null = all live airports with a current set). Builds an XLSX with one
row per bank account of the current sets: ICAO, airport, purpose, position, holder, bank/branch, account number, IFSC,
billing email, fee description, validation status — **unmasked**. Encrypts it with a random password
(`secrets.token_urlsafe(12)`) via `msoffcrypto-tool`. **200** file `onboarding-bank-<local date>.xlsx`, header
`X-Export-Password: <password>`. The password is never stored or logged. Effects: change set `access` with `exported`
(`what: bank_export`, row count, airport ids).
**B42:** `airportIds` null or 1–500 ids, each a live airport with a current set (else 422, the bad ids in `details`); `reason` 1–255 characters, stored as the change set's `reason`. Bank accounts = the live accounts (`removed_at` NULL) of the current sets; validation status = the account's latest validation, else empty. The change set: `source='access'`, timeline NULL, one row `exported(entity_type="export", entity_id=new_id(), details={"what": "bank_export", "rowCount": n, "airportIds": [ids]})` (§15.6 reads `what` and `rowCount`). §20.1 details never carry `what`.

---

## 21. Group 17 — Public form (`link` template)

No login; the token in the URL is the key. Paths under `/public/forms/{token}`, and the same endpoints at the root of
the host under `/f/{token}` (B115), the address in the emails. The page works at both: its script posts to the address
it was opened at. Token lookup (every endpoint): a
token that does not match `^[A-Za-z0-9_-]{43}$` → 404 before hashing (B23: `token_hash` is ASCII-only);
`token_hash(token)` = `onboarding_emails.form_token_hash` of an email with `status IN ('sent','unknown')`; not found →
404 (generic page / JSON); `link_expires_at <= now` → 410 `link_expired`; airport deleted → 404.

### 21.1 `GET /public/forms/{token}` — the page

Server-rendered `templates/public/form.html.j2` (Jinja, autoescape): airport name and ICAO, each section's intro text
(`Meta.sections[].intro`, i.e. from `questions.CURRENT`), the questions from `questions.CURRENT` (labels verbatim) with inputs per §4.6, existing values pre-filled from the current set **except
bank values** (each existing account shown as "Account ending 4321 — keep / replace"), file inputs for questions with
attachments, submit button. **B78:** one card per section; a question's own Yes/No (its answer key is the question
key: `slot_format`, `slot_followup`, `security_team_required`) shows its contacts or files only on Yes, or when
nothing is chosen and the current set has contacts there; a flag of its own (`*_none_available`,
`atc_satco_not_applicable`) is a checkbox that hides the contacts. A hidden part is not sent, which clears it (a
hosted form set is the airport's whole answer, B36). Contact inputs per category: `slot_request` email,
`slot_followup` phone, `aocc` / `atc` / `satco` email and phone, the others organization name, contact person,
email and phone; a current contact's value of an input its category does not show is sent back unchanged.
"+ Add" is enabled once the last row has an email or phone (contacts) or any value (accounts), up to the limit;
✕ removes a row. An existing account: Keep / Replace / Remove (Remove = left out). Each account of 4.1-4.3 has its
own cheque input (`files[].position`). The browser checks emails, phones (§3.1), IFSC, file type and size before
sending; a 422's `details[].field` is shown next to its input. Static `static/public/form.js` and `form.css` served at
`/public/static/form.js|form.css`. Headers: `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src
'self'; img-src 'self' data:; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`,
`Referrer-Policy: no-referrer`, `Cache-Control: no-store`. The JS uploads files one by one (§21.3) then posts JSON
(§21.4) and shows the reference.

### 21.2 `GET /public/forms/{token}/data` → **200**

`{ airport: { name, icaoCode }, questionnaireVersion, questions (as Meta.questions), prefill: { answers: AnswerItem[],
contacts: Contact[] }, bankAccounts: [{ purpose, position, accountEnding: "4321"? }], expiresAt: DateTime }`.

### 21.3 `POST /public/forms/{token}/files`

Multipart field `file`, PDF/PNG/JPEG by content (else 422), ≤ 5 MiB (413). Stored with
`FileService.save(module='onboarding', purpose='attachment', filename=…, data=…, key_folder=f"form-uploads/{email_id}",
delete_after=now + 1 day)` (`purpose` ∈ `ck_cf_purpose`: `attachment`, `raw_email`, `excel_import`). Max 20 files per email (422). **201**
`{ fileId: Id }`.

### 21.4 `POST /public/forms/{token}` — submit

Body `{ answers?: AnswerInput[], contacts?: ContactsInput, bankAccounts?: BankInput[], files?: [{ fileId: Id,
questionKey: string, position?: int (1-10) }] (≤ 20), submittedByEmail?: Email, affirmed: bool }` (rules of §11.1; `files[].fileId`
must be under this email's `form-uploads/<email_id>/` prefix and unused, else 422; B78: `files[].position` only for a
bank question and only of an account in `bankAccounts` (kept ones included), else 422 `files.<i>.position`).
B91: `affirmed` true, else 422 `affirmed` ("confirm that these answers are correct and complete"), checked after the
token and before the files and the effects; the page asks for it in a dialog on Submit, once its own checks pass
("I confirm these answers are correct and complete to the best of my knowledge."), and sends nothing before it is
ticked. It is kept in `raw_payload` only (no column: every set saved through §21.4 from v2.3.46 on was confirmed).
B92: on 201 the page hides the form and its title card and shows a thank-you note: "Thank you", the airport, the
`reference` and `receivedAt` (Asia/Kolkata), and that the link can be used again to send changed answers. Not on
§21b (the airport page takes over there).
**Effects (one transaction):**
1. Earlier `needs_review` sets of this airport with channel `hosted_form` → `rejected`, note `replaced by a newer
   submission`, reviewer NULL (system).
2. Answer set via `create_answer_set` (§23.5) with `channel='hosted_form'`, `parse_method='form'`, `email_id` = this
   email, `cycle_id` = the email's cycle, `raw_payload` = the request JSON, `field_meta` source `form`/`high`,
   `submitted_by_email`.
3. Files → attachments (`form_upload`, `question_key`, `bank_position` = `position`), `delete_after = NULL`.
4. Steps 1–3 use one recorder: `airport_submission`, timeline airport, related `("answer_set", <new set id>)`, actor
   `Actor(type="airport")` with **no** name, email or user id (B3; `submittedByEmail` is stored only on the answer set),
   so the submission is one change set.
**201** `{ reference: string (first 8 chars of the answer set id, uppercase), receivedAt: DateTime }`.

---

## 21a. Group 17a — Zoho Forms (B73)

The airport may answer on a Zoho Forms questionnaire instead (India data centre). Zoho posts every **new** entry once
(never edits; a failed delivery is re-pushed by hand at most twice, so delivery is idempotent). Code:
`routers/zoho_forms.py`, `schemas/zoho_forms.py`, `services/zoho_forms.py`; table DB §8.17.

**Zoho set-up (by hand, documented in the README):** each field's webhook parameter name is the hosted form's field
name of `questions/v3.py` (`slot_format`, `slot_request_email_<n>`, `slot_followup_phone_<n>`, `aocc_<n>_email|phone`,
`landing_parking_restrictions`, `atc_email|phone`, `satco_email|phone`, `security_team_required`,
`security_<n>_name|email|phone`, `gha|catering|mro_<n>_name|email|phone`, `bank_aai_ans_<field>`,
`bank_landing_parking_housing_<field>`, `other_agency_fees_<n>_<field>` with field `account_name`, `bank_name`,
`account_number`, `ifsc`, `billing_email`, `fee_description` (4.3 only), files `<question key>_file[_<n>]`, B78: `<n>`
= the account, e.g. `other_agency_fees_file_2`); a hidden field
with alias `ref`; `submitted_by_email`; Zoho's "Added Time" as `zoho_added_time` (kept in the payload only). Content
type `multipart/form-data`; header `X-Zoho-Secret: <ZOHO_FORMS_WEBHOOK_SECRET>`. nginx: `client_max_body_size 26m`
on this path (A9's 6 MB elsewhere); an allow-list, if any, uses Zoho's address ranges (B73).

### 21a.1 `POST /webhooks/zoho-forms` — no login

Checks before anything is read or written: `ZOHO_FORMS_WEBHOOK_SECRET` not set → 404; header `X-Zoho-Secret` missing
or different (`hmac.compare_digest`) → 403 (WARNING `zoho_webhook_forbidden`, no value); declared body > 26 MiB → 413;
not `multipart/form-data` or unreadable → 422 `validation_failed` (field `body`). At most 20 files and 500 fields; a
repeated text name is joined with `", "`. **Effects (one transaction; the caller commits):**

1. `entry_hash` = SHA-256 of the sorted text fields and each file's (field, filename, SHA-256 of the bytes); a row
   with it exists → **200** `{status: "duplicate"}`, nothing written.
2. Files: empty parts skipped; > 5 MiB → warning `file_too_large`, not PDF / PNG / JPEG by content →
   `file_type_refused` (not stored); others `FileService.save(purpose='attachment', key_folder=
   f"zoho-submissions/{id}", delete_after=now + 180 d)`; question = `<question key>_file[_<n>]` of a question with
   attachments, else NULL + warning `file_question_unknown`; B78: for a bank question, `bankPosition` = `<n>` (1
   without it; NULL when the question has no such account).
3. The row (`onboarding_zoho_submissions`): `received_at = now`, status `unmatched`, `submitted_by_email` (if a valid
   address), `files` `[{fileId, questionKey, bankPosition}]`, `unknown_fields` (names), `warnings` (codes, sorted, distinct),
   `payload_enc` = `{"fields": {...}, "files": [{field, filename, sizeBytes}]}` encrypted, `payload_delete_after =
   now + 180 d`.
4. Matching: `ref` trimmed and lowercased; empty → `error = 'ref_missing'`; not `^[0-9a-f]{20}$` or no email with
   `reply_token_hash = token_hash(ref)`, kind `request` / `reminder` / `forward` / `answers_followup` (B75), status
   `sent` / `unknown` →
   `ref_unknown`; the airport deleted → `airport_deleted`. Expired links are accepted (late answers, D14).
5. Matched, in a **savepoint**: lock order (§3.6) airport, the email's cycle (else the open cycle), the email; the
   answer set as §21a.5 with recorder `airport_submission`, actor `Actor(type="airport")` (B3), timeline airport,
   related the new set; `matched_by = 'ref'`, `airport_id`, `email_id`. Any exception → the savepoint is rolled back,
   status `failed`, `error` = the exception class name (logged with the row id only).
6. **200** `{status: "answer_set_created" | "unmatched" | "no_answers" | "failed"}` — always 200 once stored, so Zoho
   does not report it as failed; a person assigns it (§21a.4). INFO `zoho_submission_received` (id, status, error,
   file and unknown-field counts; never values).

**Mapping** (`map_fields`, pure; the Zoho form is not pre-filled, so values are taken as a reply's, §23.5 step 6):
empty values are no answer; yes / no answer keys: `yes`/`y`/`true`, `no`/`n`/`false` (any case), else empty + `low` +
`yes_no_unrecognised`; text answer over its §4.6 length → empty + `low` + `text_too_long`; contacts per (category,
slot) in slot order, positions 1…n: email / phone checked with the §3.1 rules (invalid → dropped, `email_dropped` /
`phone_dropped`), organisation ≤ 200 and person ≤ 150 characters, a contact failing `contact_rule_error` dropped
(`contact_dropped`), beyond 10 per category dropped (`contact_limit`), each affected category `low`; bank accounts per
purpose in slot order, positions 1…n, beyond the §4.6 limit dropped (`account_limit`, the kept ones `low`); holder,
branch and fee description ≤ 800 bytes, account number and IFSC via the §11.1 normalisers, billing email §3.1 (invalid
→ empty, `bank_value_dropped` / `email_dropped`, account `low`). `field_meta` `form` / `high` (or `low`) for every
answer key, `contacts.<category>` and `bank.<purpose>.<position>` with a value. Any other non-empty name →
`unknown_fields` (+ `unknown_fields` warning); never `extra_answers`.

### 21a.2 `GET /zoho-submissions` — `view`

Query `status` (comma list of `answer_set_created`, `unmatched`, `no_answers`, `failed`; default `unmatched,failed`),
`airportId`, `sort` `-receivedAt` (default) | `receivedAt`, `page`, `limit`; rows of deleted airports only with
`records.delete`. **200** `Page<ZohoSubmissionItem>`:

```
ZohoSubmissionItem { id, receivedAt, status, error: string?, matchedBy: "ref"|"admin"?, matchedByUser: UserRef?,
  airport: AirportRef?, emailId: Id?, answerSetId: Id?, submittedByEmail: string?, files: [{ fileId, questionKey? }],
  unknownFields: string[], warnings: string[], payloadDeleted: bool, lockVersion: int }
```

### 21a.3 `GET /zoho-submissions/{id}` — `view`

**200** `ZohoSubmissionItem`; unknown or hidden (deleted airport) → 404.

### 21a.4 `POST /zoho-submissions/{id}/assign` — `replies.match`

Body `{ airportId: Id, reason: string, lockVersion: int }`. Lock order: the airport (live, else 404), its open cycle,
the row; stale `lockVersion` → 409 `stale`; status not `unmatched` / `failed` → 409 `wrong_state`; payload deleted →
410 `content_deleted`; nothing to create (no answer and no file) → 409 `wrong_state`. Then the answer set as §21a.5 for
that airport (open cycle, no email), `matched_by = 'admin'`, `matched_by_user_id`, one `admin_edit` change set with the
reason (related the new set) that also records the row's `status`, `matched_by`, `airport_id`, `answer_set_id`,
`error`. **200** `ZohoSubmissionItem`.

### 21a.5 The answer set of a delivery

Nothing found (no question with a value, `found_questions`) and no file → status `no_answers`, no set. Else: earlier
`needs_review` sets of the airport with channel `zoho_form` → rejected `replaced by a newer submission` (as §21.4);
carry-over (B13, §23.5) from the current set; `create_answer_set` with `channel='zoho_form'`, `parse_method='form'`,
`submitted_at = received_at`, `submitted_by_email`, `raw_payload` = the payload text; each stored file → an
`onboarding_attachments` row (`zoho_upload`, its `questionKey`), `core_files.delete_after = NULL`; the row gets status
`answer_set_created`, `answer_set_id`, and its own payload removed (`payload_enc = NULL`, `payload_deleted_at = now`:
the answer set keeps it). `carried_questions` (B37) treats `zoho_form` like `email_reply`.

## 21b. Group 17b — Answers entered on the hosted form by a person (B89)

An airport sometimes answers by an email in no format the parser can read. A person with `answers.review` then types
the answers into the airport's own hosted form (§21.1) from the airport page, through a single-use link: table
`onboarding_manual_entries` (DB §8.18, migration `0007`). The page has no login; **every request of the link checks
its person again** (`user_id`): a live Node `Admins` row with role admin or superadmin (§3.2 steps 4-5) and `view` and
`answers.review` (403 otherwise; the page shows "No access"). Token lookup (every endpoint under
`/public/manual-entries/{token}`): the token shape as §21 (404 before hashing); `token_hash(token)` =
`token_hash` of a row, else 404; airport deleted → 404; `used_at` set → 410 `link_used`; `expires_at <= now` → 410
`link_expired`; the airport's `current_answer_set_id` ≠ the row's `based_on_answer_set_id` → 409 `stale`; a row
with `cycle_id` (B90) whose cycle is no longer the airport's open cycle in `awaiting_answer` → 409 `request_closed`
(checked again under the cycle's lock on submit).

### 21b.1 `GET /airports/{id}/manual-entry/replies`, `POST /airports/{id}/manual-entry` — `answers.review`

**Open replies** (the only ones the answers may be copied from): `match_status = 'matched'` to this airport, `kind`
`reply`, `auto_reply` or `other` (a bounce or a forward request is not a reply), `content_deleted_at IS NULL` (the
person reads the email first) and **no answer set from it `confirmed`** (its answers were taken in already; a set
waiting for review or rejected leaves it open). **Awaiting cycle** (B90): the airport's open cycle while its status
is `awaiting_answer` (no answer came in by email, the hosted form or Zoho). `GET …/manual-entry/replies` → **200**
`{ items: ReplyListItem[], awaitingCycle: Cycle | null }`, items newest first, at most 100; 404 for an unknown or
deleted airport. The frontend offers the awaiting cycle first and shows the chosen reply (§14.2, §14.3 text, its
files with previews), or the cycle's emails (§9.5), before the form opens, and folded above the form.

`POST` body `{ inboundEmailId?: Id, cycleId?: Id }`, not both (422): an open reply, else 422 `inboundEmailId`; the
awaiting cycle, else 422 `cycleId`.
404 for an unknown or deleted airport. A new row: `token_hash` of a random token (`secrets.token_urlsafe(32)`, 43
characters), `user_id`, `based_on_answer_set_id` = the airport's current set, `inbound_email_id`, `cycle_id`, `expires_at =
now + 2 hours`. **201** `{ url: PUBLIC_BASE_URL + "/api/v1/onboarding/public/manual-entries/<token>", expiresAt }`.
Opening the form again makes a new link (an unused one simply expires).

### 21b.2 `GET /public/manual-entries/{token}` — the page

§21.1's page, pre-filled from the current set, with these differences: no top bar and no "Your email ID" field; a note
"You are entering these answers as <name>…" and the reply (sender, received, subject), or the request ("For the
revalidation request of 16 Oct 2026 (cycle 2), answered outside email and the forms"); **Files from the reply**: the
reply's attachments still stored and not part of a confirmed set (an attachment belongs to one set), each with a
**Preview** and a question select ("No question", the non-bank questions with attachments and, with `bank.reveal`,
"4.1 Cheque, account 1" …); bank questions without `bank.reveal`: each current account "Account ending 1234 — kept",
no Replace / Remove / Add and no cheque input, and a reply file on a bank question is not listed; with `bank.reveal`
as §21.1. An account of the current set in `name_mismatch` without an acknowledgement shows a reason box; every other
account has a hidden one (shown after a 409 `mismatch_ack_required`). Each chosen file has a **Preview** (the file is
uploaded first, §21b.3, and the upload is reused on Save). A required checkbox "I confirm these are the airport's
answers as they sent them, and I have checked them." enables **Save and confirm**. Headers as §21.1 except
`frame-ancestors <origin of FRONTEND_URL>` (the airport page frames it; the airports' own form keeps `'none'`). An
unknown, used, expired or stale link, a request no longer waiting, or a person without access, gets a page saying so
(404, 410, 410, 409, 409, 403),
framed the same way. On **201** the page posts `{ type: "onboarding-manual-entry-saved", answerSetId }` to its parent
with `targetOrigin` = that origin.

### 21b.3 Uploads and previews

`POST …/{token}/files`: as §21.3, stored under `form-uploads/<row id>`, at most 20 per link.
`GET …/{token}/files/{fileId}`: one of the link's unused uploads (404 otherwise). `GET …/{token}/reply-files/
{attachmentId}`: one of the files listed in §21b.2 (404 otherwise); a bank question's file needs `bank.reveal` (403);
written as §13.2 (an `access` change set as the person). Both: PDF / PNG / JPEG `inline`, anything else as a download
(`application/octet-stream`), with `Content-Security-Policy: sandbox`, `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer`.

### 21b.4 `POST /public/manual-entries/{token}` — save and confirm

Body: §21.4's body without `submittedByEmail` (must be absent or null), with `affirmed: bool` required (true,
else 422 `affirmed`; asked in the dialog of §21.4, B91, with this form's wording), `replyFiles?: [{ attachmentId, questionKey?: string, position?: int (1-10) }]` (≤ 100, each file once)
and `bankMismatchAcks?: [{ purpose, position, reason (1-500) }]` (each account once). Without `bank.reveal`:
`bankAccounts` must be exactly the current accounts as `keepCurrent` and no file may be on a bank question (403).
`replyFiles`: each a listed file of the reply (422), `questionKey` a question with attachments or null, `position`
only for a bank question and of an account in the submission (422); a bank question needs `bank.reveal` (403); a
listed file not sent keeps its question (its position only while that account is in the submission).
**Effects (one transaction; lock order: the airport, the link, the open cycle and the cycles of the reply's sets
waiting for review, the reply, those sets):**
1. For a cycle (B90): it must still be the open cycle in `awaiting_answer` (409 `request_closed`). The reply must
   still be matched to this airport (409 `wrong_state`). Its `needs_review` sets → rejected, note
   `replaced by a manual entry`, reviewer the person; the reply → `processing_status = 'answer_set_created'` (the
   inbox reader parses only `received`), `kind = 'reply'` when it was `other` / `auto_reply`.
2. The set via `create_answer_set` (§23.5): `channel='admin_edit'`, `parse_method='manual'`, the link's cycle (B90;
   else none) and no email,
   `inbound_email_id` = the reply, `submitted_by_email` = the reply's sender, `raw_payload` = the request JSON,
   `created_by` the person; the airport's whole answer as §21.4 (a part left empty is cleared), the parts sent
   `admin` / `high`.
3. Acknowledgements (as §11.9, B35): an account at a current account's position keeps its acknowledgement while
   number, IFSC and holder name are unchanged; an acknowledgement sent is stored (§11.5 step 4) on an account still in
   `name_mismatch`; any account then in `name_mismatch` without one → 409 `mismatch_ack_required`, `details` =
   `[{ field: "bankAccounts.<index>", message }]`.
4. Uploads → `form_upload` attachments (`delete_after = NULL`); every listed reply file → the new set with its
   question and position.
5. Confirmed: §11.5 steps 3 and 5-9 (version, current set, the open cycle closed **when the answers are from a
   reply or for the cycle** (B90; from neither it stays open and its reminders go on), the no-response pause ended,
   mailing recalculated, the set's files kept), then the differences to the previous set (B5).
6. The link: `used_at = now`, `answer_set_id`.
Steps 1-6 use one recorder: `admin_edit`, the person as actor (with the IP), reason "Entered by hand from the
airport's reply; confirmed as the airport's answers", timeline airport, related the new set. Other sets of the
airport waiting for review stay (confirming one later needs `acknowledgeDataChanged`, §11.5).
**201** `{ answerSetId, reference (first 8 characters, uppercase), receivedAt }`.

---

## 22. Group 18 — Dev, and jobs

**Dev (existing, unchanged; mounted only when `ENVIRONMENT=development`, each needs header `X-Dev-Key` =
`DEV_API_KEY`):**
- `POST /api/v1/onboarding/test-email`
- `POST /api/v1/onboarding/test-email/submissions/{token}`
- `GET /api/v1/onboarding/test-email/submissions/{token}`
- `GET /api/v1/onboarding/test-email/submissions`

**Jobs** (confirmed superadmin, capability `jobs.run`):

| Method and path | Response |
|---|---|
| `GET /jobs` | `{ items: [{ job, lastRun: JobRun?, nextScheduledAt: DateTime?, queuedManualRun: JobRun? }] }` for the six jobs |
| `GET /jobs/runs` | `Page<JobRun>`; filters `job`, `status` (comma lists); newest first |
| `GET /jobs/runs/{id}` | `JobRun` |
| `POST /jobs/{job}/run` | no body (nothing would store a reason; an empty `{}` is accepted, any key → 422) → **202** `{ runId: Id, created: bool }` via `queue_manual_run` (DB §10.12); unknown job → 404; no history entry (job runs are operational data; `requested_by` on the run row records who) |

`nextScheduledAt` = last scheduled run start + cadence (§23.1), or the next 02:00 local for `retention_cleanup`, null
for `reencryption`.

---

## 23. Worker (`pyservices-worker`)

### 23.1 Process and loop (`pyservices/worker.py`)

- One process: `uv run pyservices-worker`. Logging as the API (JSON lines, `requestId` = run id). Handles SIGINT/SIGTERM
  by finishing the current job and exiting 0.
- Loop every **15 s**, in this order: `sender`, `bank_validation`, `inbox_reader`, `scheduler`, `retention_cleanup`,
  `reencryption`. For each job:
  1. Run every queued **manual** run of the job (oldest first) with `run_job(…, trigger="manual", run_id=…)`.
  2. If the job's **scheduled** run is due and `has_work()` is true → `run_job(…, trigger="schedule")` (DB F7: a
     per-job function `has_work(session) -> bool`, implemented here in the worker per the table below, called before
     any `core_job_runs` row is inserted; no work → no run row).
- Cadence (time since the last scheduled run started, kept in memory and seeded from `core_job_runs` at start):

| Job | Cadence | `has_work()` |
|---|---|---|
| `scheduler` | 300 s | always true |
| `sender` | 60 s | a `queued` email exists, or a `sending` email older than 10 min |
| `bank_validation` | 60 s | a `queued` validation exists, or a `provider` validation is `pending` without `provider_reference_enc` and was requested more than 60 minutes ago (step 2, B41), or an account whose latest validation status is in `bank_validation.notice_on`, completed within the last 7 days, live (`removed_at` null, B40), in a set that is not `rejected` of an airport that is not deleted (B40), and whose id is in no notice of that set (`JSON_CONTAINS` on `render_context`) |
| `inbox_reader` | 60 s | a folder of `inbox.folders` has no state row yet (fresh install, B10), or a folder's `last_checked_at` is NULL or older than `inbox.check_interval_minutes`, or a matched `reply` with `processing_status='received'` exists |
| `retention_cleanup` | daily, first tick at/after 02:00 local | no **succeeded** scheduled run today (local) and no scheduled run started in the last 60 minutes (a failed day is retried at most hourly, B17) |
| `reencryption` | manual only | — |

- Running two workers by mistake is harmless (locks, DB §10.12). A manual run whose lock is held stays `queued` and
  is tried again on the next tick (DB §10.12 step 3).
- Start-up: the worker refuses to start without `DATABASE_URL`, `NODE_DB_NAME`, `ENCRYPTION_KEYS`, `HMAC_KEYS`
  (DB §3, B16).
- Settings are read fresh at the start of every run (`SettingsService`).
- **Built jobs only (B30):** `worker.py` holds a registry job → (`has_work`, job function). A milestone registers its
  job when it builds it: MS4 `scheduler`, `sender`; MS5 `inbox_reader`; MS7 `bank_validation`; MS9
  `retention_cleanup`, `reencryption`. A job not in the registry gets no scheduled run, and its queued manual runs stay
  `queued` (no run row is touched). `GET /jobs` still lists all six (`core.jobs.JOBS`), `nextScheduledAt` null for a
  job not in the registry; `POST /jobs/{job}/run` queues for all six.

### 23.2 Scheduler job

**B57 (v2.3.31), step 2:** Step 2's "reminder limit reached" uses the time the cycle's newest request / reminder **ended**: `sent_at` when `sent`, `failed_at` when `failed`, `sending_started_at` when `unknown` (as step 2a). So a cycle whose last reminder failed or is unknown closes as `no_response` after `reminders.interval_days`, instead of staying `awaiting_answer` with nothing due. Step 2a (every email failed / unknown) still runs first; no email `queued` / `sending` is still required.

For each mailing row whose airport is live (`deleted_at IS NULL`), in **one transaction per airport** that first
locks the airport row (§3.6) and re-reads its state. An exception for one airport → rollback, WARNING
`scheduler_airport_failed` (airport id and exception class only), count `airportsFailed`, continue with the next
airport (B11); the run fails only on errors outside the per-airport work.

1. **Expired dated pause**: `pause_code` set and `paused_until <= now` → clear the four pause columns; change set
   (`system`, "pause ended").
2. **Reminder limit**: open cycle `awaiting_answer`, `reminders.after_max <> 'keep_reminding'`,
   `reminders_sent >= reminders.max_per_cycle`, newest request/reminder of the cycle `sent_at + reminders.interval_days
   <= now`, and no email of the cycle `queued`/`sending` → cycle `no_response`, `closed_at=now`; if `after_max =
   'pause_airport'` also pause (`pause_code='no_response'`, `pause_source='system'`, `paused_until=NULL`,
   `pause_reason='No response after reminders'`). Change set (`system`).
2a. **Request never delivered** (B17): open cycle `awaiting_answer`, none of its request/reminder emails is `sent`,
   `queued` or `sending` (all ended `failed` or `unknown`), and the newest of them ended (`failed_at`, or
   `sending_started_at` for `unknown`) at least `reminders.interval_days` ago → cycle `cancelled`,
   `cancel_reason='request not delivered'`, `closed_at=now`; change set (`system`, "cycle cancelled: request not
   delivered"). Rule 4 of step 3 then schedules the next request after `mailing.no_response_retry_days` (not the full
   interval) for a cycle cancelled with exactly this reason. People see it on the timeline and can fix recipients first.
3. **`recalculate_airport`** (also called by the API) sets `next_send_due_at`/`next_send_kind` (no `lock_version`, no
   history). Interval `I` = `interval_days_override` or `mailing.default_interval_days`.
   - airport inactive, not contactable, or `auto_mailing_enabled = FALSE` → NULL.
   - open cycle `answer_received` → NULL.
   - open cycle `awaiting_answer`: NULL if `reminders.enabled` is false, if a request/reminder of the cycle is
     `queued`/`sending`, if none of them was sent yet, or if the reminder limit applies (step 2); else
     `max(sent_at of the cycle's request/reminder emails) + reminders.interval_days`, kind `reminder`.
   - no open cycle (kind `request`), first matching rule:
     1. `mailing.cycle_anchor = 'confirmed'`, `last_confirmed_at` set and (no cycle or ≥ newest cycle's `closed_at`)
        → `last_confirmed_at + I` (covers late answers and admin edits without any cycle);
     2. no cycle at all → `last_confirmed_at + I` if set, else `now`;
     3. newest cycle `closed` → anchor `last_sent`: its request email's `sent_at + I`; anchor `confirmed`: `closed_at + I`;
     4. newest `cancelled` → `closed_at + I` (with `cancel_reason = 'request not delivered'`: `closed_at +
        mailing.no_response_retry_days`, step 2a); newest `no_response` → `closed_at + mailing.no_response_retry_days`.
4. **Queue** when `mailing.enabled`, `next_send_due_at <= now`, the airport is not paused, and it has addresses (usable
   `to`, or usable `cc` with `bounce.no_to_action = 'use_cc'`); with no addresses apply §8.8 step 2 instead. With an
   `ONBOARDING_*` company detail missing (as §9.6) nothing is queued and the send stays due (B70; one warning
   `scheduler_company_details_missing` per run).
   - `request`: create the cycle (as §9.6) and queue a request (§24.1, `sequence_in_cycle = 1`, `triggered_by='system'`,
     `ignoreWindow` = this is the airport's first cycle and `mailing.first_email = 'immediately'`). Change set
     (`system`, "cycle started").
   - `reminder`: queue a reminder (`ignoreWindow=false`, `sequence_in_cycle` = count of the cycle's request/reminder
     emails + 1, as §9.8); cycle `reminders_sent += 1`, `last_reminder_at = now`.
   - clear `next_send_due_at/kind`.
5. Summary counts: `airportsChecked`, `cyclesStarted`, `remindersQueued`, `noResponse`, `notDelivered`,
   `pausesEnded`, `airportsFailed`.

History (D15, B7): the scheduler records only business events visible on the timeline — dated-pause expiry, automatic
pause, cycle started (step 4), cycle closed as `no_response` (step 2) and cycle cancelled as not delivered (step 2a). It never records field-level background
updates (`next_send_*`, `last_sent_at`, automatic reminders and their cycle counters).

### 23.3 Sender job

**B75 (v2.3.39):** an `answers_followup` email (no cycle, never withdrawn by a cycle) ranks with the notices in
`send_order`. Step 4a: when its answer set is no longer the airport's `current_answer_set_id` (newer answers were
confirmed) → `failed`, `last_error = 'withdrawn: answers replaced'`; when whether the submitter is usable differs
from `render_context.toSubmitter` → `failed`, `'withdrawn: recipients changed'`. Its addresses (step 4c): To =
the live recipient of the airport whose normalised address is its answer set's `submitted_by_email`, when that
recipient is not do-not-contact or bounced (its mail role does not matter: a forwarded colleague may have `none`;
the recipient's own `email` and `recipient_id` are written). An address that is no recipient is never used (it is
unverified: a typo would reach a stranger). CC = the airport's usable `to` recipients without that address. Without a
usable submitter: the addresses of a request (usable `to` → To, `cc` → CC, `use_cc`). No To → as a request
(skip, §8.8 step 2).

**B66 (v2.3.32):** a `forward` email is withdrawn like a request when its cycle is not open; its addresses (step
4c) are its `forward_recipient_id` only, as To, while that recipient is usable — otherwise `failed`, `last_error =
'withdrawn: recipient not usable'`. `send_order` ranks it after requests (`requests_first`) or after reminders and
requests (`reminders_first`).

**B64 (v2.3.31), step 3:** Step 3 takes candidates in pages of 200 in the same order, each page leaving out the emails already handled in this run, until a page is empty or the run stops; at most 2000 emails per run. An email left `queued` (paused airport, window closed, no usable To) no longer keeps every later email from being sent.

**B65 (v2.3.31):** Commit 2 locks **only the email row** (a `sending` email is written by no admin action: cancel and delete refuse it, requeue and mark-sent need `failed` / `unknown`) and writes the outcome columns only. For `sent`, the mailing's `last_sent_at` (only when later) and the airport's recalculation run next, in their own transaction (airport, then mailing); if that fails it is rolled back, logged (`sender_after_send_failed`, email id and class) and the run goes on. New step 1b: emails `sent` in the last 24 hours whose `sent_at` is later than their mailing's `last_sent_at` (or it is NULL) get that follow-up again, so it is never lost. A lock wait timeout or deadlock (MySQL 1205 / 1213) while handling one email → rollback, WARNING `sender_email_lock_failed`, count `lockFailed`, next email (the run no longer stops). Before this, a commit 2 that waited on the airport lock past the timeout left a sent email `unknown`, so the scheduler could send the airport a new request.

1. Emails `sending` with `sending_started_at < now − 10 min` → `unknown` (no history).
2. `mailing.enabled` false → stop.
3. Candidates: `status='queued'`, max 200, ordered by `mailing.send_order`: `oldest_due` → `queued_at`;
   `requests_first` → request, reminder, notice, then `queued_at`; `reminders_first` → reminder, request, notice.
4. For each: lock the airport row, then reload the email `FOR UPDATE` (lock order §3.6, so a delete or cancel
   cannot slip between the checks and the send); skip if no longer `queued`:
   a. Airport deleted/inactive/not contactable → `failed`, `last_error='withdrawn: airport not mailable'`.
      Request/reminder whose cycle is not open → `failed`, `'withdrawn: cycle closed'`. Airport paused → skip.
   b. **Window** (unless `settings_snapshot.ignoreWindow`): local now (`mailing.timezone`) has weekday in
      `window_days`, time in `[window_start, window_end)`, date not in `blackout_dates` — else skip.
   c. **Addresses**: usable `to` → To; usable `cc` → CC; no To and `use_cc` → CC become To; no To otherwise → skip and
      apply §8.8 step 2. Deduplicate by normalised address.
   d. **Limits**: addresses already counted today (local day; emails `sending`/`sent`/`unknown` by
      `sending_started_at`) + this email's count > `daily_limit` → stop the run. Same with the rolling last 60 minutes
      and `hourly_limit` when set.
   e. **Commit 1**: tokens re-derived from the email id (DB F3 — the same tokens and the same `message_id` as every
      earlier attempt, B9; new hashes stored only when no configured key reproduces the stored ones),
      `link_expires_at = now + mailing.link_validity_days`, `status='sending'`, `sending_started_at=now`,
      `attempt_count += 1`, insert `onboarding_email_recipients` (skip existing addresses).
   f. Render (§24.3). Render error or HTML > 90 000 bytes → `failed`, `last_error='render_failed: <Class>'`.
   g. Send via the mailer (`Mailer.send`, §24.3) and act on the outcome (B9). **Commit 2.**

      | Outcome | Email |
      |---|---|
      | accepted (`250` after the message data) | `sent`, `sent_at=now`, `html_size_bytes`; mailing `last_sent_at=now`; `recalculate_airport` |
      | `MailSendError` with `stage` before `data` (connect, TLS, login, `MAIL FROM`, `RCPT TO`) and `temporary` (4xx, timeout, connection error) | back to `queued`, `last_error='smtp temporary: <code or Class>'`; after the 3rd attempt → `failed`; a connection or login error stops the run |
      | `MailSendError` with `stage` before `data` and permanent (5xx, all recipients refused) | `failed`, `failed_at`, `last_error='smtp <code>'` |
      | `MailSendError` with `stage = 'data'` and an SMTP reply code (the server answered the message data with 4xx/5xx: not delivered) | 4xx → as temporary above; 5xx → `failed` |
      | `MailSendError` with `stage = 'data'` and no reply code (timeout or lost connection while or after sending the message data — it may have been delivered) | **`unknown`**, `last_error='smtp outcome unknown: <Class>'`; never retried automatically (a person marks it sent or requeues it, §10.4/§10.5); stops the run |

      `last_error` holds the SMTP code or the exception class only, never the server text (it can contain addresses).

      **Not the email's fault (B31), before every row above:** a `MailSendError` with `stage` `connect`, `tls`,
      `login` or `mail_from` (temporary or permanent), a `MailerNotConfiguredError` from the mailer, or the reply
      address not configured (§24.3) → the email goes back to `queued` with `attempt_count` and `sending_started_at`
      restored to their values before commit 1 (the attempt does not count; the recipient rows stay), `last_error =
      'smtp <stage>: <code or Class>'` or `'mailer not configured'`; count `requeued`; **stop the run**. So a server
      outage or a wrong password never fails an email, and an email that never reached the server never becomes
      `unknown`. Any other exception from the mailer → `unknown` as the last row (its outcome cannot be known).
5. Summary: `sent`, `failed`, `requeued`, `unknown`, `skippedWindow`, `skippedPaused`, `stuckToUnknown`,
   `limitReached` (0/1).

### 23.4 Inbox reader job

`core/imap.py` wraps `imaplib.IMAP4_SSL` (host `IMAP_HOST` default `imap.gmail.com`, port 993, timeout 60 s, login
`IMAP_USERNAME`/`IMAP_PASSWORD`, defaulting to `SMTP_USERNAME`/`SMTP_PASSWORD`; add the four keys to config and
`.env.example`). Folders are opened with **EXAMINE** (read-only); only `BODY.PEEK` fetches (never marks read).

**Fetch phase** (when due per `has_work`, or manual):

1. For each folder in `inbox.folders`: get its `onboarding_inbox_state` row (`mailbox` = IMAP username). No row →
   create it with `uidvalidity` = the folder's current `UIDVALIDITY` and `last_seen_uid = NULL` (B10: the first read
   covers the last 30 days, never the whole mailbox).
2. Read `UIDVALIDITY`; if the stored value is not NULL and differs → store the new value and set `last_seen_uid = NULL`
   (re-read the last 30 days; messages already stored are skipped by `message_id`). A stored NULL is simply filled in.
3. UIDs to read: `last_seen_uid` NULL → `UID SEARCH SINCE <today − 30 days>`; else `UID SEARCH UID <last+1>:*` (drop
   UIDs ≤ last). Ascending, max 500 per folder per run.
4. For each UID fetch the headers (`Message-ID, In-Reply-To, References, From, To, Cc, Delivered-To, X-Original-To,
   Subject, Date, Auto-Submitted, X-Autoreply, X-Autorespond, Precedence, Content-Type`) and `RFC822.SIZE`.
   **Relevant** if: an address in To/Cc/Delivered-To/X-Original-To contains `+onb-`; or In-Reply-To/References
   contains a `message_id` of `onboarding_emails`; or it is a bounce (From local part `mailer-daemon` or `postmaster`,
   or `multipart/report; report-type=delivery-status`). Not relevant, or `Message-ID` already stored → only advance.
5. Relevant: fetch `BODY.PEEK[]` (size > 25 MiB → store the row without raw file and bodies, `processing_error='too
   large'`). Parse with `email.parser.BytesParser(policy=email.policy.default)`. Store the row (DB §8.8 columns):
   `received_via='imap'`, `fetched_at=now`, `mailbox` = the IMAP username, `folder` = the folder name as in
   `inbox.folders` (`[Gmail]/All Mail` or `[Gmail]/Spam`), `imap_uidvalidity`, `imap_uid`; `match_status` is inserted
   directly with the matching result (`matched`/`unmatched`/`ambiguous`, §23.4.2–§23.4.3 — there is no placeholder
   status); column limits: `message_id` missing, non-ASCII or > 255 characters → `<missing-{uuid4().hex}@pyservices.local>`;
   `in_reply_to` non-ASCII or > 255 → NULL; `from_address` missing or unparseable → `(missing)`, > 254 characters →
   cut to 254; `from_name` cut to 200 characters; kind (§23.4.1), addresses, subject (≤ 1000), `received_at` from `Date` (fallback: now), bodies (first `text/plain`
   and first `text/html`, each ≤ 5 MiB, encrypted), raw `.eml` via `FileService` (`raw_email`, `delete_after` +180 d),
   `content_delete_after` +180 d, attachments (PDF/PNG/JPEG by content and ≤ 5 MiB → `core_files` `attachment` with
   `delete_after` +180 d and an `onboarding_attachments` row `email_attachment`; others → `skipped_attachments`
   `{filename, sizeBytes, reason: "type"|"size"}`; max 20), matching (§23.4.2), `processing_status`: `received` for
   `reply`, `ignored` for `auto_reply`/`other`, bounces per §23.4.3. Commit per message, then `last_seen_uid = uid`.
   **One bad message never blocks the folder (B10):** each message is handled in its own transaction; **any** error
   while handling that message other than the outage errors below (B33) — e.g. `email.errors.*`, `UnicodeError`,
   `ValueError`, `PlaintextTooLong`, `IntegrityError`, `DataError`, an `imaplib.IMAP4.error` or `NO`/`BAD` answer to
   that message's FETCH, and library bugs such as the `AttributeError` the standard address parser raises for
   `From: a@[` — → rollback, WARNING `inbox_message_failed` (folder, UID, exception class only), count
   `messagesFailed`, and `last_seen_uid = uid` is still committed so the next message is read. Only a connection or
   database-availability error (`imaplib.IMAP4.abort`, `OSError` incl. timeouts and TLS errors, SQLAlchemy
   `OperationalError` / `InterfaceError`) stops the folder **without** advancing (folder error, step 6), so nothing is skipped by an outage.
6. Folder done: `last_checked_at = last_success_at = now`, `consecutive_failures = 0`, `last_error = NULL`. Folder error:
   `consecutive_failures += 1`, `last_error` = exception class name only, `last_checked_at = now`; continue with the
   next folder.

Mail that is not relevant — including an airport's fresh email that is not a reply and carries neither the `+onb-`
address nor one of our Message-IDs — is not stored or shown; reviewers see it only in the mailbox (accepted, B10;
DB §8.8). The airport timeline therefore never shows such mail.

**Processing phase** (every run): 7. Up to 50 inbound rows with `kind='reply'`, `match_status='matched'`,
`processing_status='received'`, oldest first → §23.5. Unmatched/ambiguous replies stay `received` until assigned.

#### 23.4.1 Classification

`bounce` (rule above) → else `auto_reply` when `Auto-Submitted` present and not `no`, or `X-Autoreply`/`X-Autorespond`
present, or `Precedence` ∈ `auto_reply, bulk, junk`, or the subject starts (case-insensitive) with `Automatic reply`,
`Auto-Reply`, `Autoreply`, `Out of Office` → else `reply` when relevant by token or In-Reply-To/References → else
`other`.

#### 23.4.2 Matching (non-bounce)

1. **Token**: regex `\+onb-([0-9a-f]{20})@` (case-insensitive) over To, Cc, Delivered-To, X-Original-To → the
   captured token **lowercased** (some mail systems change case) → `token_hash` → `onboarding_emails.reply_token_hash`
   → `matched`, `matched_by='token'`, airport + email.
2. **In-Reply-To**, then **References** (last to first) → `onboarding_emails.message_id` → `matched`, `in_reply_to`.
3. **Sender**: `from_normalized` = `email_normalized` of live recipients of live airports: exactly one airport →
   `matched`, `sender`, `matched_email_id` = that airport's newest `sent` request/reminder (NULL if none); more than one
   airport → `ambiguous`; none → `unmatched`.
A match on a deleted airport counts as no match (continue with the next rule).

#### 23.4.3 Bounces

Original Message-ID from the `message/rfc822` or `text/rfc822-headers` part; failed recipients from
`message/delivery-status` per-recipient blocks with `Action: failed` and `Status: 5.*` (`Final-Recipient: rfc822;
<addr>`). If the original is one of our emails: matching `onboarding_email_recipients` rows get `bounced_at =
received_at`, `bounce_reason` (`Diagnostic-Code` or `Status`, ≤ 500); their recipients get `bounced_at`,
`bounce_reason`, `bounce_count += 1`; change set (`system`, timeline airport); §8.8 for the airport. The inbound row:
`matched` (`in_reply_to`), `processing_status='ignored'`. Not ours or only `4.*` statuses → `unmatched`/`ignored`.

#### 23.4.4 Forward requests (B66, v2.3.32)

Classification (§23.4.1): after `auto_reply`, a message with a `+onb-<token>-fwd@` address in To / Cc /
Delivered-To / X-Original-To is `forward_request`; the token rule (§23.4.2) also reads that address. Stored like a
reply (`processing_status = 'received'`). Processing phase, before the replies: up to 50 matched forward requests
in `received`, oldest first, one transaction each (lock the airport, its open cycle, then the request; an error →
rollback, `failed` with the class name, summary `forwardRequestsFailed`):

1. Addresses = those in the new text (§23.5 steps 1-2), in order, once each (lowercased), without any `+onb-`
   address, our sender address or the request's sender; at most 20.
2. Refused (nothing written but the result): `forwarding_off` (`mailing.max_forwards_per_cycle` = 0),
   `airport_not_mailable` (deleted, inactive or not contactable), `no_open_cycle` (no cycle `awaiting_answer`),
   `no_address`.
3. Per address: not a valid address → `invalid`; a live recipient of the airport → `already_recipient`; the cycle's
   `forward` emails (any status) ≥ the limit → `limit_reached`; else `forwarded`: a recipient (designation `other`
   "Forwarded contact", `mail_role` `cc`, source `forwarded`, `source_inbound_email_id`), recorded `added` in a
   `system` change set (timeline airport, related the request), and `queue_email(kind='forward')` to it (system,
   window not ignored). §8.8 runs once after the additions.
4. `forward_result` = `{refused, addresses: [{address, outcome, recipientId, emailId}]}`, `processing_status =
   'parsed'`. Summary `forwardRequests`, `forwardRequestsForwarded`.

A reply to a forward email is matched by its own token and read as any reply (§23.5; the forward's cycle is
locked).

### 23.5 Parsing replies and creating answer sets

**Rules parser** (`jobs/parsing.py`, pure functions, fully unit-tested):

1. Text = decrypted text body, or the HTML converted to text (`nh3.clean(html, tags=set())` after turning `<br>`, `</p>`,
   `</tr>`, `</div>` into newlines; `html.unescape`).
2. Cut the quoted part at the first line matching `^On .+ wrote:\s*$`, `^-{2,}\s*Original Message\s*-{2,}`,
   `^_{5,}\s*$`, or `^From: ` followed within 4 lines by `^(Sent|Date): `; drop lines starting with `>`.
3. Question lines: `^\s*\**\s*(\d)\.(\d)\b[^:\n]*:\s*(.*)$` → question by number (`1.1`…`4.3`). A question's value =
   the rest of its line plus following lines up to the next question line or the `Attachments` line.
4. Bank questions: sub-field lines `^\s*(account holder name|bank name\s*(?:&|and)\s*branch|account number|ifsc(?:
   code)?|billing email(?: id)?)\s*:\s*(.*)$` (case-insensitive). In every bank question a repeated
   `account holder name`, or a `bank name & branch`, `account number` or `ifsc` line when the current account already
   has that field, starts the next account (B20: fields of two accounts are never mixed); a repeated `billing email`
   stays on the current account (rule 6). An account with neither holder name nor account number is dropped with a
   parser warning. `4.1` / `4.2` keep ≤ 3 accounts, `4.3` ≤ 10; further accounts are
   dropped with a parser warning and the kept accounts of that purpose get `field_meta` `low`. A single line with
   five or more comma-separated parts, where every part from the fifth on is an email address, = one account in draft
   order (the fifth and later parts are billing email values, rule 6).
5. Values: yes/no → first word `yes|y|true` → true, `no|n|false` → false, else null (low confidence if text present).
   Emails: `[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}`. Phones: `\+?\d[\d\s()\-]{5,17}\d` (≤ 20 characters) with 7–15 digits.
   `1.2` emails → `slot_request`; `1.3` yes/no + phones → `slot_followup`; `2.1` one contact per line → `aocc`;
   `2.2` text cut to 500; `2.3` lines mentioning `SATCO` → `satco`, others → `atc`,
   value matching `\b(not applicable|n/?a)\b` → `atc_satco_not_applicable = true`; `2.4` yes/no + one contact per
   following line (organisation = text before the first email/phone, stripped of `,;:-–|`) → `security_org`;
   `3.1`–`3.3` same per line → `gha`/`catering`/`mro`, value starting `none|nil|no|not available|n/?a` →
   `*_none_available = true`.
   **Several values on one line (B20):** a contact line with n emails and m phones gives max(n, m) contacts of
   its category, each with the line's organisation; contact k gets the k-th email and the k-th phone (NULL when
   there is none) — no value is dropped. A contact that breaks its category's rule (`slot_request` without email,
   `slot_followup` without phone) is dropped with a parser warning. `1.2` → one `slot_request` contact per email;
   `1.3` → one `slot_followup` contact per phone. Whenever a line gives more than one contact, the category's
   `field_meta` is `low` (the email–phone pairing is a guess the reviewer checks). Contacts beyond 10 per category are
   dropped with a warning and the category's `field_meta` is `low`.
6. Bank values validated as §11.1; invalid → field left empty and `field_meta` `low`. A billing email value with more
   than one address keeps the first valid one and sets that account's `field_meta` to `low` (B20: one billing email
   per account; the reviewer sees the reply). Contact emails must pass the
   email rule of §3.1 (ASCII, the columns are ASCII); a non-ASCII address is dropped from the contact and its
   category's `field_meta` set to `low`.
7. `field_meta`: `rules`/`high` for clean single-line values, `low` for multi-line (> 5 lines) blocks or unrecognised
   yes/no.
8. `found` = number of the 14 questions with any value; `ratio = found × 100 / 14`.

**AI fallback:** when `ratio < ai.trigger_threshold_pct` and `ai.fallback_enabled` → §23.6; AI values fill only keys the
rules left empty (`source='ai'`, `confidence='low'`); `parse_method='rules_ai'` if the AI call succeeded. Before the AI
call the job commits its work so far; the `core_ai_calls` row is written and committed in its own unit of work right
after the call returns (B11), so a later failure in this reply never loses the cost record and the reply is not
parsed — and paid — again automatically (it ends `failed`; a person may reprocess it, §14.7).
**B42 — the AI call between two transactions.** (a) The first transaction runs the rules parser and, when the AI is due, ends without writing the set (the reply stays `received`). (b) Budget check, then the call; the `core_ai_calls` row and `inbound.ai_call_id` are committed together right after it (also for `skipped_budget`). (c) A second transaction locks again (§3.6), re-checks the reply as the first did and `ai_call_id` = this call, then fills, carries over and creates the set. A reply found `received` with an `ai_call_id` whose call is `success` or `error` (a crash or a move between (b) and (c)) is never called again: it ends `failed`, `processing_error='AiCallInterrupted'` (a person may reprocess it). **The unit of AI filling is the question** (as `found`, step 8, and B33): a question with any rules value takes nothing from the AI; an empty question takes the AI's values for all its keys, categories and bank accounts. Carry-over (B13) then applies to questions still empty. `rules_fields_found` counts the rules only.

**Unanswered parts are carried over (B13)** — email replies only, after rules and AI: when the airport has a current
set, every **question** (§4.6 row) the reply left empty is copied from it, with `field_meta` source `carried`,
confidence `high`. **The unit is the question (B33):** a question with no value in the reply (no value for its answer
key, no contact in any of its categories, no account of its purpose — exactly what `found` counts, step 8) gets the
current set's answer key, the contacts of all its categories and its live accounts; a question with any value in the
reply copies nothing (so `2.3` with only SATCO contacts carries no ATC contacts, and `3.1` listing GHAs never carries a
current `gha_none_available = true`). For the bank questions: a bank purpose with no account in the reply → all live current accounts of that purpose, same positions
(encrypted values and HMAC copied; validation via carry-over, §23.7 step 1); a purpose the reply gave any account for
copies none of them (B20), so an account the airport left out never comes back. A part the reply did answer is never
mixed with current values. `found`/`ratio` count only what the reply contained. So a reply to a bank notice that
contains only bank details, once confirmed, keeps every other answer. Form submissions and admin edits are not
affected (the form is pre-filled; admin edit copies as §11.9).

**Outcome:** `found = 0` and no AI values → inbound `processing_status='parsed'`, `processing_error='no answers
found'`, no answer set. Otherwise `create_answer_set` (below) with `channel='email_reply'`, `inbound_email_id`,
`email_id = matched_email_id`, cycle = that email's cycle (request/reminder) else the airport's open cycle,
`submitted_at = received_at`, `submitted_by_email = from_address`, `raw_payload` = the text used; the inbound email's
attachments get `answer_set_id`; inbound → `answer_set_created`, `parse_method`, `rules_fields_found`, `ai_call_id`
(set for every `core_ai_calls` row of this parse, including `skipped_budget` — feeds `aiSkippedBudget`, §4.5).
Exceptions → `failed`, `processing_error` = class name.

**`create_answer_set(...)`** (`services/answers.py`, shared by replies, the form, admin edit):
1. Insert the set (`needs_review`, `questionnaire_version = questions.CURRENT.QUESTIONNAIRE_VERSION` (`"v3"`),
   `based_on_answer_set_id` = airport's current set; for replies the reply's `matched_airport_id` must equal the
   airport, else `ValueError` — DB §8.10, B17;
   raw payload encrypted with `LIMIT_BODY`, `raw_payload_delete_after = submitted_at + 180 d`), its `onboarding_answers`
   row, contacts, bank accounts (each field encrypted; over-limit → empty + `low`; HMAC when number and IFSC present).
2. Cycle given, open and `awaiting_answer` → `answer_received`.
3. Attachments linked → `core_files.delete_after = NULL`.
4. Bank validation chain (§23.7 step 1).
5. Records into the `ChangeRecorder` **passed in by the caller** (`create_answer_set(..., recorder)`): `added` rows
   with the DB §10.6 rule 7 paths (`contacts.<category>.<position>.<field>` and `bank.…` values sensitive). Replies and the form pass an `airport_submission` recorder (timeline
   airport, related `("answer_set", <set id>)` — the id is generated before the recorder is built — and actor
   `Actor(type="airport")` with `name`, `email`, `user_id` all `None`: B3, no airport staff data in immutable columns;
   `ChangeRecorder` raises `ValueError` on a non-null `user_id`/`name`/`email` for an airport actor, DB §10.6 rule 8); admin edit passes its
   `admin_edit` recorder. One change set per action.

**Build order of the shared pieces (B32):** MS5 builds `create_answer_set` complete (steps 1–5) in `services/answers.py`,
and the §11.1 value rules (contact rules, bank position limits, account number / IFSC normalisation and validity, the
800-byte limits) as plain functions there, used by parser step 6 now and by the §11 endpoints and the form later (MS6,
MS9). MS5 builds §23.7 step 1 complete (a, b, c): the `manual` row of step c is written directly with the columns
given there (MS7's `ManualVerifier` writes the same row); `queued` rows wait for the MS7 job. Until MS9 the AI fallback is
off whatever the settings say: the rules result is final, `parse_method='rules'`, no `core_ai_calls` row, `ai_call_id`
NULL. The worker registry (B30) gets `inbox_reader` with its §23.1 `has_work`.

### 23.6 AI fallback (`core/ai/`)

- `AiProvider` protocol: `parse(masked_text: str, schema: dict, model: str, timeout: int) -> AiResult(data: dict,
  input_tokens, cached_input_tokens, output_tokens)`. Implementations: `AnthropicProvider` (`anthropic` SDK,
  `messages.create`, `temperature=0`, `max_tokens=2000`), `OpenAiProvider` (`chat.completions.create`,
  `response_format={"type": "json_object"}`, `temperature=0`), `FakeAiProvider` (tests). Keys from `.env`
  `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` (add to config and `.env.example`).
- **Wiring (settings, read per run):** exactly one active provider — `ai.provider` (`anthropic` → `AnthropicProvider`,
  `openai` → `OpenAiProvider`); `model = ai.model`; `timeout = ai.timeout_seconds`. Tests inject `FakeAiProvider` in
  place of the configured adapter; `core_ai_calls.provider` is always the configured `ai.provider` value (tests set
  `anthropic`), so `ck_cai_provider` (`anthropic`, `openai`) holds — never write `fake`.
- Budget: this local month's `estimated_cost_usd` sum ≥ `ai.monthly_budget_usd` → insert `core_ai_calls`
  `skipped_budget`, no call.
- **Masking (always):** replace, in this order, emails → `[[EMAIL_n]]`; IFSC (`\b[A-Za-z]{4}0[A-Za-z0-9]{6}\b`) →
  `[[IFSC_n]]`; phones written with a leading `+` (`\+\d[\d\s()\-]{5,17}\d`) → `[[PHONE_n]]`; letter-and-digit
  tokens of 6–20 characters with at least 4 digits (`\b(?=[A-Za-z0-9]*\d[A-Za-z0-9]*\d[A-Za-z0-9]*\d[A-Za-z0-9]*\d)[A-Za-z0-9]{6,20}\b`)
  → `[[ACCT_n]]`; any remaining number of **6 or more digits**, also when grouped by single spaces or hyphens
  (`\b\d(?:[ \-]?\d){5,}\b`, e.g. `1234 5678 9012 3456`) → `[[NUM_n]]` (account numbers and phones alike; B17). The
  same value gets the same placeholder; the map stays in memory only. Unmask the result; then validate with the §11.1 input models
  (invalid parts dropped).
- Prompt: a fixed system prompt in code (`PROMPT_VERSION = "1"`) that lists the 14 questions with their keys and asks
  for JSON `{answers: {<AnswerKey>: bool|string|null}, contacts: {<category>: [{organizationName, contactPerson,
  email, phone}]}, bankAccounts: [{purpose, position, accountHolder, bankBranch, accountNumber, ifsc, billingEmail,
  feeDescription}]}`, using only text present in the message. User content = the masked text.
- The call happens only after the job's commit, and its `core_ai_calls` row is committed on its own right after the
  call (§23.5, B11).
- Record `core_ai_calls` (purpose `reply_parse`, related `inbound_email`): tokens, `estimated_cost_usd = ((input −
  cached) × price.input + cached × price.cachedInput + output × price.output) / 1e6` from `ai.prices[model]`,
  `price_snapshot`, `masked_values_count`, `duration_ms`, status, `error` = class name. Never the prompt or response.
- **B42:** `ai.model` not in `ai.prices`, or the provider's API key not set → no call; a row `status='error'`, `error='NoPriceForModel'` / `'MissingApiKey'`, cost NULL; the reply goes on with the rules values. After unmasking, a value that still contains a `[[…]]` placeholder is dropped (an invalid part). Provider exceptions → `status='error'`, `error` = class name; the reply goes on with the rules values (`parse_method='rules'`).

### 23.7 Bank validation

**B56 (v2.3.31), step 2:** A `provider` check that is `pending` **with** `provider_reference_enc` and was requested more than 24 hours ago (`CALLBACK_TIMEOUT`, a constant) ends `error` with `error_code='no_callback'` in step 2, next to the 60-minute `interrupted` rule, with the step 6 notice as for `interrupted`; `has_work` (§23.1) counts it. The call was paid and is never retried automatically; a person may run §12.5 again. The webhook is unchanged (answering "retry" for an unknown reference waits for a real provider, O8).

**Step 1 — on arrival** (inside `create_answer_set`, review corrections, admin edits), per account with account
number + IFSC (others stay `not_validated`). Step a always applies (no external check); steps b–c only when
`bank_validation.enabled` is true (else the account stays `not_validated`):
a. The based-on set has an account at the same purpose/position with the same HMAC **and the same holder name**
   (`holder_key`, DB §8.13, B14) **and** its latest status is `valid`, `invalid`, `name_mismatch` or `error` →
   validation `carry_over` copying that status, score and IFSC names, `completed_at=now`. (`not_validated`, `queued`,
   `pending`, `skipped_budget` are never copied → continue with b.)
b. Else any other account with the same HMAC, the same holder name and status `valid` → `carry_over` `valid`.
c. Else → validation `ifsc_lookup` (if `bank_validation.ifsc_lookup`) or `provider` (if a provider is set), `queued`,
   `triggered_by='system'`; neither, and `bank_validation.provider = 'none'` → the `ManualVerifier` row (below:
   `method='manual'`, `status='pending'`, `requested_at=now`).
The account's `validation_status`/`latest_validation_id` follow the new row. Carry-over is recorded **in the caller's
recorder** (one change set per action) as a `changed` row `bank_status.<purpose>.<position>` (not sensitive, B12) with new value
`"carried over from version <N>: <status>"` (N = the source set's `version_number`; source on another airport →
`"carried over from <ICAO> version <N>: <status>"`; source not confirmed → `"carried over from an unconfirmed answer
set: <status>"`).

**History of results (B7, D15):** recorded are only (a) carry-overs (above, and the person's own §12.5/§12.6 actions)
and (b) results that lead to a bank notice draft (step 6: status in `bank_validation.notice_on`, default `invalid`,
`name_mismatch`). `queued`, `pending`, `valid`, `skipped_budget`, `error` (unless in `notice_on`) and other worker
results are routine background updates and are **not** recorded.

**Worker job:** steps 2–6 for up to 50 `queued` validations (oldest first); then step 6 alone for up to 50 accounts
matching the notice condition of `has_work` (§23.1) — this covers webhook results.
2. Load the account (lock order §3.6: airport, then the account's answer set); decrypt holder, number, IFSC (in memory
   only). The account was removed (`removed_at`, §11.4 / §11.9, B40) → validation `error`, `error_code='account_removed'` (DB §8.13); its set is `rejected` or its airport deleted → validation `error`, `error_code='withdrawn'`;
   `completed_at=now`, no call, no cost, no notice (B17). Before the queue is read, `provider` validations still
   `pending` without `provider_reference_enc` and requested more than 60 minutes ago → `error`,
   `error_code='interrupted'` (the call may have been paid; never retried automatically — a person may run §12.5).
3. `ifsc_lookup`: `IfscLookup.lookup(ifsc)` → found → `valid` with `ifsc_bank_name/branch`; not found → `invalid`,
   `error_code='ifsc_not_found'`; lookup unavailable → `error`, `error_code='ifsc_lookup_unavailable'`. If `valid`:
   only while this validation is still the account's latest (B40; else nothing is inserted), `bank_validation.provider <> 'none'` → insert a `provider` validation (`queued`, it becomes the latest) and continue with it next run;
   `= 'none'` → insert the `ManualVerifier` row (`manual`, `pending`, no call) for a person to complete with §12.6.
4. `provider`: `price_per_check_inr` is null, or this month's `cost_inr` + `price_per_check_inr` >
   `monthly_budget_inr` → `skipped_budget` (so the default budget 0 means no paid checks). Else **first** set the
   validation `pending`, `cost_inr = price_per_check_inr` and **commit** (B11: the spend counts and a crash cannot
   cause a second paid call), then `adapter.verify(holder, number, ifsc)` → `VerificationResult(status: valid|invalid|pending|error, name_at_bank?,
   reference?, cost_inr?, error_code?)`; `pending` → status `pending`, `provider_reference_enc` stored.
5. **Result**: if `name_at_bank` and holder are present, `score = name_match(holder, name_at_bank)`; `valid` with
   `score < name_match_threshold_pct` → `name_mismatch`. Write result columns and `completed_at`; then the account's
   `validation_status`, `validated_at` — **only while the account's `latest_validation_id` is this validation** (B11:
   an older check finishing late never overwrites a newer result; the older row keeps its own result); when the account is updated its `mismatch_ack_*` are cleared (B37/B40: a new result needs a new ack). No change set
   here (B7; see step 6).
6. **Notice** (run for every result written by this job, and for webhook results — see `has_work`): status in
   `bank_validation.notice_on`, the validation is still the account's latest, the account is live and its airport not deleted (B40), and the answer set is not `rejected` → if a notice for this answer set is
   `awaiting_approval`, add the account to its `render_context.accounts` and bump its `lock_version` (B41: an approver who loaded it before gets 409 `stale` and sees the added account); else queue a notice (§24.1, status
   `awaiting_approval`). Idempotent: an account whose `bankAccountId` is already in `render_context.accounts` of any
   notice of the set is skipped. When an account is drafted or added to a notice: change set (`system`, timeline
   airport, related `("bank_validation", <validation id>)`) with `changed` `bank_status.<purpose>.<position>`
   (entity `onboarding_answer_sets`; old = the account's status before the result, new = the result). Called from
   §12.6, the row goes into that action's change set instead.

`name_match(a, b)`: uppercase; remove punctuation; drop tokens `MR MRS MS DR M/S SHRI SMT THE LTD LIMITED PVT PRIVATE
CO COMPANY AND &`; sort tokens; `round(difflib.SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio() * 100)`.

Adapters (`modules/onboarding/bank/`): `BankVerifier` ABC —
`name: str` (class attribute; for provider adapters also the `bank_validation.provider` choice and the `provider`
column value),
`is_async: bool` (true when results may arrive later through `handle_callback`),
`verify(holder: str, account_number: str, ifsc: str) -> VerificationResult` (abstract), optional
`handle_callback(headers, body) -> (reference, VerificationResult)` raising `InvalidSignature`.
`ManualVerifier(BankVerifier)` (`manual.py`, V1): `name = "manual"`, `is_async = True`; `verify` makes **no external
call** and returns `VerificationResult(status="pending")` — "a person checks it"; written as a validation row
`method='manual'`, `provider=NULL`, `status='pending'`, `triggered_by='system'` (all allowed by `ck_obv_method` /
`ck_obv_status`), completed by a person with §12.6. It is the active verifier while `bank_validation.provider = 'none'`
(i.e. until a provider is chosen) and is not itself a `bank_validation.provider` choice. `FakeVerifier`
(development/tests only: number ending `0000` → invalid, `1111` → valid with name `SOMEONE ELSE`, `2222` → pending,
else valid with the holder's name); real providers later (O8). `IfscLookup` protocol: `lookup(ifsc: str) -> IfscInfo | None` (`IfscInfo(bank: str, branch: str)`; `None` = not
found; raises `IfscLookupUnavailable` when no data is available). `CsvIfscLookup(path)` reads `IFSC_DATA_FILE` (CSV
with header columns `IFSC,BANK,BRANCH`, loaded once); `NullIfscLookup` always raises. `InvalidSignature`,
`IfscLookupUnavailable`, `VerificationResult` and `BankVerifier` live in `modules/onboarding/bank/base.py`.

### 23.8 Retention cleanup (daily)

Batches of 500, commit per batch. **Evidence under review is kept (B17):** steps (1) and (3) skip rows whose answer set
(the inbound email's newest set, or the set itself) is `needs_review`; they are handled on a later day once the set is
confirmed or rejected. (1) inbound emails past `content_delete_after`: bodies NULL, raw file content deleted,
`content_deleted_at`; (2) `core_files` past `delete_after` with content: `delete_content` (unused attachments, form
uploads after 1 day, raw emails); (3) answer sets past `raw_payload_delete_after`: `raw_payload_enc = NULL`,
`raw_payload_deleted_at`; (3a, B73) Zoho deliveries past `payload_delete_after` with a payload: `payload_enc =
NULL`, `enc_key_id = NULL`, `payload_deleted_at` (summary `zohoPayloadsDeleted`); (4) `DELETE` `core_change_set_ips`
past `delete_after`; (5) `DELETE` `core_job_runs` older than
180 days. Counts go to the run summary; no history entries (operational deletions; the rows' timestamps show them).

Attachment file lifecycle: arrival → `delete_after = +180 d`; linked to a `needs_review` set → NULL; set rejected →
`+180 d`; set confirmed → NULL.

### 23.9 Re-encryption (manual)

For bank accounts, bank validations, answer sets (raw payload), inbound emails (bodies), Zoho deliveries (payload,
B73; summary `zohoSubmissions`), `core_field_change_secrets` and `core_files`: rows whose `enc_key_id` ≠ the current key → decrypt and re-encrypt every encrypted column (files via
`FileService.reencrypt`), set `enc_key_id`. Bank accounts whose `hmac_key_id` ≠ the current HMAC key → recompute the
HMAC from the decrypted values. Batches of 200, commit per batch; counts in the summary; no `lock_version`, no history.

---

## 24. Email composition

### 24.1 Queueing (`services/emails.py: queue_email`)

Parameters: kind, airport, cycle?, answer set?, triggered_by, user id?, ignore_window. B40: MS4 built it for `request` / `reminder`; MS7 extends it for `bank_notice` (no cycle, the answer set, `awaiting_approval`, `render_context` §24.2) without changing the request / reminder behaviour. Inserts `onboarding_emails` with:
`template_key` = setting `template.active` (request/reminder) or `bank_notice`; `template_version` = newest version in
`TEMPLATES[template_key]`; `render_context` (§24.2); `subject` (§24.3); `id = new_id()` first, then both token hashes = `token_hash(
Hmac.email_token(id, "form"|"reply"))` (DB F3, B9: the tokens are fixed for the email's life); `link_expires_at = now +
link_validity_days` (provisional; the sender resets it at every attempt); `message_id =
f"<{uuid4().hex}@pyservices.simplyfly>"` (once, never changed); `status` `queued` (`queued_at=now`) or `awaiting_approval` for notices;
`settings_snapshot` = all `mailing.*`, `reminders.*`, `template.active` values + `ignoreWindow`.

`TEMPLATES = {"reply": {"1": "email/onboarding_reply.html.j2", "2": "email/onboarding_reply_2.html.j2", "3": "email/onboarding_reply_3.html.j2", "4": "email/onboarding_reply_4.html.j2"}, "forward": {"1": "email/onboarding_forward.html.j2", "2": "email/onboarding_forward_2.html.j2", "3": "email/onboarding_forward_3.html.j2"}, "link": {"1": "email/onboarding_link.html.j2", "2": "email/onboarding_link_2.html.j2", "3": "email/onboarding_link_3.html.j2"},
"zoho": {"1": "email/onboarding_zoho.html.j2", "2": "email/onboarding_zoho_2.html.j2"}, "forward_link": {"1": "email/onboarding_forward_link.html.j2"}, "forward_zoho": {"1": "email/onboarding_forward_zoho.html.j2"}, "bank_notice": {"1": "email/bank_notice.html.j2", "2": "email/bank_notice_2.html.j2"},
"answers_followup": {"1": "email/answers_followup.html.j2", "2": "email/answers_followup_2.html.j2"}}` (B75: the follow-up, §24.5; B73: reply 3,
forward 2, link 2 = the previous version plus an optional Zoho line, shown only when `zohoFormUrl` is in the
context, which B74 sets for `zoho` emails only; B74: `zoho` 1 = the link email with its buttons on Zoho, §24.3; B93: link 3, `zoho` 2 = the previous version without the question list, §24.3; B96: reply 4, forward 3, the same) — a released version's file is never edited (copy to a new file
and add a version).

`template_key`/`template_version` are **recorded only** (E3): no business logic branches on them — the scheduler,
sender, inbox reader, matching and parser behave the same for every template (the sender only uses them to pick the
file to render). One exception (B101): a forward email's template is picked from the template of the email whose
"Forward to a Colleague" button was used (`forward_template_for`).

### 24.2 `render_context` keys

- request/reminder: `questionnaireVersion`, `airportName`, `icaoCode`, `recipientName` (name of the first usable To
  recipient at queue time, else `Airport Director`), `cin`, `gstin`, `senderName`, `contactEmail`, `contactPhone`,
  `websiteUrl` (company values from `OnboardingSettings` at queue time).
- bank notice: `questionnaireVersion`, `airportName`, `icaoCode`, `recipientName`, `senderName`, `contactEmail`, `contactPhone`,
  `accounts: [{ bankAccountId, purpose, purposeLabel, position, problem: "invalid"|"name_mismatch"|"error",
  accountEnding: "4321", ifscMasked: "SBIN0••••••" }]`.
`questionnaireVersion` = `questions.CURRENT.QUESTIONNAIRE_VERSION` at queue time (both kinds).
- answers follow-up (B75): `questionnaireVersion` (the set's), `airportName`, `icaoCode`, `recipientName` (the
  name of the live recipient whose address is the set's `submitted_by_email`, else `Sir/Madam` when there is a
  submitter, else the request rule), `toSubmitter` (bool: the submitter was usable at drafting, §23.3 step 4c),
  `senderName`, `contactEmail`, `contactPhone`, `answerBy` (`template.active` at
  drafting: `reply` | `link` | `zoho`; it only picks the wording and the link, E3), `zohoFormUrl` (only with
  `answerBy = zoho`, as below), `items: [{ questionKey, label (the question's `short_label`), position, problem }]`,
  `note` (string or null). No answer values.
B74: a request or reminder with `template_key = zoho` also gets `zohoFormUrl` = setting `zoho_forms.form_url`
(an `https://` URL without spaces; checked before queueing, §9.6 / §9.8 / §23.2 → `zoho_form_url_missing`; a
malformed value is logged as WARNING `zoho_form_url_invalid`, key only); it holds no token. Other templates never
get it.
Never tokens, URLs with tokens, or the `+onb-` address.

### 24.3 Rendering and sending

**B66 (v2.3.32):** reply version 2 = version 1 plus "Forward to a Colleague" next to the reply button and the
line "Not the right person? …" under it. `forward_mailto` = `mailto:<reply_to with "-fwd" before the @>` with
subject `"Please forward: " + emails.SUBJECT` and a body asking for the addresses, one per line (no address in
it). A `forward` email (§24.1: the cycle, `forward_recipient_id`, `forward_inbound_email_id`, no
`sequence_in_cycle`) renders as a request with `recipientName` = the recipient's name or `Sir/Madam`.
**B67 (v2.3.33):** a forward email's `template_key` is `forward` (never `template.active`); its `render_context`
adds `forwardedBy` (the forward request's sender, `Name (address)` or the address), shown in a note right after
the greeting: "You are receiving this email because <forwardedBy> asked us to send our request to you as the
right person to answer it. We are writing to you at their request."

- **B73 / B74 (v2.3.38):** when `render_context.zohoFormUrl` is set (`zoho` emails), `zoho_form_url` = that URL
  with `ref=<reply_token>` added to its query (an existing `ref` replaced; the sender passes the reply token, a
  render without it raises). The `zoho` template (`email/onboarding_zoho.html.j2`) = the link template with both
  "Submit Airport Details" buttons on `zoho_form_url` (the variant refuses to render without it). B73's line,
  now only in the two test emails of 2026-10-17 — reply 3, forward 2 and link 2 show under their buttons: "Prefer a web form? **Fill in the Online Form**
  instead — it asks the same questions." (`partials/zoho_link.html.j2`; draft wording, client approval needed).
  The preview puts `https://••••` in its place.
- **B93 (v2.3.48):** link 3 and `zoho` 2 list no questions: `partials/questions_list.html.j2` is replaced by
  `partials/banking_note.html.j2` (the banking note alone), and `letter_intro` with `points_to_form` reads "…provide
  the critical operational details through the secure online form linked in this email." and "…supply this
  information through the button below without delay." (instead of "listed below" / "the following information
  without delay:"). Both "Submit Airport Details" buttons stay.
- **B96 (v2.3.51):** reply 4 and forward 3 list no questions either: `partials/questions_reply.html.j2` (the
  question list with its answer boxes) is replaced by `partials/banking_note.html.j2`, and `letter_intro` with
  `points_to_reply` reads "…provide the critical operational details by replying to this email." and "…supply this
  information through the button below without delay." The hint under the buttons reads "Or simply press Reply and
  type your answers." (it named the boxes). The reply draft of the "Reply with Your Answers" button is unchanged and
  still lists the numbered questions. Both buttons and the Zoho line stay.
- **B103 (v2.3.58):** the newest templates (reply 4, forward 3, link 3, `zoho` 2, `forward_link` 1,
  `forward_zoho` 1; `services.emails.TEXT_LAYOUT_TEMPLATES`) have no preheader and, under their buttons, small lines
  for when a mail gateway strips the HTML (`partials/button_fallback.html.j2`): under a web form / Zoho button "If the
  button does not work, copy this link into your browser:" and the link; under the reply button "If the button does
  not work, reply to this email with your answers, numbered as in the questions."; under every Forward button "To
  forward this request without the button, send an email to <reply address with -fwd> with your colleague's email
  address in it. We will send them this request." Their text part is the HTML laid out for reading
  (`core.templates.html_to_layout_text`, via `onboarding_emails.render_onboarding_text`): headings and paragraphs one
  line each with no underlining (the mail program wraps it), a web button as its label in capitals with its link on the next
  line, `mailto:` buttons left out, the "Other ways to respond" box only with its web form point, the footer's legal
  line only (its contacts repeat the signature's). In the reply and forward emails the reply button's place holds "YOUR ANSWERS", "To reply by plain
  email: copy the lines below to the top of your reply, write each answer after its colon, and send." and the reply
  draft (`reply_draft_body`, full level), which the rules parser reads (§23.5). Their HTML has no whitespace around its layout tags and none holding a line break (`core.templates.tidy_layout_whitespace`; nothing shown changes), so a gateway that deletes the tags leaves no indented lines. Template markers: `data-text="skip"`,
  `data-text="slot:answers"`. Older versions keep `html_to_text` of their HTML (B30) and their preheader. The text
  parts are pinned by `tests/modules/onboarding/golden/text/`.
- `form_url = f"{PUBLIC_BASE_URL}/f/{form_token}"` (B115);
  `reply_to = plus_address(MAIL_FROM_ADDRESS or SMTP_USERNAME, f"onb-{reply_token}")` (existing `core.addressing`).
- request/reminder: existing `render_onboarding_email(variant=template_key, OnboardingEmailContext(...))` with the
  `render_context` values + `form_url` + `reply_to_address`, using the questionnaire
  `questions.get(render_context.questionnaireVersion)` (never `CURRENT` for a stored email). Subject: request = `emails.SUBJECT`; reminder =
  `"Reminder: " + emails.SUBJECT`.
- notice: `bank_notice.html.j2` / `.txt.j2`; subject `"Please check your bank account details – {airportName}"`.
- Text part: the `.txt.j2` where it exists, else the HTML converted to text (§23.5 step 1 method). B30: no `.txt.j2`
  exists for `reply` / `link`, so their text part is always the converted HTML; the conversion is one function,
  `core/templates.py: html_to_text(html) -> str`, built in MS4 and reused by the MS5 parser (§23.5 step 1).
- `core/mailer.py` `OutgoingEmail` gains `cc: list[str]`, `text: str | None`, `message_id: str`, `reply_to: str`; the
  SMTP and file mailers set `Message-ID` (**exactly the given value**; they no longer generate one), `Reply-To`, `To`,
  `Cc`, `From` (`MAIL_FROM_NAME <address>`), `Date`.
- **Mailer rework (B9):** `SmtpMailer` makes **one** attempt (the internal retry and its delay are removed; retries are
  the sender's job, §23.3) using the step-by-step `smtplib` calls (`connect`/`starttls`/`login`, `mail`, `rcpt`,
  `data`) so it knows the stage. Any failure raises `MailSendError(stage: Literal["connect", "tls", "login",
  "mail_from", "rcpt", "data"], smtp_code: int | None, temporary: bool, error_class: str)` — `temporary` = 4xx,
  timeout or connection error; `smtp_code` None when the server gave no reply; the exception text never contains the
  server's message, addresses or the password. A failure of `QUIT` after the data was accepted is success. `FileMailer`
  keeps writing files. `FakeMailer` (tests, `tests/fakes.py`) records the sent emails and can be told to raise a given
  `MailSendError` for the next send. The existing mailer tests that expect the internal retry are updated to the new
  behaviour.
  The sender calls only the `Mailer` interface (Gmail SMTP for now, §2 "Mail"; file mailer in development/tests); the
  SMTP password is never logged, and SMTP error texts are not logged (class name / SMTP code only, §23.3).
- Preview (§10.3) renders the same way with `form_token`/`reply_token` placeholders `••••`. B30:
  `OnboardingEmailContext` validates `reply_to_address` as an email address, which `••••@••••` is not, so the preview
  validates the context with the stored `render_context` and syntactically valid stand-ins
  (`https://example.invalid/f`, `r@example.invalid`), then `model_copy(update=…)` sets `form_url = "https://••••"` and
  `reply_to_address = "••••@••••"` before rendering (no real token or address is ever computed for a preview).
- **`bank_notice` (B30):** its `TEMPLATES` entry, its `.html.j2` / `.txt.j2` files, its render branch in the sender and
  its preview are built in MS7 with the §24.4 wording. Until then no notice exists (only MS7 queues them).
- **Dev test-email route (B30):** with the mailer rework it builds `message_id` as §24.1 and passes it; a
  `MailSendError` keeps the route's existing 502 response, whose text is the error's stage, code and class only.

- **`answers_followup` (B75):** `answers_followup.html.j2` / `.txt.j2` (§24.5); subject `"Some of your answers need
  attention – {airportName}"`. `answerBy = link` → button on `form_url`; `zoho` → button on `zoho_form_url`
  (`zohoFormUrl` + `?ref=<reply_token>`); `reply` → no button. The preview puts `https://••••` in the button.

### 24.4 `bank_notice` v1 wording (draft — client approval needed before go-live)

> Dear {recipientName},
>
> Thank you for sharing the details of {airportName} ({icaoCode}). While validating the bank account(s) below we could
> not confirm them:
>
> - {purposeLabel}: account ending {accountEnding}, IFSC {ifscMasked} — {problemText}
>
> Please reply to this email with the corrected account holder name, bank name and branch, account number, IFSC and
> billing email ID.
>
> The Validation is done through RBI approved banking channels and uses SIMPLYFLY LLP banking services only
>
> Regards,
> {senderName} · {contactEmail} · {contactPhone}

`problemText`: invalid → "the account could not be verified with the bank"; name_mismatch → "the account holder name
registered with the bank does not match the name you provided"; error → "the check could not be completed". The
banking sentence is `BANKING_NOTE` (verbatim) of `questions.get(render_context.questionnaireVersion)`. Template rules exactly as the existing templates (E6): Jinja2 with
`undefined=StrictUndefined` and autoescape on; CSS inlined with `css-inline`; `color-scheme: light only` meta/CSS plus
`bgcolor` attributes; table-based layout; HTML ≤ 90 000 bytes.

### 24.5 `answers_followup` v1 wording (B75; draft — client approval needed before go-live)

> Dear {recipientName},
>
> Thank you for sharing the details of {airportName} ({icaoCode}). Some of the answers we received need your attention:
>
> - {label}[, account {position}] — {problemText}
>
> [A note from our team: {note}]
>
> reply: Please reply to this email with the answers to these questions only. Your other answers stay as they are.
> link: Please open the form below. It shows your current answers: correct these questions and submit it. [Update
> Airport Details]
> zoho: Please fill in the online form below. You only need to answer these questions: your other answers stay as they
> are. [Update Airport Details]
>
> Regards,
> {senderName} · {contactEmail} · {contactPhone}

`problemText`: not_answered → "we did not receive an answer"; invalid_format → "the answer is not in the expected
format"; unclear → "the answer was unclear, please confirm it"; file_missing → "the file was missing or not in an
accepted format (PDF, PNG or JPEG)". Template rules as §24.4.

---

## 25. Tests (required)

All in `tests/api/` and `tests/jobs/`, on the local MySQL test database (DB §14.1 fixtures: `get_session`
overridden, jobs run with `run_job(..., connection=…)`, nothing committed — B16) with
`TestClient`, a test JWT secret, stand-in Node `Admins` rows and fakes for SMTP (`FakeMailer`, §24.3; `FileMailer` into
`tmp_path` for rendering checks), IMAP (`FakeImap` serving
`.eml` fixtures), AI (`FakeAiProvider`), bank (`FakeVerifier`, `CsvIfscLookup` on a fixture CSV) and S3 (local store).
No network.

**For every endpoint:** success case (status + response shape) · 403 without the permission (and 403 without a token,
401 `{"error":"expired token"}` with an expired token — once per router) · 404 for an unknown id · 422 for one invalid
body/query · every 409 code listed for it · the history rows it must write (source, actions, sensitive values only in
secrets) · `Cache-Control: no-store` and `X-Request-ID` present.

**Cross-cutting:** auth rules of §3.2 (wrong algorithm `HS512`, `type` ≠ `access`, numeric `userId`, deleted admin,
duplicate admin, role `user`, unconfirmed superadmin treated as admin); camelCase in/out; unknown body field → 422;
error body format; access log uses the route template (a public-form request never logs the token); no bank value,
token or body in any captured log line.

**Jobs:** scheduler (first email immediate vs `next_window`; reminder timing; after-max variants; no-response restart
after 60 days; late answer resets the interval; dated pause expiry); sender (window, blackout, daily and hourly limits
counting addresses, `ignoreWindow`, stuck → `unknown` never resent, 5xx → failed, 4xx → retried 3 times, tokens and
Message-ID the same on every attempt, recipients written at send time); inbox reader (relevance filter, EXAMINE only, UIDVALIDITY reset, duplicate
Message-ID across folders, auto-reply never creates a set, bounce marks recipient and pauses without To); parser
(fixtures for the full draft, the "short labels" and "numbers only" drafts, bank five-field line, two `4.3` accounts,
quoted text cut, HTML-only reply, "none available" flags, nothing found); AI (masking round trip, budget skip, cost
maths, nothing stored); bank (carry-over same/other airport, IFSC found/not found/unavailable, provider valid /
name mismatch / pending + webhook, budget skip, notice drafted once per set); retention; re-encryption with two keys.

**Zoho Forms (B73, `tests/api/test_zoho_forms.py`):** the mapping of the configured field names, extra numbered
slots, invalid values left empty and `low` (codes only), limits and unknown names; the webhook's 404 without the
secret, 403 for a missing or wrong header (nothing written), 422 for a body that is not multipart; a matched delivery
(set `zoho_form` / `form`, cycle `answer_received`, `zoho_upload` attachments with their question, refused file type,
payload moved to the set, one `airport_submission` change set without personal data); a re-push → `duplicate`; a newer
entry replaces the pending Zoho set only; carry-over; `unmatched` for each `ref` error (files kept +180 days);
`no_answers`; an exception → `failed`; list, detail and assign (409 `stale` / `wrong_state`, 404, 422, 403, 410
after retention, the history rows); the Zoho link in a queued email (rendered with `ref`, preview placeholder, no
link without or with a malformed setting); retention step 3a; re-encryption of the payload.

**v2.1 rules (each its own test):**
- B2: restore preview and restore of a `core_settings`, `core_admin_permissions` or `core_permission_defaults` field
  change by an admin with `history.restore` → 403 `superadmin_required`; same by a confirmed superadmin → 200; a
  `core_superadmins` change by a superadmin → 409 `not_restorable`; an airport field restore by the admin → 200 (A27).
- B3: a form submission and a reply each write an `airport_submission` change set with `actor_type='airport'` and
  `actor_name`, `actor_email`, `actor_user_id` all NULL; `ChangeSetItem.actor.name` = "Airport web form" / "Airport
  reply"; `ChangeRecorder` with `Actor(type="airport", email=…)` raises; an Excel Changes row has reason exactly
  `From Excel change log (original date unknown)` and its description / new-entry text only in
  `core_field_change_secrets` (`excel_description`, `excel_new_value`, `is_sensitive` TRUE).
- B4: a conflict starts as `keep_current`; apply without touching it succeeds and keeps the PyServices value;
  switching a field to `use_excel` applies the file value; `decide-all` sets every conflict field; no
  `decisions_missing` code exists.
- B5: confirming a set writes `changed` rows per differing answer path against the previous current set (bank and
  contact values only in secrets); the first confirmed set writes `added` rows; an admin edit's single change set holds
  the diff rows; submission `added` rows are unchanged.
- B6: an `add` row with an unrecognised operator gets the `operator_type` entry (`decision: "other"`); `PATCH` with
  `operatorType: "private"` → the applied airport has `private`; an invalid value → 422; each mapping rule of §19.2
  step 5 with one example, incl. `civil_defence_joint` for "IAF / AAI" and "Indian Navy / GMR"; whole-word matching:
  "Bhalla Aviation" → `other` (no `HAL`), "Statesman Air" → `other` (no `State`).
- B3 (Changes sheet): a row whose `Field / Column Changed` is outside the §19.5 step 4 mapping → preview warning; on
  apply no `changed` row on a real column, only one sensitive `excel_description` row.
- R6: a reply parsed with an AI `skipped_budget` row → `flags.aiSkippedBudget` true; `GET /answer-sets?aiSkippedBudget=true`
  returns only such sets.
- H3: uploading the file of an applied import again → `warnings[0].code = "same_file_already_imported"`, status still
  `preview_ready`.
- H3: the master-file fixture (209 rows) previews with exactly the rows of `VOKN`, `VEPU`, `VOHS`, `VIKG`
  (duplicates) and `VAHJR`, `VEKQI` (invalid) skipped; a re-import without some airports leaves those airports
  unchanged.
- B7: only carry-overs and notice-producing results write history rows; a `valid` worker result writes none.
- Validation off: `validate` with `bank_validation.enabled=false` → 409 `wrong_state`; `method=ifsc_lookup` with
  `bank_validation.ifsc_lookup=false` → 409 `wrong_state`.
- Notice approve: notice approve with no usable To (and `no_to_action = pause_airport`) → 409 `not_mailable`; with `use_cc` and
  a usable CC → 202.
- Restore reason: airport restore with a 256-character reason → 422; 255 → 200 and `pause_reason` equals it.
- Override lockVersion: permission override change with a stale or wrong `lockVersion` (number when no row, `null` when a row
  exists) → 409 `stale`, nothing written.
- V1: with `bank_validation.provider = none`, a valid IFSC lookup leaves a `manual` `pending` validation; §12.6
  completes that row.
- Import cancel writes one `excel_import` change set (`status` → `cancelled`); job run with a body key → 422.

**v2.2 rules (each its own test):**
- B9: a 4xx at `RCPT TO` requeues with the same form token, reply token and Message-ID (the link and `+onb-` address
  rendered on attempt 2 equal attempt 1); a timeout during `data` → `unknown`, not retried, run stopped; a `554` reply
  to the data → `failed`; requeue of an `unknown` email keeps tokens and Message-ID; a reply to the first copy still
  matches by token and by In-Reply-To; the mailer makes one attempt and sends the given Message-ID.
- B10: a fresh folder state reads only the last 30 days (`UID SEARCH SINCE`), never `UID 1:*`; a changed UIDVALIDITY
  re-reads 30 days without duplicates; a message without `From` and one with a 300-character `From` are stored; a
  message that fails to parse is logged as `inbox_message_failed`, skipped, and the next message is stored;
  `has_work` is true on a fresh install; an upper-case `+onb-` token matches; B33: a message with `From: a@[`
  (the email library raises `AttributeError`) is skipped the same way and the message after it is stored; a FETCH
  `NO` for one message skips it; an `OSError` still stops the folder without advancing.
- B11: two concurrent `POST /airports/{id}/cycles` → one 202 and one 409 `cycle_open`; two concurrent send-reminder
  calls → one reminder; a scheduler run where one airport raises still processes the others (`airportsFailed` = 1);
  an `IntegrityError` 1062 on `uq_onboarding_recipients_live_email` → 409 `recipient_exists`, on an unmapped key →
  409 `conflict`; a provider validation is `pending` with `cost_inr` committed before `verify` is called; an older
  validation finishing after a newer one does not change the account; the AI call row survives a failure later in the
  same reply.
- B12: a confirmation with 10 GHA contacts of 200-character Devanagari names records per-field rows, all within 1024
  bytes, none truncated; `bank_status.*` history is visible without `bank.reveal`; history masking per the §4.8 table
  (`excel_description` → `••••`); restoring `deleted_at` → 409 `not_restorable`; restoring a truncated value → 409
  `not_restorable`; reveal returns `truncated: true`.
- B13: a reply with only bank details (current set exists) → the new set has the other answers, contacts and accounts
  of the current set with `source = "carried"`; confirming it keeps them; a reply answering a question with "none
  available" is not overwritten by carried contacts; B33: a `2.3` reply with only SATCO contacts carries no ATC
  contacts, a `3.1` reply listing GHAs (current set: none available) carries no `gha_none_available`, a `1.3` reply
  "Yes" without a phone carries no phones.
- B14: same HMAC but another holder name → no carry-over, a normal check is queued.
- B16: 422 bodies and logs contain no submitted email address; `EmailAddress` refuses a non-ASCII address and one of
  255 characters with the fixed message.
- B17: airport delete with an `answer_received` cycle → set rejected via the helper (attachments `delete_after` set),
  cycle `cancelled`; its queued validation ends `error`/`withdrawn` without a call; rejecting one of two pending sets
  of a cycle keeps the cycle `answer_received`; a cycle whose only request `failed` is cancelled after
  `reminders.interval_days` and a new request follows after `mailing.no_response_retry_days`; a scheduler reminder
  has `sequence_in_cycle` 2; `use_cc` airport with a usable CC → `mailingState` not `no_recipient`, no
  `no_to_recipient` blocker; retention keeps a reply body while its set is `needs_review`; AI masking replaces
  `1234 5678 9012 3456`, `AB12CD3456` and a 7-digit number.

**v2.2.1 rules (B19, each its own test):**
- A route whose commit fails with a duplicate key returns 409 `conflict`, and one whose commit raises another error
  returns 500 `internal_error` — never 200.
- Import apply that fails returns 200 with status `failed`, and the `failed` status is committed.
- A request that gets no database connection within `pool_timeout` returns 503 `busy`.

**v2.3 rules (B20, each its own test):**
- Parser: a `4.1` block with two holder names gives two `bank_aai_ans` accounts, each with its own fields; a second
  `account number` line without a new holder starts a new account; a second `billing email` line stays on the account
  (first kept, `low`); an account with only a bank name or billing email is dropped with a warning; a five-field line
  with two billing emails gives one account; a fourth `4.1` account is dropped with a warning.
- Parser: `AOCC: ops@x.in, duty@x.in, 044 1234 5678` gives two `aocc` contacts (the phone on the first) and `aocc`
  `field_meta` `low`; `1.2` with three emails gives three `slot_request` contacts.
- Carry-over: current set with two `bank_aai_ans` accounts, reply with one → the new set has one; reply without `4.1`
  → both copied with source `carried`.
- PATCH with `removeBankAccountIds` → the account has `removed_at`, its validations stay, it is absent from the
  response, confirm, notices and exports, and its position can be filled in the same call; an id of another set → 422.
  Admin edit with `removeBankAccountIds` → that account is not copied.
- A `queued` validation of a removed account ends `error` / `account_removed` without a provider call; the month's
  bank spend still counts an earlier paid check of that account.
- `GET /meta`: `maxAccounts` 3, 3, 10 for 4.1–4.3, null elsewhere.

**B75 (follow-up on answers, each its own test):**
- Draft: 201 with `awaiting_approval`, no cycle, the set, `render_context` items with labels and `answerBy`, no value;
  a set that is `needs_review`, `rejected` or not the airport's current → 409 `wrong_state`; a second draft → 409
  `followup_pending`; an unknown question, a position on a non-bank question or past `max_accounts`, a duplicate item →
  422; missing company details → 409; `template.active = zoho` without a link → 409 `zoho_form_url_missing`.
- Approve → `queued`, 202; a deleted / not contactable airport or no usable address → 409 `not_mailable`; discard needs
  a reason; approve / discard of another kind → 404.
- Sender: To = the submitter, CC = the airport's To recipients without it; a submitter who is a do-not-contact
  recipient, an address that is no recipient or no submitter → the request's addresses; rendered with the problems, the right
  link per `answerBy`, never a value.
- A Zoho entry whose `ref` is a follow-up's reply token creates an answer set with `email_id` = the follow-up.
- `0005` downgrade refuses while an `answers_followup` email exists.

**End-to-end (one test per milestone demo, §27).**

---

## 26. Onboarding module (React, `Frontend/` of the Node repo — with the Node team's agreement; B43)

Supersedes the MS10 sample pages. In the existing React app, behind the existing login:

- `src/pyservices/client.ts` (unchanged from MS10): axios instance with `baseURL = import.meta.env.VITE_PYSERVICES_URL`,
  the same in-memory access token as the Node client, **sharing its refresh queue** through `refreshAccessToken()` of
  `src/service/axios.ts` (on 401 `expired token`: one refresh, retry once).
- **Module** `src/modules/onboarding/`: `OnboardingApp.tsx` (its own header and menu, nested routes under
  `/onboarding/*`), `pages/`, `components/`, `types.ts`, `format.ts`. `Page.tsx` renders `/onboarding/*` without the
  permit sidebar, header and footer. The MS10 files under `src/pages/pyservices/` move here.
- **Entry**: the existing SimplyFly sidebar item "Onboarding" opens `/onboarding` in a new tab
  (`window.open(…, "_blank", "noopener")`); shown only when `GET /onboarding/my-permissions` includes `view` (hidden on
  any error). The new tab gets its token through the refresh cookie on load. Opening the module directly after login is
  a later option.
- **Guard**: `OnboardingApp` loads `/me` and `/onboarding/my-permissions`; without `view` (or on 403) it shows a "no
  access" page with a link back to SimplyFly.
- **Pages**: Dashboard (§6); Airports list + detail (§7–§9: pause / resume, send reminder); Review queue + answer set
  detail (§11: comparison, confirm with mismatch acknowledgements, reject); **Access** (§16, menu item and route only
  for `role = "superadmin"`):
  - Superadmins: from `GET /admins` (`nodeRole`, `superadminConfirmed`) and `GET /superadmins` — *waiting* (Node
    superadmin, not confirmed: Confirm with a reason), *confirmed* (Revoke with a reason; 409 `last_superadmin` shown),
    *flagged* (confirmed but no longer a Node superadmin).
  - Admins (Node `admin`): an "Onboarding access" switch (= `view`) and the other permissions of the catalogue
    (`GET /permissions/catalog` labels, `GET/PATCH /admins/{userId}/permissions` with `lockVersion`, a reason;
    `allowed: null` = back to the default; the source shown).
- **Operations pages (B45, MS13)** — menu items from `GET /my-permissions` (kept by `OnboardingApp`); every page shows
  403 / 409 / 413 / 422 bodies as messages:
  - **Import** (§19; `import.upload`): upload `.xlsx` (multipart field `file`, ≤ 5 MiB); the import (counts, warnings,
    `error` of a `failed` import); rows by sheet and action with their diffs and `rawValues._warnings`; per-field
    decisions of `conflict` rows and the `operator_type` choice (§19.3), decide-all, rebuild preview; apply (reason,
    `startMailing` off by default, `lockVersion`; 409 `data_changed` → rebuild) and cancel (reason); the list of
    imports; the uploaded file as a download.
  - **Settings** (§17; a confirmed superadmin, or `mailing.toggle` / `mailing_settings.edit` / `ai_settings.edit`): the
    visible keys grouped by `group`, one control per `type` of `GET /settings/options`, changed keys sent in one
    `PATCH` with a reason (`value` or `reset`, each key's `lockVersion`); 422 `invalid_settings` details per key.
  - **Replies** (§14; `view`): list (default `unmatched,ambiguous`), detail, the text body (`answers.review`), assign to
    an airport (and optionally one of its emails) / ignore / reprocess (`replies.match`, reason, `lockVersion`); the
    `confirmed_answer_set_stays` warning shown; `GET /inbox` status.
  - **Bank notices** (§12.7–§12.9; `view`): list (default `awaiting_approval`), the §10.3 preview (HTML, "Text" toggle), approve
    (`lockVersion`, 202) / discard (reason ≤ 500, `lockVersion`) with `bank_notices.approve`.
  - Reply bodies (§14) only as text, never rendered HTML: outsiders write them. Previews of emails we render from our
    own templates (§10.3, emails and bank notices) are shown as rendered HTML (B72): fetched with the default
    `format=html` through the authenticated client and shown in an `<iframe sandbox="">` via `srcdoc` (no sandbox
    tokens: no scripts, forms, popups, top navigation or same-origin access). The response's CSP header does not apply
    to `srcdoc`, so the Frontend puts `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src
    data: https:; style-src 'unsafe-inline'">` (§10.3's policy without `sandbox`, which a meta tag cannot set and the
    attribute covers) first in `<head>`, after the doctype. The form URL and reply address stay `••••` placeholders. A
    "Text" toggle shows `format=text`. Emails, history and restore, exports, usage, files and jobs have no screen yet.
- **Airport editing (B46, MS14)** — on the airport detail page, buttons by permission:
  - **Edit airport** (§7.5; `airports.edit`): name, operator name, operator type, ATC / SATCO, state, city, IATA (only
    while empty), contactable + reason, active; only changed fields sent, with `lockVersion` and an optional reason.
  - **Recipients** (§8.2–§8.7): add (`airports.edit`; `mailRole` only with `airport_mailing.edit`; the
    `email_used_by_other_airport` warning shown), edit name / designation / phone (`airports.edit`; the email cannot
    change), mail role, do not contact, clear bounce (`airport_mailing.edit`), delete (`records.delete`).
  - **Mailing** (§9.2; `airport_mailing.edit`): automatic mailing on / off and the interval override.
- **History (B47, MS15)** — read-only, `history.view` (menu item, card and links hidden without it):
  - airport detail page: a History card with `GET /airports/{id}/timeline` (paged, newest first);
  - History page: `GET /history` with filters (source, actor type, date range, airport; `module=core` only for
    `role = "superadmin"`);
  - a change set opens `GET /change-sets/{id}`: each field change with old → new as returned (masked values stay
    masked). No restore, no reveal.
- **Emails and exports (B49, MS17)**:
  - **Emails** page (§10.1, `view`): filters status, kind, triggeredBy, hasBounces, sent date range, airport
    (`?airportId=` in the URL presets it; a link from the airport page); detail (§10.2) with addresses, bounces,
    `lastError`, and the preview (§10.3, sandboxed HTML with a "Text" toggle; B72); **Requeue** (§10.5, `unknown` / `failed`) and **Mark
    sent** (§10.4, `unknown`) with `airport_mailing.edit`, a reason and `lockVersion`.
  - **Exports** (§20.1, `data.export`): an Export button (CSV / XLSX) on the Airports, Emails and History lists sending
    their current filters (History also needs `history.view`); an Exports page for `answers` and `recipients`
    (`deleted=include` only with `records.delete`).
  - **Bank export** (§20.2, `role = "superadmin"`): all live airports or chosen ones, a reason; the file is saved and
    `X-Export-Password` shown once in a modal (copy button) — never stored, logged or put in a URL.
- **Airports and cycles (B50, MS18)**:
  - **Add airport** (§7.4, `airports.edit`, button on the Airports list): the airport fields only (no `recipients`,
    no `mailing`), then the new airport's page; 409 `icao_exists` / `iata_exists` shown, 409 `airport_deleted` with a
    link to that deleted airport.
  - **Delete** (§7.6) and **Restore** (§7.7) on the airport page (`records.delete`, reason, `lockVersion`); a deleted
    airport's page shows a "Deleted" banner and no other write button. The Airports list has a "Deleted" view
    (`deleted=only`, `records.delete`).
  - **Cycles card**: "Start cycle now" (§9.6, `airport_mailing.edit`, reason, 202), "Cancel" on an `awaiting_answer`
    cycle (§9.7, reason, the cycle's `lockVersion`), and a cycle row expands to its emails (`GET /cycles/{id}`) linking
    to the email page.
- **AI usage (B52, MS19)**: menu item and route `/onboarding/ai-usage` only with `ai_spend.view`. A month picker
  (default the current month, `month=YYYY-MM`); the month's summary from `GET /ai/usage` (provider and model, calls,
  succeeded, errors, skipped for budget, tokens, estimated cost in USD and ₹, budget and budget left, by day, by model);
  the month's calls from `GET /ai/calls` (filter by status; newest first; a link to the related record). Never content.
- **Follow-ups (B75)**: on the answer-set page of the airport's current confirmed set, with `answers.review`, "Ask the airport" opens a form listing the
  questions (low-confidence ones pre-ticked; a bank question with an account picker), a problem per question and a
  note; it drafts the follow-up (§11.10). A Follow-ups card lists the set's follow-ups (§11.11) with status; a
  draft shows its preview (§10.3) and recipients, with Approve (§11.12) and Discard (§11.13, reason).
- Times with `Intl.DateTimeFormat('en-IN', {timeZone: 'Asia/Kolkata'})`. Bank values masked; with `bank.reveal`
  an eye button per value on the answer-set page reveals it (§12.2); a second click, `hideAfterSeconds` (silently,
  no countdown) or leaving the page masks it again (B53). Each reveal is recorded by the server (`viewed`).
- This change goes to the Node team's repository only with their agreement (their code; we do not merge it ourselves).
---

## 27. Milestones

Each milestone = one build prompt; done when its tests and its demo pass.

| # | Builds | Sections | Demo (automated end-to-end test + manual check) |
|---|---|---|---|
| MS1 | Middleware, errors, auth, `/health`, `/me`, `/my-permissions`, `/meta` | §2–§5 | A stand-in Node admin token gets `/me`; an expired token gets the exact 401 body |
| MS2 | Airports, recipients, mailing (no sending), history writes, timeline read | §7–§9 (minus queueing), §15.1–§15.3 | Add an airport with recipients, pause it, see the timeline |
| MS3 | Excel import | §19 | The real master Excel (209 rows) previews with the rows of `VOKN`, `VEPU`, `VOHS`, `VIKG` (duplicates) and `VAHJR`, `VEKQI` (invalid) skipped and the rest `add`; apply with `startMailing=false`; airports missing from a later file stay untouched |
| MS4 | Worker, scheduler, sender, emails group, jobs endpoints, queueing in §9 | §9.6–§9.8, §10, §22, §23.1–§23.3, §24 | First emails land in the file mailbox; limits and window hold; a stuck email becomes `unknown` |
| MS5 | Inbox reader, matching, bounces, rules parser, files, replies, validation chain on arrival (rows stay `queued` until MS7) | §13, §14, §23.4, §23.5 (no AI), §23.7 step 1 | A reply `.eml` fixture becomes an answer set |
| MS6 | Review, dashboard | §6, §11 | Confirm a set; next revalidation scheduled 60 days later (B77) |
| MS7 | Bank | §12, §23.7 | A name mismatch blocks confirm until acknowledged; a notice awaits approval |
| MS8 | History restore and reveals, permissions, superadmins, settings | §15.4–§15.6, §16, §17 | Restore a field; grant `bank.reveal`; change a setting |
| MS9 | AI fallback, usage, exports, public form, retention, re-encryption | §18, §20, §21, §23.6, §23.8, §23.9 | Full bank export opens only with the shown password |
| MS10 | Sample admin view | §26 | Review an answer set in the browser |
| MS11 | Onboarding module (Frontend) | §26 | Open the module from the sidebar in a new tab; Access page |
| MS12 | Access gate | §3.2, §5.3, §6.1 | An admin without `view` gets 403; granting it opens the module |
| MS13 | Operations pages (Frontend) | §26 (B45) | Seed from the master Excel in the browser; change a setting; match a reply; approve a notice |
| MS14 | Airport editing (Frontend) | §26 (B46) | Change an operator type; make a not-contactable airport contactable with a new APD and switch its mailing on |
| MS15 | History (Frontend) | §26 (B47) | See an airport's changes with old → new values; filter all history |
| MS17 | Emails and exports (Frontend) | §26 (B49) | Find a failed email and requeue it; export the airports list; a superadmin downloads the bank export and opens it with the shown password |
| MS18 | Airports and cycles (Frontend) | §26 (B50) | Add an airport, delete it and restore it; start a cycle (409 `mailing_disabled` while mailing is off) |
| MS19a | AI defaults (PyServices) | DB §11 (B51) | Without `ai.*` rows, `GET /ai/usage` reports `openai` / `gpt-4o-mini` |
| MS19 | AI usage (Frontend) | §26 (B52) | Open AI usage, pick a month, see the calls of a reply parsed with AI |

## 28. Go-live checklist

1. All milestones MS1–MS9 done, all tests green.
2. Node team fixed `POST /admin/create` (O11) and confirmed no admin lives in `UserAccounts` (O14).
3. Production MySQL **8.4 LTS** (B15), trigger rights; migrations applied by the migrator user; app user has DML only.
   If MySQL is not on the PyServices VM: TLS to MySQL (`ssl` connect args with the server CA) and a pinned pool size
   (`pool_size` / `max_overflow`, agreed with Node's share of `max_connections`; 10 + 10 per process until then,
   DB §10.1) — O17.
   Before the first migration: as the migrator, create and drop a test trigger on the target. A migration that stops
   part-way leaves tables without a version row (recovery: DB §16, `README.md` "Database (MySQL)", B19).
4. HTTPS, nginx route `/api/v1/` to PyServices, `client_max_body_size 6m`, `limit_req` on `/api/v1/onboarding/public/`
   and `/api/v1/onboarding/webhooks/`, nginx access-log format masks `/public/forms/<token>` and `/f/<token>` (B115: `/f/` is routed to PyServices too); uvicorn runs with
   `--proxy-headers --forwarded-allow-ips=127.0.0.1` so `request.client.host` is the real client IP (used for
   `Actor.ip` when `privacy.record_ip` is on).
   - Transport (A29, §3.7): TLS 1.2+ only; HTTP → HTTPS `301`; `Strict-Transport-Security: max-age=31536000`;
     uvicorn bound to `127.0.0.1` only (nginx → uvicorn over localhost).
   - nginx routes exactly `/api/v1/` (never `/api/`); Node adds no routes under `/api/v1/` (P3).
   - nginx access-log format for `/api/v1/` logs `$uri` (no query string — `GET /replies?from=`, `GET /admins?q=`
     carry email addresses) with the form-token path masked; app logs use route templates (P11).
   - `ENVIRONMENT` is not `development` in production: no Swagger at `/api/v1/docs`, no dev routes (P6).
5. Keys generated and stored in two places; backup policy agreed (O2).
   - S3 (H5): PyServices has its **own IAM user (or instance role)** limited to `S3_BUCKET` / `S3_PREFIX` (`pyservices/`),
     never Node's credentials; bucket objects use S3 server-side encryption (SSE-S3, `ServerSideEncryption="AES256"`)
     on top of the application encryption.
   - `privacy.record_ip` stays `false` until legal/compliance (DPDP Act 2023) approval (S7).
   - Gmail app password only in `.env` (`SMTP_PASSWORD`), never in logs or the repository (E1).
6. First superadmin confirmed with the CLI; admin permissions reviewed.
7. Airports imported; recipients checked; `bank_notice` and `answers_followup` (B75) wording approved; `mailing.enabled` switched on by a superadmin.
8. The client confirmed (or knowingly accepted) the scheduling rules (O5).
9. Real company details in `ONBOARDING_*` (the e2e test used samples); `IFSC_DATA_FILE` set (O9) — without it every IFSC check ends `error` / `ifsc_lookup_unavailable`; `inbox.check_interval_minutes` chosen on purpose (default 60); `OPENAI_API_KEY` set (B51); O18 and O19 settled.

## 29. Open questions (do not block building)

| # | Open item | For now, build |
|---|---|---|
| O1 | Production database names, MySQL version, trigger rights | As DB §5 (`pyservices`, `pyservices_migrator`, `pyservices_app`); MySQL 8.4 LTS target (B15) — test container `mysql:8.4`, a local 8.0 accepted for development |
| O2 | Backup policy | Nothing in code; go-live checklist item 5 |
| O3 | Review target time | Nothing (dashboard shows `oldestSubmittedAt`) |
| O4 | Inbound webhook | IMAP polling only (§23.4); `received_via` always `imap`; no webhook endpoint |
| O5 | Client confirmation of scheduling rules | All rules as settings with the DB §11 defaults (incl. 60-day restart) |
| O6 | Login approach | Node token verification exactly as §3.2 |
| O7 | Duplicate / invalid ICAO rows in the Excel | Skip them (§19.2, §19.5 expected result) |
| O8 | Bank provider | `ManualVerifier` (active while `bank_validation.provider = none`) + `FakeVerifier` (development/tests) + `IfscLookup`; no real provider adapter |
| O9 | IFSC data source | `CsvIfscLookup` reading `IFSC_DATA_FILE` (format §23.7); `NullIfscLookup` when unset |
| O10 | Erasure vs permanent history | Nothing beyond S9: staff personal data in history only as sensitive values (`core_field_change_secrets`), none in immutable columns (B3) |
| O11 | Node `POST /admin/create` fix | N6 backstop (confirmed superadmins, §3.2); go-live blocker in §28 |
| O12 | Office 365 mailbox | Gmail SMTP + Gmail IMAP (§2 "Mail", §23.4) behind the `Mailer` / IMAP wrapper interfaces |
| O13 | Domain layout | Same-origin default; CORS only when `FRONTEND_URL` is another origin (§3.7) |
| O14 | `UserAccounts` check with the Node team | Read only `Admins` (§3.2); never `UserAccounts` |
| O15 | Production admin screens | Only the sample view (§26) |
| O16 | Admin upload of attachments | Not built (needs a new `onboarding_attachments.source` value — later migration) |
| O17 | Production MySQL location: same VM or a separate server / RDS; TLS to MySQL and connection-pool size | Local only: `make_engine` exactly as DB §10.1 (no `ssl` connect args; pool 10 + 10 per process, B19). TLS and the production pool size decided at deployment |
| O18 | Answers that are a name only (GHA, caterer, security organisation without email or phone) | Dropped as today (B20); undecided between organisation-only contacts and a low-confidence warning (decisions.md O18) |
| O19 | E2E-test to-dos: company details checked at queueing, email preview 500, History core filter | Nothing yet (decisions.md O19) |
