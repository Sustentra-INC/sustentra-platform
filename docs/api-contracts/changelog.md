# Changelog

## DA-2: files on request create

`POST /api/v1/engagements/{id}/requests` also takes `multipart/form-data`: `payload` (the JSON body as a string) plus 0-10 `files`, with an optional `Idempotency-Key` header; same limits, type checks and storage as reply files. JSON create is unchanged. The files are the request's opening message: `GET .../thread` `replies[]` gains `opening` (bool; `true` for it, first in the list, not counted in `replyCount`/`fileCount`, `409 opening_files_locked` on delete), served by the existing reply-file routes. A client sees it only once the request is sent. The create response with files gains `openingReply`. New codes: `payload_required`, `unknown_form_field`, `invalid_files`, `request_already_open`, `opening_files_locked`; the reply codes (`too_many_files`, `empty_file`, `invalid_file_name`, `file_too_large`, `unsupported_type`, `invalid_idempotency_key`, `idempotency_key_reused`) apply. Migration `0053_request_opening_files` (`request_replies.opening`; its downgrade refuses while any opening message exists and never deletes). See [requests.md](requests.md#post-apiv1engagementsengagement_idrequests--live-on-staging). Opening files: `409 opening_file_not_placeable` on placement-suggestions, save and replace; never in arrivals. Idempotency keys are per route (`409 idempotency_key_reused` across create and reply). Bodies above about 26 MB are `413 file_too_large`. Unblocks `EvidenceRequests.tsx:420`.
## DA-1: team-only note on a request

No route is new. Additive: comment `target_type` `request` (`target_key` = the request's ask id), checked on create against this engagement's requests (`404 request_not_found`, any state; `422 invalid_target_key`). `GET …/comments/summary` includes request targets. Clients never see these notes and get `404` on every comment route (tested with a client user). Activity feed: "added a comment on a request". Migration `0052_comment_request` (the target-type CHECK; down_revision `0043_comment_calc_box`; its downgrade refuses while any `request` note exists and never deletes notes). Unblocks `EvidenceRequests.tsx:416`. See [comments-and-signoff.md](comments-and-signoff.md#comments).

## BE-15d: date missing red dot, accept-all holds undated records

No route is new or renamed. Additive. `GET …/calculation-lines/{line_key}/schedule`: `rows[].date_missing` and `values[].date_missing` (bool): the record has no accepted or present service period (a rejected period counts as none; a period Sustentra's AI read and nobody has decided is awaiting, not missing). It is a red dot, not a warning: it is not in `waiting_on` or `rejected_fields`, and what counts is unchanged. `GET …/accept-all/preview` and `POST …/accept-all`: new `skipped[].reason` `date_missing` for the values of such a record (unless `include_flagged`), and a new `held` object (count by reason); `would_accept` excludes them. The user can still accept them one at a time. Nothing in the system accepts a value without a user action (regression test). See [supporting-documents.md](supporting-documents.md#get-apiv1engagementsengagement_iddocumentsdocument_idaccept-allpreview--live-on-staging). Calculation-line records get the same `date_missing` in BE-11k.
## 2026-11-30: BE-11b consolidated share and share-adjusted totals

Two routes are new (below), none is renamed. **This changes numbers: totals are now share-adjusted.** `GET …/recalculation` (and the workpaper export, which prints the same figures): `categories.*`, `scope_totals`, `comparisons`, `rollup` and the inventory totals now add up each calculation line after its consolidated share (a facility at 50% counts 50% in its category, in Scope 1 or 2 and in the comparison against the company's reported value; per gas as well, mass and CO₂e, biogenic CO₂ included). Before, they added the pre-share lines and only a line's own `results.total_co2e_t` carried the share. An engagement where every share is 100% is unchanged. Each line keeps its pre-share figures (`results.mass_t`, `gas_co2e_t`, `sum_co2e_t`).

Where a facility's share comes from: (1) with a consolidation approach confirmed on Methodology review, its confirmed entities, the facility matched to its entity by name (case and spacing aside) or by a reviewer's mapping (new, below): Equity Share gives the entity's `equity_share_pct`; Financial Control and Operational Control give 100 when the entity is `included` (Yes) and 0 when it is not (No). A facility that maps to no entity, to several, or to an entity that does not state what the approach needs is **unmapped**: never Setup's share and never 100. Its line has `share_unmapped: true`, `consolidated_share_pct: null`, null `results.total_co2e_t` and `results.share_adjusted` and no trace; it counts 0 in the totals; and `needs_input` carries `consolidated_share_unmapped` (`facility_id`, `facility`, `reason`, `candidates`, `category`), so the category, scope and comparison read as incomplete. (2) Only when no approach is confirmed at all: the share typed in Setup (`settings.recalculation.consolidated_shares`, 100 when none), labelled `setup`.

New routes (migration `0042_consolidation_map_kind`, add-only rows like calculation line decisions): `GET` and `PUT /engagements/{engagement_id}/consolidation-mapping[/{facility_id}]`, the reviewer's mapping of a facility to an entity (audit event `consolidation_mapping_decision`; codes `unknown_facility`, `no_approach_confirmed`, `nothing_to_change`, `state_changed`, `unknown_entity`). See [methodology-review.md](methodology-review.md).

More open items in `needs_input`: `certificates_vs_boundary` whenever certificates exist and an electricity facility is below 100% (certificates are still spread over full consumption and each facility's remainder is taken at its share; whether certificates are consolidated too is not decided, so the market-based figure is never shown as complete); `moved_across_share` (a record a reviewer moved onto another facility's line, or off every line, whose own facility's share differs from the destination's, or has none yet: it counts at the destination's share, and the item names the record and both shares, `from_share_pct` (null when none yet) and `to_share_pct`); `consolidated_share` (with a `category`) when the shares could not be applied, in which case every total is the pre-share one and marked incomplete; a failure in the shares never fails the recalculation.

Additive fields: every calculation line (`calculation_lines`, `calculation_unplaced`) gains `consolidated_share_source` (`{kind: "methodology", field: "consolidation_approach", approach, entity, entity_field, basis, matched_by: "name" | "reviewer"}`, or `{kind: "setup", field, entered}`, or `{kind: "unmapped", approach, unresolved, candidates}`, or `{kind: "none"}` for a line on no facility), `share_unmapped` and `excluded_from_boundary` (true when the approach puts the facility outside the boundary: the line is kept, flagged `outside_consolidation_boundary`, and counted nowhere). The response gains `share_basis: "share_adjusted"` and `consolidation_approach` (null when none is confirmed); `calculation_line_inputs` gains `consolidation_approach`. A category that lays out a share has `details.consolidated_share` and the flag `consolidated_share_applied`. A trace's `inputs.share` now names the true source: `kind` is `methodology` with a `methodology` source (approach and entity) when it comes from Methodology review, and `reviewer_entered` with a `derived` source from `settings.recalculation.consolidated_shares` for a Setup share (before, `kind` was always `methodology`, also for vehicle-group lines that have no facility); `depends_on: ["share"]` only when the share comes from Methodology. Its `why_not` now reads "the consolidated share follows the consolidation approach confirmed in Methodology review (or the share typed in Setup when none is)". New open item `consolidated_share` in `needs_input` when a share could not be applied to a category (its lines did not add up), never a silent partial. Purchased heating (hot water) has no calculation lines and stays at 100%.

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
