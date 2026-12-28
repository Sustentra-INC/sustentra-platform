# Staging test plan

A hand test of `https://staging.sustentra.com` before a release to production. It walks
one engagement from sign-in to the Excel workpaper. Run it after every cutover or release
candidate, and record the date, the build (`/api/health` → `version`) and the result in the
release issue.

- **Sample files:** the ones listed below. They are all in the repository, so every tester
  uses the same files.
- **Mark each step** pass, fail (with what you saw), or blocked.

## Sample files

Paths are from the repository root.

| Sample | File |
|---|---|
| Text PDF bill (natural gas) | `s1-test-suite/stationary_combustion/documents/SC-01_lakeshore_gas_single_meter_therms.pdf` |
| Second text PDF (fleet fuel card) | `s1-test-suite/mobile_combustion/documents/MF-01_northline_fleet_card_statement.pdf` |
| Word bill (natural gas) | `s1-test-suite/raw_documents/docx/EV-NG-2023-001.docx` |
| CSV log (diesel deliveries) | `parser_reliability_test_set/raw_documents/csv/CSV-DIESEL-001.csv` |
| Excel log (monthly natural gas use) | `parser_reliability_test_set/raw_documents/excel/XLSX-NG-001.xlsx` |
| Photo of a bill (electricity) | `backend/tests/services/data/textract_regression/electric_bill_photo.png` |
| PDF with no text layer (scan) | `s1-test-suite/stationary_combustion/documents/SC-08_scanned_bill_no_text_layer.pdf` |

The SC and MF PDFs can be rebuilt if they go missing:
`python scripts/generate_stationary_combustion_samples.py` (SC-01, SC-08) and
`python scripts/generate_mobile_combustion_samples.py` (MF-01).

Files that can't be read aren't kept in the repository. Make them from the repository root
before step 3 (macOS):

```bash
mkdir -p /tmp/qa
zip -j /tmp/qa/qa_archive.zip parser_reliability_test_set/raw_documents/csv/CSV-DIESEL-001.csv
cp s1-test-suite/raw_documents/docx/EV-NG-2023-001.docx /tmp/qa/old-bill.doc
cp parser_reliability_test_set/raw_documents/excel/XLSX-NG-001.xlsx /tmp/qa/legacy.xls
sips -s format gif backend/tests/services/data/textract_regression/electric_bill_photo.png --out /tmp/qa/bill-photo.gif
sips -s format heic backend/tests/services/data/textract_regression/electric_bill_photo.png --out /tmp/qa/bill-photo.heic
```

## 0. Before you start

1. `https://staging.sustentra.com/api/health` shows `"status":"ok"` and the commit you expect.
2. On the staging host, `grep S1_STORE /opt/sustentra/.env` shows `postgres+jsonl`, after
   the cutover (`docs/s1_store_cutover.md`).
3. `grep S1_PROCESSING /opt/sustentra/.env` shows `queued`, `inline`, or nothing (which is
   `inline`); the steps below say where they differ. With `dc` as defined in
   `docs/s1_reader_runbook.md`, `dc ps reader` shows `(healthy)` and
   `dc logs reader | grep reader_started` has a line with `"s1_store": "postgres+jsonl"`.

## 1. Sign in and session

1. Open `/org/<slug>`. You are sent to that organization's sign-in page.
2. Wrong password → a generic error that doesn't say whether the email exists.
3. Right password → the code step. A wrong code is refused; the right code signs you in.
4. Browser Back after signing in doesn't return to the code step.
5. Reload any page: you stay signed in. Sign out: protected pages send you back to sign-in.

## 2. Setup

1. Create an engagement: client, reporting period, regulation, methodology, data scope,
   assurance level, materiality.
2. Reload: everything you entered is still there.
3. Upload the company's facility list (a workbook or CSV with site names and addresses), or its GHG workbook with a
   facility list tab. On Methodology review, the
   Organizational boundary box shows that list; a facility the workbook marks out of scope is under the exclusions item
   instead, with the reason the workbook gives. Each row shows the facility's name, grid
   region and share; its address, account and meter numbers are kept but not shown.
   Add a note under the table and upload it again: the box says "1 row in Sites.xlsx could
   not be read: ..." with its text, and no facility is excluded until the file is fixed.
   Give two sites the same name in different cities: both are listed, each with its address in the name.
