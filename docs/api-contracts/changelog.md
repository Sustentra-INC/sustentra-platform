# Changelog

## BE-11k: Step 1 records are what the user accepted

No route is new or renamed. This **changes numbers on purpose**, only for bills that cross or lie outside the reporting period (bills inside it give identical output). "The system flags, the user decides; only what the user accepts counts."

- No proration: a bill that crosses the reporting period counts its full accepted quantity (before: the share of its days inside). `share_in_period` is always `1` and `counted_quantity` equals `quantity`; both keys stay. The flag `prorated_to_reporting_period` is replaced by `crosses_reporting_period`. Step 1 rows of steam and fugitive lines carry the same keys, and their trace sums show a `−` term for a negative record.
- No automatic exclusion: a bill wholly outside the period counts as accepted too (before: left out and listed under `excluded` with `outside_reporting_period`; that list no longer has these). The line flag is `counted_outside_reporting_period` (never read as left out). The response gains `outside_period_items` (kind `outside_reporting_period`, with the bill's dates and the reporting period): an open item to look at that never makes a category incomplete, because the user decides. Data quality finding `Q-005` includes these bills (`outside_period_counted`, warning).
- Each Step 1 row of `calculation_lines[].step1.rows[]` gains `operator` (`"+"` or `"−"`), `date_missing`, `crosses_period`, `outside_period` and `period_boundary` (`service_start`, `service_end`, `reporting_start`, `reporting_end`, `days_inside`, `days_total`; `null` when neither flag is set). `date_missing: true` is a record with no date that the user accepted: it counts, and the screen shows the red dot. The Evidence flag itself is a later ticket.
- Negative records (credits, corrections, stock changes) are allowed and count with their sign. In the trace, `trace.inputs["activity.total"].rows[]` gains the optional `operator` (`"−"`), `date_missing`, `crosses_period`, `outside_period` and `period_boundary`, each left out when usual; the Step 1 sum has a `"−"` term at the record's size, and the first term keeps its sign. A calculation line (fuel × facility, vehicle group, electricity × facility, steam facility) whose accepted records net to 0 or below has no figure and counts in no category, whatever the other lines hold (a credit never offsets another facility). Judged per line, and again after the reviewer's stored line decisions. The line stays in `calculation_lines` with its Step 1 rows, `results: null`, `status` and flag `negative_activity_total`; `needs_input` gets an item of kind `negative_activity_total` (key = the line key, with its category), so the category reads incomplete. The rest of the recalculation returns as usual (before, electricity at 0 or below raised a 500). The API still answers 409 to an edit that leaves a line at 0 or below.
- Deciding one record of Step 1 (`activity.total/<row>`) takes a negative number (never 0); the total itself still takes a number above 0.
- Only accepted values count: the unit now comes from the accepted quantity or an accepted `activity_unit`, never an unaccepted one. A value with no unit or that is not a number is still refused (`needs_input` kind `quantity`).
- Data quality finding `Q-005`: trigger `cross_year_without_allocation_support` is now `cross_year_counted_in_full`, its detail is `days_inside`, `days_total`, `share_percent`, `counted: "in_full"` (the `allocation_method` key is gone); the workpaper's Sources note and Findings labels say the same. `month_coverage` (Data Point Review's month strip) is display only: it still spreads a value over its days and clips to the reporting period, and feeds no total.
- Locked categories (BE-14) are unchanged.

## BE-11j: notes on each box of a calculation line

