# Dashboard

There is **no dedicated dashboard route** on the backend. The engagement dashboard is built in the browser from reads that other screens already use. This page says which call feeds which figure, so you do not invent a route or call something heavier than needed. All the routes named here are `[live on staging]` and documented on their own pages. Reads work for org_admin, org_member (if assigned to the engagement) and provider_admin.

The screen shows the figures Claire's sheet lists ("Dashboard", written by Sky). Each figure comes from the read its target page makes and is worked out with that page's rules (`frontend/features/s1/utils/dashboardCounts.ts`). Load the reads in parallel; each section says for itself that it is loading or could not load, and never shows 0 for a figure it does not know.

| Section | Call | What is counted |
|---|---|---|
| Engagement information | the engagement the app already holds ([engagement-setup.md](engagement-setup.md)) | name, reporting period, regulation, data scope, assurance level; client name as the heading |
| Requests | one `GET /api/v1/engagements/{engagement_id}/requests/tree?tab=documents` ([requests.md](requests.md)) | `tabCounts[tab].statusCounts` for documents, methodology and verification: awaiting_client, awaiting_review, closed (withdrawn counts as closed; drafts in none). A row is the sub-tab the request is filed on, as on the Requests page; Total is the three added up |
| Summary documents and workbook | `GET .../evidence-tree`, `GET .../signoffs` | `blocks.summary` (`summary_counts.documents`); Accepted = `accepted_by_preparer`; Reviewed = a current `summary_document` sign-off; `blocks.unassigned`; `set_aside` |
| Supporting evidence | `GET .../evidence-tree` | per scope `counts.documents`; a document is accepted when every value of all its rows is accepted (and it has one); `blocks.supporting.unassigned`; `set_aside` |
| Methodology review | `GET .../methodology-review`, `GET .../signoffs` | per section: Reviewed = current `page` / `methodology_review` sign-off; else Accepted when every box is accepted; else Pending |
| Verification | `GET .../recalculation`, `GET .../signoffs` ([verification.md](verification.md)) | per box: reported and recomputed totals as Verification shows them; `calculation_lines` (locked left out); accepted = current `calc_line` sign-off; Reviewed = current `verification_block` sign-off |
| Blocking intake | `GET .../evidence-tree` and the documents the app already holds | listed documents that are blocked, as Supporting documents' "Blocked" filter counts them |

Notes:

- `recalculation` and `evidence-tree` are heavier than the rest; the server keeps their results until something changes, so calling them again is cheap, but do not poll them. Re-fetch after the user's own actions (review, placement, Setup change, upload).
- While reads are in flight (uploads), poll only `GET .../processing-runs` (or the batch) every 2-3 seconds, then refresh the tree once when it is done.
- Empty is normal: a new engagement returns empty arrays and zero counts, and `signoffs` with `items: []`. Draw zeros with no percentage ("—"), never an error.
