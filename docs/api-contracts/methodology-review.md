# Methodology review

The reviewer's decisions on the client's stated boundary, categories, gases, exclusions, factor sources, GWP and calculation methods. Sustentra's AI reads the client's summary documents and suggests values; the reviewer edits or rejects them line by line and accepts them box by box (there is no single-line Accept, PRO-120). All routes are `[live on staging]`.

Conventions:

- Paths start with `/api/v1/engagements/{engagement_id}/...`. Reads: org_admin, org_member (if assigned), provider_admin. Writes: org_admin and org_member; provider_admin gets `403 {"detail": "Forbidden"}`; an archived engagement gets `409 {"detail": "Engagement is archived."}`; another org's engagement, or one an org_member is not on, gets `404 {"detail": "Engagement not found."}`.
- Errors are **sentences** meant to be shown as they are: `409` when the move is not allowed in the field's state, `422` when the input does not fit the field. An unknown field id is `404 {"detail": "That methodology field was not found. Reload the page to see the current fields."}`.
- Request bodies reject unknown fields (`422`). Who acted and when always come from the session, never the body.
- Each action writes one audit event `methodology_decision` with the field id, action and status only (never a value, quote or reason).

## Concepts

- A **field** is one thing to decide, identified by `field_id` (a fixed id such as `consolidation_approach`, or a row id such as `entity:ab12cd34`). Each field has a **record**.
- **Record**:

```json
{
  "field_id": "consolidation_approach",
  "suggestion": {
    "value": "Operational Control", "quote": "We consolidate on an operational control basis.",
    "document_id": "document::…", "file_name": "ghg_report_2024.pdf",
    "source_reference": { "page_number": 12, "text_snippet": "…" },
    "origin": "ai", "request_id": "…", "suggested_at": "2026-11-29T10:00:00.000Z"
  },
  "decision": { "status": "accepted", "value": "Operational Control", "by": { "name": "Jane Doe", "login": "jane@acme.com" }, "at": "2026-11-29T10:05:00.000Z" },
  "history": [ { "at": "…", "by": { "name": "Jane Doe", "login": "jane@acme.com" }, "action": "accept", "to": "Operational Control" } ],
  "value_history": [],
  "user_added": false,
  "explanation": { "field_id": "consolidation_approach", "label": "Organizational boundary approach", "reason": "…", "reason_note": null, "read_at": "…", "items": [ { "label": null, "reason": "…", "quote": "…", "document_id": "document::…", "file_name": "ghg_report_2024.pdf", "page": 12, "location": "p. 12", "checks": [], "implied": [] } ] }
}
```

  `suggestion` is `null` or the object above (no `model` key is returned, here or in `explanation`: the UI says "Sustentra's AI"). `decision` is `null` (pending) or `{status: "pending" | "accepted" | "edited" | "rejected", value, reason?, edited?: true, by: {name, login}, at}`; a rejected decision has `value: null`. `history` is the newest 50 events (`action`: `accept`, `edit`, `reject`, `revert`, `add_row`, `remove_row`). `value_history` holds the decisions before the current one (oldest first, at most 10), for Revert. `user_added` is true for rows the reviewer added (only those can be deleted).
- **Allowed moves** (anything else is `409`):

| From \ action | accept | edit | reject | revert |
|---|---|---|---|---|
| none / pending | accepted | edited | rejected | 409 |
| accepted | 409 | edited | 409 | the decision before this one |
| edited | **accepted** (the edited value stays; the decision gets `edited: true`) | edited | 409 | the decision before this one |
| rejected | 409 | edited | 409 | the decision before this one |

  `accept` happens only through the box's Accept (below), which skips a line that does not allow it. It takes the suggestion's value (or the value already set); with neither the line is skipped as `nothing_to_accept`. Revert with no earlier decision restores the detected value (the suggestion stays, pending), or an empty field when nothing was suggested. A previous decision that can no longer be restored refuses with `409` ("The previous value can no longer be restored (<reason>). Edit the value instead.").
- **Catalog** (the field definitions) is returned by `GET`. Each def: `{field_id, group, group_label, box, label, kind, user_added, required, allowed?, parts?, free?, shown_with_box?, ...}`. `kind` is `text`, `enum`, `entity`, `factor`, `gwp`, `date_range`, `entry_list`, `multiselect` or `year`. `box` is the id of the box the field is drawn in (see **Boxes**); a reviewer-added row carries the box of its group (`entities` rows in `boundary`, `factor:scope1:*` rows in `factors_scope1`, `factor:scope2:*` rows in `factors_scope2`, `gwp` rows in `gwp`). `shown_with_box` (only `scope2:instruments`): the field shows while that box shows.
- **Fixed fields**, in page order: `reporting_period` (date_range); `consolidation_approach` (enum: `Equity Share`, `Financial Control`, `Operational Control`); `scopes:covered` (multiselect: `Scope 1`, `Scope 2 location-based`, `Scope 2 market-based`); `boundary:acquisitions`, `boundary:leased_space` (text, optional); `boundary:entities` (text: the boundary sentence); `scope2:instruments` (free text, optional); `gas:co2|ch4|n2o|hfcs|pfcs|sf6|nf3` (enum: `Included`, `Declared absent`, `Not mentioned`); `category:scope1:stationary|mobile|process|fugitive`, `category:location:electricity|heating|steam|cooling`, `category:market:electricity|heating|steam|cooling`, `category:biogenic:direct|indirect` (enum: `Yes`, `No`, `Not detected`); `exclusion:boundary|inventory|materiality` (text); `gwp` (gwp); `calculation:approach`, `calculation:process` (text); `calculation:estimation` (entry_list, optional); `calculation:source_records` (multiselect with free additions, optional; options end with `Other`); `base_year:year` (year), `base_year:policy` (text), `base_year:restatement` (text, optional). Rows the reviewer adds: `entity:<id>`, `factor:scope1:<id>`, `factor:scope2:<id>`, `gwp:<id>`.
- **Groups** (`groups[]`): `boundary` "Organizational boundary", `gases` "Gases covered", `scope1` "Scope 1 emission categories", `scope2` "Scope 2 emission categories", `biogenic` "Biogenic emissions", `exclusions` "Exclusions", `factors` "Emission factors source", `gwp` "GWP source", `calculation` "Calculation methodology", `base_year` "Base year and recalculation" (new). **The groups are unchanged** (the old combined `scope2` group stays in the list): section notes and requests are filed under a group id. The page itself is drawn from `boxes[]`.
- **Values by kind** (what `edit` takes and what a decision holds; anything that does not fit is `422` with a sentence):

