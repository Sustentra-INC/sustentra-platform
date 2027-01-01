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
| `status` | `general`: a general question about greenhouse-gas accounting or verification, not about this engagement: no citations, no draft, no quantities or factors, and `answer` starts with the sentence `General answer, not from this engagement's data.` `answered`: an answer with at least one citation. `no_data`: the engagement's data does not answer (or the question is not about the engagement); `answer` says what is missing, with no citation needed. `unverified`: Sustentra's AI's answer failed the server's checks twice, so no answer is given (`answer` is a fixed sentence, `citations` empty). Show `no_data` and `unverified` as plain text |
| `answer` | **Plain text only**: render it as text with line breaks, never as HTML, Markdown or auto-linked URLs (its words are not verified, see below). The server removes `**` and `__` bold and `#` heading marks. Figures are rounded as the screens show them and dates are MM/DD/YY. A `no_data` answer is the server's own sentence (`Sustentra's AI found nothing on this engagement that answers that.`); Sustentra's AI's words are not shown, and neither are `calculate`'s refusal sentences (their wording is not approved for the screen); a reply or draft that holds one (in any case or punctuation, or inside a longer sentence) is sent back to be reworded, and ends `unverified` if it keeps it. Text from a document, a file name or a typed value is never shown this way.  Every source is written inline as `[ref]` (one token, no spaces); when the reply names its sources only beside the text, the server appends them to it, so an `answered` answer always shows them. Replace each `[ref]` with a chip from `citations`; never show the raw token to the person. At most 3000 characters |
| `citations` | The sources the answer relies on, in the order first cited, each from this question's lookups. `ref` is the token used in `answer`; `kind` is `document`, `line`, `request`, `calculation`, `methodology`, `engagement` or `category`; `label` is a short phrase to show. A recalculation item's label says which item it is (`Needs input: …`, `Quality check: …`, `Waiting for review: …`, `Left out of the totals: …`), and no two of one lookup are alike. A company-wide line says its fuel (`Natural gas, Company-wide`). Where it applies: `document_id`, `page` (a PDF or image), `sheet` and `cell` (a workbook), `line_key`, `request_id` |
| `draft_request` | `null`, or one draft. **Not saved and not sent.** `title` (at most 300 characters), `body` (at most 2000), `type` (one of `missing_document`, `replace_document`, `missing_data`, `clarify`, `confirm_or_restate`; an unknown type becomes `clarify`), `category` (a Requests-tree node key of this engagement, or `null`), `recipients` (only the engagement's real Setup client contacts; never an address the model made up), `client_contacts` (their ids). To raise it, open the new-request form prefilled and let the person edit it, then `POST …/requests` with a new `id` (the client makes it), `type`, `whatIsNeeded` = `body`, `source: { origin: "requests_tab", itemLabel: title }`, `category`, `client_contacts` (see [requests.md](requests.md)). Sending is the person's own action |
| `tools_used` | The lookups that ran (for the panel's "Read the documents, Read the totals" line). Names are stable but not for display |

**Refs** (what `[ref]` can be). `doc:<document_id>` (a document), `doc:<document_id>#p<page>` (a page of it), `doc:<document_id>#<sheet>!<cell>` (a workbook cell; spaces in the sheet name are written `_`, the real name is in `citations[].sheet`), `line:<line_key>` (a calculation or evidence line), `req:<request id>` (a request), `calc:<…>` (a recalculation figure, open item or quality check: `calc:scope1`, `calc:scope2_location`, `calc:scope2_market`, `calc:<comparison key>` such as `calc:scope1_total`, `calc:excluded:<n>`, `calc:input:<key>`, `calc:review:<document_id>:<record>`, `calc:check:<id>`), `meth:<field id>` (a Methodology suggestion), `eng:setup`, `cat:<key>`. Open the document at `page`, the line in the Evidence tree, the request in the Requests tab, the figure on Verification, the field on Methodology.

