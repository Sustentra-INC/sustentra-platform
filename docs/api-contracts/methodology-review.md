# Methodology review

The reviewer's decisions on the client's stated boundary, categories, gases, exclusions, factor sources, GWP and calculation methods. Sustentra's AI reads the client's summary documents and suggests values; the reviewer accepts, edits or rejects each one. All routes are `[live on staging]`.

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
  "explanation": { "field_id": "consolidation_approach", "label": "Consolidation approach", "reason": "…", "reason_note": null, "read_at": "…", "items": [ { "label": null, "reason": "…", "quote": "…", "document_id": "document::…", "file_name": "ghg_report_2024.pdf", "page": 12, "location": "p. 12", "checks": [], "implied": [] } ] }
}
```

  `suggestion` is `null` or the object above (no `model` key is returned, here or in `explanation`: the UI says "Sustentra's AI"). `decision` is `null` (pending) or `{status: "pending" | "accepted" | "edited" | "rejected", value, reason?, by: {name, login}, at}`; a rejected decision has `value: null`. `history` is the newest 50 events (`action`: `accept`, `edit`, `reject`, `revert`, `add_row`, `remove_row`). `value_history` holds the decisions before the current one (oldest first, at most 10), for Revert. `user_added` is true for rows the reviewer added (only those can be deleted).
- **Allowed moves** (anything else is `409`):

| From \ action | accept | edit | reject | revert |
|---|---|---|---|---|
| none / pending | accepted | edited | rejected | 409 |
| accepted / edited | 409 | edited | 409 | the decision before this one |
| rejected | 409 | edited | 409 | the decision before this one |

  Accept takes the suggestion's value (or the value already set); with neither it is `409` ("There is nothing to accept for '<label>' ..."). Revert with no earlier decision restores the detected value (the suggestion stays, pending), or an empty field when nothing was suggested. A previous decision that can no longer be restored refuses with `409` ("The previous value can no longer be restored (<reason>). Edit the value instead.").
- **Catalog** (the field definitions) is returned by `GET`. Each def: `{field_id, group, group_label, label, kind, user_added, required, allowed?, parts?, free?, ...}`. `kind` is `text`, `enum`, `entity`, `factor`, `gwp`, `date_range`, `entry_list` or `multiselect`.
- **Fixed fields**, in page order: `reporting_period` (date_range); `consolidation_approach` (enum: `Equity Share`, `Financial Control`, `Operational Control`); `scopes:covered` (multiselect: Scope 1, Scope 2, Scope 3, Not stated); `boundary:acquisitions`, `boundary:leased_space` (text, optional); `boundary:entities` (text: the boundary sentence); `scope2:instruments` (multiselect, optional); `gas:co2|ch4|n2o|hfcs|pfcs|sf6|nf3` (enum: `Included`, `Declared absent`, `Not mentioned`); `category:scope1:stationary|mobile|process|fugitive`, `category:location:electricity|heating|steam|cooling`, `category:market:electricity|heating|steam|cooling`, `category:biogenic:direct|indirect` (enum: `Yes`, `No`, `Not detected`); `exclusion:boundary|inventory|materiality` (text); `gwp` (gwp); `calculation:approach`, `calculation:process` (text); `calculation:estimation` (entry_list, optional); `calculation:source_records` (multiselect, optional). Rows the reviewer adds: `entity:<id>`, `factor:scope1:<id>`, `factor:scope2:<id>`, `gwp:<id>`.
- **Groups** (`groups[]`): `boundary` "Organizational boundary", `gases` "Gases covered", `scope1` "Scope 1 emission categories", `scope2` "Scope 2 emission categories", `biogenic` "Biogenic emissions", `exclusions` "Exclusions", `factors` "Emission factors source", `gwp` "GWP factors source", `calculation` "Calculation methodology".
- **Values by kind** (what `edit` takes and what a decision holds; anything that does not fit is `422` with a sentence):

| kind | value |
|---|---|
| `text` | string, at most 2000 characters |
| `enum` | one of the catalog `allowed` strings |
| `date_range` | `{ "start": "2025-01-01", "end": "2025-12-31" }` real calendar dates, `end` not before `start`. The stored value also carries `basis` (`Calendar year`, `Fiscal year`, `Not stated`, worked out by the server) and `start_implied` / `end_implied` flags |
| `multiselect` | array of `{ "option": "Scope 1", "wording": "the company's own words" }`; `option` is one of `allowed` (fields with `free: true` also take up to 10 own options of at most 60 characters), `wording` at most 200 characters (may be `""`); no option twice; `"None"` (instrument types) and `"Not stated"` (scopes) stand alone; an empty list is refused |
| `entry_list` | array of at most 10 `{ "source_type": "...", "method": "..." }` (source type at most 60 characters and unique, method at most 300, both required); `[]` is allowed |
| `entity` | `{ "name": "...", "facilities": ["..."], "equity_share_pct": 80, "financial_control": null, "operational_control": "Yes" }`; percents 0-100 or `null`. Entity values from older saves are shown upgraded (`included`, `control_quoted`); read the catalog `parts` to draw the editors |
| `factor` | `{ "database": "EPA Hub", "edition": "2024" }`, and optionally `"source_id": "epa_ghg_hub_2025" \| "epa_ghg_hub_2024" \| "epa_40cfr98_subpart_c"` (or `null`, which leaves it out). The words are kept as written; `source_id` is the source the calculation reads for the row's scope (BE-11e). Blank, the words are mapped: "40 CFR Part 98 Subpart C" is Subpart C, "EPA GHG Emission Factors Hub" with edition 2025 or 2024 is that Hub; anything else (no edition, another year, another database) keeps the default, Hub 2025, and `ef_sources` says so. Any other `source_id` is `422` |
| `gwp` | `{ "set": "AR5", "horizon": "100-year", "applies_to": "default" }`; `horizon` is `100-year`, `20-year`, `500-year` or `Not stated`; `applies_to` optional, at most 200 characters |

  `GET` also returns `ef_sources`: `{ "s1": {source_id, origin: "methodology" \| "default", flag: null \| "no_decision" \| "unmapped" \| "several_sources", row, label, text, other_source_ids[], unmapped_text[]}, "s2": {…} }`, the source each scope calculates with. **Scope 2 (electricity, steam, heat) is calculated on `s2`'s source (R-4)**: Hub 2024 uses its own eGRID rates; 40 CFR Part 98 Subpart C has no electricity or steam table, so Scope 2 is not calculated on it (open item `scope2_ef_source` on the recalculation; no other source is used in its place). A scope whose rows name several sources is calculated on the first; the others are listed in `other_source_ids` for a line to pick.

  `GET` also returns each catalog def's `parts` (`[{key, label, kind: "text" | "list" | "percent" | "enum", allowed?}]`) for entity, factor and gwp, so a blank row can be drawn.

---

## GET /api/v1/engagements/{engagement_id}/methodology-review  `[live on staging]`

- Who: readers. Response `200`:

```json
{
  "prefill_ran_at": "2026-11-29T09:58:00.000Z",
  "auto_read": null,
  "fields": [
    { "field_id": "reporting_period", "suggestion": null, "decision": null, "history": [], "value_history": [], "user_added": false,
      "display_state": "has_value", "shown": true }
  ],
  "catalog": [ { "field_id": "reporting_period", "group": "boundary", "group_label": "Organizational boundary", "label": "Reporting period", "kind": "date_range", "user_added": false, "required": true } ],
  "groups": [ { "group": "boundary", "label": "Organizational boundary" } ],
  "row_groups": [ "entities", "factor:scope1", "factor:scope2", "gwp" ],
  "ai": { "enabled": true, "reason_code": null, "reason": null }
}
```

  `fields[]` is one record per fixed field, then the rows the reviewer added or the read found (oldest first). Extra keys per field: `display_state` and `shown` (always `true` for rows), and sometimes `shown_note`.
  - `display_state`: `has_value` (a suggestion, or a decision that is not a bare pending one), `not_detected` (a read finished and found nothing), `not_checked` (no read has covered it).
  - `shown`: required fields are always shown; optional fields (`required: false`: `boundary:acquisitions`, `boundary:leased_space`, `scope2:instruments`, `calculation:estimation`, `calculation:source_records`) are shown only once they have a value or the reviewer revealed them (`reveal`).
  - `auto_read`: `null`, or `{ "state": "waiting" | "reading" | "skipped" | "failed" | "done", "file_names": ["…"], "reason": "…" | null }`; `done` adds `not_read` and `result`; `failed` may add `status`. A marker older than 10 minutes is not shown. `ai` says whether suggestions can be asked for now: `enabled`; otherwise `reason_code` is `off`, `not_configured`, `cap_reached` or `no_documents` and `reason` is the sentence to show. The reason sentences never state an amount. `provider`, `model`, `month_spend_usd`, `scan_spend_usd`, `scan_pages` and `cap_usd` are sent to `provider_admin` (Sustentra staff) only, never to an org_admin or org_member. Show the spend line when they are present (staff keep it); it disappears on its own for customers when they are absent.
- Errors: `404 Engagement not found.`
- UI notes: the Methodology review screen. After any action, replace that one field's record with the action's response; reload `GET` after a prefill finishes.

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
- UI notes: the "Read documents again" / "Find suggestions" button; disable when `ai.enabled` is false and show `ai.reason`.

## POST /api/v1/engagements/{engagement_id}/methodology-review/{field_id}/accept  `[live on staging]`

- Who: writers. No body. Response `200`: the field's record (as above).
- Errors: `404` (unknown or removed field), `409` (already decided, or nothing to accept: sentences).
- Idempotency: a repeat is `409` ("already ..."): reload the field and show its state.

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
{ "document_id": "document::…", "items": [ { "field_id": "consolidation_approach", "entry": null, "page": 12, "located": true, "rects": [ { "x": 0.12, "y": 0.4, "w": 0.6, "h": 0.02 } ] } ] }
```

