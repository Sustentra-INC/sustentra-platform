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
| 1.1 | Highlighter / "+ Add a value" on real data: draw a box on the page, pick a cell or a line, save it, show cards for values added by hand | BOTH (B-1) | done (branch `fe-backup/b-live-wiring`, B-1): `api/addedValues.ts` posts `location` (page region as fractions, cell, line, or null) and `record_index` (`"new"` for a missed record) and takes one back with DELETE. Cards and boxes come from decisions with `live` and `reviewer_entered` (`handAddedFields`, `fieldsFromExtraction`); `retracted` and non-live decisions draw nothing. The `allowAddValue` gate is removed (approved). A box is drawn on an uploaded page image in highlight mode (`BackendPageView`); "+ Add a value" picks a field of the document, This record or A new record. Not built: picking a cell or a line to add (the client sends them; no screen yet); the reason box (branch A: the server answers `reason_required`, shown as a sentence). | `ExtractionReview.tsx`, `BackendPageView.tsx` |
| 1.2 | Page zoom and a larger page (the highlight boxes are about 7 px tall) | FRONTEND-ONLY | done (branch `feat/haul-2`), as 4.1 | as 4.1 |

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
| 4.1 | Document page too small, no zoom (as 1.2). Word and email in their original layout is B-9, parked. | FRONTEND-ONLY | done (branch `feat/haul-2`): the page view has Zoom out and Zoom in, 100% to 250% in four steps; the zoomed page scrolls inside its frame. The column widths did not change: how wide the document column should be at 100% is open with Thanishque. | `BackendPageView.tsx:123-143` (buttons), `:175` (page width), `:216` (`ZOOM_STEPS`). Test: `tests/pageMarks.test.tsx` |
| 4.2a | "Review it in Extraction Review to include it." becomes "Open it from Supporting documents to review it." (wording given by the report) | FRONTEND-ONLY | done (branch `feat/haul-2`) | `RecalculationInputs.tsx:176-187`. Test: `tests/recalculation.test.tsx` › "lists the values awaiting review one line per document, each opening its document, with the GWP set in the header" |
| 4.2b | Each awaiting-review line opens its document; group the lines | FRONTEND-ONLY | done (branch `feat/haul-2`): one line per document (its records' names, every field waiting on any of them); the names are a link that opens the document | `RecalculationInputs.tsx:176-187`, `awaitingByDocument` at the end of the file; same test |
| 4.2c | Move the "GWP set" line into the inputs header | FRONTEND-ONLY | done (branch `feat/haul-2`): the line above the title is gone; the inputs header, which already said "GWP set: …", carries it (`data-testid="results-gwp-set"`) | `RecalculationInputs.tsx:156`; same test |
| 4.2d | Server sentences naming old screens | BOTH (B-4) | backend live | changelog "B-4: server sentences name Supporting documents" |
| 4.3 | Per-scope "Review" buttons on Verification (the demo has three) | FRONTEND-ONLY | conflict (haul 2, 7 Dec): the buttons are on staging. Each scope box has the Review sign-off (`VerificationWorkspace.tsx:385`). They are hidden for a provider admin, who can read but not sign (`SignOff.tsx:119`, `S1WorkpaperApp.tsx:2101-2102`), and the 6 Dec walk was signed in as a provider admin. | checked on `6a9c61b5`; test `tests/signOffControl.test.tsx` |
| 4.4 | "Set aside" shows only when it has documents. Optional: always show it, with "None yet". | FRONTEND-ONLY | done (branch `feat/haul-2`): Set aside always shows, on both tabs, with "None yet" when empty | `EvidenceTree.tsx:917-933`. Test: `tests/evidenceTree.test.tsx` › "shows Set aside with None yet when nothing is set aside" |
| 4.5 | Data point review hides rows still waiting on a field | FRONTEND-ONLY | done (branch `feat/haul-2`): a row with `decision: "awaiting_other_fields"` and a `waiting_on` list is listed, marked "Not counted yet — waiting on Fuel type" (the server's field labels) | `SupportingSchedule.tsx:137-139` (rows), `isWaitingOnOtherFields` and `rowFlag` below. Test: `tests/evidenceTree.test.tsx` › "lists an accepted value whose record still waits on a field, as Not counted yet" |
| 4.6 | The value list doesn't follow the opened document (an `.eml` opened from search) | FRONTEND-ONLY | needs a decision (haul 2, 7 Dec): the code already selects the opened document's first value and scrolls its card to the middle of the list, since 15 Nov (`3ccb7206`), so the cause on staging is not known from the code. Two fixes are possible: list the opened document's cards first, or scroll so its first card sits at the top. | `ExtractionReview.tsx:747-759` (scroll on open), `:1932-1958` (`resolveInitial`); test `tests/reviewDeepLink.test.tsx` › "scrolls the linked value's card into view once, including after a reload" |
| 4.7a | No "Blocking intake" card: the Dashboard counts only `processing_status === "failed"` | FRONTEND-ONLY | done (haul 2, 8 Dec): a document with `halted: true` counts as blocked and not as readable (`api/dashboard.ts:79-82`, `:90`); a file split into its parts (`split_into_documents`) counts nothing. | Test: `tests/dashboardReads.test.tsx`. Ticket S-21 (`7f2ce3f7` on local `feat/s-group6`, not on staging) goes further (`read_outcome`, the halt reason on the card); it was read for reference only. |
| 4.7b | Requests has no count badge | FRONTEND-ONLY | already there, no change (checked on `feat/haul-1`): the sidebar's Requests item shows the count of requests awaiting your review, from the tree's `statusCounts.awaiting_review` across the three sub-tabs. It shows only when the count is above 0, which is why the walk saw none. | `api/requestTree.ts:223` (`awaitingReviewCount`), `pages/S1WorkpaperApp.tsx:473-492`, `components/S1Chrome.tsx:467-471`. Test: `tests/requestsPage.test.tsx` |
| 4.8 | Ask Sustentra's data-aware suggestions work in the demo only | BOTH (B-8) | done (branch `fe-backup/b-live-wiring`, B-8): on a real engagement Ask Sustentra posts `{question, history?}` to `…/assistant/ask` (`api/assistantAsk.ts`). The answer shows as plain text with each `[ref]` a chip from `citations` (`assistant/ServerAnswer.tsx`; a ref with no citation is dropped; no Markdown or HTML). A `draft_request` gives a "New request" button that opens the New request form filled in (title, body, type, category, `client_contacts`); the person edits and adds it through the usual create. Refusals (`ask_busy`, `ask_rate_limited`, `ask_timeout`, `ai_off`, `ai_limit_reached`) show the server's `detail`; a sentence naming a model or vendor is replaced by "Sustentra's AI couldn't answer just now. Try again." The demo route `app/api/assistant/route.ts` is unchanged and stays fixture-only. | DEMO_ONLY.md part A |
| 4.9a | "Unmapped document type" as a row label: the client knows only 5 type ids | FRONTEND-ONLY | done (branch `feat/haul-2`): the fallback names the 18 types the contract lists (`supporting-documents.md:298-315`) as well as the 5. The contract gives no id for the workbook and methodology statement types, so those two are not added. An id the client does not know still reads "Unmapped document type". | `adapters/evidenceAdapter.ts:129-154`. Test: `tests/copyCompliance.test.ts` |
| 4.9b | 810 against 905 values (Findings counts in the browser) | BOTH (B-6) | blocked: B-6 not live | `BackendOutputScreen.tsx:99` |
| 4.9c | 9 against 6 Fresno documents in search: label them apart | FRONTEND-ONLY | needs a decision (haul 2, 7 Dec): the report gives no words for the two labels. Today the group heading reads "Documents" with the number of matches (`SearchPanel.tsx:94`, `:102`) and a facility row reads "N documents" (`SearchPanel.tsx:318`), counting active documents placed on that facility (`utils/searchIndex.ts:44-51`, `:63-67`). | checked on `6a9c61b5` |
| 4.9d | Methodology side-by-side view clips its right column | FRONTEND-ONLY | needs a decision (haul 2, 8 Dec): the view is the summary document review (`SummaryDocumentReview.tsx:304-334`): a navigator column that holds only the back link, the document, and the facts in a 320 to 380px column (`--xr-panel-min`, `--xr-panel-w`). It draws on staging only, so it could not be seen in the demo. More than one fix is possible (drop the empty navigator column, widen the facts column, or let the row's actions wrap) and each changes the layout. | `SummaryDocumentReview.tsx:304-334`, `styles/s1-workpaper.css:3620-3629` |
| 4.9e | Activity log repeats "changed Setup". Frontend, optional: skip a Setup save that changes nothing. | BOTH (B-7) | blocked: B-7 not live | per audit 6 Dec, not re-checked |
| 4.9f | `?view=verification` goes to the Dashboard: add an alias for `results` | FRONTEND-ONLY | done (branch `feat/haul-1`): `?view=verification` opens Verification (with `line`, its line). The app still writes `?view=results`. | `utils/viewHistory.ts:105`. Test: `tests/viewHistory.test.tsx` |

**Section 5: demo-only features (see DEMO_ONLY.md)**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 5.1 | Highlighter / "+ Add a value" | BOTH (B-1) | done on `fe-backup/b-live-wiring` | as 1.1 |
| 5.2 | Reply file preview for CSV, Excel, Word and email. If B-5 is late: the browser CSV table from `/download`. | BOTH (B-5) | done (branch `fe-backup/b-live-wiring`, B-5): the preview panel reads `GET …/replies/{reply_id}/files/{file_id}/content` for csv, xlsx, xls, docx, txt and eml files, and when the preview answers 415, and draws it with the document content view (`DocumentContentView` `load`). `sheet` and `cell` are supported by `getReplyFileContent` and not asked for by any screen. | `api/requestThreads.ts:104-110` (server preview: PDF, PNG, JPEG) |
| 5.3 | Demo Evidence layout: collapsible summary row, Supporting section, "N unassigned documents" card | FRONTEND-ONLY | needs a decision (haul 2, 7 Dec): staging has its own layout, two tabs with folders ("Summary documents and workbook" / "Supporting evidence") and an "Unassigned documents" fold (`EvidenceTree.tsx:899-914`). The demo's layout puts both blocks on one page. The report does not say whether the demo's rows replace the tabs or sit beside them; replacing the tabs is a removal. | checked on `6a9c61b5` |

**Section 6: Upload "Forbidden" for a provider admin**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 6.1 | Don't offer Upload and other writes to a provider admin, or say why instead of "Forbidden". Exact words need sign-off (rule 2). | FRONTEND-ONLY | done (branch `feat/haul-1`), the second way: where a provider admin's change gets the server's 403 "Forbidden", the app says "Provider admins can view but not change client engagements" (the report's words). Upload and the other write controls are still offered. Screens with their own 403 sentence (notes, sign-offs, requests, Setup) keep it. | `api/s1Backend.ts:350-360` (`userFacingApiError`), `pages/S1WorkpaperApp.tsx:524-528`. Test: `tests/s1Backend.test.ts` |

**Section 9: things on staging that look real but aren't**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 9.H1 | Verification saves fail silently; edits before the load are never sent; a late load overwrites them | FRONTEND-ONLY | done (branch `feat/haul-2`): a failed examination or finding save shows the "Your last change wasn't saved" banner on Verification (it showed only on Supporting documents); what is entered while the saved work loads is kept when the load lands and is then saved. Open with Thanishque: a failed load has no message of its own and no Retry, and a failed item is sent again only on its next edit. | `BackendVerificationResults.tsx:221` and `VerificationSaveProblem` at the end of the file; `S1WorkpaperApp.tsx` (`saveProblem={backendError}` on `BackendVerificationResults`); `verification/useWorkpaperSync.ts:60-91`. Test: `tests/workpaperSyncLateLoad.test.tsx` |
| 9.H2 | "Examined by" picker: the browser sets who and when | BOTH (R-1) | done (branch `fe-backup/b-live-wiring`): a save no longer sends `examinedBy`, `examinedByLogin`, `examinedAt`, `registeredBy`, `registeredAt`, `recordedBy`, `recordedAt` or a note's `author` and `at` (a note goes as its `id` and text; an older note with no id goes whole, as the server finds it by author, time and text). The answer's values are shown (`useWorkpaperSync` `onSaved`, `verificationStore` `applyStored`). The picker is removed (approved). The demo has no server, so its store still stamps. | `api/workpaper.ts` `withoutServerStamps`, `verification/` |
| 9.H3 | Output always says "EPA GHG Emission Factors Hub 2025": read `ef_sources_used` | BOTH (R-3) | done (haul 2, 8 Dec) | Output prints the labels of `ef_sources_used.scopes`, each once (`api/recalculation.ts` `efSourceLabels`, `OutputScreen.tsx:141`, `:244`); "Not set" when the server lists none. The demo recalculation sends Hub 2025 (`demo-backend/recalcDataRollup.ts`). Verification's InfoTip still names Hub 2025 (`BackendVerificationResults.tsx:59`), not in the report. |
| 9.H5a | "Send requests" drops the edited subject, body and recipients | BOTH (R-5) | done (branch `fe-backup/b-live-wiring`): `sendRequests` posts `subject`, `body` and `recipients: [{contactId}]`; "To" is a picker of Setup client contacts (those the server has an id for). "Emailed to <names>" only for `email_results[].queued`, else "Recorded as request N"; `warning` shows as sent. Codes `recipients_required`, `unknown_recipient`, `too_many_recipients`, `too_many_emails` (with `Retry-After`) have sentences. The primary button reads "Send" (was "Mark as sent"). | `api/requests.ts` `sendRequests`, `requests/sendOutcome.ts`, `components/EvidenceRequests.tsx` `SendPanel` |
| 9.H5b | "Message copied" shows even when copying fails | FRONTEND-ONLY | done (branch `feat/haul-1`): the pop-up shows only when the copy went through. A failed copy says nothing (no wording was given); the message stays in the box to copy by hand. | `components/EvidenceRequests.tsx:2129`. Test: `tests/requestScreensServer.test.tsx` |
| 9.M1 | Assistant answers from canned text | BOTH (B-8) | done (branch `fe-backup/b-live-wiring`, B-8): see 4.8 | `AssistantWidget.tsx:159-226` (`LIVE_KB`) |
| 9.M3 | A drawn page "Prepared for Cascade Provisions" stands in for a document | FRONTEND-ONLY | done (branch `feat/haul-2`): the drawn page, its pager and its "Opened at the page, value highlighted." line are gone. In their place: "This file has no page view. Download it to check the value." (the page view's own sentence) with the value's snippet. In REMOVED.md. | `ExtractionReview.tsx:1716-1728`. Test: `tests/pageMarks.test.tsx` › "says the file has no page view and offers the download, with no drawn stand-in page" |
| 9.M4 | Output counts computed in the browser | FRONTEND-ONLY | needs a decision (haul 2, 8 Dec): the report itself says the values count waits on B-6 (row 4.9b), and B-6 is not live. Output counts documents, values and requests from the workpaper the browser holds (`BackendOutputScreen.tsx:99`, `utils/engagementActivity.ts:292-293`); the Dashboard counts from the tree and the requests list (`api/dashboard.ts:80`). The report does not say which server read Output should use for each count before B-6. | `BackendOutputScreen.tsx:99` |
| 9.M5 | Statement totals computed in the browser | FRONTEND-ONLY | needs a decision (haul 2, 8 Dec): the statement is built from the recalculation's roll-up and lines (`utils/outputStatement.ts:143`, `:199`). The report does not name the server fields that should replace which browser sums. | `utils/outputStatement.ts` |
| 9.M6 | Evidence toasts before the save succeeds | FRONTEND-ONLY | needs a decision (haul 2, 7 Dec): the toasts are set in the handlers (`EvidenceWorkspace.tsx:318`, `:333`, `:354`, `:376`, `:406`) and the save follows later from `S1WorkpaperApp.tsx:1451-1471` through `useWorkpaperSync`. Waiting for the save means deciding what a failed save does to the row (roll back, or keep it and mark it) and whether "Saving…" shows meanwhile; the report settles neither. | checked on `6a9c61b5` |
| 9.M7 | Hardcoded `"2025-01-01"` preselects "replace document" | FRONTEND-ONLY | done (branch `feat/haul-2`): compared with the engagement's reporting period start | `EvidenceWorkspace.tsx:1431-1445` (`preselectType`), `:741`. Test: `tests/preselectRequestType.test.ts` |
| 9.M8 | "Scope 1, 2, and 3" setting saves but does nothing | FRONTEND-ONLY | done (branch `feat/haul-1`); a 422 `scope3_not_available` or `data_scope_invalid` shows its `message` (branch `fe-backup/a-must-haves`), per the realness audit's fix ("offer only Scope 1 & 2 until Scope 3 is built"): Setup's Data scope offers only "Scope 1 & 2". An engagement saved with "Scope 1, 2, and 3" keeps showing it until someone picks "Scope 1 & 2". Listed in REMOVED.md. | `components/SetupScreen.tsx:52`, `:300`. Test: `tests/setupScreen.test.tsx` |
| 9.M9 | Per-row audit-intent lines live only in the browser | FRONTEND-ONLY | needs a decision (haul 1, skipped): the realness audit gives two fixes, "remove the lines in backend mode, or read them from the server activity feed". The first is a removal. | `utils/auditIntent.ts:37`, `EvidenceWorkspace.tsx` (`RowRecord`) per the realness audit, not re-checked |
| 9.M10 | Setup shows "Saved" without a request | FRONTEND-ONLY | done (branch `feat/haul-1`), per the realness audit's fix: "Save changes" with nothing waiting no longer says Saved by itself; while a save is on its way the page keeps saying Saving; the Saved time is the server's `updated_at` from the PATCH answer. | `pages/S1WorkpaperApp.tsx:891` (`saveSetupNow`), `:930`. Test: `tests/setupSaveReal.test.tsx` |
| 9.M11 | Scope totals read "complete" when categories count as 0 | BOTH (R-6) | done (branch `fe-backup/a-must-haves`, 9 Dec): beside a Verification box total, Output's scope total rows, its two total tiles and the inventory total, "Includes categories counted as 0: " and the labels from `totals_counted_as_zero.*.counted_as_zero[].label`, only where `includes_counted_as_zero` is true (the server's flag; the page works out nothing). The Dashboard shows no totals. The older "Counted as 0 (reason): sources." line on Verification boxes now shows only for a total the server sent no counted-as-0 data for (older backend, demo); otherwise the server's line shows alone (branch `fe-fix/counted-as-0-once`, 9 Dec; approved, REMOVED.md). | `adapters/recalculationResultsAdapter.ts` `zeroLabels`, `serverZero`, `components/CountedAsZeroNote.tsx`. Test: `tests/feBackupA.test.tsx`, `tests/liveResults.test.tsx` (fallback) |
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
| 11.1 | Setup no longer shows Facilities (moved to Methodology review, 14 Dec) or In-scope data points (hidden, PRO-56). Vehicle groups stay on Setup tonight. | FRONTEND-ONLY | done 14 Dec (branch `thanishque/staging-claire-cleanup`); vehicle groups open | `constants/features.ts`, `components/FacilitiesEditor.tsx` |
| 11.2 | Reject button on every value card; the 27 Nov call ruled none. Ask Thanishque first. | FRONTEND-ONLY | blocked: Thanishque | `ExtractionReview.tsx:1513-1515` |
| 11.3 | Screens round numbers; show values as sent | FRONTEND-ONLY | needs a decision (haul 2, 8 Dec): the trace itself sends how many digits to show per column (`display.dp` / `display.sig`, `calc-trace/format.ts:10-18`), and the totals are floats (a sum can read 3452.4399999). The report does not say whether the server's digit hints still apply, or what a float with noise should print. | `utils/verificationTable.ts:303-346`, `components/calc-trace/format.ts:5-33`, `TracePanel.tsx` (per audit 6 Dec, not re-checked) |
| 11.4 | No client portal screen (`/portal`): invite, follow-up, assign and tag requests | FRONTEND-ONLY | open | per audit 6 Dec, not re-checked |
| 11.5 | Inputs and identifiers not coloured differently | FRONTEND-ONLY | needs a decision (haul 2, 7 Dec): a highlight's colour already says its review state (to review, accepted, corrected, requested, rejected). The report names no colours and no rule for combining the two; a new colour needs sign-off (rule 2). | `utils/markState.ts:9-13`; tokens `--hl-*` in `styles/sustentra-tokens.css:90-106` |
| 11.6 | Red dot for a missing service period; replace "No service period: counted in full" | BOTH (E6) | done (branch `fe-backup/a-must-haves`, 9 Dec): where the server sends `date_missing` (Data point review rows, Step 1 rows) a red dot reads "No service period: check the bill's dates" (shared state chip, `readiness` blocking). "No service period: counted in full" is removed (approved, REMOVED.md). Service period start and end show as open fields with the server's labels, like any other field. | `QualityChecksPanel.tsx` `DateMissingDot`, `SupportingSchedule.tsx`, `CalculationPanels.tsx`. Test: `tests/feBackupA.test.tsx` |
| 11.7 | Use `depends_on`, `display_unit`, `display_name` | BOTH (E9 for `depends_on`) | `display_unit`, `display_name` done (haul 2, 8 Dec): a trace box prints its `display_name` in place of its label (`calc-trace/TracePanel.tsx:279`, `:300`, `:319`) and a column prints its `display_unit` in place of its unit (`calc-trace/format.ts:50-51`, `TracePanel.tsx:136`). `depends_on` needs a decision: no purple style exists for the trace (a new colour), and always-present waits on E9 (not live). | Test: `tests/tracePanel.test.tsx` › "prints the server's display name and display unit in place of the label and unit". The demo trace sends neither field. |
| 11.8 | Resolve duplicates on screen (`POST /quality-findings/{id}/resolve`); flags on the records | FRONTEND-ONLY | done (branch `feat/haul-2`): on Verification, a duplicate or overlap finding in Data quality checks has "Not a duplicate" and "Separate meters" (each asks for a reason) and, once resolved, who, when, why and "Reopen"; the recalculation is read again after each. A flagged record shows the server's sentence and the other document on Data point review rows and on a calculation line's Step 1 rows. Not done: the flag on the trace's activity rows and on Extraction review cards. Staging only: the demo's findings carry no id. | `api/recalculation.ts:870` (`resolveQualityFinding`), `QualityChecksPanel.tsx:30-33`, `:88-118`, `:136` (`ResolveDialog`), `:188` (`RecordQualityFlags`), `BackendVerificationResults.tsx:299-310`, `SupportingSchedule.tsx:276`, `CalculationPanels.tsx:416`. Tests: `tests/qualityChecks.test.tsx` |
| 11.9 | Sign-off per calculation line, page and biogenic box; notes per trace box | FRONTEND-ONLY | done (haul 2, 8 Dec) | Review sits on the Verification page header (`VerificationResults.tsx:78`), every box including biogenic (`VerificationWorkspace.tsx:385`) and each calculation line row (`CalculationPanels.tsx:1138`). Each trace box with a `notes_key` has the note button (`calc-trace/TracePanel.tsx:332`). Not built: the list of `unplaced_notes`; the demo trace has no `notes_key`, so box notes show live only. |
| 11.10 | Correct has no reason field; the backend will require one | BOTH (E8) | done (branch `fe-backup/a-must-haves`, 9 Dec; backend #538 merges with it): the Correct form has a Reason box, required when the value already has a reading, sent as `reviewer_note`; a 422 `reason_required` / `note_invalid` shows under the box. The highlighter is not wired to the backend yet (1.1), so its reason box waits for that. | `ExtractionReview.tsx`. Test: `tests/feBackupA.test.tsx` |
| 11.11 | GWP set can't be changed on Verification. Ask Thanishque whether it should be. | FRONTEND-ONLY | blocked: Thanishque | `calculationPanels.test.tsx` › "names the GWP set chosen in Methodology review and offers no picker of its own" |
| 11.12 | Out-of-date proration wording | FRONTEND-ONLY | needs a decision (haul 2, 8 Dec): the report says the wording is out of date and gives no replacement. Dropping the lines would remove something users see. The strings: "Crosses the reporting period (N% counted)" (`QualityChecksPanel.tsx:181`), "A record runs past the reporting period, so only its share inside counts." (`CalculationPanels.tsx:108`), "A bill crossing the reporting period was prorated by days." (`api/recalculation.ts:982`). | as listed |
| 11.13 | "New fuel" offered in a locked category: hide it | FRONTEND-ONLY | done (branch `feat/haul-2`): no "New fuel" under a category the server marks `locked`. In REMOVED.md. | `EvidenceTree.tsx:648`. Test: `tests/evidenceTree.test.tsx` › "offers no New fuel in a locked category, and still offers it in the others" |

**Other open items**

| # | Item | Status |
|---|---|---|
| O.1 | `notes/debo-upload-types.patch` (adds `.doc`, `.msg`, `.heic` and `.heif` to the upload types, with tests). | applied (branch `fe-backup/a-must-haves`, 9 Dec), with backend #503, #505 and #508 merged in so `tests/uploadTypes.test.ts` passes |
| O.2 | KEY_FEATURES.md is a draft | waiting on Thanishque to confirm with the team |
| O.3 | Methodology review in boxes (report 8.2): built as backup branch `fe-backup/c-methodology` (draft PR, 9 Dec 2026), from Claire's sheet and the PR 1 and PR 2 contracts. See 12 below. Debo's version wins if he ships one. | draft PR, waiting on Thanishque |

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
| 9 | 6 Dec 2026 | Word and email in their original layout (B-9) is parked: nothing to do for it now. Superseded 9 Dec: B-9 is live, built on `fe-backup/b-live-wiring` (decision 14). | Report section 4.1 |
| 10 | 6 Dec 2026 | The engagement switcher is High, and the first fix after this PR. | Report sections 9 and START HERE |
| 11 | 6 Dec 2026 | A provider admin is read-only across client organizations by design; the server keeps its 403 "Forbidden". | Report section 6 |
| 12 | 6 Dec 2026 | Build only the frontend part of a BOTH item, and only after its backend ticket is live. | Report, header |
| 13 | 7 Dec 2026 | Picking an engagement in the sidebar switcher opens it in place (as Setup's engagement picker does) and shows its Dashboard. | Debo |
| 14 | 9 Dec 2026 | Word and email files show in their original layout from `GET /documents/{id}/rendered`: the `html` is only the `srcDoc` of an iframe with no `allow-scripts` and a CSP of `script-src 'none'`, never `innerHTML`. A value is outlined at the characters of the server's `line_map`; a value whose line has `block: null` shows in the lines view. Layout and Lines are a toggle. Click a mark to pick its value. | for-debo-8dec-next.md, section 3 (B-9) |
| 15 | 9 Dec 2026 | A Data point review row shows "Fuel type taken from the line (placed by <name>, <date>)" for `fuel_type_source.source` "line", and "Fuel type differs from the line: check which is right" for `fuel_type_differs_from_line`. Nothing for a record whose fuel is its own. The recalculation's `fuel_type_notes[]` is not shown. | changelog B-11 |
| 16 | 9 Dec 2026 | A bill that prints two quantities (E7): the `quantity_basis` card shows both quantities (`activity_quantity`, `alternate_quantity` of the same record) as a switch; choosing one saves an `edited` decision on `quantity_basis` (`primary` or `alternate`). The flag `two_quantities` reads "This bill prints two quantities: choose the one to count" and, like any flag not listed as informational, holds the value back from Accept all. | changelog E7 |
| 17 | 9 Dec 2026 | Smaller live items on `fe-backup/b-live-wiring`: Output prints one line per scope from `ef_sources_used`, as the workpaper Summary does ("Emission factors, Scope 1": `label (edition)`, "Not calculated" when empty), and Verification's ⓘ names the listed sources instead of "Hub 2025"; a value that follows Methodology (`depends_on`) is drawn in `--methodology-purple` (a shared token, also used by Methodology review as `--mr-purple`) with "From Methodology" on hover, on a recomputed trace value and on a choice's chosen option; a company number converted to the recomputed unit says how the company wrote it on hover (`comparison.converted_from`, "33,599.33 therm"); the `hhv_source` choice that arrives on `bill` shows as the chosen option like any choice, its `assumption` drawn as before; the account menu names the organisation (`org_name`, nothing for a provider admin); a document shows `uploaded_by_name` in place of the email; an Activity item with `count` above 1 shows "×N". | for-debo-8dec-next.md, section 3 |
| 18 | 9 Dec 2026 | NOT DONE: counts from the server on Output (B-6). `utils/outputStatement.ts` sums emission totals, not value counts; the value counts on Output come from `dashboardFigures` over the browser's own values. Reading the tree and the requests counts there needs the Dashboard's six reads on the Output screen: not a simple swap. | this branch |

## 5. Dependencies

"Live" means the ticket is in `docs/api-contracts/changelog.md` on `fc5f4915`. Report section 10 may be out of date; the changelog wins.

**Section 12: UI clean-up from Thanishque's note of 9 Dec (backup branch `fe-backup/d-ui-cleanup`; items 1 to 3 of `notes/frontend-backup/ui-feedback-9dec/README.md`)**

| # | Item | Tag | Status | Evidence |
|---|---|---|---|---|
| 12.1 | Requests row: the request on line 1 (one line, ellipsis); document, facility and period once on line 2; Status holds the chip alone; who raised, sent or resolved it sits once under Last activity with the date | FRONTEND-ONLY | done (branch `fe-backup/d-ui-cleanup`, not merged). A request raised from a document is saved as "document · what it is · facility · period: the person's words"; the row shows the words after the first ": " when the text before it has that lead-in, and the whole text on hover. Branch A's (#559) "Raised on / name / date" grid on the meta line, its CSS rules (`.s1-req-meta--grid`, `__src`, `__by`, `__when`) and the tokens `--req-meta-src-w`, `--req-meta-by-w`, `--req-meta-when-w` are removed here, because that line no longer exists; its "Raised by" alignment work on `StateCell` is moot: the row no longer draws that note (`StateCell` is untouched). | `components/EvidenceRequests.tsx` (`requestRows`), `requests/requestText.ts`, CSS `.s1-reqtree-request > .s1-reqtree-title`, `.s1-req-last__by`. Tests: `tests/requestsPage.test.tsx` › "a request row says each fact once" |
| 12.2 | Verification, Recalculation inputs: "N values awaiting review in M documents", folded behind Show, one row per document (name opens it, count of what is open; a multi-record file reads "14 records"); the repeated sentence is gone; the GWP set is said once (Method group) | FRONTEND-ONLY | done (branch `fe-backup/d-ui-cleanup`, not merged). The card opens on load when anything awaits review, as it already did when an input was needed. The fields waiting in a document are on the count's hover. | `components/RecalculationInputs.tsx` (`AwaitingReview`). Tests: `tests/recalculation.test.tsx` › "values awaiting review" |
| 12.3 | Document review: the list and the review panel fold to their edge and come back with one click, remembered per person; the filler lines under the file name go; the colour key is the swatches on the state counts, said once; the counts, key and card sit in one column; the AI's facility suggestion is a line of text, not a boxed control | FRONTEND-ONLY | done for Extraction review (branch `fe-backup/d-ui-cleanup`, not merged). Not done: the summary document review (`SummaryDocumentReview.tsx`) has no fold buttons (its subtitle is removed). The remembered choice is `localStorage` `s1.review.panes.<login>`. | `components/ReviewPanes.tsx`, `components/ExtractionReview.tsx` (grid, `PaneToggle`, `DocumentKey`), CSS block "Document review (9 Dec)". Tests: `tests/reviewPanes.test.tsx` |

**Waiting on the backend (Thanishque's tickets):**

| Ticket | Frontend work waiting | Live? |
|---|---|---|
| B-1 | Highlighter and "+ Add a value" (1.1, 5.1) | yes; wired on `fe-backup/b-live-wiring` |
| B-2 | Nothing (2.2) | no changelog entry; merged in #518 (`b726ce7a`) |
| B-3 | Nothing: refusal sentences shown as sent (2.6) | yes |
| B-4 | Nothing: server sentences shown as sent (4.2d); tests and mocks (10.5) | yes |
| B-5 | Reply file preview (5.2) | yes; wired on `fe-backup/b-live-wiring` |
| B-6 | Findings count from the tree (4.9b) | yes; not wired: see decision 18 |
| B-7 | Activity Setup rows (4.9e) | yes; "×N" wired on `fe-backup/b-live-wiring` |
| B-8 | Ask Sustentra on real data (4.8, 9.M1) | yes; wired on `fe-backup/b-live-wiring` |
| B-9 | Word and email original layout | yes; wired on `fe-backup/b-live-wiring` |
| B-11 | Line sets fuel type: `fuel_type_source`, `fuel_type_flags` | yes; wired on `fe-backup/b-live-wiring` (Data point review rows, `fuelTypeNotes`) |
| R-1 | "Examined by" picker (9.H2) | yes; wired on `fe-backup/b-live-wiring` |
| R-2 | Removes the old demo evidence routes; nothing calls them today (per audit 6 Dec, not re-checked) | no |
| R-3, R-4 | Output's emission factor sources (9.H3), Scope 2 source item (10.4) | yes |
| R-5 | Send requests with the edited message (9.H5a) | yes; wired on `fe-backup/b-live-wiring` |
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

## 12. Methodology review, box by box (backup branch `fe-backup/c-methodology`, 9 Dec 2026)

Source: Claire's Methodology sheet (8 Dec), `docs/api-contracts/methodology-review.md` and the changelog entries "Methodology review: PR 1 of 4" and "PR 2 of 4". Files: `components/BackendMethodologyReview.tsx`, `api/methodologyReview.ts`, `api/activity.ts`.

| # | Item | Status | Evidence |
|---|---|---|---|
| 12.1 | The page is drawn from `boxes[]` (11 boxes, server order); a box with `shown: false` is not drawn; each catalog field has a `box`. A server that sends no `boxes` gets one box per group. | done | `BackendMethodologyReview.tsx` (`boxViews`). Test: `tests/methodologyBoxes.test.tsx` |
| 12.2 | Box header: Add to request, Note, History, Accept. Source is a button on each line (FE01), shown only where the suggestion names a page or cell. | done | `boxRequestTarget`, `BoxHistory`, `acceptWholeBox`, `sourceTarget`. Test: `tests/methodologyBoxes.test.tsx` |
| 12.3 | Accept on a box: `POST .../boxes/{box}/accept`; each `skipped[].reason` shows by its row; a 409 shows its message (also `busy_try_again`). | done | `acceptWholeBox`. Test: `tests/methodologyBoxes.test.tsx` |
| 12.4 | History on a box: `GET .../boxes/{box}/history`, newest first: item, from → to, by, when. | done | `BoxHistory`. Test: `tests/methodologyBoxes.test.tsx` |
| 12.5 | Add to request on a box: `POST /requests`, `source.origin: "methodology_row"`, `fieldKey = request_key`, `itemLabel` = the box label. Note on a box: `methodology_section`, `target_key = notes_key`. | done | `boxRequestTarget`. Test: `tests/methodologyBoxes.test.tsx` |
| 12.6 | Fields: Scopes covered (three options, from the catalog), instrument types as text, Base year (`year` kind: a number input from 1990 to the year the reporting period ends), source records "Other" with the server's 422 sentence shown under the editor, `unplaced_notes[]` as "Notes on sections no longer shown". | done | `ValueEditor`, `periodEnd`. Test: `tests/methodologyBoxes.test.tsx` |
| 12.7 | Removed (Claire's sheet, 8 Dec, approved by Thanishque): the line menu with "Mark for client follow-up" and "Assign to" (FE02); the "Edited" badge and "Corrected by" text (FE04, now a corner marker); "Add value" (FE10); source and status columns (FE11). In REMOVED.md. | done | `FieldRow` |
| 12.8 | Activity filter: `methodology_box_accepted` ("Methodology box accepted") in the Methodology filter. | done | `api/activity.ts`. Test: `tests/activityDrawer.test.tsx` |
| 12.9 | Not built (waits on Claire): the EF source list (Database / Year / Issue, "+ Add source"), Issue and Resolve, edit-clears-acceptance, the facility shares table. Those rows work as before. | waiting on Claire | none |
| 12.10 | Said once (Thanishque's UI feedback, 9 Dec; branch `fe-fix/methodology-summary-once`): the summary card no longer ends with "N values suggested, waiting for review" (the header keeps its count), and its title reads "Summary of <file> · <date>", without "read by Sustentra's AI". Both in REMOVED.md. | done | `components/MethodologySummary.tsx`. Test: `tests/backendMethodologyReview.test.tsx` |
| 12.11 | Final clean-up (Thanishque's UI feedback, 9 Dec; branch `fe-fix/final-cleanup-9dec`): the Requests page no longer has the sentence "Every request and reply for this engagement, for your team and the client, in one place." under "Requests" (approved removal, in REMOVED.md). | done | `components/EvidenceRequests.tsx`. Test: `tests/__snapshots__/requestScreensFixtureParity.test.tsx.snap` |
| 12.12 | Requests list columns: Request takes the leftover width; Status 160px, Replies 64px, Last activity 112px, row menu 48px (was 176, 88, 120, 56), so a request's text shows longer. The one-line ellipsis stays for very long text. Existing tokens only (`--req-col-*`). Not measured in a browser: the dev server would not start from the worktree's linked `node_modules`. | done | `styles/sustentra-tokens.css` (`--req-col-*`) |
| 12.13 | GWP note in Verification's Method group reads "AR5 (default). Change it in Methodology review." (was "AR5 (default — not set in Methodology review). Change it in Methodology review."). The page drops the server's " — not set in Methodology review" tail; any other label shows as given. The demo backend says "AR5 (default)". In REMOVED.md. | done | `components/RecalculationInputs.tsx`, `demo-backend/methodology.ts`. Tests: `tests/recalculation.test.tsx`, `tests/calculationPanels.test.tsx` |
| 12.14 | The send button in the request send window reads "Record as sent" when Setup has no client contacts, the same as with nobody ticked (it read "Send"). Nothing is emailed either way. | done | `components/EvidenceRequests.tsx` `SendPanel`. Test: `tests/sendRequestsMessage.test.tsx` |
| 12.15 | Tester-run clean-up (9 Dec; branch `fix/ui-cleanup-9dec-tester`): the empty Engagement card uses the same two-column grid as the other setup cards; the Create button matches the input height (`--setup-control-h` is `--input-h`, was 2.5rem); the switcher shows the engagement name, never "?"; the Dashboard picture has no "Type?" tag; the upload summary no longer counts system files; upload rows show the file name (full path on hover) and one count at a time. In REMOVED.md. | done | `EngagementPicker.tsx`, `S1Chrome.tsx`, `DashboardScreen.tsx`, `UploadDialog.tsx`, `utils/expandUploads.ts`. Tests: `tests/engagementPicker.test.tsx`, `tests/expandUploads.test.ts` |
| 12.16 | Coverage chart (Supporting documents line): a month waiting for review shows no figure over its bar (was "?"). In REMOVED.md. | done | `components/SupportingSchedule.tsx` `barValue`. Existing chart tests pass (`tests/evidenceTree.test.tsx`); no new test |
| 12.17 | No "?" stands in for missing data (product owner, 9 Dec; branch `fix/no-question-mark-placeholders`): a missing end of a period reads "end not read" or "start not read" (`periodAsData` and `readablePeriod` in `utils/formatPeriod.ts`, used by `adapters/reviewValueAdapter.ts` and the demo `recalcDataCalc.ts`); a person with no name or email shows an empty avatar (`S1Chrome.tsx`, `ExtractionReview.tsx`). The Coverage chart "?" is PR #572. The backend still sends "?" as `initials` for a nameless actor (`backend/app/services/activity_log.py:459`). | done | Tests: `tests/reviewValuesAsPrinted.test.tsx`, `tests/reviewFollowups.test.tsx`. |
| 12.18 | Data quality findings are one line each (Verification: Recalculation inputs "N needed" and Data quality checks; Evidence record flags): a short label from the server (`title`), the documents as compact links (ellipsis, full name on hover, first two then "+N"), the action (Review, or Not a duplicate / Separate meters), and "Details" for the full sentence. More than five fold behind "Show all N". Without `title` (older backend) the sentence shows as before. The second resolve button reads Separate fill-ups (vehicle fuel), Separate service entries (refrigerants) or Separate meters (bills); the value sent is unchanged. The facility Cause paragraph names findings by title with a count ("Bill crosses period edge (2)"), the sentences stay in Data quality checks. The Recalculation inputs header is a headline row (title and chips) with the factor set and tolerance on one muted line under it | FRONTEND-ONLY (needs backend `title`, `document_refs`) | done (branch `fix/findings-compact`, 9 Dec, draft PR). Folded behind Details, not removed: the sentence of each finding; the check name and Q code that headed each row in Data quality checks is replaced by the title. Supporting documents Issue column and the workpaper Warnings sheet unchanged. | `components/FindingLine.tsx`, `QualityChecksPanel.tsx`, `RecalculationInputs.tsx`. Tests: `tests/qualityChecks.test.tsx` › "compact finding lines"; `tests/recalculation.test.tsx` › "shows a possible duplicate as a label" |
| 12.19 | Supporting documents loads in a handful of requests, whatever the number of documents (branch `perf/supporting-documents-batch`). `listWorkspaceEvidence` reads the documents list and one `GET /engagements/{id}/documents/review-state` (each document's latest run, latest read and decisions) instead of three reads per document; a document not read yet has `null` there, not a 404 that is asked again. The shared read `api(path, { share: true })` lets the notification count, the evidence tree and the automatic-read status join a request already on its way instead of repeating it; a write drops the list. Nothing visible changes. | done | `api/s1Backend.ts`, `lib/api.ts`. Tests: `tests/s1Backend.test.ts` (36 and 300 documents: 2 requests) |
| 12.20 | Methodology review without filler (Thanishque, 9 Dec, in chat: "AI slop ... make it readable"; branch `fix/methodology-clean-and-prefill`; 12.16 to 12.19 are on `release/ui-9dec`). An empty value shows nothing, never "Not detected" / "Not checked yet" / "Not decided yet" or a lone "—"; a box with no value at all says "Nothing found yet." once; "N suggested, waiting for review" shows only when N > 0; the entity table's "Review · x of y" only when there are entities. Values the server makes from Engagement setup or the supporting documents (`suggestion.origin` `setup` / `evidence`) are pending suggestions that still need Accept, labelled "From Engagement setup" / "From supporting documents" (with the documents, opening on click), not with the AI marker. The gas lines keep "Not mentioned" (one of their own answers). In REMOVED.md. | done | `components/BackendMethodologyReview.tsx`, `components/ProvenanceLabel.tsx` (`from`), `api/methodologyReview.ts`. Tests: `tests/methodologyClean.test.tsx`, `tests/backendMethodologyReview.test.tsx` |
| 12.21 | The "Set aside" fold in the Evidence tree shows the server's sentence for an exact copy of an uploaded file, "Exact copy of <file name>" (`set_aside[].reason_text`), with the original's file name opening that document (`duplicate_of.document_id`); an entry without `reason_text` shows its `reason` as before (branch `fix/b6-exact-duplicate`, API in `docs/api-contracts/supporting-documents.md`). A "Count this file anyway" control is a follow-up. | done | `components/EvidenceTree.tsx`, `api/evidenceTree.ts`. Test: `tests/evidenceTree.test.tsx` |
| 12.22 | An edit waits for Accept (MVP-436, backend PR #591; Claire, 9 Dec, answers 1, 7 and 9). A Methodology value with status `edited` shows its value with a "Waiting for Accept" chip and an Accept button, counts in the header's "N waiting for review" and stays under "Needs review"; it counts for nothing until Accepted (the entity "Review · x of y" count, the summary's current value and Add to requests' "what the row holds" use accepted values only, and an edited row holds nothing, not the AI's suggestion; a waiting edit shows no "AI" mark; on the summary document page a waiting edit is "to review" and a re-accepted edit is "corrected"). Accept on it (field and box) keeps the edited value; the small "edited" marker shows while the status is `edited` and after Accept (`decision.edited`). All seven gas rows always show (`required: true`, no `shown_with_any`). The demo backend follows the same rules (edit gives `edited: true`; Accept and box Accept take an edited field; an edited Yes does not reveal the market-based rows until accepted). The gas rows hidden together are in REMOVED.md. | done | `components/BackendMethodologyReview.tsx` (`waiting`, `wasEdited`, `needsAccept`), `components/MethodologySummary.tsx`, `api/methodologyReview.ts`, `demo-backend/methodology.ts`. Tests: `tests/backendMethodologyReview.test.tsx` (an edit waits for Accept), `tests/methodologyBoxes.test.tsx`, `tests/demoBackend.methodology.test.tsx` |
| 12.23 | Results and Calculation show the server's new reason `row_names_other_facility` in words: "The whole document was placed on one facility, but this row names another." with the hint "Remove the document's facility choice, or move it to the facility its row names, in Supporting documents." (branch `thanishque/fix-multisite-placement`, #597; API in `docs/api_contract.md`). Moving a single row of a two-site document is a follow-up for Debo (`notes/debo-handoff-multisite-placement.md`). | done | `api/recalculation.ts`, `components/CalculationPanels.tsx`. Test: `tests/demoBackend.unassigned.test.ts` |
| 12.24 | Staging cleanup of Methodology review and Setup (14 Dec, from `notes/staging-cleanup-brief-14dec.md` and the audit). The facility list (name, address, grid region, account and meter numbers, "Found on uploaded bills") is the `FacilitiesEditor` card moved unchanged into the Organizational boundary box as "Facilities in the organizational boundary", with its own save line (`SaveStatus` section `facilities`); it saves through the engagement PATCH. The Entities table stays (shares still come from entities until PRO-20), with its facilities edited in the row. Removed from the page: the AI read button, its dialog, spend and status lines, the summary, the waiting count, the Show filter, "Add an item", loose Add buttons, "Nothing found yet.", the added-to-requests line, the page ⓘ; per line: AI marker, "From ..." line, status chip, Source, Accept, Edit, Reject, Requested chip. A value edits in place (dropdown, or click the value). Source, Add to request, Note, History and Accept sit under each box. Each line has Revert (disabled until it has something to return to) and keeps its own Note. A must-appear line with nothing says "Not detected". The summary-document side panel keeps the `list` layout unchanged. | done | not built: Issue and Resolve, the share per facility, the weblink, separate Scope 1 and Scope 2 factor boxes. Tests: `tests/methodologyCleanup.test.tsx` |
| 12.25 | Verification cleanup to Claire's stationary panel (14 Dec): the Recalculation inputs box, its data quality list and the "not counted" notice are off the page (`SHOW_RECALCULATION_INPUTS_BOX`, `constants/features.ts`, false). The five inputs with no other screen show as one compact line by the row that needs them, only while needed: EPA fuel choice (Stationary or Mobile row), refrigerant GWP (Fugitive), steam heat content (Steam), renewable energy certificates (market-based Electricity with none entered) and a missing reported total. Mobile combustion opens no calculation panel. The Stationary row opens Claire's panel (Fuel / Facility · unit / Reported / Recomputed / Difference; per line: Calculation method, Step 1 Record / Company values / Recomputed with a disabled "+", Step 2, Step 3 per gas with the Equation dropdown, Results, Total, Review and Notes). Step 1 has no Evidence or Review column anywhere. Round 1 (14 Dec): open duplicate/overlap flags show as one line by their row with the same resolve actions; every needed input stays by its row once saved (change or clear); the stationary panel keeps the Emission factor source and Heat content source dropdowns, Edit company figures (Step 1 header), Register finding (footer) and a summary-filled layout while the trace loads or fails; Accept marks only that line (the Results fuel row once every line of the fuel is accepted); Record examination and Register finding stay on the other drawers and panels; the method pill is the backend's. Removed from the drawer and panels: Checked by system, the client-totals note, status words in Difference cells, the flag sentences and step notes. Electricity, Fugitive and Steam panels keep their layout. | FRONTEND-ONLY | done (branch `thanishque/staging-claire-verification`). Needs backend: per-gas share-adjusted Results, the Step 1 "+" (the company-workbook API exists but nothing reads a workbook yet), a data-source tag per line. | `NeededInputs.tsx`, `calc-trace/StationaryTrace.tsx`, `CalculationPanels.tsx`, `VerificationWorkspace.tsx`. Tests: `tests/calculationPanels.test.tsx` |
