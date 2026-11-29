# Tasks and notifications

A task is work one person in the company asks another to do ("Debo, please review this line"). Notifications are the in-app bell; a matching email is sent too. All routes are under `/api/v1/orgs/{org_id}`.

Conventions:

- `{org_id}` must be the caller's own org id. Another org's id answers `404 {"detail": "Organization not found"}`.
- A **provider_admin** has no tasks or notifications of their own: the personal routes answer `403 {"detail": "Platform admins do not have tasks or notifications"}`. They may read the org-wide lists.
- Error `detail` is a sentence unless a code is shown.
- Who sees a task: the assignee, the requester, and org admins. Anyone else gets `404 {"detail": "Task not found"}`.
- Emails never contain a title, note, file, client or engagement name.

---

## Tasks

### GET /api/v1/orgs/{org_id}/tasks/assignees  `[live on staging]`

Who a task can be given to: the org's active people.

- Who: any signed-in user of the org.
- Response `200` (max 500, by name):

```json
{ "items": [ { "id": "5d1c0000-0000-4000-8000-000000000001", "name": "Jane Doe", "email": "jane@acme.com", "role": "org_member" } ] }
```

- UI notes: "Assign to" picker in the New task dialog. Note: an org_member who is not on the chosen engagement is refused at create time (`assignee_not_member`), so filter by the engagement's members when an engagement is selected (see [members-and-invites.md](members-and-invites.md)).

### POST /api/v1/orgs/{org_id}/tasks  `[live on staging]`

- Who: any signed-in user of the org (not provider_admin). A note to yourself is allowed.
- Body (unknown fields rejected):

```json
{
  "title": "Review the natural gas line",
  "note": "Check the units against the bills",
  "assignee_user_id": "5d1c0000-0000-4000-8000-000000000001",
  "engagement_id": "7c3f0000-0000-4000-8000-000000000010",
  "target": { "kind": "line", "item_id": "s1:stationary:natural-gas:fac-kc01" },
  "due_date": "2026-12-05"
}
```

| Field | Type | Notes |
|---|---|---|
| `title` | string, 1-200 | whitespace collapsed to one line; not blank |
| `note` | string or null, max 2000 | trimmed; empty becomes `null` |
| `assignee_user_id` | UUID | must be an **active** user of this org |
| `engagement_id` | UUID or null | the caller must be able to see it |
| `target` | object or null | needs `engagement_id`. The server checks it exists and builds the link; never send a link |
| `target.kind` | `document` \| `line` \| `methodology_row` \| `engagement` | |
| `target.item_id` | string 1-300 | required for every kind except `engagement`: document id, calculation line key, or methodology field id |
| `due_date` | `YYYY-MM-DD` or null | |

- Response `201`:

```json
{
  "id": "a1b20000-0000-4000-8000-000000000001",
  "org_id": "9a770000-0000-4000-8000-000000000002",
  "engagement_id": "7c3f0000-0000-4000-8000-000000000010",
  "engagement_name": "FY2025 Acme",
  "title": "Review the natural gas line",
  "note": "Check the units against the bills",
  "link": "/?view=schedule&e=7c3f0000-0000-4000-8000-000000000010&line=s1%3Astationary%3Anatural-gas%3Afac-kc01",
  "assignee_user_id": "5d1c0000-0000-4000-8000-000000000001",
  "assignee_name": "Jane Doe",
  "requested_by_user_id": "5d1c0000-0000-4000-8000-000000000009",
  "requested_by_name": "Debo",
  "status": "open",
  "due_date": "2026-12-05",
  "created_at": "2026-11-29T10:00:00Z",
  "completed_at": null,
  "completed_by": null,
  "completed_by_name": null
}
```

`link` is a path inside the app (`/?view=...&e=<engagement id>`, with `doc`, `line` or `row` as the item parameter) or `null` when there is no target. Open it as given.

