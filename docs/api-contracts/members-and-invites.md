# Members, invites and engagement access

Three groups of routes:

1. **Org users** (`/api/v1/orgs/{org_id}/users`): the company admin's user list. org_admin only.
2. **Invites** (`/api/v1/orgs/{org_id}/invites`): invite people, with the engagements they can see. org_admin only. The public accept/validate routes are in [auth.md](auth.md).
3. **Engagement members** (`/api/v1/engagements/{engagement_id}/members`): who can see one engagement.

Plus the small **member directory** and **org settings** routes.

Conventions for the org routes on this page:

- `{org_id}` must be the caller's own org id (from `GET /api/v1/auth/me`). Another org's id answers `404 {"detail": "Organization not found"}`. A provider_admin may use any org's id.
- Error `detail` is a **sentence** (older style) unless a code is shown in backticks.
- Roles you can assign: `org_admin`, `org_member`. `provider_admin` is never assignable.
- User `status` is `invited`, `active` or `suspended`. Erased users do not exist for these routes (404).

---

## Org users

### GET /api/v1/orgs/{org_id}/users  `[live on staging]`

- Who: org_admin (own org), provider_admin. org_member gets `403 {"detail": "Forbidden"}`.
- Query:

| Param | Type | Default | Notes |
|---|---|---|---|
| `page` | int >= 1 | 1 | |
| `page_size` | int 1-100 | 20 | |
| `status` | `invited` \| `active` \| `suspended` | all | |
| `role` | `org_admin` \| `org_member` | all | |

- Response `200` (newest first):

```json
{
  "items": [
    {
      "id": "5d1c0000-0000-4000-8000-000000000001",
      "org_id": "9a770000-0000-4000-8000-000000000002",
      "email": "jane@acme.com",
      "first_name": "Jane",
      "last_name": "Doe",
      "role": "org_member",
      "status": "active",
      "last_login_at": "2026-11-28T09:15:00Z",
      "created_at": "2026-11-01T10:00:00Z",
      "updated_at": "2026-11-20T10:00:00Z"
    }
  ],
  "total": 12,
  "page": 1,
  "page_size": 20,
  "max_users": 25,
  "seats_used": 14
}
```

`seats_used` counts invited + active + suspended across the whole org, ignoring filters. `last_login_at` is `null` until first sign-in.

- Errors: `401`, `403`, `404 Organization not found`, `422` (bad query).
- UI notes: Admin > Users table. Show "seats_used of max_users". Page with `page`/`page_size`.

### GET /api/v1/orgs/{org_id}/users/{user_id}  `[live on staging]`

- Who: as above. Response: one user object (same fields as an item above).
- Errors: `404 User not found` (unknown, malformed, other org, or erased).

### PATCH /api/v1/orgs/{org_id}/users/{user_id}  `[live on staging]`

Change a role.

- Who: org_admin, provider_admin.
- Body (unknown fields rejected): `{ "role": "org_admin" }` (`org_admin` or `org_member`).
- Response `200`: the user object.

| Status | `detail` | When |
|---|---|---|
| 404 | `User not found` / `Organization not found` | |
| 409 | `You cannot demote yourself` | caller demotes their own admin role |
| 409 | `The organization must keep at least one active admin` | demoting the last active admin |
| 422 | (validation array) | role not one of the two |

- Side effects: audit `user_role_changed` (`from`, `to`). Same role again is a no-op `200`.
- Idempotency: idempotent.

### POST /api/v1/orgs/{org_id}/users/{user_id}/suspend  `[live on staging]`

- Who: org_admin, provider_admin. No body. Response `200`: the user object with `status: "suspended"`.
- Errors: `404`; `409 You cannot suspend yourself`; `409 The organization must keep at least one active admin`.
- Side effects: all the user's sessions and unused tokens are deleted (they are signed out at once). Audit `user_suspended`. Their seat stays used.
- Idempotency: idempotent.

### POST /api/v1/orgs/{org_id}/users/{user_id}/reactivate  `[live on staging]`

- Who: org_admin, provider_admin. No body. Response `200`: the user object. Status becomes `active`, or `invited` if the person never set a password (then use invite resend).
- Errors: `404`. Not suspended: no-op `200`.
- Side effects: audit `user_reactivated`.

