# Ask Sustentra: the model picks facts, the server writes them

**Answer shape.** The model returns `facts: [{refs, show, field}]` and no text. `refs` are record ids the lookups of this question returned, `show` is one word of a fixed list, `field` a fixed name where one is needed. The server writes each sentence from the record as it holds it, with the source after it. A pick that is unknown, empty or does not fit its record is dropped; the model is told once and may try again. If nothing is left, today's refusal; if a part is left out, the answer says so. There is no linking sentence: answers read well without one.

**The answer first, then notes.** The first line is the answer. Under it stands, a line each, what it leaves out or rests on: quantities left out with the reason, files read in part, rejected values inside an accepted file, bills a reviewer filed at another facility than they name, two meters or accounts in one month, conversions, months with no usable bill. What may belong there and was not counted is one line, “Could change this answer: …”: files are named when their facility, fuel or month is the unknown part, and counted when nothing was read from them. Nothing is said twice in one answer. Five or fewer are named, more are counted by reason. Names and quoted text stand in “quotation marks”, and marks inside them are replaced.

**What is added.** What Verification counts is added, and an open duplicate or overlap check is said beside the figure. What Verification does not count is left out and named with its reason. A sum that is refused shows its figures and the reason.

**Highest and lowest are months.** The bills of one facility and one month are added up first. Whatever could make another month the answer, or change its figure (a rejected, undated, partly read or unread bill, two meters to check), stands before it.

| record | `show` | what the sentence says |
|---|---|---|
| document | `record` | quantity, unit, fuel, facility, period; accepted or not; counts toward the totals or not; fuel or facility not known; values rejected; set aside, duplicate, unreadable, outside the reporting period. Of a company statement: its totals, as the company's, for comparison only |
| | `value` + field | one value read from it, its page and review state; or that none was read |
| | `accepted_by`, `uploaded_by` | the reviewer's name, or that the record names nobody; uploaded by the client or not marked so |
| complete list (`list_records`) | `list`, `count` | how many of how many, and every member when there are 15 or fewer |
| | `sum`, `highest`, `lowest` | added up by the server, and compared month by month: one fuel, one unit, accepted and not accepted apart |
| | `energy` | which fuels each facility has documents for |
| quality check | `record` | the months without a bill, per facility and fuel; a bill that is here but rejected, set aside or filed elsewhere. A list's heading says how it was narrowed. The check's own words when it and the documents do not agree |
| request | `record`, `reply` | number, title, status, what it asks, the client's replies and files; that the reply's text is not read |
| exclusion, suggestion | `record` | its own text, quoted, and accepted or waiting for Accept |
| total, line, data point | `record` | recalculated by Sustentra (basis named) and reported by the company, each with its state, and a figure that only the company's file states; the difference and the tolerance |
| two figures, or a `calculate` result | `compare`, `record` | both figures with whose, site, fuel and period; which is higher and by how much; a sum, share or conversion; what is not complete |
| Verification | `open`, `tolerance` | a count for each kind of open item (values to review, rejected values, files not read, duplicates, inputs, months, requests, exclusions; what is set aside is decided, so not open); the tolerance, and that it is not the materiality threshold |
| attention, setup | `record`, field | the list in its order; one setting, or "not set" |

**Yes or no, larger, how many, which months** are therefore always a state, a count or a comparison the server ran.

**Second reading.** It gets the question, the sentences, how each list was narrowed, what was not counted, what stands against the documents behind each fact (read in part, rejected values, filed elsewhere than named, several figures in a month), the picks that gave no sentence and the notes at the end. It says whether they answer it and whether something misleading is left out. It no longer judges whether a sentence is true.

**Drafts.** The model picks a kind (a missing bill, a file that cannot be read, a figure to confirm, another document type), the record or facility, fuel and months. The server writes title and body. No draft asks for a bill when a file that was read fits its facility, fuel and month, or fits with one of them unknown (rejected and set aside ones included), for a fuel the facility has no record of, for a month outside the period, or on an archived engagement. A file nothing was read from stands in the way only when it is filed there or its name mentions that facility, fuel or month; otherwise the draft is written and the auditor, not the client, is told to check that file first. Of several months only those with nothing here are asked for. Where no draft is written, the answer says why.

**What it cannot answer.** Anything no field holds: why a figure is high, what is usual or material, what was paid, due dates, a supplier's confirmation, what a reply says, when a value was accepted. For some of these it can say that the record does not hold it; otherwise it shows the nearest facts, and the second reading decides whether those answer the question.

**Checked on paper** against the right answers of the four sets: 62 of 66, 43 of 44, 29 of 30 and 64 of 66 can be given in full: 198 of 206 (96%). The eight: no due date, no supplier check, what is usual (twice), what was paid, when a bill was accepted, whether an exclusion is material, and whether a type of document is absent.
