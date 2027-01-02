# Activity log

Three sources of "what happened":

| Source | Route | Status |
|---|---|---|
| The engagement's full activity log (plain-English sentences, filters, CSV export) | `GET /api/v1/engagements/{engagement_id}/activity` and `.../activity/export.csv` | `[live on staging]` |
| Evidence page changes (lines, fuels, folders, facilities, placements) | `GET /api/v1/engagements/{engagement_id}/evidence-activity` | `[live on staging]` (documented in [supporting-documents.md](supporting-documents.md)) |
| The whole organization's audit log (admin screen) | `GET /api/v1/orgs/{org_id}/audit-logs` | `[live on staging]` |

Until PR #396 merges, build the Activity log screen from `evidence-activity` plus the request histories and reviews already on other screens (as the current frontend does), and switch to `/activity` when it is live.

Audit events are **add-only** and never contain values, notes, reasons or comment text: only ids, counts and labels.

---

## GET /api/v1/engagements/{engagement_id}/activity  `[live on staging]`

Every audit event of one engagement as plain English, newest first, cursor-paginated. Also served at `/v1/...` locally; use `/api/v1`.

- Who: org_admin or org_member of the engagement's org; provider_admin (read only, for support). Any other role (a client included) gets `404 engagement_not_found`, so the route does not reveal it exists. An org_member not assigned to the engagement gets `404` from the access guard, with the sentence `Engagement not found.` (this router is not on the coded list).
- Query (all optional):

| Param | Type | Notes |
|---|---|---|
| `cursor` | string, max 512 | opaque, from `next_cursor`. Send **the same filters** with every page |
| `limit` | int | default 50; above 200 is clamped to 200; below 1 is `422 invalid_limit` |
| `types` | comma-separated event types, max 50 | e.g. `request_sent,request_resolved` |
| `user_id` | UUID | events by that user |
| `from`, `to` | `YYYY-MM-DD` (whole UTC day, `to` inclusive) or an ISO timestamp (`to` exclusive) | |
| `target_type` | `engagement`, `document`, `request`, `methodology_field`, `calc_line`, `folder`, `category`, `workpaper` | |
| `target_id` | string, max 400 | needs `target_type` |

- Response `200`:

```json
{
  "items": [
    {
      "id": "6b0f6c0e-5a0a-4d3a-9a3e-0c1d2e3f4a5b",
      "at": "2025-08-20T12:00:00+00:00",
      "actor": { "name": "Claire Quinn", "initials": "CQ", "role": "org_member", "kind": "team", "user_id": "5d1c0000-0000-4000-8000-000000000009" },
      "event_type": "review_values_bulk_accepted",
      "label": "Values accepted in bulk",
      "target": { "type": "document", "id": "document::…", "name": "modesto_gas_aug_2025.pdf" },
      "summary": "Claire Q. accepted 14 values on modesto_gas_aug_2025.pdf"
    }
  ],
  "next_cursor": "MjAyNS0wOC0yMFQxMjowMDowMCswMDowMHw2YjBm..."
}
```

  `actor.initials` is `""` when the name has no letter or digit (it used to be `"?"`); show an empty avatar.
  `next_cursor` is `null` on the last page. `target.name` is left out when unknown and is `"(deleted)"` when the thing is gone. `actor.user_id` is the actor's user id as a string (it is still there when the name is "Deleted user"), and `null` for an automatic (system) event. `actor.kind` is `team`, `client` or `system` (automatic events: name "Sustentra's AI" or "Sustentra", role `system`). `actor.role` is the role stored on the event (`org_admin`, `org_member`, `provider_admin`, `client`, `system`). `label` comes from a fixed list; an event type not on it still shows (label from its name), never an error.
