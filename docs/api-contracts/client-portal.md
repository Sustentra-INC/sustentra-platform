# Client portal (BE-8)

Tag for every route on this page: `[merging: PR #399]`. Do not call them until the PR is merged and deployed.

Two parts:

1. **Team side** (`/api/v1/engagements/{engagement_id}/client-contacts/...`): the audit team gives a client contact access, resends the invite, or removes access. Plus the derived `portal` status on each client contact.
2. **Client side** (`/api/v1/portal/...`): the only routes a `client` user can use, for Debo's portal UI.

All errors are `{"detail": "<code>"}`. All writes need the same-origin rule and cookie described in the [README](README.md#base-url-and-authentication).

An answer a contact sent by email and a team member recorded ([requests.md](requests.md#email-as-the-fallback-for-a-contact-without-portal-access)) shows in the thread with `kind: "client"`, `mine: false` and an `authorName` that says who recorded it. Its files are shown only to the client whose address it was recorded from (kept as a hash on the audit event); answers recorded before that was kept show no files to any client.

`replyCount` and `fileCount` count only what the caller sees in the thread: another contact's upload lines, files-only replies and files are not counted.

## The client role

- A client is a user of the auditor's organization with role `client`. One email is one user: an email that already belongs to a team user cannot be invited as a client (`409 email_is_team_user`). A client user can never be org_admin or org_member.
- A client can be on several engagements (one membership per engagement, `access: client`).
- Sign-in is the normal password + email code flow ([auth.md](auth.md)). The invite email says where to set the password. `GET /api/v1/auth/me` returns `role: "client"` and `home: "/portal"`: send the user to the portal.
- **Central denial.** For a `client` session, every route outside `/api/v1/portal` (and `GET /api/v1/auth/me`, `POST /api/v1/auth/logout`, and the public sign-in routes) answers `404 {"detail": "not_found"}`. Treat `404 not_found` on a client session as "this is not for you". The portal routes themselves answer `404 not_found` to team users and provider admins.
- Access is checked on every request: removing a client's access takes effect on their next call, with a live session. A client who loses their last engagement is signed out (sessions end) and gets 401 afterwards.
- The reverse also holds: inviting a team user (`POST /api/v1/orgs/{org_id}/invites`, and bulk) with the email of a client of any organization is refused (`409`, `detail: "email_is_client_user"`; in bulk the row is `already_member`).
- Reactivating a suspended client (`POST /api/v1/orgs/{org_id}/users/{user_id}/reactivate`) counts toward the cap: `422 {"detail": "client_limit_reached"}` when the org already has 200.
- Clients take no paid team seat. An organization may have at most 200 client users (invited or active): the 201st is `422 client_limit_reached`.

---

## Team side

Who may call: org_admin, or an org_member on the engagement (a writer). provider_admin gets `403 Forbidden`. Another org's or unknown engagement: `404 engagement_not_found`.

### POST /api/v1/engagements/{engagement_id}/client-contacts/{contact_id}/invite

`contact_id` is the `id` of an entry of `settings.clientContacts[]`. No body. Uses the contact's email; creates the client user, or adds this engagement to an existing client user. Sends the invite email (no values in it) after the response.

Response `201` (new access) or `200` (the contact already had live access: nothing changed, nothing sent):

```json
{ "contactId": "c1f0...", "portal": { "status": "invited", "userId": "5d1c...", "invitedAt": "2026-11-30T09:00:00.000Z", "lastLoginAt": null } }
```

Errors: `404 contact_not_found`, `422 contact_email_required` (no or invalid email), `409 email_is_team_user` (the email belongs to a team user or provider staff of **any** organization: one email is one user), `409 client_suspended`, `409 portal_access_for_other_email` (the contact's email was edited after the invite: remove access first), `422 client_limit_reached`, `409 engagement_archived`, invite quota errors as for org invites (429).

Side effects: audit `client_invited` (`contact_id`, `user_id`, `new_user`); invite email.

### POST /api/v1/engagements/{engagement_id}/client-contacts/{contact_id}/invite/resend

No body. A new invite link for a contact who has not accepted; earlier links stop working. Response `200`: same shape as invite.

Errors: `404 contact_not_found`, `404 invite_not_found` (no live access), `409 already_accepted`, `409 engagement_archived`.

### DELETE /api/v1/engagements/{engagement_id}/client-contacts/{contact_id}/access

Removes the contact's access to this engagement. Response `204`, no body. Works on an archived engagement and for a contact already removed from Setup. Already revoked: `204`, no change.

Errors: `404 no_portal_access` (never given access), `404 engagement_not_found`.

Side effects: the client loses access on their next request; if this was their last engagement their sessions end and an unaccepted invite link stops working. Audit `client_access_revoked` (`contact_id`, `user_id`, `sessions_revoked`, `reason: "admin"`).

**Automatic revocation.** `PUT/PATCH` on the engagement's `settings` (Setup save) revokes access when a contact is removed from `clientContacts` (`reason: "contact_removed"`) or when its email changes (`reason: "contact_email_changed"`). After an email change, invite the contact again to give the new address access.

### The `portal` object on client contacts

`GET /api/v1/engagements` and `GET /api/v1/engagements/{engagement_id}` (and the update responses) add `portal` to each entry of `settings.clientContacts[]`. It is derived, never stored in settings, so do not send it back in a Setup save:

```json
{ "status": "none | invited | active | revoked", "userId": null, "invitedAt": null, "lastLoginAt": null, "lastDoneAt": null }
```

`lastDoneAt` (BE-8b, additive): when this contact's client user last pressed **Done** on this engagement, as an ISO time; `null` if never (or never invited). The Requests tree and the arrivals feed do not change.

`none`: never invited. `invited`: live access, invite not accepted. `active`: live access, signed in at least once. `revoked`: access removed, or the client user suspended.

---

## Client side

Who may call: a `client` user with a live membership of the engagement in the path. A team user, a client of another engagement, another org's client, or an unknown id: `404`. All routes below are under `/api/v1/portal`.

### GET /api/v1/portal/engagements

```json
{ "items": [ {
  "id": "7a1e...", "name": "Kent Cannery FY2025", "clientName": "Kent Cannery",
  "periodStart": "2025-01-01", "periodEnd": "2025-12-31", "status": "active",
  "auditorName": "Example Audit LLP", "lastDoneAt": null } ] }
```

`lastDoneAt` (BE-8b, additive): when **this client** last pressed Done on that engagement (ISO time), `null` if never. Use it for "You marked this done on ...".

### GET /api/v1/portal/engagements/{engagement_id}/requests

Requests that were **sent**, grouped by category. A draft (`not_yet_sent`) is never listed. A request sent and later withdrawn is listed with status `withdrawn`; a draft withdrawn before it was sent is never listed.

```json
{ "engagementId": "7a1e...", "groups": [ { "key": "s1:stationary:natural-gas", "label": "Natural gas", "requests": [ {
  "id": "ASK-1", "requestNumber": 1, "title": "Kent boiler gas invoices", "text": "Please send ...", "type": "document",
  "status": "requested", "createdAt": "2026-11-28T10:00:00.000Z", "sentAt": "2026-11-28T10:05:00.000Z",
  "lastActivityAt": "2026-11-28T11:02:00.000Z", "replyCount": 2, "fileCount": 1 } ] } ] }
```

`status` values are those of [requests.md](requests.md) minus the draft state (`requested`, `replied`, `resolved`, `withdrawn`, as derived there). Errors: `404 engagement_not_found`.

### GET /api/v1/portal/engagements/{engagement_id}/requests/{ask_id}/thread

```json
{ "request": { "...": "same object as in the list" },
  "replies": [ {
    "id": "9b2c...", "kind": "team | client | system", "authorName": "Ana Cruz", "mine": false,
    "body": "Thanks, please also send March.", "createdAt": "2026-11-28T11:00:00.000Z",
    "files": [ { "id": "f1...", "name": "gas_mar.pdf", "type": "application/pdf", "size": 120331, "pageCount": 2 } ] } ] }
```

Oldest first. Team comments (BE-2), reviewer notes, decisions, values and calculations never appear. A system line has `kind: "system"`, `authorName: null`, `body: "Saved by the audit team"`, no files and no internal paths. Deleted replies are omitted. Errors: `404 engagement_not_found`, `404 request_not_found` (unknown, a draft, or never sent: the same answer).

### POST /api/v1/portal/engagements/{engagement_id}/requests/{ask_id}/replies

Multipart form: `body` (text), `files` (0 to 10). Optional header `Idempotency-Key` (send one UUID per submit attempt; a retry returns the first reply with `200`). Same limits and validation as the team's reply route ([requests.md](requests.md), BE-6).

Response `201` (`200` for a repeated key): one reply object as in the thread, with `kind: "client"` and `mine: true`.

Errors: `404 engagement_not_found`, `404 request_not_found` (draft or unknown), `409 request_withdrawn` (the request was withdrawn), `409 engagement_archived`, `409 idempotency_key_reused`, `413 file_too_large`, `415 unsupported_type` (also for macro-enabled Office files), `422 invalid_body`, `empty_reply`, `too_many_files`, `empty_file`, `invalid_file_name`, `invalid_idempotency_key`, `429 too_many_uploads` (the shared 50-files-per-hour budget; `Retry-After` in seconds); a replay with the same `Idempotency-Key` returns the first reply with `200` before this check, and uses no budget). A resolved request still takes a reply.

Side effects: audit `client_reply_added` (`ask_id`, `reply_id`, `file_count`; none for a repeated key). BE-10 `[merging: PR #412]`: the request's assignees and the person who raised it get a `request_reply` notification (and a single email per ten minutes); nobody is told for a repeated key.

### Reply files: download, preview, page image

- `GET /api/v1/portal/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/download`
- `GET /api/v1/portal/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/preview`
- `GET /api/v1/portal/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/pages/{n}/image`

Same behavior and errors as the team's routes ([requests.md](requests.md)), allowed only for requests that were sent, on the client's own engagements. A download writes no activity event for the client. Errors: `404 engagement_not_found`, `404 request_not_found`, `404 file_not_found|file_missing|page_not_found`, `415 preview_not_available`, `422 pdf_unreadable|page_unrenderable`.

### POST /api/v1/portal/engagements/{engagement_id}/uploads

A general upload (not tied to a request). With `inquiry_line_id` it is tied to that Inquiry line ([inquiry.md](inquiry.md#the-clients-side); `404 line_not_found`). The client's own lines: `GET .../engagements/{engagement_id}/inquiry`, same page. Multipart form: `files` (1 to 10), optional `client_upload_id` (a UUID; sending the same one again is a replay: no second copy, no second event). Each file is checked first (type, size, content); then stored as a document tagged `uploaded_by_client`, queued for the normal reading, and filed in the Evidence tree's **"Uploaded by client"** folder (a Supporting documents node, `kind: "client_uploads"`, `feedsCalculation: false`). A reviewer can move a document from there onto a line.

Response `201`:

```json
{ "items": [ { "id": "d41c...", "name": "invoice.pdf", "type": "application/pdf", "size": 120331,
               "uploadedAt": "2026-11-30T09:12:00.000Z", "uploadedByClient": true } ] }
```

Errors: `404 engagement_not_found`, `409 engagement_archived`, `422 no_files`, `422 too_many_files`, `422 invalid_client_upload_id`, `422 invalid_file`, `413 file_too_large`, `415 unsupported_type` (these three as the other upload routes), `415 unsupported_type` also for macro-enabled Office files (`.xlsm`, `.xlsb`, `.docm`, `.pptm`, and similar, or any Office package holding a macro project, whatever its name), `429 too_many_uploads` (more than 50 files per client per hour, **counting general uploads and reply files together**; has a `Retry-After` header in seconds), `503 upload_failed` (storage, the filing or the audit write failed: the files of this request were removed and nothing was recorded; the client may retry the whole upload, ideally with the same `client_upload_id`).

Side effects: audit `client_upload` (`document_ids`, `file_count`; none for a replay). BE-10 `[merging: PR #412]`: the engagement's team gets a `client_upload` notification (one email per ten minutes).

### Notifications (BE-10)  `[merging: PR #412]`

A client's own notifications: a request sent to them, a team reply, a follow-up. Only those of engagements the client still has access to (a revoked client reads none of that engagement's). Kinds and texts: [tasks-and-notifications.md](tasks-and-notifications.md#request-notifications-be-10--merging-pr-412).

- `GET /api/v1/portal/notifications`: query `unread_only` (bool), `limit` 1-100 (default 20), `offset`. Response `200`:

```json
{
  "items": [
    { "id": "b3c40000-0000-4000-8000-000000000002", "kind": "request_follow_up", "title": "Follow-up: Gas bill, Aug 2025",
      "link": "/portal?e=7c3f0000-0000-4000-8000-000000000010&ask=ASK-1", "engagementId": "7c3f0000-0000-4000-8000-000000000010",
      "askId": "ASK-1", "readAt": null, "createdAt": "2026-11-30T10:00:00.000Z" }
  ],
  "unreadCount": 2
}
```

- `POST /api/v1/portal/notifications/{notification_id}/read`: no body; response `200`: the notification with `readAt` set. Idempotent. `404 notification_not_found` (unknown, malformed, another client's, or of an engagement the client lost).
- `POST /api/v1/portal/notifications/read-all`: no body; response `200`: `{ "updated": 2 }`. Idempotent.

Errors: `401` (no session), `404` for a team user (the portal is for clients), `422` validation array (`limit`, `offset`). No email status is shown to a client.

The email a client gets says only "Your audit team has sent you a request." (or "replied to" / "is following up on") with a link to `/portal?e=<engagement_id>&ask=<ask_id>`; no request title, value or file name.

**Hook for other client actions.** `client_portal_service.on_client_activity(db, engagement, user, kind=..., ask_id=None)` is the one function that turns a client's action into team notifications. It writes the in-app rows and **returns the emails**, which the route passes to `request_notification_service.schedule_emails(background, sessions, sender, org_id, emails)` so they go out after the commit. `kind` is `reply` (with `ask_id`), `upload` or `client_done` (BE-8b: "<client name> has finished uploading for <engagement>").

### POST /api/v1/portal/engagements/{engagement_id}/done

The client's **Done** button (BE-8b). The label on the page is "Done", never "I'm done". After a `200` show "All files received. <auditorName> has been notified. You can close this page." Who may call: a `client` user with a live client membership of the engagement; anyone else (a team user, another client, another org's client, a revoked client, an unknown id) gets `404`.

Body: optional JSON, `{}` or none is fine.

```json
{ "note": "That is everything for the boiler." }
```

`note`: optional text, at most 2000 characters, trimmed; a blank note is no note. It is stored for the team and never written to the audit log. Other fields are ignored. The note is client-typed text: **escape it wherever it is shown** (never insert it as HTML). Nothing returns it yet.

Response `200`:

```json
{ "doneAt": "2026-11-30T14:05:09.123Z", "uploadsSinceLastDone": 3, "repliesSinceLastDone": 1 }
```

`uploadsSinceLastDone`: files this client uploaded (general uploads and reply files) to this engagement since their previous Done (since the start for a first Done). `repliesSinceLastDone`: replies they sent in the same time.

**Idempotent.** A repeat within 10 minutes of the last Done, with no new upload and no new reply since, answers `200` with the **same** body and writes nothing (a double click notifies the team once). New files or replies make a new Done (new `doneAt`, counts of the new ones only). After 10 minutes with nothing new, a press is a new Done with zero counts.

Errors: `404 engagement_not_found` (also for a revoked client), `404 not_found` (a team user), `409 engagement_archived`, `422 note_too_long` (over 2000 characters), `422 invalid_note` (not text, or holds a NUL character), `422 invalid_body` (the body is not a JSON object, or not valid JSON), `415 unsupported_type` (a body that is not JSON), `413 body_too_large` (the body is over 16 KB, whether or not it declares its length), `429 too_many_requests` (more than 20 recorded Dones per client per hour, all engagements together; has a `Retry-After` header in seconds; a repeat answered as above does not count).

Side effects: a row in `client_done_events`; audit `client_done` (`done_id`, `upload_count`, `reply_count`; no note; none for a repeat); the BE-10 notification hook is called with kind `client_done` (once per recorded Done).

---

## Audit events

`client_invited`, `client_access_revoked`, `client_reply_added`, `client_upload`, `client_done`: ids and counts only, each with `engagement_id`, so they appear in the engagement activity log ([activity-log.md](activity-log.md)) as "Client invited", "Client access removed", "Client replied", "Client uploaded files", "Client marked uploads as done" (the sentence reads "<client name> marked their uploads as done").
