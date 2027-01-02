# Ask Sustentra: the model picks facts, the server writes them

**Answer shape.** The model returns `facts: [{refs, show, field}]` and no text. `refs` are record ids the lookups of this question returned, `show` is one word of a fixed list, `field` a fixed name where one is needed. The server writes each sentence from the record as it holds it, with the source after it. A pick that is unknown, empty or does not fit its record is dropped; the model is told once and may try again. If nothing is left, today's refusal. There is no linking sentence: answers read well without one.

| record | `show` | what the sentence says |
|---|---|---|
| document | `record` | quantity, unit, fuel, facility, period; accepted or not; counts toward the totals or not; values rejected; set aside, duplicate, unreadable, outside the reporting period. Of a company statement: its totals, as the company's, for comparison only |
| | `value` + field | one value read from it, its page and review state; or that none was read |
| | `accepted_by`, `uploaded_by` | the reviewer's name, or that the record names nobody; uploaded by the client or not marked so |
| complete list (`list_records`) | `list`, `count` | how many of how many, and every member when there are 15 or fewer |
| | `sum`, `highest`, `lowest` | added up or compared by the server: one fuel, one unit, accepted and not accepted apart, what is left out |
| | `energy` | which fuels each facility has documents for |
| quality check | `record` | the months without a bill and the months with one, per facility and fuel; how many documents are not counted because their facility, fuel or month is not known; the check's own words when it and the documents do not agree |
| request | `record`, `reply` | number, title, status, what it asks, the client's replies and files; that the reply's text is not read |
| exclusion, suggestion | `record` | its own text, quoted, and accepted or waiting for Accept |
| total, line, data point | `record` | recalculated by Sustentra (basis named) and reported by the company, each with its state; the difference and the tolerance |
| two figures, or a `calculate` result | `compare`, `record` | both figures with whose, site, fuel and period; which is higher and by how much; a sum, share or conversion; what is not complete |
| Verification | `open`, `tolerance` | what the totals wait on |
| attention, setup | `record`, field | the list in its order; one setting, or "not set" |

**Yes or no, larger, how many, which months** are therefore always a state, a count or a comparison the server ran.

**Second reading.** It gets the question and the sentences, and says whether they answer it and whether something misleading is left out. It no longer judges whether a sentence is true.

**Drafts.** The model picks a kind (a missing bill, a file that cannot be read, a figure to confirm, another document type), the record or facility, fuel and months. The server writes title and body. A bill that is here, a month outside the period or an unknown facility drops the draft.

**What it cannot answer.** Anything no field holds: why a figure is high, what is usual or material, what was paid, due dates, a supplier's confirmation, what a reply says, when a value was accepted. For some of these it can say that the record does not hold it; otherwise it shows the nearest facts, and the second reading decides whether those answer the question.

**Checked on paper** against the right answers of the four sets: 62 of 66, 43 of 44, 29 of 30 and 64 of 66 can be given in full: 198 of 206 (96%). The eight: no due date, no supplier check, what is usual (twice), what was paid, when a bill was accepted, whether an exclusion is material, and whether a type of document is absent.
