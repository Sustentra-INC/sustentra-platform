# Frontend master file

Read this before any frontend work. Update it in the same PR as every change. If this file and the
code disagree, fix this file first.

Set up on 6 Dec 2026 from Thanishque's feature-loss report (`notes/frontend-feature-loss-report-6dec-frontend-only.md`,
git-ignored) and its sources. Code references are to staging `fc5f4915`, except rows marked "branch `feat/haul-1`"
(haul 1, 7 Dec 2026), whose references are to that branch.

**Accuracy:**
- A `file:line` reference was checked in the code on `fc5f4915`.
- "(per audit 6 Dec, not re-checked)" means it comes from the 6 Dec notes and was not checked again.

**Files:**
- [KEY_FEATURES.md](KEY_FEATURES.md): features that must not disappear, each with its test.
- [DEMO_ONLY.md](DEMO_ONLY.md): what works only in the demo, and what it needs for real data.
- [REMOVED.md](REMOVED.md): every removal, with who confirmed it.

## 1. Rules

1. **Check with Thanishque before adding or removing a feature** (report 8.1).
   - **What counts:** anything a user can see or do: buttons, menu items, columns, filters, panels, chips, highlights, links between screens, and things that work only in the demo.
   - **How:** send him a short note: what, where, why. He checks with Claire and Vivian where needed.
   - **If they agree, or ask for it to go:** list it in the PR's **Removed** section and in REMOVED.md, then remove it.
   - **Restyling is fine on its own.** A restyle that drops what something does is a removal: send the note first.
2. **Vivian's guardrails (6 Dec):**
   - **Build only what the ticket says.** No extra features, states, fields or settings.
   - **No new user-facing text unless the ticket gives the exact words.** Server sentences (halt_reason, error details, labels) are shown as sent, never rewritten.
   - **Nothing that reads as AI-made:** no explainer sentences, no AI narration, no status chatter, no spend lines, no obvious tooltips, no emoji, no decorative icons.
   - **No new visual patterns:** shared parts and existing tokens only (`docs/design_standard.md`).
   - **Never guess a field.**
3. **Naming:** every user-facing mention of the AI says "Sustentra's AI", never a model or vendor name.
4. **Every frontend PR body** has an **Added** and a **Removed** section (`.github/pull_request_template.md`). CI checks both are there.
5. **KEY_FEATURES tests must pass.** CI runs `frontend/scripts/check-key-features.mjs` on every PR that touches `frontend/**`.

## 2. Pointers

- **API contracts:** `docs/api-contracts/`. Read `flows.md`, `screens.md` and `frontend-integration.md` first, then the per-area files. `docs/api-contracts/changelog.md` says what is live.
- **Design:** `docs/design_standard.md`; tokens in `frontend/features/s1/styles/sustentra-tokens.css`.
- **The app shell:** `frontend/features/s1/pages/S1WorkpaperApp.tsx`.
  - It picks the screen by view name (`:2147-2560`).
  - It sets the data mode at `:237`: `fixture` is the demo, `backend` is staging and production.
- **Paths below** are under `frontend/features/s1/` unless they start with `app/` or `frontend/`.