No route is new. Additive: comment `target_type` `calc_box` (`target_key` = the `notes_key` of the trace block, never built by the client), checked on create against the boxes the last trace read kept (cheap; after the double-submit check) (`calc_line_not_found`, `calc_box_not_found` 404; `invalid_target_key` 422; `category_locked` 409 for a locked line). `GET …/recalculation/lines/{line_key}/trace`: every block gains `notes_key` and `notes_count` (live notes on that box; one query per response; never any text). All comment creates: 200 an hour per person, then `429 too_many_comments` with `Retry-After`. Activity feed: `target_type=calc_box` filter and a sentence for it. Migration `0043_comment_calc_box` (the target-type CHECK; its downgrade refuses while any `calc_box` note exists and never deletes notes). See [comments-and-signoff.md](comments-and-signoff.md#comments).

## BE-11a: stationary combustion panel shape

No route is new or renamed. Additive, stationary lines only (nothing existing changes, nothing is rounded). `GET …/recalculation` and `GET …/recalculation/lines/{line_key}/trace`: `results.share_adjusted` (`mass_t`, `co2e_t` per gas in the order CH4, N2O, CO2, and `biogenic_co2_t`); trace results blocks `results.gas.<gas>.mass`, `results.gas.<gas>.co2e` and `results.gas_total`; `TraceBlock.display_name` (the total is named "Total mtCO₂e of <facility or vehicle> / <fuel> / <scope>"); `Column.display_unit` and `trace.result.display_unit` (`mt`, `mtCO₂e`); `TraceInput.depends_on` and `Choice.depends_on` (`method`, `ef_source`, `gwp_set`, `share`) for the Methodology purple. Category, scope and roll-up totals are unchanged (BE-11b). See [verification.md](verification.md#get-apiv1engagementsengagement_idrecalculationlinesline_keytrace). Tagged `[merging]`.
## BE-11f: emission factor sources

No route is new. Additive: `GET /api/v1/reference/recalculation` gains `ef_sources`, the emission factor sources loaded by id (`epa_ghg_hub_2025` is the default, `epa_ghg_hub_2024`, `epa_40cfr98_subpart_c`) with edition, file digest and fuel count. Nothing selects a source yet; `dataset`, `stationary_fuels` and every calculation stay on Hub 2025. See [engagement-setup.md](engagement-setup.md#get-apiv1referencerecalculation--live-on-staging).

## BE-11d: open a workbook at a cell

No route is new. Additive: `GET /documents/{document_id}/content` takes optional `sheet` and `cell` (A1), and then returns that sheet's window of rows with `focus`. Codes: `sheet_not_found` (404), `invalid_cell`, `cell_not_found`, `sheet_required`, `focus_not_supported` (422). Callers that send neither are unchanged. See [supporting-documents.md](supporting-documents.md#get-apiv1documentsdocument_idcontent).

## RD-1: long documents are read across reader passes

No route is new or renamed. Additive: processing-run responses and document responses gain `ai_read` (`state`, `parts_done`, `parts_total`, `stop_reason`, `stop_reason_text`, `features`) when Sustentra's AI kept progress reading the document. A run waiting for its next pass is `queued` again. See [supporting-documents.md](supporting-documents.md#processing-runs).

## 2026-11-30: request notifications (BE-10, PR #412)

New request people and notifications, tagged `[merging: PR #412]`. Migration `0040_request_notifications`.

- Requests take `assignees` (team users) and `client_contacts` (Setup contact ids), at create or through `PATCH /engagements/{engagement_id}/requests/{ask_id}/people` (new). Codes: `not_a_member`, `unknown_contact`, `too_many_people`, `nothing_to_change`, `request_closed`.
- `POST /engagements/{engagement_id}/requests/{ask_id}/follow-up` (new): a team reply that notifies the tagged clients again; one per request per hour (`429 follow_up_too_soon`). Codes: `request_not_open`, `no_client_contacts`.
- `GET /engagements/{engagement_id}/requests/activity` (new): every request notification of the engagement, with the email status.
- Client portal: `GET /portal/notifications`, `POST /portal/notifications/{id}/read`, `POST /portal/notifications/read-all` (new).
- New notification kinds `request_assigned`, `request_sent`, `request_reply`, `request_follow_up`, `client_upload`, `client_done`; new `email_status` value `not_sent`. Team notification objects gain `engagement_id` and `ask_id` (additive). The notification hook BE-8 left is now live: a client reply or upload tells the team; `client_done` is supported for BE-8b.
- Sending requests, creating a request with assignees and team replies now create notifications and emails (after the commit; a failed email is `email_status: "failed"` and never fails the action).
- BE-8b's Done button now notifies the team (`client_done`: in-app title "<client name> has finished uploading for <engagement>"; the email is generic, like every email).

## 2026-11-30: client Done button (BE-8b)

One new route, `POST /api/v1/portal/engagements/{engagement_id}/done` (client role only), with the audit event `client_done` and the activity sentence "<client name> marked their uploads as done". Additive: `GET /api/v1/portal/engagements` items gain `lastDoneAt`, and each client contact's `portal` object gains `lastDoneAt`. New codes: `too_many_requests` (429), `note_too_long`, `invalid_note`, `invalid_body`. See [client-portal.md](client-portal.md). Tagged `[live on staging]`.

## 2026-11-30: client portal (BE-8, PR #399)

New [client-portal.md](client-portal.md): client contact invite, resend and revoke, the derived `portal` status on contacts, the `client` role and its central denial, and the `/api/v1/portal` routes (engagements, requests, thread, reply, file download/preview/page image, general upload). New codes: `email_is_team_user`, `client_limit_reached`, `request_withdrawn`, `too_many_uploads`, `upload_failed`. Review round 2: reply files share the 50-per-hour budget; `email_is_team_user` is checked across organizations and `email_is_client_user` guards team invites; reactivating a client counts toward the cap; macro-enabled Office files are `415`. Tagged `[merging: PR #399]`. README, requests.md and flows.md no longer call the portal `[coming]`.

## BE-14 (PR #400): emission category lock `[live on staging]`

Additive response changes; no route is new or renamed.

- Engagement settings take `enabledCategories` (list of category keys, or `null` for all). Sending all seven keys is stored as `null`. A stored list holding no known key locks everything (fails closed). GET engagement adds `enabledCategories` and `categories: [{key, label, enabled}]`. Errors: 422 `unknown_category`, `no_category_enabled`, `invalid_enabled_categories`.
- Evidence and Requests tree category nodes carry `locked`.
- Recalculation: every `calculation_lines` and `calculation_unplaced` entry carries `locked`. A locked category's lines stay in `calculation_lines` as stubs (`locked: true`, `status: "locked"`, `results: null`, `records`). `rollup.nodes` entries carry `locked`; a node made only of locked categories reads `status: "locked"` with `co2e_t: null`, a node that left one out reads `partial` with `excludes_locked`. Inventory totals list what they left out. Certificates do not apply while `contractual` is locked.
- 409 `category_locked` on calc-line decisions, placing a document into a locked line, and a single accept or edit in a locked category. A single accept whose lock check cannot be made answers 409 `category_check_failed`. Accept-all skips with reason `category_locked`.

## 2026-11-30: screen-by-screen guide

Added [screens.md](screens.md): every screen's endpoints in sidebar order, with the frontend wiring status of each call, and the 18 routes no screen uses (all 154 routes are accounted for). Docs only. PR #396 (activity log) is now tagged [live on staging] everywhere.

## 2026-11-29: first version

The first complete contract book, written from the code on `origin/staging` (head `bcbc1e30`, which includes #395) and from three open PRs checked against their branches. Docs only; no application code changed.

### Covered, live on staging

Everything the app serves under `/api/v1` at that commit (152 routes: `python scripts/list_api_routes.py`), including:

- Auth, org users, invites (with `engagement_ids`), org settings, member directory, tasks and notifications, org audit log, provider organizations and spend.
- Engagements and the Setup settings object (BE-1), engagement access and members (BE-9, #390), comments (BE-2), sign-off (BE-3, #391), accept all (BE-4), the Requests tree and categories (BE-5).
- Documents, upload (with `client_upload_id`), batches, processing runs, value review, the Evidence tree and Evidence actions, Methodology review, calculation line decisions, recalculation, trace, schedule, workpaper export and kept copies, workpaper items.
- #395 (BE-6): request threads, replies with files, derived status, tree additions. It merged while this book was being written, so it is tagged `[live on staging]`.

### Covered, merged after the first draft (#397) and still open (#396)

| PR | Area | Tag | Where |
|---|---|---|---|
| #397 (BE-7, merged, `457ec9a3`) | save or replace a reply's file into Supporting documents; arrivals banner; tree additions | `[live on staging]` | [requests.md](requests.md) |
| #396 (BE-12) | engagement activity log and CSV export; three new document audit events | `[live on staging]` | [activity-log.md](activity-log.md) |

Both were checked against their PR branches' code (`git show origin/<branch>:<path>`), not only their PR bodies. #397 branch head when written: `55d51124`; #396: `826dc4c9`. When either merges, change its tags to `[live on staging]`. Both carry migrations that need renumbering when they land; that does not change any route.

### Not covered

- **Client portal** (`feat/be8-client-portal`): still being built. A stub is in [requests.md](requests.md#client-portal--coming). Until it merges, replies are posted by the team only.
- PR #192 (the workpaper-items `PUT` refusing requests with `409`): open, not merged. The book says not to use that route for requests either way.

### Notes on the existing `docs/api_contract.md`

The older `docs/api_contract.md` is not replaced. Where it described a route, the code was read and the code won. Differences found: the `gas:*` Methodology fields are `required` in the code (the older text calls them optional; the optional fields are `boundary:acquisitions`, `boundary:leased_space`, `scope2:instruments`, `calculation:estimation`, `calculation:source_records`); routes are documented at their real `/api/v1/...` paths.

### Checking the book

`python scripts/list_api_routes.py --check docs/api-contracts` exits non-zero when a route in the app is not written in the book as `METHOD /path`. `python scripts/list_api_routes.py` prints the route table. Run it from the repository root with the backend's Python environment.
