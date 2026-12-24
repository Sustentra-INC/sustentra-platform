# Pilot API Contract

## Endpoints

### POST /v1/engagements
Create an engagement shell for document and evidence lifecycle.

### GET /v1/engagements/{engagement_id}
Fetch engagement metadata and summary counts.

### POST /v1/engagements/{engagement_id}/documents
Register an uploaded document for processing.

A client-supplied `evidence_id` (here and on upload) must be existing evidence of this engagement. Unknown evidence, another
organization's, and another engagement's all answer 404 "Evidence not found." and store nothing (SEC-004). The same holds for
`POST /v1/evidence/{evidence_id}/approved-evidence/project`, whose `engagement_id` must be the evidence's own.

### POST /v1/engagements/{engagement_id}/documents/upload
Upload a file and register it as a document (multipart: `file`, `document_role`, and optionally
`evidence_id`, `document_type` and `batch_id`). Answers with the document; what it carries depends on `S1_PROCESSING`:

- `S1_PROCESSING=inline` (the default): 200 with the document, `processing_status` `not_started`, and no
  `processing_run` key. The read is asked for separately (`POST /v1/documents/{document_id}/processing-runs`).
- `S1_PROCESSING=queued`: 200 with the document, `processing_status` `queued`, and `processing_run`: the run the
  upload queued for the first read (`status` `queued`, `attempt` 0, as `GET /v1/processing-runs/{run_id}` returns it).
- If that run can't be queued, the upload still succeeds: 200 with the document as in inline mode. The server logs
  `upload_read_not_queued` on `sustentra.processing` with the document id, and the client asks for the read itself
  with `POST /v1/documents/{document_id}/processing-runs`.

`batch_id` (optional) puts the document in a batch made with `POST .../document-batches`. A batch that does not
exist, is another organization's, or belongs to another engagement is a 404 ("Batch not found."), and nothing is
stored. The document then carries `batch_id`; without one it is `null`.

`client_upload_id` (optional) is a UUID the client makes once per file and sends on every attempt to upload it. If
this organization's engagement already stored a document with that id, the upload answers with that document (and its
read, if one was asked for) instead of storing a second copy, so a retry after a dropped connection is safe; two
attempts at once are run one after the other (Postgres advisory lock). The existing document is returned whatever
state it is in since. An id that is not a UUID is a 422; an id used in another organization or engagement matches
nothing there. Without one, every upload is a new document, as before.

Refusals are unchanged: 400, 404 (unknown evidence), 413 (file over the size limit) and 415 (a file type no reader opens).

### GET /v1/engagements/{engagement_id}/documents
List documents under an engagement.

### GET /v1/documents/{document_id}
Get one document record and processing status.

### POST /v1/documents/{document_id}/processing-runs
Ask for the document to be read (org_admin / org_member). Body, all optional:
`{"canonical_type_id_override": null, "include_optional": true, "include_deprecated": false}`.
Returns a ProcessingRun (`contracts/processing_run.schema.json`):

- `S1_PROCESSING=inline` (the default): the document is read in this request; 200 with the
  finished run (`completed`, or `failed` with `error_code` and the user-facing `error`).
- `S1_PROCESSING=queued`: the run is only queued; 202 with `status: "queued"`, and the
  document's `processing_status` becomes `queued`.
- A document has one active (queued, in_progress or waiting_on_chunks) run at a time: asking
  again returns that run (202); asking for a different type while it is active is a 409.
- A large PDF in queued mode (more than `S1_CHUNK_THRESHOLD_PAGES`, 20) is read in page
  chunks: its run is `waiting_on_chunks` while the chunks are read, then `queued` again for
  assembly, then `completed`. See "Page chunks" below.
- 404 for a document of another organization, 400 when its stored file is missing, 403 for
  provider_admin.

Pipeline runs (`contracts/pipeline_run.schema.json`, as read from `/pipeline/evidence/{id}/latest-run`)
have `canonical_type_source` of `classifier`, `content_check`, `override`, `ai` or `none`.
`ai` means Claude named the type from the document (read whole, in parts) and the reviewer must
confirm it. An optional `ai_routing` object (`canonical_type_id`, `quote`, `line`, `reason_code`,
`page_number`, `used`, `disagrees`, `review_required`, `other_types`, `read_in_part`) is present only when Claude was asked and its quote was
verified on the document; `used: false, disagrees: true` means it only disagreed with the
rules (the type is unchanged). `warnings` may carry `ai_type_disagrees`, `ai_unavailable` and
`ai_routing_ignored: <reason>`.

Extraction candidates (`contracts/extraction_candidate.schema.json`) may carry the
`validation_flags` `ai_suggested` (Claude read the value where the rules found nothing; confidence
at most 0.6; the reviewer must accept or correct it, and the calculation does not read it until
then), `ai_disagrees` (the rules read the value; Claude read another, in the optional
`ai_alternative {value, unit, source_reference}`; the value is unchanged) and `ai_conflict`
(Claude read two different values for the field; each is a candidate). `warnings` may carry
`ai_extraction: ...` (counts, dropped reasons, cost), `ai_pages_skipped` and `ai_time_budget`.

What a bill says about itself (EXT-025, `services/bill_notes.py`; the rule readers for fuel, electricity and steam
bills). Neither changes a value:

- `estimated_read`: a `validation_flags` entry on the `activity_quantity` candidate when the bill says a read was
  estimated: a sentence ("This bill is based on an ESTIMATED read", "usage was estimated"), an "ESTIMATED READ"
  heading, or a read-type column ("Read Type: Estimated / Estimate / EST"; "E", "E" in a "Read" or "Reading"
  column, or "853,925 (E)", each only with a legend "E = Estimated read"). A legend alone, "not estimated", fees
  ("Estimated Read Fee: $5.00"), conditions ("if we estimate your read"), dates and "not applicable" do not
  flag. In a multi-meter bill only the estimated meter's quantity is flagged. The review screen words it
  "Estimated read".
- `supersedes_reference`: an extra candidate (label "Replaces an earlier bill") on each record of a bill that is
  headed "REVISED STATEMENT" / "CORRECTED BILL" or has a sentence that starts "This bill/statement replaces,
  corrects or supersedes ..." Boilerplate that only mentions a correction does not count. Its value is the earlier
  bill's number or date as printed ("04/04/2025", "INV-2025-889"), or `revised` when it gives none; its
  `source_reference.reference_key` is that reference as a key (a date as ISO, a number upper-cased). Every bill
  also keeps its own statement date (ISO) and invoice or statement number in
  `source_reference.bill_ids` of its `activity_quantity` candidate (no extra value to review).
- Data quality (`quality_checks`, Q-003) then carries a `revised_bill_replaces_earlier` finding (severity `review`)
  when an earlier bill (the same source, account or facility, the same days, and not itself a revision) is also in
  the engagement. When the revised bill printed a date or number, only the bill whose `bill_ids` hold it counts;
  no match, no finding. One candidate gives `detail {suggestion: "mark_superseded", original_document_id,
  reference}`; several give `{suggestion: "mark_which", candidates, reference}` and name none. It is a suggestion:
  nothing is marked superseded until the reviewer does it on the Evidence screen. A pair matched by a printed
  reference is not also reported as an overlap (Q-004); a `revised` bill with no reference keeps the overlap
  finding.
- Account labels read for `account_number` now include "Customer No.", "Cust. No.", "Acct:" (also inline after
  other text) and similar. "Client ID" and "Customer ID" (CRM references) are not read. An account is never read
  from an email subject line or prose, and a value that is a phone number or longer than three words is rejected.
Extraction config rows may set `ai_only` (read by Claude only).

### GET /v1/processing-runs/{run_id}
One processing run; 404 when it belongs to another organization.

#### Page chunks
A run that was split into page chunks carries (from `waiting_on_chunks` on, and after it ends)
`chunks: {total, completed, failed, failed_pages}`. `failed_pages` is `[[from, to], ...]`, the
1-based inclusive page ranges of chunks that failed after `S1_CHUNK_MAX_ATTEMPTS` (3) tries,
plus one `[n, n]` for each page Textract could not read in a chunk that was kept on its last
attempt (`failed` counts failed chunks only).
A run that was not chunked has no `chunks` key. The same object is on each item of
`GET /v1/engagements/{engagement_id}/processing-runs`.

How the read ends for a chunked document:
- Every chunk read: the run is `completed` and its pipeline run is read as for any document.
- A chunk failed, or Textract could not read some pages: the run is still `completed` (the read
  ended), but its pipeline run is `partial` with a warning starting `pages_unread:` that lists the page ranges, and the
  values on those pages are missing. It never looks complete.
- More than `S1_MAX_DOCUMENT_PAGES` (500) pages: nothing is read; the pipeline run is `partial`
  with `halt_reason: {code: "document_too_long", message}` (the message says how many pages
  and to split the file).

### POST /v1/engagements/{engagement_id}/document-batches
Writers only (`org_admin`, `org_member`), on an active engagement. Optional body `{"label"}`. Answers 201 with
`{"batch_id", "engagement_id", "label", "created_at"}`. Files uploaded together carry the `batch_id`.

### GET /v1/engagements/{engagement_id}/document-batches/{batch_id}
How reading a batch stands. 404 for a batch that does not exist, is another organization's or another
engagement's. Answers:

- `items`: one per document of the batch, in upload order: `document_id`, `file_name`, `status`, `chunks`
  (`{total, completed, failed, failed_pages}` for a PDF read in page chunks, else `null`), `canonical_type_id`
  (`null` until classified), `halt_reason` (a sentence saying why it was not read in full, else `null`) and
  `records_found`.
- `status` is `not_started` (no read was ever asked for; `halt_reason` says to open it to start reading; it does not hold `complete` back), `queued` (no reader has it yet), `reading` (being read, or its chunks are, or it waits to be
  assembled), `done`, `partial` (read, but its pipeline run is partial: pages that failed, or nothing to
  review) or `failed`.
- `halt_code` is the halt's code (`unsupported_document`, `unreadable_document`, `ocr_required`,
  `password_protected`, `document_too_long`), or `null` when the document did not stop on a halt.
