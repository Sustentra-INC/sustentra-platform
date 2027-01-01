# Key features

Draft. Thanishque confirms this list with the team.

Every feature a user must not lose, one line each, with the test that guards it. CI runs
`frontend/scripts/check-key-features.mjs` on every PR that touches `frontend/**`: it fails if a listed
test file or test name is missing, or if a listed test fails. A line that ends "no test yet" prints a
warning and does not fail.

Line format (the script reads it, so keep it exact):

    - Feature — `frontend/path/to/file.test.tsx` › "exact test name"
    - Feature — no test yet

Sources: sections 2 to 4, 9 and 11 of the 6 Dec feature-loss report, and the screens on staging
`fc5f4915`. Removing a line needs the same sign-off as removing the feature (MASTER.md, rule 1).

## Document panel (Document review)

- Opens over the tree as a panel; Escape closes it and the focus goes back to the row — `frontend/features/s1/tests/documentPanel.test.tsx` › "takes the focus, is not modal, closes on Escape and gives the focus back to the row"
- The record in the sheet's fields, then Reference information — `frontend/features/s1/tests/documentPanel.test.tsx` › "shows the sheet's fields: Level 2 with no label on screen, period, quantity and unit, then reference information"
- One Accept for the document, stamped with initials and the time; Undo accept — `frontend/features/s1/tests/documentPanel.test.tsx` › "accepts with one click: the stamp has initials and the time, and Undo accept takes it back"
- A required field left empty stops Accept and turns red — `frontend/features/s1/tests/documentPanel.test.tsx` › "does not accept with a required field empty: it turns red and takes the focus"
- An edit takes the accept back and saves by itself — `frontend/features/s1/tests/documentPanel.test.tsx` › "an edit un-accepts at once and saves by itself, keeping what was typed"
- Undo and redo — `frontend/features/s1/tests/documentPanel.test.tsx` › "undoes and redoes, from the buttons and the keyboard; typing on is one step"
- Add a value, a description, reference information — `frontend/features/s1/tests/documentPanel.test.tsx` › "adds a description and reference information of the reviewer's own"
- A failed save keeps the text and can be tried again — `frontend/features/s1/tests/documentPanel.test.tsx` › "a failed save says so, keeps the text, and Retry saves it"
- Two people changed the same field: the reviewer chooses — `frontend/features/s1/tests/documentPanel.test.tsx` › "both changed the same field: the reviewer chooses, and theirs is one Undo away"
- A field circles where it was read; a highlight goes to its field — `frontend/features/s1/tests/documentPanel.test.tsx` › "a field circles where it was read, number and unit both; a highlight goes to its field"
- What Sustentra's AI read differently, under the field, until the field holds it — `frontend/features/s1/tests/documentPanel.test.tsx` › "says what the other reader read, until the box holds it"
- A suggested value, an estimated reading and a warning, under the field — `frontend/features/s1/tests/documentPanel.test.tsx` › "marks what the AI suggested, an estimated reading and a warning, while the box holds what was read"
- A warning with no field, and the suggested type, at the top of the Record box — `frontend/features/s1/tests/documentPanel.test.tsx` › "puts a warning with no field at the top of the Record box, named, and nothing for a value taken out of the record"
- A bill with two quantities: choose the one that counts — `frontend/features/s1/tests/documentPanel.test.tsx` › "asks which of two printed quantities counts, and saves the choice"
- Select words or draw a box in the document to fill a field — `frontend/features/s1/tests/documentPanel.test.tsx` › "a box drawn on a scan offers Record and Reference information, and links the place"
- A document with several records: the others are reviewed one by one — `frontend/features/s1/tests/documentPanel.test.tsx` › "the record is the first one's, as the server says; the others are reviewed one by one, and named"
- Accept stops when a colleague's change came in, shows it, and is pressed again — `frontend/features/s1/tests/documentPanel.test.tsx` › "Accept stops when saving first took in a colleague's change: it shows, and Accept is pressed again"
- Leaving with something typed asks first, from the side menu, another document, another engagement and Sign out — `frontend/features/s1/tests/documentPanelApp.test.tsx` › "the side menu asks first; Go back stays with the text, Close without saving leaves"
- A correction being typed in the value by value review asks too — `frontend/features/s1/tests/documentPanel.test.tsx` › "closing with a correction typed asks; Go back keeps it, Close without saving closes"
- A session that ends says the last change wasn't saved — `frontend/features/s1/tests/documentPanelApp.test.tsx` › "says the last change wasn't saved, and keeps nothing of it"
- A correction that fails after its document was left is said, with the document's name — `frontend/features/s1/tests/documentPanelApp.test.tsx` › "a correction is said to be lost, by its document's name"
- An Undo accept that fails after its document was left is said — `frontend/features/s1/tests/documentPanelApp.test.tsx` › "an Undo accept is said"
- A save that got no answer is never said to have failed — `frontend/features/s1/tests/documentPanelApp.test.tsx` › "with no answer, nothing is said to have failed: a correction, an Accept and the last save"
- A session that ends before a save is answered says it may not have been saved — `frontend/features/s1/tests/documentPanelApp.test.tsx` › "a session that ends before a save is answered says it may not have been saved"
- A field that blocks the save is named — `frontend/features/s1/tests/documentPanel.test.tsx` › "a credit read from the document saves, and a field that blocks the save is named"
- Why the quantity of several records is empty — `frontend/features/s1/tests/documentPanel.test.tsx` › "says why the quantity of several records is empty, until it is filled in"
- The selection menu stays on the screen — `frontend/features/s1/tests/documentRecordForm.test.ts` › "stays on the screen: it flips, and scrolls when it is taller than the room"
- A document split between Block 1 and a line opens with the record on the line only — `frontend/features/s1/tests/documentPanelApp.test.tsx` › "opens with its record; one that is in Block 1 whole does not"

