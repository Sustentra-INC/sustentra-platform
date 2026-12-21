# Backend Service Skeleton

## API Routers

- engagements: engagement lifecycle operations.
- documents: document registration and lookup.
- processing_runs: extraction run lifecycle.
- evidence: evidence record retrieval.
- reviews: reviewer decisions per field.
- assistant: assistant endpoint shell.

## Service Layer Stubs

- ingestion_service: upload and metadata registration orchestration.
- processing_service: run lifecycle orchestration.
- classification_service: document role/type classification.
- extraction_service: candidate extraction normalization.
- review_service: decision persistence and audit metadata.
- approved_evidence_service: approved evidence projection.

## Adapter Layer Stubs

- parsers: textract/pdf/excel/image parser entry points.
- llm: provider-neutral AI adapter (`llm/base.py`, one module per provider) for AI suggestions; see below.
- storage: S3 read/write shell.
- persistence: SQLAlchemy session/bootstrap shell.

## Photos and scans: memory and the page cache (DB-3)

Photos, HEIC files and multi-page TIFFs are read by `services/image_pages.py` and shown page by page by `services/file_renderer.py`.

- **Decode limits.** A page is refused before it is decoded when its decoded size is over 230 MB (HEIC 150 MB). At most 2 pages are decoded at once per process, and together at most `DECODE_MEMORY_BUDGET` (480 MB estimated). **The budget is per process**: divide it by the worker count if the api ever runs more than one worker (it runs one now; the api container is limited to 896 MB, the reader to 768 MB).
- **Page cache** (`services/page_cache.py`). A TIFF or HEIC page drawn for the source pane (JPEG, at most 2,500 px) is kept so it is decoded once. Entries are named `<sha256 of the file's bytes>-p<page>-<settings>.jpg`, so a changed file is never served a stale page. Folder: `PAGE_CACHE_DIR` if set; otherwise `/app/data/page-cache` when `/app/data` exists and is writable (the data volume of deploy/docker-compose.prod.yml, which `deploy.sh` and the host user-data already create owned by uid 10001, the api user); otherwise `<system temp>/sustentra-page-cache`. Cap: 256 MB, oldest entry first, for the data volume and for any folder set with `PAGE_CACHE_DIR` (even one under the temp folder: that is the operator's choice, and if it is a tmpfs it counts against the container); **48 MB** only for the default fallback under the system temp folder, because `/tmp` is a `tmpfs` in the containers. A cache that cannot be written is skipped, never an error.
- **Data retention.** The cache holds **client page images on the host disk** (up to 256 MB, mode 0700, in `/opt/sustentra/data/page-cache`, outside the database and outside S3). Entries are deleted when the stored file is deleted or discarded (`delete_upload` of the local and the Postgres file store: portal upload clean-up, reply deletion), and by the size cap. They are not encrypted separately from the volume, and they are not part of the engagement export. Include the folder in the host's disk-retention and backup notes (it can be excluded from backups: every page is redrawn on demand).
- **Operator check after deploying to staging:** run `docker stats` once while opening a page of a 2-page A3 600 dpi TIFF and of a 48 MP HEIC; the api container should stay well under its 896 MB limit (measured on a laptop: about 330 MB above the idle process for each, one at a time).

## Page chunks (large PDFs, queued mode)

A scanned PDF of hundreds of pages used to be parsed in one run (50 OCR pages at most, and one
failure lost everything). In queued mode a PDF with more than `S1_CHUNK_THRESHOLD_PAGES` pages
is now read as page chunks on the same queue as the document reads. Inline mode and smaller
documents are read as before, byte for byte.

1. The reader claims the run (`processing_reader`). `DocumentChunkService.step` counts the pages
   and, in one transaction (`DocumentChunkRepository.plan`), inserts one `s1_document_chunks` row per
   `S1_CHUNK_PAGES` (10) pages and parks the run in `waiting_on_chunks`: no worker, no lease,
   and the attempt is not spent.
2. One loop, chunks first: a reader claims the oldest due chunk
   (`claim_s1_document_chunk`, `SKIP LOCKED`), parses only its pages through
   `ParserService.parse_document(..., pages=(from, to))` and stores the parser output on the
   chunk. Page numbers in `pages`, `text_blocks` and `source_references` are the document's own.
   The 50-page OCR cap (`OCR_MAX_PAGES`) applies per chunk.
3. The chunk that ends the last unfinished chunk (completed, or failed for good) queues the run
   again with `s1_wake_parent_run`: a fenced `UPDATE ... WHERE NOT EXISTS (unfinished chunk)`
   taken under the run's row lock, so two readers ending the last two chunks together wake it
   exactly once, never zero times.
4. A reader claims the run again and assembles (`merge_chunk_outputs`): the chunks' text blocks,
   key-value pairs, tables, source references, pages and warnings are concatenated in page
   order into one parser output (an id that would collide gets a `c{index}:` prefix). Classify,
   target planning, extraction and persist then run on that one output as for any document, so
   the rule extractors see the whole document. The merged status is `parsed` when every chunk
   is, `empty` when none found text, `partial` otherwise.

Retries and leases are those of the runs: a chunk failure goes back to `queued` after
`RETRY_DELAYS_SECONDS` (30 s, then 120 s), and after `S1_CHUNK_MAX_ATTEMPTS` (3) the chunk is
`failed` (`error_code`, no text). A chunk whose Textract call failed on a page is also tried
again, and on its last attempt it is kept with what it read. A chunk whose reader died is
claimable again when its lease runs out (`requeue_expired_s1_document_chunks`, called by the
reader every 30 s with the runs'). Assembly goes on with the pages it has: the pipeline run is
`partial` with the warning `pages_unread: Pages 11-20 could not be read, ...`.

Over `S1_MAX_DOCUMENT_PAGES` (500) pages the document is not read: a `partial` pipeline run with
halt `document_too_long`.

| Setting | Default | |
|---|---|---|
| `S1_CHUNK_THRESHOLD_PAGES` | 20 | A PDF with more pages is chunked (at or under: read whole). |
| `S1_CHUNK_PAGES` | 10 | Pages per chunk. |
| `S1_CHUNK_MAX_ATTEMPTS` | 3 | Reads of one chunk before it is failed. |
| `S1_MAX_DOCUMENT_PAGES` | 500 | Over this, the run is partial with `document_too_long`. |

Like the `S1_READER_*` settings they are read from the container's own environment; a value in
`/opt/sustentra/.env` reaches it only once `write_app_env` in `deploy.sh` lists it.

`GET /v1/processing-runs/{run_id}` adds `chunks: {total, completed, failed, failed_pages}` for a
chunked run (see `api_contract.md`). Log lines for chunks carry the run id, chunk index, page
range, attempt, status and error code only (`chunks_planned`, `document_chunk_claimed`,
`chunk_finished`, `document_chunk_done`, `chunks_assembled`, `document_too_long`,
`document_chunks_requeued`).

## Document batches (migration 0019)

Files dropped together are one batch: `POST /v1/engagements/{id}/document-batches` makes it and uploads
carry its `batch_id`; `GET .../document-batches/{batch_id}` reports each document's status, chunk
progress, type, halt sentence and records found, with totals (`api/document_batches.py`, contract in
`api_contract.md`). `s1_document_batches` (id, org_id, engagement_id, created_by, created_at, label) has
RLS like the other s1 tables and is never updated or deleted by the app; `s1_documents.batch_id` is a
nullable filter column that must equal the record's own `batch_id`. The batch table lives in Postgres
whatever `S1_STORE` is, like the run queue. The view reads the latest run of each document, its chunk
summary and its pipeline run; it adds no new queue or state of its own.

## AI suggestions (Claude)

AI suggests a type or values for documents the system cannot read on its own; a person
accepts or corrects every suggestion. This part is the foundation only: no route calls
Claude yet, and the feature is off everywhere.

`backend/app/adapters/llm/` (nothing outside it imports `anthropic`; a test enforces that):

- `base.py`: the neutral interface. `LlmClient` (abstract), `StructuredReply`, `TokenUsage`, and
  the errors `LlmNotConfigured`, `LlmRequestRejected` and `LlmUnavailable`.
- `anthropic_api.py` and `bedrock.py`: one module per provider, sharing `_claude_sdk.py`.
- `factory.py`: `get_llm()` picks the provider from `AI_PROVIDER` and returns an `LlmClient`, or
  `None` when `AI_PROVIDER=anthropic` has no key.
- `LlmClient.structured()` sends one request whose reply must match a pydantic model
  (structured outputs). A refusal, a cut-off reply or a reply that does not match the model
  gives no output. On the Claude API, Claude Opus 5.5 and Claude Sonnet 5.5 requests carry
  `fallbacks: "default"` (server-side refusal fallback); Bedrock has no such fallback.
- `pricing.py`: one price table per provider and `cost_microusd(provider, model, usage)`, in
  USD per million tokens. A model without a
  price is refused, so changing `AI_MODEL` means checking the
  [price list](https://platform.claude.com/docs/en/about-claude/pricing) first. On Bedrock
  the cost is an estimate; AWS bills at its own rates.
- The SDK is `anthropic` 2.x (API version `2026-10-21`). Tests fake the HTTP layer and never
  reach the network.

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `AI_SUGGESTIONS_ENABLED` | `false` | The feature switch. |
| `AI_PROVIDER` | `anthropic` | `anthropic` (Claude API, needs the key) or `bedrock` (instance role, no key). |
| `ANTHROPIC_API_KEY` | none | Claude API key. A `SecretStr`: `show-settings` prints `**********`. |
| `AI_MODEL` | `claude-sonnet-5-5` | Claude API model id; on Bedrock the adapter adds `anthropic.`. |
| `AI_BEDROCK_MODEL_ID` | none | Bedrock only: full model id, sent as given. Unset, the adapter sends `anthropic.` + `AI_MODEL`. Prices stay keyed by `AI_MODEL`. |
| `AI_EFFORT` | `low` | `low`, `medium` or `high`. |
| `S1_AI_ROUTING_SHADOW` | `false` | Claude routing also reads documents the rules placed confidently. A different answer adds the warning `ai_type_disagrees` and holds the document's values (flag `type_unconfirmed`, bulk accept skips them) until a person confirms the type (DB-5; migration 0055). The type never changes. One call per document; needs `AI_SUGGESTIONS_ENABLED`. Deployed only when the Parameter Store value `/<env>/s1_ai_routing_shadow` is `true`; a blank or unreadable value leaves it off. One call waits at most 15 s, with no retry. |
| `S1_SPLIT_MIXED_PDFS` | `false` | One PDF that holds several document types is split into child documents (DB-10, migration 0056): each part is added on its own (`parent_document_id`, `parent_pages`), read like any upload, and the file itself ends with the halt `split_into_documents` and counts nothing. Page by page the rules decide; where they are unsure and `AI_SUGGESTIONS_ENABLED` is on, Sustentra's AI reads the document in parts (extra calls; a failed or capped read means no split). Never for a bundle of one type, a file under 2 or over 400 pages, a long PDF read in chunks, a part, or a file a person gave a type. Deployed only when the Parameter Store value `/<env>/s1_split_mixed_pdfs` is `true`; a blank or unreadable value leaves it off. |
| `AI_PART_TOKENS` | `40000` | Whole-document reads (MVP-237): the input tokens of one part, prompt and reply included. Every AI read (type, values, facility) cuts the whole document into parts of this size and reads every part; there is no page or window cap. |
| `AI_WINDOW_PAGES` | `5` | Claude reading (values): at most this many pages in one part. |
| `AI_INLINE_BUDGET_SECONDS` | `60` | Inline mode (inside the upload request): no part starts after this many seconds; the pages left are marked `ai_read_in_part`. |
| `AI_MONTHLY_CAP_USD` | `25` | Per-organization monthly cap (UTC calendar month; enforced before each call against the `ai_usage` ledger, which records every call; used by Methodology review prefill). |
| `AI_MAX_USD_PER_DOCUMENT` | `10` | Per-document ceiling on Sustentra's AI reads, in USD: so one document cannot use the organization's whole month (40% of the 25 USD default). The document's whole `ai_usage` total is checked before each call (`document_parts.Spend`, the guard the monthly cap uses). **All AI features share the document's budget** (AI-first, gap-fill, routing shadow, facility, agreement check, split), across passes. In pages, with the prices in `adapters/llm/pricing.py` (Sonnet 5.5: $2 per million input tokens, $10 per million output) and a 5-page part of about 10k tokens in and 2k out: 10k x $2/M + 2k x $10/M = $0.02 + $0.02 = $0.04 a part, so 10 USD is 250 parts, about 1,250 pages for one feature, and about half that when two features each read the whole document. A very large document (for example 2,000 pages, 400 parts, about 16 USD for one read) stops before its end. At the ceiling the read stops like the monthly cap: what was read is kept, `ai_read_in_part` names the pages not read ("the limit on Sustentra's AI for one document is reached"; the saved-read stop code is `document_limit`), and nothing extra is recorded. Raising the setting later does not reopen a document already stopped (its saved read stays stopped); a re-upload is a new document with a new budget. Deployed from `/<env>/ai_max_usd_per_document` when it exists. |
| `AI_MAX_PARTS_PER_DOCUMENT` | `300` | Per-document cap on the number of AI calls (parts) made for one document, counted from its `ai_usage` rows across features and passes: 6,000 log rows at 20 records a call. At the default prices the 10 USD ceiling is reached first for 5-page parts (250 parts); this cap is the backstop for cheap calls. Stops like the cost ceiling. Deployed from `/<env>/ai_max_parts_per_document` when it exists. |
| `AI_AGREEMENT_CHECK_ENABLED` | `false` | The agreement check (see "The agreement check" below): a second, independent AI read labels each rule value `agree`, `disagree`, `ai_silent` or `not_checked`. Needs `AI_SUGGESTIONS_ENABLED`. A document the rule reader halted on is read by the AI too; its values are all `ai_suggested`, and the halt stands unless the AI confirms the kind and finds records. Not in the deploy files; off, nothing changes. |
| `AI_AGREEMENT_CHECK_MAX_CALLS` | `10` | The check's calls per document (a log is sampled evenly). |
| `AI_AGREEMENT_CHECK_CAP_FRACTION` | `0.8` | The check stops at this fraction of `AI_MONTHLY_CAP_USD`; the unread values are `not_checked`, never partly read. |
| `AI_FIRST_TYPES` | empty | AI-first extraction (`services/ai_first_extraction.py`): the types whose values Sustentra's AI reads first from the whole document, the rule reader checking them. `CT-S1-FUELQTY` (natural gas bills only) and `CT-S2-ELEC`, comma-separated (`natural_gas`, `electricity` also accepted). Stationary other fuels (propane, diesel, fuel oil, kerosene, coal, biomass: delivery tickets, invoices, fuel tables) are the opt-in spec `other_fuels` of `CT-S1-FUELQTY`: only `other_fuels` switches it on; the type id and `natural_gas` never do. Needs `AI_SUGGESTIONS_ENABLED`. Deployed from the Parameter Store value `/<env>/ai_first_types` when it exists (deploy.sh); delete the parameter or set it blank and redeploy to switch it off. Empty: every type is read as today. Compare first: `python -m backend.tools.accuracy.ai_first_compare`. |

### Claude routing (document type)

`services/ai_routing.py`, called by `PipelineOrchestrationService` right after the rule
classifier. Claude reads the whole document (`ai_locator.document_lines`, cut into parts by
`services/document_parts.py`), one `structured()` call a part, in order, until a part names a type
with high confidence or every part is read:
`{canonical_type_id (the vocabulary's ids + "none"), quote, line, reason_code (title | header_terms | table_headers | other), confidence (high | low)}`.

- The parts' verdicts are combined by evidence weight (high 2, low 1; a tie goes to the type read
  first). When parts name more than one type, `ai_routing.other_types` lists the others and the run
  gets the warning `ai_several_types` (a document that may hold several documents).

- Runs when the classifier status is `unclassified` or `low_confidence` and the content-check
  accept path did not take the document. A type that has extraction targets is used with
  `canonical_type_source = "ai"` and `review_required`; the pipeline run carries
  `ai_routing` (quote, line, page from the parser, reason code). Extraction proceeds; the
  reviewer confirms or changes the type with the existing control.
- With `S1_AI_ROUTING_SHADOW` on, a confidently classified document is also read; a
  different answer only adds the warning `ai_type_disagrees` (both ids) and an `ai_routing`
  with `used: false`. The type never changes. Every value of that read also carries the validation flag
  `type_unconfirmed` (not informational: "accept all" leaves it) until a person confirms the type with
  `POST .../documents/{id}/type-confirmation`; the confirmation is kept in `s1_document_type_confirmations`
  (migration 0055, one row per organization, document and type) and lifts the flag when the values are served. A
  double-check that stopped in the document (read in part, still reading) or failed is not a disagreement: no flag.
- A reviewer's override wins and Claude is not called.
- The quote must locate on the parser's lines (`locate_quote`). Otherwise the answer is
  ignored and counted: warning `ai_routing_ignored: <reason>` (`quote_not_on_document`,
  `unknown_line`, `ambiguous_quote`, `no_targets`). The page never comes from the model.
- Gate as prefill: `AI_SUGGESTIONS_ENABLED`, a client from `get_llm()`, and
  `ai_usage.cap_reached`. Every call that returns a reply is recorded in `ai_usage`
  (feature `routing`, no user) in its own short transaction after the call; no connection is
  held while Claude answers. A failed call (network, refusal, bad reply) adds the warning
  `ai_unavailable` and the run goes on as without AI. AI off: the run is byte-identical.
- The cap is checked without the per-org advisory lock: documents are read concurrently by
  several readers, and the lock is released before the call anyway, so it would only drop
  routing at random. A burst can overshoot the cap by a few calls of well under a cent each.

### Claude reading (extraction assist)

`services/ai_extraction.py`, called by `PipelineOrchestrationService` after
`ExtractionService.extract` and before the result is persisted (not when the extraction halted).
Claude reads the whole document in parts and suggests values the rule extractors missed. Claude
only suggests.

- **Parts (MVP-237).** The parser's lines are cut by `services/document_parts.py`: whole pages, at
  most `AI_WINDOW_PAGES` of them and at most `AI_PART_TOKENS` (100 lines of a workbook or CSV count
  as a page); a page too long is cut between lines and a line too long (a 200 KB line) into
  overlapping pieces. Parts overlap only where a table runs over a page break. Every part is read, in
  sequence: no page or window cap. Every part's prompt starts with a header: canonical type, file
  name and the account number, period and supplier the rules already read. A value read twice (an
  overlap, a summary page) counts once.
- **Read in part.** The monthly limit (AI and scans) is checked before every part. When it is
  reached, when the time runs out (80% of `S1_READER_MAX_RUN_SECONDS`, or the inline budget) or a
  call fails, the read stops, what was read is kept, the run is `partial`, and the warning says
  `ai_read_in_part: Read in part: pages X–Y not read because ...`. Each part's call is recorded in
  `ai_usage` with its `document_id` (migration 0030), so a document's cost is the sum of its rows
  (`ai_usage.document_spend_microusd_sync`). The type and facility reads do the same, under the run's one
  time budget (`document_parts.deadline_for`): inline, what the upload's budget allows is read and the rest is
  marked read in part. Any AI read in part makes the run `partial`.
- **Resumed across reader passes (RD-1, queued mode only).** A read that runs out of its pass's time does not end:
  each AI read of the document (type, values, facility) keeps its progress in `s1_ai_reads` (migration 0038, one row per
  processing run and feature: parts done, each part's verified result, the carried header, the cost, the state). The
  reader queues the run again (`continue_reading`: no attempt used, due in 5 s; 30 s when another reader holds the next
  part) and the next pass replays the saved parts without asking again and reads the rest. The run stays `partial` with
  the warning `ai_reading` while it goes on; `ai_read` on the run and document responses says `reading`, `complete` or
  `stopped` with `parts_done / parts_total`. It is final only when the monthly limit (`limit`), a failed call (`failed`)
  or the pass limit of 100 (`passes`) stops it, and that reason is kept. A part is claimed before its call (a lease) and
  committed after it, fenced on the claim, so two workers never read the same part and a pass killed midway resumes
  from the last committed part. The values are merged in part order exactly as one pass would, so the result is
  identical. The facility read waits until the values are read. Inline reads, and a multi-record file filled record by
  record (`ai_record_fill`), are still one pass and keep the honest "Read in part" ending.
- **AI-first reads resume too (feature `ai_first`, migration 0061).** `ai_first_extraction._read` keeps each part's
  checked readings (the document's kind, the values printed once, each record's values in reading order, what was
  dropped) in `s1_ai_reads` as the part is read. A read that stops no longer returns the rules' result alone: the values
  of the parts read are merged and checked against the rules as for a whole read, and the warning names the pages not read
  (`ai_read_in_part`, or `ai_reading` when queued and the next pass will go on, which also queues the run again). The next
  pass replays the saved parts (no call, no new `ai_usage` row, no new cost) and reads from the first unread part; a
  fresh part and a replayed one go through the same code, so the merge equals a full read. The row's digest holds the
  document's text, the system prompt, the model, the document id and the part size: any change starts the read again.
  Only the monthly limit, a failed call or an invalid reply close the read (kept parts stay in use); time stops resume.
  A rules-halted document keeps its halt on a stopped read; if it stopped for time, the run is queued again (`_reading_marker(halted_reading)`) and the next pass finishes the read, then lifts or keeps the halt (`reading_on` treats such a halted pass as still reading, so a worker that dies after recording it retries and resumes). An invalid paid reply adds its cost to the row when it closes it. Bump `ai_first_extraction.VERSION` when `check_value` or unit conversion changes. A new processing run (a re-read) starts clean.
- **Adding a document type to AI-first.** Each type is one `TypeSpec` registered at the bottom of
  `ai_first_extraction.py` (`register(TypeSpec(...))`); `SUPPORTED_TYPES`, the `AI_FIRST_TYPES` aliases and the
  prompt wording all come from the registry, and the read, combine and check code has no per-type branch. A new spec
  needs: `type_id` (the canonical type); `version` (start at 1; it is in the resume digest, so bump it whenever the
  spec's prompt, fields or reply handling change); `aliases` for `AI_FIRST_TYPES`; `utility`, the prompt's words for it
  ("You read a {utility} bill"); `kinds`, the `KINDS` values that confirm the type (any other kind holds the document;
  a new kind word means adding it to `KINDS`, which changes every type's reply schema, so bump every spec's version);
  `kind_field` and `kind_value`, the field the confirmed kind fills on every record and the value it gives (a record
  read with another value holds the document); `quantity`, the unit policy (`(number, unit) -> (value, stored unit,
  converted)`, matching what the type's rule extractor stores); and, when needed, `gate` (is this document of the type,
  like `is_gas_bill` for `CT-S1-FUELQTY`), `period` and `identity` (how records are keyed and matched against the
  rules), `contradictions` (which of `kind`, `kind_value`, `fuel`, `facility`, `meter` hold the document),
  `reopens_halts` (whether a rules halt marked `halt_ai_may_read` is read) and `derived` (target fields never asked).
  A type may have several specs (`spec_id` tells them apart; `spec_for(type, rule_result, parser_output)` takes the
  first registered whose gate passes, e.g. natural gas and other fuels of `CT-S1-FUELQTY`). Options for the types to
  come: `document_kinds` (the spec's own kind enum and prompt list; default `KINDS`), `noun`, `period_words` and
  `records_rule` (the prompt's wording), `kind_value` as a set or `FROM_RECORD` (several fuels: nothing filled, each
  record's own fuel kept), a one-field `period` (a transaction date), `merge=False` (two records are never one),
  `pair_last=False` (no "one left on each side" pairing), and `fuel_field` / `facility_field` / `meter_field` for the
  contradictions. `quantity` gets the record's printed readings as its third argument. `version` joins the resume
  digest only from 2 on.
  Rollout is per spec: `AI_FIRST_TYPES` takes a type id (every spec of the type that is not `opt_in`), a spec id or a spec alias (that spec
  only: `natural_gas` is the gas spec of `CT-S1-FUELQTY`). Specs of one type need gates that never take the same
  document: `register` refuses gateless twins, and add samples to `GATE_SAMPLES` in `test_ai_first_type_specs.py`
  (`overlapping_gates` fails on overlap). With `merge=False`, two records are one only when their quantity was read
  from the same source line. With `kind_value=FROM_RECORD`, real types set `allowed_kind_values` so a fuel outside the
  set still holds the document. `key_fields` names the record key's hint (default meter, then facility). `opt_in=True`: a type id does not switch the spec on, only its own id or alias does (a spec nobody has measured yet). `fuel_reader` maps a printed fuel as the type's rule reader does (default: the catalog's list via `fuel_of`), `drop_record` drops a record that is no record (a line that is no fuel purchase), `keep_order=True` lists records by day, then as printed (default: by day, then identity), and a spec with `merge=False` pairs same-day rows with the rules' by day, then quantity (the same vehicle or site first), rows that read alike pairing in order (`match`).
  **Other fuels** (`other_fuels`, `OTHER_FUELS_SPEC`): kinds `fuel_delivery`, `fuel_table`, `other`; `FROM_RECORD` with `allowed_kind_values` = propane, diesel, fuel oil, kerosene, coal, biomass (a record the AI reads as natural gas or electricity holds the document); one record per delivery or fuel row, a single printed date given as both period start and end (as the rules store it); records are keyed with their fuel so two fuels on one day stay two (`identity` adds `fuel_type`, `merge=False`); quantities as the rules store them (gal, L, kg, tons kept; energy in MMBtu), kWh/MWh refused; the gate `is_other_fuel_document` is everything that is not `is_gas_bill`, except a document the rules read as natural gas beside another fuel or as a biofuel (today's reader). The two readers' fuels agree when they are the same grade family (the rules' `distillate_fuel_oil_no_2` and the AI's `fuel_oil`), and the fuel field is then left flagged for a person. The rules' deliberate holds (forklift or fleet columns, mixed fuels, steam) are untouched: only a halt marked `halt_ai_may_read` is read. A fictional test set for `ai_first_compare` is built by `python -m backend.tools.accuracy.other_fuels_set DIR`.
  **Fleet fuel** (`fleet_fuel`, `FLEET_FUEL_SPEC`, own spec of `CT-S1-MOBFUEL`, which also gets fuel logs rerouted from `CT-S1-MOBASSET`): `opt_in`, switched on only by `AI_FIRST_TYPES=fleet_fuel` (`CT-S1-MOBFUEL` alone switches nothing on). Kinds `fuel_card_statement`, `fuel_log`, `other`; one record per purchase (a fill-up, a statement line, a log row), keyed by its `transaction_date` alone (`period=("transaction_date",)`; the rules store no service period for a purchase, so none is asked), `merge=False` (two fill-ups of one vehicle on one day stay two; a row printed on both sides of a part boundary is one, by its source line), `pair_last=False`, identity and key hint `vehicle_or_equipment_id`, then `card_number`. `FROM_RECORD` fuel through `mobile_fuel_of` (the mobile rules' `normalize_mobile_fuel`: unleaded is gasoline, "Diesel B20" is the blend `b20`, which the catalog does not list, so it carries `value_not_in_allowed_values` for a person to pick); `allowed_kind_values` is every fuel the mobile rules read plus the blends; a fuel they do not read ("Hydrogen") is kept as printed and holds the document. Quantities as the mobile rules store them (gal, L, kg, lb, GGE kept; energy in MMBtu; kWh and MWh refused); the odometer and distance are not asked (the catalog has `distance` as an `ai_only` field, left out). A record whose fuel reads as a total, a car wash, DEF, oil, merchandise, a fee or a tax, or whose vehicle is a total, is dropped and counted (`total_row`, `non_fuel_line`). Every halt of the mobile rules stays (`reopens_halts=False`: EV charging, no vehicle fuel named, unreadable). The contradictions that hold a document are kind, a fuel outside the allowed set and a different fuel from the rules'. A fictional test set for `ai_first_compare` is built by `python -m backend.tools.accuracy.fleet_fuel_set DIR`; its key rows are one purchase each (`transaction_date`, `vehicle_or_equipment_id`, `fuel_type`), and the harness pairs many same-day rows by vehicle, then quantity; rows that read alike pair in order (so two identical fill-ups are told apart only by count).
  **Refrigerant** (`refrigerant`, `REFRIGERANT_SPEC`, the spec of `CT-S1-REFRSVC`, which the fluorinated-gas types fold into before the read): `opt_in`, switched on only by `AI_FIRST_TYPES=refrigerant` (`CT-S1-REFRSVC` alone switches nothing on). Kinds `service_record`, `refrigerant_log`, `supplier_invoice`, `other`; a supplier invoice (refrigerant bought in cylinders) holds the document, as the rules' own `purchase_not_equipment_charge` handling does. One record per service event of one piece of equipment (a log row, an invoice or work order line): `refrigerant_added` and `refrigerant_recovered` are readings of the same record when they belong to one event (as the rules fold a work order's added and recovered lines), never two records. Keyed by `service_date` alone (a single-date period), `merge=False`, `pair_last=False`, identity and `fit_fields` `equipment_id` (two same-day lines of two units never pair, whatever their gas and amounts). `FROM_RECORD` gas through `refrigerant_of` (the rules' `find_refrigerant`: "R410A" is "R-410A", "R-134a" "HFC-134a", "R-22" "HCFC-22", "FM-200" "HFC-227ea", a trade name its gas); the allowed set is every name `find_refrigerant` gives, tested by `kind_ok` (`refrigerant_allowed`, one test instead of a list of 5,000 blend names): a gas it does not know is kept as printed with `value_not_in_allowed_values` and holds the document. Amounts as the rules store a mass (`quantity_as_refrigerant`: lb and kg kept, oz becomes lb and g becomes kg with `unit_converted`; hours, each and volumes refused); the asked units are lb, kg, oz, g for the added, recovered and full-charge fields (`quantity_units`). A line that is a total (in the gas or the equipment column) or names no gas and is labour, parts, travel, fees, tax or the like is dropped and counted (`total_row`, `non_refrigerant_line`); a record with no amount of gas added or recovered is dropped (`record_without_quantity`). The printed service type is read as the rules classify it (`classify_service`: service, installation, disposal) and dropped as `service_type_not_recognised` when they would not classify it, never kept as printed. The technician is a person's name, so it is never asked (`private`); the rules' own reading of it stays untouched. The rules' deliberate holds stay: a document whose rules notes say gas was only recovered, recovery was billed, or the invoice is a supplier's purchase holds the AI's read (`rule_holds`), and every rules halt stays (`reopens_halts=False`). The contradictions that hold a document are kind, a gas outside the allowed set, a different gas from the rules' and a different equipment id on a matched record. A fictional test set for `ai_first_compare` is built by `python -m backend.tools.accuracy.refrigerant_set DIR`; its key rows are one service line each (`service_date`, `equipment_id`, `refrigerant_type`, `refrigerant_added`, `refrigerant_recovered`, `unit`), scored by the gas as the rules name it and the amounts as the rules store them. New `TypeSpec` options this adds, all defaulting to the old behaviour: `quantity_fields`, `measures`, `quantity_units`, `kind_ok`, `field_readers`, `private`, `fuel_word`, `meter_word`, `rule_holds`.
  **Thermal** (`thermal`, `THERMAL_SPEC`, the spec of `CT-S2-THERMAL`: purchased steam, hot water and chilled water): `opt_in`, switched on only by `AI_FIRST_TYPES=thermal` (`CT-S2-THERMAL` alone switches nothing on). Kinds `thermal_bill`, `other`; no gate (the type has one spec). One record per billing period of one kind of energy per site (`merge=False`: a bill of steam and chilled water for one period is two records, each with its own `energy_type`; a multi-site bill one per site or meter); `energy_type` is read for each record (`FROM_RECORD`, so it is asked, not derived) through `thermal_energy_of` (the rules' cues: "district heating" and "heating hot water" are `hot_water`, "district cooling" `chilled_water`; text that names two kinds or none is kept as printed, flagged `value_not_in_allowed_values`, and holds the document, never a guess). Quantities as the rules store them (`quantity_as_thermal`, the policy of `ThermalExtractor._to_mmbtu`): therms, Dth, kBtu, GJ, MWh, kWh and ton-hours become MMBtu with `unit_converted`; steam billed by weight (lb, Mlb) is kept as printed (`lb`, `klb`) because its energy needs the steam's heat content, which a reviewer gives. A weight is steam only and ton-hours are cooling only: a record typed as another kind refuses them. The asked units are MMBtu, therm, Dth, kBtu, GJ, MWh, kWh, ton-hr, Mlb, lb (`quantity_units`; the catalog lists fewer, and `_allowed_unit` now also accepts a listed unit written another way, such as "Mlb" for the canonical `klb`). A figure printed beside the billed usage as an equivalent in another unit (steam in Mlb with its therms equivalent) is the same usage: the prompt asks for the billed unit, once. A line the AI reads that is demand (per hour), condensate returned or a credit (the rules' own `_NOT_CONSUMPTION_RE`) or a total is dropped and counted (`not_consumption`, `total_row`). The stationary reader holds a steam bill that shows a therms equivalent (it is no natural gas); so that the AI never reads one as natural gas, `is_gas_bill` is false for a document the rules read no fuel from that names purchased steam, district heat or cooling and never names natural gas. Every halt of the thermal rules stays (`reopens_halts=False`: the thermal extractor marks none reopenable). The contradictions that hold a document are kind, a kind of energy outside the three, a different kind of energy from the rules', and a different facility or meter on a matched record.
  The fields asked, their labels, units and value types are the catalog's extraction targets for the type, not the
  spec. Also: tests that run the type through `AiFirstExtraction.run` with a fake AI (agree, disagree, AI only, rules
  only, a contradiction, a halted document, a resume), and a golden prompt/schema entry in
  `backend/tests/services/fixtures/ai_first_prompts_golden.json` (`test_ai_first_type_specs.py`).
- **What is asked.** Fields whose document-level candidate is empty (`normalized_value` and
  `raw_value` null), each as an enum value with its label and allowed units, plus the known-gap
  fields of the type (extraction-config rows with `ai_only: true`: `heat_content`
  (fuel and mobile fuel; the fuel type's rule extractor also reads a printed one, BE-15f), `meter_number`, `vehicle_type`, `model_year`, `on_or_non_road`, `distance`; optional, not consumed by the
  calculation, never planned for the rule extractors: `get_targets_for_canonical_type` leaves
  them out unless `include_ai_only=True`). When a call is made anyway, the rule-read
  document-level fields are included as read-only cross-checks. Candidates of a layout
  extractor's records: a document with exactly one record is filled inside that record (the new
  candidate takes its `record_index`); a document with several records (a bundle, a log, a fuel
  card) is filled record by record by `ai_record_fill` (see **Records** below). No record is ever created. Nothing is asked when
  nothing is missing and the type has no known-gap field. With AI on, every document of a type
  with a known-gap field (fuel, mobile fuel, electricity, thermal) is read in full, up to the
  window limit.
- **Verify.** `ai_locator.locate` (quote on the cited parser line, value printed in the quote as
  a whole token), the value must be a bare number for numeric fields, and the unit must be in
  the field's allowed list (for `activity_unit`, the value is the unit). Dropped and counted by
  reason: `empty_value`, `unknown_line`, `quote_not_on_document`, `ambiguous_quote`,
  `value_not_in_quote`, `invalid_value`, `unit_not_allowed`, `number_not_as_printed`.
- **Numbers are read from the page, not from the AI's answer** (`printed_numbers`). The stored
  number (and `raw_value`) is the token printed on the quoted line (for a sheet, its cell) that
  equals the AI's value. When the line prints the same digits as a different number (printed
  "88,0", AI "880"), the value is dropped (`number_not_as_printed`). A comma that could mean two
  things is not read (`invalid_value`): "0,500", "1234,567", "1,20", "12,34". The document's
  convention is decided conservatively, because a wrong switch turns "1,204" into 1.204:
  - A document counts as decimal-comma only with at least 2 unambiguous decimal-comma numbers
    ("88,0", "1.234,56") and no unambiguous US-format number ("1,234.56", "12,345.6"). Its
    ambiguous commas are then read as decimals.
  - A document with no decimal-comma number reads "1,204" and "12,345.6" as thousands, as before.
  - Any other document is unsettled (a single decimal-comma number, or mixed evidence). There,
    "1,204" and "1.234" are not read either: they are dropped and left for a person.

  When the AI read values, the extraction result carries `number_convention`
  (`{convention, decimal_comma_numbers, decimal_point_numbers}`), so a reviewer can see how the
  document's numbers were read.
- **Records** (`ai_record_fill`, MVP-238). For a file with several records, each record's own
  empty fields are asked from that record's own rows only. Own rows are the lines the extractor
  cited for that record alone. On a page, they also include the lines between them, but never a
  header line, a repeated header or a line placed on another record. Lines several records cite
  are shown as header rows, for context only. A record's placement fields (facility, address,
  period and transaction dates) are never asked. Up to 20 records go in one call, keyed `R<n>`.
  A value is dropped for any of these reasons: it is for a record not asked about
  (`unknown_record`) or a field not asked for that record (`field_not_asked`); its quote is not
  on that record's rows (`quote_not_in_record`); or two different values were read for one
  field of one record (`record_conflict`). In the last case both values are dropped: a record
  cannot hold two candidates for one field the way a document can, and the system does not pick
  one. A kept value fills the record's empty candidate in place, with the same id, record index
  and record key, flagged `ai_suggested`. A value the extractor read is never asked about or
  changed. The spend limit and the deadline are checked before every call. When the read stops,
  `ai_read_in_part` names the records not read ("records 41–50").
- **Merge.** A verified value fills the empty candidate (same `candidate_id`; raw, normalized,
  unit; `source_reference` is the parser's reference of the quoted line; `confidence` =
  min(0.6, the line's parser confidence); flags: `field_not_found` removed, `ai_suggested`
  added). A known-gap field is added as a new candidate. The same field at the same parser
  reference counts once (windows overlap); the same value twice counts once; two different
  values for one field are two candidates (`...::ai2`) flagged `ai_conflict`. A rule-extracted
  value is never changed: when Claude read a different value there, the candidate gets the flag
  `ai_disagrees` and `ai_alternative {value, unit, source_reference}`.
- **The calculation never reads a suggestion.** `reviewed_evidence.group_reviewed_records` hides
  the value and unit of an `ai_suggested` candidate that has no accepted or edited decision, so
  neither the recalculation, the evidence tree nor the Coverage page can read it until a
  reviewer accepts or corrects it (an accept records the candidate's value as the reviewed
  value, as for any value).
- **Time.** Queued mode: windows as above, none starts after 80% of `S1_READER_MAX_RUN_SECONDS`.
  Inline mode: at most `AI_INLINE_MAX_WINDOWS` (2) windows, none after `AI_INLINE_BUDGET_SECONDS`
  (60 s). In both, a window starts only if one call's worst case (`REQUEST_TIMEOUT_S` x
  (`MAX_RETRIES` + 1) = 180 s) still ends before `S1_READER_MAX_RUN_SECONDS`; otherwise
  `ai_time_budget`. A reader run that overruns is killed and retried, and the retry reads (and
  pays for) the windows again; accepted for now.
- **Conflicts and the calculation.** When several candidates share a field (`ai_conflict`), the
  one with an accepted or edited decision counts, so a rejected sibling never hides an accepted
  value; two accepted with different values leave the field unreviewed.
- **Workpaper.** The "Reviewed values" sheet labels an unreviewed Claude reading "Suggested by
  Claude (not reviewed)"; the Evidence sheet's "Values extracted" leaves them out and, when Claude
  read anything, shows them in a "Suggested by Claude" column.
- **Gate, ledger, warnings.** As routing: `AI_SUGGESTIONS_ENABLED`, a client, `cap_reached`
  (checked before each window against the month's spend plus what this run has spent). One
  `ai_usage` row per call, feature `extraction`, no user; a call that raises has no row. Any
  failure is the warning `ai_unavailable` and the run goes on. A summary warning carries counts
  only: `ai_extraction: ai_suggested n, ai_disagrees n, ai_conflict n, dropped n (reason n, ...),
  cost $x, windows k of m`. Logs carry ids, counts, cost and duration, never text. AI off: the
  pipeline output is byte-identical.

### The agreement check (a second, independent reading)

`services/ai_value_check.py`, off by default (`AI_AGREEMENT_CHECK_ENABLED`, needs `AI_SUGGESTIONS_ENABLED`; not in the
deploy files). After the rules and the usual read, `AiExtraction.assist(..., check=CheckPlan)` reads the document once
more, independently (the independent path of the accuracy test, asking the rules' fields only, no saved progress, no
cache) and `ai_value_check` compares its candidates with the rules' own, by candidate id, with production's
normalisation (`ai_extraction.same_value`, `fuel_units` and refrigerant mass conversions, ISO days, whole-token name
prefixes; a masked number or a date with no year is silent). Each value the rules read gets `ai_check` on its item
(`agree | disagree | ai_silent | not_checked`, in its own key, never in `validation_flags`) and the result gets
`ai_check_summary`. `disagree` raises the existing `ai_disagrees` flag and `ai_alternative`; nothing else is flagged and no
value, record or id is changed. Limits: `AI_AGREEMENT_CHECK_MAX_CALLS` calls per document (default 10; a log is sampled
evenly), and a stop at `AI_AGREEMENT_CHECK_CAP_FRACTION` (0.8) of `AI_MONTHLY_CAP_USD`: the unread values are `not_checked`.
**A stopped or failed check adds no warning, so it never makes a document partly read.** A re-read starts from a fresh
result and re-runs the check. Surfaces and the contract: `docs/api-contracts/ai-agreement.md`.

### Where Sustentra's AI may fill a field the rules left empty (per type)

`reference-data/extraction-config/ai_fill_policy.json` (loader `reference/ai_fill_policy_loader.py`, rule
`services/ai_fill_policy.py`) says, per document type and shape, which fields Sustentra's AI may fill when the rules
left them empty. Its `source` note says where the table comes from (AI-T1 run 8 Dec 2026, 72 fictional documents). A
malformed file (a missing `source`, an unknown family, a type that is not in the extraction config, a field in two
families) fails at startup with a plain error. Global, no per-client customisation, no migration.

| Type | One record | Several records |
|---|---|---|
| `CT-S2-ELEC`, `CT-S2-THERMAL` | any targeted field | any targeted field (a utility bundle counts as bills) |
| `CT-S1-FUELQTY` | any targeted field | header fields only (a generator or fuel log) |
| `CT-S1-MOBFUEL`, `CT-S1-REFRSVC` | header fields only | header fields only |

Header fields: supplier (`supplier_name`, `merchant_or_supplier`, `service_provider`), `account_number`, facility
(`facility_name`, `service_address`) and `statement_date`. Row values (quantity, unit, fuel, dates of a row, vehicle,
refrigerant amounts, the AI-only fields) are never filled on a log. Shape comes from the read: more than one record
means several.

- **A type that is not in the table keeps today's behaviour** (any field may be filled), and is logged once per run
  (`ai fill policy: type ... is not in the table`) so it can be added.
- A field the rule refuses is not asked, so it also saves the call: a log whose only blanks are row values makes none.
- **A re-read keeps offering what a person accepted.** A field whose latest decision (retractions applied) is an
  accept or an edit of a value Sustentra's AI suggested may be asked again (matched by record key, else record number),
  so the same value comes back and the accept still applies. If the decisions cannot be read, nothing is narrowed.
- A suggestion is pending until a person accepts it, so no calculated number moves (tests recalculate with and without
  the rule and compare). The accuracy harness (`independent` reads) is not narrowed.

### How the key reaches the api container (staging)

1. The key lives only in SSM Parameter Store as the SecureString `/staging/anthropic_api_key`.
   It is created by hand, not in Terraform, so it never enters Terraform state.
2. On every deploy, `deploy/deploy.sh` (`write_app_env`) reads it with `get_optional_param`
   and appends `ANTHROPIC_API_KEY=...` to `/opt/sustentra/app.env` (mode 0600). When the
   parameter does not exist, as on prod, nothing is written and the deploy carries on. Any
   other SSM error fails the deploy. The value is never echoed or logged.
3. `deploy/docker-compose.prod.yml` gives `app.env` to the api container only (`env_file`);
   the web container never sees the key.
4. `Settings.anthropic_api_key` holds it as a `SecretStr`. The adapter keeps the SDK's
   logger at INFO, because at DEBUG the SDK logs whole request bodies.

The optional String parameters `/<env>/ai_suggestions_enabled`, `/<env>/ai_provider`,
`/<env>/ai_model`, `/<env>/ai_bedrock_model_id`, `/<env>/ai_monthly_cap_usd`, `/<env>/s1_ai_routing_shadow`, `/<env>/s1_split_mixed_pdfs`, `/<env>/ai_max_usd_per_document` and `/<env>/ai_max_parts_per_document` are written to `app.env` the same way,
when they exist.

### Runbook

- **Put or rotate the key.** Paste it at a prompt so it stays out of shell history, then
  redeploy staging (`app.env` is refreshed only on deploy: re-run the deploy workflow):

  ```bash
  read -rs KEY && aws ssm put-parameter --region us-east-1 --overwrite \
    --name /staging/anthropic_api_key --type SecureString --value "$KEY"; unset KEY
  ```

- **Switch the feature on or off.** `aws ssm put-parameter --region us-east-1 --overwrite
  --name /staging/ai_suggestions_enabled --type String --value true` (or `false`), then redeploy.
- **Check.** On the host, in `/opt/sustentra`: `docker compose -f docker-compose.prod.yml
  --env-file .env exec api python -m backend.app.cli show-settings` shows
  `"anthropic_api_key": "**********"` when the key is set.
- **Remove the key.** `aws ssm delete-parameter --region us-east-1 --name
  /staging/anthropic_api_key`, then redeploy. Revoke it in the Anthropic Console too.
- **Bedrock instead.** Not yet tried live. The adapter uses the Bedrock Mantle endpoint
  (`bedrock-mantle.<region>.api.aws`, SigV4 service `bedrock-mantle`), which takes model ids
  like `anthropic.claude-sonnet-5-5` (no cross-region `us.` profile) and is authorized by
  `bedrock-mantle:CreateInference`, granted to the app-host role in `infra/iam_app_host.tf`
  (resource `*` until the model-ARN format is documented). See
  [Claude in Amazon Bedrock](https://platform.claude.com/docs/en/build-with-claude/claude-in-amazon-bedrock).
  No server-side refusal fallback on Bedrock.
  1. **First use (once per account).** An admin sends one message to the chosen Claude model
     in the Bedrock console playground in us-east-1. Anthropic models ask for a one-time
     use-case form on first invoke; the old model-access page is retired.
  2. **Apply the IAM change.** Run the terraform-apply workflow for staging.
  3. **Switch.** `aws ssm put-parameter --region us-east-1 --overwrite --name
     /staging/ai_provider --type String --value bedrock`; optionally set
     `/staging/ai_model` and `/staging/ai_bedrock_model_id`; then redeploy.
  4. **Smoke check.** On the host, in `/opt/sustentra`, one real call (a few tokens):

     ```bash
     docker compose -f docker-compose.prod.yml --env-file .env exec api python -c "
     from pydantic import BaseModel
     from backend.app.adapters.llm.factory import get_llm
     class Pong(BaseModel):
         word: str
     c = get_llm()
     r = c.structured(system='Reply with JSON.', content='Set word to pong.', output_type=Pong, max_tokens=200)
     print(c.provider, c.model, r.outcome, r.output, r.cost_microusd)"
     ```

     Expect `bedrock ... ok word='pong'`. `AccessDeniedException` means step 1 or 2 is missing.
- Prod has no AI parameters, so AI stays off there.
