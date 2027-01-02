# Ask Sustentra: the model picks facts, the server writes them

**Answer shape.** The model returns `facts: [{refs, show, field}]` and no text. `refs` are record ids the lookups of this question returned, `show` is one word of a fixed list, `field` a fixed name where one is needed. The server writes each sentence from the record as it holds it, with the source after it. A pick that is unknown, empty or does not fit its record is dropped; the model is told once and may try again. If nothing is left, today's refusal; if a part is left out, the answer says so. There is no linking sentence: answers read well without one.

**A sentence says what it covers and what it leaves out.** A list, count, sum or comparison names its fuel, facility, months and state. What belongs there but is in no figure (set aside, rejected, flagged, not accepted, undated, other months) is named with its quantity and the reason. What may belong there (facility, fuel or month not known, unreadable, not read yet) is named once at the end of the answer. Five or fewer are named, more are counted by reason. Names and quoted text stand in “quotation marks”, and marks inside them are replaced.

| record | `show` | what the sentence says |
|---|---|---|
| document | `record` | quantity, unit, fuel, facility, period; accepted or not; counts toward the totals or not; fuel or facility not known; values rejected; set aside, duplicate, unreadable, outside the reporting period. Of a company statement: its totals, as the company's, for comparison only |
| | `value` + field | one value read from it, its page and review state; or that none was read |
| | `accepted_by`, `uploaded_by` | the reviewer's name, or that the record names nobody; uploaded by the client or not marked so |
| complete list (`list_records`) | `list`, `count` | how many of how many, and every member when there are 15 or fewer |
| | `sum`, `highest`, `lowest` | added up or compared by the server: one fuel, units of one kind converted, accepted and not accepted apart, what is left out, months without a dated quantity |
| | `energy` | which fuels each facility has documents for |
| quality check | `record` | the months without a bill and the months with one, per facility and fuel; a bill that is here but rejected or set aside. A list's heading says how it was narrowed. The check's own words when it and the documents do not agree |
| request | `record`, `reply` | number, title, status, what it asks, the client's replies and files; that the reply's text is not read |
| exclusion, suggestion | `record` | its own text, quoted, and accepted or waiting for Accept |
| total, line, data point | `record` | recalculated by Sustentra (basis named) and reported by the company, each with its state, and a figure that only the company's file states; the difference and the tolerance |
| two figures, or a `calculate` result | `compare`, `record` | both figures with whose, site, fuel and period; which is higher and by how much; a sum, share or conversion; what is not complete |
| Verification | `open`, `tolerance` | a count for each kind of open item (values, files not read, duplicates, inputs, months, requests, exclusions); the tolerance, and that it is not the materiality threshold |
| attention, setup | `record`, field | the list in its order; one setting, or "not set" |

**Yes or no, larger, how many, which months** are therefore always a state, a count or a comparison the server ran.

**Second reading.** It gets the question, the sentences, how each list was narrowed, what was not counted, the picks that gave no sentence and the notes at the end. It says whether they answer it and whether something misleading is left out. It no longer judges whether a sentence is true.

**Drafts.** The model picks a kind (a missing bill, a file that cannot be read, a figure to confirm, another document type), the record or facility, fuel and months. The server writes title and body. No draft asks for what is here in any state (rejected, set aside, unreadable or not read yet included), for a fuel the facility has no record of, for a month outside the period, or on an archived engagement; the answer says why.

**What it cannot answer.** Anything no field holds: why a figure is high, what is usual or material, what was paid, due dates, a supplier's confirmation, what a reply says, when a value was accepted. For some of these it can say that the record does not hold it; otherwise it shows the nearest facts, and the second reading decides whether those answer the question.

**Checked on paper** against the right answers of the four sets: 62 of 66, 43 of 44, 29 of 30 and 64 of 66 can be given in full: 198 of 206 (96%). The eight: no due date, no supplier check, what is usual (twice), what was paid, when a bill was accepted, whether an exclusion is material, and whether a type of document is absent.
