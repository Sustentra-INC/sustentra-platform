# Assistant

The in-app assistant (the Assistant panel) does not call a language model through this API. It reads what Sustentra's AI already suggested on the Methodology review and explains it. The routes are read-only, make no AI call and never return a model id. UI text must say "Sustentra's AI".

Both routes are `[live on staging]`. Who: any reader of the engagement (org_admin, org_member if assigned, provider_admin). Another org's engagement, or one an org_member is not on, is `404 {"detail": "Engagement not found."}`. Full request and response shapes are in [methodology-review.md](methodology-review.md); they are repeated here so the panel's contract is in one place.

## GET /api/v1/engagements/{engagement_id}/methodology-assistant/explain  `[live on staging]`

Why Sustentra's AI suggested what the question names.

- Query: `field` (a Methodology `field_id`, max 100) **or** `q` (words from a field's name or value, max 300). With `field`, only that field is considered; with `q`, the best matching fields (at most 3, the best score only).
- Response `200`:

```json
{
  "matches": [
    {
      "field_key": "gwp",
      "field": "GWP set",
      "suggested_value": "AR5, 100-year",
      "review_status": "pending",
      "ref": "doc:document::7c3f…",
      "explanation": { "field_id": "gwp", "label": "GWP set", "reason": "…", "reason_note": null, "read_at": "2026-11-29T09:58:00.000Z",
                       "items": [ { "label": null, "reason": "…", "quote": "…", "document_id": "document::…", "file_name": "ghg_report_2024.pdf", "page": 12, "location": "p. 12", "checks": ["The quote was found on the document (ghg_report_2024.pdf, p. 12) when it was read."], "implied": [] } ] }
    }
  ]
}
```

  `review_status` is `pending`, `accepted`, `edited` or `rejected`. `ref` is `doc:<document_id>` or `null`. When nothing matches: `{ "matches": [], "note": "<sentence for the panel to say plainly>" }`.
- Errors: `401`, `404 Engagement not found.`, `422` (a parameter longer than its cap).
- Side effects: none.

## GET /api/v1/engagements/{engagement_id}/methodology-assistant/summary  `[live on staging]`

Everything Sustentra's AI suggested on the Methodology page, one line each, in the page's order.

- Query: `document` (optional text matched against file names, max 200).
- Response `200`:

```json
{
  "suggestions": [
    { "field_key": "gwp", "group": "GWP factors source", "field": "GWP set", "suggested_value": "AR5, 100-year", "review_status": "pending",
      "ref": "doc:document::7c3f…", "file": "ghg_report_2024.pdf", "location": "p. 12", "reason_recorded": true }
  ],
  "count": 12,
  "read_at": "2026-11-29T09:58:00.000Z"
}
```

  At most 80 suggestions are listed; `count` is the full number. `read_at` is when the last read finished (or `null`). With none, a `note` sentence is added.
- Errors and side effects as above.

## Not for the UI

| Route | Why |
|---|---|
| `POST /api/v1/assistant/chat` | a placeholder that returns a fixed sentence (`{ "engagement_id", "answer" }`). Body `{ "engagement_id": "…", "message": "…" }`. Do not build on it |
