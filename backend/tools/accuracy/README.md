# Accuracy harness

Scores the real extraction pipeline against the answer keys, per field family.

    python -m backend.tools.accuracy                  # STG, NPL, LHF found in ~/Downloads; rule readers only
    python -m backend.tools.accuracy --set NAME DOCS_DIR KEY_CSV --out DIR
    python -m backend.tools.accuracy --ai-record DIR  # real Claude (needs credentials); replies saved in DIR
    python -m backend.tools.accuracy --ai-replay DIR  # recorded replies, no network; a missing reply fails the run
    python -m backend.tools.accuracy --ai-independent --ai-record DIR   # the AI reads alone; scored against the extractor
    python -m backend.tools.accuracy --sort-misses       # also sort the misses on multi-record files (counts only)
    python -m backend.tools.accuracy --write-baseline backend/tests/data/accuracy-baseline.json

**Sorting misses** (`--sort-misses`, `misses.py`). Each `missed` cell on a file read into two or more records is
sorted by a deterministic search of the parser's text (numbers as numbers, dates as days, ids and names without
punctuation; no AI): `not_printed` (not in the text or the file name), `printed_missed` (on the record's own rows,
as `ai_record_fill.record_rows` defines them) or `elsewhere` (a header, another record or page, a summary row, the
file name). It also counts the record-level fields on those files, how many are empty and how many Sustentra's AI
filled. Counts only: the JSON gets `miss_sort` and `record_fields` per set.

**Data rules.** Documents, keys, reports and recorded replies stay outside the repository (the tool refuses
paths inside it). The only thing it writes into the repo is the baseline: aggregate counts per field family,
no values, file names or company names.

## Independent AI read (`--ai-independent`, `independent.py`)

Needs `--ai-record DIR` (real AI, replies saved) or `--ai-replay DIR`; it refuses to run without one. Each keyed document is
read by the rule extractor (AI off) and by the production whole-document read in parts
(`AiExtraction.assist(independent=True)`: same parts, overlap, prompts, models, spend guard), asked for **every** field,
shown no extractor value, starting from empty candidates. Both readings go through the same scorer, normalisation and
tolerances. Writes `independent_scores.json` (counts, plus the document and field ids of each disagreement) and
`independent_report.md` (counts and rates only) to `--out`.

Run it without ever putting the key on a command line (paste it at the hidden prompt):

    read -rs ANTHROPIC_API_KEY && export ANTHROPIC_API_KEY
    python -m backend.tools.accuracy --ai-independent --ai-record ~/sustentra-ai-replies --out ~/sustentra-ai-independent
    unset ANTHROPIC_API_KEY

With no key set, `--ai-record` stops at once and says so (it never prints or reads the key).

Honest labelling: the report says "AI values given the extractor's document type and records (record splitting and row
selection come from the extractor)", the JSON carries `ai_mode: "independent_values_extractor_structure"`, and every
family is also split into single-record and multi-record documents (`families_by_document_structure`). Agreement uses
the scorer's comparison (numbers as numbers, dates as days, names normalised). Calls with no price are counted: the
markdown then says "cost incomplete: N calls unpriced" and the USD is a lower bound. A document the spend limit stopped
before its first call is listed as Read in part.

Per set and family: extractor and AI precision/recall; **agree** (both gave a value and it agrees: both right, or the same
wrong value); **AI only right**; **extractor only right**; **both wrong** (neither matched the key; `both_missed` of them
gave no value); **disagreements**. Also `unmapped_ai_fields`, cost (tokens, USD, wall time, parts) per document and set,
the documents that ended "Read in part", and edge counters. Replayed wall time is what was recorded.

What is still the extractor's: the document type and its target fields, and, on a file read into several records, the
records and their rows (the AI cannot make a record), plus the dates and ids used only to find which record a key cell is
about (never a scored value). Production does not ask a record's placement fields (facility, address, dates), so the AI's
recall on those is structurally low on multi-record files. The harness ledger keeps the run's total, so
`AI_MONTHLY_CAP_USD` stops the read as in production (that document is listed as Read in part).

