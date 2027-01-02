"""The engagement's workpaper as an Excel file: what was reported, what was recalculated
and how, the evidence behind it, what the reviewer decided, and the open work.

Every number comes from the same recalculation the screens show; nothing is computed
here. Sheets: Summary, Final outputs, Roll-up, Categories (the emissions roll-up, when the
recalculation has one), Data points, Warnings (the data quality checks), Method (the Methodology
review answers), Working, Sources (from each calculation line to its documents), Monthly (month by month
for each calculation line, only when the caller gives it), Evidence, Reviewed values, Requests, Findings, Notes (the
team's live notes, only when the caller gives them), Sign-offs (who signed what, only when the caller
gives them), Left out.

Links inside the workbook (they only ever point at a row that exists, else there is no link): each row of Final
outputs, Data points and Roll-up links to the first Sources row of the same category, and each Sources row links to
its document's row on the Evidence sheet. They work on protected sheets.

Text from documents, file names and people is written as text, never as a formula, and cleaned of the
characters a spreadsheet cannot hold. Every sheet is protected without a password, so nothing is changed
by accident.
"""

from __future__ import annotations

import hashlib
import io
import math
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.utils import get_column_letter

from backend.app.reference.vocabulary_loader import load_default_vocabulary_library
from backend.app.services import ef_source, line_gwp, methodology_review
from backend.app.services.calculation_lines import CATEGORY_LABEL, type_name
from backend.app.services.document_total import COUNTED_IN_TOTAL_LABEL
from backend.app.services.emissions_rollup import FINAL_OUTPUTS, NODE_BY_KEY, SOURCE_BY_KEY, counted_as_zero_by_total
from backend.app.services.reviewed_evidence import add_exact_copies, exact_copies, inherit_for_parts, set_aside_reason, superseded_ids

_HEADER_FILL = PatternFill("solid", fgColor="E8EAF4")
_LINK_FONT = Font(color="0563C1", underline="single")
_STILL_COUNTS = " It still counts in the totals."  # left off where that total is empty
_REASON_NO_SPLIT = ("Sustentra's reference data has no {set} GWP for a component of this blend, so CO₂e is not split "
                    "by gas." + _STILL_COUNTS)
_REASON_UNKNOWN_SPLIT = ("A refrigerant's gases are not known, so its split into the seven gases is open."
                         + _STILL_COUNTS)
_NO_SPLIT_REASONS = ("gas_split_no_component_gwp", "gas_split_unknown")
_STATUS = {
    "within_tolerance": "Held",
    "exceeds_tolerance": "Exception",
    "not_reported": "Could not check (reported value not entered)",
    "no_evidence": "Could not check (no reviewed evidence)",
    "not_recalculated": "Out of scope (not recalculated yet)",
    "not_in_scope": "Not in scope (set in Setup)",
    "incomplete": "Not concluded (the total is missing categories)",
    "needs_unit": "Could not check (reported unit not confirmed: t or t CO2e)",
}
# Roll-up flags a reader needs in words: why the gas rows don't add up to their total.
_ROLLUP_FLAGS = {
    "gas_split_no_component_gwp": _REASON_NO_SPLIT,
    "gas_split_unknown": _REASON_UNKNOWN_SPLIT,
    "excluded_gas": "Has a gas outside the seven, which is not counted.",
}
# The per-gas data points, in the words the screen uses for them.
_PER_GAS_NOT_COMPARED = ("Not compared: per-gas HFC, PFC and SF6 totals are not compared yet. Refrigerant emissions are "
                         "recalculated under Direct emissions from fugitive sources.")
_GATE_PREFIXES: dict[str, tuple[str, ...]] = {  # the categories each total adds (Claire's Q2 note)
    "scope1": ("stationary_combustion", "mobile_combustion", "fugitive_refrigerants"),
    "scope2_location": ("purchased_electricity_location", "purchased_steam_location", "purchased_heating_location"),
    "scope2_market": ("purchased_electricity_market", "purchased_steam_market", "purchased_heating_market"),
}
_GATE_PREFIXES["inventory_location"] = _GATE_PREFIXES["scope1"] + _GATE_PREFIXES["scope2_location"]
_GATE_PREFIXES["inventory_market"] = _GATE_PREFIXES["scope1"] + _GATE_PREFIXES["scope2_market"]


def _waits(output: Mapping[str, Any]) -> bool:
    """A final output empty because its evidence waits for a reviewer's input: it is not "no reviewed evidence"."""

    return output.get("status") == "no_evidence" and output.get("reason") == "awaiting_inputs"


def _nothing_to_accept(recalculation: Mapping[str, Any]) -> bool:
    """Methodology review has nothing left to accept: what the gate still holds waits for a reviewer's input (the
    source to choose among several accepted ones)."""

    gate = recalculation.get("methodology_gate")
    return isinstance(gate, Mapping) and gate.get("awaiting") == []


def _unread(said: Any) -> str | None:
    """The gate's sentence when it is not one that asks for an Accept: an accepted row that could not be read."""

    return said if isinstance(said, str) and said and "Awaiting Accept" not in said else None


def _unread_only(recalculation: Mapping[str, Any]) -> str | None:
    """Why the gate holds, when everything it holds for is an accepted row that could not be read."""

    gate = recalculation.get("methodology_gate")
    if not isinstance(gate, Mapping) or not gate.get("awaiting"):
        return None
    unread = gate.get("unread") or {}
    if any(c not in unread for c in gate["awaiting"]):
        return None
    return " ".join(dict.fromkeys(unread[c] for c in gate["awaiting"]))


def _comparison_outcome(item: dict[str, Any], waiting: Collection[str] = (), chooses: bool = False) -> Any:
    """A Data points outcome. A figure held for its factor or for Methodology review says that, not its status.
    ``waiting``: the keys of the final outputs that wait for an input."""

    if item.get("status") == "no_evidence" and item.get("key") in waiting:
        return _SOURCE_STATUS["awaiting_inputs"]

    reason = str(item.get("reason"))
    if reason == "methodology_not_accepted" and (said := _unread(item.get("message"))):
        return said
    if chooses and reason == "methodology_not_accepted":
        return _SOURCE_STATUS["awaiting_inputs"]
    if reason in ("factor_not_available", "methodology_not_accepted"):
        return _REASON[reason]
    if item.get("status") == "not_recalculated" and str(item.get("key")).endswith(("_hfcs", "_pfcs", "_sf6", "_nf3")):
        return _PER_GAS_NOT_COMPARED
    return _STATUS.get(str(item.get("status")), item.get("status"))


def _source_status(category: dict[str, Any], chooses: bool = False) -> Any:
    if category.get("status") == "awaiting_methodology" and category.get("reason") == "factor_not_available":
        return "Not available"
    if category.get("status") == "awaiting_methodology" and (said := _unread(category.get("message"))):
        return said
    if chooses and category.get("status") == "awaiting_methodology":
        return _SOURCE_STATUS["awaiting_inputs"]
    return _SOURCE_STATUS.get(str(category.get("status")), category.get("status"))


def _working_input(name: str, item: dict[str, Any]) -> str:
    """One input of a Working sheet step. A figure that is not there says so: never "None" or "nan"."""

    value = item.get("value")
    if value is None or value != value:
        return f"{name} = not available"
    return f"{name} = {value} {item.get('unit') or ''}".strip()


def _category_words(key: str) -> str:
    words = key.replace("_location_based", " (location-based)").replace("_market_based", " (market-based)")
    return words.replace("_", " ").capitalize()


_REASON = {
    "lower_bound": "Already above the reported value, and the missing categories can only add",
    "reported_zero": "Reported as 0",
    "partial_total": "Missing categories could still change the result",
    "gas_split_no_component_gwp": _REASON_NO_SPLIT,
    "gas_split_unknown": _REASON_UNKNOWN_SPLIT,
    "unit_unconfirmed": "Set whether the company reported tonnes of gas or t CO2e",
    "not_built": "Category not built yet",
    "no_evidence": "No reviewed evidence",
    "methodology_not_accepted": "Awaiting Accept on Methodology review (GWP set or emission factor source)",
    "awaiting_inputs": "Evidence waiting on reviewer inputs",
    "set_out_of_scope": "Set out of scope in Setup",
    "factor_not_available": "Not available (a factor is missing)",
}
_MISSING = {
    "not_built": "not built yet",
    "no_evidence": "no evidence",
    "awaiting_inputs": "waiting on inputs",
    "inputs_open": "questions open",
    "vehicle_groups_missing": "no vehicle groups for CH4/N2O",
    "vehicle_data_missing": "CH4 and N2O are not calculated for some records",
    "gas_split_unknown": "blend's gas split unknown",
    "factor_not_available": "factor not available",
}
_SOURCE_STATUS = {
    "calculated": "Calculated",
    "partial": "Calculated, questions open",
    "awaiting_inputs": "Waiting on inputs",
    "confirmed_absent": "Confirmed absent (0)",
    "no_evidence": "No evidence",
    "not_built": "Not built yet",
    "awaiting_methodology": "Awaiting Accept on Methodology review",
}
_NODE_STATUS = {"complete": "Complete", "partial": "Partial", "not_available": "Not available"}
_LEFT_OUT = {
    "outside_reporting_period": "Outside the reporting period",
    "withdrawn": "Withdrawn by the reviewer",
    "duplicate": "Marked as a duplicate",
    "superseded": "Superseded by a newer document",
    "not_on_a_calculation_line": "Not on a calculation line",
    "montreal_protocol_gas": "A CFC or HCFC (Montreal Protocol gas), reported outside Scope 1",
    "outside_seven_gases": "Not one of the seven gases, not counted in Scope 1",
}


MAX_CELL_CHARS = 32_767  # Excel's limit for the text in one cell
_CUT_NOTE = " … (cut: too long for one Excel cell)"
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")

_TONNES = "#,##0.000"
_TINY = "0.00E+00"  # a mass below half a kilogram shown as 3 decimals would read 0.000
_PERCENT = '0.0"%"'  # a number already in percent (3.4 reads 3.4%)
_FRACTION = "0.0%"  # a share stored as a fraction (0.5 reads 50.0%)
_TONNE_UNIT = re.compile(r"^(t|tonnes?|metric tons?)( |$)", re.IGNORECASE)

# A format for one number: given the value and the row it is in, its number format (None: leave as is).
Format = Callable[[Any, list[Any]], str | None]


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _tonnes(value: Any, _row: list[Any] | None = None) -> str:
    """Tonnes to 3 decimals with thousands separators; a non-zero amount too small for that shows as 0.00E+00
    so it never reads as 0.000. Only the display changes: the cell keeps the full value."""

    if _is_number(value) and value != 0 and abs(value) < 0.0005:
        return _TINY
    return _TONNES