`entry` is the index of a list entry's quote, else `null`. `rects` are 0..1 fractions of the page, one per printed line. `located: false` means the quote is not printed on that page (or the page is not a PDF, or it is a scan with no text): show the quote text, do not draw a box.
- Errors: `404 Document not found.`

## Mark a row for client follow-up

Not a Methodology route: call `POST /api/v1/engagements/{engagement_id}/requests` with `source.origin: "methodology_row"` and `source.fieldKey` set to the row's `field_id` (see [requests.md](requests.md)). A row has at most one open request: a second call returns the open one (`200`).

---

## GET /api/v1/engagements/{engagement_id}/methodology-assistant/explain  `[live on staging]`

Why Sustentra's AI suggested something. Read-only; no AI is called.

- Who: readers. Query: `field` (a `field_id`, max 100) or `q` (words from a field name or value, max 300).
- Response `200`: `{ "matches": [ { "field_key": "gwp", "field": "GWP set", "suggested_value": "AR5, 100-year", "review_status": "pending", "ref": "doc:document::…", "explanation": { "...": "reason, quotes, locations" } } ] }` (at most 3). When nothing matches: `{ "matches": [], "note": "…" }`.

## GET /api/v1/engagements/{engagement_id}/methodology-assistant/summary  `[live on staging]`

- Who: readers. Query: `document` (text matched against file names, max 200, optional).
- Response `200`: `{ "suggestions": [ { "field_key": "gwp", "group": "GWP factors source", "field": "GWP set", "suggested_value": "AR5, 100-year", "review_status": "pending", "ref": "doc:document::…", "file": "ghg_report_2024.pdf", "location": "p. 12", "reason_recorded": true } ], "count": 12, "read_at": "…" }` (at most 80 listed; `count` is the full number). When none, a `note` is added.
- UI notes: both assistant routes feed the Assistant panel; see [assistant.md](assistant.md).

## GET /api/v1/engagements/{engagement_id}/consolidation-mapping  `[merging: BE-11b]`

Which consolidation entity each Setup facility belongs to, so its consolidated share is known (see the changelog entry BE-11b).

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
