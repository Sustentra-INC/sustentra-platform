# Auth

All routes are under `/api/v1/auth`. Every route here is rate limited per client IP (one shared bucket, 100 requests per 5 minutes) and answers `429` over the limit. Only `GET /api/v1/auth/me` has its own, much higher, per-session limit (600 per minute). See the [README](README.md#base-url-and-authentication) for the cookie, CSRF and 401 rules.

Sign-in is two steps: password, then a 6-digit code sent by email. No session cookie exists until step 2 succeeds.

Error bodies on this page are `{"detail": "<sentence>"}` (older style), except where noted. Request bodies reject unknown fields (`422`).

---

## POST /api/v1/auth/login  `[live on staging]`

Step 1: check the password and email a one-time code.

- Who: anyone (public).
- Body:

```json
{ "email": "jane@acme.com", "password": "correct horse battery", "org_slug": "acme" }
```

| Field | Type | Notes |
|---|---|---|
| `email` | string, 3-320 | trimmed and lower-cased by the server |
| `password` | string, 1-1024 | |
| `org_slug` | string or null, max 63 | the company's slug (from the sign-in URL `/org/<slug>/...`). Omit for provider admins (Sustentra staff) |

- Response `200`:

```json
{ "challenge_id": "0b6c3f0e-5f6e-4f2a-9b53-8e0f5d3c2a11", "expires_in": 600 }
```

Keep `challenge_id` in memory for step 2. `expires_in` is seconds.

| Status | `detail` | When |
|---|---|---|
| 401 | `Invalid credentials` | any failure: unknown company, unknown user, wrong password, inactive user or company, user with no password yet. One identical body for all of them, on purpose |
| 422 | (validation array) | malformed body |
| 429 | `Too many failed attempts. Try again later.` plus `Retry-After` header (seconds) | a wait from the sign-in throttle: 5 password attempts per (email, company, IP address), then a wait of 1, then 5, then 15 minutes (the cap), even with the right password. The same answer for a real and an unknown email, so it does not show which emails exist. It applies to that IP address only (nobody can lock a user out from elsewhere), and attempts made during a wait do not extend it. Also given, only to someone who passed the password check, while the user's wrong-code budget is spent (see verify). `Retry-After` is the exact wait in seconds |
| 429 | `{"error": "Rate limit exceeded: ..."}` (no `detail`) | per-IP limit |

- Side effects: audit `login_password_ok`, `login_fail`, `login_throttled` (once, when a wait begins; no email or code in it). The code is emailed after the response. Earlier unused codes for this user stop working.
- Idempotency: not idempotent (each call makes a new challenge and voids the old one). Do not auto-retry; let the user press the button again.
- UI notes: Sign-in screen, step 1. On `200` switch to the code field. Show `detail` as the error. When `Retry-After` is present, show the wait.

## POST /api/v1/auth/login/verify  `[live on staging]`

Step 2: exchange the code for a session.

- Who: anyone holding a `challenge_id`.
- Body: `{ "challenge_id": "<uuid>", "code": "123456", "keep_signed_in": true }` (`code` is 1-16 characters, trimmed). `keep_signed_in` (optional, default `true`): `true` sends the cookie with `Max-Age` of 7 days, so it outlives the browser; `false` sends it without `Max-Age`, so it ends when the browser closes. The session's own limits (7 days, 8 hours idle) are the same either way.
- Response `200`, plus a `Set-Cookie: __Host-session=...` header:

```json
{ "user_id": "5d1c0000-0000-4000-8000-000000000001", "org_id": "9a770000-0000-4000-8000-000000000002", "role": "org_admin" }
```

`org_id` is `null` for a provider admin. `role` is `org_admin`, `org_member` or `provider_admin`.

| Status | `detail` | When |
|---|---|---|
| 401 | `Invalid or expired code` | wrong code, expired (10 minutes), already used, unknown challenge, user or company no longer active |
| 429 | `Too many failed attempts. Try again later.` plus `Retry-After` | the user has used up the wrong-code budget: 10 wrong codes in 30 minutes across all challenges and resends (not per challenge), then a wait of 5, 15, then 30 minutes. Even the right code is refused during the wait; after it, sign in again |

- Side effects: audit `login_success` or `otp_fail` (3 wrong codes kill the challenge, however many resends there were; every wrong code also counts against the user's budget; `login_throttled` once when a wait begins); a session row is created.
- Idempotency: a used challenge cannot be used again. If the request fails in transit, start again from step 1.
- UI notes: after `200`, call `GET /api/v1/auth/me` and route by `role`.

## POST /api/v1/auth/login/resend  `[live on staging]`

Send a new code for the same challenge. The old code stops working. A resend does not give new guesses: the challenge still ends after 3 wrong codes in all.

- Body: `{ "challenge_id": "<uuid>" }`
- Response `202`: `{ "status": "accepted" }`

| Status | `detail` | When |
|---|---|---|
| 410 | `This code has expired. Sign in again.` | challenge unknown, expired or used. Send the user back to step 1 |
| 429 | `Please wait before requesting another code.` plus `Retry-After` | within 60 seconds of the last send |
| 429 | `Too many codes requested. Sign in again.` | 3 resends already used |

- Side effects: audit `otp_resent`; email.
- UI notes: "Resend code" link; disable it for 60 seconds after each use.

## GET /api/v1/auth/me  `[live on staging]`

The signed-in user. Call it on every protected page load.

- Who: any signed-in user.
- Response `200`:

```json
{
  "id": "5d1c0000-0000-4000-8000-000000000001",
  "email": "jane@acme.com",
  "first_name": "Jane",
  "last_name": "Doe",
  "full_name": "Jane Doe",
  "role": "org_admin",
  "org_id": "9a770000-0000-4000-8000-000000000002",
  "org_slug": "acme",
  "org_name": "Acme Foods"
}
```

`org_id`, `org_slug` and `org_name` are `null` for a provider admin. `org_name` (R-6) is the organisation's display name, to show which organisation the person is signed in to; it is also `null` if the name could not be read. The name fields can be `null`.

| Status | `detail` | When |
|---|---|---|
| 401 | `Not authenticated` | no cookie, expired or revoked session, user or company suspended |

Send the user to sign-in on `401`.

## POST /api/v1/auth/logout  `[live on staging]`

- Who: any signed-in user. Ends only this session.
- Body: none.
- Response `200`: `{ "status": "logged_out" }`, and the cookie is cleared.
- Errors: `401 Not authenticated`.
- Side effects: audit `logout`.

## POST /api/v1/auth/password-reset/request  `[live on staging]`

- Who: anyone (public).
- Body: `{ "email": "jane@acme.com", "org_slug": "acme" }` (`org_slug` omitted for provider admins).
- Response `200`, always, whether or not the account exists:

```json
{ "message": "If that email exists, a reset link has been sent" }
```

- Side effects: for an active user, a reset token (valid 15 minutes) is created and emailed; earlier unused tokens are voided. Audit `password_reset_requested`.
- Errors: `422` validation, `429` rate limit.
- Idempotency: safe to repeat.

## POST /api/v1/auth/password-reset/confirm  `[live on staging]`

- Who: anyone with the emailed token.
- Body: `{ "token": "<from the link>", "password": "a new long password" }`
- Response `200`: `{ "message": "Password updated. Please sign in." }` (no session is created).

| Status | Body | When |
|---|---|---|
| 400 | `{"detail": "This reset link is invalid or has expired. Request a new one."}` | unknown, used or expired token |
| 422 | `{"detail": "Password does not meet the requirements", "violations": ["Password must be at least 12 characters long."]}` | password policy: 12-128 characters, not a common password, not equal to the email. The token stays usable, so show `violations` and let the user retry. Note `detail` is a string here, not an array |

- Side effects: password changed, failed-login counter and lock cleared, **all** the user's sessions revoked. Audit `password_reset`.
- Idempotency: the token is single use; a second call gets `400`.

## GET /api/v1/auth/invite/validate  `[live on staging]`

Check an invite link before showing the "set your password" form.

- Who: anyone (public). Query: `token` (string, 1-256, required).
- Response `200`:

```json
{ "email": "jane@acme.com", "first_name": "Jane", "last_name": "Doe", "org_name": "Acme Corp", "org_slug": "acme" }
```

| Status | `detail` | When |
|---|---|---|
| 400 | `This invite link is invalid or has expired. Ask your administrator to send a new one.` | any unusable token (unknown, older than 24 hours, used, user or company no longer invitable) |

## POST /api/v1/auth/invite/accept  `[live on staging]`

- Who: anyone with the invite token.
- Body: `{ "token": "<from the link>", "password": "a long password" }`
- Response `200`:

```json
{
  "user_id": "5d1c0000-0000-4000-8000-000000000001",
  "org_id": "9a770000-0000-4000-8000-000000000002",
  "email": "jane@acme.com",
  "org_slug": "acme",
  "accepted_at": "2026-11-29T10:00:00Z"
}
```

No session is created: send the user to sign-in (`/org/<org_slug>/...`).

| Status | Body | When |
|---|---|---|
| 400 | same sentence as validate | bad token |
| 422 | `{"detail": "Password does not meet the requirements", "violations": [...]}` | password policy (same as reset) |

- Side effects: audit `invite_accepted`; the user becomes `active`. Engagement access chosen at invite time starts now.
- Idempotency: single-use token; a second call gets `400`.
