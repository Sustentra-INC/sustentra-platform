# AI agreement check (a second reading of each document)

For Debo. **`[merging: PR 3 of the AI agreement work]`: do not rely on any key below until the PR is merged, deployed, and the setting is turned on in that environment.** No route is new, no migration. Every key here is **additive and appears only while the check is on** (`AI_AGREEMENT_CHECK_ENABLED`, default off, not turned on in the staging or production config files by this PR). With it off, every route, payload and number is exactly what it was: nothing new is returned and nothing needs wiring.

Text shown to people says "Sustentra's AI". Never show a vendor or a model name (none of the keys below carries one).

## What it is

After the rules (and the usual AI read) have read a document, Sustentra's AI reads the whole document a second time, **independently** (it is not told what the rules read), and each value the **rules** read gets a state:

| `ai_check` state | Meaning | Show |
|---|---|---|
| `agree` | Both readings read the same value. | A quiet chip, "Rules and Sustentra's AI agree". Neutral or green, **not a warning**. It is a label, not an acceptance: it lifts nothing in Accept all. |
| `disagree` | Sustentra's AI read another value. It carries that value, and the value gets the existing flag `ai_disagrees` and `ai_alternative`. | What you already show for `ai_disagrees` ("Sustentra's AI read another value", with `ai_alternative`). A person decides it one by one. |
| `ai_silent` | Sustentra's AI gave nothing for this value, or something that does not read as the field's type (a date with no year, a masked number such as `****4410`). | Nothing, or a muted "Not read by Sustentra's AI" in the details. **Never amber, never a problem.** About a third of values are silent, and about half of every fleet-log row. |
| `not_checked` | The second reading did not cover this value (see `reason`). | Nothing. |

The rules stay the source of every value. The check never changes a rule value, a unit, a record, a record key or a candidate id. **Flags move no number.** The only way it affects what counts is through the `ai_disagrees` hold that Accept all already applies (a person accepts or edits that value one by one).

**A check that stops or fails never makes a document "partly read" and never blocks Accept all, export or sign-off.** It adds no warning. A value it could not check is simply `not_checked`.

## Where it appears

### 1. A value (`GET /documents/{document_id}/extraction-result/latest`, `items[]`)

Each item the rules read gains an optional `ai_check` object (also written to `contracts/extraction_candidate.schema.json`):

```json
{ "v": 1, "state": "disagree", "kind": "other_quantity", "ai_value": 6939.6, "ai_unit": "therm" }
{ "v": 1, "state": "ai_silent", "reason": "unparseable" }
{ "v": 1, "state": "not_checked", "reason": "cap_reached" }
{ "v": 1, "state": "agree" }
```

- `state`: `agree | disagree | ai_silent | not_checked`.
- `reason` (on `not_checked`, and on `ai_silent` as `unparseable`): `cap_reached` (the spend stopped at 80% of the monthly limit), `check_limit` (the document's call limit: at most 10 calls per document, a log is sampled evenly), `read_stopped` (a failed or timed-out call), `no_text`, `ai_off`, `not_asked` (a field the check does not ask: a record's facility, address and dates), `unparseable`.
- `kind` (on `disagree`): `value`, `other_quantity` (the two read different quantities in units that do not convert, such as ccf and therm), `unit`.
- `ai_value`, `ai_unit`: what Sustentra's AI read. The same value is in `ai_alternative` with its `source_reference`, as the existing `ai_disagrees` flag already shows.
- **An item with no `ai_check` key reads as `not_checked`** (a read from before the check, or with it off). An empty value (nothing read by the rules) has no state. A value Sustentra's AI itself suggested (`ai_suggested`) has no state either: it is the AI's reading, not a rule value.
- `ai_check` is **never in `validation_flags`**. Do not add it to the warnings: `agree`, `ai_silent` and `not_checked` change nothing, and an unknown flag would be shown as a warning. `valueWarnings.ts` needs no change.
- `GET /documents/{id}/reviews` is unchanged (decisions do not carry the state).
- The response also gains `ai_check_summary` (counts and codes only), present only when the check ran for that read:

