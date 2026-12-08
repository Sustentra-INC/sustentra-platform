# Dashboard

There is **no dedicated dashboard route** on the backend. The engagement dashboard is built in the browser from reads that other screens already use. This page says which call feeds which figure, so you do not invent a route or call something heavier than needed. All the routes named here are `[live on staging]` and documented on their own pages. Reads work for org_admin, org_member (if assigned to the engagement) and provider_admin.

Load these in parallel when the dashboard opens, then refresh the ones named after the user acts elsewhere.

| Figure | Call | Field |
|---|---|---|
| Engagement name, client, reporting period, status, Setup completeness | `GET /api/v1/engagements/{engagement_id}` ([engagement-setup.md](engagement-setup.md)) | `name`, `client_name`, `reporting_period_*`, `status`, `settings` (facilities, `clientContacts`, `engagementTeam`, `materialityThreshold`) |
| Documents uploaded / readable / blocked / needing attention | `GET /api/v1/engagements/{engagement_id}/documents` and `GET /api/v1/engagements/{engagement_id}/processing-runs` ([supporting-documents.md](supporting-documents.md)) | document `processing_status`; run `status` (`queued`, `in_progress`, `waiting_on_chunks`, `completed`, `failed`) and `error` |
| Values reviewed / waiting / issues, percent accepted, per scope and category | `GET /api/v1/engagements/{engagement_id}/evidence-tree` | `counts` objects: `{documents, values, accepted, to_review, issues, pct_accepted}` on `blocks.*` and on every scope, category, level2 and line; empty fields nobody can decide are not counted (B-6) |
| Documents with no facility chosen | `GET /api/v1/engagements/{engagement_id}/evidence-tree` | rows with `facility_id: null` and a `facility_suggestion` or `facility_note` |
| Methodology review progress | `GET /api/v1/engagements/{engagement_id}/methodology-review` ([methodology-review.md](methodology-review.md)) | each field's `decision.status` (`pending` or null = to review) and `display_state` |
| Results: reported vs recalculated, what still needs input | `GET /api/v1/engagements/{engagement_id}/recalculation` ([verification.md](verification.md)) | `comparisons[].status`, `needs_input`, `awaiting_review`, `quality_checks`, `gwp_blocked` |
| Sign-off state (Methodology, Verification), stale | `GET /api/v1/engagements/{engagement_id}/signoffs` ([comments-and-signoff.md](comments-and-signoff.md)) | `signed`, `stale`, `stale_reason` |
| Requests: not sent, awaiting the client, awaiting your review, closed | `GET /api/v1/engagements/{engagement_id}/requests/tree?tab=documents` (and `methodology`, `verification`) ([requests.md](requests.md)) | `openCount`, `closedCount`; `[live on staging]` `statusCounts` and `tabCounts` for all three tabs in one call |
| Findings | `GET /api/v1/engagements/{engagement_id}/workpaper-items?kind=finding` ([workpaper-and-output.md](workpaper-and-output.md)) | one item per finding (payload is the frontend's own object) |
| Recent activity | `GET /api/v1/engagements/{engagement_id}/evidence-activity`; `[live on staging]` `GET /api/v1/engagements/{engagement_id}/activity?limit=10` ([activity-log.md](activity-log.md)) | newest first |
| Team | `GET /api/v1/engagements/{engagement_id}/members` ([members-and-invites.md](members-and-invites.md)) | `items[]` |
| My tasks, bell | `GET /api/v1/orgs/{org_id}/tasks/mine`, `GET /api/v1/orgs/{org_id}/notifications/unread-count` ([tasks-and-notifications.md](tasks-and-notifications.md)) | |

Notes:

- `recalculation` and `evidence-tree` are heavier than the rest; the server keeps their results until something changes, so calling them again is cheap, but do not poll them. Re-fetch after the user's own actions (review, placement, Setup change, upload).
- While reads are in flight (uploads), poll only `GET .../processing-runs` (or the batch) every 2-3 seconds, then refresh the tree once when it is done.
- Empty is normal: a new engagement returns empty arrays and zero counts, `recalculation` with `needs_input` entries, and `signoffs` with `items: []`. Draw an empty state, never an error.
- Counts add up per level, not across the page: a document on two lines is counted once per line, and `blocks.summary` documents carry no values.
