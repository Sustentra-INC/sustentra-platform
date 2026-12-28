"""A re-read that finds the same things changes nothing: every decision resolves as it does on one read, one decision
at a time and in random combinations."""

from __future__ import annotations

import copy
import random
from datetime import date
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services import reviewed_evidence as re_
from backend.app.services.electricity_extractor import ElectricityExtractor
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor
from backend.app.services.parser_service import ParserService
from backend.app.services.read_trail import with_read_trail
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.app.services.thermal_extractor import ThermalExtractor

REPO = Path(__file__).resolve().parents[3]
READERS: dict[str, tuple[Any, str, str, str]] = {
    "gas": (StationaryCombustionExtractor, "CT-S1-FUELQTY", "Natural Gas", "therms"),
    "electricity": (ElectricityExtractor, "CT-S2-ELEC", "Electricity", "kWh"),
    "steam": (ThermalExtractor, "CT-S2-THERMAL", "Steam", "MMBtu"),
    "mobile": (MobileCombustionExtractor, "CT-S1-MOBFUEL", "Diesel", "gallons"),
}
SAMPLES = (
    "s1-test-suite/s1-test-suite-converted-inputs/production_inputs/excel/EV-INV-2023-001.csv",
    "s1-test-suite/raw_documents/ocr_png/EV-BLR003-2023-001/EV-BLR003-2023-001.pdf",
    "s1-test-suite/raw_documents/docx/EV-NG-2023-005.docx",
)


def _months(fuel: str, unit: str, blank: int = 0) -> list[list[object]]:
    return [["Month", f"{fuel} Usage ({unit})", "Cost"],
            *[[date(2025, m, 1).strftime("%B %Y"), "" if m == blank else 1000 + m, "$5.00"] for m in range(1, 5)]]


def _tables(fuel: str, unit: str) -> dict[str, list[tuple[str, list[list[object]]]]]:
    dated = [["Start date", "End date", f"Usage ({unit})"],
             *[[f"2025-{m:02d}-01", f"2025-{m:02d}-28", "" if m == 2 else 100] for m in range(1, 5)]]
    return {
        "months under a header": [("Usage", _months(fuel, unit))],
        "a sheet per site": [("North", _months(fuel, unit, blank=2)), ("South", _months(fuel, unit))],
        "same months for two sites": [("Usage", [["Facility", "Fuel", "Start date", "End date", "Quantity", "Unit"],
                                                 *[[site, fuel, f"2025-{m:02d}-01", f"2025-{m:02d}-28", 100, unit]
                                                   for site in ("North", "South") for m in (1, 2)]])],
        "dated with a blank": [("Usage", dated)],
        "one record with no period": [("Usage", [["Facility", "Fuel", "Quantity", "Unit"], ["North", fuel, 500, unit]])],
    }


def _read(kind: str, path: Path) -> list[dict[str, Any]]:
    reader, type_id = READERS[kind][:2]
    parsed = ParserService().parse_document(path, document_id="DOC-1", processing_run_id="RUN-1")
    return reader().extract(parsed, ExtractionTargetService().get_targets_for_canonical_type(type_id), "EV-1").candidates


def _decision(number: int, item: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    read = item.get("normalized_value")
    decision = rng.choice(["accepted", "edited", "rejected"]) if read is not None else "edited"
    return {"review_decision_id": f"rd-{number}", "document_id": item["document_id"], "evidence_id": item["evidence_id"],
            "candidate_id": item["candidate_id"], "field_name": item["field_name"], "decision": decision,
            "reviewed_value": {"accepted": read, "edited": "7"}.get(decision), "reviewed_unit": item.get("unit"),
            "candidate_snapshot": copy.deepcopy(item), "reviewed_at": f"2026-01-01T00:{number:02d}:00+00:00"}


def _resolved(items: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [(r.decision and r.decision["review_decision_id"], r.value_changed, r.reread_changed, len(r.history))
            for r in re_.resolve_decisions(items, reviews)]


def _check(items: list[dict[str, Any]]) -> None:
    rng = random.Random(len(items))
    cases = [[_decision(0, item, rng)] for item in items]
    for _ in range(60):
        chosen = rng.sample(items, min(len(items), rng.choice([2, 3, 6, 12])))
        cases.append([_decision(n, item, rng) for n, item in enumerate(chosen)])
    # the same items stored twice, with every decision made between the two reads
    reread = with_read_trail([{"items": items, "created_at": "2025-01-01T00:00:00+00:00"},
                              {"items": copy.deepcopy(items), "created_at": "2027-01-01T00:00:00+00:00"}])[-1]["items"]
    for reviews in cases:
        assert _resolved(reread, reviews) == _resolved(items, reviews), [(d["candidate_id"], d["decision"]) for d in reviews]


def test_fuel_purchases(tmp_path: Path) -> None:
    path = tmp_path / "fleet.csv"
    path.write_text("Date,Vehicle,Fuel,Gallons\n" + "".join(
        f"2025-01-{day:02d},{vehicle},Diesel,{gallons}\n"
        for day, vehicle, gallons in ((3, "Truck 1", 40), (3, "Truck 2", 40), (9, "Truck 1", ""), (15, "Van", 12))))
    items = _read("mobile", path)
    assert items
    _check(items)


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
@pytest.mark.parametrize("kind", ["gas", "electricity", "steam"])
def test_generated_tables(tmp_path: Path, kind: str, fmt: str) -> None:
    for name, sheets in _tables(*READERS[kind][2:]).items():
        if fmt == "csv" and len(sheets) > 1:
            continue
        path = tmp_path / f"{name}.{fmt}"
        if fmt == "csv":
            path.write_text("".join(",".join(map(str, row)) + "\n" for row in sheets[0][1]))
        else:
            book = openpyxl.Workbook()
            book.remove(book.active)
            for title, rows in sheets:
                sheet = book.create_sheet(title)
                for row in rows:
                    sheet.append([None if v == "" else v for v in row])
            book.save(path)
        items = _read(kind, path)
        assert items, name
        _check(items)


@pytest.mark.parametrize("sample", SAMPLES)
def test_samples(sample: str) -> None:
    items = _read("gas", REPO / sample)
    assert items
    _check(items)