def _tonnes_if_unit(unit_column: int) -> Format:
    """Tonnes format when the row's unit (at ``unit_column``) is a tonne unit, else the cell is left as it is."""

    return lambda value, row: _tonnes(value) if _TONNE_UNIT.match(str(row[unit_column] or "").strip()) else None


def _percent(_value: Any, _row: list[Any]) -> str:
    return _PERCENT


def _always_tonnes(value: Any, _row: list[Any]) -> str:
    return _tonnes(value)


def _sheet(book: Workbook, title: str, header: list[str], rows: list[list[Any]], widths: list[int], *,
           note: str | None = None, formats: Mapping[str, Format] | None = None,
           links: Mapping[str, list[str | None]] | None = None) -> None:
    """One sheet: an optional note line, the header, then the rows. ``formats`` gives number formats by column name.
    ``links`` gives, by column name, one target per row (``'Sheet'!A5``, or None for no link): that cell then links
    inside the workbook to the target."""

    sheet = book.create_sheet(title)
    if note:
        sheet.append([_cell(note)])
        sheet["A1"].font = Font(italic=True)
    sheet.append(list(header))
    first = 3 if note else 2
    for cell in sheet[first - 1]:
        cell.font = Font(bold=True)
        cell.fill = _HEADER_FILL
    by_column = {index: formats[name] for index, name in enumerate(header) if formats and name in formats}
    for row in rows:
        clean = [_cell(v) for v in row]
        sheet.append(clean)
        for cell in sheet[sheet.max_row]:
            _pin_as_text(cell)
            rule = by_column.get(cell.column - 1)
            if rule is not None and _is_number(cell.value):
                cell.number_format = rule(cell.value, clean) or cell.number_format
    for name, targets in (links or {}).items():
        column = header.index(name) + 1
        for offset, target in enumerate(targets[:len(rows)]):
            if target is not None:
                cell = sheet.cell(row=first + offset, column=column)
                if cell.value not in (None, ""):  # a link on an empty cell would show nothing to click
                    cell.hyperlink = Hyperlink(ref=cell.coordinate, location=target)
                    cell.font = _LINK_FONT
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row_cells in sheet.iter_rows(min_row=first):
        for cell in row_cells:
            cell.alignment = Alignment(vertical="top", wrap_text=isinstance(cell.value, str) and len(cell.value) > 40)
    sheet.freeze_panes = f"A{first}"


def _cell(value: Any) -> Any:
    """A value fit for a cell: numbers as they are, anything else as text without the characters a spreadsheet
    refuses (control characters) and cut to Excel's cell limit. (Text that starts like a formula is pinned as text
    by ``_pin_as_text`` as the cell is written.)"""

    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return None if isinstance(value, float) and not math.isfinite(value) else value
    text = ILLEGAL_CHARACTERS_RE.sub("", str(value) if not isinstance(value, str) else value)
    if len(text) > MAX_CELL_CHARS:
        text = text[:MAX_CELL_CHARS - len(_CUT_NOTE)] + _CUT_NOTE
    return text


def _pin_as_text(cell: Any) -> None:
    """Text from a document, a file name or a person can start with = + - @ or a tab or carriage return, which a
    spreadsheet would run as a formula. Such a cell is kept as text (and marked so Excel shows it as typed)."""

    if isinstance(cell.value, str) and cell.value.startswith(_FORMULA_STARTS):
        cell.data_type = "s"
        cell.quotePrefix = True


@lru_cache(maxsize=1)
def _vocabulary_names() -> dict[str, str]:
    try:
        return {t.canonical_type_id: t.canonical_name for t in load_default_vocabulary_library().canonical_types}
    except Exception:  # noqa: BLE001 - a workpaper is never refused for a missing name list
        return {}


def _type_label(type_id: Any) -> str:
    """A document type as a person reads it: the name the API shows (``type_name``), else the Vocabulary Library's,
    else "Other document type", never the id. No type: "Not identified"."""

    if not type_id:
        return "Not identified"
    key = str(type_id)
    named = type_name(key)
    if named and named != key:
        return named
    return _vocabulary_names().get(key) or "Other document type"