| kind | value |
|---|---|
| `text` | string, at most 2000 characters |
| `enum` | one of the catalog `allowed` strings |
| `date_range` | `{ "start": "2025-01-01", "end": "2025-12-31" }` real calendar dates, `end` not before `start`. The stored value also carries `basis` (`Calendar year`, `Fiscal year`, `Not stated`, worked out by the server) and `start_implied` / `end_implied` flags |
| `multiselect` | array of `{ "option": "Scope 1", "wording": "the company's own words" }`; `option` is one of `allowed` (fields with `free: true` also take up to 10 own options of at most 60 characters), `wording` at most 200 characters (may be `""`); no option twice; `"None"` stands alone where a field lists it; an empty list is refused. **Scopes covered** takes exactly `Scope 1`, `Scope 2 location-based`, `Scope 2 market-based`: a new save with `Scope 3` or `Not stated` is `422` ("'Scope 3' can't be chosen. Sustentra calculates Scope 1 and Scope 2, so choose from ..."); a stored `Scope 2` is read as both Scope 2 options (see **Values read from older saves**). **Source records** list `Other`: put the company's own words in its `wording` (required, else `422`); free additions still work |
| `year` | a whole year from **1990** to the year the engagement's reporting period ends (the current year when the engagement has no period). Send `2019` or `"2019"` (four digits); it is stored and returned as the number `2019`. `422` with a sentence for anything else (`1989`, a year after the period's end year, `"19"`, blank, `2019.5`, a date, `true`) |
| `entry_list` | array of at most 10 `{ "source_type": "...", "method": "..." }` (source type at most 60 characters and unique, method at most 300, both required); `[]` is allowed |
| `entity` | `{ "name": "...", "facilities": ["..."], "equity_share_pct": 80, "financial_control": null, "operational_control": "Yes" }`; percents 0-100 or `null`. Entity values from older saves are shown upgraded (`included`, `control_quoted`); read the catalog `parts` to draw the editors |
| `factor` | `{ "database": "2025 GHG Emission Factors Hub" }`, and optionally `"source_id"` (or `null`, which leaves it out): one of `epa_ghg_hub_2025`, `green_e_residual_mix_2025`, `egrid_2023`, `desnz_ghg_conversion_2026` (the sources `GET /reference/recalculation` lists) or, kept valid for rows that already hold them, the retired `epa_ghg_hub_2024` and `epa_40cfr98_subpart_c`. **There is no Year column (PRO-7): the row has no `edition` part.** A value that still carries an `edition` (older rows, an older client) is accepted: it is not stored as a part, the year is joined to the words ("EPA Hub" + "2024" is stored as "EPA Hub 2024", once) so the row still names the same source. The words are kept as written; `source_id` is the source the calculation reads for the row's scope (BE-11e). Blank, the words are mapped (`ef_source.normalise`): "40 CFR Part 98 Subpart C" is Subpart C; the EPA Hub is read by its year in the words (2025 or 2024); "eGRID" / "eGRID2023" is eGRID2023; "Green-e" or "residual mix" is the Green-e residual mix; "DESNZ", "BEIS", "DEFRA" or "UK Government conversion factors" is the DESNZ factors; anything else keeps the default, Hub 2025, and `ef_sources` says so. A source that is listed but not loaded yet (`available: false`: eGRID2023, Green-e, DESNZ) is never used for a number: the scope keeps Hub 2025 and `ef_sources` flags `source_not_loaded`. An unknown `source_id` is `422`. The `source_id` editor lists only the offered sources (`parts[].allowed`). **A Scope 1 row offers `epa_ghg_hub_2025`, `epa_ghg_hub_2024` and `epa_40cfr98_subpart_c` only** (calculation panel spec row 13; no electricity source). A row that already holds another source keeps it and it still validates |
| `text` on `calculation:process` (catalog `link: true`) | `{ "text": "...", "url": "https://..." }`: `text` as any free text (at most 2000 characters); `url` optional (`""` or left out is no link), at most 2000 characters, only `http://` or `https://` with a host, no spaces, control characters or invisible format characters (Unicode Cf and Zs, such as U+202E); a malformed address such as `http://[::1` is a `422`, never a 500; `javascript:`, `data:`, `file:` and the like are `422`. Plain text (`"words"`) is still accepted and is saved as `{ "text": "words", "url": "" }`. A value saved as plain text before is returned as `{ "text": "...", "url": "" }` (suggestion, decision, `value_history` and history `to`; the stored record is not rewritten). Every other `text` field is unchanged |
| `gwp` | `{ "set": "AR5", "horizon": "100-year", "applies_to": "default" }` (`applies_to` is what the read found: no screen edits it, `/edit` ignores one sent and keeps the stored one while the set is unchanged (a save back to a set the row had takes that set's note), and an Accept drops a refrigerants-only one; an embedded-in-factors one stays and its set drives nothing); `horizon` is `100-year`, `20-year`, `500-year` or `Not stated` (`Not stated` can be accepted; no horizon is assumed, so that set calculates nothing, see `verification.md`); `applies_to` optional, at most 200 characters |

  `GET` also returns `ef_sources`: `{ "s1": {source_id, origin: "methodology" \| "none", flag: null \| "no_decision" \| "unmapped" \| "ambiguous" \| "several_sources" \| "source_not_loaded", row, label, text, accepted_source_ids[], other_source_ids[], unmapped_text[], not_loaded[], tables: {<table>: {source_id, origin, flag, message}}}, "s2": {…} }`, the source each scope calculates with. **There is no default source.** `source_id` is the scope's lead table (Scope 1 stationary, Scope 2 electricity), `null` when there is none. Each table (`stationary`, `mobile` for s1; `electricity_location`, `steam_heat` for s2) is calculated on the only accepted source that supplies it. Nothing accepted, a source that is not loaded yet (`message`: it isn't available in Sustentra yet) or several to choose between (the reviewer picks on the line) leave the figures that need a factor empty. 40 CFR Part 98 Subpart C (retired) has no electricity or steam table, so Scope 2 is not calculated on it alone (open item `scope2_ef_source`).

  `GET` also returns each catalog def's `parts` (`[{key, label, kind: "text" | "list" | "percent" | "enum", allowed?}]`) for entity, factor and gwp, so a blank row can be drawn.

- **Boxes** (`boxes[]` in `GET`; PR 1 of 4). The page is drawn as boxes, in the order of Claire's sheet. A box is a view of fields: nothing is stored on it. Its own actions (PR 2 of 4) are Accept the box, the box's history, a note on the box and a client request on the box; each is below. Each entry: `{ "box", "label", "field_ids", "row_groups", "shown", "notes_key", "request_key" }`.
  - `field_ids`: the fixed fields of the box in the sheet's row order. Rows the reviewer added or the read found (`entity:`, `factor:scope1:`, `factor:scope2:`, `gwp:`) are not listed; they belong to the box named by `row_groups` (the row's catalog def also carries `box`).
  - `shown`: `false` only for the three scope boxes, and only when Scopes covered has a value that leaves the scope out (see below). A hidden box is hidden with every field in it.
  - `notes_key`: the `target_key` for a `methodology_section` note on the box (the box id; where a box is also a group it is the group id, so notes already filed under the group stay on the box). Post and read it with `POST /engagements/{id}/comments` and `GET .../comments` as `{target_type: "methodology_section", target_key: notes_key}`, as for any note; the notes show in the activity feed and in the workpaper's Notes sheet ("Methodology review, section: <box label>").
  - `request_key` (PR 2): the `source.fieldKey` for a client request on the whole box, `"box:<box id>"` (for example `box:boundary`). See "Mark a row or a box for client follow-up".

| `box` | `label` | `field_ids` (in order) | `row_groups` |
|---|---|---|---|
| `boundary` | Organizational boundary | `reporting_period`, `consolidation_approach`, `boundary:entities`, `exclusion:boundary`, `boundary:acquisitions`, `boundary:leased_space`, `scopes:covered` | `entities` |
| `gases` | Gases covered | `gas:co2`, `gas:ch4`, `gas:n2o`, `gas:hfcs`, `gas:pfcs`, `gas:sf6`, `gas:nf3` | |
| `scope1` | Scope 1 emission categories | `category:scope1:stationary`, `mobile`, `process`, `fugitive` | |
| `scope2_location` | Scope 2 location-based | `category:location:electricity`, `heating`, `steam`, `cooling` | |
| `scope2_market` | Scope 2 market-based | `category:market:electricity`, `heating`, `steam`, `cooling`, `scope2:instruments` | |
| `biogenic` | Biogenic emissions | `category:biogenic:direct`, `category:biogenic:indirect` | |
| `exclusions` | Exclusions | `exclusion:inventory`, `exclusion:materiality` | |
| `factors_scope1` | Scope 1 emission factors source | (rows only) | `factor:scope1` |
| `factors_scope2` | Scope 2 emission factors source | (rows only) | `factor:scope2` |
| `gwp` | GWP source | `gwp` | `gwp` |
| `calculation` | Calculation methodology | `calculation:approach`, `calculation:process`, `calculation:estimation`, `calculation:source_records` | |
| `base_year` | Base year and recalculation | `base_year:year`, `base_year:policy`, `base_year:restatement` | |

  `exclusion:boundary` ("regions or facilities excluded from the organizational boundary", sheet row 6) keeps its group `exclusions` but is drawn in the `boundary` box. `boundary:entities` (the boundary sentence) is not a row of the sheet and is not drawn: the facility list (`facility_list`, below) stands in its place.
