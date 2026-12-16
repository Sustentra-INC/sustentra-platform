# Verification

The recalculation (Results), each calculation line's schedule and step-by-step working (trace), and the reviewer's decisions on a line's choices and inputs. Sign-off and "stale" are in [comments-and-signoff.md](comments-and-signoff.md). Findings and examinations are saved through the workpaper-items route in [workpaper-and-output.md](workpaper-and-output.md#workpaper-items). All routes are `[live on staging]`.

Conventions:

- Paths start with `/api/v1/engagements/{engagement_id}/...`. Reads: org_admin, org_member (if assigned), provider_admin. Writes: org_admin and org_member; provider_admin gets `403 {"detail": "Forbidden"}`; archived engagement `409 {"detail": "Engagement is archived."}`; other org's engagement, or one an org_member is not on, `404 {"detail": "Engagement not found."}`.
- `line_key` is a calculation line key such as `s1:stationary:natural-gas:fac-kc01` (letters, digits and `: . _ -`, at most 200). Keys come from `GET /evidence-tree` (`lines[].key`) or from `calculation_lines[].key` in the recalculation. A malformed key is `422`; a well-formed key the engagement does not have is `404`.
- Large responses: the recalculation and the trace are big and depend on the engagement's data. The shapes below name the top-level fields; the typed definitions the frontend uses are in `frontend/features/s1/types/verificationResults.ts` and `frontend/features/s1/api/calcTrace.ts`, and the trace schema is `contracts/calculation_trace.schema.json`. Ignore fields you do not know.

---

## GET /api/v1/engagements/{engagement_id}/recalculation  `[live on staging]`

The engagement's emissions recalculated from the **reviewed** evidence. This is the one run that Results, the schedule, the trace and the Excel workpaper all read, so they agree. The server keeps the result until anything it is built from changes; a second call is cheap.

- Who: readers. No parameters.
- Response `200` (top-level fields):

