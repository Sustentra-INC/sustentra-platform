# Changelog

## BE-11i + BE-15f: the line's equation follows the company's method, and a bill's heat content feeds Eq. 2

No route is new or renamed, and no migration. Stacked on BE-11e (#424). The numbers of every existing engagement are identical: no company method is read yet (`TODO(BE-11c)`), so every gas defaults to Eq. 1 as it always has, and a heat content read from a bill moves nothing until the company's method or a reviewer puts a gas on Eq. 2 (a test replays the output). What changes is availability, listed below.

- **Company method (hook).** `company_method(line)` returns the company's equation per gas and its HHV basis (`bill`, `default` or none). Today it is unknown: every gas defaults to Eq. 1. When BE-11c fills it: a gas defaults to the company's equation, a company with no HHV in its workbook means Eq. 1, and a reviewer's explicit equation choice always wins (it is no longer marked stale when the default moves). A default taken from the company has `chosen_by: "company"` on `choices[equation:<gas>]`, with the company's equation in `choices[].company`; it is not a reviewer's decision (no `reviewer_decisions_applied`, nothing in `decisions.applied`).
- **Eq. 2 is now open on the source's heat content.** Before, Eq. 2 was unavailable until a reviewer decided an HHV for the line. Now, with none decided, Eq. 2 works with the typical heat content of the line's emission factor source (Hub 2025 or 2024 Table 1, Subpart C C-1), shown on `inputs.hhv.recomputed` (`status: "reference"`, `source` = the table and row) with `assumption: "Default: … · not confirmed"` while a gas is on Eq. 2. A reviewer-entered HHV still wins over every other source; one that is refused (the 0.5x to 2x band) does not fall back to another. `choices[equation:<gas>].options[eq_2].available` is therefore `true` on a line measured in mass or volume whose source has a typical heat content (a line measured in energy is unchanged: no Eq. 2). CO₂ on Eq. 3 still takes CH₄ and N₂O to Eq. 2 only with a decided HHV or the company's.
- **Bill heat content (BE-15f).** The rule extractor reads the heat content a bill prints ("THERM FACTOR 1.030", "1.05 therms per CCF", "x 1.0371 therm factor", "Btu factor 1,030") into a `heat_content` candidate on every record of the bill, normalised to `MMBtu/scf` for gas (`MMBtu/<unit>` as printed for a liquid or mass), flagged `unit_converted`, with the page and the printed line as its source; a number outside what a heat content can be is not read, and two different ones on a bill are not guessed. A bill that prints none has no placeholder. It is accepted, edited or rejected on the record like any field, and a re-read voids it as before. An unaccepted heat content never counts.
- **Heat content source choice.** A stationary line with an accepted heat content on one of its bills gains the choice `hhv_source` (options `bill`, `default`; the company's method names `bill` in `choices[].company`). `POST …/choices/hhv_source {action: "choose", option_id, reason}`. `bill` is available when at least one counted record has an accepted, usable heat content (else `why_unavailable`; a unit that cannot be read, or a value outside 0.5x to 2x of the source's typical one, is refused and named). Each record uses its own; a record without one uses the source's typical heat content, and `inputs.hhv.assumption` lists those records. With bills that differ, the line's HHV is Σ(quantityᵢ × HHVᵢ) ÷ Σ quantityᵢ, so Eq. 2 equals Σ quantityᵢ × HHVᵢ × EF₂ (`inputs.hhv.recomputed.source` is `document` for one bill, or `derived` listing the bills' documents and values). Accepting a heat content alone, or choosing `bill`, does not move the line to Eq. 2: only the company's method or the reviewer's equation choice does. A line with no accepted heat content on any bill has no `hhv_source` choice and an unchanged trace.
- **Older Eq. 2 picks.** An `eq_2` pick saved before Eq. 2 could use the source's typical heat content (it was refused then, so the line stayed on Eq. 1) is not applied while the line has no decided HHV: `decisions.not_applied` `reason: "needs_reconfirm"`, and `needs_input` gains `{kind: "eq2_reconfirm", key: <line_key>, message}`. Choosing Eq. 2 again confirms it (a new pick stores `eq2_typical_hhv` in its basis). A pick relying on the bills' heat content (`hhv_source` = `bill`) that is no longer accepted is `reason: "stale"`.
- **Refused bill heat content.** One refused by the range check or its unit is always named in `inputs.hhv.assumption` (and in the `bill` option's `why_unavailable` when none is usable), separately from records that simply have none.
- **Schema.** `contracts/calculation_trace.schema.json`: `Choice.chosen_by` also `company`. The TypeScript twin `frontend/features/s1/api/calcTrace.ts` still lists `default | reviewer` (Debo).
- **Changed expectations (availability only; every number is the same).** Existing tests that said Eq. 2 is unavailable, or refused, with no decided HHV now say it is open on the source's heat content: `test_without_an_accepted_hhv_eq2_is_unavailable_and_says_why`, `test_choosing_eq2_with_no_hhv_changes_nothing`, `test_a_pending_suggestion_or_a_rejection_never_opens_an_equation`, `test_choose_eq2_is_refused_until_the_hhv_is_decided_then_taken`; and the stationary golden snapshot, where only the 15 `eq_2` options lose `why_unavailable` and become `available: true`.

## BE-11e: emission factor source per scope and per line

No route is new or renamed, and no migration. Additive. With no structured choice every scope calculates on `epa_ghg_hub_2025` as before, so existing output is identical (a test replays it).

- **Per scope.** A Methodology factor row (`factor:scope1:<id>`, `factor:scope2:<id>`) value may carry `source_id` (`epa_ghg_hub_2025`, `epa_ghg_hub_2024` or `epa_40cfr98_subpart_c`) beside the company's `database` and `edition` text, which stay as written; catalog `parts` gain an optional `source_id` enum. A confirmed row names its scope's source (its `source_id`, else the id its text maps to); with none, or text that maps to none of the three, the scope keeps Hub 2025 and says why. `GET …/methodology-review` gains `ef_sources`; `GET …/recalculation` gains `ef_sources: {scopes: {s1, s2}, options, default}`. Scope 1 stationary combustion calculates on its scope's source. Scope 2 is stored and shown, not yet read by electricity or steam (`TODO(BE-11x)`).
- **Per line.** A stationary line's trace gains the choice `ef_source` (options `epa_ghg_hub_2025`, `epa_ghg_hub_2024`, `epa_40cfr98_subpart_c`; `ChoiceOption.code` = `no_factor_in_source` with `why_unavailable` when a source has no factor for the line's fuel, gas or unit). `POST …/calculation-lines/{line_key}/choices/ef_source {action: "choose", option_id, reason}` switches every gas of the line; the line, its category and the scope totals recompute on the next read. A source other than the scope's needs a reason. Choosing the scope's own source stores `follow_scope` (no reason): the line keeps following its scope, so a later Methodology change moves it. A stored pick with no reason is read as `follow_scope`. Stored add-only, with the existing `calc_line_decision` audit event. A Scope 1 line may use a source other than its scope's. Stationary `calculation_lines[]` gain `ef_source: {id, scope_default, chosen_by, issue?}`.
- **No fallback.** A source with no row for the fuel, no value for a gas, or no factor in the line's unit never gives a number from another source. The line stays without figures (`flags` `calculation_failed`, `no_factor_in_source`; trace `blocked` with a `blocking` entry on `ef_source`), and `needs_input` gains `{kind: "ef_source_choice", reason: "no_factor_in_source", missing: "fuel" | "gas" | "unit", ef_source, fuel, unit, message, options: [source ids that can value it], line_keys}`. Subpart C publishes per-MMBtu factors only: a gallon, scf or short-ton line on it says so. A POST naming such a source is `409` with that sentence.
- **Hand-entered factors.** After a source change a hand-entered `ef.<gas>` is kept and reported in `decisions.not_applied` with `reason: "stale"` (message: the emission factor source changed), and the source's own factor shows. Choosing the earlier source back brings it back.
- **Unconfirmed source.** When the scope's source is not a confirmed, mapped Methodology decision (no decision, or text that maps to none of the three), the line's `ef_source` carries `flag: "ef_source_unconfirmed"`, the trace flags carry the same, and `depends_on: ["ef_source"]` is left off (no purple). Text that names more than one source (the Hub and 40 CFR 98) is `ef_source_ambiguous` and maps to nothing; any year other than 2024 or 2025 in the text maps to nothing. `ef_sources.scopes.*.flag` is `no_decision`, `unmapped` or `ambiguous`.
- **Equation and basis.** The factor basis follows the equation: a source with no per-unit factor (Subpart C) is available for a gallon, scf or short-ton line once a heat content (HHV, MMBtu per the line's unit) is decided for it, and the line is calculated on Eq. 2 with the per-MMBtu factors (1,000 gal x 0.138 = 138 MMBtu). With no energy basis it is `no_factor_in_source`. The HHV lookup is one function (`ef_source.hhv_available`) for BE-11i to extend. Every heat content that drives a number is checked against EPA's typical figure for the fuel (0.5x to 2x, as a site HHV is): outside it the line has no figure, `needs_input` gets `reason: "hhv_implausible"` (`missing: "hhv"`), and the option's `code` is `hhv_implausible`. A line blocked for want of an energy basis or for an implausible heat content keeps an `inputs.hhv` (decidable, value null, `source_hint` with the expected range): the reviewer enters or corrects it there with the existing `…/inputs/hhv/recomputed` route, and the line is calculated again. A plausible one shows as applied on the line (`uses`: it drives the line's Eq. 2 factors) and is cited on `inputs.hhv` and Step 2.
- `Choice.company` of `ef_source` is left empty: the company's database belongs to the company column (BE-11c).
- **GWP** stays engagement-wide (Methodology): not per line, not per source.
- Trace `Choice` ids now end with `ef_source` on stationary lines; code that reads `choices[1:]` as equations should filter on the `equation:` prefix. `contracts/calculation_trace.schema.json`: `ChoiceOption.code`.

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