- `halt_reason` is a plain sentence, worded server-side from one map by `halt_code` (the same wording as the
  frontend's `HALT_REASONS`; `document_too_long` keeps its own sentence with the page counts). The pipeline's
  own text (the closest classifier match with its id and score, parser output) is never returned: it stays in
  the pipeline run record. For a failed run that is not a halt, the run's own plain error; for a partial run
  read in chunks, "Pages 11-20 could not be read."
- The same rule holds for `error` on a processing run (`GET /v1/processing-runs/{run_id}`, the engagement list
  and the `POST` answers): for a halt `error_code` it is the plain sentence, not the pipeline's text. The 422
  from the older `POST /v1/pipeline/process` says the plain sentence too; `password_protected` and
  `document_too_long` keep their own sentence there (it says what to ask the client for, or the page counts).
- Every other answer that carries a pipeline run is plain too: `GET /v1/pipeline/runs/{id}`,
  `GET /v1/pipeline/evidence/{evidence_id}/latest-run`, `latest_pipeline_run` in
  `GET /v1/pipeline/evidence/{evidence_id}/status`, and `pipeline_run` (and `extraction_result.halt_reason`) in the
  answers of `POST /v1/documents/{id}/pipeline/process` and the local dev tool. `halt_reason` is
  `{code, message}` with the plain sentence for the code (an unmapped code gets "Reading stopped. Try uploading the
  file again."). Each entry of `warnings` and `errors` keeps its code as a prefix (`pages_unread:`,
  `ai_type_disagrees:`, `type_corrected:`, `no_type:`, `pipeline_failed:` ...) and says a plain sentence: no type
  id, classifier score, parser output, exception text or Claude cost. The stored run record keeps the pipeline's own
  text. `GET .../extraction-result/latest` never carried the halt (its answer is the candidates and `status`).
  Still in the debug payloads of `POST .../pipeline/process` (not sentences): `classification_result` (scores, matched
  type ids) and `parser_output`; clients must not show them.
- `totals`: `{queued, reading, done, partial, failed, not_started}`.
- `complete`: `true` when nothing is queued or reading. Clients poll (every 3 s) until it is `true`.

### GET /v1/engagements/{engagement_id}/processing-runs
`{"engagement_id", "items"}`: each document's latest run in the engagement. The call to poll
while reads are queued or in progress.

### POST /v1/documents/{document_id}/pipeline/process
Older call: reads the document now, through the same executor (recorded as a processing run),
and answers with the pipeline's result, or 400 / 404 / 409 / 422 / 500.

### Methodology review (`/v1/engagements/{engagement_id}/methodology-review`)
The reviewer's decisions on the client's stated boundary and methods. Each decision field is one
`workpaper_items` row (kind `methodology`, `item_key` = field id), created on its first action.
`PUT .../workpaper-items/methodology/{key}` is refused (422): decisions change only through the actions below.

- `GET .../documents/{document_id}/locations` (s1_reader) answers `{"document_id", "items": [{field_id, entry, page, located, rects}]}`:
  each suggestion (and each list entry's quote, `entry` its index, else null) read from that document, found on its cited
  page in the PDF's own text. `located` is true only when the quote's words are printed there (`rects`: `{x, y, w, h}`
  as 0..1 of the page, one per printed line). A quote not printed on the page, a page that is not a PDF or a scan with no
  text layer comes back `located: false` with no rects; nothing is placed approximately. 404 for a document not in the
  engagement or another org's.
- `GET` (s1_reader; a provider_admin reads) answers
  `{"fields": [record...], "catalog": [def...], "groups": [{group, label}], "row_groups": [...], "ai": {...}}`.
  - `record`: `{field_id, suggestion, decision, history}`, and `user_added` (boolean; only rows the reviewer added can be deleted). A catalog def's `user_added` is the same
    flag as its record's. Reverting a reviewer-added row restores its blank value; at most 200 rows can be added
    per engagement (409 with a sentence). `GET .../workpaper-items?kind=methodology` lists the same record shape
    and skips removed rows.
    `suggestion` is `null` or `{value, quote, document_id, file_name, source_reference, origin: "ai", model,
    request_id, suggested_at}`. `decision` is `null` (pending) or `{status: pending|accepted|edited|rejected,
    value, reason?, by: {name, login}, at}`; a rejected decision has `value: null`. `history` is
    `[{at, by, action, to?}]` (the newest 50 events, fewer if the record would pass 32 KB; the audit log keeps the
    full trail), `action` one of accept, edit, reject, revert, add_row, remove_row.
  - `catalog`: `{field_id, group, group_label, label, kind: text|enum|entity|factor|gwp|date_range|entry_list|multiselect, allowed?, free?, shown_if_yes?, parts?, user_added}`, in page order: the fixed
    fields (reporting_period, consolidation_approach, `category:{scope1|location|market|biogenic}:...`,
    `boundary:{acquisitions|leased_space}` (text, `required: false`: hidden until a value or "Add an item"), `gas:{co2|ch4|n2o|hfcs|pfcs|sf6|nf3}` (group `gases`, enum Included / Declared absent / Not mentioned, `required: true`: all seven always show; kept apart from the Yes / No / Not detected category values; Claude may suggest only Included or Declared absent, with a quote that names the gas), `exclusion:{boundary|inventory|materiality}`, gwp, `calculation:{approach|process}`, `calculation:estimation` (entry_list, `required: false`), `calculation:source_records` (multiselect with free additions, `required: false`), `scope2:instruments` (free text, `required: false`, `shown_with_box: "scope2_market"`), `base_year:year` (kind `year`), `base_year:policy` (text), `base_year:restatement` (text, `required: false`); every def also carries `box`, and `GET` returns `boxes[]` and `unplaced_notes[]`, see methodology-review.md)), then the rows the
    reviewer added. `allowed` is a list for an enum, `{set, horizon}` for gwp (horizon one of 100-year, 20-year, 500-year; with `allowed_labels.set`),
    `{operational_control}` for an entity. `parts` (entity, factor, gwp only) lists the value's editors,
    `[{key, label, kind: text|list|percent|enum, allowed?}]`, so a blank new row can be drawn.
  - Row states. The GET also answers `prefill_ran_at` (the time the last Claude prefill finished and stored its
    result, or `null`), and each listed field carries `display_state` and `shown`; each catalog def carries
    `required` (boolean). `display_state` is `has_value` (a suggestion, or a decision that is not a bare pending
    one), `not_detected` (a prefill finished, and there is no suggestion or decision) or `not_checked` (no prefill has
    finished). `required` true is "Must appear": always `shown`. `required` false is "Only if the company has a
    value": `shown` only once it has a value or the reviewer added it. Rows are always shown. Only `boundary:acquisitions`, `boundary:leased_space`, the seven `gas:*` fields and `calculation:estimation` are optional
    today; every other field is `required`. A refused prefill (no documents, off, over the limit) does not set the marker. The marker also records which fields the run covered (`prefill_covered`); a field the last run did not cover reads `not_checked`, and a run recorded before this list existed is taken to have covered only the fields the page had then, so a row added since reads "Not checked yet" instead of "Not detected". The marker and the
    added optional rows are kept in one extra `workpaper_items` row (`item_key` `meta:state`), never listed as a field.
  - Reporting period (`reporting_period`, date_range). The value is `{start, end}`, each a real calendar date written `YYYY-MM-DD`, plus `basis` (`Calendar year`, `Fiscal year` or `Not stated`): Claude's basis comes from the quote's own words ("fiscal year" gives Fiscal year, "calendar (reporting) year" Calendar year), otherwise, and for every reviewer edit, it is worked out from the two dates (1 January to 31 December, twelve months that are not the calendar year, any other length). A date the report does not print carries `start_implied: true` / `end_implied: true`. A reviewer's edit sends `{start, end}` only, so a typed date is never marked implied. Claude's suggestion is kept only if its quote prints the end date and the start too, with two exceptions. (1) Implied start: the quote calls the period ONE year ("year ended", "12 months ending", "fiscal year", "calendar year"; not "three years ended", never a 52 or 53 week year) in the same clause as the printed end date (no sentence break, within 80 characters), and the start is the day after the same date a year earlier. (2) Year from the title: the quote says "calendar year" or "calendar reporting year", prints no date, the value is 1 January to 31 December, and a second quote (`title_line`, `title_quote`) cites the document's first heading: the first of its first 15 lines that prints a year, with that one year (1990 to 2100) alone on the WHOLE line, no sentence-ending period, no "Prepared ..." / "For the ..." opening, and no other such year on any other of those 15 lines; both dates are flagged implied with `implied_from: "calendar year, year from title"`, and the suggestion's `evidence` holds both quotes. Anything else is dropped and counted as `value_not_in_quote`.
  - GWP sets. The report may name more than one GWP set. The first set Claude finds fills the fixed `gwp` field; every other distinct set and horizon becomes a row (`gwp:<id>`, group `gwp`, label "GWP set", `user_added: false`) instead of being dropped; the reviewer can add rows (`POST .../rows` `{group: "gwp"}`, blank value `{set: "", horizon: ""}`) and remove the ones they added. Each set needs both the set (AR4, AR5, AR6 or the report's wording) and its horizon (20-year, 100-year or 500-year, with "year", "yr" and "GWP100" variants) named in its own quote, as whole tokens; when a quote names two sets, each set is paired with the horizon nearest to it. On a later run a pending suggestion on the fixed field keeps its set if the run still finds it, and a set already on a row is never also put in the fixed field. A set the fixed field already holds (suggested or decided), or one the reviewer rejected there, is not added again, and a reviewer's decision is never overwritten. "Identified by" and mismatch flags are not built yet.
  - Multi-select rows. `multiselect` (`scopes:covered`, `calculation:source_records`) holds a list of `{option, wording}`: `option` is one of the catalog's `allowed` (matched ignoring case and spacing; a field with `free: true` also takes up to 10 options of the reviewer's own, at most 60 characters), `wording` is the company's own words beside it (at most 200, may be ""), no option twice, and "None" stands alone where a field lists it. A decision needs at least one option: an empty list is refused (source records can be rejected instead), and "None" in any case or spacing is refused as a free option. A free option that is a listed option selects that option. Claude suggests only listed options, never "None"; each option must be named in its own quote as a whole word or phrase ("records" is not REC, "release" is not a lease agreement), and a mention with a negation (not, no, never, without, none) within five words before it is dropped and counted as `negated`; and the suggestion carries `evidence` with one quote per option (the company's wording is kept only if it is in the quote). An option that fails is dropped and counted, and the others stand. Scope 2 instrument types are free text (`scope2:instruments`, kind `text`; a stored list of options is read as text), shown with the `scope2_market` box (see methodology-review.md "Boxes"), once they have a value, or once the reviewer adds them.
  - Values by kind: entry_list (`calculation:estimation`, one entry per source type) is a list of at most 10 `{source_type, method}`, each text required (source type at most 60 characters and unique ignoring case and spacing, method at most 300); an empty list is allowed (every entry removed). A list suggestion also carries `evidence`: `[{label, quote, document_id, file_name, source_reference}]`, the quote behind each entry in the value's order (quotes up to 1,000 characters, `quote_truncated: true` when cut; the location keeps only page, sheet and cell; the top-level quote is the first entry's). The quotes of one suggestion share 12 KB: when they do not fit, the suggestion carries fewer entries, the first ones, and `entries_omitted` says how many were left out, so an entry is never shown without its quote. Claude's entries are each checked for their own quote on the page, and the source type must be named in its own quote as a whole token: one that fails is dropped and counted, the others stand; more than 10 are cut (`too_many_entries`). date_range (`reporting_period`) is `{start, end}`, each a real calendar date written `YYYY-MM-DD` (ASCII digits), with end not before start (otherwise 422 with a sentence). A record saved before this change may still hold the text it was; the GET returns it unchanged and the screen shows "Recorded as: <text>" until the reviewer enters two dates. Claude's reporting-period suggestion carries both dates in ISO form, and is kept only if both are printed in its quote (English month names, `1/1/2025` read month first, `2025-01-01`); otherwise it is dropped and counted as `value_not_in_quote`. text is a string (at most 2000 characters, no null characters); enum one of `allowed`; gwp `{set, horizon}`;
    factor `{database}` (an `edition` is accepted and joined to the words; PRO-7); entity `{name, facilities: [string], equity_share_pct, financial_control,
    operational_control}` (percents 0 to 100).
  - Scopes covered (`scopes:covered`, multiselect, must appear). A list of `{option, wording}` over `Scope 1`, `Scope 2 location-based` and `Scope 2 market-based` (a stored `Scope 2` is read as both Scope 2 options, a stored Scope 3 or Not stated is kept as stored, and a new save of either is refused). Claude proposes a scope only when its own quote names it as "Scope N" (a Scope 2 quote that names neither method gives both options; Scope 3 is not proposed) (also "Scopes 1 and 2", "scope one") and does not negate it: sentences are read one by one, the scopes a sentence lists together ("Scope 1, Scope 2 and Scope 3") share one verdict, and a negation ("not covered", "not included"), "excluded", "outside", "out of scope" or a future wording ("will be disclosed in 2026") in the list's clause negates every scope in it (dropped and counted as `negated`); a document that names no scope leaves the row Not detected.
  - `ai`: `{enabled, reason_code, reason, provider, model, month_spend_usd, cap_usd}`. `enabled` is true when
    Claude can be asked now; otherwise `reason_code` is `off` (AI_SUGGESTIONS_ENABLED is false), `not_configured`
    (no Claude client: no key or Bedrock region), `cap_reached` (this organization's spend this UTC month is at
    or over AI_MONTHLY_CAP_USD) or `no_documents` (no document whose latest type is a client-prepared summary
    type), and `reason` is the sentence to show; both are `null` when enabled. Checked in that order.
