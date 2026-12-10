"""End-to-end regression test: a fictional document set, read by the real rule readers, checked against an answer key.

Why it exists: field-level tests passed while the end result was wrong (bills placed on no facility, a summary row
counted as a record, a duplicate counted twice). This test checks the END RESULT. It builds one engagement through the
real app on Postgres (``_halvorsen_world``): company "Halvorsen Cold Storage Inc.", FY2025, three facilities; uploads
the 36 files of ``fixtures/halvorsen_fy2025/documents``; runs the real rule readers (no AI, no Textract); presses
"Accept all" on each document; and reads what the app serves (the extraction results, the Evidence tree, the
recalculation). The expectations are ``fixtures/halvorsen_fy2025/answer_key.json``, a copy of the answer key
workbook (see that folder's README: any change to reading or placement must keep this file green).

Two worlds are read from the one build:

* the pipeline as it ships: every number depends on the reader finding the facility itself;
* the same engagement after a reviewer placed each single-facility bill on its facility by hand: the totals
  (duplicates, periods, units) are then checked on their own, whatever placement does.

Known defects are marked ``xfail(strict=True)``, each with the id of its fix: when the fix lands the test flips to
XPASS and fails, and whoever lands it removes the mark. ``B1`` to ``B7`` and ``N1`` landed (B6, exact duplicates, in #584) and their marks are gone. ``B7b`` (the e-mail's CSV attachment was not typed) landed in #589. ``N2`` (the Boise CSV's facility column was not read) landed in #589 too. ``N3`` and ``B7c`` (the propane CSV is mobile fuel, on no line until a reviewer groups it) are gaps this test found that no fix covers yet. ``OVERLAP`` (the same events in two documents counted
twice: fleet log and fuel card, refrigerant log and work order) is a gap too: the key counts them once, the product
flags the pair for a reviewer (Q-003) but does not net it out, so it is strict like the others. A bill crossing the
year end is pro-rated (14 of 31 days, #582) and asserted.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.app.core.config import get_settings
from backend.tests.db import _halvorsen_world as halvorsen

pytest.importorskip("asyncpg")
pytest.importorskip("httpx")

pytestmark = pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") and os.environ.get("TEST_APP_DATABASE_URL")),
    reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set",
)

KEY = json.loads((Path(halvorsen.FIXTURES) / "answer_key.json").read_text(encoding="utf-8"))
FILES: dict[str, dict[str, Any]] = {r["file_name"]: r for r in KEY["answer_key"]}
DETAIL: dict[str, list[dict[str, Any]]] = {}
for _row in KEY["detail"]:
    DETAIL.setdefault(_row["file_name"], []).append(_row)

FACILITY_ID = {f["name"]: f["facilityId"] for f in halvorsen.SETUP["facilities"]}
THERM_TO_MMBTU = 0.1
KWH_TO_MWH = 0.001
PERIOD = ("2025-01-01", "2025-12-31")

GAS, ELEC, MOBILE, REFRIGERANT = "CT-S1-FUELQTY", "CT-S2-ELEC", "CT-S1-MOBFUEL", "CT-S1-REFRSVC"
EMAIL = "Email_FresnoDC_Propane_2025.eml"
PROPANE_CSV = "FresnoDC_Propane_2025.csv"  # the e-mail's attachment, a document of its own once the e-mail is split
RECEIPT = "Receipt_Photo_Diesel_HandFill_2025-08-19.jpg"
MEMO = "Memo_Site_SquareFootage_and_Hours_FY2025.docx"
FLEET = "Fleet_Fuel_Log_FY2025.xlsx"
FUEL_CARD = "FuelCard_Statement_2025-Q1.pdf"
REFRIGERANT_LOG = "Refrigerant_Log_FY2025.xlsx"
WORK_ORDER = "Refrigerant_WorkOrder_FresnoDC_RTU-3_2025-07-22.pdf"
BUNDLE = "BoiseDepot_Gas_2025-04_05_06_bundled.pdf"
DUPLICATE = "EDGE_duplicate_Fresno_gas_bill_July_copy.pdf"
OUT_OF_PERIOD = "EDGE_out_of_period_FresnoDC_Gas_2024-11.pdf"
NO_PERIOD = "EDGE_no_service_period_BoiseDepot_Gas_2025-03.pdf"
YEAR_END = "EDGE_crosses_year_end_RenoPlant_Electric_2024-12-15_to_2025-01-14.pdf"
MISMATCH = "EDGE_usage_total_mismatch_BoiseDepot_Gas_2025-01.pdf"
BOISE_CSV = "BoiseDepot_Electricity_kWh_2025.csv"

# --- the known defects, one reason each ------------------------------------------------------------------------
N3 = ("N3: no fix in flight: the 3rd bill of the bundled PDF (June) is read with no facility although its page prints the "
      "SERVICE ADDRESS, so its 218 MMBtu are counted on no facility")
B7C = ("B7c: the e-mail's propane CSV is typed mobile fuel (it names forklifts): read, 12 records with their dates, but a mobile "
       "record sits on no calculation line until a reviewer groups the vehicles, and it has a transaction date, not a service period")
JULY_PAIR = ("FresnoDC_Gas_2025-07.pdf", "EDGE_duplicate_Fresno_gas_bill_July_copy.pdf")  # byte-identical (B6): the one uploaded second is set aside
OVERLAP = ("OVERLAP, no fix yet: the same events appear in two documents (fleet log and fuel card, refrigerant log and "
           "work order); the key counts them once, the product flags the pair for a reviewer but does not net it out")


def xfail(reason: str, *, strict: bool = True) -> Any:
    return pytest.mark.xfail(strict=strict, reason=reason)


def reasons(*r: str) -> str:
    return "; ".join(r)


# --- the world: built once -------------------------------------------------------------------------------------
def _single_facility_documents() -> dict[str, str]:
    """The bills a reviewer can place by hand: every gas and electricity file that belongs to one facility."""

    out = {}
    for name, row in FILES.items():
        facility = FACILITY_ID.get(str(row["facility"]))
        if facility and canonical_type(name) in (GAS, ELEC) and name != EMAIL:
            out[name] = facility
    return out


@pytest.fixture(scope="module")
def world() -> Iterator[dict[str, Any]]:
    """No AI (no key, switch off) and no Textract, whatever the environment has."""

    patch = pytest.MonkeyPatch()
    for name in ("ANTHROPIC_API_KEY", "AI_API_KEY"):
        patch.delenv(name, raising=False)
    patch.setenv("AI_SUGGESTIONS_ENABLED", "false")
    patch.setenv("TEXTRACT_ENABLED", "false")
    get_settings.cache_clear()
    try:
        assert not get_settings().ai_suggestions_enabled
        assert get_settings().anthropic_api_key is None
        yield halvorsen.build_world(_single_facility_documents())
    finally:
        patch.undo()
        get_settings.cache_clear()


# --- what the key says ------------------------------------------------------------------------------------------
def canonical_type(name: str) -> str | None:
    """The type the reader should give the file (the key's scope and category, in the system's words)."""

    kind = str(FILES[name]["scope_category"]).lower()
    if name == EMAIL:  # propane for forklifts, a fuel quantity like the gas bills (the key says "stationary/mobile")
        return GAS
    if name == RECEIPT or kind.startswith("reference"):
        return None
    if "refrigerant" in kind:
        return REFRIGERANT
    if "mobile" in kind:
        return MOBILE
    if "electricity" in kind:
        return ELEC
    return GAS  # natural gas bills and the propane e-mail


def canonical_unit(name: str) -> str | None:
    """The unit the system keeps a quantity in: therms become MMBtu, kWh become MWh; gallons and pounds stay."""

    return {GAS: "MMBtu", ELEC: "MWh", MOBILE: "gal", REFRIGERANT: "lb"}.get(canonical_type(name) or "") if name != EMAIL else "gal"


def expected_records(name: str) -> list[dict[str, Any]]:
    """The records of a bill-like file, in the system's canonical unit: quantity, unit, service period."""

    row = FILES[name]
    unit = canonical_unit(name)
    if name in DETAIL and name in (BUNDLE, BOISE_CSV, EMAIL):
        scale = {BUNDLE: THERM_TO_MMBTU, BOISE_CSV: KWH_TO_MWH, EMAIL: 1.0}[name]
        return [{"quantity": d["quantity"] * scale, "unit": unit, "start": d["period_start"], "end": d["period_end"]}
                for d in DETAIL[name]]
    second = row["second_quantity_converted"]
    scale = {"therms": THERM_TO_MMBTU, "kWh": KWH_TO_MWH}[row["second_unit"]]
    return [{"quantity": second * scale, "unit": unit, "start": row["period_start"], "end": row["period_end"]}]


