# Flows

The main end-to-end sequences as numbered call lists. Paths start with `/api/v1`; `E` is the engagement id, `D` a document id. Each step links the page that holds its full contract. Steps tagged `[merging: PR #n]` are not on staging yet.

Rules for every flow:

- Every call after sign-in carries the session cookie (`credentials: "include"`, same origin). A `401 {"detail": "Not authenticated"}` at any step means the session ended: send the user to sign-in and keep their unsent input.
- Never retry a write blindly. Find the step's idempotency line on its page first.

---

## 1. Sign in

[auth.md](auth.md)

1. `POST /auth/login` with `{email, password, org_slug}` (omit `org_slug` for Sustentra staff). `200` returns `challenge_id`. `401 Invalid credentials` for any failure; `429` with `Retry-After` during a wait after repeated failures.
2. Show the code field. `POST /auth/login/resend` with `{challenge_id}` if the user asks for another code (60 seconds apart, 3 at most). `410` means start again at step 1.
3. `POST /auth/login/verify` with `{challenge_id, code}`. `200` sets the cookie `__Host-session` and returns `{user_id, org_id, role}`. `401 Invalid or expired code` otherwise (3 wrong codes end the challenge: go back to step 1).
4. `GET /auth/me` for the name, role and `org_slug`.
5. `GET /engagements` for the picker (an org_member sees only the engagements they are assigned to; an empty list is normal). For an org_admin also `GET /orgs/{org_id}/users` on the admin screens.
6. Sign out: `POST /auth/logout`.

Password reset: `POST /auth/password-reset/request` (always `200`), then `POST /auth/password-reset/confirm` with the emailed token (`400` bad link, `422` with `violations`). Invite acceptance: `GET /auth/invite/validate?token=` then `POST /auth/invite/accept`; neither signs the user in.

## 2. Open an engagement

1. `GET /engagements/{E}` (`404` if it does not exist or the user is not on it). Show Setup data from `settings`. [engagement-setup.md](engagement-setup.md)
2. In parallel, for the tabs the user can reach: `GET /engagements/{E}/evidence-tree`, `GET /engagements/{E}/methodology-review`, `GET /engagements/{E}/recalculation`, `GET /engagements/{E}/signoffs`, `GET /engagements/{E}/requests/tree?tab=documents`, `GET /engagements/{E}/comments/summary`. Treat each as independent: one failing must not blank the page.
3. Once per session: `GET /reference/recalculation`.
4. Setup autosave: `PATCH /engagements/{E}` with the **complete** `settings` from step 1, edited. Replace local state with the response. Never send a partial `settings`, never send a stale copy: re-fetch step 1 if another tab may have saved.

## 3. Upload, then processing status, then document review, then accept

[supporting-documents.md](supporting-documents.md)

1. `POST /engagements/{E}/document-batches` (optional, for several files) returns `batch_id`.
2. For each file: make a UUID `client_upload_id` once; `POST /engagements/{E}/documents/upload` (multipart: `file`, `client_upload_id`, optional `batch_id`). Retry only with the **same** `client_upload_id`. Errors: `413` too large, `415` type, `409` archived.
3. If the answer has `processing_run`, a read is queued. If not, `POST /documents/{D}/processing-runs`.
4. Poll every 2-3 seconds until done: `GET /engagements/{E}/document-batches/{batch_id}` (stop when `complete` is true) or `GET /engagements/{E}/processing-runs` (stop when no run is `queued`, `in_progress` or `waiting_on_chunks`). A `failed` run carries a plain `error` sentence to show; the user can re-upload.
5. Refresh `GET /engagements/{E}/evidence-tree`; the document appears on a line, in Unassigned, or in Block 1. Move it with `POST /engagements/{E}/documents/{D}/placements` or set its facility with `POST .../documents/{D}/facility` if needed.
6. Open the document: `GET /documents/{D}/extraction-result/latest` (values), `GET /documents/{D}/reviews` (earlier decisions), and the source: `GET /documents/{D}/pages` then `GET /documents/{D}/pages/{n}/image` (PDF/image), or `GET /documents/{D}/content` (spreadsheet/Word/text).
7. Per value: `PUT /evidence/{evidence_id}/fields/{field_name}/review` with the whole `candidate` and `decision` (`accepted`, `edited` with `reviewed_value`, `rejected` with `reviewer_note`, or `needs_more_evidence`). Disable the button while sending. This PUT does **not** refuse a document that is still being read: the UI must wait for the read to finish (step 4) before showing Accept. Only accept-all enforces it (`409 document_processing`). `409 busy_try_again`: retry once.
8. Accept all: `GET /engagements/{E}/documents/{D}/accept-all/preview` to get `would_accept` (label "Accept all N"), then `POST /engagements/{E}/documents/{D}/accept-all` with `{expected_count: N}`. `409 count_changed`: re-run the preview and ask again.
9. Refresh the tree and, if Verification is open, `GET /engagements/{E}/recalculation`.

