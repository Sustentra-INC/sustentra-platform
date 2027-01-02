# Comments and sign-off

Team-internal comments on any box, block or line, and the reviewer's sign-off on a page, a verification block or a calculation line. All routes are `[live on staging]`.

Conventions for both groups:

- Paths start with `/api/v1/engagements/{engagement_id}/...`. Reads: org_admin, org_member (if assigned), provider_admin. Writes: org_admin and org_member; provider_admin gets `403 {"detail": "Forbidden"}`.
- Errors are **codes**: `{"detail": "<code>"}`. For every route here: `404 engagement_not_found` (another org's, unknown, or, for an org_member, an engagement they are not assigned to) and, on writes, `409 engagement_archived`. Reading an archived engagement works.
- These are team-internal. A client (portal) user must never be given these routes.

---

## Comments

A comment is a note to yourself or colleagues on a Methodology review or Verification item. The record is kept: an edit adds a version, a delete is a tombstone (the row stays; its text is hidden).

Targets: `target_type` is one of `methodology_field`, `methodology_section`, `calc_line`, `verification_block`, `document`, `data_point`, `page`, `calc_box`, `request`. `target_key` is 1-200 characters of `A-Za-z0-9_:.-/` (no `..`): for `methodology_field` the field id, for `calc_line` the line key, for `document` the `document_id` (must be a document of this engagement the caller can see: `404 document_not_found`), otherwise your own stable key for the box or block.

**Team-only note on a request (`request`, DA-1).** Post `{"target_type": "request", "target_key": "<ask id>", "body": "..."}` with the request's id (the `id` of the item in `GET …/requests`, for example `ASK-1`; Methodology follow-ups are `ASK-METH-...`). On create the request must be a request of this engagement, in any state (a draft, sent, resolved or withdrawn request all take notes): `404 request_not_found` (no such id here, including another engagement's or another org's request), `422 invalid_target_key` (not a safe key; a request id containing `..` can never take notes, because `..` is refused for every comment key). A key that passes the comment key rules but is not a possible request id (it must start with a letter or digit, for example `-x` or `a/b`) is `404 request_not_found`; request id validation itself is unchanged. The check comes after the double-submit check, so a repeat costs no lookup. Thread: `GET …/comments?target_type=request&target_key=<ask id>`; the badge: `GET …/comments/summary` now includes `request` targets (live notes only). Edits, versions, tombstones, the 200-an-hour create limit, the audit events (ids and target, never the body) and the guards are the same as for every comment. A note is stored beside the request, never in it: a client never sees one (the portal's lists, threads and replies carry no note; a client user calling any comment route gets `404`), and a note on a request does not change the request, its status or its thread. The activity feed says "added a comment on a request". Replaces the `EvidenceRequests.tsx` TODO for a team-only note on a request.

