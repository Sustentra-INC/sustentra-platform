"""Values printed once in a document's header (or a sheet's title rows) reach every record of a multi-record file.

All names, accounts and numbers here are invented. Expectations are worked by hand from the fixture text.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from backend.app.adapters.parsers.excel_parser import parser_output_from_sheets
from backend.app.services.electricity_extractor import ElectricityExtractor
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")


def _sheet(name: str, rows: list[list[Any]]) -> tuple[str, list[list[tuple[str | None, Any]]]]:
    letters = "ABCDEFGHIJ"
    return name, [[(f"{letters[j]}{i + 1}" if v is not None else None, v) for j, v in enumerate(r)]
                  for i, r in enumerate(rows)]


def _workbook(*sheets: tuple[str, list[list[Any]]]) -> dict[str, Any]:
    return parser_output_from_sheets([_sheet(n, r) for n, r in sheets], parser_name="openpyxl", document_id="DOC-1",
                                     processing_run_id="RUN-1")


def _text(text: str) -> dict[str, Any]:
    return {"document_id": "DOC-1", "pages": [{"page_number": 1, "text": text}],
            "text_blocks": [{"block_id": "b1", "page_number": 1, "text": text, "confidence": None,
                             "bounding_box": None, "source_reference_id": None}],
            "tables": [], "key_value_pairs": [], "source_references": []}


def _measured(lines: list[tuple[str, float, float, float, float]]) -> dict[str, Any]:
    blocks = [{"block_id": f"w{i}", "page_number": 1, "text": t, "confidence": None,
               "bounding_box": {"left": left, "top": top, "width": width, "height": height},
               "source_reference_id": None} for i, (t, left, top, width, height) in enumerate(lines)]
    return {"document_id": "DOC-1", "pages": [], "text_blocks": blocks, "tables": [], "key_value_pairs": [],
            "source_references": []}


def _read(parser_output: dict[str, Any], targets: list[dict]) -> tuple[Any, dict[int, dict[str, dict]]]:
    outcome = StationaryCombustionExtractor().extract(parser_output, targets, "EV-1")
    by_record: dict[int, dict[str, dict]] = {}
    for c in outcome.candidates:
        by_record.setdefault(c["record_index"], {})[c["field_name"]] = c
    return outcome, by_record


HEADER = [["Diesel Fuel Log"], ["Facility", "North Plant"], ["Site Address", "12 Harbor Rd, Tacoma WA"],
          ["Supplier", "Harbor Fuels LLC"], ["Account #", "4417-2290-31"], ["Meter No", "M-5521"], [],
          ["Date", "Equipment", "Product", "Gallons"]]


def test_a_sheets_title_rows_reach_every_record_and_say_where_they_came_from(targets: list[dict]) -> None:
    rows = HEADER + [["2024-03-01", "Gen 1", "Diesel", 120], ["2024-03-09", "Gen 1", "Diesel", 95],
                     ["2024-03-20", "Gen 2", "Diesel", 60]]
    outcome, records = _read(_workbook(("Log", rows)), targets)
    assert outcome.records == 3
    expected = {"facility_name": ("North Plant", "B2"), "service_address": ("12 Harbor Rd, Tacoma WA", "B3"),
                "supplier_name": ("Harbor Fuels LLC", "B4"), "account_number": ("4417-2290-31", "B5"),
                "meter_number": ("M-5521", "B6")}
    for index in (1, 2, 3):
        for field, (value, cell) in expected.items():
            candidate = records[index][field]
            assert candidate["normalized_value"] == value
            assert candidate["carried_from"] == {"scope": "sheet", "label": "From the sheet header", "page_number": None,
                                                 "sheet_name": "Log", "cell_or_range": cell}
            assert candidate["source_reference"]["cell_or_range"] == cell  # the reviewer is taken to the header cell
            assert candidate["validation_flags"] == []  # carried is not a warning, and nothing is accepted here
        # the record's own fields are its own: never marked as carried
        assert "carried_from" not in records[index]["activity_quantity"]
        assert "carried_from" not in records[index]["fuel_type"]
    assert [records[i]["activity_quantity"]["normalized_value"] for i in (1, 2, 3)] == [120, 95, 60]


def test_a_pdf_header_is_carried_with_its_page_and_box(targets: list[dict]) -> None:
    lines = [("Propane Delivery Log", 0.1, 0.05, 0.4, 0.02),
             ("Facility", 0.1, 0.10, 0.1, 0.014), ("Tacoma Terminal", 0.3, 0.10, 0.2, 0.014),
             ("Account No", 0.1, 0.13, 0.1, 0.014), ("8830-1174-562", 0.3, 0.13, 0.2, 0.014),
             ("Date", 0.1, 0.20, 0.1, 0.014), ("Product", 0.3, 0.20, 0.1, 0.014), ("Gallons", 0.5, 0.20, 0.1, 0.014),
             ("2024-05-02", 0.1, 0.23, 0.1, 0.014), ("Propane", 0.3, 0.23, 0.1, 0.014), ("310", 0.5, 0.23, 0.1, 0.014),
             ("2024-05-16", 0.1, 0.26, 0.1, 0.014), ("Propane", 0.3, 0.26, 0.1, 0.014), ("275", 0.5, 0.26, 0.1, 0.014)]
    outcome, records = _read(_measured(lines), targets)
    assert outcome.records == 2
    for index in (1, 2):
        facility = records[index]["facility_name"]
        assert facility["normalized_value"] == "Tacoma Terminal"
        assert facility["carried_from"]["scope"] == "document"
        assert facility["carried_from"]["label"] == "From the document header"
        assert facility["carried_from"]["page_number"] == 1
        box = facility["source_reference"]["bounding_box"]
        assert box["y"] == pytest.approx(0.10, abs=0.001)  # the header's own line, not the record's row
        assert records[index]["account_number"]["normalized_value"] == "8830-1174-562"


def test_text_fuel_log_with_the_header_once(targets: list[dict]) -> None:
    text = ("Diesel Delivery Log\nFacility: North Plant\nSupplier: Harbor Fuels LLC\nAccount No: 4417-2290-31\n"
            "Date    Equipment    Product    Gallons\n03/01/2024    Gen 1    Diesel    120\n03/09/2024    Gen 1    Diesel    95\n")
    _, records = _read(_text(text), targets)
    assert [records[i]["facility_name"]["normalized_value"] for i in (1, 2)] == ["North Plant", "North Plant"]
    assert all(records[i]["facility_name"]["carried_from"]["scope"] == "document" for i in (1, 2))
    assert all(records[i]["account_number"]["carried_from"]["scope"] == "document" for i in (1, 2))


def test_a_fuel_named_once_is_carried_to_rows_with_no_product_column(targets: list[dict]) -> None:
    rows = [["Facility", "North Plant"], ["Fuel Type", "Propane"], [], ["Date", "Tank", "Gallons"],
            ["2024-03-01", "T1", 100], ["2024-03-15", "T1", 80]]
    _, records = _read(_workbook(("Log", rows)), targets)
    for index in (1, 2):
        fuel = records[index]["fuel_type"]
        assert fuel["normalized_value"] == "propane"
        assert fuel["carried_from"]["scope"] == "sheet"
        assert fuel["carried_from"]["cell_or_range"] == "B2"


def test_a_statement_with_the_account_in_the_header_and_a_meter_on_each_row(targets: list[dict]) -> None:
    rows = [["Natural Gas Statement"], ["Account #", "4417-2290-31"], ["Service Address", "4 Dock St, Tacoma WA"], [],
            ["Meter", "Start", "End", "Therms"],
            ["M-1001", "2024-01-01", "2024-01-31", 410], ["M-2002", "2024-01-01", "2024-01-31", 95]]
    outcome, records = _read(_workbook(("Statement", rows)), targets)
    assert outcome.records == 2
    assert [records[i]["meter_number"]["normalized_value"] for i in (1, 2)] == ["M-1001", "M-2002"]
    assert all("carried_from" not in records[i]["meter_number"] for i in (1, 2))  # each meter keeps its own
    for index in (1, 2):
        assert records[index]["account_number"]["normalized_value"] == "4417-2290-31"
        assert records[index]["account_number"]["carried_from"]["cell_or_range"] == "B2"
        assert records[index]["service_address"]["carried_from"]["cell_or_range"] == "B3"


def test_rows_that_disagree_with_the_header_keep_their_own_value_and_say_so(targets: list[dict]) -> None:
    rows = [["Propane Delivery Statement"], ["Facility", "North Plant"], ["Account #", "4417-2290-31"], [],
            ["Date", "Site", "Account", "Product", "Gallons"],
            ["2024-03-01", "North Plant", "4417-2290-31", "Propane", 120],  # agrees: nothing to flag
            ["2024-03-09", "South Yard", "9999-0000-11", "Propane", 95],  # disagrees on both
            ["2024-03-20", None, None, "Propane", 60]]  # prints neither: carried
    _, records = _read(_workbook(("S", rows)), targets)
    first, second, third = records[1], records[2], records[3]
    assert first["facility_name"]["validation_flags"] == [] and "carried_from" not in first["facility_name"]
    assert first["account_number"]["validation_flags"] == []
    assert second["facility_name"]["normalized_value"] == "South Yard"
    assert second["facility_name"]["validation_flags"] == ["differs_from_header"]
    assert second["facility_name"]["header_alternative"]["value"] == "North Plant"
    assert second["facility_name"]["header_alternative"]["source_reference"]["cell_or_range"] == "B2"
    assert second["account_number"]["normalized_value"] == "9999-0000-11"
    assert second["account_number"]["validation_flags"] == ["differs_from_header"]
    assert second["account_number"]["header_alternative"]["value"] == "4417-2290-31"
    assert "carried_from" not in second["facility_name"]
    assert third["facility_name"]["normalized_value"] == "North Plant" and "carried_from" in third["facility_name"]
    assert third["account_number"]["normalized_value"] == "4417-2290-31"


def test_the_same_account_written_with_other_separators_is_not_a_disagreement(targets: list[dict]) -> None:
    rows = [["Account #", "4417-2290-31"], ["Facility", "North Plant"], [],
            ["Date", "Account", "Product", "Gallons"], ["2024-03-01", "4417 2290 31", "Propane", 120],
            ["2024-03-09", "4417229031", "Propane", 90]]
    _, records = _read(_workbook(("S", rows)), targets)
    assert all(records[i]["account_number"]["validation_flags"] == [] for i in (1, 2))


def test_values_printed_nowhere_are_marked_not_printed_and_a_label_with_no_value_is_not_read(targets: list[dict]) -> None:
    rows = [["Date", "Product", "Gallons"], ["2024-03-01", "Propane", 120], ["2024-03-09", "Propane", 90]]
    outcome, records = _read(_workbook(("S", rows)), targets)
    for index in (1, 2):
        for field in ("facility_name", "service_address"):
            assert records[index][field]["raw_value"] is None
            assert records[index][field]["empty_reason"] == "not_printed"
            assert "carried_from" not in records[index][field]
    labelled = [["Facility", "TBD"], ["Account #", "pending"], [], ["Date", "Product", "Gallons"],
                ["2024-03-01", "Propane", 120], ["2024-03-09", "Propane", 90]]
    _, records = _read(_workbook(("S", labelled)), targets)
    assert records[1]["account_number"]["raw_value"] is None
    assert records[1]["account_number"]["empty_reason"] == "not_read"  # the label is there: missed, not unprinted


def test_a_title_above_the_table_means_the_place_may_be_named_so_it_is_not_called_unprinted(targets: list[dict]) -> None:
    rows = [["North Plant - Diesel Log"], [], ["Date", "Product", "Gallons"], ["2024-03-01", "Diesel", 120],
            ["2024-03-09", "Diesel", 90]]
    _, records = _read(_workbook(("S", rows)), targets)
    assert records[1]["facility_name"]["empty_reason"] == "not_read"


def test_a_workbook_still_reads_the_first_table_only_so_no_total_changes(targets: list[dict]) -> None:
    north = [["Facility", "North Plant"], ["Account #", "4417-2290-31"], [], ["Date", "Product", "Gallons"],
             ["2024-03-01", "Diesel", 120], ["2024-03-09", "Diesel", 95]]
    south = [["Facility", "South Yard"], ["Account #", "9000-1111"], [], ["Date", "Product", "Gallons"],
             ["2024-04-01", "Diesel", 50]]
    outcome, records = _read(_workbook(("North", north), ("South", south)), targets)
    assert outcome.records == 2  # as on staging: the second sheet is not read here
    assert [records[i]["activity_quantity"]["normalized_value"] for i in (1, 2)] == [120, 95]
    assert {records[i]["facility_name"]["normalized_value"] for i in (1, 2)} == {"North Plant"}


def test_a_header_read_on_another_sheet_says_so(targets: list[dict]) -> None:
    summary = [["Facility", "North Plant"], ["Account #", "4417-2290-31"]]
    log = [["Date", "Product", "Gallons"], ["2024-03-01", "Diesel", 120], ["2024-03-09", "Diesel", 95]]
    _, records = _read(_workbook(("Info", summary), ("Log", log)), targets)
    carried = records[1]["facility_name"]["carried_from"]
    assert carried["scope"] == "document" and carried["label"] == "From the header of sheet Info"
    assert carried["sheet_name"] == "Info"


def test_an_account_number_is_compared_as_a_whole_number_never_by_a_part(targets: list[dict]) -> None:
    rows = [["Account #", "4417-2290-31"], ["Facility", "North Plant"], [],
            ["Date", "Account", "Product", "Gallons"], ["2024-03-01", "4417-2290-3", "Propane", 120],
            ["2024-03-09", "4417-2290-31", "Propane", 90]]
    _, records = _read(_workbook(("S", rows)), targets)
    assert records[1]["account_number"]["validation_flags"] == ["differs_from_header"]  # a part of it is not it
    assert records[2]["account_number"]["validation_flags"] == []


def test_a_ledger_code_in_an_account_column_does_not_replace_the_header_account(targets: list[dict]) -> None:
    rows = [["Account #", "4417-2290-31"], ["Facility", "North Plant"], [],
            ["Date", "Account", "Product", "Gallons"], ["2024-03-01", "6100 Fuel Expense", "Propane", 120],
            ["2024-03-09", "6100 Fuel Expense", "Propane", 90]]
    _, records = _read(_workbook(("S", rows)), targets)
    for index in (1, 2):
        assert records[index]["account_number"]["normalized_value"] == "4417-2290-31"
        assert records[index]["account_number"]["validation_flags"] == []


def test_a_single_record_document_is_not_marked_carried(targets: list[dict]) -> None:
    rows = [["Facility", "North Plant"], ["Account #", "4417-2290-31"], [], ["Date", "Product", "Gallons"],
            ["2024-03-01", "Diesel", 120]]
    _, records = _read(_workbook(("S", rows)), targets)
    assert records[None]["facility_name"]["normalized_value"] == "North Plant"
    assert all("carried_from" not in c for c in records[None].values())


def test_electricity_meters_carry_the_statement_header(targets: list[dict]) -> None:
    rows = [["Electric Statement"], ["Facility", "North Plant"], ["Account #", "7700-1234"], [],
            ["Meter", "Start", "End", "kWh"],
            ["E-100", "2024-01-01", "2024-01-31", 41000], ["E-200", "2024-01-01", "2024-01-31", 9000]]
    electricity = ExtractionTargetService().get_targets_for_canonical_type("CT-S2-ELEC")
    outcome = ElectricityExtractor().extract(_workbook(("S", rows)), electricity, "EV-1")
    by_record: dict[int, dict[str, dict]] = {}
    for c in outcome.candidates:
        by_record.setdefault(c["record_index"], {})[c["field_name"]] = c
    assert outcome.records == 2
    for index in (1, 2):
        assert by_record[index]["facility_name"]["normalized_value"] == "North Plant"
        assert by_record[index]["facility_name"]["carried_from"]["cell_or_range"] == "B2"
        assert by_record[index]["account_number"]["normalized_value"] == "7700-1234"
    assert [by_record[i]["meter_number"]["normalized_value"] for i in (1, 2)] == ["E-100", "E-200"]
    assert all("carried_from" not in by_record[i]["meter_number"] for i in (1, 2))


def test_hostile_header_values_do_not_break_the_read(targets: list[dict]) -> None:
    huge = "Plant " + "ž" * 5000
    rows = [["Facility", huge], ["Account #", "４４１７-2290-31"], ["Supplier", ""], [], ["Date", "Product", "Gallons"],
            ["2024-03-01", "Diesel", 120], ["2024-03-09", "Diesel", 95]]
    outcome, records = _read(_workbook(("S", rows)), targets)
    assert outcome.records == 2
    assert records[1]["account_number"]["carried_from"]["scope"] == "sheet"
    assert records[2]["account_number"]["raw_value"] == records[1]["account_number"]["raw_value"]
    for field in ("facility_name", "account_number"):
        assert len(records[1][field]["source_reference"]["text_snippet"] or "") <= 300


def test_a_long_log_is_carried_in_reasonable_time(targets: list[dict]) -> None:
    body = [[f"2024-01-{(i % 28) + 1:02d}", "Gen 1", "Diesel", 10 + i] for i in range(1500)]
    started = time.monotonic()
    outcome, records = _read(_workbook(("Log", HEADER + body)), targets)
    assert outcome.records == 1500
    assert records[1500]["facility_name"]["normalized_value"] == "North Plant"
    assert time.monotonic() - started < 20


def test_every_candidate_still_fits_the_contract_schema(targets: list[dict]) -> None:
    schema = json.loads((REPO / "contracts" / "extraction_candidate.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    rows = [["Facility", "North Plant"], ["Account #", "4417-2290-31"], [], ["Date", "Site", "Account", "Product", "Gallons"],
            ["2024-03-01", "North Plant", "4417-2290-31", "Propane", 120],
            ["2024-03-09", "South Yard", "9999-0000-11", "Propane", 95], ["2024-03-20", None, None, "Propane", 60]]
    outcome, _ = _read(_workbook(("S", rows)), targets)
    assert any("carried_from" in c for c in outcome.candidates)
    assert any("header_alternative" in c for c in outcome.candidates)
    assert any("empty_reason" in c for c in outcome.candidates)
    for candidate in outcome.candidates:
        validator.validate(candidate)