| Screen (sidebar name, view) | Main files |
|---|---|
| Dashboard (`dashboard`) | `components/BackendDashboard.tsx`, `components/DashboardScreen.tsx`, `api/dashboard.ts` |
| Engagement setup (`setup`) | `components/SetupScreen.tsx`, `SetupVehicleGroups.tsx`, `TeamMemberPicker.tsx`, `DateRangePicker.tsx` |
| Upload (dialog) | `components/UploadDialog.tsx`, `components/BatchProgress.tsx` |
| Supporting documents (`evidence`) | `components/EvidenceWorkspace.tsx`, `components/EvidenceTree.tsx`, `adapters/evidenceAdapter.ts` |
| Data point review (`schedule`) | `components/SupportingSchedule.tsx` |
| Extraction review and page view (`extraction`) | `components/ExtractionReview.tsx`, `BackendPageView.tsx`, `DocumentContentView.tsx`, `SummaryDocumentReview.tsx` |
| Methodology review (`methodology`) | `components/BackendMethodologyReview.tsx` |
| Verification (`results`) | `components/BackendVerificationResults.tsx`, `VerificationResults.tsx`, `CalculationPanels.tsx`, `RecalculationInputs.tsx`, `QualityChecksPanel.tsx`, `components/calc-trace/` |
| Findings and conclusions (`output`) | `components/BackendOutputScreen.tsx`, `components/OutputScreen.tsx` |
| Requests (`requests`) | `components/EvidenceRequests.tsx`, `requests/`, `api/requests.ts`, `api/requestThreads.ts` |
| Activity log (drawer) | `components/ActivityDrawer.tsx`, `api/activity.ts` |
| Search, Ask Sustentra, sidebar | `components/SearchPanel.tsx`, `utils/searchIndex.ts`, `components/AssistantWidget.tsx`, `components/S1Chrome.tsx` |
| Notes and sign-off (several screens) | `components/Notes.tsx`, `components/SignOff.tsx` |
| Glossary (`glossary`) | `components/GlossaryPage.tsx` |
| Sign-in | `app/org/[slug]/login/`, `app/provider-admin/login/`; the demo's: `components/DemoSignIn.tsx` |
| Feature switches | `constants/features.ts` |

## 3. Status

### Screens

| Screen | What it does | Key features |
|---|---|---|
| Dashboard | Where the engagement stands, and what needs attention first | KEY_FEATURES, Dashboard |
| Engagement setup | Reporting period, client, team, facilities, vehicle groups, in-scope data points | KEY_FEATURES, Engagement setup |
| Upload | Adds documents; they are read automatically on staging | KEY_FEATURES, Supporting documents and Upload |
| Supporting documents | The evidence tree by block, scope, category and line; the documents list; move, withdraw, set aside | KEY_FEATURES, Supporting documents and Upload |
| Data point review | One line's schedule of accepted values | KEY_FEATURES, Data point review |
| Extraction review | The document beside its values: accept, correct, reject, request, Accept all | KEY_FEATURES, Extraction review |
| Methodology review | The engagement's methods and factors, decided row by row, with sign-off | KEY_FEATURES, Methodology review |
| Verification | Calculation lines, examinations, findings, recalculation inputs, sign-off | KEY_FEATURES, Verification |
| Findings and conclusions | Totals, findings and the workpaper download | KEY_FEATURES, Findings and conclusions |
| Requests | Requests to the client: draft, send, close, reopen, replies and files | KEY_FEATURES, Requests |
| Activity log | Who did what, filtered and exported | KEY_FEATURES, Activity log |

### Open items

**Tags:**
- **FRONTEND-ONLY:** frontend work only.
- **BOTH:** the frontend part waits on a backend ticket.
- **BACKEND-ONLY:** nothing for the frontend.

**Status:**
- "open": not started.
- "blocked": waits on the named ticket or person.
- "backend live": the backend part is in `docs/api-contracts/changelog.md` on `fc5f4915`.

Nothing here is approved to build. Thanishque decides, and this PR starts no fix.

**After this PR merges, the order is** (report, START HERE step 4):
1. the engagement switcher (section 9);
2. section 2;
3. sections 9 and 4.

**Section 1: the highlighter and highlights**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 1.1 | Highlighter / "+ Add a value" on real data: draw a box on the page, pick a cell or a line, save it, show cards for values added by hand | BOTH (B-1) | blocked: B-1 not live | Gate `S1WorkpaperApp.tsx:2441`; button `ExtractionReview.tsx:922-926` |
| 1.2 | Page zoom and a larger page (the highlight boxes are about 7 px tall) | FRONTEND-ONLY | open | Size per audit 6 Dec, not re-checked |