**Notes on a box of a calculation line (`calc_box`, BE-11j).** Every box of a line's panel (each block of its trace) has its own thread. Do not build the key: the trace endpoint returns it as `notes_key` on every block, and you post it exactly as given (`null` only when a block id is so long the key would not fit; that box takes no notes). For the record, it is `<sha1 hex of the line key>:<block id>`, the id escaped one-to-one into the key charset (`-` plus two hex digits of each UTF-8 byte, for `-` itself, every character outside `A-Za-z0-9_:./` and the second of two dots; `emissions.CO2#2` is `emissions.CO2-232`), so no two blocks share a thread. On create the key is checked against the line's current trace for this engagement: `422 invalid_target_key` (not that shape), `404 calc_line_not_found` (no such line here, including another engagement's line), `404 calc_box_not_found` (the line has no such block, or cannot be traced), `409 category_locked` (a BE-14 locked line has no panel). The check reads the boxes kept by the last trace read (valid while nothing the engagement is built from changes), so it is cheap after a panel was opened; it comes after the double-submit check. List and summary work as for any target (`?target_type=calc_box&target_key=...`). Edits, deletes, the audit events and the guards are the same as for every comment (a client user gets 404). The activity feed says "added a comment on a box of a calculation line" and filters with `target_type=calc_box`. The trace endpoint carries each box's live note count as `notes_count` (see [verification.md](verification.md#get-apiv1engagementsengagement_idrecalculationlinesline_keytrace)), never a note's text.

**Moved examination notes (migration 0054).** Notes that used to live inside a Verification examination (`note` and `notes[]` of the `examination` workpaper item) were moved here as comments. A calculation line's own examination (`vr:calc:<line key>`) became a `calc_line` note on that line key (the one its Notes button uses); a facility's (`vr:<line>:<facility>`) became a `data_point` note, keyed by the examination key (`dataPointId`, e.g. `vr:<line key>:<facility id>`) when it already fits the key charset, else `dp:<sha1 hex of the key>`; a thread under a `dp:` key shows only in the engagement-wide list, since the page cannot build that key). Recognise one by its body: the first line is `[Moved from the examination note]`, then a blank line, then the note (a text over 5000 characters ends `…(truncated)`; the full text is still in the workpaper item). They are normal comments in every other way (edit, delete, versions). Author is the person who saved the examination when known, else the name that was recorded, else `Unknown author`; `created_at` is when the note was saved. The audit event is `examination_note_moved`, written by the migration.

**Rate limit (all comment creates).** At most 200 new comments an hour per person: `429 too_many_comments` with `Retry-After: 60`.

Comment object:

```json
{
  "id": "b3c40000-0000-4000-8000-000000000001",
  "engagement_id": "7c3f0000-0000-4000-8000-000000000010",
  "target_type": "calc_line",
  "target_key": "s1:stationary:natural-gas:fac-kc01",
  "body": "Check the unit on the March bill.",
  "author_user_id": "5d1c0000-0000-4000-8000-000000000001",
  "author_name": "Jane Doe",
  "author_initials": "JD",
  "created_at": "2026-11-29T10:00:00Z",
  "edited": false,
  "edited_at": null,
  "deleted": false,
  "deleted_at": null,
  "deleted_by": null
}
```

`body` is `null` once deleted. `author_user_id` can be `null` if the author was erased. `author_initials` are the initials the engagement's Setup team gives that name, as sign-off stamps have them (`""` when the name has no letter).

### GET /api/v1/engagements/{engagement_id}/comments  `[live on staging]`

- Who: readers. Query: `target_type`, `target_key` (both optional filters; invalid values are `422` codes), `limit` (1-1000, default 500).
- Response `200` (oldest first):

```json
{ "items": [ <comment> ], "total": 7, "truncated": false }
```

`total` counts the live (not deleted) comments matching the filters, whatever the limit. `truncated: true` means older comments were left out (the newest are always returned). Deleted comments are in `items` (as tombstones) but not in `total`.
- Errors: `422 invalid_target_type`, `422 invalid_target_key`.

### GET /api/v1/engagements/{engagement_id}/comments/summary  `[live on staging]`

Live counts per target, for the comment badges.

- Who: readers. Response `200`: `{ "items": [ { "target_type": "calc_line", "target_key": "s1:…", "count": 2, "latest_created_at": "2026-11-29T10:00:00Z" } ] }` (only targets with at least one live comment).

### POST /api/v1/engagements/{engagement_id}/comments  `[live on staging]`

- Who: writers.
- Body (unknown fields rejected): `{ "target_type": "calc_line", "target_key": "s1:stationary:natural-gas:fac-kc01", "body": "Check the unit on the March bill." }`. `body` is trimmed, 1-5000 characters, no NUL.
- Response `201`: the comment. `200` (the comment that is already there) when the same author sent the same text to the same target within 10 seconds.
- Errors: `422 invalid_target_type`, `invalid_target_key`, `invalid_body`; `404 document_not_found`.
- Side effects: audit `comment_added` (ids and target; never the text).
- Idempotency: a double submit within 10 seconds is deduplicated. After that, it is a new comment.

### PATCH /api/v1/engagements/{engagement_id}/comments/{comment_id}  `[live on staging]`

- Who: writers; **the author only**. Body: `{ "body": "new text" }`. Response `200`: the comment (`edited: true`, `edited_at` set). Unchanged text: returns it as it is, no new version.
- Errors: `403 not_author`, `404 comment_not_found`, `409 comment_deleted`, `422 invalid_body`.
- Side effects: audit `comment_edited`; a new version is stored.

### DELETE /api/v1/engagements/{engagement_id}/comments/{comment_id}  `[live on staging]`

- Who: writers; the author or an org admin. Response `200`: the comment as a tombstone (`deleted: true`, `body: null`). Deleting a deleted comment returns it unchanged.
- Errors: `403 not_author_or_admin`, `404 comment_not_found`.
- Side effects: audit `comment_deleted`.

### GET /api/v1/engagements/{engagement_id}/comments/{comment_id}/versions  `[live on staging]`

Every body the comment had.

- Who: readers. Response `200`: `{ "comment_id": "…", "deleted": false, "items": [ { "version": 1, "body": "…", "created_at": "…", "created_by": "5d1c…" } ] }`. `body` is `null` in every version once the comment is deleted.
- Errors: `404 comment_not_found`.

---

## Sign-off

The reviewer signs a **target**: a page (`methodology_review` or `verification`), a verification block, or a calculation line. Signing and cancelling are add-only events. Anyone with write access may sign (no role is assigned; the same person may be preparer and reviewer). Several people may sign one target (PRO-79): each once, each cancelling only their own, and each signature reads stale or not on its own. A `calc_line` is the exception: it is accepted once; another person's `sign` is `409 already_signed` until that one needs review again, when theirs replaces it. The state lists the standing ones in `signatures` (signing order; `name`, `initials`, `user_id`, `at`, `mine`, `stale`, `stale_reason`, `stale_parts`); `by`, `at` and `stale` are the latest one's. The `role` is `"reviewer"`, except the Accept of Findings and conclusions (`findings-page.md`) and a summary document's Accept (`"preparer"`, PRO-62, see the changelog). A `reviewer` sign-off on a summary document needs that Accept (`409 document_not_accepted`); the Accept lapses when the document's reading changes, or a reviewer edits or rejects one of its values or a Methodology fact quoted from it (PRO-163).

A sign-off goes **stale** when anything it depends on changed after it was signed. It is never removed; the UI shows it as "signed, needs review again". Parts a target depends on (`stale_parts` codes): the Methodology page depends on `methodology` only; the Verification page, its blocks and the lines depend on `values`, `lines`, `methodology`, `settings`, `documents` and `rules`. For the page and blocks these are engagement-wide. A `calc_line` signature takes each part of that line alone: its records, documents and their placement, decisions, factors, GWP and share, its sites' facility entries, its company figure and what its company column shows (each value, unit, source document and state, after the rules for withdrawn, replaced and duplicate files); the reporting period, Methodology answers (the per-scope factor source rows go by the lines they apply to), other counted settings, engagement-wide company values, a decision on a document no line can be found for and the rules version still count for every line. A line signed before this keeps the engagement-wide comparison until it is signed again. Comments and requests do not count, nor do Setup contacts, team, regulation text and similar fields that cannot change a number. A `calc_line` signature also keeps the line's total as Results answered it, and reads stale (`lines`) once the screens show another figure or it moved by 0.01 t or more, whatever moved it (a deploy included, open flag 356), or when it cannot be checked. A signature stored before totals were kept is read by its parts only.

Targets: `target_type` is `page`, `verification_block`, `calc_line` or `evidence_line` (a calculation line's supporting documents, PRO-77). `target_key`: 1-200 characters of `A-Za-z0-9_:.-`. For `page` it must be `methodology_review`, `verification` or `findings_and_conclusions` (which also takes an Accept, see `findings-page.md`); for `calc_line` a line key of this engagement (a sign on an unknown line is `404 line_not_found`; cancelling a line deleted since is allowed); for `verification_block` your own stable key. For `evidence_line` it is a line key of this engagement: signing needs values on the line with none left to review, "needs more evidence" counting as left and a rejected value not (`409 line_not_reviewed`), and it depends only on that line's accepted values (`stale_parts: ["values"]`).

State object:

```json
{
  "target_type": "page", "target_key": "methodology_review", "role": "reviewer",
  "signed": true,
  "by": { "name": "Claire Quinn", "initials": "CQ", "user_id": "5d1c0000-0000-4000-8000-000000000001" },
  "at": "2026-11-29T10:00:00.123456Z",
  "stale": false, "stale_reason": null, "stale_parts": []
}
```

`by` is `null` when the latest event is a cancel (`signed: false`). `initials` is `""` when the name has no letter (show the name). `stale_reason` is text such as `"methodology"` or `"values, documents"`; `stale_parts` are codes from `methodology`, `values`, `lines`, `settings`, `documents`.

### POST /api/v1/engagements/{engagement_id}/signoffs  `[live on staging]`

- Who: writers.
- Body (unknown fields rejected): `{ "target_type": "page", "target_key": "methodology_review", "action": "sign", "note": "Reviewed with Dana" }`. `action` is `sign` or `cancel`. `note` optional, at most 500 characters (trimmed; empty becomes null).
- Response `201` (for both sign and cancel): the target's new state.
- Errors (codes):

| Status | `detail` | When |
|---|---|---|
| 404 | `line_not_found` | signing a `calc_line` or `evidence_line` the engagement does not have |
| 503 | `figure_unavailable` | signing a `calc_line` while the recalculation fails or shows no figures, while no GWP set is chosen and the line shows no total, or while the line's own inputs cannot be compared |
| 409 | `line_not_reviewed` | signing an `evidence_line` with no values, or values left to review |
| 409 | `already_signed` | this person has already signed. The body also carries the current state: `{"detail": "already_signed", "current": <state>}` |
| 409 | `not_signed` | cancelling with no sign-off of one's own standing |
| 409 | `partly_read_documents` | C-1: `sign` (not `cancel`) on the Verification page, a block or a calculation line while a visible, not set-aside document was read only in part and nobody resolved it. The body also lists them: `{"detail": "partly_read_documents", "documents": [{document_id, file_name, reason}]}`. The Methodology page's sign-off is not held back |
| 422 | `invalid_target_type`, `invalid_target_key`, `invalid_action`, `invalid_note` | |

- Side effects: audit `signoff_signed` / `signoff_cancelled` (target and role; never the note or a file name). The signer's initials come from the Setup engagement team (matched by email, then name), else are derived from the name. The values the sign-off depends on are fingerprinted under the engagement lock in the same transaction.
- Idempotency: two clicks give one event and one `409`; treat `already_signed` / `not_signed` as "state is already what you wanted" and use the `current` state from the body. **A person's own stale sign-off is signed again by one `sign`:** the `cancelled` and `signed` events are written together, or neither is (open flag 176).
- UI notes: the Sign off button on Methodology review and Verification, and on a calculation line.

### GET /api/v1/engagements/{engagement_id}/signoffs  `[live on staging]`

The current state of every target that has ever had an event (cancelled ones come back with `signed: false`).

- Who: readers. Response `200`: `{ "items": [ <state> ] }`.
- UI notes: call on opening Methodology review or Verification, and again after any change that could make a sign-off stale (the response recomputes `stale`).

### GET /api/v1/engagements/{engagement_id}/signoffs/history  `[live on staging]`

- Who: readers. Query: `target_type`, `target_key` (optional filters; invalid values `422` codes). At most 5000 events, oldest first.
- Response `200`:

```json
{ "items": [ { "id": "d5e60000-0000-4000-8000-000000000001", "target_type": "page", "target_key": "methodology_review", "action": "signed", "role": "reviewer",
               "user_id": "5d1c0000-0000-4000-8000-000000000001", "name": "Claire Quinn", "initials": "CQ", "note": null, "at": "2026-11-29T10:00:00.123456Z" } ] }
```

`action` is `signed` or `cancelled` (note: past tense, unlike the POST body).
