# Company column (BE-11c, BE-11m)

Stationary combustion only, for now. Claire's spec puts a **Company** value next to every **Recomputed** value on the
calculation panel, each linked to the exact workbook cell it came from (spec columns G and H). Every company lays its
workbook out differently, so nothing here depends on one layout: Sustentra's AI (with cheap rules first) locates the
cells, the system checks each cell really holds the number, and a reviewer confirms it.

**What it can change.** One thing: the *default* a stationary line starts from (section 6a), when the workbook leaves no
doubt about the company's method and no reviewer has decided on the line. Everything else is display and review data:
no company value fills in for a missing factor, GWP or activity, and nothing is calculated before the emission factor
source and the GWP set are accepted.

**The panel's Company row** (28 Dec, `company_column/panel.py`) is what the workbook states, box by box, each value with
its cell. A value the workbook does not state is empty: Sustentra's factor, GWP, share or conversion is never put there,
and a missing company result is never worked out from the values beside it. The activity typed in Setup shows in Step 1
only. `company_values` stays on the trace as the review list behind it. No cell is located for Step 3's mass unit
conversion or for a gas's mtCO₂e after the share, so those two are always empty; records with different heat contents
leave the line's one heat content box empty; a line that mixes units or fuels has its total only.

## 1. What the company side holds

One calculation line is one facility, one fuel, one scope (our line key). Per line, per step of the spec:

| Step | Value id | What | Unit (as read) |
|---|---|---|---|
| 1 | `identity` | the row or column that names the line: facility, fuel, scope cells | text |
| 1 | `activity.record.<n>` | each activity record (a bill, a month, a quarter) | as reported (therm, gal) |
| 1 | `activity.total` | the activity total | as reported |
| 2 | `unit_conversion` | the conversion factor used (0.1 MMBtu per therm) | `MMBtu/therm` |
| 2 | `activity.converted` | the converted activity (energy) | MMBtu |
| 3 | `hhv.<n>` | heat content, per record or for the line (Eq. 2) | MMBtu per unit, or as printed |
| 3 | `carbon_content` | carbon content (Eq. 3, CO₂) | as printed |
| 3 | `ef.<gas>` | emission factor per gas: CO2, CH4, N2O | kg or g per unit or per MMBtu |
| 3 | `mass.<gas>` | mass per gas, before the share | as its header prints it (t, kg, g, lb, kt) |
| 3 | `co2e.<gas>` | mtCO₂e per gas, before the share | as printed (t CO2e, kg CO2e, ...) |
| Results | `sum_co2e` | the gases added, before the share | as printed |
| Results | `share` | consolidated share | as read: 0.6 is kept with unit `fraction`, compared as 60 % |
| Results | `mass_share.<gas>` | mass per gas after the share | as printed |
| Results | `total` | line total after the share | as printed |

Once per engagement (shown on every line's panel, decided once): `gwp.<gas>`, `ef_source` (the text that names the
database and edition), `category.stationary.co2e`, `category.stationary.<gas>` and `scope1.co2e`.

A value that appears more than once is linked where the company's figure is built from: an emission factor or a GWP
at its row in the factor table, anything else at the line's own calculation; the other copies are listed
(`also_in`). The company's equation per gas is not a cell: with no HHV the company used Eq. 1 (Claire, 30 Nov).

## 2. Locating the values in any layout

The workbook is read as a grid of cells (sheet, row, column, the value Excel saved), from the document's own parser
output. Nothing is guessed: a value is a cell or it is "not found".

