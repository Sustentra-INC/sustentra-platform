# Workpaper and output

The Excel workpaper (download and the kept copies), and the generic "workpaper items" store the screens use for the verifier's own work (findings, examinations, saved per-document decisions). All routes are `[live on staging]`.

Conventions:

- Paths start with `/api/v1/engagements/{engagement_id}/...`. Reads: org_admin, org_member (if assigned), provider_admin. Writes: org_admin and org_member; provider_admin gets `403 {"detail": "Forbidden"}`. Another org's engagement, or one an org_member is not on, is `404 {"detail": "Engagement not found."}`. Errors are sentences.

---

## Workpaper (Excel)

### GET /api/v1/engagements/{engagement_id}/export  `[live on staging]`

Download the workpaper as an Excel file (`.xlsx`): the same numbers the screens show.

- Who: readers (provider_admin may download). Allowed for an archived engagement. No parameters.
- Response `200`: the file. Headers: `Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, `Content-Disposition: attachment; filename="<engagement name> workpaper YYYY-MM-DD.xlsx"`, `ETag: "<sha256>"`, `Cache-Control: private, no-store`. Use a normal browser download (a link / `window.location`), or read the response as a blob and use the `Content-Disposition` name.
- Errors:

| Status | `detail` | When |
|---|---|---|
| 404 | `Engagement not found.` | |
| 409 | `{"code": "reporting_period_required", "message": …}` | BE-15a: the engagement has no reporting period (`period_blocked`), so no total is calculated |
| 409 | `{"detail": "partly_read_documents", "documents": [{document_id, file_name, reason}]}` | C-1: a visible, not set-aside document was read only in part and nobody resolved it (re-read in full, "reviewed as is" through `POST …/documents/{document_id}/partial-acceptance`, or withdraw it). Checked first, for an archived engagement too: to export one with an unresolved document, reopen it, mark the document (or re-read or withdraw it), and archive it again. When the export is allowed, the Summary lists each document accepted as read ("Read in part, accepted as is: <file>": who, when, the note) |
| 409 | the `gwp_blocked` sentence from the recalculation | Methodology review chose a GWP set the data cannot calculate; the workpaper must not state numbers Results does not show |
| 413 | `This workpaper is larger than the 50 MB Sustentra keeps for each saved copy, so it was not downloaded. Please contact support.` | |
| 503 (`Retry-After: 5`) | `The workpaper could not be saved, so it was not downloaded. Please try again in a moment.` | the exact bytes could not be kept. **Nothing was sent**; retry |

- Side effects: the exact bytes served are kept first (a saved copy, below), together with the download record and audit `workpaper_exported` (`format`, `copy_id`, `sha256`, `size_bytes`, `copy_reused`), in one transaction. A download is never served without its record. If the content has not changed since the last export the same copy is reused (`copy_reused: true`).
- Notes sheet (B-10): every live note of the engagement, grouped in threads by place (the first note, then replies in time order), with place in plain words (linked to the Sources, Evidence or Requests row where one exists), author, written and edited times and the text. Deleted notes are not listed; moved examination notes keep their "[Moved from the examination note]" prefix. If the notes cannot be read the sheet says so and the rest is unchanged. No figure on any other sheet changes.
- Sign-offs sheet (E5, R98b; stacked on B-10): every standing sign-off on each page (methodology review, data point review), verification block, line and summary document, one row for each person who signed, as the sign-off routes read them: Where (the place in plain words; a line links to its Sources row), Kind, Signed by, Initials, Role, Signed at (UTC, with the zone written), State (`Current` or `Changed since signing`, the same stale test as the screens), What changed since (the stale reason, for example "values, documents"), and What it covered (the parts the sign-off depends on: the methodology page covers the methodology answers; the verification page, its blocks and its lines cover values, calculation lines, methodology, engagement settings and documents as a whole). A cancelled sign-off is not listed. It follows Notes and comes before Left out. Display only: no number on another sheet comes from it. If the sign-offs cannot be read the sheet says so and the export still succeeds.
- Links and the Monthly sheet (DB-11): in the file, the "Data point" cell of Final outputs and Data points and the "Line" cell of Roll-up link to the first Sources row of the same category, and each Sources row's "Document" cell links to its row on the Evidence sheet (links to a place in the same file, working on protected sheets; no link where there is nothing to point at). A Monthly sheet (per calculation line and month: quantity, unit, status counted / counted in part / not reviewed / no document) follows Sources in every download, with each quantity unrounded and, after each counting line's months, rows that tie them to the line total ("Outside the reporting period", "No dates on the bill", one "In another unit (not added): <unit>" (the quantity is in the Quantity cell) per unit that cannot be added to the line's main unit (the line's own unit), and "Line total (activity, before ownership share)", the line's total in its main unit as its Sources rows add up, before the consolidated share; months plus the first two rows equal it, and each other unit's row is that unit's total). A line that feeds no total (locked category, or records adding up to 0 or less) shows "Not counted: ..." and no quantity. The Evidence schedule's own figures stay rounded to 4 decimals and unchanged (the Evidence schedule's own 4-decimal figures are unchanged). If the schedules cannot be read the file is still sent, and its Monthly sheet says "Monthly breakdown could not be produced for this export. Totals on the other sheets are unaffected." No figure changes.
- Idempotency: safe to repeat.
- UI notes: the Output screen's "Download workpaper". Build it from current data: call it after the user's last change.

### GET /api/v1/engagements/{engagement_id}/workpaper-copies  `[live on staging]`

The workpapers kept for this engagement, newest first.

- Who: readers. Query: `limit` (1-100, default 20), `offset` (0-1,000,000).
- Response `200`:

```json
{
  "items": [
    {
      "id": "e6f70000-0000-4000-8000-000000000001",
      "created_at": "2026-11-29T10:00:00+00:00",
      "prepared_by": "jane@acme.com",
      "file_name": "FY2025 Acme workpaper 2026-11-29.xlsx",
      "size_bytes": 184320,
      "sha256": "…64 hex…",
      "app_version": "abc1234",
      "downloads": 3
    }
  ],
  "total": 5, "limit": 20, "offset": 0
}
```

### GET /api/v1/engagements/{engagement_id}/workpaper-copies/{copy_id}/download  `[live on staging]`

One kept workpaper, byte for byte.

- Who: readers. Response `200`: the file with the same headers as export.
- Errors: `404 No such saved workpaper.` (unknown or malformed id, other engagement), `500 This saved workpaper no longer matches its checksum, so it was not sent. Please contact support.` (checked on the way out), `503` (`Retry-After: 5`: the download could not be recorded, nothing was sent).
- Side effects: download recorded; audit `workpaper_copy_downloaded`.

---

## Workpaper items

The verifier's own work, saved per engagement: evidence requests (`ask`), findings, examination states, per-document decisions and Methodology records. One item is `{kind, item_key}` plus a JSON payload that is the frontend's own object: the API checks its shape (an object) and size, not its fields, so screens can change without a migration.

Item object:

```json
{
  "kind": "finding",
  "item_key": "F-1",
  "payload": { "id": "F-1", "...": "the frontend's own fields" },
  "created_by": "5d1c0000-0000-4000-8000-000000000001",
  "created_at": "2026-11-29T10:00:00+00:00",
  "updated_by": "5d1c0000-0000-4000-8000-000000000001",
  "updated_at": "2026-11-29T10:05:00+00:00"
}
```

`kind` is one of `ask`, `finding`, `examination`, `document`, `methodology` (calculation-line decisions are a sixth, internal kind that is never listed here). `item_key`: letters, digits and `: . _ -`, 1-200 characters, starting with a letter or digit.

### GET /api/v1/engagements/{engagement_id}/workpaper-items  `[live on staging]`

- Who: readers. Query: `kind` (optional: one of the five; anything else is `422`).
- Response `200`: `{ "items": [ <item> ] }`. For `kind=methodology` (or no kind) each methodology payload is in the same shape as the Methodology review records; removed rows and the page-state item are skipped.
- UI notes: load findings and examinations when the screens open; prefer the dedicated routes for requests and Methodology.

### PUT /api/v1/engagements/{engagement_id}/workpaper-items/{kind}/{item_key}  `[live on staging]`

Create or replace one item (the whole payload).

- Who: writers; engagement must be active.
- Body: `{ "payload": { … } }`. The payload must be a JSON object of at most 32 KB (counted in UTF-8).
- Response `200`: the item.
- Errors:

| Status | `detail` | When |
|---|---|---|
| 404 | `Engagement not found.` | |
| 409 | `Engagement is archived.` | |
| 409 | `Requests are saved through their own actions now. Reload the page to continue.` | `kind` is `ask` (checked before anything else is written or audited) |
| 422 | `item_key: letters, digits and : . _ - only (max 200).` | bad key |
| 422 | `Methodology decisions are changed through the methodology review actions.` | `kind` is `methodology` |
| 422 | validation array | payload not an object, or over 32 KB (`must be at most 32 KB`), or `kind` not one of the five |

- Behaviour that protects data:
  - `kind = document`: the server **keeps** what it already stores under `placements`, `folderId`, `rereadPending` (and `origin` `[live on staging]`) whatever the payload says, so a stale tab cannot move a document back. Change those only through the Evidence actions ([supporting-documents.md](supporting-documents.md)).
  - `kind = finding` / `examination` (R-1; for `document`, the `author`/`at` of new notes): the server sets `registeredBy`/`registeredAt` (first save, then kept), `examinedBy`/`examinedByLogin`/`examinedAt` (when examined; removed on `not_examined`) and `recordedBy`/`recordedAt` (this save) from the session and its clock. Values in the payload for these fields are ignored.
  - `kind = ask`: the server keeps the stored `category`. **Do not use this route for requests**: use the request actions ([requests.md](requests.md)); the PUT bypasses state checks and numbering. (An open PR, #192, makes it answer `409`.)
- Side effects: audit `workpaper_item_saved` (`kind`, `item_key`; never the payload). For `kind = document` the event is `document_decision_saved` instead (DA-6): `{kind: "document", item_key, document_id, decision}` with `decision` one of `withdraw`, `restore`, `duplicate`, `supersede` (the document replaces another: a `supersedes` relationship), `superseded` (another replaces it: a `superseded_by` relationship), `unmark` (a duplicate or replaces mark removed), `note`, `relationship`, `update` (what the save changed against what was stored; the first that applies, in that order).
  - `kind = ask` is refused with `409` (see the table). Requests change only through the request actions ([requests.md](requests.md)); `GET ...?kind=ask` still lists them.
- Side effects: audit `workpaper_item_saved` (`kind`, `item_key`; never the payload).
- Idempotency: a PUT replaces the item, so repeating the same body is safe. **It replaces the whole payload**: send the full object, merged with what you read, or you drop the keys you left out. Two tabs saving the same item: the last write wins.
- UI notes: findings (Verification screen) and examination states are saved here; for a document's decision, read the object, change one key, and send it all back.