## Value by value review and the page view

- Yellow highlights on the page, coloured by review state, the selected one ringed — `frontend/features/s1/tests/highlightStates.test.tsx` › "are drawn by review state, the selected one ringed, with no separate amber box"
- Click a box on the page to pick its value — `frontend/features/s1/tests/pageMarks.test.tsx` › "draws a box for every value on the page and picks the one clicked"
- Zoom the document page, 100% to 250% — `frontend/features/s1/tests/pageMarks.test.tsx` › "draws the page wider on Zoom in, up to 250%, and back on Zoom out"
- A file with no page to draw says so and offers the download, never a drawn stand-in — `frontend/features/s1/tests/pageMarks.test.tsx` › "says the file has no page view and offers the download, with no drawn stand-in page"
- Jump to source: opens the page and outlines the quote — `frontend/features/s1/tests/backendPageViewOpenAt.test.tsx` › "opens at that page and outlines every box of the selected quote"
- Highlight in an Excel cell, on its sheet — `frontend/features/s1/tests/documentContent.test.tsx` › "marks a workbook value in its cell, on its sheet"
- Highlight in a CSV file — `frontend/features/s1/tests/documentContent.test.tsx` › "finds a CSV value's cell in its row by the value's text"
- Word and email in their original layout, in a sandboxed frame with no script — `frontend/features/s1/tests/renderedDocument.test.tsx` › "shows the html only in an iframe that runs no script, never in the page"
- Highlight in a Word file — `frontend/features/s1/tests/documentContent.test.tsx` › "marks a Word value's words in its line and picks every value read there"
- Add a value by hand: highlight a figure on the page, or type it — `frontend/features/s1/tests/addedByHand.test.tsx` › "saves the box drawn as fractions of the page image"
- Accept a single value — no test yet
- Correct a value — `frontend/features/s1/tests/reviewReject.test.tsx` › "can be corrected after it was rejected"
- Correct asks for a reason when the value has a reading, and shows the server's 422 under the box — `frontend/features/s1/tests/feBackupA.test.tsx` › "shows the server's 422 under the box and keeps what was typed"
- Reject a value with a reason — `frontend/features/s1/tests/reviewReject.test.tsx` › "asks why, saves the reason, and shows the value as rejected and not used"
- A card for a key value that was not found (enter the value) — `frontend/features/s1/tests/reviewValueAdapter.test.ts` › "gives the reviewer a card for a key value that was not found, and none for others"
- Add to requests from a value — `frontend/features/s1/tests/requestScreensFixtureParity.test.tsx` › "draws the Add to requests window for a workspace document as it always has"
- Flags and Sustentra's AI notes on values, never pre-accepted — `frontend/features/s1/tests/aiValueNote.test.tsx` › "maps the three flags and never pre-accepts a suggested value"
- Who did it: Read by AI, Checked by system, a person — `frontend/features/s1/tests/provenanceLabels.test.tsx` › "reads Read by AI, Checked by system, and a person's action with their name"
- Accept all names a value Sustentra's AI read differently and counts it as needing a look — `frontend/features/s1/tests/feBackupA.test.tsx` › "counts ai_disagrees among the values that need a look, and names what the AI read"
- Accept all on a document — `frontend/features/s1/tests/acceptAll.test.tsx` › "counts from the preview, lists its fields, sends one POST with that count, and records each accept"
- Keyboard ↑/↓ through the values — `frontend/features/s1/tests/keyboardNavigation.test.ts` › "moves down without passing the final row"
- Page filter chips — no test yet
- Document-only view for a summary document — `frontend/features/s1/tests/summaryBlockReview.test.tsx` › "opens document-only with the summary note, and offers no values to accept"
- A document still being read shows a loading state — `frontend/features/s1/tests/summaryDocumentViewer.test.tsx` › "a document still being read shows a loading state, not an empty page"
- Review links open the same document and value — `frontend/features/s1/tests/reviewDeepLink.test.tsx` › "opens a generated review URL on the same document and value"