- **Repeated Setup saves show once (B-7).** Consecutive `engagement_updated` events by the same person (no other event between them in the list, each less than or equal to 5 minutes after the one before) are returned as one item: the newest save's `id` and `at`, `summary` "{name} changed Setup (5 saves): {union of what changed}", and three additive fields only on such an item: `count` (saves, 2 or more), `first_at` (the oldest save's time) and `event_ids` (every event id, newest first). A run is never split between pages: a page that ends inside a run reads on to the end of the run, so it can hold fewer than `limit` items and the next page starts after the run. The grouping follows the filters (with `types=engagement_updated` only, saves group even if other events happened between). The CSV export is not grouped: one row per event.
- **An Undo accept shows once (28 Dec 2026).** Undoing an Accept takes back every value it had written. The list shows only the `document_record_accept_undone` item; the `review_value_removed` events of the same Undo (same transaction, person, request and document) are left out, also with `types=review_value_removed`, which returns only removals made by hand. The CSV export keeps every event.
- Errors (codes): `401`; `404 engagement_not_found`; `400 invalid_cursor`; `400 cursor_mismatch` (the cursor came from other filters or another engagement); `422 invalid_limit`, `invalid_types`, `invalid_user_id`, `invalid_date` (including dates outside the calendar such as `9999-12-31` as `to`), `invalid_date_range`, `invalid_target_type`, `invalid_target_id`; `422` with a validation array when a parameter is longer than its cap.
- Side effects: none. Read only.
- UI notes: the Activity log screen: filters on the left, "Export CSV" top right, "Load more" with `next_cursor`.

Event labels (event type to label), for filter chips: `engagement_created` Engagement created; `engagement_updated` Setup changed; `engagement_archived` Engagement archived; `engagement_member_added` Member added; `engagement_member_removed` Member removed; `document_uploaded` Document uploaded; `document_downloaded` Document downloaded; `document_read_requested` Document read; `review_value_accepted` Value accepted; `review_value_edited` Value edited; `review_value_rejected` Value rejected; `review_values_counted_in_total` Counted in the document's total; `review_value_added` Value added by a reviewer (B-1); `review_value_removed` Added value removed (B-1); `review_value_more_evidence_requested` More evidence requested; `review_values_bulk_accepted` Values accepted in bulk; `methodology_decision` Methodology decision; `methodology_box_accepted` Methodology box accepted (PR 2 of 4: "<who> accepted N items in <box> in Methodology"); `methodology_prefill` Methodology suggestions; `methodology_prefill_reused` Methodology suggestions reused; `calc_line_decision` Calculation line decision; `company_workbook_located` Company workbook read (BE-11m); `company_value_decision` Company value decision (BE-11c); `quality_finding_resolved` Possible duplicate resolved; `comment_added`, `comment_edited`, `comment_deleted` Comment added / edited / deleted; `signoff_signed` Signed off; `signoff_cancelled` Sign-off cancelled; `request_created`, `request_edited`, `request_sent`, `request_resolved`, `request_withdrawn`, `request_moved` Request created / edited / sent / closed / withdrawn / moved; `request_reply_added`, `request_reply_deleted` Reply added / deleted; `request_people_changed` Request people changed; `request_follow_up` Follow-up sent (BE-10); `request_file_downloaded` Request file downloaded; `request_category_created`, `request_category_renamed`, `request_category_deleted` Category created / renamed / deleted; `workpaper_item_saved` Saved (findings, examinations, requests); `document_decision_saved` Document decision (DA-6: a document withdrawn, restored, marked a duplicate, marked as replacing or as replaced by another document, had such a mark removed, or its note changed; target is the document; older saves of a document still read as `workpaper_item_saved`); `evidence_line_created` Calculation line added; `evidence_line_renamed` Calculation line renamed; `evidence_line_deleted` Calculation line deleted; `evidence_level2_renamed` Fuel renamed; `evidence_level2_deleted` Fuel deleted; `evidence_document_moved` Document moved; `evidence_document_facility_set` Facility chosen; `evidence_folder_created` Folder created; `evidence_folder_renamed` Folder renamed; `evidence_folder_deleted` Folder deleted; `evidence_document_folder_set` Document filed; `workpaper_exported` Workpaper downloaded; `workpaper_copy_downloaded` Saved workpaper downloaded; `task_created`, `task_completed`, `task_cancelled` Task created / completed / cancelled.
Event labels (event type to label), for filter chips: `engagement_created` Engagement created; `engagement_updated` Setup changed; `engagement_archived` Engagement archived; `engagement_member_added` Member added; `engagement_member_removed` Member removed; `document_uploaded` Document uploaded; `document_downloaded` Document downloaded; `document_read_requested` Document read; `review_value_accepted` Value accepted; `review_value_edited` Value edited; `review_value_rejected` Value rejected; `review_values_counted_in_total` Counted in the document's total; `review_value_added` Value added by a reviewer (B-1); `review_value_removed` Added value removed (B-1); `review_value_more_evidence_requested` More evidence requested; `review_values_bulk_accepted` Values accepted in bulk; `methodology_decision` Methodology decision; `methodology_box_accepted` Methodology box accepted (PR 2 of 4: "<who> accepted N items in <box> in Methodology"); `methodology_prefill` Methodology suggestions; `methodology_prefill_reused` Methodology suggestions reused; `calc_line_decision` Calculation line decision; `company_workbook_located` Company workbook read (BE-11m); `company_value_decision` Company value decision (BE-11c); `quality_finding_resolved` Possible duplicate resolved; `comment_added`, `comment_edited`, `comment_deleted` Comment added / edited / deleted; `signoff_signed` Signed off; `signoff_cancelled` Sign-off cancelled; `request_created`, `request_edited`, `request_sent`, `request_resolved`, `request_reopened`, `request_withdrawn`, `request_moved` Request created / edited / sent / resolved / reopened / withdrawn / moved; `request_reply_added`, `request_reply_deleted` Reply added / deleted; `request_people_changed` Request people changed; `request_follow_up` Follow-up sent (BE-10); `request_file_downloaded` Request file downloaded; `request_category_created`, `request_category_renamed`, `request_category_deleted` Category created / renamed / deleted; `workpaper_item_saved` Saved; `evidence_line_created` Calculation line added; `evidence_line_renamed` Calculation line renamed; `evidence_line_deleted` Calculation line deleted; `evidence_level2_renamed` Fuel renamed; `evidence_level2_deleted` Fuel deleted; `evidence_document_moved` Document moved; `evidence_document_facility_set` Facility chosen; `evidence_folder_created` Folder created; `evidence_folder_renamed` Folder renamed; `evidence_folder_deleted` Folder deleted; `evidence_document_folder_set` Document filed; `workpaper_exported` Workpaper downloaded; `workpaper_copy_downloaded` Saved workpaper downloaded; `task_created`, `task_completed`, `task_cancelled` Task created / completed / cancelled.