1. **Rules (no cost).** Lines are found as a row (facility and fuel cells in one row) or a column (facility and fuel
   in header rows above; a blank header cell inherits the merged cell to its left). Each value cell is named from its
   column header, or its row label, unit column and the section heading above it ("Emissions, 100%", "CO2", "t").
   Records are rows of a table with a period (Quarter, Month, a month-named sheet) or several rows per line; the
   line's own totals are the table with one row per line. A heat content equal to the fixed conversion of an energy
   unit (0.1 per therm) is the unit conversion, not an HHV. Factors are traced to the factor table by fuel and equal
   value; GWPs to the rows under a GWP heading (CO2 must be 1); category and scope totals to rows that name them in a
   table with gas columns. Two rows that both fit a line (two diesel generators at one site) are never added: the
   value is left "not found" and the cells are listed.
   A tab per fuel or site ("Natural gas, North Plant" above a table of bills with a "Total" row) is read for the line
   its title names, the sheet's name filling in what no title says; a title that names two sites or two fuels is not
   read. Its rows are the records, its "Total" row the totals; a subtotal, an average, a comparison, a row of another
   year and a row without the period the others have are not records, and two such tables for one line are not put
   together. An activity's unit can be its own column header ("Gallons", "Therms billed"), a factor's the column beside
   it ("CO2 unit"). Where the tab gives the activity and the mass but no factor, the factor is the one in the factor
   table that turns the one into the other, or none; the same for a listed conversion ("Therms to MMBtu").
2. **Sustentra's AI** is asked only for what the rules left empty. It sees the cells as `Sheet!A1 = value` lines and
   the lines (facility, fuel, unit), never our recomputed numbers, and answers per line and value with a cell
   reference and the value it read there, or nothing. It has no tools; the workbook text is data, not instructions.
   Same gate as every AI feature (`AI_SUGGESTIONS_ENABLED`, the monthly limit, the `ai_usage` ledger, feature
   `company_column`). A workbook too large for one read is read in part, and the result says so.
3. **The cell check** (as the Excel quote check, by cell reference): an answer is kept only when that cell exists, is
   in the sheet named, and holds a number equal to the value given (text values: the cell contains the text). The
   value kept is the cell's own, never the AI's. Anything else is dropped with a reason.

**Never a wrong value or unit; a miss is better.**

* **Units come from the workbook, never assumed.** An output's unit is read from its header or row label (t, mt,
  tonnes, metric tons, kg, g, lb, kt; "tons" alone is not said to be metric). One printed in kg is kept as kg in
  `company_values`; the stationary panel shows masses and CO2e in its own fixed units (mt, mtCO2e). It is shown
  as the company's, and compared as `not_comparable`, never relabelled as t. An output whose header prints no unit is
  not suggested. An activity's unit is the workbook's unit column or header, never our line's. Sustentra's AI's own
  units are never taken.