## Supporting documents (Evidence) and Upload

- Tree with the three blocks, scopes, document counts and % accepted — `frontend/features/s1/tests/evidenceTree.test.tsx` › "shows the three blocks, the scopes, document counts and % accepted"
- Excluded documents group (withdrawn, duplicate, replaced) — `frontend/features/s1/tests/evidenceTree.test.tsx` › "shows the three blocks, the scopes, document counts and % accepted"
- Excluded documents always shows, with "None yet" when empty — `frontend/features/s1/tests/evidenceTree.test.tsx` › "shows Excluded documents with None yet when nothing is excluded"
- A document type the contract names shows by its name, never "Unmapped document type" — `frontend/features/s1/tests/copyCompliance.test.ts` › "names every document type the contract names, and prefers the server's name"
- "New fuel" is offered in every category except a locked one — `frontend/features/s1/tests/evidenceTree.test.tsx` › "offers no New fuel in a locked category, and still offers it in the others"
- Add to requests offers "replace document" first for a document dated before the engagement's own reporting period — `frontend/features/s1/tests/preselectRequestType.test.ts` › "offers replace document only when the document is dated before the engagement's reporting period"
- Open a document from the tree — `frontend/features/s1/tests/evidenceTree.test.tsx` › "opens a document from its row, for the line the row sits on"
- Move a document, asked first when it changes a calculation — `frontend/features/s1/tests/evidenceTree.test.tsx` › "asks before a move that changes a calculation, then saves it once"
- A moved document is read again with its line — `frontend/features/s1/tests/rereadOnMove.test.tsx` › "saves the move, then queues the read with the line's type, and shows Re-reading as <type>… until it ends"
- A new mobile calculation line is Company-wide, at a facility or at a typed name, never a vehicle group — `frontend/features/s1/tests/evidenceTree.test.tsx` › "offers Company-wide, the facilities and a typed name for a new mobile line, never vehicle groups"
- Move and New fuel dialogs — `frontend/features/s1/tests/evidenceTree.test.tsx` › "draws the Move and New fuel dialogs as it always has"
- Withdraw a document, only after confirming — `frontend/features/s1/tests/withdrawDialog.test.tsx` › "withdraws only after Withdraw is clicked in the window"
- Documents that arrived from requests are listed while values wait — `frontend/features/s1/tests/supportingArrivals.test.tsx` › "lists a document from a request while values wait, newest first"
- Supporting documents filters (page counts, facility) — no test yet
- Upload: the file picker offers only what can be read — `frontend/features/s1/tests/uploadDialog.test.tsx` › "lets the file picker offer only what can be read"
- Upload: the accepted extensions match the upload route — `frontend/features/s1/tests/uploadTypes.test.ts` › "accepts exactly the extensions the upload route accepts"
- Upload: a retry stores one document — `frontend/features/s1/tests/uploadResilience.test.tsx` › "sends the same upload id on a retry of the same file, so one document is stored"

