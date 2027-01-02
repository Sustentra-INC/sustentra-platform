# Sustentra API contract book

For the frontend developer. This is the contract for every route the staging backend serves, written from the backend code, one file per screen or area. The route list is generated from the app, so none is missed: `python scripts/list_api_routes.py` prints it, and `python scripts/list_api_routes.py --check docs/api-contracts` fails if a route is not written in this book.

## How to use this book

0. For the screen-by-screen list of calls, start with [screens.md](screens.md).
1. Find your screen in the [index](#index). Each file lists every route that screen calls, in the order the screen uses them.
2. [flows.md](flows.md) has the main sequences as numbered call lists (sign in, open an engagement, upload and review, sign-off, requests, comments, activity). Read the flow for your screen first.
3. Each route gives: who may call it, parameters, request body, response, every error status with its `detail`, side effects, idempotency, and UI notes. JSON examples show real field names and types; ids and times are illustrative.
4. **Status tags.** `[live on staging]`: in the code that is deployed to staging. `[merging: PR #n]`: in an open PR, written from the PR body and checked against the PR branch's code; do not call it until the PR is merged and deployed. `[coming]`: not built yet, no routes documented. [changelog.md](changelog.md) says which PRs this version covers.
5. **Unknown fields.** Responses can gain fields. Ignore fields you do not know. Request bodies are stricter: most reject unknown fields with `422`, so send only what is documented.
6. A wrong guess breaks staging data. When a page says "do not", it is because the server cannot protect against it. See [Do not](#do-not).

Text shown to users says "Sustentra's AI", never a model or vendor name. Some responses carry `model` / `provider` fields for the admin: do not display them.

## Index

| File | Screen or area |
|---|---|
| [auth.md](auth.md) | Sign-in (password, then email code), session, password reset, invite acceptance |
| [engagement-setup.md](engagement-setup.md) | Engagement list, create, open, update, archive; the Setup settings object; reference lists |
| [supporting-documents.md](supporting-documents.md) | Evidence tree, documents, upload, reading, value review, accept all, placements, Unassigned folders, Block 1 folders |
| [methodology-review.md](methodology-review.md) | Methodology review fields, suggestions, decisions, rows |
| [verification.md](verification.md) | Recalculation (Results), calculation line schedule and trace, line decisions |
| [findings-page.md](findings-page.md) | Findings and conclusions: typed fields, review trail, the page's Accept and Review |
| [requests.md](requests.md) | Request lifecycle, Requests tree and categories, threads, replies and files, save or replace |
| [comments-and-signoff.md](comments-and-signoff.md) | Team comments on boxes; reviewer sign-off and stale |
| [activity-log.md](activity-log.md) | Engagement activity log, Evidence activity, organization audit log |
| [dashboard.md](dashboard.md) | Which calls feed the dashboard (it has no route of its own) |
| [workpaper-and-output.md](workpaper-and-output.md) | Excel workpaper, kept copies, workpaper items (findings, examinations) |
| [ai-agreement.md](ai-agreement.md) | AI agreement check: a second, independent reading labels each value `agree`, `disagree`, `ai_silent` or `not_checked` (off by default) |
| [assistant.md](assistant.md) | Ask Sustentra: questions answered from the engagement's live data, with citations and draft requests; the read-only Methodology routes |
| [members-and-invites.md](members-and-invites.md) | Org users, invites (with `engagement_ids`), engagement members, member directory, org settings |
| [client-portal.md](client-portal.md) | Client contact invites, and the client's portal routes |
| [tasks-and-notifications.md](tasks-and-notifications.md) | Tasks and the notification bell |
| [provider-admin.md](provider-admin.md) | Sustentra staff: organizations and spend |
| [screens.md](screens.md) | Screen by screen: every endpoint each screen needs, with frontend wiring status, and the routes no screen uses |
| [flows.md](flows.md) | End-to-end call sequences |
| [locked-categories.md](locked-categories.md) | Emission category lock: how locked and partial figures read, and its 409 codes |
| [frontend-integration.md](frontend-integration.md) | After the demo-site merge: open design calls, contract mismatches, wiring left |
| [changelog.md](changelog.md) | What changed in this book |

Client portal: `[merging: PR #399]`. See [client-portal.md](client-portal.md).

## Base URL and authentication

- **Base URL**: `https://staging.sustentra.com`. The API is under `/api` on the **same origin** as the app. Every path in this book starts with `/api/v1`. (The older `/v1/...` mount exists only in local development and is never on staging.) There is no OpenAPI page on staging (`/api/v1/docs` is local only).
- **Sign-in** is two steps: `POST /api/v1/auth/login` (email, password, company slug), then `POST /api/v1/auth/login/verify` with the 6-digit code emailed to the user. See [auth.md](auth.md). Waits after repeated failures (5 password attempts per email and IP, then 1, 5, 15 minutes; 10 wrong codes per user in 30 minutes), codes valid 10 minutes. No account lock.
- **Session cookie**: `__Host-session`, set by `login/verify`. `HttpOnly`, `Secure`, `SameSite=Strict`, path `/`. Absolute lifetime 7 days, idle timeout 8 hours. A request renews it, except one sent with the `X-Background-Poll` header (reads the page makes on a timer by itself). Browser code cannot read it: use `fetch(url, { credentials: "include" })` (same origin) and nothing else. There is no token and no `Authorization` header.
- **CSRF**: every `POST`, `PUT`, `PATCH`, `DELETE` must come from the app's own origin. The server checks the `Origin` header (or `Referer`); a browser sends it itself. A missing or foreign origin is `403 {"detail": "Forbidden origin"}`. So scripts (curl, Postman) need `Origin: https://staging.sustentra.com`.
- **Content type**: a write with a body must be `Content-Type: application/json`, otherwise `415 {"detail": "Content-Type must be application/json"}`. The only exceptions are the multipart routes: `POST .../documents/upload` and (`[live on staging]`) `POST .../requests/{ask_id}/replies`. For those, let the browser set `Content-Type` (with its boundary) from a `FormData`; never set it by hand.
- **A 401** looks like `{"detail": "Not authenticated"}` and means: no cookie, expired or revoked session, or the user or company was suspended. Send the user to sign-in and keep their unsent input. Do not retry. Every route except the public ones in [auth.md](auth.md) answers it.
- **A 403** is `{"detail": "Forbidden"}` for the wrong role (some routes use a sentence or code, listed per route).
- **Rate limits**: `/api/v1/auth/*` shares one bucket per client IP (100 requests per 5 minutes); `429` with a `Retry-After` header and the body `{"error": "Rate limit exceeded: ..."}` (note: `error`, not `detail`). `GET /api/v1/orgs/{org_id}/notifications/unread-count` and `GET /api/v1/auth/me` have their own higher per-session limit (600 per minute). Tasks, invites and logins have their own limits, listed on their pages.

## Roles

| Role | Who | Can do |
|---|---|---|
| `org_admin` | a company's administrator | everything in their own org: every engagement of the org, users, invites, org settings, org audit log, all tasks |
| `org_member` | a company's team member | work on the engagements they are assigned to (read and write); see only those engagements; create engagements (and are added to what they create); personal tasks and notifications; comment, sign off |
| `provider_admin` | Sustentra staff (no organization: `org_id` is `null`) | read-only support across every org (engagements, documents, activity, audit logs); manage organizations and see spend ([provider-admin.md](provider-admin.md)). **Gets `403` on every write to an engagement** (upload, review, requests, comments, sign-off ...) and has no tasks or notifications of their own |
| `client` | the client's own user, in the client portal | `[merging: PR #399]`. Only the `/api/v1/portal` routes, `GET /auth/me` and `POST /auth/logout`; every other route is `404 not_found`. See [client-portal.md](client-portal.md) |

How routes say it: "readers" = org_admin, org_member (if assigned) and provider_admin; "writers" = org_admin and org_member (if assigned). "Org admin only" routes (users, invites, org settings, org audit log, all tasks) also accept a provider_admin acting on any org, unless the page says otherwise.

## Per-engagement access

- An **org_admin** sees every engagement of their org. A **provider_admin** reads every engagement of every org.
- An **org_member** sees only the engagements they are a member of. A member list is kept per engagement ([members-and-invites.md](members-and-invites.md)): an invite can name `engagement_ids`; an engagement starts with its creator only; admins and members add or remove people.
- **Refusals are `404`, never `403`**, so the existence of an engagement is not revealed. The same `404` is returned for an engagement of another org, an unknown id, a malformed id, and an engagement an org_member is not on. The same rule covers every record that belongs to an engagement: a `document_id`, `evidence_id`, `candidate_id`, `run_id` or `approved_evidence_id` of another org or another engagement answers `404`, as if it did not exist.
- Wording of that `404` depends on the router: most answer a sentence (`Engagement not found.`, `Document not found.`, `Evidence not found.`, `Processing run not found.`); the coded routers answer `engagement_not_found` (see below). Handle both by the status code.
- Org-level routes (`/api/v1/orgs/{org_id}/...`) answer `404 {"detail": "Organization not found"}` for another org's id.
- A person removed from an engagement loses access at once: their next call is `404`. Handle `404` on any engagement route by returning the user to the engagement list.
- `GET /api/v1/engagements/{engagement_id}/documents` and `.../processing-runs` answer `200` with an empty list for another org's engagement when the caller is an org_admin (they filter by org). Open the engagement first (`GET /api/v1/engagements/{engagement_id}`).

## Error shapes

Every error has an HTTP status and a body. The body is one of these shapes, depending on the route:

1. **Sentence**: `{"detail": "Engagement is archived."}`. The older routes. The text is written for the user and can be shown as it is. Do not match on the exact words (they can be improved): branch on the status code.
2. **Code**: `{"detail": "engagement_archived"}`. The newer routes. `detail` is a stable machine code (`lower_snake_case`); show your own text for it.
3. **Code plus data**: `{"detail": "already_signed", "current": {...}}`, `{"detail": "count_changed", "current_count": 9}`, `{"detail": "already_placed", "action": "saved", "document_id": "..."}`, `{"detail": "<sentence>", "code": "no_route"}` (calculation line decisions), `{"detail": "Password does not meet the requirements", "violations": [...]}`.
4. **Object detail** (three Evidence actions only): `{"detail": {"code": "name_reserved", "message": "..."}}` (`name_reserved`, `level2_name_taken`, `level2_system_created`).
5. **Validation**: `422 {"detail": [{"type": "...", "loc": ["body", "field"], "msg": "...", "input": ...}]}`. FastAPI's own, for malformed JSON, missing or wrong-type fields, unknown fields. `detail` is an **array** here. A validator that raises (`Value error, unknown settings: x`) is in `msg`.
6. **Not `detail` at all**: `429` rate limit `{"error": "Rate limit exceeded: ..."}`.

A safe client reads errors like this:

```ts
function readError(status: number, body: any): { code?: string; message: string } {
  const d = body?.detail;
  if (Array.isArray(d)) return { code: "validation_error", message: d.map((e) => e.msg).join("; ") };
  if (d && typeof d === "object") return { code: d.code, message: d.message };
  if (typeof d === "string") return /^[a-z][a-z0-9_]*$/.test(d) ? { code: d, message: d } : { message: d };
  return { message: body?.error ?? `Request failed (${status})` };
}
```

Which routes use which:

| Style | Routes |
|---|---|
| Code | engagement comments, sign-offs, accept-all and its preview (`engagement_not_found`, `engagement_archived`, ...); request categories (`invalid_category`, `category_exists` ...); engagement members (`user_not_in_org`, `member_not_found`, `last_member` only); Setup settings saves (`invalid_materiality`, `contact_*`, `team_*`, `settings_too_large`); invites (`engagement_not_in_org`); tasks (`assignee_not_member`); review save (`busy_try_again`); `[live on staging]` request threads and replies; `[live on staging]` save or replace and arrivals; `[live on staging]` activity log |
| Code plus data | sign-off `already_signed`; accept-all `count_changed`; `[live on staging]` `already_placed`; calculation line decisions (`code`); password reset and invite acceptance (`violations`) |
| Object detail | Evidence actions: rename fuel (`name_reserved`, `level2_name_taken`), create line (`name_reserved`), delete fuel (`level2_system_created`) |
| Sentence | everything else: auth, org users and invites, tasks and notifications, engagements, documents and upload, processing runs, review decisions, Evidence actions (other errors), Methodology review, calculation line decisions (state errors), requests actions (create, edit, send, resolve, withdraw, move), workpaper items, export, provider admin, org audit log |
| Validation array | any route, for a malformed body or query |

Infrastructure answers (any route): `403 {"detail": "Forbidden origin"}`, `415 {"detail": "Content-Type must be application/json"}`, `413 {"detail": "File is too large. The maximum upload size is 25 MB."}` (upload routes), `429` as above, `503` for the workpaper download when it cannot be recorded (`Retry-After`).

## Pagination

Five conventions. Each list route's page says which one it uses.

| Convention | Routes | Request | Response |
|---|---|---|---|
| Page number | org users, provider orgs | `page` (from 1), `page_size` (1-100, default 20) | `items`, `total`, `page`, `page_size` (users also `max_users`, `seats_used`) |
| Limit and offset | tasks (`/mine`, org list), notifications (own and org), workpaper copies | `limit`, `offset` | `items` (tasks and notifications org list also `total`; own notifications `unread_count`; copies `total`, `limit`, `offset`) |
| Cursor | org audit log, Evidence activity, `[live on staging]` engagement activity | `cursor` (opaque), `limit` | `items`, `next_cursor` (`null` on the last page). Send the same filters with every page; a cursor from other filters is `400` |
| Capped list | comments (`limit` up to 1000, with `total` and `truncated`), member directory (200), assignees (500), signoff history (5000) | `limit` where offered | `items` |
| None | engagements, documents, processing runs, workpaper items, signoffs, the trees | none | the whole list. Large lists are bounded server-side |

## Idempotency and double submits

The server protects a few routes. For the rest, a double click or a retry does it twice.

| Route | Protection |
|---|---|
| `POST .../documents/upload` | send `client_upload_id` (one UUID per file, reused on retry): a retry returns the stored document |
| `POST .../requests` | the client-chosen `id`: a repeat is `409 A request with this id already exists.` Methodology-row requests: one open request per row (repeat returns it, `200`) |
| `POST .../requests/{ask_id}/replies` `[live on staging]` | header `Idempotency-Key` (1-128 characters of `A-Za-z0-9._:-`): a retry returns the first reply (`200`); same key on another request is `409 idempotency_key_reused` |
| `POST .../replies/{reply_id}/files/{file_id}/save` and `/replace` `[live on staging]` | idempotent per file: same call again is `200 already_saved: true`; any other call on a placed file is `409 already_placed` |
| `POST .../comments` | same author, same target, same text within 10 seconds returns the existing comment (`200`) |
| `POST .../signoffs` | serialised per engagement: two clicks give one event and one `409` |
| `POST .../engagements/{id}/members` | already a member: `200`, nothing changes |
| `POST .../accept-all` | a second submit accepts 0 |
| `POST .../processing-runs` | asking while a run is active returns that run |
| `POST .../methodology-review/prefill` | a running read is joined; an unchanged one is reused |
| `PUT .../fields/{field}/review` | **not** idempotent: each call adds a decision (the newest wins) |
| `PUT .../workpaper-items/...`, `PATCH .../engagements/{id}` | replace: repeating the same body is safe, but see "Do not" |
| `DELETE ...` | a repeat is usually `404` ("already deleted"): treat as done |

**Not idempotent, no protection**: `POST /engagements`, `POST /orgs/{org_id}/tasks`, `POST /orgs/{org_id}/invites` (a repeat is `409`, which is safe), `POST /orgs/{org_id}/invites/bulk` (a repeat reports `already_member`), `POST .../requests/send` (a repeat is `409`, safe), `POST .../methodology-review/rows`, `POST .../evidence-lines`, `POST .../evidence-folders`, `POST .../request-categories` (a repeat is `409`). Disable the button while a call is in flight and never retry one automatically.

## File uploads

- **Size**: 25 MB per file (the server's `MAX_UPLOAD_MB`, default 25; the proxy allows the file plus 1 MB for the multipart envelope). Over the limit is `413 {"detail": "File is too large. The maximum upload size is 25 MB."}` on `documents/upload`, and `413 file_too_large` on replies `[live on staging]`. The check happens before the body is read, so the browser may see the connection close (`Connection: close`): show the same message when the request fails with a network error on a file over 25 MB.
- **Types** (documents): PDF, Word (`.doc`, `.docx`), Excel (`.xls`, `.xlsx`), CSV, text, email (`.eml`, `.msg`), and scans or photos (PNG, JPG, TIFF, HEIC/HEIF). Anything else is `415` with a sentence naming the file. Replies `[live on staging]` are stricter: the extension must be one of those and the bytes must match it (`415 unsupported_type`); 0-10 files per reply; empty files are `422 empty_file`.
- **Multipart only** on the upload and reply routes. No chunked or resumable upload.
- **Excel workpaper** copies are capped at 50 MB each (`413` on export).
- Files are stored per organization and never served from a public URL: every file is fetched through an authenticated route (`/download`, `/preview`, page images).

## Do not

Rules that protect staging data. The server cannot refuse these, so the frontend must not do them.

1. **Never send a partial or stale `settings` object** to `PATCH /engagements/{id}`. It replaces the whole object: every key you leave out is deleted (except the four server-owned keys). Setup autosave must send the complete object from `GET`, with only the user's edit changed, and replace local state with the response. Re-fetch before saving if another tab may have saved. See [engagement-setup.md](engagement-setup.md).
2. **Never invent or edit server-owned settings** (`evidenceLines`, `evidenceFolders`, `evidenceLevel2Names`, `requestCategories`, `retiredLineKeys`) through Setup. Use the Evidence actions and the category routes. Echoing them back unchanged is harmless (they are ignored).
3. **Never retry a non-idempotent `POST` blindly** after a timeout or network error (see the table above): reload the list and look, then decide. Upload only with a stable `client_upload_id`; reply only with a stable `Idempotency-Key`.
4. **Never `PUT` a request** (`workpaper-items/ask/...`): it is refused (`409`). Use the request actions. Never `PUT` a methodology item (`422`).
5. **Never `PUT` a partial payload** to `workpaper-items/.../{key}`: it replaces the whole payload. Read the item, change one key, send it all back. The server keeps `placements`, `folderId`, `rereadPending` and `origin` on documents, but nothing else. For a document item this is a whole-object write: re-read the item immediately before the PUT and never PUT from a stale copy. Never use it to change a facility (use `POST .../documents/{id}/facility`) or to write `supersedes` / `origin` relationships (written by save/replace and the reviewer actions).
6. **Never build a request `category`, a line key, a folder key or a task link by hand.** Take them from the responses (`lines[].key`, `placement_from`, `folders`, tree node keys, a task's `link`).
7. **Never send `uploaded_by`, `reviewer_id`, or the actor** in any body: the server uses the session. Unknown fields are rejected (`422`) on most routes.
8. **Do not call the legacy and internal routes** (list in the next section).
9. **Do not poll the heavy reads** (`evidence-tree`, `recalculation`, `methodology-review`) on a timer. Poll only: `GET .../processing-runs` or the batch while reads are in flight (every 2-3 seconds), `GET .../methodology-review/auto-read` while a read runs, and the notification `unread-count` (about once a minute). Re-fetch the others after the user's own action.
10. **Do not use bulk and admin routes in loops** (invites have per-org hourly and daily caps; `DELETE /orgs/{org_id}/users/{user_id}` erases a person and cannot be undone: confirm with the user first).
11. **Do not hide a failure.** On `409` and `422` show the sentence (or your text for the code) and keep the user's input. On `401` go to sign-in. On `404` for an engagement, go back to the engagement list. On `5xx`, say it failed and let the user retry.
12. **Do not trust the role in the UI for security.** Hide controls by role, but expect `403` and `404` anyway.
13. **Do not show model names, vendor names or ids.** The UI says "Sustentra's AI".
14. **Engagements are archived, never deleted.** Most writes on an archived engagement answer `409` (`Engagement is archived.` or `engagement_archived`): upload, Evidence actions, Methodology, requests, comments, sign-off, workpaper items. Not every write checks it: `PATCH /engagements/{id}` (needed to reactivate), engagement member changes and tasks still work. Value review decisions and re-reads (`PUT /evidence/{id}/fields/{field}/review`, `POST /documents/{id}/processing-runs`, `POST /documents/{id}/pipeline/process`) answer `409 Engagement is archived.` since 5 Dec. Do not rely on `409` to keep an archived engagement quiet: disable those controls in the UI when `status` is `archived`. Reads and `GET .../export` always work.
15. **Test with staging's own test data**, never with a client's real documents.

## Internal and legacy routes (not for the UI)

These exist in the app. Each is in the generated route table and is listed here so nothing is unaccounted for. Do not build screens on them.

| Route | Reason |
|---|---|
| `POST /api/v1/engagements/{engagement_id}/documents` | registers metadata for an already stored file; upload does this |
| `POST /api/v1/documents/{document_id}/pipeline/process`, `POST /api/v1/pipeline/local/process-document` | read-now routes for local tools and tests; use `processing-runs`. `local/process-document` answers 404 on staging and prod |
| `GET /api/v1/pipeline/runs/{pipeline_run_id}`, `GET /api/v1/pipeline/evidence/{evidence_id}/latest-run`, `GET /api/v1/pipeline/evidence/{evidence_id}/status` | pipeline internals |
| `POST /api/v1/evidence/{evidence_id}/approved-evidence/project`, `GET /api/v1/evidence/{evidence_id}/approved-evidence/latest`, `GET /api/v1/approved-evidence/{approved_evidence_id}`, `GET /api/v1/engagements/{engagement_id}/approved-evidence` | the older approved-evidence projection; the recalculation reads decisions directly |
| `POST /api/v1/methodology/s2/run` | the older S2 methodology engine |

They are described briefly in [supporting-documents.md](supporting-documents.md) and [assistant.md](assistant.md).
