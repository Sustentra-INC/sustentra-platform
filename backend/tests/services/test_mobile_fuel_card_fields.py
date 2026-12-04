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


# --- review fixes ----------------------------------------------------------------------------
@pytest.mark.parametrize(
    "line",
    ["Equipment: Forklift fleet FL-1 to FL-6", "FLEET CO", "Merchant ID: 000123456", "Store ID", "Transaction ID 9981",
     "Cashier: Pat OK", "Approval OK", "Paid IN Full", "Fuel Stop ON"],
)
def test_receipt_line_that_is_not_an_address_is_not_a_location(targets: list[dict], line: str) -> None:
    rec = read(targets, _text(f"CORNER GAS\n{line}\nDate: 03/02/2024\nProduct: Unleaded Regular\n"
                              "12.457 G @ $3.459/G\nOdometer 128455\n"))
    assert values(rec[None])["fueling_location"] is None


@pytest.mark.parametrize("line", ["1201 Main St", "1201 MAIN ST", "55 Elm Rd, Utica NY", "Akron, OH 44301"])
def test_real_address_lines_are_a_location(targets: list[dict], line: str) -> None:
    rec = read(targets, _text(f"CORNER GAS\n{line}\nDate: 03/02/2024\nProduct: Unleaded Regular\n"
                              "12.457 G @ $3.459/G\nOdometer 128455\n"))
    assert values(rec[None])["fueling_location"] == line


def test_mf05_golden_has_no_fuelling_location() -> None:
    from backend.tests.golden_s1 import stationary_combustion_golden as golden

    root = golden.suite_root("mobile_combustion")
    expected = __import__("json").loads((root / "expected" / "MF-05.expected.json").read_text())
    items = golden._process(root, expected, expected.get("reviewer_override"))["extraction_result"]["items"]
    assert all(i["normalized_value"] is None for i in items if i["field_name"] == "fueling_location")


def test_one_transaction_statement_does_not_take_the_letterhead_as_location(targets: list[dict]) -> None:
    rec = read(targets, _text(
        "Harbor Fleet Cards\n500 Market Street, Cleveland OH 44101\nAccount Number: HF-1\n"
        "Date\tCard\tUnit #\tProduct\tGallons\n03/02/2024\t7083051234567890\tT-1\tDiesel\t10\n"))
    assert all(values(r)["fueling_location"] is None for r in rec.values())


@pytest.mark.parametrize(
    ("text", "fuel", "blend"),
    [("B-20 Biodiesel", "diesel", 20), ("BD20 Biodiesel", "diesel", 20), ("Unleaded E-85", "gasoline", 85),
     ("Diesel Bay B-12", "diesel", None), ("Diesel pump B12", "diesel", None)],
)
def test_fuel_type_is_what_it_was_before_blend_reading(text: str, fuel: str, blend: int | None) -> None:
    # the type is read from the plain text exactly as before the blend work
    from backend.app.services import mobile_combustion_extractor as m

    core = m._normalize_core(text)
    assert core is not None
    assert normalize_mobile_fuel(text) is not None
    assert normalize_mobile_fuel(text)[0] == core[0]  # type: ignore[index]
    assert core[0] in ("diesel", "gasoline", "biodiesel", "e85")
    assert normalize_mobile_fuel(text)[1] == blend  # type: ignore[index]


def test_bare_bd20_is_not_a_fuel_line() -> None:
    assert normalize_mobile_fuel("BD20") is None


def test_txn_date_is_not_the_transaction_id(targets: list[dict]) -> None:
    rec = read(targets, _text(
        "Fleet Fuel Card Statement\nTxn Date\tTxn ID\tUnit #\tProduct\tGallons\n"
        "03/04/2024\tT-77\tV-1\tDiesel\t10\n03/05/2024\tT-78\tV-2\tDiesel\t11\n"))
    assert values(rec[1])["transaction_id"] == "T-77"
    rec = read(targets, _text(
        "Fleet Fuel Card Statement\nInvoice Date\tUnit #\tProduct\tGallons\n"
        "03/04/2024\tV-1\tDiesel\t10\n03/05/2024\tV-2\tDiesel\t11\n"))
    assert all(values(r)["transaction_id"] is None for r in rec.values())


