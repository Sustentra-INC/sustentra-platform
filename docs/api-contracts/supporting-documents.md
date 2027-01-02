# Supporting documents

The Evidence tree, documents, upload and reading, value review (accept, edit, reject, accept all), placements, each category's Unassigned folder and Block 1 folders. All routes are `[live on staging]` unless a tag says otherwise. Request-reply files that are saved or replaced into this tree are in [requests.md](requests.md).

Conventions on this page:

- Paths start with `/api/v1`. `{engagement_id}` is a UUID; `{document_id}` looks like `document::<engagement_id>::<12 hex>`, `{evidence_id}` like `evidence::<engagement_id>::<12 hex>`. Ids are opaque: do not parse them.
- **Reads** (`GET`) work for org_admin, org_member (if assigned to the engagement) and provider_admin. **Writes** work for org_admin and org_member; provider_admin gets `403 {"detail": "Forbidden"}`. Uploads and Evidence actions on an archived engagement answer `409` (sentence `Engagement is archived.`, or the code `engagement_archived` on the coded routes); value review decisions (`PUT /evidence/{evidence_id}/fields/{field_name}/review`) and re-reads (`POST /documents/{id}/processing-runs`, `POST /documents/{id}/pipeline/process`) answer `409 {"detail": "Engagement is archived."}` too (5 Dec). Disable those controls in the UI for an archived engagement. Engagement member changes and portal uploads are not covered yet.
- Error `detail` is a **sentence** unless a code is shown. A few Evidence actions answer `detail` as an object `{"code", "message"}` (marked below). See the [README](README.md#error-shapes).
- A document, evidence id or run of another org answers `404`. For an org_member not assigned to the engagement every id on this page answers `404` too.
- `GET /api/v1/engagements/{engagement_id}/documents` and `GET .../processing-runs` do **not** 404 for an unknown or other-org engagement when the caller is an org_admin: they answer `200` with an empty list. Open the engagement first (`GET /api/v1/engagements/{engagement_id}`), which does 404.

---

## Documents and upload

### POST /api/v1/engagements/{engagement_id}/documents/upload  `[live on staging]`

Upload one file and register it as a document.

- Who: org_admin, org_member. Engagement must be active.
- Body: `multipart/form-data` (the only JSON-less write; the `Content-Type` header with boundary must be set by the browser, so do not set it by hand with `fetch`).

| Field | Type | Notes |
|---|---|---|
| `file` | file | required. Name required. At most 25 MB (see [README](README.md#file-uploads)) |
| `document_role` | string | default `source_evidence` |
| `evidence_id` | string | optional. Attaches to **existing** evidence of this engagement (a second file for it); omit for a new document |
| `document_type` | string | optional |
| `batch_id` | string | optional. From `POST .../document-batches` |
| `client_upload_id` | UUID | optional but **send it**: one random UUID per file, reused on every retry of that file. A retry then returns the document already stored instead of a second copy |
| `uploaded_by` | string | ignored (the uploader is the signed-in user) |

- Response `200`: the document, and, when the server queues reads, the queued run:

```json
{
  "document_id": "document::7c3f0000-0000-4000-8000-000000000010::a1b2c3d4e5f6",
  "engagement_id": "7c3f0000-0000-4000-8000-000000000010",
  "evidence_id": "evidence::7c3f0000-0000-4000-8000-000000000010::0f9e8d7c6b5a",
  "file_name": "modesto_gas_aug_2025.pdf",
  "mime_type": "application/pdf",
  "storage_uri": "…",
  "document_role": "source_evidence",
  "document_type": null,
  "uploaded_by": "jane@acme.com",
  "uploaded_at": "2026-11-29T10:00:00+00:00",
  "processing_status": "queued",
  "org_id": "9a770000-0000-4000-8000-000000000002",
  "batch_id": null,
  "client_upload_id": "6c1f0000-0000-4000-8000-000000000003",
  "processing_run": { "run_id": "…", "status": "queued", "attempt": 0 }
}
```

`processing_status` is one of `not_started`, `queued`, `in_progress`, `completed`, `failed`. `processing_run` (same shape as `GET /processing-runs/{run_id}`) is present only when the server queued the first read. If it is absent, the read has not been asked for: call `POST /api/v1/documents/{document_id}/processing-runs`. Handle both.

| Status | `detail` | When |
|---|---|---|
| 400 | `Uploaded file name is required.` | no file name |
| 404 | `Evidence not found.` | `evidence_id` unknown, another org's or another engagement's |
| 404 | `Batch not found.` | bad `batch_id` |
| 409 | `Engagement is archived.` | |
| 413 | `File is too large. The maximum upload size is 25 MB.` | file or whole body over the limit |
| 415 | `<file name> can't be read here. Upload a PDF, Word (.doc or .docx), Excel (.xls or .xlsx), CSV or text file, an email (.eml or .msg), or a scan or photo (PNG, JPG, TIFF or HEIC).` | type no reader opens |
| 422 | `client_upload_id must be a UUID.` | |
| 400 | sentence | the upload service refused the input |

`file_name` is the name the client gave: letters, digits and marks of any script, `.`, `_` and `-`; any other run of characters is one `_`, folders are removed and invisible formatting characters dropped (PRO-136).

- Side effects: file stored, document row created, first read queued (when queued mode); audit `document_uploaded` and `document_read_requested` `[live on staging]` (until then none).
- Idempotency: **idempotent with `client_upload_id`** (same id returns the same document with `200`, also while the first attempt is still storing). Without it every call is a new document. Never retry an upload without the id.
- UI notes: Supporting documents upload area. For many files, make a batch first (below), upload each with the same `batch_id` and its own `client_upload_id`, then poll the batch.

### POST /api/v1/engagements/{engagement_id}/document-batches  `[live on staging]`

- Who: writers. Body (optional): `{ "label": "Nov bills" }` (max 200).
- Response `201`: `{ "batch_id": "…", "engagement_id": "…", "label": "Nov bills", "created_at": "2026-11-29T10:00:00+00:00" }`
- Errors: `404`, `409 Engagement is archived.`

### GET /api/v1/engagements/{engagement_id}/document-batches/{batch_id}  `[live on staging]`

Progress of the files uploaded together. Poll every 2-3 seconds until `complete` is true.

- Who: readers. Response `200`:

```json
{
  "batch_id": "…", "engagement_id": "…", "label": "Nov bills", "created_at": "…",
  "items": [
    {
      "document_id": "document::…", "file_name": "bill.pdf", "status": "reading",
      "chunks": { "total": 5, "completed": 2, "failed": 0, "failed_pages": [] },
      "canonical_type_id": null, "halt_code": null, "halt_reason": null, "records_found": 0
    }
  ],
  "totals": { "queued": 0, "reading": 1, "done": 3, "partial": 0, "failed": 0, "not_started": 0 },
  "complete": false
}
```

Item `status`: `queued`, `reading`, `done`, `partial` (read, but some pages failed or nothing to review), `failed`, `not_started` (no read was ever asked for: `halt_reason` says "Reading hasn't started for this file. Open it to start reading."). `chunks` is `null` unless a large PDF was read in parts. `halt_reason` is a sentence for the user. `canonical_type_id` is the detected type (null until read).

- Errors: `404 Batch not found.` (unknown, other org, other engagement).

### GET /api/v1/engagements/{engagement_id}/documents  `[live on staging]`

- Who: readers. Response `200`: `{ "engagement_id": "…", "items": [ <document, as above without processing_run> ] }`, all the engagement's documents the caller can see.
- **`uploaded_by_name` (additive, R-6).** Every item (and `GET /documents/{id}` and `GET /evidence/{evidence_id}/documents`) also has `uploaded_by_name`: the uploader's display name (full name, else first and last name), or `null` when unknown (no such user in the document's organization, or no name on file). `uploaded_by` is the uploader's sign-in email and is unchanged. Show the name and fall back to `uploaded_by`. Read within the caller's own access (RLS): a name never comes from another organization.
- **`withdrawn` and `set_aside` (additive, DA-5).** Every item also has `withdrawn` (boolean: a reviewer withdrew the document) and `set_aside` (`null`, or why the reviewers' decisions leave the document out of the Evidence tree and its counts: `"withdrawn"`, `"duplicate"` or `"superseded"`). `withdrawn` is `true` exactly when `set_aside` is `"withdrawn"`. A list that counts documents (Dashboard intake) leaves out every item whose `set_aside` is not `null`. The state comes from the same decisions as `set_aside` in `GET .../evidence-tree`, so the two always agree; a decision for a document that is not in the list is ignored. A document a reviewer marked superseded by hand (`superseded_by` on its own decision) is set aside too (`"superseded"`) once DA-8 lands. `GET /documents/{id}` and `GET /evidence/{id}/documents` do not carry the two fields.

- **Exact copies: `duplicate_of`, `content_sha256`, `exact_duplicate_of` (additive, B6, 9 Dec 2026).** A file whose bytes are identical to a document already in the **same engagement** (the same batch or an earlier one, whatever the file name) is stored and listed, but it is an exact copy and counts in nothing. On such an item `set_aside` is `"duplicate"` and `duplicate_of` is `{ "document_id": "…", "file_name": "…", "exact": true }`, the original. Show it struck through like any set-aside document, with the sentence "Exact copy of <file_name>" and a link to the original. `duplicate_of` is absent on every other item. The first file stored is always the original, also when identical files are uploaded at the same moment; it is never set aside by this. Identical files in another engagement or another organization are independent (each is an original). Every item uploaded since this change also has `content_sha256` (hex SHA-256 of the bytes) and `exact_duplicate_of` (the original's `document_id`, `null` for an original); documents uploaded before it have both `null`. Nothing is deleted and no re-upload is blocked: the upload route answers `200` as always, with the new document (its `set_aside` is only read by `GET .../documents` and the Evidence tree). A reviewer restores an exact copy by saving, in the copy's document decision, a relationship `{ "kind": "not_duplicate", "otherDocumentId": "<original>" }` (see the document decision routes); the item then has `set_aside: null` and no `duplicate_of`. The automatic set-aside is in the activity log as `document_exact_copy_set_aside`.
- **`parent_document_id` and `parent_pages` (additive, DB-10; absent on every other document).** A document made from one part of a PDF that held several document types (`S1_SPLIT_MIXED_PDFS` on): `parent_document_id` is the file it came from and `parent_pages` is `{ "from": 3, "to": 5 }` (1-based, inclusive pages of that file). Its file name is `<original name>_pages_3-5.pdf` (`_page_6.pdf` for one page). Show it as "from <parent file name>, pages 3-5". The parent stays on record, halted with `split_into_documents`, and counts nothing: only the parts' values count. If the parent is ever removed, the part keeps the id and the lookup of the parent answers 404 (show the part's own name). A part is never split again. **Set aside with the file:** when the file is withdrawn, a duplicate or superseded (by a corrected file), its parts get the same `set_aside` value and are out of the tree and the totals, and they return when the file is reinstated; a part's own withdraw, duplicate or supersede still works on its own. The UI needs no new call: set the file aside as before and the parts follow (show them struck through with the file). The file's record has `split_parts` (the number of parts) once split. The part is a normal upload in every other way: same engagement and batch, read on its own, its own type, its own Evidence row; its audit event is `document_uploaded` with `via: "split"`, the parent id and pages, and no signed-in person (it shows as automatic).
- **A part of a table file (additive, MVP-440; always on, not behind `S1_SPLIT_MIXED_PDFS`).** A spreadsheet, CSV/TSV file or Word table that holds two kinds of evidence (electricity and gas or fuel, side by side or one under the other) is cut into one document per kind, each typed and read on its own. The part has `parent_document_id` = the file, **`parent_pages: null`** (no pages) and `parent_attachment_key` = **`table:<type id>`** (for example `table:CT-S2-ELEC`; one part per kind per file, the store refuses a second). Its file name is **`<original name without extension>_part_<n>.xlsx`** and says no kind (the kind is the part's own type, `detected_type`). Show it as **"from <parent file name>, <type name>"** (the type name from the part's type, never its id). The file itself is halted with `split_into_documents`, counts nothing, and its `halt_reason` is its own sentence ("This file holds 2 kinds of evidence, each added as a document of its own and read on its own: ..."). A part holds only that kind's columns or rows, with the period written as start and end and the facility only where a column named it; a total, a non-usage column and a GHG summary are in no part. A part is made only when its type's reader reads exactly what it was cut for; otherwise the file is read whole as before. A part is never split again; an e-mail's attachment may itself be split. If a part cannot be made, every part is **retired** and the file is read whole; a part of a kind the file no longer holds is retired too: a retired part is stored and listed as an exact copy of its file (`set_aside: "duplicate"`, `exact_duplicate_of` = the file, `split_retired: true`, key `retired:...`), counts in nothing, and should show struck through. **A retired part cannot be restored:** a `not_duplicate` relationship on it is ignored, so it stays `set_aside: "duplicate"` whatever the reviewer saves, and it stays aside when its file is withdrawn; hide "Count this file anyway" on a row with `split_retired: true`. Set-aside and withdraw of the file reach its parts as for PDF parts. Audit event `document_uploaded` with `via: "table_split"`. The frontend does not read `parent_document_id` yet (see the handoff note).
- **`halted`, `halt_code`, `halt_reason` (additive).** Every item (and `GET /documents/{id}`) says whether the document's latest read stopped with nothing to review: `halted` (boolean), `halt_code` (`null`, or one of the 9 codes `ocr_required`, `unsupported_document`, `no_extraction_targets`, `password_protected`, `unreadable_document`, `scan_limit_reached`, `scan_limit_unchecked`, `document_too_long`, `split_into_documents`) and `halt_reason` (the plain sentence for the code, e.g. "Photo or scan: its text is read once OCR is switched on. Ask for a text PDF meanwhile." or "No values could be read from this document type yet."; never the pipeline's own text). `processing_status` is **not** changed by it (a scanned PDF or a typeless document still ends `completed`, an OCR-needing photo still `failed`): **treat `halted: true` as blocked / needs attention whatever the status says**, and count by `halted` as well as `processing_status`. A document being read right now (`queued`, `in_progress`) is `halted: false`. `no_extraction_targets` is a document whose type is known but has no field list yet. `split_into_documents` (DB-10, only with `S1_SPLIT_MIXED_PDFS` on) is a PDF that held several document types: each part was added as a document of its own (see `parent_document_id`) and this file counts nothing; its `halt_reason` is its own sentence, e.g. "This file holds 3 documents, each added on its own: pages 1-2 (...), pages 3-5 (...), page 6 (...)." (the frontend shows it as written). **`not_evidence` (additive, boolean, always present next to them).** `true` when the read halted (`halt_code: "unsupported_document"`, the sentence unchanged) because the pipeline recognised the document as not evidence: a note from a person, an index or cover sheet, or a water or sewer bill (not a contract: it waits for a type). It has no values and no type. Such a document is not waiting for a type: the Evidence tree files it under *Unassigned supporting evidence* (`supporting.unassigned`) with `"not_evidence"` in the row's `flags`, and `detected_type` is `null`; a reviewer who sets its type re-reads it as that type. Every other halt, and every document that did not halt, says `false`. **`read_outcome` (additive, always present next to them): the one status-independent answer.** `halted` for every halted read, whatever the file kind (a scanned PDF needing OCR, a photo needing OCR, an unrecognised type, a password), else `read` (status `completed`), `failed` (a real failure: the reader broke, the file is gone), `reading` (`in_progress`, `waiting_on_chunks`, and a `queued` run whose `ai_read.state` is `reading`: a long document's run is queued again between reader passes, partway through being read), `queued` (`queued` with no saved AI read progress, or progress that is `complete` or `stopped`) or `not_started`; `null` for a status this list does not know. No new value: `reading` was already in the list. The scanned PDF and the photo with the same OCR halt now say the same: `halted: true`, `halt_code: "ocr_required"`, `read_outcome: "halted"`. Only `processing_status` still differs between them (`completed` vs `failed`), because the Dashboard counts by it today; **switch to `read_outcome` (or `halted`) when the frontend is ready, then `processing_status` can be unified.** Not set on `POST .../documents/upload` (a new document has not been read); the same three fields are on the run, the Evidence tree rows and `GET .../document-batches/{id}` items (there as `halt_code` and `halt_reason`).

### GET /api/v1/engagements/{engagement_id}/documents/review-state  `[merging: perf]`

- Who: readers; the same engagement access as `GET .../documents` (a user outside the engagement gets `404`, a client user gets `404 {"detail": "not_found"}`).
- Response `200`: `{ "engagement_id": "…", "items": [ { "document_id", "evidence_id", "latest_run", "extraction_result", "reviews" } ] }`, one item for each document `GET .../documents` lists for the caller.
- Each item holds exactly what the three per-document reads answer, built by the same code: `latest_run` is the body of `GET /pipeline/evidence/{evidence_id}/latest-run`, `extraction_result` the body of `GET /documents/{id}/extraction-result/latest`, `reviews` the body of `GET /documents/{id}/reviews`. Where those answer `404` (no run, no read yet), `latest_run` and `extraction_result` are `null` (status `200`; nothing to ask again). `reviews` is `[]` when there are none. Every decision carries `reviewer_initials` (Engagement setup's initials for `reviewer_id`, else worked from the e-mail; null with no reviewer, or for an old decision stored under an id).
- **Cap:** an engagement with more than 2,000 documents (that the caller can see) gets `413 {"detail": "This engagement has more than 2,000 documents: the review state is not served for it."}`. Responses are gzip/zstd compressed by Caddy (`encode zstd gzip` in `deploy/Caddyfile`), not by the API.
- Reads each store once for the engagement, so its cost does not grow with a request per document (300 documents: one request).
- Debo: use it for the list; open a document with the three per-document reads as today.

### GET /api/v1/documents/{document_id}  `[live on staging]`

- Who: readers. Response `200`: one document (same fields as above; a part split off a mixed PDF also has `parent_document_id` and `parent_pages`, DB-10), plus `type_confirmation` (`{canonical_type_id, confirmed_by, confirmed_at}`) only when a person confirmed the document's current type after the AI double-check disagreed (DB-5; absent otherwise and while the double-check switch is off; not on the list routes). Errors: `404 Document not found.`

### GET /api/v1/evidence/{evidence_id}/documents  `[live on staging]`

- Who: readers. Response `200`: `{ "evidence_id": "…", "items": [ <document> ] }`.

### GET /api/v1/documents/{document_id}/download  `[live on staging]`

The original file as an attachment (locked-down headers, `Cache-Control: private, no-store`). Errors: `404 Document not found.`, `404 Stored document file is missing.` Side effects: audit `document_downloaded` `[live on staging]`. UI notes: "Download original".

### GET /api/v1/documents/{document_id}/preview  `[live on staging]`

The file inline, for an `<iframe>`/`<img>`: PDF and PNG/JPEG images only (a TIFF or HEIC is download-only: show it page by page, below). Errors: `404`, `415 Preview is not available for this file type.`

### GET /api/v1/documents/{document_id}/pages  `[live on staging]`

How many pages the source pane can show: `{ "pages": 12, "kind": "pdf" }` (`kind` is `pdf` or `image`; at most 500 pages). A multi-page TIFF reports one page per frame; a HEIC photo is one page. Errors: `404`, `415 Pages are not available for this file type.`, `422 This PDF could not be opened.`, `422 This image could not be opened.` (a damaged TIFF or HEIC)

### GET /api/v1/documents/{document_id}/pages/{page}/image  `[live on staging]`

One page as a PNG (about 144 dpi), or the image itself for page 1 (a PNG or JPEG). A TIFF frame or a HEIC photo is returned as a JPEG (at most 2,500 px on its long side), turned upright. `page` is 1-based. Errors: `404 Page not found.`, `404 Document not found.`, `422 This PDF page could not be rendered.` (also a TIFF frame that cannot be decoded), `422 This image could not be opened.`

### GET /api/v1/documents/{document_id}/content  `[live on staging]`

Content of a spreadsheet, CSV, Word (`.doc` or `.docx`), text or email file, for files that have no page to outline a value on. Response `200`:

```json
{ "kind": "sheets", "sheets": [ { "name": "Sheet1", "columns": 4, "rows": [ { "number": 2, "cells": ["Jan", "1200", "gal", ""] } ] } ], "truncated": false }
```

or `{ "kind": "lines", "lines": ["…"], "truncated": false }` for Word, text and email. `truncated: true` means it was cut. Errors: `415` (a PDF or image: use pages), `422` (cannot be opened or is too large to draw), `404`.

**Open a workbook at a cell (BE-11d, additive).** Optional query `sheet` (the sheet name, matched exactly: case, spaces, quotes and unicode all count) and `cell` (A1 notation, `B12` or `$B$12`, any case, within Excel's limits: columns `A` to `XFD`, rows 1 to 1,048,576). Without both, the response is exactly as above. With them, Excel (`.xlsx`, `.xls`) files only, the response is that one sheet and a bounded window of it: at most 201 rows (100 above the cell, then the following ones; the top of the sheet when the cell is near it) and 60 columns around the cell. Rows hold only non-empty cells, but the target row is always present. `sheet` alone returns the top of that sheet, with no `focus`.

```json
{ "kind": "sheets", "truncated": true,
  "sheets": [ { "name": "Fuel log", "columns": 3, "first_column": 0, "first_row": 3400, "last_row": 3600,
                "rows": [ { "number": 3500, "cells": ["row 3500", null, "35000"] } ] } ],
  "focus": { "sheet": "Fuel log", "row": 3500, "column": 2, "cell": "C3500", "value": "35000" } }
```

- `focus.row` is the workbook's own 1-based row; `focus.column` is 0-based (`C` is 2); `focus.value` is the text of the value the reader holds in that cell (`null` for a blank cell inside the sheet; cached value for a formula, long text cut at 500 characters).
- `cells[i]` in a row is column `first_column + i` (in the windowed response `first_column` is `0` unless the cell is beyond column 60: then the window starts 30 columns before it). Use `first_row` / `last_row` to know what was returned.
- `truncated` is `true` when rows above or below the window exist. A workbook sheet that declares no dimension (some writers leave it out) is read from the top, up to 50,000 rows past the window, so `truncated` and the used range come from its data; a sheet longer than that is `truncated: true`.
- Same access as the plain call (the caller's engagement and org, never a client) and the same workbook safety limits. Nothing else changes for callers that send neither parameter.

Extra errors (all `{"detail": "<code>"}`):

| Status | `detail` | When |
|---|---|---|
| `404` | `sheet_not_found` | no sheet has exactly that name (also an empty or over-255-character name) |
| `422` | `invalid_cell` | `cell` is not A1 notation, or outside Excel's limits (checked before the sheet is looked up) |
| `422` | `cell_not_found` | a valid cell outside the sheet's used range (as declared, or, with no declared dimension, as read from its data): beyond its last row or last used column. A blank cell inside the used range is not this: it answers 200 with `focus.value: null` |
| `422` | `sheet_required` | `cell` without `sheet` |
| `422` | `focus_not_supported` | the file is a CSV, Word, text or email file |
| `415` / `422` | (text) | a PDF or image, or a workbook that cannot be opened safely: unchanged |

### GET /api/v1/documents/{document_id}/rendered  `[merging: B-9]`

A **Word (`.docx`) or email (`.eml`)** file in its original layout (headings, lists, tables, bold and italic, links, the file's own images), as sanitized HTML, with a map from the line references values carry to the elements. Same guard and scope as `/content` (`s1_reader`; another org's document is `404`). `Cache-Control: private, no-store`; the server keeps a small cache keyed by the stored file, so repeat views are cheap. Response `200`:

```json
{ "kind": "html", "format": "docx", "html": "<h1 data-b=\"0\">Gas bill</h1><p data-b=\"1\">Total 42 therms</p>…",
  "blocks": 9, "lines": 7, "truncated": false,
  "line_map": [ { "line": 1, "block": null, "reason": "header_or_footer" },
                { "line": 3, "block": 1, "start": 0, "end": 15 } ] }
```

- `html` is a fragment. **Do not insert it with plain `innerHTML`: show it in a sandboxed iframe (`<iframe sandbox srcdoc="…">` with no `allow-scripts`, and open links in a new tab) or under a strict CSP (`script-src 'none'`).** The server sanitizes it as defence in depth ( no scripts, styles, forms, frames, remote images or fetches; links are `http`, `https` or `mailto` only and carry `rel="noopener noreferrer"`; an image is shown only when the file itself carries it, as a `data:` PNG, JPEG or GIF of at most 1 MB). The page's own CSS styles it; fonts, colours and sizes from the file are not kept. Open links in a new tab.
- `format`: `docx` or `eml`. For an email: its headers, then the message (the sender's HTML when it had one, else its text line by line), then the names of its attachments, then each forwarded message the same way.
- **Line map.** `lines` is the number of lines in `GET /documents/{id}/content` (`lines[n-1]`; a value's line reference or `parser_block_ids` position `n` is the same `n`). Every element that holds a line of text carries `data-b="<k>"` (0-based, document order). `line_map` has one entry per line: `{line, block, start, end}` means line `n` sits in the element `[data-b="k"]`, at characters `start` to `end` of that element's `textContent` (UTF-16 units, as `String.length` counts). A table row is one line (its cells joined) and one block, covering the whole row. Several lines in one element (a paragraph with line breaks) share a `block` with consecutive ranges. A line with no place has `"block": null` and `reason`: `header_or_footer` (a Word header or footer: in the lines view, not in the layout) or `not_found` (a converter reshaped the text; show it in the lines view). Whitespace is ignored when matching, so a range may include spaces the line did not have.
- `truncated`: the lines list of `/content` was cut (same as there); the HTML is never cut.
- Errors: `404` (not found or another org's), `415` (not a Word or email file: use `/content` or the pages), `422` (the file cannot be opened, is a zip bomb, has a DOCTYPE in any part, has an entry name that is not a plain relative path (a `.` or `..` segment, a backslash, a leading `/`), holds more than 4 MB of XML or 150,000 XML elements unpacked, has more than 50,000 tags or is nested more than 200 levels deep, or is too large to draw: more than 100,000 blocks or 4,000,000 characters of HTML; use `/content`). `.doc`, `.msg`, `.txt`, spreadsheets, PDFs and images are `415` here.
- Frontend after: show the rendered view for `.docx` and `.eml` (a toggle with the lines view); to outline a value, find `[data-b="k"]` and wrap characters `start..end` of its text.
- **New dependencies:** `mammoth` (Word to HTML) and `nh3` (HTML sanitizer, Rust, prebuilt wheels), pinned in `backend/requirements.txt`.

### POST /api/v1/engagements/{engagement_id}/documents  `[live on staging]`

Registers metadata for a file that is already stored. **Not for the UI** (the upload route does this); listed here for completeness. Body: `file_name`, `mime_type`, `storage_uri`, `document_role` (all required), optional `document_type`, `evidence_id`; `processing_status` and `uploaded_by` are ignored (a new document starts `queued`, the uploader is the signed-in user). `storage_uri` must be a stored file of **this engagement** of the caller's organization (`<org>/<engagement>/...`) that exists; anything else (another engagement's file, another org's, a made-up path) is `404` with `detail` `File not found.` (it was `400` for another org's file).

---

## Reading (processing runs)

A **run** is one read of one document. A document has at most one active run (`queued`, `in_progress`, `waiting_on_chunks`).

Run object (also on the upload response as `processing_run`; field list in `contracts/processing_run.schema.json`):

```json
{
  "run_id": "…", "document_id": "document::…", "engagement_id": "…", "evidence_id": "evidence::…",
  "status": "queued",
  "created_at": "2026-11-29T10:00:00+00:00", "started_at": null, "completed_at": null,
  "pipeline_version": "abc1234", "requested_by": "jane@acme.com",
  "attempt": 0, "max_attempts": 3,
  "canonical_type_id_override": null, "pipeline_run_id": null,
  "error_code": null, "error": null,
  "halted": false, "halt_code": null, "halt_reason": null,
  "chunks": { "total": 5, "completed": 2, "failed": 0, "failed_pages": [] }
}
```

`status`: `queued`, `in_progress`, `waiting_on_chunks`, `completed`, `failed`. `chunks` appears only for a large PDF read in page chunks. `error` is a plain sentence for the user when `failed`.

**`halted`, `halt_code`, `halt_reason` (additive).** A read that stopped with nothing to review (a scan needing OCR, an unrecognised type, a type with no field list yet, a password) says `halted: true`, the `halt_code` (the 8 codes listed under the documents list) and the plain sentence `halt_reason` to show ("Needs attention"). `status`, `error_code` and `error` are unchanged: a scanned PDF run is `completed`, a photo needing OCR is still `failed` with `error_code: "ocr_required"` (they differ only by file kind; `read_outcome` says `halted` for both and is the field to count by, see the documents list). Queued and running runs say `halted: false`. The reason is also on `GET /pipeline/runs/{id}` as `halt_reason: {code, message}` (unchanged).

**`ai_read` (additive, RD-1).** A very long document is read by Sustentra's AI in parts across several reader passes, and nothing already read is read or paid for again. A run, and the document it reads (`GET /documents/{id}`, the document lists), carry `ai_read` once Sustentra's AI has started reading it; it is absent for a document whose reads kept no progress (older reads, a short document read inline, AI off). Between passes the run is `queued` again (it does not use up an attempt), so keep polling. `status` stays `queued` between passes, but `read_outcome` says `reading` while `ai_read.state` is `reading`.

```json
"ai_read": {
  "state": "reading", "parts_done": 12, "parts_total": 40,
  "stop_reason": null, "stop_reason_text": null,
  "features": [
    {"feature": "routing", "state": "complete", "parts_done": 3, "parts_total": 3, "stop_reason": null, "stop_reason_text": null},
    {"feature": "extraction", "state": "reading", "parts_done": 12, "parts_total": 40, "stop_reason": null, "stop_reason_text": null}
  ]
}
```

`state`: `reading` while passes continue, `complete` when every part is read, `stopped` when it ended early. `stop_reason` (only when `stopped`): `limit` (the monthly limit on Sustentra's AI), `failed` (Sustentra's AI could not be reached or gave no usable answer), `passes` (too many passes) or `ended` (the run ended first); `stop_reason_text` is a plain sentence to show. "Read in part" is shown only for `stopped`; while `reading`, show "Reading, 12 of 40 parts". The inline read-now route (`POST /documents/{document_id}/pipeline/process`) is for local tools and tests: it keeps no `ai_read` progress, and if the document has an active run (including one queued between reader passes) it takes that run over and reads it again within the request budget, ending as "Read in part". The UI must use `processing-runs`. Values read in later passes are suggestions like any other; an accepted value is never changed by them.

**Files with several records (DB-7, additive).** A log, a bundle of bills or a fuel-card statement is read by Sustentra's AI record by record, and that read now carries `ai_read` too: each call is a part (`parts_total` is the number of calls), so a long log that runs out of time says `reading` and the next pass goes on, with nothing asked or paid twice. A record whose own rows run past 40 lines is read in overlapping windows to its last line (never cut). Fields only Sustentra's AI reads (for example `vehicle_type`) can now appear on a record as a new candidate with `validation_flags: ["ai_suggested"]`, the record's `record_index` and `record_key`, and `confidence` at most 0.6; a person still accepts each one. No new field or enum value.

### POST /api/v1/documents/{document_id}/processing-runs  `[live on staging]`

Ask for the document to be read, or read again as another type.

- Who: writers.
- Body (optional; all fields optional): `{ "canonical_type_id_override": "CT-…" | null, "include_optional": true, "include_deprecated": false }`
- Response: the run object. `202` when queued (or when an active run is returned); `200` with the finished run when the server reads inline.
- Errors:

| Status | `detail` | When |
|---|---|---|
| 400 | `Stored document file is missing.` | |
| 404 | `Document not found.` | |
| 409 | `This document is still being read. Choose its type again once reading finishes.` | an active run reads it differently (a different type) |

- Side effects: run queued; audit `document_read_requested` `[live on staging]`.
- Idempotency: asking again while a run is active returns that run (`202`). Safe to repeat.
- UI notes: "Read again" and "Choose type".

### GET /api/v1/processing-runs/{run_id}  `[live on staging]`

- Who: readers. Response `200`: the run object. Errors: `404 Processing run not found.`

### GET /api/v1/engagements/{engagement_id}/processing-runs  `[live on staging]`

Each document's latest run. The one call the workspace polls while reads are in flight.

- Who: readers. Response `200`: `{ "engagement_id": "…", "items": [ <run> ] }`.

### POST /api/v1/documents/{document_id}/pipeline/process  `[live on staging]`

Reads now and answers with the pipeline's result (always inline). Kept for local tools; **prefer `processing-runs`**. Body: `{ "canonical_type_id_override": null, "include_optional": true, "include_deprecated": false, "persist_run": true }`. Errors: `400`, `404 Document not found.`, `409` (still being read), `422` (the document could not be read: sentence for the user), `500`.

A large workbook read in part `[merging: RD-2]`: an `.xlsx` past the reader's caps (300,000 filled cells, 3,000,000 table cells counted up to each row's last filled cell, 20,000,000 slots of the padded table, 20,000,000 characters of cell text) is read up to the cap. Its `parser_output` then has `"status": "partial"` and three additive keys, present only on such a read:

```json
{ "partial": true,
  "read_counts": { "sheets": 1, "rows": 25000, "cells": 300000 },
  "skipped_counts": { "sheets": 0, "rows": 125001, "cells": 1500012 } }
```

`cells` are filled cells, `rows` the rows holding at least one, `sheets` the sheets holding at least one (`skipped_counts.sheets` counts sheets none of whose cells was read). `skipped_counts` is `null` when the rest could not be counted (a damaged part, or more than 10,000,000 cells to count). The run's `status` is `partial` (never `completed`) and its `warnings` carry the existing "Read in part" note: `"ai_read_in_part: Read in part: 1,500,012 filled cells (125,001 rows) not read because the workbook is too large to read whole."` (without counts, as for an `.xls` past its own caps, the note says where reading stopped: `"ai_read_in_part: Read in part: the rows after row 50,000 of sheet 'Meter reads' not read because the workbook is too large to read whole."`, or "the rest of sheet 'X' and the sheets after it", or "the sheets after the first 100"). The same warning and `partial` status reach `processing-runs` through the stored pipeline run. A workbook under the caps reads exactly as before.

### GET /api/v1/documents/{document_id}/extraction-result/latest  `[live on staging]`

The values found in the document's latest read.

- Who: readers. Response `200`:

```json
{
  "evidence_id": "evidence::…",
  "document_id": "document::…",
  "pipeline_run_id": "…",
  "canonical_type_id": "CT-S1-STATIONARY",
  "status": "completed",
  "candidate_count": 14,
  "items": [
    {
      "candidate_id": "candidate::evidence::…::document::…::activity_quantity",
      "evidence_id": "evidence::…", "document_id": "document::…",
      "field_name": "activity_quantity", "display_label": "Fuel quantity",
      "raw_value": "1,200 gal", "normalized_value": 1200, "unit": "gal",
      "confidence": 0.93,
      "source_reference": { "source_reference_id": "…", "document_id": "…", "page_number": 2, "sheet_name": null, "cell_or_range": null, "text_snippet": "Usage 1,200 gal", "bounding_box": null, "parser_block_ids": [], "record_key": null },
      "validation_flags": [],
      "record_key": "r1", "record_index": 0
    }
  ],
  "created_at": "2026-11-29T10:01:00+00:00"
}
```

Item fields are defined in `contracts/extraction_candidate.schema.json`. Optional extras on an item: `outside_record` (`"no_place"` or `"taken_out"`: the document's record leaves the value out, so no count holds it), `ai_alternative`, `carried_from` (`{scope: "document" | "sheet", label: "From the document header" | "From the sheet header" | "From the header of sheet <name>" (read on another sheet than the record's), page_number, sheet_name, cell_or_range}`: on a record of a file with several records, a facility, address, supplier, account, meter or single fuel the file printed once in its header or a sheet's title rows and the record does not print itself; the item's `source_reference` is the header's own page, cell or box, so "Show in document" opens the header; it is not accepted by this and waits for a person like any value), `header_alternative` (`{value, unit, source_reference}`, with the flag `differs_from_header`: the record printed its own value and the header another; the record's value is kept and the flag blocks bulk accept), `empty_reason` (`"not_printed"`: no label or column for this facility, address, account or meter anywhere in the file; `"not_read"`: a label is printed and no value was read), `review_reread_changed: true` (an earlier decision no longer applies after a re-read: show "Review it again"). `validation_flags` is an open list of strings (for example `possible_double_count`: another sheet of the workbook may repeat this line, bulk accept skips it; `facility_from_tab_name`: the facility is only the sheet's tab name; `fuel_type_differs_from_line` (B-11, not an item flag: accept all adds it to `skipped[].warning_codes` for a `fuel_type` value naming another fuel than the single-fuel line a person placed its record on; `include_flagged` never lifts it; suggested label "Fuel type differs from the line: check which is right"); `ai_suggested`, `ai_disagrees`, `ai_conflict`, `estimated_read`, `unit_converted`; `type_unconfirmed`: Sustentra's AI double-check read another document type than the rules did, so a person confirms the type first (`POST .../type-confirmation`); not informational, bulk accept skips it and `include_flagged: true` never lifts it (only `POST .../type-confirmation` clears it); suggested label "Type to check: confirm the type before accepting"); show unknown flags as plain text, do not fail. `facility_suggestion` is added at the top level when Sustentra's AI suggests a facility for a bill that names none: `{facility_id, quote, page_number, source, ...}` (a suggestion, not a placement).

Item fields are defined in `contracts/extraction_candidate.schema.json`. **E7 (R40):** a natural gas bill that prints the same usage twice, a volume and energy ("1,000 CCF", "Billed therms: 1,037"), carries two more values on its record: `alternate_quantity` (the second quantity, normalised like `activity_quantity`, so 1,037 therms is `103.7` `MMBtu`) and `quantity_basis` (`primary` or `alternate`: which counts by default, the unit the bill bills in, else the one read first; flag `two_quantities`). A person chooses by accepting (keeps the default) or editing `quantity_basis` to the other value; with no decision the line's company unit decides (settings `company_units`, else the unit of the located workbook), else the default. Only one counts: the record's `activity_quantity` and `alternate_quantity` swap with it, and the counting one must be accepted. A converted `alternate_quantity` is served with `printed_unit`, the unit word the bill prints for it (`"Therms"` beside `raw_value` `"1,037"`); absent when the quantity was not converted or the text it was read from names no unit that gives the figure. Optional extras on an item: `ai_alternative`, `carried_from` (`{scope: "document" | "sheet", label: "From the document header" | "From the sheet header" | "From the header of sheet <name>" (read on another sheet than the record's), page_number, sheet_name, cell_or_range}`: on a record of a file with several records, a facility, address, supplier, account, meter or single fuel the file printed once in its header or a sheet's title rows and the record does not print itself; the item's `source_reference` is the header's own page, cell or box, so "Show in document" opens the header; it is not accepted by this and waits for a person like any value), `header_alternative` (`{value, unit, source_reference}`, with the flag `differs_from_header`: the record printed its own value and the header another; the record's value is kept and the flag blocks bulk accept), `empty_reason` (`"not_printed"`: no label or column for this facility, address, account or meter anywhere in the file; `"not_read"`: a label is printed and no value was read), `review_reread_changed: true` (an earlier decision no longer applies after a re-read: show "Review it again"). `validation_flags` is an open list of strings (for example `possible_double_count`: another sheet of the workbook may repeat this line, bulk accept skips it; `facility_from_tab_name`: the facility is only the sheet's tab name; `ai_suggested`, `ai_disagrees`, `ai_conflict`, `estimated_read`, `unit_converted`; `type_unconfirmed`: Sustentra's AI double-check read another document type than the rules did, so a person confirms the type first (`POST .../type-confirmation`); not informational, bulk accept skips it and `include_flagged: true` never lifts it (only `POST .../type-confirmation` clears it); suggested label "Type to check: confirm the type before accepting"); show unknown flags as plain text, do not fail. `facility_suggestion` is added at the top level when Sustentra's AI suggests a facility for a bill that names none: `{facility_id, quote, page_number, source, ...}` (a suggestion, not a placement).

- Errors: `404 Document not found.`, `404 Extraction result not found.` (no read has completed).

<!-- field-lists:start -->
**Document types read by field list.** `items[].field_name` is one of the fields below for a document of that type (`canonical_type_id`). A type not listed here and not one of the seven that always had a list (stationary fuel, mobile fuel, purchased electricity, steam/heat/cooling, refrigerant service, workbook, methodology statement) has no list: no value is read and `halt_reason` says so. Every value of these types is reviewed like any other (accept, edit, reject); none feeds a calculation yet. A field marked (AI) is only read by Sustentra's AI and is absent when it did not find it. The units a `quantity` may carry (`expected_units`) are in the seed rows of `reference-data/extraction-config/extraction_config_seed.json`. Claire's source for each field is in `docs/document-type-fields.md`.

- `CT-S2-EAC` Energy attribute certificate: `instrument_id`, `instrument_registry_ref`, `instrument_type`, `instrument_quantity`, `conveyed_emission_rate`, `instrument_vintage`, `generation_period_start`, `generation_period_end`, `sourcing_market`, `generation_technology`, `generating_facility`, `replacement_instrument_ref` (AI)
- `CT-S2-PPA` Power purchase agreement: `instrument_id`, `instrument_registry_ref`, `instrument_type`, `instrument_quantity`, `sourcing_market`
- `CT-S2-SUPPFACTOR` Supplier-specific emission rate: `instrument_id`, `instrument_registry_ref`, `instrument_type`, `conveyed_emission_rate`, `supplier_factor_delivered_basis` (AI), `supplier_factor_offsets_excluded` (AI)
- `CT-S2-COC` Chain-of-custody attestation: `retirement_status`, `retirement_date`, `retired_on_behalf_of`, `exclusive_claim_attested` (AI), `assurance_reference`
- `CT-S2-SELFGEN` Self-generation certificate sale: `selfgen_attributes_sold` (AI), `selfgen_consumed_quantity`, `attributes_sold_quantity`, `attribute_sale_ref`
- `CT-S1-TRANSACT` Mobile transport activity record: `vehicle_or_equipment_id`, `distance_traveled`, `odometer_start`, `odometer_end`, `operating_hours`, `activity_period_start`, `activity_period_end`, `horsepower_hours` (AI), `ton_miles` (AI), `fuel_consumption_rate`, `idling_duration`, `idling_fuel_rate` (AI), `idling_fuel_quantity` (AI)
- `CT-S1-MOBASSET` Owned or controlled mobile asset register: `vehicle_or_equipment_id`, `facility_name` (AI), `vehicle_type` (AI), `model_year`, `fuel_type` (AI), `location` (AI), `operating_status` (AI), `fleet_group` (AI), `mobile_source_class` (AI), `fuel_economy_value`, `fuel_economy_source` (AI)
- `CT-S1-FGASINV` Fluorinated gas equipment inventory: `equipment_id`, `facility_name` (AI), `equipment_type` (AI), `gas_type` (AI), `nameplate_capacity`, `location` (AI), `installation_date`, `retirement_date`, `operating_status` (AI), `equipment_count`, `total_charge_capacity`, `fixed_or_portable` (AI), `new_equipment_charge` (AI), `time_in_service_years` (AI), `disposed_equipment_capacity` (AI), `new_equipment_capacity` (AI), `retrofit_to_gas_capacity` (AI), `retiring_equipment_capacity` (AI), `retrofit_away_capacity` (AI)
- `CT-S1-ELECSF6` Electrical equipment SF6 record: `equipment_id`, `equipment_type`, `location`, `sf6_nameplate_capacity`, `operating_status`, `event_date`, `sf6_added`, `sf6_removed`, `sf6_recovered`
- `CT-S1-EQUIPLEAK` Equipment leak inspection or repair record: `component_id`, `equipment_id`, `gas_stream` (AI), `inspection_date`, `leak_detection_method` (AI), `measured_leak_rate`, `repair_date`, `repair_status` (AI)
- `CT-S1-GASFUG` Gas transport, storage or processing fugitives record: `equipment_id`, `equipment_type` (AI), `location` (AI), `gas_stream` (AI), `operating_status` (AI)
- `CT-GHG-FACSRCLIST` Facility and site inventory: `equipment_id`, `facility_name` (AI), `equipment_type` (AI), `source_name` (AI), `fuel_type` (AI), `rated_capacity`, `location` (AI), `operating_status` (AI)
- `CT-S1-EFREF` Emission factor selection record: `emission_factor_co2`, `emission_factor_ch4`, `emission_factor_n2o`, `ef_source`, `ef_vintage`, `factor_vehicle_type`, `factor_model_year`, `factor_equipment_type`, `factor_fuel_type`, `assembly_loss_factor`, `annual_leak_rate`, `disposal_remaining_pct`, `recovery_efficiency`, `fixed_system_emission_factor`, `portable_system_emission_factor`
- `CT-S1-FUELPROP` Fuel property or analysis record: `hhv_value`, `hhv_source`, `carbon_content_value`, `carbon_content_source`, `sampling_frequency` (AI), `fuel_biogenic_fraction`, `fuel_fossil_fraction`, `biofuel_blend_pct`, `blend_source` (AI), `gas_component` (AI), `mole_fraction` (AI), `molecular_weight` (AI), `carbon_fraction` (AI), `molar_conversion_factor` (AI), `gas_temperature` (AI), `gas_pressure` (AI)
- `CT-S1-DIRMON` Direct emissions monitoring (CEMS) record: `monitor_id`, `equipment_id`, `measurement_timestamp` (AI), `co2_concentration`, `o2_concentration`, `flue_gas_flow_rate`, `operating_time`
- `CT-S1-ONSGEN` On-site generation operations record: `operating_hours`, `hourly_fuel_consumption_rate`
- `CT-S1-MEASCAL` Measurement calibration record: `instrument_id`, `equipment_id`, `certificate_id`, `instrument_type`, `calibration_date`, `calibration_result`, `calibration_status`
- `CT-S1-PROCACT` Process production or activity record: `process_source_id`, `facility_name`, `equipment_id`, `process_type`, `product_or_material`, `expected_gases` (AI), `location`, `operating_status`
<!-- field-lists:end -->

---

## Value review

A **decision** is one reviewer action on one value. Decisions are add-only: the newest for a candidate wins, none is removed.

### PUT /api/v1/evidence/{evidence_id}/fields/{field_name}/review  `[live on staging]`

Accept, edit, reject, or ask for more evidence on one value.

- Who: writers.
- Body:

```json
{
  "candidate": { "...": "the full item from extraction-result items" },
  "decision": "edited",
  "reviewed_value": 1250,
  "reviewed_unit": "gal",
  "reviewer_note": "Bill shows 1,250 on page 2"
}
```

| Field | Rule |
|---|---|
| `candidate` | the whole item exactly as returned. `candidate.evidence_id` must equal the path `evidence_id`, `candidate.field_name` the path `field_name`, and `candidate_id` must start `candidate::<evidence_id>::<document_id>::<field_name>` |
| `decision` | `accepted`, `rejected`, `edited` or `needs_more_evidence` |
| `reviewed_value` | `edited`: required (string, number or bool). `accepted`: omit, or equal to `normalized_value`. `rejected` / `needs_more_evidence`: must be omitted |
| `reviewed_unit` | same rules as `reviewed_value` |
| `reviewer_note` | max 1000 (was 500). **Required for `rejected`** ("Say why", `400`) and for `edited` when it replaces a value the field already has (the reading has a non-blank value, or an accepted or edited decision stands on it; the highlighter's rule; `422 {"detail": "reason_required"}`, E8): a correction says why; filling a field the read left empty keeps it optional; the field `quantity_basis` (the two-quantities switch) never needs one; the extracted value stays on record in `candidate_snapshot`. Trimmed; a note with no visible character (only spaces, zero-width, BOM or direction marks, separators or the Hangul/Mongolian fillers) counts as missing. A control character other than newline and tab (NUL included) in any note is `422 {"detail": "note_invalid"}`, never stored. `accepted` and `needs_more_evidence` take none |
| `reviewer_id`, `reviewed_by`, `approved_value`, `approved_unit` | ignored / legacy aliases. Do not send |

- Response `200` (the saved decision; schema `contracts/review_decision.schema.json`):

```json
{
  "review_decision_id": "review::candidate::…::a1b2c3d4e5f6",
  "candidate_id": "candidate::…", "evidence_id": "evidence::…", "document_id": "document::…",
  "field_name": "activity_quantity",
  "decision": "edited", "reviewed_value": 1250, "reviewed_unit": "gal",
  "reviewer_id": "jane@acme.com", "reviewed_at": "2026-11-29T10:05:00+00:00", "reviewer_note": "Bill shows 1,250 on page 2",
  "candidate_snapshot": { "...": "…" }, "source_reference": { "...": "…" }, "org_id": "9a77…"
}
```

- Errors: `400` sentences (`candidate.evidence_id does not match path evidence_id.`, `candidate.field_name does not match path field_name.`, `candidate_id does not match the evidence, document and field.`, `Say why the value is rejected: a reason is required.`, `Invalid decision '…'. Allowed: [...]`, `accepted decision cannot change the value; use 'edited' instead.`, `edited decision requires a reviewed_value.`, others), `404 Evidence not found.`, `404 Document not found.`, `409 busy_try_again` (code: another save of this document held its lock; nothing saved; retry once after a moment), `422` validation array.
- Side effects: audit `review_value_accepted` / `review_value_edited` / `review_value_rejected` / `review_value_more_evidence_requested` (ids only, never the value).
- Idempotency: each call adds a decision. A double click adds two identical decisions; the newest wins, so it is harmless but noisy: disable the button while sending. On a network failure, reload decisions before retrying.
- UI notes: Document review screen, Accept / Edit / Reject buttons per value.
- `accepted` or `edited` of `activity_quantity`, `alternate_quantity` or `activity_unit` with a unit the calculation can't read (on the three record types; electricity: kWh or MWh only): `422 {"detail": "The calculation can't read this unit. Correct the unit first."}`, nothing saved. `rejected` and `needs_more_evidence` are not checked; accept all leaves such a value, `invalid`.

### GET /api/v1/documents/{document_id}/reviews  `[live on staging]`

Every decision on the document, oldest first. Response `200`: an array of decisions (as above). After a re-read a decision may carry `applies_to_candidate_id`: the candidate it now applies to, or `null` when it applies to no value any more (leave that value unreviewed). Errors: `404`-free (returns `[]` for unknown); the engagement guard answers `404` for non-members.

### GET /api/v1/evidence/{evidence_id}/reviews  `[live on staging]`

All decisions for an evidence id. Array of decisions.

### GET /api/v1/candidates/{candidate_id}/reviews/latest  `[live on staging]`

The newest decision for one value. Errors: `404 No review decision found for candidate.`

### POST /api/v1/documents/{document_id}/added-values  `[live on staging]`

The highlighter. A reviewer selects a figure on the real document (a box on a page picture, a cell, a line) and saves it as the value of a field **the read already has**: fill a "not found" field, or correct a value while showing where it really is. **Phase 1** fills or corrects a candidate the read has. **Phase 2** (below) adds a figure the read missed entirely: a record, or a field of a record, it did not produce.

- Who: writers (`s1_writer`: org_admin, org_member). provider_admin gets `403`.
- It is **an `edited` review decision** on the read's own candidate for (`field_name`, `record_index`), saved by the same service as the review `PUT` (same record, lock and one-transaction audit event). The server takes the candidate from the document's latest read; the client sends none. So it counts exactly as a reviewer correction: it is the reviewer's own accepted value, a later decision on the same value replaces it (a second POST on the same field and record is a later decision, never a second value), and rejecting it with the review `PUT` on its `candidate_id` takes it out of the numbers.
- Body (unknown keys `422`):

```json
{
  "field_name": "activity_quantity",
  "record_index": null,
  "value": "9011.3",
  "unit": "therm",
  "location": { "kind": "page", "page": 1, "region": { "x": 0.12, "y": 0.41, "width": 0.18, "height": 0.02 } },
  "note": "the reason (1 to 1000 characters); required when the highlight replaces a value"
}
```

| Field | Rule |
|---|---|
| `field_name` | a field of the document's type: the read has a candidate for it, or the type's extraction configuration lists it. Also **`alternate_quantity`** (the design's "second activity quantity": the same usage printed a second time, in another unit, E7) on any type that reads `activity_quantity`, checked as a number like the quantity; the read makes it only when it is sure, so the reviewer adds the one it missed. It is kept beside the quantity, never a second record, and the line's company unit decides which of the two counts, exactly as for one the read found. Else `422 field_not_on_type` |
| `record_index` | the `record_index` of the candidate in `extraction-result/latest` (`null` on a single-record document, the same value the item carries); **`"new"`** starts a new record (phase 2); the index a `"new"` answered adds a field to that record. A record that exists nowhere: `404 record_not_found` |
| `value` | string or number, not blank (`422 value_required`). A numeric field takes a finite number (`"9,011.3"` is read as 9011.3 and stored as the number; `"1_000"` is refused, and an integer field takes whole numbers only); a date field the whole text as an ISO date (`2025-01-31`: trailing words are refused). Else `422 value_invalid`. At most 200 characters, no control characters. Never rounded |
| `unit` | optional, at most 40. Send it for a field that was "not found" (the read had no unit); omitted, the read's unit stays |
| `location` | one of the three kinds below, or `null` for a value typed with no place (the "+ Add a value" button). Checked against the stored file |
| `note` | the reason, 1 to 1000 characters after trimming. **Required (`422 reason_required`) when the highlight replaces a value the field already has**: the reading has a value for it, or a reviewer's accepted or edited value already stands on it (a second highlight too; for two readings of a conflict, if either has one). Optional for a value the reading missed (a field with no value, a field a read record lacks, a new record) |

`location`:

| `kind` | For | Fields | Checks |
|---|---|---|---|
| `page` | PDF, image | `page` (from 1), `region` `{x, y, width, height}` as **fractions (0 to 1) of the page image as drawn** | `404 page_not_found` for a page the file does not have (`GET /documents/{id}/pages` says how many). Region: finite numbers, `x, y >= 0`, `width, height > 0`, `x + width <= 1`, `y + height <= 1` (1e-9 over is taken as 1), else `422 location_invalid` |
| `cell` | `.xlsx`, `.xls` (with `sheet`), `.csv` (no `sheet`) | `sheet` (exact name), `cell` (A1: `B12`, `$B$12`, any case) | the codes of `GET /documents/{id}/content?sheet=&cell=`: `404 sheet_not_found`, `422 invalid_cell`, `422 cell_not_found` (outside the used range; for a CSV, outside its rows and columns), `422 sheet_required`. CSV with a `sheet` is `422 location_invalid` |
| `line` | Word, text, email | `line` (from 1: the position in `GET /documents/{id}/content` `lines`) | `422 location_invalid` outside the lines |

A `kind` that does not suit the file (a cell on a PDF, a page on a workbook) is `422 location_invalid`.

- Response `201`: the saved decision, as the review `PUT` answers, with these keys (every decision now carries them, `null` / `false` when it has none):

```json
{
  "review_decision_id": "review::candidate::…::a1b2c3d4e5f6",
  "candidate_id": "candidate::evidence::…::activity_quantity",
  "decision": "edited", "reviewed_value": 9011.3, "reviewed_unit": "therm",
  "reviewed_location": { "kind": "page", "page_number": 1, "bounding_box": { "x": 0.12, "y": 0.41, "width": 0.18, "height": 0.02 } },
  "reviewer_entered": true, "added_by_reviewer": false, "retracts_review_decision_id": null,
  "reviewer_id": "jane@acme.com", "reviewed_at": "…", "reviewer_note": null,
  "candidate_snapshot": { "...": "the read's own candidate" }, "source_reference": { "...": "the read's own, unchanged" }, "org_id": "…"
}
```

`reviewed_location` is in source-reference form: `{kind: "page", page_number, bounding_box: {x, y, width, height}}`, `{kind: "cell", sheet_name, cell_or_range}` (`sheet_name` null for a CSV; the cell is written `B12`, upper case, no `$`) or `{kind: "line", line}`. The page box is the same shape and scale as a read value's `source_reference.bounding_box`, so `BackendPageView` draws it with the code it already has. The read's own `source_reference` on the candidate is **not** changed: draw `reviewed_location` for a value the reviewer placed.
- `reviewer_entered: true` marks a decision made through this route (the only ones DELETE can take back). `added_by_reviewer` is `false` in phase 1 (it will be `true` for phase 2 values the read never had).
- Errors (`{"detail": "<code>"}` unless a sentence is shown): `403 Forbidden`; `404 Document not found.` (also another org's); `409 Engagement is archived.` (sentence, as the review `PUT`); `409 document_processing` (being read); `409 document_set_aside`; `409 reference_document` (the record sits in Block 1, or the value being saved would be filed there); `409 category_locked` (the document is placed in a locked emission category; DELETE refuses too, because a removal moves a number); `409 document_not_read` (no read yet); `409 candidate_unusable`; `409 busy_try_again` (retry once); `404 record_not_found`; `404 page_not_found`; `422 field_not_on_type`, `value_required`, `reason_required`, `value_invalid`, `location_invalid`, `file_unreadable`, or the cell codes above, or a validation array (unknown key, wrong type).
- Side effects: audit `review_value_added` (target: the engagement; ids, `field_name`, `record_index` when set, `has_location`, `page` when a page, `phase: 1`; **never the value, its unit, a cell or its text**), shown in the activity log as "{actor} added {field} on {file} (page {n})". The same transaction as the decision.
- **Numbers:** the value enters the recalculation once saved, like any `edited` decision. Nothing else moves: a second POST on the same value changes the totals by the difference only. No total changes anywhere unless a reviewer calls this route.
- Idempotency: each call adds a decision (newest wins). Disable the button while sending. Never retry automatically except `busy_try_again`.
- A quantity or unit value with a unit the calculation can't read: `422 {"detail": "The calculation can't read this unit. Correct the unit first."}`, as the review `PUT`.

### DELETE /api/v1/documents/{document_id}/added-values/{review_decision_id}  `[live on staging]`

Take back a value a reviewer added. `review_decision_id` is the one POST answered. Writers only; the same refusals as POST (archived, being read, set aside, reference document, locked category).

- Decisions are only ever added, so this adds a **`retracted` decision** (`retracts_review_decision_id` names the added one). The added decision and the retraction then apply to nothing: the value is what it was before the add (an earlier decision on it, such as an accept, applies again; with none it is unreviewed and its read value is back). Both stay in `GET /documents/{id}/reviews`.
- Response `200`: the `retracted` decision (`reviewed_value` null).
- Errors: `404 added_value_not_found` (not a decision of this document that a POST here made: a plain review decision cannot be removed this way, reject it with the review `PUT`), `409 already_removed`, and the POST's refusals. Audit `review_value_removed` (ids and `removed_review_decision_id`, never the value; "{actor} removed an added value for {field} on {file}").
- Remove one of several adds on the same value: that one stops applying and the next latest applies (add 100, add 250, remove the 250: 100 counts).

**Phase 2: a figure the read missed entirely (B-1).** When the read has no candidate for the field and record, the server builds the candidate itself (never one sent by the client): `candidate_id` `candidate::<evidence>::<document>::<field>::added-<12 hex>`, `raw_value: null`, `normalized_value` the value, `validation_flags: ["added_by_reviewer"]`, `source_reference` built from the place (`source_kind: "reviewer_added"`, `page_number` + `bounding_box`, or `sheet_name` + `cell_or_range`, or `line`). The same `edited` decision is saved on it with `added_by_reviewer: true`.

- **Request additions (additive):** `record` (a record's stable identity, below; with `record_index` it is `422 record_conflict`) and `more` (up to 30 other fields of the same record: `{field_name, value, unit?, location?, note?}`). The answer is the first decision with `record_index` (the record's number when the request was answered; two requests at the same moment each report their own record's), `added_record` (its identity, for a record you built) and, when `more` was sent, `decisions` (all of them). A request with one field twice for one record is `422 field_repeated`.
- **`record_index: "new"` makes a new record, with a stable identity.** The identity (`added_record`, `added-<12 hex>`) is made for the record and is on every decision made on its values; it never depends on a position, so two reviewers adding records at the same moment make two records, and a re-read can never move one onto another. **Send a whole record in one request** (first field plus `more`): all its decisions and events commit together. To add to it later send `record: "<added_record>"` (or its current `record_index`, which a re-read can change; the identity cannot).
- **Numbering:** a hand-added record is numbered after the read's records, in the order the records were made (`record_index` in the tree and the schedule; `record_index_now` on `/reviews`). A re-read that finds more records only moves that number. **Group hand-added cards by `added_record`, never by `candidate_snapshot.record_index`** (the snapshot keeps the number it had when it was made).
- **A field a read record lacks** (`record_index` an existing index of the read): the value is added to **that** record (`added_record: null`, the record's own key), not to a new one. After a re-read it stays on the record with the same key identity (the same period), wherever that record is numbered now; if the re-read has no such record it applies to nothing (still listed). A second POST on the same field is a later decision on its candidate (newest wins).
- **Two readings of one field** (an AI conflict) that were both reviewed get the new value on both, so a highlight never reopens a settled conflict (`decisions` lists both). Both carry the same `entered_group`: they are one highlight, so draw **one** card for them (group `live` + `reviewer_entered` decisions by `entered_group`), and **DELETE of either `review_decision_id` takes back every decision of that highlight** (the answer lists them in `decisions`). Other fields sent with `more` are separate highlights and are removed one at a time.
- **It is a record like any the read made.** The tree, the schedule, the recalculation, the export and the counts see it (`reviewed_evidence.items_with_added`), and it counts once saved (an `edited` decision is the reviewer's own accepted value; this holds on a document Sustentra's AI read only in part or whose type is unconfirmed too: those holds are bulk-accept holds and marks, they hold no single reviewer edit). **The data quality checks run on it like on any record**: a hand-added record that repeats a record of the same document gets `Q-004 overlapping_period`, one that repeats a record of another document gets `Q-003 duplicate_counting_risk`, and a month it fills stops being a `Q-001 missing_month`. The checks only flag (as always): both records count until the user marks one a duplicate.
- **Accept / reject it:** `PUT .../review` on its `candidate_id` works. For an `added-` candidate the server uses its stored candidate and ignores the one sent (`404 Added value not found.` for an id that is not one). Rejecting takes it out of the numbers.
- **Remove fully undoes:** the same DELETE, one decision at a time. When every adding of a candidate has been removed, the candidate is gone **with all its decisions, an acceptance included**; the record is gone when none of its candidates is left. Everything stays in the history.
- **Re-reads:** an added value survives a re-read of the same type and stops applying after a read as another type (still listed).
- **On `GET /documents/{id}/reviews`** a live hand-added decision applies to its own candidate: it is **not** marked `applies_to_candidate_id: null` (that stays for a decision that applies to nothing). It carries `added_record` and `record_index_now`.
- Audit `review_value_added` with `phase: 2` and `record_index`.
- Frontend: a record added by hand has no card in `extraction-result/latest`: build it from `GET /documents/{id}/reviews`, decisions with `live: true`, `reviewer_entered: true` and `added_by_reviewer: true`, grouped by `added_record`, `reviewed_location` for the box, `record_index_now` for the number to show.

**What the reviews routes now return (additive).** Every decision from `GET /documents/{id}/reviews`, `GET /evidence/{id}/reviews` and `GET /candidates/{id}/reviews/latest` carries `reviewed_location` (null), `added_by_reviewer` (false), `reviewer_entered` (false) and `retracts_review_decision_id` (null) when it has none, so decisions made before B-1 read the same way. A decision a reviewer removed carries `removed_by_decision_id` (the retraction's id) and, with the retraction itself, `applies_to_candidate_id: null`. **Every decision also carries `live`: true only for the latest decision that applies to its candidate (the same rule `fieldsFromExtraction` uses: latest per candidate, a re-read or a taking back leaves it false). Build "added by hand" cards only from decisions with `live: true` and `reviewer_entered: true`, and draw `reviewed_location` from that decision alone. An earlier add, a value a later edit or rejection replaced, a removed value and the `retracted` marker are `live: false`: draw nothing for them.** On `GET /documents/{id}/reviews` `live` is judged against the document's latest read; on `GET /evidence/{id}/reviews` (no read to judge by) it is the latest decision per candidate that is not taken back. `GET /candidates/{id}/reviews/latest` skips both (what it answers is `live`) (404 when nothing live is left). The review `PUT` refuses `decision: "retracted"` (`400`) and ignores the new keys: a client cannot write them. PRO-124 adds `accept_id` (the Accept of the document's record that wrote the decision, else `null`) and `document_total` (`true` on a value of the document's total: it is on no value of the read, so `live` is `false` and there is no card for it).

### GET /api/v1/engagements/{engagement_id}/documents/{document_id}/accept-all/preview  `[live on staging]`

What accept-all would do now; writes nothing. Its `would_accept` is the number in the "Accept all N" label and the `expected_count` of the POST.

- Who: readers. Query: `include_flagged` (bool, default false), `field_keys` (repeat: `?field_keys=a&field_keys=b`, candidate ids; omit for the whole document).
- Response `200`:

```json
{ "would_accept": 12, "fields": ["candidate::…"], "skipped": [ { "field": "candidate::…", "reason": "flagged" } ], "held": { "flagged": 1 }, "document_id": "document::…" }
```

`skipped[].reason`: `already_decided`, `awaiting_evidence`, `flagged`, `ai_reading` (Sustentra's AI reads are never accepted in bulk), `ai_disagrees` (the rules read a value and Sustentra's AI read a different one: left for a person, **never lifted by `include_flagged`**; the entry also carries `warning_codes: ["ai_disagrees"]` and, when the read kept it, `ai_alternative: { value, unit, source_reference }`, the AI's value to show beside the rules' value), `date_missing` (the value's record has no accepted service period, which includes one only suggested by Sustentra's AI and not yet decided: left for the user, who can accept it one at a time; `include_flagged` lifts it), `empty`, `not_selected`, `reference_document` (only for a value `field_keys` names whose record sits in Block 1), `invalid`, `category_locked`, `partly_read` (C-1: the document's latest read stopped in it and nobody resolved that, see `partial-acceptance` below; never lifted by `include_flagged`), `edit_not_accepted` (the document's record holds a saved edit, anyone's, that gives another value than the document and isn't accepted: nothing of the document is accepted over it, the edit stays, and every value that would have been accepted carries this reason; an edit equal to the document's values holds nothing), `counted_in_total` (PRO-124: a value of a record counted in its document's accepted total, listed only when `field_keys` names it). `held`: the number of values left, by reason (`would_accept` excludes them). The POST returns `held` too. `values`: how many values the document has, counted as the Evidence tree counts them (one per candidate that is a value to review: one that was read or is pending from Sustentra's AI, one with a decision, one the read missed that the reviewer must enter, or a re-read change; any other empty field is nothing, so it is neither accepted nor held). Every one of them is accepted now (`would_accept` / `accepted`), already decided, or in `skipped` with a reason, so `values = would_accept + skipped.length`, leaving out `counted_in_total` entries (while a total is accepted the values counted are the total's own, all `already_decided`; their candidate ids end `::total-<id>`).

- Errors (codes): `404 engagement_not_found`, `404` (sentence `Document not found.`), `409 engagement_archived`, `409 document_set_aside`, `409 reference_document` (a document wholly in Block 1; of a split document the records in Block 1 are no part of `values`, `would_accept`, `skipped` or `held`, and the others are accepted), `409 document_processing` (still being read).

### POST /api/v1/engagements/{engagement_id}/documents/{document_id}/accept-all  `[live on staging]`

Accept every value on the document that has no decision yet. Same as clicking Accept on each.

- Who: writers.
- Body (unknown fields rejected):

```json
{ "include_flagged": false, "field_keys": null, "expected_count": 12 }
```

`include_flagged`: also accept values with a warning. `field_keys`: only these candidate ids (max 20,000), `null` = all. `expected_count`: the preview's `would_accept`; if the document changed and the number is different, nothing is accepted.

- Response `200`: `{ "accepted": 12, "accepted_fields": ["candidate::…"], "skipped": [ { "field": "…", "reason": "…" } ], "held": { "ai_disagrees": 1 }, "document_id": "document::…" }`. A value held as `ai_disagrees` is decided one by one: a single Accept (the rules' value) or an Edit (the AI's value, or another) still works exactly as before. The audit summary gains the count `held_ai_disagrees` (a number, never a value).
- Errors (codes): the preview's, plus `503 runs_unavailable` (C-1: the document's latest read could not be looked up, so nothing is accepted; retry), `409 {"detail": "count_changed", "current_count": 9}` (re-preview and ask the user again), `409 busy_try_again`. Another org's document: `404 Document not found.`
- Side effects: one decision and audit event per value (as a single Accept) plus `review_values_bulk_accepted` (counts only). All in one transaction.
- Idempotency: a second submit accepts 0 (`accepted: 0`). Safe to repeat.
- UI notes: "Accept all N" button on the document review screen. Always pass `expected_count`.

### POST /api/v1/engagements/{engagement_id}/documents/{document_id}/partial-acceptance  `[merging: C-1]`

A person marks a partly read document "reviewed as is" (C-1). A document is partly read when its latest read stopped in it (`partly_read: true` on the document). Until each such document is resolved, accept all skips its values (`partly_read`), the totals that hold its accepted values read `incomplete: true`, and the workpaper export and the verification sign-off are refused (`409 partly_read_documents`). It is resolved by a full re-read, by withdrawing the document, or by this route. The mark belongs to the read that stopped (its pipeline run): a re-read that stops again needs its own. Nothing here changes a number.

- Who: writers (`s1_writer`); provider admins get `403`. Body (unknown fields rejected): `{ "note": "the missing pages are an appendix" }`. The note is required (trimmed and whitespace collapsed; 1 to 1,000 characters).
- Response `200`: `{ "document_id", "pipeline_run_id", "partly_read": true, "partly_read_resolved": { "by", "at", "note" } }`.
- Errors (codes in `detail`): `404 engagement_not_found` (another org's too), `404` (sentence `Document not found.`), `409 engagement_archived`, `409 not_partly_read` (the latest read did not stop in the document: reload), `409 too_many_saved_changes`, `422` (missing, blank or too long note; unknown fields).
- Idempotency: a second mark of the same read is `200`, changes nothing and writes no second audit event.
- Side effects: the mark `{pipeline_run_id, by, user_id, at, note}` is saved on the document's decision (`partialAccepted`); one audit event `document_partial_accepted` (target: the engagement; metadata `{document_id, pipeline_run_id, note}`), shown in the activity log as "Partly read document accepted as is". The signed-off verification becomes stale (documents changed).
- UI notes: show a "Read in part" chip with `partly_read_reason` while `partly_read` is true and `partly_read_resolved` is null; its action asks for the note. Show "Accepted as read by <by>, <at>" once resolved.

### Document record: one record per document, one Accept (PRO-101, fields by category PRO-103)

The Record and Reference information boxes of document review (Claire's "Document review" sheet, rows 11-29; the fields of each category from its "Fields by emission category" table, rows 42-49). The record is built on the document's read and its review decisions; what the reviewer changes in the boxes is the draft kept on the document's saved decision (`documentRecord`, which `PUT …/workpaper-items/document/{key}` never overwrites) until Accept. Accept writes the same review decisions a field-by-field accept writes (`accepted`, or `edited` where the reviewer changed the value; a field the read has no candidate for gets one the server builds), so every number is what field-by-field accepting gave. The record is the read's first record (`record_index`) of the document.

Record shape (GET answer `record`, and the PUT body; unknown fields rejected):

```json
{
  "fuel": "natural_gas",
  "date_kind": "period",
  "period_start": "2025-01-01", "period_end": "2025-01-31", "date": null,
  "fuel_location": null,
  "period_location": { "kind": "page", "page": 1, "region": { "x": 0.1, "y": 0.2, "width": 0.3, "height": 0.05 } },
  "date_location": null,
  "quantity": {
    "number": 100, "unit": "MMBtu",
    "number_location": { "kind": "page", "page": 1, "region": { "x": 0.1, "y": 0.3, "width": 0.1, "height": 0.02 } },
    "unit_location": { "kind": "page", "page": 1, "region": { "x": 0.25, "y": 0.3, "width": 0.08, "height": 0.02 } }
  },
  "quantity_second": { "number": 1037, "unit": "therms", "number_location": null, "unit_location": null },
  "other_values": [
    { "id": "other-heat_content", "type": "heat_content", "label": "Heat content (HHV)", "number": 1.026, "unit": "MMBtu/Mcf", "value": null,
      "number_location": null, "unit_location": null, "location": null },
    { "id": "v-1a2b3c4d", "type": "other_value_unit", "label": "Peak demand", "number": 12, "unit": "kW", "value": null,
      "number_location": null, "unit_location": null, "location": null },
    { "id": "v-5e6f7a8b", "type": "other_value", "label": "Rate class", "number": null, "unit": null, "value": "GS-2",
      "number_location": null, "unit_location": null, "location": { "kind": "line", "line": 7 } }
  ],
  "description": null,
  "reference": [ { "id": "ref-facility_name", "label": "Facility or site name", "value": "Kent Cannery", "location": null } ]
}
```

- **Highlight locations (PRO-102; Claire's "Document review" sheet, rows 31-39).** Each value can carry the place on the document the reviewer highlighted for it, in the shapes of the highlighter (`POST /documents/{id}/added-values`): a PDF or image `{ "kind": "page", "page": 1, "region": { x, y, width, height } }` (fractions of the page), an Excel or CSV `{ "kind": "cell", "sheet": "Bill" | null, "cell": "B4" }`, a Word, text or email `{ "kind": "line", "line": 7 }`. Slots: `fuel_location`; `period_location` (the period's start and end share it; `null` when `date_kind` is `date`) or `date_location` (`null` when `period`); a pair's `number_location` and `unit_location` on `quantity`, `quantity_second` and the other values that have a unit (heat content, carbon content, distance, Other (value + unit)), each its own; `location` on an other value that holds one value (vehicle type, model year, Other (value)); `location` on each reference pair. Each is `null` when none was given (a value highlighted by the read has none here: the page shows the read's own highlight). The PUT keeps what is sent: sending a location replaces the one held (the old highlight is gone), sending `null` clears it, and sending the value changed with its location unchanged keeps the highlight. Every location is checked against the stored file as the highlighter checks one (below). A record saved before PRO-102 reads with every slot `null`.

- **Units as typed (PRO-131).** A quantity unit counts by what it names ("Therms", "THERM", "CCF", "cu ft", "kwh"). A decision saved with another spelling than the canonical unit has `unit_by_name: true`. Decisions without it were made before and still choose between a bill's two quantities as they did.
- **A bill with two quantities (PRO-131).** `quantity` holds the one that counts and `quantity_second` the other: by a person's choice (`quantity_basis`), else the reader's default and the line's company unit, as the recalculation decides it. While no Accept stands, it is the one that will count once the record is accepted, so what `quantity` shows before Accept is what counts after it. The top-level `second_in_main` is `true` when `quantity` holds the read's `alternate_quantity` (and `activity_unit` then belongs to `quantity_second`). The `PUT` sends the record back as it was served, with `second_in_main` as the answer had it (absent: `false`); when it no longer matches, the save is refused (409 `record_out_of_date`), so a number never lands on the other quantity. While a quantity of the saved record has no number or unit that can be compared (half typed), the two stay in the boxes they were typed in. If Accept would then exchange them, it answers 409 `record_out_of_date` and accepts nothing; the next `GET` shows them that way. The page turns the boxes it holds (and its Undo steps) to each new answer.  the server keeps each value on its own read field, so an edit of `quantity` changes what counts. `version` changes when the two change places; `record_out_of_date` `fields` and `missing` name the boxes as served.
- **One record per document (PRO-124).** Where the read found several records for one place and one fuel (two meters, a 12-month sheet), the record holds their total: `quantity` (and `quantity_second` and distance) summed, the period from the earliest start to the latest end. Nothing is converted or assumed: records with different units leave the quantity empty, and a record with no figure leaves the number empty, for the reviewer. Of a bill's two quantities the one that counts is added; a record whose quantity that counts was rejected is not (one whose first quantity was rejected and second accepted counts by its second). A heat content, vehicle type or model year shows only where every record holds the same one. Every different Reference value is kept (`ref-<field>`, then `ref-<field>-r2`, …). A document whose records are on two or more facilities or fuels (so several calculation lines) is never added up: the record is the first record's own values, and the others keep theirs. A fuel the tables do not name, or a site Setup does not know, is still another fuel or site. A record on a facility is never added to one that is on none, nor a record with a fuel to one that has none; records that are all on no facility are.
  - **Which records count.** Accept saves the total as decisions of its own (`document_total: true`, candidate ids ending `::total-<accept id>`), never on a value the read made. While the total stands it is the document's one record everywhere (recalculation, Evidence tree and its counts, schedule, accept-all, workpaper, request files) and the read's records do not count. The data quality checks and the months of the schedule still read the records the total counts, so every warning there was before Accept is there after it, under the same id: a statement printed twice, overlapping periods, a missing month, a file uploaded twice, usage outside the reporting period, a statement total that differs, a revised bill. Dates, a fuel or a place the reviewer corrected on the total hold for its records. Undo accept takes the total back and leaves the read's records exactly as they were: a meter accepted on its own before counts again, the others wait.
  - **A record turned down.** A record whose quantity that counts was rejected is not in the total. While its second quantity (or its distance) is not rejected too, the record stays beside the total as a record of its own: it is not in `counted_in_total`, its values with no decision are counted as to review, Accept all offers them and they can be decided. Rejecting that quantity leaves the total as it is. Accepting it makes it the record's quantity that counts, so the total stops counting and the record is accepted again with it. (Accept all also accepts `quantity_basis`, the document's own word on which quantity counts: the rejected one then stays the one that counts, the total stands, and the record stays in `awaiting_review`.)
  - **When it stops standing.** The total counts only while the document is what was accepted. When a re-read adds, changes or removes a value of its records, a reviewer adds a record, or Setup puts the records on two facilities, it stops counting at once: `accepted` is `null`, the record shows the figures as they are now, and the values wait for review. Accept then answers `409 record_out_of_date` once, and the next Accept replaces the earlier one. A record saved with a fuel the reviewer typed keeps that fuel only while it is made of the same records: when another record comes first, or the records added up are others, the fuel is the document's again and `fields` names `fuel`.
  - **Values inside it.** `counted_in_total` lists the `record_index` of the read's records counted in the accepted total (`[]` otherwise). A decision on one of their values, or on the total's own (the review `PUT`, adding or removing a value), is refused: `409 {"detail": {"code": "counted_in_total", "message": "This value is counted in the document's total. Undo accept to change it."}}`. The total is changed with the record's `PUT`. The workpaper lists those values as "Counted in the document's total" and the total's own values after them; a value that was rejected or needs more evidence keeps its own decision there, and no value of a record that was turned down is said to be in the total. The activity log has one `review_values_counted_in_total` event per Accept of a total ("... counted 2 records on bill.pdf in the document's total"), with the number of records added up.
  - **Records on several calculation lines.** An Accept or an edit replaces only an Accept made on the same record. When another record comes first after a re-read, the Accept of the earlier one stays and its values count on their own line; `can_undo_accept` is then `false` until the record shown is accepted (`409 not_accepted`).
  - A mobile record with a distance and no fuel quantity is accepted, but the recalculation still waits for a fuel quantity.
- **`fuel` (PRO-124).** The field has no label: it shows the name of the Level 2 the document sits in (e.g. `"Natural gas"`, `"R-404A"`), following the Evidence tree (moves and renames) while the reviewer leaves it as filled in; it is editable. `null` when there is none or more than one. Scope 2 (electricity) has no such field: always `null`, not required (`fields.level2: false`); Accept still saves the read's energy type. Accepted unchanged, the read's own fuel value is what is saved.
- `date_kind` is `period` (`period_start`, `period_end`) or `date` (`date`); the other keys are `null`. A read whose start and end are one printed date (a delivery ticket) is `date`, with `date_location` where that date is printed, and Accept writes it to both `service_period_start` and `service_period_end`; a printed one-day range is `period` (PRO-176). Dates are `YYYY-MM-DD`. Number and unit are separate keys on every pair. A number is a plain number: digits, an optional decimal point and thousands commas in groups of three (`1,036`, `5130.5`); `1,5`, `$1 000` or text is `422 value_invalid`, and so is a negative, except for a value that is negative on the document or in the record shown (a credit). A model year is a four-digit year (`2022`, never starting with 0), here and in added values; anything else is `422 value_invalid`. `quantity_second` is `null` until shown. `other_values[].type` is one of `heat_content`, `carbon_content`, `distance` (label fixed by the server; number and unit), `vehicle_type`, `model_year` (label fixed by the server; `value`), `other_value_unit` (label, number, unit) or `other_value` (label, value). Only the types the document's category offers (`fields.add_a_value`, below) are accepted: any other is `422 value_invalid`, except a type the saved version already holds (a version saved before PRO-103). A saved version that held a mobile document's vehicle type or model year as Reference pairs (`ref-vehicle_type`, `ref-model_year`) is served with them as other values, with the same value. `id`s are sent back as received; an item sent with none gets one. At most 30 other values and 50 reference pairs.
- Types with a record: stationary combustion (`CT-S1-FUELQTY`), mobile combustion (`CT-S1-MOBFUEL`) and electricity (`CT-S2-ELEC`). Any other type: `409 no_record_for_type`. The sheet's Contractual instruments row is configured (labels below) but has no document type yet; Fugitive, Process and Biogenic are delayed in the sheet and have no record.
- Fields by category (the one source is `CATEGORIES` in `services/document_record.py`, the sheet's table):

| Category | Activity quantity | Other values (Add a value) |
|---|---|---|
| Stationary Combustion | Fuel quantity + unit | Heat content (HHV) + unit; Carbon content (CC) + unit |
| Mobile Combustion | Fuel quantity + unit; Distance + unit | Heat content (HHV) + unit; Carbon content (CC) + unit; Vehicle type; Model year |
| Purchased energy (electricity) | Electricity quantity + unit | None |
| Contractual instruments | Certificates retired + unit | None |

  Reference information is one list for every category (`fields.reference_labels`): Supplier, utility, contractor or landlord name; Facility or site name; Service, delivery or site address; Account number (including the supplier's account number on unbundled bills); Meter number; Invoice, statement, ticket or work order number; Vehicle or unit ID (fuel card records); Generator or equipment ID; Registry and serial range (certificate retirement statements); Beneficiary (certificate retirement statements). The read fills supplier, facility, address, account and meter number (stationary, electricity) and supplier, facility, account number and vehicle or unit ID (mobile).

  A line the reviewer adds under the label of one of those fields for the document's type (case and spaces aside) is that field's value: Accept writes its decision as for a line the read filled, so placement (facility name, service address, account and meter number) uses it, and editing, clearing and Undo accept follow. The read's own line, where it holds a value, stays the field. Two added lines under one label with different values give the field neither. Labels the type has no field for are kept with the record only.

  Every category also offers Other (value) and Other (value + unit), and the second quantity ("<activity quantity> (second)").

### GET /api/v1/engagements/{engagement_id}/documents/{document_id}/record  `[merging: PRO-101]`

- Who: readers (org members, provider admins).
- Response `200`: `{ "document_id", "record", "accepted": { "by", "at" } | null, "can_undo_accept", "counted_in_total": [0, 1], "second_in_main": false, "other_records", "quantity_gap", "version", "fields" }`. `other_records` (`[record_index]`): the document's records this record does not hold (another site or fuel, which are never added up); the record is then the first one's own values, and these are reviewed value by value. Beside an accepted total: a record it leaves out because its quantity was rejected. Empty when it holds every record. Of a document split between Block 1 and other places, the record is the first one outside Block 1; those in it are not named, shown, accepted or taken back here. `quantity_gap`: why the quantity of a record made of several is empty: `"units_differ"`, `"unit_missing"`, `"number_missing"`, else `null`. `version` changes whenever the values the record is built from change: send it with the `PUT` or the Accept so that a record edited or read before a re-read is not saved over the new figures. `can_undo_accept` is `true` while `POST …/undo-accept` has an Accept to take back: when `accepted` is set, and also when `accepted` is `null` because an Accept no longer holds (a value decided one by one since, a re-read, or Setup changed) and its decisions are still kept; the page offers Undo accept while it is `true`. `fields` is the document's category as the page renders it: `{ "category": "Mobile Combustion", "quantity_label": "Fuel quantity", "quantity_second_label": "Fuel quantity (second)", "add_a_value": [ { "type": "quantity_second" | "distance" | "heat_content" | "carbon_content" | "vehicle_type" | "model_year" | "other_value" | "other_value_unit", "label", "has_unit" } ], "reference_labels": [ … ], "level2": true }`, the options of "Add a value" in the sheet's order (`quantity_second` adds `quantity_second`; the others add an `other_values` item of that `type`). Reference pairs the read fills carry the sheet's label (e.g. "Facility or site name"); the vehicle type and model year of a mobile document are other values (`other-vehicle_type`, `other-model_year`), no longer Reference pairs. `record` is the reviewer's saved version, else the record the read and the decisions give; a field decided one by one (the per-field review route) since the version was saved shows that decision's value. `accepted` is `null` as soon as any decision Accept wrote no longer stands (a field decided one by one, or taken back): the record is un-accepted. `accepted.by` is the person's name, `at` the server's time (ISO, `Z`); the page shows "Accepted by <initials> · <date, time>". `accepted_by_values` (`{ "by", "at", "initials" }` or `null`): set when there is no Accept of the record but every decision one would write is already there, accepted or corrected to the same value and unit (one at a time, or Accept all), and none of the record's values is open or rejected; `by` and `at` are the last of those decisions'; `initials` names everyone whose decision counts, in the order they accepted (`"TH, MO"`). A `PUT` that changes such a record un-accepts it, as it does an accepted record (see the `PUT`). Never for a total of several records, or while the boxes hold a change. The page shows such a record as accepted.
  **As the document prints it (PRO-161).** For the page to show; a save and an Accept send the stored figures, or what the reviewer typed with the unit they typed.
  - `printed`: `[{ "field": "quantity" | "heat_content", "number", "unit", "printed_number", "printed_unit" }]`: the document prints `printed_number` `printed_unit` ("43,067", "therms") for the stored `number` `unit` (4306.7 MMBtu). A total of several records comes first. Only for figures stored in another unit, and only when converting the printed one gives the stored one. `printed_unit` is `null` when the document prints a heat content and nothing on it says its unit: the unit is shown empty, and the record can be accepted as it is stored.
  - `printed_totals`: for each quantity at most one, the total the table prints under the figures added up. `[{ "field": "quantity" | "quantity_second", "number": "43,067", "sum": "43,067", "unit": "therms", "matches": true, "place": { "page_number", "sheet_name", "cell_or_range", "bounding_box", "parser_block_ids" } }]`. `matches`: it is the sum, within the rounding the figures are printed to. It is never added to the figures and never used instead of them. `matches: false` only when the row's label and the cell's column and unit are this quantity's and no figure was rejected or left out. No entry when the table prints none, or it is not certain which cell it is.
  - `fields.units`: `{ "quantity": [{ "unit": "MMBtu", "names": ["mmbtu", …] }], "heat_content": { "energy": […], "per": […] } }`: the units the calculation reads, in their standard spelling, with the other ways each is written, without those that can mean another unit ("LT", a bare "ton"). A heat content's unit is `<energy>/<per>`.
- Errors: `404` (engagement or document not found: another org's too), `409 document_not_read`, `409 no_record_for_type`.

### PUT /api/v1/engagements/{engagement_id}/documents/{document_id}/record  `[merging: PRO-101]`

Saves the whole record as sent (the page's Undo and Redo send the earlier or later state). Editing an accepted record un-accepts it, also one shown accepted through `accepted_by_values`: the decisions Accept wrote, and every accept or correction of its values made one at a time or with Accept all, are taken back first, so nothing of the record is counted until it is accepted again. A record identical to what is shown changes nothing (an accepted record stays accepted).

- Who: writers (`s1_writer`); provider admins get `403`. Body: the record shape above, and optionally `version` (the one the GET answered). `version` changes with the values the record is built from, with the saved record, and when an Accept is made or undone (PRO-134): a `PUT` with a version from before a colleague's Accept is `409 record_out_of_date`, so only an edit made on the record as accepted takes the Accept back. Without `version` nothing is compared. Empty fields are kept (nothing is required to save).
- Response `200`: as the GET, with `accepted: null`.
- Locations (PRO-102): a location that is not one of the three shapes (unknown `kind`, a missing or mistyped key, an extra key) is `422` (the standard validation answer). One that is, is checked against the stored file as `POST /documents/{id}/added-values` checks it: `422 location_invalid` (the kind does not suit the file, or a box outside the page), `404 page_not_found`, and for a sheet or cell the codes of `GET /documents/{id}/content` (`404 sheet_not_found`, `422 invalid_cell`, `cell_not_found`, `sheet_required`, `422 file_unreadable`). A location the record already holds is not checked again. Nothing is saved when any is refused.
- Errors (codes in `detail`): `404`, `409 engagement_archived`, `409 document_not_read`, `409 no_record_for_type`, `409 document_processing`, `409 document_set_aside`, `409 reference_document` (the document is wholly in Block 1, or this record is, or what Accept would write files it there), `409 category_locked`, `409 busy_try_again`, `409 too_many_saved_changes`, `422 value_invalid` (a number, date or text that cannot be saved, or an other-value type the category does not offer), `422 duplicate_value` (a named other value twice: heat content, carbon content, distance, vehicle type or model year), `422 too_many_values`, `422 id_repeated`. With a `version` that is no longer the current one: `409 { "detail": "record_out_of_date", "fields": [] }`, nothing is saved, reload. The pairs the read filled (`ref-…`) do not count towards the 50 reference pairs.
- Side effects: the draft is saved; when the record was accepted (either way), those decisions are taken back first (`retracted`, as removing an added value) and one audit event `document_record_accept_undone` (metadata `{document_id}` only) is written. A draft counts for nothing until Accept.

### POST /api/v1/engagements/{engagement_id}/documents/{document_id}/record/accept  `[merging: PRO-101]`

- Who: writers. No body, or `{ "version" }` (the one the GET answered): when it is no longer the current one, `409 { "detail": "record_out_of_date", "fields": [] }` and nothing is written. Of a record that is already accepted, the version from just before that Accept is also taken (a second click); any other, such as one from before a colleague's save, is refused the same way.
- Response `200`: as the GET, with `accepted` set. A second Accept of an accepted record is `200` and changes nothing.
- Errors: as the PUT, plus `409 { "detail": "record_out_of_date", "fields": [ … ] }` when a value the saved version (or an earlier Accept that no longer holds) rests on was decided one by one, read again or put on another facility or fuel since (no decision is written; the saved version is updated with the values as they are now, so reload and Accept again; only the values that changed are replaced, or all the read's values when the record is now of other records; every other value of the saved version is kept; `fields` are `fuel`, `period_start`, `period_end`, `date`, `quantity.number`, `quantity.unit`, `quantity_second`, `other-<type>` (e.g. `other-heat_content`), `ref-<field>`), and `422 { "detail": "record_incomplete", "missing": [ … ] }` while a required field is empty (nothing is written). Required: `fuel` (Scope 1 only); `period_start` and `period_end`, or `date`; `quantity.number` and `quantity.unit` (a mobile record with a distance needs no fuel quantity); `quantity_second.number` and `.unit` when shown; for each other value its `label`, and its `value` (`other_value`) or its `number` and `unit` (the others), named `other_values.<id>.label` and so on. Reference information and the description are not required.
- Side effects: one review decision per value of the record the read has a field for (fuel, dates, quantity and its unit, second quantity, heat content, vehicle type, model year, and the named reference pairs `ref-<field>`), each with its usual audit event. Each decision carries the value's highlight location as its `reviewed_location` (page boxes as `{kind, page_number, bounding_box}`, cells as `{kind, sheet_name, cell_or_range}`, lines as `{kind, line}`), whether it is `accepted` or `edited`, so a value's source (Data point review's Accepted values, `GET …/documents/{id}/reviews`) is the place the reviewer gave, else the read's: fuel from `fuel_location`; both period dates from `period_location`; the date from `date_location`; the quantity from `quantity.number_location` and its unit (`activity_unit`) from `quantity.unit_location`; the second quantity, heat content and other pairs with a field from their `number_location`; vehicle type, model year from `location`; a named reference pair from its `location`. A field the read has no candidate for gets the candidate the server builds with that place as its source reference. A unit's location of the second quantity or of heat content, and every location on a value with no read field (carbon content, distance, Other (value), Other (value + unit), custom reference pairs), stays on the record: there is no decision for it; other values the reviewer made, custom reference pairs and the description are kept with the record only. A value the record no longer holds (a second quantity, an other value, a reference pair, the end date when a period became a date) has its earlier accepted or edited decisions taken back, so it stops counting, and what the read has for it is no value to review while the Accept stands (`left_out` on the Accept's first decision; Undo accept puts it back to review). Several records: the decisions are the total's own (above) and nothing is taken back on the read's. Everything an Accept writes carries its `accept_id`, the first decision its sign-off, and all of it is one transaction with its audit events, an earlier Accept it replaces taken back in it too: a call that fails has saved nothing, and one cut off after it saved is accepted. One audit event `document_record_accepted` (metadata `{document_id}` only). Shown in the activity log as "Document record accepted".
- A quantity unit the calculation can't read is missing as an empty one is (`422 record_incomplete`, `missing`: `quantity.unit` / `quantity_second.unit`): a unit it finds no unit in ("xx"), and on electricity anything but kWh or MWh. The document panel says of such a box "The calculation can't read this unit. Correct the unit first.", after the empty-field sentence when something is empty too. A record accepted with one earlier is left as it is.
- A single date: the period's other end (or the period, for a mobile transaction date) is left out of the record; the tree, schedules, request files and data checks show only the dates that are left. When a later read gives a left-out date another value, they show the dates the read has now.

### POST /api/v1/engagements/{engagement_id}/documents/{document_id}/record/undo-value-accepts

Undo accept for a record with `accepted_by_values`. Optional body `{ "version" }`. Takes back each of those value decisions, and any under them, so the values are to review again and no longer counted. Response `200` as the `GET`. Errors: `409 not_accepted` (`accepted_by_values` is null), `409 record_out_of_date`, and the refusals of the other record writes. Audit: `document_record_accept_undone`.

### POST /api/v1/engagements/{engagement_id}/documents/{document_id}/record/undo-accept  `[merging: PRO-101]`

- Who: writers. Body, optional: `{ "version" }`, of the answer the page showed.
- Response `200`: as the GET, `accepted: null`; the record keeps its values.
- Errors: as the PUT, plus `409 not_accepted`, and `409 record_out_of_date` (`fields: []`) when there is an Accept to take back and `version` is not the record's now: a newer Accept than the person saw is left. Without a version nothing is checked.
- Side effects: every decision with the Accept's `accept_id` is taken back, in one transaction (`retracted`; the history keeps all of it) and the values count again only once the record is accepted again; the retractions Accept wrote because a value was removed from the record are themselves taken back (`retracted`, by the reviewer who undid), so those decisions stand again as they were made (a decision made on that value since still wins, being the latest); audit event `document_record_accept_undone`.

### POST /api/v1/engagements/{engagement_id}/documents/{document_id}/type-confirmation  `[merging: PR #506]`

A person confirms a document's type after Sustentra's AI double-check read another type than the rules did (DB-5). With `S1_AI_ROUTING_SHADOW` on, every value of such a read carries the validation flag `type_unconfirmed` and "accept all" leaves them; this route records the confirmation and the flag is no longer served for that document and type. The type is **never** changed by this route (to choose another type, re-read with `canonical_type_id_override`, which never runs the double-check, so no flag).

- Who: writers (`s1_writer`); provider admins get `403`. Body (unknown fields rejected): `{ "canonical_type_id": "CT-S1-FUELQTY" }`, the type now on the document (its latest read's type).
- Response `200`: the document as `GET /documents/{document_id}` shows it, with `type_confirmation: { canonical_type_id, confirmed_by, confirmed_at }`. After it, `GET /documents/{id}/extraction-result/latest` and the accept-all routes no longer carry `type_unconfirmed` for that read; a re-read as the same type stays confirmed, a re-read as another type is not.
- Errors (codes in `detail`): `404 engagement_not_found` (another org's too), `404` (sentence `Document not found.`: unknown, another org's, or another engagement's document), `409 engagement_archived`, `409 type_changed` (the body's type is not the document's current type: reload), `409 nothing_to_confirm` (the latest read has no disagreement), `422` (empty or missing type, unknown fields).
- Idempotency: a second confirmation of the same type (a second click, a second tab) is `200`, changes nothing and writes no second audit event. Safe to repeat.
- Side effects: one row in `s1_document_type_confirmations` (who and when); one audit event `document_type_confirmed` (target: the engagement; metadata `{document_id, canonical_type_id}`) only when the row is new. It shows in the activity log as "Document type confirmed".
- UI notes: the "Type to check" chip shows while the latest read's `ai_routing.disagrees` is true (not `incomplete`) and the document has no `type_confirmation` for its type. "Confirm this type" calls this route; "choose another type" re-reads as before.

---

## The Evidence tree

### GET /api/v1/engagements/{engagement_id}/evidence-tree  `[live on staging]`

Documents filed into calculation lines. Cached on the server until something changes.

- Who: readers. Query: `facility_id` (string, max 200, optional): show only that Setup facility; all counts recomputed.
- Response `200` (top level):

| Field | Type | Notes |
|---|---|---|
| `value_totals` | `{accepted, to_review}` | PRO-125: the engagement's value counts, read by Dashboard, Requests and Findings. Every place a value is reviewed (Block 2, unassigned supporting evidence, client uploads, lines and Unassigned folders of categories not locked), each (document, record) once. A record that sits in Block 1 adds nothing (reference only); the records of a split document that sit elsewhere are counted. `issues` in neither number. Out-of-scope category: values on its lines or in its Unassigned folder are not counted; a value that has the category but no line is filed under unassigned supporting evidence (`category_locked`) and is counted, as is any document a reviewer has in Block 2, unassigned supporting evidence or client uploads |
| `blocks.summary` | array of row | Block 1: client-prepared summary documents (reference only: no values to accept). Each row also has `folder_id` (string or null). The row of a split document (other records sit elsewhere) also has `summary_record_indexes`: the `record_index` of its records here (for an accepted total, of the records counted in it); only those are reference |
| `blocks.summary_counts` | counts | |
| `blocks.summary_folders` | array `{folder_id, name, documents}` | Block 1 folders |
| `blocks.unassigned` | array of row | Block 2: unassigned documents |
| `blocks.unassigned_counts` | counts | |
| `blocks.supporting.scopes` | array of scope | Block 3, see below |
| `blocks.supporting.unassigned` | array of row | Unassigned supporting evidence |
| `blocks.supporting.unassigned_counts` | counts | |
| `facilities` | array `{facility_id, name, address}` | Setup facilities (for the filter) |
| `lines` | array of line | every line shown |
| `vehicle_groups` | array `{anchor_id, label, fuel}` | the anchors for creating a mobile line (`anchor_kind: "vehicle_group"`) |
| `anchors_for_contractual` | string | the anchor id for contractual lines (`"company"`, `anchor_kind: "company"`) |
| `set_aside` | array | documents the reviewers withdrew or marked duplicate/superseded, and exact copies of a file already in the engagement (B6). Each entry: `{document_id, file_name, reason}` with `reason` `withdrawn`, `duplicate` or `superseded`; a duplicate also has `duplicate_of` `{document_id, file_name, exact}` (`exact: true` when the bytes are identical, set by the system) and, when `exact`, `reason_text` ("Exact copy of <file_name>") |

`counts`: `{ "documents": 3, "values": 20, "accepted": 12, "to_review": 6, "issues": 2, "pct_accepted": 60.0 }`. A field counts as a value only with a decision, a read value (or one waiting from Sustentra's AI), two disagreeing reads, or the `field_not_found` flag of a required field; an empty field nobody can decide is not counted (B-6). For a type that has a record, a value the record has no place for (the statement date) and one the reviewer took out of the accepted record are not counted either; accept-all leaves them out the same way.

Nesting of `blocks.supporting.scopes[]`:

```
scope {scope: "s1"|"s2"|"biogenic", label, counts, categories: [
  category {category: "stationary"|"mobile"|"fugitive"|"process"|"purchased_energy"|"contractual"|"biogenic", label, counts,
    level2s: [ {level2, label, counts, created_by_user, created_by?, created_at?, created_by_name?,
                lines: [ {line, counts, documents: [row]} ]} ],
    general: {key: "<category>:general", label: "Unassigned", kind: "general", feedsCalculation: false, counts, documents: [row]}
  } ] }
```

`general` is the category's Unassigned folder (documents of this category that are on no line). It is always sent, empty or not, because it is a place to move to; the page shows it only while it holds documents. The page shows no Level 3 under `contractual`: a company-wide line's documents sit under its Level 2 (instrument type). The line and its key are unchanged.

`line`: `{key, scope, category, level2, level2_label, anchor_kind, anchor_id, label, facility_id, created_by_user, created_by, created_at, family, read_as_id, read_as, created_by_name?}`. Line keys look like `s1:stationary:natural-gas:fac-kc01` (scope : category : fuel slug : anchor slug). `family` is `stationary`, `mobile`, `electricity`, `fugitive`, `steam` or null. `anchor_kind` is `facility`, `company`, `vehicle_group`, `country`, `entity`, `grid_region` or `custom`; `facility_id` is null on every kind but `facility`, and on a facility line whose facility has left the list. In one facility's view a line of several facilities is listed when it holds that facility's documents. `settings.calculationLines` (PRO-97: the lines the company's documents show) is written only by the server; a settings save keeps it. `settings.linesBefore0062` (written by migration 0062, kept by saves) lists the `<category>:<level2>` of an existing engagement that keep their lines because they hold reviewer work; every other Level 2 the plan does not split has its Company-wide line.

`row` (a document placed somewhere):

```json
{
  "document_id": "document::…", "file_name": "gas_aug.pdf",
  "period_start": "2025-08-01", "period_end": "2025-08-31",
  "facility_id": "fac-kc01", "facility_name": "Kent Cannery", "facility_note": null,
  "facility_basis": {"by": "account_number", "reason": "Account number matches Kent Cannery", "confirmed": false},
  "facility_candidates": [],
  "facility_suggestion": null,
  "processing_status": "completed", "halted": false, "halt_code": null, "halt_reason": null,
  "detected_type": "Stationary fuel consumption record",
  "also_in": [], "values": 6, "accepted": 4, "flags": [],
  "value_family": "stationary",
  "placement_from": "s1:stationary:natural-gas:fac-kc01",
  "reread": null
}
```

`halted`, `halt_code` and `halt_reason` (additive) say a document's read stopped with nothing to review, as on the documents list (`processing_status` is unchanged). Tree rows also carry `values_from_earlier_read` (bool, always present): `true` when the latest read halted but the row still shows values from an earlier read (a re-read that stopped saves no new values); `halt_reason` then says "The latest read stopped: …. The values shown are from an earlier read." They are on superseded rows too. `not_evidence` is on every row too; a row with `true` sits in `supporting.unassigned` (never in `unassigned`) and has `"not_evidence"` in `flags` and `detected_type: null`.

`placement_from` is what to send as `from` when moving this row. `also_in` lists other lines the document is on. `reread` is `null` or `{canonical_type_id, type_name, status: "pending"|"failed", error}`. `facility_suggestion` is `null` or `{facility_id, facility_name, quote, where, label: "Suggested by Sustentra's AI", explanation}`. `facility_basis` (placed rows; `null` otherwise) says how the Setup facility was found: `by` is `reviewer`, `facility_name`, `service_address`, `account_number` or `meter_number`, `reason` is a sentence ("Account number matches Kent Cannery"), and `confirmed` is true only for the reviewer's own choice (`POST /documents/{id}/facility`, or a document the reviewer moved by hand to another facility: `{by: "reviewer", reason: "Moved by the reviewer to <name>", confirmed: true}`): every other `by` is a suggestion to confirm. `facility_candidates` (unplaced rows; `[]` otherwise) lists `[{facility_id, facility_name}]` when the bill's account or meter number is listed on two or more facilities (or on different ones), with `facility_note` giving the sentence: the reviewer picks one. It also lists the named facility (and the one the address points at) when the facility name matches Setup but the printed address plainly is not that facility's (`facility_note`: "Facility name matches X but the address is in Virginia. Choose the facility."; nothing is placed), and a Setup facility whose name begins with the bill's name ("Facility A" and "Facility A - Albany"; no note). An unplaced row whose records print different facility names lists them in `facility_name` with a `facility_note`. `facility_note` is also set on a **placed** row (otherwise `null`) when the bill was placed by its account or meter number although its printed address differs from the facility's address: nothing about the placement changes, the note is a hint to check. Example, a placed row: `{"facility_id": "fac-tac", "facility_name": "Tacoma Plant", "facility_note": "A bill on this row was placed by account number; its printed address (Seattle, WA) differs from this facility's address.", "facility_basis": {"by": "account_number", "reason": "Account number matches Tacoma Plant", "confirmed": false}, "facility_candidates": []}`. Meter: "A bill on this row was placed by meter number; ...". Several such bills on one row: "Bills on this row were placed by account number; their printed addresses (Seattle, WA; Portland, OR) differ from this facility's address." The note describes those bills, not necessarily the row's `facility_basis`. The place is the printed city and state, else the address line.

Tree additions from PR #397 (merged) are listed in [requests.md](requests.md#evidence-tree-additions-live-on-staging).

- Errors: `404 Engagement not found.`
- UI notes: the whole Evidence screen. Re-fetch after every Evidence action, review or upload. Treat unknown fields as ignorable.

### Calculation line suggestions (PRO-97)  `[merging: PRO-97]`

Sustentra's AI suggests the calculation lines from the summary documents (Block 1). The first run starts by itself after the automatic read of those documents (not when the organization switched automatic reading off). Later runs happen only when asked. `GET .../evidence-tree` has `line_suggestion: {"state": "ask"}` only when a run has happened and a Block 1 document arrived that no run has read and nobody dismissed; otherwise the key is absent.

`POST /api/v1/engagements/{engagement_id}/evidence-lines/suggest` (writer; open engagement): `{"state": "started"}`, or `{"state": "joined"}` when a run is under way. `409` with a sentence when it cannot be asked (switched off, not set up, monthly limit, no summary documents). The run is in the background; the tree shows its result.

`POST /api/v1/engagements/{engagement_id}/evidence-lines/suggest/dismiss` ("Not now"; writer; open engagement): `{"line_suggestion": null}`.

A run never changes the lines of a fuel or energy type that holds reviewer work (accepted values, a move, a facility choice, a sign-off, note, finding, request, company figure, line decision or a reviewer's line). A run that fails, is over the limit or finds nothing readable changes nothing. What the run read and checked is never in a response.

### Evidence actions

Every action below locks the engagement, changes one thing, writes an audit event, and answers with the new state. Two people editing take turns. The answer carries the full changed collection (`evidenceLines`, `evidenceFolders` or `evidenceLevel2Names`): replace your local copy with it. A document's saved decision (`payload`) can hold: `documentId`, `placements` (`[{from, to}]`), `folderId`, `facilityId`, `rereadPending`, and the reviewers' other keys (disposition, relationships).

Common errors: `404 Engagement not found.`, `409 Engagement is archived.`, `403 Forbidden` (provider_admin).

**POST /api/v1/engagements/{engagement_id}/evidence-lines** (201)

Add a calculation line. Body (unknown fields rejected):

```json
{ "category": "stationary", "level2_label": "Natural gas", "level2": null, "anchor_kind": "facility", "anchor_id": "fac-kc01", "label": "Kent Cannery", "scope": null }
```

`category` max 40; `level2_label` and `label` max 120; `level2` (optional fuel id, send it when the fuel already exists on the page); `anchor_kind`: `facility`, `vehicle_group`, `company` (not for biogenic, steam, heat or cooling) or `custom` (a name the user types; not under contractual instruments, steam, heat or cooling, or biogenic); `anchor_id`: the Setup `facilityId`, a `vehicle_groups[].anchor_id`, or omit for `company` and `custom`. `country`, `entity` and `grid_region` lines come only from the company's documents. The server builds the key and records the author. A `custom` line's key starts `own-` and may end `-2`, `-3` (a renamed or deleted line keeps its key); its label must differ from every line shown under its fuel (`409`). A company line is always named `Company-wide`.
Response `201`: `{ "line": { … }, "evidenceLines": [ … ] }`.
Errors: `422` sentences (invalid category/anchor/label; `An engagement can have at most 200 added lines.`; a line the system already makes; anchor not in Setup), `409 That line already exists. Use the existing line.`, `409 {"detail": {"code": "name_reserved", "message": "'Unassigned' is reserved for each category's Unassigned folder. Use another name for the fuel."}}` (object detail). "General" and "Unassigned" (any case) are reserved for both `level2_label` and `label`, on create and on every rename.
Audit: `evidence_line_created`. Not idempotent (a repeat gets `409 That line already exists`, which is safe).

**PATCH /api/v1/engagements/{engagement_id}/evidence-lines/{line_key}**

Rename a line the reviewers added. Body: `{ "label": "Kent Cannery boiler" }` (max 120). Response `200`: `{ "line": {…}, "evidenceLines": [ … ] }`. Errors: `422 Give the line a name.`, `422 The system creates this line, so it can't be renamed or deleted.`, `404 This line was already deleted. Reload to see the current lines.`, `409 This line now holds documents the system filed, so it can't be renamed or deleted.`. Audit `evidence_line_renamed`. The same label again is a no-op `200`. A `custom` line renamed to a label shown under its fuel gets `409 That line already exists. Use the existing line.`; a company line cannot be renamed (`422`).

**DELETE /api/v1/engagements/{engagement_id}/evidence-lines/{line_key}**

Delete a line the reviewers added. Documents on it move to Unassigned supporting evidence (saved explicitly, so re-adding the line later does not pull them back). Response `200`: `{ "documents_moved": 2, "documents": { "<document_id>": <payload> }, "evidenceLines": [ … ] }`. Errors as rename. Audit `evidence_line_deleted`. A repeat gets `404 This line was already deleted…` (treat as done).

**PATCH /api/v1/engagements/{engagement_id}/evidence-fuels/{category}/{level2}**

Rename a fuel (Level 2). Its id never changes. Body: `{ "name": "Natural gas (boilers)" }`. Response `200`: `{ "level2": { "category": "stationary", "level2": "natural-gas", "label": "Natural gas (boilers)" }, "evidenceLevel2Names": { "stationary:natural-gas": { "label": "…", "renamed_by": "<user id>", "renamed_at": "…" } } }`.
Errors: `404 This fuel was already deleted. Reload Supporting documents to see the current fuels.`, `422` sentences (empty, too long, control characters; `An engagement can have at most N renamed fuels.`), `409 {"detail": {"code": "level2_name_taken", "message": "…"}}` and `{"code": "name_reserved", …}` (object details). Audit `evidence_level2_renamed`. Same name: no-op `200`.

**DELETE /api/v1/engagements/{engagement_id}/evidence-fuels/{category}/{level2}**

Delete a fuel the reviewers made, with its lines; documents move to Unassigned supporting evidence. Response `200`: `{ "evidenceLines": [ … ], "documents_moved": 3, "documents": { … }, "evidenceLevel2Names": { … } }`. Errors: `404 This fuel was already deleted…`, `409 {"detail": {"code": "level2_system_created", "message": "Created by the system from your Setup; can't be deleted."}}`. Audit `evidence_level2_deleted`.

**POST /api/v1/engagements/{engagement_id}/documents/{document_id}/placements**

Move a document. Body (unknown fields rejected): `{ "from": "<placement_from of the row>", "to": "<line key or block/general key>", "reread": null }`.
`to` is a line key, `block:summary`, `block:unassigned`, `supporting:unassigned`, or `<category>:general`. `from` may be `"*"` only as the server uses it internally; send the row's `placement_from`.
`reread`: `"reread"` or `"move_only"`. A document moved onto a line of another document type is read again as that type; if it sits in other places too, you must say which (`409` without it).
B-11: the payload also carries `placedOn` (`{ "<line key>": { "by": "<name or email>", "at": "<ISO time>" } }`): who put the document on that line and when. It is kept by the generic item save and never written by the client.
Response `200`: `{ "document_id": "…", "payload": { … }, "reread": null | { "canonical_type_id": "CT-…", "type_name": "Mobile fuel consumption record" } }`. When `reread` is set, call `POST /api/v1/documents/{document_id}/processing-runs` with `canonical_type_id_override` set to it, then report the outcome with `reread-state`.
Errors: `404 That document isn't in Supporting documents for this engagement.`, `409 This document was already moved from there. Reload Supporting documents to see where it is now.` (another tab moved it first; nothing saved), `409` sentence asking to choose re-read or move-only, `409` sentence about too many saved moves, `422 That line no longer exists. Reload Supporting documents and pick another place.`, `422 The document is already there.`. Audit `evidence_document_moved`. A repeat gets `409` (stale `from`): reload.

**POST /api/v1/engagements/{engagement_id}/documents/{document_id}/reread-state**

Record what became of the read a move asked for. Body: `{ "state": "pending" | "failed" | "done", "error": "…" }` (`error` max 500, only for `failed`). Response `200`: `{ "document_id": "…", "payload": { … } }`. Errors: `404` (sentence as above), `409 No re-read is waiting for this document.` (`done` is always fine). No audit event.

**POST /api/v1/engagements/{engagement_id}/documents/{document_id}/facility**

Place a bill on a Setup facility (wins over every rule). Body: `{ "facility_id": "fac-kc01", "expected_facility_id": null }`. `expected_facility_id`: the facility the page believes is saved now (`null` = none); if it differs, nothing is written. Response `200`: `{ "document_id": "…", "payload": { … } }`.
Errors: `404` (document not on the page), `422 That kind of document is not placed on a facility.`, `422 That facility is not in Setup. Reload Supporting documents and pick another.`, `409 Another reviewer already chose a facility for this document. Reload Supporting documents to see it.`, `409 This document was moved by hand. Move it back to Unassigned first, or place it from Supporting documents.`. Audit `evidence_document_facility_set` (`suggested: true` when it was Sustentra's AI's suggestion). Same facility again: no-op `200`.

**POST /api/v1/engagements/{engagement_id}/evidence-folders** (201)

Add a Block 1 folder (one level). Body: `{ "name": "Prior year" }`. Response `201`: `{ "folder": { "id": "fld-0a1b2c3d4e5f", "name": "Prior year", "created_by": "<user id>", "created_at": "…" }, "evidenceFolders": [ … ] }`. Errors: `422` sentences (name rules; at most 50 folders), `409 A folder with that name already exists. Use another name.`. Audit `evidence_folder_created`.

**PATCH /api/v1/engagements/{engagement_id}/evidence-folders/{folder_id}**

Rename. Body `{ "name": "…" }`. Response `200`: `{ "folder": {…}, "evidenceFolders": [ … ] }`. Errors: `404 This folder was already deleted. Reload Supporting documents to see the current folders.`, `422`, `409` (name taken). Audit `evidence_folder_renamed`.

**DELETE /api/v1/engagements/{engagement_id}/evidence-folders/{folder_id}**

Delete a folder; its documents go to the top of Block 1. Response `200`: `{ "evidenceFolders": [ … ], "documents_moved": 2, "documents": { … } }`. Errors: `404` as above. Audit `evidence_folder_deleted`.

**POST /api/v1/engagements/{engagement_id}/documents/{document_id}/folder**

Put a Block 1 document in a folder, or out. Body: `{ "folder_id": "fld-0a1b2c3d4e5f" }` (`null`: top of Block 1). Response `200`: `{ "document_id": "…", "payload": { … } }`. Errors: `404` (document not on the page, or folder gone), `422 Only documents in Summary documents and workbook can go in a folder.`, `409` (too many saved changes). Audit `evidence_document_folder_set`. Already there: no-op `200`.

### GET /api/v1/engagements/{engagement_id}/evidence-activity  `[live on staging]`

Line, fuel, folder, facility and placement changes, newest first. (The full activity log is in [activity-log.md](activity-log.md).)

- Who: readers. Query: `cursor` (max 512), `limit` (1-100, default 50).
- Response `200`:

```json
{
  "items": [
    { "id": "6b0f…", "event_type": "evidence_document_moved", "at": "2026-11-29T10:00:00+00:00", "actor_name": "Jane Doe",
      "document_id": "document::…", "from": "supporting:unassigned", "to": "s1:stationary:natural-gas:fac-kc01",
      "from_label": "Unassigned supporting evidence", "to_label": "Natural gas · Kent Cannery" }
  ],
  "next_cursor": null
}
```

Only the metadata keys that exist for that event appear (`line_key`, `label`, `level2_label`, `category`, `level2`, `lines_deleted`, `old_label`, `new_label`, `documents_moved`, `document_id`, `from`, `to`, `from_label`, `to_label`, `facility_id`, `facility_name`, `suggested`, `folder_id`, `folder_name`, `reread_as`, `reread_as_label`, `reread_choice`). `actor_name` can be `null` (system) or `"Unknown user"`.
- Errors: `404 Engagement not found.`, `400 Invalid cursor`, `400 Cursor does not match the requested organization or filters`.

---

## Saved document decisions (low level)

### PUT /api/v1/engagements/{engagement_id}/workpaper-items/document/{document_id}  `[live on staging]`

The generic save of a document's decision object (disposition: withdrawn / duplicate, relationships, notes). See [workpaper-and-output.md](workpaper-and-output.md#workpaper-items) for the route. For kind `document` the server keeps whatever it already stores under `placements`, `folderId` and `rereadPending` (and `origin` `[live on staging]`): a stale tab cannot move a document back. Change those only through the actions above.

---

## Legacy / internal routes for this area

Not for the new screens (kept for older code and tests). Do not build UI on them.

| Route | Why |
|---|---|
| `POST /api/v1/evidence/{evidence_id}/approved-evidence/project`, `GET /api/v1/evidence/{evidence_id}/approved-evidence/latest`, `GET /api/v1/approved-evidence/{approved_evidence_id}`, `GET /api/v1/engagements/{engagement_id}/approved-evidence` | the older "approved evidence" projection (PR8). The recalculation reads decisions directly now |
| `POST /api/v1/methodology/s2/run` | the older S2 methodology engine; not used by Methodology review |
| `GET /api/v1/pipeline/runs/{pipeline_run_id}`, `GET /api/v1/pipeline/evidence/{evidence_id}/latest-run`, `GET /api/v1/pipeline/evidence/{evidence_id}/status`, `POST /api/v1/pipeline/local/process-document` | pipeline internals; `local/process-document` answers 404 on staging and prod |