### DELETE /api/v1/orgs/{org_id}/users/{user_id}  `[live on staging]`

Erase a user (anonymises the row; cannot be undone).

- Who: org_admin, provider_admin. No body. Response `204`.
- Errors: `404`; `409 You cannot delete yourself`; `409 The organization must keep at least one active admin`.
- Side effects: personal data overwritten, sessions and tokens deleted, seat freed. Audit `user_deleted`.
- UI notes: confirm in a dialog; the user then disappears from the list.

---

## Invites

An invite creates the user row (status `invited`, seat reserved) and emails a link valid 24 hours.

### POST /api/v1/orgs/{org_id}/invites  `[live on staging]`

- Who: org_admin, provider_admin.
- Body (unknown fields rejected):

```json
{
  "email": "jane@acme.com",
  "role": "org_member",
  "first_name": "Jane",
  "last_name": "Doe",
  "engagement_ids": ["7c3f0000-0000-4000-8000-000000000010"]
}
```

| Field | Type | Notes |
|---|---|---|
| `email` | string, 3-320 | trimmed, lower-cased; must look like an email |
| `role` | `org_admin` \| `org_member` | |
| `first_name`, `last_name` | string, 1-100 each | trimmed, not blank |
| `engagement_ids` | array of UUID, max 100, default `[]` | the engagements the new **org_member** will see. Ignored for `org_admin` (admins see every engagement). All must be engagements of this org |

- Response `201`:

```json
{
  "id": "5d1c0000-0000-4000-8000-000000000001",
  "user_id": "5d1c0000-0000-4000-8000-000000000001",
  "org_id": "9a770000-0000-4000-8000-000000000002",
  "email": "jane@acme.com",
  "first_name": "Jane",
  "last_name": "Doe",
  "role": "org_member",
  "status": "invited",
  "expires_at": "2026-11-30T10:00:00Z",
  "created_at": "2026-11-29T10:00:00Z"
}
```

`id` and `user_id` are the same value.

| Status | `detail` | When |
|---|---|---|
| 404 | `Organization not found` | |
| 409 | `A user with this email already exists in this organization` | any non-erased user with that email |
| 422 | `All 25 seats are in use. Remove a user or ask your provider for more seats.` (number varies) | seat limit |
| 422 | `engagement_not_in_org` | an id in `engagement_ids` is not an engagement of this org (code) |
| 422 | (validation array) | bad email, blank name, more than 100 ids |
| 429 | `Too many invitation emails sent recently. Try again in about N minutes.` plus `Retry-After` | limits: 100 invites per org per hour, 300 per org per day, 60 emails per user per hour |

- Side effects: audit `user_invited`; for each engagement an `engagement_member_added` event (`reason: "invite"`); the email goes out after the response.
- Idempotency: not idempotent. A double submit gets `409` the second time, which is safe. Do not retry a `429` before `Retry-After`.
- UI notes: Admin > Invite dialog. Engagement multi-select is shown for role `org_member`.

### POST /api/v1/orgs/{org_id}/invites/bulk  `[live on staging]`

Invite up to 50 people with one role. Bad rows are reported per email; the request itself still succeeds.

- Who: org_admin, provider_admin.
- Body: `{ "emails": ["a@acme.com", "b@acme.com"], "role": "org_member", "engagement_ids": [] }` (`emails` 1-50 items; names are guessed from the address).
- Response `201`:

```json
{
  "results": [
    { "email": "a@acme.com", "status": "invited", "user_id": "5d1c0000-0000-4000-8000-000000000001" },
    { "email": "b@acme.com", "status": "already_member", "user_id": null }
  ],
  "invited": 1
}
```

`status` is one of `invited`, `already_member`, `duplicate` (the same address twice in the request), `invalid`, `seat_limit` (seats ran out: this and every later valid row). `user_id` is set only for `invited`.

- Errors: as the single invite for the whole request (`404`, `422 engagement_not_in_org`, `422` validation incl. more than 50 emails, `429` quota).
- Side effects: one `user_invited` per invited person, plus `users_bulk_invited` (counts only).
- Idempotency: re-sending the same list is safe: invited people come back as `already_member`.

