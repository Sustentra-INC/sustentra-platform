"""PRO-185: one utility statement that bills both natural gas and electricity. Every document here is invented."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.services.test_ai_first_extraction import pdf

GAS, ELEC = "CT-S1-FUELQTY", "CT-S2-ELEC"

HEADER = ("City Utilities Department\nUtility Statement\nAccount Number: 55-1200\n"
          "Service Address: 12 Mill Road, Dayton, OH 45402\nStatement Date: 03/05/2025\n\n")
GAS_PART = ("Natural Gas Service\nMeter Number: G-7781\nBilling Period: 02/01/2025 - 02/28/2025\n"
            "Gas used: 412 therms\nGas charges: $388.20\n\n")
ELECTRIC_PART = ("Electric Service\nMeter Number: E-1044\nBilling Period: 02/03/2025 - 03/02/2025\n"
                 "Total kWh used: 8,450 kWh\nBilling demand: 31 kW\nElectric charges: $1,020.44\n\n")
FOOTER = "Total amount due: $1,408.64\n"

FEB, MARCH = ("2025-02-01", "2025-02-28"), ("2025-02-03", "2025-03-02")

LAYOUTS: dict[str, tuple[str, list[tuple[str, float, str, tuple[str, str], str | None]]]] = {
    "two_sections": (HEADER + GAS_PART + ELECTRIC_PART + FOOTER,
                     [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", MARCH, "E-1044")]),
    "electricity_first": (HEADER + ELECTRIC_PART + GAS_PART + FOOTER,
                          [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", MARCH, "E-1044")]),
    "one_table": (
        HEADER + "Billing Period: 02/01/2025 - 02/28/2025\n"
        "Service\tMeter Number\tUsage\tUnit\n"
        "Natural Gas\tG-7781\t412\ttherms\n"
        "Electric\tE-1044\t8,450\tkWh\n" + FOOTER,
        [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", FEB, "E-1044")]),
    "two_meters_each": (
        HEADER + "Natural Gas Service\nBilling Period: 02/01/2025 - 02/28/2025\n"
        "Meter #\tPrevious Read\tCurrent Read\tMetered Usage (Therms)\nG-7781\t10\t422\t412\nG-7782\t50\t150\t100\n\n"
        "Electric Service\nBilling Period: 02/01/2025 - 02/28/2025\n"
        "Meter\tPrevious read\tCurrent read\tMultiplier\tkWh used\nE-1044\t100\t8550\t1\t8,450\nE-1045\t300\t1850\t1\t1,550\n" + FOOTER,
        [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (GAS, 10, "MMBtu", FEB, "G-7782"),
         (ELEC, 8.45, "MWh", FEB, "E-1044"), (ELEC, 1.55, "MWh", FEB, "E-1045")]),
    "billed_working_and_factor": (
        HEADER + "Natural Gas Service\nMeter Number: G-7781\nBilling Period: 02/01/2025 - 02/28/2025\n"
        "Therm factor: 1.03\nGas used: 412 therms\nLast month: 530 therms\n\n"
        "Electric Service\nMeter Number: E-1044\nBilling Period: 02/03/2025 - 03/02/2025\n"
        "Total kWh used: 8,450 kWh\nSame month last year: 9,900 kWh\nBudget amount: $900.00\n" + FOOTER,
        [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", MARCH, "E-1044")]),
}


def _read(tmp_path: Path, text: str, name: str = "utility_statement.txt") -> dict[str, Any]:
    path = tmp_path / name
    path.write_text(text)
    return PipelineOrchestrationService().process_local_document(str(path), "ENG-1", persist_run=False)


def _records(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[Any, dict[str, Any]] = {}
    for item in items:
        grouped.setdefault(item.get("record_index"), {})[item["field_name"]] = item
    return [grouped[k] for k in sorted(grouped, key=lambda k: k or 0)]


def _seen(record: dict[str, Any], default: str) -> tuple[Any, ...]:
    def value(name: str) -> Any:
        return (record.get(name) or {}).get("normalized_value")

    quantity = record["activity_quantity"]
    return (quantity.get("record_type", default), quantity["normalized_value"], quantity["unit"],
            (value("service_period_start"), value("service_period_end")), value("meter_number"))


@pytest.mark.parametrize("name", sorted(LAYOUTS))
def test_a_combined_statement_is_one_record_per_service(tmp_path: Path, name: str) -> None:
    text, expected = LAYOUTS[name]
    read = _read(tmp_path, text)
    result = read["extraction_result"]
    default = read["pipeline_run"]["canonical_type_id"]

    records = _records(result["items"])
    assert sorted(_seen(r, default) for r in records) == sorted(expected)
    # each record has its own number, candidate ids and highlight
    assert [r["activity_quantity"]["record_index"] for r in records] == list(range(1, len(records) + 1))
    ids = [i["candidate_id"] for i in result["items"]]
    assert len(ids) == len(set(ids))
    for record in records:
        quantity = record["activity_quantity"]
        assert quantity["source_reference"]["text_snippet"]
        assert record["activity_quantity"]["record_type"] in (GAS, ELEC)
        assert ("fuel_type" in record) == (quantity["record_type"] == GAS)
        assert ("energy_type" in record) == (quantity["record_type"] == ELEC)


def _boxed(rows: list[tuple[int, str]], tmp_path: Path) -> dict[str, Any]:
    path = tmp_path / "utility_statement.pdf"
    path.write_bytes(b"%PDF-1.4 invented")
    return PipelineOrchestrationService().process_local_document(
        str(path), "ENG-1", persist_run=False, prebuilt_parser_output=pdf(rows))


def test_one_service_on_each_page(tmp_path: Path) -> None:
    page1 = (HEADER + GAS_PART).split("\n")
    page2 = ("City Utilities Department\nAccount Number: 55-1200\n" + ELECTRIC_PART + FOOTER).split("\n")
    rows = [(1, line) for line in page1 if line] + [(2, line) for line in page2 if line]
    read = _boxed(rows, tmp_path)
    records = _records(read["extraction_result"]["items"])
    assert sorted(_seen(r, GAS) for r in records) == sorted(
        [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", MARCH, "E-1044")])
    pages = {r["activity_quantity"]["record_type"]: r["activity_quantity"]["source_reference"]["page_number"]
             for r in records}
    assert pages == {GAS: 1, ELEC: 2}
    assert all(r["activity_quantity"]["source_reference"]["bounding_box"] for r in records)


ONE_RECORD = {
    "the_electric_part_has_no_usage": HEADER + GAS_PART + "Electric Service\nNo reading this period.\n" + FOOTER,
    "the_gas_part_has_no_usage": HEADER + "Natural Gas Service\nService disconnected.\n\n" + ELECTRIC_PART + FOOTER,
    "gas_bill_with_an_electric_advert": (
        HEADER + GAS_PART + "Electric Service\nSwitch to our electric plan: the typical home uses 900 kWh a month.\n"
        + FOOTER),
    "gas_bill_with_a_glossary": (
        HEADER + GAS_PART + "Glossary\nA kWh is 1,000 watts of electricity used for one hour.\n"
        "One therm equals 29.3 kWh of electricity.\nElectric heat pumps could save 2,000 kWh a year.\n" + FOOTER),
    "gas_bill_that_compares_with_electric_use": (
        HEADER + GAS_PART + "Your electric use last year: 9,900 kWh\n" + FOOTER),
    "electric_bill_with_a_gas_advert": (
        HEADER + ELECTRIC_PART + "Natural Gas\nHeat with gas and save: an average furnace uses 600 therms a year.\n"
        + FOOTER),
    "electric_bill_with_a_glossary": (
        HEADER + ELECTRIC_PART + "Glossary\nTherm: a unit of heat. 100,000 Btu is about 29.3 kWh.\n"
        "Gas usage is measured in therms.\n" + FOOTER),
}


@pytest.mark.parametrize("name", sorted(ONE_RECORD))
def test_a_bill_of_one_service_stays_one_record(tmp_path: Path, name: str) -> None:
    result = _read(tmp_path, ONE_RECORD[name])["extraction_result"]
    assert not any("record_type" in i for i in result["items"])
    assert len(_records(result["items"])) == 1
