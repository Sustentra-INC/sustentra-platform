# AI-T1: Sustentra's AI vs the rule extractors

`backend/scripts/ai_t1_run.py` runs Aman's test 1. Every keyed document is read twice, in process (no server,
no database):

- by the rule extractors (the production pipeline with AI off and Textract off);
- by the production whole-document AI read in parts (`AiExtraction.assist(independent=True)`: the same parts,
  overlap, prompts, model, multi-record fill and spend guard as production). The AI is asked for every field and is
  shown no extractor value. The document type and, on a multi-record file, the records still come from the extractor.

Both readings are scored against the answer keys by the accuracy harness's scorer (`backend/tools/accuracy`), so key
parsing, field mapping, normalisation and tolerances are the same for both.

## Run it

Dry run (rules only: no key, no network, no cost):

    .venv/bin/python backend/scripts/ai_t1_run.py --dry-run \
      --set STG ~/Downloads/STG_GHG_Test_Set ~/Downloads/STG_answer_key.csv \
      --set NPL ~/Downloads/NPL_Test_Documents ~/Downloads/NPL_Answer_Key.csv \
      --set LHF ~/Downloads/LHF_Demo_Set_v2 ~/Downloads/LHF_Answer_Key.csv

Real AI run: the same command without `--dry-run`, with a budget (`--max-usd`, default 15). If `ANTHROPIC_API_KEY`
is not set, the script asks for it at a hidden prompt (`getpass`). The key stays in that process only: it is never
written, logged, echoed or put in the environment (a prompted key goes to the client through the run's settings). Before the first call the
script prints the cap, the price basis and the worst case of one call. With no terminal and no `ANTHROPIC_API_KEY` the run refuses to start (it does not read the key from piped input). Never put the key on a command line.

Options:

| option | what it does |
|---|---|
| `--set NAME DOCS_DIR KEY_CSV` | a test set (repeatable). Documents and keys are read in place and never copied |
| `--out DIR` | results folder (default `~/.cache/sustentra-ai-t1/<timestamp>`). Must be outside the repo |
| `--dry-run` | rule extractors only |
| `--max-usd N` | the AI stops before the run's cost could pass N. Production's spend guard is set to N less one worst-case call, and a wrapper refuses any call that could still cross N. The worst case of a call is a declined attempt plus a full reply at the dearest rate among the model and its refusal-fallback models, times the retries; a call that times out, drops the connection or comes back unpriced is counted at that worst case. A call the service refuses before any work is counted at 0: a 400, 401, 403, 404, 413 or 422, or a 429 or other 4xx on the first attempt (the SDK's retry count is 0). A 429 that follows a retry stays at the worst case, because the earlier attempt may have timed out after billed work. A cap that is not above one worst-case call is refused up front, with the smallest cap that works (one worst-case call rounded up to the cent, plus a cent). A rejected key (401) stops the run at once: the summary and CSVs are written for what was read, the rest is marked "Read in part" and left out of every comparison (so both readers cover the same documents), `summary.md` opens with a sentence naming how many were not read, and the exit code is 2. The run ends with two separate lines: "counted against the cap" and "priced cost of replies received". A document the budget stops is listed as "Read in part" |
| `--save-replies DIR` | also save the AI's replies, so the run can be scored again for free. Replies quote document text, so keep DIR private and outside the repo |
| `--replay DIR` | answer from saved replies: no key, no network, no cost |

The model is the app's configured default (`AI_MODEL`); the tool's output never names it. AI suggestions
are switched on for this process only. The short inline deadline is lifted so a whole document is read.

## Output

- `summary.md`: tables per set, per document type, per field family and per document, plus cost (tokens and USD from
  the adapter's own cost accounting), Read-in-part documents, unmapped key labels and unmapped AI fields.
- `fields.csv`: one row per key cell with set, document, type, family, label, expected value, the rules' value and
  status, the AI's value and status, and the bucket. Values are cut to 60 characters; no document text is written.
- `documents.csv`: the same counts and the cost per document.

Buckets per key cell:

| bucket | meaning |
|---|---|
| agree | both gave a value and it is the same (both right, or the same wrong value) |
| disagree | both gave a value and they differ |
| ai_only / rule_only | only that reader gave a value (the tables also show how many were right) |
| both_missed | neither gave a value |
| not_targeted / unmapped / unscored | not a scored cell: no extractor field, a key label with no mapping, or not a reading |

agree % = agree / (agree + disagree). Precision = match / (match + wrong); recall = match / (match + wrong + missed).
Document recognition and non-evidence rejection come from the extractor in both readings, so they count for the rules
and are not compared.

## Known limits

- Textract (OCR) is off, as in the accuracy harness. A scan or photo halts with `ocr_required` and neither reader sees
  its text, so its cells count as misses for both.
- On a multi-record file the AI fills the extractor's records and cannot make a new one. Production does not ask the
  AI for a record's placement fields (facility, address, dates).
