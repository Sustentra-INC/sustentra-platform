# Engagement setup

Create, list, open, update and archive engagements, and the reference lists the Setup screen uses. All routes are `[live on staging]`.

Conventions on this page:

- `{engagement_id}` is a UUID. An engagement of another org, an unknown id, a malformed id, and (for an org_member) an engagement they are not assigned to all answer `404 {"detail": "Engagement not found."}`.
- Errors are sentences unless a code is shown. See the [README](README.md#error-shapes).
- Times are ISO 8601 UTC. Dates are `YYYY-MM-DD`.

---

## The settings object (read this first)

Every engagement has `settings`, one JSON object that carries the whole Setup screen. **`PATCH` replaces it as a whole**: any key you leave out is deleted (except the four server-owned keys below, which are always kept). So Setup autosave must send back the complete `settings` it got from `GET`, with the user's edit applied. Never send only the changed key.

Accepted keys (any other key is `422`):

| Key | Type | Notes |
|---|---|---|
| `facilities` | array of facility | see below |
| `regulation`, `regulationJurisdiction`, `conclusionType`, `assuranceLevel`, `boundaryApproach`, `scopeBoundaryStatement`, `methodology`, `assuranceStandard`, `verifierEmail` | any | free values the screen owns; stored as sent |
| `dataScope` | string | which scopes the engagement covers. **R-6:** the only accepted value on create and update is exactly `"Scope 1 & 2"` (or, unchanged, the value the engagement already stored: an autosave of the whole settings is accepted and stored data is not touched). Anything else is `422`: `{"detail": {"code": "scope3_not_available", "message": "Scope 3 is not available yet. Sustentra calculates Scope 1 and Scope 2 only, so the data scope cannot include Scope 3."}}` when the value mentions a third scope (3 in any digit form, "three", "III"), else `{"code": "data_scope_invalid", "message": "The data scope must be \\"Scope 1 & 2\\"."}` (also for a non-string: list, object, number, null). Omit the key to leave it unset. Nothing downstream reads `dataScope`: the roll-up, the workpaper export and the sign-off snapshot (it is outside the sign-off staleness digest) never mention Scope 3 |
| `clientContacts` | array of contact | up to 25. The first is mirrored into `clientContact` |
| `clientContact` | object | older single-contact shape (`name`, `email`, `company`). Still accepted |
| `engagementTeam` | array of team member | up to 50 |
| `materialityThreshold` | string or number | percent, e.g. `"5%"` or `5`. Stored as text such as `"5%"`. Empty or `null` removes it |
| `materialityThresholdPct` | number | **read-only**, derived from `materialityThreshold`. Accepted so a client may echo `GET` back; the server drops it and recomputes it |
| `outOfScopeDataPoints` | array of string | data point keys the engagement does not cover. Keys come from `GET /api/v1/reference/recalculation` (`data_points[].key`); an unknown key is `422` |
| `recalculation` | object | inputs for the calculation, see below |
| `evidenceLines`, `evidenceFolders`, `evidenceLevel2Names`, `requestCategories` | server-owned | changed only by their own routes (Evidence actions, request categories). Whatever you send for them is **dropped** and the stored value is kept, so a stale autosave cannot delete or bring back a line, folder, fuel name or category. They are present in `GET`; echoing them is harmless |

Size: the stored settings (without the four server-owned keys) must be at most 64 KB: `422 {"detail": "settings_too_large"}`. `facilities` and `facilityDraft` are not counted: each may take up to 420 KB, else `422 {"detail": {"code": "facility_list_too_large", "message"}}`.

### facility (inside `facilities`)

```json
{ "facilityId": "fac-kc01", "name": "Kent Cannery", "address": "12 Dock Rd, Kent WA 98032", "gridRegion": "NWPP", "accountNumbers": ["4417-2290-31"], "meterNumbers": ["M-88231"] }
```

`facilityId` and `name` are chosen by the client and kept as sent. `gridRegion` must be a known eGRID subregion (`GET /api/v1/reference/recalculation` -> `egrid_subregions`), else `422`. `[PRO-121]` It is the facility's one region: it wins over `recalculation.grid_regions[<facilityId>]`, which counts only while the facility has none (show it as the field's value then). Account and meter numbers are checked for format and count (at most a fixed number per facility); a bad one is `422` with a sentence. `sharePct` (the Equity Share %) and `jointVenturePct` (0 to 100), `controlShare` (`{ "approach": "Operational Control" | "Financial Control", "pct": 0-100 }`: a share other than 100 chosen under that approach) and `listKey` are optional. `[PRO-121]` The list comes from the company's documents through Methodology review's Accept (see `methodology-review.md`, `facility_list`); `settings.facilityDraft` holds the reviewer's edits of the suggested list (`{signature, facilities, removed}`) and `settings.facilityList` which list was accepted (written only by the server). A facility a reviewer adds carries `added: true`. `facilities` and `facilityDraft` are the exception to "every key you leave out is deleted": left out, the stored ones stay, so send one only when this page changed it, whole. Every engagement answer has `facilities_rev`, the version of the facility box (the list, the draft and its Accept). Every save sends back, next to `settings`, the `facilities_rev` the page has. When that is not the current one (a colleague, or the same person in another tab, changed the box or accepted the list) or is missing, the facility changes are not taken, and in `recalculation.grid_regions` and `recalculation.steam_heat_content` only a value entered on that page for the id of a facility still in the list, or cleared there, is taken: the rest of the save goes through, and when facility changes were in it the answer has `facilities_not_saved` (one sentence to show; `null` otherwise). Send a page's saves one after the other, each with the version the last answer gave.