4. Accept the consolidation approach, set each facility's grid region, and accept the list.
   Reload: the list is still there. Change a grid region that was set, rename a facility and use "Add a facility":
   each is saved and the box asks for Accept again. Refresh the page by its link: the box still opens.
5. Open the same engagement in a second tab, change a share in the first, then one in the second without reloading: the
   second tab says its facility changes were not saved and shows the first tab's list.

## 3. Upload

1. Upload the text PDF bill: it appears with a reading status (with S1_PROCESSING=queued: the
   upload finishes at once and the row says Reading… until the values appear, without a
   reload), then values.
2. Upload several at once: the second text PDF, the Word bill, the CSV log, the Excel log,
   the photo of a bill and the PDF with no text layer.
3. Drop the five files from `/tmp/qa/` (`.zip`, `.gif`, `.heic`, `.doc`, `.xls`) on the
   upload dialog; the file picker only offers files that can be read. No crash. Each file is
   refused before upload and marked "Not uploaded", with a message that names it, for
   example "old-bill.doc can't be read here." Nothing new appears in Evidence (PR #160).
4. Upload the same file twice: it is flagged as a duplicate.

## 4. Evidence

1. Each document sits under its facility and type, with the right count.
2. Change a document's type or facility: it is read again, and the change sticks after a reload.
3. Add a note and reload: the note is kept.
4. Open a document: the preview loads. Download: the file is identical to the one uploaded.

## 5. Document review

A document opens in a panel over the tree. One with a record (fuel, mobile, electricity, contractual
instruments):

- Click a field: its source is circled on the document. Click a highlight: its field is selected.
- Select words on the document: the menu fills the number, the unit, a date or a reference.
- Accept: the stamp shows initials and the time, and the card turns green. Edit a field: the accept is gone.
- Empty a required field and Accept: it turns red and nothing is accepted.

A document without a record is reviewed value by value:

1. Each value shows its source, and the figure is highlighted on the document.
2. Accept a value: its state changes and the counts update.
3. Correct a value with a reason: the new value is used and the old one is kept.
4. Request a value (Request, then Add to requests): it shows up in Requests, and its card
   says "Request not sent" until the request is sent. Once you send it (step 6), the card
   says "Requested" (PR #159). Add to requests has no Raised by field.
5. Reload: every decision is kept.

### 5a. Claude routing (needs `AI_SUGGESTIONS_ENABLED=true` and the key)

1. Upload a document the rules cannot place (for example a refrigerant top-up log with an
   unusual title). Evidence shows its type with "Type suggested by Claude, please confirm"
   and the words Claude cited; Extraction review shows the same line in its header, and
   extraction ran.
2. Choose another type in the type control: the suggestion note goes away and the document
   is read again as that type.
3. Choose a type before reading (override): Claude is not called (no new `routing` row in
   `ai_usage`).
4. Double-check (the shadow). It is off until the Parameter Store String `/staging/s1_ai_routing_shadow`
   is `true` and staging is redeployed (a blank or unreadable value leaves it off). Then upload a normal
   fuel bill: its type is unchanged. If Sustentra's AI read another type, the Type cell shows a
   "Type to check" chip with the words "The rules chose X, but Sustentra's AI read the document as Y",
   the quote and its page, and the row counts under "Needs you". "Confirm this type" (or choosing a type)
   removes the chip and the count, and a reload or a new read keeps it removed. When the call fails, is
   slow (15 s, no retry) or the monthly cap is reached, the read finishes as without AI and the run only
   carries "The type was not double-checked by Sustentra's AI this time."
5. Switch AI off: the same documents read exactly as before, with no Claude lines.
6. Each call is one `ai_usage` row with feature `routing`; the Methodology review page's
   month spend includes it.

### 5b. Claude reading (needs `AI_SUGGESTIONS_ENABLED=true` and the key)

1. Upload a utility bill the rules read only partly (for example one with no account number
   label the rules know). In Extraction review the missing value has a card with "Suggested by
   Claude", the quoted line and its page; the page opens with the box on that line.
2. The card is "to review": it is not accepted for you. Recalculate before accepting: the value
   changes no number. Accept it: it is used.
3. A value the rules read and Claude read differently shows "Claude read a different value
   here" with Claude's value and quote; the rules' value is still the one on the card.
4. A long document (more than 5 pages) is read in windows: the run's warnings say how many
   windows were read and the cost; one above 50 pages says which pages were not read.
5. Each window is one `ai_usage` row with feature `extraction`. Inline mode reads at most 2
   windows. "Accept all" skips Claude's readings: the note says "n suggested by Claude need
   individual review". In a multi-record fuel log whose rows leave a field empty, Sustentra's AI
   fills only those empty fields, each on its own row's card as "Read by AI". A row's facility and
   dates are never filled, and the values the rules read are unchanged. With the monthly limit
   nearly reached, the run says "Read in part" and names the records not read.
6. Switch AI off and upload the same bill: the cards are exactly as before, with no Claude chips
   and no `ai_*` warnings.

## 6. Coverage & requests

1. Missing data points show up as "Inputs missing", with a Request button.
2. Create a request, edit it, send it: it gets a request number and the state "Requested".
   Each row says who took its latest step and when, for example "Sent by <your name> · <time>".
3. Resolve one request; withdraw another with a reason.
4. Reload: states and numbers are kept.
5. Edit the text of a sent request from a second tab: you see "Request N was already sent, so
   its text can't change. Withdraw it and add a new request instead." and the row shows its real
   state.

## 7. Verification results

1. Scope 1 and Scope 2 totals appear, recalculated from the accepted values.
2. Enter a reported value: the difference and "% of materiality" update.
3. Open a line: the calculation steps and the factors with their sources are shown.

### 7a. Calculation panels (stationary, mobile, electricity)

1. Click a row in a box (Natural gas, a mobile fuel, Electricity): its lines open in the panel on the
   right, and add up to the panel's Recomputed. There is no list of lines at the bottom of the page.
2. Open a line: Step 1 to 3 and Results are tabs. Step 3 lists one row per gas.
3. Change the GWP set above Step 3 to AR6: it saves, the page reloads, and only GWP-dependent
   numbers change.
4. "Edit company figures": enter the company's annual activity (for example 650,000 therms) and
   total. A non-number answers in words. After saving, the Company side fills in.
5. On a mobile or electricity line, click a record's period in Step 1, then "Open in Supporting documents":
   the document opens over the panel, and Escape closes the document only. Click a factor: its source shows.
6. Record an examination and add a note on a line. Reload: both are still there.

## 8. Output

1. Export the Excel workpaper. It opens. The roll-up shows mass per gas and CO₂e per
   category, with a "Counted as 0" column. The totals match Verification results.

## 8a. Methodology review

1. Open Methodology review in the left navigation. Fields are grouped under the headings the
   server gives; each shows "Not set" and "Pending" until you act.
2. With AI suggestions off, the button "Read the client's reports with Claude" is disabled and
   the page says why in a sentence (for example that an administrator turns it on).
3. With them on and a report document uploaded, press the button. It names what Claude will read
   and says suggestions need review; confirm. A summary shows N suggested, M dropped with the
   reasons, the documents read and the cost.
4. A suggested field shows "Suggested by Claude", the quote, and the document name. Click the
   name: the document opens in Extraction review.
5. Accept one suggestion, Edit another (enum fields offer only the allowed values), Reject a third
   with a reason (it is required). Each field then shows its status, who decided and when.
6. Revert a decided field: it returns to Pending. Accept and Reject appear only on pending fields.
7. Add an entity and a factor row; edit them; Remove row appears only on rows you added.
8. Open the activity log: your decisions are listed. Reload: everything is kept.
9. A reader (not a writer) cannot change anything: actions answer with a sentence, not an error page.


## 9. Evidence tree and data point review

Needs the evidence-tree API (feat/evidence-tree-api) deployed.

1. Open Evidence: Summary documents, Unassigned documents and Supporting evidence (Scope 1,
   Scope 2) show with document counts and % accepted. What you open stays open after a visit
   to a document or the data point review and back.
2. Choose a facility: only its documents remain, in every category. Switch to "By document
   type": today's table (set type, facility, notes) is still there.
3. Open a line's data point review icon: the accepted values and the line history show. The table has
   Period / Date, Activity quantity, Other values and Description (when a row has one), Source and
   Accepted by, earliest first. Click a value: its document opens in the panel at that value. Hover
   the clock: initials and the time. A long table scrolls with the page. Close the panel, then Back
   returns to the tree as you left it. Nothing on the page can be edited.
4. Document menu, "Move to…": move one document to another line. A move that touches a line asks
   "This changes the calculation for …". Reload: the move is kept; the Activity log lists it.
5. "+ New calculation line in <fuel>" and "+ New fuel": the line appears tagged "Added by a
   reviewer"; rename it, then delete it: its documents land in Unassigned supporting evidence.
   A Setup save afterwards does not remove the line.

## 10. Access between organizations

1. A second organization's user can't see this engagement: its URL answers "not found".
2. A provider admin can read it but can't upload or review.

## 11. Large PDFs in page chunks

Needs `S1_PROCESSING=queued`, the reader running, and Textract on for the scanned file. Page
chunking applies to PDFs over 20 pages; a PDF of 20 pages or fewer reads as before.

1. Upload a text PDF of 25 pages (a bill on page 1). Evidence shows "Reading…". It finishes
   with the same values as a one-page bill, each with its page number. Nothing says pages were missed.
2. Upload a scanned PDF of about 60 pages. It reads in chunks: while it does, the run
   (`GET /v1/processing-runs/{id}`) is `waiting_on_chunks` with `chunks.completed` growing
   toward `chunks.total` (6). The value found on a late page opens that page in the review, not page 1.
3. While a chunked read is going, restart the reader container. The read finishes anyway
   (chunks it held come back once their lease runs out, about two minutes).
4. Make Textract fail for the reader (for example remove its Textract permission for a few
   minutes) while a scanned PDF is read, then restore it. Each chunk is tried 3 times (30 s, then
   120 s apart). The run ends `completed` but its pipeline run is `partial` with a "pages_unread"
   warning naming the pages Textract could not read. `chunks.failed_pages` lists them (one page
   each for pages that failed OCR, the whole range for a chunk that failed outright), and Evidence
   shows "Partly read: Pages ... could not be read". The values from other pages are there to review.
5. Upload a PDF of more than 500 pages. It is not read: Evidence shows it as Blocked with the
   sentence "This document has N pages, more than the 500 we read in one document. Split it...".
6. A 10-page PDF and a Word file read exactly as before (no `chunks` key on their runs).

## 12. Uploading several files at once

Needs `S1_PROCESSING=queued` and the reader running.

1. In Upload, drop five files together: two small bills, a 25-page PDF, a scan, and a Word file. A table
   "Reading this batch" appears under the upload bars, one row per file, with the totals above it.
2. Rows go Waiting, then Reading, then Done. The 25-page PDF shows "n of m parts read" while it reads.
   The table refreshes about every 3 seconds, and stops (check the network tab) once every row is done,
   partly read or couldn't read.
3. A file that can't be read says why in a sentence under its name; a row with a read file shows its type and
   the number of records found. Click a read file's name: its extraction review opens.
4. Drop a single file: no batch table (it is uploaded as before). A file uploaded in a batch whose read was
   never asked for shows "Not started" with a sentence and a link; it does not keep the table polling.
5. With a second organization's batch id, `GET .../document-batches/{id}` as the first one answers 404, and an
   upload with that `batch_id` answers 404 and stores nothing.

## 13. After a redeploy

1. Redeploy the same build, or wait for the next one. Everything from steps 2–9 is still there.
