# Requests

Requests to the client ("please send the August gas bill"): raising, sending, resolving, withdrawing, the Requests tree and its categories, threads and replies with files, and saving or replacing a reply's file into Supporting documents.

Tags: `[live on staging]` is in the code on staging (request threads and replies, PR #395, and save or replace a reply file, PR #397, both merged). The client portal that lets the client reply is `[merging: PR #399]`, see [client-portal.md](client-portal.md).

Conventions:

- Paths start with `/api/v1/engagements/{engagement_id}/...`. Reads: org_admin, org_member (if assigned), provider_admin. Writes: org_admin and org_member; provider_admin gets `403 {"detail": "Forbidden"}`; archived engagement is `409`; other org's engagement, or one an org_member is not on, is `404`.
- Error shape: the request actions (`POST/PATCH .../requests...`) answer with **sentences**; the request categories and the thread and reply routes and everything marked `[merging]` answer with **codes** (`{"detail": "<code>"}`). Each route lists its own. See the [README](README.md#error-shapes).
- Requests are stored as workpaper items of kind `ask`. They change only through the actions on this page. `PUT .../workpaper-items/ask/{key}` is refused with `409` (`Requests are saved through their own actions now. Reload the page to continue.`): a request cannot be written there, so state checks, numbering and history cannot be bypassed.

## The request object (the "ask")

Returned by every action. Fields the client writes: `id`, `type`, `whatIsNeeded`, `source`, `category`, `linkedFromAskId`. All others are set by the server.

```json
{
  "id": "ASK-1",
  "type": "missing_document",
  "whatIsNeeded": "Please send the August 2025 gas bill for Kent Cannery",
  "source": {
    "origin": "workspace_document", "documentId": "document::…", "fieldKey": null,
    "itemLabel": "Gas bill, Aug 2025", "facilityName": "Kent Cannery", "period": "2025-08", "sourcePage": 2, "arrival": null
  },
  "category": "stationary:natural-gas",
  "raisedByName": "Jane Doe", "raisedByLogin": "jane@acme.com", "raisedAt": "2026-11-29T10:00:00.123Z",
  "state": "not_yet_sent",
  "requestNumber": null, "lineNumber": null,
  "linkedFromAskId": null,
  "resolution": null, "withdrawReason": null,
  "history": [ { "kind": "raised", "actorName": "Jane Doe", "actorLogin": "jane@acme.com", "actorUserId": "5d1c…", "at": "2026-11-29T10:00:00.123Z" } ]
}
```

| Field | Values |
|---|---|
| `type` | `missing_document`, `replace_document`, `missing_data`, `clarify`, `confirm_or_restate` |
| `state` | `not_yet_sent` (draft) -> `requested` (sent) -> `resolved`; or `withdrawn` from `not_yet_sent` / `requested`. Reopen takes `resolved` back to `requested`, and `withdrawn` back to `requested` or `not_yet_sent`, whichever it was |
| `source.origin` | `workspace_document`, `review_value`, `expected_item`, `data_point`, `methodology_row`; `requests_tab` `[live on staging]`; `calculation_line` (PRO-109); `inquiry` |
| `source.lineKey`, `source.inputId` | PRO-109: only for `origin: "calculation_line"` (`lineKey` required, the key of the calculation line as in `/calculation-lines/{line_key}/...`; `inputId` optional, the line's input id). Absent on every other request. Returned unchanged in the request and in the Requests tree/thread summaries |
| `requestNumber`, `lineNumber` | `null` until sent. The number is shared by the requests sent together; the line number is their position in that request |
| `resolution` | `null` or `{at, by, link, note}` |
| `assignees`, `client_contacts` | BE-10: present once set (lists of ids; absent until the request was created with them or `PATCH .../people` ran). Never shown to a client |
| `reminder`, `conclusion` | see "The Requests page" below. Absent until set. Never shown to a client |
| `history[].kind` | `raised`, `edited`, `sent` (`detail: "request 3"`), `resolved`, `reopened`, `withdrawn` (`detail`: the reason) |

`category` is the Requests-tree node the request is filed under (see below); it is absent when none was given (it then shows under its default node, worked out when read). Times are `YYYY-MM-DDTHH:MM:SS.mmmZ`.

Allowed moves (anything else is `409` with a sentence that names the request and why): edit: `not_yet_sent` only; send: `not_yet_sent` only (or `requested` with `again`); resolve: `requested` only; reopen: `resolved` or `withdrawn`; withdraw: `not_yet_sent` or `requested`.

## POST /api/v1/engagements/{engagement_id}/requests  `[live on staging]`

Raise a request (starts as a draft, `not_yet_sent`).

- Who: writers.
- Body (unknown fields rejected):

```json
{
  "id": "ASK-1",
  "type": "missing_document",
  "whatIsNeeded": "Please send the August 2025 gas bill for Kent Cannery",
  "source": { "origin": "workspace_document", "documentId": "document::…", "itemLabel": "Gas bill, Aug 2025", "facilityName": "Kent Cannery", "period": "2025-08", "sourcePage": 2 },
  "linkedFromAskId": null,
  "category": "root:documents"
}
```

| Field | Rule |
|---|---|
| `id` | **chosen by the client**: letters, digits and `: . _ -`, max 200, unique in the engagement. Use a UUID or `ASK-<uuid>` |
| `type` | one of the five |
| `whatIsNeeded` | 1-2000 characters after trimming |
| `source.origin` | as above; `source.itemLabel` required, 1-300; `documentId`, `fieldKey` max 500; `facilityName`, `period`, `arrival` max 300; `sourcePage` int >= 1 |
| `linkedFromAskId` | id of a **resolved** request this follows up |
| `category` | optional tree node key (a fixed node, a fuel node, a sub-tab root `root:<tab>`, or a user category key); unknown is `422 invalid_category` |
| `assignees` | optional (BE-10 `[merging: PR #412]`): list of user ids, at most 50: team members of this engagement (or org admins). `422 not_a_member`, `422 too_many_people`. Each one (except you) is told. See [People on a request](#people-on-a-request-be-10--merging-pr-412) |
| `client_contacts` | optional (BE-10): list of Setup client contact ids (`settings.clientContacts[].id`), at most 50. `422 unknown_contact`. They are told when the request is sent |

- **Files on create (DA-2).** The same route also takes `multipart/form-data` (do **not** set `Content-Type` by hand), so a new request can carry its attachment(s):

| Part | Rule |
|---|---|
| `payload` (text) | **required**: the JSON body above, as a string. Same validation; a bad field answers the same 422 validation array |
| `files` (file, repeat the part name) | 0-10 files, the same limits and checks as a reply's: a type document upload accepts, not empty, at most the upload limit (25 MB), bytes must match the name. An empty file part (a browser's empty file input) is no file; with no file it is a plain create |
| header `Idempotency-Key` | optional, 1-128 characters of `A-Za-z0-9._:-`. **Send one** (a UUID per submit attempt, reused on retry) |

  Any other part is `422 unknown_form_field`; a text part named `files` is `422 invalid_files`. JSON create is unchanged (existing clients keep working; JSON takes no files).
  The files are stored as the request's **opening message**: one entry at the top of `GET .../thread` `replies[]` with `opening: true`, `authorKind: "team"`, `body: ""` and `files[]`. It is not a reply: it is not in `replyCount`/`fileCount`, never changes the status, and cannot be deleted (`409 opening_files_locked`; withdraw the request instead). Serve its files with the **existing** reply-file routes (`GET .../replies/{opening.id}/files/{file_id}/download | preview | pages/{n}/image`), which work while the request is a draft. A client sees nothing of a draft (the portal list leaves it out; its thread and files are `404 request_not_found`); once the request is **sent**, the opening message is the first line of the client's thread, with its files (`kind: "team"`).
  **Size.** A create body above about 26 MB (the 25 MB file limit plus 1 MB for the multipart envelope, counted over all files together) is refused before it is read: `413 file_too_large`. Each file is also checked against 25 MB on its own.
  **Not placeable.** The opening files are the team's own attachment, not something the client sent: `placement-suggestions`, `save` and `replace` on one answer `409 opening_file_not_placeable`, and they never appear in `evidence/arrivals`.
  **Idempotency.** A key belongs to this route: reused on the reply route (or the other way round) it is `409 idempotency_key_reused`; reused for another request (for a Methodology row: another row) the same. **Known limit** (as for replies): if the commit itself fails after the bytes were stored, those bytes stay unreferenced in the byte store; nothing visible is written.
  Response with files: `201` and the request object plus `openingReply` (the reply object, as in the thread). With the same `Idempotency-Key` again: `200`, the same request and `openingReply`, nothing new. For a Methodology row that already has an open request, a create with files is `409 request_already_open` (nothing is stored; add the file as a reply once it is sent, or create without a file for the `200`).
- Response `201`: the request object. For `source.origin: "methodology_row"` (with `source.fieldKey` = the row's field id, or `box:<box id>` for a request on a whole Methodology box, PR 2 of 4; an unknown box is `404 { code: "box_not_found" }`, and the Requests tree files it on the box's group node) there is at most one open request per row or box: the server makes the id (`ASK-METH-<field id>`, which for a box is `ASK-METH-box:<box id>`, ignoring yours); the id may carry a numeric suffix (`ASK-METH-<field id>-<n>`) for a later request, and also when the plain key is already held by another row's request (row `foo`'s second and row `foo-2`'s first would both be `ASK-METH-foo-2`): the server skips to the next free key. Ids already issued never change and a second call returns the open request with `200`, no new request; **the `assignees` and `client_contacts` sent on that second call are ignored** (use `PATCH .../people` to change them). A resolved or withdrawn one is closed: asking again creates a new one (`201`).
- Errors:

| Status | `detail` | When |
|---|---|---|
| 422 | `reserved_request_id` | the generic request's `id` starts with `ASK-METH-` (the server's own ids for Methodology follow-ups; they cannot be chosen) |
| 409 | `A request with this id already exists.` | duplicate `id` (a double submit) |
| 409 | sentence | `linkedFromAskId` request is not resolved; or a Methodology row has too many earlier requests |
| 404 | `That Methodology row is not on this engagement.` | |
| 422 | `invalid_category` | |
| 422 | sentence | `linkedFromAskId: there is no request with this id in this engagement.`; `Choose a Methodology row to follow up on.` |
| 422 | validation array | blank text, bad type or origin, unknown field |
| 422 | `request_too_large` | |
| 422 | `payload_required`, `unknown_form_field`, `invalid_files`, `too_many_files`, `empty_file`, `invalid_file_name`, `invalid_idempotency_key` | multipart create (DA-2) |
| 413 | `file_too_large` | a file, or the whole body, over the limit (multipart create) |
| 415 | `unsupported_type` | a file type or its bytes (multipart create) |
| 409 | `idempotency_key_reused` | the key was used for another request or for a reply |
| 409 | `opening_file_not_placeable` | save, replace or suggestions on an opening file (see the reply-file routes) |
| 409 | `request_already_open` | files sent for a Methodology row that already has an open request |
| 422 | `not_a_member`, `unknown_contact`, `too_many_people` | `assignees` / `client_contacts` (BE-10) |

- Side effects: audit `request_created` (`ask_id`, `type`, `origin`, `follow_up_of`, `category`, and `has_files: true` for a create with files; never the text or file names). BE-10: a `request_assigned` notification (and email) to each assignee other than the caller.
- Idempotency: the client-chosen `id` makes a double submit safe: the second call is `409`, treat it as "already created".
- UI notes: PRO-109, **"Add to request" on the calculation panel** (after Accept): `POST` a new request with `source: { origin: "calculation_line", itemLabel: <title>, lineKey: <the line's key>, inputId: <optional input id> }`, `type`, `whatIsNeeded`, optional `category`. It starts as a draft (`not_yet_sent`); drafts are grouped into one numbered request when sent with `POST .../requests/send`, so "add to an existing draft" means sending it together with the other drafts. The audit event `request_created` also carries `line_key` and `input_id` (ids only). 422 when `lineKey` is missing or malformed for this origin, or given for another origin.
- UI notes: "Add to requests" on a document, a value, an expected item or a Methodology row; and "New request" on the Requests tab `[live on staging]` with `origin: "requests_tab"` and `source.itemLabel` as the title.

## PATCH /api/v1/engagements/{engagement_id}/requests/{ask_id}  `[live on staging]`

Change the text of a draft.

- Who: writers. Body: `{ "whatIsNeeded": "new text" }` (1-2000). Response `200`: the request. The same text again changes and records nothing.
- Errors: `404 Request not found.`, `409` sentence (already sent / resolved / withdrawn), `422`.
- Side effects: audit `request_edited`.

## POST /api/v1/engagements/{engagement_id}/requests/send  `[live on staging]`

Send drafts together as one numbered request. All or nothing.

- Who: writers.
- Body (unknown fields rejected): `{ "askIds": ["ASK-1", "ASK-2"], "lineNumbers": { "ASK-2": 1 } }`. `askIds`: 1-200 unique ids. `lineNumbers` (optional): lets requests that one document answers share a line; each value a whole number from 1 to the number of requests; others take their position.
- Response `200`:

```json
{ "requestNumber": 3, "sentAt": "2026-11-29T10:10:00.000Z", "askIds": ["ASK-1", "ASK-2"], "asks": [ { "...": "each request object, now state requested" } ] }
```

  **New (additive):** `unreached_ask_ids` (list of ids, `[]` when everyone is reachable) and `warning` (`null`, or `"N request(s) have nobody to notify: no client contact with portal access and no assignee"`). A request is unreached when it has no tagged client contact with portal access (invited, signed up, not revoked) and no assignee who can still see the engagement. The send still succeeds, the request moves to `requested`, and the activity and audit are as before. Show the warning; a refusal can come later once tagging exists in the UI (`PATCH .../requests/{ask_id}/people`).

  The number is the engagement's highest number plus one, taken under a lock, so two people sending at once get different numbers.
  **R-5 (additive, all optional): the message as the sender edited it.** Body fields `subject` (1-160, one line in the email), `body` (1-6000) and `recipients` (max 10, each `{ "contactId": "<Setup client contact id>" }` or `{ "email": "<that contact's address>" }`; both given must name the same contact). Only Setup client contacts can be written to: anything else is `422 unknown_recipient` (also `422 too_many_recipients`); the endpoint never emails a typed-in address. They are stored on **every** request of the send as `sentMessage: { subject, body, recipients: [{ contactId, name, email }], sentAt }` (absent when none of the three was sent), and each recipient is tagged on the request (`client_contacts`) so they see it in the portal once they have access. One email per recipient however many requests are in the send, with the subject and body exactly as sent (subject collapsed to one line, body shown as written, HTML-escaped), then, for a recipient with portal access, a portal link (the request when one was sent, else the engagement's requests) and a fixed footer. A recipient **without** portal access gets no link (it would not work for them): the email says "<Firm name> will share a secure link to reply." and the response flags `portal_access: false` so the sender can invite them. There is one email per address per send: a recipient with portal access gets this email instead of the standard "Your audit team has sent you a request" notice, never both, even when the portal account's address differs from the contact's Setup address (the message goes to the Setup address). Sending recipients without `subject`/`body` uses a standard sentence. A contact with no usable email address in Setup is not emailed with your message and is named in `warning`; if that contact has portal access they still get the standard notice (listed as a `notice` entry, `queued: true`) and the warning says so.
  **R-5 limits and refusals.** `subject` or `body` without at least one `recipients` entry is `422 recipients_required` (typed text with nobody to send it to is never kept silently). Typed-text emails are budgeted from the `request_sent` audit events of the last hour: **50 per person, 200 per organisation** (settings `request_message_user_per_hour`, `request_message_org_per_hour`; each recipient with an address counts one). A send over either budget is `429 too_many_emails` with a `Retry-After` header (seconds), refused before anything is saved or sent; suggested sentence: "You have sent a lot of messages to clients in the last hour. Try again in N minutes." A send with no `recipients` is not limited. Every email ends "Sent by <Firm> through Sustentra." (the firm is the organisation's name). One email per address per send, compared case-insensitively. Read back: `sentMessage` is on each request's payload in `GET …/workpaper-items?kind=ask` (not in the requests tree or the portal).
  New response fields: `emails_queued` (emails handed to the sender for the whole send; `0` means nothing went out) and `email_results`, one entry per request in `askIds` order: `{ ask_id, queued, reason, recipients: [{ contact_id, name (the Setup contact's name, also for notices), kind: "message" | "notice", status: "queued" | "no_address", portal_access }] }`. `queued` is true only when at least one email was handed to the sender for that request; `reason` is `null`, or why not: `no_recipients` (nobody tagged or named), `no_address` (named contacts have no address), `no_portal_access` (tagged contacts, not yet invited, and nobody named). "Queued" is not "delivered": delivery happens after the response. The result is recorded as audit events `request_message_sent` / `request_message_failed` (activity log: "Request email sent" / "Request email not delivered"; ids and the request number only). `unreached_ask_ids` / `warning` keep their meaning, and a request with a queued email is not unreached even when the contact has no portal access yet (`portal_access: false`: suggest inviting them). Suggested UI: show "Emailed to <name>" only for `queued: true`, otherwise "Not emailed: <reason>"; never say "sent" for `emails_queued: 0` (say "Recorded", the request is still recorded as sent).
- Errors: `404 There is no request '<id>' in this engagement, so nothing was sent. Reload the page to see the current requests.`, `409` sentence (one of them was already sent or is withdrawn: `'<label>' was already sent in request 2, so nothing was sent.`), `422` sentence (`lineNumbers: ...`), `422` validation array (duplicate ids).
  A send with nobody to reach is **not** refused (the product does not tag anyone on a request yet): see the two new response fields below.
- Side effects: audit `request_sent` (`request_number`, `ask_ids`, `count`; with a message also `message_kept`, `recipient_contact_ids`, `message_emails_queued`, `emails_queued`). BE-10: each tagged client contact **with portal access** gets a `request_sent` notification per request and ONE email (the title for one request, "N requests" for several); contacts without portal access get nothing. The email is sent after the commit and can never fail the send ([tasks-and-notifications.md](tasks-and-notifications.md#request-notifications-be-10--merging-pr-412)).
- Idempotency: **not idempotent**. A second call fails with `409` (already sent) and does not renumber, so a double click is safe, but never retry a send blindly after a network error: reload the requests first.

## POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/resolve  `[live on staging]`

- Who: writers. Body (optional): `{ "link": "…", "note": "…" }` (each max 2000; blank becomes `null`). Response `200`: the request (`state: "resolved"`, `resolution` set).
- Errors: `404 Request not found.`, `409` sentence (not yet sent / already closed / withdrawn).
- Side effects: audit `request_resolved`. Idempotency: a repeat is `409`.

## POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/reopen  `[merging]`

- Who: writers (org_admin, org_member on the engagement). Other org's engagement or request: `404`; provider_admin: `403 {"detail": "Forbidden"}`; client users: `404` (a client is refused on every team route like a stranger); archived engagement: `409`. No body.
- Response `200`: the request (`state: "requested"`, `resolution: null`, `history` gains `{ "kind": "reopened", ... }`; the earlier `resolved` event stays). `requestNumber`, `lineNumber`, replies and files are unchanged.
- A withdrawn request reopens to what it was before: `requested` if it had been sent, else `not_yet_sent`. `withdrawReason` is cleared. The status then follows the rule under "Statuses and dates".
- Errors (sentences, like the other request actions): `404 Request not found.`; `409` not resolved: `Request 3 is already open.` (requested), `... hasn't been sent yet, so there is nothing to reopen.` (draft), `409` a Methodology-row request whose row already has a newer open request: `... can't be reopened: this Methodology row already has an open request. Close or withdraw that one first.`; `404 That Methodology row is not on this engagement.` when the request's Methodology row was removed. Reopen and "mark for follow-up" on one row are serialised by a per-row lock, so a row never has two open requests
- Side effects: audit `request_reopened` (`ask_id`, `request_number`); notifications of kind `request_reopened` (migration 0050; also a valid `kind` filter on `GET .../requests/activity`): each tagged contact with portal access gets an in-app notification ("Request reopened: <title>", link to the portal request) and each assignee one ("<Name> reopened a request: <title>"), never the person who reopened it. **Reopening never emails the client**, from the menu or the thread, closed or withdrawn; each assignee is emailed (except the person who reopened it). The activity feed shows "<name> reopened the request for '<label>'". The row is locked, so two reopens at once: one `200`, one `409`. Idempotency: a repeat is `409` (already open). Resolve works again afterwards.

## POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/withdraw  `[live on staging]`

- Who: writers. Body: `{ "reason": "No longer needed" }` (required, 1-1000). Response `200`: the request (`state: "withdrawn"`, `withdrawReason`).
- Errors: `404`, `409` sentence (resolved or already withdrawn), `422`.
- Side effects: audit `request_withdrawn`. Idempotency: a repeat is `409`.

## POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/category  `[live on staging]`

Move a request to another tree node, in any state.

- Who: writers. Body: `{ "category": "methodology:boundary" }`. Response `200`: the request with the new `category`. Same node: no change, nothing recorded.
- Errors: `404 Engagement not found.` and `409 Engagement is archived.` (sentences), `404 Request not found.` (sentence), then codes: `422 invalid_category`, `422 invalid_body`, `422 unknown_field`, `422 request_too_large`.
- Side effects: audit `request_moved` (`from`, `to`).

---

## Statuses and dates (PRO-196)

One rule, worked out by the server from the request's history and replies whenever it is read; every screen, the export and Ask Sustentra use it. Never work it out on the client.

| `status` | Label | When |
|---|---|---|
| `draft` | Draft | not yet sent |
| `awaiting_client` | Sent | sent, and the audit team moved it last (the send, a team reply, a reopen) |
| `awaiting_review` | Response received | sent, and the client moved it last: a client reply, or a response the team added (`clientResponse`) |
| `closed` | Closed | resolved |
| `withdrawn` | Withdrawn | withdrawn |

What the team wrote while a request was closed or withdrawn does not move it, so a reopen restores the status it had before. A client reply to a closed request does: once reopened it shows Response received. Requests closed or withdrawn before this change reopen the same way.

Request summaries (tree, thread) also carry: `sentTo` (names of the client contacts it was last sent to; `[]` on a draft, and on an old request whose send stored no recipients), `sentOn` (first send, ISO 8601), `pendingSince` (when it last became Sent; only while `awaiting_client`), `closedOn`, `withdrawnOn`. Each is `null` where the stored history does not hold it. "Pending N days" is calendar days from `pendingSince` in the viewer's time zone.

Sending: `POST .../requests/send` also takes `sentTo` (contact ids, used when no message is sent, to record who it was given to; validated like recipients) and `again: true` to send one `requested` request again (keeps its number; `422 one_request_at_a_time` for more than one).

**Who is emailed.** A send with no `recipients` ("Record as sent") emails nobody, first time or again; tagged contacts with portal access get the in-app notification only. A send with `again` and `recipients` emails only those picked. After any send, or a "Record as sent" with `sentTo`, the request keeps `emailContacts` (contact ids) and its later emails (team replies, follow-ups, newly tagged contacts) go only to them; other tagged contacts keep the in-app notification and their portal access. An empty `sentTo`, and any send again that names nobody, keeps `emailContacts: []`, so nobody is emailed later; the request's `sentTo` still shows who it last went to. A request without `emailContacts` (sent before it existed) emails every tagged contact with portal access.

**Send again** keeps the first `sentMessage` and the request's `reminder` (unless `reminderDays` is given), and adds `sends: [{ sentAt, subject?, body?, recipients? }]`, one per send, oldest first. With `seenActivityAt` (the request's `lastActivityAt` as the page shows it) it is refused `409 "Reload the page to see the current requests."` when the client has replied since.

A response received outside the portal: `POST .../requests/{ask_id}/replies` takes the form field `clientResponse=true` (writers, on a `requested` request; else `409 request_not_open`). The reply carries `clientResponse: true`, keeps who added it as its author, emails nobody, and is not shown on the client portal: it does not move the status or last activity the client sees, and neither does saving one of its files.

## The Requests page: list, reminder, conclusion

The server half of the Requests sheet of 29 Dec. The four statuses, `/resolve`, the tree and every route below are unchanged, so the old screen goes on working. No database change, no timer, and **nothing here sends anything**.

### GET /api/v1/engagements/{engagement_id}/requests/list

Every request of the engagement, flat, with its tab. Who: readers (an archived engagement too). Errors: `404`.

- Query `tz` (optional): the viewer's IANA time zone, for example `America/Chicago`. **The screen sends it on every read** (`Intl.DateTimeFormat().resolvedOptions().timeZone`). Missing or unknown: UTC, never an error.

```json
{
  "items": [
    {
      "id": "ASK-7", "number": 7, "lineNumber": 1,
      "title": "Gas bill, Aug 2025", "text": "Please send the August 2025 gas bill.", "type": "missing_document",
      "category": { "key": "stationary:natural-gas", "label": "Natural Gas" },
      "facility": "Kent Cannery", "period": "Aug 2025",
      "from": "supporting_documents",
      "source": { "documentId": null, "fieldKey": null, "lineKey": null, "inputId": null },
      "state": "resolved", "status": "closed", "tab": "closed",
      "reminderDays": 3, "followUpOn": null, "followUpDue": false,
      "sentAt": "2027-01-05T09:00:00.000Z", "lastActivityAt": "2027-01-09T09:49:00.000Z",
      "lastReplyKind": "client", "hasNewClientFile": true,
      "conclusion": {
        "outcome": "misstatement", "corrected": true, "material": null,
        "result": "corrected_misstatement", "label": "Corrected misstatement", "printsAs": "Misstatement, corrected", "toFindings": false,
        "reason": "The client sent the corrected bill.", "reasonDraftedByAi": false,
        "by": "Jane Doe", "byUserId": "5d1c…", "at": "2027-01-09T10:02:00.000Z"
      },
      "resolution": { "at": "2027-01-09T10:02:00.000Z", "by": "Jane Doe", "link": null, "note": null },
      "withdrawReason": null
    }
  ],
  "counts": { "review": 0, "awaiting": 0, "closed": 1 }
}
```

| `status` | when | `tab` (screen name) |
|---|---|---|
| `draft` | not sent | `review` (Review) |
| `pending` | sent, and the client wrote last or a follow-up is due | `review` |
| `sent` | sent, waiting on the client | `awaiting` (Awaiting) |
| `closed` | resolved (or a state this version does not know) | `closed` (Closed) |
| `withdrawn` | withdrawn | `closed` |

- `from`: `inquiry` (Inquiry), `supporting_documents` (Supporting documents), `methodology_review` (Methodology review), `verification` (Verification), `requests` (Requests). `source` holds the ids for the link back.
- `type`: the five request types. `category` is the node the Requests tree puts the request on; a category's Unassigned folder shows as the category; the tab's Unassigned node when on none.
- `conclusion` is `null` while open and on a request closed without one (old records, `/resolve`, withdrawn): no result is made up. Such a request shows `resolution.note` / `withdrawReason`.
- Order: due follow-ups first (longest overdue at the top), then oldest raised first. The screen applies its own search and Type filter.

### The reminder

The auditor's own reminder, stored on the request as `reminder: {days, setAt, setBy}`. Choices: `1` (1 day), `3` (3 days, default), `7` (1 week), `null` (Off).

- `followUpOn` = the later of our last message (the send, a team reply or chaser, a reopen) and the day the reminder was set, plus `days` calendar days. **Days are the viewer's own** (`tz`): sent at 20:32 on 31 Dec in Chicago with 3 days, it is due 3 Jan and turns due at that person's midnight, although it was already 1 Jan in UTC. A clock change does not move the date. `followUpOn` is a plain date (`YYYY-MM-DD`) in that zone: show it as written, do not convert it. Two viewers in different zones can see dates a day apart.
- `followUpDue` is true on that day and after. It is worked out on each read; nobody is emailed or notified.
- `null` when off, when the client wrote last, when the request is not open, and on requests sent before reminders existed.
- `POST .../requests/send` takes `reminderDays` (`1`, `3`, `7` or `null`; **3 when left out**) for every request of the send.

### PUT /api/v1/engagements/{engagement_id}/requests/{ask_id}/reminder

- Who: writers. Body: `{ "days": 1 | 3 | 7 | null }` (required; `true` and `1.0` are `422`, as is `reminderDays` on send). Response `200`: the request. Setting it counts from today again.
- Errors: `404`, `409 request_not_open` (a draft, closed or withdrawn), `409` sentence (archived), `422` validation array, `422` sentence (request too large).
- No audit event and no history entry: `reminder.setBy` and `setAt` say who and when.

### POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/conclude

Closes a sent request with its conclusion. The server works out the result.

- Who: writers. Body (unknown fields `422`): `{ "outcome", "corrected"?, "material"?, "reason", "reasonDraftedByAi"? }`. `reason` is required, 1-2000 characters after trimming, with something a person can see (only zero-width or other invisible characters counts as empty). Text that cannot be stored (half an emoji, a NUL) is `422` with a validation array that does not repeat it, here and on `/resolve`; a `/resolve` note with nothing visible is stored as `null`. The booleans must be real booleans.

| How did it end? (`outcome`) | Did the client correct it? (`corrected`) | Is it above materiality? (`material`) | `result` | `label` | `printsAs` (export) | Findings |
|---|---|---|---|---|---|---|
| `no_issue` | not sent | not sent | `no_issue` | No issue | Clarification resolved | |
| `misstatement` | `true` | not sent | `corrected_misstatement` | Corrected misstatement | Misstatement, corrected | |
| `misstatement` | `false` | `false` | `immaterial_misstatement` | Immaterial misstatement | Misstatement, not corrected, not material | |
| `misstatement` | `false` | `true` | `material_misstatement` | Material misstatement | Material misstatement, not corrected | goes |
| `nonconformity` | `true` | not sent | `corrected_nonconformity` | Corrected nonconformity | Nonconformity, corrected | |
| `nonconformity` | `false` | not sent | `open_nonconformity` | Open nonconformity | Nonconformity, not corrected | goes |
| `no_evidence` | not sent | not sent | `no_evidence` | No evidence | Evidence not obtained | goes |

"Goes to Findings" is only the `toFindings` flag: nothing is sent to Findings yet.

- Response `200`: the request, `state: "resolved"`, with `resolution` (no link or note) and `conclusion` (the stored keys, without `label`, `printsAs`, `toFindings`: read those from the list).
- Errors: `404`; `409` sentence, as `/resolve` (a draft, already closed, withdrawn; of two people closing at once one gets this); `409` archived; `422 {"detail": "invalid_conclusion"}` (any other mix of answers); `422` validation array (no reason, unknown field); `422` sentence (request too large).
- Side effects: audit `request_resolved` (`ask_id`, `request_number`, `result`, `reason_drafted_by_ai`; never the reason).
- `reopen` takes the conclusion off the request and keeps it on the `reopened` history event. `/resolve` never carries one.
- **The client portal shows none of this**: no conclusion, result, reason, reminder or assignee.

### Also

- `source.origin` may be `inquiry`. A request id starting `ASK-INQ-` is the server's: a browser sending one gets `422 reserved_request_id`.

---

## The Requests tree and categories

Three sub-tabs: `documents`, `methodology`, `verification`. Each is a tree of nodes; every request sits on exactly one node of one tab.

Node keys: documents tab: `block:summary` (Summary documents and workbook), `block:unassigned` (Unassigned documents), `scope:s1|s2|biogenic`, `<category>` (`stationary`, `mobile`, `fugitive`, `process`, `purchased_energy`, `contractual`, `biogenic`), `<category>:<fuel id>`, `<category>:general`, `supporting:unassigned` (Unassigned supporting evidence); methodology tab: the review page's sections `methodology:section:inventory` and `methodology:section:methods`, one node per box `methodology:<box id>`, and `methodology:base_year`; verification tab: `verification:scope:<scope>`, `verification:<category>`, `verification:<category>:<fuel id>`; user categories: `cat-<12 hex>`; `root:<tab>` is the unlabelled top of the methodology and verification tabs. A request with no (or an unknown) `category` sits on its default node: by the document's line or the methodology box; else Unassigned supporting evidence (documents tab) or the tab's top. No request is ever left out. Older keys (`root:documents`, `methodology:scope2`, `methodology:factors`) are read as their new nodes.

### GET /api/v1/engagements/{engagement_id}/requests/tree  `[live on staging]`

- Who: readers. Query: `tab` (`documents` (default), `methodology` or `verification`; anything else is `422 invalid_tab`).
- Response `200`:

```json
{
  "tab": "documents",
  "nodes": [
    {
      "key": "block:summary", "label": "Summary documents and workbook", "kind": "system",
      "children": [],
      "requests": [
        { "id": "ASK-1", "title": "Gas bill, Aug 2025", "text": "Please send …", "type": "missing_document", "state": "requested",
          "raisedBy": "Jane Doe", "raisedAt": "2026-11-29T10:00:00.123Z", "fileName": "gas_aug.pdf", "requestNumber": 3, "category": "block:summary" }
      ],
      "openCount": 1, "closedCount": 0
    }
  ],
  "uncategorised": { "key": "root:documents", "label": "", "kind": "system", "children": [], "requests": [], "openCount": 0, "closedCount": 0 },
  "openCount": 1,
  "closedCount": 0
}
```

  Node `kind`: `system`, `user` (also has `depth`, 1 or 2) or `general`. A node's counts include everything under it; `requests` are the ones filed on the node itself (oldest first). Open = `not_yet_sent` or `requested`; closed = `resolved` or `withdrawn`. `fileName` is the file name of the document the request was raised on (documents tab only; `null` otherwise or when not visible).
- `[live on staging]` adds (additive): on every request summary: `status` (`draft`, `awaiting_client`, `awaiting_review`, `closed`), `replyCount`, `fileCount`, `lastActivityAt`, `lastReplyKind` (`team`, `client`, `null`), `hasNewClientFile`, `origin`, `documentId`; on every node and on the tab: `statusCounts` `{ "all": n, "draft": n, "awaiting_client": n, "awaiting_review": n, "closed": n, "withdrawn": n }`; on the tab: `tabCounts` `{ "documents" | "methodology" | "verification": { "openCount", "closedCount", "statusCounts" } }` (for the sub-tab strip). Status: see "Statuses and dates". A node's `openCount` leaves out closed and withdrawn requests; `closedCount` counts both.
- Errors: `422 invalid_tab`, `404`. 
- UI notes: the Requests screen's left tree and list.

### POST /api/v1/engagements/{engagement_id}/request-categories  `[live on staging]`

Add a user category.

- Who: writers. Body (unknown fields: `422 unknown_field`): `{ "tab": "documents", "parentKey": null, "label": "Utility bills" }`. `label` 1-80 characters after trimming, no control characters. `parentKey` (optional): a node of the same tab; at most 2 levels of user categories.
- Response `201`: `{ "category": { "key": "cat-0a1b2c3d4e5f", "tab": "documents", "parentKey": null, "label": "Utility bills", "kind": "user", "depth": 1, "createdBy": "<user id>", "createdAt": "2026-11-29T10:00:00.000Z" } }`
- Errors (codes): `422 invalid_body`, `invalid_tab`, `invalid_parent`, `label_required`, `label_invalid`, `label_too_long`, `parent_tab_mismatch`, `parent_not_found`, `category_too_deep`, `too_many_categories` (50), `409 category_exists` (same label beside it). The engagement errors are sentences: `404 Engagement not found.`, `409 Engagement is archived.`
- Side effects: audit `request_category_created`. Not idempotent (a repeat is `409 category_exists`).

### PATCH /api/v1/engagements/{engagement_id}/request-categories/{key}  `[live on staging]`

- Who: writers. Body: `{ "label": "New name" }`. Response `200`: `{ "category": { … } }`. The same label: no-op.
- Errors: `404 Engagement not found.`, `409 Engagement is archived.` (sentences), then codes: `404 category_not_found`, `409 system_category` (a built-in node), `409 category_exists`, `422 label_required|label_invalid|label_too_long`, `422 invalid_body|unknown_field`.
- Side effects: audit `request_category_renamed`.

### DELETE /api/v1/engagements/{engagement_id}/request-categories/{key}  `[live on staging]`

Delete a user category and the user categories under it. Its requests are not deleted: they move to Unassigned supporting evidence (documents tab) or the tab's top (the message then names the sub-tab).

- Who: writers. Response `200`: `{ "deleted": ["cat-…", "cat-…"], "movedRequests": 2, "movedTo": "root:documents", "message": "2 requests were moved to Unassigned supporting evidence." }`
- Errors: `404 Engagement not found.`, `409 Engagement is archived.` (sentences), then codes: `404 category_not_found`, `409 system_category`, `422 request_too_large`.
- Side effects: audit `request_category_deleted`. A repeat is `404 category_not_found` (treat as done).

---

## Threads and replies  `[live on staging]`

Each sent request has a thread: replies oldest first, each with 0-10 files. Replies never change the request's state. Common to this section: errors are `{"detail": "<code>"}`; another org's or unknown engagement is `404 engagement_not_found`; an archived engagement on a write is `409 engagement_archived`.

### GET /api/v1/engagements/{engagement_id}/requests/{ask_id}/thread  `[live on staging]`

- Who: readers. Response `200`:

```json
{
  "ask": {
    "id": "ASK-1", "title": "August gap", "text": "Please explain the August gap", "type": "clarify",
    "state": "requested", "raisedBy": "Jane Roe", "raisedAt": "2026-11-18T09:00:00.000Z",
    "origin": "requests_tab", "documentId": null, "fileName": null, "requestNumber": 1, "category": null,
    "status": "awaiting_review", "replyCount": 2, "fileCount": 1, "lastActivityAt": "2026-11-28T11:02:00.000Z",
    "lastReplyKind": "client", "hasNewClientFile": true
  },
  "replies": [
    {
      "id": "b3c40000-0000-4000-8000-000000000001", "askId": "ASK-1",
      "authorUserId": "5d1c0000-0000-4000-8000-000000000001", "authorName": "Dana Ortiz", "authorKind": "team",
      "body": "Portal copy attached.", "createdAt": "2026-11-28T11:02:00.000Z", "editedAt": null,
      "opening": false, "deleted": false, "deletedAt": null,
      "files": [ { "id": "c4d50000-0000-4000-8000-000000000001", "name": "modesto_gas_aug_2025.pdf", "type": "application/pdf", "size": 290816, "pageCount": 2 } ]
    }
  ]
}
```

  A deleted reply stays as a tombstone: `deleted: true`, `deletedAt` set, `body: null`, `files: []`. `authorKind` is `team` or `client` (and `system` with `authorUserId: null` for the lines PR #397 adds, below; not deletable, not counted in `replyCount`). `editedAt` is always `null` (replies cannot be edited). `opening` (DA-2) is `true` for the files a request was created with (see POST .../requests): at most one per request, always first, `authorKind: "team"`; it is not counted in `replyCount` or `fileCount`. `category` is the stored category or `null`.
- A file already saved to Supporting documents or used to replace a document also carries `placed` (a file is placed once; match by the file's `id`, never its name). Absent on every other file, and never on the client portal's thread:

  ```json
  "placed": { "action": "replaced", "documentId": "doc-2", "at": "2027-01-02T10:00:00+00:00", "by": "Dana Ortiz",
              "folderPath": ["Scope 1", "Stationary combustion", "Natural gas", "Kent Cannery"],
              "replacedName": "scan_0417.pdf", "replacedDocumentId": "doc-1", "setAside": 2 }
  ```

  `action` is `saved` or `replaced`. `replacedName` and `replacedDocumentId` are `null` and `setAside` is `0` on a save. Files placed before this field existed have `replacedName: null`, and `folderPath` names only the block (`["Summary documents and workbook"]` or an Unassigned block), else `[]`.
- Errors: `404 engagement_not_found`, `404 request_not_found`.

### POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies  `[live on staging]`

Post a reply, with or without files.

- Who: writers. The request must be sent: a draft is `409 request_not_sent`. A reply on a resolved or withdrawn request is allowed (it shows in the thread; the request stays closed).
- Request: `multipart/form-data` (a real multipart body even with no file: a browser `FormData` does this). Do **not** set the `Content-Type` header by hand.

| Part | Rule |
|---|---|
| `body` (text) | optional, 0-10000 characters after trimming; may be empty only when there is a file |
| `files` (file, repeat the part name) | 0-10 files. Each: a type document upload accepts, not empty, at most the upload limit (25 MB), and the bytes must match the name (an `.exe` renamed `.pdf` is refused; a file with no extension is refused) |
| header `Idempotency-Key` | optional, 1-128 characters of `A-Za-z0-9._:-` |

- Response `201` (or `200` for a repeated `Idempotency-Key`): the reply object (as in the thread).
- Errors (codes): `403 Forbidden` (provider_admin), `404 engagement_not_found`, `404 request_not_found`, `409 engagement_archived`, `409 request_not_sent`, `409 idempotency_key_reused` (same key, different request), `413 file_too_large` (a file, or the whole body, over the limit; this route answers the code, other upload routes answer a sentence), `415 unsupported_type`, `422 invalid_body`, `empty_reply`, `too_many_files`, `empty_file`, `invalid_file_name`, `invalid_idempotency_key`.
- Side effects: audit `request_reply_added` (`ask_id`, `reply_id`, `author_kind`, `file_count`; never text or file names).
- Idempotency: **send an `Idempotency-Key`** (one UUID per submit attempt, reused on retry): the retry returns the first reply. Without it a double click posts twice.
- UI notes: the thread composer. The files are uploaded and the reply written in one call.

### DELETE /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}  `[live on staging]`

- Who: writers; **the reply's author only** (an org admin gets `403 not_author`).
- Response `200`: the reply as a tombstone (`deleted: true`, `body: null`, `files: []`). Deleting again returns it unchanged.
- Errors (codes): `403 not_author`, `404 engagement_not_found`, `404 reply_not_found` (unknown, malformed, or not a reply of this request), `409 engagement_archived`.
- Side effects: audit `request_reply_deleted` (first delete only). The row, text and bytes stay on record; only the view hides them.

### GET .../replies/{reply_id}/files/{file_id}/download  `[live on staging]`

Full path: `GET /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/download`.

- Who: readers. Response `200`: the bytes, `Content-Disposition: attachment; filename="<safe name>"`, `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`.
- Errors (codes): `404 engagement_not_found`, `404 file_not_found` (also for another request's or a deleted reply's file), `404 file_missing`.
- Side effects: audit `request_file_downloaded`.

### GET .../replies/{reply_id}/files/{file_id}/preview  `[live on staging]`

Full path: `GET /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/preview`. PDF and PNG/JPEG only; inline. Errors: `404 file_not_found|file_missing`, `415 preview_not_available` (use download).

### GET .../replies/{reply_id}/files/{file_id}/content  `[merging: B-5]`

Full path: `GET /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/content`. What a CSV, Excel (`.xlsx`, `.xls`), Word, text or email reply file holds, in the same shape as `GET /documents/{id}/content` ([supporting-documents.md](supporting-documents.md)): `{ "kind": "sheets", "sheets": [...], "truncated": bool }` or `{ "kind": "lines", ... }`, with the same size limits. Who: `s1_reader` (same guard as preview). Query (optional): `sheet` (exact name) and `cell` (A1) open a workbook at that cell: only that sheet, a window of rows around it, and `focus`.

- Errors: `404 file_not_found` (another request's file, a deleted reply's file, another engagement's), `404 engagement_not_found`, `404 file_missing`, `404 sheet_not_found`, `415` for a PDF or an image (use preview and pages), `422` when the file is unreadable or too large (`invalid_cell`, `sheet_required`, `focus_not_supported` as on the documents route).
- Headers: `Cache-Control: private, no-store`. No audit (a view, like preview).
- UI: on `415` from preview, or for csv, xlsx, xls, docx, txt and eml, call this route and render it with the existing document content view. Not added on the client portal.

### GET .../replies/{reply_id}/files/{file_id}/pages/{n}/image  `[live on staging]`

Full path: `GET /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/pages/{n}/image`. Page `n` (1-based) of a PDF as a PNG, or the image itself for `n` = 1 (`pageCount` is on the file). Errors: `404 page_not_found` (out of range or not a number), `404 file_not_found|file_missing`, `422 pdf_unreadable|page_unrenderable|image_unreadable`. A multi-page TIFF reply file has `pageCount` = its frames and each frame is a JPEG page (at most 2,500 px long); a HEIC photo is one page.

---

## Save or replace a reply's file  `[live on staging]`

PR #397 was stacked on #395, which is now merged. A team member turns a client's reply file into a Supporting document: **save** it into a folder, or **replace** an existing document with it. The file goes through the normal upload path (same checks, same first read) and becomes a document of the engagement. Common errors for this section: codes; another org's or unknown engagement, request, reply, file or document is `404` (`engagement_not_found`, `request_not_found`, `file_not_found`, `document_not_found`); archived engagement on a write `409 engagement_archived`.

### GET .../replies/{reply_id}/files/{file_id}/placement-suggestions  `[live on staging]`

Full path: `GET /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/placement-suggestions`.

- Who: readers. Response `200`:

```json
{
  "folder": { "key": "s1:stationary:natural-gas:f1", "path": ["Scope 1", "Stationary combustion", "Natural Gas", "Kent Cannery"],
              "reason": "The request sits under Natural Gas. Sustentra's AI read the file as a stationary fuel consumption record for Kent Cannery, service period Jan 2025." },
  "folders": [ { "key": "stationary:general", "path": ["Scope 1", "Stationary combustion", "Unassigned"] } ],
  "replace": { "document_id": "D0", "file_name": "scan_0417.pdf", "facility": "Kent Cannery", "period": "Jan 2025", "accepted_values": 7,
               "reason": "This request was raised on scan_0417.pdf, and both files cover the same facility and service period." },
  "documents": [ { "document_id": "D0", "file_name": "scan_0417.pdf", "facility": "Kent Cannery", "period": "Jan 2025",
                   "period_start": "2025-01-01", "period_end": "2025-01-31", "folder": ["Scope 1", "…"] } ],
  "ai_used": false,
  "ai_pending": false
}
```

  `folder` and `replace` may be `null`. `folders` lists every valid `folder_key` (lines, each category's Unassigned `<category>:general`; a company-wide contractual line's `path` ends at its instrument type, `block:summary`, `folder:<id>` for Block 1 folders). `documents` is up to 50, closest first. `ai_pending: true`: the file is still being read or the read ran past the time budget: ask again later (the structural suggestion "Based on where the request sits" is still returned). The read honours the AI switch and the monthly cap and never blocks the call for more than about 25 seconds.
- Errors: `404` only. Side effects: the first call stores the read on the file and may write AI usage; no audit event.

### POST .../replies/{reply_id}/files/{file_id}/save  `[live on staging]`

Full path: `POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/save`.

- Who: writers. Body (unknown fields: `422 invalid_body`): `{ "folder_key": "s1:stationary:natural-gas:f1", "new_folder_label": null }`. `new_folder_label` only with `folder_key: "block:summary"` (creates a Block 1 folder there).
- Response `201` (`200` with `already_saved: true` for exactly the same call again):

```json
{ "document_id": "document::…", "document": { "document_id": "…", "file_name": "…", "processing_run": null },
  "already_saved": false, "action": "saved", "folder_key": "s1:stationary:natural-gas:f1", "folder_path": ["Scope 1", "…"],
  "created_folder": { "id": "fld-…", "name": "…" } }
```

  `created_folder` only when one was made. `document.processing_run` is the queued first read when the server queues reads; otherwise ask for it (`POST /api/v1/documents/{document_id}/processing-runs`), as after an upload.
- Errors (codes): `422 invalid_body`, `invalid_folder`, `invalid_folder_label`, `new_folder_not_allowed` (new folders only under Summary documents and workbook), `too_many_folders`, `invalid_file`, `invalid_file_name`, `empty_file`; `409 already_placed` (the file was already saved or replaced differently; body also has `action` and `document_id`), `folder_exists`, `file_changed`, `too_many_saved_changes`; `413 file_too_large`; `415 unsupported_type`; `404 file_missing`.
- Side effects: a document is created and read as an upload; its decision is saved (`placements`, `origin`, `folderId`); a system line "Saved to <path> by <name>" is added to the thread; audit `request_file_saved` (`ask_id`, `reply_id`, `file_id`, `document_id`, `folder_key`).
- Idempotency: idempotent per file. The same call again is `200 already_saved: true`; any other call on a file already placed is `409 already_placed`, so a file's values count once. A retry after a dropped connection finds the same document.
- UI notes: the "Save to Supporting documents" action on a client file, with the folder picker fed by `placement-suggestions`.

### POST .../replies/{reply_id}/files/{file_id}/replace  `[live on staging]`

Full path: `POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/replace`.

- Who: writers. Body: `{ "document_id": "document::…" }` (the document to replace; from `replace` or `documents` in the suggestions).
- Response `201` / `200` (repeat): as save, plus `"replaced_document_id": "…"` and `"old_accepted_values_set_aside": 7`. The new document goes in the old one's folder. The old document is set aside (its decision gets a `supersedes` relationship on the new one) and its accepted values stop counting until the new document's values are accepted.
- Errors (codes): save's, plus `404 document_not_found` (unknown, another engagement's or org's), `409 already_superseded`, `409 document_set_aside` (withdrawn or duplicate), `409 kind_mismatch` (a Block 1 reference document is replaced only by a reference file, a supporting one by a supporting file), `409 already_placed`.
- Side effects: as save, plus a system line "Replaced <old> by <name>"; audit `request_file_replaced` (adds `replaced_document_id`). Idempotency as save.

### GET /api/v1/engagements/{engagement_id}/evidence/arrivals  `[live on staging]`

Documents saved or replaced from requests that the signed-in user has not opened yet: the "arrived from requests" banner on Supporting documents. Every such document saved or replaced from now on is listed, also one with nothing to accept (a summary document, a file that could not be read or has no values, values already accepted): its origin carries `listed_until_opened`, shown on the tree row as `fromRequest.listedUntilOpened: true`. A document saved before that mark existed (`false`) is listed only while values wait or it is being read. Withdrawn, duplicate and superseded documents are not.

- Who: readers. Query: `since` (ISO 8601, max 64, optional): only arrivals after this time. A document the signed-in user has opened is left out, and listed in `opened_document_ids` (it loses its red dot).
- Response `200`:

```json
{ "arrivals": [ { "document_id": "…", "file_name": "…", "action": "saved", "replaced_document": null, "folder_path": ["Scope 1", "…"],
                  "by": "Claire Q.", "by_user_id": "…", "at": "2026-11-28T17:20:00.000Z", "values_to_accept": 14, "reading": false,
                  "ask_id": "ASK-1", "reply_id": "…", "file_id": "…" } ],
  "count": 1, "dismissed_at": null }
```

  Newest first, after `since` and after this user's dismissal. A document still being read has `reading: true` and `values_to_accept: null`; one with nothing to accept has `values_to_accept: 0`. The screen marks a document's row while its values wait, or while it has `listedUntilOpened` and is not in `opened_document_ids`, and says "values are waiting" only when that is true of every listed document.
- **`replaced_document` (documented, DA-7).** `null` when `action` is `"saved"`. When `action` is `"replaced"`: `{ "document_id": "<the old document's id>", "file_name": "<its file name, as uploaded>" }`: exactly these two keys. Show "Replaces <file_name>". `document_id` is always present for a replace. `file_name` is `null` only when the old document is no longer stored or no longer visible to the caller: show "Replaces a document" then. The old document is on record in the Evidence tree as superseded (`supersededDocuments`, `set_aside[]` with `reason: "superseded"`), so the name need not be taken from there. Same value as `fromRequest.replacedDocumentId` on the new document's tree row, which carries the id only.
- Errors: `422 invalid_since`, `404`. No side effects.

### POST /api/v1/engagements/{engagement_id}/evidence/arrivals/dismiss  `[live on staging]`

- Who: readers (any reader of the engagement). No body. Response `200`: `{ "dismissed_at": "2026-11-29T10:00:00.000Z" }`. A per-user timestamp: hides the banner for this user only, not the red dots. Audit `evidence_arrivals_dismissed`. Idempotent.

### POST /api/v1/engagements/{engagement_id}/evidence/arrivals/{document_id}/opened

- Who: readers. No body. Response `200`: `{ "document_id": "…" }`. Kept per user, for a document of this engagement that came from a request; any other id is `404 document_not_found`. Idempotent.

### Evidence tree additions `[live on staging]`

Additive fields on `GET /api/v1/engagements/{engagement_id}/evidence-tree` (existing keys unchanged):

- `pendingFromRequests: n` (values not yet decided on documents that came from requests, rolled up) on every scope, category, level2 and line entry, each `general` folder and each `facilities[]` entry; and `blocks.summary_pendingFromRequests` (always 0), `blocks.unassigned_pendingFromRequests`, `blocks.supporting.pendingFromRequests`, `blocks.supporting.unassigned_pendingFromRequests`.
- Every document row: `valuesToAccept: n` and `fromRequest: { by, at, action, askId, replyId, fileId, replacedDocumentId, listedUntilOpened } | null`.
- Replaced documents stay on record where they sat: `supersededDocuments: [row]` on each line entry and each `general` folder; `blocks.summary_superseded`, `blocks.unassigned_superseded`, `blocks.supporting.unassigned_superseded`. Such a row has the usual fields plus `superseded: true` and `supersededBy: { document_id, file_name }`.
- `set_aside[]` entries with `reason: "superseded"` gain `superseded_by: { document_id, file_name }`.
- **Hand-marked supersede (DA-8).** A document is superseded however it was marked, not only by replace-from-request: the old document's decision with `relationships: [{ "kind": "superseded_by", "otherDocumentId": "<newer>" }]`, or the newer one's with `{ "kind": "supersedes", "otherDocumentId": "<old>" }` (saved with `PUT .../workpaper-items/document/{id}`; both mean the same). The old document then leaves the counts and shows in `supersededDocuments` (and `blocks.*_superseded`) and in `set_aside[]` exactly as a replaced one does; its row has `fromRequest: null`. A document naming itself, two documents naming each other (or a longer loop), and a relationship that is not a list are ignored: nothing is set aside because of them. Withdrawn and duplicate win over superseded when both are set. A replacement that is itself withdrawn or a duplicate replaces nothing (the old document counts). `otherDocumentId` must be a document of the engagement: otherwise `422 unknown_document` on the PUT.

---

## People on a request (BE-10)  `[merging: PR #412]`

A request can be **assigned** to team users and **tagged** to client contacts. Who is told what is in [tasks-and-notifications.md](tasks-and-notifications.md#request-notifications-be-10--merging-pr-412). Both lists are stored on the request object as `assignees` (user ids) and `client_contacts` (contact ids).

### PATCH /api/v1/engagements/{engagement_id}/requests/{ask_id}/people

Set who the request is assigned to and tagged to. Each list that is given **replaces** the stored one (`[]` clears it); a list that is left out is not touched.

- Who: writers (org_admin; org_member on the engagement). provider_admin `403`. Another org's engagement `404`.
- Body (unknown fields rejected; at least one list):

```json
{ "assignees": ["5d1c0000-0000-4000-8000-000000000003"], "client_contacts": ["c-8f21a0b1c2d3"] }
```

- Response `200`: the request object, with `assignees` and `client_contacts`. The same lists again change nothing, record nothing and tell nobody.
- Errors:

| Status | `detail` | When |
|---|---|---|
| 404 | `engagement_not_found` | unknown, another org's, or a member not on the engagement |
| 404 | `request_not_found` | |
| 409 | `engagement_archived` | |
| 409 | `request_closed` | the request is resolved, withdrawn or in a state this version does not know |
| 422 | `not_a_member` | an id that is not an active org admin or a live team member of this engagement (a client, another org's user, a suspended user, a malformed id: all the same answer) |
| 422 | `unknown_contact` | a contact id that is not in the engagement's Setup |
| 422 | `too_many_people` | more than 50 in a list |
| 422 | `nothing_to_change` | neither list given |
| 422 | validation array | wrong types, unknown fields |

- Side effects: audit `request_people_changed` (`ask_id`, counts, the ids added; never text). Each newly added assignee other than the caller gets `request_assigned`. Newly tagged contacts on a request that is already sent get `request_sent` (if they have portal access).
- Not idempotent in effect only when it changes something; safe to repeat.

### POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/follow-up

The auditor follows up from the same request: adds a **team reply** and notifies the tagged clients again. No fixed schedule.

- Who: writers. Another org's engagement `404`.
- Body (optional; unknown fields rejected): `{ "message": "Any news on the August gap?" }`. `message` is 0-10000 characters; without it the reply says "Following up on this request."
- Response `201`:

```json
{ "reply": { "id": "9f3a...", "askId": "ASK-1", "authorKind": "team", "body": "Any news on the August gap?", "files": [], "...": "as in the thread" },
  "notified": 1 }
```

`notified` is how many tagged clients with portal access were told (can be `0`; the reply is still added).

- Rate limit: **one follow-up per request per hour**, counted across all team members (`429 follow_up_too_soon`, `Retry-After` in seconds). A double submit is therefore safe: the second call is `429`.
- Errors: `404 engagement_not_found`, `404 request_not_found`, `409 engagement_archived`, `409 request_not_open` (a draft, resolved, withdrawn), `422 no_client_contacts` (nobody is tagged), `422 invalid_body` (too long, NUL), `422` validation array, `429 follow_up_too_soon`, `403 forbidden` (provider_admin).
- Side effects: a team reply (audit `request_reply_added`), audit `request_follow_up` (`ask_id`, `reply_id`, `notified`), `request_follow_up` notifications and emails to the tagged clients with portal access.

### GET /api/v1/engagements/{engagement_id}/requests/activity

The engagement's request notifications for admins and members. Documented in [tasks-and-notifications.md](tasks-and-notifications.md#request-notifications-be-10--merging-pr-412).

Team replies (`POST .../replies`) also notify the tagged clients with portal access (`request_reply`), unless the request is a draft or withdrawn or the reply was a repeated `Idempotency-Key`.

---

## Client portal  `[merging: PR #399]`

The client portal is documented in [client-portal.md](client-portal.md). Clients see only requests that were sent, reply with `author_kind: client`, and cannot reply to a withdrawn request (`409 request_withdrawn`).