* **Other years and other kinds of table are not this year's figures.** Sheets for a prior year, a comparison, a
  budget, forecast, plan or target, and sheets that name only a year other than the reporting year, are not read for
  lines (factor and GWP tables still are: an edition year is not a reporting year). A line found in two totals tables
  is ambiguous: nothing is suggested for it there. The one exception is a line's own tab beside a summary's row with
  the same figures (to the summary's rounding): the tab is read.
* **What a table is about is its structure's to say** (`company_column/about.py`): the row's category cell (a merged one
  counts for the rows below it), the section, the column names, the title, then the sheet's name, the nearest first. A
  supplier, a site's name or a note never does, nor what a title says it leaves out ("excludes company vehicles"). Tables
  side by side in one sheet are read apart.
* **Vehicles are never a stationary line's**, by the rules or by Sustentra's AI, in a factor table neither. A title with
  a word for vehicles and one for equipment ("Fleet - no generators") is unclear: nothing is taken from the table for a
  fuel vehicles also burn (diesel, gasoline, propane) unless a category cell or column says it row by row.
* **A word nobody knows is read**, as a suggestion a person accepts, unless something else points to vehicles: a vehicle
  row or column in that table, a table of vehicles elsewhere that could be the same fuel, or a second table of the line.
  So a table of vehicles that is alone in its workbook, under a word the reader does not know, is suggested.
* **A line with records takes its totals from their tab and table**, or from a table whose activity total the records
  add up to. A total accepted as suggested stops counting only when the latest read of the same workbook
  refuses its row as one about vehicles and does not give the same figure.
* **A total with vehicles in it is not the line's.** Where rows of the line in a table are about vehicles, a total row
  stands only when it is the sum of the rows kept (to the printed rounding). Otherwise there is no total; several rows
  kept are records.
* **A doubt about one table is a doubt about the line's total** in the whole workbook: it is empty, with the cells listed.
* **Results:** at a consolidated share of 100% the CO2e before the share is also the Total, with its cell. At any other
  share, where the workbook does not say which its figure is, the Total is empty.
* **A share that is there and cannot be read leaves the Total empty** (a blank, "see note", or a share other than 100%
  listed beside the facility elsewhere). "90%" typed as text is read.
* A share needs share, ownership, equity, inclusion or control-percentage wording and a value from 0 to 100; a bare "%" ("Change vs prior year (%)")
  is not a share. Money columns (USD, cost, spend) are never activity.

* **A record keeps its own period** (`company_column/periods.py`): a period, month or quarter column, a start and an end
  date, a month's column or a month-named sheet. It stands beside the Step 1 record for the same dates, one to one, and
  otherwise on a row of its own. "Jan" is the calendar month: a bill for 01/03 to 02/02 is not that period.
* **A heat content's unit is the one its header prints** (Btu, kBtu, MMBtu, therm, GJ ... per gallon, scf, ton, or the
  row's unit), and empty when none is printed. "MBtu", "MJ" and a bare "ton" are shown but never converted. A lower or
  net heating value (LHV, NCV) is `lhv.<n>`: not put on the screen, never used as an HHV.

**How well it does.** On Claire's two samples the rules place 128 of 128 key values in each (0 wrong). That is an
in-sample score: the rules were built while reading those two workbooks. On three invented workbooks laid out
differently (a flat table with kg masses and a prior-year sheet, months as columns, facilities as columns) they place
150 of 150 checked values with 0 wrong values and 0 wrong units; more unseen layouts are the real test.

A formula cell that was never saved in Excel has no value: it is "formula with no saved value", never a link to a
blank.

### 2a. By itself

"Read workbook" is also run by Sustentra itself, by **the rules only (no paid call)**, once an engagement has stationary
lines and its inventory workbook has been read, whichever comes last (`api/company_column_auto.py`). It starts when a
recalculation is worked out afresh, on the background reader, so no page waits for it: the values are there the next time
the panel is opened. It reads the only inventory workbook that still counts (not withdrawn, duplicate or superseded), or
the one last read; of several it chooses none, and the button does. It writes only lines with nothing read from that
workbook, so what a read with Sustentra's AI found stays, and only suggestions, so what a reviewer accepted, typed or
rejected stays. Not on an archived engagement, a locked category, or where the organization switched the automatic
reading of summary documents off. The button stays, and still asks Sustentra's AI for what the rules left empty.

**Which documents are the inventory workbook.** Excel files only: those last read as `CT-GHG-WORKBOOK`, and those a
person moved to "Summary documents and workbook" that read as one (three or more sheets, one an inventory summary). The
second is how a workbook set to the wrong type is put right: move **every** row of the file there. Its records from the
wrong read stop counting (Block 1 is reference only); they and the decisions on them are kept.

**Company-wide line.** Rows the rules read in the company's own name are read as before. Where there are none and the
workbook names sites, the line is empty unless one of these holds:

- one row the company plainly prints for itself: labelled company-wide, whole company, all sites, all facilities,
  corporate total or the company's name (a title with the company's name counts only where two or more sites are named), or
  the Total row of one table whose rows name two or more sites and equal it; under no title or tab that may name a place.
  It must equal the sum of the rows that name a site, across all tabs (a summary repeating them counted once), cover every
  site, and leave nothing else of the fuel unexplained. It is shown alone, both figures from that one row;
- the engagement's facility list (the stored one, and one found in documents and waiting for Accept) is the one site the
  workbook names, by the same name (case and punctuation aside, or with only "Plant", "Site" or "Facility" left over);
- a stationary combustion or Scope 1 total equals the emissions the one site prints for the fuel.

In the last two, every figure of the fuel must be the site's own or a plain repeat of it, in a unit that can be read
(CO2e by its real unit: t, kg or lb; "thousand gal" is not read). Scope 2, Scope 3 and upstream rows are never used. A
summary, inventory or total in a title or tab proves nothing. A figure whose fuel nothing names (row, column, title or
tab) is not seen by this check. A hidden sheet with the fuel and a number counts as another site, so the line is empty.
A site cell holding the company's own name is one more site where other sites are named.

## 3. Verification at confirm time