| Status | `detail` | When |
|---|---|---|
| 403 | `Platform admins do not have tasks or notifications` | provider_admin |
| 404 | `Organization not found` | |
| 422 | `The assignee must be an active member of this organization` | assignee not an active user of this org (also for other orgs' ids and erased users) |
| 422 | `That engagement does not exist in this organization` | unknown engagement, or one the caller cannot see |
| 422 | `assignee_not_member` | assignee is an org_member who is not on the engagement (code) |
| 422 | `That item does not exist in this engagement` | `target` item not found |
| 422 | (validation array) | missing fields, `target` without `engagement_id`, kind needing `item_id` |
| 429 | `Too many tasks in the last hour. Try again later.` (plus `Retry-After`) | limits per person per hour: 60 tasks, 20 to one assignee |

- Side effects: audit `task_created`; in-app notification `task_assigned` for the assignee and an email after the response (neither if the assignee is the caller).
- Idempotency: not idempotent. A double submit makes two tasks. Disable the button while sending; do not auto-retry.

### GET /api/v1/orgs/{org_id}/tasks/mine  `[live on staging]`

- Who: any signed-in user of the org (not provider_admin).
- Query:

| Param | Type | Default | Notes |
|---|---|---|---|
| `relation` | `assigned` \| `requested` | `assigned` | assigned to me, or requested by me |
| `status` | `open` \| `done` \| `cancelled` | all | |
| `limit` | int 1-200 | 100 | |
| `offset` | int 0-100000 | 0 | |

- Response `200`: `{ "items": [ <task as above> ], "total": null }` (`total` is always `null` here; the org-wide list below fills it). Open tasks first, then by due date (soonest first, no date last), then newest.
- Errors: `403` as above, `404`, `422`.
- UI notes: My tasks list; tabs "Assigned to me" / "Asked by me".

### GET /api/v1/orgs/{org_id}/tasks  `[live on staging]`

Every task in the company.

- Who: org_admin (own org), provider_admin (read-only). org_member gets `403 {"detail": "Forbidden"}`.
- Query: `assignee_user_id`, `requested_by_user_id`, `engagement_id` (all UUID, optional), `status` (as above), `limit` 1-200 (default 100), `offset`.
- Response `200`: `{ "items": [ <task> ], "total": 37 }` newest first.
- Errors: `403`, `404`, `422`.

### POST /api/v1/orgs/{org_id}/tasks/{task_id}/done  `[live on staging]`

- Who: the assignee or an org admin (not provider_admin). No body.
- Response `200`: the task with `status: "done"`, `completed_at`, `completed_by`, `completed_by_name` filled.

| Status | `detail` | When |
|---|---|---|
| 403 | `Only the person it is assigned to, or an admin, can complete a task` | caller is the requester only |
| 404 | `Task not found` | unknown id, or not yours and you are not an admin |
| 409 | `This task is already done` / `This task is already cancelled` | not open |
| 429 | `Too many tasks in the last hour. Try again later.` | 120 completions and cancellations per person per hour |

- Side effects: audit `task_completed`; notification `task_completed` (and email) to the requester and every active org admin, except the person who completed it.
- Idempotency: a second call gets `409`; treat as success in the UI.

### POST /api/v1/orgs/{org_id}/tasks/{task_id}/cancel  `[live on staging]`

- Who: the requester or an org admin (not provider_admin). No body.
- Response `200`: the task with `status: "cancelled"` (and `completed_*` fields set).

| Status | `detail` | When |
|---|---|---|
| 403 | `Only the person who asked, or an admin, can cancel a task` | caller is the assignee only |
| 404 | `Task not found` | |
| 409 | `This task is already done` / `... cancelled` | not open |
| 429 | as above | |

- Side effects: audit `task_cancelled`. No notification.

---

## Notifications

`kind` is currently `task_assigned` or `task_completed`. Treat an unknown `kind` as a generic notification (more kinds can be added). `email_status` is `pending`, `sent` or `failed`.

### GET /api/v1/orgs/{org_id}/notifications  `[live on staging]`

My notifications, newest first.

- Who: any signed-in user of the org (not provider_admin).
- Query: `unread_only` (bool, default false), `limit` (1-100, default 20), `offset` (0-100000).
- Response `200`:

```json
{
  "items": [
    {
      "id": "b3c40000-0000-4000-8000-000000000001",
      "kind": "task_assigned",
      "task_id": "a1b20000-0000-4000-8000-000000000001",
      "title": "Debo assigned you: Review the natural gas line",
      "link": "/?view=schedule&e=7c3f0000-0000-4000-8000-000000000010&line=s1%3Astationary%3Anatural-gas%3Afac-kc01",
      "read_at": null,
      "email_status": "sent",
      "created_at": "2026-11-29T10:00:00Z"
    }
  ],
  "unread_count": 3
}
```

`task_id` and `link` can be `null`. `read_at` null means unread.

- Errors: `403` (provider_admin), `404`, `422`.
- UI notes: bell dropdown. Page with `offset`.

### GET /api/v1/orgs/{org_id}/notifications/unread-count  `[live on staging]`

- Who: as above. Response `200`: `{ "unread_count": 3 }`.
- Polled by the bell about once a minute. Has its own per-session rate limit (600 per minute); `429` with `{"error": ...}` over it.

### POST /api/v1/orgs/{org_id}/notifications/read-all  `[live on staging]`

- Who: as above. No body. Response `200`: `{ "updated": 3 }` (how many were unread).
- Idempotent.

### POST /api/v1/orgs/{org_id}/notifications/{notification_id}/read  `[live on staging]`

- Who: as above. No body. Response `200`: the notification object with `read_at` set.
- Errors: `404 Notification not found` (unknown, malformed, or someone else's).
- Idempotent: keeps the first `read_at`.
- UI notes: call when the user clicks a notification, then open `link`.

### GET /api/v1/orgs/{org_id}/notifications/org  `[live on staging]`

Every notification in the company, with who got it and what happened to the email.

- Who: org_admin (own org), provider_admin. org_member gets `403 Forbidden`.
- Query: `user_id` (UUID, optional), `limit` 1-200 (default 100), `offset`.
- Response `200`: `{ "items": [ <notification fields> + "user_id", "user_name" ], "total": 120 }`.
- Errors: `403`, `404`, `422`.