BILLS = [n for n, r in FILES.items()
         if canonical_type(n) in (GAS, ELEC) and r["second_unit"] in ("therms", "kWh") and n not in (BUNDLE, BOISE_CSV)]
MULTI_RECORD = [BUNDLE, BOISE_CSV, EMAIL]


# --- reading what the app served ---------------------------------------------------------------------------------
def read_records(world: dict[str, Any], name: str) -> list[dict[str, tuple[Any, Any]]]:
    """The records of a document's latest read: field -> (normalized value, unit), in record order."""

    records: dict[int, dict[str, tuple[Any, Any]]] = {}
    name = PROPANE_CSV if name == EMAIL else name  # the e-mail's data is its attachment's
    for item in world["reads"][name]["result"].get("items", []):
        records.setdefault(item.get("record_index") or 0, {})[item["field_name"]] = (item["normalized_value"],
                                                                                    item.get("unit"))
    return [records[k] for k in sorted(records)]


def rows_of(tree: dict[str, Any], name: str) -> list[dict[str, Any]]:
    """Every row of the Evidence tree that shows the file (a multi-facility file shows once per facility)."""

    found: list[dict[str, Any]] = []
    name = PROPANE_CSV if name == EMAIL else name

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("file_name") == name and "document_id" in node:
                found.append(node)
                return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(tree["blocks"])
    return found