| Field | Type | Notes |
|---|---|---|
| `engagement_id` | string | |
| `gwp_set`, `gwp_refrigerant_set` | string or null | the GWP set from Methodology review; `null` when blocked |
| `gwp_row`, `gwp_refrigerant_row`, `gwp_info`, `gwp_horizon`, `gwp_label`, `gwp_source` | various | how the GWP set was applied |
| `period_blocked` | string or null | BE-15a: a sentence when the engagement has no reporting period (an old one; Setup now requires it). Then nothing is totalled: top-level `status` is `"reporting_period_missing"` (the key is absent otherwise), every `categories` value and `scope_totals` value is `null`, every `comparisons[]` row is `not_recalculated` with `inputs_incomplete: true` (never `within_tolerance`), every `rollup.categories[]` has `open_items > 0` and every `rollup.final_outputs[]` is `incomplete` with `reason: "reporting_period_missing"`, and `needs_input[]` has `{kind: "reporting_period", key: "reporting_period", message}`. `calculation_lines[]` still list their records and are `inputs_incomplete: true`. The flag `no_reporting_period` no longer occurs. Set the period in Setup and the next call is calculated again |
| `gwp_blocked` | string or null | a sentence when Methodology review chose a set the data cannot calculate. When set, nothing is calculated and the Excel export refuses (`409`) |
| `reporting_period` | `{start, end}` | dates or null |
| `categories` | object | per emission category result (`stationary_combustion`, `mobile_combustion`, `fugitive_refrigerants`, `purchased_electricity_location_based`, `purchased_electricity_market_based`, steam, heating ...) or `null` |
| `scope_totals` | object | `scope1`, `scope2_location`, `scope2_market`, each `null` or `{total_co2e, mass_t, co2e_t, biogenic_co2_t, categories, includes_counted_as_zero, counted_as_zero}` (R-6: `includes_counted_as_zero` is true when the total adds categories that are not built or have no evidence as 0; `counted_as_zero` lists them as `{source, label, reason: "not_built" \| "no_evidence"}`, `label` being the category's display name; the figures are unchanged) |
| `totals_counted_as_zero` | object | R-6: `{scope1, scope2_location, scope2_market, inventory_location, inventory_market}` (the last two are the grand totals), each `{includes_counted_as_zero: boolean, counted_as_zero: [{source, label, reason}]}`. Also `includes_counted_as_zero` on every `rollup.nodes` entry (not memo rows) and `rollup.final_outputs` entry (their own `counted_as_zero` lists keep `{source, reason}`). Show "includes categories counted as 0" beside the total when true; its status can still be `complete` |
| `ef_sources_used` | object | R-3: the emission factor sources the numbers were calculated on: `{scopes: {scope1, scope2_location, scope2_market}, categories: {<category>: …}}`; every value is an array of `{id, label, edition}` (`edition` deprecated: the source's year, never empty) (`id` is `epa_ghg_hub_2025`, or a retired `epa_ghg_hub_2024` / `epa_40cfr98_subpart_c` an older engagement still calculates on; `label` is the words to print, the source's file name without its extension, as in `ef_sources.options`; PRO-7: `edition` is deprecated and will be removed), default source first. Read off the counted lines, not off the Methodology choice: a category with no result lists `[]`, a fuel line the chosen source could not value is not counted so its source is not listed, and refrigerants (`fugitive_refrigerants`) read no factor table, so list `[]` (their GWP set is `gwp_set`). A scope lists the union of its categories. Mobile lists Hub 2025; Scope 2 lists the source chosen for it (R-4) |
| `tolerance_pct` | number | 5.0 |
| `comparisons` | array | reported vs recalculated, below |
| `needs_input` | array | engagement inputs still missing (grid region, fuel, refrigerant GWP, steam heat content, vehicle groups ...), and each unresolved possible duplicate (`kind: "possible_double_count"`, `key` and `finding_id` the finding's id, `category`, `message`, and since 9 Dec 2026 `title`, `trigger` and `document_refs[] {document_id, file_name}` of the finding): its category is never shown as complete R-4: `kind: "scope2_ef_source"` (`key` `scope2_ef_source:<purchased_electricity\|purchased_steam\|purchased_heating>`, `category`, `scope: "s2"`, `ef_source`, `reason: "no_factor_in_source"`, `missing: "table"`, `options`: the sources that have the table, `message`): the source chosen for Scope 2 on the Methodology review has no electricity or steam and heat factors (40 CFR Part 98 Subpart C); the category is not calculated and its lines show no figure (`status` `no_factor_in_source`). Pick another source for Scope 2 on the Methodology review |
| `awaiting_review` | array | values that must be reviewed before they count |
| `needs_input` | array | engagement inputs still missing (grid region, fuel, refrigerant GWP, steam heat content, vehicle groups ...), and each unresolved possible duplicate (`kind: "possible_double_count"`, `key` and `finding_id` the finding's id, `category`, `message`, and since 9 Dec 2026 `title`, `trigger` and `document_refs[] {document_id, file_name}` of the finding): its category is never shown as complete |
| `awaiting_review` | array | values that must be reviewed before they count. **E6:** `fields` may now list `service_period_start` / `service_period_end` for a stationary, electricity or steam/hot/chilled water record whose service period the rules read and nobody has accepted; the record is not counted until each is accepted (or edited). A period nothing was read for, one only Sustentra's AI suggested, or a rejected one is `date_missing` (the record counts undated, red dot), as before |
| `awaiting_review` | array | values that must be reviewed before they count. B-11: a record a person placed on a single-fuel line no longer lists `fuel_type` (the line gives it); an item whose document states another fuel than its line's carries `flags: ["fuel_type_differs_from_line"]` |
| `fuel_type_notes` | array | B-11, present only when not empty: the records whose fuel type is not their own decided value: `{document_id, record, source: "line" or "document", line_key, line_fuel, differs, decided, own_value, placed_by, placed_at}`. `source: "line"`: the line's single fuel was used because a person placed the record there (`own_value`: a pending AI suggestion of another fuel, else null; `placed_by`/`placed_at` null for moves saved before they were kept). `source: "document"`, `differs: true`: the record's own value names another fuel than the line's and is kept (`decided` says whether a person accepted it) |

| `awaiting_review` | array | values that must be reviewed before they count. **E6:** `fields` may now list `service_period_start` / `service_period_end` for a stationary, electricity or steam/hot/chilled water record whose service period the rules read and nobody has accepted; the record is not counted until each is accepted (or edited). A period nothing was read for, one only Sustentra's AI suggested, or a rejected one is `date_missing` (the record counts undated, red dot), as before |
| `excluded` | array | records left out, with a `reason` |
| `not_recalculated` | string[] | sources the tool does not recalculate |
| `documents_considered`, `documents_reviewed` | int | documents counted in the totals (on a calculation line), and of those the fully reviewed. Not "documents read": the export's Summary counts every uploaded document separately |
| `uncounted_values` | object | accepted values whose document is on no calculation line (`accepted_records`, `documents`, `by_category`, `general_documents`, `excluded`) |
| `quality_checks` | array | missing months, duplicates, overlaps, revised bills. Each finding has `id`, `record_refs[]`, `title` (2 to 5 words), `document_refs[] {document_id, file_name}`, an optional `summary` (the key fact in a few words: "Mar, Apr", "15 Jan – 2 Feb", "14 of 31 days in the period") and (BE-15c) the duplicate and overlap findings also `record_pairs`, `signature`, `resolved`, `open`; see [Possible duplicates and overlaps](#possible-duplicates-and-overlaps) |
| `rollup` | object | the roll-up with `final_outputs` |
| `calculation_lines` | array | one per calculation line, with totals, `flags`, `counts_toward`, `inputs_incomplete`, `decisions`. A stationary line's `results` also carries `share_adjusted` (below) |
| `calculation_unplaced` | array | records that could not be placed on a line |
| `calculation_line_inputs` | array | |
| `calculation_line_decisions` | object | only when decisions exist: `{lines_with_decisions, not_applied, orphaned...}` |
| `reported_sources`, `reported_only` | objects | |

`comparisons[]` item: `{ "key": "scope1_total", "data_point": "Scope 1 total", "workbook_row": 21, "unit": "t CO2e", "reported": 1200.0, "recalculated": 1185.4, "difference": -14.6, "difference_pct": -1.2, "status": "within_tolerance", "tolerance_pct": 5.0, "inputs_incomplete": false }`. `status`: `within_tolerance`, `exceeds_tolerance`, `not_reported`, `no_evidence`, `not_recalculated`, `not_in_scope`. A company-reported number comes from `settings.recalculation.reported` (Setup).

- Errors: `401`, `404 Engagement not found.`
- UI notes: the Verification results screen. Reload after any review decision, placement, line decision or Setup change (values and inputs feed it).

## GET /api/v1/engagements/{engagement_id}/recalculation/lines/{line_key}/trace  `[live on staging]`

The step-by-step working of one line, fetched when its panel opens. Includes the reviewer's decisions on each choice and input, and which decisions were applied.

- Who: readers. Response `200` (abridged; the values are illustrative, the field names are from the schema):

```json
{
  "line_key": "s1:stationary:natural-gas:fac-kc01",
  "trace": {
    "trace_version": 1, "line_key": "s1:stationary:natural-gas:fac-kc01", "panel": "…", "state": "…",
    "blocking": null,
    "choices": [ { "id": "…", "label": "…", "options": [ { "id": "…", "label": "…", "available": true, "equation": "…", "why_unavailable": null } ], "chosen": "…", "chosen_by": "…", "company": null, "suggestion": null, "decision": null } ],
    "inputs": [ { "id": "…", "label": "…", "symbol": "…", "kind": "…", "decidable": true, "company": { "value": 1200, "unit": "gal", "status": "…", "source": { "kind": "document", "document_id": "…", "page": 2 }, "decision": null }, "recomputed": { "value": 1190, "unit": "gal", "status": "…" }, "differs": true, "difference": -10, "rows": [] } ],
    "steps": [ { "id": "…", "n": 1, "title": "…", "note": null, "blocks": [] } ],
    "result": { "unit": "t CO2e", "company": 12.1, "recomputed": 11.9, "difference": -0.2 },
    "method_mismatch": null, "flags": []
  },
  "decisions": { "applied": true, "not_applied": [] }
}
```

  `trace` is `null` when the line cannot be traced. `decisions` is present only when the line has decisions. Full structure: `contracts/calculation_trace.schema.json` (`LineTrace`, `Choice`, `TraceInput`, `Side`, `Decision`).

  **Notes per box (BE-11j).** The trace endpoint adds two fields to every block of every step: `notes_key` (the `target_key` to post a note on that box, as given; never build it yourself; `null` if it would not fit) and `notes_count` (an integer, 0 when none): the live notes on that box (comment `target_type` `calc_box`; see [comments-and-signoff.md](comments-and-signoff.md#comments)). One query per response; counts only, never any text. Open the thread with `GET …/comments?target_type=calc_box&target_key=<notes_key>`. A locked line has no trace, so no counts. **Notes on boxes no longer shown (G2).** The trace (this route and the preview route) also carries `unplaced_notes`: `[{ "notes_key", "notes_count", "latest_note_at" }]`, one entry per box key of this line that has live notes but is not a box of the trace now (a line that goes from one calculation to two, or back, names its boxes differently; a box that was renamed). `latest_note_at` is the time of the newest note (ISO 8601). It is `[]` when every note sits on a box. The panel lists these under "Notes on boxes no longer shown"; open one with `GET …/comments?target_type=calc_box&target_key=<notes_key>`. A note on such a key goes back to its box when the line returns to the same calculations; no note is lost or moved.

  **Stationary panel shape (BE-11a).** Purely additive, stationary lines only: every other field and number is as before, nothing is rounded, and a locked line stays a stub (`results: null`, no trace). How category and scope totals roll up is not changed (they still add the pre-share figures; that is BE-11b).

  - `line.results.share_adjusted` (on the recalculation's `calculation_lines[]` and the same line here): `{ "mass_t": {"CH4": n, "N2O": n, "CO2": n}, "co2e_t": {"CH4": n, "N2O": n, "CO2": n}, "biogenic_co2_t": n }`. Each is the pre-share figure in `results.mass_t`, `results.gas_co2e_t` and `results.biogenic_co2_t` times `consolidated_share_pct / 100`. Gases are always in the order CH4, N2O, CO2. The sum of `co2e_t` equals `results.total_co2e_t` (to 1e-9). A biogenic line's CO2 is not in `mass_t` or `co2e_t` (0), as in `results.mass_t`; it is given apart in `biogenic_co2_t`. `share_adjusted.biogenic_co2_t` is share-scaled, while `results.biogenic_co2_t` and the roll-up's biogenic figure stay pre-share until BE-11b.
  - `trace.steps[id=results].blocks` gain, after `results.sum` and `results.total` (both unchanged), for each gas in the order CH4, N2O, CO2: `results.gas.<gas>.mass` (mass × share, result column `mass_share`, unit `t`) and `results.gas.<gas>.co2e` (mtCO₂e × share, result column `co2e_share`, unit `t CO2e`). Each is `{terms: [gas figure, × share]}` with the share operand pointing at `inputs.share`; a biogenic CO2 `co2e` is 0, and the CO2 `mass` block then holds 0 (it matches `share_adjusted.mass_t.CO2`). The biogenic mass shows in its own block `results.gas.CO2.biogenic` ("Biogenic CO₂ (mt) (share-adjusted)", after the CO2 `co2e` block, not part of the total). When the line has company figures the block has a `company` operation too, with `difference` and `differs` **on the result only** (an operand in a new block never carries one). The last block is `results.gas_total`: one `+` term per gas (`co2e_share`, `step_ref: results.gas.<gas>.co2e`) and the result column `total`, equal to `trace.result.recomputed` (to 1e-9).
  - `TraceBlock.display_name` (new, optional): set on the new blocks. `results.gas.<gas>.mass` is "Mass (mt) (share-adjusted)", `results.gas.<gas>.co2e` is "mtCO₂e (share-adjusted)", and `results.gas_total` is generated from the line: "Total mtCO₂e of <facility or vehicle> / <fuel> / <scope>" (`label`, `level2` and the scope as "Scope 1"; a part the line does not have is left out, so a line with no facility reads "Total mtCO₂e of <fuel> / Scope 1").
  - Units: `Column.display_unit` (new, optional) is `"mt"` on a column whose `unit` is `"t"` and `"mtCO₂e"` on one whose `unit` is `"t CO2e"`; `trace.result.display_unit` is `"mtCO₂e"`. `unit` keeps its value (`t`, `t CO2e`) so nothing downstream changes.
  - Methodology purple: `TraceInput.depends_on` and `Choice.depends_on` (new, optional, array of `"method"`, `"ef_source"`, `"gwp_set"`, `"share"`) mark a value that follows a Methodology Review decision. `ef.<gas>` and `ef2.<gas>` are `["ef_source"]` always, also while the scope's source is the default and Methodology has named none (E9; the line's `ef_source_unconfirmed` / `ef_source_ambiguous` flag says that), `gwp.<gas>` is `["gwp_set"]`, `share` is `["share"]`, and the `method` choice is `["method"]`. The per-gas `equation:<gas>` choices are per-line choices, not Methodology, and carry no marker. A factor a reviewer entered (`source.kind: entered`) loses its marker. Anything without the key is not a Methodology value. (`inputs.share.recomputed.source` still says `kind: methodology`: where the share is set is an open product question, so it is unchanged.)
  - **Emission factor source (BE-11e).** Stationary lines: the choice `ef_source` (last in `choices`) has one option per loaded source; `chosen` is the scope's source (Methodology) with `chosen_by: "default"` and `depends_on: ["ef_source"]` (also while no Methodology source is confirmed, E9), or the reviewer's pick with `chosen_by: "reviewer"`. An option has `available` and, when false, `code: "no_factor_in_source"` with `why_unavailable` (for example Subpart C has no per-gallon factor). Choosing one is `POST …/choices/ef_source {action: "choose", option_id, reason}`: every gas of the line, the line, its category and the scope totals recompute, and the frontend refetches once. The line carries `ef_source: {id, scope_default, chosen_by, issue?}`; with `issue` (`reason`, `missing`, `message`, `options`) the line has no figures and the trace is `blocked` until a source that can value it is chosen. The citation of each gas's factor (`inputs["ef.<gas>"].recomputed.source`) names the source, table and row: Subpart C reads CO₂ from Table C-1 and CH₄ and N₂O from Table C-2. A hand-entered factor made before a source change is in `decisions.not_applied` (`reason: "stale"`).
  - **Equation defaults and heat content (BE-11i, BE-15f).** A gas defaults to the company's equation (`chosen_by: "company"`, the company's own in `choices[].company`); Eq. 1 while the company's method is unknown or it used no HHV; a reviewer's choice always wins. Eq. 2 works with, in order: the HHV a reviewer entered (`inputs.hhv`), the bills' accepted heat contents (choice `hhv_source` = `bill`, each record its own, a record without one the source's typical, listed in `assumption`: Σ(qᵢ·HHVᵢ)/Σqᵢ), else the emission factor source's typical one (`hhv_source` = `default`). `inputs.hhv.recomputed` shows the value used when a gas is on Eq. 2, with `source` (`document` for one bill, `derived` listing the documents for several, `reference` with the table and row for the source's) and, for the source's, `assumption`. `hhv_source` is on the trace only when a bill of the line has an accepted heat content. Accepting a heat content alone never moves the line to Eq. 2. **Subpart C matching (C6).** A line on a source with no per-unit factor for its fuel and unit (40 CFR 98 Subpart C: per-MMBtu factors only) stays an open item (`ef_source_choice`, `no_factor_in_source`) until it has a heat content. Besides a reviewer-entered HHV, the line offers the choice `hhv_source` with the option `bill` when its bills have accepted heat contents; `bill` is available only when every counted record has an accepted, in-band one (a zero or negative record makes it unavailable, with its own reason). Once the reviewer picks `bill` (decision route or preview), the line calculates on Eq. 2 at the quantity-weighted bill value. A reviewer's own HHV still wins, and a line that has a factor without a heat content is never changed by this.
  - Methodology purple: `TraceInput.depends_on` and `Choice.depends_on` (new, optional, array of `"method"`, `"ef_source"`, `"gwp_set"`, `"share"`) mark a value that follows a Methodology Review decision. `ef.<gas>` and `ef2.<gas>` are `["ef_source"]`, `gwp.<gas>` is `["gwp_set"]`, `share` is `["share"]`, and the `method` choice is `["method"]`. The per-gas `equation:<gas>` choices are per-line choices, not Methodology, and carry no marker. A factor a reviewer entered (`source.kind: entered`) loses its marker. Anything without the key is not a Methodology value. (`inputs.share.recomputed.source` still says `kind: methodology`: where the share is set is an open product question, so it is unchanged.)
  - **Emission factor source (BE-11e).** Stationary lines: the choice `ef_source` (last in `choices`) has one option per loaded source; `chosen` is the scope's source (Methodology) with `chosen_by: "default"` and `depends_on: ["ef_source"]`, or the reviewer's pick with `chosen_by: "reviewer"`. An option has `available` and, when false, `code: "no_factor_in_source"` with `why_unavailable` (for example Subpart C has no per-gallon factor). Choosing one is `POST …/choices/ef_source {action: "choose", option_id, reason}`: every gas of the line, the line, its category and the scope totals recompute, and the frontend refetches once. The line carries `ef_source: {id, scope_default, chosen_by, issue?}`; with `issue` (`reason`, `missing`, `message`, `options`) the line has no figures and the trace is `blocked` until a source that can value it is chosen. The citation of each gas's factor (`inputs["ef.<gas>"].recomputed.source`) names the source, table and row: Subpart C reads CO₂ from Table C-1 and CH₄ and N₂O from Table C-2. A hand-entered factor made before a source change is in `decisions.not_applied` (`reason: "stale"`).
  - **Equation defaults and heat content (BE-11i, BE-15f).** A gas defaults to the company's equation (`chosen_by: "company"`, the company's own in `choices[].company`); Eq. 1 while the company's method is unknown or it used no HHV; a reviewer's choice always wins. Eq. 2 works with, in order: the HHV a reviewer entered (`inputs.hhv`), the bills' accepted heat contents (choice `hhv_source` = `bill`, each record its own: Σ(qᵢ·HHVᵢ)/Σqᵢ), else the emission factor source's typical one (`hhv_source` = `default`). **E4:** with no company method, `hhv_source` is `bill` by default (`chosen_by: "default"`) when every counted record of the line has an accepted, in-band heat content; otherwise `default`. The reviewer can still choose either (`chosen_by: "reviewer"`); a record without an accepted heat content uses the source's typical one only when the reviewer picks `bill` (listed in `assumption`). `inputs.hhv.recomputed` shows the value used when a gas is on Eq. 2, with `source` (`document` for one bill, `derived` listing the documents for several, `reference` with the table and row for the source's) and, for the source's, `assumption`. `hhv_source` is on the trace only when a bill of the line has an accepted heat content. Accepting a heat content alone never moves the line to Eq. 2. **Subpart C matching (C6).** A line on a source with no per-unit factor for its fuel and unit (40 CFR 98 Subpart C: per-MMBtu factors only) stays an open item (`ef_source_choice`, `no_factor_in_source`) until it has a heat content. Besides a reviewer-entered HHV, the line offers the choice `hhv_source` with the option `bill` when its bills have accepted heat contents; `bill` is available only when every counted record has an accepted, in-band one (a zero or negative record makes it unavailable, with its own reason). Once the reviewer picks `bill` (decision route or preview), the line calculates on Eq. 2 at the quantity-weighted bill value. A reviewer's own HHV still wins, and a line that has a factor without a heat content is never changed by this.
  - Differences on outputs only: the new blocks follow it. The existing `difference` and `differs` on input operands and on `inputs["activity.total"]` are kept as they were (removing them would change existing output); the panel draws a difference only where the column has `is_result: true`, and on `trace.result`.
  - **Company column (BE-11c, BE-11m).** A stationary line's trace gains `company_values`: the company's own value at each step, read from its workbook, each linked to its cell (shape and routes: [Company column](#company-column-be-11c-be-11m)). Added by this endpoint only (not by the preview), display only. The older `company` sides (the activity typed in Setup, run through our factors) are unchanged.
- Errors: `404 No such calculation line.`
- UI notes: the calculation panel; open it, then draw `steps`, then Accept/Edit controls from `choices` and `inputs`.

## GET /api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/schedule  `[live on staging]`

The line's schedule: every value on it by month, with its rows, coverage and history.

`line_key` may also be a category's General folder key (`stationary:general`, `mobile:general`, `purchased_energy:general`, ... the `general.key` of the evidence tree): the schedule of the documents filed there, with `line.kind: "general"`, `line.feedsCalculation: false` and `calculated: false`; empty lists for an empty folder.

- Who: readers. Response `200` (top-level fields):

| Field | Type | Notes |
|---|---|---|
| `line` | object | as `lines[]` in the evidence tree |
| `calculated` | bool | the recalculation counts this line |
| `calculation_blocked` | string or null | the GWP-blocked sentence, or the `period_blocked` sentence (BE-15a) |
| `reporting_period` | `{start, end}` | |
| `period_allocation` | `"pro_rata"` or `"full_in_end_year"` | how a record whose service period crosses the reporting period's edge counts (engagement setting `period_allocation`, default `pro_rata`). A record with no day in the period always counts zero |
| `coverage` | array | months covered / missing. `quantity` of a month is the counted quantity of the records in it (their share inside the reporting period, spread over their days inside), so the months add up to the line's counted total |
| `identifiers`, `identifier_groups` | arrays | account and meter numbers seen on the line's documents |
| `values` | array | `{service_period_start, service_period_end, days, quantity, unit, document_id, file_name, page, candidate_id, decided_by, decided_at, decision, waiting_on, rejected_fields, date_missing}`; `decision` is `accepted`, `edited`, `rejected`, `needs_more_evidence`, `not_reviewed` or `awaiting_other_fields`. `date_missing` (bool): the red dot, see `rows`. Each value (and each `rows[]` entry) also has `counted_share` (`{days_in, days_total, fraction}`: how many days of its service period are inside the reporting period, how many it has, and the share of its quantity that counts; `null` for a record with no usable service dates, which counts whole) and `counted_quantity` (the quantity times that share, at full precision; `null` until the value is accepted and counts). Show "14 of 31 days" from `counted_share`; when `days_in` is 0, show "Outside the reporting period: not counted" (the record keeps its Q-005 warning). A value whose record may be counted twice also has `record_key` and `quality[]` (BE-15c) |
| `rows` | array | one per record: `record_key`, `record_index`, `accepted`, `date`, `file_name`, `cells`, ... `date_missing` (bool) is true when the record has no accepted service period (a rejected period counts as none; a period Sustentra's AI read and nobody has decided is not an accepted date, so it is missing too; one side is enough). It is a red dot, not a warning: it is not in `waiting_on` or `rejected_fields` and it does not change what counts. The user may still accept the quantity. A record that may be counted twice also has `quality[]` (BE-15c) |
| `columns` | array | the extra columns to show |
| `activity_quantity_note` | string or null | |
| `history` | array | newest first, `{action, actor_name, at, field, value, unit, file_name, page, ...}` |
| `history_total` | int | `history` is capped |

- Errors: `404 This calculation line does not exist in this engagement.`
- UI notes: the line schedule screen; reached from a line in the Evidence tree or a task link (`/?view=schedule&e=<engagement id>&line=<line key>`).

---

## Line decisions

A **decision** is a reviewer's accept / choose / edit / reject / revert on one **choice** (which method or factor to use) or one **input side** (`company` = what the client reported, `recomputed` = what Sustentra calculated) of a line's working. Decisions are add-only; each action inserts one event. Accepted or edited values on the recomputed side, and chosen options, are counted into the line's totals; a pending suggestion never is.

Allowed moves (anything else is `409` with a sentence): none/pending to accepted (`accept`), edited (`edit`), rejected (`reject`); accepted/edited/rejected to edited (`edit`) or back one step (`revert`). `choose` picks an option of a choice.

Response of both POST routes (`200`):

```json
{
  "line_key": "s1:stationary:natural-gas:fac-kc01", "target": "input", "id": "fuel_quantity/r1", "side": "recomputed", "seq": 3,
  "suggestion": null,
  "decision": { "status": "edited", "value": 1250, "unit": "gal", "reason": null, "document_id": null, "by": "Jane Doe", "at": "2026-11-29T10:05:00.000Z" },
  "history": [ { "at": "…", "by": { "name": "Jane Doe", "login": "jane@acme.com" }, "action": "edit", "to": 1250 } ],
  "value_history": []
}
```

`target` is `choice` or `input`; `side` is `null` for a choice. `decision.by` is the name.

Errors common to both POST routes:

| Status | Body | When |
|---|---|---|
| 404 | `{"detail": "No such calculation line. Reload the page to see the current lines."}` | the line is not in this engagement |
| 404 | `{"detail": "That choice is not on this line. Reload the page."}` / `{"detail": "That input is not on this line. Reload the page."}` | |
| 409 | `{"detail": "<sentence>", "code": "<code>"}` | the line's working would not take it. Nothing is written. `code`: `not_decidable`, `mixed_line`, `stale`, `no_working`, `unit_mismatch`, `invalid_value`, `no_route`, `total_decided`, `not_counted`, `state_changed` (someone else changed it a moment ago: reload) |
| 409 | `{"detail": "<sentence>"}` | state machine refusals (already decided ...), `This line has no working to decide on yet.` |
| 422 | `{"detail": "<sentence>"}` | bad input; `line_key: letters, digits and : . _ - only (max 200).` |

Audit: `calc_line_decision` with `line_key`, `target`, `id`, `side`, `action`, `status` (never the value, unit, quote or reason). Idempotency: not idempotent; a repeat of an `accept` is a `409` (already decided). Two quick clicks are serialised per line; the second gets `state_changed` or the state-machine `409`.

### POST /api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/choices/{choice_id}  `[live on staging]`

- Who: writers.
- Body (unknown fields rejected): `{ "action": "choose", "option_id": "…", "reason": null }`; `action` is `accept`, `choose`, `reject` or `revert`; `option_id` (max 1024) for `choose`; `reason` (max 2000).
- Response `200`: as above.

Choice `unit_conversion` (BE-11g): `option_id` is one of the trace's `unit_conversion` options (`none`, `therm_to_mmbtu`, `dth_to_mmbtu`, `ccf_to_scf`, `mcf_to_scf`, `lb_to_short_ton`, `metric_ton_to_short_ton`); only those valid for the line's unit are listed. `409 {detail, code: "no_factor_in_source"}` when its result unit has no factor in the line's source; `422` for a conversion of another unit.

### POST /api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/inputs/{input_id}/{side}  `[live on staging]`

- Who: writers. `side` is `company` or `recomputed`. `input_id` is the input's `id` from the trace; for an input's row it is `<input>/<row id>`, which contains a slash: put it in the path unescaped.
- Body (unknown fields rejected): `{ "action": "edit", "value": 1250, "unit": "gal", "reason": null, "document_id": null }`; `action` is `accept`, `edit`, `reject` or `revert`; `value` a number or text the rules check against the input; `unit` max 200; `document_id` max 1024; `reason` max 2000; the input id in the path (and a preview change's `id`) max 1024, since a Step 1 record's id is `activity.total/<document id>/<candidate id>`, 230+ characters on a real line; a text `value` stays at 200. A `document_id` must be a document of this engagement the caller can see (`404 Document not found.`).
- Response `200`: as above.

### POST /api/v1/engagements/{engagement_id}/recalculation/lines/{line_key}/preview  `[new, BE-11n]`

"Try it out": what the line would be with these changes accepted. **It saves nothing**: no decision row, no audit event, no stale mark; it may warm the same Results cache `GET /recalculation` keeps (when nothing has changed), and writes no other cache. Nothing is kept until the same changes are accepted through the decision routes above (add-only, audited), and then the numbers are the ones the preview showed, bit for bit (same engine, same rules).

- Who: readers (`org_admin`, `org_member`, `provider_admin`); another org's engagement and clients get `404`. An archived engagement may be tried out (it saves nothing). Each change costs one hit of the per-session budget (`preview_rate_limit`, default 20 a minute), because each runs the engine over the whole engagement, not only the line: `429` with `Retry-After`.
- Body (unknown fields rejected): `{ "changes": [ { "target": "input", "id": "activity.total/<row id>", "side": "recomputed", "action": "edit", "value": 640000, "unit": "therm", "reason": "Invoice shows less" }, { "target": "choice", "id": "equation:CO2", "action": "choose", "option_id": "eq_2", "reason": null } ] }`. One to 5 changes. Each is exactly the body of the decision route it stands for: a `choice` (`id` is the choice id: `method`, `equation:CO2`, `ef_source`, ...; `action` `accept`, `choose`, `reject`, `revert`; `option_id`, `reason`; no `side`, `value`, `unit`) or an `input` (`id` is the input id, or `<input>/<row id>` for a record; `side` required, `company` or `recomputed`; `action` `accept`, `edit`, `reject`, `revert`; `value`, `unit`, `reason`, `document_id`). A choice or input side may appear once. The changes are made in order, each on the line as the ones before it leave it, as separate decision POSTs would be (an Eq. 2 choice after the heat content it needs).
- Response `200`: `{ "line_key", "preview": true, "persisted": false, "changes": [ { "target", "id", "side", "action", "status" } ], "trace": { … }, "decisions": { "applied": [ … ], "not_applied": [ … ] }, "before": T, "after": T, "difference": D }`. `trace` is the line's trace as `GET .../trace` would show it with the changes accepted (decisions on the choices and inputs, `notes_count` per box), so the panel shows its "would be" values. `decisions` as in the trace route. `T` = `{ "line_total_co2e_t", "categories": { "<category>": total_co2e | null }, "scope_totals": { "scope1" | "scope2_location" | "scope2_market": total_co2e | null } }` is the line, the categories it counts toward and the scope totals, before (the current state, with the decisions stored today) and after. `D` has the same shape with each `after - before` (`null` when either side is `null`).
- Errors: the decision routes' own. `409 {detail, code}` (`not_decidable`, `mixed_line`, `stale`, `no_working`, `unit_mismatch`, `invalid_value` (an HHV outside the plausible band, with its sentence), `no_route`, `total_decided`, `not_counted`) or `409 category_locked` for a line of a locked category; `404` for a line, choice or input that is not there or a `document_id` outside the engagement; `422` for a malformed body, an id that is not valid, a repeated target, `line_key: letters, digits and : . _ - only (max 200).`

### GET /api/v1/engagements/{engagement_id}/calculation-lines/decisions  `[live on staging]`

Every current decision, and the orphaned ones (the line was deleted or renamed: kept, reported, never applied to another line).

- Who: readers. Response `200`: `{ "decisions": [ { "line_key": "…", "target": "input", "id": "…", "side": "company", "suggestion": null, "decision": { … }, "history": [], "value_history": [] } ], "orphaned_decisions": [ ] }`


### GET /api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/history  `[new]`

Claire's History for one calculation line: every accept, edit, reject and revert of its choices, inputs and company values, newest first. Read from the stored add-only decision rows, so it is not cut at the 50 events a decision's own `history` keeps, and a line that was renamed or deleted still shows what was decided on it. Nothing is written and no AI is called.

- Who: readers (`org_admin`, `org_member`, `provider_admin`). Another org's engagement is `404`; no session `401`. A malformed `line_key` is `422` (`letters, digits and : . _ - only (max 200).`). A line nothing was ever decided on answers `200` with an empty `history`.
- Response `200`: `{ "line_key": "…", "history": [ { "at": "2026-12-16T10:00:00.000Z", "by": "Dana Reyes", "target": "input" | "choice" | "company", "id": "activity.total", "side": "recomputed" | "company" | null, "seq": 2, "action": "accept" | "edit" | "reject" | "revert", "old_status": "edited" | null, "old_value": 640000, "old_unit": "therm", "new_status": "edited", "new_value": 641000, "new_unit": "therm", "reason": "Invoice shows less" | null, "restored": "previous" | "detected" | "empty" } ] }`
- `old_*` is the decision before the move (`null` when there was none); `new_*` the decision after it (a rejection, or a revert to pending, has `new_value: null`). `seq` counts up from 1 per decided box. Choosing an option is stored and listed as `edit`. `restored` is present on a `revert` only. `by` is the name the decision was saved with: the person's full name, else first and last name, else their email (the same as every other history in the app); the login stays in the record.

## Company column (BE-11c, BE-11m)

Stationary combustion only. The company's own value at each step of the panel (Claire's spec, columns G and H), read from the company's workbook and linked to the exact cell. Rules first, then Sustentra's AI for what the rules left empty; every value is checked against its cell, and a reviewer confirms it. Design: `docs/company-column.md`. **No number changes**: these values never feed a calculation, and their rows are kept out of the recalculation and out of `GET …/calculation-lines/decisions`.

`CompanyValue` (in `trace.company_values` and below; JSON schema `CompanyValue` in `contracts/calculation_trace.schema.json`):

```json
{ "id": "activity.total", "level": "line", "step": "activity", "label": "Activity data: total",
  "status": "accepted", "value": 33599.33, "unit": "therm",
  "source": { "kind": "workbook_cell", "document_id": "…", "file_name": "…", "sheet": "Stationary Combustion", "cell": "G25", "quote": "33599.33" },
  "suggestion": { "origin": "rules", "value": 33599.33, "unit": "therm", "reason": "the line's activity total", "quote": "33599.33",
                  "source": { "kind": "workbook_cell", "…": "…" }, "suggested_at": "…", "also_in": [ { "sheet": "…", "cell": "…" } ] },
  "decision": { "status": "accepted", "by": "…", "at": "…", "value": 33599.33, "unit": "therm", "kind": "workbook_cell", "document_id": "…", "sheet": "…", "cell": "G25" },
  "comparison": { "recomputed": 33600.0, "recomputed_unit": "therm", "company": 33599.33, "difference": 0.67, "difference_pct": 0.0019940875, "status": "within_tolerance", "tolerance_pct": 5.0 } }
```

- `id`: per line `identity` (the cell naming the line; `suggestion.parts` lists its facility, fuel and scope cells), `activity.record.<n>`, `activity.total`, `unit_conversion`, `activity.converted`, `hhv.<n>`, `carbon_content`, `ef.<gas>`, `mass.<gas>`, `co2e.<gas>`, `sum_co2e`, `share`, `mass_share.<gas>`, `total`; engagement-wide (`level: "engagement"`, on every line's panel, decided once) `gwp.<gas>`, `ef_source`, `category.stationary.co2e`, `category.stationary.<gas>`, `scope1.co2e`. `<gas>` is `CO2`, `CH4`, `N2O`. `step` is `activity`, `conversion`, `emissions`, `results` or `totals`.
- Units are read, never assumed: an output (mass, CO₂e, totals) is suggested only when its header prints its unit (t, kg, g, lb, kt), and keeps it (a kg mass is converted to t for the comparison, E3). `identity`'s value is the facility cell's text. Prior-year, comparison, budget and other-year sheets are not read for lines; a line in two totals tables is ambiguous.
- `status`: `not_searched` (the workbook was never read for this line), `not_found` (read, nothing found; `ambiguous` lists cells when two fit with different numbers: they are never added or chosen between), `suggested`, `accepted`, `edited`, `rejected`. `value` is the confirmed value only (`null` unless accepted or edited); a suggestion is never the company's value and has no comparison. `unit` as read: a share held as 0.6 is `"fraction"`; outputs default to `t` / `t CO2e`.
- `source` (confirmed values linked to a cell): open it with `GET /api/v1/documents/{document_id}/content?sheet=…&cell=…`. A value typed without a cell has `entered_by_reviewer: true` and no `source`.
- `comparison` (confirmed numbers only): `difference = recomputed − company`, `difference_pct` of the company's value, `status` against the engagement's materiality tolerance (as Results' comparisons). The units must be the same (a fraction share is compared as %), or units of one dimension (E3: energy therm, Dth, MMBtu, kWh, MWh, GJ, Btu; gas volume scf, ccf, Mcf, MMcf, m3; liquid volume gal, L, bbl; mass g, kg, t, kt, lb, short ton, metric ton, tonne; CO2e mass kg CO2e, t CO2e, tCO2e, mtCO2e (metric tonne), also g and kt; a bare "ton"/"tons" is not a unit), in which case the company's number is converted with the conversion table's factors (decimal arithmetic, no rounding) to the recomputed unit: `company` is then in the recomputed unit, `difference` too, and the new `converted_from: {value, unit}` carries the number as the company wrote it (the value's own `value`/`unit` are unchanged). Different dimensions, compound units (kg/MMBtu vs kg/therm), GGE/DGE and unknown units stay `not_comparable` with `difference: null`. A factor is compared with `ef.<gas>` or `ef2.<gas>`, whichever is in the same unit. No rounding.

### POST /api/v1/engagements/{engagement_id}/company-workbook/locate  `[new, BE-11m]`

- Who: writers, open engagement (archived `409`). Body (unknown fields rejected): `{ "document_id": "…" }`, a workbook (`.xlsx`, `.xls`) of this engagement (`404 Document not found.` otherwise; `422` for another file type or a workbook that can't be read).
- Reads every cell, locates each value of every stationary line and the engagement-wide ones, and stores them as suggestions (add-only; nothing is decided). A re-run that finds the same writes nothing. `409` when the engagement has no stationary lines yet.
- `409 category_locked` when stationary combustion is locked for the engagement.
- Response `200`: `{ "document_id", "file_name", "ai": "off" | "not_needed" | "used" | "limit_reached" | "failed", "read_in_part": false, "lines": [ { "line_key", "found": [ids], "not_found": [ids], "ambiguous": [ids] } ], "engagement": { "found", "not_found", "ambiguous" } }`. `ai` says whether Sustentra's AI was asked for what the rules left empty (`off` when AI is off for the org).
- Audit: `company_workbook_located` with `document_id`, `lines`, `found_by_rules`, `found_by_ai`, `ai`, `written` (never a value or cell text).

### GET /api/v1/engagements/{engagement_id}/company-workbook  `[new, BE-11c]`

- Who: readers. Response `200`: `{ "document_id", "located_at", "lines": { "<line_key>": [CompanyValue] }, "engagement": [CompanyValue] }`. Line values are compared with the line's working; `category.stationary.*` and `scope1.co2e` with the recalculation's stationary category and Scope 1 totals.

### POST /api/v1/engagements/{engagement_id}/company-workbook/values/{value_id}  `[new, BE-11c]`

- Who: writers, open engagement. Body (unknown fields rejected): `{ "line_key": "…" | null, "action": "accept" | "edit" | "reject" | "revert", "value": …, "unit": "…", "document_id": "…", "sheet": "…", "cell": "B12", "reason": "…" }`. No `line_key`: an engagement-wide value.
- `accept` takes the suggestion after reading its cell again with the open-at-cell reader: the cell must still hold the number (`422` otherwise). `edit` with `document_id`, `sheet` and `cell` links that cell by hand (the cell must hold `value`; with no `value`, the cell's own is taken); `edit` without a cell keeps a typed value, shown as entered by the reviewer. `reject` needs a `reason`. `revert` restores the previous decision, link included.
- Response `200`: `{ "line_key", "id", "seq", "suggestion", "decision", "history", "value_history" }`.
- Errors: `404` an unknown value id; `409` the workbook was not read for this line yet ("Run Locate first"), nothing to accept, already decided, `category_locked` (a locked line, or `category.stationary.*` while stationary is locked); `422` the cell check failed, a bad `line_key`, value or cell.
- Audit: `company_value_decision` with `line_key`, `id`, `action`, `status` (never the value, cell text or reason).

## Possible duplicates and overlaps

Two bills that may be one bill counted twice (or cover the same days) are **flagged on the records**, and stay open until the user resolves them. Claire's rule: the system highlights them, the user decides. Nothing is dropped automatically and no number changes: a record counts only when its quantity is accepted, so two accepted copies both count until the user acts.

**Detection** (per facility and fuel, over every document the engagement has): the same or overlapping service periods (2 days or more), the same account or meter, the same quantity (formula library Q-003 and Q-004), and, new in BE-15c, **undated pairs**: two bills in different documents with no service period at all, for the same facility and fuel, the same non-zero quantity and unit, and no account, meter, invoice or statement number that tells them apart (`Q-003 duplicate_counting_risk`, `detail.undated: true`, severity `review`). Since 4 Dec 2026 the **undated rows of a vehicle fuel log and of a refrigerant service register** are compared as whole documents instead: two documents are flagged only when at least 3 different rows among their undated rows (same facility, fuel or refrigerant and equipment, quantity and unit, no vehicle, equipment, transaction, account or invoice id telling them apart) match one to one in the same order and the matches cover 80% of the smaller document's undated rows (or two logs of the same length, at least 30 rows each, match on every row in any order); a later copy is paired with the first document only; then one finding per matched row pair (the message says "row" and "no date"). Known limits: a log built from one or two repeated values, a single undated receipt or register row, a row repeated inside one document, a re-sorted copy of under 30 rows, refrigerant rows with no equipment id and rows with no or zero quantity are not flagged; a dated row is never compared here. Another engagement's, or another organization's, records are never paired. Two records of one document are never an overlap when both ids were read from a meter column and differ (ids compared like account numbers: `PR-A1173` = `PRA1173`); an invoice, ticket or tank id, no id, or an id of unknown kind does not tell lines apart. Q-005 (`trigger: outside_period` for a bill or record wholly outside the reporting period, `cross_year_counted_in_full` for one running across its edge; `outside_period_counted` was the id before 4 Dec 2026) is one finding per document and counted state, with `detail.records_outside`, `first_date` and `last_date`. Q-005 and N-003 say a bill is counted in full only when it contributed to a total. `detail.counted` is `in_full`, `not_counted` (accepted but in no total; `detail.not_counted_reason`: `off_line`, `held`, `no_figure`, `other`), `not_accepted`, `rejected` or `needs_evidence`, and the message says which.

**The finding** (`recalculation.quality_checks[]`) gains, for every finding, `id` (a stable hash of the check, trigger and the sorted record keys), `record_refs[] {document_id, record_key, label}`, `title` (a short label of 2 to 5 words, one per trigger and kind of record; `message` stays the full explanation, so a screen shows the title and folds the message behind a Details control) and `document_refs[] {document_id, file_name}` (the documents the finding names, in order, with their file names). A finding may also have `summary`, the key fact in a few words shown after the title. For `missing_month` and `incomplete_year` (bills that are missing or short, so no document is the problem) `document_refs` is `[]`, and `summary` says which months (`Mar, Apr`; the year only when they span years; at most 4, then `+N`) or which days (`15 Jan – 2 Feb`; at most 2 gaps, then `+N`). `cross_year_counted_in_full` has `summary` `<days inside> of <days> days in the period`; `outside_period` has the dates of the records outside (`1 Mar – 31 Mar`). The record flags (`rows[].quality[]`, `calculation_lines[].records[].quality[]`) carry `title`. A duplicate or overlap finding (`Q-003`, `Q-004`; not the revised-bill suggestion) also has:

| Field | Type | Notes |
|---|---|---|
| `record_pairs` | `[[record_key, record_key], ...]` | the pairs it is about; `record_key` is `<document id>:<record index>` (index 0 when the document has one record), the same as `rows[].record_key` |
| `signature` | string | what the finding is about, as the records now read (dates, quantity, unit, account, meter, invoice) |
| `open` | bool | it keeps its category from being complete. True for every possible duplicate, and for an overlap of severity `warning`; false once resolved or settled. An overlap on different accounts (severity `review`) is shown but not open |
| `resolved` | object or null | `{by, at, resolution, reason}` once the user resolved it |
| `stale_resolution` | object (optional) | a resolution made on records that have since changed: the finding is open again |
| `settled` | `"record_rejected"` (optional) | a record of the pair was rejected, so it counts nowhere: the pair is no risk (not open, no flags) |

**On each record** (Data Point Review: schedule `rows[]` and `values[]`; calculation line records: `calculation_lines[].step1.rows[]` and the trace's `inputs["activity.total"].rows[]`) a flagged record has `quality[]`, present only on a flagged record:

`{ "finding_id": "…", "flag": "possible_duplicate_of" | "overlaps_with", "trigger": "…", "severity": "warning", "other_record_key": "DOC-2:0", "other_document_id": "DOC-2", "other_label": "bill-2.pdf", "reason": "<the sentence>", "resolved": null, "open": true }`

A resolved flag stays on the records with `resolved` filled and `open: false`.

**Completeness.** While a pair is open, `needs_input` has `{kind: "possible_double_count", key: <finding id>, finding_id, category, message}`, its category's roll-up source is `partial` with `open_items` counting it, and every comparison that reads it says `inputs_incomplete`. Resolving the pair, rejecting one of its records, or marking one of its documents a duplicate, withdrawn or superseded removes the open item.

### POST /api/v1/engagements/{engagement_id}/quality-findings/{finding_id}/resolve  `[merging: PR #426]`

- Who: writers (`org_admin`, `org_member`) on an open engagement. A provider admin gets `403`, another organization's engagement `404`, an archived engagement `409`; a client user is refused as on every route that is not the portal's.
- Body (unknown fields rejected): `{ "resolution": "not_duplicate", "reason": "Two meters on one site" }`. `resolution` is `not_duplicate` or `separate_meters` (the pair is closed: both records count if both are accepted) or `reopen` (takes a resolution back). `reason` (max 2000) is required for the first two (`422`).
- Response `200`: `{ "finding_id": "…", "resolution": "not_duplicate", "resolved": { "by": "Ana Reyes", "at": "2026-11-30T14:03:07.123Z", "resolution": "not_duplicate", "reason": "…" } }` (`resolved` is `null` for `reopen`). Who and when come from the session.
- Errors: `404 finding_not_found` (no duplicate or overlap finding with this id now: it may have changed, reload), `409` when one of the records was rejected (nothing to resolve; this includes `reopen`), `422`.
- To count only one of the two: reject the value (the review actions), or mark the document a duplicate, withdrawn or superseded (the Evidence document decision). The finding then goes away on its own.
- The resolution is stored as a `workpaper_items` row (kind `quality_resolution`, migration 0049; never in the generic list) and read back against the finding's `signature`. Audit: `quality_finding_resolved` with `finding_id`, `resolution`, `category`, `trigger` (never the reason).
- Idempotency: the latest resolution of a finding wins.
- UI notes: show the flag on both records with its `reason` and a link to the other record (`other_record_key`); offer "Not a duplicate", "Separate meters" (each asks for a reason) and, once resolved, "Reopen".
