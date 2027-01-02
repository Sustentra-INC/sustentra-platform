# Changelog

## The facility list's Accept says who by name (PRO-172, 30 Dec 2026)

No migration, no new route. **No number changes.** `facility_shares` of an accepted list also has `accepted_by_name` and `accepted_by_login`, kept in `settings.facilityShares` by the Accept from now on. An older Accept has neither key. An accepted Methodology decision also has `accepted: {by, at}`, which a Revert restores; `by` and `at` are unchanged. For an older decision the read fills it from the history where that is certain. The export's Method sheet ("Decided by", "Decided at") gives an accepted answer its accepter, as the page does, and leaves both empty where none was kept and a Revert came last. See [methodology-review.md](methodology-review.md).

## 2027-01-01: Older accepts, late fuels and signed figures

No migration, no new route. **Recalculated figures can move on deploy** for records accepted in the older form with a typed facility or address, and for lines saved before another fuel joined them.

- The calculation rules version is raised (`2027-01-01-older-accepts`), so sign-offs made before read "changed since signing" (`stale_parts: ["rules"]`).
- From now on a signed calculation line also reads as changed when its figure moves, or when the figure cannot be checked. See `comments-and-signoff.md`.
- A calculation line signed from now on reads as changed only when something that line uses changes (before, any change in the engagement did). Older signatures keep the engagement-wide comparison. Blocks, pages and evidence lines are unchanged.
- `sign` on a `calc_line` is refused with `503 figure_unavailable` while the recalculation fails or shows no figures, while no GWP set is chosen and the line shows no total, or while the line's own inputs cannot be compared.
- A line signed from now on also asks again when its company column changes (a workbook read, withdrawn, restored, replaced or marked a duplicate).

## Fuel readers: what a later reading may no longer change (31 Dec 2026)

No migration, no new route, field or screen text. Calculation rules version `2027-01-01-older-accepts-uk-gallon` (sign-offs read "changed since signing" once).

- A UK (imperial) gallon is never counted as a US gallon. A figure already accepted with such a unit counts nothing: it is listed under `needs_input` (unit not usable) and under `awaiting_review` (`activity_unit`).
- A fuel table of the file that was not read no longer goes unsaid: what was read is kept, every quantity is flagged `period_rows_not_read`, and a note names the rows.
- A document that calls itself natural gas usage, supply, an invoice, a bill or a statement, with a gas or MMBtu quantity, and no electricity, steam, water, emissions or vehicle word, is typed stationary fuel when no other type met its threshold. Where that rule alone makes the type, it stays `low_confidence` with review required. Quote, contract, agreement, budget, forecast, vented, flared, sold, produced, feedstock, hydrogen, landlord and survey words leave it out.
- A "Ship date" column is a line's date. It is used only where the table has no delivery or other date column. A cylinder named in a table's lines makes "Weight" the quantity and "Qty" the count, only where the weight can be the row's total. Where it may be one cylinder's or a loaded pallet's weight, the figure read before is kept and flagged `unit_ambiguous`.
- Evidence tree: a record whose fuel only Sustentra's AI read is shown on the fuel line where all the document's other fuel records are, when it suggests that fuel, or where a person moved those records. Display only: filing, saved moves and counting are unchanged. It is still not accepted and counts nowhere until it is.
- Where a PDF table's first line was read from its column heading, the further lines are flagged `period_rows_not_read` too.
- Rows after a month with nothing entered are found by the second reading, so they wait for a person.
- Fuel columns that each name their fuel keep it, whichever of them the title names. A quarter row after a blank month no longer stops the reading.
- A bare "ton" stays a short ton. Where the document says its own weights are metric, it is also flagged `unit_ambiguous`. A figure that itself says "tons (metric)" has its unit left empty in that case.
- A "Dry" column beside an "As received" one is not added to it. Metallurgical, foundry and coke-oven coke are left with no fuel.
- A weight beside a cylinder or item count is unflagged only where its heading says total or the count is 1. Every other one is flagged `unit_ambiguous`, which "Accept all" never takes. Figures are not changed.
- The natural gas typing rule on its own types nothing: such a document is held with no type (`unsupported_document`) until a person sets it.
- Petroleum coke that is calcined, or for anodes or electrodes, is left with no fuel, flagged `not_fuel_use`. A figure read only from a line of text is flagged `read_from_a_line` and moves no document off another type.
- An edited count with no unit gains none when the document is read again.
- A figure stated in thousands or millions of its unit ("thousand therms", "'000 kg", "k gal", "(000 kWh)", "1,000 lb" as a unit, "10^3") is multiplied once, in every reader (fuel, vehicles, electricity, steam, refrigerant), only where one clear mark stands on its own column heading, its unit cell or the words beside it. Anything less plain (M or MM, hundreds, two different marks, a note on the page or sheet, a mark that may only repeat what Mcf or Mlb already says) keeps the printed figure, flagged `unit_ambiguous`. A note multiplies only an electricity figure, as before, and that figure is now flagged too. Another subject's thousands (money, customers) change nothing, and a letter in an account or meter number, a name or an address is never a mark. `unit_ambiguous` is never accepted in bulk, `include_flagged` included. In a company's own workbook such a figure gets no unit, so it is left empty. Electricity's `raw_value` is now the multiplied figure, as the other readers' already was. Documents already read keep what is stored until read again.
- The company's workbook: a note about money, people or a factor empties no amount. `reader` is 8: a workbook already read is read again by the rules (no AI call), and a figure the AI had found there is dropped when it may be in thousands.
- Usage printed beside what was read and left out (the other of on-peak and off-peak, another site's column, a second table with the same columns) is said: every quantity is flagged `period_rows_not_read`, with the existing note.
- The same rule holds for a figure read by Sustentra's AI: the page around it decides, a figure the AI multiplied itself is not multiplied again, and an unclear one keeps the printed figure with `unit_ambiguous` (before, it was dropped as `unit_scale_unclear`, a code that is gone). A `unit_ambiguous` of either reader stays, and two equal figures of which only one is held do not count as agreeing. No new field and no new words.
- A "UK gal" column beside another no longer stops a table being read, and a table with only UK gallons is held rather than failing.

## A table's own total row is never usage (29 Dec 2026, PRO-137)

- A usage table's last row labelled "Sum" counted as one more month (21,727 therms read as 43,454). Two kinds of row are now left out: one that adds up two or more rows above it and holds only a total label (its first words, not repeated down its column) and figures; and, as before, a last row with no date, meter or word at all.
- The row is left out only when its figure is that sum within printed rounding, the same allowance the highlighted printed total (PRO-161) uses. That highlight now also points at a last row labelled "Sum" or with no words, so what is left out is what is highlighted.
- A row naming its own meter, site, class or anything else is never left out. Words like "Annual" or "Combined" under a column of names are not taken for a total. A row that still looks like a total is kept and flagged `possible_summary_or_continuation` ("possible summary line").
- Sustentra's AI: a record it alone read with no period and no site, equal to the sum of every dated record, whose every line is bare or labelled as a total, is left out as the document's printed total.
- `waiting_from_total` leaves out rows rejected before the Accept or since.
- No new route, field or screen text. Records already read keep the row until the document is read again.

## Rows a usage table missed are read, flagged, and count only once accepted by hand (28 Dec 2026, PRO-137)

No migration and no new route. One new flag code, `found_on_second_read`, and one new record field. A document already read keeps what is stored.

- A file is read as before. Where that reading met a row with no figure, a repeated header after a Total, or left a quarter row out, it is read a second time. The second reading is used only when it holds every record of the first with the same values, units, dates and site. The first reading's records keep their values, flags and candidate ids, and are numbered first. Where there was one record and more are added, it becomes `record_index` 1.
- Every row the second reading adds is flagged `possible_double_count` and `found_on_second_read`, whatever it says: it can be last year's month, a repeated table, a payment or a total line.
- Where Sustentra's AI reads the document, a row it read too, with the same quantity, unit and dates, is not an added row: it is as it was, with no new flag.
- An added row is in no total until a person accepts that row itself. "Accept all" never takes it, with `include_flagged` or without. `GET`/`PUT .../documents/{document_id}/record` and its `accept` leave it out of the record and list its number in `other_records`.
- Accepting an added row ends an accepted total of that document, as adding any record does: Accept the record again and the total holds it.
- The record answer gains `waiting_from_total: number[]`: of `other_records`, the rows the second reading found that the latest Accept of a total counted (after an Undo accept, an edit, or a read without the AI). No screen shows it yet.
- An accepted total also stays when a later read finds by its second reading some of the values the total was built from, all unchanged. With more than 8 such rows, only all of them, or all with a figure, are tried.
- The second reading is not made when the first held the file or read no figure, for the check that splits a mixed table, or for a file of more than 5,000 rows (the read says so as a "Read in part" ending, `ai_read_in_part`, so the document is partly read).
- A quarter row with months of its quarter listed is also flagged `possible_double_count`, whichever reading found it.


## 2026-12-29: No GWP time horizon is assumed

No migration, no new route. **Recalculated figures can go empty on deploy:** an engagement whose accepted GWP set has `horizon: "Not stated"` shows no figure that needs a GWP until a reviewer picks a horizon and accepts. Stored decisions are not changed. A stated or picked horizon gives the same figures as before.

- The calculation no longer takes "Not stated" as 100-year. `gwp_label` no longer says "assumed"; it is the "not accepted" label, and `gwp_horizon` is `Not stated`.
- Accept is unchanged: a box with a "Not stated" horizon is accepted as before.
- Methodology review shows "Not stated" where it showed "100-year (assumed — not stated)".
- The calculation rules version is raised (`2026-12-30-decided-figures`, one name for both 29 December changes to figures), so sign-offs made before read "changed since signing" (`stale_parts: ["rules"]`).

## 2026-12-29: An accepted reported figure wins over a value saved in the removed inputs box

No migration, no new route, field or wording. **A "Reported" figure or unit can change**, and with it that row's difference and status. No recalculated figure changes.

- `settings.recalculation.reported` values with no screen (scope totals, per-gas rows, biogenic CO2) and `reported_units` no longer outrank an accepted summary-document figure. See `verification.md`, "Which reported figure is compared".
- Category totals typed on their Verification row still win.
- The calculation rules version is raised (`2026-12-30-decided-figures`, one name for both 29 December changes to figures), so sign-offs made before read "changed since signing" (`stale_parts: ["rules"]`).

## Ask Sustentra: every stated fact is checked against the records (31 Dec 2026)

No migration, no new route or response field, no new wording on screen. **No number changes**. See `assistant.md`.

- The model lists the facts its answer states; the server checks each against the records, and an answer with a file, number, month, facility or state word outside every checked fact is not given. This replaces the checks that read the sentence.
- A failed answer gets one more try (it was two).
- Every sentence needs a fact; the set a claim covers, and any narrowing, come from the words; a draft must ask for a facility there is, a month of the period and a bill that is not here.
- A second model call reads each answer that passes those checks against the looked-up records and can only refuse it: one more call per answered question (two when the answer is retried).
- The limit per model call is 8,000 tokens (it was 4,000).
- A drafted request that does not pass is dropped and the answer stays. The second reading now gets, per sentence, only what the server looked up for it, and is no longer lost when under 30 seconds remain.
- The second reading is given both counts of a narrowed set, every member with its state, and the right two files of a comparison; a `no_data` reply's draft is read too. A share of one scope said to be of the whole footprint, and a "$" on a quantity, are refused.
- A conversion's source is labelled by its two units only.
- File names and document text are never evidence for a figure.
- A source's label for a document figure is the file name, without internal names or field lists.

## Ask Sustentra: counted records, typed units, named sources (31 Dec 2026)

No migration, no new route or response field. **No number changes** on any screen. See `assistant.md`.

- Quantities in the documents list are what the recalculation page counts; records flagged as duplicates or overlaps are never added.
- A typed quantity is converted only with the unit it was typed with, and is not called the company's.
- A difference never mixes both the basis and reported against recalculated.
- Recovered is not said of refrigerant that was added, one site's bills are not called all sites', and a share of one scope is not a share of the total.
- An answer's sources are always shown in its text, and a conversion's citation names the file.
- A false "accepted", "waiting", "withdrawn" or "duplicate" statement is not given, and nothing is rounded to 0.
- Ask no longer calls its attention list the Dashboard's. The recalculation lookup is faster with very many checks.

## Ask Sustentra: fuels, months and company figures in the answer check (30 Dec 2026)

No migration, no new route or response field, no new wording. **No number changes**. See `assistant.md`.

- Every fuel of the product is recognised in an answer, and the month named with a bill's figure is checked.
- "The company's Scope 1" means the reported figure.
- `calculate`'s refusal sentences no longer appear in any reply: one that holds them is reworded or not given.
- Two similar fuels are told apart, and a share of one scope is not accepted as a share of all emissions.
- Per-facility usage, accept states and company-stated totals come from the documents list; `calculate` converts units; long decimals are rounded; a general answer may state a well-known figure, never a quantity or a factor.

## Ask Sustentra: faults found on staging (29 Dec 2026)

No migration, no new route or response field. **No number changes** on any screen. See `assistant.md`.

- The Methodology exclusions are read for every question, so an excluded site is not answered as missing data.
- "What needs my attention" reads the Dashboard's own list, in its order.
- The recalculation is no longer cut to a few lines: every line and comparison, open items by kind with counts.
- Figures are rounded as on screen, dates are MM/DD/YY, answers carry no bold or heading marks.
- Citation `label`s of recalculation items now name the item (`Needs input: …`, `Quality check: …`). Chips sit in the line of text.

PRO-165, same day:

- New `status` value `general`: a general accounting question, answered without engagement data; the answer says so.
- Sums, differences and shares are worked out by the server from looked-up figures; incomplete inputs are named in the answer.

After review, same day:

- Figures that overlap, mix bases or have no known identity are not combined; "Not complete" comes from the total's own status.
- The server decides whether an answer is general, and refuses when in doubt. A false "not in the data" reply never goes out.
- A general answer comes from a separate call that is sent only the question. Summary documents and workbooks, values left out of the totals and flagged duplicates are not added to other values.
- A figure must fit its unit, its cited source and the words around it. A `no_data` answer is the server's own sentence.
- A figure must also be about the site, gas, category, scope or basis the sentence names. Only values in the totals are added, and none with an open duplicate or overlap check. Documents and totals are read once a question.
- Rounding is once, from the unrounded figure; ties round away from zero; times of day are left out; company-wide line labels name the fuel.

## Company workbook: a moved file counts, and a company-wide line's one facility (30 Dec 2026)

No migration, no new route or field, no new wording.

- `inventory_workbooks` (and the automatic read) take only Excel files. A document of another kind typed `CT-GHG-WORKBOOK` (a management plan) is not listed and no longer makes the choice ambiguous.
- They also take an Excel file a person moved to "Summary documents and workbook" whose content reads as an inventory workbook, whatever type it was read as. Its type does not change.
- A company-wide line (`...:company`) in a workbook that names sites takes only the company's own row, or the one listed facility's figures where nothing else of the fuel is there; anything uncertain is empty. A company's printed total is shown only where it is the sum of every site's rows; a hidden sheet with the fuel leaves the line empty. See `docs/company-column.md`.
- Methodology review offers a document moved to "Summary documents and workbook" from a calculation line, as it already did one moved from an unassigned block.

## A company total a reviewer took stays unless the workbook now says otherwise (30 Dec 2026)

- An accepted total stops counting only when the latest read of its workbook refuses its row as one about vehicles (`refused` on the located record) and does not give the same figure. Another figure read elsewhere takes nothing away. A typed figure is never superseded.
- Where a reviewer's own figure no longer multiplies out with the workbook's on a company row, the workbook's result (or, beside a typed result, the workbook's terms) is left empty.

## A company number needs a certain unit; no new wording for lower heating values (30 Dec 2026)

- A located activity, factor, heat content, carbon content, unit conversion or emissions figure with no unit printed, or whose unit holds a mass the workbook does not print, is left empty. An AI-located quantity takes the unit its header or row prints.
- `lhv.*` values and suggested values stated on a lower heating basis are not served. The withdrawn-workbook refusal reads "The document is in Excluded documents."; the company heat content has no `assumption` sentence.

## Deploying the company workbook changes below can move recomputed figures (29 Dec 2026)

No migration. **A line whose workbook heat content (a higher one) was already accepted or edited on staging moves once its workbook has been read again**, with no new decision by anyone. Before, that acceptance moved no recomputed figure; now it puts the line on the company's Eq. 2 with that heat content, where the workbook's factors and units support it. In the test (propane, 385 gal at 0.18 MMBtu/gal) the line goes from 2.2102 to 4.3737 t CO2e. The line's totals, the roll-ups and the export follow. This includes a line already decided on or signed, because accepting the heat content was itself a decision on it. Where the entries below say no recomputed figure moves by itself, this is the exception.

- The read is the automatic one, started when the engagement is first opened, so that first answer still has the earlier figure. Until a workbook has been read by these rules no company heat content moves a line. A locked category, an archived engagement or an organization with automatic reading off is not read by itself, so nothing moves there until "Read workbook".
- **A lower (net) value accepted or edited earlier as a heat content is not used on any line**, signed or decided on included: the recomputed figure and a valid sign-off stay as they were. Neither it (`lhv.<n>`) nor the earlier `hhv.<n>` entry is sent to the screen. The stored decision is kept. This is judged by its workbook cell; a value typed over such a suggestion counts as that cell's.
- A heat content is `lhv.<n>`, never `hhv.<n>`, when its column header or row says so ("low", "lower", "inferior" or "net" beside heat, heating or calorific, LHV, NCV, LCV), or a note does: one on its sheet, or one for the whole workbook (a note on a tab without figures, or a sentence saying "all", that names no facility and quotes no figure). A column whose own header says HHV, higher or gross is not affected by a note or by an LHV table.

## The company workbook: a line's totals come from its records' tab (30 Dec 2026)

No migration, no new route or field. **No recomputed figure moves**; the company's side of a line can.

- A line with activity records takes its totals (activity, converted activity, masses, CO2e) from their tab and table, or from a table whose activity total is what those records add up to (a year's table over monthly logs). Otherwise none is offered.
- A total accepted as suggested, from a row that a new read of the same workbook refuses as one about vehicles, stops counting: `company_values[]` shows it `suggested` (the new figure) or `not_found`. A figure the reviewer typed, or a cell they picked, stays. The stored decision is kept.
- A workbook already read is read again by itself once.

## The company workbook: what a table is about is read from its structure (29 Dec 2026)

No migration, no new route or field. **No recomputed figure moves by itself**, apart from the accepted heat contents above; the company's side of a stationary line can.

- `trace.company_values[]` of a stationary line: no value from a vehicle table however it is laid out, none from a table that may be one (diesel, gasoline, propane), no total that has vehicles in it, and no total where another table of the line is unclear (`ambiguous` lists the cells). An unknown word in a title or a tab is read unless something else in the workbook points to vehicles. A share typed as text ("90%") is read; one that cannot be read is `ambiguous`, and the total is then empty. Tables dropped before because a note, a supplier or a site names a vehicle are read again. Totals labelled "Annual", in a second column or in the fuel's cell are totals, not records.
- `trace` company side of Steps 2, 3 and Results: masses in `t` and CO2e in `t CO2e`, the panel's fixed units. Before, the workbook's own (kg). `company_values[]` keep the workbook's.
- `results.gas_total` and `trace.result.company`: at a consolidated share of 100%, the workbook's CO2e before the share where it states no total.
- `trace.choices[].company_awaits` is also sent where a reviewer chose Eq. 2 before accepting the workbook's heat content.
- A workbook already read is read again by itself once. What reviewers decided stays.

## The company workbook: a tab per fuel or site is read, a fleet's fuel is not (28 Dec 2026)

No migration, no new route or field. **No recomputed figure moves by itself**, apart from the accepted heat contents above; the company's side of a stationary line can.

- `trace.company_values[]` of a stationary line no longer takes a value from a table about vehicles. Before, a diesel line could show the fleet's gallons as `activity.total`, with the fleet's mass and CO2e.
- A workbook with a tab per fuel or site now gives the records, the total, the conversion, the factors, the masses and the CO2e of each line, with their units. Before, only what a summary row said.
- A workbook already read is read again by itself once, for these. What reviewers decided stays, also a value they accepted from a vehicle table: revert it on the line. What Sustentra's AI found stays, except in a vehicle table.

## A company value counts everywhere at once; the company's side is on the line's equation (28 Dec 2026)

No migration, no new route or field.

- `GET .../recalculation`, the Evidence data, quality checks and the export follow an accept, edit, reject or revert of a company value on the next request. Before, they kept the figures from before it until something else changed; the line's panel did not.
- **`results.company_total_co2e_t`, `results.difference_to_company_t`, `results.company_gas_co2e_t`, `company` and `step3.gases[].company_co2e_t` / `difference_to_company_t` move** on a stationary line worked on Eq. 2 or Eq. 3, and with them the export's "Company figures" sheet: the company's activity is worked on the equation, heat or carbon content and factor of the line, whoever chose them. It was always Eq. 1, so equal activities showed a difference. A gas on Eq. 1 is unchanged.
- On a source with per-MMBtu factors only, a company activity in gallons (or another fuel unit) is worked through the line's heat content. Before: no company figure and a `company_activity` item.
- A line whose company equation is only offered (nothing accepted, no figure moved) no longer carries an empty `decisions` (`{"applied": [], "not_applied": []}`).

## The company's heat content counts once accepted; a workbook set aside stops counting (28 Dec 2026)

No migration, no new route.

- `trace.choices[]`, stationary equations: new `company_awaits` (`"hhv.1"`). The company's equation is offered (`company`) while the line stays on Eq. 1; it becomes the default once a reviewer accepts that value (`POST .../company-workbook/values/{value_id}`). Absent when nothing waits.
- A reviewer's own accept, edit, reject or revert of that heat content also moves a line already signed or decided on, and its sign-off then needs review again. An unaccepted heat content or carbon content leaves the sign-off as it was.
- A workbook that cannot be opened is `422` on `locate` and writes nothing, as in the automatic read, which tries again when something next changes: what was read before stays.
- A workbook that is withdrawn, marked a duplicate or replaced gives no value, no method and no figure to compare with. A value a reviewer accepted from it stays on the company side, with `source.set_aside` (`"withdrawn"`, `"duplicate"`, `"superseded"`). `409` on `locate`, and on accepting or linking a cell of it. Restoring it brings all of it back.
- `source` of a typed company value: `{"kind": "entered", "by", "at", "reason"}`, as the schema asks. The schema also lists `comparison.converted_from`, which was already sent.

## Company records by period, heat contents as printed (28 Dec 2026)

No migration, no new route. **No recomputed figure moves**, apart from the accepted heat contents above.

- `trace.company_values[]`, activity records: new `period` (`{text, start?, end?}`, the workbook's own) and `row_id`, the Step 1 record for the **same period**. They are no longer paired by position. Without `row_id` (no period, no bill for it, or more than one) a record is shown on a row of its own.
- `hhv.<n>`: the unit is the one its header prints (`Btu/gal`, `MMBtu/gal`, ...), and `null` when none is printed. It was always `MMBtu/...`. A comparison converts it.
- New ids `lhv.<n>` ("Heat content (LHV)"): a lower or net heating value, never an `hhv.<n>`.
- A workbook already read is read again by itself once, for these. What Sustentra's AI found and what reviewers decided stay.

## A stationary line starts from the company's method (28 Dec 2026)

No migration, no new route or field. **Recomputed figures can move**, on one kind of line only: its fuel is measured by volume or mass, its workbook has a per-energy factor and one heat content (Eq. 2), a reviewer has accepted that heat content, and nobody had decided on or signed the line before. It goes from Eq. 1 to Eq. 2 with the workbook's heat content. Example (sample workbook A, propane, 385 gal at 0.091 MMBtu/gal, 2025 Hub, AR6): 2.21021185 to 2.211163955 t CO2e. Its category, scope and `difference_t` follow. A company on Eq. 1 moves nothing.

- `trace.choices[]` of a stationary line: `company` is the company's equation per gas, and `chosen_by: "company"` marks a default taken from the workbook (equations, `hhv_source`, `unit_conversion`). `inputs.hhv.recomputed.source` is then the workbook cell.
- A line with a standing decision, or signed, keeps the method its company values showed when that was made; a later read, or a decision on another company value, does not reach it. A cancelled signature holds nothing. Unknown or doubtful: as before. Nothing is calculated before the emission factor source and GWP are accepted. Details in `docs/company-column.md` 6a.
- A verification sign-off given before such a method was known reads as needing review again (`stale_parts`: `lines`).

## The company workbook is read by itself (28 Dec 2026)

No migration, no new route or field. **No figure moves**: suggestions only. "Read workbook" (`POST .../company-workbook/locate`) is unchanged.

- Once an engagement has stationary lines and one inventory workbook, `trace.company_values` go from `not_searched` to `suggested` / `not_found` without the button: read in the background by the rules only (`ai: "off"`, no paid call), so the first answer may still say `not_searched`. Details in `docs/company-column.md` 2a.
- Audit `company_workbook_located` with `automatic: true` and no actor for such a read.

## The company side of the stationary panel is the workbook's (28 Dec 2026)

No migration, no new route. **No recomputed figure, line total, category or roll-up moves**, and neither does the line's company figure (`reported_total_co2e_t`, `difference_t`) or `calculation_lines[].company`.

- `GET .../recalculation/lines/{line_key}/trace`, stationary lines: the `company` side of Steps 1 to 3, Results and Total is what the company's workbook states (`trace.company_values`: accepted or edited, else as read), not the company's activity on Sustentra's factors. `value: null` where the workbook has none; a block with nothing from the workbook has no `company`.
- **`result.company` and `result.difference` move**: from that our-factor working to the workbook's own total, or `null`.
- New on a company operand: `source` (the workbook cell, or `kind: "entered"`).
- `difference` / `differs` are on a block's result only, in the recomputed unit; a term no longer carries one on a stationary line.
- The activity typed in Setup shows in Step 1, as before, and in no other box unless the workbook states values too.

## Requests: flat list, reminder and conclusion (Requests sheet 29 Dec, piece 2)

No migration. No figure moves. No email. Old requests are not rewritten and the old screen works as before. See `requests.md`.

- New `GET .../requests/list`: every request with its status (`draft`, `sent`, `pending`, `closed`, `withdrawn`), its tab (`review`, `awaiting`, `closed`), category, From, follow-up date and conclusion, and the three tab counts.
- New `PUT .../requests/{id}/reminder` (`days`: 1, 3, 7 or null). `POST .../requests/send` takes `reminderDays`, **3 when left out**, so requests sent from the old screen get a 3-day reminder too.
- New `POST .../requests/{id}/conclude`: the server works out one of the seven results; a reason is required; a draft cannot be closed.
- `reopen` moves a conclusion onto its history event.
- `source.origin: "inquiry"` is accepted; request ids starting `ASK-INQ-` are refused from a browser.
- `GET .../requests/list` takes `tz` (the viewer's IANA zone, UTC when missing or unknown): follow-up dates are that person's days.
- `reminder` days must be whole numbers. A conclusion reason with nothing visible is empty. Text that cannot be stored (half an emoji, a NUL) on `/conclude` and `/resolve` is `422`, no longer `500`.

## A stationary line can take its own emission factor source and GWP set (PRO-162, 29 Dec 2026)

No migration, no new route. **No figure moves on a line with no pick of its own.** The source and set accepted on Methodology review stay every line's default, and nothing is calculated before they are accepted.

- `ef_source` on a stationary line: `epa_ghg_hub_2025`, `epa_ghg_hub_2024` and `epa_40cfr98_subpart_c` can be picked whether Methodology accepted them or not; one with no factor for the line stays unavailable with its reason. `ef_sources.options` and an `ef_source_choice` item's `options` list them too. **A line moved earlier to one of these that Methodology no longer accepts was empty and now has its figure.**
- `ef_sources.options` on the recalculation lists `epa_ghg_hub_2024` and `epa_40cfr98_subpart_c` again once Scope 1 has an accepted source. Lines of other categories still offer accepted sources only.
- New choice `gwp_set` on every stationary line, new line key `gwp_set`, new entries in `details.line_gwp`, new `needs_input` kind `line_gwp_set`: see `verification.md`.
- Both are picked in one click on a stationary line: `reason` is optional (it was required for `ef_source`). Such a pick is stored with `decision.kind: "line_pick"`. A pick stored before with no reason still follows Methodology review.
- On a line of several fuels or units, `ef_source` now shows the reviewer's pick as `chosen` (it showed the default, though the line was worked on the pick).
- A GWP typed on a line: its entry in `details.line_gwp` now has `category_line`, so the fuel's row in the results counts it as its total does. No total moves.
- A `not_applied` entry with `reason: "stale"` about a factor or GWP typed on a stationary line has `entered` (`{ value, unit }`): what was typed and is not in use.
- The dropdown option `epa_ghg_hub_2025` of a stationary line is labelled "EPA GHG Emission Factors Hub 2025", like Hub 2024's. The source keeps its database name everywhere else.
- The audit event `calc_line_decision` carries `option` (the id picked) for these two choices, and the activity log names it. The workpaper's Summary lists each line that is on its own source or set.
- The calculation rules version is now `2026-12-30-line-source-gwp-and-printed`: every verification sign-off and accept given before reads "changed since signing" (`calculation rules`).

## A stationary line's emission factor source shows the accepted source, also when it gives no factor (PRO-162, 29 Dec 2026)

No migration, no new route or field. **No figure moves.** On stationary lines the choice `ef_source`:

- also lists an accepted source that is not a line's own (Green-e) or whose values are not loaded, as an unavailable option with its reason (`code: "ef_source_not_loaded"` when not loaded). It was left out before, so the dropdown said "Choose…" though a source was accepted.
- has that source as `chosen` when it is the only accepted one. With several accepted sources the pick stays the reviewer's (`""`).

Only an accepted source can be picked, as before.

## A record whose values were all accepted one at a time reads as accepted (28 Dec 2026)

No migration. No figure moves; opening a document writes nothing.

- Every answer of the record routes has a new `accepted_by_values` (`{ "by", "at", "initials" }` or null; `initials` lists everyone whose decision counts, e.g. "TH, MO"). `accepted` and `can_undo_accept` are unchanged.
- New `POST …/documents/{document_id}/record/undo-value-accepts` (optional `{ "version" }`). See `supporting-documents.md`.

## "Keep me signed in" works, and a picked team member's name is locked (29 Dec 2026)

No migration, no AI call, no calculation change.

- `POST /auth/login/verify` takes an optional `keep_signed_in` (default `true`). `false` leaves `Max-Age` off the session cookie, so it ends when the browser closes. The server's limits do not change: 8 hours idle, 7 days in all.
- Saving the setup refuses a changed name (`422`) on a team member picked from the people list. A typed member's name stays editable.

## 2026-12-29: Undo accept on a Methodology box (PRO-159)

No migration, no AI call, no calculation change.

- New `POST .../methodology-review/boxes/{box}/undo-accept` `{ version }`; `GET .../methodology-review` adds `boxes[].version`.
- `POST .../boxes/boundary/accept` takes an optional `{ signature, facilities }` and then accepts the facility list too; the response adds `facility_shares` and `list_refused`.
- `settings.facilityShares` keeps the Accept before it under `previous`, and under `changed` what it changed in the facility list, its saved edits, the accepted-list record and the recalculation inputs; Undo accept gives these back wherever nothing was saved since.
- `GET .../methodology-review` adds `facility_shares.emptied`.
- A factor field's `database_source_id` is replaced by `database_sources` (`[{ id, name }]`, every source the calculation reads the value as).
- New audit event `methodology_box_accept_undone`.

## The record and the calculation show quantities as the document prints them (PRO-161, 28 Dec 2026)

No migration, no re-read, no new route. **No calculated figure changes, and no Accept is undone:** records are stored, accepted and calculated in the same units as before, and the printed number and unit are served beside them.

- `GET …/record` (and every answer that returns the record): `printed`, `printed_totals` (a list, at most one for each quantity) and `fields.units` are new. See `supporting-documents.md`, "As the document prints it".
- `POST …/record/accept` refuses nothing it accepted before: a heat content in "MMBtu" alone, or one the document prints no unit for, is accepted as it was.
- `printed_unit` on an extracted item: now also on a converted `activity_quantity` and `heat_content` (`""` when the bill prints no unit for the heat content), not only `alternate_quantity`.
- Line trace, stationary: `as_printed` is new; a Step 1 record or total, and the Step 2 factor, can be edited in the unit they are shown in. `calculation_lines[].step1.rows[].printed` (`{ quantity, unit }`) is new. See `verification.md`.
- `printed_totals` of a document read before this are looked up in its stored text when the record is served: nothing is read again or written. One with no stored text shows its months as before.
- Schedule: `accepted_values.rows[].activity_quantity[]` and `.other_values[]` have `printed` (`{ number, unit }`), only on a figure stored in another unit than the document prints.

## A deleted facility, address, account or meter line places the record no longer (PRO-157, 29 Dec 2026)

No migration, route or new field. **Figures can move with no input changed** (calculation rules version `2026-12-29-taken-out-places`, after `2026-12-29-several-sources-and-zero-site`, so earlier sign-offs read as changed).

- An accepted record whose facility, address, account or meter line the reviewer had deleted is placed by what remains on it, by the reviewer's "Choose facility", or by nothing, with the question asked. It stays out when a value of that Accept is decided again on its own.
- **Not covered:** an Accept saved before what it left out was recorded (before PRO-101, 27 Dec) still counts where the deleted line put it, until it is accepted again. Stored data does not tell a deleted line from one the read had not found.
- A facility choice for a whole document no longer moves another listed site's row, also when the other rows' facility lines were deleted: that row is not counted and is asked about, as any row the choice contradicts.
- Typed "Facility or site name" lines that disagree place the record nowhere and say "Choose the facility in Supporting documents." (`grid_region` item; `uncounted_values` reason `facility_lines_disagree`). Lines that name one listed facility in different spellings agree; a blank or "-" line names none. The lines of the latest Accept of the record count, unless a facility was decided on it afterwards.
- A record on no line because its facility line was deleted reads "the document is not on a calculation line" (reason `not_on_a_line`), not that its facility is missing from Methodology review.
- A record accepted untouched does not move.

## Disagreeing facility lines place a record nowhere (PRO-157, 28 Dec 2026)

No migration, route, field or new text. When the accepted record has no facility line from the read and the typed "Facility or site name" lines disagree, the record has no facility from the document (not the line the reviewer deleted, its address, or its account or meter number) until one is chosen or the lines agree.

## A site at 0 no longer empties its line (28 Dec 2026)

No migration, no new route, field or wording.

- A calculation line that holds several sites' bills, or several units of one fuel, showed no figure as soon as **one** of them netted to 0 (one bill of 0 kWh emptied a company's Scope 2). A part at exactly 0 now counts 0 and the rest of the line is counted: line, category, both Scope 2 totals, panel, export.
- Unchanged: a line with nothing above 0, and a line with a part **below** 0 (a credit larger than its bills), show no figure (`negative_activity_total`), with the same words. Steam has one line per facility, so a facility at 0 shows no figure on its own line, as before.
- Records that cancel to within floating-point residue (0.3 − 0.1 − 0.2) are exactly 0. A 0 MWh site on such a line asks for no grid region (it still asks where a reviewer's saved decision leaves one of its bills' total other than 0, or the line's total is decided), and a share below 100% on a 0 does not flag its category line `consolidated_share_applied`.
- The calculation rules version is now `2026-12-28-zero-site-and-green-e`: verification sign-offs given before it read "changed since signing" (`calculation rules`), on every engagement, whether or not a figure moved.

## Sources in Excel, CSV and Word files are highlighted (PRO-160, 29 Dec 2026)

No migration, no new route, no AI call. **No number changes.** `GET …/methodology-review/documents/{document_id}/locations` now locates quotes in workbook, CSV, Word, text and email files too (before: always `located: false`): each item has a new `anchors` list (sheet and cell, CSV row and column, or line and words); empty for a PDF. An unlocated source that names a visible sheet and cell also has `place`. See `methodology-review.md`.

## An edit takes a summary document's Accept back (PRO-163, 28 Dec 2026)

No migration, no new route or field. `accepted_by_preparer` turns `null`, and each sign-off on that document reads stale (`stale_parts` `["accept"]`), once a reviewer edits or rejects one of its values, or a Methodology fact quoted from it. Accepting a value or fact as read changes nothing. `sign` with role `reviewer` is then `409 document_not_accepted` until the document is accepted again. Undoing the edit brings the earlier Accept back, as a reading that changes back does. A changed unit is an edit. An Accept given before this lapses for an edit or reject still standing that was made after it, or for one that stood when it was given and has been taken back since. `sign` with role `reviewer` on a summary document now replaces the caller's own stale sign-off (201) instead of `409 already_signed`.

## A Reference information line added by hand now counts on Accept (28 Dec 2026)

No migration, no new route, field or text. A record with no hand-added line under a known label is unchanged.

- `POST …/record/accept`: a line added under a label the document type reads ("Facility or site name", "Meter number", …) now writes that field's review decision, so the calculation and the Evidence tree use it. See `supporting-documents.md`.
- A record accepted before this has no such decision: Undo accept and Accept again.

## Reviewer initials on review decisions (PRO-76, 28 Dec 2026)

No migration, no new route. `GET /documents/{id}/reviews` and each `reviews` list of `GET /engagements/{id}/documents/review-state` carry a new key on every decision, `reviewer_initials` (string or null): the Engagement setup team member's initials for `reviewer_id`, else initials worked from the e-mail; null when there is no reviewer, or the decision is stored under an id that names nobody. `reviewer_id` is unchanged, and so is the workpaper.

## Two sources named in one accepted row (flags 70 and 80, 28 Dec 2026)

No migration or new route. **A figure can appear or change only where one accepted row names more than one source.** "EPA Hub 2025 and Green-e residual mix" now reads both: location-based on the Hub, market-based CO2 on Green-e (its CO2e total stays empty, Green-e has CO2 only). Two sources that supply the same line ("EPA Hub 2025 and eGRID2023" for electricity) wait for a pick on the line. The calculation rules version is now `2026-12-28-several-sources-and-plain-residual-mix`, so Verification sign-offs given before it read "changed since signing".

## Accepted sources that cannot be read, initials on notes, and screen wording (flags 41 to 43, 65 and 67, 28 Dec 2026)

No migration or new route. **No figure or count moves.**

- An accepted emission factor source that is not read stays held as before. `methodology_gate` gains `unread` (`{"ef_source_s1": "…"}`, only when there is one), and that sentence replaces "Awaiting Accept …" in `messages`, each category, the lines and the workpaper: the source is not one Sustentra has, its year is unclear, or it is not clear which source is meant.
- Comments gain `author_initials` (see `comments-and-signoff.md`).
- Screen wording: "Organizational boundary approach"; the Evidence tree names each category's own Level 2; messages about facilities point to Methodology review, not Setup.

## Green-e is read only from the residual mix's own name (28 Dec 2026)

No migration or route. Green-e is read from the residual mix's own name, in its common written forms. Certificate and tariff wordings that do not say "residual mix" are ignored. An accepted Scope 2 row that mentions a residual mix and can't be read as the 2025 Green-e residual mix (another year, European or AIB, "not available", a second source in the same row) leaves **market-based electricity empty**, never on another row's source; location-based and Scope 1 are unchanged. The reason is in `ef_sources.scopes.s2.residual_unread`, the market-based category's `details.residual_unread` and the comparison's `message`. Certificates that cover all consumption still give 0. Saved sign-offs read as needing review (calculation rules version).

## Sign-offs after eGRID2023 and Green-e (PRO-151, PRO-154, 28 Dec 2026)

The calculation rules version is now `2026-12-28-egrid-and-green-e`. Verification sign-offs given before it read "changed since signing" (`calculation rules`), on every engagement, whether or not a figure moved.

## The 2025 Green-e residual mix is loaded (PRO-154, 28 Dec 2026)

No migration, no new route, field or flag. **No figure moves for an engagement that has not accepted Green-e**, and no company wording names a different source than before.

- `ef_sources` (`GET /reference/recalculation`): `green_e_residual_mix_2025` is `available: true` (`dataset`, `source_file`, `source_sha256`, `stationary_fuel_count` 0). It is the "Adjusted System Mix" rate of the 27 eGRID subregions, lb CO2 per MWh. A factor is cited "2025 Green-e Residual Mix Emissions Rates (2023 Data), page 2, row 4" (PDF page, row of that page's table).
- With Green-e accepted for Scope 2, market-based electricity not covered by certificates reads it alone: CO2 has a figure; CH4, N2O and the CO2e total are `null` (never 0, never eGRID's), flag `no_residual_mix_factor`, and so are the Scope 2 market-based and market-based inventory totals. Certificates covering everything give 0. Location-based never reads it. A region picked on a line moves the residual rate with it. A region it has no rate for ("US Average") stays `null`.
- It is never a calculation line's source: not in a line's `ef_source` choice or in `ef_sources.options`. Green-e accepted with no location source (Hub or eGRID2023) leaves electricity empty.

## eGRID2023 electricity factors are loaded (28 Dec 2026)

No migration, no new route, field or flag. **No figure moves for an engagement that has not accepted eGRID2023.** One that already had it accepted for Scope 2 now gets figures where they were empty.

- `ef_sources` (`GET /reference/recalculation`): `egrid_2023` is `available: true`, with `dataset` "eGRID2023", `source_file`, `source_sha256` and `stationary_fuel_count` 0. It supplies `electricity_location` only: the 27 subregions' total output rates (lb/MWh) of sheet SRL23.
- A factor is cited "eGRID2023, sheet SRL23, row 21" (trace `SourceRef`: `dataset` "eGRID2023", `table` "sheet SRL23", `row` the Excel row, `edition` "2023").
- eGRID2023 alone: electricity is worked location-based, and market-based for the part certificates do not cover. Steam and heat stay empty. With the Hub also accepted, the electricity line waits for a pick (`ef_source` choice); steam and heat use the Hub. An accepted Green-e residual mix still never falls back to eGRID.
- A facility whose grid region is "US Average" has no eGRID2023 factor: its figure and the electricity totals are empty, with a `grid_region` item saying so.
- Fuel lines do not list eGRID2023 among their source options unless it is accepted for their scope.
- Free text naming eGRID and another loaded source that is not the Hub or Green-e (40 CFR Part 98) now reads as naming two sources, so it maps to neither; eGRID beside DESNZ, which is not loaded, reads as eGRID2023.

## Several reviewers sign one thing (PRO-79, 28 Dec 2026)

No migration, no new route, no stored row changes. **No figure or count moves.** Details in `comments-and-signoff.md`.

- A second person's `sign` adds to the first; `409 already_signed` is only for the same person again. `cancel` takes back one's own only (`409 not_signed` otherwise; before, anyone could cancel).
- A `calc_line` keeps one signature: another person's `sign` replaces it only once it needs review again.
- Activity log: sign-off events name the page; a summary document's read "accepted / undid the accept of / signed off / cancelled the sign-off of <file>", and `target_type=summary_document` filters.
- Sign-off states gain `signatures`. The workpaper's Sign-offs sheet has one row per reviewer.
- A cancel of someone else's sign-off saved before this still counts.

## Accept and sign-off on summary documents (PRO-62, 28 Dec 2026)

**Migration `0064_summary_document_signoff`** (add-only: one more `target_type`; the downgrade is refused once such events exist). **No figure or count moves.**

- `POST .../signoffs`: `target_type: "summary_document"`, `target_key` the document id, and a new optional `role` (`"reviewer"`, default, or `"preparer"`). `preparer` is the document's Accept and `action: "cancel"` its Undo accept; it writes no value review decision. `422 invalid_role` elsewhere; `404 document_not_found` when the document is not in Summary documents and workbook for this user; `409 document_not_accepted` for a sign-off with no standing Accept.
- `GET .../signoffs` lists reviewer sign-offs only (`history` lists both roles). New `stale_parts` codes: `reading`, `accept`.
- `GET .../evidence-tree`: each `blocks.summary[]` row has `accepted_by_preparer` (`{by, initials, at}` or null).
- An Accept stands while the document reads as it did (its type and values as read). Read differently, it lapses and can be given again; the sign-off then needs review again, as it does when the Accept is undone or given again. Moving folders, moving out of the block and back, and withdrawing and restoring keep both (the sign-off reads as needing review while the document is not in the block). A replacement is another document and starts with neither.
## Facility list: an exclusion written as a sentence (PRO-142, 28 Dec 2026)

No route, field or migration changes. A facility the company marks out of scope is left out of the suggested facility list also when "Regions or specific facilities excluded" names it in a known sentence ("Boise Storage Annex is leased to a tenant that controls its operations."), not only as "Name (reason)". Any other sentence keeps the facility in the list, as before.
## A printed subtotal is no record of its own (PRO-142, 28 Dec 2026)

No migration, no new route, field or flag. A document already read keeps what is stored until it is read again.

- A record only Sustentra's AI found, with no meter of its own, whose quantity is exactly the sum of two or more records of its site (or of the whole account) with the same end date, is the document's printed total when the document also prints that figure on a total line (total words, or the site's name with "usage" or "consumption", and nothing else but a unit, energy word or money): it is not a record, and the read's summary names it. The records it adds up then carry no `possible_double_count` for sharing its days, unless another record still holds the figure.
- It stays when a reviewer has decided on it, and when the sum is not exact or neither the site nor one account is known: then the records it may repeat are flagged `possible_double_count`.
- A record missing its start or its end overlaps a period its one date falls in.

## Initials from Setup on every stamp (PRO-76, 28 Dec 2026)

No migration, no new route. New fields only; no stored figure or decision changes.

- `GET`/`PUT .../documents/{document_id}/record` and its `accept`: `accepted.initials`.
- `GET .../calculation-lines/{line_key}/schedule`: `accepted_values.rows[].accepted_by.initials`, `rows[].saved_by.initials`, `history[].actor_initials` (not on the `extracted` entry).
- They are the initials Setup gives the person (found by e-mail, else by exact name), else worked from the name. An Accept stores them, as a sign-off does; an earlier Accept is looked up when read.

## A gas table in CCF and therms is one quantity a row (PRO-144, 28 Dec 2026)

No migration, no new route, field or flag. A document already read keeps what is stored.

- A table giving each row's usage in a volume (CCF, Mcf) and in energy (therms, Dth) is one record a row: the energy figure is the quantity and the volume is the existing `alternate_quantity`. Only where the table proves they are one usage: the printed factor holds on every row, or one heat content does.
- Only two unit columns are handled, one volume and one energy. A table with more of either is read as before.
- Before, each row could be read twice, once from each column, and the document's total added both.
- On such a table the site is the name printed at the start of the service address, where the only other name is the customer's.
- A table that does not prove it is read as before.

## A bill's meter table is read per meter (PRO-144, 28 Dec 2026)

No migration, no new route, field or flag. A document already read keeps what is stored.

- A table of meter, readings and kWh used gives one reading per meter, each with its meter number; a printed total is not one of them. The document's record is their total. Two such tables, each under its own site name and address, give each meter that site's name, address, account and dates.
- Before, such a bill could be read from its usage-history table, or as one site's subtotal.
- The table is used only where the usual read is whole and off. Unchanged: a bill held today; one already read as each meter or their total; one with figures in thousands, spaced for thousands or "x 1000"; a meter table with any other column (site, address, account, dates); and one with usage the meter table does not account for. With two meter tables, a bill that labels its site ("Service address") or a pay-to or mailing address is also read as before.
- On such a bill a facility or supplier is no longer taken from a charge or payment line printed level with a side column; it is left empty.

## A usage row with no quantity no longer ends the table (28 Dec 2026)

No migration, no new route, field or flag. **This changes numbers on purpose** for a file read again.

- Fixed: in a usage table with dates, one row with a blank or unreadable quantity ("n/a", "-", "TBD", text) ended the read. Every later row was left out, a second site too, with nothing said. Gas, electricity and steam.
- Such a row is now a record with an empty `activity_quantity`, flagged `field_not_found`, with its own period, site and unit. The rows after it are read.
- The document's record has no quantity (`quantity_gap: number_missing`) until a person enters it, and Accept answers `422 record_incomplete`. "Accept all" takes the other rows; the recalculation lists this one in `awaiting_review` and the line's schedule shows its period with an empty quantity.
- A quantity cell such as "1,2 34" or "see note 3" in such a table was read as 1.2 or 3. It is now empty.
- Fleet and refrigerant readers, and tables with no date or month on each row, read as before.
- A document already read keeps what is stored. It changes only when someone reads it again.
- Past such a row, reading goes on only to rows like the ones before it: date cells holding only a date, the same columns filled, no line about money, no period that site or meter already has, no earlier year. Anything else ends the table, as a blank did.
- **A decision follows its record when a file is read again (PRO-135).** Each decision is matched from the stored read it was made on to the latest read, by the record's own cells that agree (sheet and cell, or page and position); a value the newer read found elsewhere on the page does not count against the others, and a match whose hint and period both differ is refused. A value shared by records (a fuel or unit from a header) follows its record. A record that cells cannot tell is matched by its hint and period, or by figures that agree with exactly one record, a quantity among them; it never takes the match of a record matched by its cell. The read a decision was made on: the served items carry `read_at` (when their read was stored), the page sends it back with the decision, and every saved decision keeps it in `candidate_snapshot.read_at`; a value that names no read of the document is ignored. A decision saved without it was made on the last read stored before `reviewed_at` if that read shows its value at the same place, else on the newest read that does; on a document with one stored read, on that read. A decision whose record cannot be told applies to no value and the existing "Review it again" note shows. A decision made on the latest read is matched by its candidate id as before, so on a file not read again nothing changes. A value added to a read record follows that record; a record added by hand keeps its own identity whatever else is added or deleted.
- This applies to stored decisions as soon as it is deployed, on documents already read more than once.
- Missing months: a month is covered only by a record with a quantity that counts, not by an empty, rejected or "needs more evidence" one. **This changes findings on stored engagements** at once: a month with only such a record is now reported missing.

## Every number on a line that mixes units or fuels can be edited (PRO-128, 28 Dec 2026)

No migration, no new route. **No figure moves on deploy.** Details in `verification.md`, "A line of several parts".

- On a stationary or mobile line with two or more parts (a fuel in one unit), each part's input and choice ids end in its tag, the first part's too: `activity.total#natural-gas.scf`, `unit_conversion#…`, `ef.CO2#…`, `ef2.CO2#…`, `hhv#…`, `cc#…`, `equation:CO2#…`, `hhv_source#…`. The plain ids are no longer served on such a line (a `POST` to one is `404`). `share`, `gwp.<gas>` and `ef_source` are the whole line's and keep their names. A Step 1 record is `activity.total#<tag>/<row id>`. A request's `inputId` takes `#`. A one-part line is unchanged. `#` is sent percent-encoded (`%23`).
- Those inputs read `decidable: true`, take `edit`, `accept`, `reject` and `revert`, and the preview route. Line, category and Scope 1 totals follow. While a part has no figure, the line and Scope 1 have none.
- Each part has its own heat content. The messages no longer send a part's bills to their own calculation line, except where the part can take no heat content.
- A decision stores its part and is never used for another one. Its part gone, it is in `decisions.not_applied`; back, it applies again.
- The workpaper export says "CH4 and N2O are not calculated for some records" (was "vehicle data missing for CH4/N2O").
- Decisions saved before give the figures they gave. One made on a one-part line stays on that part when another arrives (before: listed as not applied).
- A decision saved before gives the figure and the status it gave, before and after any change to another input. One exception in words only: where the line's working could not be built (an equation picked on a mobile line that then got a second fuel), it now is, so the pick reads applied; the figure is the same.
- A company value saved under the plain id stays shown, on the first part's input.
- The company's activity and total for a line of several parts are compared with the line only, never with one part. While one part is calculated, it is compared as before. A difference is shown only between figures of one unit and one column, on every line, as on a line of one part.
- A mobile line of more than one fuel names the fuel in its Step 1, Step 2 and per-gas headings ("Activity data (Diesel Fuel, gal)", "CO₂ (Motor Gasoline)").
- Category gas masses: a mobile part whose records count at different shares keeps each gas at its own records' shares.

## A single date is the only date of a record (28 Dec 2026)

- A date an Accept left out of a record (the end of a period turned into one date, or the transaction date turned into a period) is gone for every reader: the Evidence tree, the line schedules, the request files, the data checks and the mobile period use only the dates that are left.
- Records where the read found no transaction date are now dated by the accepted period.
- After a re-read gives a left-out date another value, the record shows the dates the read has now, never the edited date beside the read's other one, and never an end before its start (a read whose own end is before its start shows the start alone).
- No stored value changes, no counted figure changes by itself, and which decision still holds after a re-read is as it was. One thing follows from the dates: "Accept all" now takes a mobile record whose accepted period dates it, where it was left out as having no date.

## A value added by hand stays hand-added after Correct, Accept or Reject (28 Dec 2026, PRO-138 follow-up)

No migration, no new route or field. No stored figure changes, and no stored decision is rewritten.

- `PUT /evidence/{evidence_id}/fields/{field_name}/review` on a value a reviewer added (`...::added-...`) now stores `reviewer_entered`, `added_by_reviewer`, `added_record`, `entered_group` and `reviewed_location` from the decision it replaces. The request cannot set them. Its audit event stays the edit, acceptance or rejection it is.
- A decision stored without them gets them when read, from the earlier decisions on the same candidate (`GET` reviews by document, engagement, evidence and latest; `POST` and `DELETE` added-values).
- So `DELETE /documents/{id}/added-values/{review_decision_id}` also takes back the corrections made to a value together with the value. A review of a value removed in the meantime answers `404 {"detail": "Added value not found."}`; before, it was saved and counted again.

## A unit typed on a field that has none can be cleared (28 Dec 2026, PRO-138 follow-up)

No migration, no new route or field. No figure changes.

- The `422` for a value sent with no unit now applies only to a field that has a unit: a quantity field that lists units, or one the read gave a unit. On any other field, sending none clears a unit stored there by mistake.
- A value added by hand on a field that has no unit no longer falls back to the unit it was first added with once that is cleared.

## A quantity in a unit the calculation cannot read is not accepted (28 Dec 2026)

No migration, no new field. No counted figure changes; values accepted earlier are left as they are.

- `.../record/accept`: 422 `record_incomplete` naming `quantity.unit` / `quantity_second.unit` for a unit no unit is read in, and on electricity for anything but kWh or MWh.
- The review `PUT` and `added-values`: 422 `The calculation can't read this unit. Correct the unit first.` for the same, on accept and on correction. Accept all leaves it, `invalid`.
- The document panel says the same sentence for such a box (marked as before); an empty unit keeps "A required field is empty."

## Undo accept does not take back an Accept the person has not seen (28 Dec 2026)

No migration, no new route. No counted figure changes by itself.

- `.../record/undo-accept` takes an optional body `{ "version" }`. With an older version it answers 409 `record_out_of_date` and takes nothing back; the page reads the record again and says the document changed. A page that sends none works as before.

## An accepted single date is counted (28 Dec 2026)

No migration, no new field. **A counted figure changes by itself on deploy.**

- A stationary or electricity record accepted with a single date was accepted and counted nothing: the end date the reviewer had taken out of the record was still waited for, and no screen offered it. It is no longer waited for, and no date is taken from it. Records accepted that way earlier count from the deploy, dated by the single date.

## An Accept of a single date on a split document takes hold (28 Dec 2026)

No migration, no new field.

- A record of a document split over two sites, switched from a period to a date: `.../record/accept` answered 200 and the record stayed not accepted. It is accepted now.
- One rule changed for this: a decision with no record key is compared to the read by the sides of the period that were decided; a side nobody decided is no sign of a re-read. A decision made before this deploy that was wrongly set aside for that reason applies again.

## Accept all leaves a document with a saved edit that isn't accepted (28 Dec 2026)

No migration, no new route. No counted figure changes by itself.

- `.../documents/{id}/accept-all` (preview and POST): when the document's record holds a saved edit that isn't accepted and gives another value than the document, nothing of the document is accepted. Each value that would have been is in `skipped` with the new reason `edit_not_accepted` ("with a saved edit that isn't accepted"). The edit stays.
- A POST whose `expected_count` was taken before the save answers 409 `count_changed` with `current_count: 0`.
- An edit equal to the document's values holds nothing.

## A fuel log accepted as its record keeps each record's vehicle data (PRO-97 with PRO-124, 28 Dec 2026)

- While a document's accepted total is the sum of its records, CH4 and N2O take vehicle type, model year and distance from each record in it, the same result as accepting them one by one; a record lacking one is named in `vehicle_data` as before.
- A vehicle type or model year a reviewer typed on the record applies to every record in it.
- A total a reviewer changed so it no longer equals its records has no CH4 or N2O: `vehicle_data` item `vehicle_data:<fuel>:changed_total`. CO2 is unchanged.

## Every vehicle line takes each record's own vehicle data (PRO-97, 28 Dec 2026)

- CH4 and N2O come from each record's vehicle type, model year and distance on every vehicle line made from now on: Company-wide, suggested, named, and a reviewer's facility line (before: a reviewer's facility line had none). Only a Setup vehicle group's line keeps the group's figures.
- A vehicle line that was there when migration 0062 ran (`lines_before_0062` now also holds `line:<key>` entries) keeps what it had: a Setup group's CH4 and N2O where the fuel has one, else none. With none: the `vehicle_data` open item (`vehicle_data:<fuel>:earlier_lines`, no advice to add anything), line flags `ch4_n2o_need_vehicle_data` / `ch4_n2o_not_calculated`, rollup gap `vehicle_data_missing`; never `ch4_n2o_need_vehicle_groups`.
- A document moved off such a line takes its own data; moved onto it, its CH4 and N2O are not calculated.

## A document's records on different planned lines are not one total (PRO-124 with PRO-97, 28 Dec 2026)

- When the line plan puts a document's records on different calculation lines (two meters, two named trucks), the record's shape is `separate`, as for records at several facilities: nothing is added up and each line gets its own records. No field changes.
- A total accepted before such a split stops counting and its records wait for review again. A suggestion run cannot cause this: it leaves a fuel with accepted values as it is.

## A line of two parts counts each part at its own share (PRO-97 with PRO-132, 28 Dec 2026)

- A Company-wide line whose heat content fills its second part multiplied both parts by one blended share, weighted with the figures before a change. Each part now takes the share of its own records, in the line's total, `results.share_adjusted`, the category's gases and totals, and what a GWP entered on the line changes. `consolidated_share_pct` is the two weighted by their CO2e.
- A share entered on such a line stays applied after the heat content is saved. No field changes; lines whose records all count at one share are as before.

## Screens for Company-wide lines, and vehicle groups leave the screens (PRO-97, PRO-113, 28 Dec 2026)

- Supporting documents: a "Company-wide" line is its own row (contractual instruments still sit under the instrument type). "New calculation line" offers Company-wide, the facilities or a typed name (`custom`, sent without `anchor_id`); biogenic, steam, heat and cooling offer the facilities only.
- When the tree has `line_suggestion: {state: "ask"}`, a writer is asked once: Yes calls `.../evidence-lines/suggest`, Not now `.../suggest/dismiss`.
- No screen adds, edits or removes vehicle groups any more. The API still accepts `recalculation.vehicle_groups`; groups already saved are sent back unchanged.

## Calculation line suggestions run (PRO-97, 27 Dec 2026)

- New: `POST .../evidence-lines/suggest` and `.../evidence-lines/suggest/dismiss`; `GET .../evidence-tree` has `line_suggestion: {state: "ask"}` when there is something to ask (absent otherwise). See supporting-documents.md.
- The first suggestion runs after the automatic read of the summary documents. A fuel or energy type with reviewer work keeps its lines.
- New audit event `line_suggestion` ("Calculation line suggestions" in the activity log); AI usage under the feature `line_suggest`, within the monthly limit.

## Existing engagements keep the lines that hold reviewer work (PRO-97, 27 Dec 2026)

- Migration 0062 adds the column `engagements.lines_before_0062` and writes to it, for each existing engagement with reviewer work, a list of `<category>:<level2>`: a company figure, a factor-source pick, a line decision, a sign-off, note (on a line or one of its calculation boxes), finding, request or task naming a line, a line a reviewer made or deleted, a chosen placement or facility, or an accepted or edited value (the fuel of that document). The list is not part of `settings` in any request or response, so a settings save from before or after the upgrade neither drops it nor is refused for it. An engagement the migration cannot read keeps all its lines, and only its id is logged.
- The calculation-rules version changes, so existing sign-offs read "changed since signing": two totals can differ from before: CH4 and N2O of a company-wide vehicle fuel come from each record's own vehicle data (for example one truck fuel line from 10.21 to 10.315 t CO2e), and the facility shares of PRO-121 apply record by record.
- A Level 2 listed there keeps its lines (per facility or per vehicle group), so its keys, figures, counts and sign-offs do not change. A later line suggestion splits it like any other. Every other Level 2 has its Company-wide line.
- Nothing saved is rewritten (this replaces the earlier plan to move saved document placements onto the company line).

## Two narrow cases after the second review (PRO-97, 27 Dec 2026)

- A company-wide electricity line whose consumption, a 0% facility with no grid region included, adds up to 0 or less shows the `negative_activity_total` item instead of failing the recalculation. A market-based figure that cannot be calculated is an open item, never an error.
- A Setup non-road group that used all of a fuel follows edits on the fuel's other lines also when its own line holds no record.
- The mobile category no longer carries `ch4_n2o_need_vehicle_groups` when its CH4 and N2O come from each record.

## The Company-wide line is the default (PRO-97, 27 Dec 2026)

- **Default line:** one "Company-wide" line per fuel, electricity and refrigerant (`<scope>:<category>:<level2>:company`) unless the company's line plan splits it. Biogenic burned on site, steam, heat and cooling stay one line per facility; vehicle biofuel is company-wide. A vehicle fuel that a Setup vehicle group uses stays on the group's line while Setup has vehicle groups.
- **Split Level 2s:** a facility line takes the records placed on its facility; a named line takes the records that name one of its members. A record that no line, or more than one, names is in Unassigned supporting evidence.
- **Figures:** a record with no known facility, or a vehicle record no group uses, was in General or left out; it now counts on the company line (and so falls under its category's lock).
- **Mobile lines on a facility** give their fuel type again.
- **Migration `0062_company_wide_lines`:** `workpaper_items` takes the kind `line_plan`, and existing engagements keep their reviewer work (entry above). Migrate, then swap containers.

## Second fixes after review (PRO-97, 27 Dec 2026)

- **Certificates:** a 0% facility with no grid region still has no figure and no question, but its MWh stays in the total the certificates are divided by, so the market-based total is the same with or without its region. `details.uncounted_mwh` on the market-based category says how much that is.
- **A Setup non-road group that used all of a fuel:** its CH4 and N2O follow the change in the fuel's total gallons, whether the reviewer edits its line or another line of the same fuel. A group with its own fuel figure does not move.
- **A gas no record gives:** its data point (`comparisons` `scope1_ch4` / `scope1_n2o`) has `recalculated`, `difference` and `difference_pct` null, `reason: "partial_total"`, and `status` `incomplete` (a figure was reported) or `not_reported`. The mobile category's total steps for that gas have `result: null`.
- **Dashboard:** a vehicle line whose CH4 or N2O is empty because no record gives it keeps its CO2e and its total step. A gas with a working and no factor still leaves no total.
- Lines worked from records no longer carry `ch4_n2o_need_vehicle_groups`.

## CH4/N2O and shared-line fixes after review (PRO-97, 27 Dec 2026)

Figures that change:

- A reviewer's change to a non-road record's fuel, or to a line's activity total, now moves its non-road CH4 and N2O (before: CO2 only). The same applies to a lone Setup non-road group that used all of the fuel; a group with its own fuel figure does not move.
- A CH4 or N2O no record gives is `null`, not 0: the mobile category (`total_mass_t`, `total_co2e_t`, its lines), Scope 1 when nothing else gives the gas, the roll-up's gas and category nodes, the workpaper, and a mobile calculation line with no CH4/N2O working. This includes engagements with no vehicle groups.
- A facility at 0% with no grid region no longer empties a shared electricity line or Scope 2, and asks for no region.

No figure changes:

- A shared line holding a bill with no share is `inputs_incomplete`; a held electricity line's `consolidated_share_pct` is `null`.
- Under Operational or Financial Control, bills naming no facility get a `needs_input` item (`consolidated_share_no_facility:<line key>`).
- Refusals name the right remedy; `line_mixes_shares` answers `mixed_line`.
- The screen shows a line's share to two decimals.

## Mobile CH4 and N2O from each record's vehicle data (PRO-97, 27 Dec 2026)

Changes figures only where a mobile record sits on a company-wide line, a named line or a facility line of the plan.

- Such a record is worked from its own reviewed `vehicle_type`, `model_year` and `distance` (mi or km): on-road distance x factor (Eq. 4), non-road the record's own fuel x factor (Eq. 5). The vehicle type must match exactly one factor row for the fuel (the leading fuel word of the table's gasoline types may be left out).
- When a fuel has such a record, all of the fuel's CH4 and N2O come from records, and Setup vehicle groups of that fuel are not used (`needs_input` `vehicle_group`, "not used").
- Records lacking the data: one `needs_input` item `kind: "vehicle_data"` per fuel; line flag `ch4_n2o_need_vehicle_data`, `inputs_incomplete`, rollup gap `vehicle_data_missing` (`affects_total`). A line with no record that has the data shows `null` CH4 and N2O (mass and CO2e), never 0.
- New line flags: `per_record_vehicle_data`, `ch4_n2o_need_vehicle_data`, `ch4_n2o_not_calculated`.
- On a mobile line holding records at different shares, a reviewer's input change is not applied (`line_mixes_shares`).

## Calculation line keys and gates, after review (PRO-97, 27 Dec 2026)

No figure changes.

- A line a user names (`anchor_kind: "custom"`) is keyed `...:own-<name>` (`-2`, `-3` when a stored, renamed or deleted line has the key; deleted ones are kept in the server-owned setting `retiredLineKeys`). Its label must differ from every line shown under its fuel: `409 That line already exists. Use the existing line.` on create and rename.
- `custom` lines are refused (422) under contractual instruments, steam, heat or cooling, and biogenic.
- A company line's label is always `Company-wide`; renaming one is `422`. A null character in a name is `422`.
- Names that differ in a dropped character or a minus sign no longer share a key, and a name has the same key however its accents are encoded.
- The verification sign-off's settings fingerprint counts only `calculationLines.levels`, and only when it has some.

## Company-wide and named lines: each bill keeps its own share and grid region (PRO-97, 27 Dec 2026)

A calculation line that holds several facilities' bills (Company-wide, a group the documents named, or a line a user typed; never a facility line or a Setup vehicle group):

- `consolidated_share_pct` is the effective percentage (`results.total_co2e_t / results.sum_co2e_t`). `consolidated_share_source` is `{"kind": "per_bill", "field": "consolidation_approach", "approach": ...}` once an approach is accepted.
- A bill with no known facility counts in full, except under Equity Share: it is not counted and a `consolidated_share_unmapped` item with `facility_id: null` and `key: consolidated_share_unmapped:<line key>` says so.
- No `moved_across_share` item for records on these lines.
- Electricity has one calculator run per facility: `step3.gases` holds one row per gas and run, and `step1.total` covers all of them. A record changed on the panel changes its own facility's run. The line's activity total cannot be changed (`line_mixes_runs`).
- When one of its facilities has no grid region, the line has `results: null` (`status: calculation_failed`) and the purchased electricity categories and Scope 2 totals are null, never the other facilities' part.
- A record changed on a fuel line moves the line's share with it. On a refrigerant or steam line holding different shares, one record cannot be changed (`line_mixes_shares`).

## Calculation line plan and new anchor kinds (PRO-97, 27 Dec 2026)

No migration, no new route. No figure and no existing line changes.

- New server-owned setting `calculationLines` (its own 256 KB cap). Nothing writes it yet.
- A line's `anchor_kind` may also be `country`, `entity`, `grid_region` or `custom`.
- `POST .../evidence-lines` accepts `custom` lines, and `company` lines for stationary, mobile, fugitive, process and electricity.

## A value is never saved without its unit (28 Dec 2026, PRO-138)

No migration, no new route or field. No stored figure changes.

- `PUT /evidence/{evidence_id}/fields/{field_name}/review` (`edited`) and `POST /documents/{id}/added-values` answer `422 {"detail": "This value was corrected with another unit. Reload the page, then enter it again with its unit."}` and store nothing when the value is sent with no unit (missing, empty or blank) and the correction standing on it has another unit than the read's. A unit left out means the read's, so 1,048 sent bare over "1,047 therms" counted as 1,048 MMBtu.
- A first correction with no unit is still taken (pages opened before this release send that), as is one after a correction in the read's unit or after a rejection.
- The page now sends the unit on screen with every correction, so `reviewed_unit` is stored where it was `null` before for a correction of the number alone. A later read in another unit can't change what the number means.

## A file keeps its name in any script, and a long name opens (28 Dec 2026, PRO-136)

No migration, no new route, no new field.

- `file_name` of an upload keeps letters, digits and marks of every script (before: only A to Z and 0 to 9, so "Счёт.pdf" was stored as `_.pdf`). Spaces, brackets and other punctuation are still `_`; invisible formatting characters, those that turn the reading direction among them, are dropped. The same holds for e-mail attachments and the parts of a split file. **Names already stored as `_.pdf` stay so: the original was never kept.**
- A download or preview of such a name carries it as `filename*=utf-8''…` (RFC 5987).
- A name too long for the server's disk (over 255 bytes) no longer answers 500 on reading, preview, pages or download, including for files already stored.

## An autosave no longer takes back a colleague's Accept (28 Dec 2026, PRO-134)

No migration, no new route, no new field. No counted figure changes.

- `version` of `.../documents/{id}/record` now also changes when the saved record changes and when an Accept is made or undone (before: only when the values it is built from did).
- `PUT .../record` with a `version` from before a colleague's Accept is refused (409 `record_out_of_date`, nothing saved). With the version of the accepted record it takes the Accept back, as before. After Undo accept the earlier version is current again.
- `POST .../record/accept` with a `version` from before a colleague's save is refused the same way, also when that save has been accepted since. A repeated Accept of the same figures still answers 200.
- A page open across the deploy sends the old form of `version`: where a saved record or an Accept exists, it is refused once and reads the record again. Nothing typed is lost.

## A bill's main quantity box holds the quantity that counts (28 Dec 2026, PRO-131)

No migration, no new route. **No counted figure changes**, including records accepted earlier.

- A quantity unit printed or typed as "Therms", "THERM", "mmbtu", "kwh", "Ccf" or "cu ft" is read as that unit when deciding which of the two quantities counts and which fuel a typed propane is. A review decision whose quantity unit is spelled other than the canonical name carries `unit_by_name: true`; a decision made before has no mark and keeps counting as it did while it stands.
- `GET/PUT .../documents/{id}/record` (and accept, undo-accept): on a bill with two quantities, `record.quantity` is the one that counts and `record.quantity_second` the other; they were the read's first and second. An edit of `quantity` now changes what counts. New `second_in_main`.
- Before a record is accepted, `quantity` holds the one that will count once it is (the two can change places after a save, an added second quantity or a company unit change).
- `PUT .../record` takes `second_in_main`: the answer's value for the boxes being sent (absent: false). When it no longer matches, the save is refused with 409 `record_out_of_date` and nothing is saved.
- While a quantity of the saved record has no number or unit that can be compared (half typed), the two stay in the boxes they were typed in. If Accept would then exchange them, it answers 409 `record_out_of_date` and accepts nothing; the next `GET` shows them that way.
- A record accepted earlier shows the same way. Where a reviewer had edited the box that did not count, the value stays on that quantity, now in the second box.
- `GET /documents/{id}/extraction-result/latest` (and the engagement's review-state batch): a converted `alternate_quantity` item has `printed_unit` ("Therms"), so the page shows "1,037 Therms" as printed, not "103.7 MMBtu".

## The heat content (HHV) is entered in Step 3 of a line that can't be calculated without it (27 Dec 2026, PRO-132)

No migration, no new route. Details in `verification.md`, "A source with per-MMBtu factors only".

- A line waiting for its heat content has its Step 3 and Step 4 blocks in the trace, with `hhv` empty, and its `equation:<gas>` choices. Before, `steps` was empty.
- On a line that mixes units or fuels, the one part that needs a heat content has its own boxes, equation choices and the line's `hhv` input. Before, a saved value was used but listed in `decisions.not_applied`, and it could not be changed or taken back. The message for such a part now says to enter the heat content on the line, not to move the bills.
- With a heat content entered, the working reads activity × heat content × factor (before: the heat content was shown as Step 2's conversion). No figure moves.
- `eq_1` is no longer offered where the source has no per-unit factor.
- Fixed: a heat content for a bill in ccf, Mcf or lb was refused in both units; it is per scf or short ton.
- Fixed: a heat content for a unit EPA has none for was saved, did nothing, and left the line and Scope 1 with a figure that leaves those bills out. It is refused, and `hhv` is not offered there. The line's message there no longer says to enter a heat content or choose another source: "... Enter the quantity as energy (MMBtu).", or on a mixed line "..., or move the short ton bills of <fuel> to their own calculation line." A part's unit in these messages reads "short ton", was "short_ton". One saved before keeps its line as it was until it is reverted.
- Saving a heat content on a mixed line keeps the changes already saved on the calculated part, with the same figures; reverting it gives the line back as it was. It is refused (`409 mixed_line`, nothing saved) when a change saved before this release can't be told to be that part's.
- Each decision on a stationary line now stores the fuel and unit it is for. Nothing to migrate: decisions without it keep their old rules, so no figure moves on deploy. That includes a line with two fuels in the same unit and one heat content: both keep using it. A heat content entered from now on is one fuel's.
- A heat content entered from now on is never used for another fuel that takes its fuel's place on the line; the line waits, and the old value is listed in `decisions.not_applied` (`stale`).
- Fixed: on a line with another saved change (a factor, a GWP), changing an entered heat content, or choosing the bills' (`hhv_source`), was refused with "the decision could not be worked in".
- **Can change a figure, after the deploy only:** a change made on a line with one part is no longer used for another part that arrives later in another unit, when the first part is then waiting for its heat content.
- `CALCULATION_RULES_VERSION` is `2026-12-28-heat-content-after-sf6`: every verification sign-off reads "changed since signing" once.

## A sign-off on a calculation line's supporting documents (27 Dec 2026, PRO-77)

**Migration 0063** (the sign-off target check admits `evidence_line`). No new route.

- `POST/GET .../signoffs` take `target_type: "evidence_line"`, `target_key` a line key. It is separate from `calc_line`, which Accept on the calculation panel signs.
- Signing needs the line to have values with none left to review: `409 line_not_reviewed`. A value marked "needs more evidence" is not reviewed yet; a rejected one is. An unknown line is `404 line_not_found`.
- `GET .../evidence-tree`: each line node has `needsEvidence`, the number of its values marked so.
- It goes stale when the line's accepted values change; `stale_parts` is `["values"]`.
- The activity log and the workpaper's sign-off sheet ("Supporting evidence line") include it.

## SF6 and nitrous oxide by name count under every GWP set; methane as a refrigerant no longer fails the recalculation (27 Dec 2026)

No migration, no new route or field. **This changes numbers on purpose** (AR4 and AR6 for "Sulfur hexafluoride" and "Nitrous oxide"; every set for "SF₆"; methane, which gave no figures at all before).

- A refrigerant written "Sulfur hexafluoride" or "SF₆" is read as SF6 and counts its held GWP. On a record naming one gas, its line key and any GWP entered under the written name are kept.
- A record naming "SF₆" or "Sulfur hexafluoride" beside another gas is now read as "SF6 / …" already is: it asks, on a line named by the whole text, and what was saved on the other gas's line does not carry over (SF₆ / R-410A, 100 lb, AR6: 102.308 t CO2e before, asks for a GWP now). Where the other gas is only the one being replaced, the record counts as SF6.
- When a document is read again, "Sulfur hexafluoride" and "SF₆" are stored as "SF6": the record moves to the SF6 line, and what was saved on the old line stays behind.
- The GWP values were checked against the repo's own transcribed table, not the original documents.
- "Nitrous oxide" under AR4 and AR6 counts 298 and 273, as "N2O" does. Its line key and any GWP entered under that name are kept.
- A refrigerant record written "Methane" or "CH4" no longer fails the recalculation. It counts at the set's non-fossil methane GWP, in the CH4 row.
- `CALCULATION_RULES_VERSION` is `2026-12-28-sf6-after-carried-share`: every verification sign-off reads "changed since signing" once.

## Pages stored rotated are boxed and read as shown (27 Dec 2026, PRO-129)

No migration, no new route or field. A PDF page can be stored rotated (90, 180 or 270 degrees). Where at least half of such a page's short pieces of text (25 characters or fewer: its table cells; all its characters when it has fewer than 6) read left to right once shown, the `bounding_box` of each line is now on the page as shown, and columns are split across the shown page. Pages with no rotation give the same lines and boxes as before. **Known limit:** a page with a wrong rotation, whose table shows sideways, beside about as many short upright labels as the table has cells (14 for a one-meter gas bill) can lose values that are read today. Seen on built test pages only.

A rotated page that does not show upright (the rotate flag is wrong, so the writing shows sideways or upside down) is read as before: same lines, same boxes, same values. Its highlight stays where it was, which is not on the text.

- **New reads of rotated pages that show upright can give different values**: the rules group rows and columns by these boxes.
- A document already read keeps what is stored. It changes only when someone reads it again.

## Methodology review: row names as the sheet words them (27 Dec 2026, PRO-4, PRO-84)

No migration, no new route. Only `label` words change; field ids, group ids, box ids and stored values do not.

- `consolidation_approach`: "Organizational boundary approach".
- `exclusion:inventory`: "Facilities, operations and/or emissions sources excluded from this inventory".
- `exclusion:materiality`: "Sources excluded based on the materiality threshold".
- `calculation:process`: "Process-specific calculations, including tools or models used".
- Field `gwp` and group `gwp`: "GWP source". The `set` part of a GWP row: "Assessment report".
- `entity` rows are still served and stored, and no screen draws them. `POST .../boxes/boundary/accept` no longer accepts them, pending or edited: they are in neither `accepted` nor `skipped`, and a box with only such rows waiting answers `409 nothing_to_accept`.
- A waiting entity row is left out of Sustentra's AI's methodology summary and explanations, and of the workpaper.
- An entity row accepted before this change still carries its equity % under Equity Share. `facility_shares` (on the `GET` and on the list's Accept) has new `carried` (`{facility_id: %}`), and the page shows it in the facility's share box.
- **A figure moves only where two facilities go by one name** (each one's own address in brackets aside) and an old entity row names it: neither takes the carried share by name now, and both are asked for a share.
- Notes on an entity row are listed in `unplaced_notes`, with `target_type` and `label`.
- The calculation rules version is raised (`2026-12-28-carried-share`, which replaces `2026-12-27-facility-list-after-blends`), so sign-offs made before read "changed since signing" (`stale_parts: ["rules"]`).

## A scope with nothing calculated has no figure; messages name where an input is (27 Dec 2026, PRO-130, V2)

No migration, no new route.

- `rollup.nodes`: when no category of a scope is calculated or confirmed absent, `<scope>_total` and its gas rows are `co2e_t: null`, `mass_t: null`, `status: "not_available"`, with `counted_as_zero: []` and `includes_counted_as_zero: false` (they were 0, `complete` or `partial`). `missing` still says what the scope waits for. A real 0 (a 0% share, a category confirmed absent) stays 0. Exception: when refrigerants are the only thing confirmed absent in Scope 1, the scope is still empty, because the fugitive category also holds purchased gases, which are not calculated.
- `inventory_*_total` is null only when neither of its scopes has a figure. With one, it still names the other's categories in `counted_as_zero`.
- `rollup.final_outputs` for those rows: `recalculated` is null, `status` is `no_evidence`, so a reported value is no longer compared with 0. When the scope waits for an input, `reason` is `awaiting_inputs` on the total and on the gas rows its waiting categories emit; a Scope 1 gas no waiting category emits stays `no_evidence`. The Scope 2 HFC, PFC, SF6 and NF3 rows take the reason of their scope's total.
- The workpaper's outcome for a row that waits for an input reads "Waiting on inputs" (was "Could not check (no reviewed evidence)").
- Wording only: messages and sources that named "Recalculation inputs" now name the input's place today (its row on Verification, the facility on Methodology review, or Engagement setup). A chosen grid region's source reads "chosen by a reviewer".

## A share under a control approach counts once it is chosen and accepted (PRO-121, 27 Dec 2026)

No migration, no new route. **No figure moves on its own:** under Operational or Financial Control every facility stays at 100%, as before.

- New `settings.facilities[].controlShare` (`{approach, pct}`): the 0% or joint venture % a reviewer chose under that control approach. It counts after the list is accepted with it under that approach. An Accept under another approach drops it. `sharePct` is the Equity Share % and is read under Equity Share only.
- `facility_shares.rows[]`: `share_pct` is what counts, `entered_pct` the chosen share, which may still wait for Accept.
- `PATCH /engagements/{id}`: send `facilities_rev` with every save. It is opaque: it also carries a mark for each grid region and steam heat content the page was given. In `recalculation.grid_regions` and `recalculation.steam_heat_content` a value sent back as it was given keeps the stored one, a value entered on the page is taken (from an older list only under the id of a facility still in it), and one left out is removed when it is still the value the page was given. Without `facilities_rev`, a stored value stays.
- The open item `not_on_a_line:<category>:facility_not_in_setup` names the facility as the bill does: "3 accepted records not counted in this category: Reno Depot is not in Setup. Add them in Setup."
- `facility_list`: the entity rows are no longer read, and `names_only` is gone. While no document lists a facility nothing is suggested, so an Accept keeps every facility in `settings.facilities`.

## An input entered for a facility stays with that facility (PRO-121, 27 Dec 2026)

No migration, no new route. **A figure moves only where two facilities share a name: each is on its own grid region, and a steam heat content or older grid region saved by that name no longer counts for them.**

- `settings.recalculation.grid_regions` and `steam_heat_content` are keyed by `facilityId`. They were keyed by the name shown, whose "(1)" and "(2)" follow the order of the list, so a value could move to another site.
- `needs_input` items `grid_region` and `steam_heat_content`: `key` is now that id (save under it), and new `facility` is the name to show. The recalculation has new `facility_labels` (`{facilityId: name shown}`).
- A value saved by name still counts while one facility can be meant. Where several share the name it does not: a steam heat content is asked again; for a grid region the ZIP code's is used when there is one, otherwise it is asked. A page opened before the list changed cannot save an old name, or a removed facility's id, back.
- `POST .../facility-shares/accept` also returns `recalculation`. After it, and after a `PATCH` that changes `facilities`, take the server's `recalculation` over.
- A resolved data quality finding stays resolved when its facility's shown name changes.
- Reading a facility list: only the site's own address is used, never a mailing, billing, remittance, email, web or IP address. One name on two tabs or documents whose other columns differ is unread, as is a line dated before the inventory. A tab or hidden tab with a word for a site in its name ("Plants", "Our sites") is no longer skipped for a header like "Plant".

## The company's facility list says which rows it could not read (PRO-121, 27 Dec 2026)

No migration. `GET .../methodology-review` has `facility_list` (see `methodology-review.md`): the facilities read from the company's documents, those it leaves out, and what was not read.

- Every filled row of a facility list is a facility, a header or title, a plain total, or unread. `unread` counts the unread ones and `unread_rows` gives them by file with the text of the first three. While there is one, `excluded` is empty.
- `repeated` counts the rows that name a facility again. One name at two addresses is two facilities, neither excluded, and each `name` shows its address. `listKey` holds the address too.
- A new list matches the accepted facilities by name and address, so an id, a share or a grid region never moves to another site.
- Recalculation adds up two facilities with one name apart. Their category lines are keyed "Name (address)", or "Name (1)" and "Name (2)" without one.
- An entry `Name (reason)` of the exclusions item leaves a facility out only for a reason we know; any other is counted as unread.

## One grid region per facility (PRO-121, 27 Dec 2026)

No migration, no route or shape change. **A figure moves only for a facility whose two stored regions differ.**

- A facility's own region (`settings.facilities[].gridRegion`, set on Methodology review) now wins over a choice saved earlier under Recalculation inputs (`settings.recalculation.grid_regions`), which no screen shows or changes. It was the other way round.
- With no region of its own, the earlier choice still counts, then a ZIP code with a single subregion, as before. `facility_list` gives such a facility the earlier choice as its `gridRegion`, so an Accept that writes its name another way does not lose it.
- A region picked on a calculation line (`choices/grid_region`) works as before. One made while the line used the earlier choice reads `stale` when the facility's own region differs, as for any change of region.
- `grid_region_source` is "set in Setup" when both are stored.
- The calculation rules version is raised (`2026-12-27-facility-list-after-blends`, which replaces the value named in the entries below), so sign-offs made before read "changed since signing" (`stale_parts: ["rules"]`).

## The document's record says which records it holds, and leaves Block 1 alone (27 Dec 2026, PRO-101)

No migration, no new route. Two fields added to every answer of `GET`, `PUT`, `POST record/accept` and `POST record/undo-accept` under `/engagements/{id}/documents/{document_id}/record`:

- `other_records` (`[record_index]`): the document's records the record does not hold. The page no longer works this out from the values.
- `quantity_gap` (`"units_differ" | "unit_missing" | "number_missing" | null`): why the total of several records is empty.

`409 reference_document` is now answered by the record's writes only when every place of the document is Block 1, or the record itself is there (the rule of the entry below, `added_values._guard_writable(per_record=True)`). For a split document the record is the first one outside Block 1, and Accept and Undo accept touch only that one. A draft saved for a record that was then moved to Block 1 is not used for another record.

## A value the document's record leaves out is not counted (27 Dec 2026, PRO-101)

No migration, no new route. **This changes counts on purpose**: after Accept, a bill whose statement date was read said "10 of 11 accepted" for good.

- For a document type that has a record, two kinds of value are no value to review: one the record has no place for (`no_place`, such as `statement_date`), decided or not, and one the reviewer took out of the record they accepted (`taken_out`), while that Accept stands and the read still says the same. They stay stored. They are in no `counts` of the Evidence tree, not in accept-all's `values`, `fields` or `skipped`, and accept-all does not accept them. One rule: `reviewed_evidence.outside_record`.
- New optional field on an item of `GET /documents/{id}/extraction-result/latest`: `outside_record` (`"no_place"` or `"taken_out"`). Absent on every counted item.
- New field on a review decision: `left_out` (`{field name: [values as read]}` or `null`), on the first decision an Accept of a record writes (a mobile record can hold a distance and no quantity).

## The document panel uses the record routes (27 Dec 2026, PRO-100 to PRO-103, PRO-105)

Front end only; no migration, no route or response change. Opening a document calls `GET .../documents/{document_id}/record`; edits `PUT` it, Accept posts `record/accept` and Undo accept posts `record/undo-accept`. `409 no_record_for_type` shows the value by value review in the same panel. `409 record_out_of_date` reloads the record and keeps what the reviewer typed. The Accepted values table reads `accepted_values` of the schedule.

## A record is reference only when it sits in Summary documents (27 Dec 2026, PRO-125)

No migration, no new route. No calculated figure moves. For a document split between Summary documents and elsewhere, the records elsewhere are now treated as any supporting record:

- `value_totals` counts them.
- Accept all and its preview accept them; `409 reference_document` only for a document wholly in Summary documents.
- `POST` / `DELETE .../added-values` allow them; `409 reference_document` for a record that sits in Summary documents, or a value that would be filed there.
- Its row in `blocks.summary` adds `summary_record_indexes`.
- Requests are unchanged: such a document still cannot be replaced by a supporting file.

## GWPs from the GWP Values document; gases named in words; written mixtures (PRO-126/127 review, 27 Dec 2026)

No migration, no new route. **This changes numbers on purpose.**

- Every HFC, PFC, SF6 and NF3 the GWP Values document gives a plain number for now has that AR4 and AR6 value (AR5 stays the Hub's; a gas the Hub lacks takes the document's AR5). They count without a GWP being entered. Blank, `<` and `>` cells still ask.
- One rule for a written name. One gas named, with or without a percentage or purity, is that gas. A listed blend, alone or followed by its own components or a percentage, is that blend. A blend with no make-up held, followed in brackets only by HFCs, PFCs or HFOs, stays that blend. A gas named only as the one replaced ("replaces R-22", "replacement for R-22", "R-22 replacement", "retrofit from R-12", "formerly R-22") is left out. Gases all outside the seven are listed and not counted. Anything else naming several gases is a mixture that asks for a GWP; if it names a CFC, HCFC, halon or hydrocarbon beside a gas that is not one of those or an HFO, an entered GWP is not counted (`refrigerant_gwp_not_used`) and the item says so. One of those latter with no GWP entered is a `refrigerant_record` item.
- HFOs, HCFOs, hydrocarbons and ammonia are not asked about and no longer leave Scope 1 incomplete: like HCFCs they have no line and are listed in `excluded_records` (reason `outside_seven_gases`; data-quality reason `outside_seven_gas`). CO2 and R-744 as a refrigerant stay in the CO2 row.
- A GWP entered under another set gives way to the value held for the accepted set, single gases and blends alike; `refrigerant_gwp_not_used` says the entered one no longer applies. Where no value is held, it asks again.
- Line keys and saved GWP keys are the ones staging made from the written name ("R-116" stays `r-116` while counting as PFC-116), so saved decisions, documents and sign-offs keep their line. Written mixtures are the exception: their key and name are the whole text ("R-404A+507A", "R-32/125 (50/50)").
- `needs_input` items of kind `refrigerant_gwp` carry `not_in_reference: true` when the reference has no value. `refrigerant_gwp_not_used` is built after the lines' decisions, only for a refrigerant that counts, and is in the workpaper's Summary.
- Component GWPs: a value equal to the set's own keeps a Hub blend's GWP. The stored decision basis records `gwp_set`; one typed while the set had no value, under another or no recorded set, is not applied (`gwp_set_changed`).
- A component GWP waiting for the refrigerant's other lines is **saved** and returned in `decisions.not_applied` with `gwp_waits_for_other_lines` (no `409`). A refused component GWP leaves the line's other decisions counted, and a blocked line keeps the typed values in its trace.
- The company side of a fugitive line is worked on the line's GWP whenever one was worked.
- Trace blocks of a gas that is not counted end "(not counted)", as does its line on the workpaper's Working sheet.

## One Scope 1 total (PRO-127, 27 Dec 2026)

No migration, no new route or field. **This changes numbers on purpose**: a gas outside the 7 with an entered GWP (ammonia, a hydrocarbon, a single HFO) is no longer counted or given a line, so it is out of `categories.fugitive_refrigerants.total_co2e`, `scope_totals`, `comparisons` and the workpaper's Summary. It is listed in `excluded_records`.
- A refrigerant whose make-up is unknown, with an entered GWP, now counts in the roll-up too (`gas_split.<gas>.unsplit_co2e_t`). Its HFCs and PFCs are `null` in both `mass_t` and `co2e_t` (gas split, gas nodes, category `gases`, final outputs), and the gas rows carry `reason: "gas_split_unknown"`. The `gas_split_unknown` gap is gone: the totals are no longer open because of it.
- A blend's component GWPs decided on one line now apply only when every line of that refrigerant gives the same component GWPs, the ones outside the total included; otherwise each is returned in `decisions.not_applied` (`gwp_differs_between_lines`).
- `CALCULATION_RULES_VERSION` is raised to `2026-12-27-blends-after-pro-112` (it replaces the values named in the PRO-112 and PRO-117 entries): every verification sign-off reads "changed since signing" once (PRO-117, PRO-124, PRO-126, PRO-127).

## A blend counts its HFCs and PFCs in the accepted GWP set (PRO-126, 27 Dec 2026)

No migration, no new route. **This changes numbers on purpose** (AR4 and AR6 refrigerant blends, and blends holding an HCFC or hydrocarbon that had an entered GWP).

- AR4 and AR6 values of every blend component are loaded (`reference-data/emission-factors/gwp_blend_components.json`, with the document page). A blend's GWP is Σ mass share × GWP of its HFCs and PFCs; HCFCs, hydrocarbons and HFOs never count. AR5 keeps the 2025 Hub's Table 12 value. R-448A (not in the Hub) now counts without HFO GWPs.
- Single HFCs and PFCs that are blend components now have AR4 and AR6 GWPs too.
- A GWP entered for a whole blend holding an HCFC or hydrocarbon is not counted: `needs_input` kind `refrigerant_gwp_not_used` (`key`: the refrigerant) says so. For other refrigerants an entered GWP counts as before.
- `component_gwp.<name>` inputs exist for every component under AR4 and AR6 (and under AR5 for blends holding an HCFC or hydrocarbon), with the set's value; a decided one is used. A refrigerant with several lines takes one only when every line gives the same GWP (`gwp_differs_between_lines`).
- `categories.fugitive_refrigerants.gwp.<gas>` may carry `excluded_per_t` and `components` (additive). `excluded.co2e_t` is the HCFC (and HFO) part of the blends and is in no total.
- Flag `kyoto_share_uses_ar5_blend_gwp` is removed. `gas_split_no_component_gwp` stays, but no blend in today's reference data can raise it.

## Stationary panel, after its review: company share, lines at 0 or less, share of 0, conversions per unit (27 Dec 2026, PRO-112)

No migration, no new route. Totals do not change, except in a stationary, electricity or steam category that has a line at 0 or less. There, the other lines' consolidated shares and saved decisions now count.

- With a share entered on a line that has a company figure, the share-adjusted blocks (`results.gas.*`, `results.gas_total`) are served again. The company side is multiplied by the company's own share. Before, all of them were missing.
- A line at 0 or less (`negative_activity_total`) keeps the company's `reported_total_co2e_t` (was `null`), and `step1.total` has the decisions worked in.
- Such a line, of any type, at a facility with no share serves `consolidated_share_pct: null` (was 0) and no `trace`. Its `status` stays `negative_activity_total`, and its `decisions` and `step1.total` stay.
- `share` on a stationary line takes 0. The line then counts 0.
- `gwp.<gas>` is `decidable: false` with a `why_not` until a GWP set is accepted. Its `stale` message names the two sets.
- A facility with no share: `company.results.total_co2e_t` is `null` (was 0).
- An edit of a Step 1 record whose operator was switched keeps the sign the record has without the switch, so reverting the switch gives that sign back.
- The stationary panel reads `failed_runs[].no_factor` (`why`, `message`): it shows "Not available" with that reason, never a 0 or a filled-in formula (PRO-117's rule).
- While only the GWP set waits, `results.share_adjusted.mass_t` and the trace's share-adjusted mass blocks are served.
- A line that mixes fuels or units: one `conversion` block per calculation, and `step2.runs[]` (additive).
- The masses in `results.gas.*` and `results.gas_total` state their `display`; the numbers are not rounded.
- `CALCULATION_RULES_VERSION` is `2026-12-27-pro-112-after-117` (it replaces PRO-117's value below): a sign-off made before asks to be looked at again, because a line at 0 or less left the totals without a decision.

## Stationary panel: every field editable, credits on any record, notes per box (27 Dec 2026, PRO-112, PRO-114, PRO-109)

No migration, no new route. Totals do not change, except in a stationary, electricity or steam category that has a line at 0 or less. There, the other lines' consolidated shares and saved decisions now count.

- `gwp.<gas>` and `share` of a stationary line are `decidable: true` and take the input decision route. An entered GWP wins over the engagement's set for that line. `why_not` stays where the facility has no share, is outside the boundary, or the line mixes fuels or units.
- A stationary line whose accepted records add up to 0 or less now carries its `trace` and `decisions` (before: neither), so a record can be marked a credit and switched back. `results` stays `null` and no total counts it. Fixed with it: such a line no longer stops the consolidated share, or the decisions, of the other lines of the category.
- A biogenic CO2 has no company figure (`company` absent) when the company gave none; it was 0.
- Every record of a line that mixes fuels or units has its `period` and `operator` (before: only the first calculation's).
- Trace: `box_notes.method` and `box_notes.step3` (see verification.md).
- `GET .../company-workbook` gains `inventory_workbooks`.
- The labels of the `unit_conversion` options read as Claire's sheet writes them: "therms → mmBtu · × 0.1", "No conversion · × 1". Ids and factors are unchanged.
- The line's **Add to request** sends the existing `source.origin: "calculation_line"` with `lineKey`.

## One server count of values, and the accepted boundary approach (27 Dec 2026, PRO-125)

No migration. Additive only.

- `GET /engagements/{id}/evidence-tree` adds `value_totals` (`accepted`, `to_review`), each document value once; a record in Summary documents adds nothing, a split document's other records count. Dashboard, Requests and Findings read it.
- New `GET /engagements/{id}/methodology-review/boundary-approach`: the accepted consolidation approach, or `null`.

## Methane GWP by emission source; blend gas splits use the accepted set only (PRO-119, 27 Dec 2026)

No migration, no new route. No total, category, line or mass figure changes under AR4, AR5 or AR6.

- Methane takes the fossil or non-fossil value by its emission source (`METHANE_ORIGIN`, `emission_factor_loader`). Fossil values are loaded: AR5 30, AR6 29.8 (AR4 has no fossil value and is refused). Every category calculated today is non-fossil, so no number moves. A source not listed raises an error.
- AR4 and AR6: a blend whose split needs component GWPs no longer borrows the AR5 ones. `rollup.categories.fugitive_refrigerants.gas_split.<gas>.groups.<group>.co2e_t`, the gas nodes' `co2e_t`, their `terms[].co2e_t`, the category `gases.<group>.co2e_t` and `candidates.co2e_t` can be `null`. New `gas_split.<gas>.unsplit_co2e_t` (additive) holds the CO2e that counts.
- Flags: `gas_split_no_component_gwp` (new). `gas_split_uses_ar5_ratios` is now raised under AR5 only. `kyoto_share_uses_ar5_blend_gwp` (new): under AR4 or AR6, a blend with an HCFC or hydrocarbon share is still counted up to mass x the Hub's AR5 blend GWP, as before.
- `final_outputs[]` compared in t CO2e with no split: `status: "incomplete"`, `reason: "gas_split_no_component_gwp"`, `recalculated: null`. With no reported value the status stays `not_reported` and carries the same `reason`.

## A missing factor stays empty, and nothing is taken from another source (PRO-117, 27 Dec 2026)

No migration, no new route, no new field on a request. With every factor available on the accepted sources, no figure changes.

- Market-based electricity with a residual mix source accepted for Scope 2 (Green-e): the part not covered by certificates reads that source only, never the Hub or eGRID. A gas it does not give is `null`, not 0. Its values are not loaded yet, so the part is `null`. Flag `no_residual_mix_factor`. Certificates covering everything still give 0. With no residual source accepted, market-based is worked on the accepted Scope 2 source, as before. Steam and heat are unchanged.
- That market-based category stays in `categories`: a gas with no factor is `null` in `lines[].mass_t`, `total_mass_t`, `total_co2e_t`, and `total_co2e` is `null`; the same in `scope_totals.scope2_market`. `ef_sources_used` lists no source for it. `comparisons[]` for `scope2_market_total`: `status: "not_recalculated"`, `reason: "factor_not_available"`, `message`. Roll-up nodes and final outputs that include a missing figure are `status: "incomplete"` with that reason, and their checks have `ok: null`.
- A fuel or facility the accepted source has no factor (or table) for: its category, its scope total and the roll-up of that scope are `null` with the reason in `methodology_gate`, never a total that leaves it out. Steam and heating categories nothing was calculated for are then present in `categories` as `null`, so no Scope 2 total leaves them out. Where the only thing missing is the factor, the reason is `factor_not_available` (not `methodology_not_accepted`) on `methodology_gate.categories.<c>` (`awaiting: []`), `rollup.categories.<s>`, comparisons, roll-up nodes, final outputs and checks. Records that are unreviewed, held or excluded behave as before, and so does the category total beside a heat content outside its range.
- A stationary or mobile line with a run the accepted source has no factor for serves no line total (`null`, never 0 or the other runs' sum). The runs that were worked keep their `step3.gases` rows.
- A line none of whose runs could be calculated (a unit the factor does not take, a heat content outside its range) serves `null` figures, never 0. Totals are unchanged.
- `categories.purchased_electricity_market_based.details.residual_mix: true` (additive) when a residual mix source is accepted.
- Only what is missing is empty. In a scope held only for a factor, a category nothing is missing from keeps its own roll-up total (e.g. `purchased_electricity_total`); the scope, gas and inventory totals that include the held one stay `null`.
- A facility with a 0% consolidated share holds no total back for a missing factor: its share is 0, and `no_residual_mix_factor` is not raised for it. A record counted on a vehicle group's line counts in full, whatever facility it names, so its missing factor still holds the totals.
- The sign-off's calculation rules version is now `2026-12-27-pro-117-missing-factor`, so earlier sign-offs read "changed since signing".
- Workpaper export: a figure that is not there prints "not available" in Working inputs; the unsplit-blend note drops "It still counts in the totals." when the Scope 1 total is empty; the per-gas HFC, PFC and SF6 data points say they are not compared yet.

## No default emission factor source or GWP set (PRO-116, 24 Dec 2026)

No migration, no new route. **This changes numbers on purpose**: nothing is calculated on a source or set nobody accepted.

- Nothing accepted: the source and the set are none. `ef_sources.scopes.<s>.source_id` is `null` with `origin: "none"`; `gwp_set` is `null` with `gwp_source: "none"` and `gwp_label: "GWP set not accepted in Methodology review"`. Figures that need them are `null`, never 0.
- `ef_sources.default` (recalculation), `default_gwp_set` and `ef_sources[].default` (`GET /reference/recalculation`) are removed.
- Each table of a scope is calculated on the only accepted source that supplies it. New fields: `accepted_source_ids[]` on a scope, `message` on a table.
- An accepted source that is not loaded is never replaced: `"<name> isn't available in Sustentra yet."`
- Several accepted sources for one table: the figures stay empty until the reviewer picks one of them on the line (`choices/ef_source`). Flag `ef_source_not_picked`, `needs_input` kind `ef_source_not_picked` (`line_keys`). The choice now also appears on mobile, electricity and steam lines when there is something to pick.
- A line's pick counts only when it is an accepted source (flag `ef_source_not_accepted`); other sources are unavailable options.
- Mobile combustion reads the accepted Scope 1 source (it always read the 2025 Hub before). `ef_sources_used` follows.
- A line's `ef_source.id` and `scope_default` are `null` when there is none, with `message` saying why.
- A mobile line with nothing calculated because the accepted source has no factor for it serves `null` figures, not 0 (`failed_runs[].no_factor`, additive).
- A facility whose electricity or steam lines pick different sources is not calculated, and `needs_input` `ef_source_not_picked` says why. Its `category` is the roll-up source (`purchased_electricity`, `purchased_steam`, …).

## Assigning a document or a line no longer answers 500 (27 Dec 2026, PRO-60)

No migration, no route or shape change. `POST /orgs/{org_id}/tasks` with a `document` or `line` target now reads the engagement's stores in the caller's organization. Before, no S1 scope was bound on the task routes, so with the Postgres stores the request failed with 500.

## Supporting documents: row buttons and small fixes (27 Dec 2026, PRO-57, 60, 61, 65, 66, 67, 81, 89, 106, 110)

Frontend only: no route, field or number changes. The data point review's **Add to request** sends the existing `source.origin: "calculation_line"` with `lineKey` (see `requests.md`); **Assign to…** is gone from that header only; document menus keep it. The tree's "Set aside" fold is called "Excluded documents".

## One record per document: the document's total (27 Dec 2026, PRO-124)

No migration, no AI call. **This changes numbers on purpose**: a document with several usage figures for one facility and one fuel is one record holding their total, once its record is accepted.

- `GET`, `PUT .../record` and `POST .../record/accept`, `/undo-accept`: the record of such a document holds the total and the whole period; records on several facilities or fuels are never added up. New in the answer: `can_undo_accept`, `counted_in_total` (the read's records counted in the accepted total), `version`; `fields.level2`. The `PUT` takes an optional `version`, and Accept an optional body `{ "version" }`: `409 record_out_of_date` with `fields: []` when the document's values changed since.
- `fuel` is the document's Level 2 (Scope 1 only, `null` for electricity); one shared Reference information list; `distance` is read; a model year is four digits (`422 value_invalid`).
- Accept is one transaction. The total is saved as decisions of its own (`document_total`), never on a read value, so Undo accept leaves the read's values as they were. A re-read, an added record or a Setup change that alters what was added up ends the accepted total at once; Accept answers `409 record_out_of_date` once with the figures refreshed.
- A decision on a value counted in an accepted total: `409 {"detail": {"code": "counted_in_total", "message"}}` from the review `PUT` and added values `POST` and `DELETE`; accept-all lists it as `counted_in_total` when `field_keys` names it.
- Every decision carries `accept_id` and `document_total` (`contracts/review_decision.schema.json`, which also has `accept`, never served). New activity event `review_values_counted_in_total`.
- The data quality checks and the schedule's months read the records a total counts: no warning goes away because of an Accept. A record on no facility or with no fuel is not added to one that has one.
- With records on several calculation lines, an Accept replaces only an Accept of the same record, and each line's `accepted_values` holds only the values accepted on it (one row per Accept that holds).
- A record whose quantity was rejected is in no total. While its second quantity is not rejected too it stays a record of its own beside the total, waiting for review, and the workpaper never calls its values counted in the total.
- A fuel typed on the record is dropped when a re-read makes it another record's; the refused Accept names `fuel` in `fields`.
- `rows[].record_key` of an accepted total in a line's schedule is `<document id>:total`.
- The workpaper keeps "rejected" and "needs more evidence" for the values of a total's records. The `PUT` takes a negative number for a value that is one already (a credit).
- Records accepted before this release stay accepted while the document has one read record; with several, the accepted first record keeps counting on its own until the total is accepted.

## Assigning a document or a line no longer answers 500 (27 Dec 2026, PRO-60)

No migration, no route or shape change. `POST /orgs/{org_id}/tasks` with a `document` or `line` target now reads the engagement's stores in the caller's organization. Before, no S1 scope was bound on the task routes, so with the Postgres stores the request failed with 500.

## Supporting documents: row buttons and small fixes (27 Dec 2026, PRO-57, 60, 61, 65, 66, 67, 81, 89, 106, 110)

Frontend only: no route, field or number changes. The data point review's **Add to request** sends the existing `source.origin: "calculation_line"` with `lineKey` (see `requests.md`); **Assign to…** is gone from that header only; document menus keep it. The tree's "Set aside" fold is called "Excluded documents".

## Methodology mismatch compares the workbook's factor values (24 Dec 2026, PRO-26)

No migration, no AI call, no new route, no number changes. A Scope 1 factor row's `mismatch` is now raised when an emission factor the company column holds from the workbook differs by more than 0.5% from the factor of the source the row names; it no longer depends on the workbook naming a source, and the cited source text is no longer compared. Factor rows gain `database_name` (the listed source's full name, or `null`). Issues resolved against the old comparison open again if the new one finds a difference. The page's emission factor boxes have two columns, Database and Issue ("Mismatch"), with the row's actions in the Issue cell.

## Bills count as the company states them: no pro-rating (PRO-118, 24 Dec 2026)

No migration, no new route. **This changes numbers on purpose**, only for records that cross or lie outside the reporting period. It reverses the 9 Dec 2026 rule.

- Every record counts its full accepted quantity: `share_in_period` is always `1` and `counted_quantity` equals `quantity`.
- Flag `not_counted_outside_reporting_period` is `counted_outside_reporting_period` again; `outside_period_items[].counted` is `true`.
- The engagement setting `period_allocation` is retired: it is accepted on save and ignored, so stored settings keep working. No data is changed.
- Schedule: `period_allocation`, and `counted_share` and `counted_quantity` on `values[]` and `rows[]`, are removed (the counted quantity is the quantity).
- `period_boundary` no longer carries `counted_fraction` or `allocation`.
- Q-005: trigger `cross_year_counted_in_part` is `cross_year_counted_in_full` again, without `counted_fraction` and `allocation` in `detail`. Outside-period findings say what the totals do with the record.
- Workpaper: the Sources sheet no longer has the "Share counted in the period" column. The Monthly sheet row is "Outside the reporting period" (that part is in the line total).
- Sign-offs made under the old rule read "changed since signing" (`stale_parts: ["rules"]`).

## Methodology review: Accept is per box only (24 Dec 2026, PRO-120)

No migration, no AI call. **Removed:** `POST .../methodology-review/{field_id}/accept` and its `409 line_has_open_issue`. Accept a line with `POST .../methodology-review/boxes/{box}/accept`. That route now answers `409 box_has_open_issues` while any shown line of the box has an open issue, accepted lines included, and accepts every waiting line it can: the `skipped` codes `needs_single_choice` and `would_stop_calculation` are gone, so two general GWP sets, or a resolved 20 or 500 year horizon, can now stop the totals from the box, and a Scope 2 source without electricity or steam and heat tables can set those lines aside. Resolve still needs no note.

## The category folder "General" is now "Unassigned"; no Level 3 under contractual instruments (24 Dec 2026)

No migration, no new route, no response shape change, no number changes. Keys keep `<category>:general`, `kind: "general"` and the field name `general`; the label sent is `Unassigned` (tree, line schedule, requests tree, reply-file folder paths, recalculation open item `in_general`). The tree still sends the folder when it is empty (it is a place to move to); the page shows it only while it holds documents. "General" and "Unassigned" (any case) are refused (`409 name_reserved`) as a new or renamed fuel or line name. A company-wide contractual instrument line shows no Level 3 on the page: its documents sit under the instrument type, and its reply-file folder path and place label end there. The line key and calculations are unchanged.

## Read workbook lists every kind of Excel file (21 Dec 2026)

Front end only; no migration, no route or response change. The workbook picker for the company column (`GET /engagements/{id}/documents`, filtered in the client) now lists a file when its name ends `.xlsx`, `.xlsm` or `.xls` in any case, or when its stored `mime_type` is a spreadsheet type (a file with no extension). It matches what `POST .../company-workbook/locate` already accepts, so a workbook the server would read is no longer left out of the list.
## Fleet statements priced in other currencies are read the same (21 Dec 2026)

No migration, no new route, no response shape change, no AI call. **No quantity changes and nothing is converted.** The fleet reader's price checks assumed dollars: a price over 25 per gallon was taken for an amount, a short line's amount-per-volume had to be 0.2 to 10, and only `$`, `€` and `£` counted as money on a figure. They now recognise `$`, `US$`, `C$`/`CA$`/`CAD`, `€`/`EUR`, `£`/`GBP`, `MX$`/`MXN` (and `USD`) on a figure or in a price column's header; a figure with a currency mark is read as a figure, and a plain-text delivery line may print a mark before its price and amount. Only the plausibility limit depends on the currency (25 a gallon, or 500 in pesos; amount per volume 10, or 400 in pesos), so a peso price of 95 a gallon is no longer taken for a total.

## Per-document limits on Sustentra's AI reads (21 Dec 2026)

No migration, no new route, no response shape change. New settings `AI_MAX_USD_PER_DOCUMENT` (default 10 USD, 40% of the monthly default) and `AI_MAX_PARTS_PER_DOCUMENT` (default 300 calls), both deployable from Parameter Store like `AI_MONTHLY_CAP_USD`. Before each AI call for a document, the document's total in the `ai_usage` ledger (all features and passes) is checked; at either limit the read stops the way the monthly cap stops it: what was read is kept and the existing `ai_read_in_part` warning names the pages not read, in the document's own words ("the limit on Sustentra's AI for one document is reached"; saved-read stop code `document_limit`). Monthly stops keep the monthly wording. `ai_read.stop_reason` (and each feature's) gains the value `document_limit` (contracts/processing_run.schema.json); its `stop_reason_text` is "the limit on Sustentra's AI for one document is reached". A client that switches on the value should treat an unknown one as a stop. All AI features share the document's budget; at the default, about 1,250 pages of one feature's read fit, so a very large document (2,000 pages) can stop before its end. Raising the limit later does not reopen a document already stopped; a re-upload gets a new budget. A normal bill or statement never reaches them. One huge file can no longer use up the organization's monthly cap.

## AI-first keeps the parts it has read when a read stops, and resumes from the first unread part (21 Dec 2026)

Migration `0061_ai_read_progress_ai_first` (the `feature` check on `s1_ai_reads` also allows `ai_first`). No new route, no response shape change. **Off by default: with `AI_FIRST_TYPES` empty nothing changes.** When an AI-first read stops part-way (80% of the reader's run time, the monthly limit, a failed call or an invalid reply) the parts already read are no longer thrown away: their values are used in the result now, and the warning `ai_read_in_part` (or `ai_reading` when the queued reader will go on) names the pages not read. In queued mode each part is saved with the run when it is read, and the next pass replays the saved parts with no new call and reads from the first unread part; the merged result is the one a single full read gives. Spend is recorded once per part actually called. The saved parts belong to the processing run and to what the AI was shown (the document's text, the prompt, the model, the part size), so a changed document, prompt or model starts the read again. A rule-halted document is still decided on a whole read only: a stopped read keeps the halt, and when it stopped for time the run is queued again (`ai_reading`) so a later pass finishes the read and lifts or keeps the halt; the facility read and agreement check wait until then. `ai_read.features[]` can now hold `feature: "ai_first"`.

## AI-first also reads documents the rule reader halted on (21 Dec 2026)

No migration, no new route, no response shape change. **Off by default: with `AI_FIRST_TYPES` empty (or `AI_SUGGESTIONS_ENABLED` off) nothing changes.** For a type switched on, a document the rules halted on because the layout is unknown or no quantity was found (for example a gas bill with only a heat unit) is now read by Sustentra's AI as well. There is no rules check, so every value carries `ai_suggested` (a person accepts it one by one; Accept all never takes it) and a quote not found on the page keeps its value flagged `ai_quote_not_found`. The halt (`halt_reason`) is dropped only when the AI reads the document as this kind of bill and finds records; otherwise (another kind, no records, the AI unavailable or the read stopped) the halt stands exactly as before, plus the usual `ai_first_unavailable` / `ai_read_in_part` warning. New run warning on a read halted document: `ai_first_halted_rules: ...`. Every other halt stays closed (a rule hold such as a plain-spaced figure, forklift or fleet use, mixed fuels, steam or district heat, electricity on a gas type, no text). When a halt is reopened, the rules' own halt message stays among the run's warnings and the run status is `partial`. No new flag codes.

## Highlight locations on the document record (PRO-102, 21 Dec 2026)

No migration, no AI call. **No number changes.** The document record (PRO-101) now holds a highlight location for each value, from Claire's "Document review" sheet, rows 31-39 (Interactions): `fuel_location`, `period_location`, `date_location`, `number_location` and `unit_location` on `quantity`, `quantity_second` and the other values with a unit, `location` on other values with one value and on each reference pair. They use the highlighter's shapes (`page` box, sheet `cell`, `line`) and are checked against the stored file on `PUT …/record` (the highlighter's codes); a location sent replaces the old one, `null` clears it. `POST …/record/accept` passes each value's location to its decision as `reviewed_location`, so a value's source is the place the reviewer gave; locations of values with no read field stay on the record. In the schedule's `accepted_values` each quantity and other value gains `unit_source`, and a value with no read field shows the location the record holds as its `source`. See [supporting-documents.md](supporting-documents.md#document-record-one-record-per-document-one-accept-pro-101-fields-by-category-pro-103).

## Data point review rules: every value links to its source (PRO-107, 21 Dec 2026)

No migration, no AI call. **No number changes.** In `accepted_values.rows[]` (schedule) each quantity in `activity_quantity` and each entry of `other_values` now carries `source` (`{document_id, file_name, candidate_id, page, sheet, cell, line, highlight}`, or `null` when the record has no field for it), from Claire's "Data Point Review" rule G10/H10 ("Each value stores its document, page and highlight location"). The row's `source` is unchanged. Line history (G7/H7) is the schedule's existing `history[]`; the page is read only (G6/H6): no write route. See [verification.md](verification.md#get-apiv1engagementsengagement_idcalculation-linesline_keyschedule--live-on-staging).

## Accepted values: one table per calculation line (PRO-105, 21 Dec 2026)

No migration, no AI call. **No number changes.** `GET /api/v1/engagements/{id}/calculation-lines/{line_key}/schedule` gains `accepted_values` (`{columns, rows}`): one row per accepted record (the document's record of PRO-101, while its Accept stands), sorted by Period / Date, with `period_date`, `activity_quantity` (number and unit, one per line), `other_values`, `description`, `source` (document, quantity location) and `accepted_by` (`{name, at}`), as in Claire's "Data Point Review" sheet, rows 8-15 and F2:H10 (see [verification.md](verification.md#get-apiv1engagementsengagement_idcalculation-linesline_keyschedule--live-on-staging)). **Removed:** the days column: `values[].days` and `rows[].date.days` are no longer sent (`counted_share` is unchanged). Ask Sustentra's schedule lookup no longer lists `days` per value.

## Record fields by emission category (PRO-103, 21 Dec 2026)

No migration, no AI call. **No number changes.** The record (PRO-101) now takes its labels and options from Claire's "Fields by emission category" table (Document review, rows 42-49): `GET …/documents/{document_id}/record` also returns `fields` (`category`, `quantity_label`, `quantity_second_label`, `add_a_value`, `reference_labels`) for the page to render, and `PUT` accepts only the other-value types the document's category offers (`422 value_invalid` otherwise). New other-value types: `vehicle_type`, `model_year` (a value, no unit) and `distance` (number and unit); Mobile's vehicle type and model year are now other values (`other-vehicle_type`, `other-model_year`) instead of Reference pairs, and `carbon_content` is offered for Stationary and Mobile. Reference pairs the read fills carry the sheet's label (e.g. "Facility or site name", was "Facility"). Fugitive, Process and Biogenic are delayed in the sheet and have no record. Details: [supporting-documents.md](supporting-documents.md#document-record-one-record-per-document-one-accept-pro-101-fields-by-category-pro-103).

## One record per document, with one Accept (PRO-101, 21 Dec 2026)

No migration, no AI call. **No number changes.** New: `GET` and `PUT /api/v1/engagements/{id}/documents/{document_id}/record`, `POST …/record/accept` and `POST …/record/undo-accept` (see [supporting-documents.md](supporting-documents.md#document-record-one-record-per-document-one-accept-pro-101)). The record is the document's values as Claire's sheet lists them (fuel, period or date, quantity and a second quantity with number and unit apart, other values, description, Reference information pairs), built on the existing read and review decisions. Accept needs the required fields (`422 record_incomplete` names the missing ones), signs the record off (`accepted: { by, at }`) and writes the same review decisions a field-by-field accept writes, so totals are unchanged; editing an accepted record or undoing the Accept takes those decisions back. The per-field review routes and accept all are unchanged. The record is kept on the document's saved decision (`documentRecord`), which `PUT …/workpaper-items/document/{key}` never overwrites. Audit: `document_record_accepted`, `document_record_accept_undone` (document id only), shown in the activity log. A field decided one by one after the record was saved or accepted is not overwritten: Accept answers `409 record_out_of_date`, and an accepted record whose decision no longer stands reads `accepted: null`.

## Follow-ups to the Verification panel, rename and gas bills (20 Dec 2026)

No migration, no new route, no AI call. **No number changes.** (1) `rollup.categories.<source>.status` reads `awaiting_methodology` (gate closed) only when a calculation line the panel would list holds records: lines that are locked, biogenic, outside the boundary, with no share mapped, or with a missing or repeated `key` no longer count. (2) `PATCH .../evidence-fuels/{category}/{level2}` with the folder's built-in name (any case or spacing) removes its entry from `evidenceLevel2Names` instead of storing one (the answer is the same shape). (3) A gas bill that prints "Billed CCF | 1,000" with "Total Therms | 1,037" now reads `activity_quantity` (1,000 ccf) with `alternate_quantity` (1,037 therms) and `quantity_basis` `alternate` (therms count by default).

## Stationary Step 1 as Period / Date, Value and Total; a switchable + / − on each record; the equation of each box (PRO-112, 21 Dec 2026)

No migration, no AI call. **No number changes until a reviewer switches an operator.** Stationary lines only. (1) Each Step 1 record (`trace.inputs["activity.total"].rows[]`) gains `period` (`MM/DD/YY`, or `MM/DD/YY – MM/DD/YY`; left out when the record has no date) and its `operator` is now always `"+"` or `"−"` (it was left out for `+`). (2) New decision stream: `POST …/calculation-lines/{line_key}/inputs/activity.total/<row id>/operator` `{action: "edit", value: "+" | "−", reason}` (`side: "operator"` also in the preview route; `revert` goes back). Saved with who and when (`operator_decision` on the row), audited, in the history; the Step 1 total, Step 2 onwards, the line and the Scope 1 totals follow it. Reason required; `422` for anything but `+`/`−`; `409 not_decidable` on other panels. (3) New `trace.box_equations`: the terms and operators of each box (Step 1, Step 2, Step 3 Eq1/Eq2/Eq3 and which each gas uses, Results, Total), with field names of the Stationary Combustion tab and which terms are calculated (blue) or unit conversions (green). Schema: `InputRow.operator` (`+`/`−`), `InputRow.period`, `InputRow.operator_decision`, `LineTrace.box_equations`, `EquationBox`. Details: [verification.md](verification.md#get-apiv1engagementsengagement_idrecalculationlinesline_keytrace). Frontend: draw Step 1 from `rows[]` (`period`, `recomputed`, `operator`) and the equations from `box_equations`; offer the switch on each record's operator.

## A request can be raised from a calculation line (PRO-109, 20 Dec 2026)

No migration, no new route, no AI call. **No number changes.** `POST /api/v1/engagements/{id}/requests` accepts `source.origin: "calculation_line"` with `source.lineKey` (required) and `source.inputId` (optional); both are kept on the request, returned in the request and in the Requests tree/thread summaries, and written as ids to the `request_created` audit event. Other origins reject both fields (422). The frontend's "Add to request" button after Accept calls this; see [requests.md](requests.md).

## More of the stationary calculation panel is editable (PRO-114, 20 Dec 2026)

No migration, no new route, no AI call. **No number changes until a reviewer edits one.** Stationary lines only. The input decision route (`POST .../calculation-lines/{line_key}/inputs/{input_id}/{side}`) now also takes, for a stationary line, `unit_conversion` (Step 2's factor) and `ef2.<gas>` (Eq. 2's per-MMBtu factor of a gas). They carry `decidable: true` on the trace (before `false` with a `why_not`), need a `reason` like every recomputed edit, are saved with who and when, audited and revertible, and flow into the line (`results`, `step2.factor`, the Step 3 rows) and from it into the category and Scope 1 totals. `ef2.<gas>` on a gas that is not on Eq. 2 is reported in `decisions.not_applied` (`reason: "equation_not_used"`), kept, and used once the gas is on Eq. 2. `share` (the consolidated share comes from Methodology review's facility share) stays not editable, as does `gwp.<gas>` (one GWP set per engagement), the Eq. 3 constants (`fuel_to_kg`, `co2_per_c`) and the worked results stay not editable. Table of every value: [verification.md, Line decisions](verification.md#line-decisions). Frontend: show the edit control when `decidable` is true; nothing else changes.

## Stationary combustion gases come as CO₂, CH₄, N₂O (PRO-108, 20 Dec 2026)

No migration, no new route, no AI call. **No number changes.** The per-gas lists on the stationary panel were CH₄, N₂O, CO₂; they are now CO₂, CH₄, N₂O: `results.share_adjusted.mass_t` and `.co2e_t` (key order), the trace blocks `results.gas.<gas>.mass` / `.co2e` (and `results.gas.CO2.biogenic`, which now follows the CO₂ `co2e` block at the head of the list), and the terms of `results.gas_total`. See [verification.md](verification.md#get-apiv1engagementsengagement_idrecalculationlinesline_keytrace).

## A category that waits for Methodology review says so (17 Dec 2026)

No migration, no new route, no AI call. **No number changes.** While the GWP set or the emission factor source is not accepted, a rollup category whose evidence was worked (its CO2e is held back) now reads `rollup.categories[source].status = "awaiting_methodology"` with `reason: "methodology_not_accepted"` and `message` (the gate's words), instead of `no_evidence` or `awaiting_inputs`. A category with no evidence at all keeps `no_evidence`. Every `calculation_lines` item is still served with its Step 1 (`step1.rows`, `step1.total`) and empty CO2e. Frontend types: `SourceStatus` gains `awaiting_methodology`; `RollupCategory.message`; `Recalculation.methodology_gate`; `CalculationLine.recomputed_awaiting`. The workpaper's category status reads "Awaiting Accept on Methodology review".

**Names.** The built-in Level 2 folder of stationary natural gas is "Natural gas" (was "Natural Gas", the EPA sheet's title case). The id (`natural-gas`) and every line key are unchanged; a stored rename still wins. The system never adds a "1" to a lone fuel folder (a clash numbers the later folder from 2).

## A line's company figures come from the company's workbook first (Sky 15 Dec, Claire 16 Dec 2026)

No migration, no new route, no AI call. **No recomputed number changes.** A calculation line's company side (`reported_total_co2e_t`, `difference_t`, `status`, `company`, `results.company_total_co2e_t`, `results.difference_to_company_t`) now uses the company column's **accepted or edited** `total` and `activity.total` for the line before the figures typed in Setup (`reported_lines`, `reported_activity`); rejected and pending values are not used, and a revert restores what was before. One rule, `company_column/company_side.choose`; see [verification.md](verification.md#a-lines-company-side-workbook-first-then-setup).

- New on every line: `company_source`: `"workbook"` | `"typed"` | `null`.
- A workbook value with a missing or unusable unit is not used: flag `company_workbook_unit_not_usable` and `company_workbook_unusable[]` on the line.
- Workpaper: new **Company figures** sheet, only when a line has company figures. Sustentra's AI: `get_recalculation` lines carry `company_source`, `company_total_co2e_t`, `difference_to_company_t`.
- The Methodology gate now also empties the CO2e computed by Sustentra from the company's activity (`results.company_total_co2e_t`, `company_gas_co2e_t`, `difference_to_company_t`, `company.results`, `company.step3`) and the `step3.gases[]` CO2e figures until accepted; the company's stated total and activity still show. A no-evidence line's `step3.gases[].co2e_t` is `null`.
- Negative workbook totals and activities in a unit of another kind than the line's are not used (`company_workbook_unusable`). Unknown workbook keys are listed with `setting: "workbook"`.
- Ask fields are `co2e_t_computed_by_sustentra_from_company_activity` and `difference_to_computed_from_company_activity_t` (not `company_total_co2e_t`).

## Recomputed figures wait for Accept on Methodology review; one GWP set per engagement (Claire's Q2 and Q5, 16 Dec 2026)

No migration, no new route, no AI call. **Numbers disappear until accepted:** a recomputed figure that depends on a Methodology review choice the reviewer has not accepted is now `null`, never worked on the default (AR5, Hub 2025). Once the GWP set and the scope's emission factor source are accepted, every figure is what it was before. See [verification.md](verification.md#recomputed-figures-wait-for-methodology-review).

- **Q2, GWP set and emission factor source.** Every CO2e figure needs the GWP set accepted; stationary and mobile combustion also need the Scope 1 source, electricity, steam, heating and cooling the Scope 2 source (fugitive refrigerants read no source). Until then: the dependent `categories` and `scope_totals` are `null`, the comparisons that read them are `not_recalculated` (`reason: "methodology_not_accepted"`), the roll-up figures of that scope (and the inventory totals that add it) are `null`, the line's `results` CO2e figures (and masses, when the source waits) are `null` with a new `recomputed_awaiting {reason, awaiting, message}`, and the trace's `ef.*` / `gwp.*` inputs read `{value: null, status: "awaiting_review"}`, the dependent blocks and `result.recomputed` are empty and `blocking[]` says which choice to accept. New top-level `methodology_gate` in `GET .../recalculation`.
- **Nothing accepted is empty, not 0.** A line with no accepted activity, or one with only the company's figure (`no_evidence`), has `results.sum_co2e_t` and `results.total_co2e_t` `null` (was `0.0`), and its trace's Results blocks no recomputed operation.
- **Q5, one GWP set.** A GWP row limited to refrigerants no longer makes a second set for refrigerants. Naming the general set changes nothing; naming another set, or being the only confirmed set, blocks the choice as two general sets do (`gwp_blocked`, and Accept on the `gwp` box leaves it as `needs_single_choice`). `gwp_refrigerant_set` and `gwp_refrigerant_row` are **deprecated**: always equal to `gwp_set` and `gwp_row`. Per-refrigerant GWPs entered by a reviewer are unchanged.
- Sustentra's AI is told why: its recalculation lookup carries the `methodology_gate` messages in `blocked`, `reason`/`message` on comparisons and `recomputed_awaiting` on lines. The workpaper prints "Awaiting Accept on Methodology review (GWP set or emission factor source)" for `methodology_not_accepted`.
- Frontend types: `CalcLineResults.sum_co2e_t`, `total_co2e_t` and the gas values of `mass_t`, `gas_co2e_t` are `number | null`; `formatGasTonnes(null)` prints a dash.

## Emission factor sources shown by their database names (16 Dec 2026)

No migration, no new route, no new field, no AI call. **No number changes.** Claire's ruling: a source is shown by the name of its file, with no separate year (the year is in the name). The five names, word for word: `2025 GHG Emission Factors Hub`, `eGRID2023`, `2025 Green-e Residual Mix Emissions Rates (2023 Data)`, `2026 Government GHG Conversion Factors for Company Reporting`, `GWP (Global-Warming-Potential) Values (August 2024)`.

- **Citations.** The Hub's `dataset` (recalculation `reference.dataset`, every factor `source`, trace `SourceRef.dataset` and `citation`) is "2025 GHG Emission Factors Hub" (was "EPA GHG Emission Factors Hub 2025"); table and row stay: "2025 GHG Emission Factors Hub, Table 6, row 353". A trace's method citation is "2025 GHG Emission Factors Hub" (was "... Hub 2025"). A single gas's GWP is cited by the GWP file, which is one unnumbered table (AR4, AR5, AR6 columns) with no table or row: "GWP (Global-Warming-Potential) Values (August 2024), Methane (CH4), AR5" (AR4 and AR6 the same, the set last; AR6 methane is "Methane \u2013 non-fossil (CH4)"). The file has no refrigerant blends, so a blend keeps "2025 GHG Emission Factors Hub, Table 12, row 575 (IPCC AR5)". The trace `SourceRef` for a GWP file citation has `dataset` the file's name, no `table` or `row`, and `edition` as before ("2025" for AR5, none for AR4 and AR6). Prose that said "EPA Hub Table N" or "EPA Table N" now says "2025 GHG Emission Factors Hub, Table N", and the source kind labels in the trace panels are the database names. A ZIP lookup names "eGRID2023": `GET /reference/egrid-zip/{zip}` `dataset` and the facility's `grid_region_source` "ZIP 12207 (eGRID2023)" (was "ZIP 12207 (EPA Power Profiler ZIP Code Tool v14.2 (eGRID2023 rev 1))").
- **Methodology issues.** The database named in a mismatch message uses the five names (was "EPA GHG Emission Factors Hub", "eGRID", "Green-e residual mix", "UK Government conversion factors"). What the review's AI is told to look for is unchanged, apart from its examples. The patterns that recognise a source in a company's own words are unchanged: they still read the old names, and now the new ones.
- **Legacy.** A stored value that carries an old label reads as the new name: the workpaper Summary's "Emission factors" rows, and `ef_source.normalise` (a stored `database` such as "EPA GHG Emission Factors Hub 2025" or "Green-e residual mix" still maps to its source). The company's own words in a stored Methodology row are never rewritten. The retired `epa_ghg_hub_2024` ("EPA GHG Emission Factors Hub 2024") and `epa_40cfr98_subpart_c` are not among the five and keep their names.
- **Year.** `edition` on `ef_sources_used` and `ef_sources.options` stays in the payload (deprecated, unchanged) but the frontend no longer prints it: the Output screen's "Emission factors" rows, the trace's method label and the Methodology summary show the name only, never "name (2025)".
- See [methodology-review.md](methodology-review.md), [engagement-setup.md](engagement-setup.md).

## Calculation line History route (16 Dec 2026)

No migration, no AI call, no number changes. New `GET /engagements/{id}/calculation-lines/{line_key}/history`: one line's full decision history (choices, inputs and company values), newest first, with who, when, action, old and new value and the reason. Read from the existing add-only `calc_line` rows, so it is complete past a decision's 50 stored events. Readers only; another org's engagement is `404`. See [verification.md](verification.md).

## Fleet fuel card reader: cycle-dated lines and B100 (16 Dec 2026)

No API shape change, no migration, no AI call. Extraction values for fuel-card statements:

- A line with no date of its own takes the statement's billing cycle (`period_from_statement_cycle`) only when no transaction line on the statement has a date. On a dated statement an undated line is never counted: it is held with a "Check" note, and one whose quantity equals the sum of the dated lines above it for the same card or vehicle is left out as a subtotal.
- A line dated by the cycle now also carries `service_period_start` and `service_period_end` (the cycle's first and last day), not only a `transaction_date`.
- A diesel line whose Blend column says exactly 100 (B100, 100%) now has `fuel_type` `biodiesel` (factor key `biodiesel_100`), not `b100`. `biofuel_blend_pct` stays 100.
- A date written with a month name and no year ("Mar 4") is read only in the table's date column, so a location or note cell like "Mar 12" is not turned into a date; the text after a date in the same cell is kept.
- A statement line that lacks only its price cell is read left to right when its amount is a plausible price for its quantity (before: held).

## AI-first extraction for natural gas and electricity bills, behind a setting (15 Dec 2026)

**No API shape change, no migration, no new route. Off by default (`AI_FIRST_TYPES` empty, and not set in any deployed environment by this PR): with it off every route, payload and number is byte-identical to today (a test proves it).** When a type is switched on (`AI_FIRST_TYPES=CT-S1-FUELQTY,CT-S2-ELEC`; `CT-S1-FUELQTY` only for natural gas bills), Sustentra's AI reads the whole document first and gives the values, and the rule reader checks them (`services/ai_first_extraction.py`). What a client sees is the extraction result it already reads, with existing keys and flags:

- A value both readers agree on: a plain candidate. Its `source_reference` (page and box, sheet and cell, or line) is where the AI's quote is printed.
- `ai_disagrees` with `ai_alternative` (existing): the readers read different values. Here the candidate holds the AI's value and `ai_alternative` the rules' (`ai_alternative.read_by: "rules"`, additive). Accept all leaves it for a person, as today. The review screen's words "Sustentra's AI read another value" read the wrong way round in this mode; a wording follow-up for the frontend.
- `ai_suggested` (existing): a value or record only the AI read. Accepted one by one, as today.
- New flag codes (the review screen shows an unknown flag as "flagged by the reading" and Accept all leaves it): `ai_did_not_read` (the rules read it, the AI did not), `ai_quote_not_found` (the AI's quote is not on the document: kept with no box; Accept all never takes it, even with flagged values included), `ai_rules_contradict` (the readers read a different facility, fuel or kind of document: every value of the document carries it, the run gets the warning `ai_first_held: Held for a person: ...` and stays `partial`; Accept all never takes them).
- New run warnings: `ai_first: ...` (counts only) and `ai_first_held: ...`.
## Facility shares: control counts 100, Equity Share reads each facility row (PRO-20, 15 Dec 2026)

No migration, no AI call. **Numbers change** on an engagement with an accepted approach: before, each facility's share came from the Methodology Entities table, and a facility no entity named counted 0 (stationary combustion recomputed to 0 on staging). Now (Sky, 15 Dec): under **Operational Control** or **Financial Control** every facility in the boundary facility list counts **100%**, no entity needed; under **Equity Share** each facility counts at the share entered on its facility row (`settings.facilities[].sharePct`, 0 to 100); none entered: the line has no share-adjusted figure, counts 0, and the existing open item `consolidated_share_unmapped` (reason `facility_has_no_share`) says "<facility>: no share is entered for this facility under Equity Share on Methodology review, so it is not counted until a reviewer enters its share." No approach accepted: every share is 100, unchanged. The Entities rows stay on the page but **no longer decide any share**, nor does `PUT /consolidation-mapping` (still stored and audited; GET now reports `state: no_approach | unmapped | facility_share`). The share source on a line is `{kind: "methodology", approach, facility, basis: "control" | "facility_share"}`.

- `GET .../methodology-review` adds `facility_shares: { approach, state: "no_approach" | "pending" | "accepted", rows: [{ facility_id, share_pct, entered_pct, changed_from_pct, corrected_from_pct }], accepted_by, accepted_at }`.
- New `POST .../methodology-review/facility-shares/accept`: the one Accept for the whole list. Stores `settings.facilityShares` (action-owned: a Setup save never writes or drops it), audit event `facility_shares_accepted`. `409` `no_approach_confirmed`, `no_facilities`, `facility_share_missing` (with a sentence). The recalculation does not wait for this Accept.
- **Carry-over for engagements saved before this change** (read time, nothing rewritten): under Equity Share a facility with no `sharePct` takes the equity % of the accepted entity it was tied to: the reviewer's mapping first, else the one entity whose facility list names it. It shows and counts as an entered share. The open item fires only when neither exists.
- `PATCH /engagements/{id}`: a facility's `sharePct` must be a number from 0 to 100 (or absent), else `422`.
- Hand-worked: 1,000 MMBtu natural gas, Operational Control, no entities: 53.06 t CO2 (Hub 2025, 53.06 kg/MMBtu); Equity Share 40%: 21.224 t; Equity Share with no share entered: flagged, counted 0.

## Methodology: Emission factors source is two boxes; Process-specific calculations has a weblink (Claire's sheet rows 19 and 22, 15 Dec 2026)

No migration, no AI call, no number changes.

- **`factors` box replaced by `factors_scope1` ("Scope 1 emission factors source", row group `factor:scope1`) and `factors_scope2` ("Scope 2 emission factors source", row group `factor:scope2`)** in `boxes[]`, in the sheet's order (after `exclusions`, before `gwp`). A reviewer-added or read factor row carries its own scope's box in `catalog[].box`. Each box has its own Accept, History, Note and Add to request; `409 box_has_open_issues` is per box. The page groups are unchanged (`factors` stays in `groups[]`; both boxes file on `methodology:factors`). `POST .../rows` with `factor:scope1` or `factor:scope2` is as before. The AI prefill groups are unchanged.
- **Old data is read, not moved.** A note under `factors` shows in `unplaced_notes[]`; a request on `box:factors` stays on the `methodology:factors` Requests node; whole-box Accepts logged for `factors` appear in the history of the Scope 1 or Scope 2 box that holds the rows they accepted. `boxes/factors/...` is `404 box_not_found`.
- **`calculation:process` takes a weblink.** The catalog entry has `link: true` and the value is `{ "text", "url" }` (`url` `""` when none): http/https only, at most 2000 characters, no spaces. Anything else is `422`. Plain text is still accepted (saved with `url: ""`), and a value stored as plain text is returned as `{ "text", "url": "" }`. The workpaper export prints the text, then the link in brackets. See [methodology-review.md](methodology-review.md).

## Added values: a second quantity the read missed (B-1, 15 Dec 2026)

No migration, no new route, no AI call. **No number changes when nothing is added.** `POST /documents/{id}/added-values` (live on staging since #529) now takes `field_name: "alternate_quantity"` on any document type that reads `activity_quantity`. This is the "second activity quantity" option of Claire's "Add a value" list: the same usage printed a second time in another unit (E7). Before, it was refused with `422 field_not_on_type` unless the read had found one. The value is checked as a number. It is saved as a phase 2 added value (`added_by_reviewer: true`, label "Second quantity printed for the same usage") and kept beside the record's quantity, never as a second record. The line's company unit decides which of the two counts, as for a second quantity the read found. The B-1 route markers now say `[live on staging]`. See [supporting-documents.md](supporting-documents.md#added-values-post). Debo: see notes/debo-handoff-b1-added-values.md.

## Methodology: Mismatch and Not 100-year issues, Resolve, Accept blocked while open (B1, 10 Dec 2026)

No migration, no AI call, no number changes.

- **`issue` on each Methodology row** in `GET .../methodology-review` (and in the record every action returns): `null`, or `{ code: "mismatch" | "not_100_year", message, resolved, resolved_by, resolved_at }`. Only Scope 1 emission factor rows and general-use GWP rows can have a mismatch. `mismatch`: the company's statement and its own workbook disagree on the database, year or AR; nothing is raised without a workbook or when it cites nothing. `not_100_year`: a 20-year or 500-year GWP horizon ("Not stated" raises nothing).
- **New `POST .../methodology-review/{field_id}/resolve`** `{ note? }`: stores `{ code, fingerprint, by, at, note }` in the field's history and writes one `methodology_decision` event (`action: "resolve"`). It changes no number; the verifier still clicks Accept. The issue reopens when what it compares changes.
- **Accept is blocked while an issue is open.** `POST .../{field_id}/accept` answers `409 line_has_open_issue`; `POST .../boxes/{box}/accept` answers `409 box_has_open_issues` with the `lines` that have one. The box's `skipped` code `has_issue` is removed (it was never returned).
- Debo: see notes/debo-handoff-methodology-issues.md.

## Emission factor source list: Claire's four sources, no Year column (PRO-7 A1, 10 Dec 2026)

No migration, no new route, no AI call. **No number changes for any existing engagement.** The list of emission factor sources is now `reference-data/emission-factors/sources.json`; the Year column is dropped.

- **The list (`GET /reference/recalculation` `ef_sources`).** Now `{id, name, available, supplies[], files[{name, sha256}], default}` for each offered source, and `dataset, source_file, source_sha256, stationary_fuel_count` too when `available`. **`edition` is deprecated** (kept for now so a client that prints `label (edition)` renders cleanly: it is the source's year, `"2025"` for the Hub, never empty; the backend removes it once the frontend has dropped it). The four sources, `name` = the file name without its extension: `epa_ghg_hub_2025` "2025 GHG Emission Factors Hub" (default, available), `green_e_residual_mix_2025` "2025 Green-e Residual Mix Emissions Rates (2023 Data)", `egrid_2023` "eGRID2023", `desnz_ghg_conversion_2026` "2026 Government GHG Conversion Factors for Company Reporting". The last three are listed with the tables they will supply and `available: false`: they are never chosen for a number until their values are loaded (A3, A4).
- **Retired.** `epa_ghg_hub_2024` and `epa_40cfr98_subpart_c` are no longer listed or offered (`ef_sources`, `ef_sources.options` on the recalculation, `needs_input[].options`, the `source_id` editor's `allowed`). They still load, and a stored decision that names them still calculates on them. The line `ef_source` choice in a trace still lists them as options so a pick already made stays valid.
- **Year column.** The factor row of the Methodology review has no `edition` part (`catalog[].parts` is `database`, `source_id`; a blank row is `{database: ""}`). A value that still carries `edition` is accepted: the edition is not kept as a part, it is joined once to the `database` words ("EPA Hub" + "2024" becomes "EPA Hub 2024"), so the row still names the same source. `ef_sources_used` entries and `ef_sources.options` are `{id, label, edition}` with `edition` deprecated. The workpaper summary prints the label only. Saving a factor row without an `edition` keeps the year the row was decided with when that is what keeps it naming its source (an old Hub 2024 row stays Hub 2024).
- **Methodology `ef_sources` (`GET`).** `normalise` also reads eGRID, Green-e / "residual mix", and DESNZ / BEIS / DEFRA / "UK Government conversion factors". New flag `source_not_loaded` (and on a line, `ef_source_not_loaded`): the accepted source is listed but its values are not loaded, so the scope keeps Hub 2025. New open items in the recalculation's `ef_sources.open_items[]` (`{kind: "ef_source_not_loaded", scope, ef_source, used, message}`; the message is plain words, "eGRID2023 is not loaded yet, so 2025 GHG Emission Factors Hub is used for Scope 2."), and the line flag `ef_source_not_loaded` also when an available source follows an unloaded one. The scope's calculation source is its first accepted loaded row, as before. New fields `not_loaded[]` and `tables`: per table (`stationary`, `mobile`; `electricity_location`, `steam_heat`) the first accepted source that supplies it and is available, else the default.
- **The source names shown change.** The Hub's label is now "2025 GHG Emission Factors Hub" (was "EPA GHG Emission Factors Hub 2025") in `ef_sources.options`, `ef_sources_used`, the choice options and the workpaper summary. Citations such as "EPA GHG Emission Factors Hub 2025, Table 6, row 339" are unchanged.
- Debo: see notes/debo-handoff-pro7-sources.md. See [methodology-review.md](methodology-review.md).
## Assign to: the people list is for the engagement (PRO-60, PRO-71, 14 Dec 2026)

No migration, no AI call. `GET /orgs/{org_id}/tasks/assignees` takes an optional `engagement_id` (additive) and then lists only the people `POST /tasks` accepts for that engagement. Before, it listed the whole organization, and choosing a member who was not on the engagement's team failed with `422 assignee_not_member`, which the screen answered with a message that said nothing of why. The screen now asks with the engagement and words that refusal. See [tasks-and-notifications.md](tasks-and-notifications.md).

## One definition of "a value", so the tree, the document review and Accept all agree (PRO-72, PRO-73, PRO-92, PRO-94, 14 Dec 2026)

No migration, no new route, no AI call. Found on staging by Sky: the Evidence tree said "all accepted" or "120/135 accepted" while the document still offered Accept, or showed nothing left; the review header's numbers did not add up; Accept all took only some values and did not say why.

- **Evidence tree counts (`values`, `accepted`, `to_review`, `issues`; changed meaning, same shape).** A value is one candidate the document review lists, not one field: a field Sustentra's AI also read counts twice (each with its own decision). A field the read missed that the reviewer must enter (the fuel type, quantity, unit, service period, facility name and address, and the refrigerant and mobile equivalents) is a value to review whether or not the read flagged it `field_not_found`. Any other empty field is nothing. Two reads of one field a reviewer accepted with different values stay one value that waits.
- **Accept all preview and POST: new `values`** (additive): the document's values as the tree counts them. Every one is accepted now, already decided, or in `skipped` with a reason, so `values = would_accept + skipped.length`. An empty field nobody can decide is no longer in `skipped` as `empty`.
- Frontend: the document review counts values the same way (cards only group the display), says how many values Accept all leaves and why for every reason it can give (`date_missing`, `partly_read`, `category_locked`, `awaiting_evidence` were left unsaid), and shows a card for a missed required field.

## A spreadsheet of two sites is placed row by row, never on one facility (#597, 10 Dec 2026)

No migration, no new route, no AI call. Found on staging: a workbook with rows for two Setup facilities showed every row on the first one.

- **Evidence tree (additive meaning).** A row that is not on a facility's line (General, a block, unassigned) has a `facility_id` only when every record in it is on that facility. When its records are on two or more facilities, `facility_id` is `null`, `facility_name` lists them ("Northgate Plant, Southbay Warehouse") and `facility_note` says "The rows of this document are on different facilities (...)". With `?facility_id=`, such a row shows only that facility's records (and their counts). `facility_suggestion` is `null` on a document whose rows name a place.
- **A facility chosen for the whole document** (`POST /documents/{id}/facility`, also how the AI's suggestion is taken) still places every row of a single-site document, however its rows spell the site. In a document whose rows resolve to two or more Setup facilities, a row naming another facility is left unplaced: `facility_id: null`, `facility_candidates: []` and `facility_note` "This row names B, but the whole document was placed on A. Remove the document's facility choice, or move this row to B." Show a "move row" action, not a facility picker.
- **New reason `row_names_other_facility`** for such a record: in `uncounted_values.documents[].reason`, the open item `not_on_a_line:<category>:row_names_other_facility` (its message names the facility the rows point at) and, for a record filed on a line of another family, `calculation_unplaced[].reason`.
- **Request reply files.** The suggested folder is a facility's line only when every row that names a place (a total row is no place) is on that facility.
- Debo: see notes/debo-handoff-multisite-placement.md.
## Methodology: all seven gases always show; an edit waits for Accept (MVP-436, 9 Dec 2026)

One data migration (`0060_methodology_edit_reaccept`), no new route, no AI call. Gas rows `gas:*` are `required: true` and the catalog key `shown_with_any` is removed. `decision.status: "edited"` on a Methodology field now means *waiting for Accept* and contributes nothing to the calculation or the Verification page; Accept (field or box) is allowed from `edited`, keeps the value and sets `decision.edited: true`, the marker that stays. Existing `edited` decisions were migrated to `accepted` + `edited: true`, so no engagement's numbers change. Details in methodology-review.md.

## A sheet, CSV or Word table with two kinds of evidence is split into one document per kind (MVP-440, 10 Dec 2026)

No migration, no new route, no AI call. **A spreadsheet, CSV/TSV file or Word table that holds electricity and gas (or fuel) side by side or one under the other is now cut into one document per kind; each part is typed and read on its own.** Before, the file was typed as one kind and about half its readings were missed. Always on for tables (the PDF split switch `S1_SPLIT_MIXED_PDFS` does not apply to it).

- **What the frontend gets (additive).** The file is halted with `split_into_documents` and its own sentence, and counts nothing. Each part is a document with `parent_document_id` (the file), `parent_pages: null`, `parent_attachment_key: "table:<type id>"` and the file name `<name>_part_<n>.xlsx` (no kind in the name). Show a part as "from <file>, <type name>". A retired part (a cut that failed, or a kind the file no longer holds) is an exact copy of its file with `split_retired: true`: struck through, counted nowhere.
- **Rules.** A column that cannot be assigned to a kind (a unit that disagrees with its name, steam, water, solar, a fuel whose use is not told) creates nothing; totals, demand and degree days and a GHG summary are in no part; nothing is counted in two parts. A place that only a title line or a tab name gave stays a weak claim: it is never written as a Facility column. Cells are written as text, never as formulas. A part is made only if the rules type it and its reader reads exactly the readings it was cut for; otherwise the file is read whole.
- **Refrigerant.** A work order that says gas was recovered or reclaimed no longer turns the invoice line repeating that quantity into gas added: it is dropped only when the recovered quantity is named, equals the line and nothing in the work mentions a charge. When the work and the bill disagree (a charge is mentioned, or no recovered quantity is named, or the quantities differ) the line is kept, flagged `possible_double_count` (bulk accept never lifts it) and the note says to check whether any gas went in.
- Debo: see notes/debo-handoff-table-split.md. See [supporting-documents.md](supporting-documents.md).

## An exact copy of an uploaded file is set aside (B6, 9 Dec 2026)

One migration (`0059_document_exact_duplicate`: two columns and a unique index on `s1_documents`), no new route, no AI call. **A file whose bytes are identical to a document already in the same engagement (the same batch or an earlier one) is now an exact copy: stored and listed, but set aside as a duplicate of the original, so it counts in no total, calculation line or workpaper number.** Before, both were read and both counted (found on staging: a gas bill uploaded twice counted 804 MMBtu twice).

- **What the frontend gets (all additive).** `GET /engagements/{id}/documents`: an exact copy has `set_aside: "duplicate"` and `duplicate_of: {document_id, file_name, exact: true}`; every document uploaded from now on has `content_sha256` and `exact_duplicate_of` (`null` for an original). `GET /engagements/{id}/evidence-tree`: the copy is in `set_aside` with `reason: "duplicate"`, `duplicate_of: {document_id, file_name, exact: true}` and `reason_text: "Exact copy of <file_name>"`, and on no line. A duplicate a reviewer marked by hand is unchanged, except that its tree entry also has `duplicate_of` with `exact: false` (and no `reason_text`); the documents list has `duplicate_of` for exact copies only.
- **Which file counts.** Among files with identical bytes the first one a reviewer has not set aside (withdrawn, marked a duplicate, superseded) counts; the others are its exact copies, worked out on every read. So if the original is withdrawn, before or after a copy is uploaded, the next live copy counts instead (the withdrawn original shows as withdrawn; the file that counts has `exact_duplicate_of` set but no `set_aside`); if the original is restored it counts again and the copies go back aside. A copy's `duplicate_of` names the file that counts, which can be a later copy. The activity event is written only when an upload is actually set aside.
- **Rules.** The first file stored is the original, also when identical files arrive together (a unique index in the database decides, not a check-then-insert). Identical files in another engagement or another organization are independent. A file with even one changed byte is not a copy. A document uploaded before this change has no hash and is never matched, so no number already on staging moves. A part split off a mixed PDF is never marked a copy. Not done: the same bill with different bytes (a re-saved or re-scanned PDF) is not detected here; the existing Q-003 quality finding still flags it by account, period and quantity for a reviewer.
- **A reviewer can restore an exact copy.** `PUT /engagements/{id}/workpaper-items/document/{document_id}` (the copy's own decision) with a relationship `{ "kind": "not_duplicate", "otherDocumentId": "<original>" }` makes it count again; it then leaves `set_aside` and has no `duplicate_of`. Removing that relationship (save the decision without it) puts it aside again. Show "Count this file anyway" on an exact copy's row.
- **Activity log.** Each automatic set-aside writes one event `document_exact_copy_set_aside` (no actor, `automatic`), summary "Sustentra set aside <copy file> as an exact copy of <original file>", label "Document set aside as an exact copy".
- Debo: in the supporting-documents list and the Evidence tree's set-aside section, show an exact copy as a set-aside row "Exact copy of <file_name>" linking to `duplicate_of.document_id`, and read `set_aside`/`duplicate_of` from the documents list for the intake count (it already leaves out every item whose `set_aside` is not `null`). See [supporting-documents.md](supporting-documents.md).

## A record counts only for its days inside the reporting period (9 Dec 2026)

Methodology decision of the product owner, 9 Dec 2026; Claire (methodology lead) will confirm later, so the crossing rule is one setting. No route is new, no migration, no AI call. **Numbers change** wherever a record's service period is not wholly inside the reporting period. This replaces the BE-11k rule "counted as accepted, never prorated, never left out".

- **Wholly outside: counts zero, automatically, even when accepted.** A record whose service period has no day in the reporting period counts nothing (a single-date record, a fuel receipt or a refrigerant service, is one day: inside counts in full, outside counts zero). Always on, not a setting. Its Q-005 warning (`outside_period`) stays; `detail.counted` is now `not_counted` with `detail.not_counted_reason: "outside_period"` (it was `in_full`), and the message says "It is outside the reporting period, so it is not counted, although it was accepted." Show "Outside the reporting period: not counted". Step 1 row: `outside_period: true`, `share_in_period: 0`, `counted_quantity: 0`; line flag `not_counted_outside_reporting_period` (was `counted_outside_reporting_period`); `outside_period_items[].counted` is now `false` and the message says "not counted". A line whose only records are outside the period has no figure (`status`/`reason` `negative_activity_total`, an open item that says every record is outside the reporting period).
- **Across a boundary: counts the share of its days inside.** `counted_quantity = quantity x days_inside / days_total` (days inclusive, exact, nothing rounded before the end). Example: electric bill 2024-12-15 to 2025-01-14 is 31 days, 14 in FY2025: 286,560 kWh x 14/31 = 129,414.19 kWh counted (before: 286,560). Step 1 row: `crosses_period: true`, `share_in_period: 0.4516...`, `period_boundary.counted_fraction` and `period_boundary.allocation`; the line total, the category and Scope 1 and 2 totals, the trace, the workpaper's Sources sheet and the monthly coverage all use the counted quantity. Line flag `crosses_reporting_period` is unchanged.
- **Q-005 trigger renamed: `cross_year_counted_in_full` is now `cross_year_counted_in_part`** (severity `info`). Detail: `days_inside`, `days_total`, `share_percent`, `counted_fraction`, `allocation`, `counted`. Message: "... 14 of 31 days (45.2%) fall in the reporting period. Only the 14 of 31 days inside the period are counted: 45.2% of the accepted amount. Confirm that is right for this bill." The workpaper's Check column reads "Bill runs across the reporting period (counted in part)"; findings saved under the old id still read as before.
- **One setting, `settings.period_allocation`** (`PATCH` of the engagement settings; `"pro_rata"` default, or `"full_in_end_year"`). Under `full_in_end_year` a crossing record counts in full in the reporting period its service period ENDS in, and zero in the other; the zero-day rule is unchanged. An unknown value is a `422`. The code default is `DEFAULT_ALLOCATION` in `services/period_allocation.py` (Claire's question 11).
- **Schedule** (`GET .../calculation-lines/{line_key}/schedule`): `values[]` and `rows[]` gain `counted_share` (`{days_in, days_total, fraction}` or `null` when the record has no usable dates) and `counted_quantity` (`null` until the value is accepted); the response gains `period_allocation`. `coverage[].quantity` is now each month's part of the counted quantity, so the months add up to the line total. `coverage_totals` (workpaper only): `line_total` is the counted quantity; the months plus `undated` are `line_total`; `outside_period` is the part NOT counted (information). The workpaper's Monthly sheet row is now "Outside the reporting period (not counted)".
- **Records with no service period are unchanged** (held out until a period is accepted, or counted whole once accepted and `date_missing`); an engagement with no reporting period still has no totals.
- **Rejected dates:** a rejected service period is no service period (as today): the record counts in full like any accepted quantity with no period (`date_missing`, flag `no_service_period`); the schedule, coverage and workpaper read the same accepted dates as the recalculation.
- **Sign-offs:** the basis gains part `rules` (`stale_parts` may hold `"rules"`, reason "calculation rules"); a sign-off made before this change shows changed since signing.
- Debo: show "14 of 31 days counted" next to a crossing record from `counted_share` and `counted_quantity`; "Outside the reporting period: not counted" when `counted_share.days_in` is 0 (and `counted_quantity` 0). Retire the wording "counted in full because you accepted it" for both cases, and the flag texts for `crosses_reporting_period` and `counted_outside_reporting_period` (now `not_counted_outside_reporting_period`). The Q-005 trigger to match is `cross_year_counted_in_part`.

## New: `GET /engagements/{engagement_id}/documents/review-state` (9 Dec 2026)

One read for what Supporting documents needs for every document, in place of three reads per document. No migration, no AI call, no change to any existing route's answer. Debo: use it in place of `GET /pipeline/evidence/{id}/latest-run`, `GET /documents/{id}/extraction-result/latest` and `GET /documents/{id}/reviews` when you load the list (keep those for one opened document). Details in [supporting-documents.md](supporting-documents.md#get-apiv1engagementsengagement_iddocumentsreview-state).

## Activity log: empty initials instead of "?" (9 Dec 2026)

No route is new, no migration. `GET /engagements/{id}/activity`: `actor.initials` is `""` (it was `"?"`) when the actor name has no letters. The frontend already falls back to its own initials and shows an empty avatar. See [activity-log.md](activity-log.md).

## Data quality findings carry a short title, a summary and the documents they name (9 Dec 2026)

No route is new, no migration, no number moves. Every finding in `recalculation.quality_checks[]` gains fields so a screen can show one readable line per finding instead of the whole sentence: **`title`** (2 to 5 words; `message` is unchanged and stays the detail to fold behind a "Details" control), **`document_refs[] {document_id, file_name}`** (the documents the finding is about, in order, with their file names, so no screen has to parse the sentence) and, for some findings, **`summary`** (the key fact in a few words, shown after the title). The same `title`, `trigger` and `document_refs` are on each unresolved possible duplicate in `needs_input[]` (`kind: "possible_double_count"`), and `title` is on each record flag (`rows[].quality[]`, `calculation_lines[].records[].quality[]`). Old clients ignore them; a client that gets no `title` (an older backend) shows `message`.

| Trigger | Title | Summary |
|---|---|---|
| `missing_month` | Missing months | the months: `Mar, Apr` (year only when they span years; at most 4, then `+N`) |
| `incomplete_year` | Period gap | the days not covered: `15 Jan – 2 Feb` (at most 2, then `+N`) |
| `duplicate_statement_in_same_file` | Statement printed twice | |
| `same_document_reuploaded_with_different_file_name` | Same document twice | |
| `duplicate_period_amount_with_different_invoice_id` | Same bill on two documents (vehicle fuel: Same fill-up on two documents; refrigerants: Same service entry on two documents) | |
| `duplicate_counting_risk` | Possible duplicate (vehicle fuel: Same fill-up twice; refrigerants: Same service entry twice) | |
| `revised_bill_replaces_earlier` | Bill revised | |
| `overlapping_period` | Overlapping days | |
| `overlap_same_source_different_document_id` | Overlapping bills | |
| `cross_year_counted_in_part` | Bill crosses period edge | `14 of 31 days counted` (`pro_rata`); `Counted in full` or `Not counted (ends next period)` (`full_in_end_year`) |
| `cross_year_counted_in_full` (before 9 Dec 2026) | Bill crosses period edge | `14 of 31 days in the period` |
| `outside_period` | Outside reporting period | the records' dates: `1 Mar – 31 Mar` |
| `date_missing` | No service period | |

- **Who is named.** `missing_month` and `incomplete_year` are about bills that are missing or short, so `document_refs` is `[]` for them (the bills that exist are not the problem); a screen offers no document link.
- **One sentence corrected.** The different-accounts duplicate and overlap messages said "Confirm they are separate meters" for every source. For vehicle fuel it now says "separate fill-ups" (and "not one fill-up counted twice"), for refrigerants "separate service entries"; bills and every other source still say "meters" and "bill".
- The Excel workpaper's Warnings sheet is unchanged (it already has a short name column and the full message).
- Debo: show `title` (never cut) and `summary` after it, then the `document_refs` file names as compact links (ellipsis, full name on hover; more than two behind a "+N" button), then one action; put `message` behind "Details". Fall back to `message` when `title` is absent.
## Methodology review fills what the engagement already knows (9 Dec 2026)

No route is new, no migration, no AI call. `GET .../methodology-review` now also suggests, as pending values that still need Accept, the reporting period, Scopes covered and the facilities in the boundary from Engagement setup (`suggestion.origin: "setup"`), and "Yes" for each Scope 1 and Scope 2 category that has a supporting document placed in it (`origin: "evidence"`, with `documents` and `documents_total`). Never overwrites an accepted, edited or rejected value, nor an AI suggestion. Details in [methodology-review.md](methodology-review.md). Debo: show `origin` `setup` as "From Engagement setup" and `evidence` as "From supporting documents", not with the AI marker; an empty value shows nothing.

## Fix B2: `ai_disagrees` no longer fires on values that are equal once units and format are normalised (9 Dec 2026)

No route is new, no migration, no AI call, no field change. **Behaviour only: which values get the `ai_disagrees` flag.** Sustentra's AI and the rules count as agreeing when they differ only by unit or printed form. A false agreement is worse than a false flag (Accept all would take a wrong value), so every rule fails toward "disagree":

- **Quantities in different units** (only units with a fixed factor: therm, MMBtu, kWh, MWh, gallons, litres, kg, lb and so on): the AI's value is converted to the rules' unit and may differ by at most half a unit of the last printed digit of the less precise reading, and never by more than 0.01% of the rules' value. 1,362 MMBtu and 13,620 therm agree; 318.4 MWh and 318,400 kWh agree; 100 kg and 220.46 lb agree. 1,362 MMBtu and 13,685 therm, 100 kg and 220.4 lb, and 100 gal and 378.5 L are flagged. The same unit is compared exactly. Units with no fixed factor (ccf and therm) are flagged as before.
- **`*_unit` fields** (`activity_unit`): not a flag of its own when it differs only by a convertible unit, the paired quantity agrees after conversion, and the unit the AI gave is the unit of its own quantity. Rules 318.4 MWh against the AI's 318.4 MWh with unit "kWh" stays flagged on the unit.
- **Dates:** ISO, "Feb 04, 2025", "February 4th, 2025", "4 Feb 2025" and "02/04/2025" (month first) are the same day. The whole string must be the date (an ISO time part is allowed): "2025-02-04 / 2025-03-05" is not 2025-02-04, and "October 1" with no year is not a date.
- **Fuel type:** the same words with case, spaces, `_` and `-` alike ("NATURAL GAS", `natural_gas`, "nat gas"). A longer phrase is another fuel: "renewable diesel", "Diesel Exhaust Fluid" and "residual oil" are not "diesel" or `fuel_oil`.
- **Names:** `facility_name`, `service_address` and `technician_name` must match exactly after case, punctuation and spacing ("Acme" and "Acme Fresno Plant", "123 Main St" and "123 Main St Unit 4" are flagged). `supplier_name`, `merchant_or_supplier` and `customer_name` may differ only by legal suffixes (inc, llc, ltd, co, corp, corporation, company, lp, plc); "&" reads as "and", so "PG&E" is not "PG". "Halvorsen Cold Storage Inc." and "Halvorsen Fresno DC" are flagged. This replaces the earlier rule that let one name be the start of another.
- **Identifiers** (`*_number`, `*_id`, `*_no`): compared as text, never as numbers. "0012345" and "12345" are flagged; "12-345" and "12 345" agree.
- **Existing documents:** the flag is stored at read time, but Accept all now also checks a stored `ai_disagrees` against its `ai_alternative` when it runs (same rules), so documents read earlier stop being held without a re-read. The flag and `ai_alternative` still appear on those items until the document is re-read; a held value (`skipped[].reason: "ai_disagrees"`) is now only a real disagreement.
- Debo: nothing to wire.

## B1: a bill's SERVICE ADDRESS column names its facility, not the BILL TO company (9 Dec 2026)

No route is new, no migration, no AI call. The rules reader (stationary fuel and electricity bills) now reads `facility_name` and `service_address` from the lines in the column under a bare "SERVICE ADDRESS" heading (also "Service location", "Premises", "Service at", "Premises address"). Before, a bill laid out as "BILL TO" (left) and "SERVICE ADDRESS" (right) gave the customer company as `facility_name` and no `service_address`, so no bill could be placed on its Setup facility. The bill-to column is never read as the site there; a block with no name line gives the address only. A bill with no such heading is read exactly as before. A "City, ST" line with no postal code now closes a service block's address ("4410 E Harlan Ave, Fresno, CA").

- **Placement.** When the extracted facility name is the engagement's own company name (after case, punctuation and "Inc/LLC" are set aside) and no Setup facility carries that name, the name is ignored and the address (then the meter) decides. A Setup facility really named like the company still matches by name.
- **Numbers.** No quantity, unit, period or factor changes. Only which facility a bill lands on, and so which facility's lines it counts in: a Fresno bill that sat Unassigned now counts under Fresno.
- Debo: nothing to wire. `facility_name` and `service_address` keep their shape; they now hold the site's values.

## The rules reader no longer turns summary lines into records (9 Dec 2026)

No route is new, no migration, no AI call. Two readings of the rules reader (not the AI) double-counted a document. **A fleet-card statement's "STATEMENT TOTAL" line is no longer a fuel transaction** (it was record 19 of the Halvorsen Q1 statement: 1,765.31 gal borrowed the first row's date, on top of the 18 real fills). A row whose label cell (in any column) is only a total, subtotal, grand total, statement total, total gallons or summary is never a record, and neither is anything under it; a last line with no date and no identifier that equals the sum of the dated lines above it is skipped too. **A refrigerant work order's quantity table is one service event, one record**: the recovered, added (top-up) and net lines of a gas are fields of one record (recovered goes to `refrigerant_recovered`, added to `refrigerant_added`; a net line is ignored when an added line is printed), and a priced invoice line repeating the same gas and quantity is dropped. Logs (a row per date) and supplier invoices with no service table are read as before.

- **Numbers.** Halvorsen fuel card, before: 19 records, 1,686.259 + 79.051 + 1,765.31 = 3,530.62 gal (the total counted twice over); after: 18 records, 1,686.259 gal diesel and 79.051 gal gasoline. Work order RTU-3 R-404A, before: 4 records and 12.5 + 12.5 + 12.5 = 37.5 lb counted as added; after: 1 record, 12.5 lb added, 0 lb recovered.
- Debo: nothing to wire. Already-read documents keep their records until re-read.

## An email's attachments are read as documents of their own (B7, 9 Dec 2026)

One migration (`0058_email_attachment_key`, a nullable column and a unique index), no route, no AI call, no setting. **Reading an `.eml` or `.msg` that has attachments of a supported type (csv, Excel, PDF, Word, photo or scan; also those of messages forwarded inside it) now makes each attachment a document of its own and the email counts nothing.** Before, the email was read as text only: a short body with a fuel word could be typed `CT-S1-MOBFUEL` with one record and no quantity (a `fueling_location` only), and the attachment's rows were never read.

- **The attachments.** Each is a child document of the email (`parent_document_id` set, `parent_pages` null), same engagement, batch and uploader, queued or read like any upload and typed by its own content. Not made: inline images, macro files, programs, files whose bytes do not match their name, unsupported types (zip and the like); at most 50. Each child carries `parent_attachment_key` (`<position in the email>:<sha256 of the bytes>`, never the file name, which storage rewrites) and the database refuses a second child with the same parent and key, so a re-read, or two reads at once, make none twice. Not made either: an image the message shows (`cid:` in its HTML, marked inline, or a small image or `image001`/`logo`-style name typical of a signature), macro files, files over the upload limit; attachments past 50 are not added and the email's sentence says how many. Reads: queued mode queues each child as its own run; inline mode reads the children one run each, after the email's own run has ended.
- **The email.** Its read ends with the existing halt `split_into_documents` (plain sentence: "This email has an attachment, added as a document of its own: x.csv. The email itself counts nothing."), no type, no values, `split_parts` set, so it shows no empty record and is kept out of the totals, as a split PDF is. If the email's own text states quantities with units, the sentence adds "The email's text also mentions quantities; check them." An email with no readable attachment is read as before.
- **Numbers.** None move; an email never had a quantity. Hand-worked (fictional Fresno DC propane, 12 monthly rows): 612 + 588 + 640 + 625 + 655 + 630 + 648 + 662 + 619 + 644 + 601 + 579 = 7,503 gal, now readable once the CSV is typed. The footer line "SAMPLE - FICTIONAL" is not a record.
- **Type.** The classification rules are unchanged: a propane log that names forklifts is not typed by itself (it halts `unsupported_document` with "CT-S1-MOBFUEL is likely"); a reviewer chooses the type, and with either `CT-S1-MOBFUEL` or `CT-S1-FUELQTY` the CSV gives 12 records.
- Debo: a child of an email has `parent_document_id` and no `parent_pages`; show it under its email like a split part (no page range). The email row's halt is `split_into_documents`.

## AI agreement check: a second, independent reading labels each value (9 Dec 2026)

PR 3 of 3 of the AI agreement work. No route is new, no migration. **The check is off by default and is not turned on in the staging or production config files (`AI_AGREEMENT_CHECK_ENABLED`, needs `AI_SUGGESTIONS_ENABLED`): with it off every route, payload and number is byte-identical to today (a test proves it).** With it on, Sustentra's AI reads each document once more, independently (up to 10 calls per document; a log is sampled evenly; it stops at 80% of the organization's monthly AI limit), and every value the rules read gets a state on its extraction item: `agree`, `disagree` (carries the AI's value, and raises the existing `ai_disagrees` flag and `ai_alternative`), `ai_silent` or `not_checked`. Full contract: [ai-agreement.md](ai-agreement.md).

- **Numbers.** Flags move nothing: the check never writes a rule value, unit, record or candidate id, and no calculation reads the states. With the check on, a number can change only through the `ai_disagrees` hold that Accept all already applies (PR 1), exactly as a person's own accept or edit would. Hand-worked (fictional gas bill, illustrative 0.05444 kg CO2/scf and 5.306 kg CO2/therm): the rules read 6,692 ccf, Sustentra's AI read 6,939.6 therm. The stored value stays 6,692 ccf. Accepted as 6,692 ccf: 669,200 scf x 0.05444 = 36,431.2 kg CO2. Edited to 6,939.6 therm: 6,939.6 x 5.306 = 36,821.5 kg CO2, 390.3 kg more. The value waits for that choice; the flag alone changes neither. A test recalculates fixtures with a disagreement on every value and the results are byte-equal.
- **A check that stops or fails never makes a document partly read** and never blocks Accept all, export or sign-off: it adds no warning, and the values it could not read are `not_checked` (`reason`: `cap_reached`, `check_limit`, `read_stopped`, `no_text`, `ai_off`, `not_asked`). The usual read keeps its own limits and warnings exactly as before.
- **Where the state appears (only while the check is on).** Each extraction item: `ai_check {v, state, reason?, kind?, ai_value?, ai_unit?}`; the extraction result: `ai_check_summary` (counts and codes). Evidence tree document rows: `ai_check {agree, disagree, ai_silent, not_checked}` over the values still waiting for a decision, and `ai_disagrees_open`. Line schedule: `rows[].activity_quantity.ai_check` and, on a disagreement, `ai_read {value, unit, page, sheet, cell}`; `cells[*].ai_check`; the same on `values[]`. Accept all preview and POST: `agreed` (a count of accepted values both readings agreed on). Ask Sustentra's lookups carry the state on the values they already return (`ai_check`, `ai_read`, `ai_read_unit`; tree `ai_check`, `ai_disagrees_open`; schedule `ai_disagrees_by_month`).
- A re-read re-runs the check for that document and replaces every state; old states are never merged. The Activity log gets no new event and holds ids and counts only; no text names a vendor or a model.
- Debo: nothing to wire while the setting is off. When it is on, see [ai-agreement.md](ai-agreement.md): a chip from `items[].ai_check.state` (`agree` neutral, `disagree` as today's `ai_disagrees` note, `ai_silent` muted or hidden, `not_checked` hidden), an `ai_disagrees_open` badge on tree rows, an `ai_read` tooltip on schedule cells, and "Rules and Sustentra's AI agree on n of these" from `agreed` in the Accept all dialog. Do not add the states to `validation_flags` handling.

## E8 (R34): a correction that replaces a value needs a reason (7 Dec 2026, rule narrowed 9 Dec, `quantity_basis` exempt 9 Dec)

`PUT /evidence/{evidence_id}/fields/{field_name}/review` with `decision: "edited"` and no reason (`reviewer_note` missing, empty, blank or with no visible character: spaces, U+200B, U+FEFF, U+2060, U+200E, U+180E and the like) answers `422 {"detail": "reason_required"}` and stores nothing, **when the edit replaces a value the field already has**: the reading has a non-blank value for it, or an accepted or edited decision stands on it. This is the same rule as `POST /documents/{id}/added-values` (one shared check, judged on the server's own reading and decisions, never the client's candidate). When the reading has no value and no decision stands, the note stays optional (a fill, not a correction). The extracted value stays on record in `candidate_snapshot`. `reviewer_note` max is 1000 (was 500). A control character other than newline and tab in any note (NUL would be a 500 in Postgres JSONB) answers `422 {"detail": "note_invalid"}`. Accept, reject (still `400`, a reason required), and needs_more_evidence are otherwise unchanged. No numbers move. **Exempt:** the field `quantity_basis` (which of a bill's two printed quantities counts, `primary` or `alternate`, E7) never needs a reason, because it chooses between two values the bill prints instead of correcting a misread one; a note, when sent, is still cleaned (`note_invalid`) and its values are validated as before. Every other field keeps this rule. Debo: the Correct form needs a reason field (1-1000 characters), required when the field already shows a value (send `reviewer_note`); show the 422 as "Say why the value is corrected".

## Accept all holds values Sustentra's AI read differently (9 Dec 2026)

No route is new, no migration, no AI call. **The only change: Accept all (the document route and its preview, which is also the "bulk review" route with `field_keys`) no longer accepts a value flagged `ai_disagrees`, even with `include_flagged`.** It waits for a person. A single Accept or Edit of that value works exactly as before. Every other flag is unchanged. Accept all runs on one route only (`POST .../accept-all` and its `/preview`); the request-reply saves and the calculation-line routes have no bulk accept, so there was nothing else to change.

- **Before:** `ai_disagrees` was an ordinary warning (`skipped[].reason: "flagged"`, `warning_codes: ["ai_disagrees"]`), so `include_flagged: true` accepted the rules' value. **After:** `skipped[].reason: "ai_disagrees"`, `warning_codes: ["ai_disagrees"]`, plus `ai_alternative: { value, unit, source_reference }` when the item has one; `held.ai_disagrees` counts them; `would_accept` and `expected_count` leave them out. With no `include_flagged` the value was `flagged` before and is `ai_disagrees` now. A value with `ai_suggested` or `ai_conflict` keeps `ai_reading`; an already decided value keeps `already_decided`.
- Audit: `review_values_bulk_accepted` metadata gains `held_ai_disagrees` (a count, never a value).
- **Numbers.** Hand-worked, fictional gas bill, Hub 2025 natural gas 53.06 kg CO2/MMBtu, 1.026 MMBtu/Mscf: the rules read 6,692 ccf, Sustentra's AI read 6,939.6 therm. Before, Accept all with `include_flagged` counted 6,692 ccf = 669,200 scf x 0.001026 = 686.5992 MMBtu x 53.06 = 36,430.95 kg CO2. After, it counts 0 until a person accepts 6,692 ccf (the same 36,430.95 kg) or edits to 6,939.6 therm (693.96 MMBtu x 53.06 = 36,821.5 kg). No stored number changes; only future bulk accepts count fewer values.
- Debo: no new route. Show the skip reason `ai_disagrees` ("Sustentra's AI read a different value") for the held value and, from `skipped[].ai_alternative`, the AI's value and unit next to the rules' value; add `ai_disagrees` to the reasons in `frontend/features/s1/api/acceptAll.ts` and the "N held back" line. The value keeps its own Accept and Edit buttons.

## E8 (R34): a correction that replaces a value needs a reason (7 Dec 2026, rule narrowed 9 Dec)

`PUT /evidence/{evidence_id}/fields/{field_name}/review` with `decision: "edited"` and no reason (`reviewer_note` missing, empty, blank or with no visible character: spaces, U+200B, U+FEFF, U+2060, U+200E, U+180E and the like) answers `422 {"detail": "reason_required"}` and stores nothing, **when the edit replaces a value the field already has**: the reading has a non-blank value for it, or an accepted or edited decision stands on it. This is the same rule as `POST /documents/{id}/added-values` (one shared check, judged on the server's own reading and decisions, never the client's candidate). When the reading has no value and no decision stands, the note stays optional (a fill, not a correction). The extracted value stays on record in `candidate_snapshot`. `reviewer_note` max is 1000 (was 500). A control character other than newline and tab in any note (NUL would be a 500 in Postgres JSONB) answers `422 {"detail": "note_invalid"}`. Accept, reject (still `400`, a reason required), and needs_more_evidence are otherwise unchanged. No numbers move. Debo: the Correct form needs a reason field (1-1000 characters), required when the field already shows a value (send `reviewer_note`); show the 422 as "Say why the value is corrected".

## Sustentra's AI fills a log's header fields only (9 Dec 2026)

No route is new, no migration, no field changes. **Behaviour only: where Sustentra's AI may suggest a value the rules left empty.** A per-type table (`reference-data/extraction-config/ai_fill_policy.json`, source "AI-T1 run 8 Dec 2026, 72 fictional documents") now decides it. **No calculated number moves**: a suggestion is pending until a person accepts it and counts in no total, so a suggestion that is no longer offered never changed one. Hand-worked (fictional, natural gas, 53.06 kg CO2 per MMBtu): a two-record log with record 1 reviewed at 1,000 MMBtu and a pending AI suggestion of 2,000 MMBtu on record 2 is 1,000 x 53.06 / 1000 = 53.06 t CO2 today; with the suggestion no longer offered it is 53.06 t. A test recalculates fixtures both ways and the results are identical.

- Single bills (`CT-S2-ELEC`, `CT-S2-THERMAL`, one-record `CT-S1-FUELQTY`) and utility bundles (several records of `CT-S2-ELEC` or `CT-S2-THERMAL`): any targeted field may be suggested, as before.
- Logs (several records of `CT-S1-FUELQTY`, and `CT-S1-MOBFUEL` and `CT-S1-REFRSVC` at any size): only the header fields (supplier, account number, facility, service address, statement date). Row values (quantity, unit, fuel, vehicle, refrigerant amounts) are no longer suggested.
- A document type that is not in the table is suggested as today, and logged once per run so it can be added.
- A re-read still offers a suggestion a person already accepted, so an accepted value is never voided by the new rule.
- Debo: probably nothing to wire. On a log, an empty row value now stays empty (`field_not_found`) instead of showing a suggestion; the Review page already handles both.

## AI-T1: optional OCR (`--ocr`) (9 Dec 2026)

**No number changes; internal test tool; production unchanged.** `backend/scripts/ai_t1_run.py` gains `--ocr`, `--max-ocr-usd` (default 2) and `--ocr-cache`. Default off: a run without `--ocr` behaves as before. With it, scans and photos go through the app's own Textract path, the output is cached per file hash, a page that could pass the cap is not read (Read in part), and the summary reports Textract pages and cost apart from the AI cost. No route, migration or app setting changes. Debo: nothing to do.

## AI-T1: Bedrock Converse provider for comparing models (8 Dec 2026)

**No number changes; internal test tool and an opt-in provider; production unchanged.** No route is new, no migration, no change to staging or production config. `AI_PROVIDER` stays `anthropic` by default and the deploy files are untouched.

- New provider `bedrock_converse` (Amazon Bedrock Converse API, non-Anthropic models), reachable only by setting it explicitly. `backend/scripts/ai_t1_run.py` gains `--provider {anthropic,bedrock}`, `--model`, `--region`, `--price-input` and `--price-output`; the default (`anthropic`, the app's configured model) behaves as before. The summary now names the provider and model of the run (internal tool output only).
- Prices for the compared models live in `adapters/llm/pricing.py` with their source and date; a model with no price refuses to start unless a price is given. The `--max-usd` cap works the same way as for Anthropic. See docs/ai_t1.md, "Comparing Bedrock models".
- Debo: nothing to do.

## Methodology review: PR 2 of 4, actions on a whole Methodology box (8 Dec 2026)

PR 2 of 4: actions on a whole Methodology box. Two routes are new, no migration, no AI call. **No number changes except exactly as accepting each field one by one would**: a whole-box Accept runs the same accept on each field, so the stored decisions and the calculation are identical to accepting them one at a time. Hand-worked (Kansas City Plant natural gas, 65,000 MMBtu; CO2 3,448.9 t, CH4 0.065 t, N2O 0.0065 t): a pending GWP suggestion of AR4 calculates on the default AR5, 3,448.9 + 0.065 x 28 + 0.0065 x 265 = 3,452.4425 t CO2e; after Accept on the GWP box (or the GWP field) it calculates on AR4, 3,448.9 + 0.065 x 25 + 0.0065 x 298 = 3,452.462 t CO2e. Nothing moves until a person accepts.

- **`POST .../methodology-review/boxes/{box}/accept`** (writers): accepts every pending field of the box that has something to accept, in one transaction. `200 { box, label, accepted[], skipped[{field_id, label, code, reason}], fields[] }`; skipped codes `not_shown`, `already_decided`, `nothing_to_accept`, `cannot_accept`, `history_full`, `would_stop_calculation` (a Scope 2 emission factor row naming a source with no electricity or no steam and heat table, 40 CFR Part 98 Subpart C: accepting it would set aside all purchased electricity or heat; left for its own Accept), `needs_single_choice` (a GWP row whose acceptance would stop the calculation: two general sets, or a 20 or 500 year horizon; left for its own Accept until PR 3) and `has_issue` (reserved for PR 3; never returned yet). A field that cannot be accepted never stops the others. `409 { code: nothing_to_accept | box_hidden, message, box, skipped[] }` when nothing could be accepted (the same `skipped` as a `200`), `409 busy_try_again` when a deadlock or lock timeout hits (also on single-field actions), `404 box_not_found` for an unknown box, `403` provider_admin, `409` archived engagement. Each accepted field's history event also carries `box`. One audit and activity event `methodology_box_accepted` (box, count, field ids; never a value).
- A confirmed consolidation approach counts a facility no entity names as 0, flagged as an open item (it is not a fallback to Setup). That is by design and a whole-box Accept does exactly what accepting each field does, so it is not guarded.
- **`GET .../methodology-review/boxes/{box}/history?limit=`** (readers): the box's fields' events and its own, newest first, each with the field label, before and after in plain words (`from_text`, `to_text`), who and when. `limit` 1 to 200, default 50.
- **`boxes[]` gains `request_key`** (`box:<id>`; `notes_key` was added in PR 1): a client request on a whole box is `POST /requests` with `source.origin: "methodology_row"` and `source.fieldKey: request_key`, one open request per box, filed on the box's group node of the Requests tree (Scope 2 location-based and market-based on `methodology:scope2`). Requests on a single line work as before. An unknown `box:` key is `404 box_not_found`.
- **Notes on a box** need no new route: post `methodology_section` notes with `target_key = notes_key`; notes written under a group id before this change stay on the box that has the same id. The notes show in the activity feed and the workpaper's Notes sheet.
- **Activity log**: new event `methodology_box_accepted`, "<who> accepted N items in <box> in Methodology".
- Activity filter: filtering by one Methodology field (`target_type=methodology_field&target_id=<field id>`) also returns the `methodology_box_accepted` events that included it. Debo: add `methodology_box_accepted` ("Methodology box accepted") to the Methodology event filter chip (`frontend/features/s1/api/activity.ts`).
- History `edited` is true for an edit event; a record that lost its oldest events to make room shows `from_text: "unknown"` on its first kept event (additive stored key `history_trimmed`, never returned).
- Debo: add an Accept button to each box (call the accept route, then reload or merge `fields`; show `skipped[].reason` for what was left; on a `409` show `detail.message` and, if useful, `detail.skipped`), a History button per box (the history route, drawn from `text`, or from `label`, `from_text` -> `to_text`, `by` and `at`), "Add to request" per box with `source.fieldKey = boxes[].request_key`, and Note per box with `target_key = boxes[].notes_key`. For Scope 2 location-based and market-based requests send the box label as `itemLabel`.

## Methodology review: PR 1 of 4, Methodology boxes and new fields (8 Dec 2026)

PR 1 of 4: Methodology boxes and new fields. No route is new, no migration. **No number changes**: nothing in the calculation reads any field this change touches (it reads only `consolidation_approach`, `entity:*`, `factor:scope1|2:*` and `gwp*`). Evidence: (1) the recalculation scenarios of the shared snapshot harness (`calc_trace/panel_shape_snapshot`: stationary, mobile and electricity lines, with company figures, a consolidated share, no regions, coal and propane decisions) written by the engine before and after this change are byte-identical (sha256 `0fa80989...1aae2`); (2) a test attaches the GWP set, the emission factor sources and the consolidation basis from Methodology records with and without every new or changed field and runs the engine on both: the whole result is identical. Hand-worked, fictional Kansas City Plant natural gas, 65,000 MMBtu, EPA Hub 2025 Table 1, AR5: CO2 65,000 x 53.06 kg = 3,448.9 t; CH4 65,000 g = 0.065 t x 28 = 1.82 t; N2O 6,500 g = 0.0065 t x 265 = 1.7225 t; **3,452.4425 t CO2e before and after**.

- **`GET .../methodology-review` gains `boxes[]`**: `{box, label, field_ids, row_groups, shown, notes_key}` in the sheet's order (11 boxes: `boundary`, `gases`, `scope1`, `scope2_location`, `scope2_market`, `biogenic`, `exclusions`, `factors`, `gwp`, `calculation`, `base_year`). Every catalog def gains `box`. `shown` is `false` only for the three scope boxes, by Scopes covered (with no value at all all three show). The groups are unchanged. See "Boxes" in methodology-review.md.
- **`GET` gains `unplaced_notes[]`**: counts of live section notes filed under a key that is not a box (the old combined `scope2`), `[]` when none. Never moved.
- **Scopes covered** (`scopes:covered`) takes `Scope 1`, `Scope 2 location-based`, `Scope 2 market-based`. A stored `Scope 2` is returned as both Scope 2 options; stored `Scope 3` / `Not stated` are returned as stored; a new save of either is `422`, a Revert that brings one back works, and **Accept** of an older suggestion holding one drops it and takes the rest (nothing left: the usual "nothing to accept" `409`). A stored value naming no current scope reads as no value, so all three scope boxes show. Nothing stored is rewritten.
- **Scope 2 instrument types** (`scope2:instruments`) is free text (was a multiselect). A stored list is returned as text and still accepts, reverts and edits. Its row shows with the Scope 2 market-based box (the "shown only while a market category is Yes" rule and `shown_note` are gone).
- **New box "Base year and recalculation"** (group `base_year`, so a new Requests node `methodology:base_year`): `base_year:year` (new kind `year`: a whole number 1990 to the year the reporting period ends, the current year without a period; `422` otherwise), `base_year:policy` (text, must appear), `base_year:restatement` (text, only with a value).
- **Source records** gain the option `Other` (its text in `wording`, required: `422` when blank); free additions stay.
- **Gas rows** (`gas:*`) follow sheet row 9, one row "only if the company has a value" (they were always shown). While no gas has a value, a suggestion or a reviewer-added line, none shows; once one has, all seven show together (a gas the documents do not mention reads Not mentioned). New catalog key `shown_with_any` (the seven ids); `required` is `false` on each; `reveal` on a gas now works.
- **Sustentra's AI** (prefill prompt version `3` to `4`, so the next read is fresh): scopes as the three options, instrument types as text, base year, recalculation policy and restatement. No customer text names a vendor or model.
- Debo: wire `boxes[]` (draw the page box by box, hide a box with `shown: false`), the `box` on each catalog def, the new `year` kind editor (number input, 1990 to the period's end year), the Scopes covered options (three), instrument types as a text box, the new Base year box (3 fields), `Other` in source records, and "Notes on sections no longer shown" from `unplaced_notes`. Gas rows hide together until one has a value. Nothing is removed from the payload except `shown_note`.

## B-1 phase 2: a figure the read missed entirely becomes a record (6 Dec 2026)

Stacked on B-1 phase 1 (#524). No new route, no migration. **No number changes without a call to the route.** A new record adds exactly its own value, once saved; the hand-worked cases (fictional): January 100 + February 120 MMBtu = 220 x 53.06 / 1000 = 11.6732 t CO2; the missed March of 80 MMBtu added by hand: 300 x 53.06 / 1000 = 15.918 t (+4.2448 t); removed again: 11.6732 t. A February repeated by hand (120 MMBtu): 18.0404 t, flagged `Q-004 overlapping_period` (28 days), 11.6732 t once removed.

- `POST /documents/{id}/added-values` accepts `record_index: "new"` and builds the candidate itself when the read has none (see supporting-documents.md, Phase 2). New response key `record_index`. `field_not_on_type` now also checks the type's extraction configuration.
- Hand-added records go through the same review layer and the same data quality checks as read records (duplicates, overlaps, missing months). They are flagged, never hidden, never auto-resolved.
- **Hand-added records have a stable identity** (`added_record`), so a re-read never moves one onto another (the January and February read, March 80 and April 90 added: 390 MMBtu before and after a re-read that finds a March of its own). New request keys `record` and `more` (a whole record in one request); `record_index` in the answer; `record_index_now`, `added_record` on `/reviews`. A value added to a field a read record lacks fills that record. Removing every adding of a value voids its acceptances too (back to 220 MMBtu). A live hand-added decision is no longer marked `applies_to_candidate_id: null`.
- **A correction needs a reason (E8).** A highlight that replaces a value the field already has (the reading has one, or a reviewer's accepted or edited value stands on it) needs a `note` of 1 to 1000 characters after trimming: `422 reason_required` otherwise. A value the reading missed (no value, a field a read record lacks, a new record) keeps the note optional. The note limit is 1000 (was 500).
- A highlight saved on two readings of a conflict is one highlight: its decisions share `entered_group`, and DELETE of either takes them all back (otherwise the field would be left a conflict).
- `PUT .../review` on an `added-` candidate uses the stored candidate (the client's is ignored).
- `contracts/review_decision.schema.json` now lists `retracted` and the B-1 keys (`reviewed_location`, `added_by_reviewer`, `reviewer_entered`, `retracts_review_decision_id`) and `org_id`.

## E5 (R98b): a Sign-offs sheet in the Excel workpaper (7 Dec 2026)

Stacked on B-10 (#520, same export file). No route is new, no migration. **No number changes**: every cell of every other sheet is identical with and without the new sheet (a test builds both and compares each cell, number format and link).

- `GET /engagements/{id}/export` gains a sheet **Sign-offs** (after Notes, before Left out): the latest sign-off on each page, verification block and calculation line. Columns: Where (a line links to its Sources row), Kind, Signed by, Initials, Role, Signed at (UTC, written with the zone: `2026-12-02 10:00:00 UTC`), State (`Current` or `Changed since signing`), What changed since (the stale reason, e.g. "values, documents"), What it covered. A cancelled sign-off is not listed. Names and notes from people are written as text.
- The state is the one the sign-off screens show (`signoff_service.current_states`), so the workpaper and the screens agree. If the sign-offs cannot be read the sheet carries a sentence saying so and the export still succeeds.
- The content fingerprint covers the sheet, so a new sign-off, a cancel, or a change that makes a sign-off stale makes the next export a new saved copy.
- Debo: nothing to wire (a sheet in the download).

## E7 (R40): a bill printing two quantities for the same usage keeps both (6 Dec 2026)

Stacked on E6 (#543; same recalculation and reviewed-evidence files). Additive: no route, status or migration. A natural gas bill that prints one usage in a volume and in energy ("1,000 CCF" and "Billed therms: 1,037") now carries two extra values on its record in the extraction result: `alternate_quantity` (the second quantity; 1,037 therms is `103.7` `MMBtu`, as therm bills are already normalised) and `quantity_basis` (`primary` or `alternate`). The reader keeps its first quantity as `activity_quantity` exactly as before. Reader rules are narrow and silent when unsure: natural gas only, a volume read first, a usage label (billed, total, used, usage...), not a rate, year, history or money line, one candidate, and within 20% of what the first quantity is worth at the typical heat content.

Which counts, in order: a person's `quantity_basis` (accept keeps the default, edit to the other value switches), else the line's company unit (new setting `recalculation.company_units`, line key to unit, validated; else the unit of `reported_activity`, the located company workbook), else the reader's default (the unit the bill bills in: `alternate` when only the second quantity is labelled "billed", else `primary`). Only one ever counts: on the record the counting pair is `activity_quantity` and the other `alternate_quantity`; the counting one must be accepted like any quantity (until then the record waits in `awaiting_review`).

New flag, non-informational (bulk accept skips it, `include_flagged` does not lift it): `two_quantities` on `quantity_basis`, suggested label "This bill prints two quantities: choose the one to count". Frontend (Debo): show `alternate_quantity` and `quantity_basis` as the record's two quantities with a switch; a switch is a normal review decision on `quantity_basis` (edit with value `primary` or `alternate`). The record counts in the Evidence value tally with two more values.

Review follow-up: a quantity a person rejected (or asked for more evidence on) never becomes the counting one, whatever the company unit or the reader's default says; the accepted one keeps counting. A second quantity nobody has decided replaces an accepted first one only when a person chose it (the record then waits for it to be accepted). A first quantity that was rejected is replaced by an accepted second one. `awaiting_review[].fields` of such a record now also names `alternate_quantity` (second quantity open) and `quantity_basis` (choice not decided) beside `activity_quantity`.

Before to after (hand-worked, 1,000 ccf = 100,000 scf; 1,037 therms = 103.7 MMBtu; Hub Table 1: 0.05444 kg CO2 per scf, 53.06 kg per MMBtu): as ccf 100,000 x 0.05444 / 1000 = 5.444 t; as therms 103.7 x 53.06 / 1000 = 5.502322 t. A line whose company counts in therms moves 5.444 to 5.502322 t CO2 for such a bill (before: the CCF quantity always counted); a bill labelled "billed therms" moves the same way with no company unit; a line whose company counts in ccf, or a bill whose person chose, does not move. Records with a single quantity, other fuels and all other readers do not change.

## E6 (R30): a service period must be accepted before the record counts (6 Dec 2026)

No route, field or status code is new. A stationary, electricity or steam/hot/chilled water record whose service period was read by the rules and not yet accepted (or edited) by a person is no longer counted: it is listed in `awaiting_review` with `fields` `["service_period_start", "service_period_end"]` (or the one side still open), its category and scope read `incomplete`, and the Evidence tree shows it as waiting on "Service period start" / "Service period end" (`FIELD_LABELS`). Accept all (document and bulk) already accepts the period values together with the other fields of a record (a flagged period still needs a person, or `include_flagged`); once accepted the record counts as before. Unchanged: a period with nothing read, a period only Sustentra's AI suggested, and a rejected period are `date_missing` (the record counts undated, red dot); mobile transaction dates and refrigerant service dates; facility placement (automatic, waits on Claire G-21). Debo: show the two new field labels like any other open field.

Before to after (hand-worked, a record with its period read by the rules and not accepted): 100 MMBtu natural gas, Hub Table 1 53.06 kg CO2, 1 g CH4, 0.1 g N2O per MMBtu: CO2 5.306 t, CH4 0.0001 t, N2O 0.00001 t, then not counted until the period is accepted (then 5.306 t again). 2 MWh electricity on eGRID NYUP (240.99 lb CO2/MWh, 2,204.62 lb per tonne): CO2 2 x 240.99 / 2204.62 = 0.21862271 t (location and market based), then not counted until accepted. Same when only one side is unaccepted. Engagements whose periods were all accepted do not move.

## B-10: a Notes sheet in the Excel workpaper (6 Dec 2026)

No route is new, no migration. **No number changes**: every cell of every existing sheet is identical with and without the new sheet (a test builds both and compares each cell, number format and link).

- `GET /engagements/{id}/export` gains a sheet **Notes** (after Findings, before Left out). Columns: Where (the place in plain words, linked to a row of another sheet where one exists), Thread, Entry ("Note", then "Reply 1", "Reply 2" in the order written), Author, Written, Edited, Text. Notes on the same place form a thread; threads are ordered by their first note. Deleted notes are not listed. Moved examination notes keep their "[Moved from the examination note]" first line. The text is written as text (a note starting with `=` is never a formula) and cut at Excel's cell limit like every other text.
- Where, in words: "Calculation line: <category>, <line>", "Data point review: <category>, <line>, facility <id>", "Document: <file>", "Request: <id>", "Methodology review, question: <field id>", and for other places the kind and key. Links: a calculation line, its data points and boxes go to the line's first Sources row; a document to its Evidence row; a request to its Requests row. No link when the row does not exist.
- If the notes cannot be read, the file is still sent and the sheet says "The notes could not be read for this export, so none are listed here. Totals on the other sheets are unaffected."
- Place names for page, methodology and verification-block notes are plain words (a methodology question shows its label), never the raw key.
- **One-off:** every engagement gets one new saved copy on its first export after this deploys (the Notes sheet, even empty, is new content). Later unchanged exports reuse it.
- The workpaper's content fingerprint now covers the Notes sheet, so adding, editing or deleting a note makes the next export a new saved copy (an unchanged workbook still reuses its copy).

## B-1 phase 1: the highlighter, save a value the reviewer selected on the document, and take it back (6 Dec 2026)

Two routes are new, no migration. **No number changes**: with no call to the new route every total is identical (decisions only gain optional keys). A number moves only from the added value itself, once saved, exactly as for any reviewer correction.

- **`POST /documents/{document_id}/added-values`** fills or corrects a field the read already has, with the reviewer's page and region (or sheet and cell, or line, or no place). It is an `edited` review decision on the read's own candidate (the same service, lock and audit transaction as the review `PUT`), so it goes through the same review layer: the tree counts the field as accepted, the schedule and the recalculation include it, a later decision on the same value replaces it, rejecting it takes it out. Writers only (provider_admin `403`); refused on an archived engagement (`409 Engagement is archived.`), a document being read (`document_processing`), set aside (`document_set_aside`), a reference document, a locked category (`category_locked`). Details in [supporting-documents.md](supporting-documents.md#added-values-post).
- **`DELETE /documents/{document_id}/added-values/{review_decision_id}`** takes an added value back by adding a `retracted` decision (decisions are only ever added). The value returns to what it was before: an earlier decision applies again, else it is unreviewed.
- **New optional keys on every decision** (`GET /documents/{id}/reviews`, `GET /evidence/{id}/reviews`, `GET /candidates/{id}/reviews/latest`, the review `PUT` response): `reviewed_location` (null), `added_by_reviewer` (false), `reviewer_entered` (false), `retracts_review_decision_id` (null). New value of `decision`: `retracted` (a removal marker: no card). A removed decision also carries `removed_by_decision_id`. Every decision also carries `live` (true only for the latest decision that applies to its candidate). Frontend: build "added by hand" cards from decisions with `live: true` and `reviewer_entered: true`; draw `reviewed_location.bounding_box` on `BackendPageView` (fractions of the drawn page image); remove the demo-only `allowAddValue` gate and wire `onAddValue` to the POST (a place the reviewer drew), and "+ Add a value" to the POST with `location: null`.
- **Settled AI conflicts stay settled.** When a field has two readings (an AI conflict), a highlight goes on the one whose latest decision is accepted or edited, else the one already decided, else the first, so it never reopens the conflict.
- **Activity log**: `review_value_added` ("Value added by a reviewer"; "{actor} added {field} on {file} (page {n})") and `review_value_removed` ("Added value removed"). Ids only, never the value.
- **Not in this change (phase 2):** a value for a record or field the read did not produce (`record_index: "new"`), duplicate checks on such a record.

## B-9: Word and email files in their original layout (6 Dec 2026)

One route is new: `GET /documents/{document_id}/rendered` (documented in supporting-documents.md). No migration, no number changes, no AI call. New dependencies `mammoth` and `nh3` (with mammoth's `cobble`), pinned with uv in `backend/requirements.txt` and `requirements-dev.txt`; no system dependency (no LibreOffice).

- `.docx` is converted to HTML (mammoth); `.eml` shows its HTML body, else its text. Everything is sanitized with nh3 (allow-list of tags and attributes; no scripts, styles, forms, frames or remote images; links http, https or mailto; only the file's own images, as small `data:` images).
- The response carries `line_map`: each numbered line of `GET …/content` (the line a value is read from) to the element (`data-b`) and the text range holding it, so the page can outline a value. Word headers and footers are not part of the layout (`reason: header_or_footer`).
- Word packages go through the same zip budgets as reading, and every XML part is checked for a DOCTYPE before mammoth opens it. A layout over 100,000 blocks or 4,000,000 characters is refused (422), never cut.
- Hardening: every XML part of a Word package (by name, or named by a relationship) is streamed through the readers' expat check before mammoth runs: any DOCTYPE in any encoding or position is refused, and the package's XML is capped for this route at 4 MB and 150,000 elements unpacked, counted as it inflates. Every entry that is not media is scanned (not only `.xml` and relationship-named ones); entry names with `.`/`..` segments, backslashes or a leading `/` are refused. Markup is counted the way a browser reads it and refused beyond 200 levels or 50,000 tags before sanitizing. **The frontend must show `html` in a sandboxed iframe (no scripts) or under a strict CSP, not plain `innerHTML`.**
- Internal: `email_reader` keeps the sender's HTML body (`EmailPackage.body_html`) next to its text; `docx_parser.docx_parts` returns the header, body and footer lines (`docx_text` is unchanged).

## B-11: a single-fuel line sets the fuel type of the records a person placed on it (6 Dec 2026)

No route is new, no migration. **A bill the system placed is unchanged: it keeps waiting on "Fuel type" until a person accepts it (accept all still clears them in one click).** The system places a bill by the fuel it reads in it, so its placement is that reading again, never a decision. Only a bill a **person** moved onto a single-fuel line (the stored `placements` of the document's decision; a move that leaves the record where the system put it is no move) takes that line's fuel and stops waiting. Some totals rise, only for such bills (list below).

- **Rule** (`services/line_fuel.py`, read by the recalculation, so the schedule, coverage months, Evidence tree counts and Results agree). For a record a person placed on a single-fuel line (a stationary, biogenic or mobile line named after one EPA fuel): (1) a fuel type accepted or edited by a person is kept; if it names another fuel than the line's it is flagged `fuel_type_differs_from_line`; (2) nobody decided it and the document states nothing or the line's fuel: the line's fuel, "from the line"; (3) nobody decided it and the document states another fuel: kept, still waiting, flagged; (4) nobody decided it and Sustentra's AI has a pending suggestion of another fuel: kept, still waiting for a person to accept or reject the fuel, flagged (the suggestion is in `own_value`); (5) rejected or "more evidence": untouched. Lines named in the reviewer's own words, records on no line, and bills the system placed: unchanged.
- **Who placed it.** `POST …/documents/{id}/placements` now also stores `placedOn[<line key>] = {by, at}` (full name or email, time) in the document's decision; the generic item save keeps it. Moves saved before this change have no name or time: the fuel still comes from the line, `placed_by` and `placed_at` are null. A file saved from a request reply (`POST …/files/{file_id}/save`) writes `placedOn[<line>] = {by, at, picked: true}` (the person's pick, even of the line the bill reads onto). A replace gives the new document the old one's note only when a person had placed the old one; if the system placed the old bill the new one is system-placed and sets no fuel.
- **Recalculation** `GET …/recalculation`: new `fuel_type_notes[]` (only when not empty): `{document_id, record, source: "line" | "document", line_key, line_fuel, differs, decided, own_value, placed_by, placed_at}`; `flags: ["fuel_type_differs_from_line"]` on an `awaiting_review` item; `fuel_type_from_line` and `fuel_type_differs_from_line` among a category line's `flags`. **A document with a record whose fuel came from the line is not counted in `documents_reviewed`** (nobody accepted that fuel type). Suggested labels: "Fuel type taken from the line (placed by <name>, <date>)", "Fuel type differs from the line: check which is right" (non-informational).
- **Schedule** `GET …/calculation-lines/{key}/schedule`: `rows[]` and `values[]` carry `fuel_type_source` `{source, label, line_key, fuel, placed_by, placed_at}` and `fuel_type_flags` when it differs. `waiting_on` no longer lists "Fuel type" for such a record.
- **Workpaper**: the Summary lists each such record ("Fuel type from the line (not accepted as a value)": `<record>: <fuel>, from the line (placed by <name>, <date>)`), the "fully reviewed" count leaves those documents out, and the Sources note says nobody accepted their fuel type. Without such records every sheet is unchanged.
- **Accept all** (preview and POST): a `fuel_type` value that names another fuel than the single-fuel line a person placed its record on is left (`skipped[].reason` `flagged`, `warning_codes: ["fuel_type_differs_from_line"]`), even with `include_flagged`.
- **Before → after** (hand-worked in `tests/services/test_line_fuel.py`; fictional 212 MMBtu bill, EPA Hub 2025, GWP 28 / 265; Scope 1 stationary, t):
  1. Bill reads natural gas, system placed it on the Natural Gas line, fuel type not accepted: waits, 0 → **unchanged** (0 t CO2 / 0 t CO2e). Same for a bill reading diesel on its diesel line. (Staging values; no fixture total moves.)
  2. Same bill, a reviewer moved it to another facility's Natural Gas line: waits, 0 t CO2 / 0 t CO2e → **11.24872 t CO2 / 11.260274 t CO2e** (212 × 53.06 = 11,248.72 kg; CH4 212 g × 28 = 0.005936; N2O 21.2 g × 265 = 0.005618).
  3. Bill states no fuel, a reviewer filed it on the Natural Gas line (100 MMBtu): 0 → **5.306 t CO2 / 5.31145 t CO2e**.
  4. Bill reads diesel, unaccepted, a reviewer moved it onto the Natural Gas line: waits, 0 → waits, 0 (flag added). Diesel accepted by a person on the Natural Gas line: **15.67952 t CO2 / 15.731036 t CO2e before and after** (kept; flag added). Diesel bill the system placed on the diesel line: 0 → 0.
  5. Pending AI suggestion of diesel, reviewer put the bill on the Natural Gas line: waits, 0 → waits, 0 (flag added), until a person decides the fuel.
  6. Fuel type rejected; own-words line; bill moved off every line: unchanged (waiting).

## E2 (R05b): a company's own GHG calculation workbook is typed CT-GHG-WORKBOOK, not a mobile fuel record (6 Dec 2026)

No route or field change. Classifier signal only. A workbook of three or more visible sheets whose first visible sheet is the inventory summary (title naming a GHG inventory/summary/report, Scope 1 and Scope 2, tonnes CO2e as "t CO2e" or a "CO2e (MT)" column, a year, no bill labels) is `CT-GHG-WORKBOOK` (status `classified`, no review needed), and no evidence type is offered for its tabs. It sits in Block 1 with no values to accept. Debo: nothing to wire.

Review follow-up: when the workbook's tabs also read as a fleet fuel log, the document stays `classified` as `CT-GHG-WORKBOOK` (no values to accept) but `review_required` is true with note "The document may also be a fleet fuel log — confirm the type.", and the `CT-S1-MOBFUEL` candidate stays in `candidate_matches` (below its threshold, so it adds no targets). Claire's two samples both carry it.

Classifier corpus check (128 tracked sample documents, before and after): only `company_workbooks/sample_a_typical.xlsx` (`CT-S1-MOBFUEL` multi_type_candidate, 0.96 -> `CT-GHG-WORKBOOK` classified, 1.0) and `sample_b_messy.xlsx` (`CT-S1-MOBFUEL` 0.66 -> `CT-GHG-WORKBOOK` 0.8) change type. No emission total changes.

## E4 (R39): Eq. 2 defaults to the accepted bill heat contents (6 Dec 2026)

No route, field or status change. Reverses the default #509 left: on a stationary line with no company method and no HHV entered by the reviewer, the choice `hhv_source` is `bill` with `chosen_by: "default"` when every counted record of the line has an accepted, in-band (0.5x to 2x of the source's typical) heat content; otherwise it stays `default` (the source's typical one). The reviewer can still choose `default` (or `bill`). Review follow-up: the automatic default also needs every accepted bill heat content within 0.85 to 1.20 times the source's typical one (a value outside it, e.g. 0.00126 MMBtu/scf against 0.001026, stays inside the 0.5 to 2 guard so a reviewer can still choose `bill`, but the typical one is the default; same number as staging before E4, so no extra before to after), and `inputs.hhv.assumption` says why the bills were not the default (partial: "N of M bills have no usable accepted heat content"; out of band: names the bills and the 0.85 to 1.2 band; both; or the refused values). Per-record gaps, a refused value or a credit record keep the typical heat content as the default; `bill` with gaps remains the reviewer's pick. Only Eq. 2 gases move; Eq. 1 lines, lines without accepted bill heat contents and lines with a reviewer-entered HHV do not.

Before to after (hand-worked, AR5 GWP 28 and 265; Eq. 2 factors 53.06 kg, 1 g, 0.1 g per MMBtu): 1,000 ccf (100,000 scf) on a bill printing 1.037 therm/ccf (0.001037 MMBtu/scf): CO2e 5.4495477 t (typical 0.001026: 102.6 MMBtu x 0.0531145) to 5.50797365 t (103.7 MMBtu x 0.0531145). 10,000 ccf at 0.00103 MMBtu/scf: CO2 54.43956 t to 54.6518 t, CH4 0.001026 t to 0.00103 t, N2O 0.0001026 t to 0.000103 t. 10,000 ccf at 0.00103 plus 30,000 ccf at 1.05 therm/ccf: CO2 217.75824 t to 221.7908 t. Frontend: the `hhv_source` choice may now arrive already on `bill`; show it as the default like any other choice.

## R-6: the last backend placeholders (8 Dec 2026)

No route is new or renamed, no migration. **0 numbers changed** (recalculation run before and after over 1,079 responses from the recalculation and calc-trace fixtures: 641,193 numeric values compared, 0 differ once the new keys are set aside). Everything is additive except the Scope 3 refusal.

- **Scope 3 data scope is refused (M8).** `POST /engagements` and `PATCH /engagements/{id}` answer `422 {"detail": {"code": "scope3_not_available", "message": "Scope 3 is not available yet. Sustentra calculates Scope 1 and Scope 2 only, so the data scope cannot include Scope 3."}}` unless `settings.dataScope` is exactly "Scope 1 & 2": `scope3_not_available` when the value mentions a third scope (3 in any digit form, "three", "III"), else `data_scope_invalid` (same `{code, message}` shape; also for a non-string). Offer only "Scope 1 & 2". An engagement that already saved another value (e.g. a Scope 3 one) keeps it and keeps saving (the same value sent back is accepted; any other change is checked). Nothing calculated or signed off claimed Scope 3: `dataScope` is not read by the roll-up or the workpaper export and is outside the sign-off staleness digest. See [engagement-setup.md](engagement-setup.md).
- **Totals say when they count a category as 0 (M11).** `GET …/recalculation` carries `totals_counted_as_zero` (`scope1`, `scope2_location`, `scope2_market`, `inventory_location`, `inventory_market`, each `{includes_counted_as_zero, counted_as_zero: [{source, label, reason}]}`), the same two fields on `scope_totals.scope1|scope2_location|scope2_market` (when not null), and `includes_counted_as_zero` on every `rollup.nodes` entry (not memo rows) and `rollup.final_outputs` entry. `reason` is `not_built` or `no_evidence`; `label` is the category's display name. A total's status can still be `complete`: show "includes categories counted as 0" beside it. The workpaper export's Summary prints a "Note on <total>" row under each such total. See [verification.md](verification.md).
- **`GET /auth/me` returns `org_name`** (R-6): the organisation's display name; `null` for a provider admin. See [auth.md](auth.md).
- **Uploader's name (L9).** Every document the API returns (`GET /engagements/{id}/documents`, `GET /documents/{id}`, `GET /evidence/{id}/documents`) gains `uploaded_by_name` (display name or `null`). `uploaded_by` is still the email. See [supporting-documents.md](supporting-documents.md).
- **AR4 GWPs moved to reference data (L7).** `reference-data/emission-factors/ipcc_ar4_gwp.json` (CO2 1, CH4 25, N2O 298, IPCC AR4 WG1 Table 2.14, 100-year, cited); values and each factor's source text are identical, and the list of GWP sets exists once. No contract change.
- **Dead placeholders deleted (L6).** `ReviewService`, `S3Storage`. The `NotImplementedError` base classes under `backend/app/repositories/` stay: each is the abstract base of a live in-memory/JSONL/Postgres repository, not an unused interface.

## No AI spend, limits or provider details for customers (6 Dec)

No route is new, no migration, no number changes. **Fields are removed from customer responses** (a removal, ruled by the product owner: "we dont need the customers to see how much the pricing is"). **Note for Debo: the "Sustentra's AI $0.00 · Scans $0.00 (0 pages) · Limit $25.00" line on the Methodology review disappears on its own** (`spendWords` returns null when `month_spend_usd` is absent); no frontend change is needed. Customers never get `provider`, `model` or a dollar amount; only `provider_admin` (Sustentra staff) keeps the spend fields, so a staff view may still show the line.

- `GET …/methodology-review` `ai`: `month_spend_usd`, `scan_spend_usd`, `scan_pages`, `cap_usd`, `model` and `provider` are sent only to `provider_admin`. An org_admin or org_member gets `{enabled, reason_code, reason}`.
- The cap sentences carry no amount. `reason` for `cap_reached` (the review's `ai`, the 409 of the read): "This month's limit on Sustentra's AI and scans has been reached." (was "...($25.00) has been reached. Suggestions are available again next month, or the limit can be raised."); the read refused before it starts: "This month's limit on Sustentra's AI and scans would be passed by reading the documents, so they were not read." Codes (`cap_reached`) are unchanged.
- The read's answer (`POST …/methodology-review/prefill`, the reused answer, and `auto_read.result`) no longer carries `cost_usd` or `model`.
- `suggestion.model` is not returned on a Methodology record (the review, `GET …/workpaper-items`), and `model` is gone from the explanations (`explanation` on a record, the assistant's `explanation`, a facility suggestion's explanation and `facility_suggestion` on `GET /documents/{id}/extraction-result/latest`). The model id stays in the stored record and the ledger.
- Pipeline run warnings: the `ai_extraction:` summary no longer says `cost $x.xxxx` (older runs are scrubbed when shown, as before).
- `GET /api/v1/orgs/{org_id}/audit-logs` (org_admin): `cost_usd`, `cost_microusd` and `model` are removed from event `metadata`, and `methodology_prefill` events are no longer written with `cost_usd`.
- **Provider error text is never sent.** A failed read says only busy, rate limited, refused, timed out, not available or failed (the 500 detail, the 502 detail, `failed_sections[].reason` and `auto_read.reason`): never the provider's own message, which can name the vendor or the model, billing or token counts. The full message stays in the server log. `auto_read.result` is limited to `suggested, dropped, kept_reviewer_decision, documents_read, failed_sections, reused, read_at, dropped_detail`.
- Unchanged, staff only: `GET /api/v1/admin/spend` and the `ai_usage` / `textract_usage` ledger.

## B-5: content of CSV, Excel, Word and email reply files (6 Dec 2026)

One route is new: `GET /engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/content` (documented in requests.md). No migration, no number changes, no audit. Same response and limits as `GET /documents/{id}/content`, with optional `sheet` / `cell`. A PDF or image answers `415` (use preview). The client portal is not given the route.

## R-4: Scope 2 is calculated on the emission factor source chosen for it (6 Dec 2026)

Stacked on R-3. No route is new, no migration. **Numbers move only for engagements whose Methodology review chose a Scope 2 source other than Hub 2025.** Until now the choice was stored and shown but Scope 2 (electricity, steam, heat) always read Hub 2025 (`TODO(BE-11x)`). Scope 1 numbers, and every engagement on the default (or with no choice), are identical before and after: proved over 81 runs of the repo's recalculation fixtures (9 fixtures x every Scope 1 source x every Scope 2 source), field by field (categories, scope totals, every calculation line's total, comparisons, open items). Of the 54 runs with a non-default Scope 2 source, 39 differ (15 on Hub 2024, 24 on Subpart C) and only in Scope 2; the rest are identical because they hold no Scope 2 electricity (Table 7 is the same in both Hubs) or no Scope 2 at all.

- **Hub 2024 for Scope 2.** Electricity uses Hub 2024 Table 6 (eGRID rates), location-based and market-based (certificates and coverage unchanged). Steam and heat use Hub 2024 Table 7, which holds the same factors as Hub 2025 (66.33 kg CO2, 1.25 g CH4, 0.125 g N2O per MMBtu): **no steam or heat number changes**, only the factor's cited row (Table 7 row 402, was 410). The GWP set, Scope 1 fuels and mobile factors still read the default.
- **Subpart C for Scope 2: no factor, so no number.** 40 CFR 98 Subpart C holds Tables C-1 and C-2 only. Scope 2 on it is never calculated on another source: electricity and steam/heat categories are not calculated, `scope_totals.scope2_location` and `scope2_market` are null when nothing else feeds them, the lines show their bills with no figure (`status`/`reason` `no_factor_in_source`, `results` null, `inputs_incomplete` true), and each affected category has an open item (below). Before this change those engagements got Hub 2025 numbers while Methodology showed Subpart C.
- **New open item** in `needs_input`: `{kind: "scope2_ef_source", key: "scope2_ef_source:<purchased_electricity|purchased_steam|purchased_heating>", category, scope: "s2", ef_source, reason: "no_factor_in_source", missing: "table", options: [source ids that have the table], message}`. The remedy is the Scope 2 source on the Methodology review (it is not a line pick; Scope 2 lines have no per-line source). Suggested label: "Scope 2 source has no factors: choose another source". Steam billed by weight with no heat content on such an engagement shows the same item (and the heat-content item as before).
- **Subpart C also blocks steam lines that use no source table.** A steam line whose reviewer chose supplier-specific or CHP factors reads no emission factor table, yet on a Subpart C Scope 2 it is blocked like the rest (stricter than "where Subpart C has the factor"): Subpart C as the Scope 2 source is a misconfiguration, and the open item tells the reviewer to pick a Hub.
- **Workpaper export.** The Summary's "Emission factors" row (was fixed text "EPA GHG Emission Factors Hub 2025") is now one row per scope from `ef_sources_used`: "Emission factors, Scope 1 / Scope 2 location-based / Scope 2 market-based", each "label (edition)", or "Not calculated"; when Scope 2 is blocked a "Scope 2 not calculated" row gives the open item's reason. A line with `no_factor_in_source` shows "Not counted: ..." on the Monthly sheet, and the Sources sheet's "Quantity counted" shows "not counted: <reason>" for any line with no figure (this also fixes lines whose records net to 0 or less, which showed their quantity). No number changes.
- **Open items.** A Scope 2 family blocked on its source raises no second `consolidated_share` item. Steam "fuel and efficiency" now cites the Scope 2 source's Table 1 (same natural gas values in both Hubs, so no number moves).
- **Note.** On a Subpart C Scope 2 the Scope 1 data-point comparisons gain `inputs_incomplete: true` (the engagement-wide rule: any open item makes comparisons incomplete); no Scope 1 number changes.
- **`ef_sources_used`** (R-3) now lists the Scope 2 source for the Scope 2 categories; `[]` when blocked.
- **Trace.** An electricity line's method citation names the source it was calculated on ("EPA GHG Emission Factors Hub 2024"); on the default it is unchanged.
- **Before -> after (hand-worked, fictional bills; AR5; 2,204.62 lb per t; CO2e lb per MWh = CO2 + 28 CH4 + 265 N2O from the tables):**
  - Rates: NYUP 241.563 (Hub 2025) -> 275.509 (Hub 2024); RFCE 597.073 -> 660.236; SPNO 867.541 -> 959.085; SRMW 1,247.042 -> 1,379.945.
  - Kansas City 1,200 MWh NYUP: 131.485517 -> 149.962715 t CO2e. St Louis 800 MWh RFCE: 216.662463 -> 239.582695. Scope 2 location-based and market-based (no certificates): **348.147980 -> 389.545409 t** (+41.397429, +11.89%).
  - Same facilities with a 60% consolidated share on Kansas City: 295.553773 -> 329.560323.
  - Workbook example (Facility A 1,200 MWh NYUP, Facility B 800 MWh RFCE, 600 certificates = 30% coverage): location 348.147980 -> 389.545409; market 243.703586 -> 272.681786.
  - Regions found from the ZIP code (Kansas City 64105 = SPNO 1,200 MWh, St Louis 63101 = SRMW 800 MWh): 472.212535 + 452.519527 = 924.732063 -> 522.040987 + 500.746614 = **1,022.787601 t** (+98.055538, +10.60%).
  - Steam 1,250 MMBtu and hot water 340 MMBtu (82.997656 + 22.575363 = 105.573019 t), steam by weight 980 Mlb at 1,100 Btu/lb (71.577179 t): **unchanged** on Hub 2024. Scope 1 in every fixture: unchanged.
  - Subpart C for Scope 2 on the same fixtures: 348.147980 -> not calculated (open item); 105.573019 -> not calculated; 71.577179 -> not calculated.

## R-3: the recalculation says which emission factor sources it used (6 Dec 2026)

One field is new, no route, no migration. **No number changes.**

- **`GET …/recalculation` gains `ef_sources_used`** (additive): `{scopes: {scope1, scope2_location, scope2_market}, categories: {<category>: [...]}}`, every value an array of `{id, label, edition}`, for example `{"id": "epa_ghg_hub_2025", "label": "EPA GHG Emission Factors Hub 2025", "edition": "Hub 2025 (last modified January 15, 2025)"}`. It is what the counted lines were calculated on (Scope 1 fuel lines follow the scope's source and any line a reviewer moved), so Output can print it instead of the hardcoded "EF Hub 2025". The default source comes first. A category or scope with nothing counted lists `[]`; so does `fugitive_refrigerants`, which reads no factor table (its GWP set is `gwp_set`). Print "not set"/nothing for an empty list, never a default.
- **Scope 2 and mobile list Hub 2025 today**, because they read it today, whatever Methodology chose for Scope 2. Following the Scope 2 choice is R-4; this field will then follow it with no contract change.
- **Suggested wording for Output:** "Emission factors: " + the distinct `label`s of the scopes shown (with `edition` as a footnote); methodology text empty -> "not set".

## R-2: the two demo evidence routes are removed (6 Dec 2026)

Two routes are **removed**; nothing is added, no migration. `GET /api/v1/engagements/{engagement_id}/evidence` and `GET /api/v1/evidence/{evidence_id}` returned a fixed demo payload (`ev_demo_001`, `doc_demo_001`, `eng_demo_001`) for any engagement or evidence id. They now answer `404`.

- **No caller:** nothing in `frontend/` (code, tests, e2e) or `backend/` called them (`docs/api_contract.md` listed them and now says they are removed). The real equivalents already exist under other routes: the Evidence tree and `GET /engagements/{id}/documents` for an engagement's documents, `GET /evidence/{evidence_id}/documents` for one evidence's documents.
- Unchanged: `POST /evidence/{evidence_id}/approved-evidence/project`, `GET /evidence/{evidence_id}/approved-evidence/latest`, `GET /approved-evidence/{id}`, `GET /engagements/{id}/approved-evidence` and `/evidence/{id}/fields/{field}/review`.

## R-1: the server sets who and when on findings, examinations and document notes (6 Dec 2026)

No route is new, no migration, no number changes. `PUT …/workpaper-items/{kind}/{item_key}` for `kind` = `finding`, `examination` or `document` now **ignores and overwrites** the actor and time fields of the payload with the session user and the server clock. A value the browser sent is dropped (for finding and examination the audit event `workpaper_item_saved` then carries `client_actor_ignored: true`, never the values). A person is the user's full name, else first and last name, else their login. Times are in the same `…T01:41:58.161Z` format as every other server time.

- **finding:** `registeredBy` and `registeredAt` are the person and time of the first save; each stored one is kept on every later save (by anyone). New: `recordedBy`, `recordedAt` = the person and time of this save.
- **examination:** decided by `examinationState` and what is stored, never by fields in the payload. `examined_no_exceptions`: the stored stamp is kept if the stored state is the same, else `examinedBy`, `examinedByLogin`, `examinedAt` are set now. `finding_raised`: any stored stamp is kept, none is ever created. `not_examined` (Undo): the stamp is removed. New: `recordedBy`, `recordedAt` as above. **A missing or unknown `examinationState` now answers `422`.**
- **document notes:** `notes[].author` and `notes[].at` on a document's saved decision. A note whose `id` is already stored is kept exactly as stored (text, author and time: a save cannot change them); any other note gets the session user and the server's time. A stored note the browser leaves out is kept, unless the person saving is that note's author (nobody can delete another person's note). A new note also carries `author_id` (the saver's user id); a removal is matched by `author_id`, and by name only for older notes that have none. Kept notes stay at their original positions. A new note sent without a string `id` is given a server-made `id`; an older stored note with no `id` that the browser echoes back without one is matched by author, time and text and kept as stored, so repeated saves never duplicate notes.
- **The "Examined by" picker:** the name the user picks is no longer stored; `examinedBy` is always the person who saved. If a different "performed by" is wanted it needs its own field (not in this change). For the frontend: stop sending these fields (including a note's `author` and `at`) and show what the response carries; the client clock is no longer used.
- Items saved before this change keep their stored values until saved again. The export's Findings sheet already prints `registeredBy`/`registeredAt`, so it now prints the server's values.
- The save also locks the engagement first, so two first saves of the same item cannot both win.

## E9: `depends_on` on factors and the factor-source choice also while the source is the default (7 Dec 2026)

Fix to match the contract. Before, a line whose scope source was not confirmed in Methodology (a fresh engagement, an unmapped or ambiguous text: line flag `ef_source_unconfirmed` / `ef_source_ambiguous`) left `depends_on` off `ef.<gas>`, `ef2.<gas>` and the `ef_source` choice, so no purple text on a fresh engagement. Now they carry `["ef_source"]` always (the `ef_source` choice only while `chosen_by` is `default`; a reviewer's pick, a reviewer-entered factor and every other input are unchanged). No numbers move. Debo: the panel can draw them purple with no extra condition; read the line flags if you need to say Methodology has not named a source.

## E1 (R79b): Step 1 records of real lines can be accepted, edited, rejected and previewed (7 Dec 2026)

Bug fix, no new field. A Step 1 record's id is `activity.total/<document id>/<candidate id>` (217-232 characters on a real line) and the calculation-line decision routes capped ids at 200, so every per-record decision answered `422 "The input id is not valid."` and the preview `422 string_too_long`. The cap for ids (the path input id, a preview change's `id`, `option_id`, `document_id`) is now 1024. Reason (2000), note, unit (200) and text-value (200) limits are unchanged. No number changes. Debo: nothing to wire; the record buttons now work.

## E3 (R70): the company column compares values in convertible units (7 Dec 2026)

A company value whose unit converts to the recomputed unit within one dimension (therm, Dth, MMBtu, kWh, MWh, GJ, Btu; scf, ccf, Mcf, MMcf, m3; gal, L, bbl; g, kg, t, kt, lb, short ton, metric ton; CO2e mass kg CO2e, t CO2e, tCO2e, mtCO2e) is now compared; a bare "ton"/"tons" is no unit and stays not comparable; fuel mass against CO2e mass stays not comparable: the company number is converted with the conversion table's factors (decimal arithmetic, no rounding) and `comparison` gives `difference`, `difference_pct` and `status` in the recomputed unit. Additive field `comparison.converted_from {value, unit}` (only when a conversion happened); in that case `comparison.company` is the converted number. Example: 33,599.33 therm against a recomputed 3,360.0 MMBtu: company 3,359.933 MMBtu, difference 0.067. Different dimensions, compound units and GGE/DGE stay `not_comparable`. A confirmed kg mass against a recomputed t is now compared (it was `not_comparable`). No recalculated number changes. Debo: show the difference in `recomputed_unit`; `converted_from` can be a tooltip ("33,599.33 therm").

## B-4: server sentences name Supporting documents, not "Evidence" or "Extraction Review" (6 Dec 2026)

Stacked on B-3. Wording only: no route, field, code, status or number changes. The frontend maps halts and findings by code, never by sentence. Debo: nothing to wire; the UI shows these sentences as written. One sentence of the frontend's own still names "Extraction Review" (`RecalculationInputs.tsx:172-173`, "Review it in Extraction Review to include it."): change it to "Open it from Supporting documents to review it." The Excel sheet named "Evidence" and "Setup" in the hints are unchanged.

| Where | Old | New |
|---|---|---|
| Data quality, same file uploaded twice | "...Mark one as a duplicate on the Evidence screen." | "...Mark one as a duplicate in Supporting documents." |
| Data quality, may be counted twice | "...Mark one as a duplicate on the Evidence screen if so." | "...Mark one as a duplicate in Supporting documents if so." |
| Data quality, revised bill replaces one earlier bill | "...mark it as superseded on the Evidence screen, so that only the revised bill is counted." | "...mark it as superseded in Supporting documents, so that only the revised bill is counted." |
| Data quality, revised bill and several candidates | "Mark which one it replaces as superseded on the Evidence screen, so that only the revised bill is counted." | "Mark which one it replaces as superseded in Supporting documents, so that only the revised bill is counted." |
| Not-counted hint `not_on_a_line` | "Place {them} in Evidence." | "Place {them} in Supporting documents." |
| `in_general` | "Move {them} from General onto a calculation line in Evidence." | "Move {them} from General onto a calculation line in Supporting documents." |
| `awaiting_reread` | "Re-read in Evidence." | "Re-read in Supporting documents." |
| `no_calculation_line` | "Answer the fuel or energy type question in Evidence." | "Answer the fuel or energy type question in Supporting documents." |
| `fuel_shared_by_vehicle_groups` | "Choose the vehicle group in Evidence." | "Choose the vehicle group in Supporting documents." |
| `identifier_on_several_facilities` | "Choose the facility in Evidence ({its} account or meter number is on more than one facility in Setup)." | "Choose the facility in Supporting documents ({its} ...)." |
| `facility_ambiguous` | "Choose the facility in Evidence." | "Choose the facility in Supporting documents." |
| `facility_suggested_not_confirmed` | "Confirm the suggested facility in Evidence." | "Confirm the suggested facility in Supporting documents." |
| Open item, energy type not steam, hot water or chilled water | "...Correct it in Extraction Review to include this bill." | "...Open the bill from Supporting documents and correct it to include this bill." |
| Open item, refrigerant recovered vs full charge | "Check both amounts in Extraction Review." | "Open the record from Supporting documents and check both amounts." |
| Halt `unsupported_document` | "We couldn't tell what kind of document this is. Choose its type in Evidence." | "...Choose its type in Supporting documents." |
| Evidence actions, stale move (409) | "...Reload Evidence to see where it is now." | "...Reload Supporting documents to see where it is now." |
| Fuel already deleted (404) | "...Reload Evidence to see the current fuels." | "...Reload Supporting documents to see the current fuels." |
| Folder already deleted (404) | "...Reload Evidence to see the current folders." | "...Reload Supporting documents to see the current folders." |
| Line no longer exists (422) | "...Reload Evidence and pick another place." | "...Reload Supporting documents and pick another place." |
| Facility not in Setup (422) | "...Reload Evidence and pick another." | "...Reload Supporting documents and pick another." |
| Facility chosen by another reviewer (409) | "...Reload Evidence to see it." | "...Reload Supporting documents to see it." |
| Document moved by hand (409) | "...or place it from the Evidence tree." | "...or place it from Supporting documents." |
| Document not found for the engagement (404, 7 places) | "That document isn't on the Evidence page for this engagement." | "That document isn't in Supporting documents for this engagement." |
| Activity label `request_file_saved` | "File saved to Evidence" | "File saved to Supporting documents" |
| Activity sentence, file saved | "{who} saved a file from {request} to Evidence as {doc}" | "... to Supporting documents as {doc}" |
| Activity sentence, arrivals dismissed | "{who} dismissed the new-arrival notices in Evidence" | "{who} dismissed the new-arrival notices in Supporting documents" |
| Activity labels `evidence_line_created` / `_renamed` / `_deleted` | "Evidence line added / renamed / deleted" | "Calculation line added / renamed / deleted" |

## B-3: request refusal sentences say "closed" and "Reopen" (6 Dec 2026)

Wording only. No route, field, status code, error code or number changes. The 409 `detail` sentences of the request actions now use the screen's words (Close request, Reopen). Nothing to wire: the UI shows the server's sentence as written. `check_follow_up` is untouched.

| Action and state | Old sentence | New sentence |
|---|---|---|
| edit, resolved | "{name} is resolved, so its text can't change. Raise a follow-up if more is needed." | "{name} is closed, so its text can't change. Reopen it if more is needed." |
| resolve, resolved | "{name} is already resolved. Raise a follow-up if the problem came back." | "{name} is already closed. Reopen it if the problem came back." |
| withdraw, resolved | "{name} is resolved and can't be withdrawn. Raise a follow-up if the problem came back." | "{name} is closed and can't be withdrawn. Reopen it if the problem came back." |
| resolve, not yet sent | "{name} hasn't been sent yet, so it can't be resolved. Send it first, or withdraw it." | "{name} hasn't been sent yet, so it can't be closed. Send it first, or withdraw it." |
| resolve, withdrawn | "{name} is withdrawn and can't be resolved." | "{name} is withdrawn and can't be closed." |
| reopen, Methodology row already has an open request | "{name} can't be reopened: this Methodology row already has an open request. Resolve or withdraw that one first." | "{name} can't be reopened: this Methodology row already has an open request. Close or withdraw that one first." |

## B-6: value counts leave out empty fields nobody can decide (6 Dec 2026)

No route or field is new, no migration. **Counts only; no emission number changes** (the recalculation reads only accepted fields, and an accepted field always counts).

- **Rule.** In every `counts` object a field is a value only when at least one holds: it has a reviewer decision (accepted, edited, rejected, needs more evidence); it holds a read value, or Sustentra's AI read a value there that waits for acceptance; two disagreeing reads wait for a choice; a decision on an earlier read no longer applies; or the read flagged it `field_not_found` on a required field (the reviewer must enter it). An empty field with none of these is no longer counted: the review screen has no card for it and accept-all skips it (`empty`).
- **What changes** (the same single `tally` feeds all of them):

| Number | Where | Change |
|---|---|---|
| `values`, `to_review`, `pct_accepted` | `counts` on `blocks.*`, every scope, category, level2 and line of `GET …/evidence-tree` | lower `values` and `to_review` by the empty undecidable fields; `pct_accepted` rises |
| `accepted`, `issues` | same | unchanged (a decided field always counts) |
| `valuesToAccept` | each document row of the evidence tree | falls by the same fields |
| `pendingFromRequests` (the red dot) | folders, lines and Setup facilities | falls by the same fields |
| `waiting` | arrival banner of a document saved from a request | falls; the banner no longer appears for a document whose only waiting fields were empty |
| `accepted_values` of a request's file | request file placement | unchanged |

- **Hand-worked** (fictional bill, one record: quantity 100 found, optional meter id empty, required account number empty and flagged `field_not_found`): before `values 3, accepted 0, to_review 3, pct 0.0`; after `values 2, accepted 0, to_review 2, pct 0.0`. The reviewer enters the account number: before `3 / 1 / 2, 33.3`; after `2 / 1 / 1, 50.0`. Quantity accepted and two optional fields empty: before `1 of 3 = 33.3`; after `1 of 1 = 100.0`. A record of only empty fields: before `values 2, to_review 2`; after `0, 0`.
- **Frontend after:** Findings should read the tree counts as the Dashboard does (`treeValueTotals`) so both screens show one number.

## B-7: Setup saves in the Activity log record only real changes and show repeats once (6 Dec 2026)

No route is new, no migration, no number changes. Events already logged are untouched (the table is add-only).

- **`PATCH /engagements/{id}`** writes `engagement_updated` only when a stored value changed. Its `fields` list the top-level keys whose stored value changed (before: every key sent); `settings` is listed only when a settings key changed, with `changedKeys` as before. A save of the same values writes no event. `engagement_archived` is unchanged.
- **`GET …/activity`**: runs of Setup saves by one person (each within 5 minutes of the one before, nothing else between) come back as one item with the new optional fields `count`, `first_at`, `event_ids` and the summary "{name} changed Setup ({n} saves): {keys}". A run is not split across pages. Suggested frontend text: show `summary` as is; `count` can drive a small "n saves" badge. The CSV export keeps one row per event.
- The Setup sentence now names the other fields changed with settings ("changed Setup: assurance level, name").
- **Frontend after (optional):** skip the PATCH when the payload equals the last saved answer.

## B-8: Ask Sustentra answers questions about an engagement from its live data (6 Dec 2026)

One route is new, one placeholder is removed, no migration. **No number changes**: the assistant only reads, through the same code the screens use (evidence tree, schedule, recalculation, requests, Methodology), and states only numbers those lookups returned.

- **New:** `POST /api/v1/engagements/{engagement_id}/assistant/ask` with `{question, history?}`. Returns `{status, answer, citations[], draft_request, tools_used}`. `status` is `answered`, `no_data` or `unverified`. Every source in `answer` is written as `[ref]` and described in `citations[]` (document and page or cell, line key, request id, recalculation figure, Methodology field). Full shapes, refs and errors: [assistant.md](assistant.md).
- **Read only.** It never saves, sends or changes anything. It may return a **draft request** (`title`, `body`, `type`, `category`, `recipients`, `client_contacts`): only real Setup client contacts, a real request type and a real category of the engagement. The person edits and sends it with the existing `POST …/requests`.
- **Checked on the server, not trusted.** Each `[ref]` must be one a lookup of that question returned, an answer needs at least one, and every number in the answer or draft must appear in the lookups' results. A failing answer is sent back twice, then replaced by `status: "unverified"`. When the data does not answer, `status: "no_data"` and the answer says what is missing.
- **Who:** `org_admin`, `org_member` (on the engagement), `provider_admin` (read). A client user and another organization get `404`. An archived engagement may be asked about.
- **Spend:** uses the deployment's AI settings (`AI_PROVIDER`, `AI_MODEL`, key: no model is named here). Every model call is in the usage ledger (`ai_usage`, feature `ask_sustentra`) and counts toward `ai_monthly_cap_usd`, which is checked before every call. Over it: `409 {"detail": "<sentence>", "code": "ai_limit_reached"}` with no amount. AI off: `503 ai_off`; no key: `503 ai_not_configured`; provider failure: `502 ai_unavailable`.
- **Audit:** one `assistant_question` event per question (target type `engagement_assistant`, so it is **not** in the engagement Activity feed): lengths, known lookup names, counts and token totals only, never the question, history or answer.
- **Throttle and time:** one question in flight per person (`429 ask_busy`), at most 20 a minute (`429 ask_rate_limited`, `Retry-After`), 150 seconds overall (`504 ask_timeout`). Unusable (cut off or invalid) model replies are asked again inside the 7-call budget.
- **Only refs and numbers are verified**, not wording: show answers as plain text. `no_data` answers are limited to saying the data does not answer. Web addresses are removed from draft bodies. Figures are matched even with a unit attached (`98765tCO2e`).
- **Removed:** `POST /api/v1/assistant/chat` (a placeholder returning a fixed sentence). Nothing called it.
- **For Debo:** build the panel on `…/assistant/ask`; turn each `[ref]` into a chip from `citations`; show a draft as a prefilled new-request form. The demo route `app/api/assistant/route.ts` stays fixture-only.

## R-5: "Send requests" keeps the edited message and emails it (7 Dec 2026)

`POST …/requests/send` is additive; no migration, no number changes. Details in [requests.md](requests.md#post-apiv1engagementsengagement_idrequestssend--live-on-staging).

- **Body (optional):** `subject`, `body`, `recipients[{contactId | email}]` (Setup client contacts only; `422 unknown_recipient`, `too_many_recipients`). Stored on every request as `sentMessage` and the recipients are tagged on it.
- **Email:** one per recipient through the existing pipeline (SES on staging, Mailpit locally), new template `request_message`: the subject and body as edited, a fixed footer, and a portal link only for a recipient with portal access (others: "<Firm> will share a secure link to reply."; invite them). One email per address per send: a recipient with portal access gets it instead of the standard notice, even if the account address differs from Setup's. A contact without an address is not emailed and is named in `warning`.
- **Limits:** typed-text emails are capped at 50 per person and 200 per organisation per hour (`429 too_many_emails`, `Retry-After`, refused before anything is saved); `subject`/`body` without `recipients` is `422 recipients_required`. Every email says "Sent by <Firm> through Sustentra."; never two emails to one address in a send.
- **Response (new):** `emails_queued` and `email_results[]` (`{ask_id, queued, reason, recipients[{contact_id, name, kind, status, portal_access}]}`). `unreached_ask_ids` / `warning` as before. The UI must not say "sent" or "emailed" unless `queued` is true.
- **New audit events:** `request_message_sent`, `request_message_failed` (ids only). `request_sent` metadata gains `message_kept`, `recipient_contact_ids`, `message_emails_queued`, `emails_queued` when a message was sent.
- **Frontend (Debo):** `sendRequests` should post `subject`, `body` and `recipients` (`[{contactId}]` from the chosen client contact); the "To" box can then be a contact picker. Replace "Sustentra does not email the client yet".

## C-1: documents Sustentra's AI read only in part block bulk accept, export and sign-off until a person resolves them (6 Dec 2026)

One route is new (`POST …/documents/{document_id}/partial-acceptance`), no migration. **No number changes: values accepted one by one count exactly as before** (proved on the existing recalculation fixtures: with every document read in part, the answer is identical key for key once the added `incomplete` fields are removed). Only the bulk path, the totals' marks, the export and the sign-off change.

- **Partly read** = the document's latest pipeline run carries a "read in part" warning: pages or parts not read. One definition, `services/partly_read.py`, over the run's warnings: `ai_read_in_part` (every AI read that stopped: the spend limit mid-read **or before the first call**, a rejected key or failed call, too many passes, the time budget, **the 200-line cut of a long record**, a workbook past its size limit), `pages_unread` (page and OCR caps, pages no chunk could read), `scan_cap_reached`, `scan_limit_unchecked` (a scan that was refused because the limit could not be checked: its pages are unread until the retry; for a PDF the same pages also arrive as `pages_unread`) and the older `ai_pages_skipped` / `ai_time_budget`. A read that is still going (`ai_reading`) is not partly read, and neither is `ai_cap_reached` (type routing: nothing of the document was left unread). **Changed words:** the two "limit reached, so the values were not read" warnings of the AI value reads, and the "Some lines of a long record were not shown" warning, are now `ai_read_in_part` sentences ("Read in part: the values of this document not read because this month's limit on Sustentra's AI and scans is reached." / "Read in part: <lines> in record N not read because the record is longer than the lines Sustentra's AI is shown."); the run is `partial` as for any other read in part. **Visible workflow change:** once the monthly limit is reached, every document read afterwards is partly read and blocks export and sign-off until it is read again or marked. **Split files:** when a file holds more documents than are added as parts (50), each part says which pages were not added (`split_pages_not_added` on its record) and is partly read. **Known limits, not covered:** an old Word file's `document_truncated` and an email's `email_truncated` / `body_truncated` (about 1 M characters) never reach the run's warnings.
- **New fields on a document** (Evidence tree rows, `GET /engagements/{id}/documents`, `GET /documents/{id}`): `partly_read` (bool), `partly_read_reason` (array of plain sentences: what was not read and why). Evidence tree rows also carry `partly_read_resolved`: null, or `{by, at, note}` of the person's "reviewed as is" for that read.
- **Accept all** (the preview and the POST) re-reads the document's latest run each time (never the cached tree) and answers `503 runs_unavailable` if it cannot be read, accepting nothing. It leaves every value with no decision of a partly read document, reason `partly_read` (counted in `held`), whatever `include_flagged` says. Suggested label: "Read in part: review or accept the document as read first". A single Accept per value is unchanged.
- **Totals**: `GET …/recalculation` always carries `partly_read_documents` (array of `{document_id, file_name, reason, categories}`: every unresolved partly read document; `categories` are the emission categories where its accepted values are counted, empty when none are). Only records that are in a total count (a record awaiting its quantity, or kept on its line but in no total, does not). Every calculation line, `rollup.categories` source, `rollup.nodes` node, `scope_totals` entry, comparison and rollup final output that holds accepted values of such a document carries `incomplete: true` and `incomplete_documents` (file names). Absent otherwise. A comparison or final output whose reported figure came from a partly read Block 1 summary document is marked too. `GET …/recalculation/lines/{line_key}/trace` carries `incomplete` and `incomplete_documents` beside `trace` when its line is marked. No existing field (`status`, a total, a flag) changes; show "incomplete" beside the figure.
- **Export and sign-off are refused**: `GET …/export` and `POST …/signoffs` with `action: "sign"` answer `409 {"detail": "partly_read_documents", "documents": [{document_id, file_name, reason}]}` while any visible, not set-aside document is partly read and unresolved. The sign-off of the Methodology page is not held back (it depends on the methodology only), nor is a cancel. **An archived engagement is exported only after it is reopened, marked and archived again:** the export is still allowed for it, but waits on the same 409, and the mark is refused while archived (409 `engagement_archived`); behaviour unchanged. The export Summary says "INCOMPLETE" if built over unresolved documents, and, once resolved, lists each document accepted as read with who, when and the note ("Read in part, accepted as is: <file>").
- **Resolved** by: a full re-read (the latest read no longer stops), "reviewed as is" (the new route; kept for that read only: a re-read that stops again needs its own), or withdrawing the document (or marking it a duplicate or replaced). A file split into parts is not listed itself, its parts are.
- **Category lock is not held back.** Locking a category (`enabledCategories`) takes its documents out of every total, so a partly read document there cannot feed a figure; refusing the lock would only trap the user. Say if it should be gated too.
- **Audit and log**: `document_partial_accepted` (target: the engagement; metadata `{document_id, pipeline_run_id, note}`), shown in the activity log as "Partly read document accepted as is". The mark is kept in the document's saved decision (`partialAccepted`), which `PUT …/workpaper-items/document/{key}` never overwrites.
- **Not changed:** the Block 1 documents are listed like any other partly read document; the processing runs list does not carry the new fields.

## G2: Step 1 gives a total per calculation on mixed-unit lines (5 Dec 2026)

Stacked on G1. No route is new, no migration. **No emission number changes**: CO2, CH4, N2O and CO2e of every line, category and scope are identical before and after (23 scenarios in both document orders, compared field by field).

- **`calculation_lines[].step1.runs[]` (new, additive).** One entry per calculation on the line: `{run, fuel, base_unit, total: {quantity, unit}, calculated}`. `calculated` is false for a calculation that failed (shown, not counted). `step1.total` stays the first calculation's total, as before. Each `step1.rows[]` row gains `run` (its run number, null outside fuel lines) and `counted_in_run` (its quantity in that run's own unit); `counted_in_base` is unchanged (the first run's unit, null for other runs).
- **Fixed run order, not upload order.** The first calculation (the one `step1.total`, `step2`, `method.route` and the trace's `activity.total` show) is chosen by a fixed rule: energy unit first, then volume, then mass; ties by unit name, then fuel. So forward and reversed upload orders give the same Step 1, Step 2, route and gas rows. Before: a line of 1,000 ccf and 750 MMBtu showed `1000 ccf` (ccf bill first) or `750 MMBtu` (MMBtu bill first); now `750 MMBtu` either way, with `runs` listing both (750 MMBtu, 1,000 ccf).
- **`mixed_units_or_fuels` stays when one calculation fails** (it counted only the successful ones before). The failure is in the trace's `blocking` list (`input_id` `calculation.run`, the message names the fuel and the unit as printed, for example "Propane in lb could not be calculated and is not in the line's total."). The trace `state` stays `partial`.
- **Subpart C, a ccf record on a mixed line.** The `ef_source_choice` open item (and the line's `ef_source.issue`) no longer says to enter the heat content on the line, which a mixed line does not offer. It says: "...move the ccf bills of Natural Gas to their own calculation line and enter the fuel's heat content (HHV) there to use Eq. 2, or choose another factor source for this line." On a line with one run the wording is unchanged.
- **The trace (calculation panel) shows each calculation's Step 1.** On a line with more than one calculated run, `trace.steps[id=activity].blocks` holds one block per calculation (`activity#<fuel>.<base unit>`, label "Activity data (<unit>)") and `trace.inputs` gains `activity.total#<fuel>.<base unit>` (with its records) for every run after the first; `inputs["activity.total"]` stays the first run's. For the Kansas City shape (800 + 750 ccf, 750 MMBtu): 750 MMBtu and 1,550 ccf. Step 2 still shows the first run's conversion.
- **Stable box ids on mixed lines (note re-keying).** On a line with more than one calculated run the Step 1, Step 3 and Step 4 boxes are named by calculation, not position: `emissions.CO2#natural-gas.scf`, `gwp.CO2#natural-gas.scf`, `activity#natural-gas.MMBtu` (fuel slug, then base unit). A note (`calc_box`) on a box of such a line therefore stays on its calculation when another unit is added or the order moves. Boxes of single-calculation lines keep today's ids (`activity`, `emissions.CO2`). Input ids (`ef.CO2`, `ef.CO2#2`) are unchanged. Notes already saved on `#2` boxes of mixed lines no longer match and are not shown; count `calc_box` comments whose box id carries `#<n>` before deploying.
- `step1.total` is the first *calculated* run's total (a failed first run is skipped).
- **`trace.unplaced_notes` (new, additive; G2).** Box notes whose key is not in the current trace are returned on the trace, on `GET .../trace` and the decision preview: `[{notes_key, notes_count, latest_note_at}]`, `[]` when none. This covers a line that goes from one calculation to two (or back) and so renames its boxes, and the notes already saved on `#2` boxes of mixed lines. Suggested panel label: "Notes on boxes no longer shown". Counts only, never note text. Documented in verification.md.
- **Before -> after** (hand-worked, fictional: natural gas 1,000 ccf + 750 MMBtu, Hub): CO2 45.239 t, CH4 0.000853 t, N2O 0.000085 t, CO2e 45.285409 t before and after, in both orders. Subpart C: 39.835875 t before and after.

## G1: no calculation silently drops a record (5 Dec 2026)

No route is new, no migration, no schema change, no new field. Only the open items (`needs_input`) and the lines change, and **totals move upward only where valid records were wrongly dropped.** Emission factors and conversions are untouched (no GGE/DGE conversion is invented; that waits on a ruling).

- **Mobile GGE / DGE.** A mobile record in GGE or DGE was left out with no open item. It now raises a `quantity` open item (`key` is the record, `document_id` set): "<record>: DGE needs a conversion ruling before it can be used for <fuel>; this record is not in the total." It is still not counted. Suggested label for the frontend: "Needs a conversion ruling".
- **Mobile, one unusable unit.** Mobile is now calculated per fuel and unit kind. A record in a unit with no mobile factor (for example MMBtu, therm, lb) removes only its own fuel and unit, with a `mobile` open item (`key` is now `mobile_combustion:<fuel>:<base unit>`, was `mobile_combustion`); the valid records keep counting. The failed records show on their calculation line (Step 1 rows, `counted_in_base` null, line flag `calculation_failed`) and in no total.
- **Stationary.** A fuel and unit that cannot be calculated (for example propane in lb) keeps its records on the line's Step 1 rows (shown, not counted) with its `fuel_line` open item (`key` is now `stationary:<fuel>:<base unit>`, was `stationary:<fuel>`). The message names the record and the unit as printed ("lb"), not the internal unit ("short_ton").
- **Records that could not be calculated are in no total, and say so.** Each such record is shown on its line (`counted_in_base` null) but nets nothing: a credit in a failing unit no longer takes the line's valid records with it, it raises no "counted twice" overlap text, no "counted because you accepted it" outside-period item, and is not part of any fuel total. The line's flags (for example `counted_outside_reporting_period`) come only from records that are in a total. The calculator's own reason is kept in the open item unless the failure is a unit failure (then the message says the unit cannot be applied without a heat content or a conversion). A unit that cannot count raises no vehicle-group open item.
- **For Debo:** the mobile GGE/DGE open item is `kind: "quantity"` with the record as `key`, so it is not matched by the mobile rule (`kind` "mobile" / "vehicle_group", `key` starting "mobile:"). Filter mobile open items by `category` (`mobile_combustion`) instead.
- **Before -> after (hand-worked, fictional bills, Hub factors, default source):**
  - Mobile diesel 1,000 gal + 100 DGE: mobile CO2e 10.21 t -> 10.21 t (1,000 x 10.21 kg/gal); open items 0 -> 1 (the DGE record).
  - Mobile diesel 1,000 gal + 138 MMBtu: mobile category and Scope 1 **0 (None) -> 10.21 t** (the gallons were dropped with the MMBtu); one open item before and after, now naming the record and "MMBtu".
  - Stationary propane 1,000 gal + 2,000 lb: stationary 5.74081 t CO2e -> 5.74081 t (unchanged); the lb record now appears on the line (`counted_in_base` null, `calculation_failed`) and in the message ("lb").
  - Credits in an unusable unit: propane 1,000 gal + (-50 lb): 5.74081 t -> 5.74081 t (unchanged; the lb credit is shown, not counted, with its own open item). Mobile diesel 1,000 gal + (-5 MMBtu): mobile category None (0) -> 10.21 t.
  - Every other case of the 23-scenario grid (gas ccf/MMBtu/therm/Mcf, diesel gal/L, electricity kWh/MWh, steam, 40 CFR 98 Subpart C): identical.

## DB-11: workpaper links back to the sources, and a Monthly sheet (5 Dec 2026)

No route is new or changed, no migration. **Additive, in the Excel file only. No number moves** (nothing is computed or rounded in the export; with no schedules given the workbook's content fingerprint is identical to staging's).

- **Links inside the workbook.** On Final outputs and Data points the "Data point" cell, and on Roll-up the "Line" cell, link to the first row of the Sources sheet for the same category (the first Sources row among the category results the output is built from; Scope 1 total links to the first row of any of its categories). Each Sources row's "Document" cell links to that document's row on the Evidence sheet. They are links to a place in the same file (not web addresses), they work on the protected sheets, and a row with nothing to point at (a category with no documents, a document not on the Evidence sheet) has no link rather than a wrong one.
- **Monthly sheet.** `build_workbook` and `build_workbook_with_fingerprint` take an optional `monthly` (a line key to the `coverage` list of that line's schedule). When given, a Monthly sheet follows Sources: Category, Line, Month (`2025-01`), Quantity (as the schedule gives it), Unit, Status (Counted, Counted in part, Not reviewed, No document), Documents (a count) and Notes. When `monthly` is `None` there is no Monthly sheet and the workbook is unchanged.
- **Wired into the download.** `GET /engagements/{id}/export` now reads each calculation line's schedule coverage (from the same recalculation the file is built from) and passes it as `monthly`, so every real download has the Monthly sheet. If the schedules cannot be read the file is still sent and the failure is logged; the Monthly sheet then holds only the line "Monthly breakdown could not be produced for this export. Totals on the other sheets are unaffected."
- **No rounding on the Monthly sheet.** The Evidence schedule's `coverage` still rounds a month's quantity to 4 decimals (unchanged, that contract stays). The export asks for the same figure unrounded (`month_coverage(..., exact=True)`, used only by the export), so 1 gal over 31 Jan to 2 Feb reads 1/3 and 2/3 on the sheet, where the schedule says 0.3333 and 0.6667.
- **The months tie to the line total.** The totals count every accepted record in full, while the months cover only the reporting period and dated bills. So after each counting line's months the sheet adds rows: "Outside the reporting period" (the share of dated bills on days outside the period), "No dates on the bill" (undated bills), one "In another unit (not added): <unit>" (the quantity is in the Quantity cell) row per unit that cannot be added to the line's main unit (for example ccf next to MMBtu; the main unit is the line's own unit, else the unit with the most quantity, never whichever bill loads first; the whole accepted quantity in that unit, dated or not, in the period or not), and "Line total (activity, before ownership share)": the line's total in its main unit, the same as its Sources rows, with the other-unit quantities named in its Notes cell. It is the activity quantity before the consolidated share, as on Sources. Months plus the first two rows equal the total in the main unit; each other unit's row is that unit's total. Example, period Jan to Mar: 310 MMBtu (16 Jan to 15 Feb), 300 (15 Mar to 13 Apr), 100 (May), 40 (no dates) give months 160 + 150 + 170 = 480, outside 130 + 100 = 230, no dates 40, total 750; add a 1,000 ccf bill (5 to 20 Jan) and a 250 ccf bill with no dates and a row "In another unit (not added): ccf" of 1250 appears, the total staying 750 MMBtu.
- **Lines that feed no total** (a locked category, or a line whose accepted records add up to 0 or less, `negative_activity_total`) show "Not counted: category locked" or "Not counted: accepted records add up to 0 or less" on each month and no quantity, no unit and no reconciliation rows; never "Counted". Superseded, withdrawn and duplicate documents are on neither the sheet nor the totals; unreviewed values show as "Not reviewed" with no quantity.
- **If the schedules cannot be read** (any error, including a database error: the reads run inside a savepoint so the download's own transaction is unharmed) the file is still sent and saved, the failure is logged, and the Monthly sheet holds only "Monthly breakdown could not be produced for this export. Totals on the other sheets are unaffected." The builder's `monthly_unavailable` flag writes that sheet; with `monthly=None` and the flag off there is no Monthly sheet.
- **Not tested by hand:** the links have been read back with openpyxl (target sheet and row) but not clicked in Excel or LibreOffice.
- **Before -> after:** a bill from 15 Jan to 14 Feb of 310 therms reads 170 therms (17 of 31 days) in January and 140 (14 of 31) in February on the Monthly sheet; their sum is the bill's 310.

## A4: read the actual quantity column; never-usage columns; side-by-side fuel columns; time-of-use sum (5 Dec 2026)

Stacked on #500. No route is new, no migration, no schema change. **Two new validation flags, both not informational (bulk accept skips them): `summed_time_of_use` (suggested label "Total of on-peak and off-peak columns: confirm") and `fuel_column_not_found` (label "No column for this fuel: confirm the quantity").** **This moves numbers (and, in two layouts, a unit) for every reader that shares the table reader (stationary, mobile, electricity, thermal; not refrigerant). No value or unit of the repository corpus moves** (124 files, every extractor, read before and after: identical).

- **Never a usage column.** Strong words always drop a column: variance, difference, diff, over/under (and `over (under)`), ytd, year to date, to date, prior, previous, last year, remaining, target, inventory, on hand, balance, %, percent. Weak words (solar, generated, exported) drop it only when the header has no usage word (actual, used, usage, consumption, consumed, delivered, billed, purchased, net). On-peak, off-peak, mid-peak and shoulder are time-of-use words for the electricity reader only (below); the other readers read such headers as on staging (`On-peak gal | Off-peak gal` 10 | 20 reads 20 gal). So `Billed kWh (on-peak + off-peak)`, `Usage net of solar (kWh)`, `Usage under contract (gal)` and `Gallons handed over` are read as before.
- **One actual column.** An actual column says actual, used, usage, consumption, consumed, delivered, billed or purchased, or is only a unit or quantity word (`Gallons`, `kWh`, `Quantity`, `Steam (Mlb)`). With a planned, budgeted, ordered, forecast or estimated column (3+ columns) and exactly one actual column, the actual column is read; with none or several, today's pick and its flag stay.
- **Side-by-side fuel columns.** Only when the header row has two or more quantity columns naming different fuel families (diesel / No. 2 fuel oil / fuel oil #2 / distillate / heating oil / gas oil / biodiesel blends; gas / natural gas / NG / nat gas; propane / LPG; gasoline / petrol), each row reads the column naming its own fuel family. A row whose family no column names keeps today's pick, flagged `fuel_column_not_found`. No row is ever skipped. One quantity column that names a fuel is read for every row, whatever the fuel cell says.
- **Time of use (electricity reader only).** Any header with on-peak, off-peak, mid-peak, shoulder (or super off-peak) is a time-of-use part, even with a usage word (`On-peak usage (kWh)`, `Billed on-peak kWh`), unless it also says both or `+` (`Billed kWh (on-peak + off-peak)` is a total). `Total on-peak kWh` and `On-peak kWh (all meters)` are still parts; a header with `total` and no time-of-use word is the total column. A bare `Peak kWh` beside another part (`Off-peak`, `Shoulder`, `Mid-peak`) is a part too; a demand column (kW) is not. With no total column the row sum of the parts is read, flagged `summed_time_of_use`. A part that is not a number (blank, `-`, a dash, `N/A`, `*`, text) counts as 0 when another part of the row is a number; the table ends only on a row where no part is a number. Parts in another unit of the same dimension (`On-peak kWh | Off-peak MWh`) are converted exactly and summed; a demand column (kW) is not a part. With a total column the total is read, as before. The document is never refused for this.
- **Before -> after** (invented, hand-worked; rows `North | Diesel`, columns after `Site | Fuel`). A moved value loses its `planned_quantity` / `estimated_quantity` flag when it is now the actual column.
  - `Actual gallons | Budget gallons` 100 | 150: 150 gal `planned_quantity` -> 100 gal, no flag. `Actual gallons | Estimated gallons`: 150 `estimated_quantity` -> 100.
  - **Unit change:** `Gallons | Budgeted usage` (and reverse) 100 | 150: 150, `unit_missing`, `planned_quantity` -> 100 gal, no flag.
  - **Unit change, no planned column:** `Gallons | Consumption % renewable` 100 | 20: 20, `unit_missing` -> 100 gal.
  - Thermal `Steam (Mlb) | Forecast Mlb` 50 | 60: 60 `planned_quantity` -> 50. Electricity `Actual kWh | Budget kWh` 5000 | 5200: 5200 (5.2 MWh) -> 5000 (5 MWh). Mobile `Actual gallons | Budget gallons` 100 | 150: 150 -> 100.
  - `Actual gallons | Variance (gal) | Budget gallons` 160 | 10 | 150: 150 `planned_quantity` -> 160 (same with `Over/(under) gal`, `Difference (gal)`). `Actual gallons | Budget gallons | Variance (gal)` 160 | 150 | 10: 10 -> 160.
  - `Actual gallons | Actual YTD gallons | Budget gallons` 100 | 900 | 150: 150 -> 100. `Actual gallons | Prior year gallons | Budget gallons` 100 | 90 | 150: 150 -> 100.
  - **No planned column:** `Account | Month | Usage (therms) | Prior year usage (therms)` 812 | 790: 790 therms (79 MMBtu) -> 812 therms (81.2 MMBtu).
  - `Estimated use (gal) | Ending inventory (gal)` (or `On hand (gal)`) 150 | 2000: 2000, no flag -> 150 `estimated_quantity`. `Budget gallons | Target gallons` 150 | 140: 140 -> 150 `planned_quantity`. `Budget gallons | Remaining gallons` 150 | 50: 50 -> 150 `planned_quantity`.
  - Electricity `Estimated kWh | On-peak kWh` 5000 | 2000: 2000, no flag -> 5000 kWh `estimated_quantity`. `Budget kWh | Solar kWh` 5000 | 800: 800 -> 5000 `planned_quantity`.
  - **No longer read:** `Site | Fuel | Gallons to date` 900 and `Fuel | YTD gallons` 900: 900 gal -> missing value (`field_not_found`). (A two-column `Month | YTD gallons` table was not read on staging either.)
  - **Time of use (electricity):** `On-peak kWh | Off-peak kWh` 2000 | 3000: 3000 kWh (off-peak only, unflagged) -> 5000 kWh = 5 MWh, `summed_time_of_use`. `On-peak usage (kWh) | Off-peak usage (kWh)` and `Billed on-peak kWh | Billed off-peak kWh` 2000 | 3000: 3000 unflagged -> 5000 `summed_time_of_use`. A month printed `(blank) | 3200` or `- | 3200`: staging read 3200 (off-peak only); now 3200 with `summed_time_of_use`, and no later month is lost. `On-peak kWh | Off-peak MWh` 2000 | 3: 3 MWh (off-peak only) on staging -> 5000 kWh = 5 MWh, `summed_time_of_use`. With `Total kWh` 5000 beside them: 5000, as before.
  - **Time of use, more (electricity):** `Peak kWh | Off-peak kWh` 2000 | 3000: 3000 (off-peak only) on staging -> 5000 kWh `summed_time_of_use` (a bare Peak is a part). `Peak kWh | Shoulder kWh | Off-peak kWh` 1000 | 1500 | 2500: 2500 -> 5000. `Total on-peak kWh | Total off-peak kWh` and `On-peak kWh (all meters) | Off-peak kWh (all meters)` 2000 | 3000: 3000 -> 5000. `Usage (kWh) | On-peak usage (kWh) | Off-peak usage (kWh)` 5000 | 2000 | 3000: 3000 -> 5000 (the parts are no longer usage columns; the usage column is read, unflagged). A month printed `N/A | 3100` or `* | 3100`: staging read 3100 (off-peak only); now 3100 `summed_time_of_use`, no later month lost. A single time-of-use column (`On-peak kWh` alone, or beside `Notes`) 2000: read as before, now flagged `summed_time_of_use`.
  - **Time of use outside electricity:** `Site | Fuel | On-peak gal | Off-peak gal` 10 | 20: 20 gal on staging and now (unchanged).
  - **Side by side (each row reads the column of its own fuel):** `Diesel gallons (estimated) | Propane gallons`, Diesel row 100 | 300: 300 -> 100 `estimated_quantity`. `Diesel (gal) | Propane (gal)`, Diesel row 100 | 0: 0 -> 100. `Natural gas (therms) | Propane (gal)`, LPG row 0 | 200: 0 (MMBtu, `header_unit_not_fit`) -> 200 gal (a unit change). Mobile `Gasoline (gal) | Diesel (gal)`, Gasoline row 40 | 0: 0 -> 40. A Kerosene row under `Diesel (gal) | Propane (gal)` keeps today's pick (the last column) and gains `fuel_column_not_found`.
- **Unchanged:** `Billed kWh (on-peak + off-peak)`, `Usage net of solar (kWh)`, `Usage under contract (gal)`, `Gallons handed over`, a single `Diesel (gal)` column over Fuel oil #2, Heating oil, Biodiesel and B20 rows (all rows read); reverse order of the first pair; only planned or estimated columns (read and flagged, the last of equal score); two-column tables; two actual columns (today's pick); `Estimated therms | CCF` (reads the CCF column, as before).
- **Known limits (pre-existing, not changed here).** A table with one quantity column ends at a blank quantity row, so later rows are not read (`kWh` over 5000, 5200, blank, 5600 reads two rows, as on staging). `Diesel (gal) | Fuel oil (gal)` side by side is one fuel family, so rows are not split. `Net exported kWh` is read as usage (net is a usage word). A side-by-side table whose cells are blank for the other fuel ends at the first blank. A text note in a time-of-use cell (not a figure) counts as 0 under the generic `summed_time_of_use` flag; nothing marks that the part was text.

## C3: a two-row header gives its unit to the quantity column (5 Dec 2026)

Stacked on #498. No route is new, no migration, no schema change, no new flag. **No value or unit of the repository corpus moves** (124 files, every extractor, read before and after: identical). Lines that read `unit_missing` now read a flagged unit.

- **Now.** When the quantity header has no unit of its own and the row directly above it (no blank row between, no figure in it) has a text cell in the same column that states a unit (`Consumption (therms)` over `Usage`), that unit is taken when it can be the fuel's. It carries `unit_from_document_line` on the quantity and the unit (not informational, so bulk accept skips it). `Natural gas usage / Billing | | Consumption (therms) / Read Date | Days | Usage / 2025-01-31 | 31 | 812`: 812 with `unit_missing` -> 812 therms = 81.2 MMBtu (`unit_converted`, `unit_from_document_line`).
- **The unit found is what is judged.** The fuel-fit check runs on the unit actually found in the cell (`Usage in gallons`, `Gallons delivered`, `Energy in kWh`), not its words, so gallons over natural gas or kWh over diesel give no unit (`unit_missing`, as before).
- **Taken only from a header block.** The row directly above the quantity header (no blank row) must have two or more text cells and no digit in any, so a one-cell sheet title or an earlier table's data row is not a super-header; cells that read as a rate, cost or price are skipped.
- **Not taken when unsure.** No unit when another column of the header row reads as the quantity just as well (side-by-side `Usage | Usage`, `Qty | Cost | Qty | Cost`), when the cell above names another fuel than the row's, or when a `Unit | x` line above states a different unit than the super-header (neither is taken: `unit_missing`).
- **Otherwise unchanged.** The quantity header's own unit, a unit column and a sheet note still come first. A blank row, a row with a figure, another column, or a cell with no unit give no unit as before.
- **Not covered.** A super-header with no unit in it and a separate `Unit | therms` line above it (the original HB9 layout) still reads `unit_missing`.

## C2: a unit line no longer reaches a table across another table with no heading row (5 Dec 2026)

Stacked on #496. No route is new, no migration, no schema change, no new flag. **No value or unit of the repository corpus moves** (124 files, every extractor, read before and after: identical). Three readings that were wrong (a unit taken from across another table, flagged `unit_from_document_line`) now read the number as printed with no unit (`unit_missing`); a missing unit is always acceptable, a wrong one is not.

- **Headingless table between.** Two or more consecutive rows that fill the same columns, each starting with an id, digit, month or quarter and holding a plain figure (`T-1 | 9000`, `T-2 | 9500`), are another table even with no heading row. `Unit | lb / T-1 | 9000 / T-2 | 9500 / Fuel | Quantity / Diesel | 100`: 100 lb -> 100, no unit.
- **Year heading.** A heading row whose digit cells are only years (`Year | 2024 | 2025`) counts as a heading, so the table under it is another table. `Unit | L / Year | 2024 | 2025 / Tank capacity | 9000 | 9500 / Fuel | Quantity / Diesel | 100`: 100 L -> 100, no unit.
- **Footer unit line.** A unit line below a table and directly above any row of text headings with a data row under it filling the same columns (`Unit | lb / Tank | Capacity / T-1 | 9000`) belongs to that table, not to the table above. `Fuel | Quantity / Diesel | 100 / (blank) / Unit | lb / Tank | Capacity / T-1 | 9000`: 100 lb -> 100, no unit.
- **Unchanged.** `Unit | L / Tank | Capacity / T-1 | 9000 / ...` (one data row) stays refused. A unit line directly above its table, label-and-value blocks (`Customer | Example Corp`, `Account | ...`, `City | ...`) and a unit line below a table's own rows still apply, flagged `unit_from_document_line`.
- **Only for a unit line above the table.** The headingless check looks at the rows between the unit line and the table's header, so it runs only when the unit line is above the table; below a table, the rows in between are that table's own records and are never counted as another table. A row must start with one token (an id, date, month or quarter: `T-1`, `2025-01-31`, `Jan`) and hold a figure in the table's quantity column, so label lines like `PO 4471 | 2025` are not a table.
- **Known pre-existing behaviour, not changed here.** `Fuel | Quantity / Diesel | 100 / (blank) / T-1 | 9000 / T-2 | 9500 / Unit | lb` reads as on staging: Diesel and the two absorbed rows `T-1 | 9000` and `T-2 | 9500` (the table reader does not stop at a blank row) all get lb, flagged `unit_from_document_line`. The unit line is below the table, so the headingless check does not run.

## C4: estimated and planned quantity headers on tables of three or more columns (5 Dec 2026)

No route is new, no migration, no schema change. **Additive: `estimated_quantity` now also applies to tables of three or more columns, and one new validation flag, `planned_quantity`. No value or unit moves** (the repository corpus, 124 files, every extractor, read before and after: identical).

- **Estimated.** `Site | Fuel | Estimated gallons | Period` (also `Gallons (estimated)`, `Est. gallons`) read 100 gal with no flag; now 100 gal with `estimated_quantity` on the `activity_quantity` (same flag, same meaning as for a two-column table).
- **Planned (new flag `planned_quantity`).** `Site | Fuel | Budgeted gallons` (also `ordered`, `planned`, `forecast`, `budget` in the quantity header) read 100 gal with no flag; now 100 gal with `planned_quantity` on the `activity_quantity`. Not informational, so bulk accept skips it. The number and unit are unchanged: nothing is refused. When a table has a used column beside the budget one (`Gallons used | Budgeted gallons`) the used column is read, with no flag.
- **Frontend: suggested labels.** `planned_quantity`: "Planned or budgeted figure: confirm this is actual use". `estimated_quantity`: "Estimated figure: confirm this is actual use". The frontend has no label for either yet (it shows "flagged by the reading"), so both need one.
- **Which readers.** The flags also appear on the mobile, electricity and thermal readers (they share the table reader), on `activity_quantity` only. Not on refrigerant, which reads tables its own way and keeps its own `approximate` flag.
- Two-column tables are unchanged: an estimated header is read and flagged, a budget/ordered/planned/forecast header is not read.
- **Before -> after** (invented): `Site | Fuel | Estimated gallons` / `North | Diesel | 100`: 100 gal, no flag -> 100 gal, `estimated_quantity`. `Site | Fuel | Budgeted gallons`: 100 gal, no flag -> 100 gal, `planned_quantity`. No total moves.

## DB-7: Sustentra's AI help on files with many records resumes, reads long records whole and adds AI-only fields (5 Dec 2026)

No route is new, no migration, no field or enum value is new. **Behaviour only: Sustentra's AI suggestions, each still accepted by a person.** Stacked on DB-6.1.

- **Resume.** The multi-record read (logs, bundles of bills, fuel-card statements) keeps its progress like the single-document read (RD-1): each call is a part. A pass that runs out of time ends `reading` (`ai_read.state: "reading"`, `ai_reading` warning), and the next reader pass replays the calls already made (nothing asked or paid again) and goes on. The merge is the same in one pass or five. Saved progress from before this change has a different digest, so it is never mixed in.
- **Long records.** A record's own rows were cut at 40 lines. They are now read in windows of 40 lines, each repeating the last 5 of the one before, so a bill that runs over a page is read to its end. The same empty fields are asked in every window; a value is kept when the windows agree and dropped (`record_conflict`) when two windows give different values. A bill's lines between its first and last own line of a page are its rows, up to 200 lines beyond the ones the extractor cited per page of the record (a one-page CSV or text file is one page, so a record citing line 1 and line 3000 is not read whole); when the bound leaves lines out, the document gets the warning "Some lines of a long record were not shown to Sustentra's AI", and never a line the extractor gave another record.
- **AI-only fields.** Fields only Sustentra's AI reads (the `ai_only` gap targets, for example vehicle type, model year) were never asked on multi-record files. They are now asked of each record that has no candidate for them, and a kept value is added as a new candidate of that record (`record_index`, `record_key`, `ai_suggested`, confidence at most 0.6, label with the record suffix like its siblings). Placement fields (facility, address, dates) are never asked or added. The gap-target list is unchanged.
- **Before -> after.** In queued mode (the reader's background passes), a log read in part stopped with `ai_read_in_part` and was never finished: now `ai_reading`, then complete. Inline reads still say `ai_read_in_part`. Records over 40 lines lost their later rows: now read. No total moves; nothing is accepted automatically.

## DB-6.1: short values on spreadsheet rows can be suggested by Sustentra's AI (5 Dec 2026)

No route is new, no migration, no field changes. **Behaviour only: more Sustentra's AI suggestions, each still accepted by a person.** Stacked on "Sustentra's AI skips hidden sheets".

- **Before.** A reading was dropped when its quote was under 8 characters, so a row whose only cell is `1307.6`, or a `Jan | 412` row quoted as `412`, was never suggested.
- **Now.** On a spreadsheet row, the quote's length is no longer part of the proof: the cell is. A short quote is kept when the value is a whole token of exactly one cell the quote covers, and the suggestion carries that cell (`sheet_name`, `cell_or_range`). Same for the multi-record fill. Off a sheet row (PDF, Word, a merged range such as `B2:D2`) the 8-character rule is unchanged.
- **Proved on the cited row only.** A short quote is kept only when it is found on the very row the reading cites: never on another line it happens to appear in, never on a merged range or a non-cell line, and never in row 1 of a sheet (the column headers). A long quote is unchanged.
- **Still dropped.** `1307` as a quote for `1307.6` (`value_not_in_quote`); `412` when two cells of the row hold it (`ambiguous_quote`); a quote that is empty, spaces or only ` | `. The printed-number rules (decimal commas, `number_not_as_printed`) are not bypassed.
- **Re-reads.** `VERIFY_VERSION` is 2: saved AI read progress checked under the old rule is read again once.
- **Before -> after.** Row `B7 = 1307.6`, quote `1307.6`: dropped -> suggested at B7 (`ai_suggested`, confidence at most 0.6). No total moves.

## Sustentra's AI skips hidden sheets (5 Dec 2026)

No route is new, no migration, no field changes. **Behaviour only: Sustentra's AI suggestions.** Every AI read (document type, facility, values, the multi-record fill and the methodology read) is now shown only the sheets a client could see. A sheet the workbook hides (the parser's `hidden_sheets`, `.xlsx` and `.xls`) is left out of what the AI reads, as the rule readers already leave it out.

- **No accepted value moves.** AI suggestions are never accepted by themselves. A suggestion that quoted a hidden sheet is no longer made; the visible sheets are read as before.
- **Re-reads.** Routing, facility and values reads are keyed by a digest of the lines the AI is shown, so a workbook with a hidden sheet is read again once and every other file keeps its saved read. Saved methodology prefills are keyed by file hashes and a prompt version, so `PREFILL_PROMPT_VERSION` is now 3: every saved prefill is read again once.
- **Before -> after.** Workbook with `Diesel | 100` visible and `Diesel | 9999` on a hidden sheet: the AI was shown both; now only 100. No total moves.

## Value review and re-read are refused on an archived engagement (F1, 5 Dec 2026)

No route is new, no migration, no new field. **Additive refusal: three existing writes now answer `409 {"detail": "Engagement is archived."}`** (the sentence the upload and Evidence routes already use) when the document's engagement is archived: `PUT /evidence/{evidence_id}/fields/{field_name}/review` (every decision: accepted, edited, rejected, more evidence), `POST /documents/{document_id}/processing-runs` and `POST /documents/{document_id}/pipeline/process`. Another org's document is still 404; an active engagement, a document with no engagement, and every read are unchanged.

- Not covered (waits on the sign-off access ruling): engagement member changes and client-portal uploads.
- **Frontend.** Disable Accept, Edit, Reject and Read again when the engagement `status` is `archived`; handle the 409 with the existing archived message.
- **Before -> after.** The three writes above on an archived engagement: 200/202 -> 409. No total moves; it stops values changing on a closed engagement.

## C5: hidden rows in .xls files are reported, like .xlsx (5 Dec 2026)

No route is new, no migration. **Additive: the optional parser-output key `hidden_rows` (4 Dec 2026, `.xlsx` only) is now also set for `.xls` (Excel 97-2003) workbooks** (`contracts/parser_output.schema.json` description updated; CSV never sets it, a CSV has no hidden rows). No value or unit of the repository corpus moves: it holds no `.xls`, and `.xlsx`, CSV, Word, PDF and email reads are untouched.

- **What changes.** An `.xls` that hides a row (a hidden row, or one an autofilter hides) lists it as `hidden_rows: {"<sheet>": [[first, last], ...]}` (1-based row numbers, sorted runs), and the stationary extractor takes no unit from a hidden `Unit | gal` row (above or below the table) and no "All quantities in gallons" note from one, exactly as for an `.xlsx`; a shown note beside a hidden one is used. Hidden data rows are still read (their cells stay in `text_blocks`, `tables` and `source_references`), so no total moves. Before -> after (invented workbook): diesel 100 with a hidden `Unit | gal` row above the table: 100 gal -> 100, no unit (`unit_missing`); with the row shown: unchanged.
- **Limits.** `hidden_rows` lists only rows the read actually took (sheets not reached because the loaded-row limit stopped the read are left out). A sheet whose default row height says "rows are hidden by default" (DEFAULTROWHEIGHT) hides every row that has no ROW record of its own; a ROW record that does not hide its row shows it. A workbook with no ROW records or in BIFF2-4 format reports none (every row reads as visible, as before); a walk that fails is logged (`hidden rows not read`) and the read goes on without the key.
- **How, and why it costs nothing.** Read from the BIFF ROW records in the header-only walk the parser already makes, not through xlrd's `formatting_info=True`. Measured with xlrd on built workbooks (peak traced memory, `formatting_info` off -> on): 3 sheets of 20,000 sparse rows (the test suite's largest) 150 -> 176 MB; 4 x 50,000 sparse rows (the 200,000-row loaded-row limit) 322 -> 417 MB; one dense sheet of 38,000 rows 17 -> 24 MB; 30,000 rows of 40 blank cells 17 -> 27 MB (3.2 s -> 12.9 s). Under the 2x stop rule, but slower on blank-heavy sheets, so the ROW-record walk was used instead: no extra memory (peak within 0.02 MB of the walk), 0.3 to 2.4 s on the same files.

## Sheet viewer: a sheet with no declared dimension (F3, 5 Dec 2026)

No route is new, no migration, no new field. `GET /documents/{id}/content?sheet=&cell=` on an `.xlsx` whose sheet declares no `<dimension>` (some writers leave it out; a lone `A1` counts as none) said `truncated: false` with data below the window, and answered `422 cell_not_found` for a blank cell with empty rows around it.

- **Now.** With no declared dimension the sheet is read from the top up to 50,000 rows past the window (the same bound a `.xls` has), and its used range comes from what is read. `truncated` is `true` when data lies above or below the window, or the sheet is longer than the bound. A blank cell inside the used range (up to its last row and last used column) answers `200` with `focus.value: null` and the window around it. A cell beyond the used range is still `422 cell_not_found`. A sheet that declares its dimension is read exactly as before.
- **Lone `A1`.** A sheet whose dimension is the single cell `A1` (how some writers say "unknown") is read as having none: the stored dimension is ignored, so data below and to the right is found.
- **Bounds.** The scan reads the window's columns only (the target cell's column is always one of them) and at most 50,000 rows past the window. A cell in a column with no data inside the window's columns, or beyond that row bound on a longer sheet, answers `cell_not_found`; a blank cell inside the used range answers 200 `value: null`. It costs about one more pass over the sheet's rows than before for a sheet with no dimension (the workbook safety check already makes one).
- **`.xls` too.** The same rule applies to `.xls` files, which always have their used range from the data: on an `.xls` longer than the window plus 50,000 rows, a blank cell in a column with data in the rows read is now 200 `value: null` (was `cell_not_found`), and a column with no data in them is still `cell_not_found`.
- **Frontend.** Nothing to change: show an empty cell for `focus.value: null`.
- **Before -> after.** Data in `A1:B5` and `A500`, no dimension: focus `A1` `truncated: false` -> `true`; focus `B300` (blank) `422` -> `200`, `value: null`. No total moves.

## An accepted bill heat content opens Subpart C matching (F2 / C6, 5 Dec 2026)

No route is new, no migration, no new field. **Additive: lines that were open items can now calculate once a reviewer picks "bills". No line that calculates today changes by a digit.** Checked on 1,512 invented scenarios (8 fuel and unit combinations, 7 bill heat content cases, 3 scope sources, 8 reviewer decision sets, the company's method on the bills), the full response with traces, before and after: 1,452 responses identical; 60 lines started to calculate (all open items before); 245 more are still open items and only gain the `hhv_source` choice on their trace (below); 0 lines that calculated before moved.

- **The reviewer picks the bills.** A stationary line blocked on its source for want of a heat content (`needs_input` `ef_source_choice`, reason `no_factor_in_source`; 40 CFR 98 Subpart C is per-MMBtu only) now has the choice `hhv_source` on its trace (`choices[]`, before `ef_source`) when its bills have accepted heat contents, with the options `bill` and `default`. `bill` is available only when **every** counted record on the line has an accepted, in-band heat content (else `available: false` with `why_unavailable` saying how many do not). The decision route `POST .../choices/hhv_source` takes it, and the preview (`.../preview`) recalculates the line with it and equals what accepting gives. Once picked, the line calculates on Eq. 2 for all three gases at the quantity-weighted bill value Σ(q x HHV) / Σq, the figure the trace already builds. Picking `default` (or no pick) leaves the line open. The company's method on the bills does the same (not set today).
- **Order.** A heat content a reviewer entered for the line still wins. A line the source can calculate without a heat content is never touched.
- **What the trace shows.** `inputs.hhv.recomputed` carries the weighted value (`MMBtu/<run unit>`, `source.kind` `derived` listing the bills); `choices[]` has `hhv_source` = `bill`, `chosen_by` `reviewer`; the pick is listed under `decisions.applied`.
- **A zero or negative record** (a credit or correction) on the line makes `bill` unavailable with its own sentence ("the quantity is zero or negative ... so a heat content weighted by quantity cannot be worked from the bills"), not the heat-content one.
- **A line that is partly open moves.** A line holding a ccf record (open on Subpart C) and an MMBtu record (calculated) was a partial line: 26.55725 t CO2e. With the bills picked it is 248.57586 t, and its category and scope 1 totals move with it. The part that calculated before is the same.
- **Frontend.** Show the `hhv_source` choice on an open Subpart C line (the existing choice control); no new field.
- **Before -> after** (invented bills; Subpart C; line put on the bills; hand-worked in `test_stationary_bill_hhv_matching.py` and `test_bill_hhv_choice.py`):
  - Natural gas, 10,000 ccf at 1.03 therm/ccf and 30,000 ccf at 1.05 therm/ccf: open item -> HHV 0.1045 MMBtu/ccf, 4,180 MMBtu, CO2 221.7908 t, CH4 0.00418 t, N2O 0.000418 t, CO2e 222.01861 t.
  - Natural gas, 1,000 and 3,000 ccf at 1.03 therm/ccf: open item -> 412 MMBtu, CO2 21.86072 t, CO2e 21.883174 t. The same with the second bill at 1.0506: CO2e 22.21142161 t.
  - Distillate fuel oil No. 2, 4,000 gal at 0.138 MMBtu/gal: open item -> 552 MMBtu, CO2 40.82592 t, CH4 0.001656 t, N2O 0.0003312 t, CO2e 40.960056 t.
  - Petroleum coke, 4,000 short tons at 28 MMBtu/short ton: open item -> 112,000 MMBtu, CO2 11,469.92 t, CO2e 11,497.136 t. Bituminous coal, 4,000 short tons at 24.93: CO2e 9,374.87664 t.
  - One bill with no accepted heat content, a heat content outside the band, an unaccepted one, or no pick of the bills: unchanged (open item).

## DB-10: one PDF that holds several document types is split into documents (5 Dec 2026)

No new route. One migration (0056), one new halt code, two new optional document fields, one new setting that is **off by default** (`S1_SPLIT_MIXED_PDFS`). **Additive. With the switch off a read is identical and nothing changes.** Stacked on DB-5 (migration 0055).

- **What happens (switch on).** For a PDF of 2 to 400 pages, each page is classified on its own by the rules; neighbouring pages of one confident type are merged into a segment, and a page with no confident type joins the segment before it. Where the rules are unsure of a page and Sustentra's AI is on, the AI reads the document in parts and names the pages it is sure of (high confidence, quote verified, a type with fields). When the segments name **two or more different types**, each segment that is evidence becomes a child document and the file is not read as one. A bundle of one type (twelve gas statements) is never split: it stays one document with several records.
- **Child documents.** Each part is a PDF of its own pages (`<original name>_pages_3-5.pdf`), in the same engagement, batch and uploader as the file, with its own evidence id, queued like an upload and read on its own, so each gets its own type. New optional document fields `parent_document_id` and `parent_pages` (`{from, to}`) on those documents only; every other document is unchanged. Audit event `document_uploaded` with `via: "split"`, `parent_document_id` and `parent_pages`, written with no signed-in person (automatic).
- **The parent counts nothing.** Its read ends with the new halt code `split_into_documents` (`halted: true`, `read_outcome: "halted"`), whose `halt_reason` is its own sentence: "This file holds 3 documents, each added on its own: pages 1-2 (<type name>), pages 3-5 (<type name>), page 6 (<type name>)." It also names parts that are not evidence ("Not evidence, so not added: pages 7-8 (...)") and, past 50 parts, says which pages were not added (at most 50 children per file). The frontend shows `halt_reason` as written. Its extraction result is empty, so a file read as one document before and split now stops counting: **before -> after, only for such a file: its values count once as one document -> its values count only through its parts. No other total moves.** **Review is not carried over:** values a reviewer accepted on the file as one document stop counting, and the parts' values need reviewing again.
- **Re-reading the parent.** Children are found by (parent, pages); nothing is created twice, a read that stopped halfway makes only the missing ones next time. A file that already has children is never read as one document again (not with the switch off, not with a person's type for the whole file): it keeps the halt and counts nothing.
- **Never split:** a file under 2 or over 400 pages, a PDF read in page chunks (over the chunk threshold, queued mode), a scan with no text (OCR off), an encrypted or damaged file (the normal halt), a part, and a read the AI part of the detection could not make (the monthly limit reached, a failed call): those are read as one document, as today. A part of a type with no fields (a letter, a contract) stays in the parent's message and is not made a document.
- **Cost.** With the switch on, every 2-400 page PDF with at least one page the rules cannot place on its own (a cover or a terms page) gets one extra whole-document AI read, **even when it is not split**. It is a separate read from the type read (its own cache key, kept by the text; it does not stop at the first confident part), so a file read for its type also pays for it. Rules only otherwise. **Scans:** the file's own OCR is kept by its bytes, but each part is a new file, so a split scan is sent to OCR a second time (its pages are counted again in the spend ledger, so the monthly limit holds).
- **Known limit.** A genuine 1-page document of another type between two pages of one type is not split off: it is read with the file, as on staging today (nothing is double counted, and the file stays on record).
- **Set aside with the file.** A file that is withdrawn, marked a duplicate or superseded sets its parts aside with it (same `set_aside` value as the file: `withdrawn`, `duplicate` or `superseded`), and they come back when the file is reinstated; a corrected bundle that supersedes the first sets the first one's parts aside while its own parts count, so nothing counts twice. A part's own decisions work as for any document. The file's record gets `split_parts` (its number of parts) when it is split, so a read with the switch off still keeps it out of the totals; a file never split costs no lookup. The totals, the trace, Results, the workpaper export (and its Summary count of documents set aside) and the Evidence page all use these inherited decisions; the saved decision of a part is never changed by its file's, so moving or filing a part while its file is withdrawn leaves it counted when the file is reinstated.
- **A part whose read could not be asked for** is asked for again by the next try of the file's read; the file's read is retried meanwhile, never silently dropped.
- **Migration 0056:** `s1_documents.parent_document_id` (nullable, equal to the record's own value, indexed). `parent_pages` lives in the record only. A downgrade keeps the link in each record, and the upgrade fills the column from it again before the CHECK, so a database with parts on file can go down and up.
- **Frontend (separate).** Show "from <parent>, pages 3-5" on a part; a halted parent with `halt_code: "split_into_documents"` is not a problem to fix: show its sentence and link to the parts (`GET /engagements/{id}/documents`, `parent_document_id`).

## DB-5: a type the AI double-check disputes holds the values until a person confirms it (5 Dec 2026)

One new route, one migration (0055), one new validation flag, one new audit event. **Additive. No value, unit or total moves**: the flag only holds values back from "accept all"; nothing is rejected and the document's type is never changed by the system. Off unless `S1_AI_ROUTING_SHADOW` is on (the SSM switch is the operator's); with it off a read is identical, with no AI call.

- **New flag `type_unconfirmed`** on every value of a read where Sustentra's AI double-check read another type than the rules did (the existing `ai_type_disagrees` warning and the run's `ai_routing` with `disagrees: true` stay; the check is compared with the type the read ends as, after any re-typing to the match with its own reader). Not informational: bulk accept skips these values (`skipped[].reason: "flagged"`, `warning_codes` lists `type_unconfirmed`) **and `include_flagged: true` never lifts it**: only `POST .../type-confirmation` clears it. A person can still accept a value one by one. **Suggested label for the frontend: "Type to check: confirm the type before accepting".** A double-check that stopped in the document (read in part, still reading) is recorded as `ai_routing.incomplete: true` with `disagrees: false` and no `ai_type_disagrees` warning, and holds nothing; one that failed or was skipped is not a disagreement either: no flag, the existing `ai_double_check_skipped` note as before.
- **New route** `POST /api/v1/engagements/{engagement_id}/documents/{document_id}/type-confirmation` with body `{"canonical_type_id": "<the document's current type>"}` (writers). Stores who and when (new table `s1_document_type_confirmations`, one row per organization, document and type; RLS). Errors: `404`, `409 engagement_archived`, `409 type_changed`, `409 nothing_to_confirm`. A repeat is a no-op `200`. Answers the document view.
- **The flag is lifted when values are served**, not rewritten: `GET /documents/{id}/extraction-result/latest`, the accept-all routes and the Evidence tree read results without `type_unconfirmed` once the (document, current type) is confirmed. Stored results stay add-only. A re-read as the same type stays confirmed; a re-read as another type is not (the confirmation names the type). Choosing another type (`canonical_type_id_override`) never runs the double-check, so such a read has no flag.
- **`GET /documents/{id}`** gains an optional `type_confirmation` object (`{canonical_type_id, confirmed_by, confirmed_at}`) when the current type is confirmed; absent otherwise, and always absent (with no extra lookup) while `S1_AI_ROUTING_SHADOW` is off. The confirm route always returns it. The list routes do not carry it.
- **New audit event** `document_type_confirmed` (target: the engagement; metadata `{document_id, canonical_type_id}`), written once per real confirmation; activity-log label "Document type confirmed".
- **Before -> after.** A document the rules type as fuel and the AI reads as another type: values accepted in bulk -> values left (`flagged`) until confirmed. Every other read: unchanged.
- **Frontend (separate).** "Confirm this type" calls the new route; the chip and the count come from `ai_routing.disagrees` and the absence of `type_confirmation`.

## DB-3: HEIC photos, large photos and multi-page TIFFs are read (5 Dec 2026)

No route is new, no migration. **Additive: HEIC/HEIF photos upload; a photo over Textract's size limit is read; every page of a multi-page TIFF is read.** No value of the repository corpus moves: no HEIC or multi-page TIFF is in it, and a PNG, JPEG or single-page TIFF that already fits is sent to the reader exactly as uploaded (same bytes, same read). New dependency: `pi-heif` 1.4.0, the decode-only build of the HEIF plugin (`backend/requirements.in`, pins regenerated with `uv pip compile`), loaded only when a HEIC file is read. Its Linux wheels (cp312, x86_64 and aarch64) bundle libheif and libde265 (LGPLv3) and no GPL library; `pillow-heif` was not used because its wheels bundle libx265 (GPLv2).

- **Accepted at upload** (`POST .../documents/upload`, and reply files): `.heic` and `.heif` (media types `image/heic`, `image/heif`); the bytes decide how a file is read, so a PNG named `.heic` still reads. The 415 sentence ends "or a scan or photo (PNG, JPG, TIFF or HEIC)." Frontend: add `.heic`, `.heif`, `image/heic`, `image/heif` to `READABLE_UPLOAD_EXTENSIONS` / `READABLE_UPLOAD_TYPES` in `frontend/features/s1/constants/uploads.ts` and use the new sentence (`tests/uploadTypes.test.ts` reads the backend's lists and fails until you do).
- **Large photos.** A page over 9 MB (Textract's limit is 10 MB), with a side over 10,000 px, or stored sideways (EXIF orientation), is turned upright and sent as a JPEG of at most 4,000 px on its long side (an A3 scan at 600 dpi is read at about 200 dpi, an A4 one at 300), smaller only as far as the size limit needs and never below 1,600 px. Pages are decoded at a reduced scale where the format allows, at most two at a time per process, and a page whose decoded size is over 230 MB (HEIC: 150 MB) is refused with the plain "too large" sentence before it is decoded. A 24 MB phone photo is read; before it failed (`textract_call_failed`). A page that cannot fit even then is named as not read.
- **Multi-page TIFF.** Read page by page (before: first page only). One Textract call and one ledger row per page (`pages: 1` each, counted against the monthly limit like a scanned PDF page), the TIFF frame number being the page number in `text_blocks`, `pages` and `source_references`. At most 50 pages per document (the PDF scan cap): the rest are named in an `ocr_page_limit` warning. Frames are counted by walking the file's directory chain, which stops at 500 frames (Pillow's own count is quadratic: a 200,000-frame file took 92 s), so a larger file reports "Pages 51-500 ..." with "The file may hold more pages than are counted here." A frame that cannot be decoded is named (`ocr_page_failed`, "Page 2 is a scan and could not be read.") and the others are still read; the output is `partial`. If the monthly limit is reached partway, the pages left are named (`scan_cap_reached`) and no more calls are made.
- **Refused with a plain sentence, no call and no spend** (parser warning, so the document halts as unreadable): an empty file (`empty_image`), bytes Pillow cannot open as an image (`image_unreadable`), and an image over 80 megapixels (`image_too_large`: "This image is too large to read (80 megapixels is the most). Ask the client for a smaller photo, or for a PDF."). The size is read from the header before any pixel is decoded, so a decompression bomb costs nothing.
- **Source pane.** `GET /documents/{id}/pages` now answers for a TIFF (one page per frame, `kind: "image"`) and a HEIC (one page), and `.../pages/{page}/image` returns the frame as a **JPEG** (quality 85), upright, at most 2,500 px on its long side (PDF pages stay PNG). Drawn pages are kept on the host disk by the file's SHA-256, page and size (256 MB cap, oldest first; deleted with the file), so each is decoded once. `GET .../preview` is still `415` for them (never the original bytes inline). Frontend: the page image of a TIFF or HEIC is `image/jpeg`; show it in an `<img>` as before. New error `422 This image could not be opened.` (replies: `422 image_unreadable`). Reply files: `pageCount` of a TIFF is its frames.
- **Proxy.** `deploy/Caddyfile` limits uploads by path and size only (26 MiB): nothing to change. The upload limit stays 25 MB.

## DB-1 (part 1): Outlook .msg files upload and are read like .eml (5 Dec 2026)

No route is new, no migration, no parser-output key changes. **Additive: `.msg` is accepted at `POST /api/v1/engagements/{engagement_id}/documents/upload`, where before it was `415`.** No value of the repository corpus moves (no `.msg` is in it; `.eml` reads are unchanged).

- **Accepted.** The extension `.msg` decides, whatever media type the browser sends (`application/vnd.ms-outlook`, `message/rfc822`, `application/octet-stream`); a file with no extension and `application/vnd.ms-outlook` is also taken in, but is then read as `.eml` text and halts as unreadable. The message is rendered exactly as an `.eml` is (headers, message text, `Attachments:` line, forwarded messages), parser name `email_parser`, blocks `email_parser-p1-b<N>`, and `GET /documents/{id}/content` returns the same lines (`kind: "lines"`).
- **Attachments are listed, not read.** As for `.eml`, a `.msg`'s attachments appear in the `Attachments:` line and in the `attachments_not_read` note with their sizes (folders in an attachment name are removed). They do **not** become documents of their own: nothing does that for `.eml` either, and it needs `parent_document_id` (DB-10). Part 2 of DB-1 is not in this change.
- **Refusals are halts, never errors.** An encrypted or rights-protected `.msg` halts as `password_protected` with the email sentence ("This email is encrypted. Ask the client to send it without encryption, or upload its attachments on their own."). A file that is not an Outlook message (a `.doc` named `.msg`), a damaged one and one over 32 MB halt as unreadable with a plain sentence (`not_an_email`, `email_load_failed`, `file_too_large`); `GET /documents/{id}/content` answers `422` with the same sentence. An `.eml`-named Outlook message now says to rename it to `.msg`.
- **The 415 sentence changes** (same status, same shape): `<file name> can't be read here. Upload a PDF, Word (.doc or .docx), Excel (.xls or .xlsx), CSV or text file, an email (.eml or .msg), or a scan or photo (PNG, JPG or TIFF).` Frontend: add `.msg` to `READABLE_UPLOAD_EXTENSIONS` and `application/vnd.ms-outlook` to `READABLE_UPLOAD_TYPES` in `frontend/features/s1/constants/uploads.ts`, drop `.msg` from `UNREADABLE_EXTENSIONS` (the backend's `NOT_YET_READ_EXTENSIONS` is now empty), and use the new sentence in `unreadableUploadMessage`.
- **Reply files** (`.../replies`): a `.msg` must be an Outlook compound file (`415 unsupported_type` for text named `.msg`); its stored content type is `application/vnd.ms-outlook`.
- **Proxy.** `deploy/Caddyfile` limits uploads by path and size only: nothing to change.

## DB-2: old Word (.doc) files upload and are read (5 Dec 2026)

No route is new, no migration, no parser-output key changes. **Additive: `.doc` (Word 97-2003) is accepted at `POST /api/v1/engagements/{engagement_id}/documents/upload`, where before it was `415`.** No value of the repository corpus moves (no `.doc` is in it; every other reader is untouched).

- **Accepted.** The extension `.doc`, or the media type `application/msword` with any name. A `.doc` is read like a `.docx`: a paragraph is one line and a table row is one tab-separated line, so the extractors read a Word bill's tables as they read a `.docx`'s. Parser name `doc_parser`; blocks are `doc_parser-p1-b<N>`, and `GET /documents/{id}/content` returns the same lines (`kind: "lines"`), so a value's block number is its line in the source pane.
- **Routed by content.** A `.docx` saved under the name `.doc` (a zip) is read by the `.docx` reader.
- **Refusals are halts, never errors.** An encrypted `.doc` halts as `password_protected` (same sentence as an encrypted workbook). A Word 95 or older file, a file that is not a Word document (an `.xls` renamed `.doc`), a damaged file and a file over 32 MB each halt as unreadable with a plain sentence in the parser warning (`old_word_document`, `not_a_word_document`, `doc_load_failed`, `file_too_large`); `GET /documents/{id}/content` answers `422` with the same sentence. A macro-bearing `.doc` is read (the macros are never run) with an info note `contains_macros`.
- **The 415 sentence changes** (same status, same shape): `<file name> can't be read here. Upload a PDF, Word (.doc or .docx), Excel (.xls or .xlsx), CSV or text file, an email (.eml), or a scan or photo (PNG, JPG or TIFF).` Frontend: add `.doc` and `application/msword` to `READABLE_UPLOAD_EXTENSIONS` and `READABLE_UPLOAD_TYPES` in `frontend/features/s1/constants/uploads.ts`, and use the new sentence in `unreadableUploadMessage` (`tests/uploadTypes.test.ts` reads the backend's lists and fails until you do).
- **Proxy.** `deploy/Caddyfile` limits uploads by path and size only (26 MiB on the upload routes), never by extension or media type: nothing to change.

## Document-unit and sheet-note scope, tightened: unit lines below a table, another table between, hidden rows (4 Dec 2026)

No route is new, no migration. **Additive: one optional parser-output key, `hidden_rows`. No value or unit of the repository corpus moves** (`parser_reliability_test_set` and `s1-test-suite`, every extractor, read before and after: identical). The only readings that change were wrong, and now read the number as printed with no unit (`unit_missing`); a missing unit is always acceptable, a wrong one is not.

- **A unit line below one table, directly above another table's header, is that other table's.** `Fuel | Quantity / Diesel 100 / (blank) / Unit | lb / Fuel | Quantity / Propane 500` read diesel as 100 lb (flagged); now 100, no unit. The same for `Unit | L` above a heating-oil table, and for three-column tables. A unit line below a table with no table under it still applies (flagged), as before.
- **Another table between the unit line and the table breaks the section, even when it names no fuel.** A row of text headings (no digit, no fuel, not a "Label:") followed by a row that fills those same columns with a figure, id or date counts as another table's header and data, when also the headings are three or more, or two or more rows in a run fill the columns with a plain figure, or the data row starts with an id (`Meter | Reading` then `M-1 | 2025-01-31`, `Tank | Capacity` then `T-1 | 9000`). `Unit | L / Meter | Reading / M-1 | 2025-01-31 / Fuel | Quantity / Diesel 100` read 100 L (flagged); now 100, no unit. A block of label and value lines (`Customer | Example Corp / Account | 0123-4567 / Tank | T-500 / Period | 2025 / Date | 2025-04-05`, `Site | HQ / Period | 2025`) is not a table, so a unit above it still reaches the table below, flagged (unchanged).
- **A unit line or a sheet note in a hidden row is not used.** `.xlsx` parser output gains the optional top-level `hidden_rows` (`contracts/parser_output.schema.json`): sheet name to `[first, last]` runs of row numbers a sheet hides (a hidden row, or one an autofilter hides), read from the sheet's row tags only. CSV does not set it (`.xls` does since 5 Dec 2026, C5, above). A row written without its row number is not listed (read as visible, as before). The stationary extractor takes no unit from a hidden `Unit | gal` row (below or above the table) and no "All quantities in gallons" note from one; a shown note beside a hidden one is used. Hidden data rows are read exactly as before (the cells stay in `text_blocks`, `tables` and `source_references`), so no total moves.
- **Two-column headers for a quantity not used are not usage.** `Fuel | Budgeted gallons`, `Gallons ordered`, planned and forecast headers are no longer read as usage (an `.xlsx` was read with no flag; a CSV too once two-column CSVs are read). A used header (`Gallons used`) reads as before. **New validation flag `estimated_quantity`** (not informational, so bulk accept skips it) on the `activity_quantity` of a two-column table whose quantity header says estimate or estimated (`Estimated gallons`): a utility's estimated read is billed usage, so it is read, with the number and unit as printed, and a person confirms it.
- `hidden_rows` lists only rows the read actually took: when a size limit stops a read early, rows past the stop and sheets not reached are left out.
- **Before -> after** (invented workbooks): diesel 100 with `Unit | lb` (or `L`) above another table: 100 lb -> 100, no unit. `Unit | L`, `Meter | Reading` table, diesel table: 100 L -> 100, no unit. `Unit | gal` in a hidden row above or below the diesel table, or "All quantities in gallons" in a hidden row above a two-column table: 100 gal -> 100, no unit. All three with the row shown, or a unit stated in the header: unchanged.

## Two-column usage tables in CSV files (4 Dec 2026)

No route is new, no migration, no parser-output key changes. **Additive: a two-column CSV usage table is now read, where before it read nothing. No value or unit of the repository corpus moves** (`parser_reliability_test_set` and `s1-test-suite`, every extractor, 11 CSV files among them: identical before and after). Three-column CSV tables are read exactly as before.

- **The bug.** The two-column reader needs each cell's column, and a CSV row carried none, so `Fuel,Quantity (gal)` or `Product,Gallons` on the production CSV path (`CsvParser`) gave `field_not_found` for quantity and unit, whatever it held. (Uploaded `.xlsx`/`.xls` workbooks were unaffected.)
- **Now.** A CSV cell carries its column (A = 1, its position in the row; a blank cell keeps its place), as a spreadsheet cell does, and a CSV row counts as a sheet's row for the sheet-note path. A two-column CSV then reads like the same table in a workbook: the unit from the header (`Quantity (gal)`, `Gallons`); a unit stated in the one or two rows directly above ("All quantities in gallons", "Units: gal", `Unit,gal`) with `unit_from_sheet_note` on the quantity and the unit, or `unit_missing` + `sheet_note_unit_not_fit` when it cannot be the fuel's; no unit anywhere is `unit_missing`; and the same refusals (factor and heat-content tables, ledger `Amount ($)` tables, `Total` rows). Test: every case is built as a real `.xlsx` and a real `.csv` and the two candidate lists are asserted identical.
- **Last resort only, so nothing already read moves.** The two-column table read runs on a CSV only when no other read (a labeled quantity, quarters and months listed one per row) found anything, and never for a table whose first column is a period label (`Month,Therms`, `Quarter,Gallons`): those keep the period-row read and its rule that a usage history is not the bill's usage. Fleet (mobile) and refrigerant extractors do not take it. Not parity with `.xlsx` there: a `Quarter,Gallons` workbook still reads through the table reader.
- **Before -> after** (invented): `Fuel,Quantity (gal)` / `Diesel,100` / `Propane,50`: nothing read -> 100 gal and 50 gal, no flag. `Product,Gallons`, same rows: nothing -> 100 gal, 50 gal. `All quantities in gallons` above `Fuel,Quantity` / `Diesel,100`: nothing -> 100 gal, `unit_from_sheet_note`. Text, Word and PDF lines are unchanged (no column positions).
- Not changed: a CSV cell that itself contains the text ` | ` (the parser joins a row's cells with it) still splits into two cells; every CSV read has done so.

## A long document between AI read passes says `reading`, not `queued` (4 Dec 2026)

No route is new, no migration, no new field and no new enum value. Between reader passes a long document's processing run is queued again (RD-1, `ai_read`), so `read_outcome` (4 Dec 2026, below) said `queued` for a document partway through being read.

- **Now.** Runs between passes show `reading`: a `queued` run that is not halted and whose saved AI read progress says `ai_read.state: "reading"` (processing runs, list and single). Documents show `reading` when the document itself is `queued` while its reads are mid-way (a retry later, a released run, an expired lease): `GET /documents/{id}`, the documents list and the Evidence tree rows. A document between passes is normally already `in_progress`, so it already said `reading`. `status` and `processing_status` are unchanged.
- **Unchanged.** A fresh queued run with no progress, or progress that is `complete` or `stopped`, is still `queued`. `completed`, `failed`, `in_progress`, `waiting_on_chunks` and every halted read say exactly what they said.
- **Frontend.** Show "Reading, 12 of 40 parts" from `ai_read` whenever `read_outcome` is `reading`.
- **Before -> after.** `queued` -> `reading`, only for the case above. No total moves.

## A unit line of the document reaches only its own table (4 Dec 2026)

No route is new, no migration. **Three new validation flags on `activity_quantity` / `activity_unit`: `unit_from_document_line`, `document_unit_not_fit`, `header_unit_not_fit`. None is informational, so bulk accept skips them. Units moved only where they were wrong (listed below); no total of an existing fixture moves.**

- **The bug (live).** A unit line such as `Unit | therms` or `Units: gal` was applied to any usage table of the document that printed no unit of its own, whatever sheet or section it was in, with no flag. A `Unit | therms` row in a natural-gas block was applied to a diesel table below it (diesel 100 read as 10 MMBtu), or on another sheet.
- **Now: same sheet, same page, same section.** The line applies only to a table on its own sheet (and its own PDF page; a CSV reads like a sheet), starting inside the table's columns (a line in A:B beside a table in D:E is not taken), with at most two blank rows between it and the table's header row. It stops at any row between them that is another table's header row, a data row naming a fuel, a line naming a different fuel, or a title row (one text cell) naming any fuel, the record's own included ("Generator diesel", "Generator 2 diesel"). A number inside a title ("Notes for 2025") is no boundary; only a numeric cell counts as a number. When it cannot be told, no unit is taken (`unit_missing`).
- **Now: fuel fit.** The line's unit must fit the record's fuel (the rule #483 uses for sheet notes: natural gas, and biogas, take energy or gas-volume units; any other fuel liquid-volume or mass). A unit that does not fit is not taken: the quantity keeps its printed number, `unit_missing` and `document_unit_not_fit` are set.
- **Now: always flagged.** Every unit taken from a document-level line carries `unit_from_document_line` (on the quantity and the unit candidate).
- **Table's own unit that cannot be the fuel's.** Natural gas under `Quantity (gal)` still reads 500 gal, unchanged, now with `header_unit_not_fit`.
- **Before -> after** (invented workbooks): `Natural gas meter / Unit | therms / blank / Generator diesel / Fuel | Quantity / Diesel 100`: 10 MMBtu -> 100, no unit. `Unit | therms` on sheet A, `Fuel | Quantity / Diesel 100` on sheet B: 10 MMBtu -> 100, no unit. `Unit | therm`, blank, `Fuel | Quantity / Natural gas 100`: 10 MMBtu -> 100, no unit. `Unit | therm`, one blank row, `Fuel | Quantity / Natural gas 100` (a price section): 10 MMBtu before and after, now flagged; the same under Diesel: 10 MMBtu -> 100, no unit, `document_unit_not_fit`. `Unit | gal`, one or two blank rows, diesel table: 100 gal, unchanged, flagged; three blank rows: 100 gal -> 100, no unit. `Unit | gal` directly above `Diesel 100`: 100 gal, unchanged, now flagged. The 12 repository workbooks and the CSV/XLSX test-suite files are unchanged.
- **Electricity and thermal.** The quantity and the unit field now take the same scoped unit (before, an out-of-scope unit on another sheet still set the quantity's unit with an empty unit field and no flag).
- **Two-column tables (#483).** A unit note above a two-column table (`_sheet_stated_unit`) now also stops at a title row naming a fuel between the note and the header, and must start inside the table's columns; the `unit_from_sheet_note` / `sheet_note_unit_not_fit` flags are unchanged, and `header_unit_not_fit` is not added to a unit that came from a note. Not done: a note in a hidden row (needs a parser change).

## Usage tables: a unit stated above a two-column table is read, and flagged (4 Dec 2026)

No route is new or renamed, no migration. Additive to the stationary-fuel reader for `.xlsx`/`.xls` workbooks. Two-column tables ("A two-column usage table on a spreadsheet is read", below) and one site per sheet (the #452 line of work, 930b7f32, `test_workbook_every_sheet.py`) were already on staging; this adds real-`.xlsx` tests for them and one new reading. The two-column reader does not run on CSV, PDF or text.

- A two-column table whose quantity header names no unit ("Fuel | Quantity") takes a unit stated in the **one or two rows directly above its header, on the same sheet**, with no blank row and no other table row between. Taken only for a plain statement: "All quantities in gallons", "Units: gal" (subject word, then "in" and the unit, nothing else). Not taken: a qualifier (except, unless, but, and, or, per, for, a comma, parentheses, a second "in"), a factor or rate ("Usage factors in mmbtu", "Values in MMBtu per gallon"), a note on another sheet or further up, two different stated units.
- **Review flags**: every quantity and unit candidate whose unit came from such a note carries `unit_from_sheet_note`, so a person confirms it. A note unit that cannot be the fuel's (natural gas in gallons; diesel, propane or any liquid in therms or MMBtu) is not taken: the quantity is read with no unit and flagged `unit_missing` and `sheet_note_unit_not_fit`.
- With no unit anywhere the value is read with no unit (`unit_missing`); a unit is never assumed. Not read as usage (each tested): `Fuel | kg CO2/gal`, `Account | Amount ($)`, a totals block. Hidden sheets are skipped; a Summary sheet repeating the sites is flagged `possible_double_count`.
- **Totals, before -> after**: `Fuel | Quantity` with "All quantities in gallons" directly above, Diesel 100: 100 with no unit (`unit_missing`) -> 100 gal (`unit_from_sheet_note`). No other total moves; stationary, thermal, golden_s1 and whole-document tests pass unchanged.
- Follow-up, not changed here: a unit named in a table *header* is not checked against the fuel (natural gas under a "(gal)" header reads as gal), and an existing "Unit | therms" row reads its unit with no review flag.

## BE-11c/BE-11m: the company column of the stationary panel (4 Dec 2026)

Three new routes and one new trace field, all additive; no migration; **no number changes** (the recomputed side, every line, category and scope total are as they were: the company values never feed a calculation, and their rows are kept out of the recalculation and the decisions list). Design: `docs/company-column.md`; contract: [verification.md](verification.md#company-column-be-11c-be-11m).

- `POST /v1/engagements/{engagement_id}/company-workbook/locate {document_id}`: reads the company's workbook and locates each company value of every stationary line (activity records and total, unit conversion, converted activity, HHV, carbon content, factor, mass and mtCO₂e per gas, share, totals) and the engagement-wide ones (GWP per gas, EF source, stationary category and Scope 1 totals), in any layout: rules first, Sustentra's AI for what the rules left empty (gated as every AI feature; feature `company_column` in `ai_usage`). Every value is checked against its cell; stored as suggestions, add-only.
- `GET /v1/engagements/{engagement_id}/company-workbook`: every company value, compared with the recomputed value against the materiality tolerance once confirmed.
- `POST /v1/engagements/{engagement_id}/company-workbook/values/{value_id}`: accept, edit (link a cell by hand, or type a value), reject, revert. Confirming reads the cell again with the open-at-cell reader; it must hold the number (`422`).
- `trace.company_values` on `GET …/recalculation/lines/{line_key}/trace` (stationary lines; schema `CompanyValue`). For Debo: `frontend/features/s1/api/calcTrace.ts` needs the `CompanyValue` type.
- Audit events `company_workbook_located` and `company_value_decision` (activity labels "Company workbook read", "Company value decision").
- **Never a wrong value or unit; a miss is better.** An output's unit (mass, CO₂e, totals) is read from its header (t, kg, g, lb, kt; "tons" alone is not a unit here) and never assumed: kg stays kg (shown, compared as `not_comparable`), and an output whose header prints no unit is not suggested. A share needs share, ownership or equity wording and a value from 0 to 100 (a bare "%" is not a share). Prior-year, comparison, budget, forecast, plan and target sheets, and sheets naming only another year than the reporting year, are not read for lines; a line found in two totals tables is ambiguous (not suggested). Sustentra's AI's own units are never taken.
- `identity`'s value is the facility cell's own text (the composed "facility / fuel" label is in the suggestion's `reason`).
- `409 category_locked` on Locate when stationary combustion is locked, and on a decision on a locked line or on `category.stationary.*`.
- The company rows live in `workpaper_items` kind `calc_line` (`target: "company"`). A locate run's suggestions leave a verification sign-off as it was; a company value decided (accepted, edited, rejected, reverted) makes it read as changed, as for any line decision. The rows are kept out of the Evidence cache stamp.

## Q-003 now reads undated vehicle-fuel and refrigerant rows, as whole documents (4 Dec 2026)

No route is new or renamed, no migration, and **no number changes** (a finding is a signal; nothing is dropped or set aside, every row keeps its counted state). Additive: no new field and no new trigger id.

- **Checked first.** The same Scope 1 fuel log uploaded as a CSV and as an .xlsx was already caught: with no dates, one `Q-003 duplicate_counting_risk` (`detail.undated: true`, severity `review`) per row pair; with dates, one `same_document_reuploaded_with_different_file_name`. The gap was the undated rows of a **vehicle fuel log** (`mobile_combustion`) and of a **refrigerant service register** (`fugitive_refrigerants`): the undated check read only bills.
- **Now** two documents are flagged as a repeat of each other only when, for the same facility and source, **at least 3 different rows (fuel or refrigerant, quantity, unit, id) among their undated rows match one to one, in the same order, and the matches cover at least 80% of the smaller document's undated rows**, or (for two logs with the same number of undated rows, at least 30 each) every row matches one to one in any order, so a re-sorted copy is caught. A row matches on fuel (or refrigerant and equipment id), quantity and unit, when no vehicle id, equipment id, transaction id, account or invoice number tells the two apart. Then there is one `duplicate_counting_risk` finding (`detail.undated: true`, `review`) **per matched row pair** (`detail.matching_records` is the number of matched pairs between the two documents), each row in one pair per document it repeats, so settling one pair settles only that pair. With three copies, each later copy is paired with the first document only (a 200-row log uploaded three times gives 400 findings, not 600). Below the threshold nothing is raised: two months of one fleet's undated logs, which only share ordinary quantities, raise 0 findings (before: 13 to 195 open findings in the reviewer's 200-row cases, each blocking the category).
- **Vehicle fuel rows** with no date now read the row's `vehicle_or_equipment_id`, else its `transaction_id`, as the id that tells rows apart (before, only a meter column did). Dated records are untouched: a dated duplicate keeps the same finding `id` and `signature`, so stored resolutions stay valid. T-118 and T-205 never pair. Refrigerant rows use their `equipment_id`.
- **Known limits (not flagged):** a log of one or two repeated values (8 gal on every row, or only 19 and 20 gal), which carries no sign that it is a copy; a single undated receipt or register row (one equal row cannot be told from two fill-ups of one size); a row repeated inside one document; a copy of fewer than 30 rows whose rows were sorted differently; refrigerant rows with no equipment id, and rows whose quantity is empty or zero (an equal capacity does not make a row); any dated row (the dated check, unchanged, decides those, so two different months are never paired). The stationary bill path is unchanged, except that its wording was corrected: with three or more copies of a bill, each later copy is shown against the first (one finding per copy).
- Contract: [verification.md](verification.md).

## A bill placed by its number although its address differs now says so (4 Dec 2026)

No route is new or renamed, no migration, no calculation change: **every total is identical.** Additive on the Evidence tree (`GET /v1/engagements/{id}/evidence-tree`), for Debo.

- **`facility_note` can now be set on a placed row.** Until now it was `null` whenever `facility_id` was set. When a record's facility name matches a Setup facility, its printed service address plainly differs from that facility's address (same rule as the "name against address" conflict below), and its account or meter number points at that same facility, the record is placed there exactly as before (`facility_basis.by` is `account_number` or `meter_number`, `confirmed: false`) and the row's `facility_note` says: `"A bill on this row was placed by account number; its printed address (Seattle, WA) differs from this facility's address."` (`meter number` for a meter; when a row holds several such bills the note reads "Bills on this row were placed by account number; their printed addresses (Seattle, WA; Portland, OR) differ from this facility's address.": distinct places, in the order of the records). The printed place is the city and state when the address ends in them, else the address line (cut at 120 characters).
- **No note** when the addresses agree, when the bill or the facility has no address, or when the reviewer chose the facility. A row only carries the note of a record placed on the facility the row is on.
- **Show it as a hint to check, not an error:** the row is placed and counted; the note tells the reviewer the address needs a look. `facility_candidates` stays `[]` and `facility_suggestion` stays `null` on a placed row.
- **Before to after:** no total moves. The facility, the basis and the calculation lines of the bill are the same as before this change (tested against the same bill with the conflicting address; a bill with no address at all can have a different basis, it was never the same bill). The note describes the bills on the row that were placed by number, not the row's `facility_basis` (another record may have placed the row by name).

## Not-evidence documents are set aside; the water bill is not a fuel record (4 Dec 2026)

No route is new, no migration. Additive, with one placement change.

- **`not_evidence` (boolean, always present)** next to `halted` / `halt_code` / `halt_reason` on the documents list, the processing runs, the Evidence tree rows and `GET /documents/{id}`. `true` only when the pipeline recognised the document as not evidence: a note from a person, an index or cover sheet, or (new) a water or sewer bill (a contract is not: it may be a PPA or tariff and waits in Unassigned documents for a type). `halt_code` stays `unsupported_document` and `halt_reason` keeps its sentence, so the screen needs no change; `processing_status` is untouched. `contracts/processing_run.schema.json` gains the property.
- **Placement.** A not-evidence document (no type, no values) now sits in the Evidence tree's *Unassigned supporting evidence* (`blocks.supporting.unassigned`, `placement_from: "supporting:unassigned"`, `flags: ["not_evidence"]`) instead of *Unassigned documents*, which is where documents that wait for a type stay. Before: the evidence-pack index sat in `blocks.unassigned`. A reviewer's own move still wins.
- **Fixed: a water bill was "Stationary fuel consumption record".** `SC-09` (a fictional municipal water bill) shares a gas bill's labels (account, meter, usage, billing period), so the classifier typed it fuel at 1.0 and the extractor then halted it. A document that names water, sewer or wastewater service and no combusted fuel, electricity, steam, hot or chilled water is now a water bill: no type, no values, `not_evidence: true`, so `detected_type` is `null`. Over the 160 fixture documents of `parser_reliability_test_set`, `s1-test-suite`, `frontend/public` and the demo upload folder, only `SC-09_water_bill_unsupported.pdf` changes (type CT-S1-FUELQTY to none, still halted with 0 values). No number moves.

## Bills and logs of several meters: the next meter number is read after a Total (4 Dec 2026)

No route is new, no migration. **One new validation flag, `meter_id_length_differs`; no existing fixture's total moves.**

- **The gap.** Each meter block ends in its own Total. After the first meter's Total, a second meter whose id grew a digit (G-9, then G-10) was not read.
- **Now read:** only the next number: the same letters and one digit run that is exactly the previous meter's number plus one, with no leading zero (G-9 -> G-10, MTR-99 -> MTR-100). Such a record carries the flag `meter_id_length_differs` (not informational: a person confirms it; default bulk accept skips it and it is included only when flagged values are explicitly included, like other review flags). Every record of that meter is flagged, and so is a following meter that only matches it by shape (G-9, G-10, G-11 flags G-10 and G-11).
- **Duplicates:** the repeat check compares digit runs by value, so G-09 and G-0009 after G-9 are the same meter, not new ones.
- **Still not read (same as before):** a different prefix (G-1 -> GM-22, also TAX-1, FEE-2, GS-2, ADJ-1, RIDER-3), a suffix (G-9A), a jump (G-12, G-2025, G-10 after G-1), a zero-padded run, a numeric-only id (a 10-digit account number), "Account 0012345678", an invoice number, a date, a Total row. A different prefix cannot be told from a fee, tax or rider code by shape alone; for the ids "Meter No" or "Meter #" headers, it stays unread.

## Ordinary fuel logs are typed with Sustentra's AI off (4 Dec 2026)

No route or schema change, no migration, **no number changes** for any document that already had a type.

- **Fixed:** a gas meter log (meter start / end / consumed in scf, ccf, mcf), a monthly "Fuel | Quantity | Unit" register of a combusted fuel (natural gas, biomass, fuel oil, propane, coal) and a delivery-ticket log ("Ticket | Date | Gallons") got no `document_type` and halted `unsupported_document`. They are now `CT-S1-FUELQTY` (the type the vocabulary library already files meter logs, monthly fuel statements and delivery tickets under). The cues apply only when no other type already meets its threshold, and never with a vehicle, distance, fuel-card, electricity, refrigerant or GHG-summary cue; a road fuel (diesel, gasoline) register stays with the reviewer.
- **Fixed with it: a register's Fuel Type column is read per row.** The stationary reader applied the document's first fuel to every row of a "Fuel Type | Quantity | Unit" register (a No. 2 Fuel Oil then Propane register read every row as fuel oil; `CSV-BLR-001` read its August and September biomass rows as natural gas). Each row now takes its own fuel; a row whose fuel the reader does not know gets no fuel and the flag `fuel_not_recognised` (never the first fuel). Fleet-card and thermal readers are unchanged. Over the 160 fixture documents no already-typed document changes.
- **Before to after (fictional fixtures):** `XLSX-MULTI-002.xlsx`, `CSV-BLR-001.csv` (108 values each) and `PDF-BLR-001.pdf` (9 values) are now typed and read. `CSV-BIO-001.csv`, `EV-BIO-2023-003.csv` (gas meter logs that never name the fuel) and `XLSX-HIDDEN-001.xlsx` (tickets with gallons, no fuel) are now typed but still halt `unsupported_document` with 0 values, because the reader needs a named fuel; the reviewer names it. The other 154 fixture documents are unchanged.

## A scanned PDF and a photo with the same OCR halt say the same thing: `read_outcome` (4 Dec 2026)

No route is new, no migration, and `status` / `processing_status` / `error_code` are **unchanged** (this is deliberately additive).

- **The gap.** A scanned PDF that needs OCR ends `processing_status: "completed"` and a photo with the same halt ends `"failed"` (`error_code: "ocr_required"`), because the pipeline stops them at different stages. Both already said `halted: true` and `halt_code: "ocr_required"` (BE #458); only the status differed.
- **New field `read_outcome` (always present)** on the documents list, `GET /documents/{id}`, the processing runs (list and single) and the Evidence tree rows: `halted` for every halted read whatever the file kind, else `read` (completed), `failed` (a real failure: the reader broke, the file is gone), `reading` (`in_progress`, `waiting_on_chunks`), `queued` or `not_started`; a failed status whose latest run's `error_code` is not a halt code (e.g. `file_missing` after an older halted read) is `failed`. The scan and the photo now both say `halted: true`, `halt_code: "ocr_required"`, `read_outcome: "halted"`. `contracts/processing_run.schema.json` gains the property.
- **Why not unify the status.** The frontend still counts by it: `frontend/features/s1/api/dashboard.ts` counts `blockedDocuments` from `processing_status === "failed"` (or a failed run) and `documentsReadable` from `"completed"`, and `evidenceAdapter.ts` marks `blocked` on `failed` or a halt code. Making the photo `completed` would drop it from the "can't be read" count; making the scan `failed` would raise that count and add retry affordances. Frontend: count by `read_outcome` (or `halted`) when ready; the status can then be unified in a later change.

## Sending a request with nobody to notify now warns (4 Dec 2026)

No route is new or renamed, no migration, no number changes. **Additive on `POST /v1/engagements/{id}/requests/send` (for Debo).**

- A send used to succeed with no sign that nobody could ever see or be told about a request. The response (still `200`, the request still becomes `requested`, activity and audit unchanged) gains `unreached_ask_ids` (the sent requests with no tagged client contact with portal access and no assignee who can still see the engagement; `[]` when none) and `warning` (`null`, or "N request(s) have nobody to notify: no client contact with portal access and no assignee").
- **Show the warning** after a send. A refusal (409) can come later, once the UI can tag contacts and assignees (`PATCH .../requests/{ask_id}/people`); it is not in this change.
- Contract: [requests.md](requests.md#post-apiv1engagementsengagement_idrequestssend--live-on-staging).

## Q-005: one finding per document and counted state; trigger id `outside_period` (4 Dec 2026)

No route is new or renamed, no migration, and **no number changes** (the findings are signals; no total reads them). **For Debo: the trigger id changes.**

- **Renamed: `outside_period_counted` is now `outside_period`** (check `Q-005`, severity `warning`). The old id said "counted" also for records the totals do not count; `detail.counted` (`in_full`, `not_accepted`, `not_counted`, `rejected`, `needs_evidence`, as before) is what says what the totals do. The old id is no longer written. Nothing is stored under it (Q-005 findings are worked out on every read and take no resolution), so only code that compares `trigger` needs the new id; `cross_year_counted_in_full` and `date_missing` are unchanged. A finding's `id` (a hash that includes the trigger) changes with it.
- **Changed: grouping is the same for every document.** Before, a document of dated records (fuel-card transactions, deliveries, service events) got one finding, but a document of bills (a propane record of four quarters, a two-meter bill) got one per record. Now every document gets **one finding per counted state** (`detail.counted`, plus `detail.not_counted_reason`), however many of its bills or records lie outside the reporting period.
- **Shape.** `records` / `record_refs` list every record in the finding; `detail.records_outside` is the count, `detail.first_date` and `detail.last_date` the date range (the earliest start and latest end). `detail.dated: true` stays only where every record is a single-day record. A document with one record outside keeps its wording ("X runs 2024-01-01 to 2024-01-31, outside the reporting period ...", `detail.days_total`, `detail.days_inside: 0`) and now also carries `records_outside: 1`, `first_date` and `last_date`. With several: "FILE.pdf: 2 records run 2024-01-01 to 2024-02-29, outside the reporting period (...). <counted sentence> Check that these records belong to this engagement." (single-day records say "are dated").
- **For Debo: `detail.days_total` is now only on a single-bill finding** (one bill of the document outside, for that counted state); a finding for several records has `records_outside`, `first_date` and `last_date` instead, and a dated-record finding never had `days_total`. Do not read `days_total` unconditionally.
- **Before to after** (example, fictional): a propane record with four quarterly bills of 2023 and one document of two meters outside the year: 4 + 2 = 6 findings before, 2 after. Totals: no change.
- **Workpaper export, Warnings sheet:** one row per finding, so fewer rows; the Check column reads the same ("Bill is outside the reporting period (...)"), and a finding saved under the old id reads the same too.
- Contract: [verification.md](verification.md).

## A category's General folder has a line schedule (4 Dec 2026)

No route is new, no migration, no number changes. `GET /v1/engagements/{id}/calculation-lines/{line_key}/schedule` answered `404` for `stationary:general`, `mobile:general`, `purchased_energy:general` and the other categories' General keys (the keys the Evidence tree gives each category's `general` folder), so a reviewer could not open the documents filed there.

- It now answers `200` with the same shape as any line's schedule: `rows`, `values`, `coverage`, `history` and the rest for the documents placed in that General folder, and empty lists for an empty one. `line` is `{key: "<category>:general", label: "General", level2: "general", anchor_kind: "company", ...}` with two additions on General only: `kind: "general"` and `feedsCalculation: false`. `calculated` is always `false`: documents in General feed no calculation until they are moved onto a line.
- **For Debo: General coverage and decisions are informational.** `feedsCalculation: false` means nothing in a General folder is in any total, whatever its `coverage`, `rows[].accepted` or decisions say. Do not show General values, coverage or accepted rows as counted; a document counts only once it is moved onto a calculation line.
- A key that is neither a line of the engagement nor a General key of a real category is still `404 This calculation line does not exist in this engagement.`
- Contract: [verification.md](verification.md).

## fix/workpaper-summary-counts: the workpaper Summary counts say what they count (4 Dec 2026)

No route is new or renamed, no migration, no calculation change: **every total is identical**. Workpaper (`GET /v1/engagements/{id}/export`) output only.

- **Fixed: "Documents read: 4" on an engagement with 23 documents.** That row was `documents_considered`, the documents whose records feed the totals (on a calculation line), not the documents read. It is now labelled "Documents counted in the totals (on a calculation line)", and "Documents fully reviewed" is "Documents counted in the totals and fully reviewed (nothing open)". The row "Documents read" no longer exists.
- **New Summary rows**, each a separate question (they overlap, so they are not parts of one whole): Documents uploaded; Documents with values extracted (latest read); Documents halted: read stopped with nothing to review (see Evidence); Documents set aside by the reviewer (withdrawn, duplicate or replaced); Values extracted (latest read, not counting suggestions); Values suggested by Sustentra's AI (not reviewed); Values accepted or corrected by a reviewer; Values rejected by a reviewer; Values marked as needing more evidence; Values not reviewed yet.
- `evidence_register()` documents gain `halted` (same rule as `halted` on the documents list). The API responses are unchanged.

## A name that matches a facility no longer places a document whose address is elsewhere (4 Dec 2026)

No route is new or renamed, no migration; response fields are additive. **A total moves only where it was wrong.**

- **Name against address.** When a record's facility name matches a Setup facility but its printed service address plainly is not that facility's (the states differ, or the street and the city both differ; a street-only bill, a bill with no state, or the same city is never a conflict; states are read for the US only, and a PO box or a \"Remit to / Mail to / Pay to\" part is never a site), the record is **not placed**. The Evidence tree row stays unplaced with `facility_note` ("Facility name matches Tacoma Plant but the address is in Virginia. Choose the facility.", or "... but the address matches Kent Cannery. Choose the facility." when the address is another Setup facility's) and `facility_candidates` listing the named facility and, when there is one, the facility the address points at. When the record's account or meter number points at that same facility it is placed there (`facility_basis.by` account_number / meter_number); a number that points elsewhere or is absent leaves it unplaced. The reviewer's own choice (`POST /documents/{id}/facility`) still wins over everything. Recalculation reason for the record: `no_facility_match`, unchanged.
- **Rows naming several facilities.** An unplaced row whose records print different facility names no longer shows the first record's name: `facility_name` lists them ("Facility A, Facility B") and `facility_note` says the rows name different facilities. `facility_candidates` now merges the records' candidates (it used to be the first record's).
- **Near names are offered, never placed.** An unplaced record whose name is the first words of a Setup name, or the other way round ("Facility A" and "Facility A - Albany"), gets the facility in `facility_candidates` (no note, nothing placed).
- **Cases.** The six cases moved from the backend-only file into the shared `backend/tests/fixtures/facility_placement_cases.json` (11 Dec, PR #602): the frontend twin (`placeRecord` / `facilityMatch`) now follows the rule, and both suites run them.
- **Before to after** (staging e2e, fictional): the work order for "Richmond Refinery" with a Virginia service address was on the California refinery's R-410A line by name with no note; it is now unplaced with the note and both candidates, so its refrigerant value leaves that facility's fugitive line until a reviewer chooses (no other facility's total moves). The refrigerant log's "Facility A" and "Facility B" rows were one entry labelled "Facility A"; they are now one unplaced entry labelled "Facility A, Facility B" with the note and "Facility A - Albany" offered as a candidate. Rows whose facility name matches with a consistent address are unchanged.

## fix/export-labels-and-edited-values: human type names and numeric edits in the workpaper (4 Dec 2026)

No route is new or renamed, no migration, no calculation change: **every total is identical**. Workpaper (`GET /v1/engagements/{id}/export`) output only.

- **Evidence sheet, "Document type":** the display name the API uses (`calculation_lines.type_name`, as `detected_type` on the Evidence tree), e.g. "Stationary fuel consumption record", not `CT-S1-FUELQTY`. A type the API has no name for takes its name from the Vocabulary Library (`Canonical_Types`), else "Other document type", never the id. An unread or unrecognised document still reads "Not identified". No raw `CT-` id remains in any sheet.
- **Reviewed values sheet, "Reviewed value":** a reviewer's edited value of a numeric field is written as a number (it was text, `'49470'`). Only an exact plain decimal is converted (optional minus, no separators, no leading zeros, no exponent, at most 15 significant digits), so the number reads back as exactly what was typed and nothing is rounded. Only a decision of `edited` is converted. A field that reads as text (account number, name, date), an edit whose extracted value was missing, and any value that does not qualify stays text.
- **Fingerprint:** the workbook's content differs, so the next export of every engagement has a new content fingerprint and saves one new copy (`workpaper_copies`), even if nothing else changed.
- **Proof:** a test builds the same engagement with the old and the new code and compares every cell of every sheet: only the document-type cells and the edited value differ, and the edited value differs only in cell type.

## BE-11g: Step 2 unit conversion is a per-line choice (Claire's seven, exactly)

No route is new, no migration, and **no number changes**: with no decision every figure is what it was (a conversion's only valid option is the one the engine already applies). Additive on the stationary trace (`contracts/calculation_trace.schema.json`).

- **New choice `unit_conversion`** on a stationary line's trace (last in `choices[]`). Options are only those valid for the line's activity data unit, with Claire's labels: `none` "No conversion × 1" (a unit the factors come in: MMBtu, scf, gal, short ton), `therm_to_mmbtu` "therms → mmBtu × 0.1", `dth_to_mmbtu` "dekatherms → mmBtu × 1", `ccf_to_scf` "CCF → scf × 100", `mcf_to_scf` "Mcf → scf × 1,000", `lb_to_short_ton` "pounds → short tons × 0.0005", `metric_ton_to_short_ton` "metric tons → short tons × 1.10231". A unit outside the list (kWh, GJ, m3, ...) and a line that mixes units or fuels have no such choice. Each option gains `factor` (the exact figure applied: metric tons to short tons is 1000 / 907.18474 = 1.1023113..., Claire's label rounds it) and `result_unit`.
- **Default.** The company's conversion when known and valid for the line (`chosen_by: "company"`, `company` = its id; the hook is `company_method.CompanyMethod.unit_conversion`, filled by BE-11c), else today's automatic conversion (`chosen_by: "default"`).
- **Decide it** through the existing `POST .../calculation-lines/{line_key}/choices/unit_conversion` (add-only, audited as before, `revert` as ever) and try it with BE-11n's preview. `409 {detail, code: "no_factor_in_source"}` when the result unit has no emission factor in the line's source (never computed); `422` for a conversion that is not valid for the line's unit; `409 category_locked` for a locked category. A decision goes stale (`stale`) if the line's unit later changes.
- **Same id, two kinds (for the frontend).** Step 2 now has a choice `unit_conversion` (`choices[]`, decided through `.../choices/unit_conversion`) and the existing input `unit_conversion` (`inputs{}`, the constant factor shown as the operand; still not decidable). They are different targets that share an id: key them by kind. `choices[].chosen` is `null` (and no option is available) for a line the source cannot calculate in its unit.
- **Step 2 block** (`id: "conversion"`) gains `display_name: "Activity data (unit converted)"` and `choice_id: "unit_conversion"`; its result carries the resulting unit. Step 2 and an Eq. 2 heat content never act on the same quantity: energy has no Eq. 2, and where a source has no per-unit factor the heat content is Step 2's conversion, so no unit conversion is offered there.

## Bills with several meters, each followed by its own Total row (2 Dec 2026)

No route is new or renamed, no migration. **Totals rise for such documents; that is the fix.**

- **Fixed: silent data loss.** The usage-table reader (stationary fuel, electricity and thermal share it) stopped at the first row starting "Total" or "Subtotal", so a table of several meters each followed by its own Total row (or a Grand Total at the end) read only the first meter and silently dropped the rest. It now skips a Total, Subtotal or Grand Total row (never a record of its own) and carries on only when the next row starts another meter: its id cell is one token with a digit and a letter or hyphen (or a long number), is not a date or plain amount, is not a meter already read, and, when the table has date columns, its dates read. A balance, payment, late fee, rate, month-history or product-summary line under a Total ends the table, as before. Other end-of-table rows ("Annual", "YTD") still end the table. A meter's Total row only annotates its own time-of-use parts as before; a grand total is never added on top of the meters.
- **Before to after** (fictional bill, three meters of 8,000, 3,000 and 1,200 kWh, each with a Total row and a Grand Total of 12,200 kWh): 1 record, 8.0 MWh (M-1 only) before; 3 records, 12.2 MWh after. Gas, three meters of 300, 120 and 80 CCF with Totals and a Grand Total of 500: 1 record, 300 CCF before; 3 records, 500 CCF after. A single meter with a Total row is unchanged.

## BE-11n: a "try it out" preview on a calculation line (nothing saved until Accept)

New route `POST /v1/engagements/{engagement_id}/recalculation/lines/{line_key}/preview`, no migration, and **no number changes** (the decision routes are refactored to share their move-building code, with identical output). Claire (30 Nov): whatever a user tries on the panel before Accept is not saved; only the actions that shape a cell's final value are, and users see those.

- Body `{changes: [...]}` (1 to 5), each change in the shape of the decision route it stands for (a choice: `action`, `option_id`, `reason`; an input side: `action`, `value`, `unit`, `reason`, `document_id`). Response: the line's `trace` and `decisions` as if the changes were accepted, plus `before`, `after` and `difference` for the line, its categories and the scope totals.
- **Persists nothing**: no decision row, no audit event, no lock; it may warm the same Results cache `GET /recalculation` keeps, and writes no other cache. Same engine as the real recalculation (the changes are made one after the other as separate decision POSTs would be, then the line is worked once with all of them in place as if stored), so accepting the same changes gives the same numbers bit for bit (tests: input edit, record edit, `ef_source` switch, Eq. 2 with its heat content).
- Same checks and coded errors as the decision routes (409 `{detail, code}`, `category_locked` for a locked category, 404, 422). Readers may preview; another org and clients get 404; an archived engagement may be tried out. Each change costs one hit of the per-session budget `preview_rate_limit` (default 20 a minute), because each recalculates the whole engagement, not only the line: 429 with `Retry-After`.
- Contract: [verification.md](verification.md#preview-post), [screens.md](screens.md), [flows.md](flows.md).

## A two-column usage table on a spreadsheet is read

No route is new or renamed, and no migration. A usage table needed three header cells, so a sheet of only "Product | Gallons", "Month | Therms" or "Fuel | Quantity (gal)" yielded no records and, in a multi-sheet workbook, the site on that sheet was lost. The stationary-fuel reader now accepts a **two-column table in an `.xlsx`/`.xls` workbook** (not CSV, PDF or text, which are read as before) when one header is clearly a quantity (it names a unit or a quantity word) and the other is a label, period or fuel column.

- **Refused**: "Item | Notes", "Name | Phone", "Product | Unit", a totals-only table (the first data row is a total), pivot tables ("Row Labels | Sum of ...": the pivot sheet is not read at all), and rate, factor or conversion headers (a quantity header with "per", "/", CO2, emission, factor, HHV or heat content: "Fuel | kg CO2 per gallon"). The two-column check also refuses a header with "per", "/", CO2, emission, factor, HHV or heat content. For tables of any width, a header with CO2 or emission, or a rate over time ("per day", "per month", "per hour", "per week", "per year"), no longer counts as a quantity header; "Gallons per delivery" and "MMBtu (HHV basis)" still do. A Total row ends the table and is never counted.
- **Only without a wider table**: a sheet that has a usage table of three or more columns is read from that table only; a two-column summary above the detail does not replace it.
- **Period from the label column**: a Month, Quarter, Period or Year column gives each record its period, by the same rules as the period-row read: a label's own year ("2024-01", "January 2024", "Q1 2023"), else the one year the document names ("Reporting Period: 2024" over "January"). "2023" in a Year column is the whole year (2023-01-01 to 2023-12-31), so a prior-year total is outside a 2024 period. A Period or Billing Period column of real dates ("2024-01-05 to 2024-02-04", "01/05/2024 - 02/04/2024", "2024-01-31") is read as those dates. A label with no year anywhere stays undated. When months and quarters are listed together, the quarters are subtotals and are not read, so "January 100, February 90, March 80, Q1 270" is 270, not 540.
- **Wider tables, before -> after**: "Billing Period | Therms | Usage per day | Days" (2024-01: 500 therms, 16.1 per day; 2024-02: 450, 15.5) read the rate (16.1 + 15.5 = 31.6) before; it reads the Therms (500 + 450 = 950 therms, 95 MMBtu) now. "Billing Period | Product | Usage per day" alone (a rate and no quantity) read 31.6 before; it reads nothing now. "Gallons | MMBtu (HHV)" is unchanged: it reads the Gallons (100 + 70), as before. "Date | Product | Gallons per delivery" and "Date | Fuel | MMBtu (HHV basis)" are read as before.
- **Fiscal years stay undated**: "Fiscal Year" is not treated as a period label (its start month is the company's), and "FY2024" or "2023-24" cells are not parsed, so those records are read with no period and a person sets it on review. A calendar "Year" label ("2023", "Year 2023") maps to the whole year.
- **Scope 2 and steam/heat unchanged**: electricity (and so thermal) still reads only tables of three or more columns ("Month | kWh" is not read, as before).
- **Same review as any other record**: nothing is auto-accepted; a quantity counts only once a person accepts it.
- **Totals, before -> after on a re-read** (invented workbooks): two sheets each "Product | Gallons" Diesel 100 and 70: 0 records before, **4 records, 340 gal** after, the later sheet's 170 gal flagged `possible_double_count` (identical rows). "Product | Gallons" Diesel 100, 70: 0 -> 170. "Fuel | Quantity (gal)" Diesel 100, Propane 40: 0 -> 140. A detail sheet plus a two-column summary sheet: 170 -> 340 listed, the summary's 170 flagged. The 12 repository workbooks are unchanged.
- When two undated sheets print the same lines, only the later sheet is flagged; the earlier one is no longer flagged as well.

## Q-005 on deliveries, fuel-card transactions and other dated records (2 Dec 2026)

No route is new or renamed, no migration, and no total changes (the checks are signals only).

- **Changed: `outside_period_counted` (Q-005) now also covers a dated record**: a fuel delivery, a fuel-card transaction or a service event on one day. Before, only bills for a service period got the finding; a counted delivery or transaction dated outside the reporting period was in `outside_period_items` and flagged on its Step 1 row, but had no data quality finding, so it was missing from the quality findings list and the workpaper's Warnings sheet. After, it gets the finding (`warning`, `detail.days_inside` 0, `days_total` 1, `detail.counted` as for a bill) with the same counted-state wording ("It is counted in full because it was accepted.", "It is not accepted, so it is not counted; ...", and so on). The message says "is dated <day>" instead of "runs <start> to <end>". A one-day record cannot cross the period's edge, so `cross_year_counted_in_full` does not apply, and a dated record with no date raises nothing (N-003 stays a bill-only check).
- **Review changes.** One finding per document and counted state (not one per transaction): `detail` gains `dated: true`, `records_outside`, `first_date`, `last_date` (a single record keeps its own wording; `days_total` is not set for dated records). A counted refrigerant disposal (no refrigerant added) is now `counted: "in_full"`, not "not accepted" (the counted field follows the service type; an accepted record that contributed is never worded "not accepted"). A CFC/HCFC (R-22 etc.) outside the period is `not_counted` with new `not_counted_reason: "montreal_gas"` ("reported outside Scope 1"). The workpaper's Warnings name for dated records is "Record is outside the reporting period (counted)" (or the not-counted variants), not "Bill is ...".

## An evidence-pack index, table of contents or cover sheet is not a bill

No route is new or renamed, and no migration. Only what a document read returns changes.

- **Rule.** A document is set aside only when all three hold: (1) one of its first lines STARTS with a heading that names a listing of documents (`Evidence Pack Index`, `Document Index`/`Register`/`List`/`Log`, `Table of Contents`, `Cover Sheet`/`Page`, `Routing Map`, `Packing List`, `Transmittal`; a bare "index", as in "OPIS Rack Price Index applied", or a title that only ends in "Document Index" does not count); (2) at least five rows begin with another document's id (`EV-NG-2023-001`); (3) nothing in the document states a value: no quantity with a unit and no amount. Then `canonical_type_id` is `null`, `halt_reason` is `{code: "unsupported_document", message: "This reads as an index, table of contents or cover sheet ..."}`, and there are no candidates. It waits with the unassigned documents, like a note or a contract, and is not listed as a bill.
- **Not affected.** A fuel card statement with ticket ids, a gas bill that starts with a table of contents and lists meters, a refrigerant log, and a pack whose real bills follow the index (it states quantities) are read as before. A reviewer can still set the type by hand.
- **Changed output.** `s1-test-suite` `EV-PACK-INDEX-2023-000.docx`: before `CT-S1-FUELQTY` with 9 candidates to review (facility "Annual", fuel natural gas); after no type, halted, 0 candidates. No other document of the repo's fictional sets changes.

## A stationary propane record is read as stationary, with every quarter; unread period rows are flagged

No route is new or renamed, and no migration. Only what a document read returns changes.

- **Classification.** A propane record with no vehicle, fuel-card, odometer or distance in it, no other fuel named, and either stationary equipment (dryer, boiler, furnace, oven, kiln, heater, burner) or two of "delivery", "supplier account", "storage tank", "purchase record", "annual quantity", gets a confidence bonus toward `CT-S1-FUELQTY` (stationary combustion) and `CT-S1-MOBFUEL` is held below its threshold. It is a bonus, not a decision: a template, register or workbook that lists several fuels is not affected. Diesel, fuel oil and any record with a vehicle cue are unchanged.
- **Quarters and months.** Only the stationary fuel reader (not electricity, thermal, mobile or refrigerant), and only when the document states no quantity or period of its own, reads quarters (`Q1`..`Q4`, `Quarter 2`) or months listed one per row of a two-column table (or in an inline list such as "Delivery Summary: Q1 25,200; Q2 26,400; ...") as one record per period, with that period's `service_period_start` and `service_period_end` (the year from the label, else the one year the document names). Rows under a "usage history" / "12-month" heading are history, not quantities. When months and quarters are both listed, the quarters are subtotals and are not records. A total row ("Annual", "Total") is not a record; if it differs from the sum, the first record carries the existing `statement_total_check` item. A bill with a labelled usage and a usage history is still one record. No fleet or other document that was read before is split into period records (the earlier diesel fleet monthly summary case, 3 records where there were none, no longer happens).
- **Behaviour change.** A gas or other fuel document with no billing period and no labelled usage, but a month table of 12 rows with no "history" heading, is now read as 12 monthly records (staging read nothing from it).
- **Nothing vanishes.** When such a document lists periods and one does not become a record (a value that is blank or not a number), the read result has a note naming it (`extraction_result.notes`, shown as a pipeline warning) and every `activity_quantity` candidate carries the validation flag `period_rows_not_read`. It is not in `INFORMATIONAL_FLAGS`, so accept-all still stops on it.
- **Changed output.** `parser_reliability_test_set` `PDF-PROP-001.pdf` and `TXT-PROP-001.txt`: before `CT-S1-MOBFUEL`, one record (25,200 gal); after `CT-S1-FUELQTY`, four records (25,200 + 26,400 + 27,100 + 27,900 = 106,600 gal). No other document of the repo's fictional sets changes.

## The Evidence tree says how a bill's facility was found, and lists the facilities an ambiguous number points at

No route is new or renamed, and no migration. Additive on the Evidence tree document row (`GET /v1/engagements/{id}/evidence-tree`). Where a bill goes, and every number, are unchanged: the placement by facility name, service address, or account or meter number listed in Setup (`accountNumbers`, `meterNumbers` on a facility) is the same decision as before.

- **`facility_basis`** on a placed row: `{by: "reviewer" | "facility_name" | "service_address" | "account_number" | "meter_number", reason, confirmed}`, e.g. `{"by": "account_number", "reason": "Account number matches Tacoma Plant", "confirmed": false}`. `confirmed` is true only for the reviewer's own facility choice (including a document the reviewer moved by hand to another facility: `{by: "reviewer", reason: "Moved by the reviewer to <name>", confirmed: true}`); every other basis is a suggestion the reviewer confirms (or changes with `POST /documents/{id}/facility`). `null` on an unplaced row.
- **`facility_candidates`** on an unplaced row whose account or meter number is listed on two or more facilities, or on different facilities: `[{facility_id, facility_name}]`, with `facility_note` as before ("Account 7700-1234 is listed on two facilities. Choose the facility."). `[]` otherwise. A number that matches no facility leaves the row as it was.
- **Normalisation (unchanged).** Spaces, dashes and dots separate groups; case, width and invisible characters are ignored; a whole number only; at least 4 digits. Leading zeros are not dropped ("0044" is not "44"), so the Setup duplicate warning and the frontend twin (`facilityNumbers.ts`, checked against `backend/tests/fixtures/facility_placement_cases.json`) stay in step.
- **Per record.** On a bill of several records each record is matched on its own numbers (the row shows the first record's basis).

## Data quality: two meters on one bill, and wording for records the totals do not count

No route is new or renamed, and no migration. Totals never change (the checks are signals only); what changes is which findings appear and what they say.

- **Changed: Q-004 on one document.** Before: two records of the same document covering the same days raised `overlapping_period` (warning) even when they were read under two different meter ids (a multi-meter bill), and the open item `possible_double_count` kept the category from showing as complete until a user resolved it as separate meters. After: two records of one document are skipped only when BOTH ids were read from a **meter column** and the two meters differ. A meter is only an id under an exact meter-id header (`Meter`, `Meter Number`, `Meter ID`, `Meter #`, `Meter No`) whose value is not a date; "Meter Read Date" and "Meter Reading" columns are never the id column. Ids are compared like account numbers (`PR-A1173`, `PRA1173` and `PR A1173` are one meter). An invoice, ticket, tank or delivery number, a line with no id, and an id whose kind is unknown (data read before this change) never tell two lines apart, so those pairs are flagged as before. The Q-003 "same statement printed twice" and undated-duplicate checks compare meters the same way.
- **New: `record_id_kind`** in a candidate's `source_reference` (`meter` when the record's id came from a meter column, `other` for an invoice, ticket or tank id), beside `record_key`. Additive; absent on data read earlier.
- **Changed: Q-005 and N-003 wording and `detail.counted`.** Before: `outside_period_counted`, `cross_year_counted_in_full` and `date_missing` always said the bill "is counted in full because it was accepted", also for a record that is not in any total. After, `detail.counted` (Q-005 as before, N-003 new) has four values and the message follows it:
  - `in_full`: the record contributed to a total. Wording unchanged.
  - `not_counted`: accepted, but in no total. "It is accepted but not counted: <reason>." with `detail.not_counted_reason` `off_line` ("it is not on a calculation line"), `held` ("it is held until a reviewer decides"), `no_figure` ("its calculation line has no figure") or `other`.
  - `not_accepted`: "It is not accepted, so it is not counted; once accepted and on a line it would be counted in full."
  - `rejected`: "It is rejected, so it is not counted."
  - `needs_evidence`: (needs more evidence) "It needs more evidence, so it is not counted."
  The Q-004 overlap messages say "would be counted twice once both are counted" unless both records are `in_full`. Totals are not touched: "counted" is read from the records the categories actually used.
- **Workpaper export, Warnings sheet:** the message is the API's. The Check column for `outside_period_counted` / `cross_year_counted_in_full` reads "(counted)" or "(counted in full)" for `in_full` and "(not accepted, not counted)", "(accepted, not counted)" or "(rejected, not counted)" otherwise.

## A workbook's every visible sheet is read; a sheet that may repeat another is flagged, never dropped

No route is new or renamed, and no migration. **Totals change for multi-sheet workbooks on re-read, but only once a person accepts**: a workbook used to be read from its first usage table only (stacked on #452, which changes no totals). Real fixture `XLSX-MULTI-002.xlsx` (a gas sheet of ten months and a biomass sheet of two): 10 records before, **12** after, the two added being 460 and 490 short tons of solid biomass residue. A single-usage-sheet workbook is read exactly as before.

- **Nothing counts until accepted.** Extraction items are suggestions: only an accepted (or edited) quantity feeds a calculation, so the lines this adds, and the lines flagged below, add nothing to any total until a reviewer accepts them.
- **Hidden sheets are not read** (`.xlsx` and `.xls`). The parser output gains the optional top-level `hidden_sheets` (names; `contracts/parser_output.schema.json`; `.xls` from BIFF sheet visibility). Their cells **stay** in `text_blocks`, `tables` and `source_references`: only the rule extractors skip them, and the extraction result `notes` says "Hidden sheet(s) not read: ...". Anything else that reads the output's text (for example the AI value read) can still see them.
- **Each sheet is read on its own rows**, numbered on in sheet order. A sheet takes no facility, address, supplier, account or meter from another sheet. A sheet that prints no facility may offer its tab name as a weak candidate (only a name that reads as a site: not "Sheet1", "Summary", "Annual", a fuel or a month), flagged `facility_from_tab_name`, confidence 0.3; otherwise the facility is empty with `empty_reason`.
- **Nothing is dropped; suspected repeats are flagged.** A sheet whose lines (same dates, same amount) are all on another sheet (a copy, or a summary over the detail), or whose amounts are all on another sheet with an undated recap involved, or a summary-like sheet (tab says total, summary, recap or year, or no dated line) whose total equals the other sheets', keeps every line, each flagged `possible_double_count` and named in a note: "Sheet 'Summary' may repeat sheet 'Detail': check before accepting." The dated detail sheet is the primary; the undated or summary-like one is flagged (equal sheets: the later). Lines in common only: those lines, on both sheets. The flag is not informational: bulk accept skips them, and `include_flagged: true` does **not** lift it (like an AI reading, it is skipped with `reason: "flagged"`, `warning_codes: ["possible_double_count"]`; a person accepts each line). A sheet whose every period (at least two) equals the same period summed over two or more other sheets is flagged too, whatever its tab is called (a consolidated sheet); tabs named all, combined, consolidated, company or portfolio also read as summary-like. Two sites that print identical rows are therefore flagged too, and a person accepts them. Fixed monthly amounts on dated sheets are not flagged.
- **Cap.** The first 50 sheets that hold usage lines are read; the note says how many were not, on every path. The parser's cell and size caps already span the whole workbook. Pivot, notes and chart sheets hold no usage lines and add nothing.
- Flags documented in `docs/api-contracts/supporting-documents.md`. The AI per-record fill, field lists, calculations and review decisions are untouched.

## Header values reach every record of a log, statement or workbook, with where they came from

No route is new or renamed, no migration, and **no totals change**: the same records are read as before (a workbook is still read from its first usage table). Additive on extraction items (`contracts/extraction_candidate.schema.json`; `docs/api-contracts/supporting-documents.md`).

- **`carried_from`.** On a record of a file with several records whose facility, service address, supplier, account number, meter number or fuel (named once for the whole log) was read once in the header and not on the record's own row: `{scope: "document" | "sheet", label, page_number, sheet_name, cell_or_range}`. Labels: "From the document header", "From the sheet header", or "From the header of sheet <name>" when it was read on another sheet than the record's. The item's `source_reference` is the header's own page, cell and box. A carried value is a suggestion like any other: a person accepts, edits or rejects it, and bulk accept treats it like any value (it is not a warning flag). A single-record file has none.
- **A record's own value is never overwritten.** A row that prints its own site, address, account or meter keeps it (an account printed on the row used to lose to the header's). An "Account" column value counts only when it looks like an account number (at least four digits, mostly digits): a ledger code such as "6100 Fuel Expense" does not replace the header's account. When a record's value says something else than the header, the item gets the flag `differs_from_header` (not informational: bulk accept skips it) and `header_alternative: {value, unit, source_reference}`. Account and meter numbers are compared as whole numbers (spaces, dashes and case ignored), never by a part; names and addresses are the same when one contains the other.
- **`empty_reason`.** An empty facility, address, account or meter item says `"not_printed"` (no label or column for it anywhere in the file) or `"not_read"` (a label is printed and no value was read, or a title above the table might name the place). `field_not_found` stays as it was.

## A document whose read halted says so everywhere (halted, halt_code, halt_reason)

No route is new or renamed, and no migration. Additive: `GET .../documents`, `GET /documents/{id}`, `GET .../processing-runs`, `GET /processing-runs/{id}` (and the inline `POST .../processing-runs` answer) and every row of `GET .../evidence-tree` (including superseded rows) gain `halted` (boolean), `halt_code` (string or `null`) and `halt_reason` (the plain sentence, or `null`). They are set when the document's latest read stopped with nothing to review: a scan needing OCR (`ocr_required`), an unrecognised type (`unsupported_document`), a type with no field list yet (`no_extraction_targets`, "No values could be read from this document type yet."), a password (`password_protected`), an unreadable file (`unreadable_document`), a scan past its page limit (`scan_limit_reached`, `scan_limit_unchecked`) or a document too long (`document_too_long`). They are the words `GET .../document-batches/{id}` items already used. Contract: [supporting-documents.md](supporting-documents.md).

- **No status value changes.** A photo that needs OCR is still a `failed` run / document (`error_code: "ocr_required"`) and a scanned PDF still `completed`; only the three fields are added. Frontend: treat `halted: true` as blocked / needs attention (the Dashboard counts by `processing_status`, so count by `halted` too). The status unification comes later, with the frontend change. Evidence tree rows also gain `values_from_earlier_read` (bool): `true` when the latest read halted but the row still shows values from an earlier read; `halt_reason` then says so.

## Vehicle fuel cards: biofuel blend, transaction id, fuelling location

No route is new or renamed, no response shape changes, and no migration. Stacked on the field-list PRs (merge after #453). `CT-S1-MOBFUEL` values for `biofuel_blend_pct`, `transaction_id` and `fueling_location` are now read from more card layouts (Trans ID, Txn, Reference No, Auth Code and Sale No columns or labels; Site City and Merchant City columns; a Blend column or a document-wide blend; "20% biodiesel", BD20, B-20, E-10, "10% ethanol"; the address line of a single pump receipt).

- **Additive.** A `biofuel_blend_pct` item's `source_reference` gains `biofuel`: `{"blend_pct": 20, "base": "diesel", "bio": "biodiesel"}` (`base` is null for B100). Nothing else in the item shape changes.
- **Nothing numeric changes.** Fuel quantities, units and fuel types are read as before; no calculation maps the blend (biofuel split for emissions is a later calculation decision for Claire).
- Field rows now cite Claire's D4 `1_Schema` rows 58 (S1-MOB-110), 81 (S1-MOB-410) and 73 (S1-MOB-310, placed on `CT-S1-FUELPROP` by her).

## Field lists: facility list, factors, fuel properties, monitoring and process

No route is new or renamed, no response shape changes, and no migration. Stacked on "Field lists: Scope 1 fleet and fugitive". The last seven document types that Claire's Scope 1 schema names fields for now have a field list, so `GET /documents/{id}/extraction-result/latest` returns values for them (`items[].field_name`, listed in [supporting-documents.md](supporting-documents.md)) instead of the halt `no_targets`.

- **Types.** `CT-GHG-FACSRCLIST` facility and site inventory (D4 `1_Schema` rows 11, 36), `CT-S1-EFREF` emission factor selection record (rows 4, 16, 50, 53, 55, 64, 90, 94), `CT-S1-FUELPROP` fuel property or analysis record (rows 3, 20, 24, 26, 49, 66, 73), `CT-S1-DIRMON` direct emissions monitoring record (rows 6, 34), `CT-S1-ONSGEN` on-site generation operations record (row 18), `CT-S1-MEASCAL` measurement calibration record (rows 13, 38), `CT-S1-PROCACT` process production or activity record (rows 136, 137). Each field's `regulatory_field_id` is Claire's Field_ID and its `notes` name the row. Table: `docs/document-type-fields.md`.
- **Block 1 documents.** `CT-GHG-FACSRCLIST` and `CT-S1-EFREF` are Block 1 (company-prepared) types: they are still filed in Block 1 and read for Methodology Review exactly as before; their values are now also reviewable. Nothing from them feeds a calculation or the company column yet.
- **Registers and tables.** A facility list and a CEMS interval table are registers (a header row, then one row per item): Sustentra's AI reads their text fields and the rules read ids, numbers and dates that follow a label with the expected shape, never a header row. A document with many rows is read as one record (the first value per field).
- **Labels that hold a digit.** A label with a digit in it (`CO2`, `O2`) can hide inside another label (`CO2 Concentration` holds `O2 Concentration`): the oxygen field is read by its spelled-out labels, and Sustentra's AI reads the rest.
- **Left out on purpose.** `CT-S1-ONSGEN`: only operating hours and the fuel consumption rate (D4 S1-STC-220); fuel in and energy out have no source in Claire's documents (G-14). `CT-S1-FUELPROP`: the fuel a property applies to is not a field of hers, so it is not read (`TODO`). `S1-STC-260` (deprecated) and the system keys (`*_set_id`, `mth_020_ref`, `inventory_id`, `reporting_period_ref`, `source_document_id`) are not read.

## Field lists: Scope 1 fleet and fugitive

No route is new or renamed, no response shape changes, and no migration. Stacked on "Field lists: Scope 2 market-based instruments". Six more document types that were recognised but not read now have a field list, so `GET /documents/{id}/extraction-result/latest` returns values for them (`items[].field_name`, listed in [supporting-documents.md](supporting-documents.md)) instead of the halt `no_targets`.

- **Types.** `CT-S1-TRANSACT` mobile transport activity record (odometer logs, telematics), `CT-S1-MOBASSET` owned or controlled mobile asset register, `CT-S1-FGASINV` fluorinated gas equipment inventory, `CT-S1-ELECSF6` electrical equipment SF6 record, `CT-S1-EQUIPLEAK` equipment leak inspection or repair record, `CT-S1-GASFUG` gas transport, storage or processing fugitives record. Fields come from Claire's Scope 1 schema (D4, `1_Schema` rows 52, 57, 59, 68, 70, 72, 80 and 82 for the fleet types; 89, 93, 98, 101 to 103, 106, 107, 115, 121, 124 and 126 for the fugitive types); each field's `regulatory_field_id` is her Field_ID and its `notes` name the row. Table: `docs/document-type-fields.md`.
- **Registers.** A register (a header row, then one row per vehicle, equipment item or inspection) is read by Sustentra's AI for its text fields, and by the rules only for numbers, dates and ids that follow a label with the expected shape (`pattern_required`). A header row is never read as a value. A register with many rows is read as one record (the first value per field); row-by-row records are the per-record AI read's job.
- **Refrigerant paths unchanged.** A fluorinated gas, SF6 or leak document that names a refrigerant and an amount added or recovered is still read as a refrigerant service record (`CT-S1-REFRSVC`); only one that does not is read with its own list. Calculations are untouched: no category consumes these fields (`TODO`: fleet distance, fuel economy and the screening inputs feed no calculation yet).

## Field lists: Scope 2 market-based instruments

No route is new or renamed, no response shape changes, and no migration. Five document types that were recognised but not read now have a field list, so a document of that type returns values from `GET /documents/{id}/extraction-result/latest` (`items[].field_name`, listed in [supporting-documents.md](supporting-documents.md)) instead of the halt "No values are read for this document type yet." (`no_targets`), and a type Sustentra's AI suggests for an unplaced document is no longer dropped for lack of a list.

- **Types.** `CT-S2-EAC` energy attribute certificate, `CT-S2-PPA` power purchase agreement, `CT-S2-SUPPFACTOR` supplier-specific emission rate, `CT-S2-COC` chain-of-custody attestation, `CT-S2-SELFGEN` self-generation certificate sale. Fields come from Claire's Scope 2 schema (D5, `S2_Schema` rows 8, 40, 45 to 53, 64, 73 to 75): each field's `regulatory_field_id` is her Field_ID and its `notes` name the sheet and row. The table is `docs/document-type-fields.md`.
- **Readers.** Sustentra's rules read a `Label: value` line (a number needs a digit and a unit that is printed, a date needs a date); Sustentra's AI fills what the rules left empty, with its quote check, and is the only reader of a judgement field (`replacement_instrument_ref`, `supplier_factor_delivered_basis`, `supplier_factor_offsets_excluded`, `exclusive_claim_attested`, `selfgen_attributes_sold`, marked `ai_only`). A person accepts, edits or rejects each value. Nothing is read into a calculation: no category consumes these fields, so no number moves.
- **Evidence.** No placement or calculation code changed; a document of these types is filed as before and only its reviewable values are new.
- **AI type suggestions.** Sustentra's AI may now name any of these types for an unplaced document (a type with no list is still dropped as `no_targets`). When the rules placed a document as one type and the AI's double-check reads it as one of these, the run carries the existing `ai_type_disagrees` warning (the type is not changed); for an unclassified document, a high-confidence answer naming one of these types now ends the type read early, as it does for the seven older types.
- **Nothing read.** A document read as one of these types where no value at all was found (a register the label reader cannot use, a scan) ends `partial`, with the warning "No values were read from this document as `<type>`. Check the document type, or enter the values yourself." It does not end `completed` with every field empty.
- **Multi-type matches.** When a multi-type match is narrowed to the types with their own layout reader, the run's `canonical_type_id` (and the AI's extra fields, and the placement) follow the type actually read, with a warning naming the classifier's first match.
- **Requirement.** `required_status` of each row follows Claire's Requirement_Level and Condition (Core with no Condition is `core`, Core with a Condition `conditional`, Recommended `optional`); a field only Sustentra's AI reads is stored `optional`. Differences are stated in the row's `notes`.
- **Rule reader, all types.** A numeric or date field whose label is on a line with no digit after it (a title such as "Supplier Emission Rate Disclosure") is no longer read as the title's text; the reader goes on to the next line. The extraction config row has a new optional boolean `pattern_required` (`contracts/extraction_config.schema.json`): the reader takes a value after the label only if it has the expected shape (a number, a date, an id), so a header row or a title is never read as a value. A multi-type match that includes one of the seven types that always had a list is planned as those types only, as before (the new lists do not add fields to a bill's plan).

## Activity wording: a resolved request reads "closed"

No route or event type changes. The `request_resolved` event keeps its type; its label is now "Request closed" and its summary "<name> closed the request for …" (Claire uses Closed everywhere).

## Examination notes move to Notes (migration 0054)

No route is new or renamed. Data migration `0054_exam_notes_to_comments` (the id is shorter than the file's working name: `alembic_version` holds 32 characters). The note typed into a Verification examination (`payload.note` of an `examination` workpaper item) and each note added to a row (`payload.notes[]`) become ordinary comments, so the UI can drop the separate field and keep one Notes. The examination state is unchanged, and the workpaper items are not touched (they keep the originals).

- Each non-blank note is one comment. A whole calculation line's examination (`vr:calc:<line key>`) goes to `target_type` `calc_line`, `target_key` the line key; every other one is `target_type` `data_point`, `target_key` the item's key (`dataPointId`, e.g. `vr:<line>:<facility>`) when it already fits the comment key charset, else `dp:<sha1>` (shown only in the engagement-wide list), same engagement and org, `created_at` the item's `updated_at` (an added note keeps its own `at`).
- Recognise them: the body starts with the line `[Moved from the examination note]`, then a blank line, then the text. A text over the 5000-character limit is cut and ends `…(truncated)`.
- Author: the item's creator (else last editor, else the user named by `examinedByLogin`) when that user exists; an added note keeps the name in `by` with no user; otherwise `Unknown author`.
- Safe to re-run: the comment id is derived from the note's content, so `move_notes` can be called again by a later migration (planned after the frontend cutover, for notes typed in between). One audit event `examination_note_moved` per comment (ids and target, never the text; labelled "Moved an examination note to Notes" in the activity feed). The downgrade deletes only the comments it created (found from those events) that nobody edited or deleted since.

## The workpaper-items PUT refuses requests (409)

No route is new or renamed, and no migration. `PUT /api/v1/engagements/{engagement_id}/workpaper-items/ask/{item_key}` now answers `409` with `detail` `Requests are saved through their own actions now. Reload the page to continue.` before any other check: nothing is written and nothing is audited. Requests change only through the request actions ([requests.md](requests.md)). `GET .../workpaper-items?kind=ask` is unchanged, and every other kind saves as before. The frontend already saves requests only through the actions.

## A Methodology row with a client follow-up is no longer replaced by a re-read

No route is new or renamed, and no migration. A re-read of the documents (`POST .../methodology-review/prefill`) replaces earlier suggested rows the new read supersedes, except rows a reviewer touched. A row with a client follow-up request counts as touched, but the check looked for the request under the wrong store kind (`methodology`; requests are kind `ask`), so it never found one and such a row could be marked `removed`. It now reads the requests (kind `ask`, `source.origin: "methodology_row"`, `source.fieldKey` = the row's field id, in any state) and leaves those rows alone. Response shapes are unchanged. No numbers change.

## A flagged statement of account whose period was rejected is held like one with no period

No route is new or renamed, and no migration. A statement of account flagged for double counting (`statement_total_differs`) that has no period counts nothing until a reviewer decides (the open item stays). That "no period" was read from the rule-read dates, so a statement whose period the reviewer rejected still counted in full, while the same statement with no dates counted nothing. It now reads `ReviewedRecord.date_missing` (no accepted period): a rejected period is held too. The AI-period case depends on #433 (merge after it). **Totals change** only for that case: such a statement's quantity (for example 299.95 MMBtu, 15.915 t CO2 for natural gas) is no longer in its line. Everything else is unchanged.

## BE-11k / BE-15d: one definition of "date missing"

No route is new or renamed, and no migration. Additive in shape; one meaning is made consistent. BE-11k (Step 1 rows) and BE-15d (Evidence flag, accept-all) defined `date_missing` differently. There is now one: `ReviewedRecord.date_missing`. A record is `date_missing` when it has no accepted service period (or, for a mobile or refrigerant record, date): no date at all, a rejected period, or a period that only exists as a suggestion from Sustentra's AI that nobody has decided (a suggestion is not an accepted date). One side is enough. The same boolean now appears in `calculation_lines[].step1.rows[].date_missing` (and `trace.inputs["activity.total"].rows[]`), `GET …/calculation-lines/{line_key}/schedule` `rows[]`/`values[]`, and accept-all's hold (`skipped[].reason: "date_missing"`, `held`).

- **Changed: undecided AI period.** Before: the Evidence flag and accept-all treated a period Sustentra's AI read and nobody has decided as awaiting (`date_missing: false`, the record's other values were accepted in bulk), while the Step 1 row said `date_missing: true`. After: `true` in all three. Accept-all now holds the record's non-date values (`held.date_missing`) until the user decides the period; the AI's period values are still `ai_reading`.
- **Changed: rejected period on a Step 1 row.** Before: the Step 1 row said `date_missing: false`, and worked out `crosses_period` / `outside_period` / `period_boundary` and the line flag `crosses_reporting_period` / `counted_outside_reporting_period` from the rejected date. After: `date_missing: true`, the three facts are `false` / `null`, and the line flag is `no_service_period` (the date is no date). `share_in_period` and every quantity and result are unchanged.
- **Changed: undecided AI period, same.** The Step 1 row is `date_missing: true` (as before) and carries no crossing facts.
- **Changed: data-quality check N-003** (`date_missing`) reads the same rule. Before: a rejected period raised no N-003 (the bill's rule-read date was used) and an undecided AI period raised one saying "the bill gives no service period". After: both raise N-003, worded "the bill has no accepted service period"; the workpaper label is "No accepted service period on the bill".  The duplicate and overlap checks still pair records by the dates the document shows.
- **Rows of a period nobody accepted.** For a period that is rejected or an undecided AI suggestion, Step 1 and trace rows now show null dates (and sort last in the main Step 1 table); they were the rejected dates, and an undecided AI period was already null.
- **Unchanged.** Records with no date, and records with an accepted (or rule-read, not rejected) period, were already consistent. No quantity, total or result changes; `date_missing` never changed what counts.

## DA-2: files on request create

`POST /api/v1/engagements/{id}/requests` also takes `multipart/form-data`: `payload` (the JSON body as a string) plus 0-10 `files`, with an optional `Idempotency-Key` header; same limits, type checks and storage as reply files. JSON create is unchanged. The files are the request's opening message: `GET .../thread` `replies[]` gains `opening` (bool; `true` for it, first in the list, not counted in `replyCount`/`fileCount`, `409 opening_files_locked` on delete), served by the existing reply-file routes. A client sees it only once the request is sent. The create response with files gains `openingReply`. New codes: `payload_required`, `unknown_form_field`, `invalid_files`, `request_already_open`, `opening_files_locked`; the reply codes (`too_many_files`, `empty_file`, `invalid_file_name`, `file_too_large`, `unsupported_type`, `invalid_idempotency_key`, `idempotency_key_reused`) apply. Migration `0053_request_opening_files` (`request_replies.opening`; its downgrade refuses while any opening message exists and never deletes). See [requests.md](requests.md#post-apiv1engagementsengagement_idrequests--live-on-staging). Opening files: `409 opening_file_not_placeable` on placement-suggestions, save and replace; never in arrivals. Idempotency keys are per route (`409 idempotency_key_reused` across create and reply). Bodies above about 26 MB are `413 file_too_large`. Unblocks `EvidenceRequests.tsx:420`.

## DA-1: team-only note on a request

No route is new. Additive: comment `target_type` `request` (`target_key` = the request's ask id), checked on create against this engagement's requests (`404 request_not_found`, any state; `422 invalid_target_key`). `GET …/comments/summary` includes request targets. Clients never see these notes and get `404` on every comment route (tested with a client user). Activity feed: "added a comment on a request". Migration `0052_comment_request` (the target-type CHECK; down_revision `0043_comment_calc_box`; its downgrade refuses while any `request` note exists and never deletes notes). Unblocks `EvidenceRequests.tsx:416`. See [comments-and-signoff.md](comments-and-signoff.md#comments).

## BE-15a: no totals without a reporting period

No route is new or renamed. Setup: `POST /engagements` still works with no reporting period (the engagement is a draft with no period, so the create-then-fill-Setup flow keeps working). `PATCH /engagements/{id}` answers `422 {"detail": {"code": "reporting_period_required", "message"}}` when it clears a period date that is set; an engagement that already has no period still saves other fields (an unchanged `null` passes). End before start is `422`. Every engagement response (`GET`, list, `POST`, `PATCH`) gains `setup_open_items`: `[{"code": "reporting_period_missing", "message"}]` while either date is missing, else `[]`, so Setup can show the period as required. Recalculation: `GET …/recalculation` gains `period_blocked` (string or null) beside `gwp_blocked`; with no period the response has top-level `status: "reporting_period_missing"`, null `categories`, `scope_totals`, roll-up and comparison figures, incomplete statuses, and a `needs_input` item `{kind: "reporting_period"}`. The schedule's `calculation_blocked` carries the same sentence, and `GET …/export` answers `409 reporting_period_required`. The flag `no_reporting_period` no longer occurs. Existing numbers for engagements with a period are unchanged. Debo: the create form should still require both dates, but the backend no longer forces it at create. See [engagement-setup.md](engagement-setup.md) and [verification.md](verification.md).

## DA-5: the documents list says which documents are withdrawn (2026-12-02)

No route is new or renamed, and no migration. `GET /api/v1/engagements/{id}/documents`: each item gains `withdrawn` (boolean) and `set_aside` (`null`, `"withdrawn"`, `"duplicate"` or `"superseded"`), read from the reviewers' document decisions (a withdrawal is a `document` workpaper item with `disposition: "withdrawn"`). Frontend: leave items with a non-null `set_aside` out of Dashboard intake. Nothing existing changes. See [supporting-documents.md](supporting-documents.md#get-apiv1engagementsengagement_iddocuments--live-on-staging).

## DA-7: `replaced_document` on arrivals is documented (2026-12-02)

No route is new or renamed, no field is added or changed, no migration. `GET .../evidence/arrivals` entries: `replaced_document` is `null` for a save and `{document_id, file_name}` for a replace (`file_name` null only when the old document is gone). Tests now pin the shape, a unicode name and the gone-document case. See [requests.md](requests.md).

## DA-8: a document superseded by hand is kept on record too (2026-12-02)

No route is new or renamed, no field is added, no migration. Before, only the newer document's `supersedes` relationship (what replace-from-request writes) set the old document aside; an old document a reviewer marked with `{kind: "superseded_by", otherDocumentId}` on its own decision stayed counted and was not in `supersededDocuments`. Now both are read (one rule for the Evidence tree, the recalculation, the schedule, Methodology and the request actions). A self-reference, two documents naming each other and a longer loop are ignored (nothing is set aside), and a non-list `relationships` no longer fails a read. Totals change for an engagement that already has a hand-written `superseded_by`, and for one whose `supersedes` points at itself, loops, or names a replacement that is withdrawn or a duplicate: those old documents now count again. New: `PUT .../workpaper-items/document/{key}` answers `422 unknown_document` when a hand-written `supersedes` / `superseded_by` names a document that is not one of this engagement's (or not visible to the caller); a replacement that is itself withdrawn or marked duplicate replaces nothing. See [requests.md](requests.md).

## DA-4: sign-off, reply, request-file and member events are in the activity feed

No route is new or renamed, and no migration. These events are already written by their routes (sign-off sign/cancel, request reply add/delete, request file download, engagement member add/remove) with the engagement as target or in their metadata, and have labels and sentences; the contract note that said they were "not in this feed yet" was out of date and is corrected in [activity-log.md](activity-log.md). Tests now drive the real routes and read the feed. `SHOW_ACTIVITY_SIGNOFF_TAB` can be turned on. A member role change has no route (the members API only adds and removes), so there is no event for it; if a route is added it needs its own event.

## DA-3: the activity feed names the actor's user id

No route is new or renamed, and no migration. Additive: each item of `GET /api/v1/engagements/{id}/activity` has `actor.user_id` (string, the id of the user who did it; `null` for an automatic event shown as "Sustentra" or "Sustentra's AI"). It stays set when the user's name is gone ("Deleted user"). The existing `?user_id=` filter takes this value, so "Everyone" can list every actor of the log, not only the engagement's members. `GET .../members` is unchanged. The CSV has the same columns as before.

## DA-6: document decisions are their own activity event

No route is new or renamed, and no migration. `PUT /api/v1/engagements/{id}/workpaper-items/document/{key}` now writes the audit event `document_decision_saved` (metadata `{kind: "document", item_key, document_id, decision}`, `decision` one of `withdraw`, `restore`, `duplicate`, `supersede` (the document replaces another: a `supersedes` relationship), `superseded` (another replaces it: a `superseded_by` relationship), `unmark` (a duplicate or replaces mark removed), `note`, `relationship`, `update`) instead of `workpaper_item_saved`; other kinds (finding, examination, ask) keep `workpaper_item_saved`. In `GET .../activity` the item has `event_type: "document_decision_saved"`, `label: "Document decision"`, target `{type: "document", id, name}` and a sentence such as "Claire Q. withdrew bill.pdf", so the Activity log can leave it out of Findings. Events already written stay `workpaper_item_saved` and still read as before. The frontend filter chips need the new type added to the document group (Debo).

## DA-11: `excludes_locked_names`

No route is new or renamed, and no migration. Additive. On the recalculation response, every object that carries `excludes_locked` (rollup nodes, rollup final outputs, comparisons, node terms, `scope_totals.<scope>`) also carries `excludes_locked_names`: the display labels of those categories, same order and length (`Mobile combustion`, `Purchased energy`, `Contractual instruments`, ...). `excludes_locked` is unchanged. Absent when `excludes_locked` is. See [locked-categories.md](locked-categories.md).

## DA-9: 422 codes name the entry

No route is new or renamed, and no migration. Additive. `PATCH /v1/engagements/{id}` and `POST /v1/engagements`: a `422` for a Setup contact or team row keeps `{"detail": "<code>"}` and adds `"entry": {"list": "clientContacts" | "engagementTeam", "index": <0-based position in the list sent>, "id": <the id sent for that row, or null>}`, so the message lands on the right row. Covers `contact_name_invalid`, `contact_name_required`, `contact_email_invalid`, `contact_id_invalid`, `contact_field_invalid`, `contact_email_duplicate`, `team_name_invalid`, `team_name_required`, `team_initials_invalid`, `team_initials_required`, `team_id_invalid`, `team_title_invalid`, `team_email_invalid`, `team_login_invalid`, `team_user_not_in_org`. Whole-list codes (`contacts_invalid`, `too_many_contacts`, `team_invalid`, `too_many_team_members`) and every other setting's code carry no `entry`. See [engagement-setup.md](engagement-setup.md).

## Reopen a resolved request

New route `POST /v1/engagements/{id}/requests/{ask_id}/reopen` (no body). Migration 0050 adds the notification kind `request_reopened`. Allowed from `resolved` only: it goes back to `requested`, `resolution` is cleared, history gains `reopened`, and the listed status follows the usual rule (`awaiting_review` if the client wrote last, else `awaiting_client`). `withdrawn` stays closed. New audit and activity event `request_reopened`. See [requests.md](requests.md).

## Methodology follow-up request ids no longer collide across rows

No route is new or renamed, and no migration. `POST /v1/engagements/{id}/requests` with `source.origin: "methodology_row"`: the server-made id is `ASK-METH-<field id>` for a row's first request and `-<n>` after it. Row `foo`'s second (`ASK-METH-foo-2`) was also row `foo-2`'s first, so `foo-2` was handed `foo`'s request back. Now a key held by another row's request is skipped (`foo-2` gets `ASK-METH-foo-2-2`). Ids already issued are unchanged. New: the generic request route answers `422 reserved_request_id` for a client `id` starting `ASK-METH-` (before, it could take a row's key). No numbers change.

## 2026-11-30: BE-11b consolidated share and share-adjusted totals

Two routes are new (below), none is renamed. **This changes numbers: totals are now share-adjusted.** `GET …/recalculation` (and the workpaper export, which prints the same figures): `categories.*`, `scope_totals`, `comparisons`, `rollup` and the inventory totals now add up each calculation line after its consolidated share (a facility at 50% counts 50% in its category, in Scope 1 or 2 and in the comparison against the company's reported value; per gas as well, mass and CO₂e, biogenic CO₂ included). Before, they added the pre-share lines and only a line's own `results.total_co2e_t` carried the share. An engagement where every share is 100% is unchanged. Each line keeps its pre-share figures (`results.mass_t`, `gas_co2e_t`, `sum_co2e_t`).

Where a facility's share comes from: (1) with a consolidation approach confirmed on Methodology review, its confirmed entities, the facility matched to its entity by name (case and spacing aside) or by a reviewer's mapping (new, below): Equity Share gives the entity's `equity_share_pct`; Financial Control and Operational Control give 100 when the entity is `included` (Yes) and 0 when it is not (No). A facility that maps to no entity, to several, or to an entity that does not state what the approach needs is **unmapped**: never Setup's share and never 100. Its line has `share_unmapped: true`, `consolidated_share_pct: null`, null `results.total_co2e_t` and `results.share_adjusted` and no trace; it counts 0 in the totals; and `needs_input` carries `consolidated_share_unmapped` (`facility_id`, `facility`, `reason`, `candidates`, `category`), so the category, scope and comparison read as incomplete. (2) Only when no approach is confirmed at all: the share typed in Setup (`settings.recalculation.consolidated_shares`, 100 when none), labelled `setup`.

New routes (migration `0042_consolidation_map_kind`, add-only rows like calculation line decisions): `GET` and `PUT /engagements/{engagement_id}/consolidation-mapping[/{facility_id}]`, the reviewer's mapping of a facility to an entity (audit event `consolidation_mapping_decision`; codes `unknown_facility`, `no_approach_confirmed`, `nothing_to_change`, `state_changed`, `unknown_entity`). See [methodology-review.md](methodology-review.md).

More open items in `needs_input`: `certificates_vs_boundary` whenever certificates exist and an electricity facility is below 100% (certificates are still spread over full consumption and each facility's remainder is taken at its share; whether certificates are consolidated too is not decided, so the market-based figure is never shown as complete); `moved_across_share` (a record a reviewer moved onto another facility's line, or off every line, whose own facility's share differs from the destination's, or has none yet: it counts at the destination's share, and the item names the record and both shares, `from_share_pct` (null when none yet) and `to_share_pct`); `consolidated_share` (with a `category`) when the shares could not be applied, in which case every total is the pre-share one and marked incomplete; a failure in the shares never fails the recalculation.

Additive fields: every calculation line (`calculation_lines`, `calculation_unplaced`) gains `consolidated_share_source` (`{kind: "methodology", field: "consolidation_approach", approach, entity, entity_field, basis, matched_by: "name" | "reviewer"}`, or `{kind: "setup", field, entered}`, or `{kind: "unmapped", approach, unresolved, candidates}`, or `{kind: "none"}` for a line on no facility), `share_unmapped` and `excluded_from_boundary` (true when the approach puts the facility outside the boundary: the line is kept, flagged `outside_consolidation_boundary`, and counted nowhere). The response gains `share_basis: "share_adjusted"` and `consolidation_approach` (null when none is confirmed); `calculation_line_inputs` gains `consolidation_approach`. A category that lays out a share has `details.consolidated_share` and the flag `consolidated_share_applied`. A trace's `inputs.share` now names the true source: `kind` is `methodology` with a `methodology` source (approach and entity) when it comes from Methodology review, and `reviewer_entered` with a `derived` source from `settings.recalculation.consolidated_shares` for a Setup share (before, `kind` was always `methodology`, also for vehicle-group lines that have no facility); `depends_on: ["share"]` only when the share comes from Methodology. Its `why_not` now reads "the consolidated share follows the consolidation approach confirmed in Methodology review (or the share typed in Setup when none is)". New open item `consolidated_share` in `needs_input` when a share could not be applied to a category (its lines did not add up), never a silent partial. Purchased heating (hot water) has no calculation lines and stays at 100%.

## BE-11i + BE-15f: the line's equation follows the company's method, and a bill's heat content feeds Eq. 2

No route is new or renamed, and no migration. Stacked on BE-11e (#424). The numbers of every existing engagement are identical: no company method is read yet (`TODO(BE-11c)`), so every gas defaults to Eq. 1 as it always has, and a heat content read from a bill moves nothing until the company's method or a reviewer puts a gas on Eq. 2 (a test replays the output). What changes is availability, listed below.

- **Company method (hook).** `company_method(line)` returns the company's equation per gas and its HHV basis (`bill`, `default` or none). Today it is unknown: every gas defaults to Eq. 1. When BE-11c fills it: a gas defaults to the company's equation, a company with no HHV in its workbook means Eq. 1, and a reviewer's explicit equation choice always wins (it is no longer marked stale when the default moves). A default taken from the company has `chosen_by: "company"` on `choices[equation:<gas>]`, with the company's equation in `choices[].company`; it is not a reviewer's decision (no `reviewer_decisions_applied`, nothing in `decisions.applied`).
- **Eq. 2 is now open on the source's heat content.** Before, Eq. 2 was unavailable until a reviewer decided an HHV for the line. Now, with none decided, Eq. 2 works with the typical heat content of the line's emission factor source (Hub 2025 or 2024 Table 1, Subpart C C-1), shown on `inputs.hhv.recomputed` (`status: "reference"`, `source` = the table and row) with `assumption: "Default: … · not confirmed"` while a gas is on Eq. 2. A reviewer-entered HHV still wins over every other source; one that is refused (the 0.5x to 2x band) does not fall back to another. `choices[equation:<gas>].options[eq_2].available` is therefore `true` on a line measured in mass or volume whose source has a typical heat content (a line measured in energy is unchanged: no Eq. 2). CO₂ on Eq. 3 still takes CH₄ and N₂O to Eq. 2 only with a decided HHV or the company's.
- **Bill heat content (BE-15f).** The rule extractor reads the heat content a bill prints ("THERM FACTOR 1.030", "1.05 therms per CCF", "x 1.0371 therm factor", "Btu factor 1,030") into a `heat_content` candidate on every record of the bill, normalised to `MMBtu/scf` for gas (`MMBtu/<unit>` as printed for a liquid or mass), flagged `unit_converted`, with the page and the printed line as its source; a number outside what a heat content can be is not read, and two different ones on a bill are not guessed. A bill that prints none has no placeholder. It is accepted, edited or rejected on the record like any field, and a re-read voids it as before. An unaccepted heat content never counts.
- **Heat content source choice.** A stationary line with an accepted heat content on one of its bills gains the choice `hhv_source` (options `bill`, `default`; the company's method names `bill` in `choices[].company`). `POST …/choices/hhv_source {action: "choose", option_id, reason}`. `bill` is available when at least one counted record has an accepted, usable heat content (else `why_unavailable`; a unit that cannot be read, or a value outside 0.5x to 2x of the source's typical one, is refused and named). Each record uses its own; a record without one uses the source's typical heat content, and `inputs.hhv.assumption` lists those records. With bills that differ, the line's HHV is Σ(quantityᵢ × HHVᵢ) ÷ Σ quantityᵢ, so Eq. 2 equals Σ quantityᵢ × HHVᵢ × EF₂ (`inputs.hhv.recomputed.source` is `document` for one bill, or `derived` listing the bills' documents and values). Accepting a heat content alone, or choosing `bill`, does not move the line to Eq. 2: only the company's method or the reviewer's equation choice does. A line with no accepted heat content on any bill has no `hhv_source` choice and an unchanged trace.
- **Older Eq. 2 picks.** An `eq_2` pick saved before Eq. 2 could use the source's typical heat content (it was refused then, so the line stayed on Eq. 1) is not applied while the line has no decided HHV: `decisions.not_applied` `reason: "needs_reconfirm"`, and `needs_input` gains `{kind: "eq2_reconfirm", key: <line_key>, message}`. Choosing Eq. 2 again confirms it (a new pick stores `eq2_typical_hhv` in its basis). A pick relying on the bills' heat content (`hhv_source` = `bill`) that is no longer accepted is `reason: "stale"`.
- **Refused bill heat content.** One refused by the range check or its unit is always named in `inputs.hhv.assumption` (and in the `bill` option's `why_unavailable` when none is usable), separately from records that simply have none.
- **Schema.** `contracts/calculation_trace.schema.json`: `Choice.chosen_by` also `company`. The TypeScript twin `frontend/features/s1/api/calcTrace.ts` still lists `default | reviewer` (Debo).
- **Changed expectations (availability only; every number is the same).** Existing tests that said Eq. 2 is unavailable, or refused, with no decided HHV now say it is open on the source's heat content: `test_without_an_accepted_hhv_eq2_is_unavailable_and_says_why`, `test_choosing_eq2_with_no_hhv_changes_nothing`, `test_a_pending_suggestion_or_a_rejection_never_opens_an_equation`, `test_choose_eq2_is_refused_until_the_hhv_is_decided_then_taken`; and the stationary golden snapshot, where only the 15 `eq_2` options lose `why_unavailable` and become `available: true`.

## BE-11e: emission factor source per scope and per line

No route is new or renamed, and no migration. Additive. With no structured choice every scope calculates on `epa_ghg_hub_2025` as before, so existing output is identical (a test replays it).

- **Per scope.** A Methodology factor row (`factor:scope1:<id>`, `factor:scope2:<id>`) value may carry `source_id` (`epa_ghg_hub_2025`, `epa_ghg_hub_2024` or `epa_40cfr98_subpart_c`) beside the company's `database` and `edition` text, which stay as written; catalog `parts` gain an optional `source_id` enum. A confirmed row names its scope's source (its `source_id`, else the id its text maps to); with none, or text that maps to none of the three, the scope keeps Hub 2025 and says why. `GET …/methodology-review` gains `ef_sources`; `GET …/recalculation` gains `ef_sources: {scopes: {s1, s2}, options, default}`. Scope 1 stationary combustion calculates on its scope's source. Scope 2 is stored and shown, not yet read by electricity or steam (`TODO(BE-11x)`).
- **Per line.** A stationary line's trace gains the choice `ef_source` (options `epa_ghg_hub_2025`, `epa_ghg_hub_2024`, `epa_40cfr98_subpart_c`; `ChoiceOption.code` = `no_factor_in_source` with `why_unavailable` when a source has no factor for the line's fuel, gas or unit). `POST …/calculation-lines/{line_key}/choices/ef_source {action: "choose", option_id, reason}` switches every gas of the line; the line, its category and the scope totals recompute on the next read. A source other than the scope's needs a reason. Choosing the scope's own source stores `follow_scope` (no reason): the line keeps following its scope, so a later Methodology change moves it. A stored pick with no reason is read as `follow_scope`. Stored add-only, with the existing `calc_line_decision` audit event. A Scope 1 line may use a source other than its scope's. Stationary `calculation_lines[]` gain `ef_source: {id, scope_default, chosen_by, issue?}`.
- **No fallback.** A source with no row for the fuel, no value for a gas, or no factor in the line's unit never gives a number from another source. The line stays without figures (`flags` `calculation_failed`, `no_factor_in_source`; trace `blocked` with a `blocking` entry on `ef_source`), and `needs_input` gains `{kind: "ef_source_choice", reason: "no_factor_in_source", missing: "fuel" | "gas" | "unit", ef_source, fuel, unit, message, options: [source ids that can value it], line_keys}`. Subpart C publishes per-MMBtu factors only: a gallon, scf or short-ton line on it says so. A POST naming such a source is `409` with that sentence.
- **Hand-entered factors.** After a source change a hand-entered `ef.<gas>` is kept and reported in `decisions.not_applied` with `reason: "stale"` (message: the emission factor source changed), and the source's own factor shows. Choosing the earlier source back brings it back.
- **Unconfirmed source.** When the scope's source is not a confirmed, mapped Methodology decision (no decision, or text that maps to none of the three), the line's `ef_source` carries `flag: "ef_source_unconfirmed"`, the trace flags carry the same, and `depends_on: ["ef_source"]` is left off (no purple). Text that names more than one source (the Hub and 40 CFR 98) is `ef_source_ambiguous` and maps to nothing; any year other than 2024 or 2025 in the text maps to nothing. `ef_sources.scopes.*.flag` is `no_decision`, `unmapped` or `ambiguous`.
- **Equation and basis.** The factor basis follows the equation: a source with no per-unit factor (Subpart C) is available for a gallon, scf or short-ton line once a heat content (HHV, MMBtu per the line's unit) is decided for it, and the line is calculated on Eq. 2 with the per-MMBtu factors (1,000 gal x 0.138 = 138 MMBtu). With no energy basis it is `no_factor_in_source`. The HHV lookup is one function (`ef_source.hhv_available`) for BE-11i to extend. Every heat content that drives a number is checked against EPA's typical figure for the fuel (0.5x to 2x, as a site HHV is): outside it the line has no figure, `needs_input` gets `reason: "hhv_implausible"` (`missing: "hhv"`), and the option's `code` is `hhv_implausible`. A line blocked for want of an energy basis or for an implausible heat content keeps an `inputs.hhv` (decidable, value null, `source_hint` with the expected range): the reviewer enters or corrects it there with the existing `…/inputs/hhv/recomputed` route, and the line is calculated again. A plausible one shows as applied on the line (`uses`: it drives the line's Eq. 2 factors) and is cited on `inputs.hhv` and Step 2.
- `Choice.company` of `ef_source` is left empty: the company's database belongs to the company column (BE-11c).
- **GWP** stays engagement-wide (Methodology): not per line, not per source.
- Trace `Choice` ids now end with `ef_source` on stationary lines; code that reads `choices[1:]` as equations should filter on the `equation:` prefix. `contracts/calculation_trace.schema.json`: `ChoiceOption.code`.

## BE-15c: possible duplicates and overlaps flagged on the records

New route `POST /engagements/{id}/quality-findings/{finding_id}/resolve` `{resolution: not_duplicate | separate_meters | reopen, reason}`, tagged `[merging: PR #426]`. Migration `0049_quality_resolution_kind` (a `workpaper_items` kind; no table). Additive: `recalculation.quality_checks[]` findings gain `id` and `record_refs[]`, and duplicate and overlap findings also `record_pairs`, `signature`, `open`, `resolved` (and `stale_resolution`, `settled`); undated duplicate pairs are now found (`duplicate_counting_risk`, `detail.undated`); `needs_input` gains `possible_double_count` per unresolved pair, so its category is never shown as complete; schedule `rows[]` and `values[]` and calculation line records (`step1.rows[]`, trace activity rows) carry `quality[]` (`possible_duplicate_of` / `overlaps_with`, the other record and the reason); a flagged schedule value also carries `record_key`. No total changes: nothing is set aside, totals still follow acceptance. See [verification.md](verification.md#possible-duplicates-and-overlaps).

## BE-15h: partly placed bills go to their category's General

No route is new or renamed. No field is new; two values are. In `GET …/evidence-tree`, a document row's `flags` can now hold `placed_by_category` and `category_locked`. Where a document is filed by default changes: a record whose category is known (from its document type, or biogenic from its fuel) but whose line is not (no fuel, or no facility or vehicle group) is filed in that category's General (`<category>:general`) with `placed_by_category`, where it used to go to `supporting:unassigned`; its default `placement_from` is that General. A record with no category stays in unassigned. A record whose category is locked (BE-14) is never filed in that category: it goes to unassigned with `category_locked`, but a move the reviewer saved out of that General earlier still applies. `POST …/documents/{document_id}/placements` accepts `from: "supporting:unassigned"` for a document the system filed in General (saved as a move from that General); an unassigned move never carries along records in General when the document also has records in unassigned. The 409 text on `POST …/documents/{document_id}/facility` for a hand-moved document is now "This document was moved by hand. Move it back to where it was filed first, or place it from the Evidence tree."

General feeds no calculation, so no total, line or `calculation_lines` entry changes. Open items and `uncounted_values` are the same too: a record filed in General by the system keeps the reason it has no line (`no_vehicle_group`, `facility_not_in_setup`, `no_calculation_line`, …), so its open item key stays `not_on_a_line:<category>:<reason>`. Only a record a reviewer moved into General reads `not_on_a_line` and the `in_general` item (`not_on_a_line:<category>:in_general`), as before. The `calculation_unplaced` entry of a system-filed record keeps that reason as well (not `moved_to_another_place`). See [locked-categories.md](locked-categories.md) for the lock.

## BE-15d: date missing red dot, accept-all holds undated records

No route is new or renamed. Additive. `GET …/calculation-lines/{line_key}/schedule`: `rows[].date_missing` and `values[].date_missing` (bool): the record has no accepted or present service period (a rejected period counts as none; a period Sustentra's AI read and nobody has decided is awaiting, not missing). It is a red dot, not a warning: it is not in `waiting_on` or `rejected_fields`, and what counts is unchanged. `GET …/accept-all/preview` and `POST …/accept-all`: new `skipped[].reason` `date_missing` for the values of such a record (unless `include_flagged`), and a new `held` object (count by reason); `would_accept` excludes them. The user can still accept them one at a time. Nothing in the system accepts a value without a user action (regression test). See [supporting-documents.md](supporting-documents.md#get-apiv1engagementsengagement_iddocumentsdocument_idaccept-allpreview--live-on-staging). Calculation-line records get the same `date_missing` in BE-11k.

## BE-11k: Step 1 records are what the user accepted

No route is new or renamed. This **changes numbers on purpose**, only for bills that cross or lie outside the reporting period (bills inside it give identical output). "The system flags, the user decides; only what the user accepts counts."

- No proration: a bill that crosses the reporting period counts its full accepted quantity (before: the share of its days inside). `share_in_period` is always `1` and `counted_quantity` equals `quantity`; both keys stay. The flag `prorated_to_reporting_period` is replaced by `crosses_reporting_period`. Step 1 rows of steam and fugitive lines carry the same keys, and their trace sums show a `−` term for a negative record.
- No automatic exclusion: a bill wholly outside the period counts as accepted too (before: left out and listed under `excluded` with `outside_reporting_period`; that list no longer has these). The line flag is `counted_outside_reporting_period` (never read as left out). The response gains `outside_period_items` (kind `outside_reporting_period`, with the bill's dates and the reporting period): an open item to look at that never makes a category incomplete, because the user decides. Data quality finding `Q-005` includes these bills (`outside_period_counted`, warning).
- Each Step 1 row of `calculation_lines[].step1.rows[]` gains `operator` (`"+"` or `"−"`), `date_missing`, `crosses_period`, `outside_period` and `period_boundary` (`service_start`, `service_end`, `reporting_start`, `reporting_end`, `days_inside`, `days_total`; `null` when neither flag is set). `date_missing: true` is a record with no date that the user accepted: it counts, and the screen shows the red dot. The Evidence flag itself is a later ticket.
- Negative records (credits, corrections, stock changes) are allowed and count with their sign. In the trace, `trace.inputs["activity.total"].rows[]` gains the optional `operator` (`"−"`), `date_missing`, `crosses_period`, `outside_period` and `period_boundary`, each left out when usual; the Step 1 sum has a `"−"` term at the record's size, and the first term keeps its sign. A calculation line (fuel × facility, vehicle group, electricity × facility, steam facility) whose accepted records net to 0 or below has no figure and counts in no category, whatever the other lines hold (a credit never offsets another facility). Judged per line, and again after the reviewer's stored line decisions. The line stays in `calculation_lines` with its Step 1 rows, `results: null`, `status` and flag `negative_activity_total`; `needs_input` gets an item of kind `negative_activity_total` (key = the line key, with its category), so the category reads incomplete. The rest of the recalculation returns as usual (before, electricity at 0 or below raised a 500). The API still answers 409 to an edit that leaves a line at 0 or below.
- Deciding one record of Step 1 (`activity.total/<row>`) takes a negative number (never 0); the total itself still takes a number above 0.
- Only accepted values count: the unit now comes from the accepted quantity or an accepted `activity_unit`, never an unaccepted one. A value with no unit or that is not a number is still refused (`needs_input` kind `quantity`).
- Data quality finding `Q-005`: trigger `cross_year_without_allocation_support` is now `cross_year_counted_in_full`, its detail is `days_inside`, `days_total`, `share_percent`, `counted: "in_full"` (the `allocation_method` key is gone); the workpaper's Sources note and Findings labels say the same. `month_coverage` (Data Point Review's month strip) is display only: it still spreads a value over its days and clips to the reporting period, and feeds no total.
- Locked categories (BE-14) are unchanged.

## BE-11j: notes on each box of a calculation line

No route is new. Additive: comment `target_type` `calc_box` (`target_key` = the `notes_key` of the trace block, never built by the client), checked on create against the boxes the last trace read kept (cheap; after the double-submit check) (`calc_line_not_found`, `calc_box_not_found` 404; `invalid_target_key` 422; `category_locked` 409 for a locked line). `GET …/recalculation/lines/{line_key}/trace`: every block gains `notes_key` and `notes_count` (live notes on that box; one query per response; never any text). All comment creates: 200 an hour per person, then `429 too_many_comments` with `Retry-After`. Activity feed: `target_type=calc_box` filter and a sentence for it. Migration `0043_comment_calc_box` (the target-type CHECK; its downgrade refuses while any `calc_box` note exists and never deletes notes). See [comments-and-signoff.md](comments-and-signoff.md#comments).

## BE-11a: stationary combustion panel shape

No route is new or renamed. Additive, stationary lines only (nothing existing changes, nothing is rounded). `GET …/recalculation` and `GET …/recalculation/lines/{line_key}/trace`: `results.share_adjusted` (`mass_t`, `co2e_t` per gas in the order CH4, N2O, CO2, and `biogenic_co2_t`); trace results blocks `results.gas.<gas>.mass`, `results.gas.<gas>.co2e` and `results.gas_total`; `TraceBlock.display_name` (the total is named "Total mtCO₂e of <facility or vehicle> / <fuel> / <scope>"); `Column.display_unit` and `trace.result.display_unit` (`mt`, `mtCO₂e`); `TraceInput.depends_on` and `Choice.depends_on` (`method`, `ef_source`, `gwp_set`, `share`) for the Methodology purple. Category, scope and roll-up totals are unchanged (BE-11b). See [verification.md](verification.md#get-apiv1engagementsengagement_idrecalculationlinesline_keytrace). Tagged `[merging]`.

## BE-11f: emission factor sources

No route is new. Additive: `GET /api/v1/reference/recalculation` gains `ef_sources`, the emission factor sources loaded by id (`epa_ghg_hub_2025` is the default, `epa_ghg_hub_2024`, `epa_40cfr98_subpart_c`) with edition, file digest and fuel count. Nothing selects a source yet; `dataset`, `stationary_fuels` and every calculation stay on Hub 2025. See [engagement-setup.md](engagement-setup.md#get-apiv1referencerecalculation--live-on-staging).

## BE-11d: open a workbook at a cell

No route is new. Additive: `GET /documents/{document_id}/content` takes optional `sheet` and `cell` (A1), and then returns that sheet's window of rows with `focus`. Codes: `sheet_not_found` (404), `invalid_cell`, `cell_not_found`, `sheet_required`, `focus_not_supported` (422). Callers that send neither are unchanged. See [supporting-documents.md](supporting-documents.md#get-apiv1documentsdocument_idcontent).

## 2026-11-30: large workbooks read in part (RD-2)

Additive, no route is new or renamed. An `.xlsx` past the reader's caps (300,000 filled cells, 3,000,000 table cells, 20,000,000 characters of cell text) is read up to the cap instead of running the server out of memory. Its parser output (returned by `POST /api/v1/documents/{document_id}/pipeline/process`) gains `partial: true`, `read_counts` and `skipped_counts` (`{sheets, rows, cells}`; `skipped_counts` may be `null`); the run is `partial` and its `warnings` carry the existing `ai_read_in_part: Read in part: … not read because the workbook is too large to read whole.` note. Workbooks under the caps are unchanged. See [supporting-documents.md](supporting-documents.md) under `POST /api/v1/documents/{document_id}/pipeline/process`. Tagged `[merging: RD-2]`.

## RD-1: long documents are read across reader passes

No route is new or renamed. Additive: processing-run responses and document responses gain `ai_read` (`state`, `parts_done`, `parts_total`, `stop_reason`, `stop_reason_text`, `features`) when Sustentra's AI kept progress reading the document. A run waiting for its next pass is `queued` again. See [supporting-documents.md](supporting-documents.md#processing-runs).

## 2026-11-30: request notifications (BE-10, PR #412)

New request people and notifications, tagged `[merging: PR #412]`. Migration `0040_request_notifications`.

- Requests take `assignees` (team users) and `client_contacts` (Setup contact ids), at create or through `PATCH /engagements/{engagement_id}/requests/{ask_id}/people` (new). Codes: `not_a_member`, `unknown_contact`, `too_many_people`, `nothing_to_change`, `request_closed`.
- `POST /engagements/{engagement_id}/requests/{ask_id}/follow-up` (new): a team reply that notifies the tagged clients again; one per request per hour (`429 follow_up_too_soon`). Codes: `request_not_open`, `no_client_contacts`.
- `GET /engagements/{engagement_id}/requests/activity` (new): every request notification of the engagement, with the email status.
- Client portal: `GET /portal/notifications`, `POST /portal/notifications/{id}/read`, `POST /portal/notifications/read-all` (new).
- New notification kinds `request_assigned`, `request_sent`, `request_reply`, `request_follow_up`, `client_upload`, `client_done`; new `email_status` value `not_sent`. Team notification objects gain `engagement_id` and `ask_id` (additive). The notification hook BE-8 left is now live: a client reply or upload tells the team; `client_done` is supported for BE-8b.
- Sending requests, creating a request with assignees and team replies now create notifications and emails (after the commit; a failed email is `email_status: "failed"` and never fails the action).
- BE-8b's Done button now notifies the team (`client_done`: in-app title "<client name> has finished uploading for <engagement>"; the email is generic, like every email).

## 2026-11-30: client Done button (BE-8b)

One new route, `POST /api/v1/portal/engagements/{engagement_id}/done` (client role only), with the audit event `client_done` and the activity sentence "<client name> marked their uploads as done". Additive: `GET /api/v1/portal/engagements` items gain `lastDoneAt`, and each client contact's `portal` object gains `lastDoneAt`. New codes: `too_many_requests` (429), `note_too_long`, `invalid_note`, `invalid_body`. See [client-portal.md](client-portal.md). Tagged `[live on staging]`.

## 2026-11-30: client portal (BE-8, PR #399)

New [client-portal.md](client-portal.md): client contact invite, resend and revoke, the derived `portal` status on contacts, the `client` role and its central denial, and the `/api/v1/portal` routes (engagements, requests, thread, reply, file download/preview/page image, general upload). New codes: `email_is_team_user`, `client_limit_reached`, `request_withdrawn`, `too_many_uploads`, `upload_failed`. Review round 2: reply files share the 50-per-hour budget; `email_is_team_user` is checked across organizations and `email_is_client_user` guards team invites; reactivating a client counts toward the cap; macro-enabled Office files are `415`. Tagged `[merging: PR #399]`. README, requests.md and flows.md no longer call the portal `[coming]`.

## BE-14 (PR #400): emission category lock `[live on staging]`

Additive response changes; no route is new or renamed.

- Engagement settings take `enabledCategories` (list of category keys, or `null` for all). Sending all seven keys is stored as `null`. A stored list holding no known key locks everything (fails closed). GET engagement adds `enabledCategories` and `categories: [{key, label, enabled}]`. Errors: 422 `unknown_category`, `no_category_enabled`, `invalid_enabled_categories`.
- Evidence and Requests tree category nodes carry `locked`.
- Recalculation: every `calculation_lines` and `calculation_unplaced` entry carries `locked`. A locked category's lines stay in `calculation_lines` as stubs (`locked: true`, `status: "locked"`, `results: null`, `records`). `rollup.nodes` entries carry `locked`; a node made only of locked categories reads `status: "locked"` with `co2e_t: null`, a node that left one out reads `partial` with `excludes_locked`. Inventory totals list what they left out. Certificates do not apply while `contractual` is locked.
- 409 `category_locked` on calc-line decisions, placing a document into a locked line, and a single accept or edit in a locked category. A single accept whose lock check cannot be made answers 409 `category_check_failed`. Accept-all skips with reason `category_locked`.

## 2026-11-30: screen-by-screen guide

Added [screens.md](screens.md): every screen's endpoints in sidebar order, with the frontend wiring status of each call, and the 18 routes no screen uses (all 154 routes are accounted for). Docs only. PR #396 (activity log) is now tagged [live on staging] everywhere.

## 2026-11-29: first version

The first complete contract book, written from the code on `origin/staging` (head `bcbc1e30`, which includes #395) and from three open PRs checked against their branches. Docs only; no application code changed.

### Covered, live on staging

Everything the app serves under `/api/v1` at that commit (152 routes: `python scripts/list_api_routes.py`), including:

- Auth, org users, invites (with `engagement_ids`), org settings, member directory, tasks and notifications, org audit log, provider organizations and spend.
- Engagements and the Setup settings object (BE-1), engagement access and members (BE-9, #390), comments (BE-2), sign-off (BE-3, #391), accept all (BE-4), the Requests tree and categories (BE-5).
- Documents, upload (with `client_upload_id`), batches, processing runs, value review, the Evidence tree and Evidence actions, Methodology review, calculation line decisions, recalculation, trace, schedule, workpaper export and kept copies, workpaper items.
- #395 (BE-6): request threads, replies with files, derived status, tree additions. It merged while this book was being written, so it is tagged `[live on staging]`.

### Covered, merged after the first draft (#397) and still open (#396)

| PR | Area | Tag | Where |
|---|---|---|---|
| #397 (BE-7, merged, `457ec9a3`) | save or replace a reply's file into Supporting documents; arrivals banner; tree additions | `[live on staging]` | [requests.md](requests.md) |
| #396 (BE-12) | engagement activity log and CSV export; three new document audit events | `[live on staging]` | [activity-log.md](activity-log.md) |

Both were checked against their PR branches' code (`git show origin/<branch>:<path>`), not only their PR bodies. #397 branch head when written: `55d51124`; #396: `826dc4c9`. When either merges, change its tags to `[live on staging]`. Both carry migrations that need renumbering when they land; that does not change any route.

### Not covered

- **Client portal** (`feat/be8-client-portal`): still being built. A stub is in [requests.md](requests.md#client-portal--coming). Until it merges, replies are posted by the team only.
- The workpaper-items `PUT` refusing requests with `409`: see the entry at the top of this file (PR #192).

### Notes on the existing `docs/api_contract.md`

The older `docs/api_contract.md` is not replaced. Where it described a route, the code was read and the code won. Differences found: the `gas:*` Methodology fields are `required` in the code (the older text calls them optional; the optional fields are `boundary:acquisitions`, `boundary:leased_space`, `scope2:instruments`, `calculation:estimation`, `calculation:source_records`); routes are documented at their real `/api/v1/...` paths.

### Checking the book

`python scripts/list_api_routes.py --check docs/api-contracts` exits non-zero when a route in the app is not written in the book as `METHOD /path`. `python scripts/list_api_routes.py` prints the route table. Run it from the repository root with the backend's Python environment.
