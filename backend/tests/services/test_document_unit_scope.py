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


def test_7m_a_price_sections_unit_does_not_reach_the_table_after_a_blank_row(targets: list[dict]) -> None:
    found = _read([["Price per unit", 1.1], ["Unit", "therm"], [], ["Fuel", "Quantity"], ["Natural gas", 100]], targets)
    _no_unit(found, 100)


def test_a_unit_line_does_not_cross_into_the_table_of_another_fuel(targets: list[dict]) -> None:
    found = _read([["Unit", "gal"], ["Propane tank"], ["Fuel", "Quantity"], ["Diesel", 100]], targets)
    _no_unit(found, 100)  # the line sits above a section that names another fuel: it is not this table's


def test_a_unit_line_above_a_blank_row_is_not_taken(targets: list[dict]) -> None:
    found = _read([["Unit", "gal"], [], ["Fuel", "Quantity"], ["Diesel", 100]], targets)
    _no_unit(found, 100)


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
    assert "unit_from_document_line" in q_flags and "unit_from_document_line" in u_flags


def test_therms_above_a_natural_gas_table_apply_and_convert(targets: list[dict]) -> None:
    [(value, unit, q_flags, _)] = _read([["Unit", "therms"], ["Fuel", "Quantity"], ["Natural gas", 500]], targets)
    assert value == pytest.approx(50, rel=1e-12)  # 500 therms x 0.1 MMBtu per therm
    assert unit == "MMBtu"
    assert "unit_from_document_line" in q_flags and "unit_converted" in q_flags


def test_a_units_note_a_few_rows_up_in_the_same_block_applies_and_is_flagged(targets: list[dict]) -> None:
    rows = [["Units: gal"], ["Site", "North Plant"], ["Region", "East"], ["Fuel", "Quantity"], ["Diesel", 100]]
    [(value, unit, q_flags, _)] = _read(rows, targets)
    assert (value, unit) == (100, "gal")
    assert "unit_from_document_line" in q_flags  # no longer silent


def test_a_unit_line_on_a_sheet_applies_to_that_sheets_table_only(targets: list[dict]) -> None:
    book = _book(("A", [["Unit", "gal"], ["Fuel", "Quantity"], ["Diesel", 100]]))
    [(value, unit, flags, _)] = _read_book(book, targets)
    assert (value, unit) == (100, "gal") and "unit_from_document_line" in flags


# --- a unit that cannot be the fuel's ----------------------------------------------------------------------------------

@pytest.mark.parametrize(("unit", "fuel"), [("therms", "Diesel"), ("gal", "Natural gas"), ("MMBtu", "Propane")])
def test_a_document_unit_that_cannot_be_the_fuels_is_not_taken(targets: list[dict], unit: str, fuel: str) -> None:
    [(value, got, q_flags, _)] = _read([["Unit", unit], ["Fuel", "Quantity"], [fuel, 100]], targets)
    assert value == 100 and got is None
    assert "document_unit_not_fit" in q_flags and "unit_missing" in q_flags
    assert "unit_from_document_line" not in q_flags


def test_gas_volume_above_a_natural_gas_table_fits(targets: list[dict]) -> None:
    [(value, unit, q_flags, _)] = _read([["Unit", "Mcf"], ["Fuel", "Quantity"], ["Natural gas", 3]], targets)
    assert unit is not None and "document_unit_not_fit" not in q_flags and "unit_from_document_line" in q_flags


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