```json
{ "v": 1, "agree": 18, "disagree": 1, "ai_silent": 9, "not_checked": 0, "records_total": 1, "records_checked": 1, "stopped": null }
```

`stopped` is `null` or one of the reasons above. A **re-read re-runs the check** for that document and replaces every state (old states never carry over).

### 2. Evidence tree (`GET /engagements/{id}/evidence-tree`)

Each **document row** gains (only while the check is on):

```json
"ai_check": { "agree": 4, "disagree": 1, "ai_silent": 0, "not_checked": 1 },
"ai_disagrees_open": 1
```

The counts are over the rule values still **waiting for a decision** on that row (the same values as `valuesToAccept`, minus values Sustentra's AI itself suggested and values with nothing read). A value with no state counts as `not_checked`. Suggested UI: an `ai_disagrees_open` badge on the row when it is above 0.

### 3. Line schedule (`GET /engagements/{id}/calculation-lines/{key}/schedule`)

- `rows[].activity_quantity.ai_check`: the state string (every row with a quantity has it while the check is on; `not_checked` when it has none).
- On `disagree`, `rows[].activity_quantity.ai_read`: `{ "value": 6939.6, "unit": "therm", "page": 2, "sheet": null, "cell": null }`. Suggested UI: a tooltip on the cell, "Sustentra's AI read 6,939.6 therm (page 2)".
- `rows[].cells.<column>.ai_check`: the state string of that extra cell's value.
- `values[]` (the older list) carries `ai_check` and, on `disagree`, `ai_read` the same way.

### 4. Accept all (`GET .../accept-all/preview`, `POST .../accept-all`)

Both responses gain **`agreed`: n**, the number of values in the accepted set that the two readings agreed on. Suggested line: "Rules and Sustentra's AI agree on n of these." It is a count only: it changes nothing about what is accepted, and it is absent with the check off.

A `disagree` value is **held** by Accept all with the skip reason `ai_disagrees` (PR 1 of this work: "Accept all holds values Sustentra's AI read differently"); the "also accept flagged values" toggle never includes it. That is not new in this PR: this PR only makes the check raise the existing flag.

### 5. Ask Sustentra

Nothing to wire: the assistant's lookups return the state to the assistant, which reports it in words. `get_document_values` adds `ai_check` per value and, on a disagreement, `ai_read` and `ai_read_unit`; the tree lookup adds the row's `ai_check` and `ai_disagrees_open`; the schedule lookup adds `ai_check` per value and `ai_disagrees_by_month` (`{"2025-01": 1}`, present only when there is a disagreement). The assistant is told that `agree` is not an acceptance and that `ai_silent` is not a problem.

## Limits and cost (for what you may see)

- One independent read per document, at most **10 calls** per document. A fleet log (several records) is sampled evenly across its records: the records the sample misses are `not_checked` with `check_limit`.
- It stops at **80% of the organization's monthly AI limit**, so the last 20% stays for scans, value reads and Ask Sustentra. Past that, new documents are `not_checked` with `cap_reached`; the usual read goes on up to the full limit as before.
- It runs inline with the read (upload, re-read, request-reply save). It adds one more AI read per document on top of today's read, about $0.01 for a single bill and up to a few tenths of a dollar for a long log.

## Activity log and audit

No new event. The Activity log and the audit log hold ids and counts only: Accept all's summary event is unchanged here (PR 1 adds `held_ai_disagrees`). The app log carries counts, codes and cost, never a value, a quote or a file name.

## Debo

- Nothing to wire while the setting is off. When it is on: a chip from `items[].ai_check.state` (`agree` neutral, `disagree` as today's `ai_disagrees` note, `ai_silent` muted or hidden, `not_checked` hidden); the `ai_disagrees_open` badge on tree rows; the `ai_read` tooltip on schedule cells; the `agreed` line in the Accept all dialog.
- Do not add the states as flags, and do not show a vendor or model name anywhere.
