# Frontend integration: after the demo-site merge (30 Nov 2026)

For Debo. His ask was to bring the demo-site UI into staging without breaking it, so he can branch from staging. That is done (#401, #402). This page covers four things:
- what changed when demo-site was merged into staging;
- the design calls that are still open;
- the places where the screens don't yet match the backend;
- the wiring that's left to do.

Each item links to the contract file that defines the endpoint. Read `flows.md` first if you haven't.

## 1. How to work from now on

- **Branch from `staging` and open PRs into `staging`.** `demo-site` is merged and retired as a working branch. Don't build on it again.
- Run `npm run lint`, `npm run typecheck`, `npm test -- --run` and `npm run build` in `frontend/` before every PR. CI runs the same steps plus the Playwright smoke tests (`frontend/e2e/`).
- If you change a label, button name or dialog title the e2e specs use, update `frontend/e2e/*.spec.ts` in the same PR. Docker isn't required locally; CI runs e2e for you.
- Every user-facing mention of the AI says **"Sustentra's AI"**, never "Claude" or a model id. A test enforces this.
- Behind feature flags: coverage (`SHOW_COVERAGE`) and some Setup sections (`SHOW_SETUP_*`). Tests that need them mock them on.

## 2. What was merged

| PR | What | Notes |
|---|---|---|
| #401 | Debo's UI restyle (demo-site #384, 99 commits) | Demo's look, with staging's behaviour ported in. |
| (PR 2) | Claire's flow changes (demo-site #392, W-01..W-13) | Claire's flows win where they deliberately change a screen. |

Staging features that were kept through both merges:
- calc panels C1–C9 and reviewer actions;
- provenance labels;
- fuel rename and delete;
- folder and zip upload;
- Setup save states;
- facility account and meter numbers;
- vehicle groups;
- Assign to…;
- windowed lists for 500 documents;
- AI re-read states;
- coded 409 handling.

Fixes made during the merge:
- **Live Accept all no longer overrides a mid-run Reject or Correct.** Its cards sit in the save queue until the run ends.
- **Materiality input** is limited to 4 decimals, with no exponent notation.
- **Team `initials`** follow the contract.
- **Close request (live)** asks what answered it and sends `link` and `note`.
- **General-folder keys** accept `<category>:general`.
- **Reply-file Save to** sends a `client_upload_id`.

## 3. Design and product calls still open (Debo, with Claire)

The merge kept staging's version, or took W-xx's, as noted. Confirm each one or change it:

1. **Supporting schedule layout.** Demo had a side-by-side band of coverage and identifiers. It's stacked now, because a spec test requires the order.
2. **Evidence page blocks.** Demo's summary row, "N unassigned documents" card and collapsible Supporting section aren't used. Staging already splits Evidence into two tabs with folders. The unused CSS is still in `s1-workpaper.css`.
3. **Documents on a calculation line.** Demo's compact row isn't used, because it would hide re-read and Try again, the AI facility suggestion and the also-in paths.
4. **Accept all on a document.** It shows one count, "N values need a look first". Staging's warning-reason line is kept beside it. Keep it or drop it?
5. **Dashboard items.** "Data points waiting for review" and "need a choice" are now hidden with coverage (SHOW_COVERAGE). Is that right?
6. **Requests header.** The "N values waiting for review" banner is gone in W-04's layout.
7. **Setup team rows.** Rows show Name, Initials and Title, with no login visible. The "Invited…" hint is the Name field's tooltip. Setup has no tabs.
8. **Red dot on "Supporting evidence".** There's no header to carry it under the tabs layout. Dots start at the scope.
9. **Wording that wasn't renamed.** "Facility name in Setup" and the placement note "… is not in Setup. Choose the facility." Renaming the placement note needs a backend change too, because the wording is shared with `backend/tests/fixtures/facility_placement_cases.json`. Ask me.
10. **Note buttons.** They sit in the row actions and the group bar. The single calculation panel on the schedule has none.
11. **Close request.** Live asks for a link and a note; the demo closes in one click. Pick one behaviour.

## 4. Screens that don't match the contract yet (fix in frontend)

These run today, but they send or expect something different from the backend.

| # | Screen | What the frontend does | What the contract says | Contract |
|---|---|---|---|---|
| 1 | Setup, client contacts | Only `clientContact` (the first contact) is saved; `clientContacts` isn't in `SETTINGS_KEYS` (`api/engagements.ts`). | Up to 25 `clientContacts`, each with a server `id` to send back, plus `title` and `phone`. | engagement-setup.md |
| 2 | Accept all | Loops the per-value accept. | `GET …/documents/{id}/accept-all/preview` (`would_accept`), then `POST …/accept-all` with `expected_count`. | supporting-documents.md |
| 3 | General folder | `TreeCategory.general` type lacks `label`, `kind`, `feedsCalculation`. | `{key: "<category>:general", label, kind: "general", feedsCalculation, counts, documents}`. | supporting-documents.md |
| 4 | Reply file Save to / Replace | Uses the document upload route and records `supersedes` locally. | `POST …/replies/{reply_id}/files/{file_id}/save` (`folder_key`, `new_folder_label`) and `…/replace` (`document_id`); `GET …/placement-suggestions`. 409 `already_placed`. | requests.md |
| 5 | New request | `origin: "expected_item"` (works today). | `origin: "requests_tab"`, `source.itemLabel` = title, optional `category` node key. | requests.md |
| 6 | Requests tree keys | `doc:unassigned`, `mr:unassigned`, `doc:general:<scope>:<category>`, … | `root:<tab>`, `<category>:general`, `methodology:<group>`, `verification:scope:<scope>`, `verification:<category>`, `cat-<12 hex>`. | requests.md |
| 7 | Sign-off and notes targets | `methodology:page`, `verification:box:<key>`, `{screen, key: "field:<id>"…}`. | `target_type` (`page`, `verification_block`, `calc_line`, `methodology_field`, `methodology_section`, …) plus `target_key`. Sign-off has `stale` / `stale_parts`. Note edits are server versions; deletes are tombstones. | comments-and-signoff.md |
| 8 | Locked categories | No lock; every number is shown as a figure. | Locked lines, nodes and outputs have null figures and `status: "locked"`; partial ones have `excludes_locked`. Say "Not in scope for this engagement", never "0" or "No reviewed evidence". 409 `category_locked` / `category_check_failed`. | locked-categories.md |
| 9 | Stationary calculation panel | `calcTrace.ts` types and `__fixtures__/calcTraceStationary.json` predate BE-11a. | Adopt the new optional fields (and refresh the fixture): `results.share_adjusted`, trace blocks `results.gas.<gas>.mass` / `.co2e` / `.biogenic` and `results.gas_total`, `TraceBlock.display_name`, `Column.display_unit`, `TraceResult.display_unit`, `TraceInput.depends_on` and `Choice.depends_on` (purple). Differences only on `is_result` columns. | verification.md |
| 10 | Evidence default placement (BE-15h) | The demo backend has no General default (a bill with a known category but no line goes to Unassigned), and still returns the old 409 text "Move it back to Unassigned first" on a hand-moved document's facility placement. | A bill with a known category but no line is filed in `<category>:general` with the row flag `placed_by_category`; a locked category's bill is in Unassigned with `category_locked`. The 409 text is now "Move it back to where it was filed first". | [changelog](changelog.md) BE-15h |
| 11 | Bills across or outside the reporting period (BE-11k) | `recalculation.ts:890-891` says a crossing bill "was prorated by days" (`prorated_to_reporting_period`) and a bill outside the period "was left out" (`outside_reporting_period`). The Results "left out by period" list reads `excluded` items with that reason (`:1433`). | Both texts are now wrong: nothing is prorated and nothing is left out by date. Line flags are `crosses_reporting_period` ("counted in full as accepted") and `counted_outside_reporting_period` ("counted because you accepted it"). Bills outside the period are no longer in `excluded`; they are in the new top-level `outside_period_items` (an open item to look at, which never makes a category incomplete). Step 1 rows carry `operator` (`"+"`/`"−"`), `date_missing` (red dot), `crosses_period`, `outside_period`, `period_boundary`. A line, fuel or facility whose net activity is 0 or below has no figure and a `needs_input` item of kind `negative_activity_total`. **Changed again 9 Dec 2026:** a crossing bill counts its days inside (`share_in_period`, `counted_quantity`; the schedule's `counted_share` says "14 of 31 days"), a bill wholly outside counts zero ("Outside the reporting period: not counted"; flag `not_counted_outside_reporting_period`, Q-005 trigger `cross_year_counted_in_part`). Both texts above ("counted in full", "counted because you accepted it") are wrong again. | changelog.md (9 Dec 2026, BE-11k) |
| 12 | Share-adjusted totals (BE-11b) | The demo backend (`frontend/features/s1/demo-backend/recalcDataCalc.ts`) still adds the pre-share lines and applies the share on the line only; the export Detail sheet lists the records of facilities below 100% or outside the boundary with no share or boundary marker. | Category, scope and inventory totals now add each line after its share. Show `consolidated_share_source` (Methodology review, or Setup), `excluded_from_boundary` and `share_unmapped` (`consolidated_share_pct`, `results.total_co2e_t` and `results.share_adjusted` are null for an unmapped line, so never format them as numbers without a null check: show "no entity yet" and a way to map it with `PUT …/consolidation-mapping/{facility_id}`). The trace's share input `kind` is `reviewer_entered` for a Setup share and its `source.kind` is `derived`; `methodology` only when it comes from Methodology review. New open items in `needs_input`: `consolidated_share_unmapped`, `moved_across_share`, `certificates_vs_boundary`, `consolidated_share`. The demo backend is yours to change; the Detail sheet marker is a backend follow-up once you say what you want shown. | methodology-review.md, changelog.md |
| 13 | Setup create form, Verification and Output screens (BE-15a) | The create form sends `null` for a blank date (`features/s1/api/engagements.ts:97`). Results show no banner for a missing period. | Keep requiring both dates in the create form and in Setup, and show `setup_open_items` (`reporting_period_missing`) on Setup. The backend no longer forces them at create (a name-only create is a draft with no period), but clearing a set date is `422 reporting_period_required`. Show the recalculation's `period_blocked` sentence as a banner, the same way `gwp_blocked` is shown, and read null figures as "not calculated", never 0. The export answers `409 reporting_period_required`. | engagement-setup.md, verification.md |
| 14 | Documents read in part (C-1) | Nothing is held back. | `partly_read` / `partly_read_reason` on documents; accept all skips them (`partly_read`); `incomplete: true` + `incomplete_documents` on totals that hold their accepted values, and `partly_read_documents` on the recalculation; export and sign-off answer 409 `partly_read_documents` until each is re-read in full, withdrawn or accepted "as is" (`POST …/documents/{id}/partial-acceptance`, note required). Say "incomplete" beside the figure. | changelog.md (C-1), supporting-documents.md |

## 5. Screens on demo data only (wiring to do)

These work in the demo and have no live wiring yet. The backend for all of them is on staging.

| # | Flow | Endpoints | Contract |
|---|---|---|---|
| 1 | Request threads, replies, attachments (W-05) | `GET …/thread`, `POST …/replies` (multipart, `Idempotency-Key`), `POST …/requests` with files (multipart `payload` + `files`, DA-2), `DELETE …/replies/{id}`, file download, preview and page image | requests.md |
| 2 | Requests tree, user categories, moves (W-04) | `GET …/requests/tree`, `…/request-categories` CRUD, `POST …/requests/{id}/category` | requests.md |
| 3 | Reply-file preview, Save to, Replace (W-07) | placement-suggestions, preview, `pages/{n}/image` | requests.md |
| 4 | Arrivals, superseded rows, red dots (W-08) | `GET …/evidence/arrivals`, `POST …/evidence/arrivals/dismiss`; the tree's `fromRequest`, `valuesToAccept`, `supersededDocuments`, `pendingFromRequests` | supporting-documents.md |
| 5 | Internal notes (W-09) | comments API | comments-and-signoff.md |
| 6 | Reviewer sign-off (W-10) | `POST/GET …/signoffs`, `…/signoffs/history` | comments-and-signoff.md |
| 7 | Reopen / close a request again | request status endpoints | requests.md |
| 8 | Client contacts after the first | see §4 row 1 | engagement-setup.md |
| 9 | Requests nav "awaiting your review" count | `statusCounts.awaiting_review` on the tree | requests.md |

Demo materiality surviving a reload is demo state by design, so there's nothing to wire.

## 6. Small known issues (not blocking)

- Coverage is still fetched on the Requests page while it's hidden.
- Client contact rows are keyed by index.
- Two typography tests follow demo's looser design standard (8 sizes, 4 weights).
- Dashboard intake card opens Evidence and shows 0% where it used to show <1%.
- Upload header counts and batch-list counts use different words.
- About 60 CSS classes match no markup.
- `app/error.tsx` is unstyled.
- Setup tabs (if they return) need tabpanel roles and arrow keys.

## 7. Sign-in throttle (backend PR for security sweep M2/M4), for Debo

- The org audit log (`frontend/features/admin/AuditLog.tsx`) needs a label for the new event `login_throttled` (for example "Sign-in paused"). `account_locked` is no longer written (keep the old label for existing rows). The engagement activity log already lists `login_throttled` as an event no engagement owns.
- `Retry-After` on a sign-in `429` is now the exact wait in seconds: show "Try again in N minutes" from it.
- The code screen must not promise 3 fresh tries after "Resend code": a challenge ends after 3 wrong codes in all, resends included. After that, send the user back to step 1.
- A `429` on the password step can also mean the user's wrong-code budget is spent (only shown after the right password). The body is the same: `Too many failed attempts. Try again later.`
