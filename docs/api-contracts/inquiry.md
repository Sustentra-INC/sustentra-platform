# Inquiry

The documents an auditor asks the client for once at the start, and then tracks (sheet "Requests", Inquiry). `[merging]`

- The routes here are the audit team's: a client gets `404`. The client's side is [below](#the-clients-side).
- **An email leaves only when a person presses Send and `REQUEST_EMAIL_FALLBACK_ENABLED` is on** (off by default). Nothing else here sends anything.
- Coverage (what arrived, what is missing) is worked out on every read and never stored. It uses the dates **as read**, accepted or not. It feeds no total: emissions count accepted values only.
- Read: org admin, assigned member, provider admin. Change: org admin and assigned member. Another org or engagement: `404`. Archived engagement: reads work, changes answer `409 engagement_archived`.

## Routes (under `/v1/engagements/{engagement_id}/inquiry`)

| Route | Body | Answers |
|---|---|---|
| `GET` | | the page below |
| `POST /sync` | | the page, plus `draftsMade`, `draftsRemoved` |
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

`notDone`: lines not yet Done, drafts included (the Inquiry count). `toCome`: sent lines not Done. `inRequests`: sent lines with a `requestId`. `toCheck`: sent lines not Done with a file whose dates could not be read.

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

Setting on: `{"sent": true, "result": "queued", "note": null}`; the email leaves after the answer and the line's `emailResult` then reads `sent` or `failed`. It is the `request_message` email with the line's `message`, subject "Your audit team has sent you a request". A contact with portal access gets a portal link; one without gets no link and Reply-To the sender. A contact whose access was removed gets no email (`not_sent`). Each counts as one message in the hourly limit shared with request emails (`429 too_many_emails`). A contact with portal access also gets an in-app notification (`inquiry_sent`), setting on or off.

## The due-date hand-over

`POST /sync` (call it when an auditor opens Inquiry). The reader process also runs the same function every hour, and once when it starts, on deployments where the reader is active (`S1_STORE` Postgres). For each sent line whose `due` date **has ended** (in the westernmost US time zone, UTC-11: a line due 5 January counts from 11:00 UTC on 6 January; engagements have no time zone of their own) and that has a gap, one draft request `ASK-INQ-<line id>` is made, once: type `missing_document`, title `<document>, <missing>`, "Please send the <document> for <facility>, <missing>.", `source.origin: "inquiry"`, `source.inquiryLineId`, the line's contact in `client_contacts`, no assignee, raised in the name of whoever sent the line. It sends and emails nothing.

- A Done line gets no draft. An unsent draft **nobody has edited** is taken back when the documents arrive (kept, in no list; `requestId` reads null), comes back if they stop covering the line, and its text follows what is still missing. An edited draft is left alone.
- Mark complete takes back an unsent draft nobody has edited; an edited one stays in Requests.
- A sent request is not changed by the hand-over.

## The client's side

`GET /v1/portal/engagements/{engagement_id}/inquiry` (client only): the sent lines **addressed to the contact this client signs in as**.

```json
{"items": [{"id": "6d1b…", "title": "Electricity bills, Alder Mill", "period": "Jan to Dec 2025", "due": "2026-01-15",
            "message": "Please send the Electricity bills for Alder Mill.",
            "files": [{"name": "Alder power March.pdf", "uploadedAt": "2026-01-09T09:49:00.000Z"}]}]}
```

`message` is the line's message as it was sent (a sent line's message cannot be edited), shown only to the contact it was sent to. `files` are the ones this client uploaded on the line, named as the client named them. `period`, `due`, `message` may be null. What is missing or complete is not told to the client. Nothing else of a line is returned.

Upload: `POST /v1/portal/engagements/{engagement_id}/uploads` with the form field `inquiry_line_id` (see [client-portal.md](client-portal.md)). A draft, removed, unknown or someone else's line: `404 line_not_found`, and nothing is stored. The files are filed in "Uploaded by client" as always, nothing is accepted by itself, and they count as received on that line. When the line's request has been sent, a client reply "Uploaded by client: <file names>" is added to its thread, which moves it to Review (the files stay documents; `received` on the line holds their ids). Another contact never sees that line, or any file on another contact's reply (`404 file_not_found`); the audit team sees both.

## What counts as received

`received[].fileName` is the client's own file name for a file uploaded on a line, else the stored name (spaces become `_`; the original of other uploads is not kept).

Same category (`categoryKey`: one fuel, or a whole category) and facility (`Company-wide` takes any; see below). Withdrawn, duplicate and replaced documents do not count. A month covered only in part is still missing. A file in "Uploaded by client" counts where the system would file it.

**When a Company-wide line is Done by itself:** only with exactly one facility in Setup, and only when bills placed at that facility cover the whole period. A bill naming no site counts its months (they are not listed as missing) but never makes the line Done. A bill naming a site that is not in Setup covers nothing. This is a line with a period; a line with none is Done when a document arrives.

A record with its site, dates or quantity rejected or waiting for evidence covers no month of any line (the file still shows in `received`).

**With more than one facility (or no facility list) a Company-wide line is never Done by itself.** Months are worked out for each facility that has sent something for the category, in `missingByFacility` (`[{facility, missing, missingMonths}]`, only those with a gap); `missing` and `missingMonths` are those months together. Files in which no facility could be told are a group of their own: while no file names a facility, `missing` is the months those files do not cover (the whole period while nothing has arrived); once some do, only the named facilities' gaps are listed. When nothing is missing the line stays `sent`: only Mark complete finishes it.

**Two facilities with the same name:** a line naming it cannot say which one it means, so once a bill of either arrives it is never Done by itself, and months are worked out per facility id.

A line marked complete stays Done when its files are later withdrawn; `received` is then empty and `coversPeriod` false.

Unmark complete keeps who had marked the line and who took the mark off (`completion_history`, not returned).

Nothing is matched automatically for the `Boundary` category, for a line with no facility or no category, or for a document that is on no line and in no category's Unassigned folder.

**A file the client uploaded on a line is that line's**, whatever it is matched to (also elsewhere by its own category). On a line with no period it makes the line Done (also a Company-wide one). On a line with a period its dates count, unless it was read as another category or another facility than the line's: then it is received and covers no month.

## Suggest

Fixed rules, no AI: one line per calculation line (two that would ask for the same category and facility give one). Names: `Gas bills`, `Electricity bills`, `Refrigerant service log`, `Fuel card statements`; any other is left empty. It only adds: a line a person edited or removed is left as it is.

## Errors (`{"detail": "<code>"}`)

| Status | Codes |
|---|---|
| 404 | `engagement_not_found`, `line_not_found`, `not_found` (a client) |
| 409 | `already_sent`, `line_changed`, `line_done`, `not_sent`, `not_completed`, `nothing_received`, `engagement_archived` |
| 422 | `document_required`, `message_required`, `contact_required`, `contact_email_required`, `contact_not_found`, `invalid_due`, `invalid_categoryKey`, `invalid_<field>`, `<field>_too_long`, `unknown_field`, `invalid_body`, `too_many_lines` (500) |

Each change writes one activity row (activity-log.md, "Inquiry and requests"). The hand-over's draft is Sustentra's AI's row, not the sender's.