- **Which scope boxes show** (ruling Q6 and the sheet's column F). The box needs its scope in **Scopes covered**: `scope1` needs `Scope 1`, `scope2_location` needs `Scope 2 location-based`, `scope2_market` needs `Scope 2 market-based`. The value read is the reviewer's accepted or edited decision; while undecided, Sustentra's AI's suggestion; a rejected field, or one with no suggestion, has **no value**. **With no value at all, all three scope boxes show.** A stored value that names none of the three (`Not stated`, or `Scope 3` alone, or both) counts as no value, so all three show; `Scope 3` beside a current scope is ignored. Because of this, `scope2:instruments` shows on an engagement whose Scopes covered is empty. Other boxes are always shown.
- **Which rows show.** `required: true` is the sheet's "Must appear": the row is always on the screen and shows Not detected when the documents are silent. `required: false` is "Only if the company has a value": hidden until it has a suggestion or decision, or the reviewer reveals it (`POST .../{field_id}/reveal`). Optional rows now: `boundary:acquisitions`, `boundary:leased_space`, `scope2:instruments` (also shown while its box `scope2_market` is shown), `calculation:estimation`, `calculation:source_records`, `base_year:restatement`. `base_year:year` and `base_year:policy` must appear (`reveal` on them is `422`).
- **Values read from older saves** (read-time upgrades; the stored record is never rewritten, and every old value still works with Accept, Edit and Revert):
  - `scopes:covered`: a stored `Scope 2` is returned as both `Scope 2 location-based` and `Scope 2 market-based`, each with the company's wording the old option had. `Scope 3` and `Not stated` are returned as stored. Applied to the suggestion, the decision, `value_history` and `history[].to`.
  - `scope2:instruments`: a stored list of options is returned as text, `"RECs or other energy attribute certificates (their wording); PPA or VPPA"` (an option with no wording is just the option). Revert to an older list value restores it as that text.
- **The old `factors` box (split into `factors_scope1` and `factors_scope2`, 15 Dec 2026).** Nothing stored is rewritten. A section note filed under `factors` is listed in `unplaced_notes[]` like the old `scope2` ones and stays there. A request filed on `box:factors` stays on the `methodology:factors` node of the Requests tree (it is not attached to either new box; `box:factors` is no longer accepted for a new request, `404 box_not_found`; an old closed request on it can still be reopened). A whole-box Accept the audit log holds for `factors` is shown in `GET .../boxes/{box}/history` of the box that holds the rows it accepted (a row id says which; `field_ids` and `count` are cut to that box's rows), and the activity log still names it "Emission factors source". `POST .../boxes/factors/accept` and `.../boxes/factors/history` are `404 box_not_found`.
- **Notes on a section that is no longer a box** (`unplaced_notes[]` in `GET`, ruling Q2). The old combined `scope2` group has no box. Live notes (`methodology_section`) filed under any key that is not a box id are listed as `{ "notes_key": "scope2", "notes_count": 2, "latest_note_at": "2026-12-08T10:00:00+00:00" }`, counts only, never text; `[]` when none. They are never moved to another box: open one with `GET .../comments?target_type=methodology_section&target_key=scope2`. Suggested label: "Notes on sections no longer shown".
- **Notes on entity rows** `[PRO-4]` are in the same `unplaced_notes[]`, one entry per row with live notes, with two more keys: `"target_type": "methodology_field"` (the notes are filed there, under `notes_key`) and `"label": "Organizational boundary › Entity"`.

---

## GET /api/v1/engagements/{engagement_id}/methodology-review  `[live on staging]`

- Who: readers. Response `200`:

```json
{
  "prefill_ran_at": "2026-11-29T09:58:00.000Z",
  "auto_read": null,
  "fields": [
    { "field_id": "reporting_period", "suggestion": null, "decision": null, "history": [], "value_history": [], "user_added": false,
      "display_state": "has_value", "shown": true, "issue": null }
  ],
  "catalog": [ { "field_id": "reporting_period", "group": "boundary", "group_label": "Organizational boundary", "label": "Reporting period", "kind": "date_range", "user_added": false, "required": true, "box": "boundary" } ],
  "groups": [ { "group": "boundary", "label": "Organizational boundary" } ],
  "boxes": [ { "box": "boundary", "label": "Organizational boundary", "field_ids": ["reporting_period", "…"], "row_groups": ["entities"], "shown": true, "notes_key": "boundary" } ],
  "unplaced_notes": [],
  "row_groups": [ "entities", "factor:scope1", "factor:scope2", "gwp" ],
  "ai": { "enabled": true, "reason_code": null, "reason": null }
}
```

  `fields[]` is one record per fixed field, then the rows the reviewer added or the read found (oldest first). Extra keys per field: `display_state`, `shown` (always `true` for rows) and `issue` (below). A factor row also has `database_name`: the listed source's full name when the row's value names one (its `source_id`, else its words), else `null`; show it in place of the company's words.  `database_sources` is `[{ id, name }]`, every source the calculation reads the value as (retired ones too): the editor shows them as selected while the value stores no `source_id`; nothing is stored by showing them. The old `shown_note` key is gone (the conditional instrument row has no "shown because the AI found it" sentence now).
  - `issue`: `null`, or `{ "code": "mismatch" | "not_100_year", "message", "resolved": bool, "resolved_by": { "name", "login" } | null, "resolved_at": ISO time | null }`. Only Scope 1 emission factor rows (`factor:scope1:*`) and GWP rows (`gwp`, `gwp:*`) can have one; Scope 2 rows never do. Show a red box with `message` while `resolved` is false, a Resolve button, and keep the box's Accept disabled. `POST .../{field_id}/edit`, `reject`, `revert` and `resolve` and the box Accept also return `issue` on the record. A row with both issues shows `not_100_year` first; one Resolve clears every open issue of the row and returns `resolved: true`.
    - `mismatch`: the values the company column holds from the company's workbook do not match what the company states.
      - A Scope 1 emission factor row: every CH4, N2O and CO2 emission factor found on a stationary line (reviewer's accepted or edited value, else the located one) against the row's source (its `source_id`, else the source its words name) for the line's fuel. The workbook need not name a source. A factor differs when it is more than 0.5% from the source's figure; units are converted only within mass, energy, volume (no heat content of the company's), and where the source publishes a per-unit factor, its own per-MMBtu factor times its own heat content also counts as matching. A figure also matches when the source's, rounded to the workbook value's significant digits, equals it. With several Scope 1 rows, a factor is held against a row only when every other row that states a source can compare it and differs too.
      - Nothing is raised with no workbook values, no stated source, a source not loaded in the database (eGRID, Green-e, DESNZ today), or nothing comparable (fuel, gas or unit; a factor with no unit, or whose mass or kind of ton the workbook does not print, is not compared; Sustentra's AI-located factors have a unit only when the cell's header and row print both mass and denominator).
      - A GWP row whose use is general (not limited to refrigerants, not embedded in third-party factors): the AR the row names, against the AR the workbook's GWP values are (CH4 25 and N2O 298 is AR4; 28 and 265 is AR5; 27 or 29.8 and 273 is AR6). Mixed values (for example 28 with 298) raise nothing.
    - `not_100_year`: a GWP row whose time horizon is 20-year or 500-year. "Not stated" raises nothing.
    - The issue looks at the row's accepted or edited value, else at its suggestion; a rejected row has none. Resolve reopens (`resolved: false`) when what the issue compares changes: the row's source, set or horizon, or a differing workbook value.
  - `display_state`: `has_value` (a suggestion, or a decision that is not a bare pending one), `not_detected` (a read finished and found nothing), `not_checked` (no read has covered it).
  - `shown`: required fields are always shown; optional fields (`required: false`, listed under **Which rows show**) are shown only once they have a value or the reviewer revealed them (`reveal`).
  - `auto_read`: `null`, or `{ "state": "waiting" | "reading" | "skipped" | "failed" | "done", "file_names": ["…"], "reason": "…" | null }`; `done` adds `not_read` and `result`; `failed` may add `status`. A marker older than 10 minutes is not shown. `ai` says whether suggestions can be asked for now: `enabled`; otherwise `reason_code` is `off`, `not_configured`, `cap_reached` or `no_documents` and `reason` is the sentence to show. The reason sentences never state an amount. `provider`, `model`, `month_spend_usd`, `scan_spend_usd`, `scan_pages` and `cap_usd` are sent to `provider_admin` (Sustentra staff) only, never to an org_admin or org_member. Show the spend line when they are present (staff keep it); it disappears on its own for customers when they are absent.
  - **Values the engagement already knows (no AI, no cost).** Opening the page (by a writer, on an active engagement) puts suggestions on fields from what Setup and the supporting documents say, in the same `suggestion` slot as the AI's. They are pending: nothing counts until a person accepts, edits or rejects them. `suggestion.origin` is `"setup"` or `"evidence"` (never `"ai"`; no `explanation`, no `model`), `suggestion.from` says where in words, and `quote`/`document_id`/`file_name` are empty.
    - `origin: "setup"`: `reporting_period` (Setup's two dates), `scopes:covered` (Setup's data scope "Scope 1 & 2": Scope 1, Scope 2 location-based, Scope 2 market-based).
    - `origin: "evidence"`: `category:scope1:{stationary,mobile,fugitive}` and `category:{location,market}:{electricity,heating,steam,cooling}` get `"Yes"` when at least one supporting document is placed in the category (a line of it, or for Scope 1 its General folder). A locked category and set-aside documents do not count. The suggestion lists the documents: `documents: [{document_id, file_name}]` (at most 5) and `documents_total`. Process and biogenic categories are not filled. None is made (and one made before is taken back) while Scopes covered has a value that leaves out the box's scope.
    - Rules: a field a person decided (accepted, edited or rejected) is never changed; a field with an AI or rules suggestion keeps it; a still-pending suggestion of this kind is rewritten when Setup or the documents change and removed when nothing supports it any more. An accepted value is not changed when Setup changes later (there is no "changed" prompt for it yet). A `provider_admin` read writes nothing. If the documents cannot be read, the Setup values are still made and suggestions already made from documents are left as they are.
- Errors: `404 Engagement not found.`
- UI notes: the Methodology review screen. After any action, replace that one field's record with the action's response; reload `GET` after a prefill finishes.
- `facility_list` `[PRO-121]`: the company's facility list as its documents give it: `{ "state": "pending" | "accepted" | "none", "signature", "facilities": [ { "facilityId", "name", "address"?, "accountNumbers"?, "meterNumbers"?, "gridRegion"?, "sharePct"?, "jointVenturePct"?, "listKey", "source": { "document_id", "file_name", "quote", "source_reference" } } ], "excluded": [ { "name", "reason", "source" } ], "removed": [ "<listKey>" ], "repeated", "unread", "unread_rows": [ { "file_name", "count", "rows": [ "<text>" ] } ], "unread_documents", "blocked_by" }`. A facility a reviewer added has `"added": true` and no `listKey` or `source`. One accepted before that no document names stays in the list, also with no `source`.
  - Read with no AI call from: facility list documents (`CT-GHG-FACSRCLIST`, `CT-FACILITY-NAME`: name, location, operating status of each record); workbook and CSV tables of the summary documents, by type or moved there by a reviewer (a facility or site name column with an address column, a sheet named as a facility or site list, or a facility list's own columns, see below; account, meter, status and ownership columns when there). Facility tables written in a Word document or a text PDF of those documents (a facility or site name column with an address, status or grid region column, every column known) are read the same way; a scanned PDF's are not. Such a table only suggests, and so does a workbook of an earlier year (its file name, or its facility sheet's own name and one-cell lines above the table, give a year before the inventory's and none of its years; other tabs, factor sets and base years never count). A Word or PDF document that gives a year before the inventory's, or another reporting year, anywhere in its text, table cells or file name suggests nothing at all. A date of writing ("Prepared March 2024", "Last updated 12/15/2024", a full date in a file name), a street number, a base year and a factor set are not the list's year.: a facility no other document lists, and a field empty everywhere else. It changes no value, excludes nobody and puts nobody back, and its unread rows switch off no exclusion. It never gives a share a document or a person gives; a workbook of an earlier year ("FY23" and "BaseYear23" included) gives no share and no grid region. A report is never `source` beside a reviewer's grid region it contradicts (the row then has no `source`), and naming a facility the reviewer added with another region does not send an accepted list back to waiting. One name in one city, where one address has no street, is one facility. Where nothing else lists facilities, the ones already listed stay. `source` is the document a filled share came from, else the one that lists the facility. `gridRegion`: a grid region a table states by eGRID subregion code or full name, never worked out; it fills only a facility with none while the list waits, only from the document the row names as `source` (so never beside another document's name), and never sends an accepted list back to waiting. A list accepted without `reports` on `settings.facilityShares` (before report tables were read) is read without them until its other documents change or the Accept is undone. When neither gives a facility there is no suggested list (`state` is `none`, or stays `accepted`; `facilities` is empty): show `settings.facilities`, editable, with the one Accept.
  - One strict check, "a table we fully understand" (`backend/app/services/facility_tables.py`), decides what is typed as the facility list on upload and which facilities are excluded. Every column is on a short list (facility or site name, address, city, state, ZIP, country, region, grid region, account number, meter number, ownership, owned or leased, status, size, business unit, notes, comments or reason) and the table has an address or a status; one row per facility, no repeated or empty name; every status is one we know; no title, note or legend about anything else, and no title, sheet name or file name (always checked) about another subject or another year.
  - Typed on upload: a workbook or CSV is typed as the facility list, with no AI, only when it has such a table and nothing else with rows (a cover or notes sheet may hold plain lines, no figures), and no quantity in a notes column. Any other file is typed exactly as without this check; a reviewer can choose "Facility list" with Set type.
  - Excluded: only by such a table of a workbook or CSV, and only when every row and document naming the facility agrees: its status says out of scope (excluded, not included, sold, closed, ...), or its sheet or the title directly above the table is only "Excluded sites" or the like (that table only). A filled notes, comments or reason cell must be one of the known reasons (sold, divested, closed, not owned, leased out, no operational control, no financial control, de minimis, with or without a date), else that facility stays. A legend, any other line about the status, and a cover or notes sheet with a line we do not know ("2025 site visits only") turn the statuses off. A facility a reviewer added is never excluded. A PDF's records exclude nobody.
  - Everything else stays in `facilities`, where the reviewer can remove it.
  - Every filled row ends in one group: a facility (listed or excluded), a header or title, a plain "Total" or "Subtotal" with only amounts (no number in an address, ZIP, account or meter column), or unread. Unread is what is left over, so nothing is skipped: a note, a placeholder such as "N/A", one filled cell after the last full row of a table with more columns (before another full row it is a facility with no address), an address with no name, two names in one row, a value in a column with no header, and a second table whose header we do not know with the rows under it. The first filled row of a sheet with a facility table is its title when it is one cell; one we do not know leaves nobody of that file excluded, with no message. Any other line is a title only when every word is known, one of them names a list (facilities, sites, locations, ...) and a facility table's header follows; the company's name alone is unread. A line above or between tables that is wholly a note about the document is not unread and changes no exclusion: "As of", "Last updated", "Updated", "Date" or "Revised" with a date; "Reporting year" or "Reporting period" with dates in the inventory's years; "Prepared by", "Reviewed by" or "Approved by" with a person's name (no place word, no facility of the list); "Version" or "Page" with a number. A header inside a table counts only when it repeats the table's or the strict check knows every cell. A name, address or city header seen again in the same row starts a second list ("Facility, Address, Plant, Plant address"). A filled cell under a header we do not know with a word for a site or "name" in it ("Plant", "Location name") makes its row unread, but not under one place word with a person, status or measure ("Site manager", "Plant size"); so does a street address in the name's column with none in the address column. Each hidden sheet with a facility table is one unread row ("Hidden sheet Old sites"). A header we use but do not know whole ("Site, Site manager") is also counted as unread.
  - Which sheets: all of a file typed or set as the facility list; of another workbook, those with a facility table or a header that says address or street.
  - An address is the address columns with the city, state, ZIP and country columns. Two are the same when every part both give is the same and one only leaves parts out. One name at different addresses is as many facilities, each with its own `facilityId` and `listKey`, none of them excluded, and `name` shows the address: "Warehouse (12 Dock Rd, Kent, WA)". A name of its own stays as written.
  - A row gives a facility again (`repeated`) when its name, address and the rest of the row are the same, or when it has an account or meter number of its own. Any other row that repeats a name in the same sheet is unread. In another sheet or document, a row with no address is the one facility of that name, and unread when there are several.
  - `listKey` is the name, and `name @@ address` when there is an address (lower case).
  - `unread`: how many rows could not be read; while there is one, or an `unread_documents`, `excluded` is empty. `unread_rows`: the same by file, with the text of the first 3 rows (`file_name` null: an entry of the exclusions item). `unread_documents`: the file names of workbooks that could not be read. `blocked_by`: of an accepted list, the unreadable workbooks that hold back an updated one (a facility list document, or a file that gave facilities to the accepted list); `state` stays `accepted` until they are replaced or set aside. Show each in one line.
  - An excluded facility is not in `facilities`; it is in `excluded`, and is suggested on `exclusion:boundary` ("Regions or specific facilities excluded from organizational boundary", `origin: "evidence"`) as "Reno Depot (sold 2024); Troy Office", the company's reason only when it gave one. When a reviewer already decided that field, or it holds the AI's own suggestion, a facility its text does not name stays in `facilities`; it names one only as a whole entry between semicolons, `Name` or `Name (reason)` with one of the known reasons ("not controlled" too). `Name (any other reason)` keeps the facility in and is counted in `unread`.
  - A facility is one of `settings.facilities` when the name and the address are the same; by the name alone only when each side has one of that name and one of the two has no address. Otherwise it is a new row with a new id, and the accepted one stays. A removed facility is compared the same way, and its id is not given to another. A match keeps its `facilityId` (one stored without an id gets `name-<slug>`, the id its placements are under), a name the reviewer gave it, and its grid region, shares and numbers where the document gives none. A share that was the joint venture's % follows a change of that % in the document.
  - `pending`: the list waits for the box's Accept. `accepted`: this list was accepted (a change in what the documents say makes it `pending` again); it stays accepted when its documents are removed or cannot be read. `none`: no document lists a facility and none was accepted; `settings.facilities` stands as it is.
  - The reviewer's edits before Accept (renamed, removed, added, shares) are saved as `settings.facilityDraft = { "signature", "facilities", "removed" }` through the engagement `PATCH`; `removed` holds the `listKey` of each company facility taken out. What the reviewer did survives a change in the documents, before and after Accept: names stay, added facilities stay, and a removed one stays out unless added again. A facility that was accepted (with the list, or its share before the lists) stays when the documents stop naming it, until the reviewer removes it; one typed in and never accepted goes.
- `facility_shares` `[PRO-20]`: the Organizational boundary box's share column, one row per facility of `settings.facilities`: `{ "approach": "Equity Share" | "Financial Control" | "Operational Control" | null, "state": "no_approach" | "pending" | "accepted", "rows": [ { "facility_id", "share_pct", "entered_pct", "changed_from_pct", "corrected_from_pct" } ], "accepted_by", "accepted_at", "carried", "emptied" }`. `emptied`: every facility of an accepted list was removed (`state` is `pending`).
  - `carried` `[PRO-4]`: `{ facility_id: % }` for the facilities of the list the box shows (the waiting company list, else `settings.facilities`): what each counts at while no share is entered. The page shows it as the value in that facility's share box. Equity Share only; `{}` otherwise.
  - `approach` is the accepted `consolidation_approach` (an edited one waits for Accept). The column header names it: "Share (Equity Share)" / "Share (Financial Control)" / "Share (Operational Control)".
  - `share_pct` (exactly what the recalculation applies): `[PRO-121]` Operational and Financial Control: 100, unless another share was chosen for the facility under this approach (`controlShare`: 0, or under Financial Control also its `jointVenturePct`) and the list was accepted with it under this approach. `entered_pct` is the chosen one, which waits for Accept while it differs. `sharePct` is not read. Equity Share: the `sharePct` entered; with none, the carried share; else null. An entity row accepted before PRO-4 still carries its equity % to a facility with no share entered (the mapped one, else the one entity naming it; a name that more than one facility goes by, each one's own address in brackets aside, gets none by name). A new entity row decides nothing: none can be accepted. No approach: 100. A facility at 0 is outside the boundary.
  - `changed_from_pct`: the approach changed this share since the last Accept of the list ("Changed from [x]%"); before any Accept the share in force was the default 100. Cleared by Accept.
  - `corrected_from_pct`: under the approach of the last Accept, a reviewer changed a share from the first value accepted for it ("Corrected from [x]%"). Stays after Accept.
  - `state`: `accepted` while the approach and every share equal what was last accepted; any change (a share, a facility added, the approach) makes it `pending` again.

## POST /api/v1/engagements/{engagement_id}/methodology-review/facility-shares/accept  `[PRO-20]`

- Who: writers, open engagement. The one Accept for the whole facility list: records the shares under the accepted approach in `settings.facilityShares` (written only here; a Setup save keeps it) and writes the audit event `facility_shares_accepted` (`{approach, facilities}` only). Returns the `facility_shares` object above plus `facilities` (`settings.facilities` after the Accept), `accepted_list` (`settings.facilityList`, or `null`), `recalculation` (`settings.recalculation`, whose inputs by facility follow the list), and the engagement's `facilities_rev` and `updated_at` after it. Finish the page's own saves before calling it.
- Body `[PRO-121]`: `{ "signature", "facilities": [ ... ] }`, the list as the page shows it (required while `facility_list.state` is `pending`). It is only compared with what the server has (the saved draft, else the suggested list; else `settings.facilities`), so an edit must be saved first. A pending list then replaces `settings.facilities`, is recorded in `settings.facilityList` (action-owned) and `settings.facilityDraft` is dropped. A later edit of a name, share or other field, or a facility added or removed, clears this Accept: `facility_shares.state` is `pending` again.
- Errors: `409 {code, message}`: `no_approach_confirmed` ("Accept the organizational boundary approach first."), `no_facilities`, `facility_share_missing` ("Enter a share for every facility before accepting: ..."), `facility_list_changed` (no list sent, one from an older read, or not the list the server has), `facility_share_not_allowed` (a sent share the approach does not allow). `422`: a facility with no name ("Every facility needs a name."), `facility_list_too_large` (the list is over its 420 KB cap). `409 busy_try_again` under contention.
- Shares are saved with the facility list through `PATCH /engagements/{id}` (`settings.facilities[].sharePct` and `jointVenturePct`, 0 to 100). Under Equity Share the recalculation reads a saved share at once; it does not wait for this Accept. `[PRO-121]` A share chosen under a control approach is saved as `settings.facilities[].controlShare` and counts only after this Accept, under that approach; an Accept under another approach drops it.

## GET /api/v1/engagements/{engagement_id}/methodology-review/boundary-approach  `[PRO-125]`

The accepted organizational boundary approach, for the header's Details. Who: readers. Response `200`: `{"approach": "Operational Control"}`, or `{"approach": null}` while none is accepted (an edited value waiting for Accept is not accepted). Unknown or invisible engagement: 404.

## GET /api/v1/engagements/{engagement_id}/methodology-review/auto-read  `[live on staging]`

Small status, polled while a read is running (about every 3 seconds).

- Who: readers. Response `200`: `{ "auto_read": null | { "state": "waiting" | "reading" | "skipped" | "failed" | "done", "file_names": [], "reason": null } }` (the same object as in `GET`).

## POST /api/v1/engagements/{engagement_id}/methodology-review/prefill  `[live on staging]`

Ask Sustentra's AI to propose values from the client's summary documents (reports, boundary statements, methodology documents). It never changes a decision a reviewer made; it only writes suggestions.

- Who: writers. No body.
- Response `200`, at once (the read runs in the background): `{ "state": "started", "auto_read": { "state": "reading", "file_names": ["…"], "reason": null } }`. If a read is already running for this engagement: `{ "state": "joined", "auto_read": { … } }` (never a second read). If nothing changed since the last successful read, the answer is immediate with no AI call:

```json
{ "reused": true, "read_at": "2026-11-29T09:58:00.000Z", "suggested": 0, "dropped": {}, "dropped_detail": [], "kept_reviewer_decision": 0, "documents_read": [ { "document_id": "…", "file_name": "…", "truncated": false } ], "failed_sections": [] }
```

  Then poll `GET .../auto-read` until `state` is `done` (it carries `result`: `{suggested, dropped: {reason: count}, kept_reviewer_decision, documents_read: [{document_id, file_name, truncated, not_read?, note?}], failed_sections, read_at, dropped_detail}` and `not_read`) or `failed` (with `reason`). Then reload `GET .../methodology-review`.
- Errors (`detail` is a sentence for the user):

| Status | When |
|---|---|
| 409 | the AI is switched off, not configured, or this month's limit is reached (the `ai.reason` sentences); no summary document ("Upload the company's GHG inventory report, boundary statement or methodology document first."); a read is already running for the organization; documents could not be read; the AI refused or its answer was unusable (nothing kept) |
| 502 | the AI could not be reached, or its answer could not be saved |
| 503 | the read could not start: "Sustentra's AI could not start reading the documents. Try again." |
| 403, 404, 409 | the usual role / engagement / archived answers |

- Side effects: AI calls are recorded in the usage ledger; audit `methodology_prefill` (outcome and counts only; the cost is in the usage ledger, staff only) or `methodology_prefill_reused`.
- Idempotency: safe to click twice (the second joins or reuses). Do not poll `prefill` itself; poll `auto-read`.
- What it suggests for the fields of PR 1 of 4 (the prompt version is now `4`, so the first read after the deploy is a new read, never a reuse of an older one): `scopes:covered` as `Scope 1`, `Scope 2 location-based`, `Scope 2 market-based` (a Scope 2 quote that names no method gives both options; Scope 3 is not asked for); `scope2:instruments` as a text suggestion; `base_year:year` as a number, only when the quote prints it; `base_year:policy` and `base_year:restatement` as text. Every suggestion carries its quote, document and page like the others.
- UI notes: the "Read documents again" / "Find suggestions" button; disable when `ai.enabled` is false and show `ai.reason`.

## POST /api/v1/engagements/{engagement_id}/methodology-review/{field_id}/resolve  `[B1]`

Clears the red box (the issue) of an emission factor row or a GWP row. It does not accept the row and changes no number: the calculation uses only the databases and GWP sets that are accepted, so the verifier still clicks Accept afterwards.

- Who: writers (`403` provider_admin and clients, `404` another org's engagement, `409 Engagement is archived.`). Body (optional): `{ "note": "text, at most 500 characters" }`; any other key is `422`.
- Response `200`: the field's record with `issue` now `resolved: true`, `resolved_by` and `resolved_at` set. One Resolve clears every open issue of the row. `history` gains `{ "at", "by", "action": "resolve", "code", "fingerprint", "note"? }` for each; the latest resolution of each code is also kept on the stored record, so it outlives the 50-event history cap. The decision, the value and the suggestion are unchanged.
- Errors: `404` (unknown or removed field), `409 "'<label>' has no open issue to resolve."` (a field that cannot have an issue, no issue now, or already resolved), `422` (a note that is not text or too long), `409 busy_try_again`.
- Reopening: the issue has a fingerprint made of what it compares. When that changes (the row is edited to name something else, or the workbook's value changes) the issue is open again and must be resolved again.
- Audit and activity: one `methodology_decision` event `{ field_id, action: "resolve", status }` (never the note), shown as "<who> resolved an issue on <field> in Methodology". The box history shows "Resolved the mismatch on '<label>'" (with `code` and `note`).

## POST /api/v1/engagements/{engagement_id}/methodology-review/boxes/{box}/accept  `[PR 2 of 4]`

"Accept" on a whole box (PRO-37). Every pending field of the box that has something to accept is accepted in one transaction, each taking the suggestion's value, or the value already set. It is the only Accept of a line. The fields' own history event carries `box` (the box id); the field's response record is otherwise unchanged. A row of the box (a factor source or a GWP set, read or added) is a field of it. An entity row is not (PRO-4: no screen draws one): it is never accepted, pending or edited, and is in neither `accepted` nor `skipped`. A row accepted earlier keeps carrying its equity % to a facility with none entered.

- Who: writers (`403` provider_admin and clients). No body. `404 box_not_found` for an id that is not one of `boxes[].box` (the old `scope2` group is not a box), `404` for another org's engagement, `409 Engagement is archived.`
- Response `200`: `{ "box", "label", "accepted": [field_id], "skipped": [{ "field_id", "label", "code", "reason" }], "fields": [record] }`. `accepted` and `fields` are in field id order; `fields` are the accepted records (without the `display_state` and `shown` that `GET` adds). `skipped` lists every other field of the box with a code and a plain sentence (`reason`):
  - `not_shown`: the field is not on the page (an optional field with no value, or the whole box is hidden by Scopes covered);
  - `already_decided`: accepted, edited or rejected already (Revert it first to decide again);
  - `nothing_to_accept`: nothing was suggested and no value is set;
  - `cannot_accept`: the value to accept no longer fits the field (the sentence says why), which is also what a blank reviewer-added row gives;
  - `history_full`: the record is too large to take one more event.
- Every other line is accepted, whatever it does to the calculation. Two general GWP sets, or a 20 or 500 year horizon whose issue was resolved, stop every total until one is rejected, edited or reverted (`gwp_blocked`); a Scope 2 source with no electricity or no steam and heat table (40 CFR Part 98 Subpart C) sets those lines aside.
- `409 box_has_open_issues` while any shown line of the box (a Scope 1 emission factor row or a GWP row), accepted or not, has an open issue: `detail` is `{ "code": "box_has_open_issues", "message", "box", "lines": [{ "field_id", "label", "code", "message" }] }`. Nothing is accepted or logged. Resolve each listed line (`POST .../{field_id}/resolve`, no note needed), then Accept the box again. A resolved issue does not stop the box.
- It never fails part-way: a field that cannot be accepted is skipped and the rest are accepted. Every save is in one transaction, so an unexpected failure leaves nothing saved.
- `409` when no field could be accepted (nothing is written or logged): `detail` is `{ "code": "nothing_to_accept" | "box_hidden", "message": "Nothing in '<box label>' is waiting to be accepted.", "box", "skipped": [...] }`, with the same `skipped` entries as a `200` (`box_hidden` when Scopes covered leaves the box out). `409 { code: "busy_try_again", message: "Someone else is saving this section. Try again." }` when another save holds the same records (a deadlock or lock timeout); retry. The same code is returned by the single-field actions.
- The Organizational boundary box holds the facility list. Its `accept` takes an optional body `{ "signature", "facilities" }`, the list the page shows: while the list waits it is accepted too, at the same moment (the same checks as `facility-shares/accept`). The response then carries `facility_shares` (that route's answer); a list that is refused leaves the fields accepted and is said in `list_refused`, and with nothing else to accept the refusal is the response. The audit event's `count` includes the list.

#### `POST /api/v1/engagements/{engagement_id}/methodology-review/boxes/{box}/undo-accept`

"Undo accept" on a whole box (PRO-159). Writers, open engagement. Body `{ "version" }`: `boxes[].version` as `GET` gave it.

- Every field of the box's latest Accept goes back to the decision it had just before it (an edited value is edited again, a suggestion waits again); values are kept. When that Accept also accepted the facility list, `settings.facilityShares` goes back to what it was before it, and what that Accept changed in `settings.facilities`, `facilityDraft`, `facilityList` and `recalculation` (kept in `facilityShares.changed`) is given back.
- Only what is still as the Accept left it is given back: anything saved since stays (field by field for a facility, value by value for the recalculation inputs). When the waiting list comes back, facility changes saved since the Accept are part of it. If `facilityList` itself changed since (a facility of the document removed), the list stays accepted.
- An Accept made before this was kept has no `changed`: Undo takes back the fields and the share Accept only, and leaves the list, its saved edits and the recalculation inputs as they are. A share that such an Accept dropped is not restored.
- `200`: `{ "box", "label", "undone": [field_id] }`.
- `409 busy_try_again` when the box changed since `version`; `409 not_accepted` when nothing in it is accepted.
- One audit event `methodology_box_accept_undone` `{ box, count, field_ids, at }`; the box's history shows one entry, "Undo accept on N items in '<box>'", with who and when.
- Audit and activity: one `methodology_box_accepted` event `{ box, count, field_ids, at }` (ids only, never a value, quote, reason or label), shown as "<who> accepted N items in <box label> in Methodology". There is no `methodology_decision` event per field for it.
- Numbers: the boxes that feed the calculation are `boundary` (the approach), `factors_scope1` and `factors_scope2` (emission factor sources) and `gwp`. Example (Kansas City Plant natural gas, 65,000 MMBtu; CO2 3,448.9 t, CH4 0.065 t, N2O 0.0065 t): with the Scope 1 emission factor source accepted, a pending GWP suggestion of AR4 shows **no recomputed CO2e** (Claire's Q2, 16 Dec: the figure waits for Accept, the line's `recomputed_awaiting` says why; it is never worked on the default AR5); after Accept on the `gwp` box it calculates on AR4, 3,448.9 + 0.065 x 25 + 0.0065 x 298 = **3,452.462 t CO2e**, the same either way.

## GET /api/v1/engagements/{engagement_id}/methodology-review/boxes/{box}/history?limit=  `[PR 2 of 4]`

The box's edit log (PRO-35): every event of every field and row in the box (a removed row's events stay) merged with the box's own events, newest first.

- Who: readers (provider_admin may read). `limit` 1 to 200, default 50 (`422` otherwise). `404 box_not_found` for an unknown box.
- Response `200`: `{ "box", "label", "items": [entry] }`. Two kinds of entry, both with `scope`, `at`, `by: { name, login }` and a one-line `text` ready to show:
  - `scope: "field"`: `{ field_id, label, box, action, from, to, from_text, to_text, edited, restored?, via_box_accept? }`. `action` is `accept`, `edit`, `reject`, `revert`, `add_row` or `remove_row`. `from` and `to` are the raw stored values (a legacy Scopes covered `Scope 2` is raw here and upgraded in `from_text`/`to_text`) and `from_text` and `to_text` the same in plain words (`"nothing"` for no value, `to_text: "rejected"` for a rejection, `"unknown"` when the earlier event was dropped). `from` is worked out at read time (the value after the field's earlier event, or the suggestion for the first one). `edited` is true when this event is an edit (not "the field is edited now"). `via_box_accept` is true when a whole-box Accept made it. Example `text`: `Edited 'Organizational boundary approach': Equity Share → Operational Control`.
  - `scope: "box"`: a whole-box Accept, `{ box, label, action: "accept_box", count, field_ids }`, `text`: `Accepted 2 items in 'Scope 1 emission categories'`. It sorts before the field entries it made.
- Depth (ruling Q14): each field keeps its newest 50 events; older ones exist only in the audit log without values. Box events come from the audit log.

## POST /api/v1/engagements/{engagement_id}/methodology-review/{field_id}/edit  `[live on staging]`

- Who: writers. Body: `{ "value": <value for the field's kind> }`. Works from any state.
- Response `200`: the record, with `decision.status: "edited"`.
- Errors: `404`, `422` (the value does not fit: sentence), `422 This field's history is too long to record another change. Contact support if you need more.`

## POST /api/v1/engagements/{engagement_id}/methodology-review/{field_id}/reject  `[live on staging]`

- Who: writers. Body: `{ "reason": "The report says equity share" }` (required; at most 500 characters).
- Response `200`: the record, with `decision: { status: "rejected", value: null, reason, by, at }`.
- Errors: `404`, `409` (not pending), `422` (blank or too long reason).

## POST /api/v1/engagements/{engagement_id}/methodology-review/{field_id}/revert  `[live on staging]`

- Who: writers. No body. Response `200`: the record, back at the previous decision (or the detected value).
- Errors: `404`, `409` (a pending field has nothing to revert; or the previous value cannot be restored).

## POST /api/v1/engagements/{engagement_id}/methodology-review/{field_id}/reveal  `[live on staging]`

"Add an item": show a hidden optional field and remember it for this engagement.

- Who: writers. No body. Response `200`: `{ "field_id": "boundary:acquisitions", "shown": true }`.
- Errors: `404` (unknown field, or a row), `422 '<label>' is always shown, so there is nothing to add.` (a required field).
- Idempotency: repeat is fine.

## POST /api/v1/engagements/{engagement_id}/methodology-review/rows  `[live on staging]`

Add a row: an entity, an emission factor source or a GWP set.

- Who: writers. Body: `{ "group": "entities" }`; `group` is `entities`, `factor:scope1`, `factor:scope2` or `gwp`.
- Response `201`: the new record plus its catalog def under `field`:

```json
{ "field_id": "entity:ab12cd34", "suggestion": null, "decision": null, "history": [ { "action": "add_row", "at": "…", "by": { "name": "Jane Doe", "login": "jane@acme.com" } } ], "value_history": [], "user_added": true,
  "field": { "field_id": "entity:ab12cd34", "group": "boundary", "label": "Entity", "kind": "entity", "user_added": true, "parts": [ … ] } }
```

- Errors: `409 This engagement already has the most rows a reviewer can add (200). Edit an existing row instead.`, `409 The row could not be added. Try again.`, `422` (validation).
- Idempotency: **not idempotent** (each call adds a row). Disable the button while sending.

## DELETE /api/v1/engagements/{engagement_id}/methodology-review/{field_id}  `[live on staging]`

Remove a row the reviewer added (it is marked removed, not erased).

- Who: writers. Response `200`: the record with `removed: true`.
- Errors: `404`, `409` sentence ("Reject it instead") for a field that came from the report or the fixed fields.

## GET /api/v1/engagements/{engagement_id}/methodology-review/documents/{document_id}/locations  `[live on staging]`

Where each suggestion read from this document is printed on it, so the viewer can outline it. Reads stored suggestions only.

- Who: readers. Response `200`:

```json
{ "document_id": "document::…", "items": [ { "field_id": "consolidation_approach", "entry": null, "page": 12, "located": true, "rects": [ { "x": 0.12, "y": 0.4, "w": 0.6, "h": 0.02 } ], "anchors": [], "place": null } ] }
```

`entry` is the index of a list entry's quote, else `null`. `rects` are 0..1 fractions of the page, one per printed line. A workbook, CSV, Word, text or email file has no pages: `page` is the stored one (or null), `rects` is empty and `anchors` says where the quote is, numbered as `GET /documents/{id}/content` numbers it:

```json
{ "kind": "cell", "sheet": "Emission Factors", "cell": "A19" }
{ "kind": "row", "row": 3, "column": 1 }
{ "kind": "line", "line": 12, "text": "operational control" }
```

The stored sheet and cell (or line) is used first; otherwise a search of the file, and only when the quote is in one place. When the reference names a cell or row (the link shows it), the quote is located only if the highlight includes it. A quote over several cells or lines has one anchor for each. `column: null` marks the whole CSV row; `text: null` the whole line. Only what `GET /documents/{id}/content` draws (its limits on sheets, rows, columns and cells) counts as located. `located: false` means the quote cannot be placed (not printed there, printed twice with no usable reference, past what the viewer draws, or a scan with no text): show the quote text, highlight nothing.

`place` is `{ "sheet": "Gas", "cell": "A19" }` for an unlocated source whose reference names a cell on a visible sheet of a workbook (never a hidden one), so the viewer can open there without a highlight; otherwise null.
- Errors: `404 Document not found.`

## Mark a row or a box for client follow-up

Not a Methodology route: call `POST /api/v1/engagements/{engagement_id}/requests` with `source.origin: "methodology_row"` and `source.fieldKey` set to the row's `field_id`, or (PR 2 of 4, PRO-31) to a whole box's `request_key` (`"box:<box id>"`, for example `box:gwp`) (see [requests.md](requests.md)). A row or a box has at most one open request: a second call returns the open one (`200`). A request on a box is a different request from one on a line of it; both work. A box key is accepted even when the box is hidden by Scopes covered. Scope 2 location-based and market-based both file on `methodology:scope2`: send the box label as `source.itemLabel` so the two read apart. `404 box_not_found` for `box:` plus an id that is not a box. In the Requests tree (Methodology tab) a box's request is filed on the node of the box's group: `methodology:<box id>` where the box is a group (`boundary`, `gases`, `scope1`, `biogenic`, `exclusions`, `gwp`, `calculation`, `base_year`), `methodology:factors` for `factors_scope1` and `factors_scope2`, and `methodology:scope2` for `scope2_location` and `scope2_market`.

---

## GET /api/v1/engagements/{engagement_id}/methodology-assistant/explain  `[live on staging]`

Why Sustentra's AI suggested something. Read-only; no AI is called.

- Who: readers. Query: `field` (a `field_id`, max 100) or `q` (words from a field name or value, max 300).
- Response `200`: `{ "matches": [ { "field_key": "gwp", "field": "GWP set", "suggested_value": "AR5, 100-year", "review_status": "pending", "ref": "doc:document::…", "explanation": { "...": "reason, quotes, locations" } } ] }` (at most 3). When nothing matches: `{ "matches": [], "note": "…" }`.

## GET /api/v1/engagements/{engagement_id}/methodology-assistant/summary  `[live on staging]`

- Who: readers. Query: `document` (text matched against file names, max 200, optional).
- Response `200`: `{ "suggestions": [ { "field_key": "gwp", "group": "GWP source", "field": "GWP set", "suggested_value": "AR5, 100-year", "review_status": "pending", "ref": "doc:document::…", "file": "ghg_report_2024.pdf", "location": "p. 12", "reason_recorded": true } ], "count": 12, "read_at": "…" }` (at most 80 listed; `count` is the full number). When none, a `note` is added.
- UI notes: both assistant routes feed the Assistant panel; see [assistant.md](assistant.md).

## GET /api/v1/engagements/{engagement_id}/consolidation-mapping  `[merging: BE-11b]`

Which consolidation entity each Setup facility belongs to (see the changelog entry BE-11b). The share comes from the facility row (see `facility_shares` above). The mapping only says which entity row accepted before PRO-4 carries its equity % to a facility with no share entered, under Equity Share. GET reports each facility's `state` as `no_approach`, `unmapped` (Equity Share, no share entered, `reason: facility_has_no_share`) or `facility_share`.

- Who: readers. Another organization's engagement is `404`.
- Response `200`: `{ "approach": "Equity Share" | "Financial Control" | "Operational Control" | null, "entities": [ { "entity_field": "entity:ab12cd", "entity": "Acme Midwest JV", "facilities": ["St. Louis Plant, MO"] } ], "facilities": [ { "facility_id": "fac-stl2", "name": "St Louis Plant", "state": "mapped_by_name" | "mapped_by_reviewer" | "unmapped" | "no_approach", "share_pct": 50.0, "source": { "kind": "methodology", "approach": "Equity Share", "entity": "Acme Midwest JV", "entity_field": "entity:bbbb", "basis": "equity_share_pct", "matched_by": "name" }, "reason": "facility_in_no_entity", "candidates": [ { "entity_field": "entity:bbbb", "entity": "Acme Midwest JV" } ] } ] }`. Only confirmed (accepted or edited) approach and entities count. `reason` and `candidates` appear only when `state` is `unmapped`; `share_pct` is then `null`. `reason` is one of `facility_in_no_entity`, `facility_in_several_entities`, `entity_has_no_equity_share`, `entity_inclusion_not_stated`.
- UI notes: an unmapped facility counts 0 in every total and the recalculation carries a `consolidated_share_unmapped` open item until it is mapped. With no approach confirmed, every facility is `no_approach` and Setup's shares apply.

## PUT /api/v1/engagements/{engagement_id}/consolidation-mapping/{facility_id}  `[merging: BE-11b]`

The reviewer's decision: this Setup facility belongs to this entity. Add-only (every decision is a new row; the latest wins) and audited (`consolidation_mapping_decision`, with the facility, the entity and the sequence number). It wins over the name match.

- Who: writers of an open engagement. Another organization's engagement is `404`.
- Request: `{ "entity_field": "entity:ab12cd" }`; `null` takes the mapping back (the name decides again).
- Response `200`: `{ "seq": 1, "facility_id": "…", "name": "…", "state": "mapped_by_reviewer", "share_pct": 50.0, "source": { … } }` (the same facility object as the GET).
- Errors: `404 unknown_facility` (not a Setup facility), `409 no_approach_confirmed`, `409 nothing_to_change` (the same entity again, also a double submit), `409 state_changed` (someone decided at the same moment), `422 unknown_entity` (not a confirmed entity row), `422` for a body that is not `{entity_field}`.
- Side effects: the audit event above. Nothing else; the next recalculation reads the mapping.

## An edit waits for Accept (MVP-436, Claire 9 Dec)

- **Seven gases always show.** `gas:*` are `required: true` and carry no `shown_with_any` (the key is gone from the catalog); `reveal` on a gas is `422` like any must-appear row. A gas the documents do not mention reads Not mentioned.
- **An edit removes acceptance.** `decision.status: "edited"` means *waiting for Accept*: the value is not used by the calculation, the Verification page or the workpaper's answers (there is no default in its place). Only `accepted` is in force.
- **The box's Accept takes `edited` lines**: the edited value stays, `decision.status` becomes `accepted` and `decision.edited` is `true`. Show the small "edited" marker whenever `decision.edited === true` (it stays after the re-accept) or the status is `edited`. A new edit sets `decision.edited: true` too; Revert restores the earlier decision with its own marker.
- Migration `0060_methodology_edit_reaccept` turned every existing `edited` Methodology decision into `accepted` + `edited: true`, so existing engagements' numbers do not change. Line decisions on documents are unchanged.
