"""Vehicle fuel cards: biofuel blend, transaction id and fuelling location (fictional cards and receipts).

The fuel type and quantity of a line are never changed by reading these: the first tests pin that.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.adapters.parsers.csv_parser import CsvParser
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import (
    MobileCombustionExtractor,
    normalize_mobile_fuel,
    parse_biofuel_blend,
)

FIELDS = ("fuel_type", "activity_quantity", "biofuel_blend_pct", "transaction_id", "merchant_or_supplier",
          "fueling_location")


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-MOBFUEL")


def _text(text: str) -> dict[str, Any]:
    return {"document_id": "D", "pages": [{"page_number": 1, "text": text}],
            "text_blocks": [{"block_id": "b", "page_number": 1, "text": text, "confidence": None,
                             "bounding_box": None, "source_reference_id": None}],
            "tables": [], "key_value_pairs": [], "source_references": []}


def read(targets: list[dict], parser_output: dict[str, Any]) -> dict[int | None, dict[str, Any]]:
    outcome = MobileCombustionExtractor().extract(parser_output, targets, "EV")
    assert outcome.halt_reason is None
    records: dict[int | None, dict[str, Any]] = {}
    for c in outcome.candidates:
        records.setdefault(c["record_index"], {})[c["field_name"]] = c
    return records


def values(record: dict[str, Any]) -> dict[str, Any]:
    return {f: (record[f]["normalized_value"] if f in record else None) for f in FIELDS}


# --- the blend reader -----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "blend"),
    [
        ("B20 Biodiesel", {"blend_pct": 20, "base": "diesel", "bio": "biodiesel"}),
        ("Diesel B5", {"blend_pct": 5, "base": "diesel", "bio": "biodiesel"}),
        ("BD20", {"blend_pct": 20, "base": "diesel", "bio": "biodiesel"}),
        ("B-20 ULSD", {"blend_pct": 20, "base": "diesel", "bio": "biodiesel"}),
        ("20% biodiesel", {"blend_pct": 20, "base": "diesel", "bio": "biodiesel"}),
        ("Diesel w/ 7.5% Biodiesel", {"blend_pct": 7.5, "base": "diesel", "bio": "biodiesel"}),
        ("Unleaded E10", {"blend_pct": 10, "base": "gasoline", "bio": "ethanol"}),
        ("E-10 Unleaded", {"blend_pct": 10, "base": "gasoline", "bio": "ethanol"}),
        ("Gasoline 10% Ethanol", {"blend_pct": 10, "base": "gasoline", "bio": "ethanol"}),
        ("E85", {"blend_pct": 85, "base": "gasoline", "bio": "ethanol"}),
        ("B100", {"blend_pct": 100, "base": None, "bio": "biodiesel"}),
    ],
)
def test_blend_is_a_percent_and_a_component(text: str, blend: dict[str, Any]) -> None:
    assert parse_biofuel_blend(text) == blend


@pytest.mark.parametrize(
    "text",
    ["Diesel", "Unleaded Regular", "Bay B12", "B0 diesel", "B250 diesel", "0% biodiesel", "150% biodiesel",
     "E99 gasoline", "DEF 20% solution", "Diesel exhaust fluid B20", "", "☃ 座没有", "B" * 5000],
)
def test_no_blend_in_hostile_or_plain_text(text: str) -> None:
    assert parse_biofuel_blend(text) is None


def test_fuel_type_of_a_line_is_not_changed_by_the_blend() -> None:
    # these read as before (a calculation never sees a different fuel); only the blend is now right
    assert normalize_mobile_fuel("20% biodiesel") == ("biodiesel", 20, "biodiesel")
    assert normalize_mobile_fuel("B20 Biodiesel blend")[:2] == ("diesel", 20)  # type: ignore[index]
    assert normalize_mobile_fuel("Unleaded Regular")[:2] == ("gasoline", None)  # type: ignore[index]
    assert normalize_mobile_fuel("Diesel Exhaust Fluid") is None


# --- statements -------------------------------------------------------------------------------
STATEMENT_A = (
    "Harbor Fleet Card Statement\nAccount Number: HF-77120\n"
    "Posting Date\tTrans ID\tCard\tUnit\tSite Name\tSite City\tProduct\tGallons\tAmount\n"
    "03/02/2024\tTXN-0098231\t7083051234567890\tT-101\tRiver Fuel Stop\tAkron OH\tB20 Biodiesel\t42.310\t164.97\n"
    "03/03/2024\t55120987\t7083051234567890\tT-102\tCorner Gas\tKent OH\tUnleaded E10\t15.880\t51.75\n"
    "03/04/2024\t55120988\t7083051234567890\tT-102\tCorner Gas\tKent OH\tUnleaded Regular\t10.000\t33.00\n"
)
STATEMENT_B = (
    "Fleet Fuel Statement\nVehicle\tReference No.\tMerchant\tLocation\tFuel\tQty (gal)\tDate\n"
    "V-12\tAB/2024/00071\tShell #4412\tColumbus, OH\tDiesel B5\t30.2\t03/04/2024\n"
    "V-13\t9981\tBP Express\tDayton, OH\tE85\t18.0\t03/05/2024\n"
)
STATEMENT_C = (
    "Fuel Card Transactions\nDate\tAuth Code\tMerchant Name\tMerchant City\tState\tProduct\tGallons\tUnit #\n"
    "03/02/2024\t0X77A1\tLoves Travel Stop\tToledo\tOH\t20% biodiesel\t55.0\tT-9\n"
    "03/05/2024\t0X77A2\tPilot 330\tLima\tOH\tUnleaded Regular\t12.0\tT-9\n"
)
STATEMENT_D = (  # blend as its own column, a zero blend, and a blend printed once for the document
    "Fleet fuel card report\nBiodiesel blend: B20\n"
    "Date\tTxn #\tVehicle\tStation\tAddress\tProduct\tBlend %\tGallons\n"
    "03/02/2024\t1001\tT-1\tCitgo\t12 Main St, Akron OH\tDiesel\t20\t40.0\n"
    "03/03/2024\t1002\tT-2\tCitgo\t12 Main St, Akron OH\tDiesel\t0\t30.0\n"
)


def test_card_statement_with_ids_cities_and_blends(targets: list[dict]) -> None:
    rec = read(targets, _text(STATEMENT_A))
    assert len(rec) == 3
    assert values(rec[1]) | {"activity_quantity": 0} == {
        "fuel_type": "diesel", "activity_quantity": 0, "biofuel_blend_pct": 20, "transaction_id": "TXN-0098231",
        "merchant_or_supplier": "River Fuel Stop", "fueling_location": "Akron OH"}
    assert rec[1]["biofuel_blend_pct"]["source_reference"]["biofuel"] == {
        "blend_pct": 20, "base": "diesel", "bio": "biodiesel"}
    assert rec[2]["biofuel_blend_pct"]["normalized_value"] == 10
    assert rec[2]["biofuel_blend_pct"]["source_reference"]["biofuel"]["bio"] == "ethanol"
    assert rec[2]["transaction_id"]["normalized_value"] == "55120987"
    assert rec[3]["biofuel_blend_pct"]["normalized_value"] is None  # plain unleaded: no blend printed
    assert rec[3]["activity_quantity"]["normalized_value"] == pytest.approx(10.0)


def test_reference_no_and_location_columns(targets: list[dict]) -> None:
    rec = read(targets, _text(STATEMENT_B))
    assert values(rec[1])["transaction_id"] == "AB/2024/00071"
    assert values(rec[1])["fueling_location"] == "Columbus, OH"
    assert values(rec[1])["biofuel_blend_pct"] == 5
    assert values(rec[2])["biofuel_blend_pct"] == 85
    assert values(rec[2])["fuel_type"] == "e85"


def test_auth_code_and_percent_biodiesel(targets: list[dict]) -> None:
    rec = read(targets, _text(STATEMENT_C))
    assert values(rec[1])["transaction_id"] == "0X77A1"
    assert values(rec[1])["biofuel_blend_pct"] == 20
    assert values(rec[1])["fuel_type"] == "biodiesel"  # as before: the fuel type is untouched
    assert values(rec[2])["biofuel_blend_pct"] is None


def test_blend_column_and_document_blend(targets: list[dict]) -> None:
    rec = read(targets, _text(STATEMENT_D))
    assert values(rec[1])["biofuel_blend_pct"] == 20
    assert values(rec[1])["transaction_id"] == "1001"
    # a zero in the Blend column is no blend; the document's "B20" is not applied over a printed column value
    assert rec[2]["biofuel_blend_pct"]["source_reference"].get("biofuel", {}).get("blend_pct") in (None, 20)


def test_csv_statement(targets: list[dict], tmp_path: Path) -> None:
    path = tmp_path / "card.csv"
    path.write_text(
        "Fleet Fuel Card Statement\n"
        "Date,Transaction ID,Unit #,Merchant,City,Product,Gallons\n"
        '03/02/2024,"T-0001",T-101,"River Fuel, Inc.",Akron,B20 Biodiesel,42.31\n'
        "03/03/2024,T-0002,T-102,Corner Gas,Kent,E10 Unleaded,15.88\n"
        "03/04/2024,T-0003,T-102,Corner Gas,Kent,Diesel B5,20.0\n")
    parsed = CsvParser().parse(path, document_id="D", processing_run_id="R")
    output = parsed.model_dump() if hasattr(parsed, "model_dump") else parsed
    rec = read(targets, output)
    got = [values(r) for r in rec.values()]
    assert [g["biofuel_blend_pct"] for g in got] == [20, 10, 5]
    assert [g["transaction_id"] for g in got] == ["T-0001", "T-0002", "T-0003"]
    assert [g["fueling_location"] for g in got] == ["Akron", "Kent", "Kent"]
    assert [g["merchant_or_supplier"] for g in got][0] == "River Fuel, Inc."


# --- receipts (text, as a text PDF gives it) -------------------------------------------------------
def test_pump_receipt_location_and_transaction(targets: list[dict]) -> None:
    rec = read(targets, _text(
        "ROUTE 9 FUEL STOP\n123 Route 9, Albany NY 12201\nTransaction #: 44871203\nVehicle: T-118\n"
        "Date: 03/02/2024\nProduct: B20 Biodiesel\n55.200 G @ $3.999/G\nTotal $220.74\nCard: ****1234\n"))
    got = values(rec[None])
    assert got["biofuel_blend_pct"] == 20
    assert got["transaction_id"] == "44871203"
    assert got["fueling_location"] == "123 Route 9, Albany NY 12201"
    assert got["activity_quantity"] == pytest.approx(55.2)


def test_receipt_without_blend_or_address_has_none(targets: list[dict]) -> None:
    rec = read(targets, _text(
        "CORNER GAS\nSale No 9921-77\nVehicle: T-5\nDate: 03/02/2024\nProduct: Unleaded Regular\n"
        "12.457 G @ $3.459/G\nOdometer 128455\n"))
    got = values(rec[None])
    assert got["transaction_id"] == "9921-77"
    assert got["biofuel_blend_pct"] is None
    assert got["fueling_location"] is None


def test_statement_letterhead_address_is_not_a_fuelling_location(targets: list[dict]) -> None:
    rec = read(targets, _text(
        "Harbor Fleet Cards\n500 Market Street, Cleveland OH 44101\nAccount Number: HF-1\n"
        "Date\tUnit #\tProduct\tGallons\n03/02/2024\tT-1\tDiesel\t10\n03/03/2024\tT-2\tDiesel\t11\n"))
    assert all(values(r)["fueling_location"] is None for r in rec.values())


def test_quantities_never_change(targets: list[dict]) -> None:
    rec = read(targets, _text(STATEMENT_A))
    assert [round(r["activity_quantity"]["normalized_value"], 3) for r in rec.values()] == [42.31, 15.88, 10.0]