New events the PR starts writing (target is the engagement): `document_uploaded` (upload and metadata create; metadata `{document_id, via}`), `document_downloaded` (`GET /api/v1/documents/{document_id}/download`), `document_read_requested` (a read run is created). Also in this feed (written by their routes with the engagement as target): `signoff_signed` / `signoff_cancelled` (target: the signed block, line or page), `request_reply_added`, `request_reply_deleted`, `request_file_downloaded` (target: the request) and `engagement_member_added` / `engagement_member_removed` (target: the member, `type: "user"`). There is no member role-change route, so no such event exists. Not in this feed: sign-in and password events, organization and user administration.

## GET /api/v1/engagements/{engagement_id}/activity/export.csv  `[live on staging]`

The same events and filters, streamed as CSV for the audit file.

- Who, filters and errors: as above, minus `cursor` and `limit`.
- Response `200`: `text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="activity-<first 8 of the id>-<YYYYMMDD>.csv"`, `Cache-Control: private, no-store`. Streamed in chunks of 500 events, newest first. Columns: `time_utc, actor, actor_role, actor_kind, event, summary, target_type, target_id, target_name, event_id`. Cells that start with `=`, `+`, `-` or `@` are prefixed with `'` so a spreadsheet does not run them.
- Side effects: none.
- UI notes: use a normal browser download (a link or `window.location`), not `fetch` into memory.

---

## GET /api/v1/engagements/{engagement_id}/activity-log

The Activity log page (`SHOW_NEW_ACTIVITY_LOG`): one row per action, newest first. Same callers and `404` rules as `/activity` (a client user never reads it).

Rows are folded when read; stored events are not changed. One record Accept or its Undo is one row (the per-value events sit under it), a client reply is one row, events of one kind written together are one row with a count, and Setup saves close together are one row.