**Section 2: lost since 29 Nov (also in REMOVED.md)**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 2.1 | Close a request with a link and a note again | FRONTEND-ONLY | done (branch `feat/haul-1`): "Close request" opens the Close request dialog again (wording from before `2254c365`); the link and note go with `POST .../resolve` (`docs/api-contracts/requests.md:148`). The row still reads Closed at once and "Status changed." shows once the server agrees. | `components/EvidenceRequests.tsx:1956` (`CloseRequestDialog`), `:579` (`closeRequest`), `api/requests.ts:164` (`resolveRequest`). Test: `tests/requestThreads.test.tsx` |
| 2.2 | Examination notes from the window of about 27 hours on 3–4 Dec | BACKEND-ONLY (B-2) | nothing for the frontend; B-2 merged in #518 (`b726ce7a`); no changelog entry | Decision 6 below |
| 2.3 | Pick which draft requests go out together | FRONTEND-ONLY | done (branch `feat/haul-1`): each not-yet-sent row has a checkbox ("Select <name>", as before `eb41bfc5`). With some ticked the button reads "Send (N)" (the old label) and sends those; with none ticked it is "Send N not yet sent", as today. No "Select all" box: the button with none ticked does that. | `components/EvidenceRequests.tsx:676` (`pickedToSend`), `:1264` (button); CSS `styles/s1-workpaper.css` (`.s1-reqtree-label > .s1-checkbox`). Test: `tests/requestScreensServer.test.tsx` |
| 2.4 | Show the Activity log Sign-offs tab | FRONTEND-ONLY | done (branch `feat/haul-1`): the tab shows, in the demo and on staging; the flag `SHOW_ACTIVITY_SIGNOFF_TAB` is deleted. | `api/activity.ts:72`; the feed lists sign-off events (`docs/api-contracts/activity-log.md:61`). Test: `tests/activityDrawer.test.tsx` |
| 2.5 | Requests page: list the held requests when `GET /requests/tree` fails | FRONTEND-ONLY | done (branch `feat/haul-1`): under the "Couldn't load Requests" banner, a sub-tab with no tree lists the requests the app holds, with no folders; each row's status comes from the request's own state. | `components/EvidenceRequests.tsx:290` (`treeFailed`), `:644` (`heldOnly`). Test: `tests/requestsPage.test.tsx` |
| 2.6 | "Raise follow-up" next to Reopen, if Claire wants both. The server's refusal sentences (B-3) are live and shown as sent. | BOTH (B-3) | blocked: Claire; B-3 backend live | per audit 6 Dec, not re-checked |
| 2.7 | Type the reporting period, or turn the presets on | FRONTEND-ONLY | needs a decision (haul 1, skipped): how it is typed. Before `5faac8e5` it was two date boxes. The shared picker has no typed field, and its presets are an empty placeholder marked "pending Vivian approval" (`DateRangePicker.tsx:455-459`). Choices: two date boxes inside the picker's panel; the old two date boxes back beside or instead of the picker; or presets (which ones). | `DateRangePicker.tsx:119` (`showPresets = false`) |
| 2.8 | Engagement team Login column (the API takes `email`) | FRONTEND-ONLY | done (branch `feat/haul-1`): each team row shows its Login again (old label and placeholder). A typed member's login can be corrected; a member picked from the company's people (has `userId`) shows it read-only. It edits `login` only, as before `6e13e140`; whether it should also send `email` needs a decision. | `components/SetupScreen.tsx:726-734`; CSS `.s1-people__row--team`. Test: `tests/setupSave.test.tsx` |
| 2.9 | "N values waiting for review" banner on Requests | FRONTEND-ONLY | done (branch `feat/haul-1`): under the page header, with the old words ("N values waiting for review", "Review now"). "Review now" is now the shared button (the old whole-card button fails `tests/uiConsistency.test.ts`). It opens the first waiting value, as the Dashboard does. | `components/EvidenceRequests.tsx:1186`; CSS `.s1-cr-review` in `styles/s1-workpaper.css`; token `--cr-review-icon-box`. Test: `tests/requestsPage.test.tsx` |
| 2.10 | Coverage checks hidden (`SHOW_COVERAGE = false`) | FRONTEND-ONLY | deliberate; Thanishque to confirm with Claire | `constants/features.ts:8` |

