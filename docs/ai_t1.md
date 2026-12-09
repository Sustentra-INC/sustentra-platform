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
| `--provider {anthropic,bedrock}` | who serves the AI. `anthropic` (default) is the app's configured model; `bedrock` is the Amazon Bedrock Converse API for other models |
| `--model ID` | the model id. Required with `--provider bedrock`. With `anthropic` it replaces `AI_MODEL` (the model must have a price) |
| `--region REGION` | `--provider bedrock`, and the Textract region with `--ocr`. Default: `AI_BEDROCK_REGION`, else `AWS_REGION` / `AWS_DEFAULT_REGION` |
| `--ocr` | read scans and photos through Textract, as the app does with `TEXTRACT_ENABLED` on. Default off (they halt `ocr_required` and count as misses for both readers) |
| `--max-ocr-usd N` | Textract budget, default 2. A page that could pass it is not sent; that document is listed under Read in part |
| `--ocr-cache DIR` | OCR output per page sent to Textract (a photo is one file; a scanned PDF is one rendered page each), default `~/.cache/sustentra-ai-t1-ocr`. A rerun pays nothing for a page already read. Private (0700/0600) and never inside the repo: the files quote document text |
| `--price-input USD` / `--price-output USD` | `--provider bedrock` only: dollars per million tokens, for a model that has no price in `pricing.py`. Without one the run refuses to start |

By default the model is the app's configured one (`AI_MODEL`) on the Anthropic API. `--provider bedrock` compares other
models (see "Comparing Bedrock models" below). AI suggestions are switched on for this process only. The short inline deadline is lifted so a whole document is read.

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

## Comparing Bedrock models

`--provider bedrock` sends the same whole-document read (same parts, prompts, multi-record fill and spend guard) to a
non-Anthropic model through the Amazon Bedrock Converse API (`backend/app/adapters/llm/bedrock_converse.py`). It is a
test tool option: production and staging keep using the Anthropic API, and `AI_PROVIDER=bedrock_converse` is never a
default anywhere. It signs with the standard AWS credential chain (`AWS_PROFILE`, `aws sso login`, environment or a role);
the tool never asks for, reads or prints an AWS key, and there is no key prompt.

**Before the first run, in the AWS console:** Bedrock, in the region you will run in, then Model access (or the model's
page): enable the model and accept its terms. A run on a model that is not enabled stops with "the model is not enabled for
this account and region". Our account blocks Anthropic models on Bedrock, so this path is for other vendors.

Run one command per model (add the three `--set` lines of the first example to each; `--max-usd` caps the spend as usual):

    # xAI Grok 4.6, US geographic profile (Standard tier $2.20 in / $6.60 out per million tokens)
    .venv/bin/python backend/scripts/ai_t1_run.py --provider bedrock --model us.xai.grok-4.6 --region us-east-1 \
      --max-usd 15 --save-replies ~/ai-t1-replies --set STG ... --set NPL ... --set LHF ...

    # xAI Grok 4.6, global profile ($2.00 / $6.00)
    .venv/bin/python backend/scripts/ai_t1_run.py --provider bedrock --model global.xai.grok-4.6 --region us-east-1 --max-usd 15 --set ...

    # DeepSeek V3.2, in-Region ($0.62 / $1.85 in US East, Ohio, US West Oregon)
    .venv/bin/python backend/scripts/ai_t1_run.py --provider bedrock --model deepseek.v3.2 --region us-east-1 --max-usd 15 --set ...

Another model (for example Grok 4.7 or 4.3, or DeepSeek in another region) is refused until it has a price. Either add it
to `CONVERSE_PRICES` in `backend/app/adapters/llm/pricing.py` with its source, or give it for this run:
`--price-input 2.5 --price-output 7.5`. Take the model id and price from the model's page in the Bedrock documentation
("Models at a glance"), not from memory. Grok 4.6 and DeepSeek V3.2 prices in `pricing.py` were read on 2026-12-08 from
the Grok 4.6 model card and aws.amazon.com/bedrock/pricing.

