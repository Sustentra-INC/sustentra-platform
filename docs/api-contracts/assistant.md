# Assistant

The in-app assistant (the Assistant panel, "Ask Sustentra") has two kinds of route:

- **`POST /api/v1/engagements/{engagement_id}/assistant/ask`** (B-8): a question about the engagement, answered by Sustentra's AI from the engagement's own live data, with every source cited. It is the only route that calls a model.
- Two read-only **Methodology** routes (`explain`, `summary`) that call no model: they read what Sustentra's AI already suggested on the Methodology review.

None of these routes returns a model id, a price or a cost. UI text must say "Sustentra's AI".

## POST /api/v1/engagements/{engagement_id}/assistant/ask  `[live on staging]`

Ask Sustentra's AI a question about this engagement. It answers **only** from the engagement's own data, through read-only lookups, and cites every source. If the data does not answer, it says so; it never invents a number. **It reads only: it never saves, sends or changes anything.** It may suggest a draft request, returned as an object for the person to edit and send themselves.

- Who: `org_admin`, `org_member` (on the engagement) and `provider_admin` (read). A client user is refused (`404`, like every route that is not the portal's). Another organization's engagement, or one an `org_member` is not on, is `404 {"detail": "Engagement not found."}`. An **archived engagement may be asked about** (nothing is written).
- Body (JSON, unknown keys `422`):

```json
{
  "question": "Which months of Kent's gas bills are missing?",
  "history": [
    { "role": "user", "text": "earlier question" },
    { "role": "assistant", "text": "earlier answer" }
  ]
}
```

  `question`: 1 to 2000 characters (spaces trimmed; blank is `422`). `history` (optional): at most 12 turns, `role` `user` or `assistant`, `text` 1 to 4000 characters. History is context only: nothing in it counts as evidence, and a number the assistant said earlier is stated again only if the engagement's data shows it. Send the last few turns the panel shows.
- Response `200`:

```json
{
  "status": "answered",
  "answer": "No bill covers Mar 2025 [calc:check:7fc34ace1f6cb40e0773]. Kent's last bill ends 2025-02-15 [doc:D0#p1]. A draft request is attached.",
  "citations": [
    { "ref": "calc:check:7fc34ace1f6cb40e0773", "kind": "calculation", "label": "Quality check" },
    { "ref": "doc:D0#p1", "kind": "document", "label": "gas-bill-0.pdf, p. 1", "document_id": "D0", "page": 1 }
  ],
  "draft_request": {
    "title": "Gas bill for March",
    "body": "Please send the natural gas bill for Kent Cannery covering March 2025.",
    "type": "missing_document",
    "category": "root:documents",
    "recipients": [ { "id": "6aff8ba127e441dfb861bc5e2ad7aaf1", "name": "Dana Ortiz", "email": "dana@client.example" } ],
    "client_contacts": [ "6aff8ba127e441dfb861bc5e2ad7aaf1" ]
  },
  "tools_used": ["get_recalculation", "get_engagement"]
}
```

| Field | Notes |
|---|---|
| `status` | `answered`: an answer with at least one citation. `no_data`: the engagement's data does not answer (or the question is not about the engagement); `answer` says what is missing, with no citation needed. `unverified`: Sustentra's AI's answer failed the server's checks twice, so no answer is given (`answer` is a fixed sentence, `citations` empty). Show `no_data` and `unverified` as plain text |
| `answer` | Plain text with line breaks. Every source is written inline as `[ref]` (one token, no spaces). Replace each `[ref]` with a chip from `citations`; never show the raw token to the person. At most 3000 characters |
| `citations` | The sources the answer relies on, in the order first cited, each from this question's lookups. `ref` is the token used in `answer`; `kind` is `document`, `line`, `request`, `calculation`, `methodology`, `engagement` or `category`; `label` is a short phrase to show. Where it applies: `document_id`, `page` (a PDF or image), `sheet` and `cell` (a workbook), `line_key`, `request_id` |
| `draft_request` | `null`, or one draft. **Not saved and not sent.** `title` (at most 300 characters), `body` (at most 2000), `type` (one of `missing_document`, `replace_document`, `missing_data`, `clarify`, `confirm_or_restate`; an unknown type becomes `clarify`), `category` (a Requests-tree node key of this engagement, or `null`), `recipients` (only the engagement's real Setup client contacts; never an address the model made up), `client_contacts` (their ids). To raise it, open the new-request form prefilled and let the person edit it, then `POST …/requests` with `type`, `whatIsNeeded` = `body`, `source: { origin: "requests_tab", itemLabel: title }`, `category`, `client_contacts` (see [requests.md](requests.md)). Sending is the person's own action |
| `tools_used` | The lookups that ran (for the panel's "Read the documents, Read the totals" line). Names are stable but not for display |

**Refs** (what `[ref]` can be). `doc:<document_id>` (a document), `doc:<document_id>#p<page>` (a page of it), `doc:<document_id>#<sheet>!<cell>` (a workbook cell), `line:<line_key>` (a calculation or evidence line), `req:<request id>` (a request), `calc:<…>` (a recalculation figure, open item or quality check: `calc:scope1`, `calc:scope1_total`, `calc:check:<id>`, `calc:input:<key>`, `calc:review:<document_id>:<record>`), `meth:<field id>` (a Methodology suggestion), `eng:setup`, `cat:<key>`. Open the document at `page`, the line in the Evidence tree, the request in the Requests tab, the figure on Verification, the field on Methodology.

**What the server guarantees** (so the panel need not): every `[ref]` in an answer is one that a lookup of that question returned; an `answered` answer has at least one; every number stated in the answer or draft appears in what the lookups returned (a display rounding of a returned number is allowed; sums, averages and estimates the assistant works out itself are not). An answer that fails is sent back to the model twice, then replaced by `unverified`.

**What it can read** (all read-only, the same code the screens use, so a person sees nothing here they could not see there): the engagement and Setup (facilities, client contacts, assurance settings), the documents list, the values read from one document (value, unit, review state, page or cell), the evidence tree (documents by line, unassigned and set aside), one line's schedule (coverage by month, values with document and page, who decided), the recalculation (reported against recalculated, scope totals, open items, awaiting review, excluded, quality checks), the requests, the Methodology suggestions and why, and the request categories. It reads at most a bounded amount per lookup and says when a list was cut.

**Limits and refusals** (error body `{"detail": "<sentence for the person>", "code": "<code>"}`; the sentence never contains an amount):

| Status | `code` | When |
|---|---|---|
| 401 | | not signed in |
| 404 | | not found, another organization's, an `org_member` not on the engagement, or a client user |
| 409 | `ai_limit_reached` | the organization's monthly limit on Sustentra's AI and scans is reached (checked before every model call, so a question never runs past it; calls already made stay recorded) |
| 422 | | bad body (blank or too long question, bad history) |
| 502 | `ai_unavailable` | Sustentra's AI could not be reached or gave an unusable reply. Try again |
| 502 | `ai_misconfigured` | the deployment's AI settings were rejected. Contact support |
| 503 | `ai_off` / `ai_not_configured` | AI is switched off for the deployment (`AI_SUGGESTIONS_ENABLED`), or has no provider key |

A question takes several seconds (up to seven model calls). Show a working state; do not retry on a timer. There is no streaming.

- Side effects: **none on the engagement.** Each model call is recorded in the usage ledger (feature `ask_sustentra`) and counts toward the monthly limit. One audit event per question, `assistant_question` (shown in the engagement Activity log as "Asked Sustentra's AI"): metadata is lengths, lookup names, counts and token totals, never the question, the history, the answer or a document's words.

## Methodology routes (no model)

Both Methodology routes are `[live on staging]`. Who: any reader of the engagement (org_admin, org_member if assigned, provider_admin). Another org's engagement, or one an org_member is not on, is `404 {"detail": "Engagement not found."}`. Full request and response shapes are in [methodology-review.md](methodology-review.md); they are repeated here so the panel's contract is in one place.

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

The old placeholder `POST /api/v1/assistant/chat` (a fixed sentence) was removed with B-8. Use `…/assistant/ask`.