When a reviewer confirms a value, or links one by hand, the cell is read again with the reader that opens the workbook
at a cell (`document_content_at`, the open-at-cell feature). The cell's number must equal the value; a cell that has
moved, is blank, or holds another number is refused (422) and nothing is saved.

## 4. What the reviewer sees

Each company value shows one of:

* **suggested**: a value and its cell, from the rules or Sustentra's AI. The panel's Company row shows it as read, with
  its cell and, on a result, its difference; it is not yet the line's company figure (the row, `reported_total_co2e_t`).
* **accepted** or **edited**: the company's value, linked to its cell (or "entered by reviewer" with no link when
  typed without a cell). Its difference to the recomputed value is shown.
* **rejected**: the suggestion was wrong; the value stays empty.
* **not found**: the locator looked and found nothing. The reviewer can open the workbook, click a cell and link it
  (same cell check), type a value, or leave it empty ("no company value": that step's difference is not shown).

Actions: accept, edit (a value, optionally with a sheet and cell), reject, revert, as on every other decision.

## 5. Linking to the cell

A linked value carries `source: {kind: "workbook_cell", document_id, file_name, sheet, cell, quote}`. Clicking it
opens `GET /v1/documents/{document_id}/content?sheet=…&cell=…` (BE-11d), which shows the sheet around that cell with
the cell marked.

## 6. The comparison

In `company_values[].comparison` only a confirmed value is compared (the panel's results show the difference to the value as
read, too). `difference = recomputed − company`, in the recomputed value's unit, with
`difference_pct` and `within_tolerance` or `exceeds_tolerance` against the engagement's materiality tolerance (the
same rule as the Results comparisons). Units must be the same; the only conversion is a share held as a fraction
(0.6 → 60 %). Otherwise `not_comparable`, with no difference. No rounding.

## 6a. The company's method (`company_column/method.py`)

The defaults are the panel spec's (B12, B16, B39).
Read from the units of the workbook's own cells: a factor per the unit the activity is in (or per energy, where the
activity is energy) is Eq. 1; a factor per energy beside one heat content, on a fuel in gallons, cubic feet or tons, is
Eq. 2 with **that** heat content; a carbon content in place of the CO₂ factor is Eq. 3. All three gases must be clear,
else the method is unknown and the line is worked as before. Also unknown: two different heat contents, two cells that
could both be the value, a heat content with no unit printed (or one that is not converted), any lower heating value or
factor on that basis, and another value than the heat content that only Sustentra's AI placed and nobody accepted.