**Section 3: controls that look live but do nothing**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 3.1 | Sidebar "Switch engagement" does nothing. Sky hit it on 6 Dec; treat as High. | FRONTEND-ONLY | done (branch `feat/engagement-switcher`): on staging the button lists `GET /engagements` and opens the picked one in place, on its Dashboard. The demo is unchanged: the button still does nothing there. | Was `S1Chrome.tsx:296` on `fc5f4915`. Now `S1Chrome.tsx:371-396` (button and popover), `S1Chrome.tsx:254-311` (`EngagementSwitcherPopover`), `S1WorkpaperApp.tsx:2144-2166` (backend wiring). Test: `tests/engagementSwitcher.test.tsx` |
| 3.2 | "Account menu" does nothing | FRONTEND-ONLY | done (branch `feat/haul-1`): the account card opens a menu (the shared popover) with "Sign out", the same sign-out as the top bar's. Whether it should also hold Admin, Add people or Organizations (the top bar's other links) needs a decision. The card shows on staging only (the demo has no signed-in user). | `components/S1Chrome.tsx:496-503` (button), `:523-539` (menu). Test: `tests/chromeUser.test.tsx` |
| 3.3 | "Keep me signed in" is ticked and not connected. The report says remove it. | FRONTEND-ONLY | open | On the demo's sign-in only: `DemoSignIn.tsx:69-72`. Not on staging's sign-in pages. |

**Section 4: usability problems seen on staging**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 4.1 | Document page too small, no zoom (as 1.2). Word and email in their original layout is B-9, parked. | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 4.2a | "Review it in Extraction Review to include it." becomes "Open it from Supporting documents to review it." (wording given by the report) | FRONTEND-ONLY | open | `RecalculationInputs.tsx:172-173` |
| 4.2b | Each awaiting-review line opens its document; group the lines | FRONTEND-ONLY | open | `RecalculationInputs.tsx:170-174` |
| 4.2c | Move the "GWP set" line into the inputs header | FRONTEND-ONLY | open | `BackendVerificationResults.tsx:215-217` |
| 4.2d | Server sentences naming old screens | BOTH (B-4) | backend live | changelog "B-4: server sentences name Supporting documents" |
| 4.3 | Per-scope "Review" buttons on Verification (the demo has three) | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 4.4 | "Set aside" shows only when it has documents. Optional: always show it, with "None yet". | FRONTEND-ONLY | open, optional | `EvidenceTree.tsx:917-919` |
| 4.5 | Data point review hides rows still waiting on a field | FRONTEND-ONLY | open | `SupportingSchedule.tsx:136`, `isShown` at `:461-463` |
| 4.6 | The value list doesn't follow the opened document (an `.eml` opened from search) | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 4.7a | No "Blocking intake" card: the Dashboard counts only `processing_status === "failed"` | FRONTEND-ONLY | open | `api/dashboard.ts:78-79`. Ticket S-21 changes it, on local branch `feat/s-group6` (`7f2ce3f7`), not on staging. |
| 4.7b | Requests has no count badge | FRONTEND-ONLY | already there, no change (checked on `feat/haul-1`): the sidebar's Requests item shows the count of requests awaiting your review, from the tree's `statusCounts.awaiting_review` across the three sub-tabs. It shows only when the count is above 0, which is why the walk saw none. | `api/requestTree.ts:223` (`awaitingReviewCount`), `pages/S1WorkpaperApp.tsx:473-492`, `components/S1Chrome.tsx:467-471`. Test: `tests/requestsPage.test.tsx` |
| 4.8 | Ask Sustentra's data-aware suggestions work in the demo only | BOTH (B-8) | blocked: B-8 not live. The frontend-only option touches coverage: ask Thanishque. | DEMO_ONLY.md part A |
| 4.9a | "Unmapped document type" as a row label: the client knows only 5 type ids | FRONTEND-ONLY | open | `adapters/evidenceAdapter.ts:129-150` |
| 4.9b | 810 against 905 values (Findings counts in the browser) | BOTH (B-6) | blocked: B-6 not live | `BackendOutputScreen.tsx:99` |
| 4.9c | 9 against 6 Fresno documents in search: label them apart | FRONTEND-ONLY | open | `utils/searchIndex.ts:42-66`, per audit 6 Dec, not re-checked |
| 4.9d | Methodology side-by-side view clips its right column | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 4.9e | Activity log repeats "changed Setup". Frontend, optional: skip a Setup save that changes nothing. | BOTH (B-7) | frontend part done (branch `feat/haul-1`): a Setup save whose body equals the server's last answer is not sent. The server's part (one row with `count`) still waits on B-7, not live. | `api/engagements.ts:182` (`setupSaveChangesNothing`), `pages/S1WorkpaperApp.tsx:908-914`. Test: `tests/setupSaveReal.test.tsx` |
| 4.9f | `?view=verification` goes to the Dashboard: add an alias for `results` | FRONTEND-ONLY | done (branch `feat/haul-1`): `?view=verification` opens Verification (with `line`, its line). The app still writes `?view=results`. | `utils/viewHistory.ts:105`. Test: `tests/viewHistory.test.tsx` |