def calc_lines(recalculation: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {line["key"]: line for line in recalculation["calculation_lines"]}


def line_total(recalculation: dict[str, Any], key: str) -> tuple[float, str] | None:
    line = calc_lines(recalculation).get(key)
    if line is None:
        return None
    total = line["step1"]["total"]
    return float(total["quantity"]), str(total["unit"])


def mobile_line(recalculation: dict[str, Any], fuel: str) -> dict[str, Any] | None:
    return next((ln for ln in recalculation["calculation_lines"]
                 if ln["category"] == "mobile" and ln["level2_key"] == fuel), None)


def gas_name(text: str) -> str:
    return text.upper().replace("HFC-134A", "R-134A")


def period_of(record: dict[str, tuple[Any, Any]]) -> tuple[Any, Any]:
    return record.get("service_period_start", (None,))[0], record.get("service_period_end", (None,))[0]


# ==============================================================================================================
# 1. Every file: how it was read
# ==============================================================================================================
def test_the_set_is_the_36_files_of_the_key(world: dict[str, Any]) -> None:
    assert sorted(world["uploaded"]) == sorted(FILES) and len(FILES) == 36
    assert sorted(p.name for p in halvorsen.DOCUMENTS.iterdir() if not p.name.startswith(".")) == sorted(FILES)


def test_every_file_is_read_to_the_end_except_the_photo_that_needs_ocr(world: dict[str, Any]) -> None:
    state = {name: read["run"]["status"] for name, read in world["reads"].items()}
    assert {n: s for n, s in state.items() if s != "completed"} == {RECEIPT: "failed"}


def test_the_receipt_photo_needs_ocr_and_is_not_guessed_at(world: dict[str, Any]) -> None:
    """The jpg is read only by Textract (switched off here): the system must say so, not invent a value."""

    assert FILES[RECEIPT]["edge_case"] == "Image only (needs OCR)"
    run = world["reads"][RECEIPT]["run"]
    assert run["status"] == "failed" and run.get("error_code") == "ocr_required", run
    assert read_records(world, RECEIPT) == []
    [row] = rows_of(world["tree"], RECEIPT)
    assert row["halt_code"] == "ocr_required" and row["facility_id"] is None and row["values"] == 0
    assert row["placement_from"] == "block:unassigned"


def test_the_site_memo_is_reference_data_and_adds_no_emissions_record(world: dict[str, Any]) -> None:
    assert FILES[MEMO]["scope_category"].startswith("Reference data")
    assert world["reads"][MEMO]["result"].get("canonical_type_id") is None
    assert read_records(world, MEMO) == []
    [row] = rows_of(world["tree"], MEMO)
    assert row["placement_from"] == "block:unassigned" and row["values"] == 0


@pytest.mark.parametrize("name", [n for n in FILES if canonical_type(n) is not None and n != EMAIL])
def test_canonical_type(world: dict[str, Any], name: str) -> None:
    assert world["reads"][name]["result"].get("canonical_type_id") == canonical_type(name)


def test_the_email_is_split_and_counts_nothing_itself(world: dict[str, Any]) -> None:
    """The e-mail is a parent: its CSV attachment becomes a document of its own; the e-mail adds no record."""

    assert list(world["children"]) == [PROPANE_CSV]
    parent = world["uploaded"][EMAIL]
    assert world["children"][PROPANE_CSV]["parent_document_id"] == parent["document_id"]
    assert world["reads"][EMAIL]["run"]["halt_code"] == "split_into_documents"
    assert world["reads"][EMAIL]["result"].get("items", []) == []


def test_the_email_attachment_is_typed_as_a_fuel_quantity(world: dict[str, Any]) -> None:
    """Propane for forklifts: a fuel quantity (stationary or mobile, the key says both)."""

    assert world["reads"][PROPANE_CSV]["result"].get("canonical_type_id") in (GAS, MOBILE)


READ_DEFECTS: dict[str, str] = {}
PERIOD_DEFECTS = {EMAIL: B7C}


def _read_marks(name: str) -> list[Any]:
    return [xfail(READ_DEFECTS[name])] if name in READ_DEFECTS else []


@pytest.mark.parametrize("name", [pytest.param(n, marks=_read_marks(n)) for n in BILLS + MULTI_RECORD])
def test_record_count_of_a_bill(world: dict[str, Any], name: str) -> None:
    assert len(read_records(world, name)) == len(expected_records(name))


@pytest.mark.parametrize("name", [pytest.param(n, marks=_read_marks(n) + ([xfail(PERIOD_DEFECTS[n])] if n in PERIOD_DEFECTS else []))
                                  for n in BILLS + MULTI_RECORD])
def test_quantity_unit_and_service_period_of_every_record(world: dict[str, Any], name: str) -> None:
    """Each record: its quantity in the canonical unit, the unit, and its service period. A bill with no period
    prints none (the reader must leave it empty, not invent one)."""

    got = sorted(read_records(world, name), key=lambda r: str(period_of(r)[0]))
    want = sorted(expected_records(name), key=lambda r: str(r["start"]))
    assert len(got) == len(want)
    for record, expect in zip(got, want, strict=True):
        quantity, unit = record["activity_quantity"]
        assert quantity == pytest.approx(expect["quantity"], rel=1e-9, abs=1e-6), (name, record)
        assert (record["activity_unit"][0] == expect["unit"]) and (unit == expect["unit"] or unit is None)
        assert period_of(record) == (expect["start"], expect["end"]), name


def test_the_bill_with_no_service_period_reads_none_and_its_quantity(world: dict[str, Any]) -> None:
    [record] = read_records(world, NO_PERIOD)
    assert period_of(record) == (None, None)
    assert record["activity_quantity"][0] == pytest.approx(7240 * THERM_TO_MMBTU)


def test_the_typo_bill_takes_the_meter_and_charge_quantity_not_the_summary_line(world: dict[str, Any]) -> None:
    """9,850 therms is right (reads and dollars tie to it); the summary line says 9,580."""

    [record] = read_records(world, MISMATCH)
    assert record["activity_quantity"][0] == pytest.approx(985.0)


def test_the_propane_email_is_twelve_monthly_gallon_records_on_the_fresno_dc() -> None:
    """The key's own arithmetic: 12 months, 7,503 gallons (the e-mail's text says so too)."""

    detail = DETAIL[EMAIL]
    assert len(detail) == 12 and sum(d["quantity"] for d in detail) == FILES[EMAIL]["quantity"] == 7503


def test_the_csv_months_add_up_to_the_key_total(world: dict[str, Any]) -> None:
    assert sum(d["quantity"] for d in DETAIL[BOISE_CSV]) == FILES[BOISE_CSV]["quantity"] == 1442270


# --- the mobile files and the refrigerant files are checked by their sums (the key lists them by truck and by gas) --
def _fuel_sums(world: dict[str, Any], name: str) -> dict[str, float]:
    sums: dict[str, float] = {}
    for record in read_records(world, name):
        fuel = str(record["fuel_type"][0])
        sums[fuel] = sums.get(fuel, 0.0) + float(record["activity_quantity"][0])
    return sums


def test_fleet_fuel_log_has_95_fill_ups_and_the_keys_gallons_per_truck(world: dict[str, Any]) -> None:
    records = read_records(world, FLEET)
    assert len(records) == sum(int(re.match(r"(\d+) fill-ups", d["notes"]).group(1)) for d in DETAIL[FLEET]) == 95
    by_truck: dict[str, list[float]] = {}
    for record in records:
        assert record["activity_unit"][0] == "gal"
        by_truck.setdefault(str(record["vehicle_or_equipment_id"][0]), []).append(float(record["activity_quantity"][0]))
    for d in DETAIL[FLEET]:
        gallons = by_truck[d["item"]]
        assert len(gallons) == int(d["notes"].split()[0])
        assert sum(gallons) == pytest.approx(d["quantity"], abs=0.002), d["item"]
    fuels = {str(r["vehicle_or_equipment_id"][0]): str(r["fuel_type"][0]) for r in records}
    assert {t: f for t, f in fuels.items()} == {d["item"]: d["unit"].split()[1] for d in DETAIL[FLEET]}
    sums = _fuel_sums(world, FLEET)
    assert sums["diesel"] == pytest.approx(FILES[FLEET]["quantity"], abs=0.01)
    assert sums["gasoline"] == pytest.approx(FILES[FLEET]["second_quantity_converted"], abs=0.01)


@pytest.mark.parametrize("what", ["count", "gallons"])
def test_fuel_card_statement_is_its_18_transactions_and_no_total_row(world: dict[str, Any], what: str) -> None:
    row = FILES[FUEL_CARD]
    records = read_records(world, FUEL_CARD)
    if what == "count":
        assert len(records) == int(re.search(r"(\d+) transactions", row["notes"]).group(1)) == 18
    else:
        sums = _fuel_sums(world, FUEL_CARD)
        assert sums["diesel"] == pytest.approx(row["quantity"], abs=0.001)
        assert sums["gasoline"] == pytest.approx(row["second_quantity_converted"], abs=0.001)


def test_refrigerant_log_has_17_events_and_the_keys_pounds_per_facility_and_gas(world: dict[str, Any]) -> None:
    records = read_records(world, REFRIGERANT_LOG)
    assert len(records) == int(re.match(r"(\d+) service events", FILES[REFRIGERANT_LOG]["notes"]).group(1)) == 17
    added: dict[tuple[str, str], float] = {}
    recovered: dict[tuple[str, str], float] = {}
    for record in records:
        assert record["refrigerant_added"][1] == "lb"
        place = (str(record["facility_name"][0]), gas_name(str(record["refrigerant_type"][0])))
        added[place] = added.get(place, 0.0) + float(record["refrigerant_added"][0] or 0)
        recovered[place] = recovered.get(place, 0.0) + float(record["refrigerant_recovered"][0] or 0)
    for d in DETAIL[REFRIGERANT_LOG]:
        place = (d["facility"], gas_name(d["item"]))
        assert added[place] == pytest.approx(d["quantity"], abs=1e-6), place
        assert recovered[place] == pytest.approx(float(re.match(r"([\d.]+) lb recovered", d["notes"]).group(1)), abs=1e-6)
    assert sum(added.values()) == pytest.approx(FILES[REFRIGERANT_LOG]["quantity"], abs=1e-6)


@pytest.mark.parametrize("what", ["count", "pounds"])
def test_refrigerant_work_order_is_one_service_of_12_5_lb(world: dict[str, Any], what: str) -> None:
    records = read_records(world, WORK_ORDER)
    if what == "count":
        assert len(records) == 1
    else:
        assert sum(float(r["refrigerant_added"][0] or 0) for r in records) == FILES[WORK_ORDER]["quantity"] == 12.5
        assert {r["refrigerant_type"][0] for r in records} == {"R-404A"}
        assert {r["facility_name"][0] for r in records} == {"Halvorsen Fresno DC"}


# ==============================================================================================================
# 2. Every file: which facility it is placed on (the Evidence tree)
# ==============================================================================================================
def _placed_on(world: dict[str, Any], name: str) -> set[str]:
    return {r["facility_id"] for r in rows_of(world["tree"], name) if r["facility_id"]}


PLACED: dict[str, set[str]] = {}
for _name, _row in FILES.items():
    if _name in (RECEIPT, MEMO, FLEET, FUEL_CARD):  # no facility for the file as a whole (see the README)
        continue
    if _name == REFRIGERANT_LOG:
        PLACED[_name] = {FACILITY_ID[d["facility"]] for d in DETAIL[_name]}
    else:
        PLACED[_name] = {FACILITY_ID[str(_row["facility"])]}


def _placement_marks(name: str) -> list[Any]:
    if name == EMAIL:
        return [xfail(B7C)]
    return []


@pytest.mark.parametrize("name", [pytest.param(n, marks=_placement_marks(n)) for n in PLACED])
def test_document_is_placed_on_its_facility(world: dict[str, Any], name: str) -> None:
    if name in JULY_PAIR and not _placed_on(world, name):
        # The second of the two identical July bills is set aside as an exact copy (B6): it is on no line, by design;
        # the other one must be placed.
        other = JULY_PAIR[1] if name == JULY_PAIR[0] else JULY_PAIR[0]
        assert _placed_on(world, other) == PLACED[other]
        return
    assert _placed_on(world, name) == PLACED[name]


@pytest.mark.xfail(strict=True, reason=reasons(N3, B7C))
def test_no_bill_is_left_in_a_general_folder_with_no_facility(world: dict[str, Any]) -> None:
    """The headline failure: all the gas and electricity bills filed on no facility."""

    unplaced = sorted(n for n in FILES if canonical_type(n) in (GAS, ELEC)
                      and any(r["facility_id"] is None for r in rows_of(world["tree"], n)))
    assert unplaced == []


def test_the_refrigerant_log_is_filed_by_facility_and_gas_and_the_work_order_on_the_fresno_dc(world: dict[str, Any]) -> None:
    filed = {r["facility_id"] and (r["placement_from"]) for r in rows_of(world["tree"], REFRIGERANT_LOG)}
    expected = {f"s1:fugitive:{gas_name(d['item']).lower().replace('r-134a', 'hfc-134a')}:{FACILITY_ID[d['facility']].lower()}"
                for d in DETAIL[REFRIGERANT_LOG]}
    assert filed == expected
    assert {r["placement_from"] for r in rows_of(world["tree"], WORK_ORDER)} == {"s1:fugitive:r-404a:f-fresno"}


# ==============================================================================================================
# 3. The end result: totals per facility and line, FY2025
# ==============================================================================================================
def _gas_expected(facility: str) -> float:
    """The key's gas for a facility in FY2025, in MMBtu: the duplicate once, Nov 2024 out, the bill with no period out."""

    total = 0.0
    for name, row in FILES.items():
        if canonical_type(name) != GAS or row["facility"] != facility or name == EMAIL:
            continue
        if name in (DUPLICATE, OUT_OF_PERIOD, NO_PERIOD):
            continue
        if name == BUNDLE:
            total += sum(d["quantity"] for d in DETAIL[BUNDLE]) * THERM_TO_MMBTU
        else:
            total += row["second_quantity_converted"] * THERM_TO_MMBTU
    return total


def _electric_expected(facility: str, *, year_end_share: float) -> float:
    total = 0.0
    for name, row in FILES.items():
        if canonical_type(name) != ELEC or row["facility"] != facility:
            continue
        if name == BOISE_CSV:
            total += sum(d["quantity"] for d in DETAIL[name]) * KWH_TO_MWH
        else:
            share = year_end_share if name == YEAR_END else 1.0
            total += row["second_quantity_converted"] * KWH_TO_MWH * share
    return total


def _line_cases() -> list[tuple[str, str, float, str]]:
    """(id, line key, expected quantity, unit) for every facility line the key implies (documented policies)."""

    cases = []
    for facility, fid in FACILITY_ID.items():
        cases.append((f"gas-{fid}", f"s1:stationary:natural-gas:{fid.lower()}", _gas_expected(facility), "MMBtu"))
        cases.append((f"electricity-{fid}", f"s2:purchased_energy:electricity:{fid.lower()}",
                      _electric_expected(facility, year_end_share=14 / 31), "MWh"))
    for d in DETAIL[REFRIGERANT_LOG]:
        gas = gas_name(d["item"]).lower().replace("r-134a", "hfc-134a")
        cases.append((f"{gas}-{FACILITY_ID[d['facility']]}", f"s1:fugitive:{gas}:{FACILITY_ID[d['facility']].lower()}",
                      d["quantity"], "lb"))
    return cases


LINES = _line_cases()


def _pipeline_marks(case_id: str) -> list[Any]:
    """Why a line total cannot match in the pipeline as it ships."""

    why = {
        "gas-F-BOISE": N3,
    }.get(case_id)
    if why:
        return [xfail(why)]
    if case_id == "r-404a-F-FRESNO":
        return [xfail(OVERLAP)]
    return []


def _placed_marks(case_id: str) -> list[Any]:
    if case_id == "r-404a-F-FRESNO":
        return [xfail(OVERLAP)]
    return []


@pytest.mark.parametrize(("case_id", "key", "quantity", "unit"),
                         [pytest.param(*c, marks=_pipeline_marks(c[0]), id=c[0]) for c in LINES])
def test_pipeline_total_per_facility_line(world: dict[str, Any], case_id: str, key: str, quantity: float,
                                           unit: str) -> None:
    """The pipeline as it ships: the line exists on the facility and holds the key's quantity."""

    found = line_total(world["recalculation"], key)
    assert found is not None, f"no calculation line {key}: its documents are on no facility"
    assert found[1] == unit and found[0] == pytest.approx(quantity, rel=1e-9, abs=1e-6)


@pytest.mark.parametrize(("case_id", "key", "quantity", "unit"),
                         [pytest.param(*c, marks=_placed_marks(c[0]), id=c[0]) for c in LINES])
def test_total_per_facility_line_once_each_bill_is_placed_by_hand(world: dict[str, Any], case_id: str, key: str,
                                                                    quantity: float, unit: str) -> None:
    """Placement taken out of the way: the same lines, the same key."""

    # The exact copy of the July bill is set aside at upload (B6), so placing it by hand is refused (409): fine.
    assert all(code == 200 or (code in (404, 409) and name in JULY_PAIR) for name, code in world["hand_placed"]["http"].items()), \
        world["hand_placed"]["http"]
    found = line_total(world["hand_placed"]["recalculation"], key)
    assert found is not None, f"no calculation line {key}"
    assert found[1] == unit and found[0] == pytest.approx(quantity, rel=1e-9, abs=1e-6)


# --- the edge cases, one by one (bills placed by hand, so only the edge case is on trial) -------------------------
def _fresno_gas_rows(world: dict[str, Any]) -> list[dict[str, Any]]:
    line = calc_lines(world["hand_placed"]["recalculation"])["s1:stationary:natural-gas:f-fresno"]
    return line["step1"]["rows"]


def test_the_duplicate_july_bill_is_counted_once(world: dict[str, Any]) -> None:
    july = [r for r in _fresno_gas_rows(world) if r["period_start"] == "2025-07-01"]
    assert len(july) == 1


def test_one_of_the_two_identical_july_bills_is_set_aside_as_an_exact_copy(world: dict[str, Any]) -> None:
    """B6 (#584): byte-identical files in one engagement; the first counts, the other is set aside, nothing deleted."""
    text = str(world["tree"])
    assert "Exact copy of" in text
    refused = [n for n, code in world["hand_placed"]["http"].items() if code != 200]
    assert len(refused) == 1 and refused[0] in JULY_PAIR, refused


def test_the_november_2024_bill_is_left_out_of_the_fy2025_total(world: dict[str, Any]) -> None:
    rows = [r for r in _fresno_gas_rows(world) if str(r["period_start"]).startswith("2024-11")]
    assert all(not r["counted_quantity"] for r in rows)


def test_the_november_2024_bill_is_reported_as_outside_the_reporting_period(world: dict[str, Any]) -> None:
    outside = world["hand_placed"]["recalculation"]["outside_period_items"]
    assert [o["record"] for o in outside] == [OUT_OF_PERIOD]
    assert outside[0]["period"] == "2024-11-01 to 2024-11-30" and outside[0]["reporting_period"] == {
        "start": PERIOD[0], "end": PERIOD[1]}
    checks = [q for q in world["hand_placed"]["recalculation"]["quality_checks"] if q["trigger"] == "outside_period"]
    assert [q["records"] for q in checks] == [[OUT_OF_PERIOD]]


def test_the_bill_with_no_service_period_is_held_out_of_the_totals(world: dict[str, Any]) -> None:
    """Accept-all holds it (date_missing), it waits for a reviewer, and no total includes it."""

    assert FILES[NO_PERIOD]["period_start"] is None
    recalculation = world["hand_placed"]["recalculation"]
    assert [a["record"] for a in recalculation["awaiting_review"]] == [NO_PERIOD]
    assert world["accepted"][NO_PERIOD]["accepted"] == 0 and world["accepted"][NO_PERIOD]["held"]["date_missing"] > 0
    boise = calc_lines(recalculation)["s1:stationary:natural-gas:f-boise"]
    assert NO_PERIOD not in {r["file_name"] for r in boise["step1"]["rows"]}


def test_the_bill_crossing_the_year_end_is_pro_rated_to_14_of_31_days(world: dict[str, Any]) -> None:
    """286,560 kWh from 2024-12-15 to 2025-01-14, 14 of its 31 days in FY2025: 286,560 x 14/31 = 129,414 kWh counted."""

    prorated = FILES[YEAR_END]["quantity"] * 14 / 31
    assert prorated == pytest.approx(129414.19, abs=0.01)
    recalculation = world["hand_placed"]["recalculation"]
    line = calc_lines(recalculation)["s2:purchased_energy:electricity:f-reno"]
    [row] = line["step1"]["rows"]
    assert row["quantity"] == pytest.approx(286.56) and row["unit"] == "MWh"  # the bill as printed
    assert row["share_in_period"] == pytest.approx(14 / 31)
    assert row["counted_quantity"] == pytest.approx(prorated * KWH_TO_MWH, abs=1e-6)
    assert line["step1"]["total"]["quantity"] == pytest.approx(prorated * KWH_TO_MWH, abs=1e-6)
    assert row["crosses_period"] is True
    expected_boundary = {"service_start": "2024-12-15", "service_end": "2025-01-14", "reporting_start": PERIOD[0],
                         "reporting_end": PERIOD[1], "days_inside": 14, "days_total": 31}
    assert {k: row["period_boundary"][k] for k in expected_boundary} == expected_boundary
    assert "crosses_reporting_period" in line["flags"]
    [finding] = [q for q in recalculation["quality_checks"] if q["trigger"] == "cross_year_counted_in_part"]
    assert finding["records"] == [YEAR_END]
    assert finding["detail"]["days_inside"] == 14 and finding["detail"]["allocation"] == "pro_rata"


def test_the_unit_conversions_of_the_reno_ccf_bills_are_asked_about_then_counted(world: dict[str, Any]) -> None:
    """CCF reads as therms (the printed factor), then MMBtu; the reviewer confirms the unit, then it counts."""

    for quarter in ("Q1", "Q2", "Q3", "Q4"):
        name = f"RenoPlant_Gas_2025-{quarter}.pdf"
        assert world["accepted"][name].get("unit_confirmed", 0) > 0, name
    found = line_total(world["hand_placed"]["recalculation"], "s1:stationary:natural-gas:f-reno")
    assert found == (pytest.approx(sum(FILES[f"RenoPlant_Gas_2025-Q{q}.pdf"]["second_quantity_converted"]
                                      for q in range(1, 5)) * THERM_TO_MMBTU), "MMBtu")


# --- the mobile fuel: by fuel and vehicle group, not by facility ---------------------------------------------------
@pytest.mark.parametrize(("fuel", "key_fuel"), [
    pytest.param("diesel-fuel", "diesel", marks=xfail(OVERLAP)),
    pytest.param("motor-gasoline", "gasoline", marks=xfail(OVERLAP)),
])
def test_mobile_fuel_total_counts_the_fleet_log_once(world: dict[str, Any], fuel: str, key_fuel: str) -> None:
    """The fuel card's Q1 fills are in the fleet log too: the key's total is the fleet log alone."""

    expected = sum(d["quantity"] for d in DETAIL[FLEET] if d["unit"].endswith(key_fuel))
    line = mobile_line(world["recalculation"], fuel)
    assert line is not None and line["step1"]["total"]["unit"] == "gal"
    assert line["step1"]["total"]["quantity"] == pytest.approx(expected, abs=0.002)


def test_the_fleet_log_and_the_fuel_card_overlap_is_reported(world: dict[str, Any]) -> None:
    findings = [q for q in world["recalculation"]["quality_checks"]
                if q["trigger"] == "duplicate_period_amount_with_different_invoice_id"]
    assert [q["detail"]["matching_records"] for q in findings] == [18]
    assert {FLEET, FUEL_CARD} <= {r.split(" (")[0] for r in findings[0]["records"]}


@pytest.mark.xfail(strict=True, reason=OVERLAP)
def test_the_refrigerant_log_and_the_work_order_overlap_is_reported(world: dict[str, Any]) -> None:
    findings = [q for q in world["hand_placed"]["recalculation"]["quality_checks"]
                if {WORK_ORDER, REFRIGERANT_LOG} <= {r.split(" (")[0] for r in q["records"]}]
    assert findings


# --- the whole result --------------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason=reasons(N3, B7C))
def test_every_accepted_record_reaches_a_total(world: dict[str, Any]) -> None:
    """Nothing accepted sits in a bucket that no total reads."""

    assert world["recalculation"]["uncounted_values"]["accepted_records"] == 0
    assert world["recalculation"]["excluded"] == []


def test_every_accepted_record_reaches_a_total_once_the_bills_are_placed(world: dict[str, Any]) -> None:
    placed = world["hand_placed"]["recalculation"]
    # Only the July exact copy may be left out (set aside at upload, B6): it is the bill counted once, not lost.
    others = [e for e in placed["excluded"] if not str(e.get("record", "")).startswith(("FresnoDC_Gas_2025-07", "EDGE_duplicate"))]
    others = [e for e in others if e.get("record") != PROPANE_CSV]  # B7c: mobile fuel waits for a reviewer's vehicle groups
    left = [d for d in placed["uncounted_values"]["documents"] if d["file_name"] != PROPANE_CSV]
    assert sum(d["accepted_records"] for d in left) == 0 and others == [], placed["excluded"]
    assert placed["period_blocked"] is None


def test_scope_totals_exist_for_both_scopes_once_the_bills_are_placed(world: dict[str, Any]) -> None:
    totals = world["hand_placed"]["recalculation"]["scope_totals"]
    assert totals["scope1"]["total_co2e"] > 0 and totals["scope2_location"]["total_co2e"] > 0
    assert set(totals["scope1"]["categories"]) == {"stationary_combustion", "mobile_combustion", "fugitive_refrigerants"}


def test_scope_2_has_a_total_in_the_pipeline_as_it_ships(world: dict[str, Any]) -> None:
    assert world["recalculation"]["scope_totals"]["scope2_location"] is not None


def test_scope_1_stationary_combustion_has_a_total_in_the_pipeline_as_it_ships(world: dict[str, Any]) -> None:
    assert "stationary_combustion" in world["recalculation"]["scope_totals"]["scope1"]["categories"]