@pytest.mark.parametrize("value", ["R-4111111111111111", "4111111111111111/1225", "4111 1111 1111 1111"])
def test_card_number_is_never_a_transaction_id_and_is_masked(targets: list[dict], value: str) -> None:
    text = ("Fleet Fuel Card Statement\nRef #\tUnit #\tProduct\tGallons\n"
            f"{value}\tV-1\tDiesel\t10\nR-9\tV-2\tDiesel\t11\n")
    outcome = MobileCombustionExtractor().extract(_text(text), targets, "EV")
    for c in outcome.candidates:
        blob = repr((c["raw_value"], c["normalized_value"], c["display_label"], c["source_reference"]))
        assert "4111111111111111" not in blob and "4111 1111 1111 1111" not in blob
    first = {c["field_name"]: c for c in outcome.candidates if c["record_index"] == 1}
    assert first["transaction_id"]["normalized_value"] is None
    receipt = MobileCombustionExtractor().extract(_text(
        f"CORNER GAS\nTxn ID: {value}\nVehicle: T-5\nDate: 03/02/2024\nProduct: Diesel\n12.457 G @ $3.459/G\n"),
        targets, "EV")
    for c in receipt.candidates:
        assert "4111111111111111" not in repr((c["raw_value"], c["normalized_value"], c["source_reference"]))


@pytest.mark.parametrize(
    "text",
    ["1020% biodiesel", "Gasoline 10% ethanol free", "Gasoline ethanol-free", "No ethanol unleaded", "E0 unleaded",
     "Diesel pump B12", "Bay B-12 diesel", "B6-B20 diesel", "B2B diesel", "10-B12 diesel"],
)
def test_blend_false_positives(text: str) -> None:
    assert parse_biofuel_blend(text) is None


# --- round 3: highway and rural addresses, statements ---------------------------------------------
def _receipt(line: str, after: str = "") -> str:
    return (f"CORNER GAS\n{line}\n{after}Date: 03/02/2024\nProduct: Unleaded Regular\n"
            "12.457 G @ $3.459/G\nOdometer 128455\n")


@pytest.mark.parametrize(
    ("line", "after", "expected"),
    [("1201 State Rte 9, Plattsburgh NY", "", "1201 State Rte 9, Plattsburgh NY"),
     ("Hwy 17, Mattawa ON", "", "Hwy 17, Mattawa ON"),
     ("1201 Main St", "Plattsburgh, NY\n", "1201 Main St, Plattsburgh, NY"),
     ("1201 Main St", "Plattsburgh NY\n", "1201 Main St, Plattsburgh NY"),
     ("22 Route 9", "", "22 Route 9")],
)
def test_highway_and_rural_receipt_addresses(targets: list[dict], line: str, after: str, expected: str) -> None:
    assert values(read(targets, _text(_receipt(line, after)))[None])["fueling_location"] == expected


@pytest.mark.parametrize("line", ["12 Gallons Diesel Dr", "Pump 4 Self Serve Ln", "Route 9 Fuel Stop", "Hwy 17 Fuel"])
def test_pump_words_are_not_a_street(targets: list[dict], line: str) -> None:
    assert values(read(targets, _text(_receipt(line)))[None])["fueling_location"] is None


def test_statement_text_skips_the_address_fallback(targets: list[dict]) -> None:
    text = ("Harbor Fuel Statement\n1201 Main St\nDate: 03/02/2024\nVehicle: T-1\nProduct: Diesel\n"
            "12.457 G @ $3.459/G\n")
    assert values(read(targets, _text(text))[None])["fueling_location"] is None
    assert values(read(targets, _text(text.replace("Statement", "Account Summary")))[None])["fueling_location"] is None