**Section 5: demo-only features (see DEMO_ONLY.md)**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 5.1 | Highlighter / "+ Add a value" | BOTH (B-1) | blocked: B-1 not live | as 1.1 |
| 5.2 | Reply file preview for CSV, Excel, Word and email. If B-5 is late: the browser CSV table from `/download`. | BOTH (B-5) | blocked: B-5 not live | `api/requestThreads.ts:104-110` (server preview: PDF, PNG, JPEG) |
| 5.3 | Demo Evidence layout: collapsible summary row, Supporting section, "N unassigned documents" card | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |

**Section 6: Upload "Forbidden" for a provider admin**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 6.1 | Don't offer Upload and other writes to a provider admin, or say why instead of "Forbidden". Exact words need sign-off (rule 2). | FRONTEND-ONLY | done (branch `feat/haul-1`), the second way: where a provider admin's change gets the server's 403 "Forbidden", the app says "Provider admins can view but not change client engagements" (the report's words). Upload and the other write controls are still offered. Screens with their own 403 sentence (notes, sign-offs, requests, Setup) keep it. | `api/s1Backend.ts:350-360` (`userFacingApiError`), `pages/S1WorkpaperApp.tsx:524-528`. Test: `tests/s1Backend.test.ts` |

**Section 9: things on staging that look real but aren't**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 9.H1 | Verification saves fail silently; edits before the load are never sent; a late load overwrites them | FRONTEND-ONLY | open | `VerificationResults.tsx:110` (error callback does nothing); `verification/useWorkpaperSync.ts:66`, `:98` |
| 9.H2 | "Examined by" picker: the browser sets who and when | BOTH (R-1) | blocked: R-1 not live | `verification/verificationStore.ts:64-65`, `:78` |
| 9.H3 | Output always says "EPA GHG Emission Factors Hub 2025": read `ef_sources_used` | BOTH (R-3) | backend live (R-3, R-4) | `OutputScreen.tsx:139`, `:241-242` |
| 9.H5a | "Send requests" drops the edited subject, body and recipients | BOTH (R-5) | blocked: R-5 not live | `api/requests.ts:150-159` |
| 9.H5b | "Message copied" shows even when copying fails | FRONTEND-ONLY | done (branch `feat/haul-1`): the pop-up shows only when the copy went through. A failed copy says nothing (no wording was given); the message stays in the box to copy by hand. | `components/EvidenceRequests.tsx:2129`. Test: `tests/requestScreensServer.test.tsx` |
| 9.M1 | Assistant answers from canned text | BOTH (B-8) | blocked: B-8 not live | `AssistantWidget.tsx:159-226` (`LIVE_KB`) |
| 9.M3 | A drawn page "Prepared for Cascade Provisions" stands in for a document | FRONTEND-ONLY | open | `ExtractionReview.tsx:1744` |
| 9.M4 | Output counts computed in the browser | FRONTEND-ONLY | open | `BackendOutputScreen.tsx:99` |
| 9.M5 | Statement totals computed in the browser | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 9.M6 | Evidence toasts before the save succeeds | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 9.M7 | Hardcoded `"2025-01-01"` preselects "replace document" | FRONTEND-ONLY | open | `EvidenceWorkspace.tsx:1437` |
| 9.M8 | "Scope 1, 2, and 3" setting saves but does nothing | FRONTEND-ONLY | done (branch `feat/haul-1`), per the realness audit's fix ("offer only Scope 1 & 2 until Scope 3 is built"): Setup's Data scope offers only "Scope 1 & 2". An engagement saved with "Scope 1, 2, and 3" keeps showing it until someone picks "Scope 1 & 2". Listed in REMOVED.md. | `components/SetupScreen.tsx:52`, `:300`. Test: `tests/setupScreen.test.tsx` |
| 9.M9 | Per-row audit-intent lines live only in the browser | FRONTEND-ONLY | needs a decision (haul 1, skipped): the realness audit gives two fixes, "remove the lines in backend mode, or read them from the server activity feed". The first is a removal. | `utils/auditIntent.ts:37`, `EvidenceWorkspace.tsx` (`RowRecord`) per the realness audit, not re-checked |
| 9.M10 | Setup shows "Saved" without a request | FRONTEND-ONLY | done (branch `feat/haul-1`), per the realness audit's fix: "Save changes" with nothing waiting no longer says Saved by itself; while a save is on its way the page keeps saying Saving; the Saved time is the server's `updated_at` from the PATCH answer. | `pages/S1WorkpaperApp.tsx:891` (`saveSetupNow`), `:930`. Test: `tests/setupSaveReal.test.tsx` |
| 9.M11 | Scope totals read "complete" when categories count as 0 | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 9.L | Demo code and `public/demo` ship in the staging build (22 static imports) | FRONTEND-ONLY | needs a decision (haul 1, skipped): the audit's fix is a fixture-only entry loaded by `import()`, which means splitting `S1WorkpaperApp.tsx`. That could not be shown to leave the demo and staging unchanged inside this haul, and haul 2 edits the same file. | `S1WorkpaperApp.tsx` imports of `demo-backend/`, `fixtures/`, `components/demo/`; `frontend/public/demo/` (per the realness audit L1, L2, not re-checked) |