### clientContacts (each entry)

`{ "id": "<32 hex>", "name": "Dana Ortiz", "email": "dana@acme.com", "company": "Acme", "title": "Controller", "phone": "555-0100" }`

`id` is made by the server for a new entry (leave it out) and returned by `GET`; send it back unchanged. `name` and `email` are required, `name` at most 120 characters, `company`, `title`, `phone` at most 120. Emails are lower-cased and must be unique among the contacts.

### engagementTeam (each entry)

`{ "id": "<32 hex>", "name": "Claire Quinn", "initials": "CQ", "initialsDerived": true, "title": "Reviewer", "email": "claire@acme.com", "login": "claire@acme.com", "userId": "<uuid>" }`

`initials` is 1-4 letters; if you leave it out the server derives it from the name and sets `initialsDerived: true` (and re-derives it when the name changes). `userId` (optional) must be an active user of this org. Send `id` back unchanged.

### Strict on changes, lenient on the rest

The server validates only entries that are new or changed against what is stored (matched by `id`). An entry sent back exactly as `GET` returned it passes through even if today's rules would reject it (an old team member with no name). So: send `GET`'s entries back untouched, and only edit what the user edited.

### recalculation (inputs the evidence does not carry)

Object with only these keys (others `422`): `grid_regions`, `fuel_choices`, `certificates`, `reported`, `refrigerant_gwps`, `vehicle_groups`, `absent_sources`, `reported_units`, `steam_heat_content`, `reported_lines`, `reported_activity`, `consolidated_shares`, `company_units` (E7: line key to the unit the company counts that line in, a unit Sustentra reads such as `therm`, `MMBtu`, `ccf`; wins over the unit of `reported_activity`; decides which of a bill's two printed quantities counts, unless a person chose). `[PRO-121]` `grid_regions` and `steam_heat_content` are keyed by `facilityId`: save an answer under the `key` of its `needs_input` item, and show the item's `facility`. For a bill whose facility is not in the list the key is the name on the bill. A key that is a facility's name (saved before) counts only while one facility can be meant; "Name (1)" never does. When the facility list changes, the server moves such a key to the id, drops one that several facilities share, and drops the keys of facilities that are gone. In any save, a facility's name that the stored inputs do not already go by is dropped (the page was opened before the list changed), and so is the id of a facility that is not in the list: the site is asked again. So take the answer's `settings.recalculation` over. Typed definitions: `frontend/features/s1/types/engagement.ts` (`RecalculationSettings`). `gwp_set` is **not** accepted here (the GWP set is chosen in Methodology review): sending it is `422`. Every `vehicle_groups` entry gets a `group_id` from the server when new; send it back unchanged.

---

## GET /api/v1/engagements  `[live on staging]`

- Who: org_admin (own org), org_member (only engagements they are on), provider_admin (read-only, all orgs).
- Query:

| Param | Type | Default | Notes |
|---|---|---|---|
| `include_archived` | bool | false | |
| `org_id` | UUID | none | provider_admin only: one org's engagements. Ignored for others |

- Response `200` (no paging; newest `updated_at` first):

```json
{
  "items": [
    {
      "id": "7c3f0000-0000-4000-8000-000000000010",
      "org_id": "9a770000-0000-4000-8000-000000000002",
      "name": "FY2025 Acme",
      "client_name": "Acme Corp",
      "reporting_period_start": "2025-01-01",
      "reporting_period_end": "2025-12-31",
      "status": "active",
      "settings": { "facilities": [], "clientContacts": [] },
      "created_by": "5d1c0000-0000-4000-8000-000000000009",
      "created_at": "2026-11-01T10:00:00Z",
      "updated_at": "2026-11-20T10:00:00Z"
    }
  ]
}
```

`status` is `active` or `archived`. `settings` is the full object described above, in its read view (see "Reading" below).

- Errors: `401`.
- UI notes: engagement picker. Opening one: call `GET /api/v1/engagements/{engagement_id}` for a fresh copy before showing Setup.

## POST /api/v1/engagements  `[live on staging]`

- Who: org_admin, org_member. provider_admin gets `403 {"detail": "Forbidden"}`.
- Body:

```json
{
  "name": "FY2025 Acme",
  "client_name": "Acme Corp",
  "reporting_period_start": "2025-01-01",
  "reporting_period_end": "2025-12-31",
  "settings": {}
}
```

| Field | Type | Notes |
|---|---|---|
| `name` | string, max 200 | required; trimmed; blank is `422` |
| `client_name` | string or null, max 200 | |
| `reporting_period_start`, `reporting_period_end` | date or null | optional at create (the engagement is a draft with no period and Setup fills it in: `setup_open_items` says `reporting_period_missing`, and no totals are calculated until both are set); end before start is `422` |
| `settings` | object, default `{}` | rules above. The four server-owned keys are dropped |

- Response `201`: the engagement object (as in the list item). Every engagement object (list, `GET`, `POST`, `PATCH`) carries `setup_open_items`: `[{"code": "reporting_period_missing", "message": …}]` while either period date is empty, else `[]` (BE-15a).
- Errors:

| Status | `detail` | When |
|---|---|---|
| 401 | `Not authenticated` | |
| 403 | `Forbidden` | provider_admin |
| 422 | validation array (`loc`, `msg`) | blank name, unknown settings key (`Value error, unknown settings: x`), bad `recalculation` / `facilities` / `outOfScopeDataPoints`, end before start |
| 422 | `{"code": "scope3_not_available" \| "data_scope_invalid", "message": …}` | R-6: `settings.dataScope` is not `"Scope 1 & 2"` (see the `dataScope` row) |
| 422 | a code string, e.g. `invalid_materiality`, `contact_email_invalid`, `team_user_not_in_org`, `settings_too_large` | Setup rules (full list under PATCH) |

- Side effects: audit `engagement_created`. If an org_member creates it, they are added as a member (audit `engagement_member_added`, `reason: "creator"`); other members must be added by an admin or a member (see [members-and-invites.md](members-and-invites.md)).
- Idempotency: **not idempotent**. A double submit makes two engagements. Disable the button while sending; do not auto-retry.

## GET /api/v1/engagements/{engagement_id}  `[live on staging]`

- Who: org_admin, org_member (if assigned), provider_admin.
- Response `200`: the engagement object.
- Reading: `settings` is returned in its read view: an older single `clientContact` shows as a one-entry `clientContacts` (with a stable `id`); team entries get an `id`, `initials` and `initialsDerived`; `materialityThresholdPct` is added.
- Errors: `401`, `404 Engagement not found.`

## PATCH /api/v1/engagements/{engagement_id}  `[live on staging]`

- Who: org_admin, org_member (if assigned). provider_admin gets `403`. Allowed on an archived engagement (so it can be reactivated).
- Body: any of the fields below; omitted fields are unchanged. `null` is refused for `name`, `status`, `settings` (send the field or leave it out).

```json
{
  "name": "FY2025 Acme",
  "client_name": "Acme Corp",
  "reporting_period_start": "2025-01-01",
  "reporting_period_end": "2025-12-31",
  "status": "active",
  "settings": { "...": "the complete object from GET, with the edit applied" }
}
```

- Response `200`: the updated engagement (read view). Sending nothing that changes anything returns the current engagement and writes no audit event.
- Errors:

| Status | `detail` | When |
|---|---|---|
| 404 | `Engagement not found.` | |
| 422 | validation array | blank/null `name`, null `status`/`settings`, status not `active`/`archived`, unknown key in `settings`, bad `recalculation`, `facilities`, `outOfScopeDataPoints` (`msg` carries the sentence) |
| 422 | `{"code": "scope3_not_available" \| "data_scope_invalid", "message": …}` | R-6: `settings.dataScope` is changed to something other than `"Scope 1 & 2"` (a value already stored is accepted unchanged) |
| 422 | `reporting_period_end must not be before reporting_period_start` | checked against the stored dates too |
| 422 | `{"code": "reporting_period_required", "message": …}` | the change sets a reporting period date to `null` that is stored as a date. Legacy-tolerant (as BE-1): an engagement that already has no period stays readable, and any other field still saves; a `null` that equals the stored `null` passes. Only clearing a set date is refused |
| 422 | sentence | a new reviewer line (`evidenceLines`) not anchored on a facility or vehicle group in the same settings, or one the system already makes (these only arise through the Evidence actions; a Setup autosave cannot trigger them because those keys are dropped) |
| 422 | `contacts_invalid`, `too_many_contacts`, `contact_name_invalid`, `contact_name_required`, `contact_email_invalid`, `contact_id_invalid`, `contact_field_invalid`, `contact_email_duplicate` | contacts (codes) |
| 422 | `team_invalid`, `too_many_team_members`, `team_name_invalid`, `team_name_required`, `team_initials_invalid`, `team_initials_required`, `team_id_invalid`, `team_title_invalid`, `team_email_invalid`, `team_login_invalid`, `team_user_not_in_org` | team (codes). `team_name_invalid` is also given when a member with a `userId` is sent with a name that is not that account's own (or its email), and when a saved such member is renamed with the `userId` left out: a picked person's name is not typed over |
| 422 | same codes, body `{"detail": "<code>", "entry": {"list": "clientContacts" \| "engagementTeam", "index": 2, "id": "<id the client sent, or null>"}}` | DA-9: every `contact_*` / `team_*` code above that is about one row (all except `contacts_invalid`, `too_many_contacts`, `team_invalid`, `too_many_team_members`, which are about the whole list and carry no `entry`). `index` is the row's position in the list you sent (0-based); `id` is the `id` you sent for it (null for a new row). `contact_email_duplicate` names the new or edited row, `contact_id_invalid` (repeated id) the second use, `team_user_not_in_org` the row with that `userId`. `detail` is unchanged. Same on `POST /engagements` |
| 422 | `invalid_materiality` | not a percentage above 0 and up to 100, with at most 4 decimals |
| 422 | `settings_too_large` | over 64 KB |

- Side effects: audit `engagement_updated` (or `engagement_archived` when `status` becomes `archived`), with the names of the changed settings keys (never values). **B-7:** `engagement_updated` is written only when a save really changed something, and its `fields` name only the top-level fields that changed (`settings` only when a settings key changed); a save of the same values writes no event. `engagement_archived` is unchanged. The engagement row is locked while settings are saved, so a Setup save and an Evidence action take turns and neither is lost. Saving changes `updated_at`, which invalidates cached Evidence and Results views (they reload).
- Idempotency: sending the same body again is safe.
- UI notes: Setup autosave. Debounce, send the complete settings, and replace local state with the response. If a save fails with `422`, keep the user's text and show the code's message; do not retry unchanged.

---

## GET /api/v1/reference/recalculation  `[live on staging]`

Choices for the Setup and recalculation inputs.

- Who: any signed-in org user or provider_admin.
- Response `200` (top-level fields):

| Field | Type | Notes |
|---|---|---|
| `dataset` | string | the name of the emission factor file the fuel names and vehicle types come from (`2025 GHG Emission Factors Hub`; `dataset` of a factor citation is the source name exactly as its file is named, and a single gas's GWP is cited `GWP (Global-Warming-Potential) Values (August 2024), <gas>, <AR set>` with no table or row) |
| `ef_sources` | array of `{id, name, edition (deprecated), available, supplies[], files[{name, sha256}]}` (PRO-7 A1: `edition` is deprecated and still sent, the source's year, never empty; a source with `available: true` also has `dataset, source_file, source_sha256, stationary_fuel_count`) | the emission factor sources offered, by id, from `reference-data/emission-factors/sources.json`: `epa_ghg_hub_2025`, `egrid_2023` and `green_e_residual_mix_2025` (available), and `desnz_ghg_conversion_2026` (`available: false` until their values are loaded: listed with the `supplies` tables they will give, never used for a number). `name` is the source's file name without its extension. `supplies` is a list of `stationary`, `mobile`, `steam_heat`, `electricity_location`, `electricity_residual`. The retired `epa_ghg_hub_2024` and `epa_40cfr98_subpart_c` still load for engagements that accepted them but are not listed. No source is a default: a scope's source comes from the Methodology review, and a line picks one of several accepted ones (BE-11e: `ef_sources` on the Methodology and recalculation responses, the line choice `ef_source`). `stationary_fuels` still lists the Hub 2025 names |
| `gwp_sets` | string[] | e.g. `["AR4","AR5","AR6"]` |
| `egrid_subregions` | array | valid `gridRegion` values |
| `stationary_fuels`, `mobile_fuels`, `vehicle_types` | arrays | choices for `fuel_choices` and `vehicle_groups` |
| `reported_data_points` | array of `{key, label, workbook_row, unit}` | keys for `recalculation.reported` |
| `data_points` | array of `{key, label, workbook_row, unit, layer, requirement, check}` | the in-scope list; `key` values go in `outOfScopeDataPoints` |
| `rollup_layout` | object | structure of the emissions roll-up (no values) |

- Errors: `401`.
- UI notes: load once per session; it does not depend on the engagement.

## GET /api/v1/reference/egrid-zip/{zip_code}  `[live on staging]`

- Who: as above. Path: `zip_code`, 5 digits.
- Response `200`: `{ "zip": "98032", "subregions": ["NWPP"], "dataset": "eGRID2023" }` (the ZIP citation on a facility now reads `ZIP 98032 (eGRID2023)`, was `ZIP 98032 (EPA Power Profiler ZIP Code Tool v14.2 (eGRID2023 rev 1))`). One subregion is definitive; several mean the utility decides.
- Errors: `422 A ZIP code is 5 digits.`, `404 ZIP code 98032 is not in the EPA lookup.` (the code is in the sentence), `401`.
- UI notes: the facility "look up grid region" helper.
