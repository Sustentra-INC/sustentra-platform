# Removed features

Every feature removed from the frontend: what a user could do before and can't now. Add a row in the
same PR as the removal, after Thanishque has confirmed it (MASTER.md, rule 1). The PR's **Removed**
section lists the same thing.

- **Date:** the day the PR merged into staging.
- **Why:** the commit's own message, unless a decision is recorded.
- **Who confirmed:** "not confirmed" when nobody is on record.

The first rows come from section 2 of the 6 Dec feature-loss report (the "#" there). PR numbers
and dates were checked against staging's merge history on `fc5f4915`.

| Date | PR | Commit | What | Why | Who confirmed |
|---|---|---|---|---|---|
| 2026-12-04 | #486 | `2254c365` | Closing a request no longer records what answered it (link) or a note: Close is one click with no body (`frontend/features/s1/api/requests.ts:162-165`). The backend still takes `link` and `note` (per audit 6 Dec, not re-checked). Report row 1. | Commit: "S-18a: close request in one click" | not confirmed |
| 2026-12-04 | #486 | `700a8331` | The examination note on Verification, replaced by Notes. Notes typed in a window of about 27 hours on 3–4 Dec were hidden (per audit 6 Dec, not re-checked). **BACKEND-ONLY:** nothing for the frontend. The backend fix is B-2, merged to staging in #518 (`b726ce7a`, migration 0057). Do not build the read-only earlier notes list. Report row 2. | Commit: "S-17b: Notes replace the examination note on Verification" | not confirmed |
| 2026-11-30 | #402 | `eb41bfc5` | Picking which draft requests go out together (the checkboxes): now "Send all N" or one at a time. Report row 3. | Commit: "W-04: requests page structure" | not confirmed |
| 2026-12-02 | #428 | `ea056321` | The Activity log's Sign-offs tab, hidden behind `SHOW_ACTIVITY_SIGNOFF_TAB = false` (`frontend/features/s1/constants/features.ts:25`, used at `api/activity.ts:73`). The flag's comment says the feed writes no sign-off events; the contract now lists `signoff_signed` and `signoff_cancelled` in the feed (`docs/api-contracts/activity-log.md:61`). Report row 4. | Commit: "S-11: everyone filter and empty tabs" | not confirmed |
| 2026-11-30 / 2026-12-02 | #402 / #428 | not given | When `GET /requests/tree` fails, the Requests page shows nothing; before, it listed the requests the app already held (per audit 6 Dec, not re-checked). Report row 5. | not recorded | not confirmed |
| 2026-12-04 | #488 | `12b57bc8` | "Raise follow-up", replaced by "Reopen". The backend still supports a follow-up linked to the old request (per audit 6 Dec, not re-checked). Report row 6. | Commit: "S-18b: reopen a closed request" | not confirmed |
| 2026-11-30 | #401 | `5faac8e5` | Typing the reporting period: it is set with the calendar picker only, and its presets are off (`showPresets = false`, `frontend/features/s1/components/DateRangePicker.tsx:119`). Report row 7. | Commit: "MVP-269: shared DateRangePicker for reporting period" | not confirmed |
| 2026-11-30 | #401 | `39d73dc9` | The engagement team's Login column (per audit 6 Dec, not re-checked). Report row 8. | Commit: "UI: setup client contact and engagement team" | not confirmed |
| 2026-11-30 | #402 | `eb41bfc5` | The "N values waiting for review" banner on Requests. The Dashboard still opens the first waiting value. Report row 9. | Commit: "W-04: requests page structure" | not confirmed |
| 2026-11-30 | #402 | `e0ce039e` | Coverage checks, hidden everywhere behind `SHOW_COVERAGE = false` (`frontend/features/s1/constants/features.ts:8`): in Requests, the Dashboard rows, the Output basis line and the assistant. Turning them back on is that one switch. | "Hidden until they can be built properly" (`constants/features.ts:4-6`) | Claire, 27 Nov (cited in the code at `constants/features.ts:5` and in the report). Thanishque to confirm. |
| not merged yet (haul 2, 7 Dec 2026) | haul 2 PR | M3 commit on `feat/haul-2` | The drawn page that stood in for a document in Extraction review (document type, value, "Prepared for Cascade Provisions", a highlight box), its "page x of n" pager and the line "Opened at the page, value highlighted." It showed for a value whose file has no page view (an unusual format, or a document missing from the list). Now: "This file has no page view. Download it to check the value." and the snippet. | It was not the uploaded file (realness audit M3) | Thanishque: the 6 Dec report, section 9, M3 ("Show an honest empty state instead") |
| not merged yet (haul 2, 7 Dec 2026) | haul 2 PR | item 11 commit on `feat/haul-2` | "New fuel" inside a category that is not in scope for the engagement (a locked category) in Supporting documents. It is still offered in every other category. | The category is locked; an edit there is refused by the server (requirements test R107) | Thanishque: the 6 Dec report, section 11, small fixes ("Hide it") |
