# Halvorsen FY2025 test set

A fictional client, "Halvorsen Cold Storage Inc.": three sites (Fresno DC, Reno Plant, Boise Depot), one reporting year
(2025-01-01 to 2025-12-31), 36 files (text and scanned PDFs, xlsx, csv, docx, eml, jpg). Every document is marked
"SAMPLE - FICTIONAL". Nothing here is real data. The set is about 290 KB.

Some files are plain; some are traps on purpose (the `EDGE_` files): an exact duplicate, a bill from November 2024, a
bill with no service period, a typo between the usage and the total, a bill that crosses the year end, a 3-bill PDF, a
fuel card statement that repeats the fleet log, a work order that repeats a log row, an e-mail whose data is an
attachment, and a photo that needs OCR.

## What reads it

`backend/tests/db/test_halvorsen_e2e.py` builds the engagement through the real app on Postgres
(`backend/tests/db/_halvorsen_world.py`), uploads the files, runs the real rule readers (no AI key, AI switched off,
no Textract), presses "Accept all" on each document, and checks the END RESULT against `answer_key.json`: per file the
type, the record count, each record's quantity, unit (the system's own: therms to MMBtu, kWh to MWh) and service
period, and the facility it is placed on; then the totals per facility line for FY2025 (duplicate once, Nov 2024 out,
no-period bill held out, year-end bill pro-rated to its 14 of 31 days in FY2025). It runs with the normal backend tests
(`backend/tests/db/`, one shard of the CI `backend-tests` job) and needs the test database like the other DB tests.

Run it alone:

    pytest backend/tests/db/test_halvorsen_e2e.py -q -rxX

`-rxX` lists the known defects that are still marked and any that now pass.

## Known defects: `xfail(strict=True)`

A test for a defect that is not fixed yet is marked `xfail(strict=True, reason="B6: ...")`. When the fix lands the test
passes, strict makes that a failure, and whoever lands the fix deletes the mark (search the reason id, for example
`B6`). Never loosen an expectation to make a test pass: fix the reading, or, if the answer key is wrong, change the
key as below. Two marks are deliberately not strict: where the product has not decided a policy (an overlap between two
documents; pro-rating a bill that crosses the year end) either answer keeps CI green.

## The rule

Any change to reading, placement, counting or the recalculation must keep this test green. If a number here moves, find
out why: either the change is wrong, or the answer key is (then say so in the PR and change the key). Do not edit the
expectations in the test file to match whatever the code now produces.

## Updating the answer key

`answer_key.json` is a verbatim copy of the two sheets ("Answer Key", "Detail") of the answer key workbook. The
workbook itself is NOT in the repository and must never be uploaded to the app (it is the answer). To change the key:

    python backend/tests/fixtures/halvorsen_fy2025/build_answer_key.py /path/to/ANSWER_KEY.xlsx

then run the test and review the diff of `answer_key.json`. How the rows turn into expectations (units, which bills are
left out of a total, the documented year-end policy) is in `test_halvorsen_e2e.py`: change it there, with a comment, if a
policy changes. To add or change a document, put it in `documents/`, add its row to the workbook, rebuild the key.

## Setup the test gives the engagement

Company "Halvorsen Cold Storage Inc."; facilities "Halvorsen Fresno DC" (4410 E Harlan Ave, Fresno, CA; CAMX; meter
OVP-E1066284), "Halvorsen Reno Plant" (900 Sierra Gate Rd, Reno, NV; NWPP), "Halvorsen Boise Depot" (72 Ridgeview Ln,
Boise, ID; NWPP); two vehicle groups (diesel trucks, gasoline trucks) so that mobile fuel is counted.

## What the key says that the test does not check

The site square footage and hours in the memo (the memo is reference data: the test checks it adds no record), the
dollar totals of the bills, and which facility each truck belongs to (mobile fuel is counted by fuel and vehicle
group, not by facility). The photo receipt needs OCR (Textract): the test asserts it is reported as needing OCR.