**Section 10: live API changes to follow**

The backend part is in the changelog on `fc5f4915`. Whether the frontend already uses each one was not checked.

| # | Item | Tag | Status |
|---|---|---|---|
| 10.1 | Partly read documents (C-1): `partly_read`, `partial-acceptance`, 409 `partly_read_documents` on export and sign-off | BOTH | backend live; frontend not checked |
| 10.2 | Mixed-unit lines (G2): `step1.runs[]`, `unplaced_notes` | BOTH | backend live; frontend not checked |
| 10.3 | No silent omissions (G1): open-item keys, `counted_in_base: null` | BOTH | backend live; frontend not checked |
| 10.4 | Scope 2 source (R-4): `no_factor_in_source`, open item `scope2_ef_source` | BOTH | backend live; frontend not checked |
| 10.5 | Server wording (B-3, B-4): update the old sentences in tests and demo mocks (the report lists `tests/backendRequestsStore.test.tsx:284`, `tests/requestReopen.test.tsx:125`, `tests/requestsApi.test.ts:174`, `tests/evidenceTree.test.tsx:997`, `demo-backend/evidenceActions.ts`, `demo-backend/activity.ts:58-60`) | FRONTEND-ONLY | open; lines per audit 6 Dec, not re-checked |
| 10.6 | Document type check (DB-5), split PDFs (DB-10), bill heat content (F2/C6), archived engagements (F1) | BOTH | backend live; frontend not checked |