- GWP horizon and use note. The gwp value is `{set, horizon, applies_to?}`. `horizon` may be `Not stated`: the set is named and the document gives no horizon for it, so "AR5" alone is kept (Claude's "Not stated" is refused when the quote ties a horizon to that set, and a set the quote does not name is dropped). `applies_to` is an optional use note of at most 200 characters ("default", "embedded in the supplier factors"), left out when blank; Claude's note is kept only when it is printed in the same quote in the clause that names that set (a clause ends at a semicolon, a sentence end or a line break; "AR5 for energy; AR6 for refrigerants" gives AR6 "for refrigerants"), and it is stored in the quote's own casing; a note from another set's clause is blanked without costing the set. Every set the document names is kept, each with its own quote; entries dedupe on set, horizon and note, and a `Not stated` entry collapses into a stated horizon for the same set. Horizon wording includes "100 year", "100-yr" and "one hundred-year".
- Revert and the value history (`value_history`, Claire C-M3). Every accept, edit or reject pushes the decision it replaces onto the record's `value_history` (the decisions before the current one, oldest first, at most 10, fewer if the record would pass 32 KB with room kept for the event history; listed on every record, `[]` when empty). `revert` (any decided state; a pending field answers 409) pops the last one and makes it the decision again, with its own status (accepted, edited or rejected with its reason) and value, checked against the field again: an entry that no longer validates is skipped, never restored. A previous decision that was saved but cannot be restored (it no longer validates, is not a decision, or was too large to keep, recorded as `previous_lost`) refuses the revert with 409 "The previous value can no longer be restored (<reason>). Edit the value instead."; nothing changes and nothing is logged. With no previous decision ever saved it restores the detected value (the suggestion stays on the field, pending, ready to accept); with no suggestion either the field is empty (a reviewer-added row goes back to its blank value). The history event of a revert carries `restored` (`previous`, `detected` or `empty`), and every revert writes a `methodology_decision` audit event with `{field_id, action: "revert", status, restored}` (never a value). Bodies cannot write `value_history`.
- Entity rows, "Included" (Claire C-M2). The per-entity Yes / No is labelled "Included" and has its own key, `included` ("Yes", "No" or null when nobody has said). Claude marks every entity it keeps Included, because an entity row only comes from an inclusion statement. What the report quoted about operational control is a separate optional part, `control_quoted` ("Yes" or "No", present only when quoted, `show_if_present: true`), set from the quote's own wording and never from Claude's value. An entity value saved before this change kept the quoted operational control under `operational_control`: on read (and when validated) that key moves to `control_quoted` and `included` stays null until a reviewer confirms it, so an old record never reads as "Included: No". The stored record is not rewritten by a read.
- Mark for client follow-up (Claire C-M4). A Methodology row raises a client request through the ordinary `POST /v1/engagements/{id}/requests`, with `source.origin` `methodology_row` and `source.fieldKey` the row's field id (a fixed field, or a row stored on this engagement and not removed: an id that is not even the shape of a row id is 422, a well formed id with no such row here, or a removed one, is 404). It lands in Coverage & requests like any other not-yet-sent request and is sent and resolved the same way. A row has at most one open (not yet sent, or sent) request: the server makes the request's id from the row (`ASK-METH-<field id>`, the id in the body is not used; it may carry a numeric suffix, and does when the plain key is held by another row's request), so a second click, a second tab or a retry gets the open request back (200, nothing created, no second audit event) instead of a duplicate. A resolved or withdrawn request is closed: asking again creates a new one (201) under the next key. The screen shows "Requested · <date>" on a row with an open request.
- `POST .../boxes/{box}/accept` is the only Accept: it takes each waiting line's suggestion, or the value already set.
  `POST .../{field_id}/edit` `{value}`. `POST .../{field_id}/reject` `{reason}` (required, at most 500 characters). `POST
  .../{field_id}/revert` goes back to the PREVIOUS value (Claire C-M3, below). Each answers the updated record. Reject only works from pending,
  Accept from pending or edited; edit works from any state; revert from any decided state.
- `POST .../{field_id}/reveal` ("Add an item", no body) shows a hidden optional field and keeps it shown
  (answers `{field_id, shown: true}`; repeating it is fine). A field that is always shown answers 422, an unknown field or a row 404. It
  writes a `methodology_decision` audit event with action `reveal`.
- `POST .../rows` `{group: "entities"|"factor:scope1"|"factor:scope2"|"gwp"}` adds a row under a server-made id (201, the new record plus `field`, its catalog def). `DELETE .../{field_id}` removes a row the reviewer added (answers the record with `removed: true`); the
  row is marked removed, not deleted. A field from the report answers 409 "Reject it instead".
- Entities and the boundary sentence. `boundary:entities` (text, must appear, catalog `value_note: "Boundary sentence only"`) holds the sentence in which the document says what the boundary covers, when it names no entity: Claude's value must be printed in its own quote, must say what the boundary covers (a sentence about what is left out is dropped as `not_a_boundary_sentence`), and a document with no such sentence reads Not detected, never an invented one. An entity row's `equity_share_pct` and `financial_control` are each a number from 0 to 100 or `null` (not stated), and `operational_control` (the per-entity Yes / No) is `"Yes"`, `"No"` or `null` (a part flagged `optional: true`; a new row starts with all three `null`). An entity row comes only from an inclusion statement: the sentences that name the entity must carry inclusion wording and no exclusion wording ("excluded", "outside", "not included", "does not include"), otherwise it is dropped as `not_an_inclusion` (that sentence belongs to the exclusions). The Yes / No is set from the quote alone (Yes: explicit, non-negated "operational control" wording only; "is included" or "inside the boundary" alone leaves it `null`; No: "not under operational control" beside other inclusion wording; otherwise `null`), never from Claude's own value. Claude gives a percentage only when it is printed in the quote; an entity with no percentage is kept only when its name is printed in the quote. `name` stays editable on every entity row.
- Writes are s1_writer on an open engagement: another org 404, provider_admin 403, archived 409. A move the
  state does not allow is 409 and bad input 422, both with a sentence in `detail`; an unknown field is 404.
  Bodies forbid unknown fields; who acted and when come from the session. Each action writes one
  `methodology_decision` audit event with the field id, action and status only.
- `POST .../prefill` (s1_writer, open engagement, no body) asks Claude to propose values from the engagement's
  client-prepared summary documents (latest type in `calculation_lines.SUMMARY_TYPES`; every document, read
  whole: each is cut into parts of at most 150,000 characters and every part is asked, MVP-237).
  - **Background read (MVP-237).** The request checks reuse and the gate (409s as before), takes the engagement's
    read claim and answers at once: `{state: "started", auto_read}`. A read already running is joined:
    `{state: "joined", auto_read}` (never a second read). The read runs on the background reader the automatic
    read uses (`services/auto_read.py`), holding the claim until it ends. The page polls `GET .../auto-read` (and
    the review's `auto_read`): `done` carries `result` (the counts below) and `not_read` (each document read in
    part), `failed` carries `reason` and `status`. A crashed read releases its claim; a stopped process's claim
    expires and reads as interrupted, so the read can be started again.
  - Spend: every call is written to `ai_usage` as it comes back (with `document_id`); before every part, this
    month's spend (AI and scans) is read again and the part's four calls are sent only if their estimated cost
    still fits the limit. A document the limit stopped is `truncated: true` with `not_read` ("pages 8–12") and
    `note` ("Read in part: pages 8–12 not read because this month's limit on Sustentra's AI and scans is
    reached."); its earlier suggestions stand.
  - Parts that state different answers for one field: the first stays the suggestion, marked `conflicting`, with
    `conflict_note` ("Part 2 says Yes (p. 4); part 7 says No (p. 31)") and `conflicts` (value, quote, document,
    page, part of each other answer).
  - `result`: `{suggested, dropped: {reason: count}, kept_reviewer_decision, documents_read: [{document_id,
    file_name, truncated, not_read?, note?}], cost_usd, model}`.
  - Claude only suggests: each kept suggestion is written to the field's record `suggestion` (the shape above;
    `source_reference` is the parser's reference for the quoted line; a quote over 1,000 characters is stored cut
    with `quote_truncated: true`, after it was verified whole) and nothing else changes. Fields the
    reviewer has decided (accepted, edited, rejected) are left alone and counted in `kept_reviewer_decision`;
    a pending field's older suggestion is replaced. An entity or factor source Claude finds becomes a new
    record under a server-made id with `user_added: false`, unless a row with the same name (entity) or the
    same database and edition (factor) is already on the page or earlier in the same reply. Documents the
    reviewer set aside (withdrawn, duplicate, superseded) are not read.
  - A suggestion is kept only if its quote (at least 8 characters) is printed on the cited line of the cited
    document and, for percentages and a factor edition with digits, the number is printed in the quote; for
    the consolidation approach and the GWP set the quote must also name the choice (for example "operational
    control", "AR5" or "Fifth Assessment"). A too-short quote counts as `quote_not_on_document`. `dropped` keys are
    exactly: `empty_value`, `unknown_line`, `quote_not_on_document`, `ambiguous_quote`, `value_not_in_quote`
    (from the locator), `unknown_document`, `invalid_value` (failed the field's validation) and `unknown_field`.
  - 409 with a sentence in `detail`: switched off, not configured, over the monthly limit (the `ai.reason`
    sentences), no documents ("Upload the company's GHG inventory report, boundary statement or methodology
    document first."), a prefill already running for the organization, documents unreadable, or Claude refused or its answer was cut short or unusable (nothing
    is kept). 502 when Claude could not be reached, or when its answer could not be saved (the call is still
    recorded in the ledger; nothing was kept).
  - The call is made with no database transaction open; the ledger row is committed first, in its own
    transaction, then the suggestions and the audit event in another. The cap is exact within one app
    process (one prefill per organization at a time); across processes it can be passed by at most one
    in-flight call per process.
  - Every call that was made is one row in `ai_usage` (outcome, tokens, cost, request id), refused or invalid
    ones included; a refused call before the request is not. One `methodology_prefill` audit event with outcome,
    counts and cost only.

### Removed in R-2
`GET /v1/engagements/{engagement_id}/evidence` and `GET /v1/evidence/{evidence_id}` returned a fixed demo payload and are gone (404). Use `GET /v1/engagements/{engagement_id}/documents` and `GET /v1/evidence/{evidence_id}/documents`.

### PUT /v1/evidence/{evidence_id}/fields/{field_name}/review
Persist reviewer decision for a candidate field.

#### A re-read and earlier decisions (S1-BE-014)
A decision is stored under a candidate id that holds the record's index, and a re-read can renumber
records. `services/reviewed_evidence.effective_decision` is the one place that decides whether a
stored decision applies to an item of the latest read; every reader uses it (recalculation, the
evidence tree and schedule, the workpaper export, approved evidence, the methodology run, the review
screen). A decision applies only when its snapshot is the same field and the same record (record key
without the leading `r{index}`; the service period when a key is missing). An accept also needs the
same value and unit. An edit, reject or needs-more-evidence carries over when the record is the same,
and a changed extracted value adds the validation flag `extracted_value_changed_since_review`.
A decision that does not apply leaves the item unreviewed for every purpose; it is never deleted.

- `GET /v1/documents/{document_id}/extraction-result/latest` also carries `facility_suggestion`
  (`{facility_id, quote, source: "file_name" | "line", page_number}`) when Claude suggested a facility for a bill that names
  none; absent otherwise. A suggestion, never a placement.
- `GET /v1/documents/{document_id}/extraction-result/latest`: an item whose earlier decision no longer
  applies carries `review_reread_changed: true` (the screen says "The document was re-read and this value
  changed. Review it again."). Absent otherwise.
- `GET /v1/documents/{document_id}/reviews`: every decision, as before. After a re-read, one that applies to
  a value under another candidate id carries `applies_to_candidate_id`; one that applies to no value carries
  it as `null`. Absent when it applies to its own candidate.
- Schedule rows (`.../schedule`): `reread_changed` and `value_changed_since_review`, present only when true.
- `POST /v1/evidence/{evidence_id}/approved-evidence/project` projects only decisions that still apply.
  Each document of the evidence slot is judged by its own latest read, and a decision is matched only
  within its own document.
- `POST /v1/methodology/s2/run` drops approved fields whose review decision no longer applies (both the
  persisted and the non-persisted path); a field whose decision the server does not know is kept.
- Schedule history entries carry `superseded_by_reread: true` for a decision a re-read made void; it stays listed.
- Raw history by design: `GET /v1/evidence/{evidence_id}/reviews` and
  `GET /v1/candidates/{candidate_id}/reviews/latest` return the stored decisions as recorded (an audit
  trail of what each reviewer did, per evidence id or candidate id, with no read to judge them by).
  The screens that act on a decision use the guarded reads above. `review_decision_count` in the evidence
  status counts stored decisions.
- A decision with no candidate snapshot applies by candidate id only on a single-record document.

### GET /v1/engagements/{engagement_id}/documents/{document_id}/accept-all/preview[?include_flagged=false&field_keys=<id>&field_keys=<id>]
Exactly what the POST below would do now, writing nothing. Any reader (`org_admin`, `org_member`, `provider_admin`).
Same refusals as the POST. The UI uses `would_accept` as the "Accept all N" label and sends it as `expected_count`.
```
{ would_accept: n, fields: [candidate_id], skipped: [{field, reason, warning_codes?}], document_id }
```

### POST /v1/engagements/{engagement_id}/documents/{document_id}/accept-all
Accept, as shown, every value of one document that the review screen lists and that has no decision yet: exactly
as if the preparer had clicked Accept on each (same candidate, same `accepted` record, same
`review_value_accepted` audit event per value), plus one summary event `review_values_bulk_accepted`
(`target_type` "engagement", metadata `{document_id, engagement_id, count, include_flagged}`; ids and counts only).
`org_admin` / `org_member` of the engagement's org only (`provider_admin` 403, signed out 401).

```
request:  { include_flagged?: false, field_keys?: [candidate_id] | null, expected_count?: int >= 0 | null }
response: { accepted: n, accepted_fields: [candidate_id], document_id,
            skipped: [{field: candidate_id, reason, warning_codes?: [flag]}] }
```
`reason`: `already_decided` (any decision except needs-more-evidence, and an accept/edit a re-read left standing),
`awaiting_evidence` (needs_more_evidence: a client request is pending, never overridden), `flagged` (with
`warning_codes`; the review screen's rule: a `validation_flags` entry that is not `field_not_found` /
`unit_converted` / `biofuel_blend`, or flags that are not a list or object (`invalid_flags`); lifted by
`include_flagged`), `ai_reading` (`ai_suggested` / `ai_conflict`: Sustentra's AI readings are NEVER bulk-accepted,
not lifted by `include_flagged`), `empty` (no value read), `not_selected` (not in `field_keys`), `invalid` (a value a
click on Accept would refuse: missing keys, a candidate id that does not match its evidence, document and field, a
source reference that is not an object, or a value no decision can hold; left, never coerced). `field_keys` takes
candidate ids (the screen's `candidate:<id>` key too); `[]` selects nothing. `expected_count` is compared with the
number of values this request would accept.
Errors: 409 `{"detail": "count_changed", "current_count": n}` (nothing accepted), 409 `document_set_aside`,
409 `reference_document` (Block 1), 409 `document_processing`, 409 `engagement_archived`, 404 `engagement_not_found` (another org's engagement; through the shared guards) or 404 for an unknown document, 422 for a bad body. One transaction under the engagement's row lock and, inside it, the
document's advisory lock that the single Accept (`PUT .../review`) takes too: the decisions are read after that lock,
so an edit that committed first is seen and one that arrives later waits and is the later decision. A second
submit accepts 0 (everything `already_decided`, 200, no summary event).
A wait for the document's lock that runs past 20 s is 409 `busy_try_again` (nothing saved; try again), on this route and on `PUT /v1/evidence/{id}/fields/{field}/review`. Only that error is mapped.

### GET /v1/engagements/{engagement_id}/approved-evidence
Return evidence records and approved fields only.

### GET /v1/engagements/{engagement_id}/evidence-tree[?facility_id=<id>]
Every document of the engagement filed into the Evidence page's tree (reader; another org's
engagement is 404). Nothing is stored by this route.

```
{ blocks: { summary: [DocRow], summary_counts: counts,     // Block 1: summary documents and workbook
            unassigned: [DocRow], unassigned_counts: counts, // Block 2: no document type yet
            supporting: { scopes: [{scope, label, counts,    // Block 3, scopes s1 / s2 / biogenic
                          categories: [{category, label, counts,
                            level2s: [{level2, label, counts,
                              lines: [{line: CalculationLine, counts, documents: [DocRow]}]}]}]}],
                          unassigned: [DocRow], unassigned_counts: counts } },
  facilities: [{facility_id, name, address}],        // the engagement's Setup facilities
  lines: [CalculationLine],                          // system lines, then reviewers' own
  vehicle_groups: [{anchor_id, label, fuel}],        // settings.recalculation.vehicle_groups, with the
                                                     // anchor_id a mobile line (anchor_kind "vehicle_group") uses:
                                                     // the group's own group_id
  anchors_for_contractual: "company",                // a contractual line uses anchor_kind "company", this anchor_id
  set_aside: [{document_id, file_name, reason}] }    // withdrawn / duplicate / superseded: not filed
counts  = {documents, values, accepted, to_review, issues, pct_accepted}
DocRow  = {document_id, file_name, period_start, period_end, facility_id, facility_name,
           facility_note,    // when facility_id is null: why an account or meter number placed nothing, or null
           facility_suggestion, // Claude's suggestion while it awaits a decision (see "Claude's facility suggestion"), or null
           processing_status, detected_type, also_in: [lineKey], values, accepted,
           placement_from,   // send this as a move's "from" to move this row
           value_family,     // "stationary" | "mobile" | "electricity" | null: the calculation this row's
                             // values feed (null when mixed or when none reads them)
           flags: []}        // "unknown_line": it was moved to a line that no longer exists;
                             // "placed_by_category": filed in its category's General by default (BE-15h);
                             // "category_locked": its category is locked, so it is in unassigned (BE-15h)
```

`CalculationLine = {key, scope, category, level2, level2_label, anchor_kind
("facility" | "vehicle_group" | "company"), anchor_id, label, facility_id | null,
created_by_user, family, created_by?, created_at?, created_by_name?}`. `family` is the calculation the line feeds ("stationary", "mobile",
"electricity", or null when none reads it); a value placed on a line of another family is reported as
not placed. A reviewer's line (`created_by_user`)
carries `created_by` (the user id), `created_at` (ISO 8601 UTC) and `created_by_name` (full name, else
first and last name, else the login; null when the user is unknown). The server stamps `created_by` and
`created_at` once, when a line is first saved, and keeps them through a rename or a re-save; whatever a
client sends for them is ignored. Lines saved before this have none, and the tree shows "Added by a
reviewer". A deleted user is still named. The key is `<scope>:<category>:<level2-slug>:<anchor-slug>` (for example
`s1:stationary:natural-gas:fac-kc01`) and is built only by `calculation_lines.line_key`.
A document whose records map to several lines is listed under each, with only that line's
values counted. Every `counts` (block, scope, category, level 2, line) is computed by the server:
`documents` is distinct documents, and values are counted once per record however many places show
it, so nothing is double-counted; the client never adds counts up.

`?facility_id=<facility_id>` shows only placements at that Setup facility: rows whose `facility_id`
matches and lines whose `facility_id` matches (vehicle-group and company lines have none, so they are
left out), at every level, and all counts (including `issues`) are recomputed for that view.
`facilities`, `vehicle_groups` and `set_aside` are not filtered. A row's `facility_id` is its line's
facility, else the Setup facility of the records shown (null when none matches). Categories (fixed): stationary, mobile, fugitive, process (Scope 1);
purchased_energy, contractual (Scope 2); biogenic.

Where a record goes by default: the canonical type gives the category (a biomass fuel goes to
biogenic); the level 2 is the EPA fuel the recalculation resolves, electricity, steam /
heating / cooling, or the refrigerant; the anchor is the document decision's `facilityId`, else
the Setup facility matched by name or address (mobile: the one vehicle group that uses the
fuel). A record with a category but no level 2 or anchor, or a type with no line, is filed
under "Unassigned supporting evidence". Summary types (`calculation_lines.SUMMARY_TYPES`) go
to Block 1. For every level 2 that has a record, one line per Setup facility (per vehicle
group for mobile) exists (`created_by_user: false`).

**Moving documents.** Moves are stored in the document's workpaper item (kind `document`,
key = document id) under `payload.placements`: `[{"from": <line key | "block:summary" |
"block:unassigned" | "supporting:unassigned">, "to": <line key | the same fixed names>}]`,
applied in order to the default placements, one placement at a time. Send the row's
`placement_from` as `from`: a document filed under "Unassigned supporting evidence" because its
line was deleted has `placement_from: "supporting:unassigned"`, and a move from that moves every
placement shown there (BE-15h: also a document the system filed in its category's General by default,
so a move saved before that change still applies). A move whose `from` the document no longer has is ignored.
Default placement (BE-15h): a record goes to the deepest place known: its line; else its category's General
(`<category>:general`, flag `placed_by_category`; General feeds no calculation, so no number changes); else, with no
category, Unassigned supporting evidence. A locked category (BE-14) is never filed into: Unassigned, flag `category_locked`. A move to a line that does not exist files the document under
"Unassigned supporting evidence" with the flag `unknown_line`. Placements are written only by the
Evidence actions below (a PUT of the item keeps the stored `placements`); the PUT replaces every other key
of the payload, so **read the item and keep the keys you do not change** (`facilityId`, `disposition`,
`relationships`, ...).

**Settings are replaced whole, except the reviewers' lines.** PATCH `/v1/engagements/{id}` replaces
`settings` as a whole. `settings.evidenceLines` (the lines reviewers added in Evidence) is the exception:
it changes only through the Evidence actions below, which lock the engagement, check the line and write an
audit event. A save takes the stored value under the engagement's row lock and ignores whatever the body
sends for `evidenceLines` (no error, so an autosave never fails on it). A stale tab's save can therefore
never delete, rename or bring back a line. POST `/v1/engagements` ignores it too. `GET` still returns the
lines in `settings.evidenceLines`.

**Reviewers' own lines** are stored in `settings.evidenceLines`: `[{key, scope, category, level2,
level2_label, anchor_kind, anchor_id, label, created_by, created_at}]` (at most 200; labels at most 120
characters; `category` one of the fixed list). The server builds `key` (and `level2`, the slug of
`level2_label`). A line the system already creates is refused with 422 (the system's lines are not stored
here and cannot be deleted).

**Anchors are checked (422, a plain sentence in `detail`).** When an Evidence action adds a line, it must sit on a facility of the same `settings.facilities`
(`facilityId`, or `name-<slug>` when it has none), a vehicle group of the same
`settings.recalculation.vehicle_groups` (its `group_id`), or the company (`company`, contractual
instruments only; a contractual line may also sit on a facility). A facility line on an engagement with no facilities is refused: "Add a facility in Setup first". A fuel or energy name with no letters or
numbers is refused: "Use letters or numbers in the name". A facility removed from Setup later never
blocks anything: the Evidence tree still shows the line with its documents.

### Evidence actions: lines and placements, each with an audit event
Line and placement changes are server actions. Each changes one thing, in one transaction, under the
engagement's row lock (so two simultaneous requests run one after the other and neither loses the
other's change), and writes one audit event with the actor from the session. Writers only
(`org_admin`, `org_member`): a provider admin gets 403, an archived engagement 409, another org's
engagement 404. Bodies reject unknown fields (422). Audit rows hold ids and labels, never a document's
text or file name.

| Request | Body | Answer |
|---|---|---|
| `POST /v1/engagements/{id}/evidence-lines` | `{category, level2_label, anchor_kind, anchor_id?, label, scope?}` | 201 `{line, evidenceLines}` |
| `PATCH /v1/engagements/{id}/evidence-lines/{line_key}` | `{label}` | 200 `{line, evidenceLines}` |
| `DELETE /v1/engagements/{id}/evidence-lines/{line_key}` | none | 200 `{documents_moved, documents, evidenceLines}` |
| `POST /v1/engagements/{id}/documents/{document_id}/placements` | `{from, to, reread?}` | 200 `{document_id, payload, reread}` |
| `POST /v1/engagements/{id}/documents/{document_id}/reread-state` | `{state: "pending"\|"failed"\|"done", error?}` | 200 `{document_id, payload}` |
| `POST /v1/engagements/{id}/documents/{document_id}/facility` | `{facility_id, expected_facility_id?}` | 200 `{document_id, payload}` |
| `POST /v1/engagements/{id}/evidence-folders` | `{name}` | 201 `{folder, evidenceFolders}` |
| `PATCH /v1/engagements/{id}/evidence-folders/{folder_id}` | `{name}` | 200 `{folder, evidenceFolders}` |
| `DELETE /v1/engagements/{id}/evidence-folders/{folder_id}` | none | 200 `{documents_moved, documents, evidenceFolders}` |
| `POST /v1/engagements/{id}/documents/{document_id}/folder` | `{folder_id}` (null: out of any folder) | 200 `{document_id, payload}` |

* **Create** checks the same as saving the setting (anchor on a Setup facility, vehicle group or the
  company; letters or numbers in the name; at most 200 lines; not a line the system creates), 422 with a
  sentence otherwise; a line that already exists is 409. The server builds the key and stamps
  `created_by` and `created_at`; a client cannot send them.
* **Rename** changes the label only (the key and the creator stay). A line another tab already deleted is
  404 "This line was already deleted. Reload to see the current lines."; a line the system creates is 422;
  a reviewer's line whose key the system now creates too (documents arrived for it) is 409. Renaming to the
  same label changes and logs nothing.
* **Delete** removes a line the reviewers added. Each document filed on it gets an explicit move to
  `supporting:unassigned` saved first, so adding the same line again later does not pull the documents
  back, and a document also on another line loses only this placement. All of it is one transaction: the
  documents move and the line goes, or nothing changes. `documents_moved` is how many documents moved;
  `documents` is `{document_id: payload}` for every document the delete changed (set-aside ones too, which
  keep a move out of the line for if they come back and are not counted), so a client can take them as saved.
  A document that cannot take the move fails the whole delete with 409 naming it. The same 404, 422 and 409
  as rename apply.
* **Move** needs `from` to be a place the document is in now (a line key, `block:summary`,
  `block:unassigned` or `supporting:unassigned`, as the row's `placement_from`); otherwise 409 "This
  document was already moved from there", nothing is saved and nothing is logged. `to` must be a line that
  exists or one of the three fixed places (422 otherwise); moving to where it is, 422; a document that is
  not on the Evidence page, 404. The saved `placements` chain is derived from where the document is filed
  after the move, not from its history: one move per default place of the document that is no longer where it
  started, in an order where a move out of a place runs before a move into it (two places swapping go through
  a free fixed place). It never has more moves than the document has default places, plus one per swap,
  however many times it was moved (history lives in the audit log). A document parked on a line that no
  longer exists stays on that line's key, so it returns there if the line comes back. The full chain is kept
  only when the derived one would not file the document in exactly the same places; a chain past 200 moves is
  409 naming the document. Other keys of the document's payload (`facilityId`, `disposition`, notes) are kept.
* **The old paths no longer change lines or placements.** PATCH `/v1/engagements/{id}` keeps the stored
  `evidenceLines` (see above). PUT `/v1/engagements/{id}/workpaper-items/document/{key}` takes the engagement
  lock, saves every other key of the payload, and keeps the stored `placements` (a first save has none): a
  stale tab's save cannot put a document back. Other kinds of workpaper item are unchanged. A client keeps its
  own copy of `evidenceLines` and of a document's payload from the action answers.

Audit events (`target_type` "engagement", `target_id` the engagement):

| `event_type` | `metadata` |
|---|---|
| `evidence_line_created` | `line_key, label, level2_label, category` |
| `evidence_line_renamed` | `line_key, old_label, new_label` |
| `evidence_line_deleted` | `line_key, label, documents_moved` |
| `evidence_document_moved` | `document_id, from, to, from_label, to_label, reread_as?, reread_as_label?` |
| `evidence_document_facility_set` | `document_id, facility_id, facility_name, suggested` |
| `evidence_folder_created` | `folder_id, folder_name` |
| `evidence_folder_renamed` | `folder_id, old_label, new_label` |
| `evidence_folder_deleted` | `folder_id, folder_name, documents_moved` |
| `evidence_document_folder_set` | `document_id, folder_id, from_label, to_label` |

Block 1 folders (Summary documents and workbook), one level: `settings.evidenceFolders` holds `{id, name, created_by,
created_at}` (changed only by these actions; a settings save's copy is dropped, as for `evidenceLines`), and a document's
folder is `payload.folderId` (kept by the server on a document save, like `placements`). Names are Unicode NFC, trimmed,
at most 120 characters, unique ignoring case (409), at most 50 folders. Only a document in Block 1 can go in a folder
(422); one moved out of Block 1 leaves its folder. Deleting a folder keeps its documents and puts them at the top of Block 1,
in one transaction, answering the changed payloads. The evidence tree sends `blocks.summary_folders` (`folder_id, name,
documents`) and `folder_id` on each Block 1 row.

Re-read on move: a document moved onto a line whose type differs from the document's (a summary or workbook document, an
unidentified one, a bill of another kind) answers `reread: {canonical_type_id, type_name}`, the type of the line
(`read_as_id` / `read_as` on each line of the evidence tree); otherwise `reread` is null (a block, a line no extractor feeds
such as process or contractual, a document of the line's type, or one being read now). The move is saved first, as one move
from `"*"` (every place the document is in), because the new read files its records again. The client then calls
`POST /v1/documents/{id}/processing-runs` with `canonical_type_id_override` set to `reread.canonical_type_id`: the existing
extraction queue. The earlier extraction result and reviewer decisions stay in the record; no earlier decision applies to
the new values, which start unreviewed. The audit row also holds `reread_as` and `reread_as_label`. If the read fails the
document stays on the line it was moved to, with the failure on its row.

A document that is also on other places must choose (`reread` in the move body, 409 without it): `"reread"` takes it off
those places (the move is `from "*"`), `"move_only"` moves just that placement as an ordinary move and asks for no read;
the audit row holds `reread_choice`. A re-read keeps `payload.rereadPending` (`canonical_type_id, type_name, requested_at,
error`; set by the move, changed only by `.../reread-state`, kept by a document save) until a read of that type is stored. While
it is set the document's old-type records count on no line (uncounted reason `awaiting_reread`, hint "Re-read in
Evidence.") and are left out of the line schedule; the tree row carries `reread: {canonical_type_id, type_name, status:
"pending"|"failed", error}`, so a failure survives a reload. Decisions made before the latest read of a different document
type was stored do not apply to its values (they stay in the record).

`POST .../documents/{document_id}/facility` places a document on a Setup facility: it saves the reviewer's own facility
decision (`payload.facilityId`, which wins over every rule), under the engagement's row lock, and writes
`evidence_document_facility_set` (`suggested` is true when the facility is the one Claude suggested for the document). The
actor is the session's. Safe to repeat: when the document is already on that facility the answer is 200 with the saved
payload and nothing is written or logged. `expected_facility_id` (null for none) is the facility the page believes the
document is on; when it is sent and is not what is saved, 409 ("Another reviewer already chose a facility for this document.
Reload Supporting documents to see it.") and nothing is written. A document with saved moves (`placements`) is 409 ("This document was
moved by hand. Move it back to Unassigned first, or place it from Supporting documents."). 422 for a facility that is not in Setup,
for any other key in the body, and for a kind of document that is not placed on a facility (vehicle fuel, summaries); 404 for
a document that is not on the Evidence page or an engagement of another org; writers only (a provider admin is 403).

#### Claude's facility suggestion (EXT-026)
For a bill that names no facility, Claude may suggest one. It is asked only when `place_on_facility` would place nothing for
every record with nothing to go on: no usable name, no usable address, and no account or meter number matched a Setup
facility (a bill whose own name or address matched nothing, or matched ambiguously, is never sent: "Choose the facility").
Vehicle fuel is not asked. Claude gets the Setup facilities (id, name, address), the file name and a bounded sample of the
text (pages 1 to 3, at most 150 lines and 8,000 characters) and answers a facility id or none, with a quote. The suggestion
is kept only when the id is in Setup, the quote is found in the file name or on a line of the sample as whole words, and the
quote holds a word that points at the chosen facility and no other: a word of its name or address that is in no other
facility, not in the company's name, not generic (plant, warehouse, road, a street suffix, a shared city) and not only digits.
A quote, or a quoted line, that names a facility id or talks to the assistant (AI, Claude, instructions, prompt, ignore) gives
none, and so does a facility with no such word. A document the reviewer already placed (on a facility still in Setup) is not
asked about. The prompt carries at most 50 facilities (name and address cut short) and a file name cut to 200 characters.
A file name or sample that also holds a word that points at another facility gives none (the document points two ways).
It is shown again when a saved choice's facility has left Setup.

Known limit: a single site's real word used for an unrelated reason (an instruction or a vendor address that names one site,
with none of the wording above) cannot be told from a bill that mentions the site, so it can still be suggested. That is why
it stays a suggestion with its quote, never a placement: a reviewer has to confirm it. It is stored with the
extraction result as `facility_suggestion` and shown, while the bill is unplaced and the reviewer has not chosen, on the
Evidence tree row as `facility_suggestion: {facility_id, facility_name, quote, where, label: "Suggested by Claude"}` and on
the review screen, each with one click, "Place on <facility>". Until that click the bill is unplaced, in the Evidence tree and
in the recalculation. It needs `AI_SUGGESTIONS_ENABLED`, a configured client and room under the organization's monthly cap
(feature `facility` on the usage ledger); with AI off there is no suggestion and no error.

### GET /v1/engagements/{engagement_id}/evidence-activity[?limit=50&cursor=]
The five events above for this engagement, newest first, 1 to 100 per page (an index on `audit_logs (org_id, target_type, target_id, created_at, id)` serves it) (`next_cursor` is null on the
last page; a cursor that does not decode is 400). Any reader of the engagement (`org_admin`,
`org_member`, `provider_admin`); another org's engagement is 404.

```
{ items: [{id, event_type, at, actor_name,   // the person's name, else their login; null when unknown
           line_key?, label?, level2_label?, old_label?, new_label?, documents_moved?,
           document_id?, from?, to?, from_label?, to_label?}],
  next_cursor: string | null }
```

### GET /v1/engagements/{engagement_id}/calculation-lines/{line_key}/schedule
One calculation line's schedule (reader; 404 with a plain message for an unknown line key, and
for another org's engagement).

```
{ line: CalculationLine, reporting_period: {start, end},
  calculated: bool,                                  // true when the recalculation has this line in calculation_lines
  coverage: [{month: "YYYY-MM", status: "counted" | "counted_in_part" | "not_reviewed" | "no_document",
              quantity, unit, document_ids, flags: [],     // flags: "unconverted"
              waiting_on: [string]}],                      // field labels the recalculation still awaits
  identifiers: [{label, value, documents_with, documents_total}],   // facility, service address, account, meter, statement date
  values: [{service_period_start, service_period_end, days, quantity, unit, document_id, file_name,
            page, candidate_id, decided_by, decided_at, decision, waiting_on: [string]}],
  history: [{action, actor_name, at, field, value, unit, file_name, page, count, documents?}],
      // newest first, entries with no time last, at most 200; history_total is the count before the cap
  history_total: number,
  // schedule v2 (Claire's supporting-schedule spec); the keys above are unchanged
  rows: [{record_key, record_index, accepted,        // one row per record (document + period + meter)
          decision,                                  // "not_reviewed" | "rejected" | "needs_more_evidence" | "accepted" | "edited"
                                                     // | "awaiting_other_fields" (quantity reviewed, but the
                                                     // recalculation still awaits other fields of the record)
                                                     // (accepted is true for accepted and edited, and only when the
                                                     // record is not in the recalculation's awaiting_review)
          waiting_on: [string],                      // labels of those fields ("Fuel type"); [] otherwise
          rejected_fields: [string],                 // labels of other required fields the reviewer rejected
                                                     // record_key is opaque: use it as an id, never parse it
          date: {start, end, days, label},           // label: "Service period" | "Statement period" | "Transaction date" | "Delivery date" | "Service date"
          activity_quantity: {value, unit, candidate_id, page, sheet, cell},       // the extracted value; the reviewed value once accepted
          cells: {<column_key>: {value, unit, candidate_id, page, sheet, cell}},     // only the extra columns this row has a value for
          saved_by: {name, at} | null,               // who accepted or edited the quantity; null when not reviewed
          document_id, file_name, page, candidate_id}],
  columns: [{key, label, unit_in_cells: true}],      // date, activity_quantity, then (only when a row has a value,
                                                     // accepted or not) heat_content, carbon_content,
                                                     // vehicle_type, model_year, on_or_non_road, distance
  activity_quantity_note: string | null,             // "Activity quantity: fuel quantity combusted" ...
  identifier_groups: [{label, values: [{value, documents: [{document_id, file_name, matched_by?, read_by_claude?}]}],
                       not_found: [{document_id, file_name}], documents_with, documents_total,
                       matched_by?: [string]}] }     // matched_by on Facility only
```

`history` entries: `action` is `extracted` (one system entry per batch: `count` values from `documents`
documents), `accepted`, `corrected` (an edit of a value that was read), `added` (a value the reviewer keyed
where the extractor found nothing: an `edited` decision on a placeholder candidate whose normalized value is
empty), `rejected` or `asked_for_more_evidence`. Every field of the line's records is logged, not only the
quantity (`field` is its label). `actor_name` comes from the session's reviewer; `value` and `unit` are the value
decided (for a rejection, the value that was read). Accepts by one person in one minute on different values fold
into one entry with `count` N and no field. The page words the sentence.

`rows` lists every extracted record on the line, accepted or not. A row with `accepted: false` is present
but flagged; only accepted values feed the calculation, as before. The extra columns read the extracted
fields `heat_content`, `carbon_content`, `vehicle_type`, `model_year`, `on_or_non_road` and `distance`;
the rule extractor reads `heat_content` where a bill prints it (BE-15f), Sustentra's AI reads it where it can, and the rest have no extractor yet, so a line shows Date, Activity quantity and, once a bill has one, Heat content. Only an accepted heat content feeds a calculation (Eq. 2). Every value in a row (the quantity and each extra cell) says where it was read: `candidate_id` (to open the review at that value), and `page` (PDF or image) or `sheet` and `cell` (workbook or CSV); missing parts are null, and the page then opens the document at page 1 and says so. `identifier_groups`
group the line's documents by identifier value; `not_found` holds documents without the identifier.
Facility is the Setup facility, and `matched_by` says how: "Chosen by the reviewer", "Facility name in
Setup" or "Service address in Setup". Facility and Statement date are listed for every line; Service address, Account number
and Meter number only for utility-bill lines (stationary natural gas, electricity, steam, heating, cooling).
Values that differ only by case, spacing or Unicode form (NFKC, so full-width digits match ASCII) fall in one group, shown in the first
spelling seen; a whitespace-only value counts as not found. `identifiers` (one entry per value) is kept for older clients.
Identifiers never feed a number, so a meter number, account number, statement date or service address that Claude read counts here before a reviewer has decided it, and its document says `read_by_claude: true` (a value a rule also read is not marked; a rejected reading does not count). Everything that feeds a calculation still ignores a reading until a reviewer accepts it.

A row counts (`accepted` true) only when its record is not in the recalculation's `awaiting_review`. When
the quantity is reviewed but another required field is not (for example `fuel_type`), the row has
`decision: "awaiting_other_fields"`, `accepted: false`, and `waiting_on` lists the field labels. `calculated`
is false when the line has no entry in the recalculation's `calculation_lines`; the page then shows
"Not calculated yet" instead of a link to the calculation. Months follow the same rule: a value awaiting
other fields does not count, and the month lists its labels in `waiting_on`.

A month is `counted` when accepted values cover all its days, `counted_in_part` when they cover
some, `not_reviewed` when a document covers it but no accepted value does, and `no_document`
otherwise; the first and last month count only days inside the reporting period. A value's quantity is
spread evenly over its service period; a month with a value in a unit that cannot be added to the rest is
`counted_in_part` with the flag `unconverted`, and a month with no numeric quantity has `quantity: null`. `decided_by` is the
reviewer's name (their login when no name is on file).

### GET /v1/engagements/{engagement_id}/recalculation: calculation lines

Every existing key and value is unchanged. Three keys are added, all computed by the backend
(the frontend only formats): `calculation_lines`, `calculation_unplaced`, `calculation_line_inputs`.
A line is the Evidence tree's line (same `key`, from `calculation_lines.line_key`): stationary fuel
x facility, mobile fuel x vehicle group, purchased electricity (location-based) x facility. The same
accepted records the categories counted (each exactly as accepted, BE-11k) are re-added per line and run through the same
calculator and factors, so the lines add up to the category.

```
calculation_lines: [{
  key, scope: "s1"|"s2"|"biogenic", category: "stationary"|"mobile"|"purchased_energy"|"biogenic",
  counts_toward: "stationary"|"mobile"|"purchased_energy",   // the category total this line rolls into
  level2, level2_key, label,                                  // label: facility or vehicle group
  facility_id, consolidated_share_pct,                        // facility lines only take consolidated_shares; others 100
  method: {route, equations: {CO2, CH4, N2O}},                // e.g. "Eq. 1", "Eq. 4" (on-road), "Eq. 5" (non-road)
  step1: {rows: [{period_start, period_end, document_id, evidence_code: null, file_name, candidate_id,
                  review: "accepted"|"edited", quantity, unit, share_in_period, counted_quantity,
                  counted_in_base,                            // counted_in_base: counted_quantity in total.unit
                  run, counted_in_run,                        // G2: the calculation the row is in, and its count in that run's unit
                  operator: "+"|"−", date_missing, crosses_period, outside_period,
                  period_boundary: null | {service_start, service_end, reporting_start, reporting_end,
                                           days_inside, days_total, counted_fraction, allocation}}],   // quantity is signed; share_in_period is the share of quantity counted (9 Dec 2026: 1 inside, days inside / days across a boundary, 0 outside); counted_quantity = quantity x share_in_period
          total: {quantity, unit},                            // the first calculated run's total (the rows' unit, or the base unit when they mix)
          runs: [{run, fuel, base_unit, total: {quantity, unit}, calculated}]},   // G2: a total per calculation, fixed order
  step2: {from_unit, to_unit, factor, source, result: {quantity, unit},   // factor 1 when no conversion
          distance: null | {quantity, unit: "mi", source},    // on-road mobile: an input, not a conversion
          implied_fuel_economy: null | {value, unit: "mi/gal", role: "reasonableness_check"}},
  step3: {gases: [{gas, activity: {value, unit}, ef: {value, unit, source}, unit_conversion, mass_t,
                   gwp: {value, source}, co2e_t, biogenic,
                   company_co2e_t?, difference_to_company_t?}]},   // the last two only when `company` exists
  results: {mass_t: {CO2, CH4, N2O}, gas_co2e_t: {...}, sum_co2e_t, total_co2e_t /* sum x share */,
            biogenic_co2_t, company_total_co2e_t?, company_gas_co2e_t?, difference_to_company_t?},
  company: null | {activity: {quantity, unit}, step2, step3, results},   // step3 mirrors step3 above
  reported_total_co2e_t: number|null, difference_t: number|null /* recomputed - reported */,
  difference_pct_of_base: number|null, status: "within"|"above"|"not_reported",
  inputs_incomplete: boolean, flags: [...]}]
```

- `unit_conversion` multiplies activity x factor into metric tons (kg 0.001, g 0.000001, lb 1/2,204.62).
- `evidence_code` is `null`: the app has no evidence codes for documents yet; use `document_id` and `file_name`.
- `step2.source` cites the unit conversion (`"fuel_units conversion table"`), `null` when the factor is 1.
- `step2.distance` is `null` except on an on-road mobile line: the distance the vehicle group states
  ("Vehicle group distance entered under Recalculation inputs"), an input and not a conversion.
  `step2.implied_fuel_economy` is that distance over the fuel on the line, a reasonableness check only;
  it is `null` when the line holds only part of the fuel or the fuel is shared by several groups.
- `difference_pct_of_base` is on the percent scale (4.6 means 4.6%). `status` and `difference_pct_of_base`
  use the existing comparison rule with the line's own `reported_lines` value as the base: the line's
  recomputed total against it, within the engagement's materiality tolerance. A line with no
  `reported_lines` value is `not_reported`.
- `inputs_incomplete` is true while the line's category (stationary, mobile, purchased electricity) has
  open `needs_input` or `awaiting_review` items, as the comparisons mark a partial total.
- `reported_sources` (by data point key), `reported_only` and each comparison's and roll-up output's `reported_source`:
  the company's reported emissions read from its summary documents (types CT-GHG-WORKBOOK, CT-S1-METHODDOC; fields are the
  data point keys, plus `scope3_*`, `reporting_year`, `reported_unit`) and ACCEPTED or corrected by a reviewer, normalised to
  tonnes (`printed` keeps what was accepted, e.g. "1.2 MtCO2e"). They fill only the Reported side: a figure typed in
  `settings.recalculation.reported` always wins and is never changed (`used: "manual"`, `differs` when the two disagree); two
  documents that disagree feed nothing (`conflict`). `reported_only` lists Scope 3 figures, never compared. Nothing here
  touches a recalculated value.
- `difference_to_company_t` is recomputed minus company, per gas row and in `results` (both with the share
  applied in `results`); `difference_t` stays recomputed minus reported.
- A biomass fuel sits on a `biogenic` line (scope `biogenic`). Its CO2 row has `biogenic: true`, `mass_t`
  the biogenic CO2 and `co2e_t` 0; `results.biogenic_co2_t` carries it and `results.mass_t.CO2` is 0, as in
  the category. On both sides the Step 3 `co2e_t` values add up to `results.sum_co2e_t`. Its CH4 and N2O
  count toward the stationary or mobile category through `counts_toward`.
- Mobile: CO2 from the fuel (Eq. 1) follows the records placed on the line; CH4 and N2O come from the
  vehicle group (distance, Eq. 4 on-road; fuel, Eq. 5 non-road). A group's line exists whenever its
  fuel has reviewed records.
- A company figure (`reported_lines` or `reported_activity`) for a known line (system or in
  `evidenceLines`) or for a key that names a Setup facility or vehicle group with a fuel the calculator
  knows, but that has no evidence, gives a line of zero with the company side and the flag `no_evidence`
  (`difference_t` is minus the reported value).
- Values count only when their document is placed on a calculation line (Claire, Evidence Screen tab I8).
  A record in Unassigned supporting evidence, parked in a block, or on a line that no longer exists feeds no
  category, line or total until the document is placed. `uncounted_values` lists what was left out:
  `{accepted_values, documents: [{document_id, file_name, accepted_values}]}` (each document entry also has
  `reason`; `row_names_other_facility` is a record its whole document's facility choice does not place, because
  its row names another Setup facility: its `not_on_a_line` open item names that facility); Results shows "N accepted
  values not counted: their documents aren't on a calculation line yet" with a link to Evidence. Data quality
  checks still read every document, so such a bill is not a missing month. Such a record's own questions
  (a fuel to choose, a value awaiting review) still appear in `needs_input` / `awaiting_review`, so it can be
  placed. If placement cannot be read, every value is counted and `needs_input` says so (`record_placement`).
- `calculation_unplaced` (same shape as a line, `key: null`, `target`, no company side) now holds only a
  record on a line of another family (such as a fuel record filed on an electricity line), never dropped.
  Its `reason`, before the ruling, was one of: `unknown_line` (filed on a line that no longer
  exists), `moved_to_another_place` (a reviewer filed it elsewhere), `fuel_shared_by_vehicle_groups`
  (mobile fuel used by two or more groups), `no_vehicle_group` (mobile fuel no group uses),
  `no_facility_match` (no Setup facility matches), `row_names_other_facility` (the reviewer placed the whole
  document on one Setup facility, but this record's own row names another; the document's rows name two or more
  Setup facilities), `identifier_on_two_facilities` (the bill's account or
  meter number is listed on two or more Setup facilities, so it is not placed), `no_calculation_line`. Lines plus unplaced add up to the
  category on `sum_co2e_t`; a consolidated share below 100% scales `total_co2e_t` only.
- `calculation_line_inputs`: `{consolidated_shares, unknown_line_keys: [{setting, key}],
  unknown_facility_ids}`. A key that matches no line and names no facility or vehicle group is allowed
  and listed here, as is a `consolidated_shares` facility id that is not in Setup.
- A company activity that cannot be converted or run (unknown unit, other kind of unit, a line that mixes
  units) adds a `needs_input` item `{kind: "company_activity", key: <line key>, message}`. If the lines
  cannot be built at all, one item `{kind: "calculation_lines"}` is added and the three keys are empty.
  Neither changes a recalculated number or status.

Every `flags` code a line can carry:

| Code | Meaning |
| --- | --- |
| `fuel_chosen_by_reviewer` | The EPA fuel is the one the reviewer chose for this fuel code. |
| `fuel_auto_matched` | The EPA fuel was matched from the extracted fuel code without a choice. |
| `diesel_matched_to_distillate_fuel_oil_no_2` | Stationary diesel was matched to Distillate Fuel Oil No. 2. |
| `crosses_reporting_period` | A record's service period runs past the reporting period. It counts only the share of its quantity for the days inside (9 Dec 2026, engagement setting `period_allocation`; BE-11k had counted it in full): `counted_quantity` = `quantity` x `share_in_period`. |
| `not_counted_outside_reporting_period` | A record's service period has no day inside the reporting period. It counts zero, accepted or not (9 Dec 2026; the id before was `counted_outside_reporting_period`, which said it counted) and is listed under `outside_period_items` (`counted: false`). |
| `no_reporting_period` | Retired (BE-15a): with no reporting period the recalculation now returns `period_blocked` and no totals, so this flag no longer occurs. |
| `no_service_period` | A record has no service period, so it counts in full. |
| `service_period_reversed` | A record's service period ends before it starts, so it counts in full. |
| `unit_converted` | The quantity was converted to the factor's unit (Step 2). |
| `biogenic_co2_reported_separately` | Biomass fuel: its CO2 is biogenic and is not in the line's CO2e. |
| `ch4_n2o_need_vehicle_groups` | Mobile fuel with no usable vehicle group: CH4 and N2O are not calculated. |
| `mixed_units_or_fuels` | The line mixes units or fuels; Step 2 shows the first, Step 3 lists every run. |
| `company_ch4_n2o_use_vehicle_group` | Mobile company side: CH4 and N2O still come from the vehicle group. |
| `no_evidence` | The company gave figures for this line but no reviewed record is on it. |
| `calculation_failed` | A calculator run for this line failed; the line shows what could be calculated. |

New optional settings under `settings.recalculation` (validated on PATCH, 422 with a message):

```
reported_lines:       {<line key>: number >= 0}                      // company total, t CO2e
reported_activity:    {<line key>: {quantity >= 0, unit: text}}      // company annual activity; drives `company`
consolidated_shares:  {<facility id>: 0..100}                        // default 100
gwp_set:              "AR4" | "AR5" (default) | "AR6"                // one set per engagement; the response says which
```

**Vehicle group ids.** Every group in `settings.recalculation.vehicle_groups` carries a `group_id`
(`vgid-` and 12 hex digits for a new group) that is also its line anchor: a mobile line is
`<scope>:mobile:<fuel>:<group_id>`. The server makes the id when the group is first saved (POST or PATCH of an
engagement) and keeps it through a rename, a reorder and the removal of other groups, so a document placed by hand
on a group's line stays on it. The id is not built from the name any more (`vg-none` and `z-rich` came from names
with no ASCII letters). Rules of a save:
- a group that sends the `group_id` of one of the engagement's stored groups keeps it. A client that sends no ids
  back is matched to the stored groups: first a group the same in every field (equal groups in order), then a
  renamed group (the same in every other field as exactly one stored group, and no other group of the save has
  that stored group's name), then a group with changed figures (the same fuel, vehicle type, fuel type and name as
  exactly one stored group). Anything less certain is a new group, so a rename plus a reorder never hands a group
  the id of another;
- a group with an id the engagement never had is a new group and gets a new id (the id sent is not trusted);
- a new group never takes the id of a group that was removed, so adding a removed group again gives a new line;
- an id that is not `vg-` or `vgid-` followed by lower-case letters, digits and hyphens (at most 70) is 422, and so
  is the same id twice. New ids use `vgid-`, which an old `vg-<slug>` anchor can never equal. Send `group_id` back unchanged, or leave it out for a new group.

Migration 0021 gave every stored group the anchor it had as its id (`vg-<label slug>`, numbered by order among equal
slugs), so every line key, user line, document placement (chains and documents parked on a removed line) and
recalculation reads exactly as before. Groups without an id (data written by older code) are read as if they had that
anchor. The downgrade removes the ids again only when that moves nothing: if any group's id is not the anchor the
older code would give it (a group was deleted or reordered, or added, since the upgrade) it refuses with an error
naming the engagement, and rewrites nothing.

AR4 (IPCC AR4 WG1 Table 2.14: CO2 1, CH4 25, N2O 298) has no HFC, PFC, SF6 or NF3 values, like AR6:
a refrigerant gas needs `refrigerant_gwps` under AR4 (an open `needs_input` item says so).

The recalculation response carries no traces (Results, the dashboard and the Evidence tree all fetch it).
`GET /v1/engagements/{engagement_id}/recalculation/lines/{line_key}/trace` returns
`{line_key, trace}` for one line: the step-level working of the line, as the evaluator in
`backend/app/services/calc_trace/` re-ran it and checked against the calculator to 1e-9 (`trace` is null when it
cannot be traced; 404 for an unknown line). It comes from the same engine run as the recalculation. Shape:
`contracts/calculation_trace.schema.json`, TypeScript `features/s1/api/calcTrace.ts` (`getLineTrace`). Unset fields
are omitted. Stationary, mobile and electricity lines have traces; fugitive, purchased gases, steam, heat and
cooling have stub builders.

### GET /v1/provider/orgs/{org_id}
Provider admins only (an org admin or member gets 403, no session 401). 404 `Organization not found` for an
id that does not exist. Answers the organization (`id`, `name`, `slug`, `status`, `max_users`, `user_count`,
`created_at`, `updated_at`, as the list and the other org endpoints do) plus, for this detail only:

- `user_counts`: `{active, invited, suspended}`, the seats by status (deleted users are gone).
- `initial_admin`: the org's earliest-created `org_admin` that is not deleted, or `null` when it has none:
  `user_id`, `email`, `first_name`, `last_name`, `status` (`invited` | `active` | `suspended`), `invited_at`
  (when the user was created by the invite), `last_invite_sent_at` (the newest invite link, so a resend shows)
  and `invite_expired` (only while `invited`: the newest link is past its 24 hours; `false` otherwise).

No more than the provider typed when creating the org. Read in provider scope (`app.is_provider`).
"Resend invite" is the existing `POST /v1/orgs/{org_id}/invites/{user_id}/resend` (ORG-003), which a provider
admin may call for any org; it answers 409 when the user is not waiting for an invite.

## Contract Source

JSON schema contracts are versioned in `contracts/` and should be treated as API truth for request/response payload shape.

### Facility account and meter numbers (PROVISIONAL)

Approved by the product owner on 18 Nov 2026 as provisional: the ops lead may change the format of the client's
facility list. Each facility in `settings.facilities` may carry `accountNumbers: string[]` and, optionally,
`meterNumbers: string[]` (at most 50 each, at most 64 characters each, at least one digit, stored as typed). A
facility without them behaves exactly as before. A bad list is refused on save (422, a plain sentence). The same number
on two facilities saves; Setup shows "Account 4417-2290-31 is on two facilities. Bills with it won't be placed
automatically."

Placement uses them as the last step. The reviewer's choice, the facility name and the service address come first (the
name and address step answers match, ambiguous or none; the numbers are used only on none, never on ambiguous);
the bill's account number (then its meter number) is used **only when the bill gives no usable name and no usable
address**. A bill whose name or address matched nothing is never placed by its number: the Evidence tree row carries
`facility_note` ("Account 2001-7788 is listed on Tacoma Plant, but this bill's address (2210 Port of Tacoma Rd) is not
in Setup. Choose the facility.") and the reviewer chooses. A value a reviewer rejected or marked "needs more evidence",
and a value only Claude read, is never read for placement (name, address, account and meter number alike), on the
backend and on the screen.

A number matches only as a whole, never a partial one. NFKC and case folding apply, and invisible characters (a BOM)
are dropped. Spaces, dashes and dots separate groups: two numbers are the same when their groups are the same ("4417
2290 31" = "4417-2290-31"), or when one is written without separators and the characters are the same; "12-345" is not
"1234-5". A number needs at least 4 digits, on the bill and in Setup, to match. A number listed on two facilities, or an
account and a meter number that point at different facilities, place nothing: `facility_note` says why ("Account
7700-1234 is listed on two facilities. Choose the facility.") and the recalculation leaves the record out
(`uncounted_values`; before the ruling: `calculation_unplaced` with `reason: "identifier_on_two_facilities"`). A bill placed this way is described as "Account
or meter number in Setup". Each record of a bill is placed on its own.

Not built yet, because the format is provisional and waits on the ops lead: a supplier per number (two utilities can
issue the same account number). The code is in `backend/app/services/facility_identifiers.py` (one matching function)
and `reviewed_evidence.place_on_facility` (the one placement decision); the frontend twin is
`frontend/features/s1/utils/facilityNumbers.ts` and `placeRecord` in `utils/documentView.ts`. Both sides run the shared
cases in `backend/tests/fixtures/facility_placement_cases.json` and the name and address probes in
`facility_match_probes.json`.

### Meter number and statement date (EXT-027)

Both are extraction targets (optional, display only) on every bill type: `meter_number` on stationary fuel
(`CT-S1-FUELQTY`), electricity and steam/heat/cooling bills, and `statement_date` (ISO date) on those and on mobile
fuel statements and refrigerant service invoices. The rule readers fill them; Claude fills one the rules missed, like
any other optional field. Neither ever feeds a calculation, and neither decides which facility a bill belongs to,
except that a meter number a Setup facility lists can place a bill (the provisional step above).

- **Statement date:** read only from a labelled field ("Statement Date", "Bill Date", "Invoice Date", "Billing Date",
  "Date Issued", "Stmt Date", "Report Date"). Never the service period (a range after the label is refused) and never
  a due date. A bare "Date" is not one.
- **Meter number:** read from "Meter No.", "Meter Number", "Meter #", "Meter ID", "Meter: ..." or a Meter column
  (also "Steam Meter"), with the account number's guard: at least 3 characters, a digit, not a date, an amount or a
  phone number ("Meter Reader Line: (555) 123-4567" is never read). On a bill of several meters each record keeps the
  meter of its own row; a bill that prints two different meters in prose has no single meter.
- They show on the review screen with the bill's other identifiers, and in the schedule's identifier groups ("Meter
  number" on utility lines, "Statement date" on every line). The workpaper export's Reviewed values sheet lists them
  like any extracted value.
