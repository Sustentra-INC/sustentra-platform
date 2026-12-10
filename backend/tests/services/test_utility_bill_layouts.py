"""Utility-bill layouts the blind corpus showed the reader missed (plain-text bills, as the other extractor tests)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import electricity_extractor as elec
from backend.app.services import stationary_combustion_extractor as gas
from backend.app.services import thermal_extractor as thermal
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.reviewed_evidence import match_facility
from backend.app.services.statement_segments import _has_usage_table_row, split_statements


def _output(text: str) -> dict[str, Any]:
    return {"document_id": "DOC-1", "pages": [{"page_number": 1, "text": text}],
            "text_blocks": [{"block_id": "b1", "page_number": 1, "text": text, "confidence": None,
                             "bounding_box": None, "source_reference_id": None}],
            "tables": [], "key_value_pairs": [], "source_references": []}


def _read(extractor: Any, type_id: str, text: str) -> dict[str, dict]:
    targets = ExtractionTargetService().get_targets_for_canonical_type(type_id)
    outcome = extractor.extract(_output(text), targets, "EV-1")
    assert outcome.halt_reason is None, outcome.halt_reason
    found: dict[str, dict] = {}
    for candidate in outcome.candidates:
        found.setdefault(candidate["field_name"], candidate)
    return found


def _records(extractor: Any, type_id: str, text: str) -> list[dict[str, dict]]:
    targets = ExtractionTargetService().get_targets_for_canonical_type(type_id)
    outcome = extractor.extract(_output(text), targets, "EV-1")
    by_index: dict[Any, dict[str, dict]] = {}
    for candidate in outcome.candidates:
        by_index.setdefault(candidate["record_index"], {})[candidate["field_name"]] = candidate
    return list(by_index.values())


def test_soft_hyphens_read_as_hyphens() -> None:
    assert gas._plain_hyphens("13 Feb 2025 ­ 12 Mar 2025") == "13 Feb 2025 - 12 Mar 2025"
    assert gas.parse_dates(gas._plain_hyphens("13 Feb 2025 ­ 12 Mar 2025")) == ["2025-02-13", "2025-03-12"]


def test_dash_separated_month_day_year_dates() -> None:
    assert gas.parse_dates("01-16-25 thru 02-15-25 (31 days)") == ["2025-01-16", "2025-02-15"]
    assert gas.parse_dates("2025-02-17") == ["2025-02-17"]  # ISO is still ISO
    assert gas.parse_dates("Acct 30-7718-4429-6") == []  # an account number is not a date


ELECTRIC_THREE_METERS = (
    "Empire Lakes Power and Light\n"
    "Service period\tDecember 09, 2024 to January 08, 2025\n"
    "Meter\tRead\tPrevious\tPresent\tMultiplier\tkWh used\n"
    "EL-770215\tA\t108,414\t114,895\t40\t259,240\n"
    "EL-770216\tA\t109,776\t116,846\t20\t141,400\n"
    "EL-770340\tA\t1,143,918\t1,214,618\t1\t70,700\n"
    "Billing demand: 961 kVA\tTotal all meters: 471,340 kWh\n"
)


def test_electric_bill_of_three_meters_is_the_printed_total() -> None:
    records = _records(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, ELECTRIC_THREE_METERS)
    assert len(records) == 1
    assert records[0]["activity_quantity"]["raw_value"] == "471,340"


def test_meters_that_do_not_add_up_to_the_printed_total_stay_per_meter() -> None:
    text = ELECTRIC_THREE_METERS.replace("471,340", "500,000")
    records = _records(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, text)
    assert len(records) == 3


def test_total_line_read_as_a_record_by_the_table_replaces_its_meters() -> None:
    text = (
        "Buckeye Electric\nBilling cycle\t13 Feb 2025 - 12 Mar 2025\n"
        "Meter\tType\tPrevious\tPresent\tMult\tUsage (kWh)\n"
        "E-21038847\tA\t194,212\t203,384\t40\t366,880\n"
        "E-21038850\tA\t148,049\t155,183\t20\t142,680\n"
        "Billing demand 1,058 kW\tTotal 509,560 kWh\n"
    )
    records = _records(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, text)
    assert [r["activity_quantity"]["raw_value"] for r in records] == ["509,560"]
    assert records[0]["activity_unit"]["raw_value"] == "kWh"


GAS_TWO_METERS_BILLED_IN_THERMS = (
    "Lakeshore Gas and Fuel\nService from\tJan 06, 2025\nService to\tFeb 05, 2025\n"
    "Meter\tType\tPrevious\tPresent\tCCF used\n"
    "G4471920\tA\t165,890\t173,335\t7,445\n"
    "G4471921\tA\t64,158\t68,346\t4,188\n"
    "Total CCF 11,633 x therm factor 1.0347 = 12,037 THERMS billed\n"
)


def test_gas_bill_of_two_meters_is_the_quantity_the_bill_prices_by() -> None:
    records = _records(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, GAS_TWO_METERS_BILLED_IN_THERMS)
    assert len(records) == 1
    assert records[0]["activity_quantity"]["raw_value"] == "12,037"
    assert records[0]["activity_unit"]["raw_value"] == "therm"


def test_one_meter_bill_is_untouched() -> None:
    text = ("Gas Co\nService period\t01/01/2025 to 01/31/2025\nMeter\tPrevious\tPresent\tTherms used\n"
            "G-1\t100\t200\t100\nTotal 100 therm\n")
    records = _records(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, text)
    assert len(records) == 1


STEAM_INVOICE = (
    "REMIT TO: GENESEE THERMAL SERVICES LLC, LOCKBOX 3318, BUFFALO, NY\n"
    "DISTRICT STEAM INVOICE\n"
    "ACCOUNT : GTS-00418\n"
    "SERVICE POINT: STEAM METER ST-12-A (875 LYELL AVE, ROCHESTER NY)\n"
    "SERVICE PERIOD: 01/01/2025 THRU 01/31/2025 (31 DAYS)\n"
    "DESCRIPTION\tQTY\tUNIT\tRATE\tAMOUNT\n"
    "Demand Charge (contract 8,500 lb/hr)\t$3,950.00\n"
    "Steam Consumption\t5,822.0\tMlb\t14.85\t$86,456.70\n"
    "Fuel Cost Adjustment\t5,822.0\tMlb\t2.09\t$12,167.98\n"
    "Sales Tax (8.0%)\t$8,205.97\n"
)


def test_steam_invoice_with_a_flat_charge_above_its_usage_line() -> None:
    found = _read(thermal.ThermalExtractor(), thermal.CANONICAL_TYPE_ID, STEAM_INVOICE)
    assert found["activity_quantity"]["raw_value"] == "5,822.0"
    assert found["energy_type"]["normalized_value"] == "steam"
    assert found["service_address"]["raw_value"] == "875 LYELL AVE, ROCHESTER NY"


def test_charges_table_repeating_one_usage_is_one_record() -> None:
    text = ("Sierra Gas\nService period\t01-16-25 thru 02-15-25\nAccount nickname: FRESNO DC-GAS\n"
            "Description\tQuantity\tUnit\tRate\tAmount\n"
            "Service Charge\t$61.38\n"
            "Natural gas delivery\t3,811\ttherm\t0.4118\t$1,569.37\n"
            "Natural gas supply\t3,811\ttherm\t0.5655\t$2,155.12\n")
    records = _records(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, text)
    assert len(records) == 1
    assert records[0]["activity_quantity"]["raw_value"] == "3,811"


def test_combined_bill_tells_the_reader_which_service_it_is_not_reading() -> None:
    text = (
        "Buckeye Gas and Electric\nBilling cycle\t13 Feb 2025 - 12 Mar 2025\n"
        "NATURAL GAS SERVICE\nMeter\tType\tPrevious\tPresent\tMult\tUsage (therm)\n"
        "BG00418872\tA\t126,666\t132,641\t1\t5,975\n"
        "ELECTRIC SERVICE\nMeter\tType\tPrevious\tPresent\tMult\tUsage (kWh)\n"
        "E-21038847\tA\t194,212\t203,384\t40\t366,880\n"
        "E-21038850\tA\t148,049\t155,183\t20\t142,680\n"
    )
    targets = ExtractionTargetService().get_targets_for_canonical_type(gas.CANONICAL_TYPE_ID)
    outcome = gas.StationaryCombustionExtractor().extract(_output(text), targets, "EV-1")
    assert any("another service" in note for note in outcome.notes)
    quantities = [c["raw_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"]
    assert quantities == ["5,975"]  # the gas table, not the electric one that comes second


def test_an_account_number_is_not_a_usage_table_row() -> None:
    from backend.app.services.stationary_combustion_extractor import Cell, Row

    def row(*texts: str) -> Row:
        return Row(cells=[Cell(t, 1, None, None, None, None, i) for i, t in enumerate(texts)], page=1)

    assert not _has_usage_table_row(row("BILL TO", "SERVICE ADDRESS", "GGE-61-0047712"))
    assert _has_usage_table_row(row("GM-55102", "Jun 01, 2025", "5,130 therms"))


def test_each_statement_of_a_bundle_starts_at_the_top_of_its_page() -> None:
    page = ("Gemline Gas and Electric\nBILL TO\tSERVICE ADDRESS\tAccount number\tGGE-61-0047712\n"
            "Halvorsen Cold Storage Inc.\tHalvorsen Boise Depot\n"
            "Service period From: {a} To: {b}\nMeter\tPrev. read\tCurr. read\tUsage (therms)\n"
            "GM-55102\t1\t2\t{q}\n")
    pages = [page.format(a="Apr 01, 2025", b="Apr 30, 2025", q="5,130"),
             page.format(a="May 01, 2025", b="May 31, 2025", q="3,460")]
    rows: list[Any] = []
    extractor = gas.StationaryCombustionExtractor()
    for number, text in enumerate(pages, start=1):
        output = _output(text)
        output["pages"][0]["page_number"] = number
        output["text_blocks"][0]["page_number"] = number
        rows.extend(extractor._rows(output))
    for index, row in enumerate(rows):
        row.index = index
    parts = split_statements(rows).parts
    assert parts is not None and len(parts) == 2
    assert all("BILL TO" in part[1].text for part in parts)  # the heading block belongs to its own statement


FACILITIES = [
    {"facilityId": "F1", "name": "Brannock Dairy Fresno Distribution Center", "address": "3150 E Jensen Ave, Fresno, CA",
     "meter_numbers": [], "account_numbers": []},
    {"facilityId": "F2", "name": "Brannock Dairy Rochester Plant", "address": "875 Lyell Ave, Rochester, NY",
     "meter_numbers": [], "account_numbers": []},
]


def test_a_site_name_written_without_the_companys_leading_words_matches() -> None:
    found = match_facility("FRESNO DISTRIBUTION CENTER", None, FACILITIES, "Brannock Dairy Foods Inc.")
    assert found is not None and found["facilityId"] == "F1"


@pytest.mark.parametrize("name", ["Brannock Dairy Foods Inc.", "Brannock Dairy Foods Inc., Accounts Payable"])
def test_the_company_alone_names_no_site(name: str) -> None:
    assert match_facility(name, None, FACILITIES, "Brannock Dairy Foods Inc.") is None


# --- review fixes ------------------------------------------------------------------------------------------------
def test_meters_at_different_sites_are_not_merged_into_one_total() -> None:
    text = ("Empire Power\nService period\tDecember 09, 2024 to January 08, 2025\n"
            "Meter\tService Location\tPrevious\tPresent\tkWh used\n"
            "EL-770215\t100 Main St, Fresno, CA\t1,000\t2,000\t1,000\n"
            "EL-770216\t900 Sierra Gate Rd, Reno, NV\t5,000\t7,000\t2,000\n"
            "Total all meters: 3,000 kWh\n")
    records = _records(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, text)
    assert [r["activity_quantity"]["raw_value"] for r in records] == ["1,000", "2,000"]


def test_meters_on_different_periods_are_not_merged_into_one_total() -> None:
    text = ("Empire Power\nMeter\tFrom\tTo\tPrevious\tPresent\tkWh used\n"
            "EL-1\t12/01/2024\t12/31/2024\t1\t2\t1,000\nEL-2\t11/15/2024\t12/14/2024\t1\t2\t2,000\n"
            "Total all meters: 3,000 kWh\n")
    records = _records(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, text)
    assert len(records) == 2


def test_a_money_total_is_not_the_usage_total() -> None:
    text = ("Empire Power\nService period\tDecember 09, 2024 to January 08, 2025\n"
            "Meter\tType\tPrevious\tPresent\tMult\tkWh used\nEL-1\tA\t1\t2\t1\t1,000\nEL-2\tA\t1\t2\t1\t2,000\n"
            "Total amount due $3,000.00\n")
    records = _records(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, text)
    assert len(records) == 2


@pytest.mark.parametrize("a,b,unit,extractor,type_id", [
    ("First 50 therms", "Over 50 therms", "therm", gas.StationaryCombustionExtractor, gas.CANONICAL_TYPE_ID),
    ("First 500 kWh", "Next 500 kWh", "kWh", elec.ElectricityExtractor, elec.CANONICAL_TYPE_ID),
])
def test_equal_tier_blocks_are_both_counted(a: str, b: str, unit: str, extractor: Any, type_id: str) -> None:
    quantity = a.split()[1]
    text = ("Sierra\nService period\t01-16-25 thru 02-15-25\nDescription\tQuantity\tUnit\tRate\tAmount\n"
            f"{a}\t{quantity}\t{unit}\t0.80\t$40.00\n{b}\t{quantity}\t{unit}\t0.60\t$30.00\n")
    assert len(_records(extractor(), type_id, text)) == 2


def test_a_soft_hyphen_before_a_figure_is_not_a_minus() -> None:
    text = "Lakeshore Gas\nService period\tJan 06, 2025 - Feb 05, 2025\nTotal usage­1,200 therms\n"
    found = _read(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, text)
    assert found["activity_quantity"]["raw_value"] == "1,200"


def _place(facilities: list[dict[str, Any]], company: str, name: str, account: str | None = None) -> Any:
    from types import SimpleNamespace

    from backend.app.services.reviewed_evidence import place_on_facility

    values = {"facility_name": name, "account_number": account}
    record = SimpleNamespace(for_placement=lambda key: values.get(key))
    return place_on_facility(facilities, {}, "D", record, company)


HALVORSEN = [
    {"facilityId": "F", "name": "Halvorsen Fresno DC", "address": "4410 E Harlan Ave, Fresno, CA",
     "accountNumbers": ["4417-72-10001"]},
    {"facilityId": "R", "name": "Halvorsen Reno Plant", "address": "900 Sierra Gate Rd, Reno, NV",
     "accountNumbers": ["4417-72-20001"]},
]


def test_a_site_after_the_company_comma_is_not_the_company() -> None:
    placement = _place(HALVORSEN, "Halvorsen Cold Storage, Inc.", "Halvorsen Cold Storage, Reno Plant", "4417-72-10001")
    assert placement.facility is None  # not placed silently on the account's facility


def test_an_attention_suffix_is_still_the_company() -> None:
    placement = _place(HALVORSEN, "Halvorsen Cold Storage, Inc.", "Halvorsen Cold Storage, Accounts Payable",
                       "4417-72-10001")
    assert placement.facility is not None and placement.facility["facilityId"] == "F"


def test_a_lone_generic_word_is_not_a_name() -> None:
    plants = [{"facilityId": "N", "name": "Acme North Plant", "address": "1 N Rd, Dayton, OH",
               "accountNumbers": ["4417-66-10001"]},
              {"facilityId": "S", "name": "Acme South Plant", "address": "2 S Rd, Dayton, OH",
               "accountNumbers": ["4417-66-20001"]}]
    assert match_facility("Plant", None, plants, "Acme") is None
    placement = _place(plants, "Acme", "Plant", "4417-66-20001")
    assert placement.facility is None and "Choose the facility" in (placement.note or "")


def test_a_shortened_name_does_not_beat_a_number_that_points_elsewhere() -> None:
    sites = [{"facilityId": "P", "name": "Acme Fresno Plant", "address": "100 Main St, Fresno, CA",
              "accountNumbers": ["4417-65-10001"]},
             {"facilityId": "W", "name": "Acme Fresno Warehouse", "address": "200 Oak St, Fresno, CA",
              "accountNumbers": ["4417-65-20001"]}]
    placement = _place(sites, "Acme Inc.", "Fresno Plant", "4417-65-20001")
    assert placement.facility is None and placement.conflict
    alone = _place(sites, "Acme Inc.", "Fresno Plant")
    assert alone.facility is not None and alone.facility["facilityId"] == "P"