Edge counters: measurable are `ai_conflict` values, values dropped by reason, and parts with a table-overlap page. Not
measurable (production does not expose them): values read twice and de-duplicated, a record split across a part boundary,
a facility or period missing in later parts (the independent header carries only type and file name). Reason per value:
reported as "not returned" while the reading schema has no reason field.

## Outcomes

| outcome | meaning |
|---|---|
| match | the extractor gave the key's value (`exact` = no tolerance needed) |
| wrong | the extractor gave a different value; **silent** if it carried no warning flag and confidence >= 0.50 |
| missed | the extractor has the field but gave no value, or never made that record |
| not_targeted | the extractor has no field for it yet (meter reads, demand, amounts, converted quantities...) |
| unscored | not a reading: notes, platform actions, reporting/recalculation rows, non-evidence documents, unmapped labels, ambiguous records, files not in the folder |

A value the key does not cover is **unscored, never wrong** (counted under `extracted_values_with_no_key_cell`).
Precision = match / (match + wrong); recall = match / (match + wrong + missed).

Comparison: numbers as printed must be equal (commas, currency and unit text ignored); a value that went
through a unit conversion, and every total, may differ by 0.1% relative. Dates must be the same day. Ids ignore
case, spacing and punctuation; names also ignore accents. Informational flags (`unit_converted`, ...) do not
count as a warning (see `model.INFORMATIONAL_FLAGS`).

## Mapping table

`mapping.py` is the table (key field name -> family -> extractor field). Selectors in labels
(`[Apr 2031] ...`, `January ...`, `run 03/05/2031 ...`, `[VEH-9 Jan-31] ...`) and the key's `page_or_row` column
("row 3", "p1 row 2") pick the record of a multi-record document; where the key gives a record's service period,
that period finds the record. Families: supplier, account, meter, statement_date, period_start, period_end,
activity_quantity, activity_unit (scored with the quantity), activity_total (sums), distance, fuel_type,
vehicle_type, model_year, refrigerant_type, refrigerant_recovered, technician, equipment_id, equipment_capacity,
service_address, facility (placement), document_recognition, non_evidence_rejected.

Known artefact: a fleet-card statement has transaction dates and no service period, so the key's statement
period is `not_targeted` for it and a transaction date is never compared to a period start.

Placement: the facility is scored from the name the extractor read. A name that is not the key's facility is
wrong only when no address was read; with an address it is unscored (needs the engagement's facility book).

## Not in v1

Reporting-set scoring (recalculated emissions, LHF reported totals), reporting-year placement of 2024 rows and
duplicates, and the CI gate (PR 2). `--ai-record` has not been run against live Claude in this PR; the record/
replay wrapper is covered by unit tests with a fake client.

## AI-first vs the rule reader (`ai_first_compare.py`)

Scores, on one folder and an answer key in the AI-first key format (columns `file, record_index, document_type,
service_period_start, service_period_end, activity_quantity, unit, facility_or_service_address, account_number,
meter_number, notes`; `ALT ACCEPTED:` and `HOLD:` in notes), today's rule reader and the AI-first path side by side:
correct % and found % per field and per document, holds as their own category (correct hold, wrong read, missed hold,
unneeded hold), silent wrong values, and the AI cost. It prints the plan (documents, parts, estimated tokens and USD,
the hard cap) before any call, and makes no AI call without `--allow-paid-calls`:

    python -m backend.tools.accuracy.ai_first_compare DOCS_DIR KEY_CSV --out DIR                       # free, rules only
    python -m backend.tools.accuracy.ai_first_compare DOCS_DIR KEY_CSV --out DIR --max-usd 10 --allow-paid-calls \
        --save-replies REPLIES_DIR                                                                     # paid
    python -m backend.tools.accuracy.ai_first_compare DOCS_DIR KEY_CSV --out DIR --replay REPLIES_DIR  # free re-run
