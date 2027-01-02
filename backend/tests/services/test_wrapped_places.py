"""Only a name or address is placed over two lines. A figure, date or number keeps its note when no single line holds
its quote, and equal rows stay separate records with their own places. Every document is made-up."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import fitz
import pytest

from backend.app.adapters.parsers.pdf_parser import PdfParser
from backend.app.services import ai_first_extraction as af
from backend.app.services.ai_extraction import AiExtraction, AssistOutcome
from backend.app.services.ai_locator import DocumentLine, document_lines
from backend.tests.services.test_ai_first_extraction import GAS, ORG, FakeAI, FakeLedger, rd, rules, settings, targets


def parsed(path: Path, cells: Sequence[tuple[float, float, str]], *, landscape: bool = False) -> dict[str, Any]:
    pdf = fitz.open()
    page = pdf.new_page(width=842, height=595) if landscape else pdf.new_page()
    for x, y, text in cells:
        page.insert_text((x, y), text, fontsize=8)
    pdf.save(path)
    pdf.close()
    return PdfParser().parse(path, "DOC-1", "RUN-1")


def checked(lines: list[DocumentLine], field: str, value_type: str, value: str, quote: str, cited: str,
            unit: str = "") -> af.Value:
    alias = next(line.alias for line in lines if line.text.startswith(cited))
    reading = SimpleNamespace(field_name=field, value=value, quote=quote, line=alias, unit=unit)
    target = {"field_id": field, "value_type": value_type, "expected_units": ["therm"]}
    found = af.check_value(reading, target, lines, lines, lambda line: 0.9, False, "DOC-1", GAS, 1)
    assert isinstance(found, af.Value), found
    return found


@pytest.mark.parametrize(("above", "below", "field", "value_type", "value", "quote", "unit"), [
    ("Gas used this period tier 9", "781 therms at the second rate", "activity_quantity", "quantity", "9 781",
     "tier 9 781 therms", "therm"),
    ("Meter G 7741", "22 days read", "meter_number", "string", "G 7741 22", "Meter G 7741 22", ""),
    ("Account 4402", "118 days of service", "account_number", "string", "4402 118", "Account 4402 118", ""),
    ("Read on March 3,", "2025 readings follow", "service_period_end", "date", "March 3, 2025",
     "Read on March 3, 2025", ""),
    ("Estimate adjustment (1,200)", "therms credited", "activity_quantity", "quantity", "1,200",
     "adjustment (1,200) therms", "therm"),
])
def test_a_figure_date_or_number_from_parts_of_two_lines_stays_not_found(
        tmp_path: Path, above: str, below: str, field: str, value_type: str, value: str, quote: str, unit: str) -> None:
    lines = document_lines(parsed(tmp_path / "s.pdf", [(50, 100, above), (50, 112, below)]))
    assert not checked(lines, field, value_type, value, quote, above, unit).located


@pytest.mark.parametrize("field", ["service_address", "supplier_name", "facility_name"])
def test_a_wrapped_name_or_address_is_placed(tmp_path: Path, field: str) -> None:
    lines = document_lines(parsed(tmp_path / "w.pdf", [
        (50, 100, "Harbor Municipal Gas and"), (330, 101, "Balance forward $0.00"),
        (50, 112, "Heating Cooperative"), (330, 113, "Amount due $6,664.94")]))
    whole = "Harbor Municipal Gas and Heating Cooperative"
    found = checked(lines, field, "string", whole, whole, "Harbor Municipal")
    assert found.located and len(found.source_reference["parser_block_ids"]) == 2


def test_a_short_last_line_is_not_taken_for_writing_up_the_margin(tmp_path: Path) -> None:
    lines = document_lines(parsed(tmp_path / "i.pdf", [(50, 100, "Harbor Municipal Gas Heating"), (50, 112, "Inc")],
                                  landscape=True))
    whole = "Harbor Municipal Gas Heating Inc"
    assert checked(lines, "supplier_name", "string", whole, whole, "Harbor Municipal").located


def test_a_cited_line_that_no_run_covers_places_nothing(tmp_path: Path) -> None:
    lines = document_lines(parsed(tmp_path / "c.pdf", [
        (50, 100, "2450 Harrow Mill Road,"), (50, 112, "Toledo, OH 43607"), (50, 160, "Meter location")]))
    address = "2450 Harrow Mill Road, Toledo, OH 43607"
    assert not checked(lines, "service_address", "string", address, address, "Meter location").located
    assert checked(lines, "service_address", "string", address, address, "Toledo").located


def test_the_box_takes_in_no_other_writing(tmp_path: Path) -> None:
    lines = document_lines(parsed(tmp_path / "b.pdf", [
        (50, 100, "Mail to 12 Oak"), (130, 100, "Amount due for the whole January service period $6,664.94"),
        (50, 112, "Street, Toledo, Ohio, United States, 43607")]))
    found = checked(lines, "service_address", "string", "12 Oak Street, Toledo", "12 Oak Street, Toledo", "Mail to")
    assert found.located
    box = found.source_reference["bounding_box"]
    other = next(line for line in lines if line.text.startswith("Amount due")).source_reference["bounding_box"]
    assert box["x"] + box["width"] <= other["x"] or box["y"] + box["height"] <= other["y"] + 0.2 * other["height"]


# --- rows that print the same figure under one heading -------------------------------------------------------------

def table(path: Path, title: str, rows: Sequence[Sequence[str]]) -> dict[str, Any]:
    cells = [(50.0, 60.0, title)]
    cells += [(50.0 + 100 * c, 90.0 + 12 * r, text) for r, row in enumerate(rows) for c, text in enumerate(row)]
    return parsed(path, cells)


def read_rows(parser_output: dict[str, Any], type_id: str, alias_id: str, kind: str, rows: Sequence[Sequence[str]],
              fields: Sequence[tuple[str, int, str]], figure: int) -> list[dict[str, Any]]:
    """The AI-first read of a table where each value cites its own cell, the figure quoted with its column heading."""

    lines = document_lines(parser_output)
    seen: dict[str, int] = {}
    records = []
    for row in rows[1:]:
        cell = []
        for text in row:
            matching = [line.alias for line in lines if line.text == text]
            cell.append(matching[seen.get(text, 0)])
            seen[text] = seen.get(text, 0) + 1
        records.append({"readings": [
            rd(name, row[c], f"{rows[0][c]} {row[c]}" if c == figure else row[c], cell[c], unit)
            for name, c, unit in fields]})
    reply = {"document_kind": kind, "kind_quote": lines[0].text, "kind_line": "L1", "document_values": [],
             "records": records}
    ruled = rules(type_id, parser_output)
    extraction = AiExtraction(settings=settings(ai_first_types=alias_id), client_factory=lambda s: FakeAI(reply),
                              ledger=FakeLedger())
    outcome = af.AiFirstExtraction(extraction).run(
        parser_output=parser_output, rule_result=ruled, targets=targets(type_id), canonical_type_id=type_id,
        file_name="table.pdf", org_id=ORG, engagement_id="ENG-1", started=None, fallback=lambda: AssistOutcome(ruled))
    return outcome.outcome.result["items"]


STEAM_HEAD = ["Meter", "Energy", "From", "To", "Delivered"]
JAN = ["01/01/2025", "01/31/2025"]
FEB = ["02/01/2025", "02/28/2025"]
STEAM = [("meter_number", 0, ""), ("energy_type", 1, ""), ("service_period_start", 2, ""),
         ("service_period_end", 3, ""), ("activity_quantity", 4, "Mlb")]


@pytest.mark.parametrize("rows", [
    [["ST-1", "Steam", *JAN, "845"], ["ST-2", "Steam", *JAN, "845"], ["ST-3", "Steam", *JAN, "610"]],
    [["ST-1", "Steam", *JAN, "845"], ["ST-1", "Steam", *FEB, "845"]],
])
def test_equal_steam_rows_stay_records_with_their_own_boxes(tmp_path: Path, rows: list[list[str]]) -> None:
    whole = [STEAM_HEAD, *rows]
    output = table(tmp_path / "steam.pdf", "Metro District Energy - Steam Service Statement", whole)
    items = read_rows(output, af.THERMAL_TYPE, "thermal", "thermal_bill", whole, STEAM, 4)
    quantities = [i for i in items if i["field_name"] == "activity_quantity" and i["raw_value"] is not None]
    assert [i["raw_value"] for i in quantities] == [row[4] for row in rows]
    tops = [i["source_reference"]["bounding_box"]["y"] for i in quantities
            if i["source_reference"].get("bounding_box")]
    assert len(tops) == len(set(tops))


def test_equal_refrigerant_amounts_stay_two_records(tmp_path: Path) -> None:
    whole = [["Service Date", "Unit", "Refrigerant", "Added (lb)"],
             ["03/04/2025", "RTU-1", "R-410A", "8.0"], ["03/04/2025", "RTU-2", "R-410A", "8.0"]]
    output = table(tmp_path / "ref.pdf", "Polar Cool Mechanical - Service Invoice", whole)
    items = read_rows(output, af.REFRIGERANT_TYPE, "refrigerant", "service_record", whole,
                      [("service_date", 0, ""), ("equipment_id", 1, ""), ("refrigerant_type", 2, ""),
                       ("refrigerant_added", 3, "lb")], 3)
    added = [i for i in items if i["field_name"] == "refrigerant_added"]
    assert [i["raw_value"] for i in added] == ["8.0", "8.0"]
    assert not any(af.AI_DID_NOT_READ in i["validation_flags"] for i in added)  # the second is not dropped as a repeat
    assert added[0]["source_reference"]["bounding_box"]["y"] < added[1]["source_reference"]["bounding_box"]["y"]