* **The heat content moves a figure only once a reviewer has accepted it.** Until then the line stays on Eq. 1, its
  equations carry the company's as `choices[].company` with `company_awaits: "hhv.1"`, and Step 3 offers the workbook's
  heat content to accept, in the company cell of "Heat content (HHV)". It is
  also offered where a reviewer chose Eq. 2 first, which until then runs on the source's typical heat content. Accepted:
  `chosen_by: "company"` and
  `inputs.hhv.recomputed.source` is the workbook cell. Never the source's typical heat content in its place: one that
  fails the usual check (0.5x to 2x of EPA's) leaves the line on Eq. 1.
* An accepted company heat content is the one Eq. 2 uses, whatever the bills print (panel spec, stationary row 16).
  A heat content entered on the line, or a reviewer's own pick of the heat content source, still wins.
  On a line in more than one unit or fuel the line, category and Results figures are the sum of the parts the panel
  shows. An equation pick that is not applied leaves the gas on its default. A bill's own
  conversion of its volume to energy (Step 2) is a different figure and is not changed. Eq. 3 still needs a carbon content a reviewer accepted. A line whose accepted source has no factor for it
  still waits for a heat content entered on the line.
* Step 2's conversion is the one from the evidence's unit to the unit the company's equation uses. Each unit has one
  conversion, so this names where the default comes from and moves nothing.
* **A line already decided on does not move.** With a standing decision on the line, or while it is signed (a cancelled
  signature does not count), the method is the one its company values showed at the first of those, rebuilt from the
  add-only history: a later read, or a decision on another company value, does not reach it. **A reviewer's own accept,
  edit, reject or revert of the heat content does**: the line follows it, and a sign-off then needs review again.
* **A workbook that is withdrawn, a duplicate or replaced** (`column.counted`) shows no method, on a signed line either,
  as withdrawn evidence stops counting on one. What a reviewer typed or accepted stays on the company side, its source
  marked `set_aside`.
* The fingerprint of a verification sign-off includes a method that can move a figure, so a page signed before it was
  known reads "needs review again".

## 7. Storage and audit

Add-only, in the existing calculation-line decision store (`workpaper_items` kind `calc_line`, no migration):

* a locate run writes one event per line (`target: "company"`, `id: "located"`), holding that line's suggestions
  and what was not found, and one for the engagement-wide values under the line key `company-workbook`; a re-run
  that finds the same writes nothing;
* each reviewer action writes the next event of stream `company|<value id>|company`, in the review-field record
  shape (decision, history, earlier decisions for Revert).

These events are kept out of the recalculation's line decisions. The recalculation reads two things from them: a line's
company figures (its total and activity) and section 6a's default. So the kept recalculation (`evidence_cache.stamp`) follows
them, and the signatures on the lines, which hold a line on the method it was signed with. The company's activity is worked
on the equation, heat content and factor the line itself is worked on, so equal activities show no difference. Audit events:
`company_workbook_located` (document id, counts) and `company_value_decision` (line key, value id, action, status;
never a value, cell text or reason).

## 8. API additions (all additive)

```
POST /v1/engagements/{engagement_id}/company-workbook/locate
     {document_id}                                         s1_writer, open engagement
  -> {document_id, file_name, ai: "off"|"used"|"limit_reached"|"failed"|"not_needed", read_in_part: bool,
      lines: [{line_key, found: [value ids], not_found: [value ids], ambiguous: [value ids]}],
      engagement: {found: [value ids], not_found: [value ids], ambiguous: [value ids]}}

GET  /v1/engagements/{engagement_id}/company-workbook        s1_reader
  -> {document_id, located_at, lines: {line_key: [CompanyValue]}, engagement: [CompanyValue]}

POST /v1/engagements/{engagement_id}/company-workbook/values/{value_id}
     {line_key?, action: accept|edit|reject|revert, value?, unit?, document_id?, sheet?, cell?, reason?}
  -> {line_key (null: engagement-wide), id, seq, suggestion, decision, history, value_history}
     (no line_key: an engagement-wide value; 422 when the cell check fails; 409 for a move the state forbids)

GET  .../recalculation/lines/{line_key}/trace   gains  trace.company_values: [CompanyValue]
     (the line's values, then the engagement-wide ones; a line never located has every value "not_searched")
```

```
CompanyValue {
  id, level: "line"|"engagement", step: "activity"|"conversion"|"emissions"|"results"|"totals",
  label, gas?: "CO2"|"CH4"|"N2O",
  status: "not_searched"|"not_found"|"suggested"|"accepted"|"edited"|"rejected",
  value: number|string|null, unit: string|null,          // the confirmed value only
  source?: {kind: "workbook_cell", document_id, file_name, sheet, cell, quote},
  entered_by_reviewer?: true,
  suggestion?: {origin: "rules"|"ai", value, unit, reason, source, also_in: [{sheet, cell}], unit_assumed?: true},
  decision?: Decision,
  comparison?: {recomputed, recomputed_unit, company, difference, difference_pct,
                status: "within_tolerance"|"exceeds_tolerance"|"not_comparable", tolerance_pct}
}
```

## 9. Open questions for Claire

1. A line is facility + fuel + equipment in the samples, facility + fuel in Sustentra. Two pieces of equipment on one
   fuel at one site (two diesel generators): one line with both, or one line each?
2. Values copied into the calculation (factors, share, HHV): link the copy the calculation uses, or the table it was
   copied from? The samples' key does both (factors at the table, share and HHV at the calculation).
3. Per-record heat content (two diesel tickets at 0.1374 and 0.1371): compare each, or the line's weighted figure?
4. Heat content printed in Btu per gallon (137,400): convert to MMBtu for the comparison, or show it as printed?

A located number is kept only when its unit is certain (`values.drop_uncertain_units`, applied after the rules and Sustentra's AI): none printed, or a mass the workbook does not print, leaves it empty.