How the call is made: one tool whose input schema is the output model's schema, forced with `toolChoice`. If the model
refuses tool use, the run switches for that model to JSON in text, checks it against the schema, and retries once with the
list of fields that were wrong (never the document text) before it counts the part as unreadable. Text is the only content
the read sends today; an image or PDF block for a model that cannot take it fails the call with a typed error, so the
document is listed under Read in part (never silently dropped). Prices count Standard tier; cache reads are priced from the
model card, and a cache write is priced as input. Bedrock bills at its own rates: the cost is an estimate.

Keeping runs per model apart:

- The summary opens with the provider and the model (and region) of the run, for example `provider: Amazon Bedrock (Converse
  API). model: us.xai.grok-4.6. region: us-east-1.` This is an internal tool, so naming the model here is fine; the app's
  customer-facing text still never names a vendor or model.
- The default results folder is `~/.cache/sustentra-ai-t1/<timestamp>-bedrock-<model>`. With `--out` pick a folder per model.
- Saved replies are keyed by a hash that includes the model id, so two models can share one `--save-replies` folder without
  mixing, and `--replay DIR --provider bedrock --model ID` reads only that model's replies (a model with no saved reply
  for a request is a miss and the run says "re-record"). One folder per model is still tidier.

`summary.md` names the provider and model of the run (and `fields.csv` and the console say the same). It is an internal
file: never paste it, or a table from it, into client material. The summary also counts how each call got its structured
reply (`tool`, or `json_text` after the model refused forced tool use, plus repairs), so a model that ran in JSON mode is
visible. Explicit `--price-input/--price-output` are refused for a model that already has a price in `pricing.py`, and must
be finite numbers above 0. Limitation: a listed price is the one for the regions named in `pricing.py` (DeepSeek: US East,
US West); another region bills differently and is not checked. `AI_PROVIDER=bedrock_converse` is refused in the staging and
prod environments.

**Data:** test only on the fictional sets (STG, NPL, LHF). A model must be added to the DPA sub-processor list, and
approved, before any customer document reaches it. This option is not wired into the app's upload or read path.

## Reading scans with OCR

    .venv/bin/python backend/scripts/ai_t1_run.py --ocr --region us-east-1 --max-ocr-usd 2 --max-usd 15 \
      --set STG ... --set NPL ... --set LHF ...

`--ocr` runs the production path: the same `ParserService` with OCR on and the same `AwsTextractParser` (one
synchronous `AnalyzeDocument` call per page, feature types `FORMS,TABLES`, $0.065 a page by `textract_usage.py`, from
https://aws.amazon.com/textract/pricing/ checked 2026-11-26). The pipeline is parsed once per document, so the rules and
Sustentra's AI read the same OCR text. The tool uses the standard AWS credential chain (no key is asked for); a fully cached
rerun needs no credentials.

In AWS, the identity needs `textract:AnalyzeDocument` in the region (the adapter calls AnalyzeDocument; it does not use
`DetectDocumentText`). Textract is a regional service with no model access page to enable.

The spend cap is separate from `--max-usd`: at $0.065 a page the default $2 reads 30 pages. A page that could pass it is
refused before the call and its document appears under Read in part, as does a document whose OCR call failed (no
credentials, access denied, a throttle). The summary opens its mode line with `OCR: on` or `OCR: off`, with the pages read by
Textract and their cost, the pages served from the cache, failed pages and pages refused by the cap; the console prints the
same at the end, apart from the AI cost. The Textract client makes one attempt per page (no retries), so a page is billed at most once; a timeout or dropped connection is counted as one page against the cap, an error AWS answered as 0. A cache file that is not valid JSON is deleted and the page is read again under the cap. `--replay --ocr` still calls Textract for a page that is not cached (it is only the AI that is replayed). The summary shows an `OCR:` line only on an `--ocr` run. With OCR on, documents that were scans no longer halt, so scores for the same sets
change: compare an OCR run only with another OCR run.