## 4. Methodology review accept, then reviewer sign-off

[methodology-review.md](methodology-review.md), [comments-and-signoff.md](comments-and-signoff.md)

1. `GET /engagements/{E}/methodology-review` (fields, catalog, `ai`).
2. Optional: `POST /engagements/{E}/methodology-review/prefill`. If the answer has `reused: true`, nothing is running: skip polling and reload step 1. Otherwise poll `GET .../methodology-review/auto-read` and stop on `done`, `failed`, `skipped` or `auto_read: null`; then reload step 1.
3. For each field: `POST .../methodology-review/{field_id}/edit` with `{value}`, or `/reject` with `{reason}`; replace the field's record with the response. Accept is per box: `POST .../methodology-review/boxes/{box}/accept`. `/revert` to go back one step. Optional rows: `POST .../reveal`, `POST .../rows`, `DELETE .../{field_id}`.
4. Mark a row for client follow-up: `POST /engagements/{E}/requests` with `source.origin: "methodology_row"` (flow 6).
5. `GET /engagements/{E}/signoffs`, then `POST /engagements/{E}/signoffs` with `{target_type: "page", target_key: "methodology_review", action: "sign"}`. `409 already_signed` carries `current`: use it.
6. Any later methodology decision makes the sign-off `stale` (`stale_parts` contains `methodology`): re-read `GET .../signoffs` after each decision and show "signed, needs review again".

## 5. Verification line decisions, then sign-off and stale

[verification.md](verification.md), [comments-and-signoff.md](comments-and-signoff.md)

1. `GET /engagements/{E}/recalculation` (Results; check `gwp_blocked` first).
2. Open a line: `GET /engagements/{E}/recalculation/lines/{line_key}/trace` (working) and `GET /engagements/{E}/calculation-lines/{line_key}/schedule` (values by month).
3. Decide on a choice: `POST /engagements/{E}/calculation-lines/{line_key}/choices/{choice_id}` with `{action: "choose", option_id}`. Decide on an input: `POST .../inputs/{input_id}/{side}` with `{action: "edit", value, unit}` (or `accept`, `reject`, `revert`). A `409` with `code` means the working would not take it: show the sentence; `state_changed`: reload step 2.
   To let the reviewer try values first, `POST /engagements/{E}/recalculation/lines/{line_key}/preview` with `{changes: [...]}` (the same bodies, as a list) returns the line's trace and the category and scope totals as they would be, and saves nothing; Accept then posts the same changes through the routes above and gets the same numbers.
4. Reload step 1 and step 2: totals changed.
5. Findings and examinations: `PUT /engagements/{E}/workpaper-items/finding/{key}` with the full payload ([workpaper-and-output.md](workpaper-and-output.md)).
6. Sign off a line (`calc_line`), a block (`verification_block`) or the page (`verification`): `POST /engagements/{E}/signoffs`.
7. Stale: any later change to values, calculation-line decisions, methodology decisions, Setup numbers or document placement makes Verification sign-offs `stale`. After every such action call `GET /engagements/{E}/signoffs` and show `stale_reason`. A stale sign-off is still the current one, so `POST .../signoffs` with `action: "sign"` answers `409 already_signed` (with `current`, which shows `stale: true`). To sign again, cancel first (`action: "cancel"`), then sign.
8. Download: `GET /engagements/{E}/export`.

## 6. Create a request, the client replies with a file, save or replace, arrivals banner, accept values

[requests.md](requests.md)