**What the server verifies, and what it does not.** Only refs and numbers are verified. Wording is not: a claim in words can be wrong or steered by text in a document, so the panel presents the answer as Sustentra's AI's reading with its sources to open, not as a finding. A number is checked only as present somewhere in the lookups (a year or a page number can satisfy it), not tied to the claim, and a single digit inside a name (CO2, CH4, Q3) is not checked. Any number of 3 or more digits, or with a `.` or `,`, is checked even right after letters or a dot (`USD98765`, `approx.98765`), after Unicode look-alike digits are normalised and invisible characters (zero-width, soft hyphen, combining marks, variation selectors, Hangul fillers, private use) are removed; a digit with an invisible character right next to it is not accepted (the answer is retried, then `unverified`); scientific notation (1e5) is one value. Scale suffixes and words (16k, 3M, 2 bn, "sixteen thousand") are out of scope: they are not checked, so the panel must not treat a figure written that way as verified. Draft bodies have web addresses removed. The server guarantees: every `[ref]` in an answer is one that a lookup of that question returned; an `answered` answer has at least one; every number stated in the answer or draft appears in what the lookups returned (the screen's rounding, or one rounding of the unrounded number, is allowed; a sum, difference or share only when the server worked it out; anything the assistant works out itself is not). An answer that fails is sent back to the model twice, then replaced by `unverified`.

**General questions** (`status: general`) are answered by a **separate model call** that is sent fixed instructions and the person's current question, and nothing else: no engagement data, names, files, lookup results, earlier turns or tools. The call that reads the engagement may only signal that a question is general; none of its text is shown. Before the separate call the server checks that the question is about greenhouse-gas accounting and does not refer to this engagement (our, this, the client, the bills, totals, how much, a year or month, whether something is complete or higher, a client, facility, contact, supplier or excluded-site name, a whole file name); otherwise it is answered from the engagement's data as usual. The answer (at most 900 characters) may state a well-established figure of the standards (a GWP time horizon, a number of categories, a materiality percentage) but no quantity of fuel, energy or emissions, no emission factor or other decimal, no link and no model or company name. The call uses the same AI switch, monthly limit and usage ledger as the others. If it fails, declines or its answer is refused, the question ends `unverified`. The panel shows no "check the linked sources" line under a general answer.

**Figures are checked against their source.** A number with a unit must be a figure a lookup returned in that unit. A measured figure must come from a ref cited in its sentence, and the words around it (reported or recalculated, location- or market-based, Scope 1 or 2) must fit that figure. When the sentence names a listed site, a gas, a category, a fuel, a scope or a basis, the figure's source must be for that same thing (a source that does not say is refused). The company's reported figure must be called reported, and "the company's Scope 1" means the reported one. Fuels are every fuel of the factor sources and the words for them (diesel, fuel oil, gasoline, propane and so on); a month named with a figure must be in that bill's service period. Above, below, over- and under-reported, too high, too low, more, fell short, agrees and within or exceeds tolerance (also "neither … is within") are checked against the cited comparison or worked difference; a worked share is its first figure in its second, so the words after "of" must fit the second, and and a sentence giving a share must name what it is a share of ("of Scope 1", the category, the line), unless that is Scope 1 and 2 together, the only share that may be said to be of all emissions; it names every fuel, site and gas of that whole, and the whole's own site comes after "of" (or "its", when the subject is that site); a fuel word must fit the cited line better than it fits any other fuel's line on the engagement; a comparison of two other things in words, and any change over time (went up, increased, last year), is refused. Numbers written as words, "thousand", "million", "k", "half of", "twice" are refused. These are pattern checks: a claim made without a figure or one of those words is not checked.

**States.** When an answer or a draft says a document or value is accepted, waiting for review, partly accepted, withdrawn, set aside or a possible duplicate, the server reads the engagement's records and refuses the answer when they say otherwise (or cannot be read). A figure that is not nothing is never stated as 0: lookups keep enough digits, and "0" passes only when a lookup holds 0.

**Sums, differences and shares** are worked out by the server, never by the model: it names two or more figures a lookup of the same question returned (typed numbers are refused, except the quantity of a unit conversion; a value of a one-record document may be named without its record number), and the result (worked from the unrounded figures, then rounded as on screen) is a `calculation` citation (`calc:worked:<n>`). Every figure has an identity (what it measures, location or market, reported or recalculated, and which part of the inventory or which record it holds), and a figure without one is never combined. A **sum** is refused when figures overlap (the same figure twice, a total with one of its parts, one bill twice), measure different things, mix location with market or reported with recalculated, or differ in unit, when one of them comes from a summary document or company workbook, when any value in them is left out of the totals (not filed to a line, excluded, set aside), when the quality check flags two of the records as duplicates or has an open overlap check on them, or when a Scope 2 figure whose basis is not said (a line's reported figure) meets a location- or market-based one. A **share** is also refused when the base is zero or negative or the first figure is not inside the second, and it is worked out only of one looked-up line, category or scope total, or of Scope 1 and 2 together (never of records or a sum of lines). A difference's comparing words must be the right way round, and a period named for a sum of bills must be the one their dates cover. A **difference** may compare reported with recalculated or location with market, never both at once; between location and market, the answer names both. When an input is really incomplete (a source that total names as open, never a switched-off category; or a value not accepted), the server adds `Not complete: <what is missing>.` to the answer; file names are not repeated there.

**Always read first:** the Methodology exclusions (the three exclusion items, as accepted or waiting for Accept) are read for every question before the model is asked. It is not listed in `tools_used`. A reply that says the data does not have something those exclusions name (in any case of letters) never goes out: it is sent back, and ends `unverified` if it comes again. Sent back once: an answer that uses words a reviewer cannot (`lookup`, `truncated`, `evidence tree`, `JSON`).

**Figures and dates:** the lookups round as the screens do (CO2e in whole tonnes, a gas to one decimal, two significant figures under 0.1, a percentage to one decimal) ties away from zero, and write dates MM/DD/YY, so an answer states what a screen shows. A time of day is left out (its date depends on the reader's time zone). A figure may be stated as shown, or rounded once from the unrounded value; a rounded figure is not rounded again and gains no decimals.

**What needs attention:** Ask's own list, worked out from the screens' reads (the Dashboard shows no such list, and an answer that says it does is not given), in this order: documents that cannot be read (by name), Setup, the reporting period, documents that need a type or facility (by name), values to review, requests not sent, reported totals not entered, results not examined, requests waiting on the client. The coverage rows the Dashboard hides are not listed.

**The recalculation** returns every comparison and every calculation line, open items grouped by kind with counts, and the first rows of the other lists with their totals and how the assistant reads the rest. On a very large engagement the lines are shortened and then paged, with the total.

**Documents, quantities and company totals:** the documents list gives each document's accept state (`accepted`, `partly accepted`, `not accepted`, `no values read`) and its quantities as printed: per facility and unit (and fuel or refrigerant), records of one document added up, accepted apart from not counted, as the recalculation page counts them (a record is accepted only when the page counts it; records flagged against each other as a duplicate or overlap are listed one by one, never added), and the totals a company statement or workbook states. The recalculation carries those stated totals beside the computed ones. Document names are not cut short; past 40,000 characters the quantities are left out and the reply says to narrow the query. A number with more than four decimals is rounded as a screen quantity before the model sees it. `calculate` also **converts** a looked-up figure, or a quantity typed in the question, into another unit of the same kind (never across volume and energy). A typed quantity must stand in the question with that same unit; the answer must repeat the quantity and its unit and may not call it the company's, a bill's or a site's. The conversion's citation label names the two units and, for a looked-up figure, the file.

**What it can read** (all read-only, the same code the screens use, so a person sees nothing here they could not see there): the engagement and Setup (facilities, client contacts, assurance settings), the documents list, the values read from one document (value, unit, review state, page or cell), the evidence tree (documents by line, unassigned and set aside), one line's schedule (coverage by month, values with document and page, who decided), the recalculation (reported against recalculated, scope totals, open items, awaiting review, excluded, quality checks), the requests, the Methodology suggestions and why, and the request categories. It reads at most a bounded amount per lookup and says when a list was cut.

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

A question takes several seconds (up to seven model calls, at most 150 seconds overall: then `504 ask_timeout`; a model call that had started is still recorded and still holds the person's one in-flight slot until it ends, so an immediate retry may get `429 ask_busy`). Show a working state; do not retry on a timer. There is no streaming. **Throttle** (per person, per server process): one question in flight (`429 ask_busy`) and at most 20 a minute (`429 ask_rate_limited`), both with `Retry-After`.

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