## Data point review (line schedule)

- Accepted values in the sheet's columns — `frontend/features/s1/tests/acceptedValuesTable.test.tsx` › "has the sheet's columns; Other values and Description only when a row has one"
- Each value opens the document at that value — `frontend/features/s1/tests/acceptedValuesTable.test.tsx` › "each value opens the document at that value, and the file icon opens the file"
- Who accepted it, by initials, never an email — `frontend/features/s1/tests/acceptedValuesTable.test.tsx` › "says who accepted it on hover and to the keyboard: initials, never an email"
- An accepted value whose record still waits on a field is listed, "Not counted yet — waiting on <field>" — `frontend/features/s1/tests/evidenceTree.test.tsx` › "lists an accepted value whose record still waits on a field, as Not counted yet"
- A record with no accepted service period shows the red dot "No service period: check the bill's dates", on Data point review and Step 1 — `frontend/features/s1/tests/feBackupA.test.tsx` › "shows the words for a record with no accepted service period, and nothing otherwise"
- Opening a line's schedule from a link — `frontend/features/s1/tests/scheduleDeepLink.test.tsx` › "waits for the workspace, then shows the schedule, never Evidence"

## Methodology review

- A Methodology line is decided by Accept on its box, edited in place, and returned by Revert; there are no per-line Accept, Edit or Reject buttons — `frontend/features/s1/tests/methodologyCleanup.test.tsx` › "decides a line by box Accept, an in-place edit and Revert, with no per-line Accept, Edit or Reject buttons"
- An edited Methodology value shows the edited marker and waits for Accept (the marker reads "Edited by", not "Accepted by") — `frontend/features/s1/tests/methodologyCleanup.test.tsx` › "shows an edited value as waiting for Accept, with the edited marker"
- Accept on a box with an edited value calls the box's accept endpoint and the "edited" marker stays — `frontend/features/s1/tests/methodologyCleanup.test.tsx` › "Accept on an edited value calls the box's accept endpoint, and the reloaded value shows Accepted with the edited marker kept"
- An accepted Methodology box is in the done colour and offers "Undo accept"; an edit in it brings "Accept" back — `frontend/features/s1/tests/methodologyAcceptedBox.test.tsx` › "reads Undo accept after Accept, switches back on an edit, and again after the next Accept"
- All seven gas rows show — `frontend/features/s1/tests/methodologyBoxes.test.tsx` › "shows all seven gas rows, even when the documents say nothing about gases"
- Accept a whole box (the server's box route), with the skipped rows' reasons — `frontend/features/s1/tests/methodologyBoxes.test.tsx` › "accepts a box and shows why each waiting row was left, not that others were accepted before"
- Add a Methodology box to the requests — `frontend/features/s1/tests/backendMethodologyReview.test.tsx` › "opens the Add to requests window for the box and raises a methodology request on its request key"
- Boxes folded from their title — `frontend/features/s1/tests/backendMethodologyReview.test.tsx` › "sets each group in a box of its own and folds a box from its title"

## Verification

- Verification work entered before the saved work has loaded is kept and saved — `frontend/features/s1/tests/workpaperSyncLateLoad.test.tsx` › "is kept when the load lands, and is then saved: a late load never overwrites it"
- A failed Verification save is shown on Verification — `frontend/features/s1/tests/workpaperSyncLateLoad.test.tsx` › "is shown at the top of Verification"
- Values awaiting review on Verification: one summary line that folds open to one row per document, each opens its document — `frontend/features/s1/tests/recalculation.test.tsx` › "opens to one row per document: its name as a link, and a count (a multi-record file collapses to its records)"
- Resolve a possible duplicate or overlap on screen, with a reason — `frontend/features/s1/tests/qualityChecks.test.tsx` › "offers Not a duplicate and Separate meters, asks for a reason, and sends it"
- A resolved duplicate shows who, when and why, and can be reopened — `frontend/features/s1/tests/qualityChecks.test.tsx` › "shows who resolved it, when and why, and offers Reopen"
- Duplicate and overlap flags show on the records themselves — `frontend/features/s1/tests/qualityChecks.test.tsx` › "shows a record's own open flags with the server's sentence and the other document, and hides a resolved one"
- Findings show as one line: a label, the document names and Details for the full sentence — `frontend/features/s1/tests/qualityChecks.test.tsx` › "shows the label and the document names on one line, and the sentence only behind Details"
- More than five findings fold behind Show all N — `frontend/features/s1/tests/qualityChecks.test.tsx` › "folds more than five findings behind Show all N"
- Calculation panel for a line: header, lines and total — `frontend/features/s1/tests/calculationPanels.test.tsx` › "renders the stationary panel from the response: header, lines and total"
- A line laid out as Claire's steps, numbers as sent — `frontend/features/s1/tests/calculationPanels.test.tsx` › "lays a line out as Claire's steps, with the numbers as the response gives them"
- The GWP set accepted on Methodology review is shown in Step 3 of a stationary line — `frontend/features/s1/tests/calculationPanels.test.tsx` › "names the GWP set accepted on Methodology review in Step 3"
- Another GWP set can be picked for a stationary line, for every gas at once, in one click — `frontend/features/s1/tests/stationaryEditing.test.tsx` › "is picked for the line, every gas at once, in one click with no reason asked"
- Examine a line by opening its row; Accept records the examination as the signed-in person (no Record examination button) — `frontend/features/s1/tests/calculationPanels.test.tsx` › "opens a row and records the examination through Accept, with no Record examination button"
- Register a finding on a line, as Output and the Excel export list it — `frontend/features/s1/tests/liveResults.test.tsx` › "registers a finding on a line from its calculation card, as Output and the Excel export list them"
- Totals that count a category as 0 say so, from the server's flag — `frontend/features/s1/tests/feBackupA.test.tsx` › "carries the server's labels on the box and inventory totals, and only where the flag is true"
- Recalculation inputs list the values not reviewed yet — no test yet

## Sign-off and notes (Methodology review, Verification and other pages)

- Sign off with initials and time, cancel, sign again — `frontend/features/s1/tests/signOff.test.tsx` › "signs with initials and time, cancels after a confirm, and signs again"
- A stale sign-off says it needs review again — `frontend/features/s1/tests/signOff.test.tsx` › "says a stale sign-off needs review again, with why, and signs it again (cancel, then sign)"
- Add a note — `frontend/features/s1/tests/notes.test.tsx` › "adds a note with Cmd+Enter; the count comes from the summary; Escape closes and gives focus back"
- Edit and delete your own note — `frontend/features/s1/tests/notes.test.tsx` › "lets the author edit (edited, with earlier versions) and delete after confirming (a tombstone); others only read"

- Review sign-off on the Verification page, every box (biogenic too) and every calculation line — `frontend/features/s1/tests/signOff.test.tsx` › "sits on the page, every box (biogenic too) and every calculation line, and signing doesn't fold the box"
- Notes on each box of a calculation line's trace — `frontend/features/s1/tests/tracePanel.test.tsx` › "puts a note button on each box that has a notes key, on the key as given"
- The trace prints the server's display name and display unit — `frontend/features/s1/tests/tracePanel.test.tsx` › "prints the server's display name and display unit in place of the label and unit"

## Findings and conclusions (Output)

- Download the workpaper — `frontend/features/s1/tests/workpaperDownload.test.tsx` › "fetches with the session, saves under the server's file name, revokes the URL and refreshes the list at once"
- Download a saved copy — `frontend/features/s1/tests/workpaperDownload.test.tsx` › "downloads a saved copy the same way, with one download at a time"
- Document counts: fully reviewed, then awaiting review — `frontend/features/s1/tests/backendOutput.test.tsx` › "counts fully reviewed documents, then the ones with values awaiting review"
- Output names the emission factor sources the server lists — `frontend/features/s1/tests/backendOutput.test.tsx` › "names the emission factor sources the server lists, and 'Not set' when it lists none"

## Requests

- New request on the picked node — `frontend/features/s1/tests/newRequest.test.tsx` › "adds a not-yet-sent request with the picked node's key, and the tree lists it there"
- Attach a file to a new request — `frontend/features/s1/tests/newRequest.test.tsx` › "sends the attachment with the request (DA-2), in live and the demo alike; the page keeps no copy of it"
- Send all not-yet-sent requests, or one from its row — `frontend/features/s1/tests/requestScreensServer.test.tsx` › "sends every not-yet-sent request in the sub-tab from one button, and one from its row"
- Close a request — `frontend/features/s1/tests/requestScreensServer.test.tsx` › "closes from the dialog: Closed at once in the row and the thread, then the pop-up once the server agrees"
- Close a request with what answered it (link) and a note — `frontend/features/s1/tests/requestThreads.test.tsx` › "closes from the Close request dialog, sending what answered it and the note"
- Pick which not-yet-sent requests go out together — `frontend/features/s1/tests/requestScreensServer.test.tsx` › "sends only the ticked not-yet-sent requests together, and every one again once none is ticked"
- "Message copied" only when the copy worked — `frontend/features/s1/tests/requestScreensServer.test.tsx` › "says Message copied only when the copy worked"
- Reopen a closed request — `frontend/features/s1/tests/requestReopen.test.tsx` › "names who reopened it on the row"
- Notes on a request, also before it is sent — `frontend/features/s1/tests/requestNotes.test.tsx` › "takes a note on a request not yet sent, too"
- Reply files: Preview, Download, Save to, Replace — `frontend/features/s1/tests/replyFileActions.test.tsx` › "offers Preview, Download, Save to and Replace on a reply file, and not on the raised-on chip"
- Requests the page holds are listed when the tree can't be read — `frontend/features/s1/tests/requestsPage.test.tsx` › "says so and lists the requests the page holds, with their status and no folders"
- "N values waiting for review" on Requests, with Review now — `frontend/features/s1/tests/requestsPage.test.tsx` › "shows the count of values waiting for review, and Review now opens the review"
- Sidebar badge on Requests: how many await your review — `frontend/features/s1/tests/requestsPage.test.tsx` › "shows how many requests await review, and nothing at 0"
- A request row says the request, then its document, facility and period, each once; who raised it and when sit in Last activity — `frontend/features/s1/tests/requestsPage.test.tsx` › "names the document, facility and who raised it once each, and the status column is the chip alone"
- Requests filed on their node, with status and counts — `frontend/features/s1/tests/requestsPage.test.tsx` › "files each request on one node, with its status, counts and the strip's tabCounts"
- New Requests page (`SHOW_NEW_REQUESTS`, off): each request in the tab the server gives it — `frontend/features/s1/requests-page/__tests__/requestsPage.test.tsx` › "shows each request in the tab the server gives it, with the status word on the mark"
- New Requests page: typed text stays with its own request — `frontend/features/s1/requests-page/__tests__/requestsPage.test.tsx` › "keeps typed text with its own request when another is opened"
- New Requests page: closing needs a result and a reason — `frontend/features/s1/requests-page/__tests__/requestsPage.test.tsx` › "closes only with a complete answer and a reason, and shows no result of its own"
- New Requests page: Preview, Save to and Replace on a conversation file — `frontend/features/s1/requests-page/__tests__/requestsPage.test.tsx` › "saves a file to the folder picked"
- New Requests page: a chaser goes by the follow-up route, once an hour — `frontend/features/s1/requests-page/__tests__/requestsPage.test.tsx` › "sends a chaser by the follow-up route and says when it is too soon"
- New Requests page: search finds a file's name — `frontend/features/s1/requests-page/__tests__/requestsPage.test.tsx` › "finds a request by the name of a file, raised on it or in a conversation read"
- New Requests page: New request — `frontend/features/s1/requests-page/__tests__/requestsPage.test.tsx` › "adds a new request with its file and opens it under Review"
- New Requests page: send several drafts together — `frontend/features/s1/requests-page/__tests__/requestsPage.test.tsx` › "sends several drafts together, leaving out the one unticked"

## Dashboard

- Each section opens the page its figures come from — `frontend/features/s1/tests/dashboardReads.test.tsx` › "draws the sheet's sections from their reads, and each opens its page"
- A figure that is loading or failed is never shown as 0 — `frontend/features/s1/tests/dashboardReads.test.tsx` › "says a section couldn't load, never 0, and recovers with Try again"
- Requests by section and status, as the Requests page counts them — `frontend/features/s1/tests/dashboardAgreement.test.tsx` › "Requests: each row is the Requests page's own count, wherever a request is filed"
- "Blocking intake" card for documents that can't be read — `frontend/features/s1/tests/dashboardReads.test.tsx` › "draws the sheet's sections from their reads, and each opens its page"

## Activity log

- Events newest first, paged to the end — `frontend/features/s1/tests/activityDrawer.test.tsx` › "answers 50 events newest first, and pages with next_cursor to the end without repeating one"
- Filter by person — `frontend/features/s1/tests/activityDrawer.test.tsx` › "filters by person, and answers the contract's codes"
- Sign-offs tab — `frontend/features/s1/tests/activityDrawer.test.tsx` › "shows the Sign-offs tab, and it asks for the sign-off events"
- Export as CSV — `frontend/features/s1/tests/activityDrawer.test.tsx` › "exports the same events and filters as CSV, with formula cells made safe"

## Engagement setup

- Reporting period picker — `frontend/features/s1/tests/dateRangePicker.test.tsx` › "renders trigger with formatted dates and day count"
- Add team members from the directory — `frontend/features/s1/tests/teamMemberPicker.test.tsx` › "searches members by name or email, asks the server with q, and fills the row from the directory"
- Invite an unknown address to the team — `frontend/features/s1/tests/teamMemberPicker.test.tsx` › "offers an invite for an unknown address, sends it, then adds them to the team"
- Engagement team Login column — `frontend/features/s1/tests/setupSave.test.tsx` › "shows each team member's login, lets a typed member's login be corrected, and leaves a picked member's alone"
- Data scope offers only what is calculated (Scope 1 & 2) — `frontend/features/s1/tests/setupScreen.test.tsx` › "offers only Scope 1 & 2 as the data scope, and keeps showing a scope an engagement was saved with"
- In-scope data points — `frontend/features/s1/tests/inScopeDataPoints.test.tsx` › "shows the live list in Setup and reports an unticked data point"
- Read-only for Sustentra staff — `frontend/features/s1/tests/setupContract.test.tsx` › "is read-only for Sustentra staff: every field disabled, one line says so"
- A Setup save that changes nothing is not sent — `frontend/features/s1/tests/setupSaveReal.test.tsx` › "sends no save when nothing changed since the server's last answer, and saves a real change once"
- Setup says Saved only after a real save — `frontend/features/s1/tests/setupSaveReal.test.tsx` › "says Saving while a save is on its way, even when Save changes is clicked, and Saved at the server's time after"
- Save status per section, with Retry — `frontend/features/s1/tests/setupSave.test.tsx` › "shows the reason on the section that failed, with Retry, while the others say Saved"

## Across the app

- Switch engagement from the sidebar — `frontend/features/s1/tests/engagementSwitcher.test.tsx` › "lists the engagements from GET /engagements, marks the open one, and opens the picked one on its Dashboard"
- Account menu in the sidebar, with Sign out — `frontend/features/s1/tests/chromeUser.test.tsx` › "opens the Account menu from the sidebar's account card, and Sign out there signs out"
- A provider admin's refused change says why, not "Forbidden" — `frontend/features/s1/tests/s1Backend.test.ts` › "says provider admins can view but not change, instead of Forbidden"
- ?view=verification opens Verification — `frontend/features/s1/tests/viewHistory.test.tsx` › "opens Verification from ?view=verification, as from ?view=results"
- Search (⌘K) — `frontend/features/s1/tests/topbarSearch.test.tsx` › "toggles with ⌘K and Ctrl+K, clears the query, and closes on Escape"
- Coverage checks stay behind one switch (SHOW_COVERAGE), off for now — `frontend/features/s1/tests/coverageHidden.test.tsx` › "ships with coverage hidden"

## Lost since 29 Nov, to bring back (report section 2; not on screen now)

These are listed so they are not forgotten. Each gets a test when it is brought back.

- Raise follow-up next to Reopen, if Claire wants both (section 2, row 6) — no test yet
- Type the reporting period (section 2, row 7) — no test yet
- Ask Sustentra on a real engagement: plain-text answer, a chip for each cited source — `frontend/features/s1/tests/askSustentra.test.tsx` › "is plain text with a chip for each cited ref, and no raw token, markup or Markdown"
- Choose which of a bill's two quantities counts, with a switch — `frontend/features/s1/tests/twoQuantities.test.tsx` › "shows both with a switch, and a switch is an edit of quantity_basis"
