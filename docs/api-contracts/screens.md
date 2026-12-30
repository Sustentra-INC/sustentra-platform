# Screen-by-screen endpoint guide

For Debo. This page lists, for every screen in the app, the backend endpoints that screen needs. Read the screen's table, wire it, and you do not need to read backend code.

It is built from the contract book in this folder. The book is the authority: each row links to the section that has the full request, response and errors. Nothing here is invented. Every route the backend serves is either in a screen table below or in [Routes no screen uses](#routes-no-screen-uses).

Paths all start with `/api/v1`. Status tags in the book (`[live on staging]`, `[coming]`) are explained in the [README](README.md#how-to-use-this-book).


## Index

1. [Sign in](#1-sign-in)
2. [Activate account](#2-activate-account)
3. [Forgot and reset password](#3-forgot-and-reset-password)
4. [App shell](#4-app-shell)
5. [Dashboard](#5-dashboard)
6. [Engagement setup](#6-engagement-setup)
7. [Upload dialog](#7-upload-dialog)
8. [Supporting documents](#8-supporting-documents)
9. [Methodology review](#9-methodology-review)
10. [Verification](#10-verification)
11. [Findings and conclusions](#11-findings-and-conclusions)
12. [Output and workpaper export](#12-output-and-workpaper-export)
13. [Requests](#13-requests)
14. [Activity log](#14-activity-log)
15. [Glossary](#15-glossary)
16. [Members, invites and org admin](#16-members-invites-and-org-admin)
17. [Provider admin](#17-provider-admin-sustentra-staff)
18. [Routes no screen uses](#routes-no-screen-uses)

## Read this first

### Base URL and auth

- The API is on the same origin as the app: `https://staging.sustentra.com/api/v1/...`. In the frontend call `api("/engagements")` from `frontend/lib/api.ts`. It adds `/api/v1`, sends the cookie (`credentials: "same-origin"`) and turns errors into an `ApiError` with `status`, `detail` and `body`.
- Auth is one session cookie, `__Host-session`. It is `HttpOnly`, so your code cannot read it. There is no token and no `Authorization` header. The cookie is set by `POST /auth/login/verify`.
- CSRF: every `POST`, `PUT`, `PATCH` and `DELETE` must carry the app's own `Origin`. The browser does this for you. A foreign origin is `403 Forbidden origin`.
- JSON bodies need `Content-Type: application/json` (`api()` sets it). Multipart routes (document upload, request replies) need a `FormData`: never set `Content-Type` by hand.
- A `401 {"detail": "Not authenticated"}` on any route means the session ended. Send the user to sign-in and keep their unsent input. Do not retry.
- Full text: [README, Base URL and authentication](README.md#base-url-and-authentication).

### Error shape and coded errors

`detail` is one of three things. Branch on the **status code** first.

| Shape | Example | What to do |
|---|---|---|
| Sentence | `{"detail": "Engagement is archived."}` | Older routes. Show it as is. Never match on the words |
| Code | `{"detail": "engagement_archived"}` | Newer routes (comments, sign-off, accept-all, request categories, threads, activity). Show your own text for the code |
| Code plus data | `{"detail": "count_changed", "current_count": 9}` | Use the extra fields (`current`, `current_count`, `violations`, `action`) |
| Object | `{"detail": {"code": "name_reserved", "message": "..."}}` | Three Evidence actions only |
| Validation | `422 {"detail": [{"loc": [...], "msg": "..."}]}` | `detail` is an array here |
| Rate limit | `429 {"error": "Rate limit exceeded: ..."}` | No `detail`. Read `Retry-After` |

The client in `lib/api.ts` already reads sentence, `message` and validation arrays into `ApiError.detail`; the code stays in `ApiError.body`. The `readError()` helper in the [README](README.md#error-shapes) handles every shape.

The same statuses mean the same thing everywhere:

| Status | Meaning |
|---|---|
| 401 | Session ended. Go to sign-in |
| 403 `Forbidden` | Wrong role (for example `provider_admin` writing, or `org_member` on an admin route) |
| 404 | Not found, or not yours. Engagement refusals are always `404`, never `403`, so the engagement is not revealed. On any engagement route, go back to the engagement list |
| 409 | State refused it: archived engagement, already decided, already sent. Show the sentence and keep the user's input |
| 413 / 415 | Upload too big (25 MB) or a type we cannot read |
| 422 | Input does not fit. Show the message, keep the user's input |
| 429 | Too many calls. Wait `Retry-After` seconds |
| 503 | Workpaper could not be recorded. Nothing was sent. Retry (`Retry-After: 5`) |

### Idempotency, `Idempotency-Key` and `client_upload_id`

- **Upload a document**: make one UUID `client_upload_id` per file, once. Reuse it on every retry of that file. A retry then returns the stored document and not a second copy. Never retry an upload without it.
- **Post a reply** on a request: send header `Idempotency-Key` (1 to 128 characters of `A-Za-z0-9._:-`), one UUID per submit attempt, reused on retry. A retry returns the first reply (`200`). The same key on another request is `409 idempotency_key_reused`.
- **Raise a request**: you choose the request `id`. A repeat is `409 A request with this id already exists.`: treat it as done.
- **Save or replace a reply file**: the same call again is `200 already_saved: true`. Any other call on a placed file is `409 already_placed`.
- **Safe to repeat**: processing runs (an active run is returned), accept-all (second call accepts 0), engagement member add, sign-off double click (one event, one `409`), comment double post within 10 seconds, `PATCH` and `PUT` with the same body.
- **Not safe**: create engagement, create task, invite, add Methodology row, add line, add folder, add category, send requests, review `PUT` (each call adds a decision). Disable the button while the call is in flight. Never retry these automatically.
- Full table: [README, Idempotency](README.md#idempotency-and-double-submits).

### Pagination

| Convention | Routes | Request | Response |
|---|---|---|---|
| Page number | org users, provider orgs | `page` from 1, `page_size` 1 to 100 | `items`, `total`, `page`, `page_size` |
| Limit and offset | tasks, notifications, workpaper copies | `limit`, `offset` | `items` (plus `total`, `unread_count`) |
| Cursor | org audit log, engagement activity, evidence activity | `cursor`, `limit` | `items`, `next_cursor` (`null` on the last page). Send the same filters with every page, or it is `400` |
| Capped list | comments, member directory, assignees, signoff history | `limit` where offered | `items` |
| None | engagements, documents, processing runs, workpaper items, the trees | none | the whole list |

### `409 busy_try_again` and stale handling

- `409 busy_try_again` comes from the value review `PUT` and from accept-all. Two writes met at the same moment. Retry **once** after a short pause. If it comes again, show "Try again".
- `409 count_changed` (accept-all): the document changed after the preview. Run the preview again and ask the user again.
- `409 state_changed` (calculation line decisions): someone else changed it a moment ago. Reload the trace and schedule.
- `409 This document was already moved from there` (placements) and `409 Another reviewer already chose a facility` (facility): another tab moved it first. Nothing was saved. Reload Supporting documents.
- **Stale sign-off** is not an HTTP error. A sign-off goes `stale: true` when anything it depends on changes. It stays the current sign-off. Re-read `GET /engagements/{engagement_id}/signoffs` after every change that could cause it, and show "signed, needs review again". To sign again, cancel first, then sign (`sign` on a stale one is `409 already_signed`).
- Never send a stale Setup object: `PATCH /engagements/{engagement_id}` replaces the whole `settings`. See [the Do not list](README.md#do-not).
- Reloading is the answer to every `404` and `409` that says "reload".

### Demo (fixture) mode or backend mode

- The mode is the build-time env `NEXT_PUBLIC_S1_DATA_MODE`: `fixture` (the demo site) or anything else, which is backend mode (`frontend/features/s1/pages/S1WorkpaperApp.tsx` reads it as `dataMode`).
- In fixture mode `lib/api.ts` never calls the network. It sends every call to the in-browser `features/s1/demo-backend`, which answers the same paths with the demo engagement's data. There is no sign-in and no cookie. The Network tab shows no `/api/v1` calls. `app/page.tsx` skips the session check. The Ask Sustentra chat route (`app/api/assistant/route.ts`) works only in this mode and answers `404` otherwise.
- In backend mode every call goes to the real server, with the session. `app/page.tsx` sends a visitor with no session to the sign-in page.
- Screens that are demo-only today (no live wiring) are listed in [frontend-integration.md, section 5](frontend-integration.md). The rows below say `to wire` for those.

### Frontend status values

| Value | Meaning |
|---|---|
| `wired` | The real client already calls it (`frontend/features/*/api`, `features/auth`, `features/tasks`, `features/admin`) |
| `partly` | Called, but differently from the contract. The cell links the row in [frontend-integration.md](frontend-integration.md) |
| `to wire` | Not called by the real client yet |

### Roles

`org_admin` (company administrator), `org_member` (team member, sees only engagements they are on), `provider_admin` (Sustentra staff, read-only on engagements, no organization), `client` (client portal, `[coming]`, no routes yet). "Readers" are org_admin, org_member (if assigned) and provider_admin. "Writers" are org_admin and org_member (if assigned). See [README, Roles](README.md#roles).

---

## 1. Sign in

Two steps: email and password, then a 6-digit code from email. Staff sign in at `/provider-admin/login`, companies at `/org/<slug>/login`. Same routes.

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Submit email and password | `POST` | `/api/v1/auth/login` | `email`, `password`, `org_slug` (omit for staff) | `challenge_id`, `expires_in` | 401 `Invalid credentials` (one body for every failure), 429 with `Retry-After` (a wait after 5 failed attempts from this IP, growing to 15 min), 422 | [auth.md: login](auth.md#post-apiv1authlogin--live-on-staging) | wired |
| Ask for another code | `POST` | `/api/v1/auth/login/resend` | `challenge_id` | `202 {status}` | 410 start again at step 1, 429 wait 60 s (3 resends at most) | [auth.md: resend](auth.md#post-apiv1authloginresend--live-on-staging) | wired |
| Submit the code | `POST` | `/api/v1/auth/login/verify` | `challenge_id`, `code` | `user_id`, `org_id` (null for staff), `role`; sets the cookie | 401 `Invalid or expired code` (3 wrong codes end the challenge: back to step 1), 429 | [auth.md: verify](auth.md#post-apiv1authloginverify--live-on-staging) | wired |
| Learn who signed in, route by role | `GET` | `/api/v1/auth/me` | none | `id`, `email`, `full_name`, `role`, `org_id`, `org_slug` | 401 | [auth.md: me](auth.md#get-apiv1authme--live-on-staging) | wired |

Order: login, then (resend if asked), then verify, then `GET /auth/me`, then open the engagement list (see [App shell](#4-app-shell)).

Permissions: public until verify. Locked account and wrong password look the same on purpose. Show `Retry-After` as a wait. The `/auth/*` routes share one limit of 100 requests per 5 minutes per IP.

## 2. Activate account

The page behind the invite link. The user sets a password. They are not signed in afterwards.

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Check the link, show the company and name | `GET` | `/api/v1/auth/invite/validate` | query `token` | `email`, `first_name`, `last_name`, `org_name`, `org_slug` | 400 `This invite link is invalid or has expired...` (24-hour links) | [auth.md: invite validate](auth.md#get-apiv1authinvitevalidate--live-on-staging) | wired |
| Set the password | `POST` | `/api/v1/auth/invite/accept` | `token`, `password` (12 to 128 characters) | `user_id`, `org_slug`, `accepted_at` | 400 bad link, 422 `Password does not meet the requirements` with `violations[]` (the token stays usable: show them) | [auth.md: invite accept](auth.md#post-apiv1authinviteaccept--live-on-staging) | wired |

Order: validate on load, accept on submit, then send the user to `/org/<org_slug>/login`.

Permissions: public. The token is single use: a second accept is `400`.

## 3. Forgot and reset password

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Ask for a reset link | `POST` | `/api/v1/auth/password-reset/request` | `email`, `org_slug` (omit for staff) | `message` (always `200`) | 422, 429. Always say "If that email exists, a link was sent" | [auth.md: reset request](auth.md#post-apiv1authpassword-resetrequest--live-on-staging) | wired |
| Set a new password | `POST` | `/api/v1/auth/password-reset/confirm` | `token`, `password` | `message` (no session) | 400 bad or expired link (15 min), 422 with `violations[]` (token stays usable) | [auth.md: reset confirm](auth.md#post-apiv1authpassword-resetconfirm--live-on-staging) | wired |

Permissions: public. After confirm every session of that user is revoked. Send the user to sign-in.

## 4. App shell

The frame around every screen: top bar, sidebar, Ask Sustentra, the notifications bell, My tasks, the account menu and the engagement switcher.

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Account menu: name, role, company | `GET` | `/api/v1/auth/me` | none | `full_name`, `role`, `org_id`, `org_slug` | 401 | [auth.md: me](auth.md#get-apiv1authme--live-on-staging) | wired |
| Account menu: sign out | `POST` | `/api/v1/auth/logout` | none | `status: logged_out` | 401 | [auth.md: logout](auth.md#post-apiv1authlogout--live-on-staging) | wired |
| Engagement switcher: list | `GET` | `/api/v1/engagements` | query `include_archived`, `org_id` (staff only) | `items[]` with `id`, `name`, `status`, `settings` | 401 | [engagement-setup.md: list](engagement-setup.md#get-apiv1engagements--live-on-staging) | wired |
| Engagement switcher: new engagement | `POST` | `/api/v1/engagements` | `name`, optional `client_name`, period dates, `settings` | the engagement (`201`) | 403 (staff), 422 `invalid_materiality` and other Setup codes | [engagement-setup.md: create](engagement-setup.md#post-apiv1engagements--live-on-staging) | wired |
| Switch to an engagement (fresh copy) | `GET` | `/api/v1/engagements/{engagement_id}` | none | the engagement, `settings` in read view | 404 `Engagement not found.` | {{engagement-setup|GET /api/v1/engagements/{engagement_id}|engagement-setup.md#get-one}} | to wire |
| Bell: unread count (poll about once a minute) | `GET` | `/api/v1/orgs/{org_id}/notifications/unread-count` | none | `unread_count` | 403 (staff have no bell), 404, 429 `{error}` (limit 600 per minute) | {{tasks-and-notifications|GET /api/v1/orgs/{org_id}/notifications/unread-count|tasks-and-notifications.md#unread-count}} | wired |
| Bell: open the list | `GET` | `/api/v1/orgs/{org_id}/notifications` | `unread_only`, `limit`, `offset` | `items[]` (`id`, `kind`, `title`, `link`, `read_at`), `unread_count` | 403, 404 | {{tasks-and-notifications|GET /api/v1/orgs/{org_id}/notifications|tasks-and-notifications.md#my-notifications}} | wired |
| Bell: click one, then open its `link` | `POST` | `/api/v1/orgs/{org_id}/notifications/{notification_id}/read` | none | the notification with `read_at` | 404 | {{tasks-and-notifications|POST /api/v1/orgs/{org_id}/notifications/{notification_id}/read|tasks-and-notifications.md#read-one}} | wired |
| Bell: mark all read | `POST` | `/api/v1/orgs/{org_id}/notifications/read-all` | none | `updated` | 403 | {{tasks-and-notifications|POST /api/v1/orgs/{org_id}/notifications/read-all|tasks-and-notifications.md#read-all}} | wired |
| Bell: request notifications | `GET` | `/api/v1/orgs/{org_id}/notifications` | same call | `kind` can be `request_assigned`, `request_reply`, `request_follow_up`, `request_reopened`, `client_upload`, `client_done`; items add `engagement_id`, `ask_id`; `email_status` can be `not_sent` | 403, 404 | {{tasks-and-notifications|GET /api/v1/orgs/{org_id}/notifications|tasks-and-notifications.md#request-notifications-be-10}} | to wire (BE-10, merging: PR #412) |
| My tasks: list (tabs "Assigned to me", "Asked by me") | `GET` | `/api/v1/orgs/{org_id}/tasks/mine` | `relation` (`assigned` or `requested`), `status`, `limit`, `offset` | `items[]` (task: `title`, `link`, `status`, `due_date`) | 403, 404 | {{tasks-and-notifications|GET /api/v1/orgs/{org_id}/tasks/mine|tasks-and-notifications.md#tasks-mine}} | wired |
| Assign to...: pick a person | `GET` | `/api/v1/orgs/{org_id}/tasks/assignees` | none | `items[]` (`id`, `name`, `role`) | 403, 404 | {{tasks-and-notifications|GET /api/v1/orgs/{org_id}/tasks/assignees|tasks-and-notifications.md#assignees}} | wired |
| Assign to...: create the task | `POST` | `/api/v1/orgs/{org_id}/tasks` | `title`, `assignee_user_id`, optional `note`, `engagement_id`, `target {kind, item_id}`, `due_date` | the task (`201`), with a server-built `link` | 403, 422 `assignee_not_member` and sentences, 429 (60 per hour) | {{tasks-and-notifications|POST /api/v1/orgs/{org_id}/tasks|tasks-and-notifications.md#create-task}} | wired |
| Mark a task done | `POST` | `/api/v1/orgs/{org_id}/tasks/{task_id}/done` | none | the task | 403, 404, 409 already done (treat as success) | {{tasks-and-notifications|POST /api/v1/orgs/{org_id}/tasks/{task_id}/done|tasks-and-notifications.md#done}} | wired |
| Cancel a task | `POST` | `/api/v1/orgs/{org_id}/tasks/{task_id}/cancel` | none | the task | 403, 404, 409 | {{tasks-and-notifications|POST /api/v1/orgs/{org_id}/tasks/{task_id}/cancel|tasks-and-notifications.md#cancel}} | wired |
| Ask Sustentra: why did the AI suggest this | `GET` | `/api/v1/engagements/{engagement_id}/methodology-assistant/explain` | query `field` or `q` | `matches[]` (`field`, `suggested_value`, `explanation`) | 404, 422 | {{assistant|GET /api/v1/engagements/{engagement_id}/methodology-assistant/explain|assistant.md#explain}} | partly (the chat itself is demo-only, see below) |
| Ask Sustentra: list what the AI suggested | `GET` | `/api/v1/engagements/{engagement_id}/methodology-assistant/summary` | query `document` | `suggestions[]`, `count`, `read_at` | 404 | {{assistant|GET /api/v1/engagements/{engagement_id}/methodology-assistant/summary|assistant.md#summary}} | partly (the chat itself is demo-only, see below) |
| Ask Sustentra: ask a question about the engagement | `POST` | `/api/v1/engagements/{engagement_id}/assistant/ask` | `question`, `history?` | `status`, `answer` (with `[ref]` tokens), `citations[]`, `draft_request`, `tools_used` | 404, 409 `ai_limit_reached`, 422, 502, 503 | {{assistant|POST /api/v1/engagements/{engagement_id}/assistant/ask|assistant.md#ask}} | not yet (B-8, backend live) |

Notes:
- **Top bar search** has no endpoint. It filters what the screen already loaded.
- **Ask Sustentra**: the chat route is `POST …/assistant/ask` (B-8, [assistant.md](assistant.md)): it answers from the engagement's live data on the server, cites every source and may return a draft request; it saves and sends nothing. The Next route `app/api/assistant/route.ts` is the demo's own (fixture mode only, `404` otherwise) and is not used in backend mode. The two Methodology routes above only read what Sustentra's AI already suggested. Never show a model name: say "Sustentra's AI". Not in [frontend-integration.md](frontend-integration.md).
- **Notifications and tasks**: the `link` in a task or notification is a path inside the app (`/?view=schedule&e=<engagement id>&line=<line key>`). Open it as given. Never build one by hand.
- Today the only notification kinds are `task_assigned` and `task_completed`. Treat an unknown `kind` as a plain notification.

Order on load: `GET /auth/me` first (it gives `org_id`), then `GET /engagements`, `GET .../notifications/unread-count` and `GET .../tasks/mine` in parallel.

Permissions: bell and My tasks are for org_admin and org_member. `provider_admin` gets `403 Platform admins do not have tasks or notifications` on every personal route: do not draw a bell for staff. Another org's `{org_id}` is `404 Organization not found`.

## 5. Dashboard

The engagement's overview: setup progress, document counts, review progress, results, sign-off, requests, findings and recent activity. **There is no dashboard route.** The page is built in the browser from reads other screens already use ([dashboard.md](dashboard.md)). Do not invent one.

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Name, client, period, status, Setup completeness | `GET` | `/api/v1/engagements/{engagement_id}` | none | `name`, `client_name`, `reporting_period_*`, `status`, `settings` | 404 | [dashboard.md](dashboard.md#dashboard) | to wire (the list call already carries the same fields) |
| Documents uploaded, readable, blocked | `GET` | `/api/v1/engagements/{engagement_id}/documents` | none | `items[].processing_status` | 401 (an unknown engagement is `200` with `[]`: open it first) | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/documents|supporting-documents.md#documents}} | wired |
| Runs in flight, failed reads | `GET` | `/api/v1/engagements/{engagement_id}/processing-runs` | none | `items[].status`, `error` | 401 | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/processing-runs|supporting-documents.md#processing-runs}} | wired |
| Values reviewed, waiting, issues, per scope and category | `GET` | `/api/v1/engagements/{engagement_id}/evidence-tree` | none | `counts {documents, values, accepted, to_review, issues, pct_accepted}` on every level | 404 | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/evidence-tree|supporting-documents.md#evidence-tree}} | wired |
| Methodology progress | `GET` | `/api/v1/engagements/{engagement_id}/methodology-review` | none | `fields[].decision.status`, `display_state` | 404 | {{methodology-review|GET /api/v1/engagements/{engagement_id}/methodology-review|methodology-review.md#get}} | wired |
| Reported vs recalculated | `GET` | `/api/v1/engagements/{engagement_id}/recalculation` | none | `comparisons[]`, `needs_input`, `gwp_blocked`, `quality_checks` | 404 | {{verification|GET /api/v1/engagements/{engagement_id}/recalculation|verification.md#recalculation}} | wired |
| Sign-off state, stale | `GET` | `/api/v1/engagements/{engagement_id}/signoffs` | none | `items[]` (`signed`, `stale`, `stale_reason`) | 404 `engagement_not_found` | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/signoffs|comments-and-signoff.md#signoff-get}} | to wire ([§5 row 6](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Requests: open, awaiting client, awaiting your review | `GET` | `/api/v1/engagements/{engagement_id}/requests/tree` | query `tab` (`documents`, `methodology`, `verification`) | `openCount`, `closedCount`, `statusCounts`, `tabCounts` | 422 `invalid_tab`, 404 | {{requests|GET /api/v1/engagements/{engagement_id}/requests/tree|requests.md#tree}} | to wire ([§5 row 9](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Findings | `GET` | `/api/v1/engagements/{engagement_id}/workpaper-items` | query `kind=finding` | `items[].payload` | 422 bad `kind` | {{workpaper-and-output|GET /api/v1/engagements/{engagement_id}/workpaper-items|workpaper-and-output.md#items-get}} | wired |
| Recent activity | `GET` | `/api/v1/engagements/{engagement_id}/activity` | query `limit=10` | `items[]` (`summary`, `actor`, `at`) | 404 `engagement_not_found` | {{activity-log|GET /api/v1/engagements/{engagement_id}/activity|activity-log.md#activity}} | to wire |
| Team | `GET` | `/api/v1/engagements/{engagement_id}/members` | none | `items[]` (`name`, `role`, `access`) | 404 | {{members-and-invites|GET /api/v1/engagements/{engagement_id}/members|members-and-invites.md#members-get}} | to wire |
| Comment badges | `GET` | `/api/v1/engagements/{engagement_id}/comments/summary` | none | `items[]` (`target_type`, `target_key`, `count`) | 404 `engagement_not_found` | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/comments/summary|comments-and-signoff.md#comments-summary}} | to wire ([§5 row 5](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |

Order on load: all of the above in parallel. Each is independent: one failing must not blank the page. My tasks and the bell come from the [App shell](#4-app-shell).

Notes:
- Empty is normal. A new engagement gives empty arrays, zero counts, `needs_input` entries and `signoffs` with `items: []`. Draw an empty state, not an error.
- Do not poll `evidence-tree`, `recalculation` or `methodology-review`. Re-fetch them after the user's own action. Poll only `processing-runs` (every 2 to 3 seconds) while reads are in flight.
- "Data points waiting for review" and "need a choice" are hidden by `SHOW_COVERAGE`. That is an open design call ([frontend-integration.md, section 3, item 5](frontend-integration.md)).

Permissions: any reader. An org_member sees an engagement only if assigned: otherwise every call is `404`.

## 6. Engagement setup

One screen for the engagement's name, client, period, facilities, contacts, team, materiality and calculation inputs. It autosaves.

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Open Setup: fresh engagement | `GET` | `/api/v1/engagements/{engagement_id}` | none | `settings` (read view: `clientContacts` with `id`, team with `id` and `initials`, `materialityThresholdPct`) | 404 `Engagement not found.` | {{engagement-setup|GET /api/v1/engagements/{engagement_id}|engagement-setup.md#get-one}} | to wire (Setup reads the list copy today) |
| Choices for fuels, GWP sets, grid regions, data points (once per session) | `GET` | `/api/v1/reference/recalculation` | none | `gwp_sets`, `egrid_subregions`, `stationary_fuels`, `mobile_fuels`, `vehicle_types`, `data_points[].key` | 401 | [engagement-setup.md: reference recalculation](engagement-setup.md#get-apiv1referencerecalculation--live-on-staging) | wired |
| Facility: look up grid region by ZIP | `GET` | `/api/v1/reference/egrid-zip/{zip_code}` | path `zip_code` (5 digits) | `zip`, `subregions[]` (one is definitive, several means the utility decides) | 422 `A ZIP code is 5 digits.`, 404 not in the EPA lookup | {{engagement-setup|GET /api/v1/reference/egrid-zip/{zip_code}|engagement-setup.md#egrid-zip}} | wired |
| Autosave any edit (name, period, facilities, contacts, team, materiality, `recalculation`) | `PATCH` | `/api/v1/engagements/{engagement_id}` | the **complete** `settings` from GET with the edit applied; optional `name`, `client_name`, period, `status` | the updated engagement. Replace local state with it | 422 `invalid_materiality`, `contact_*`, `team_*`, `settings_too_large`, `reporting_period_end must not be before...`; 404; 403 (staff) | {{engagement-setup|PATCH /api/v1/engagements/{engagement_id}|engagement-setup.md#patch}} | partly ([§4 row 1](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend): only the first client contact is saved) |
| Archive or reactivate | `PATCH` | `/api/v1/engagements/{engagement_id}` | `status: "archived"` or `"active"` | the engagement | 404, 422 | {{engagement-setup|PATCH /api/v1/engagements/{engagement_id}|engagement-setup.md#patch}} | wired |
| Team: pick a person from the company | `GET` | `/api/v1/orgs/{org_id}/members` | optional `q` | `items[]` (`id`, `name`, `email`) | 404 | {{members-and-invites|GET /api/v1/orgs/{org_id}/members|members-and-invites.md#member-directory}} | to wire |

Order: `GET /engagements/{engagement_id}` on open, `GET /reference/recalculation` once, then autosave with debounce.

Rules that protect data (details in [the Do not list](README.md#do-not)):
- Never send a partial `settings`. Every key you leave out is deleted, except the four server-owned keys (`evidenceLines`, `evidenceFolders`, `evidenceLevel2Names`, `requestCategories`). Echoing those back is harmless; changing them is ignored. `facilities` and `facilityDraft` are kept too when left out: send them only when this page changed them ([engagement-setup.md](engagement-setup.md)).
- Send entries back exactly as GET gave them (with their `id`). The server checks only the entries the user changed.
- On `422` keep the user's text, show the code's message and do not retry unchanged.
- Setup autosave still works on an archived engagement, so it can be reactivated.

Permissions: org_admin and org_member (if assigned) can write. `provider_admin` can read and gets `403 Forbidden` on `PATCH` and `POST`. The engagement's people are managed in [Members, invites and org admin](#16-members-invites-and-org-admin).

## 7. Upload dialog

Add one file, many files, a folder or a zip. Each file becomes a document that Sustentra's AI then reads.

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Start a batch (several files) | `POST` | `/api/v1/engagements/{engagement_id}/document-batches` | optional `label` | `batch_id` (`201`) | 404, 409 `Engagement is archived.` | {{supporting-documents|POST /api/v1/engagements/{engagement_id}/document-batches|supporting-documents.md#batches-post}} | wired |
| Upload one file | `POST` | `/api/v1/engagements/{engagement_id}/documents/upload` | multipart: `file`, `client_upload_id` (UUID, reuse on retry), optional `batch_id`, `document_type` | the document, plus `processing_run` when the server queued the first read | 413 too large (25 MB; a network error on a file over 25 MB means the same), 415 type (`.msg` not read), 409 archived, 403 (staff), 422 `client_upload_id must be a UUID.` | {{supporting-documents|POST /api/v1/engagements/{engagement_id}/documents/upload|supporting-documents.md#upload}} | wired |
| No `processing_run` came back: ask for the read | `POST` | `/api/v1/documents/{document_id}/processing-runs` | optional `canonical_type_id_override` | the run (`202` queued, `200` read inline) | 404, 409 still being read as another type, 400 file missing | {{supporting-documents|POST /api/v1/documents/{document_id}/processing-runs|supporting-documents.md#run-post}} | wired |
| Progress of a batch (poll every 2 to 3 s until `complete`) | `GET` | `/api/v1/engagements/{engagement_id}/document-batches/{batch_id}` | none | `items[].status` (`queued`, `reading`, `done`, `partial`, `failed`, `not_started`), `totals`, `complete` | 404 `Batch not found.` | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/document-batches/{batch_id}|supporting-documents.md#batch-get}} | wired |
| Progress without a batch (poll until no run is `queued`, `in_progress` or `waiting_on_chunks`) | `GET` | `/api/v1/engagements/{engagement_id}/processing-runs` | none | `items[]` (`status`, `error`, `chunks`) | 401 | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/processing-runs|supporting-documents.md#processing-runs}} | wired |

Order: make the batch (optional), upload each file with its own `client_upload_id`, request the read if the answer had no `processing_run`, poll, then refresh `GET .../evidence-tree` once when done.

Notes:
- A `failed` run has a plain `error` sentence: show it. The user can upload again.
- Upload runs through an `XMLHttpRequest` in `features/s1/api/s1Backend.ts` so it can show progress. Do not set `Content-Type`.
- Types: PDF, Word (`.doc`, `.docx`), Excel, CSV, text, `.eml`, `.msg`, PNG, JPG, TIFF, HEIC.

Permissions: writers only. On an archived engagement it is `409 Engagement is archived.`: disable the dialog when `status` is `archived`. `provider_admin` gets `403`.

## 8. Supporting documents

The Evidence screen. It has two tabs with folders (Summary documents, Unassigned, Scope 1, 2 and biogenic lines), the document view with the review panel, and the supporting schedule for a calculation line.

### 8a. The tree and its actions

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Load the tree (both views) | `GET` | `/api/v1/engagements/{engagement_id}/evidence-tree` | optional `facility_id` | `blocks.summary`, `blocks.unassigned`, `blocks.supporting.scopes[]`, `lines[]`, `facilities[]`, `set_aside[]`; each `row` has `placement_from`, `values`, `accepted`, `fromRequest`, `valuesToAccept` | 404 `Engagement not found.` | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/evidence-tree|supporting-documents.md#evidence-tree}} | partly ([§4 row 3](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend): `general` type lacks `label`, `kind`, `feedsCalculation`) |
| Plain list of documents (document lists, windowed list for 500) | `GET` | `/api/v1/engagements/{engagement_id}/documents` | none | `items[]` | 401 (other org gives `200 []`) | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/documents|supporting-documents.md#documents}} | wired |
| One document (refresh a header) | `GET` | `/api/v1/documents/{document_id}` | none | the document | 404 `Document not found.` | {{supporting-documents|GET /api/v1/documents/{document_id}|supporting-documents.md#document-get}} | to wire |
| "Arrived from requests" banner | `GET` | `/api/v1/engagements/{engagement_id}/evidence/arrivals` | optional `since` (ISO time) | `arrivals[]` (`file_name`, `action`, `values_to_accept`, `reading`), `count` | 422 `invalid_since`, 404 | {{requests|GET /api/v1/engagements/{engagement_id}/evidence/arrivals|requests.md#arrivals}} | to wire ([§5 row 4](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Dismiss the banner | `POST` | `/api/v1/engagements/{engagement_id}/evidence/arrivals/dismiss` | none | `dismissed_at` | 404 | {{requests|POST /api/v1/engagements/{engagement_id}/evidence/arrivals/dismiss|requests.md#arrivals-dismiss}} | to wire ([§5 row 4](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Add a line | `POST` | `/api/v1/engagements/{engagement_id}/evidence-lines` | `category`, `level2_label`, optional `level2`, `anchor_kind`, `anchor_id`, `label` | `line`, `evidenceLines` (`201`) | 409 `That line already exists`, 409 object `name_reserved`, 422 sentences, 409 archived | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Rename a line | `PATCH` | `/api/v1/engagements/{engagement_id}/evidence-lines/{line_key}` | `label` | `line`, `evidenceLines` | 404 already deleted, 422 | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Delete a line (its documents go to Unassigned supporting evidence) | `DELETE` | `/api/v1/engagements/{engagement_id}/evidence-lines/{line_key}` | none | `documents_moved`, `evidenceLines` | 404, 422 system line | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Rename a fuel | `PATCH` | `/api/v1/engagements/{engagement_id}/evidence-fuels/{category}/{level2}` | `name` | `level2`, `evidenceLevel2Names` | 404, 409 object `level2_name_taken` or `name_reserved`, 422 | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Delete a fuel | `DELETE` | `/api/v1/engagements/{engagement_id}/evidence-fuels/{category}/{level2}` | none | `documents_moved`, `evidenceLines` | 404, 409 object `level2_system_created` | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Add a Summary documents folder | `POST` | `/api/v1/engagements/{engagement_id}/evidence-folders` | `name` | `folder`, `evidenceFolders` (`201`) | 409 name exists, 422 (50 folders at most) | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Rename a folder | `PATCH` | `/api/v1/engagements/{engagement_id}/evidence-folders/{folder_id}` | `name` | `folder`, `evidenceFolders` | 404, 409, 422 | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Delete a folder | `DELETE` | `/api/v1/engagements/{engagement_id}/evidence-folders/{folder_id}` | none | `documents_moved`, `evidenceFolders` | 404 | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Move a document (drag or "Move to") | `POST` | `/api/v1/engagements/{engagement_id}/documents/{document_id}/placements` | `from` (the row's `placement_from`), `to`, optional `reread` (`reread` or `move_only`) | `payload`, `reread` | 409 already moved (reload), 409 choose re-read or move only, 404, 422 line gone | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Record what became of a re-read a move asked for | `POST` | `/api/v1/engagements/{engagement_id}/documents/{document_id}/reread-state` | `state` (`pending`, `failed`, `done`), `error` | `payload` | 409 no re-read waiting, 404 | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Put a bill on a facility | `POST` | `/api/v1/engagements/{engagement_id}/documents/{document_id}/facility` | `facility_id`, `expected_facility_id` (what the page believes is saved) | `payload` | 409 another reviewer chose, 409 moved by hand, 422 not in Setup, 404 | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Put a Summary document in a folder, or out | `POST` | `/api/v1/engagements/{engagement_id}/documents/{document_id}/folder` | `folder_id` or `null` | `payload` | 404, 422 only Summary documents, 409 | [supporting-documents.md: evidence actions](supporting-documents.md#evidence-actions) | wired |
| Withdraw, mark duplicate, note (a document's saved decision) | `PUT` | `/api/v1/engagements/{engagement_id}/workpaper-items/{kind}/{item_key}` | `kind` = `document`, `item_key` = the document id; body `{payload}`: the whole object, merged with what you just read | the item | 409 archived, 422 key or size (32 KB) | {{workpaper-and-output|PUT /api/v1/engagements/{engagement_id}/workpaper-items/{kind}/{item_key}|workpaper-and-output.md#items-put}} | wired |
| Evidence changes feed (the Evidence side panel) | `GET` | `/api/v1/engagements/{engagement_id}/evidence-activity` | `cursor`, `limit` (1 to 100) | `items[]`, `next_cursor` | 404, 400 `Invalid cursor` | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/evidence-activity|supporting-documents.md#evidence-activity}} | wired |
| Comment badges on documents and lines | `GET` | `/api/v1/engagements/{engagement_id}/comments/summary` | none | `items[]` | 404 `engagement_not_found` | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/comments/summary|comments-and-signoff.md#comments-summary}} | to wire |

Notes:
- After every action the answer carries the new collection (`evidenceLines`, `evidenceFolders`, `evidenceLevel2Names`). Replace your local copy with it. Then re-fetch the tree.
- Never build a line key, folder key or `placement_from` by hand. Take them from the tree.
- Deleting a line or fuel moves its documents to Unassigned supporting evidence. It does not delete documents.

### 8b. Document view and the review panel

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Open the document's record | `GET` | `/api/v1/engagements/{engagement_id}/documents/{document_id}/record` | none | `record`, `accepted`, `other_records`, `quantity_gap`, `fields` | 409 `no_record_for_type` (review value by value), `document_not_read` | [supporting-documents.md](supporting-documents.md) | wired |
| Save the record | `PUT` | `/api/v1/engagements/{engagement_id}/documents/{document_id}/record` | the whole record, with the `version` it was read at (PRO-124) | as the `GET`, `accepted: null` | 409 `record_out_of_date` (reload, keep what was typed), `busy_try_again`; 422 `value_invalid` | [supporting-documents.md](supporting-documents.md) | wired |
| Accept the record, or take it back | `POST` | `/api/v1/engagements/{engagement_id}/documents/{document_id}/record/accept`, `.../record/undo-accept`, `.../record/undo-value-accepts` (when `accepted_by_values`) | `version` on Accept (PRO-124) | as the `GET` | 422 `record_incomplete` (`missing`), 409 `record_out_of_date` | [supporting-documents.md](supporting-documents.md) | wired |
| Show the values found | `GET` | `/api/v1/documents/{document_id}/extraction-result/latest` | none | `items[]` (`candidate_id`, `field_name`, `raw_value`, `normalized_value`, `unit`, `confidence`, `source_reference`, `validation_flags`, `review_reread_changed`), `canonical_type_id` | 404 `Extraction result not found.` (no read has completed) | {{supporting-documents|GET /api/v1/documents/{document_id}/extraction-result/latest|supporting-documents.md#extraction-result}} | wired |
| Show earlier decisions | `GET` | `/api/v1/documents/{document_id}/reviews` | none | an array of decisions (`applies_to_candidate_id` can be `null`: leave unreviewed) | 404 | {{supporting-documents|GET /api/v1/documents/{document_id}/reviews|supporting-documents.md#reviews-document}} | wired |
| Source pane: how many pages | `GET` | `/api/v1/documents/{document_id}/pages` | none | `pages`, `kind` (`pdf` or `image`) | 415 not a paged file, 422 PDF unreadable | {{supporting-documents|GET /api/v1/documents/{document_id}/pages|supporting-documents.md#pages}} | wired |
| Source pane: one page picture | `GET` | `/api/v1/documents/{document_id}/pages/{page}/image` | path `page` from 1 | PNG | 404 `Page not found.`, 422 | {{supporting-documents|GET /api/v1/documents/{document_id}/pages/{page}/image|supporting-documents.md#page-image}} | wired |
| Source pane: spreadsheet, Word, text, email | `GET` | `/api/v1/documents/{document_id}/content` | none | `kind` (`sheets` or `lines`), `sheets[]` or `lines[]`, `truncated`; with `?sheet=&cell=` also `focus` | 415 (use pages), 422 too large, `sheet_not_found`, `invalid_cell`, `cell_not_found`, `sheet_required`, `focus_not_supported` | {{supporting-documents|GET /api/v1/documents/{document_id}/content|supporting-documents.md#content}} | wired |
| Show the file inline (iframe) | `GET` | `/api/v1/documents/{document_id}/preview` | none | the file (PDF, PNG, JPEG) | 415 `Preview is not available...` (a TIFF is download only) | {{supporting-documents|GET /api/v1/documents/{document_id}/preview|supporting-documents.md#preview}} | wired |
| Download original | `GET` | `/api/v1/documents/{document_id}/download` | none | the file as an attachment | 404 | {{supporting-documents|GET /api/v1/documents/{document_id}/download|supporting-documents.md#download}} | wired |
| Accept, edit, reject, need more evidence on one value | `PUT` | `/api/v1/evidence/{evidence_id}/fields/{field_name}/review` | `candidate` (the whole item as returned), `decision` (`accepted`, `edited`, `rejected`, `needs_more_evidence`), `reviewed_value` and `reviewed_unit` (edited), `reviewer_note` (required for rejected, and for edited when it replaces an existing value; 1000 characters) | the saved decision | 409 `busy_try_again` (retry once), 422 `reason_required` (edited with no reason), 400 sentences (`Say why the value is rejected...`), 404 | {{supporting-documents|PUT /api/v1/evidence/{evidence_id}/fields/{field_name}/review|supporting-documents.md#review-put}} | wired |
| Highlighter / "+ Add a value": save the figure the reviewer selected, with where it is | `POST` | `/api/v1/documents/{document_id}/added-values` | `field_name`, `record_index` (as the item, or `"new"`), `value`, `unit`, `location` (`page` + `region` fractions, or `cell`, or `line`, or `null`), `note` (the reason: required when replacing a value) | the saved decision (`reviewed_location`, `reviewer_entered: true`) | 409 `document_processing`, `document_set_aside`, `category_locked`, `Engagement is archived.`; 404 `record_not_found`, `page_not_found`; 422 `field_not_on_type`, `value_required`, `reason_required`, `value_invalid`, `location_invalid` | {{supporting-documents|POST /api/v1/documents/{document_id}/added-values|supporting-documents.md#added-values-post}} | wired (live, BackendPageView highlight mode and "+ Add a value"); the "Add a value" list does not yet offer `alternate_quantity` when the read has none (Debo: notes/debo-handoff-b1-added-values.md) |
| Remove a value the reviewer added | `DELETE` | `/api/v1/documents/{document_id}/added-values/{review_decision_id}` | none | the `retracted` decision | 404 `added_value_not_found`, 409 `already_removed`, same refusals as the POST | {{supporting-documents|DELETE /api/v1/documents/{document_id}/added-values/{review_decision_id}|supporting-documents.md#added-values-delete}} | wired (live) |
| "Accept all N": count first | `GET` | `/api/v1/engagements/{engagement_id}/documents/{document_id}/accept-all/preview` | optional `include_flagged`, `field_keys` | `would_accept`, `fields`, `skipped[].reason` | 409 `document_processing`, `document_set_aside`, `reference_document`, `engagement_archived`; 404 `engagement_not_found` | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/documents/{document_id}/accept-all/preview|supporting-documents.md#accept-all-preview}} | partly ([§4 row 2](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend): loops the per-value accept) |
| "Accept all N": do it | `POST` | `/api/v1/engagements/{engagement_id}/documents/{document_id}/accept-all` | `expected_count` (the preview's `would_accept`), optional `include_flagged`, `field_keys` | `accepted`, `accepted_fields`, `skipped` | 409 `count_changed` (re-preview), `busy_try_again`, `document_processing`; same codes as preview | {{supporting-documents|POST /api/v1/engagements/{engagement_id}/documents/{document_id}/accept-all|supporting-documents.md#accept-all}} | partly ([§4 row 2](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Read again, or choose the document type | `POST` | `/api/v1/documents/{document_id}/processing-runs` | `canonical_type_id_override` | the run | 409 still being read, 404 | {{supporting-documents|POST /api/v1/documents/{document_id}/processing-runs|supporting-documents.md#run-post}} | partly (`processDocument()` in `s1Backend.ts` still calls the legacy `POST /documents/{document_id}/pipeline/process`; the [README](README.md#internal-and-legacy-routes-not-for-the-ui) says to use this route) |
| Each document's latest read state (for the row badges) | `GET` | `/api/v1/engagements/{engagement_id}/processing-runs` | none | `items[]` | 401 | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/processing-runs|supporting-documents.md#processing-runs}} | wired |
| (Frontend today) each document's latest run, one call per document | `GET` | `/api/v1/pipeline/evidence/{evidence_id}/latest-run` | none | `canonical_type_id` | 404 | [README.md: internal and legacy routes not for the ui](README.md#internal-and-legacy-routes-not-for-the-ui) | partly (legacy route, not in the book's screens. `fetchBackendEvidence` in `s1Backend.ts` uses it for `canonical_type_id`; the extraction result already has that field) |

Order on opening a document: `extraction-result/latest`, `reviews`, then the source (`pages` and the page image, or `content`). **Wait for the first read to finish before showing Accept.** The review `PUT` does not refuse a document that is still being read. Only accept-all does (`409 document_processing`).

Notes:
- Decisions are add-only. The newest one for a value wins. Each `PUT` adds one. Disable the button while sending.
- After a re-read, a value with `review_reread_changed: true` needs a new look: show "Review it again".
- After a decision or accept-all, refresh the tree and, if Verification is open, `GET .../recalculation`.
- Value review decisions still work on an archived engagement. Disable the controls yourself when `status` is `archived`.

### 8c. Supporting schedule (calculation line) and calculation panels

Reached from a line in the tree or a task link (`/?view=schedule&e=<engagement id>&line=<line key>`). The calculation panels C1 to C9 and the reviewer actions use the same routes as [Verification](#10-verification).

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Schedule: values by month, coverage, identifiers, history | `GET` | `/api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/schedule` | none | `line`, `calculated`, `calculation_blocked`, `coverage[]`, `identifiers`, `values[]`, `rows[]`, `columns`, `history[]` | 404 `This calculation line does not exist in this engagement.`, 422 bad key | {{verification|GET /api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/schedule|verification.md#schedule}} | wired |
| Calc panel: the working (trace) | `GET` | `/api/v1/engagements/{engagement_id}/recalculation/lines/{line_key}/trace` | none | `trace` (`choices[]`, `inputs[]`, `steps[]`, `result`, `flags`) or `null`; `decisions` | 404 `No such calculation line.` | {{verification|GET /api/v1/engagements/{engagement_id}/recalculation/lines/{line_key}/trace|verification.md#trace}} | wired |
| Reviewer action: choose a method or factor | `POST` | `/api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/choices/{choice_id}` | `action` (`accept`, `choose`, `reject`, `revert`), `option_id`, `reason` | `decision`, `history`, `seq` | 409 with `code` (`not_decidable`, `mixed_line`, `stale`, `no_working`, `unit_mismatch`, `invalid_value`, `no_route`, `total_decided`, `not_counted`, `state_changed`), 404, 422 | {{verification|POST /api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/choices/{choice_id}|verification.md#choice-post}} | wired |
| Calc panel: try it out (nothing is saved) | `POST` | `/api/v1/engagements/{engagement_id}/recalculation/lines/{line_key}/preview` | `changes[]` (`target`, `id`, `side`, `action`, `option_id`, `value`, `unit`, `reason`, `document_id`) | `trace`, `decisions`, `before`, `after`, `difference` (line, categories, scope totals) | 409 with `code` (as the decision routes), 404, 422, 429 | {{verification|POST /api/v1/engagements/{engagement_id}/recalculation/lines/{line_key}/preview|verification.md#preview-post}} | new |
| Reviewer action: accept, edit, reject or revert an input (`side` is `company` or `recomputed`) | `POST` | `/api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/inputs/{input_id}/{side}` | `action`, `value`, `unit`, `reason`, `document_id` | `decision`, `history`, `seq` | 409 with `code` as above (show the sentence), 404, 422 | {{verification|POST /api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/inputs/{input_id}/{side}|verification.md#input-post}} | wired |
| Resolve a possible duplicate or overlap | `POST` | `/api/v1/engagements/{engagement_id}/quality-findings/{finding_id}/resolve` | `resolution` (`not_duplicate`, `separate_meters`, `reopen`), `reason` | `finding_id`, `resolution`, `resolved` | 404 `finding_not_found`, 409 (a record was rejected), 422 (`reason` needed) | {{verification|POST /api/v1/engagements/{engagement_id}/quality-findings/{finding_id}/resolve|verification.md#post-apiv1engagementsengagement_idquality-findingsfinding_idresolve}} | to wire |
| Notes on a line | `GET` | `/api/v1/engagements/{engagement_id}/comments` | `target_type=calc_line`, `target_key=<line key>` | `items[]`, `total`, `truncated` | 422 `invalid_target_type`, `invalid_target_key` | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/comments|comments-and-signoff.md#comments-get}} | to wire ([§4 row 7](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Post a note | `POST` | `/api/v1/engagements/{engagement_id}/comments` | `target_type`, `target_key`, `body` (1 to 5000) | the comment (`201`; `200` for a double post within 10 s) | 422 `invalid_body`, 409 `engagement_archived`, 404 `document_not_found` | {{comments-and-signoff|POST /api/v1/engagements/{engagement_id}/comments|comments-and-signoff.md#comments-post}} | to wire ([§4 row 7](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Edit a note (author only) | `PATCH` | `/api/v1/engagements/{engagement_id}/comments/{comment_id}` | `body` | the comment (`edited: true`) | 403 `not_author`, 404 `comment_not_found`, 409 `comment_deleted` | {{comments-and-signoff|PATCH /api/v1/engagements/{engagement_id}/comments/{comment_id}|comments-and-signoff.md#comments-patch}} | to wire ([§4 row 7](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Delete a note (author or org admin) | `DELETE` | `/api/v1/engagements/{engagement_id}/comments/{comment_id}` | none | the comment as a tombstone (`deleted: true`) | 403 `not_author_or_admin`, 404 | {{comments-and-signoff|DELETE /api/v1/engagements/{engagement_id}/comments/{comment_id}|comments-and-signoff.md#comments-delete}} | to wire ([§4 row 7](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Note history | `GET` | `/api/v1/engagements/{engagement_id}/comments/{comment_id}/versions` | none | `items[]` (`version`, `body`, `created_at`) | 404 `comment_not_found` | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/comments/{comment_id}/versions|comments-and-signoff.md#comments-versions}} | to wire |
| Sign off the line | `POST` | `/api/v1/engagements/{engagement_id}/signoffs` | `target_type: "calc_line"`, `target_key`, `action` (`sign` or `cancel`), `note` | the target's state (`201`) | 409 `already_signed` (with `current`), 409 `not_signed`, 404 `line_not_found` | {{comments-and-signoff|POST /api/v1/engagements/{engagement_id}/signoffs|comments-and-signoff.md#signoff-post}} | to wire ([§4 row 7](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Request from the client about this line | `POST` | `/api/v1/engagements/{engagement_id}/requests` | see [Requests](#13-requests) | the request | see [Requests](#13-requests) | {{requests|POST /api/v1/engagements/{engagement_id}/requests|requests.md#create}} | partly ([§4 row 5](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |

Permissions for the whole screen: readers can read everything. Writers can write. `provider_admin` is read-only and gets `403 Forbidden` on every write. An org_member not on the engagement gets `404` on every call. A client never gets these routes. Comment and sign-off routes answer **codes** (`engagement_not_found`, `engagement_archived`).

## 9. Methodology review

The reviewer's decisions on boundary, gases, categories, exclusions, factor sources, GWP and methods. Sustentra's AI suggests values; the reviewer edits or rejects each and accepts them box by box.

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Load the page | `GET` | `/api/v1/engagements/{engagement_id}/methodology-review` | none | `fields[]` (`field_id`, `suggestion`, `decision`, `display_state`, `shown`), `catalog[]`, `groups[]`, `row_groups`, `auto_read`, `ai {enabled, reason}` | 404 | {{methodology-review|GET /api/v1/engagements/{engagement_id}/methodology-review|methodology-review.md#get}} | wired |
| "Find suggestions" or "Read documents again" | `POST` | `/api/v1/engagements/{engagement_id}/methodology-review/prefill` | none | `state` (`started`, `joined`) with `auto_read`, or `reused: true` | 409 AI off, limit reached, no summary document, a read already running (sentence); 502, 503 | {{methodology-review|POST /api/v1/engagements/{engagement_id}/methodology-review/prefill|methodology-review.md#prefill}} | wired |
| Poll while a read runs (about every 3 s) | `GET` | `/api/v1/engagements/{engagement_id}/methodology-review/auto-read` | none | `auto_read` (`state`: `waiting`, `reading`, `skipped`, `failed`, `done`) | 404 | {{methodology-review|GET /api/v1/engagements/{engagement_id}/methodology-review/auto-read|methodology-review.md#auto-read}} | wired |
| Show a quote on the document | `GET` | `/api/v1/engagements/{engagement_id}/methodology-review/documents/{document_id}/locations` | none | `items[]` (`field_id`, `page`, `located`, `rects[]`) | 404 `Document not found.` | {{methodology-review|GET /api/v1/engagements/{engagement_id}/methodology-review/documents/{document_id}/locations|methodology-review.md#locations}} | wired |
| Accept a box | `POST` | `/api/v1/engagements/{engagement_id}/methodology-review/boxes/{box}/accept` | none | `accepted[]`, `skipped[]`, `fields[]` | 404, 409 open issue in the box, or nothing to accept | {{methodology-review|POST /api/v1/engagements/{engagement_id}/methodology-review/boxes/{box}/accept|methodology-review.md#box-accept}} | wired |
| Edit the value | `POST` | `/api/v1/engagements/{engagement_id}/methodology-review/{field_id}/edit` | `value` (shape depends on the field's `kind`) | the record | 404, 422 value does not fit (sentence) | {{methodology-review|POST /api/v1/engagements/{engagement_id}/methodology-review/{field_id}/edit|methodology-review.md#edit}} | wired |
| Reject | `POST` | `/api/v1/engagements/{engagement_id}/methodology-review/{field_id}/reject` | `reason` (required, 500) | the record | 404, 409, 422 | {{methodology-review|POST /api/v1/engagements/{engagement_id}/methodology-review/{field_id}/reject|methodology-review.md#reject}} | wired |
| Undo one step | `POST` | `/api/v1/engagements/{engagement_id}/methodology-review/{field_id}/revert` | none | the record | 404, 409 nothing to revert | {{methodology-review|POST /api/v1/engagements/{engagement_id}/methodology-review/{field_id}/revert|methodology-review.md#revert}} | wired |
| "Add an item": show an optional field | `POST` | `/api/v1/engagements/{engagement_id}/methodology-review/{field_id}/reveal` | none | `field_id`, `shown` | 404, 422 field is always shown | {{methodology-review|POST /api/v1/engagements/{engagement_id}/methodology-review/{field_id}/reveal|methodology-review.md#reveal}} | wired |
| Add a row (entity, factor source, GWP set) | `POST` | `/api/v1/engagements/{engagement_id}/methodology-review/rows` | `group` (`entities`, `factor:scope1`, `factor:scope2`, `gwp`) | the new record plus its catalog def (`201`) | 409 at most 200 rows, 422 | {{methodology-review|POST /api/v1/engagements/{engagement_id}/methodology-review/rows|methodology-review.md#rows}} | wired |
| Remove a row the reviewer added | `DELETE` | `/api/v1/engagements/{engagement_id}/methodology-review/{field_id}` | none | the record with `removed: true` | 404, 409 (reject it instead) | {{methodology-review|DELETE /api/v1/engagements/{engagement_id}/methodology-review/{field_id}|methodology-review.md#delete}} | wired |
| Follow up with the client on a row | `POST` | `/api/v1/engagements/{engagement_id}/requests` | `source.origin: "methodology_row"`, `source.fieldKey` = the row's `field_id` | the request (`201`; `200` if one is already open) | see [Requests](#13-requests) | [methodology-review.md: mark a row for client follow up](methodology-review.md#mark-a-row-for-client-follow-up) | partly ([§4 row 5](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Sign off the page | `POST` | `/api/v1/engagements/{engagement_id}/signoffs` | `target_type: "page"`, `target_key: "methodology_review"`, `action`, `note` | the state (`201`) | 409 `already_signed` (use `current`), 409 `not_signed` | {{comments-and-signoff|POST /api/v1/engagements/{engagement_id}/signoffs|comments-and-signoff.md#signoff-post}} | to wire ([§5 row 6](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Sign-off state, stale | `GET` | `/api/v1/engagements/{engagement_id}/signoffs` | none | `items[]` (`signed`, `by`, `stale`, `stale_parts`) | 404 `engagement_not_found` | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/signoffs|comments-and-signoff.md#signoff-get}} | to wire ([§5 row 6](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Sign-off history | `GET` | `/api/v1/engagements/{engagement_id}/signoffs/history` | optional `target_type`, `target_key` | `items[]` (`action` is `signed` or `cancelled`) | 422 | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/signoffs/history|comments-and-signoff.md#signoff-history}} | to wire ([§5 row 6](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Notes on a field or section: list | `GET` | `/api/v1/engagements/{engagement_id}/comments` | `target_type` (`methodology_field` or `methodology_section`), `target_key` | `items[]` | 422 | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/comments|comments-and-signoff.md#comments-get}} | to wire ([§4 row 7](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Notes: badge counts | `GET` | `/api/v1/engagements/{engagement_id}/comments/summary` | none | `items[]` | 404 | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/comments/summary|comments-and-signoff.md#comments-summary}} | to wire |
| Notes: post, edit, delete, history | `POST` | `/api/v1/engagements/{engagement_id}/comments` | as in [8c](#8c-supporting-schedule-calculation-line-and-calculation-panels); the edit, delete and history routes are in the same table | the comment | codes as in 8c | {{comments-and-signoff|POST /api/v1/engagements/{engagement_id}/comments|comments-and-signoff.md#comments-post}} | to wire ([§4 row 7](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Ask Sustentra about a suggestion | `GET` | `/api/v1/engagements/{engagement_id}/methodology-assistant/explain` | `field` or `q` | `matches[]` | 404, 422 | {{assistant|GET /api/v1/engagements/{engagement_id}/methodology-assistant/explain|assistant.md#explain}} | partly (see [App shell](#4-app-shell)) |

Order on load: `GET /methodology-review` and `GET /signoffs` and `GET /comments/summary` in parallel. If a read is running (`auto_read.state` is `waiting` or `reading`), poll `auto-read` and reload the page call when it is `done`, `failed` or `skipped`. If `prefill` answers `reused: true`, nothing is running: skip polling and reload.

Notes:
- After each action, replace that one field's record with the answer. Do not reload the whole page.
- Allowed moves are fixed: pending to accepted, edited or rejected. Accepted or edited to edited, or back with `revert`. Rejected to edited or `revert`. Anything else is `409` with a sentence: show it.
- Any later decision makes the page sign-off `stale` (`stale_parts` has `methodology`). Re-read `GET /signoffs` after each decision.
- Optional fields (`required: false`) show only after a value exists or the reviewer reveals them.
- `ai.enabled: false` means no suggestions can be asked for: disable the button and show `ai.reason`. Never show `model` or `provider`.

Permissions: readers read. Writers write. `provider_admin` is `403 Forbidden` on writes. Archived engagement: writes are `409 Engagement is archived.`. Refusals on another org's engagement are `404`.

## 10. Verification

The results screen: reported vs recalculated, each calculation line's schedule and working, the reviewer's decisions, and sign-off. Findings are in [section 11](#11-findings-and-conclusions).

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Results (check `gwp_blocked` first) | `GET` | `/api/v1/engagements/{engagement_id}/recalculation` | none | `gwp_blocked`, `scope_totals`, `comparisons[]`, `needs_input[]`, `awaiting_review[]`, `excluded[]`, `quality_checks[]`, `calculation_lines[]`, `uncounted_values`, `rollup` | 404 | {{verification|GET /api/v1/engagements/{engagement_id}/recalculation|verification.md#recalculation}} | wired |
| Choices and units for the inputs (once per session) | `GET` | `/api/v1/reference/recalculation` | none | `gwp_sets`, `egrid_subregions`, fuels, `data_points` | 401 | [engagement-setup.md: reference recalculation](engagement-setup.md#get-apiv1referencerecalculation--live-on-staging) | wired |
| Open a line: the working | `GET` | `/api/v1/engagements/{engagement_id}/recalculation/lines/{line_key}/trace` | none | `trace`, `decisions` | 404 `No such calculation line.` | {{verification|GET /api/v1/engagements/{engagement_id}/recalculation/lines/{line_key}/trace|verification.md#trace}} | wired |
| Open a line: values by month | `GET` | `/api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/schedule` | none | as in 8c | 404 | {{verification|GET /api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/schedule|verification.md#schedule}} | wired |
| Decide a choice | `POST` | `/api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/choices/{choice_id}` | `action`, `option_id`, `reason` | `decision` | 409 with `code` (see 8c) | {{verification|POST /api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/choices/{choice_id}|verification.md#choice-post}} | wired |
| Decide an input | `POST` | `/api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/inputs/{input_id}/{side}` | `action`, `value`, `unit`, `reason` | `decision` | 409 with `code`, 422 | {{verification|POST /api/v1/engagements/{engagement_id}/calculation-lines/{line_key}/inputs/{input_id}/{side}|verification.md#input-post}} | wired |
| Sign off: page (`verification`), block (`verification_block`) or line (`calc_line`) | `POST` | `/api/v1/engagements/{engagement_id}/signoffs` | `target_type`, `target_key`, `action`, `note` | the state (`201`) | 409 `already_signed` (use `current`; stale needs cancel then sign), `not_signed`, 404 `line_not_found`, 422 | {{comments-and-signoff|POST /api/v1/engagements/{engagement_id}/signoffs|comments-and-signoff.md#signoff-post}} | to wire ([§4 row 7](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Sign-off states, stale reason | `GET` | `/api/v1/engagements/{engagement_id}/signoffs` | none | `items[]` | 404 | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/signoffs|comments-and-signoff.md#signoff-get}} | to wire ([§4 row 7](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Sign-off history | `GET` | `/api/v1/engagements/{engagement_id}/signoffs/history` | optional filters | `items[]` | 422 | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/signoffs/history|comments-and-signoff.md#signoff-history}} | to wire ([§5 row 6](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Notes on a line or block | `GET` | `/api/v1/engagements/{engagement_id}/comments` | `target_type` (`calc_line`, `verification_block`, `data_point`, `page`), `target_key` | `items[]` | 422 | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/comments|comments-and-signoff.md#comments-get}} | to wire ([§4 row 7](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Note badges | `GET` | `/api/v1/engagements/{engagement_id}/comments/summary` | none | `items[]` | 404 | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/comments/summary|comments-and-signoff.md#comments-summary}} | to wire |
| Request something from the client | `POST` | `/api/v1/engagements/{engagement_id}/requests` | see [Requests](#13-requests) | the request | see Requests | {{requests|POST /api/v1/engagements/{engagement_id}/requests|requests.md#create}} | partly ([§4 row 5](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |

Order on load: `GET /recalculation` (and `GET /reference/recalculation` once), `GET /signoffs`, `GET /comments/summary` in parallel. Open a line: trace and schedule together. After a line decision, reload the recalculation, the trace and the schedule (the totals changed), and `GET /signoffs` (it may be stale now).

Notes:
- The recalculation is heavy but cached server-side until something changes. Re-fetch after the user's own action. Do not poll it.
- A `409` with `code` means the working would not take the decision. Nothing was written. `state_changed` means reload.
- Anything that changes values, line decisions, Methodology decisions, Setup numbers or document placement makes Verification sign-offs stale.
- `gwp_blocked` is a sentence. When it is set nothing is calculated and the workpaper export is refused (`409`).

Permissions: as 8c. Only writers can decide and sign.

## 11. Findings and conclusions

The reviewer's findings and examination states. They are saved as **workpaper items**: the payload is the frontend's own object. The server checks that it is a JSON object of at most 32 KB and nothing else.

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Load findings and examinations when the screen opens | `GET` | `/api/v1/engagements/{engagement_id}/workpaper-items` | optional `kind` (`finding`, `examination`) | `items[]` (`kind`, `item_key`, `payload`, `updated_at`) | 422 bad `kind` | {{workpaper-and-output|GET /api/v1/engagements/{engagement_id}/workpaper-items|workpaper-and-output.md#items-get}} | wired |
| Save or change a finding or an examination | `PUT` | `/api/v1/engagements/{engagement_id}/workpaper-items/{kind}/{item_key}` | body `{payload: {...}}`: the **whole** object. `kind` is `finding` or `examination`; `item_key` letters, digits and `: . _ -`, max 200 | the item | 409 `Engagement is archived.`, 422 bad key or over 32 KB, 404 | {{workpaper-and-output|PUT /api/v1/engagements/{engagement_id}/workpaper-items/{kind}/{item_key}|workpaper-and-output.md#items-put}} | wired |
| Sign-off state for the conclusions | `GET` | `/api/v1/engagements/{engagement_id}/signoffs` | none | `items[]` | 404 | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/signoffs|comments-and-signoff.md#signoff-get}} | to wire |
| Notes | `GET` | `/api/v1/engagements/{engagement_id}/comments` | `target_type=page` and a `target_key` you define | `items[]` | 422 | {{comments-and-signoff|GET /api/v1/engagements/{engagement_id}/comments|comments-and-signoff.md#comments-get}} | to wire |

Rules:
- `PUT` replaces the whole payload. Read the item, change one key, send it all back. Two tabs saving the same item: the last write wins.
- There is no delete route. Mark a finding closed in the payload.
- Never `PUT` kind `ask` (requests) or `methodology` here: use the request actions and the Methodology routes. `methodology` is `422`.
- The Output screen reads the same findings (section 12).

Permissions: readers load, writers save. `provider_admin` is `403`. Archived engagement: `PUT` is `409`.

## 12. Output and workpaper export

The statement, the Excel workpaper download and the list of kept copies.

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Numbers on the page | `GET` | `/api/v1/engagements/{engagement_id}/recalculation` | none | `scope_totals`, `comparisons`, `gwp_blocked`, `excluded`, `tolerance_pct` | 404 | {{verification|GET /api/v1/engagements/{engagement_id}/recalculation|verification.md#recalculation}} | wired |
| Findings on the page | `GET` | `/api/v1/engagements/{engagement_id}/workpaper-items` | `kind=finding` | `items[]` | 422 | {{workpaper-and-output|GET /api/v1/engagements/{engagement_id}/workpaper-items|workpaper-and-output.md#items-get}} | wired |
| Download the workpaper (use a normal link or `window.location`, not `fetch`) | `GET` | `/api/v1/engagements/{engagement_id}/export` | none | an `.xlsx` file, headers `Content-Disposition`, `ETag` | 409 the `gwp_blocked` sentence, 413 over 50 MB, 503 `Retry-After: 5` (nothing was sent: retry), 404 | {{workpaper-and-output|GET /api/v1/engagements/{engagement_id}/export|workpaper-and-output.md#export}} | wired |
| Kept copies list | `GET` | `/api/v1/engagements/{engagement_id}/workpaper-copies` | `limit` (1 to 100), `offset` | `items[]` (`id`, `created_at`, `prepared_by`, `file_name`, `size_bytes`, `sha256`, `downloads`), `total` | 404 | {{workpaper-and-output|GET /api/v1/engagements/{engagement_id}/workpaper-copies|workpaper-and-output.md#copies-list}} | wired |
| Download one kept copy | `GET` | `/api/v1/engagements/{engagement_id}/workpaper-copies/{copy_id}/download` | none | the exact file | 404 `No such saved workpaper.`, 500 checksum mismatch (say "contact support"), 503 retry | {{workpaper-and-output|GET /api/v1/engagements/{engagement_id}/workpaper-copies/{copy_id}/download|workpaper-and-output.md#copy-download}} | wired |

Order: recalculation and findings on open. Export only when the user clicks, after their last change: it builds from current data. Each download keeps the exact bytes first. If that fails, nothing is sent (`503`).

Notes:
- In demo mode the export link is a fixed file (`/demo/cascade-provisions-2025-workpaper.xlsx`) and there is no copies list.
- Export works on an archived engagement.

Permissions: any reader, `provider_admin` included. Another org's or unassigned engagement: `404`.

## 13. Requests

Requests to the client ("please send the August gas bill"). A tree of three sub-tabs (documents, methodology, verification), the list for a node, and the thread with replies and files. The client portal view is `[coming]`: there are **no** client routes yet. Until it merges, only the team posts replies.

### 13a. Raise, edit, send, close

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| New request (also "Add to requests" from a document, a value or a row) | `POST` | `/api/v1/engagements/{engagement_id}/requests` | `id` (you choose: UUID or `ASK-<uuid>`), `type`, `whatIsNeeded` (1 to 2000), `source {origin, itemLabel, ...}`, optional `category`, `linkedFromAskId` | the request, `state: not_yet_sent` (`201`) | 409 `A request with this id already exists.` (treat as done), 409 follow-up not resolved, 404 Methodology row, 422 `invalid_category`, `request_too_large` | {{requests|POST /api/v1/engagements/{engagement_id}/requests|requests.md#create}} | partly ([§4 row 5](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend): sends `origin: "expected_item"`; the contract says `requests_tab` for New request) |
| Edit a draft's text | `PATCH` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}` | `whatIsNeeded` | the request | 404 `Request not found.`, 409 not a draft | {{requests|PATCH /api/v1/engagements/{engagement_id}/requests/{ask_id}|requests.md#patch}} | wired |
| Send drafts together | `POST` | `/api/v1/engagements/{engagement_id}/requests/send` | `askIds` (1 to 200), optional `lineNumbers` | `requestNumber`, `sentAt`, `asks[]` | 404 unknown id (nothing sent), 409 already sent, 422 | {{requests|POST /api/v1/engagements/{engagement_id}/requests/send|requests.md#send}} | wired |
| Close a request (say what answered it) | `POST` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/resolve` | optional `link`, `note` (2000 each) | the request, `state: resolved` | 404, 409 not sent or already closed | {{requests|POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/resolve|requests.md#resolve}} | wired (the demo closes in one click: [§3 item 11](frontend-integration.md#3-design-and-product-calls-still-open-debo-with-claire)) |
| Withdraw | `POST` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/withdraw` | `reason` (required, 1000) | the request | 404, 409, 422 | {{requests|POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/withdraw|requests.md#withdraw}} | wired |
| Team-only note on a request (DA-1) | `POST` | `/api/v1/engagements/{engagement_id}/comments` | `target_type: "request"`, `target_key` (the request's ask id), `body` | the comment; read the thread with `GET …/comments?target_type=request&target_key=<ask id>`, badges from `GET …/comments/summary` | 404 `request_not_found`, 422 `invalid_target_key`, 409 `engagement_archived`; a client user gets 404 | [comments-and-signoff.md](comments-and-signoff.md#comments) | to wire (`EvidenceRequests.tsx:416`) |
| Reopen a closed request | none | none | There is **no reopen route**. A closed request is final. To follow up, raise a new request with `linkedFromAskId` set to the closed one | | 409 if the linked request is not resolved | {{requests|POST /api/v1/engagements/{engagement_id}/requests|requests.md#create}} | to wire ([§5 row 7](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do): the book has no status route to wire) |
| Assign people to a request / tag client contacts | `PATCH` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/people` | `assignees` (user ids), `client_contacts` (contact ids); each list given replaces the stored one | the request (with `assignees`, `client_contacts`) | 422 `not_a_member`, `unknown_contact`, `too_many_people`, `nothing_to_change`; 409 `request_closed`, `engagement_archived`; 404 | {{requests|PATCH /api/v1/engagements/{engagement_id}/requests/{ask_id}/people|requests.md#people-on-a-request-be-10}} | to wire (BE-10, merging: PR #412) |
| Follow up with the client | `POST` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/follow-up` | optional `message` (10000) | `reply`, `notified` (`201`) | 429 `follow_up_too_soon` (`Retry-After`), 409 `request_not_open`, 422 `no_client_contacts`, `invalid_body`, 404 | {{requests|POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/follow-up|requests.md#people-on-a-request-be-10}} | to wire (BE-10, merging: PR #412) |
| Request activity (who was told, did the email arrive) | `GET` | `/api/v1/engagements/{engagement_id}/requests/activity` | optional `ask_id`, `kind`, `limit`, `offset` | `items[]` (`kind`, `askId`, `title`, `recipientName`, `recipientKind`, `emailStatus`, `readAt`, `createdAt`), `total` | 422 `invalid_kind`, 404 | {{tasks-and-notifications|GET /api/v1/engagements/{engagement_id}/requests/activity|tasks-and-notifications.md#request-notifications-be-10}} | to wire (BE-10, merging: PR #412) |

Request states: `not_yet_sent` then `requested` then `resolved`, or `withdrawn` from the first two. Anything else is `409` with a sentence that names the request.

### 13b. Tree, list and categories

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| The left tree and the list (one call per sub-tab) | `GET` | `/api/v1/engagements/{engagement_id}/requests/tree` | `tab` (`documents`, `methodology`, `verification`) | `nodes[]` (`key`, `label`, `kind`, `children`, `requests[]`, `statusCounts`), `uncategorised`, `openCount`, `closedCount`, `tabCounts`; each request has `status`, `replyCount`, `fileCount`, `hasNewClientFile` | 422 `invalid_tab`, 404 | {{requests|GET /api/v1/engagements/{engagement_id}/requests/tree|requests.md#tree}} | to wire ([§5 row 2](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| (Frontend today) read all requests as stored items | `GET` | `/api/v1/engagements/{engagement_id}/workpaper-items` | `kind=ask` | `items[].payload` | 422 | {{workpaper-and-output|GET /api/v1/engagements/{engagement_id}/workpaper-items|workpaper-and-output.md#items-get}} | partly ([§4 row 6](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend): the frontend builds its own tree keys) |
| Add a user category | `POST` | `/api/v1/engagements/{engagement_id}/request-categories` | `tab`, optional `parentKey`, `label` (1 to 80) | `category` (`key` like `cat-<12 hex>`, `depth`) (`201`) | 409 `category_exists`, 422 `category_too_deep`, `too_many_categories`, `invalid_parent`, `label_*`; 409 archived (sentence) | {{requests|POST /api/v1/engagements/{engagement_id}/request-categories|requests.md#categories-post}} | to wire ([§5 row 2](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Rename a category | `PATCH` | `/api/v1/engagements/{engagement_id}/request-categories/{key}` | `label` | `category` | 404 `category_not_found`, 409 `system_category`, `category_exists` | {{requests|PATCH /api/v1/engagements/{engagement_id}/request-categories/{key}|requests.md#categories-patch}} | to wire ([§5 row 2](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Delete a category (its requests move to Uncategorised) | `DELETE` | `/api/v1/engagements/{engagement_id}/request-categories/{key}` | none | `deleted[]`, `movedRequests`, `movedTo`, `message` | 404 `category_not_found` (treat as done), 409 `system_category` | {{requests|DELETE /api/v1/engagements/{engagement_id}/request-categories/{key}|requests.md#categories-delete}} | to wire ([§5 row 2](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Move a request to another node | `POST` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/category` | `category` (a node key from the tree) | the request | 422 `invalid_category`, 404, 409 archived | {{requests|POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/category|requests.md#category-post}} | to wire ([§5 row 2](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |

Take node keys from the tree. Never build one by hand. Real keys are `root:<tab>`, `block:summary`, `scope:s1`, `<category>`, `<category>:<fuel id>`, `<category>:general`, `methodology:<group>`, `verification:...` and `cat-<12 hex>`.

### 13c. Threads, replies and files

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| New request with files (DA-2; the attachment on "New request") | `POST` | `/api/v1/engagements/{engagement_id}/requests` | multipart: `payload` (the JSON body as a string), `files` (0 to 10, repeat the part), header `Idempotency-Key`. JSON create stays as it is | the request plus `openingReply` (`201`; `200` for a repeated key) | 409 `request_already_open`, `idempotency_key_reused`, 413 `file_too_large`, 415 `unsupported_type`, 422 `payload_required`, `too_many_files`, `empty_file`, `invalid_file_name`, `invalid_files`, `unknown_form_field` | {{requests|POST /api/v1/engagements/{engagement_id}/requests|requests.md#create}} | to wire (`EvidenceRequests.tsx:420`) |
| Open a thread | `GET` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/thread` | none | `ask`, `replies[]` (`authorName`, `authorKind`, `body`, `createdAt`, `deleted`, `opening`, `files[]`) | 404 `engagement_not_found`, 404 `request_not_found` | {{requests|GET /api/v1/engagements/{engagement_id}/requests/{ask_id}/thread|requests.md#thread}} | to wire ([§5 row 1](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Post a reply, with or without files | `POST` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/replies` | multipart: `body`, `files` (0 to 10, repeat the part), header `Idempotency-Key` | the reply (`201`; `200` on a repeated key) | 409 `request_not_sent`, `idempotency_key_reused`, `engagement_archived`; 413 `file_too_large`; 415 `unsupported_type`; 422 `empty_file`; 403 (staff) | {{requests|POST /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies|requests.md#replies-post}} | to wire ([§5 row 1](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Delete my reply | `DELETE` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}` | none | the reply as a tombstone | 403 `not_author` (an org admin too), 404 `reply_not_found` | {{requests|DELETE /api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}|requests.md#replies-delete}} | to wire ([§5 row 1](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Download a reply file | `GET` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/download` | none | the file | 404 `file_not_found`, `file_missing` | {{requests|GET .../replies/{reply_id}/files/{file_id}/download|requests.md#reply-download}} | to wire ([§5 row 1](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| Preview a reply file | `GET` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/preview` | none | the file inline (PDF, PNG, JPEG) | 415 `preview_not_available` (use download) | {{requests|GET .../replies/{reply_id}/files/{file_id}/preview|requests.md#reply-preview}} | to wire ([§5 row 3](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| A page picture of a reply file | `GET` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/pages/{n}/image` | path `n` from 1 (`pageCount` is on the file) | PNG | 404 `page_not_found`, 422 `pdf_unreadable` | {{requests|GET .../replies/{reply_id}/files/{file_id}/pages/{n}/image|requests.md#reply-page}} | to wire ([§5 row 3](frontend-integration.md#5-screens-on-demo-data-only-wiring-to-do)) |
| "Save to Supporting documents": where does it belong | `GET` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/placement-suggestions` | none | `folder`, `folders[]`, `replace`, `documents[]`, `ai_pending` | 404 | {{requests|GET .../replies/{reply_id}/files/{file_id}/placement-suggestions|requests.md#placement-suggestions}} | to wire ([§4 row 4](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |
| Save the file into a folder | `POST` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/save` | `folder_key` (from `folders[]`), optional `new_folder_label` (only with `block:summary`) | `document_id`, `document.processing_run`, `action`, `folder_path` (`201`; `200` with `already_saved: true` for the same call) | 409 `already_placed` (reload), 422 `invalid_folder`, `new_folder_not_allowed`, `too_many_folders`, `empty_file` | {{requests|POST .../replies/{reply_id}/files/{file_id}/save|requests.md#save}} | partly ([§4 row 4](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend): uses the document upload route) |
| Replace an existing document with it | `POST` | `/api/v1/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/replace` | `document_id` | as save, plus `replaced_document_id`, `old_accepted_values_set_aside` | 409 `already_placed`, `already_superseded`, `document_set_aside`, `kind_mismatch`; 404 `document_not_found` | {{requests|POST .../replies/{reply_id}/files/{file_id}/replace|requests.md#replace}} | partly ([§4 row 4](frontend-integration.md#4-screens-that-dont-match-the-contract-yet-fix-in-frontend)) |

Order on opening a thread: `GET .../thread`. For a file the user wants to place: `placement-suggestions` (if `ai_pending` is true, ask again later), then `save` or `replace`. If `document.processing_run` is `null` in the answer, `POST /documents/{document_id}/processing-runs`. Then refresh Supporting documents (see 8a).

Notes:
- Replies never change the request's state. A reply on a closed request is allowed.
- A request created with files has an opening message (`opening: true`, first in `replies[]`, not counted in `replyCount` or `fileCount`, not deletable): show its files at the top of the thread. They download and preview through the reply-file routes below, also while the request is a draft; a client sees them only once the request is sent.
- A request's thread shows system lines ("Saved to ... by ...") with `authorKind: "system"`. They cannot be deleted and are not counted in `replyCount`.
- Reply files are checked by their bytes, not only their extension.

### 13d. Client portal view

A `client` user sees only their own requests, replies and files, and never the team-internal routes (comments, sign-off, activity, Methodology). All portal routes are in [client-portal.md](client-portal.md).

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| The client presses **Done** (page then shows "All files received. <auditorName> has been notified. You can close this page.") | `POST` | `/api/v1/portal/engagements/{engagement_id}/done` | optional `note` (up to 2000 characters) | `doneAt`, `uploadsSinceLastDone`, `repliesSinceLastDone` | 404 `engagement_not_found`, 409 `engagement_archived`, 422 `note_too_long`, `invalid_note`, 429 `too_many_requests` (`Retry-After`) | [client-portal.md](client-portal.md#post-apiv1portalengagementsengagement_iddone) | to wire |
| "You marked this done on ..." | `GET` | `/api/v1/portal/engagements` | none | `items[].lastDoneAt` (`null` if never) | none | [client-portal.md](client-portal.md#get-apiv1portalengagements) | to wire |

The client's own bell (`client` role, portal): `GET /api/v1/portal/notifications` (`unread_only`, `limit`, `offset`; `items[]` with `kind`, `title`, `link`, `engagementId`, `askId`, `readAt`, `createdAt`, and `unreadCount`), `POST /api/v1/portal/notifications/{notification_id}/read` (404 `notification_not_found`) and `POST /api/v1/portal/notifications/read-all` (`updated`). See [client-portal.md, Notifications](client-portal.md#notifications-be-10--merging-pr-412).

Permissions for Requests: readers read. Writers write. `provider_admin` is `403`. Archived engagement: writes are `409`. The request actions answer **sentences**; categories, threads, replies and file routes answer **codes** (see the table in the README).

## 14. Activity log

Every audit event of one engagement, as plain-English lines, newest first, with filters and a CSV export. The org-wide audit log is in [section 16](#16-members-invites-and-org-admin).

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Load the log, and "Load more" | `GET` | `/api/v1/engagements/{engagement_id}/activity` | `limit` (50 default, 200 max), `cursor`, `types` (comma list), `user_id`, `from`, `to`, `target_type`, `target_id` | `items[]` (`at`, `actor {name, initials, role, kind}`, `event_type`, `label`, `target`, `summary`), `next_cursor` | 400 `invalid_cursor`, 400 `cursor_mismatch` (filters changed: drop the cursor), 422 `invalid_limit`, `invalid_types`, `invalid_date`, `invalid_date_range`, 404 `engagement_not_found` | {{activity-log|GET /api/v1/engagements/{engagement_id}/activity|activity-log.md#activity}} | to wire |
| Export CSV (a normal browser download, not `fetch`) | `GET` | `/api/v1/engagements/{engagement_id}/activity/export.csv` | the same filters, no `cursor` or `limit` | `text/csv` | as above | {{activity-log|GET /api/v1/engagements/{engagement_id}/activity/export.csv|activity-log.md#activity-csv}} | to wire |
| Evidence changes only (lines, fuels, folders, facilities, placements) | `GET` | `/api/v1/engagements/{engagement_id}/evidence-activity` | `cursor`, `limit` (1 to 100) | `items[]`, `next_cursor` | 400 `Invalid cursor`, 404 | {{supporting-documents|GET /api/v1/engagements/{engagement_id}/evidence-activity|supporting-documents.md#evidence-activity}} | wired (feeds the Evidence panel; the Activity drawer is built from local state today) |

Order: `GET /activity?limit=50`. "Load more" repeats the call with the same filters plus `cursor=<next_cursor>` until it is `null`. A changed filter is a new list: drop the cursor.

Notes:
- Events carry ids, counts and labels only. Never values, notes, reasons or comment text.
- Sign-in and password events, and org user administration, are not in this feed. They are in the org audit log.
- `actor.kind` is `team`, `client` or `system` (automatic events show "Sustentra's AI" or "Sustentra").

Permissions: org_admin, org_member (if assigned) and `provider_admin` (read-only, for support). Any other role is `404 engagement_not_found` so the route does not show it exists. An org_member not on the engagement is `404` with the sentence `Engagement not found.`.

## 15. Glossary

A static page of terms. It has **no backend endpoints**. Nothing to wire. If the glossary ever names a data point or fuel, take the labels from `GET /api/v1/reference/recalculation` (already loaded for [Engagement setup](#6-engagement-setup)).

Permissions: none. It is in the sidebar for every signed-in user.

## 16. Members, invites and org admin

The company administrator's area (`/org/<slug>/admin/...`): users, invites, seats, the audit log, all tasks, all notifications, org settings and who can see each engagement.

### 16a. Users and invites

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Users table ("N of max seats used") | `GET` | `/api/v1/orgs/{org_id}/users` | `page`, `page_size`, `status`, `role` | `items[]`, `total`, `page`, `page_size`, `max_users`, `seats_used` | 403 (org_member), 404 `Organization not found` | {{members-and-invites|GET /api/v1/orgs/{org_id}/users|members-and-invites.md#users-get}} | wired |
| One user | `GET` | `/api/v1/orgs/{org_id}/users/{user_id}` | none | the user | 404 `User not found` | {{members-and-invites|GET /api/v1/orgs/{org_id}/users/{user_id}|members-and-invites.md#user-get}} | wired |
| Change a role | `PATCH` | `/api/v1/orgs/{org_id}/users/{user_id}` | `role` (`org_admin` or `org_member`) | the user | 409 `You cannot demote yourself`, 409 `The organization must keep at least one active admin` | {{members-and-invites|PATCH /api/v1/orgs/{org_id}/users/{user_id}|members-and-invites.md#user-patch}} | wired |
| Suspend (signs them out at once) | `POST` | `/api/v1/orgs/{org_id}/users/{user_id}/suspend` | none | the user | 409 cannot suspend yourself or the last admin | {{members-and-invites|POST /api/v1/orgs/{org_id}/users/{user_id}/suspend|members-and-invites.md#user-suspend}} | wired |
| Reactivate | `POST` | `/api/v1/orgs/{org_id}/users/{user_id}/reactivate` | none | the user (`invited` if they never set a password: then resend the invite) | 404 | {{members-and-invites|POST /api/v1/orgs/{org_id}/users/{user_id}/reactivate|members-and-invites.md#user-reactivate}} | wired |
| Erase a user (cannot be undone: confirm in a dialog) | `DELETE` | `/api/v1/orgs/{org_id}/users/{user_id}` | none | `204` | 409 cannot delete yourself or the last admin | {{members-and-invites|DELETE /api/v1/orgs/{org_id}/users/{user_id}|members-and-invites.md#user-delete}} | wired |
| Invite one person | `POST` | `/api/v1/orgs/{org_id}/invites` | `email`, `role`, `first_name`, `last_name`, `engagement_ids` (what a new org_member will see) | the invited user (`201`) | 409 email exists, 422 seats full (sentence), 422 `engagement_not_in_org`, 429 with `Retry-After` | {{members-and-invites|POST /api/v1/orgs/{org_id}/invites|members-and-invites.md#invite-post}} | wired |
| Invite many (up to 50) | `POST` | `/api/v1/orgs/{org_id}/invites/bulk` | `emails[]`, `role`, `engagement_ids` | `results[]` (`status`: `invited`, `already_member`, `duplicate`, `invalid`, `seat_limit`), `invited` | 422, 429 | {{members-and-invites|POST /api/v1/orgs/{org_id}/invites/bulk|members-and-invites.md#invite-bulk}} | wired |
| Send a new invite link | `POST` | `/api/v1/orgs/{org_id}/invites/{user_id}/resend` | none | the invited user | 409 `This user is not waiting for an invite`, 429 | {{members-and-invites|POST /api/v1/orgs/{org_id}/invites/{user_id}/resend|members-and-invites.md#invite-resend}} | wired |
| Directory for pickers | `GET` | `/api/v1/orgs/{org_id}/members` | optional `q` | `org_name`, `items[]` (`id`, `email`, `name`, `status`) | 404 | {{members-and-invites|GET /api/v1/orgs/{org_id}/members|members-and-invites.md#member-directory}} | wired |

### 16b. Who can see an engagement

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Members of an engagement | `GET` | `/api/v1/engagements/{engagement_id}/members` | none | `items[]` (`user_id`, `name`, `role`, `access`, `added_at`) | 404 `Engagement not found.` | {{members-and-invites|GET /api/v1/engagements/{engagement_id}/members|members-and-invites.md#members-get}} | to wire |
| Add a person | `POST` | `/api/v1/engagements/{engagement_id}/members` | `user_id` | the member (`201`; `200` if already a member) | 422 `user_not_in_org`, 404, 403 (staff) | {{members-and-invites|POST /api/v1/engagements/{engagement_id}/members|members-and-invites.md#members-post}} | to wire |
| Remove a person (they get `404` on their next call) | `DELETE` | `/api/v1/engagements/{engagement_id}/members/{user_id}` | none | `204` | 404 `member_not_found` (treat as done), 409 `last_member` | {{members-and-invites|DELETE /api/v1/engagements/{engagement_id}/members/{user_id}|members-and-invites.md#members-delete}} | to wire |

An org_admin needs no member row (they see every engagement). An org_member sees an engagement only with a live member row. Candidates come from `GET /orgs/{org_id}/members`.

### 16c. Audit log, all tasks, all notifications, org settings

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Org audit log (sign-ins, user admin, every engagement's events) | `GET` | `/api/v1/orgs/{org_id}/audit-logs` | `event_type`, `user_id`, `from_date`, `to_date`, `cursor`, `limit` (1 to 100) | `items[]` (`event_type`, `created_at`, `actor`, `target`, `metadata`), `next_cursor` | 403, 400 `Invalid cursor`, 400 `Cursor does not match...`, 422 `from_date must not be after to_date` | {{activity-log|GET /api/v1/orgs/{org_id}/audit-logs|activity-log.md#audit-logs}} | wired |
| Every task in the company | `GET` | `/api/v1/orgs/{org_id}/tasks` | `assignee_user_id`, `requested_by_user_id`, `engagement_id`, `status`, `limit`, `offset` | `items[]`, `total` | 403 (org_member) | {{tasks-and-notifications|GET /api/v1/orgs/{org_id}/tasks|tasks-and-notifications.md#tasks-org}} | wired |
| Every notification, and what happened to the email | `GET` | `/api/v1/orgs/{org_id}/notifications/org` | `user_id`, `limit`, `offset` | `items[]` (`user_name`, `email_status`), `total` | 403 | {{tasks-and-notifications|GET /api/v1/orgs/{org_id}/notifications/org|tasks-and-notifications.md#notifications-org}} | wired |
| Org settings: read | `GET` | `/api/v1/orgs/{org_id}/settings` | none | `read_summary_documents_automatically` | 403, 404 | {{members-and-invites|GET /api/v1/orgs/{org_id}/settings|members-and-invites.md#settings-get}} | to wire |
| Org settings: change | `PATCH` | `/api/v1/orgs/{org_id}/settings` | `read_summary_documents_automatically` | the same object | 403, 404, 422 | {{members-and-invites|PATCH /api/v1/orgs/{org_id}/settings|members-and-invites.md#settings-patch}} | to wire |

Order: `GET /auth/me` for `org_id`, then the list for the page you opened. Invites and bulk invites have hourly and daily caps: never call them in a loop. After an invite, reload the users list.

Permissions: org_admin for their own org. `provider_admin` may use the same routes on any org. `org_member` gets `403 Forbidden` on every route in 16a (except the directory), 16c and the org-wide lists. Another org's `{org_id}` is `404 Organization not found`. Engagement member changes: org_admin, or an org_member who is on that engagement.

## 17. Provider admin (Sustentra staff)

Create and manage customer organizations and watch their AI spend. Only a `provider_admin` (no organization, `org_id` null). Sign-in is `/provider-admin/login`, with no `org_slug`.

| Action | Method | Path | Key request fields | Key response fields | Error codes to handle | Contract | Frontend status |
|---|---|---|---|---|---|---|---|
| Organizations list | `GET` | `/api/v1/provider/orgs` | `page`, `page_size`, `search`, `status` | `items[]` (`name`, `slug`, `status`, `max_users`, `user_count`), `total` | 401, 403 | [provider-admin.md: orgs get](provider-admin.md#get-apiv1providerorgs--live-on-staging) | wired |
| Create an organization | `POST` | `/api/v1/provider/orgs` | `name`, `slug` (cannot change later), `max_users`, optional `initial_admin {email, first_name, last_name}` | the org (`201`) | 409 `An organization with this slug already exists`, 422 | [provider-admin.md: orgs post](provider-admin.md#post-apiv1providerorgs--live-on-staging) | wired |
| One organization | `GET` | `/api/v1/provider/orgs/{org_id}` | none | the org, `user_counts`, `initial_admin` (`invite_expired`) | 404 `Organization not found` | {{provider-admin|GET /api/v1/provider/orgs/{org_id}|provider-admin.md#org-get}} | wired |
| Rename or change seats | `PATCH` | `/api/v1/provider/orgs/{org_id}` | `name`, `max_users` (the slug and status cannot change here) | the org | 404, 422 | {{provider-admin|PATCH /api/v1/provider/orgs/{org_id}|provider-admin.md#org-patch}} | wired |
| Suspend (all sessions end) | `POST` | `/api/v1/provider/orgs/{org_id}/suspend` | none | the org | 404 | {{provider-admin|POST /api/v1/provider/orgs/{org_id}/suspend|provider-admin.md#org-suspend}} | wired |
| Activate | `POST` | `/api/v1/provider/orgs/{org_id}/activate` | none | the org | 404 | {{provider-admin|POST /api/v1/provider/orgs/{org_id}/activate|provider-admin.md#org-activate}} | wired |
| Resend the first admin's invite | `POST` | `/api/v1/orgs/{org_id}/invites/{user_id}/resend` | none | the invited user | 409, 429 | {{members-and-invites|POST /api/v1/orgs/{org_id}/invites/{user_id}/resend|members-and-invites.md#invite-resend}} | wired |
| AI and scan spend by organization | `GET` | `/api/v1/admin/spend` | `month` (`YYYY-MM`, default this month) | `month`, `cap_usd`, `items[]` (`ai_usd`, `scan_usd`, `scan_pages`, `total_usd`) | 403, 422 | [provider-admin.md: spend](provider-admin.md#get-apiv1adminspend--live-on-staging) | to wire |

Permissions: `provider_admin` only. `401` with no session, `403 Forbidden` for org_admin and org_member. Staff can also read any org's users, tasks, audit log and engagements (read-only; every engagement write is `403`). Staff have no tasks or bell. `model` and `provider` fields on AI responses are for staff screens only: never show them to customers.

---

## Routes no screen uses

These routes exist in the backend and appear in no screen table above. Do not build screens on the internal and legacy ones. They are listed so nothing is missing. The README has its own list: [Internal and legacy routes](README.md#internal-and-legacy-routes-not-for-the-ui).

| Method | Path | What it is for |
|---|---|---|
| `POST` | `/api/v1/engagements/{engagement_id}/documents` | Registers metadata for a file already stored. The upload route does this. Legacy |
| `POST` | `/api/v1/documents/{document_id}/pipeline/process` | Reads a document now and answers inline, for local tools. Use `processing-runs`. (The frontend's `processDocument()` still calls it: see 8b) |
| `POST` | `/api/v1/pipeline/local/process-document` | Local tools and tests. `404` on staging and prod |
| `GET` | `/api/v1/pipeline/runs/{pipeline_run_id}` | Pipeline internals |
| `GET` | `/api/v1/pipeline/evidence/{evidence_id}/status` | Pipeline internals |
| `POST` | `/api/v1/evidence/{evidence_id}/approved-evidence/project` | The older approved-evidence projection. The recalculation reads decisions directly |
| `GET` | `/api/v1/evidence/{evidence_id}/approved-evidence/latest` | Same older projection |
| `GET` | `/api/v1/approved-evidence/{approved_evidence_id}` | Same older projection |
| `GET` | `/api/v1/engagements/{engagement_id}/approved-evidence` | Same older projection |
| `POST` | `/api/v1/methodology/s2/run` | The older S2 methodology engine. Methodology review does not use it |
| `GET` | `/api/v1/evidence/{evidence_id}/documents` | Documents of one evidence id. The tree and `GET .../documents` already give this |
| `GET` | `/api/v1/evidence/{evidence_id}/reviews` | Every decision for an evidence id. The document's `reviews` route is what the screen uses |
| `GET` | `/api/v1/candidates/{candidate_id}/reviews/latest` | The newest decision for one value. The document's `reviews` route covers it |
| `GET` | `/api/v1/processing-runs/{run_id}` | One run by id. The screens poll the engagement-wide `processing-runs` list instead |
| `GET` | `/api/v1/engagements/{engagement_id}/calculation-lines/decisions` | Every current line decision and the orphaned ones (the line was deleted or renamed). No screen shows it yet. Useful for an audit view |
