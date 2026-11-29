# Provider admin (Sustentra staff)

Organizations and AI/scan spend, for Sustentra's own staff. Only a `provider_admin` may call these routes: `401 {"detail": "Not authenticated"}` without a session, `403 {"detail": "Forbidden"}` for org_admin and org_member. A provider_admin has no organization of their own (`org_id` is `null` in `GET /api/v1/auth/me`). All routes are `[live on staging]`. Errors are sentences.

Not part of the customer-facing screens; included so every route in the table of routes has a home.

---

## GET /api/v1/provider/orgs  `[live on staging]`

- Query: `page` (>= 1, default 1), `page_size` (1-100, default 20), `search` (max 255; matches name or slug, case-insensitive), `status` (`active` or `suspended`).
- Response `200` (newest first):

```json
{
  "items": [
    {
      "id": "9a770000-0000-4000-8000-000000000002",
      "name": "Acme Corp", "slug": "acme", "status": "active",
      "max_users": 25, "user_count": 7,
      "created_at": "2026-10-01T10:00:00Z", "updated_at": "2026-11-20T10:00:00Z"
    }
  ],
  "total": 12, "page": 1, "page_size": 20
}
```

## POST /api/v1/provider/orgs  `[live on staging]`

- Body (unknown fields rejected): `{ "name": "Acme Corp", "slug": "acme", "max_users": 25, "initial_admin": { "email": "dana@acme.com", "first_name": "Dana", "last_name": "Ortiz" } }`.

| Field | Rule |
|---|---|
| `name` | 1-255, trimmed, not blank |
| `slug` | `^[a-z0-9-]{3,63}$`, unique, **cannot be changed later**; it is the sign-in URL part (`/org/<slug>/...`) |
| `max_users` | optional, 1-10,000 (default 25): the seat limit |
| `initial_admin` | optional: the first org_admin, invited by email (valid 24 hours) |

- Response `201`: the org object (as in the list).
- Errors: `409 An organization with this slug already exists`, `422` (validation array), `401`, `403`.
- Side effects: audit `org_created`; if `initial_admin` is given, an invite (audit `user_invited`) and an email after the response.
- Idempotency: a double submit gets `409` (slug exists), which is safe.

## GET /api/v1/provider/orgs/{org_id}  `[live on staging]`

- Response `200`: the org object plus:

```json
{
  "user_counts": { "active": 5, "invited": 1, "suspended": 1 },
  "initial_admin": {
    "user_id": "5d1c0000-0000-4000-8000-000000000009", "email": "dana@acme.com", "first_name": "Dana", "last_name": "Ortiz",
    "status": "invited", "invited_at": "2026-10-01T10:00:00Z", "last_invite_sent_at": "2026-10-01T10:00:00Z", "invite_expired": true
  }
}
```

  `initial_admin` is the org's earliest-created admin (or `null`). `invite_expired` is true only while `status` is `invited` and the newest link is past its 24 hours (use the org's invite resend, see [members-and-invites.md](members-and-invites.md)).
- Errors: `404 Organization not found`.

## PATCH /api/v1/provider/orgs/{org_id}  `[live on staging]`

- Body (unknown fields rejected, so the slug and status cannot be changed here): `{ "name": "Acme Corporation", "max_users": 40 }` (both optional).
- Response `200`: the org object. Errors: `404`, `422`.
- Side effects: audit `org_updated` (changed field names). Idempotent.

## POST /api/v1/provider/orgs/{org_id}/suspend  `[live on staging]`

Suspend the organization: all its users' sessions end and no one in it can sign in.

- No body. Response `200`: the org object (`status: "suspended"`). Errors: `404`. Side effects: audit `org_suspended` (`sessions_revoked`). Idempotent (already suspended: `200`, no event).

## POST /api/v1/provider/orgs/{org_id}/activate  `[live on staging]`

- No body. Response `200`: the org object (`status: "active"`). Errors: `404`. Side effects: audit `org_activated`. Idempotent.

---

## GET /api/v1/admin/spend  `[live on staging]`

What each organization spent in a month on Sustentra's AI and on page scans.

- Query: `month` (`YYYY-MM`, UTC; default the current month; any other form is `422`).
- Response `200`:

```json
{
  "month": "2026-11",
  "cap_usd": 25.0,
  "items": [ { "org_id": "9a77…", "name": "Acme Corp", "slug": "acme", "ai_usd": 1.2, "scan_usd": 0.3, "scan_pages": 40, "total_usd": 1.5 } ]
}
```

  `cap_usd` is the monthly limit per organization (AI plus scans together). Every organization is listed (zero if it spent nothing), by name.
- Errors: `401`, `403`, `422`.