**Section 11: Claire's and Sky's requirements not met yet**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 11.1 | Setup still shows Facilities, Vehicle groups and In-scope data points. Ask Thanishque first: vehicle groups are still open with Claire. | FRONTEND-ONLY | blocked: Thanishque, Claire | `constants/features.ts:18-19` |
| 11.2 | Reject button on every value card; the 27 Nov call ruled none. Ask Thanishque first. | FRONTEND-ONLY | blocked: Thanishque | `ExtractionReview.tsx:1513-1515` |
| 11.3 | Screens round numbers; show values as sent | FRONTEND-ONLY | open | `utils/verificationTable.ts:303-346`, `components/calc-trace/format.ts:5-33`, `TracePanel.tsx` (per audit 6 Dec, not re-checked) |
| 11.4 | No client portal screen (`/portal`): invite, follow-up, assign and tag requests | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 11.5 | Inputs and identifiers not coloured differently | FRONTEND-ONLY | open | `utils/markState.ts` (per audit 6 Dec, not re-checked) |
| 11.6 | Red dot for a missing service period; replace "No service period: counted in full" | FRONTEND-ONLY | open | `QualityChecksPanel.tsx:84` |
| 11.7 | Use `depends_on`, `display_unit`, `display_name` | BOTH (E9 for `depends_on`) | `display_unit`, `display_name` open; `depends_on` always present waits on E9 (not live) | per audit 6 Dec, not re-checked |
| 11.8 | Resolve duplicates on screen (`POST /quality-findings/{id}/resolve`); flags on the records | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 11.9 | Sign-off per calculation line, page and biogenic box; notes per trace box | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 11.10 | Correct has no reason field; the backend will require one | BOTH (E8) | blocked: E8 not live | `ExtractionReview.tsx:1411-1430` (per audit 6 Dec, not re-checked) |
| 11.11 | GWP set can't be changed on Verification. Ask Thanishque whether it should be. | FRONTEND-ONLY | blocked: Thanishque | `calculationPanels.test.tsx` › "names the GWP set chosen in Methodology review and offers no picker of its own" |
| 11.12 | Out-of-date proration wording | FRONTEND-ONLY | open | `QualityChecksPanel.tsx:83`, `CalculationPanels.tsx:106` |
| 11.13 | "New fuel" offered in a locked category: hide it | FRONTEND-ONLY | open | `EvidenceTree.tsx:648-651` |

**Other open items**

| # | Item | Status |
|---|---|---|
| O.1 | `notes/debo-upload-types.patch` (adds `.doc` and others to the upload types, with tests). Not applied. | waiting on Thanishque |
| O.2 | KEY_FEATURES.md is a draft | waiting on Thanishque to confirm with the team |
| O.3 | Methodology review in boxes (report 8.2): an idea. Mock first, then a before-and-after list of every control, then build. | waiting on Thanishque |

## 4. Decisions

Only decisions the 6 Dec report states. Add new ones with the date and who made them.