1. Raise: `POST /engagements/{E}/requests` with a client-made `id`, `type`, `whatIsNeeded`, `source`, `category`. It is a draft (`not_yet_sent`). Edit text with `PATCH .../requests/{ask_id}` while it is a draft.
2. Send: `POST /engagements/{E}/requests/send` with `{askIds}`. `200` returns `requestNumber`. This marks it sent; it does not email anyone. Reload `GET /engagements/{E}/requests/tree?tab=...`.
3. The client replies with a file. The client portal (`[merging: PR #399]`, see [client-portal.md](client-portal.md)) lets the client reply with `POST /api/v1/portal/engagements/{E}/requests/{ask_id}/replies`; team members can also post replies themselves. `[live on staging]` `POST /engagements/{E}/requests/{ask_id}/replies` (multipart `body`, `files`, header `Idempotency-Key`). Show the thread: `GET .../requests/{ask_id}/thread`; show a file with `GET .../replies/{reply_id}/files/{file_id}/preview` or `/download`.
4. `[live on staging]` Ask where it belongs: `GET .../replies/{reply_id}/files/{file_id}/placement-suggestions` (if `ai_pending` is true, ask again later).
5. `[live on staging]` Save: `POST .../files/{file_id}/save` with `{folder_key}`, or replace: `POST .../files/{file_id}/replace` with `{document_id}`. `201` returns the new `document_id`; if `document.processing_run` is null, `POST /documents/{document_id}/processing-runs`. `409 already_placed` means it was already done: reload.
6. `[live on staging]` Banner: `GET /engagements/{E}/evidence/arrivals?since=<last seen>` on Supporting documents; "Dismiss" is `POST /engagements/{E}/evidence/arrivals/dismiss`.
7. Accept values: open the document (flow 3, steps 6-8): `GET .../accept-all/preview`, then `POST .../accept-all` with `expected_count`. Wait for the first read to finish before accepting (`409 document_processing`).
8. Close the request: `POST .../requests/{ask_id}/resolve` (optional `link`, `note`). `409` if it was not sent or is already closed.

## 7. Comment on a box

[comments-and-signoff.md](comments-and-signoff.md)

1. On opening a screen: `GET /engagements/{E}/comments/summary` for the badge counts.
2. Open a box: `GET /engagements/{E}/comments?target_type=calc_line&target_key=<key>`.
3. Post: `POST /engagements/{E}/comments` with `{target_type, target_key, body}`. A double click within 10 seconds returns the same comment (`200`).
4. Edit (author only): `PATCH .../comments/{comment_id}` with `{body}`. See history: `GET .../comments/{comment_id}/versions`.
5. Delete (author or org admin): `DELETE .../comments/{comment_id}`; the comment comes back as a tombstone (`deleted: true`).
6. To notify someone, create a task instead: `POST /orgs/{org_id}/tasks` with `target` ([tasks-and-notifications.md](tasks-and-notifications.md)).

## 8. Activity log

[activity-log.md](activity-log.md)

1. `[live on staging]` `GET /engagements/{E}/activity?limit=50` (add filters `types`, `user_id`, `from`, `to`, `target_type`, `target_id`).
2. "Load more": the same call with the same filters plus `cursor=<next_cursor>` until `next_cursor` is `null`. A changed filter means a new list: drop the cursor (`400 cursor_mismatch` otherwise).
3. Export: navigate to `GET /engagements/{E}/activity/export.csv` with the same filters (a normal download).
4. Until PR #396 merges: `GET /engagements/{E}/evidence-activity` for Evidence changes, and the organization's `GET /orgs/{org_id}/audit-logs` for admins.

## 9. Invite a person to an engagement

[members-and-invites.md](members-and-invites.md)

1. `POST /orgs/{org_id}/invites` with `{email, role, first_name, last_name, engagement_ids}` (org_admin). For an `org_member`, `engagement_ids` is what they will see. `409` if the email exists, `422` for seats.
2. The invited person opens the link: `GET /auth/invite/validate?token=`, then `POST /auth/invite/accept` and signs in (flow 1).
3. Later: add to another engagement with `POST /engagements/{E}/members` with `{user_id}` (org_admin, or a member of that engagement); remove with `DELETE /engagements/{E}/members/{user_id}`. People pick from `GET /orgs/{org_id}/members`.