### POST /api/v1/orgs/{org_id}/invites/{user_id}/resend  `[live on staging]`

New link for someone still `invited` (the old link stops working).

- Who: org_admin, provider_admin. No body. Response `200`: same object as create invite.
- Errors: `404 User not found`; `409 This user is not waiting for an invite`; `429` (30 resends per org per hour, plus the per-user limit).
- Side effects: audit `user_invite_resent`; email.

---

## Engagement members

Who can see an engagement. org_admin and provider_admin need no row. An org_member sees an engagement only with a live member row. Refusals are `404`, never `403`.

### GET /api/v1/engagements/{engagement_id}/members  `[live on staging]`

- Who: org_admin, provider_admin, an org_member who is on this engagement.
- Response `200`:

```json
{
  "items": [
    {
      "user_id": "5d1c0000-0000-4000-8000-000000000001",
      "name": "Jane Doe",
      "email": "jane@acme.com",
      "role": "org_member",
      "user_status": "active",
      "access": "member",
      "added_by": "5d1c0000-0000-4000-8000-000000000009",
      "added_at": "2026-11-20T10:00:00Z"
    }
  ]
}
```

`name` falls back to the email. `added_by` can be `null`. Ordered by `added_at`. Only people with a member row are listed: an org admin appears only if someone added them explicitly (admins see every engagement without a row).

- Errors: `404 {"detail": "Engagement not found."}` (also for a member not on it).

### POST /api/v1/engagements/{engagement_id}/members  `[live on staging]`

- Who: org_admin, or an org_member who is on the engagement. provider_admin gets `403`.
- Body: `{ "user_id": "<uuid>" }`
- Response: `201` with the member object (new member) or `200` with the member object (already a member: nothing changes). Same fields as the list item.

| Status | `detail` | When |
|---|---|---|
| 404 | `Engagement not found.` | |
| 422 | `user_not_in_org` | user is not an active or invited user of this org (code) |

- Side effects: audit `engagement_member_added` (only on `201`).
- Idempotency: idempotent (double submit returns `200`).
- UI notes: Engagement > Members panel. Candidates come from `GET /api/v1/orgs/{org_id}/members`.

### DELETE /api/v1/engagements/{engagement_id}/members/{user_id}  `[live on staging]`

- Who: org_admin, or an org_member on the engagement. provider_admin gets `403`.
- Response `204`.

| Status | `detail` | When |
|---|---|---|
| 404 | `Engagement not found.` | |
| 404 | `member_not_found` | user is not a live member (code) |
| 409 | `last_member` | would leave the engagement with no active member **and** the org has no active admin (code) |

- Side effects: audit `engagement_member_removed`. The person loses access at once (their next request for this engagement is `404`).
- Idempotency: a second call gets `404 member_not_found`.

Note: a member who creates an engagement is added automatically (audit `engagement_member_added`, `reason: "creator"`).

---

## Member directory

### GET /api/v1/orgs/{org_id}/members  `[live on staging]`

Who is in the company, for pickers (Setup team, task assignee, add-to-engagement). Small on purpose.

- Who: any signed-in user of the org (provider_admin may read any org).
- Query: `q` (string, max 100, optional): matches email or name, case-insensitive.
- Response `200` (max 200, sorted by email; `active` and `invited` people only):

```json
{
  "org_name": "Acme Corp",
  "items": [ { "id": "5d1c0000-0000-4000-8000-000000000001", "email": "jane@acme.com", "name": "Jane Doe", "status": "active" } ]
}
```

- Errors: `404 Organization not found`.
- Note: it lists the whole company, not just one engagement's people.

## Org settings

### GET /api/v1/orgs/{org_id}/settings  `[live on staging]`

- Who: org_admin (own org), provider_admin.
- Response `200`: `{ "read_summary_documents_automatically": true }`
- Errors: `404 Organization not found`.

### PATCH /api/v1/orgs/{org_id}/settings  `[live on staging]`

- Who: as above. Body (unknown fields rejected): `{ "read_summary_documents_automatically": false }`
- Response `200`: the same object after saving.
- Errors: `404`, `422`.
- Side effects: audit `org_settings_updated`. When on, Sustentra's AI reads a company summary document by itself when it finishes processing.
- Idempotency: idempotent.