| # | Date | Decision | Source |
|---|---|---|---|
| 1 | 27 Nov 2026 | Coverage checks hidden behind `SHOW_COVERAGE = false` (W-02, `e0ce039e`, #402). Thanishque will confirm with Claire. | Claire, cited in `constants/features.ts:5`; report section 2 |
| 2 | 27 Nov 2026 | No reject button on value cards. Not acted on yet; check with Thanishque before removing (rule 1). | The 27 Nov call, per report section 11 |
| 3 | 27 Nov 2026 | No rounding: show values as the backend sends them. Not acted on yet. | The 27 Nov call, per report section 11 |
| 4 | 6 Dec 2026 | Check with Thanishque before adding or removing a feature (rule 1). | Thanishque, report 8.1 |
| 5 | 6 Dec 2026 | Build a version-control system: key features with tests, PR Added and Removed sections, a demo-only list, a removal log. | Vivian, report 8.3 |
| 6 | 6 Dec 2026 | Do not build the read-only earlier notes list: the moved notes would show twice. | Report section 2, row 2 |
| 7 | 6 Dec 2026 | The `drawnWhole` gate (`S1WorkpaperApp.tsx:2506-2507`) stays demo-only. | Report section 1 |
| 8 | 6 Dec 2026 | Remove "Keep me signed in". Making it work needs a server session-length setting, which is not ticketed. | Report section 3 |
| 9 | 6 Dec 2026 | Word and email in their original layout (B-9) is parked: nothing to do for it now. | Report section 4.1 |
| 10 | 6 Dec 2026 | The engagement switcher is High, and the first fix after this PR. | Report sections 9 and START HERE |
| 11 | 6 Dec 2026 | A provider admin is read-only across client organizations by design; the server keeps its 403 "Forbidden". | Report section 6 |
| 12 | 6 Dec 2026 | Build only the frontend part of a BOTH item, and only after its backend ticket is live. | Report, header |
| 13 | 7 Dec 2026 | Picking an engagement in the sidebar switcher opens it in place (as Setup's engagement picker does) and shows its Dashboard. | Debo |

## 5. Dependencies

"Live" means the ticket is in `docs/api-contracts/changelog.md` on `fc5f4915`. Report section 10 may be out of date; the changelog wins.

**Waiting on the backend (Thanishque's tickets):**

| Ticket | Frontend work waiting | Live? |
|---|---|---|
| B-1 | Highlighter and "+ Add a value" (1.1, 5.1) | no |
| B-2 | Nothing (2.2) | no changelog entry; merged in #518 (`b726ce7a`) |
| B-3 | Nothing: refusal sentences shown as sent (2.6) | yes |
| B-4 | Nothing: server sentences shown as sent (4.2d); tests and mocks (10.5) | yes |
| B-5 | Reply file preview (5.2) | no |
| B-6 | Findings count from the tree (4.9b) | no |
| B-7 | Activity Setup rows (4.9e) | no |
| B-8 | Ask Sustentra on real data (4.8, 9.M1) | no |
| B-9 | Word and email original layout | no (parked) |
| B-11 | Line sets fuel type: `fuel_type_source`, `fuel_type_flags` | no |
| R-1 | "Examined by" picker (9.H2) | no |
| R-2 | Removes the old demo evidence routes; nothing calls them today (per audit 6 Dec, not re-checked) | no |
| R-3, R-4 | Output's emission factor sources (9.H3), Scope 2 source item (10.4) | yes |
| R-5 | Send requests with the edited message (9.H5a) | no |
| C-1 | Partly read documents (10.1) | yes |
| G1, G2 | Open-item keys, Step 1 runs, `unplaced_notes` (10.2, 10.3) | yes |
| E1–E9 | E8 correction reason (11.10); E9 `depends_on` (11.7); the others need no frontend work named in the report | no |

**Waiting on people:**

| Who | What |
|---|---|
| Thanishque | Confirms KEY_FEATURES (O.2) and every removal (rule 1); the upload types patch (O.1); hiding the Setup cards (11.1); the Reject button (11.2); a GWP picker on Verification (11.11); the frontend-only Ask Sustentra option (4.8); the Methodology boxes mock (O.3) |
| Claire (through Thanishque) | Coverage (2.10, decision 1); Raise follow-up next to Reopen (2.6); where vehicle groups come from (11.1) |
| Vivian | Version-control asks (decision 5). Nothing waiting on her now. |
| Sky | Nothing waiting on Sky. Sky's 6 Dec report of the switcher is item 3.1. |
