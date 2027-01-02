# Assistant

The in-app assistant (the Assistant panel, "Ask Sustentra") has two kinds of route:

- **`POST /api/v1/engagements/{engagement_id}/assistant/ask`** (B-8): a question about the engagement, answered by Sustentra's AI from the engagement's own live data, with every source cited. It is the only route that calls a model.
- Two read-only **Methodology** routes (`explain`, `summary`) that call no model: they read what Sustentra's AI already suggested on the Methodology review.

None of these routes returns a model id, a price or a cost. UI text must say "Sustentra's AI".

## POST /api/v1/engagements/{engagement_id}/assistant/ask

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
    { "ref": "calc:check:7fc34ace1f6cb40e0773", "kind": "calculation", "label": "Quality check: No bill covers Mar 2025 for Kent Cannery." },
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
| `status` | `general`: a general question about greenhouse-gas accounting or verification, not about this engagement: no citations, no draft, no figure outside the server's fixed list, and `answer` starts with the sentence `General answer, not from this engagement's data.` `answered`: an answer with at least one citation. `no_data`: the engagement's data does not answer (or the question is not about the engagement); `answer` is a fixed sentence, with no citation. `unverified`: nothing of Sustentra's AI's answer passed the server's checks, after one more try, so no answer is given (`answer` is a fixed sentence, `citations` empty). Show `no_data` and `unverified` as plain text |
| `answer` | **Plain text only**: render it as text with line breaks, never as HTML, Markdown or auto-linked URLs (its words are not verified, see below). The server removes `**` and `__` bold and `#` heading marks. Figures are rounded as the screens show them and dates are MM/DD/YY. A `no_data` answer is the server's own sentence (`Sustentra's AI found nothing on this engagement that answers that.`); Sustentra's AI's words are not shown.   Every source is written inline as `[ref]` (one token, no spaces), after the statement it belongs to; list items stand on lines of their own. Replace each `[ref]` with a chip from `citations`; never show the raw token to the person. At most 3000 characters |
| `citations` | The sources the answer relies on, in the order first cited, each from this question's lookups. `ref` is the token used in `answer`; `kind` is `document`, `line`, `request`, `calculation`, `methodology`, `engagement` or `category`; `label` is a short phrase to show. A recalculation item's label says which item it is (`Needs input: …`, `Quality check: …`, `Waiting for review: …`, `Left out of the totals: …`), and no two of one lookup are alike. A company-wide line says its fuel (`Natural gas, Company-wide`). Where it applies: `document_id`, `page` (a PDF or image), `sheet` and `cell` (a workbook), `line_key`, `request_id` |
| `draft_request` | `null`, or one draft. **Not saved and not sent.** `title` (at most 300 characters), `body` (at most 2000), `type` (one of `missing_document`, `replace_document`, `missing_data`, `clarify`, `confirm_or_restate`; an unknown type becomes `clarify`), `category` (a Requests-tree node key of this engagement, or `null`), `recipients` (only the engagement's real Setup client contacts; never an address the model made up), `client_contacts` (their ids). To raise it, open the new-request form prefilled and let the person edit it, then `POST …/requests` with a new `id` (the client makes it), `type`, `whatIsNeeded` = `body`, `source: { origin: "requests_tab", itemLabel: title }`, `category`, `client_contacts` (see [requests.md](requests.md)). Sending is the person's own action |
| `tools_used` | The lookups that ran (for the panel's "Read the documents, Read the totals" line). Names are stable but not for display |

**Refs** (what `[ref]` can be). `doc:<document_id>` (a document), `doc:<document_id>#p<page>` (a page of it), `doc:<document_id>#<sheet>!<cell>` (a workbook cell; spaces in the sheet name are written `_`, the real name is in `citations[].sheet`), `line:<line_key>` (a calculation or evidence line), `req:<request id>` (a request), `calc:<…>` (a recalculation figure, open item or quality check: `calc:scope1`, `calc:scope2_location`, `calc:scope2_market`, `calc:<comparison key>` such as `calc:scope1_total`, `calc:excluded:<n>`, `calc:input:<key>`, `calc:review:<document_id>:<record>`, `calc:check:<id>`), `meth:<field id>` (a Methodology suggestion), `eng:setup`, `cat:<key>`. Open the document at `page`, the line in the Evidence tree, the request in the Requests tab, the figure on Verification, the field on Methodology.

**How an answer is checked.** The model returns short statements, each with the ids of the records it is from (never shown or returned as such). The server then does three things:

1. **Code compares each statement with the records it names.** Every figure (with its unit, allowing one rounding, or a rounder figure within one percent after "about"), date, month, file name, facility and person or company name must be in them, and what a figure is said to be of (reported or recalculated, location or market, scope, fuel, gas, facility, month) must be what the record says. A state the statement gives a record (accepted, waiting, set aside, a duplicate, in the totals, within tolerance, sent, open, closed, replied, uploaded by the client, excluded) may not be the opposite of what that record holds. A count, "all" and "the only one" need a complete list the server counted (the `list_records` lookup: documents, requests, missing months, facilities or exclusions, by state, facility, fuel and month, with its count, how many it is out of, and every member; of missing months the months are counted); "none" may not stand against such a list, or against the documents of the month or facility it names. A count must be that list's own, and a list narrowed to a fuel or facility counts only when the answer or the question says so. When a right figure's source was left out, and the statement itself says what the figure is of, the server adds the source.

   Code also settles these from the records' fields, and refuses a statement they contradict: which of two amounts is higher, a rise or fall, "the same", and the highest or lowest of a list; which months are missing, covered or "the only" ones; a bill of more than 45 days given as one month's use; the state of the file or request that is named; a person said to have accepted, signed or done something whom no cited record but Engagement setup names; anything said to be verified or approved; the cause of an exclusion, of a difference or of anything else, when the cited record does not give it; "final", "complete" or "nothing outstanding" while documents, requests or inputs are open; a t CO2e figure of a scope from a record that is not of that scope, or only in a request's text; the assurance level and consolidation approach; and that the assistant sent something. Where the fields do not settle it, the second reading decides.
2. **A second reading** (one more model call) gets the question, the statements and the cited records as the server holds them (a list with the name and state or months of every member), all as data, and says for each statement whether its records show it. What is unclear does not follow. It can only refuse.
3. **A statement that fails is dropped and the rest is shown.** With it go the statements the model marked as needing it; a list is shown whole or not at all, and has as many items as the list its heading names; a heading over nothing goes too, unless it gives that list's own count, which then stands as a sentence. An answer has at most 20 statements: a longer list is not cut but left out. Nothing is shown (`unverified`) when nothing is left, or when the second reading says that what is left would mislead (such as a total without its warning), even if it approved each statement. When code refuses a statement, the model is told why and answers once more first; if the second answer is no better, the sound part of the first stands.

Neither check is proof. Code settles only what a field holds: an opinion, a guess about what is usual, or a detail no record mentions is stopped only by the second reading, and that is a model's judgement. So the panel presents the answer as Sustentra's AI's reading with its sources to open, not as a finding. A digit inside a name (CO2, CH4) is not a figure. Invisible characters next to a digit are not accepted. Web addresses are removed from drafts.

**When the data is incomplete** the answer says what is known and what is missing, from the records. A first "the records do not answer this" is looked at once more before `no_data` is returned, and `Not complete: <what is missing>.` is added by the server to an answer that states a figure the calculation says is incomplete.

**A draft request** is checked apart from the answer: its figures, dates and files must be in the records ; it may not ask for a bill that is already on the engagement (a clearer copy is fine), name a place that is not a facility, ask for a date outside the reporting period, or say a file has a state it does not have; and the second reading must find what it states backed. Otherwise only the draft is dropped (`draft_request: null`).

**General questions** (`status: general`) are answered by a **separate model call** that is sent fixed instructions with the server's fixed, sourced list (figures of the standards with the only sense each is right in, definitions, the Glossary) and the person's current question, and nothing else: no engagement data, names, files, lookup results, earlier turns or tools. The call that reads the engagement may only signal that a question is general; none of its text is shown. Before the separate call the server checks that the question is about greenhouse-gas accounting and does not refer to this engagement (our, this, the client, the bills, totals, how much, a year or month, whether something is complete or higher, a client, facility, contact, supplier or excluded-site name, a whole file name); otherwise it is answered from the engagement's data as usual. The answer (at most 900 characters) may state a figure only from that list, and no quantity, emission factor, link, model or company name; definitions and explanations without figures need no entry. A second reading holds every statement to the list, and failing statements are dropped as above. The calls use the same AI switch, monthly limit and usage ledger as the others. If a call fails or declines, or nothing is left, the question ends `unverified`. The panel shows no "check the linked sources" line under a general answer.

**The second reading's cost and time.** It uses the same provider, monthly limit (checked before it), usage ledger and time budget (it runs in whatever is left: lookup and answer calls leave it 20 seconds), and is counted in the audit's `model_calls`. A statement without a verdict, and an unusable, refused or timed-out reply, count as not backed. A rejected configuration is still `502 ai_misconfigured`. A `no_data` reply is not read a second time, only its draft is.

**States.** A draft request's state and an exclusion's are read from the same records as a document's. A figure that is not nothing is never stated as 0: lookups keep enough digits, and "0" passes only when a lookup holds 0.

**Sums, differences and shares** are worked out by the server, never by the model: it names two or more figures a lookup of the same question returned (typed numbers are refused, except the quantity of a unit conversion; a value of a one-record document may be named without its record number), and the result (worked from the unrounded figures, then rounded as on screen) is a `calculation` citation (`calc:worked:<n>`). Every figure has an identity (what it measures, location or market, reported or recalculated, and which part of the inventory or which record it holds), and a figure without one is never combined. A **sum** is refused when figures overlap (the same figure twice, a total with one of its parts, one bill twice), measure different things, mix location with market or reported with recalculated, or differ in unit, when one of them comes from a summary document or company workbook, when any value in them is left out of the totals (not filed to a line, excluded, set aside), when the quality check flags two of the records as duplicates or has an open overlap check on them, or when a Scope 2 figure whose basis is not said (a line's reported figure) meets a location- or market-based one. A **share** is also refused when the base is zero or negative or the first figure is not inside the second, and it is worked out only of one looked-up line, category or scope total, or of Scope 1 and 2 together (never of records or a sum of lines). A **difference** may compare reported with recalculated or location with market, never both at once; between location and market, the answer names both. When an input is really incomplete (a source that total names as open, never a switched-off category; or a value not accepted), the server adds `Not complete: <what is missing>.` to the answer; file names are not repeated there.

**Always read first:** the Methodology exclusions (the three exclusion items, as accepted or waiting for Accept) are read for every question before the model is asked. It is not listed in `tools_used`. A reply that says the data does not have something those exclusions name (in any case of letters) never goes out: it is sent back, and ends `unverified` if it comes again.

**Figures and dates:** the lookups round as the screens do (CO2e in whole tonnes, a gas to one decimal, two significant figures under 0.1, a percentage to one decimal) ties away from zero, and write dates MM/DD/YY, so an answer states what a screen shows. A time of day is left out (its date depends on the reader's time zone). A figure may be stated as shown, or rounded once from the unrounded value; a rounded figure is not rounded again and gains no decimals.

**What needs attention:** Ask's own list, worked out from the screens' reads (the Dashboard shows no such list, and an answer that says it does is not given), in this order: documents that cannot be read (by name), Setup, the reporting period, documents that need a type or facility (by name), values to review, requests not sent, reported totals not entered, results not examined, requests waiting on the client. The coverage rows the Dashboard hides are not listed.

**The recalculation** returns every comparison and every calculation line, open items grouped by kind with counts, and the first rows of the other lists with their totals and how the assistant reads the rest. On a very large engagement the lines are shortened and then paged, with the total.

**Documents, quantities and company totals:** the documents list gives each document's accept state (`accepted`, `partly accepted`, `not accepted`, `no values read`) and its quantities as printed: per facility and unit (and fuel or refrigerant), records of one document added up, accepted apart from not counted, as the recalculation page counts them (a record is accepted only when the page counts it; records flagged against each other as a duplicate or overlap are listed one by one, never added), and the totals a company statement or workbook states. The recalculation carries those stated totals beside the computed ones. Document names are not cut short; past 40,000 characters the quantities are left out and the reply says to narrow the query. A number with more than four decimals is rounded as a screen quantity before the model sees it. `calculate` also **converts** a looked-up figure, or a quantity typed in the question, into another unit of the same kind (never across volume and energy). A typed quantity must stand in the question with that same unit; the answer must repeat the quantity and its unit and may not call it the company's, a bill's or a site's. The conversion's citation label names the two units (`Conversion: therm to MMBtu`).

**What it can read** (all read-only, the same code the screens use, so a person sees nothing here they could not see there): the engagement and Setup (facilities, client contacts, assurance settings), the documents list, the values read from one document (value, unit, review state, page or cell), the evidence tree (documents by line, unassigned and set aside), one line's schedule (coverage by month, values with document and page, who decided), the recalculation (reported against recalculated, scope totals, open items, awaiting review, excluded, quality checks), the requests, complete lists the server counts (`list_records`), the Methodology suggestions and why, and the request categories. It reads at most a bounded amount per lookup and says when a list was cut.

**Limits and refusals** (error body `{"detail": "<sentence for the person>", "code": "<code>"}`; the sentence never contains an amount):

| Status | `code` | When |
|---|---|---|
| 401 | | not signed in |
| 404 | | not found, another organization's, an `org_member` not on the engagement, or a client user |
| 409 | `ai_limit_reached` | the organization's monthly limit on Sustentra's AI and scans is reached (checked before each model call; calls already made stay recorded. Questions in flight at the same moment can each pass the check, so the limit can be passed by at most one call per question in flight) |
| 422 | | bad body (blank or too long question, bad history) |
| 429 | `ask_busy` / `ask_rate_limited` | see Throttle |
| 504 | `ask_timeout` | the question took over 150 seconds |
| 502 | `ai_unavailable` | Sustentra's AI could not be reached or gave an unusable reply. Try again |
| 502 | `ai_misconfigured` | the deployment's AI settings were rejected. Contact support |
| 503 | `ai_off` / `ai_not_configured` | AI is switched off for the deployment (`AI_SUGGESTIONS_ENABLED`), or has no provider key |

A question takes several seconds (up to seven model calls to look up and answer plus at most two second readings, at most 150 seconds overall: then `504 ask_timeout`; a model call that had started is still recorded and still holds the person's one in-flight slot until it ends, so an immediate retry may get `429 ask_busy`). Show a working state; do not retry on a timer. There is no streaming. **Throttle** (per person, per server process): one question in flight (`429 ask_busy`) and at most 20 a minute (`429 ask_rate_limited`), both with `Retry-After`.

- Side effects: **none on the engagement.** Each model call is recorded in the usage ledger (feature `ask_sustentra`) and counts toward the monthly limit. One audit event per question, `assistant_question` (kept out of the engagement Activity log): metadata is lengths, lookup names, counts and token totals, never the question, the history, the answer or a document's words.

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
    { "field_key": "gwp", "group": "GWP source", "field": "GWP set", "suggested_value": "AR5, 100-year", "review_status": "pending",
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