| Param | Notes |
|---|---|
| `cursor`, `limit` | as on `/activity`; send the same filters with every page |
| `who` | `client`, `ai`, or a team member's user id (`422 invalid_who`). `ai` also finds what a person asked Sustentra's AI to do |
| `step` | `setup`, `documents`, `methodology`, `verification`, `findings`, `requests` (`422 invalid_step`) |
| `from`, `to` | ISO times with an offset; `from` inclusive, `to` exclusive. The page sends the reader's own day boundaries (`422 invalid_date`, `invalid_date_range`) |
| `since_signoff` | `true`: only what came after the latest signature that still stands (a cancelled one does not; a document's Accept is not one). With none, nothing |

```json
{
  "items": [
    {
      "id": "6b0f6c0e-5a0a-4d3a-9a3e-0c1d2e3f4a5b",
      "at": "2027-01-12T10:42:00+00:00",
      "who": { "kind": "team", "name": "Jane Doe", "initials": "JD" },
      "action": "Accepted 13 values",
      "detail": "bill.pdf",
      "step": "Supporting documents",
      "count": 14
    }
  ],
  "next_cursor": "…",
  "shown": 128,
  "total": 1904,
  "summary": { "accepted": 307, "after_edit": 14 },
  "people": [{ "user_id": "…", "name": "Jane Doe", "initials": "JD" }]
}
```

- `shown`, `total`, `summary` and `people` come with the first page only (no `cursor`). `shown` and `total` count rows over the whole log.
- `summary` and `people` are left out when they cannot be read; the list still answers. Where the calculation cannot be run, values on calculation lines are all counted.
- `who.kind` is `team`, `client` (with `company`) or `system` (name "Sustentra's AI").
- `count` is the number of stored events in the row. `detail` may be `""`.
- `summary`: values and answers that stand accepted now, each once; `after_edit` is how many of them are edited now. A removed Methodology row and a value on a calculation line that is gone are not counted. Values on documents are counted as the Evidence tree's `value_totals.accepted` counts them.
- An edit shows old and new values in `detail` where stored review decisions, calculation line decisions or methodology history hold both. The audit log holds no values. A Methodology edit keeps its old value on the history event (`from`) from now on (dropped first, oldest first, when an answer's record is full: it never costs a history event); for an older one it is shown only where the move before it certainly left it standing.
- A save of a document's record that changes a value writes `document_values_edited` (document id and field names, no values). Only this route shows it: `/activity`, its CSV and the organization's audit log leave it out.
- Events of one moment: a cancelled signature sorts below the others.

## GET /api/v1/engagements/{engagement_id}/activity-log/export.csv

Same filters. Columns `time_utc,who,action,detail,step`. Every stored event that matches, not the folded rows, except: the values an Accept or its Undo took back (that action's line says it), a client reply's second event, and an Accept all's total (each of its values has a line). A value an Accept wrote reads "Accepted 1 value", never as edited or typed by the accepter. `who` is `AI` or `Automated check` for the system.

---

## GET /api/v1/engagements/{engagement_id}/evidence-activity  `[live on staging]`

See [supporting-documents.md](supporting-documents.md). Reader access, `cursor` and `limit` (1-100, default 50), `{ items, next_cursor }`. Items: `{ id, event_type, at, actor_name, ...metadata }`.

---

## GET /api/v1/orgs/{org_id}/audit-logs  `[live on staging]`

The organization's audit log (the admin screen): sign-ins, user administration, and the events of every engagement.

- Who: org_admin (own org), provider_admin (any org). org_member gets `403 {"detail": "Forbidden"}`. Another org's id: `404 {"detail": "Organization not found"}`.
- Query (all optional):

| Param | Type | Notes |
|---|---|---|
| `event_type` | string, `^[a-z][a-z0-9_]{1,63}$` | exact event type |
| `user_id` | UUID | events by that user, or about that user |
| `from_date`, `to_date` | `YYYY-MM-DD` | both inclusive, UTC; `from_date` after `to_date` is `422` |
| `cursor` | string, max 512 | send with the same filters |
| `limit` | int 1-100 | default 50 |

- Response `200`:

```json
{
  "items": [
    {
      "id": "6b0f6c0e-5a0a-4d3a-9a3e-0c1d2e3f4a5b",
      "event_type": "user_invited",
      "created_at": "2026-11-29T10:00:00Z",
      "actor_user_id": "5d1c0000-0000-4000-8000-000000000009",
      "actor_role": "org_admin",
      "actor": "Dana Ortiz",
      "target_type": "user",
      "target_id": "5d1c0000-0000-4000-8000-000000000001",
      "target": "Jane Doe",
      "metadata": { "role": "org_member", "source": "invite" }
    }
  ],
  "next_cursor": null
}
```

  `actor` and `target` are display names (`null` when unknown; `"Sustentra"` for a provider admin; `"Unknown user"`; an automatic event shows its own actor name from its metadata). `actor_user_id` is `null` for system events. `metadata` is the event's own small object (ids and counts; never values).
- Errors: `401`, `403`, `404 Organization not found`, `400 Invalid cursor`, `400 Cursor does not match the requested organization or filters`, `422 from_date must not be after to_date`, `422` validation array (bad `event_type` pattern, `limit` out of range).
- Side effects: none.
