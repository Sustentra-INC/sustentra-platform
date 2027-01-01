# Inquiry

The documents an auditor asks the client for once at the start, and then tracks (sheet "Requests", Inquiry). `[merging]`

- Audit team only. A client gets `404` on every route here, and the portal returns none of this.
- **Send changes the state only. No email leaves in this version.**
- Coverage (what arrived, what is missing) is worked out on every read and never stored. It uses the dates **as read**, accepted or not. It feeds no total: emissions count accepted values only.
- Read: org admin, assigned member, provider admin. Change: org admin and assigned member. Another org or engagement: `404`. Archived engagement: reads work, changes answer `409 engagement_archived`.

## Routes (under `/v1/engagements/{engagement_id}/inquiry`)

| Route | Body | Answers |
|---|---|---|
| `GET` | | the page below |
| `POST /suggest` | | the page, plus `added` |
| `POST /lines` (201) | any of the editable fields, or `{}` for an empty draft | `{line}` |
| `PATCH /lines/{line_id}` | editable fields, optional `version`. Sent line: `due` only, until Done | `{line}` |
| `DELETE /lines/{line_id}` (204) | drafts only | |
| `POST /lines/{line_id}/send` | optional `{version}` | `{line, email}` |
| `POST /lines/{line_id}/complete` | | `{line}` |
| `POST /lines/{line_id}/uncomplete` | | `{line}` |

Editable fields: `document`, `category`, `categoryKey`, `facility`, `period`, `contactId`, `due` (`YYYY-MM-DD` or null), `message`.

## GET

```json
{
  "notDone": 2,
  "build": {"documents": 1, "contacts": 1, "lines": [ "a line, status draft" ]},
  "track": {
    "groups": [{"sentOn": "2026-01-08", "lines": [ "a line, status pending, sent or done (in that order)" ]}],
    "toCome": 1,
    "inRequests": 0,
    "toCheck": 0
  }
}
```

`notDone`: lines not yet Done, drafts included (the Inquiry count). `toCome`: sent lines not Done. `inRequests`: sent lines with a `requestId` (always 0 until the hand-over is built). `toCheck`: sent lines not Done with a file whose dates could not be read.

## A line

```json
{
  "id": "6d1b0c2e-2f1a-4d6e-9d55-0c4b7f2a9a10",
  "state": "sent",
  "status": "sent",
  "source": {"suggested": true, "addedBy": null},
  "document": "Electricity bills",
  "category": "Electricity",
  "categoryKey": "purchased_energy:electricity",
  "facility": "Alder Mill",
  "period": "Jan to Dec 2025",
  "periodStart": "2025-01-01",
  "periodEnd": "2025-12-31",
  "measure": "period",
  "to": {"id": "0f9a…", "name": "Marta Ibarra", "title": "Finance", "initials": "MI"},
  "due": "2026-01-15",
  "message": "Please send the Electricity bills for Alder Mill, Jan to Dec 2025.",
  "draftMessage": "Please send the Electricity bills for Alder Mill, Jan to Dec 2025.",
  "sentAt": "2026-01-08T10:12:00+00:00",
  "sentBy": "AR",
  "emailResult": "not_sent",
  "completed": null,
  "requestId": null,
  "version": 3,
  "received": [{"documentId": "DOC-1", "fileName": "Alder power Jan-Aug 2025.pdf", "arrivedAt": "2026-01-09T09:49:00+00:00", "start": "2025-01-01", "end": "2025-08-31", "noDates": false}],
  "coversPeriod": false,
  "missing": "Sep to Dec 2025",
  "missingMonths": ["2025-09", "2025-10", "2025-11", "2025-12"],
  "missingByFacility": [],
  "noDates": false
}
```

- `state`: `draft` | `sent`. `status`: `draft` | `sent` | `pending` (a file's dates could not be read) | `done`.
- `draftMessage` is the grey text; `message` is what a person typed or took. Send needs `message`.
- A draft has empty `received` and null `missing`.
- `measure`: `period` (a period) | `single_date` (refrigerant records: only Mark complete finishes it) | `none` (no period).
- `period` is free text. Read: `Jan to Dec 2025`, `Q1 to Q4 2025`, `Aug 2025`, `2025`, `2025-01-15 to 2025-02-14`, `FY 2025` (the reporting period, when it ends in 2025). Anything else gives null `periodStart` / `periodEnd`, and only Mark complete finishes the line.

## Send

```json
{"line": { "…": "…" }, "email": {"sent": false, "result": "not_sent", "note": "No email was sent."}}
```

## What counts as received

Same category (`categoryKey`: one fuel, or a whole category) and facility (`Company-wide` takes any; see below). Withdrawn, duplicate and replaced documents do not count. A month covered only in part is still missing. A file in "Uploaded by client" counts where the system would file it.

**A Company-wide line, when the engagement has more than one facility (or no facility list), is never Done by itself.** Months are worked out for each facility that has sent something for the category, in `missingByFacility` (`[{facility, missing, missingMonths}]`, only those with a gap); `missing` and `missingMonths` are those months together (the whole period while no facility has sent anything). When every facility that has sent is complete, `missing` is null and the line stays `sent`: only Mark complete finishes it. With exactly one facility it works like any other line.

Unmark complete keeps who had marked the line and who took the mark off (`completion_history`, not returned).

Nothing is matched automatically for the `Boundary` category, for a line with no facility or no category, or for a document that is on no line and in no category's Unassigned folder. Mark complete needs at least one received document, so such a line cannot be finished yet.

## Suggest

Fixed rules, no AI: one line per calculation line (two that would ask for the same category and facility give one). Names: `Gas bills`, `Electricity bills`, `Refrigerant service log`, `Fuel card statements`; any other is left empty. It only adds: a line a person edited or removed is left as it is.

## Errors (`{"detail": "<code>"}`)

| Status | Codes |
|---|---|
| 404 | `engagement_not_found`, `line_not_found`, `not_found` (a client) |
| 409 | `already_sent`, `line_changed`, `line_done`, `not_sent`, `not_completed`, `nothing_received`, `engagement_archived` |
| 422 | `document_required`, `message_required`, `contact_required`, `contact_email_required`, `contact_not_found`, `invalid_due`, `invalid_categoryKey`, `invalid_<field>`, `<field>_too_long`, `unknown_field`, `invalid_body`, `too_many_lines` (500) |
