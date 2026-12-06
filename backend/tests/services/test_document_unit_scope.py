"""A unit line of the document ("Unit | therms", "Units: gal") speaks only for a table on its own sheet and in its own
section, only when it can be the fuel's unit, and is always flagged for review. A unit that cannot be the fuel's, or a
line that does not reach the table, leaves the unit missing (never a guessed one). All data is invented and hand-worked."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.adapters.parsers.excel_parser import parser_output_from_sheets
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.review_bulk_service import INFORMATIONAL_FLAGS
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")


def _book(*sheets: tuple[str, list[list[Any]]]) -> dict[str, Any]:
    built = [(n, [[(f"{'ABCDEFGHIJ'[j]}{i + 1}" if v is not None else None, v) for j, v in enumerate(r)]
                  for i, r in enumerate(rows)]) for n, rows in sheets]
    return parser_output_from_sheets(built, parser_name="openpyxl", document_id="DOC-1", processing_run_id="R")


def _read(rows: list[list[Any]], targets: list[dict]) -> list[tuple[Any, str | None, list[str], list[str]]]:
    """(quantity, unit, quantity flags, unit flags) of each usage line of a one-sheet workbook."""

    return _read_book(_book(("S", rows)), targets)


def _read_book(book: dict[str, Any], targets: list[dict]) -> list[tuple[Any, str | None, list[str], list[str]]]:
    outcome = StationaryCombustionExtractor().extract(book, targets, "EV-1")
    quantities = [c for c in outcome.candidates if c["field_name"] == "activity_quantity"
                  and c["normalized_value"] is not None]
    units = [c for c in outcome.candidates if c["field_name"] == "activity_unit"]
    assert len(quantities) == len(units)
    return [(float(q["normalized_value"]), u["normalized_value"], q["validation_flags"], u["validation_flags"])
            for q, u in zip(quantities, units)]


_EQUIVALENT = {  # a two-column table reads such a line as a sheet note (#483), with that path's own flags
    "unit_from_document_line": ("unit_from_document_line", "unit_from_sheet_note"),
    "document_unit_not_fit": ("document_unit_not_fit", "sheet_note_unit_not_fit"),
}


def _has(flag: str, flags: list[str]) -> bool:
    return any(f in flags for f in _EQUIVALENT[flag])


def _no_unit(found: list[tuple[Any, str | None, list[str], list[str]]], quantity: float) -> None:
    assert len(found) == 1
    value, unit, flags, _ = found[0]
    assert value == quantity and unit is None  # the number as printed, never a converted one
    assert "unit_missing" in flags


# --- the repros: a unit line must not reach a table that is not its own ------------------------------------------------

def test_6a_therms_of_the_gas_section_do_not_reach_the_diesel_table(targets: list[dict]) -> None:
    # Staging read this as 100 therms = 10 MMBtu of diesel.
    found = _read([["Natural gas meter"], ["Account", "12345"], ["Unit", "therms"], [], ["Generator diesel"],
                   ["Fuel", "Quantity"], ["Diesel", 100]], targets)
    _no_unit(found, 100)


def test_8b_a_unit_line_on_another_sheet_does_not_reach_this_sheets_table(targets: list[dict]) -> None:
    found = _read_book(_book(("A", [["Unit", "therms"]]), ("B", [["Fuel", "Quantity"], ["Diesel", 100]])), targets)
    _no_unit(found, 100)


def test_7m_a_unit_line_one_blank_row_above_a_gas_table_is_kept_and_flagged(targets: list[dict]) -> None:
    # A blank spacer row is no boundary any more (gas exports print a header block, a gap, then the table); the unit
    # fits the fuel and is flagged for a person. 100 therms x 0.1 = 10 MMBtu.
    [(value, unit, flags, _)] = _read(
        [["Price per unit", 1.1], ["Unit", "therm"], [], ["Fuel", "Quantity"], ["Natural gas", 100]], targets)
    assert value == pytest.approx(10, rel=1e-12) and unit == "MMBtu"
    assert _has("unit_from_document_line", flags)


def test_7m_the_same_unit_line_does_not_reach_a_diesel_table(targets: list[dict]) -> None:
    found = _read([["Price per unit", 1.1], ["Unit", "therm"], [], ["Fuel", "Quantity"], ["Diesel", 100]], targets)
    assert found[0][1] is None and _has("document_unit_not_fit", found[0][2])


def test_a_unit_line_does_not_cross_into_the_table_of_another_fuel(targets: list[dict]) -> None:
    found = _read([["Unit", "gal"], ["Propane tank"], ["Fuel", "Quantity"], ["Diesel", 100]], targets)
    _no_unit(found, 100)  # the line sits above a section that names another fuel: it is not this table's


@pytest.mark.parametrize("blanks", [1, 2])
def test_a_unit_line_above_one_or_two_blank_rows_is_kept_and_flagged(targets: list[dict], blanks: int) -> None:
    [(value, unit, flags, _)] = _read([["Unit", "gal"]] + [[]] * blanks + [["Fuel", "Quantity"], ["Diesel", 100]], targets)
    assert (value, unit) == (100, "gal") and _has("unit_from_document_line", flags)


def test_a_unit_line_above_three_blank_rows_is_not_taken(targets: list[dict]) -> None:
    _no_unit(_read([["Unit", "gal"], [], [], [], ["Fuel", "Quantity"], ["Diesel", 100]], targets), 100)


def test_a_title_naming_the_records_own_fuel_still_ends_the_section(targets: list[dict]) -> None:
    _no_unit(_read([["Unit", "gal"], ["Generator diesel"], ["Fuel", "Quantity"], ["Diesel", 100]], targets), 100)
    _no_unit(_read([["Unit", "gal"], ["Generator 2 diesel"], ["Fuel", "Quantity"], ["Diesel", 100]], targets), 100)


def test_a_title_with_a_number_that_names_no_fuel_is_not_a_boundary(targets: list[dict]) -> None:
    [(value, unit, _, _)] = _read([["Unit", "gal"], ["Notes for 2025"], ["Fuel", "Quantity"], ["Diesel", 100]], targets)
    assert (value, unit) == (100, "gal")


def test_another_tables_header_between_the_unit_line_and_the_table_ends_the_section() -> None:
    from backend.app.services.stationary_combustion_extractor import Cell, Located, Row, UsageRecord

    def row(index: int, *texts: str) -> Row:
        return Row(cells=[Cell(t, None, None, None, None, None, index, column=i + 1) for i, t in enumerate(texts)],
                   page=None, index=index, sheet="S", sheet_row=index + 1)

    rows = [row(0, "Unit", "gal"), row(1, "Month", "Usage"), row(2, "Fuel", "Quantity"), row(3, "Diesel", "100")]
    unit = Located("gal", [rows[0].cells[1]], rows[0], 0.9, label_cell=rows[0].cells[0])
    record = UsageRecord(quantity=Located("100", [rows[3].cells[1]], rows[3], 0.9), unit_raw=None, unit_located=None,
                         hint=None)
    extractor = StationaryCombustionExtractor()
    assert not extractor._document_unit_applies(unit, record, rows, "diesel")  # "Month | Usage" starts a table
    assert extractor._document_unit_applies(unit, record, [rows[0], *rows[2:]], "diesel")


def test_a_unit_line_beside_a_table_outside_its_columns_is_not_taken(targets: list[dict]) -> None:
    rows = [["Unit", "lb", None, "Fuel", "Quantity"], [None, None, None, "Diesel", 100]]
    _no_unit(_read(rows, targets), 100)


def test_a_unit_line_on_another_sheet_is_not_taken_even_when_both_sheets_hold_usage(targets: list[dict]) -> None:
    book = _book(("A", [["Unit", "gal"], ["Fuel", "Quantity"], ["Diesel", 100]]),
                 ("B", [["Fuel", "Quantity"], ["Diesel", 70]]))
    found = _read_book(book, targets)
    assert [f[0] for f in found] == [100, 70]
    assert found[0][1] == "gal" and found[1][1] is None
    assert "unit_missing" in found[1][2]


# --- where the unit line does apply ------------------------------------------------------------------------------------

def test_a_unit_line_directly_above_its_table_applies_and_is_flagged(targets: list[dict]) -> None:
    [(value, unit, q_flags, u_flags)] = _read([["Unit", "gal"], ["Fuel", "Quantity"], ["Diesel", 100]], targets)
    assert (value, unit) == (100, "gal")
    assert _has("unit_from_document_line", q_flags) and _has("unit_from_document_line", u_flags)


def test_therms_above_a_natural_gas_table_apply_and_convert(targets: list[dict]) -> None:
    [(value, unit, q_flags, _)] = _read([["Unit", "therms"], ["Fuel", "Quantity"], ["Natural gas", 500]], targets)
    assert value == pytest.approx(50, rel=1e-12)  # 500 therms x 0.1 MMBtu per therm
    assert unit == "MMBtu"
    assert _has("unit_from_document_line", q_flags) and "unit_converted" in q_flags


def test_a_units_note_a_few_rows_up_in_the_same_block_applies_and_is_flagged(targets: list[dict]) -> None:
    rows = [["Units: gal"], ["Site", "North Plant"], ["Region", "East"], ["Fuel", "Quantity"], ["Diesel", 100]]
    [(value, unit, q_flags, _)] = _read(rows, targets)
    assert (value, unit) == (100, "gal")
    assert _has("unit_from_document_line", q_flags)  # no longer silent


def test_a_unit_line_on_a_sheet_applies_to_that_sheets_table_only(targets: list[dict]) -> None:
    book = _book(("A", [["Unit", "gal"], ["Fuel", "Quantity"], ["Diesel", 100]]))
    [(value, unit, flags, _)] = _read_book(book, targets)
    assert (value, unit) == (100, "gal") and _has("unit_from_document_line", flags)


# --- a unit that cannot be the fuel's ----------------------------------------------------------------------------------

@pytest.mark.parametrize(("unit", "fuel"), [("therms", "Diesel"), ("gal", "Natural gas"), ("MMBtu", "Propane")])
def test_a_document_unit_that_cannot_be_the_fuels_is_not_taken(targets: list[dict], unit: str, fuel: str) -> None:
    [(value, got, q_flags, _)] = _read([["Unit", unit], ["Fuel", "Quantity"], [fuel, 100]], targets)
    assert value == 100 and got is None
    assert _has("document_unit_not_fit", q_flags) and "unit_missing" in q_flags
    assert not _has("unit_from_document_line", q_flags)


def test_gas_volume_above_a_natural_gas_table_fits(targets: list[dict]) -> None:
    [(value, unit, q_flags, _)] = _read([["Unit", "Mcf"], ["Fuel", "Quantity"], ["Natural gas", 3]], targets)
    assert unit is not None and not _has("document_unit_not_fit", q_flags) and _has("unit_from_document_line", q_flags)


# --- the table's own unit: kept as printed, flagged when it cannot be the fuel's --------------------------------------

def test_natural_gas_under_a_gallon_header_is_kept_and_flagged(targets: list[dict]) -> None:
    [(value, unit, q_flags, u_flags)] = _read([["Fuel", "Quantity (gal)"], ["Natural gas", 500]], targets)
    assert (value, unit) == (500, "gal")  # the value is unchanged
    assert "header_unit_not_fit" in q_flags and "header_unit_not_fit" in u_flags


def test_a_fitting_header_unit_has_no_unit_flag(targets: list[dict]) -> None:
    [(value, unit, q_flags, u_flags)] = _read([["Fuel", "Quantity (gal)"], ["Diesel", 60]], targets)
    assert (value, unit) == (60, "gal")
    assert not {"header_unit_not_fit", "unit_from_document_line", "document_unit_not_fit"} & set(q_flags + u_flags)


def test_a_unit_column_cell_is_the_tables_own_and_is_not_a_document_line(targets: list[dict]) -> None:
    [(value, unit, q_flags, u_flags)] = _read([["Fuel", "Quantity", "Unit"], ["Diesel", 100, "gal"]], targets)
    assert (value, unit) == (100, "gal")
    assert not {"unit_from_document_line", "header_unit_not_fit"} & set(q_flags + u_flags)


def test_the_new_flags_are_not_informational_so_bulk_accept_skips_them() -> None:
    for flag in ("unit_from_document_line", "document_unit_not_fit", "header_unit_not_fit"):
        assert flag not in INFORMATIONAL_FLAGS


def test_a_unit_line_on_another_pdf_page_does_not_apply() -> None:
    from backend.app.services.stationary_combustion_extractor import Cell, Located, Row, UsageRecord

    def row(text: str, page: int, index: int) -> Row:
        return Row(cells=[Cell(text, page, None, None, None, None, index)], page=page, index=index)

    unit_row, same_page, other_page = row("Unit: gal", 1, 0), row("Diesel 100", 1, 1), row("Diesel 100", 2, 2)
    unit = Located("gal", unit_row.cells, unit_row, 0.9)

    def record(at: Row) -> UsageRecord:
        return UsageRecord(quantity=Located("100", at.cells, at, 0.9), unit_raw=None, unit_located=None, hint=None)

    extractor = StationaryCombustionExtractor()
    rows = [unit_row, same_page, other_page]
    assert extractor._document_unit_applies(unit, record(same_page), rows, "diesel")
    assert not extractor._document_unit_applies(unit, record(other_page), rows, "diesel")


# --- realistic exports: a header block, a spacer, then the table; and the same text as CSV ----------------------------

GAS = [["Bill Date", "Read Date", "Days", "Usage", "Amount ($)"], ["2025-02-03", "2025-01-31", 31, 812, "$905.12"],
       ["2025-03-04", "2025-02-28", 28, 744, "$830.40"]]
GAS_HEAD = [["Natural Gas Usage History"], ["Account Number", "0123-4567-89"], ["Service Address", "100 Example Ave"]]


@pytest.mark.parametrize("blanks", [0, 1, 2])
def test_gas_export_keeps_its_unit_and_flags_it(targets: list[dict], blanks: int) -> None:
    found = _read(GAS_HEAD + [["Unit of Measure", "Therms"]] + [[]] * blanks + GAS, targets)
    assert [f[0] for f in found] == [pytest.approx(81.2, rel=1e-12), pytest.approx(74.4, rel=1e-12)]  # x 0.1
    assert all(f[1] == "MMBtu" and _has("unit_from_document_line", f[2]) for f in found)


def test_propane_log_keeps_its_unit_and_flags_it(targets: list[dict]) -> None:
    rows = [["Propane Delivery History"], ["Customer", "Example Farm Co"], ["Units", "Gallons"], [],
            ["Delivery Date", "Ticket #", "Delivered", "Price"], ["2025-01-12", "T-88121", 412.5, 2.19]]
    [(value, unit, flags, _)] = _read(rows, targets)
    assert (value, unit) == (412.5, "gal") and _has("unit_from_document_line", flags)


def test_heating_oil_log_keeps_its_unit_and_flags_it(targets: list[dict]) -> None:
    rows = [["#2 Heating Oil - Delivery Log"], ["Site", "Example School"], ["UOM", "gal"], [],
            ["Date", "Quantity", "Driver"], ["2025-01-08", 275.4, "J. Doe"]]
    [(value, unit, flags, _)] = _read(rows, targets)
    assert (value, unit) == (275.4, "gal") and _has("unit_from_document_line", flags)


def test_the_same_gas_export_as_csv_gives_the_same_result(targets: list[dict], tmp_path: Any) -> None:
    from backend.app.adapters.parsers.csv_parser import CsvParser

    def csv_read(rows: list[list[Any]]) -> list[tuple[Any, str | None, list[str], list[str]]]:
        path = tmp_path / "gas.csv"
        path.write_text("\n".join(",".join("" if v is None else str(v) for v in r) for r in rows) + "\n")
        return _read_book(CsvParser().parse(str(path), "DOC-1", "RUN-1"), targets)

    for blanks in (1, 3):
        rows = GAS_HEAD + [["Unit of Measure", "Therms"]] + [[]] * blanks + GAS
        csv_found, xlsx_found = csv_read(rows), _read(rows, targets)
        assert csv_found == xlsx_found
        if blanks == 1:
            assert [f[1] for f in csv_found] == ["MMBtu", "MMBtu"]
        else:
            assert [f[1] for f in csv_found] == [None, None]  # three blank rows: no unit, in both formats


# --- electricity and thermal take the same scoped unit for the quantity and the unit field ----------------------------

ELEC = [["Meter", "Period", "Usage"], ["E-1", "Jan 2025", 1200], ["E-1", "Feb 2025", 1100]]
STEAM = [["Period start", "Period end", "Usage", "Charges"], ["2025-01-01", "2025-01-31", 1250, "$31,250.00"]]


def _read_kind(rows_by_sheet: list[tuple[str, list[list[Any]]]], canonical_type: str, extractor: Any) -> list[dict]:
    outcome = extractor().extract(_book(*rows_by_sheet),
                                  ExtractionTargetService().get_targets_for_canonical_type(canonical_type), "EV-1")
    return [c for c in outcome.candidates if c["field_name"] in ("activity_quantity", "activity_unit")]


def test_electricity_unit_on_another_sheet_leaves_quantity_and_unit_both_empty() -> None:
    from backend.app.services.electricity_extractor import ElectricityExtractor

    found = _read_kind([("A", [["Electricity account"], ["Unit", "MWh"]]), ("B", [["Electricity"]] + ELEC)],
                       "CT-S2-ELEC", ElectricityExtractor)
    quantities = [c for c in found if c["field_name"] == "activity_quantity"]
    assert [float(c["normalized_value"]) for c in quantities] == [1200.0, 1100.0]  # the numbers as printed
    assert all(c["unit"] is None and "unit_missing" in c["validation_flags"] for c in quantities)
    assert all(c["normalized_value"] is None for c in found if c["field_name"] == "activity_unit")


def test_electricity_unit_after_a_section_title_is_not_taken() -> None:
    from backend.app.services.electricity_extractor import ElectricityExtractor

    found = _read_kind([("S", [["Unit", "MWh"], ["Electricity service"]] + ELEC)], "CT-S2-ELEC", ElectricityExtractor)
    quantities = [c for c in found if c["field_name"] == "activity_quantity"]
    assert quantities and all(c["unit"] is None and "unit_missing" in c["validation_flags"] for c in quantities)
    assert all(not _has("unit_from_document_line", c["validation_flags"]) for c in found)


def test_electricity_unit_in_scope_is_taken_and_flagged() -> None:
    from backend.app.services.electricity_extractor import ElectricityExtractor

    found = _read_kind([("S", [["Electricity"], ["Unit", "MWh"]] + ELEC)], "CT-S2-ELEC", ElectricityExtractor)
    quantities = [c for c in found if c["field_name"] == "activity_quantity"]
    assert [float(c["normalized_value"]) for c in quantities] == [1200.0, 1100.0]
    assert all(c["unit"] == "MWh" for c in quantities)
    assert all(_has("unit_from_document_line", c["validation_flags"]) for c in found)


def test_thermal_unit_on_another_sheet_and_after_a_title_is_not_taken() -> None:
    from backend.app.services.thermal_extractor import ThermalExtractor

    head = [["District Steam Statement"], ["Account", "S-1"]]
    for sheets in ([("A", [["Unit", "Mlb"]]), ("B", head + STEAM)], [("S", [["Unit", "Mlb"], ["Steam service"]] + STEAM)]):
        found = _read_kind(sheets, "CT-S2-THERMAL", ThermalExtractor)
        assert not [c for c in found if c["field_name"] == "activity_unit" and c["normalized_value"] is not None]
        assert [c for c in found if c["field_name"] == "activity_quantity"][0]["unit"] is None
        assert all(not _has("unit_from_document_line", c["validation_flags"]) for c in found)


def test_thermal_unit_in_scope_is_taken_and_flagged() -> None:
    from backend.app.services.thermal_extractor import ThermalExtractor

    found = _read_kind([("S", [["District Steam Statement"], ["Account", "S-1"], ["Unit", "Mlb"]] + STEAM)],
                       "CT-S2-THERMAL", ThermalExtractor)
    unit = [c for c in found if c["field_name"] == "activity_unit"][0]
    assert unit["normalized_value"] is not None and _has("unit_from_document_line", unit["validation_flags"])


def test_a_note_unit_that_does_not_fit_gets_no_header_flag(targets: list[dict]) -> None:
    [(value, unit, q_flags, u_flags)] = _read([["Unit", "gal"], ["Fuel", "Quantity"], ["Natural gas", 500]], targets)
    assert (value, unit) == (500, None)
    assert "header_unit_not_fit" not in q_flags + u_flags  # the unit is not the table's own


def test_the_note_never_reaches_across_a_fuel_title(targets: list[dict]) -> None:
    _no_unit(_read([["Unit", "gal"], ["Propane tank"], ["Fuel", "Quantity"], ["Diesel", 100]], targets), 100)
    _no_unit(_read([["Units: gal"], ["Propane tank"], ["Fuel", "Quantity"], ["Diesel", 100]], targets), 100)


# --- scope follow-ups: a unit line below one table, another table between, a hidden row ----------------------------------

def _hidden(rows: list[list[Any]], hidden: list[list[int]]) -> dict[str, Any]:
    book = _book(("S", rows))
    book["hidden_rows"] = {"S": hidden}
    return book


@pytest.mark.parametrize("unit,next_fuel", [("lb", "Propane"), ("L", "Heating oil")])
def test_a_unit_line_below_one_table_and_above_the_next_table_is_not_the_first_tables(
        targets: list[dict], unit: str, next_fuel: str) -> None:
    # Staging read the diesel 100 as 100 lb (or 100 L): the line sits right above the other table's header.
    for gap in ([[]], []):  # one blank row between the record and the line, then none
        found = _read([["Fuel", "Quantity"], ["Diesel", 100]] + gap
                      + [["Unit", unit], ["Fuel", "Quantity"], [next_fuel, 500]], targets)
        assert found[0][:2] == (100, None) and "unit_missing" in found[0][2]
        assert not any(f.startswith("unit_from") for f in found[0][2])


def test_a_three_column_table_is_cut_off_from_the_next_tables_unit_line_too(targets: list[dict]) -> None:
    found = _read([["Fuel", "Quantity", "Cost"], ["Diesel", 100, 5], [], ["Unit", "lb"],
                   ["Fuel", "Quantity", "Cost"], ["Propane", 500, 5]], targets)
    assert found[0][:2] == (100, None) and "unit_missing" in found[0][2]


def test_a_unit_line_below_the_table_and_above_nothing_else_still_applies(targets: list[dict]) -> None:
    [(value, unit, flags, _)] = _read([["Fuel", "Quantity"], ["Diesel", 100], [], ["Unit", "gal"]], targets)
    assert (value, unit) == (100, "gal") and _has("unit_from_document_line", flags)
    [(value, unit, flags, _)] = _read(
        [["Fuel", "Quantity"], ["Diesel", 100], ["Unit", "gal"], ["Note", "see appendix 2025"]], targets)
    assert (value, unit) == (100, "gal") and _has("unit_from_document_line", flags)


def test_another_tables_rows_between_the_unit_line_and_the_table_break_the_section(targets: list[dict]) -> None:
    # No fuel is named in the Meter | Reading table, yet it is a table of its own: 100 L was staging's reading.
    _no_unit(_read([["Unit", "L"], ["Meter", "Reading"], ["M-1", "2025-01-31"], ["Fuel", "Quantity"],
                    ["Diesel", 100]], targets), 100)
    _no_unit(_read([["Unit", "L"], ["Meter", "Reading"], ["M-1", "2025-01-31"], ["M-2", "2025-02-28"], [],
                    ["Fuel", "Quantity"], ["Diesel", 100]], targets), 100)


def test_a_header_with_no_rows_under_it_and_a_label_line_are_not_another_table(targets: list[dict]) -> None:
    # a lone text line, or a "Label:" row, between the line and the table is no table: the unit is kept (and flagged)
    [(value, unit, flags, _)] = _read([["Unit", "gal"], ["Site", "North Plant"], ["Region", "East"],
                                       ["Fuel", "Quantity"], ["Diesel", 100]], targets)
    assert (value, unit) == (100, "gal") and _has("unit_from_document_line", flags)
    [(value, unit, flags, _)] = _read([["Unit", "gal"], ["Prepared by:", "Facilities"], ["Fuel", "Quantity"],
                                       ["Diesel", 100]], targets)
    assert (value, unit) == (100, "gal") and _has("unit_from_document_line", flags)


@pytest.mark.parametrize("rows,hidden", [
    ([["Fuel", "Quantity"], ["Diesel", 100], ["Unit", "gal"]], [[3, 3]]),  # a unit line below the table
    ([["Unit", "gal"], [], ["Fuel", "Quantity"], ["Diesel", 100]], [[1, 1]]),  # a unit line above it
])
def test_a_unit_line_in_a_hidden_row_is_not_used(targets: list[dict], rows: list[list[Any]], hidden: list[list[int]]) -> None:
    assert _read_book(_hidden(rows, hidden), targets)[0][:2] == (100, None)
    assert _read_book(_hidden(rows, []), targets)[0][:2] == (100, "gal")  # the same sheet with the row shown


def test_a_sheet_note_in_a_hidden_row_is_not_used_but_a_shown_one_is(targets: list[dict]) -> None:
    rows = [["All quantities in gallons"], ["Fuel", "Quantity"], ["Diesel", 100]]
    found = _read_book(_hidden(rows, [[1, 1]]), targets)
    assert found[0][:2] == (100, None) and "unit_missing" in found[0][2]
    assert _read_book(_hidden(rows, []), targets)[0][:2] == (100, "gal")
    # a hidden note above a shown note: the shown one is the one the client saw
    rows = [["Units: L"], ["Units: gal"], ["Fuel", "Quantity"], ["Diesel", 100]]
    assert _read_book(_hidden(rows, [[1, 1]]), targets)[0][:2] == (100, "gal")


def test_a_hidden_data_row_is_read_as_before(targets: list[dict]) -> None:
    rows = [["Fuel", "Quantity (gal)"], ["Diesel", 100], ["Diesel", 50]]
    shown = _read_book(_hidden(rows, []), targets)
    hidden = _read_book(_hidden(rows, [[3, 3]]), targets)
    assert [(v, u) for v, u, _, _ in hidden] == [(v, u) for v, u, _, _ in shown] == [(100, "gal"), (50, "gal")]


def test_the_excel_parser_reports_hidden_rows_as_runs(tmp_path: Any) -> None:
    import openpyxl

    from backend.app.adapters.parsers.excel_parser import ExcelParser

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "S"
    for row in (["Unit", "gal"], ["a", 1], ["b", 2], ["c", 3], ["Fuel", "Quantity"], ["Diesel", 100]):
        sheet.append(row)
    for number in (1, 3, 4):
        sheet.row_dimensions[number].hidden = True
    book.create_sheet("Plain").append(["x", 1])
    path = tmp_path / "hidden.xlsx"
    book.save(path)
    output = ExcelParser().parse(path, "DOC-1", "R")
    assert output["hidden_rows"] == {"S": [[1, 1], [3, 4]]}
    # an unhidden workbook adds nothing
    book2 = openpyxl.Workbook()
    book2.active.append(["x", 1])
    book2.save(tmp_path / "plain.xlsx")
    assert "hidden_rows" not in ExcelParser().parse(tmp_path / "plain.xlsx", "DOC-1", "R")


def test_a_real_workbook_with_a_hidden_unit_row_reads_no_unit(tmp_path: Any, targets: list[dict]) -> None:
    import openpyxl

    from backend.app.adapters.parsers.excel_parser import ExcelParser

    for hide, expected in ((True, None), (False, "gal")):
        book = openpyxl.Workbook()
        sheet = book.active
        for row in (["Unit", "gal"], [], ["Fuel", "Quantity"], ["Diesel", 100]):
            sheet.append(row)
        sheet.row_dimensions[1].hidden = hide
        path = tmp_path / f"u{hide}.xlsx"
        book.save(path)
        assert _read_book(ExcelParser().parse(path, "DOC-1", "R"), targets)[0][:2] == (100, expected)


# --- review follow-ups: header blocks of label and value lines are not another table -------------------------------------

GAS_TABLE = [["Bill Date", "Read Date", "Days", "Usage", "Amount ($)"], ["2025-02-03", "2025-01-31", 31, 812, "$905.12"]]


@pytest.mark.parametrize("block", [
    [["Unit", "therms"], ["Customer Name", "Example Corp"], ["Account Number", "0123-4567"]],  # HB2
    [["Unit", "therms"], ["Site", "HQ"], ["Period", "2025"]],  # HB3
    [["Unit", "therms"], ["Customer", "Example Corp"], ["Account", "0123-4567"], ["Tank", "T-500"],
     ["Period", "2025"], ["Date", "2025-04-05"]],  # HB4/HB5
    [["Unit", "therms"], ["Prepared by", "Facilities"], ["Date", "2025-04-05"]],  # HB6
    [["Unit", "therms"], ["Customer", "Example Corp"], ["Account", "123456789"], ["Meter", "55012"]],  # HB10
    [["Unit", "therms"], ["Customer", "Example Corp"], ["Account", 123456789], ["Meter", 55012]],  # HB10, numeric cells
    [["Unit", "therms"], ["Customer", "Example Corp"], ["Account", "1234"], ["Year", "2025"]],  # HB11
])
def test_a_block_of_label_and_value_lines_is_not_another_table(targets: list[dict], block: list[list[Any]]) -> None:
    found = _read(block + [[]] + GAS_TABLE, targets)
    assert found[0][1] == "MMBtu" and _has("unit_from_document_line", found[0][2])  # 812 therms x 0.1 = 81.2 MMBtu
    assert found[0][0] == pytest.approx(81.2, rel=1e-12)


@pytest.mark.parametrize("rows", [
    [["Unit", "L"], ["Tank", "Capacity"], ["T-1", 9000], ["Fuel", "Quantity"], ["Diesel", 100]],  # id in the first cell
    [["Unit", "L"], ["Tank", "Capacity", "Site"], ["Main", 9000, "HQ"], ["Fuel", "Quantity"], ["Diesel", 100]],  # 3 columns
    [["Unit", "L"], ["Month", "Use"], ["Jan", 5], ["Feb", 6], ["Fuel", "Quantity"], ["Diesel", 100]],  # 2 rows of figures
    [["Unit", "L"], ["Month", "Price"], ["Jan", 2.10], ["Feb", 2.15], ["Fuel", "Quantity"], ["Diesel", 100]],  # WR5
])
def test_a_real_table_between_still_breaks_the_section(targets: list[dict], rows: list[list[Any]]) -> None:
    _no_unit(_read(rows, targets), 100)


# --- a quantity that was not used is not usage ---------------------------------------------------------------------------

def _values(book: dict[str, Any], targets: list[dict]) -> list[Any]:
    outcome = StationaryCombustionExtractor().extract(book, targets, "EV-1")
    return [c["normalized_value"] for c in outcome.candidates
            if c["field_name"] == "activity_quantity" and c["normalized_value"] is not None]


@pytest.mark.parametrize("header", ["Budgeted gallons", "Gallons ordered", "Planned quantity (gal)", "Forecast gal",
                                    "Gallons budget"])
def test_a_two_column_header_for_a_quantity_not_used_is_not_read(targets: list[dict], tmp_path: Any, header: str) -> None:
    import csv

    import openpyxl

    from backend.app.adapters.parsers.csv_parser import CsvParser
    from backend.app.adapters.parsers.excel_parser import ExcelParser

    rows = [["Fuel", header], ["Diesel", 100]]
    assert _values(_book(("S", rows)), targets) == []
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    book.save(tmp_path / "t.xlsx")
    assert _values(ExcelParser().parse(tmp_path / "t.xlsx", "DOC-1", "R"), targets) == []
    with (tmp_path / "t.csv").open("w", newline="") as handle:
        csv.writer(handle).writerows(rows)
    assert _values(CsvParser().parse(tmp_path / "t.csv", "DOC-1", "R"), targets) == []
    # the same table with a used quantity still reads
    assert _read([["Fuel", "Gallons used"], ["Diesel", 100]], targets)[0][:2] == (100, "gal")


def test_hidden_rows_are_limited_to_the_rows_a_stopped_read_took(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import openpyxl

    from backend.app.adapters.parsers import excel_parser

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "S"
    for number in range(1, 9):
        sheet.append(["r", number])
        sheet.row_dimensions[number].hidden = number in (2, 3, 7)
    book.create_sheet("Later").append(["x", 1])
    book.save(tmp_path / "w.xlsx")
    monkeypatch.setattr(excel_parser, "MAX_XLSX_CELLS", 10)  # 5 rows of 2 cells, then the read stops
    output = excel_parser.ExcelParser().parse(tmp_path / "w.xlsx", "DOC-1", "R")
    assert output.get("partial") is True
    assert output["hidden_rows"] == {"S": [[2, 3]]}  # row 7 was not read; the later sheet was not read at all


@pytest.mark.parametrize("header", ["Estimated gallons", "Gallons (estimated)", "Est. gallons", "Gallons est"])
def test_a_two_column_estimated_quantity_is_read_and_flagged(targets: list[dict], tmp_path: Any, header: str) -> None:
    # A utility's estimated read is billed usage: it stays in the document, for a person to confirm.
    import openpyxl

    from backend.app.adapters.parsers.excel_parser import ExcelParser

    rows = [["Fuel", header], ["Diesel", 100]]
    for found in (_read(rows, targets),):
        assert found[0][:2] == (100, "gal") and "estimated_quantity" in found[0][2]
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    book.save(tmp_path / "t.xlsx")
    found = _read_book(ExcelParser().parse(tmp_path / "t.xlsx", "DOC-1", "R"), targets)
    assert found[0][:2] == (100, "gal") and "estimated_quantity" in found[0][2]
    assert "estimated_quantity" not in INFORMATIONAL_FLAGS  # bulk accept leaves it to a person
    # the same header without the word carries no such flag
    assert "estimated_quantity" not in _read([["Fuel", "Gallons used"], ["Diesel", 100]], targets)[0][2]
    assert "estimated_quantity" not in _read([["Fuel", "Best gallons"], ["Diesel", 100]], targets)[0][2]  # "best" is no est


# --- C4: estimated / planned quantity headers on tables of three or more columns ---------------------------------------

@pytest.mark.parametrize("header", ["Estimated gallons", "Gallons (estimated)", "Est. gallons"])
def test_a_wide_table_estimated_quantity_is_read_and_flagged(targets: list[dict], header: str) -> None:
    found = _read([["Site", "Fuel", header, "Period"], ["North", "Diesel", 100, "2025-01"]], targets)
    assert found[0][:2] == (100, "gal")  # the number and unit as printed, nothing converted
    assert "estimated_quantity" in found[0][2]
    assert "planned_quantity" not in found[0][2]


@pytest.mark.parametrize("header", ["Budgeted gallons", "Gallons ordered", "Planned quantity (gal)", "Forecast gal",
                                    "Gallons budget"])
def test_a_wide_table_planned_quantity_is_read_and_flagged_not_informational(targets: list[dict], header: str) -> None:
    found = _read([["Site", "Fuel", header], ["North", "Diesel", 100]], targets)
    assert found[0][:2] == (100, "gal")  # read as before: no number moves
    assert "planned_quantity" in found[0][2]
    assert "estimated_quantity" not in found[0][2]
    assert "planned_quantity" not in INFORMATIONAL_FLAGS  # bulk accept leaves it to a person


def test_a_wide_table_with_a_used_column_beside_a_budget_column_reads_the_used_one_unflagged(targets: list[dict]) -> None:
    found = _read([["Site", "Fuel", "Gallons used", "Budgeted gallons"], ["North", "Diesel", 100, 150]], targets)
    assert len(found) == 1 and found[0][:2] == (100, "gal")
    assert "planned_quantity" not in found[0][2] and "estimated_quantity" not in found[0][2]


def test_wide_table_headers_without_the_words_carry_no_such_flag(targets: list[dict]) -> None:
    for header in ("Gallons used", "Best gallons", "Gallons"):
        flags = _read([["Site", "Fuel", header], ["North", "Diesel", 100]], targets)[0][2]
        assert "estimated_quantity" not in flags and "planned_quantity" not in flags


def test_two_column_behaviour_is_unchanged(targets: list[dict]) -> None:
    assert "estimated_quantity" in _read([["Fuel", "Estimated gallons"], ["Diesel", 100]], targets)[0][2]
    assert _values(_book(("S", [["Fuel", "Budgeted gallons"], ["Diesel", 100]])), targets) == []  # still refused, not read


# --- C2: a unit line does not reach a table across another table with no heading row or a year heading ------------------

_DIESEL = [["Fuel", "Quantity"], ["Diesel", 100]]


@pytest.mark.parametrize("rows", [
    # WR1: two id rows with a plain figure, no heading row
    [["Unit", "lb"], ["T-1", 9000], ["T-2", 9500]] + _DIESEL,
    # WR2: a heading row whose digit cells are only years
    [["Unit", "L"], ["Year", 2024, 2025], ["Tank capacity", 9000, 9500]] + _DIESEL,
    [["Unit", "gal"], ["Meter", "2024", "2025"], ["M-1", 100, 120]] + _DIESEL,
    # WR4: a footer unit line directly above another table's heading row
    [*_DIESEL, [], ["Unit", "lb"], ["Tank", "Capacity"], ["T-1", 9000]],
    # months listed under the unit line with no heading
    [["Unit", "gal"], ["Jan", 5], ["Feb", 6]] + _DIESEL,
])
def test_a_unit_line_does_not_reach_across_another_table_with_no_heading_or_a_year_heading(
        targets: list[dict], rows: list[list[Any]]) -> None:
    _no_unit(_read(rows, targets), 100)  # was 100 with the other table's unit, flagged; now 100 and unit_missing


@pytest.mark.parametrize("rows", [
    # WR3 stays refused
    [["Unit", "L"], ["Tank", "Capacity"], ["T-1", 9000]] + _DIESEL,
    # a unit line directly above its table
    [["Unit", "gal"]] + _DIESEL,
    # one row is not a table
    [["Unit", "gal"], ["T-1", 9000]] + _DIESEL,
    # label and value lines (HB7/HB8 style) are not a table
    [["Unit", "gal"], ["Customer", "Example Corp"], ["Account", "0123-4567"], ["City", "Springfield"]] + _DIESEL,
])
def test_the_c2_controls_keep_their_results(targets: list[dict], rows: list[list[Any]]) -> None:
    found = _read(rows, targets)
    assert len(found) == 1 and found[0][0] == 100
    if rows[1][0] == "Tank":
        assert found[0][1] is None  # WR3: refused
    else:
        assert found[0][1] == "gal" and any(_has("unit_from_document_line", f) for f in (found[0][2], found[0][3]))


def test_a_unit_line_below_a_table_still_applies_to_its_own_rows(targets: list[dict]) -> None:
    # the rows between the record and the unit line are the table's own, never "another table"
    found = _read([["Fuel", "Quantity"], ["Diesel", 10], ["Kerosene", 20], ["Propane", 30], ["Unit", "gal"]], targets)
    assert [f[:2] for f in found] == [(10, "gal"), (20, "gal"), (30, "gal")]


# --- C3: a two-row header takes its unit from the cell above the quantity header -----------------------------------------

_GAS_ROW = ["2025-01-31", 31, 812]


def test_a_super_header_unit_over_the_quantity_header_is_taken_and_flagged(targets: list[dict]) -> None:
    found = _read([["Natural gas usage"], ["Billing", "", "Consumption (therms)"], ["Read Date", "Days", "Usage"], _GAS_ROW],
                  targets)
    assert len(found) == 1
    value, unit, q_flags, u_flags = found[0]
    assert value == pytest.approx(81.2, rel=1e-12) and unit == "MMBtu"
    # 812 therms x 0.1 MMBtu/therm = 81.2 MMBtu, flagged for a person (not informational)
    assert "unit_from_document_line" in q_flags and "unit_from_document_line" in u_flags
    assert "unit_missing" not in q_flags
    assert "unit_from_document_line" not in INFORMATIONAL_FLAGS


def test_a_super_header_unit_for_a_liquid_fuel(targets: list[dict]) -> None:
    found = _read([["Billing", "", "Consumption (gal)"], ["Site", "Fuel", "Usage"], ["North", "Diesel", 100]], targets)
    assert found[0][:2] == (100, "gal") and "unit_from_document_line" in found[0][2]


def test_a_super_header_unit_that_cannot_be_the_fuels_is_not_taken(targets: list[dict]) -> None:
    # natural gas takes energy or gas-volume units, never gallons
    found = _read([["Natural gas usage"], ["Billing", "", "Consumption (gal)"], ["Read Date", "Days", "Usage"], _GAS_ROW],
                  targets)
    _no_unit(found, 812)
    assert "unit_from_document_line" not in found[0][2]


_C3_HEAD = ["Site", "Fuel", "Usage"]
_C3_ROW = ["North", "Diesel", 100]


def test_the_quantity_headers_own_unit_wins_over_the_cell_above(targets: list[dict]) -> None:
    found = _read([["Billing", "", "Consumption (L)"], ["Site", "Fuel", "Usage (gal)"], _C3_ROW], targets)
    assert found[0][:2] == (100, "gal") and "unit_from_document_line" not in found[0][2]


@pytest.mark.parametrize("rows", [
    [["Billing", "", "Consumption (gal)"], [], _C3_HEAD, _C3_ROW],  # a blank row between is not a two-row header
    [["x", 5, "Quantity (gal)"], _C3_HEAD, _C3_ROW],  # a row with a figure above is not a header
    [["Quantity (gal)", "", ""], _C3_HEAD, _C3_ROW],  # not in the quantity's column
    [["", "", "Consumption"], _C3_HEAD, _C3_ROW],  # text with no unit above
])
def test_the_c3_controls_read_no_unit_as_before(targets: list[dict], rows: list[list[Any]]) -> None:
    _no_unit(_read(rows, targets), 100)
@pytest.mark.parametrize("header", ["Unplanned generator use (gal)", "Unbudgeted gallons", "Gallons reordered"])
def test_actual_use_headers_that_contain_a_planned_word_are_not_flagged(targets: list[dict], header: str) -> None:
    found = _read([["Site", "Fuel", header], ["North", "Diesel", 100]], targets)
    assert found[0][:2] == (100, "gal") and "planned_quantity" not in found[0][2]


# --- review fixes: a unit line below a table never counts the table's own rows; label lines are no table ---------------

def _csv_read(rows: list[list[Any]], targets: list[dict], tmp_path: Any) -> Any:
    import csv

    from backend.app.adapters.parsers.csv_parser import CsvParser

    with (tmp_path / "t.csv").open("w", newline="") as handle:
        csv.writer(handle).writerows(rows)
    return _read_book(CsvParser().parse(tmp_path / "t.csv", "DOC-1", "R"), targets)


_OWN_ROWS = [
    # a usage history with a footer unit line: every row keeps the unit (812/700/650 therms)
    [["Read Date", "Days", "Usage"], ["2025-01-31", 31, 812], ["2025-02-28", 28, 700], ["2025-03-31", 31, 650],
     ["Units", "therms"]],
    [["Natural gas usage"], ["Meter", "Usage"], ["M-1", 10], ["M-2", 20], ["M-3", 30], ["Units", "therms"]],
    [["Site", "Fuel", "Quantity"], ["S-1", "Diesel", 10], ["S-2", "Diesel", 20], ["S-3", "Diesel", 30], ["Unit", "gal"]],
    [["Date", "Fuel", "Quantity"], ["2025-01-05", "Diesel", 10], ["2025-02-05", "Diesel", 20],
     ["2025-03-05", "Diesel", 30], ["Unit", "gal"]],
    [["Month", "Fuel", "Quantity"], ["Jan", "Diesel", 10], ["Feb", "Diesel", 20], ["Mar", "Diesel", 30], ["Unit", "gal"]],
]


@pytest.mark.parametrize("rows", _OWN_ROWS)
def test_a_unit_line_below_a_table_keeps_its_unit_on_every_row_of_that_table(
        targets: list[dict], rows: list[list[Any]], tmp_path: Any) -> None:
    for found in (_read(rows, targets), _csv_read(rows, targets, tmp_path)):
        assert len(found) == 3
        assert all(f[1] is not None and "unit_missing" not in f[2] for f in found)  # none loses its unit
        assert all("unit_from_document_line" in f[2] or "unit_from_sheet_note" in f[2] for f in found)


def test_label_lines_with_digits_are_not_a_headingless_table(targets: list[dict]) -> None:
    found = _read([["Unit", "gal"], ["PO 4471", 2025], ["PO 4472", 2025]] + _DIESEL, targets)
    assert found[0][:2] == (100, "gal") and "unit_from_document_line" in found[0][2]


# --- review fixes (C3): the unit found is judged, not the raw words; ties, other fuels, titles and conflicts ----------------

_GAS = ["Natural gas usage"]
_GAS_HEAD = ["Read Date", "Days", "Usage"]


@pytest.mark.parametrize("cell", ["Gallons delivered", "Usage in gallons", "Consumption (gal)"])
def test_words_plus_a_unit_that_cannot_be_natural_gas_give_no_unit(targets: list[dict], cell: str) -> None:
    found = _read([_GAS, ["Billing", "", cell], _GAS_HEAD, _GAS_ROW], targets)
    _no_unit(found, 812)
    assert "unit_from_document_line" not in found[0][2]


def test_energy_in_kwh_over_diesel_gives_no_unit(targets: list[dict]) -> None:
    _no_unit(_read([["Billing", "", "Energy in kWh"], ["Site", "Fuel", "Usage"], ["North", "Diesel", 100]], targets), 100)


def test_words_plus_a_fitting_unit_are_taken(targets: list[dict]) -> None:
    found = _read([_GAS, ["Billing", "", "Usage in therms"], _GAS_HEAD, _GAS_ROW], targets)
    assert found[0][0] == pytest.approx(81.2, rel=1e-12) and found[0][1] == "MMBtu"
    assert "unit_from_document_line" in found[0][2]


def test_side_by_side_super_headers_with_tied_quantity_columns_give_no_unit(targets: list[dict]) -> None:
    _no_unit(_read([["", "Natural gas (therms)", "Electricity (kWh)"], ["Month", "Usage", "Usage"],
                    ["2025-01", 812, 5000]], targets), 5000)
    found = _read([["", "", "Diesel (gal)", "", "Propane (L)", ""], ["Site", "Fuel", "Qty", "Cost", "Qty", "Cost"],
                   ["North", "Diesel", 100, 350, 200, 180]], targets)
    assert len(found) == 1 and found[0][1] is None and "unit_from_document_line" not in found[0][2]


def test_a_cell_above_that_names_another_fuel_gives_no_unit(targets: list[dict]) -> None:
    _no_unit(_read([["Billing", "", "Propane (gal)"], ["Site", "Fuel", "Usage"], ["North", "Diesel", 100]], targets), 100)


@pytest.mark.parametrize("rows", [
    [["", "", "Fuel report (litres)"], ["Site", "Fuel", "Quantity"], ["North", "Diesel", 100]],  # a sheet title
    [["T-1", "Large (gal)"], ["Fuel", "Quantity"], ["Diesel", 100]],  # an earlier table's data row
    [["Billing", "", "Rate per therm"], ["Site", "Fuel", "Usage"], ["North", "Diesel", 100]],
])
def test_a_title_or_data_row_or_rate_above_gives_no_unit(targets: list[dict], rows: list[list[Any]]) -> None:
    _no_unit(_read(rows, targets), 100)


def test_a_unit_line_and_a_different_super_header_unit_take_neither(targets: list[dict]) -> None:
    found = _read([_GAS, ["Unit", "therms"], ["Billing", "", "Consumption (CCF)"], _GAS_HEAD, _GAS_ROW], targets)
    _no_unit(found, 812)
    assert "unit_from_document_line" not in found[0][2]


# --- A4: an actual-quantity column is read before a planned or estimated one --------------------------------------------

@pytest.mark.parametrize("head, row, expected", [
    (["Site", "Fuel", "Actual gallons", "Budget gallons"], ["North", "Diesel", 100, 150], 100),
    (["Site", "Fuel", "Budget gallons", "Actual gallons"], ["North", "Diesel", 150, 100], 100),
    (["Site", "Fuel", "Actual gallons", "Estimated gallons"], ["North", "Diesel", 100, 150], 100),
    (["Site", "Fuel", "Forecast gallons", "Gallons used"], ["North", "Diesel", 150, 100], 100),
    (["Site", "Fuel", "Gallons ordered", "Gallons delivered", "Planned gallons"], ["North", "Diesel", 90, 100, 150], 100),
])
def test_the_actual_column_is_read_beside_a_planned_or_estimated_one(
        targets: list[dict], head: list[str], row: list[Any], expected: float) -> None:
    found = _read([head, row], targets)
    assert len(found) == 1 and found[0][:2] == (expected, "gal")  # 100 gal, never the 150 (budget/forecast/estimate)
    assert "planned_quantity" not in found[0][2] and "estimated_quantity" not in found[0][2]


def test_only_planned_or_estimated_columns_are_read_and_flagged_as_before(targets: list[dict]) -> None:
    found = _read([["Site", "Fuel", "Budgeted gallons", "Forecast gallons"], ["North", "Diesel", 100, 150]], targets)
    assert found[0][0] == 150 and "planned_quantity" in found[0][2]  # today's pick (the last of equal score), flagged
    found = _read([["Site", "Fuel", "Estimated gallons"], ["North", "Diesel", 100]], targets)
    assert found[0][:2] == (100, "gal") and "estimated_quantity" in found[0][2]


# --- A4 review: columns that are never usage; one actual column only; other fuels --------------------------------------

def _row(heads: list[str], vals: list[Any], fuel: str = "Diesel") -> list[list[Any]]:
    return [["Site", "Fuel", *heads], ["North", fuel, *vals]]


@pytest.mark.parametrize("heads, vals, value, flag", [
    # the reviewer's C2 table: a budget was read and flagged; it is never moved to a variance, running total or other period
    (["Actual gallons", "Variance (gal)", "Budget gallons"], [160, 10, 150], 160, None),
    (["Variance (gal)", "Budget gallons"], [10, 150], 150, "planned_quantity"),
    (["Actual gallons", "Over/(under) gal", "Budget gallons"], [160, 10, 150], 160, None),
    (["Actual gallons", "Actual YTD gallons", "Budget gallons"], [100, 900, 150], 100, None),
    (["YTD gallons", "Budget gallons"], [900, 150], 150, "planned_quantity"),
    (["Actual gallons", "Prior year gallons", "Budget gallons"], [100, 90, 150], 100, None),
    (["Estimated usage (gal)", "Prior year (gal)"], [150, 90], 150, "estimated_quantity"),
    (["Propane gallons", "Diesel gallons (estimated)"], [300, 100], 100, "estimated_quantity"),
    # the reviewer's I5 table: columns that were wrongly read as usage by position
    (["Actual gallons", "Budget gallons", "Variance (gal)"], [160, 150, 10], 160, None),
    (["Actual gallons", "Difference (gal)", "Budget gallons"], [160, 10, 150], 160, None),
    (["Budget gallons", "Target gallons"], [150, 140], 150, "planned_quantity"),
    (["Budget gallons", "Remaining gallons"], [150, 50], 150, "planned_quantity"),
    (["Budget gallons", "% of budget"], [150, 80], 150, "planned_quantity"),
    (["Estimated use (gal)", "Ending inventory (gal)"], [150, 2000], 150, "estimated_quantity"),
    (["Estimated use (gal)", "On hand (gal)"], [150, 2000], 150, "estimated_quantity"),
    (["Gallons", "Budgeted usage"], [100, 150], 100, None),
    (["Budgeted usage", "Gallons"], [150, 100], 100, None),
])
def test_never_usage_columns_and_the_single_actual_column(
        targets: list[dict], heads: list[str], vals: list[Any], value: float, flag: str | None) -> None:
    found = _read(_row(heads, vals), targets)
    assert len(found) == 1 and found[0][0] == value
    assert ("planned_quantity" in found[0][2]) == (flag == "planned_quantity")
    assert ("estimated_quantity" in found[0][2]) == (flag == "estimated_quantity")


def test_a_budgeted_usage_column_beside_gallons_reads_gallons_with_a_unit(targets: list[dict]) -> None:
    assert _read(_row(["Gallons", "Budgeted usage"], [100, 150]), targets)[0][:2] == (100, "gal")  # was 150, no unit


def test_two_actual_columns_keep_todays_pick_and_flag(targets: list[dict]) -> None:
    found = _read(_row(["Gallons used", "Gallons delivered", "Budget gallons"], [100, 110, 150]), targets)
    assert found[0][0] == 110 and "planned_quantity" not in found[0][2]  # more than one actual: today's pick (highest score)


def test_side_by_side_fuel_columns_each_row_reads_the_column_of_its_own_fuel(targets: list[dict]) -> None:
    rows = [["Site", "Fuel", "Diesel gallons (estimated)", "Propane gallons"],
            ["North", "Diesel", 100, 300], ["South", "Propane", 50, 200]]
    found = _read(rows, targets)
    assert [f[:2] for f in found] == [(100, "gal"), (200, "gal")]  # no row dropped; the Diesel row reads its own column
    assert "estimated_quantity" in found[0][2] and "estimated_quantity" not in found[1][2]


def test_a_row_whose_fuel_no_side_by_side_column_names_keeps_todays_pick_flagged_fuel_column_not_found(targets: list[dict]) -> None:
    rows = [["Site", "Fuel", "Diesel gallons", "Propane gallons"], ["North", "Kerosene", 100, 300]]
    found = _read(rows, targets)
    assert len(found) == 1 and found[0][0] == 300 and "fuel_column_not_found" in found[0][2]


@pytest.mark.parametrize("header, fuels", [
    ("Natural gas (therms)", ["Gas", "Natural gas", "NG", "Nat gas", "Natural Gas - firm"]),
    ("Diesel (gal)", ["Diesel", "Fuel oil #2", "No. 2 fuel oil", "Heating oil", "ULSD", "Red diesel", "Biodiesel B20", "B20",
                      "Off-road diesel", "Dyed diesel", "Gas oil"]),
    ("Fuel oil (gal)", ["Fuel oil #2", "Diesel", "Heating oil", "Kerosene"]),
    ("Propane (gal)", ["Propane", "LPG", "LP gas"]),
    ("Generator diesel (gal)", ["Diesel", "Fuel oil #2"]),
    ("Diesel (gal)", ["Heating oil"]),
])
def test_one_quantity_column_naming_a_fuel_reads_every_row_none_dropped(
        targets: list[dict], header: str, fuels: list[str]) -> None:
    rows = [["Site", "Fuel", header]] + [[f"S-{i}", fuel, 100 + i] for i, fuel in enumerate(fuels)]
    values = _values(_book(("S", rows)), targets)
    assert len(values) == len(fuels)


def test_mobile_diesel_header_reads_biodiesel_rows() -> None:
    from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor

    book = _book(("S", [["Vehicle", "Fuel", "Diesel (gal)"], ["V-1", "Diesel", 100], ["V-2", "B20", 50], ["V-3", "Biodiesel", 40]]))
    out = MobileCombustionExtractor().extract(book, ExtractionTargetService().get_targets_for_canonical_type("CT-S1-MOBFUEL"), "EV-1")
    assert len([c for c in out.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"] is not None]) == 3


@pytest.mark.parametrize("head, value, unit", [
    (["Usage under contract (gal)"], 100, "gal"),
    (["Gallons handed over"], 100, "gal"),
    (["Billed gallons (on-peak + off-peak)"], 100, "gal"),
    (["Gallons", "Consumption % renewable"], 100, "gal"),
])
def test_usage_headers_with_weak_or_plain_words_are_read(targets: list[dict], head: list[str], value: float, unit: str) -> None:
    vals = [value] + ([20] if len(head) == 2 else [])
    assert _read(_row(head, vals), targets)[0][:2] == (value, unit)


def test_a_strong_not_usage_word_alone_is_no_usage(targets: list[dict]) -> None:
    found = StationaryCombustionExtractor().extract(_book(("S", _row(["Gallons to date"], [900]))), targets, "EV-1")
    assert [c["normalized_value"] for c in found.candidates if c["field_name"] == "activity_quantity"] == [None]


def _elec(rows: list[list[Any]]) -> list[dict]:
    from backend.app.services.electricity_extractor import ElectricityExtractor

    out = ElectricityExtractor().extract(_book(("S", rows)), ExtractionTargetService().get_targets_for_canonical_type("CT-S2-ELEC"), "EV-1")
    return [c for c in out.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"] is not None]


def test_time_of_use_columns_without_a_total_are_summed_and_flagged() -> None:
    # 2000 + 3000 = 5000 kWh = 5 MWh
    found = _elec([["Account", "Month", "On-peak kWh", "Off-peak kWh"], ["A-1", "2025-01", 2000, 3000],
                   ["A-1", "2025-02", 1500.5, 2500.25]])
    assert [float(c["normalized_value"]) for c in found] == [pytest.approx(5, rel=1e-12), pytest.approx(4.00075, rel=1e-12)]
    assert all("summed_time_of_use" in c["validation_flags"] for c in found)
    assert "summed_time_of_use" not in INFORMATIONAL_FLAGS


def test_a_total_column_is_read_as_before_and_not_flagged_summed() -> None:
    found = _elec([["Account", "Month", "On-peak kWh", "Off-peak kWh", "Total kWh"], ["A-1", "2025-01", 2000, 3000, 5000]])
    assert len(found) == 1 and float(found[0]["normalized_value"]) == pytest.approx(5, rel=1e-12)
    assert "summed_time_of_use" not in found[0]["validation_flags"]


@pytest.mark.parametrize("head", ["Billed kWh (on-peak + off-peak)", "Usage net of solar (kWh)"])
def test_electricity_usage_headers_with_a_part_word_are_read(head: str) -> None:
    found = _elec([["Account", "Month", head], ["A-1", "2025-01", 5000]])
    assert len(found) == 1 and float(found[0]["normalized_value"]) == pytest.approx(5, rel=1e-12)
    assert "summed_time_of_use" not in found[0]["validation_flags"]


@pytest.mark.parametrize("head, expected, flag", [
    (["Estimated kWh", "On-peak kWh"], 5000, "estimated_quantity"),
    (["Budget kWh", "Solar kWh"], 5000, "planned_quantity"),
    (["Actual kWh", "Budget kWh"], 5000, None),
])
def test_electricity_columns(head: list[str], expected: float, flag: str | None) -> None:
    from backend.app.services.electricity_extractor import ElectricityExtractor

    book = _book(("S", [["Account", "Month", *head], ["A-1", "2025-01", 5000, 2000 if "On-peak kWh" in head else 5200]]))
    elec = ExtractionTargetService().get_targets_for_canonical_type("CT-S2-ELEC")
    out = ElectricityExtractor().extract(book, elec, "EV-1")
    quantity = [c for c in out.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"] is not None]
    assert len(quantity) == 1 and float(quantity[0]["raw_value"]) == expected
    assert ((flag or "") in quantity[0]["validation_flags"]) if flag else not (
        {"planned_quantity", "estimated_quantity"} & set(quantity[0]["validation_flags"]))


# --- round 4: blank time-of-use parts, usage words, mixed units, other readers --------------------------------------------

def _tou_months(on_peak: list[Any], off_peak: list[Any], heads: tuple[str, str] = ("On-peak kWh", "Off-peak kWh")) -> list[dict]:
    rows = [["Account", "Month", *heads]] + [["A-1", f"2025-{i + 1:02d}", a, b] for i, (a, b) in enumerate(zip(on_peak, off_peak))]
    return _elec(rows)


@pytest.mark.parametrize("blank", ["", "-", "\u2014", "N/A", "n/a", "*", "--"])
@pytest.mark.parametrize("where", ["on_peak", "off_peak"])
def test_a_blank_or_dash_time_of_use_part_is_zero_and_no_month_is_lost(blank: str, where: str) -> None:
    on_peak, off_peak = [2000, 2100, 2200, 2300], [3000, 3100, 3200, 3300]
    (on_peak if where == "on_peak" else off_peak)[2] = blank  # month 3, the middle of the table
    found = _tou_months(on_peak, off_peak)
    # 2000+3000, 2100+3100, then the one printed part alone (3200 or 2200), then 2300+3300 (kWh -> MWh)
    third = 3200 if where == "on_peak" else 2200
    assert [float(c["normalized_value"]) for c in found] == [
        pytest.approx(v / 1000, rel=1e-12) for v in (5000, 5200, third, 5600)]
    assert all("summed_time_of_use" in c["validation_flags"] for c in found)


def test_a_row_with_every_time_of_use_part_blank_ends_the_table() -> None:
    assert len(_tou_months([2000, "", 2200], [3000, "", 3200])) == 1


@pytest.mark.parametrize("heads", [("On-peak usage (kWh)", "Off-peak usage (kWh)"), ("Billed on-peak kWh", "Billed off-peak kWh")])
def test_time_of_use_headers_with_a_usage_word_are_parts_too(heads: tuple[str, str]) -> None:
    found = _tou_months([2000], [3000], heads)
    assert len(found) == 1 and float(found[0]["normalized_value"]) == pytest.approx(5, rel=1e-12)
    assert "summed_time_of_use" in found[0]["validation_flags"]


def test_time_of_use_parts_in_kwh_and_mwh_are_converted_and_summed() -> None:
    found = _tou_months([2000], [3], ("On-peak kWh", "Off-peak MWh"))  # 2000 kWh + 3 MWh = 5000 kWh = 5 MWh
    assert len(found) == 1 and float(found[0]["normalized_value"]) == pytest.approx(5, rel=1e-12)
    assert "summed_time_of_use" in found[0]["validation_flags"]


def test_a_demand_column_beside_time_of_use_parts_is_not_summed() -> None:
    found = _elec([["Account", "Month", "On-peak kWh", "Off-peak kWh", "On-peak demand (kW)"], ["A-1", "2025-01", 2000, 3000, 40]])
    assert len(found) == 1 and float(found[0]["normalized_value"]) == pytest.approx(5, rel=1e-12)


def test_time_of_use_words_outside_electricity_keep_staging_behaviour(targets: list[dict]) -> None:
    found = _read([["Site", "Fuel", "On-peak gal", "Off-peak gal"], ["North", "Diesel", 10, 20]], targets)
    assert found[0][:2] == (20, "gal") and "summed_time_of_use" not in found[0][2]


def test_fuel_column_not_found_is_not_informational() -> None:
    assert "fuel_column_not_found" not in INFORMATIONAL_FLAGS


def test_a_bare_peak_header_beside_other_time_of_use_parts_is_a_part() -> None:
    for heads, row, total in ((("Peak kWh", "Off-peak kWh"), [2000, 3000], 5), (("Peak kWh", "Off-peak kWh"), [1500, 500], 2)):
        found = _tou_months([row[0]], [row[1]], heads)
        assert len(found) == 1 and float(found[0]["normalized_value"]) == pytest.approx(total, rel=1e-12)
        assert "summed_time_of_use" in found[0]["validation_flags"]
    found = _elec([["Account", "Month", "Peak kWh", "Shoulder kWh", "Off-peak kWh"], ["A-1", "2025-01", 1000, 1500, 2500]])
    assert float(found[0]["normalized_value"]) == pytest.approx(5, rel=1e-12)  # 1000 + 1500 + 2500 = 5000 kWh
    # a demand column is no part
    found = _elec([["Account", "Month", "Peak demand (kW)", "Peak kWh", "Off-peak kWh"], ["A-1", "2025-01", 40, 2000, 3000]])
    assert float(found[0]["normalized_value"]) == pytest.approx(5, rel=1e-12)


@pytest.mark.parametrize("heads", [("Total on-peak kWh", "Total off-peak kWh"),
                                   ("On-peak kWh (all meters)", "Off-peak kWh (all meters)")])
def test_total_or_all_beside_a_time_of_use_word_is_still_a_part(heads: tuple[str, str]) -> None:
    found = _tou_months([2000], [3000], heads)
    assert len(found) == 1 and float(found[0]["normalized_value"]) == pytest.approx(5, rel=1e-12)
    assert "summed_time_of_use" in found[0]["validation_flags"]


def test_a_plain_total_column_beside_parts_is_still_the_total() -> None:
    found = _elec([["Account", "Month", "On-peak kWh", "Off-peak kWh", "Total kWh"], ["A-1", "2025-01", 2000, 3000, 4990]])
    assert float(found[0]["normalized_value"]) == pytest.approx(4.99, rel=1e-12)
    assert "summed_time_of_use" not in found[0]["validation_flags"]


@pytest.mark.parametrize("total, expected_mwh", [(5100, 5.1), (5000, 5)])
def test_a_total_header_naming_the_parts_is_read_beside_them_unflagged(total: int, expected_mwh: float) -> None:
    found = _elec([["Account", "Month", "Billed kWh (on-peak + off-peak)", "On-peak kWh", "Off-peak kWh"],
                   ["A-1", "2025-01", total, 2000, 3000]])
    assert len(found) == 1 and float(found[0]["normalized_value"]) == pytest.approx(expected_mwh, rel=1e-12)
    assert "summed_time_of_use" not in found[0]["validation_flags"]
