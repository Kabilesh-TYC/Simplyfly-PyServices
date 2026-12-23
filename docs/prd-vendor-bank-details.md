# PRD: Bank details of third-party vendors

| | |
|---|---|
| Version | 1.0 · 2026-12-23 |
| Status | Approved (user, 2026-12-23). |
| Scope | Each third-party vendor of an airport (B107) can have one bank account, entered on the vendors card. New columns (migration `0016`). |
| Decision | **B118** (`decisions.md`). |
| Supersedes | §7. Older documents are not edited; where they disagree with this one, this one wins. |

---

## 1. Goal

User (2026-12-23): the bank details of the third-party vendors must be entered too. They are handled as the airport's own:
encrypted, shown masked, shown in full one field at a time with a record of who looked. Like the vendors themselves, they
never reach the airport.

### 1.1 Not in scope

The bank check, a cancelled cheque, a billing email (the vendor has an email), more than one account per vendor, exports.

---

## 2. Data (migration `0016_vendor_bank_details`)

`onboarding_vendors` gains `account_holder_enc` and `bank_branch_enc` (`VARBINARY(1200)`), `account_number_enc` and `ifsc_enc`
(`VARBINARY(128)`) and `enc_key_id`, all `NULL` when the vendor has no bank details. `ck_ove_bank`: account holder, account
number, IFSC and key id are set together, and bank and branch only with them. No account fingerprint (`hmac`): nothing
compares vendor accounts. Downgrade refuses while a vendor has bank details.

The re-encryption job covers them (`vendorBankDetails` in its summary).

---

## 3. Rules

- Account holder, account number and IFSC are required together; bank and branch (one text) is optional. Account number and
  IFSC are cleaned and checked as the airport's (API §11.1); the texts have at most 200 characters.
- They are entered or replaced as a whole, never changed one field at a time, so a saved value is never loaded into the
  form.
- Removing the vendor removes them.

| Action | Permission |
|---|---|
| See them masked | `view` |
| Show one field in full | `bank.reveal` |
| Add, replace or remove them, or remove a vendor that has them | `airports.edit` and `bank.reveal` |
| Change the vendor's other fields | `airports.edit` |

- History: `account_holder`, `bank_branch`, `account_number` and `ifsc` of `onboarding_vendors`, encrypted as every sensitive
  value, masked on the History page.

---

## 4. API

- `GET` and `PATCH /airports/{id}/vendors`: a vendor gains `bank`: `null`, or `{ accountHolder, bankBranch, accountNumber, ifsc }`
  masked (bank and branch in full, as the airport's).
- A row of `PATCH` takes `bank`: the four values in full to add or replace, `null` to remove; left out = unchanged. 403
  `forbidden` without `bank.reveal` when a row sends `bank`, or a removed vendor has bank details. 422 without the value.
- `POST /airports/{id}/vendors/{vendorId}/reveal` `{ "field": "accountNumber" | "ifsc" | "accountHolder" }` (`bank.reveal`):
  as §12.2, one value for 30 seconds, recorded as `viewed`. It is in the bank access log as `bank_reveal`.

---

## 5. Vendors card

- **Shown:** under a vendor that has them, a line with account holder, account number, IFSC, and bank and branch, the first
  three with the eye button.
- **Form:** "Add bank details" under a vendor opens four boxes; left blank they are ignored. Saved details are shown masked
  with Replace and Remove; Remove takes effect on Save and can be undone before.
- Without `bank.reveal` the form shows no bank buttons, and a vendor with bank details cannot be removed.

---

## 6. Tests

- Add with a new vendor and to an existing one, replace, remove, left out; masked in every answer; stored encrypted.
- Refusals: each missing or malformed value, never echoed; each permission of §3; a stale version.
- Reveal: value, history, bank access log, no bank details, another airport's vendor, a deleted airport.
- History encrypted and masked; re-encryption; the airport's form shows none of it; migration up, down and refused.

---

## 7. What this supersedes

| Document | Section | Now |
|---|---|---|
| `decisions.md` | B107 (columns, permissions and sensitive fields of a vendor) | §2, §3 |
| `prd-api.md` | §15.6 (`bank_reveal`), §23.9 (re-encryption) | §2, §4 |