_PLAIN_NUMBER = re.compile(r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")


def _edited_number(reviewed: Any, extracted: Any) -> Any:
    """A reviewer's edited value of a numeric field as a number. Edits arrive as text ("49470"), which a spreadsheet
    cannot add up. Only text that is exactly a plain decimal number is converted (no sign other than a minus, no
    thousands separator, no leading zeros, no exponent) and only when it is exactly what the number reads back as
    (at most 15 significant digits, so nothing is rounded); an integer stays an integer. Text for a field that
    reads as text (an account number, a name, a date), and anything else, stays text."""

    if not isinstance(reviewed, str) or isinstance(extracted, bool) or not isinstance(extracted, (int, float)):
        return reviewed
    text = reviewed.strip()
    if not _PLAIN_NUMBER.match(text):
        return reviewed
    if "." not in text:
        return int(text) if len(text.lstrip("-")) <= 15 else reviewed
    digits = text.lstrip("-").replace(".", "").lstrip("0")
    value = float(text)
    return value if len(digits) <= 15 and math.isfinite(value) and Decimal(repr(value)) == Decimal(text) else reviewed


def _when(value: Any) -> str:
    return str(value or "")[:19].replace("T", " ")


def _when_utc(value: Any) -> str | None:
    """A moment in UTC with the zone written: "2026-12-02 10:00:00 UTC". A time with no zone is taken as UTC. Anything
    that is not a time is given as it was (cut as ``_when`` does), never guessed."""

    moment: datetime | None = value if isinstance(value, datetime) else None
    if moment is None and isinstance(value, str) and value.strip():
        try:
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return _when(value)
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S") + " UTC"


_MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_ISO_DAY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def _day(value: Any) -> str:
    """One date as a person reads it, "Oct 8, 2026" (en-US); anything else as it was given."""
    if isinstance(value, date):
        return f"{_MONTH_ABBR[value.month - 1]} {value.day}, {value.year}"
    text = str(value)
    match = _ISO_DAY.match(text)
    if not match:
        return text
    year, month, day = (int(part) for part in match.groups())
    if not 1 <= month <= 12 or not 1 <= day <= 31:
        return text
    return f"{_MONTH_ABBR[month - 1]} {day}, {year}"


def format_reporting_period(start: Any, end: Any) -> str:
    """The reporting period in the words the Output screen uses (frontend formatReportingPeriod),
    so the screen and its download agree: "Oct 8, 2026 – Dec 31, 2026", or the missing date
    named in its place while the engagement is still being set up."""

    if start and end:
        return f"{_day(start)} – {_day(end)}"
    if start:
        return f"{_day(start)} – end date not set"
    if end:
        return f"start date not set – {_day(end)}"
    return "Reporting period not set"


def _missing(items: list[dict[str, Any]] | None, labels: dict[str, str]) -> str:
    return "; ".join(f"{labels.get(m.get('source', ''), m.get('source'))}: "
                     f"{_MISSING.get(str(m.get('reason')), m.get('reason'))}" for m in items or [])


def _rollup_sheets(book: Workbook, rollup: dict[str, Any], to_sources: Callable[[Any], str | None],
                   chooses: bool = False, unread: str | None = None) -> None:
    """Final outputs, the Steps 1a/1b/2 nodes, and each category's state. ``to_sources`` gives the link target of a
    final output's or node's key."""

    categories = rollup.get("categories") or {}
    labels = {key: str(c.get("label") or key) for key, c in categories.items()}
    gwp_set = str(rollup.get("gwp_set"))
    scope1 = (rollup.get("nodes") or {}).get("scope1_total")
    scope1_empty = scope1 is not None and scope1.get("co2e_t") is None

    def words(text: str) -> str:
        text = text.replace("{set}", gwp_set)
        return text.replace(_STILL_COUNTS, "") if scope1_empty else text

    def outcome(o: dict[str, Any]) -> Any:
        if o.get("status") == "incomplete" and o.get("reason") in _NO_SPLIT_REASONS:
            return "Not concluded (no split by gas)"  # nothing is missing from the total
        if _waits(o):
            return _SOURCE_STATUS["awaiting_inputs"]
        return _STATUS.get(str(o.get("status")), o.get("status"))

    def why(o: dict[str, Any]) -> Any:
        if o.get("reason") == "methodology_not_accepted" and unread:
            return unread
        if chooses and o.get("reason") == "methodology_not_accepted":
            return _REASON["awaiting_inputs"]
        text = _REASON.get(str(o.get("reason")), o.get("reason"))
        return words(text) if isinstance(text, str) else text

    def flag_words(flags: list[str] | None) -> str:
        return ", ".join(words(_ROLLUP_FLAGS.get(f, f)) for f in flags or [])

    _sheet(
        book, "Final outputs",
        ["Workbook row", "Data point", "Requirement", "Unit", "Reported", "Recalculated", "Difference",
         "Difference %", "Within threshold", "Outcome", "Why", "Completeness", "Missing", "Counted as 0"],
        [[o.get("workbook_row"), o.get("label"), o.get("requirement"), o.get("unit"), o.get("reported"),
          o.get("recalculated"), o.get("difference"), o.get("difference_pct"),
          {True: "yes", False: "no"}.get(o.get("within_threshold"), ""),
          outcome(o), why(o),
          _NODE_STATUS.get(str(o.get("completeness")), o.get("completeness")), _missing(o.get("missing"), labels),
          _missing(o.get("counted_as_zero"), labels)]
         for o in rollup.get("final_outputs") or []],
        [12, 52, 12, 10, 14, 14, 14, 13, 10, 40, 44, 14, 60, 60],
        formats={"Reported": _tonnes_if_unit(3), "Recalculated": _tonnes_if_unit(3), "Difference": _tonnes_if_unit(3),
                 "Difference %": _percent},
        links={"Data point": [to_sources(o.get("key")) for o in rollup.get("final_outputs") or []]},
    )
    nodes = rollup.get("nodes") or {}
    steps = {step.get("key"): step.get("label") for step in rollup.get("steps") or []}
    order = [key for step in rollup.get("steps") or [] for key in step.get("node_keys") or []]
    _sheet(
        book, "Roll-up",
        ["Step", "Line", "t CO2e", "t of gas", "Status", "Adds up", "Missing", "Notes", "Counted as 0"],
        [[steps.get(nodes[key].get("step"), nodes[key].get("step")), nodes[key].get("label"), nodes[key].get("co2e_t"),
          nodes[key].get("mass_t"), _NODE_STATUS.get(str(nodes[key].get("status")), nodes[key].get("status")),
          nodes[key].get("formula"), _missing(nodes[key].get("missing"), labels), flag_words(nodes[key].get("flags")),
          _missing(nodes[key].get("counted_as_zero"), labels)]
         for key in order if key in nodes],
        [40, 52, 14, 12, 14, 52, 60, 40, 60],
        formats={"t CO2e": _always_tonnes, "t of gas": _always_tonnes},
        links={"Line": [to_sources(key) for key in order if key in nodes]},
    )
    _sheet(
        book, "Categories",
        ["Category", "Scope", "Workbook row", "Status", "Open questions", "Reviewer's reason it is absent", "Notes"],
        [[c.get("label"), c.get("scope"), c.get("workbook_row"), _source_status(c, chooses),
          c.get("open_items"), c.get("absent_reason"), flag_words(c.get("flags"))]
         for c in categories.values()],
        [48, 10, 12, 26, 14, 44, 40],
    )

_CHECK_NAMES = {
    "missing_month": "Missing month",
    "incomplete_year": "Part of the period not covered",
    "duplicate_counting_risk": "Possible double counting",
    "duplicate_period_amount_with_different_invoice_id": "Same dates and amounts on different accounts",
    "same_document_reuploaded_with_different_file_name": "Same document uploaded twice",
    "duplicate_statement_in_same_file": "Statement printed twice in one file",
    "revised_bill_replaces_earlier": "Revised bill",
    "overlap_same_source_different_document_id": "Overlapping bills",
    "overlapping_period": "Overlapping bills",
    "cross_year_counted_in_full": "Bill runs across the reporting period (counted in full)",
    "outside_period": "Bill is outside the reporting period (counted)",
    "outside_period_counted": "Bill is outside the reporting period (counted)",  # the id before 4 Dec 2026
    "date_missing": "No accepted service period on the bill",
}
# The same checks on a record the totals do not count: the name must not say it is counted.
_NOT_COUNTED_NAMES = {
    "outside_period": "Bill is outside the reporting period",
    "outside_period_counted": "Bill is outside the reporting period",
    "cross_year_counted_in_full": "Bill runs across the reporting period",
}
_NOT_COUNTED_SUFFIX = {
    "not_accepted": "not accepted, not counted", "not_counted": "accepted, not counted",
    "rejected": "rejected, not counted", "needs_evidence": "needs more evidence, not counted",
}
_SEVERITY = {"warning": "Warning", "review": "Needs review", "info": "For information"}


def _range(text: Any) -> str:
    start, _, end = str(text).partition(" to ")
    return f"{_day(start)} – {_day(end)}" if end else _day(start)


def _finding_dates(detail: Any) -> str:
    if not isinstance(detail, Mapping):
        return ""
    if detail.get("overlap_start") and detail.get("overlap_end"):
        return f"{_day(detail['overlap_start'])} – {_day(detail['overlap_end'])}"
    for key in ("gaps", "missing_months"):
        found = detail.get(key)
        if isinstance(found, list) and found:
            return "; ".join(_range(g) for g in found)
    return ""


def _warning_rows(recalculation: Mapping[str, Any]) -> list[list[Any]]:
    """One row per data quality finding, in the words the API already gives. No findings: one row saying so."""

    rows: list[list[Any]] = []
    for finding in recalculation.get("quality_checks") or []:
        if not isinstance(finding, Mapping) or not finding.get("message"):
            continue
        trigger = str(finding.get("trigger") or "")
        records = finding.get("records")
        detail = finding.get("detail")
        state = detail.get("counted") if isinstance(detail, Mapping) else None
        name = None
        if isinstance(detail, Mapping) and detail.get("dated") and trigger in ("outside_period", "outside_period_counted"):
            name = "Record is outside the reporting period" + (
                f" ({_NOT_COUNTED_SUFFIX[state]})" if state in _NOT_COUNTED_SUFFIX else " (counted)")
        elif state in _NOT_COUNTED_SUFFIX and trigger in _NOT_COUNTED_NAMES:
            name = f"{_NOT_COUNTED_NAMES[trigger]} ({_NOT_COUNTED_SUFFIX[state]})"
        rows.append([
            name or _CHECK_NAMES.get(trigger) or trigger.replace("_", " ").capitalize() or "Check",
            _SEVERITY.get(str(finding.get("severity")), ""), finding.get("message"), finding.get("facility"),
            "; ".join(str(r) for r in records) if isinstance(records, list) else None,
            _finding_dates(finding.get("detail")) or None,
        ])
    return rows or [[None, None, "No warnings were found.", None, None, None]]


def _entity_answer(value: Mapping[str, Any]) -> str:
    value = methodology_review.upgrade_entity_value(dict(value))  # an entity saved before "Included" had its own key
    parts = [str(value["name"])]
    if value.get("facilities"):
        parts.append("Facilities: " + ", ".join(str(f) for f in value["facilities"]))
    for key, label in (("equity_share_pct", "Equity share"), ("financial_control", "Financial control")):
        if value.get(key) is not None:
            parts.append(f"{label}: {value[key]}%")
    for key, label in (("included", "Included"), ("control_quoted", "Operational control (as quoted)")):
        if value.get(key) is not None:
            parts.append(f"{label}: {value[key]}")
    return "; ".join(parts)


def _method_answer(field: Mapping[str, Any], value: Any) -> str:
    """A methodology answer in words. Raises when the value is not the shape its field takes (the row is skipped)."""

    kind = field["kind"]
    value = methodology_review.upgrade_value(str(field["field_id"]), value)  # saved before the options or shape changed
    if kind == "year":
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(kind)
        return str(value)
    if kind == "text" and field.get("link"):  # process-specific calculations: the text, then its weblink when set
        if not isinstance(value, Mapping) or not isinstance(value.get("text"), str):
            raise TypeError(kind)
        url = value.get("url")
        return f"{value['text']} ({url})" if isinstance(url, str) and url else value["text"]
    if kind in ("text", "enum"):
        if not isinstance(value, str):
            raise TypeError(kind)
        return value
    if kind == "date_range":
        text = f"{_day(value['start'])} – {_day(value['end'])}"
        return f"{text} ({value['basis']})" if value.get("basis") else text
    if kind == "multiselect":
        return "; ".join(f"{e['option']} ({e['wording']})" if e.get("wording") else str(e["option"]) for e in value)
    if kind == "entry_list":
        return "; ".join(f"{e['source_type']}: {e['method']}" for e in value)
    if kind == "gwp":
        text = f"{methodology_review.GWP_SET_LABELS.get(value['set'], value['set'])}, {value['horizon']}"
        return text + (f"; applies to: {value['applies_to']}" if value.get("applies_to") else "")
    if kind == "factor":
        return str(value["database"])  # an older row's edition is ignored (the Year column is dropped)
    if kind == "entity":
        return _entity_answer(value)
    raise TypeError(kind)


_SUGGESTED_BY = {"ai": "Sustentra's AI", "rules": "Sustentra's rules"}


def _where_read(suggestion: Mapping[str, Any]) -> tuple[str | None, str | None, Any]:
    """The quote, the file and the page a suggestion was read from (one value, or the entries of a list)."""

    evidence = [e for e in suggestion.get("evidence") or [] if isinstance(e, Mapping)]
    quote = suggestion.get("quote") if isinstance(suggestion.get("quote"), str) else None
    if not quote and evidence:
        quote = "\n".join(f"{e['label']}: {e['quote']}" if e.get("label") else str(e["quote"])
                          for e in evidence if e.get("quote"))
    files = [suggestion.get("file_name"), *(e.get("file_name") for e in evidence)]
    document = "; ".join(dict.fromkeys(str(f) for f in files if f)) or None
    references = [suggestion.get("source_reference"), *(e.get("source_reference") for e in evidence)]
    pages = [r["page_number"] for r in references
             if isinstance(r, Mapping) and isinstance(r.get("page_number"), int) and not isinstance(r["page_number"], bool)]
    unique = list(dict.fromkeys(pages))
    page: Any = unique[0] if len(unique) == 1 else ", ".join(str(p) for p in unique) or None
    return quote or None, document, page


def _method_row(item: Mapping[str, Any]) -> tuple[int, list[Any]] | None:
    field_id = str(item.get("item_key") or "")
    record = item.get("payload")
    if field_id == methodology_review.META_KEY or not isinstance(record, Mapping) or record.get("removed"):
        return None
    field = methodology_review.catalog_field(field_id) or methodology_review.row_field(field_id)
    if field is None or methodology_review.is_hidden_waiting(field_id, record):
        return None
    decision = record.get("decision") if isinstance(record.get("decision"), Mapping) else None
    suggestion = record.get("suggestion") if isinstance(record.get("suggestion"), Mapping) else None
    status = str((decision or {}).get("status") or methodology_review.PENDING)
    if status not in methodology_review.STATUSES:
        return None
    if status == methodology_review.ACCEPTED:
        answer: str | None = _method_answer(field, (decision or {}).get("value"))
    elif status == methodology_review.EDITED:  # waits for Accept: shown as such, never as the value in force
        answer = "Edited, waiting to be accepted: " + _method_answer(field, (decision or {}).get("value"))
    elif status == methodology_review.REJECTED:
        answer = None  # a rejected answer has no value
    elif suggestion is not None and suggestion.get("value") is not None:
        who = _SUGGESTED_BY.get(str(suggestion.get("origin")))
        answer = (f"Suggested by {who}, not decided: " if who else "Suggested, not decided: ") + _method_answer(
            field, suggestion["value"])
    else:
        answer = "No answer yet"
    quote, document, page = _where_read(suggestion) if suggestion is not None else (None, None, None)
    by: Any = (decision or {}).get("by") if status != methodology_review.PENDING else None
    name = (by.get("name") or by.get("login")) if isinstance(by, Mapping) else by
    at = _when((decision or {}).get("at")) if status != methodology_review.PENDING else None
    order = {f["field_id"]: i for i, f in enumerate(methodology_review.CATALOG)}
    group_order = {key: i for i, (key, _label) in enumerate(methodology_review.GROUPS)}
    rank = group_order.get(field["group"], len(group_order)) * 100_000 + order.get(field_id, 50_000)
    reason = (decision or {}).get("reason")
    shown_status = "Accepted (edited)" if status == methodology_review.ACCEPTED and (decision or {}).get("edited") is True \
        else status.capitalize()  # a re-accepted edit keeps its marker in the workpaper
    return rank, [field["group_label"], field["label"], answer, shown_status,
                  reason if isinstance(reason, str) and reason.strip() else None, quote, document, page,
                  name or None, at or None]


def _method_rows(items: list[dict[str, Any]]) -> list[list[Any]]:
    """The Methodology review answers, in the page's order. Removed rows, the page's own state row and anything
    that is not a record of a known field are left out: an unexpected payload never fails the download."""

    rows: list[tuple[int, int, list[Any]]] = []
    for position, item in enumerate(items):
        if not isinstance(item, Mapping) or item.get("kind") != methodology_review.KIND:
            continue
        try:
            built = _method_row(item)
        except (KeyError, TypeError, AttributeError, ValueError):
            continue
        if built is not None:
            rows.append((built[0], position, built[1]))  # rows added by the reviewer keep their saved order
    return [row for _rank, _position, row in sorted(rows, key=lambda r: (r[0], r[1]))]


_NO_FILE = "File name not recorded"
_NOT_ON_A_LINE = "Not on a line"
_RECORD_NUMBER = re.compile(r"^(?P<file>.*?)(?: \(record (?P<n>\d+)\))?$", re.DOTALL)
# The category result a calculation line's records are also counted in (its details list the same documents).
_LINE_FAMILY = {"stationary": "stationary_combustion", "biogenic": "stationary_combustion",
                "mobile": "mobile_combustion", "purchased_energy": "purchased_electricity_location_based",
                "fugitive": "fugitive_refrigerants", "steam": "purchased_steam_location_based"}
_DETAIL_NAMES = {"stationary_combustion": CATEGORY_LABEL["stationary"], "mobile_combustion": CATEGORY_LABEL["mobile"],
                 "fugitive_refrigerants": CATEGORY_LABEL["fugitive"],
                 "purchased_electricity_location_based": CATEGORY_LABEL["purchased_energy"]}


def _plain(name: Any) -> str:
    return str(name or "").replace("_", " ").strip().capitalize()


def _split_record(label: Any) -> tuple[str | None, str | None]:
    """A record label ("bill.pdf (record 3)") as its file name and "Record 3" (None when it has no number)."""

    match = _RECORD_NUMBER.match(str(label or ""))
    if not match or not match.group("file"):
        return None, None
    return match.group("file"), f"Record {match.group('n')}" if match.group("n") else None


def _amount(value: Any) -> tuple[Any, ...]:
    return (round(value, 9) if _is_number(value) else value,)


def _detail_entries(recalculation: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every document each category counted (its details, by fuel or facility), in order. The market-based
    electricity and thermal results are left out: they are built from the same bills as the location-based ones."""

    found: list[dict[str, Any]] = []
    for key, category in (recalculation.get("categories") or {}).items():
        inputs = ((category or {}).get("details") or {}).get("inputs") if isinstance(category, Mapping) else None
        if not isinstance(inputs, list) or str(key).endswith("_market_based"):
            continue
        name = _DETAIL_NAMES.get(str(key)) or _plain(str(key).removesuffix("_location_based"))
        for entry in inputs:
            documents = entry.get("documents") if isinstance(entry, Mapping) else None
            for doc in documents if isinstance(documents, list) else []:
                if isinstance(doc, Mapping):
                    line = str(entry.get("fuel") or "")
                    if doc.get("service_type"):
                        line = f"{line} ({doc['service_type']})" if line else str(doc["service_type"])
                    found.append({"key": str(key), "category": name, "line": line or None, "doc": doc, "used": False})
    return found


def _page_lookup(register: Mapping[str, Any]) -> dict[tuple[str, str], Any]:
    """The page of a reviewed value by its document and its own value id, only where exactly one page is on record
    (a value the register read twice with different pages, or with none, is not given)."""

    pages: dict[tuple[str, str], set[Any]] = {}
    for value in register.get("values") or []:
        if isinstance(value, Mapping) and value.get("document_id") and value.get("candidate_id"):
            pages.setdefault((str(value["document_id"]), str(value["candidate_id"])), set()).add(value.get("page"))
    return {key: next(iter(found)) for key, found in pages.items() if len(found) == 1 and None not in found}


def _value_rows(register: Mapping[str, Any]) -> list[list[Any]]:
    """The "Reviewed values" sheet. A figure the document prints in another unit than it is stored in is shown as
    printed, as the record shows it (PRO-161); a reviewer's own figure in its own unit stays as typed."""

    rows: list[list[Any]] = []
    for v in register.get("values") or []:
        read, decided = v.get("printed"), v.get("printed_reviewed")
        reviewed = v.get("reviewed_value")
        if v.get("decision") == "edited":
            reviewed = _edited_number(reviewed, v.get("extracted"))
        rows.append([v.get("file_name"), v.get("record_index"), v.get("field"),
                     read["number"] if read else v.get("extracted"), read["unit"] if read else v.get("unit"),
                     v.get("decision"), decided["number"] if decided else reviewed,
                     decided["unit"] if decided else v.get("reviewed_unit"), v.get("reviewer"),
                     _when(v.get("reviewed_at")), v.get("page"), v.get("snippet")])
    return rows


def _as_printed(row: Mapping[str, Any], counted: Any) -> tuple[Any, Any, Any]:
    """A line record's quantity, unit and amount counted in the unit its document prints, else as stored."""

    printed, quantity = row.get("printed"), row.get("quantity")
    if not isinstance(printed, Mapping) or not isinstance(quantity, (int, float)):
        return quantity, row.get("unit"), counted
    if isinstance(counted, (int, float)) and quantity:
        counted = printed["quantity"] if counted == quantity else round(counted * printed["quantity"] / quantity, 6)
    return printed["quantity"], printed["unit"] or row.get("unit"), counted


def _source_rows(recalculation: Mapping[str, Any], register: Mapping[str, Any]) -> list[list[Any]]:
    return [entry[0] for entry in _source_entries(recalculation, register)]


def _source_entries(recalculation: Mapping[str, Any], register: Mapping[str, Any]
                    ) -> list[tuple[list[Any], str | None, str | None]]:
    """From each calculation line to its documents, and from each category to the documents it counted.

    The line rows come from the calculation lines (and the records counted but on no line). Each one uses up the
    document the category lists for it, which also gives its record number. Whatever a category counted that no
    line row accounts for (categories without calculation lines, such as refrigerants and purchased steam) is listed
    after them, so every counted document appears once. Nothing is recomputed."""

    entries = _detail_entries(recalculation)
    pool: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for entry in entries:
        doc = entry["doc"]
        pool.setdefault((entry["key"], doc.get("document_id"), *_amount(doc.get("quantity")), doc.get("unit")),
                        []).append(entry)
    pages = _page_lookup(register)
    lines = [ln for ln in recalculation.get("calculation_lines") or [] if isinstance(ln, Mapping)]
    unplaced = [ln for ln in recalculation.get("calculation_unplaced") or [] if isinstance(ln, Mapping)]
    families: set[str] = set()
    rows: list[tuple[list[Any], str | None, str | None]] = []  # (row, the category result it feeds, its document)
    for line in [*lines, *unplaced]:
        counts_toward = _LINE_FAMILY.get(str(line.get("counts_toward"))) or _LINE_FAMILY.get(str(line.get("category")))
        if counts_toward:
            families.add(counts_toward)
        category = CATEGORY_LABEL.get(str(line.get("category"))) or CATEGORY_LABEL.get(str(line.get("counts_toward"))
                                                                                       ) or _plain(line.get("category"))
        level2, label = line.get("level2"), line.get("label")
        name = _NOT_ON_A_LINE if line.get("key") is None and line in unplaced else (
            f"{level2}, {label}" if level2 and label and level2 != label else str(level2 or label or ""))
        step1 = line.get("step1")
        smb = line.get("smb") if isinstance(line.get("smb"), Mapping) else None
        # a refrigerant line still waiting for a GWP counts nothing: its records show their quantity, marked so
        waiting = (f"not counted: {smb.get('awaiting') or 'a GWP'} awaiting review" if smb is not None
                   and smb.get("gwp") is None and not smb.get("decided_gwp") and not smb.get("mixed") else None)
        steam = line.get("steam") if isinstance(line.get("steam"), Mapping) else None
        # steam billed by weight with no enthalpy yet counts nothing: its bills show their quantity, marked so
        steam_waiting = f"not counted: {steam['awaiting']} awaiting review" if steam and steam.get("awaiting") else None
        # a line with no figure (accepted records net to 0 or less, or its factor source has no factor) counts nothing
        no_figure = (f"not counted: {_NO_FIGURE_WHY[str(line.get('status'))]}"
                     if line.get("results") is None and str(line.get("status")) in _NO_FIGURE_WHY else None)
        for row in (step1.get("rows") if isinstance(step1, Mapping) else None) or []:
            if not isinstance(row, Mapping):
                continue
            counted = row.get("counted_quantity", row.get("quantity"))
            matches = pool.get((counts_toward, row.get("document_id"), *_amount(counted), row.get("unit")), [])
            free = next((m for m in matches if not m["used"]), None)
            if free is not None:
                free["used"] = True
            labels = {str(m["doc"].get("record")) for m in matches}
            file_name, record = _split_record(next(iter(labels)) if len(labels) == 1 else None)
            quantity, unit, amount = _as_printed(row, counted)
            rows.append(([category, name or None, row.get("file_name") or file_name or _NO_FILE, record,
                          quantity, unit,
                          0 if row.get("outside_boundary") else
                          no_figure or waiting or (steam_waiting if row.get("kind") == "mass" else None) or amount,
                          pages.get((str(row.get("document_id")), str(row.get("candidate_id"))))],
                         counts_toward, str(row["document_id"]) if row.get("document_id") else None))
    for entry in entries:
        if entry["used"]:
            continue
        doc = entry["doc"]
        file_name, record = _split_record(doc.get("record"))
        rows.append(([entry["category"], _NOT_ON_A_LINE if entry["key"] in families else entry["line"],
                      file_name or _NO_FILE, record, None, doc.get("unit"),
                      doc.get("quantity"), None],
                     entry["key"], str(doc["document_id"]) if doc.get("document_id") else None))
    return rows


def _document_counts(recalculation: Mapping[str, Any], register: Mapping[str, Any],
                     items: list[dict[str, Any]]) -> list[list[Any]]:
    """The Summary's document and value counts, each labelled with what it counts. They overlap (a document can be
    halted and also set aside), so they are not parts of one whole: "uploaded" is the whole, and the rest are
    answers to separate questions. Nothing here is computed from the totals."""

    documents = register.get("documents") or []
    decisions = {str((i.get("payload") or {}).get("documentId") or i.get("item_key")): i.get("payload") or {}
                 for i in items if i.get("kind") == "document"}
    uploaded = {str(d.get("document_id")) for d in documents}
    decisions = add_exact_copies(decisions, exact_copies(documents))  # an exact copy of a file is set aside (B6)
    # a part of a split file is set aside with its file (DB-10), as the Evidence page and the totals have it
    decisions = inherit_for_parts(decisions, {str(d["document_id"]): str(d["parent_document_id"])
                                              for d in documents if d.get("parent_document_id")})
    superseded = superseded_ids(decisions)
    set_aside = sum(1 for document_id in uploaded if set_aside_reason(decisions, document_id, superseded) is not None)
    all_values = register.get("values") or []
    values = [v for v in all_values if not v.get("suggested_by_claude")]  # as the Evidence sheet's column counts
    decided = [str(v.get("decision")) for v in all_values]  # every value, an AI suggestion once reviewed included
    suggested = sum(1 for v, d in zip(all_values, decided, strict=True)
                    if v.get("suggested_by_claude") and d.startswith("Suggested by"))  # still no decision
    left_out = {d.get("document_id") for d in (recalculation.get("uncounted_values") or {}).get("documents") or []}
    return [
        ["Documents uploaded", len(documents)],
        ["Documents with values extracted (latest read)", sum(1 for d in documents if d.get("candidate_count"))],
        ["Documents halted: read stopped with nothing to review (see Evidence)",
         sum(1 for d in documents if d.get("halted"))],
        ["Documents set aside (withdrawn, duplicate, exact copy or replaced)", set_aside],
        ["Documents counted in the totals (on a calculation line)", recalculation.get("documents_considered")],
        ["Documents counted in the totals and fully reviewed (nothing open)", recalculation.get("documents_reviewed")],
        ["Documents left out: not on a calculation line (see Left out)", len(left_out)],
        ["Values extracted (latest read, not counting suggestions)", len(values)],
        ["Values suggested by Sustentra's AI (not reviewed)", suggested],
        ["Values accepted or corrected by a reviewer", sum(1 for d in decided if d in ("accepted", "edited"))],
        ["Values rejected by a reviewer", sum(1 for d in decided if d == "rejected")],
        ["Values marked as needing more evidence", sum(1 for d in decided if d == "needs_more_evidence")],
        ["Values not reviewed yet", sum(1 for d in decided if d not in ("accepted", "edited", "rejected",
                                                                         "needs_more_evidence",
                                                                         COUNTED_IN_TOTAL_LABEL)
                                         and not d.startswith("Suggested by"))],
    ]


FUEL_FROM_LINE_NOTE = (" Records whose fuel type was taken from the line a person placed them on are counted with that "
                       "fuel and are listed on the Summary; nobody accepted their fuel type itself.")


def _fuel_from_line_rows(recalculation: Mapping[str, Any]) -> list[list[Any]]:
    """B-11: one Summary row for each record whose fuel type came from its line (not from an accepted value), saying
    who placed it and when, so the workpaper never reads as if that fuel type were reviewed."""

    rows: list[list[Any]] = []
    for note in recalculation.get("fuel_type_notes") or []:
        if not isinstance(note, Mapping) or note.get("source") != "line":
            continue
        who = ", ".join(str(x) for x in (note.get("placed_by"), _day(note.get("placed_at")) if note.get("placed_at")
                                         else None) if x) or "a reviewer"
        rows.append(["Fuel type from the line (not accepted as a value)",
                     f"{note.get('record')}: {note.get('line_fuel')}, from the line (placed by {who})"
                     + ("; Sustentra's AI read another fuel (" + str(note.get("own_value")) + ")"
                        if note.get("differs") else "")])
    return rows


_NO_FIGURE_WHY = {"negative_activity_total": "the accepted records add up to 0 or less",
                  "no_factor_in_source": "the emission factor source chosen for Scope 2 has no factor for it"}


def _ef_source_rows(recalculation: Mapping[str, Any]) -> list[list[Any]]:
    """R-3/R-4: the emission factor source each scope was calculated on, from ``ef_sources_used`` (never a fixed
    name). A scope with nothing calculated says "Not calculated", with the open item's reason when Scope 2 is blocked
    because its source has no factors."""

    used = (recalculation.get("ef_sources_used") or {}).get("scopes")
    if not isinstance(used, Mapping):
        return [["Emission factors", "Not available"]]
    labels = {"scope1": "Scope 1", "scope2_location": "Scope 2 location-based", "scope2_market": "Scope 2 market-based"}
    blocked = [i for i in recalculation.get("needs_input") or [] if isinstance(i, Mapping)
               and i.get("kind") == "scope2_ef_source"]
    rows: list[list[Any]] = []
    for key, label in labels.items():
        found = [ef_source.current_name(str(e.get("label"))) for e in used.get(key) or [] if isinstance(e, Mapping)]
        rows.append([f"Emission factors, {label}", "; ".join(found) if found else "Not calculated"])
    if blocked:
        rows.append(["Scope 2 not calculated", " ".join(dict.fromkeys(str(i.get("message")) for i in blocked))])
    return rows


def _own_basis_rows(recalculation: Mapping[str, Any]) -> list[list[Any]]:
    """Each stationary line a reviewer moved to another emission factor source or GWP set than Methodology review's
    (Claire's calculation panel spec, rows 13 and 14): the line by name, and what it is calculated on."""

    names = _line_places(recalculation, [], lambda key: key)[0]
    rows: list[list[Any]] = []
    for line in recalculation.get("calculation_lines") or []:
        if not isinstance(line, Mapping) or line.get("key") not in names or line.get("results") is None:
            continue
        name, source, gwp = names[line["key"]][0], line.get("ef_source") or {}, line.get("gwp_set") or {}
        if gwp.get("id") and gwp["id"] != gwp.get("scope_default"):
            rows.append([f"  GWP basis, {name}", line_gwp.label_of(gwp["id"])])
        if line.get("counts_toward") == "stationary" and source.get("id") and source.get("chosen_by") == "reviewer":
            rows.append([f"  Emission factors, {name}", ef_source.label_of(source["id"])])
    return rows


def _partly_read_rows(recalculation: Mapping[str, Any], register: Mapping[str, Any],
                      items: list[dict[str, Any]]) -> list[list[Any]]:
    """C-1: the Summary says "incomplete" for totals that hold accepted values of a document Sustentra's AI read only in
    part and nobody resolved, and names each partly read document a person accepted as read (who, when, the note).
    The export route refuses both while a document is unresolved, so the first only shows when a workbook is built
    outside it; both leave the Summary as it was when no document was read in part."""

    unresolved = [d for d in recalculation.get("partly_read_documents") or [] if isinstance(d, Mapping)]
    rows: list[list[Any]] = []
    if unresolved:
        names = ", ".join(str(d.get("file_name") or d.get("document_id")) for d in unresolved)
        rows.append(["INCOMPLETE", f"Totals are incomplete: Sustentra's AI read only part of {names}, and nobody has "
                                   "accepted that yet."])
    marks = {str((i.get("payload") or {}).get("documentId") or i.get("item_key")):
             (i.get("payload") or {}).get("partialAccepted") for i in items if i.get("kind") == "document"}
    for document in register.get("documents") or []:
        mark = marks.get(str(document.get("document_id")))
        if (document.get("partly_read") and isinstance(mark, Mapping) and mark.get("pipeline_run_id")
                and str(mark["pipeline_run_id"]) == str(document.get("pipeline_run_id"))):
            reason = "; ".join(document.get("partly_read_reason") or [])
            rows.append([f"Read in part, accepted as is: {document.get('file_name')}",
                         f"{mark.get('by')}, {mark.get('at')}: {mark.get('note')} ({reason})"])
    return rows


_SOURCES_FIRST_ROW = 3  # the Sources sheet has a note line, then its header
_EVIDENCE_FIRST_ROW = 2


def _sources_reached_by(key: Any, seen: frozenset[str] = frozenset()) -> set[str]:
    """The emission sources (roll-up source keys) a final output, a data point or a roll-up node is built from."""

    if not isinstance(key, str) or key in seen:
        return set()
    output = next((o for o in FINAL_OUTPUTS if o.key == key), None)
    node = NODE_BY_KEY.get(output.node if output else key)
    if node is None:
        return set()
    found: set[str] = set()
    for term in node.terms:
        kind, _, name = term.partition(":")
        if kind == "category":
            found.add(name)
        elif kind == "node":
            found |= _sources_reached_by(name, seen | {key})
    return found


def _results_of(source: str) -> set[str]:
    """The recalculation category keys whose documents the Sources sheet lists for an emission source (the market
    based results are built from the same bills as the location based ones, and are not listed)."""

    found = SOURCE_BY_KEY.get(source)
    location = found.backend.get("location") if found else None
    return {location} if location else set()


def _link_targets(entries: list[tuple[list[Any], str | None, str | None]], register: Mapping[str, Any],
                  ) -> tuple[Callable[[Any], str | None], list[str | None]]:
    """How Final outputs, Data points and Roll-up reach the Sources sheet, and how each Sources row reaches the
    Evidence sheet. A target is given only when the row it names exists: no link rather than a wrong one."""

    first_row: dict[str, int] = {}
    for index, (_, family, _) in enumerate(entries):
        if family is not None:
            first_row.setdefault(family, _SOURCES_FIRST_ROW + index)
    evidence_row: dict[str, int] = {}
    for index, document in enumerate(register.get("documents") or []):
        if isinstance(document, Mapping) and document.get("document_id") is not None:
            evidence_row.setdefault(str(document["document_id"]), _EVIDENCE_FIRST_ROW + index)

    def to_sources(key: Any) -> str | None:
        rows = [first_row[r] for s in _sources_reached_by(key) for r in _results_of(s) if r in first_row]
        return f"'Sources'!A{min(rows)}" if rows else None

    to_evidence = [f"'Evidence'!A{evidence_row[d]}" if d is not None and d in evidence_row else None
                   for _, _, d in entries]
    return to_sources, to_evidence


MONTHLY_UNAVAILABLE = ("Monthly breakdown could not be produced for this export. "
                      "Totals on the other sheets are unaffected.")
MONTHLY_OUTSIDE = "Outside the reporting period"
MONTHLY_UNDATED = "No dates on the bill"
MONTHLY_TOTAL = "Line total (activity, before ownership share)"
MONTHLY_OTHER_UNIT = "In another unit (not added): "
_NOT_COUNTED = {"locked": "Not counted: category locked",
                "negative_activity_total": "Not counted: accepted records add up to 0 or less",
                "no_factor_in_source": "Not counted: the emission factor source chosen for Scope 2 has no factor for it"}
_MONTH_STATUS = {"counted": "Counted", "counted_in_part": "Counted in part", "not_reviewed": "Not reviewed",
                 "no_document": "No document"}


def reconciliation_entries(totals: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The rows that tie a line's months to its total, from ``calculation_lines.coverage_totals``: the days outside
    the reporting period, the bills with no dates, one row per unit that cannot be added to the line's main unit (named
    by unit only; the Quantity cell holds the figure), and the line total of activity before the ownership share.
    Months plus the first two are the total in the main unit. None (no accepted quantity) gives none."""

    if not totals:
        return []
    unit = totals.get("unit")
    others = totals.get("other_units") or {}

    out: list[dict[str, Any]] = [
        {"reconciliation": MONTHLY_OUTSIDE, "quantity": totals.get("outside_period"), "unit": unit},
        {"reconciliation": MONTHLY_UNDATED, "quantity": totals.get("undated"), "unit": unit}]
    out += [{"reconciliation": f"{MONTHLY_OTHER_UNIT}{u}", "quantity": q, "unit": u}
            for u, q in others.items()]
    note = ("plus the quantity in " + ", ".join(others) + " (rows above)") if others else None
    out.append({"reconciliation": MONTHLY_TOTAL, "quantity": totals.get("line_total"), "unit": unit, "note": note})
    return out


def _line_names(line: Mapping[str, Any]) -> tuple[str, str]:
    """A calculation line's category and name, as the Sources sheet writes them."""

    category = CATEGORY_LABEL.get(str(line.get("category"))) or CATEGORY_LABEL.get(str(line.get("counts_toward"))
                                                                                   ) or _plain(line.get("category"))
    level2, label = line.get("level2"), line.get("label")
    if level2 and label and str(label).lower().startswith(str(level2).lower()):
        return category, str(label)  # a label that already starts with the group is not said twice
    return category, (f"{level2}, {label}" if level2 and label and level2 != label else str(level2 or label or ""))


COMPANY_HEADER = ["Category", "Line", "Company's stated total (t CO2e)", "Recalculated total (t CO2e)",
                  "Difference to the stated total (t CO2e)", "Company's activity", "Activity unit",
                  "CO2e computed by Sustentra from the company's activity (t CO2e)",
                  "Difference to the CO2e computed from the activity (t CO2e)", "Company figure from", "Note"]
COMPANY_TONNES = (COMPANY_HEADER[2], COMPANY_HEADER[3], COMPANY_HEADER[4], COMPANY_HEADER[7], COMPANY_HEADER[8])
COMPANY_SOURCE = {"workbook": "Company workbook (confirmed)", "typed": "Typed on Verification"}
COMPANY_NOTE = ("The company's own figures for each calculation line that has any: from its workbook when a reviewer "
                "confirmed them there, otherwise as typed on Verification. The stated total is the company's own figure; the "
                "CO2e from its activity is computed by Sustentra with the line's factors. A company figure never "
                "stands in for a recalculated one: a figure that is not available is left empty. Display only.")


def _company_rows(recalculation: Mapping[str, Any]) -> list[list[Any]]:
    """One row per calculation line with company figures (``company_source``) or an unusable workbook value."""

    rows: list[list[Any]] = []
    for line in recalculation.get("calculation_lines") or []:
        if not isinstance(line, Mapping) or not (line.get("company_source") or line.get("company_workbook_unusable")):
            continue
        results = line.get("results") if isinstance(line.get("results"), Mapping) else {}
        company = line.get("company") if isinstance(line.get("company"), Mapping) else {}
        activity = (company or {}).get("activity") if isinstance((company or {}).get("activity"), Mapping) else {}
        unusable = [u for u in line.get("company_workbook_unusable") or [] if isinstance(u, Mapping)]
        note = "; ".join(str(u.get("message")) for u in unusable) or None
        category, name = _line_names(line)
        source = line.get("company_source")
        rows.append([category, name, line.get("reported_total_co2e_t"), (results or {}).get("total_co2e_t"),
                     line.get("difference_t"), (activity or {}).get("quantity"), (activity or {}).get("unit"),
                     (results or {}).get("company_total_co2e_t"), (results or {}).get("difference_to_company_t"),
                     COMPANY_SOURCE.get(str(source), source) if source else None, note])
    return rows


def _monthly_rows(recalculation: Mapping[str, Any], monthly: Mapping[str, list[dict[str, Any]]]) -> list[list[Any]]:
    """One row per calculation line and month, from the schedules the caller gave (nothing is worked out here: the
    quantity is the schedule's own, not rounded again). The lines come in the calculation's order, then any other."""

    lines = {str(ln["key"]): ln for ln in recalculation.get("calculation_lines") or []
             if isinstance(ln, Mapping) and ln.get("key") is not None}
    rows: list[list[Any]] = []
    for key in [*[k for k in lines if k in monthly], *[k for k in monthly if k not in lines]]:
        on_line = ((lines.get(key) or {}).get("step1") or {}).get("rows") or []
        if on_line and all(r.get("outside_boundary") for r in on_line):
            continue  # a line of left-out bills only: it has no month that counts or is missing
        category, name = _line_names(lines[key]) if key in lines else (_NOT_ON_A_LINE, key)
        line = lines.get(key) or {}
        not_counted = _NOT_COUNTED.get("locked" if line.get("locked") else str(line.get("status")))
        for month in monthly[key] or []:
            if not_counted:  # a line that feeds no total shows why, never a quantity or "Counted"
                if not month.get("reconciliation"):
                    rows.append([category, name, month.get("month"), None, None, not_counted,
                                 len(month.get("document_ids") or []), None])
                continue
            if month.get("reconciliation"):
                rows.append([category, name, month["reconciliation"], month.get("quantity"), month.get("unit"), None,
                             None, month.get("note")])
                continue
            notes = ["part is in another unit and could not be added"] if "unconverted" in (month.get("flags") or []) else []
            if month.get("waiting_on"):
                notes.append("waiting for: " + ", ".join(str(w) for w in month["waiting_on"]))
            rows.append([category, name, month.get("month"), month.get("quantity"), month.get("unit"),
                         _MONTH_STATUS.get(str(month.get("status")), month.get("status")),
                         len(month.get("document_ids") or []), "; ".join(notes) or None])
    return rows


NOTES_UNAVAILABLE = ("The notes could not be read for this export, so none are listed here. "
                     "Totals on the other sheets are unaffected.")
_NOTES_HEADER = ["Where", "Thread", "Entry", "Author", "Written", "Edited", "Text"]
_NOTES_WIDTHS = [52, 8, 10, 24, 20, 20, 90]
_NOTES_NOTE = ("Every live note of the team on this engagement. Notes on the same place form one thread: the first is "
               "the note, the rest are replies in the order they were written. Deleted notes are not listed. Notes "
               "moved from an examination note start with \"[Moved from the examination note]\". Where the place has "
               "a row on another sheet, the first column links to it. Display only: no number on any other sheet "
               "comes from here.")
_NOTE_PLACE = {
    "methodology_field": "Methodology review, question",
    "methodology_section": "Methodology review, section",
    "calc_line": "Calculation line",
    "verification_block": "Data point review, block",
    "document": "Document",
    "data_point": "Data point review",
    "page": "Page",
    "calc_box": "Calculation line, box",
    "request": "Request",
}


def _plain_key(key: str) -> str:
    """A target key in plain letters ("data_point:fuel-1" reads "Data point fuel 1"): no raw key in the Where column."""

    return re.sub(r"[\s_:/.\-]+", " ", key).strip().capitalize() or key


def _line_places(recalculation: Mapping[str, Any], source_entries: list[tuple[list[Any], str | None, str | None]],
                 box_prefix: Callable[[str], str]) -> tuple[dict[str, tuple[str, int | None]], dict[str, str]]:
    """Each calculation line's key to (its name in words, its first Sources row), and each box prefix to its line."""

    first_source: dict[tuple[Any, Any], int] = {}
    for index, (row, _family, _document) in enumerate(source_entries):
        first_source.setdefault((row[0], row[1]), _SOURCES_FIRST_ROW + index)
    lines: dict[str, tuple[str, int | None]] = {}  # line key -> (its name, its first Sources row)
    boxes: dict[str, str] = {}
    for line in recalculation.get("calculation_lines") or []:
        if not isinstance(line, Mapping) or not isinstance(line.get("key"), str):
            continue
        level2, label = line.get("level2"), line.get("label")
        name = f"{level2}, {label}" if level2 and label and level2 != label else str(level2 or label or "")
        category = CATEGORY_LABEL.get(str(line.get("category"))) or CATEGORY_LABEL.get(str(line.get("counts_toward"))
                                                                                       ) or _plain(line.get("category"))
        lines[line["key"]] = (f"{category}, {name}" if name else category, first_source.get((category, name or None)))
        boxes[box_prefix(line["key"])] = line["key"]
    return lines, boxes


def _notes_rows(comments: Sequence[Mapping[str, Any]], recalculation: Mapping[str, Any], register: Mapping[str, Any],
                items: list[dict[str, Any]], source_entries: list[tuple[list[Any], str | None, str | None]],
                ) -> tuple[list[list[Any]], list[str | None]]:
    """The Notes rows and, for each, where its place sits on another sheet (None: no row there). Threads are the
    live notes of one place, ordered by their first note; entries inside a thread by time. Nothing is computed."""

    from backend.app.services.comment_service import box_prefix

    lines, boxes = _line_places(recalculation, source_entries, box_prefix)
    documents = {str(d["document_id"]): (d.get("file_name"), _EVIDENCE_FIRST_ROW + i)
                 for i, d in enumerate(register.get("documents") or [])
                 if isinstance(d, Mapping) and d.get("document_id") is not None}
    asks = {str(i.get("item_key")): 2 + n for n, i in enumerate(x for x in items if x.get("kind") == "ask")}

    def place(kind: str, key: str) -> tuple[str, str | None]:
        word = _NOTE_PLACE.get(kind, _plain(kind))
        if kind == "document" and key in documents:
            name, row = documents[key]
            return f"{word}: {name or key}", f"'Evidence'!A{row}"
        if kind == "request":
            return f"{word}: {key}", f"'Requests'!A{asks[key]}" if key in asks else None
        line_key = key if kind == "calc_line" else None
        if kind == "data_point" and key.startswith("vr:"):
            line_key = next((k for k in sorted(lines, key=len, reverse=True) if key.startswith(f"vr:{k}:")), None)
            if line_key is None and key.startswith("vr:calc:"):
                line_key = key[len("vr:calc:"):]
        if kind == "calc_box":
            line_key = boxes.get(key.partition(":")[0])
        if line_key in lines:
            line_name, line_row = lines[line_key]
            facility = key[len(f"vr:{line_key}:"):] if kind == "data_point" and key.startswith(f"vr:{line_key}:") else None
            text = f"{word}: {line_name}" + (f", facility {facility}" if facility else "")
            return text, f"'Sources'!A{line_row}" if line_row is not None else None
        if kind in ("methodology_field", "methodology_section"):
            try:
                found = (methodology_review.catalog_field(key) or methodology_review.row_field(key)
                         if kind == "methodology_field" else methodology_review.BOX_LABELS.get(key) or (methodology_review.LEGACY_BOX_LABEL if key == methodology_review.LEGACY_BOX else None) or dict(methodology_review.GROUPS).get(key.split(":")[0]))
            except Exception:  # a key that names nothing known is shown in plain letters
                found = None
            label = found.get("label") if isinstance(found, Mapping) else found
            return f"{word}: {label or _plain_key(key)}", None
        if kind in ("page", "verification_block"):
            return f"{word}: {_plain_key(key)}", None
        return f"{word}: {key}", None

    threads: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for comment in sorted(comments, key=lambda c: (str(c.get("created_at")), str(c.get("id")))):
        if comment.get("deleted") or comment.get("deleted_at") is not None:
            continue
        threads.setdefault((str(comment.get("target_type")), str(comment.get("target_key"))), []).append(comment)
    rows: list[list[Any]] = []
    targets: list[str | None] = []
    for number, ((kind, key), thread) in enumerate(threads.items(), start=1):
        where, target = place(kind, key)
        for position, comment in enumerate(thread):
            rows.append([where, number, "Note" if position == 0 else f"Reply {position}",
                         comment.get("author_name"), _when(comment.get("created_at")),
                         _when(comment.get("edited_at")) or None, comment.get("body")])
            targets.append(target)
    return rows, targets


_SIGNOFFS_UNAVAILABLE = ("The sign-offs could not be read for this export, so none are listed here. "
                         "Totals on the other sheets are unaffected.")
_SIGNOFFS_HEADER = ["Where", "Kind", "Signed by", "Initials", "Role", "Signed at (UTC)", "State", "What changed since",
                    "What it covered"]
_SIGNOFFS_WIDTHS = [52, 20, 24, 10, 12, 26, 22, 36, 60]
_SIGNOFFS_NOTE = ("The sign-offs on the pages, blocks, lines and summary documents of this engagement, one row for each "
                  "person who signed. A sign-off that was cancelled is not listed. \"Changed since signing\" means something it covered was changed after it "
                  "was signed (the sign-off is then stale and needs signing again). The verification page, its blocks "
                  "and its lines cover the engagement's values, calculation lines, methodology, settings and documents "
                  "as a whole; the methodology page covers the methodology answers. Display only: no number on any "
                  "other sheet comes from here.")
_SIGNOFF_KIND = {"page": "Page", "verification_block": "Data point review block", "calc_line": "Calculation line",
                 "evidence_line": "Supporting evidence line", "summary_document": "Summary document"}
_SIGNOFF_PAGE = {"methodology_review": "Methodology review", "verification": "Data point review (verification)"}


def _signoff_rows(states: Sequence[Mapping[str, Any]], recalculation: Mapping[str, Any],
                  source_entries: list[tuple[list[Any], str | None, str | None]]) -> tuple[list[list[Any]], list[str | None]]:
    """The Sign-offs rows (pages, then blocks, then lines; by name inside each) and each row's Sources link. Only
    signed states are listed. Nothing is computed: who, when and stale come from the sign-off service as it reads
    them for the screens."""

    from backend.app.services.signoff_service import PART_NAMES, parts_of

    lines, _boxes = _line_places(recalculation, source_entries, lambda key: key)
    order = {"page": 0, "verification_block": 1, "calc_line": 2, "evidence_line": 3, "summary_document": 4}
    listed = []
    for state in states:
        if not state.get("signed") or not isinstance(state.get("by"), Mapping):
            continue
        kind, key = str(state.get("target_type")), str(state.get("target_key"))
        link: str | None = None
        if kind == "page":
            where = _SIGNOFF_PAGE.get(key, key)
        elif kind in ("calc_line", "evidence_line") and key in lines:
            where, row = lines[key]
            link = f"'Sources'!A{row}" if row is not None else None
        elif kind in ("calc_line", "evidence_line"):
            where = f"Calculation line (no longer on the engagement): {key}"
        elif kind == "summary_document":
            where = str(state.get("label") or f"Document (no longer in Summary documents and workbook): {key}")
        else:
            where = f"Data point review, block: {key}"
        covered = ", ".join(PART_NAMES[p] for p in parts_of(kind, key))
        # one row per reviewer, in signing order (PRO-79)
        for by in state.get("signatures") or [{**state["by"], "at": state.get("at"), "stale": state.get("stale"),
                                              "stale_reason": state.get("stale_reason")}]:
            stale = bool(by.get("stale"))
            listed.append((order.get(kind, 5), where.lower(), [
                where, _SIGNOFF_KIND.get(kind, _plain(kind)), by.get("name"), by.get("initials") or None,
                _plain(state.get("role")) if state.get("role") else None, _when_utc(by.get("at")),
                "Changed since signing" if stale else "Current",
                by.get("stale_reason") if stale else None, covered], link))
    listed.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in listed], [t[3] for t in listed]


def content_fingerprint(book: Workbook, exported_by: str) -> str:
    """A SHA-256 of what the workbook says: every sheet's name and every cell's value, in order, except the
    time the workbook was prepared (the Summary's "Exported" row keeps only who prepared it). An .xlsx file
    carries the time in its own properties and in its zip entries, so its bytes differ on every build; this
    does not, so two builds of the same figures by the same person have the same fingerprint."""

    digest = hashlib.sha256()
    for sheet in book.worksheets:
        digest.update(f"\x1esheet:{sheet.title}\n".encode())
        for row in sheet.iter_rows(values_only=True):
            if sheet.title == "Summary" and row and row[0] == "Exported":
                row = ("Exported", exported_by)
            digest.update(("\x1f".join("" if v is None else f"{type(v).__name__}:{v}" for v in row) + "\n").encode())
    return digest.hexdigest()


def build_workbook(
    *,
    engagement: dict[str, Any],
    recalculation: dict[str, Any],
    register: dict[str, list[dict[str, Any]]],
    items: list[dict[str, Any]],
    exported_by: str,
    monthly: Mapping[str, list[dict[str, Any]]] | None = None,
    monthly_unavailable: bool = False,
    comments: Sequence[Mapping[str, Any]] | None = None,
    comments_unavailable: bool = False,
    signoffs: Sequence[Mapping[str, Any]] | None = None,
    signoffs_unavailable: bool = False,
) -> bytes:
    return build_workbook_with_fingerprint(
        engagement=engagement, recalculation=recalculation, register=register, items=items, exported_by=exported_by,
        monthly=monthly, monthly_unavailable=monthly_unavailable, comments=comments,
        comments_unavailable=comments_unavailable, signoffs=signoffs, signoffs_unavailable=signoffs_unavailable
    )[0]


def build_workbook_with_fingerprint(
    *,
    engagement: dict[str, Any],
    recalculation: dict[str, Any],
    register: dict[str, list[dict[str, Any]]],
    items: list[dict[str, Any]],
    exported_by: str,
    monthly: Mapping[str, list[dict[str, Any]]] | None = None,
    monthly_unavailable: bool = False,
    comments: Sequence[Mapping[str, Any]] | None = None,
    comments_unavailable: bool = False,
    signoffs: Sequence[Mapping[str, Any]] | None = None,
    signoffs_unavailable: bool = False,
) -> tuple[bytes, str]:
    """The workbook's bytes and its ``content_fingerprint`` (what it says, without when it was prepared).

    ``monthly``: each calculation line's key to its month by month coverage (the ``coverage`` of the line's
    schedule). The Monthly sheet is written only when it is given; without it the workbook says what it always did.

    ``comments``: the engagement's live notes (``comment_service.list_for_export``); the Notes sheet is written only
    when they are given (an empty list gives the sheet with no rows), or ``comments_unavailable`` says they could not be
    read. Nothing on any other sheet depends on them.

    ``signoffs``: the engagement's current sign-off states (``signoff_service.current_states``); the Sign-offs sheet
    lists the signed ones and is written only when they are given (an empty list gives the sheet with no rows), or
    ``signoffs_unavailable`` says they could not be read. Nothing on any other sheet depends on them."""

    book = Workbook()
    book.remove(book.active)
    settings = engagement.get("settings") or {}
    totals = recalculation.get("scope_totals") or {}

    rollup = recalculation.get("rollup") or {}
    source_entries = _source_entries(recalculation, register)
    to_sources, to_evidence = _link_targets(source_entries, register)

    def total(name: str) -> float | None:
        part = totals.get(name)
        return part["total_co2e"] if part else None

    def node(name: str) -> Any:
        value = (rollup.get("nodes") or {}).get(name) or {}
        return value.get("co2e_t") if value.get("status") == "complete" else (
            f"{value.get('co2e_t'):.4f} (partial)" if value.get("co2e_t") is not None else "Not available")

    zero_labels = {key: str(c.get("label") or key) for key, c in (rollup.get("categories") or {}).items()}
    by_total = recalculation.get("totals_counted_as_zero") or (
        counted_as_zero_by_total(rollup.get("nodes") or {}, rollup.get("categories")) if rollup else {})

    def zero_note(name: str, label: str) -> list[list[Any]]:
        """R-6 (M11): under a total that includes categories counted as 0, say which, in words. No figure changes."""

        listed = (by_total.get(name) or {}).get("counted_as_zero") or []
        rows = [[f"  Note on {label}", "Includes categories counted as 0, not calculated: "
                                       + _missing(listed, zero_labels)]] if listed else []
        # Claire's Q2: a total that waits for Methodology review says so, in words
        held = {k: v for k, v in ((recalculation.get("methodology_gate") or {}).get("categories") or {}).items()
                if any(k.startswith(p) for p in _GATE_PREFIXES.get(name, ()))}
        waits = _SOURCE_STATUS["awaiting_inputs" if _nothing_to_accept(recalculation) else "awaiting_methodology"]
        unread = [v for v in held.values() if _unread(v.get("message"))]
        if held and len(unread) == len(held):
            waits = " ".join(dict.fromkeys(v["message"] for v in unread))
        for words, missing_factor in ((waits, False), ("Not available", True)):
            named = [_category_words(k) for k, v in held.items()
                     if (v.get("reason") == "factor_not_available") is missing_factor]
            if named:
                rows.append([f"  Note on {label}", f"{words}: " + ", ".join(named)])
        return rows

    summary: list[list[Any]] = [
        ["Engagement", engagement.get("name")],
        ["Company", engagement.get("client_name")],
        ["Reporting period", format_reporting_period(engagement.get("reporting_period_start"),
                                                     engagement.get("reporting_period_end"))],
        ["Regulation", settings.get("regulation")],
        ["Assurance level", settings.get("assuranceLevel")],
        ["Assurance standard", settings.get("assuranceStandard")],
        ["Boundary approach", recalculation.get("consolidation_approach") or "Not accepted yet"],
        ["Materiality tolerance (%)", recalculation.get("tolerance_pct")],
        ["GWP basis", recalculation.get("gwp_label") or recalculation.get("gwp_set")],
        *_ef_source_rows(recalculation),
        *_own_basis_rows(recalculation),
        ["Scope 1 recalculated (t CO2e)", total("scope1")],
        *zero_note("scope1", "Scope 1"),
        *[["  Note on Scope 1", str(i.get("message"))] for i in recalculation.get("needs_input") or []
          if isinstance(i, Mapping) and i.get("kind") == "refrigerant_gwp_not_used"],
        ["Scope 2 location-based recalculated (t CO2e)", total("scope2_location")],
        *zero_note("scope2_location", "Scope 2 location-based"),
        ["Scope 2 market-based recalculated (t CO2e)", total("scope2_market")],
        *zero_note("scope2_market", "Scope 2 market-based"),
        *([["Inventory total, location-based (t CO2e)", node("inventory_location_total")],
           *zero_note("inventory_location", "Inventory total, location-based"),
           ["Inventory total, market-based (t CO2e)", node("inventory_market_total")],
           *zero_note("inventory_market", "Inventory total, market-based")] if rollup else []),
        *_document_counts(recalculation, register, items),
        *_partly_read_rows(recalculation, register, items),
        *_fuel_from_line_rows(recalculation),
        *([["WARNING", "Where each document sits could not be read: no value from the evidence is counted and "
                       "every total and difference is incomplete."]]
          if any(i.get("kind") == "record_placement" for i in recalculation.get("needs_input") or []) else []),
        ["Status", "Draft working paper, not an assurance opinion"],
        ["Protection", "Every sheet is protected without a password, so nothing is changed by accident. "
                       "You can still select and copy, and change column widths. To edit, unprotect a sheet in "
                       "Excel (Review, Unprotect Sheet)."],
        ["Exported", f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC by {exported_by}"],
    ]
    _sheet(book, "Summary", ["Item", "Value"], summary, [44, 70])
    for label, value in book["Summary"].iter_rows(min_row=2, max_col=2):
        if _is_number(value.value) and isinstance(label.value, str):
            if label.value.endswith("(t CO2e)"):
                value.number_format = _tonnes(value.value)
            elif label.value.endswith("(%)"):
                value.number_format = _PERCENT
    if rollup:
        _rollup_sheets(book, rollup, to_sources, _nothing_to_accept(recalculation), unread=_unread_only(recalculation))

    waiting = {str(o.get("key")) for o in rollup.get("final_outputs") or [] if _waits(o)}
    _sheet(
        book, "Data points",
        ["Workbook row", "Data point", "Unit", "Reported", "Recalculated", "Difference", "Difference %",
         "Outcome", "Inputs incomplete"],
        [[c.get("workbook_row"), c.get("data_point"), c.get("unit"), c.get("reported"), c.get("recalculated"),
          c.get("difference"), c.get("difference_pct"), _comparison_outcome(c, waiting, _nothing_to_accept(recalculation)),
          "yes" if c.get("inputs_incomplete") else ""]
         for c in recalculation.get("comparisons") or []],
        [12, 52, 10, 14, 14, 14, 13, 44, 16],
        formats={"Reported": _tonnes_if_unit(2), "Recalculated": _tonnes_if_unit(2), "Difference": _tonnes_if_unit(2),
                 "Difference %": _percent},
        links={"Data point": [to_sources(c.get("key")) for c in recalculation.get("comparisons") or []]},
    )

    _sheet(
        book, "Warnings", ["Check", "Severity", "What it found", "Facility", "Documents", "Dates"],
        _warning_rows(recalculation), [30, 16, 90, 28, 50, 30],
        note="Warnings are signals for the reviewer. They do not change the numbers in this workpaper.",
    )
    _sheet(
        book, "Method",
        ["Group", "Question", "Answer", "Status", "Reason", "Quote", "Document", "Page", "Decided by",
         "Decided at"],
        _method_rows(items), [24, 40, 60, 11, 40, 70, 36, 7, 22, 20],
    )

    working: list[list[Any]] = []
    splits = ((rollup or {}).get("categories") or {}).get("fugitive_refrigerants", {}).get("gas_split") or {}
    # a gas none of which is in a total says so on its line
    left_out = {gas for gas, split in splits.items()
                if "excluded_gas" in (split.get("flags") or []) and not split.get("groups")}
    for key, category in (recalculation.get("categories") or {}).items():
        if not category:
            continue
        for line in category.get("lines") or []:
            for step in line.get("steps") or []:
                inputs = "; ".join(
                    _working_input(name, i)
                    + (f" [{i.get('source')}]" if i.get("source") else "")
                    for name, i in (step.get("inputs") or {}).items()
                )
                named = line.get("key")
                if key == "fugitive_refrigerants" and named in left_out:
                    named = f"{named} (not counted)"
                working.append([key, named, step.get("label"), step.get("formula"), inputs,
                                step.get("result"), step.get("result_unit")])
        for step in category.get("steps") or []:
            inputs = "; ".join(_working_input(name, i)
                               for name, i in (step.get("inputs") or {}).items())
            working.append([key, "(category total)", step.get("label"), step.get("formula"), inputs,
                            step.get("result"), step.get("result_unit")])
    _sheet(book, "Working", ["Category", "Line", "Step", "Formula", "Inputs (with source)", "Result", "Unit"],
           working, [30, 26, 30, 30, 90, 16, 10], formats={"Result": _tonnes_if_unit(6)})
    _sheet(
        book, "Sources",
        ["Category", "Line", "Document", "Record", "Quantity", "Unit", "Quantity counted", "Page"],
        [entry[0] for entry in source_entries], [30, 40, 44, 12, 16, 10, 16, 7],
        links={"Document": to_evidence},
        note="From each calculation line to the documents behind it. Each record is counted exactly as accepted; "
             "a bill across or outside the reporting period is flagged under Findings. Where a category has no "
             "calculation lines, or a document is not on a line, only the amount counted is known."
             + (FUEL_FROM_LINE_NOTE if any(isinstance(n, Mapping) and n.get("source") == "line"
                                           for n in recalculation.get("fuel_type_notes") or []) else ""),
    )
    company_rows = _company_rows(recalculation)
    if company_rows:  # only when a line has company figures: the workbook is unchanged for an engagement with none
        _sheet(book, "Company figures", COMPANY_HEADER, company_rows, [30, 40, 18, 18, 18, 16, 12, 22, 22, 24, 50],
               note=COMPANY_NOTE, formats={h: _always_tonnes for h in COMPANY_TONNES})
    if monthly is None and monthly_unavailable:  # the schedules could not be read: say so, never leave it out silently
        _sheet(book, "Monthly", ["Category", "Line", "Month", "Quantity", "Unit", "Status", "Documents", "Notes"],
               [], [30, 40, 10, 16, 10, 18, 11, 50], note=MONTHLY_UNAVAILABLE)
    if monthly is not None:
        _sheet(
            book, "Monthly",
            ["Category", "Line", "Month", "Quantity", "Unit", "Status", "Documents", "Notes"],
            _monthly_rows(recalculation, monthly), [30, 40, 10, 16, 10, 18, 11, 50],
            note="Month by month for each calculation line, from the line's schedule. A quantity is spread evenly over "
                 "the days of the bill's service period, so a month holds its share. The months only cover the "
                 "reporting period and dated bills, so rows follow each line: the share of bills on days "
                 "outside the reporting period, the bills with no dates, any bills in a unit that cannot be added to "
                 "the rest (one row per unit, not added), and the line total of activity before the ownership share, as "
                 "on Sources (the months plus the first two rows equal it, in the line's main unit; the other units are "
                 "listed beside it). A line that feeds no total shows why and no quantity. Display only: "
                 "no total is worked out from this sheet.",
        )

    documents = register.get("documents") or []
    with_claude = any(d.get("suggested_count") for d in documents)  # the column only exists when Claude read something
    _sheet(
        book, "Evidence",
        ["File", "Document type", "Uploaded", "Uploaded by", "Values extracted"]
        + (["Suggested by Sustentra's AI"] if with_claude else []),
        [[d.get("file_name"), _type_label(d.get("canonical_type_id")), _when(d.get("uploaded_at")),
          d.get("uploaded_by"), d.get("candidate_count")] + ([d.get("suggested_count") or 0] if with_claude else [])
         for d in documents],
        [48, 22, 20, 30, 16] + ([20] if with_claude else []),
    )
    _sheet(
        book, "Reviewed values",
        ["File", "Record", "Field", "Extracted", "Unit", "Decision", "Reviewed value", "Reviewed unit",
         "Reviewer", "Reviewed at", "Page", "Source text"],
        _value_rows(register),
        [40, 8, 30, 18, 10, 14, 16, 12, 30, 20, 6, 60],
    )

    asks = [i["payload"] for i in items if i.get("kind") == "ask"]
    _sheet(
        book, "Requests",
        ["Item", "Type", "What is needed", "Facility", "Period", "State", "Raised by", "Raised at", "Request no."],
        [[(a.get("source") or {}).get("itemLabel"), a.get("type"), a.get("whatIsNeeded"),
          (a.get("source") or {}).get("facilityName"), (a.get("source") or {}).get("period"), a.get("state"),
          a.get("raisedByName"), _when(a.get("raisedAt")), a.get("requestNumber")] for a in asks],
        [40, 18, 60, 22, 22, 14, 18, 20, 12],
    )
    findings = [i["payload"] for i in items if i.get("kind") == "finding"]
    _sheet(
        book, "Findings",
        ["Data point", "Finding", "Cause", "Magnitude", "Status", "Registered by", "Registered at"],
        [[f.get("dataPointLabel"), f.get("sentence"), f.get("cause"), f.get("magnitude"), f.get("status"),
          f.get("registeredBy"), _when(f.get("registeredAt"))] for f in findings],
        [36, 60, 28, 16, 12, 18, 20],
    )
    if comments is None and comments_unavailable:  # never leave it out silently
        _sheet(book, "Notes", _NOTES_HEADER, [], _NOTES_WIDTHS, note=NOTES_UNAVAILABLE)
    if comments is not None:
        note_rows, note_targets = _notes_rows(comments, recalculation, register, items, source_entries)
        _sheet(book, "Notes", _NOTES_HEADER, note_rows, _NOTES_WIDTHS, note=_NOTES_NOTE,
               links={"Where": note_targets})
    if signoffs is None and signoffs_unavailable:
        _sheet(book, "Sign-offs", _SIGNOFFS_HEADER, [], _SIGNOFFS_WIDTHS, note=_SIGNOFFS_UNAVAILABLE)
    if signoffs is not None:
        signoff_rows, signoff_targets = _signoff_rows(signoffs, recalculation, source_entries)
        _sheet(book, "Sign-offs", _SIGNOFFS_HEADER, signoff_rows, _SIGNOFFS_WIDTHS, note=_SIGNOFFS_NOTE,
               links={"Where": signoff_targets})
    _sheet(
        book, "Left out",
        ["Document / record", "Why it is not counted", "Dates"],
        [[e.get("record"), _LEFT_OUT.get(str(e.get("reason")), e.get("reason")), e.get("period")]
         for e in recalculation.get("excluded") or []],
        [56, 36, 26],
    )

    for sheet in book.worksheets:  # no password: the aim is no accidental edits; select, copy and column widths stay
        sheet.protection.sheet = True
        sheet.protection.formatColumns = False

    fingerprint = content_fingerprint(book, exported_by)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue(), fingerprint
