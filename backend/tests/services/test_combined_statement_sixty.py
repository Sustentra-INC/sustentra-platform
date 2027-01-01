"""PRO-185: sixty invented statements, each as text, PDF and workbook, with the answers written here by hand.

Thirty bill both natural gas and electricity and are read as one record each per service (or per meter). Thirty bill one
of the two and carry text that looks like the other: those must be read exactly as they are without the split."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services import combined_statement as cs
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.services.test_ai_first_extraction import pdf

GAS, ELEC = "CT-S1-FUELQTY", "CT-S2-ELEC"
HEAD = ("City Utilities Department\nUtility Statement\nAccount Number: 55-1200\n"
        "Service Address: 12 Mill Road, Dayton, OH 45402\nStatement Date: 03/05/2025\n\n")
TOTAL = "Total amount due: $1,408.64\n"
PERIOD = "Billing Period: 02/01/2025 - 02/28/2025\n"
FEB, MAR = "2025-02-01", "2025-02-03"
FROM = {FEB: ("02/01/2025", "02/28/2025"), MAR: ("02/03/2025", "03/02/2025")}


def gas(therms: str = "412", meter: str | None = "G-7781", start: str | None = FEB, heading: str = "Natural Gas Service",
        charge: str | None = "Gas charges: $388.20", usage: str = "Gas used", extra: str = "") -> str:
    lines = [heading, f"Meter Number: {meter}" if meter else "",
             f"Billing Period: {FROM[start][0]} - {FROM[start][1]}" if start else "", f"{usage}: {therms} therms", extra,
             charge or ""]
    return "\n".join(x for x in lines if x) + "\n\n"


def elec(kwh: str = "8,450", meter: str | None = "E-1044", start: str | None = MAR, heading: str = "Electric Service",
         charge: str | None = "Electric charges: $1,020.44", usage: str = "Total kWh used", extra: str = "") -> str:
    lines = [heading, f"Meter Number: {meter}" if meter else "",
             f"Billing Period: {FROM[start][0]} - {FROM[start][1]}" if start else "", f"{usage}: {kwh} kWh", extra,
             charge or ""]
    return "\n".join(x for x in lines if x) + "\n\n"


def g(q: float = 41.2, meter: str | None = "G-7781", start: str | None = FEB) -> tuple[str, float, str | None, str | None]:
    return (GAS, q, meter, start)


def e(q: float = 8.45, meter: str | None = "E-1044", start: str | None = MAR) -> tuple[str, float, str | None, str | None]:
    return (ELEC, q, meter, start)


def table(*rows: str, head: str = "Service\tMeter Number\tUsage\tUnit") -> str:
    return head + "\n" + "\n".join(rows) + "\n"


G_ROW, E_ROW = "Natural Gas\tG-7781\t412\ttherms", "Electric\tE-1044\t8,450\tkWh"
G_FEB, E_FEB = g(), e(start=FEB)

COMBINED: dict[str, tuple[str, list[tuple[str, float, str | None, str | None]]]] = {
    "gas_first": (HEAD + gas() + elec() + TOTAL, [g(), e()]),
    "electric_first": (HEAD + elec() + gas() + TOTAL, [g(), e()]),
    "capital_headings": (HEAD + gas(heading="NATURAL GAS SERVICE") + elec(heading="ELECTRIC SERVICE") + TOTAL, [g(), e()]),
    "one_period_each_side": (HEAD + gas(start=MAR) + elec(start=FEB) + TOTAL, [g(start=MAR), e(start=FEB)]),
    "other_amounts": (HEAD + gas("958") + elec("12,300") + TOTAL, [g(95.8), e(12.3)]),
    "no_meters_but_charges": (HEAD + gas(meter=None) + elec(meter=None) + TOTAL, [g(meter=None), e(meter=None)]),
    "meters_but_no_charges": (HEAD + gas(charge=None) + elec(charge=None) + TOTAL, [g(), e()]),
    "delivery_charge_wording": (HEAD + gas(charge="Delivery charge: $120.00") + elec(charge="Energy charge: $900.10")
                                + TOTAL, [g(), e()]),
    "amount_due_per_service": (HEAD + gas(charge="Gas amount due $388.20") + elec(charge="Electric amount due $1,020.44")
                               + TOTAL, [g(), e()]),
    "table": (HEAD + PERIOD + table(G_ROW, E_ROW) + TOTAL, [G_FEB, E_FEB]),
    "table_electric_first": (HEAD + PERIOD + table(E_ROW, G_ROW) + TOTAL, [G_FEB, E_FEB]),
    "table_without_total": (HEAD + PERIOD + table(G_ROW, E_ROW), [G_FEB, E_FEB]),
    "table_gas_electricity_words": (
        HEAD + PERIOD + table("Gas\tG-7781\t412\ttherms", "Electricity\tE-1044\t8,450\tkWh") + TOTAL, [G_FEB, E_FEB]),
    "table_dates_per_row": (
        HEAD + table("Natural Gas\tG-7781\t02/01/2025\t02/28/2025\t412\ttherms",
                     "Electric\tE-1044\t02/03/2025\t03/02/2025\t8,450\tkWh",
                     head="Service\tMeter Number\tStart Date\tEnd Date\tUsage\tUnit") + TOTAL, [g(), e()]),
    "two_gas_meters_in_a_table": (
        HEAD + "Natural Gas Service\n" + PERIOD
        + table("G-7781\t10\t422\t412", "G-7782\t50\t150\t100",
                head="Meter #\tPrevious Read\tCurrent Read\tMetered Usage (Therms)")
        + "\n" + elec() + TOTAL, [g(), g(10, "G-7782"), e()]),
    "two_electric_meters_in_a_table": (
        HEAD + gas() + "Electric Service\n" + PERIOD
        + table("E-1044\t100\t8550\t1\t8,450", "E-1045\t300\t1850\t1\t1,550",
                head="Meter\tPrevious read\tCurrent read\tMultiplier\tkWh used")
        + TOTAL, [g(), e(start=FEB), e(1.55, "E-1045", FEB)]),
    "demand_beside_energy": (HEAD + gas() + elec(extra="Billing demand: 31 kW") + TOTAL, [g(), e()]),
    "therm_factor": (HEAD + gas(extra="Therm factor: 1.03") + elec() + TOTAL, [g(), e()]),
    "last_year_lines": (HEAD + gas(extra="Last year: 530 therms") + elec(extra="Last year: 9,900 kWh") + TOTAL, [g(), e()]),
    "budget_lines": (HEAD + gas(extra="Budget amount: $350.00") + elec(extra="Budget amount: $900.00") + TOTAL, [g(), e()]),
    "estimated_reads": (HEAD + gas(extra="Read type: Estimated") + elec(extra="Read type: Estimated") + TOTAL, [g(), e()]),
    "account_summary_first": (
        HEAD + "Account Summary\nElectric charges $1,020.44\nNatural gas charges $388.20\n" + TOTAL + "\n" + gas() + elec(),
        [g(), e()]),
    "with_water": (
        HEAD + gas() + elec() + "Water Service\nMeter Number: W-9\nWater used: 12 CCF\nWater charges: $40.00\n\n" + TOTAL,
        [g(), e()]),
    "water_between": (
        HEAD + gas() + "Water Service\nMeter Number: W-9\nUsage: 12 CCF\n\n" + elec() + TOTAL, [g(), e()]),
    "sites_above_each": (
        HEAD.replace("Service Address: 12 Mill Road, Dayton, OH 45402\n", "")
        + "Service Address: 12 Mill Road, Dayton, OH 45402\n" + gas()
        + "Service Address: 90 Oak Street, Dayton, OH 45403\n" + elec() + TOTAL, [g(), e()]),
    "period_above_each": (
        HEAD + "Billing Period: 02/01/2025 - 02/28/2025\n" + gas(start=None)
        + "Billing Period: 02/03/2025 - 03/02/2025\n" + elec(start=None) + TOTAL, [g(), e()]),
    "shared_period_on_top": (HEAD + PERIOD + gas(start=None) + elec(start=None) + TOTAL, [G_FEB, E_FEB]),
    "gas_advert_at_the_end": (HEAD + gas() + elec() + "Our gas plan is the best\n" + TOTAL, [g(), e()]),
    "carbon_box_at_the_end": (
        HEAD + gas() + elec() + "Your carbon footprint\nElectric use: 900 kWh, 0.3 tonnes CO2e\n" + TOTAL, [g(), e()]),
    "total_of_both_named": (HEAD + gas() + elec() + "Total charges gas and electric: $1,408.64\n" + TOTAL, [g(), e()]),
}

GAS_BILL, ELEC_BILL = HEAD + gas(), HEAD + elec()
_equiv = ["Energy used: 12,072 kWh equivalent", "Energy content 12,072 kWh", "Usage (electric equiv.): 12,072 kWh",
          "Total energy delivered: 12,072 kWh"]
SINGLE: dict[str, str] = {
    **{f"gas_equivalent_{n}": GAS_BILL + line + "\n" + TOTAL for n, line in enumerate(_equiv, 1)},
    "gas_carbon_box": GAS_BILL + "Your carbon footprint\nNatural gas 412 therms = 2.2 tonnes CO2\n"
                                 "Electricity 900 kWh = 0.3 tonnes CO2\n" + TOTAL,
    "gas_carbon_electric_line": GAS_BILL + "Carbon footprint\nElectric use: 900 kWh, 0.3 tonnes CO2e\n" + TOTAL,
    "gas_glossary": GAS_BILL + "Terms\nkWh: a unit of electric energy used by a 100 W bulb in 10 hours\n" + TOTAL,
    "gas_prior_statement": GAS_BILL + "Electric Service - prior statement\nTotal kWh used: 8,450 kWh\n" + TOTAL,
    "gas_zero_electric": GAS_BILL + "Electric usage: 0 kWh\n" + TOTAL,
    "gas_electric_history": GAS_BILL + "Electric usage history\nMonth\tkWh\nJan 2025\t9,900\nFeb 2025\t8,450\n" + TOTAL,
    "gas_comparison_chart": GAS_BILL + "Usage comparison\nMonth\tTherms\tkWh\nJan 2025\t530\t9,900\n" + TOTAL,
    "gas_electric_advert": GAS_BILL + "Electric Service\nAsk about our electric plan. Customers used 900 kWh.\n" + TOTAL,
    "gas_solar_advert": GAS_BILL + "Solar\nA 5 kW solar system delivered 6,000 kWh last summer\n" + TOTAL,
    "gas_electric_rates": GAS_BILL + "Electric Rates\nFirst 500 kWh used $0.10\nNext 1,000 kWh used $0.12\n" + TOTAL,
    "gas_billed_elsewhere": GAS_BILL + "Electric service is billed separately on account 99-100: 8,450 kWh used\n" + TOTAL,
    "gas_furnace_estimate": GAS_BILL + "Estimated electric usage of your furnace fan: 120 kWh\n" + TOTAL,
    "gas_average_home": GAS_BILL + "US home electric usage: 899 kWh\n" + TOTAL,
    "gas_and_water": GAS_BILL + "Water Service\nMeter Number: W-9\nWater used: 12 CCF\nWater charges: $40.00\n" + TOTAL,
    "electric_and_water": ELEC_BILL + "Water Service\nMeter Number: W-9\nUsage 12 CCF\nWater charges: $40.00\n" + TOTAL,
    "electric_and_sewer": ELEC_BILL + "Sewer Service\nBilled consumption 12 CCF\n" + TOTAL,
    "electric_water_table": HEAD + PERIOD + table(E_ROW, "Water\tW-9\t12\tCCF") + TOTAL,
    "electric_gas_history": ELEC_BILL + "Gas usage history\nMonth\tTherms\nJan 2025\t530\nFeb 2025\t412\n" + TOTAL,
    "electric_carbon_box": ELEC_BILL + "Your carbon footprint\nGas use: 75 therms, 0.4 tonnes CO2e\n" + TOTAL,
    "electric_gas_advert": ELEC_BILL + "Natural Gas Service\nAsk about our gas plan. Customers used 90 therms.\n" + TOTAL,
    "electric_gas_rates": ELEC_BILL + "Gas Rates\nFirst 50 therms used $0.90\nNext 100 therms used $0.80\n" + TOTAL,
    "electric_fuel_mix": ELEC_BILL + "Natural gas used to generate your power: 66 MMBtu\n" + TOTAL,
    "electric_in_therms": ELEC_BILL + "Your use in gas units: 288 therms used\n" + TOTAL,
    "electric_gas_goal": ELEC_BILL + "Gas usage goal: 80 therms\n" + TOTAL,
    "electric_zero_gas": ELEC_BILL + "Gas usage: 0 therms\n" + TOTAL,
    "electric_steam": ELEC_BILL + "Steam Service\nSteam used: 30 MMBtu\nSteam charges: $90.00\n" + TOTAL,
}
assert len(COMBINED) == 30 and len(SINGLE) == 30

# One service billed, with a price on the text that looks like the other: the same energy restated in kWh, an offer, a
# sample, an example or a comparison. None of these is a second record.
_KWH_GAS = gas("280", extra="Energy content: 8,089 kWh")
_KWH_LINES = [
    "Energy charge: 8,089 kWh at $0.0267 $215.90", "Delivery charge: 8,089 kWh x $0.0120 $97.07",
    "Unit charge 8,089 kWh at 2.67p", "Energy used: 8,089 kWh at $0.0267 $215.90", "Supply charges: 8,089 kWh $215.90",
    "Usage 8,089 kWh Rate $0.0267 Charge $215.90", "Billed energy 8,089 kWh @ 0.0267 = $215.90",
    "Commodity charge 8,089 kWh $215.90",
]
_OFFERS = [
    "Electric plan offer\nTotal kWh used: 8,450 kWh\nElectric charges: $99.00",
    "Sample electric bill\nElectric Service\nMeter Number: E-0000\nTotal kWh used: 600 kWh\nElectric charges: $50.00",
    "Special offer\nElectricity used 500 kWh for a $45.00 charge",
    "Electric Service offer\nTotal kWh used: 1,000 kWh\nElectric charges: $80.00",
    "Example\nElectric usage: 750 kWh\nElectric charges: $61.00",
    "Usage comparison\nElectric usage: 8,450 kWh\nElectric charges: $1,020.44",
    "Electric Service sample\nTotal kWh used: 900 kWh\nElectric charges: $70.00",
    "Introducing our electric plan\nUsage: 1,000 kWh\nElectric charges: $80.00",
]
_GAS_OFFERS = [
    "Sample gas bill\nNatural Gas Service\nMeter Number: G-0000\nGas used: 60 therms\nGas charges: $55.00",
    "Gas plan offer\nGas used: 100 therms\nGas charges: $90.00",
    "Natural gas example\nGas used: 50 therms\nGas charges: $45.00",
]
PRICED: dict[str, str] = {
    **{f"gas_kwh_in_section_{n}": HEAD + _KWH_GAS + line + "\n" + TOTAL for n, line in enumerate(_KWH_LINES, 1)},
    **{f"gas_headed_bill_{n}": "Gas bill\n" + HEAD + PERIOD + f"Gas used: 280 therms\n{line}\nGas charges: $388.20\n" + TOTAL
       for n, line in enumerate(_KWH_LINES[:4], 1)},
    **{f"gas_no_heading_{n}": HEAD + PERIOD + f"Meter Number: G-7781\nGas used: 280 therms\n{line}\n" + TOTAL
       for n, line in enumerate(_KWH_LINES[:4], 1)},
    "gas_kwh_table": HEAD + _KWH_GAS + table("Energy\t8,089\tkWh\t$215.90", "Delivery\t8,089\tkWh\t$97.07",
                                             head="Charge\tQuantity\tUnit\tAmount") + TOTAL,
    **{f"gas_with_offer_{n}": GAS_BILL + text + "\n" + TOTAL for n, text in enumerate(_OFFERS, 1)},
    **{f"electric_with_offer_{n}": ELEC_BILL + text + "\n" + TOTAL for n, text in enumerate(_GAS_OFFERS, 1)},
    "gas_offer_before_total_only": HEAD + gas() + "Electric plan offer\n8,450 kWh for a $99.00 charge\n" + TOTAL,
    "gas_kwh_and_protection_plan": HEAD + _KWH_GAS + "Electric line protection charge: $4.99\n" + TOTAL,
}
assert len(PRICED) >= 30

# One service billed, with a second, made-up one described in free words: advice, a conversion, someone else's bill.
_ASIDES_ELEC = [  # beside a gas bill
    "Thinking of a heat pump?\nElectricity used 4,100 kWh\nElectric charges: $380.00",
    "Your neighbour's home on electricity\nElectric used: 6,000 kWh\nElectric charge $540.00",
    "What you would pay with electric heat\nElectric usage 8,089 kWh\nElectric charges $720.00",
    "Electric heat instead of gas\nEnergy used: 8,089 kWh\nCharge: $720.00",
    "Tenant pays electricity directly\nElectric usage: 2,200 kWh billed to tenant\nElectric charges: $240.00",
    "Moving to electric cooking\nElectric used 300 kWh\nElectric charge $31.00",
    "Electric vehicle owners\nCharging at home used 250 kWh\nElectric charges $28.00",
    "Electricity, for your information\nUsage 1,000 kWh\nElectric charge $110.00",
    "Electric Service\nHomes like yours used 900 kWh\nElectric charges: $95.00",
    "Electric Service\nMany families choose it. Total kWh used: 900 kWh\nElectric charges: $95.00",
    "Electric Service\nUsage: 900 kWh\nElectric charges: $95.00",
    "Electric Service\nProjected use after conversion: 7,000 kWh\nElectric charges: $610.00",
    "Electric Service\nMeter Number: none installed\nUsage: 7,000 kWh\nElectric charges: $610.00",
    "We also sell power\nElectric used 500 kWh costs about $50\nElectric charge: $50.00",
    "Electric Service\nCall 800-555-0142 to start. Usage 500 kWh\nElectric charges $45.00",
    "Your solar neighbour\nElectric used: 120 kWh\nElectric amount due $12.00",
]
_ASIDES_GAS = [  # beside an electricity bill
    "Thinking of natural gas?\nGas used 60 therms\nGas charges: $55.00",
    "What you would pay with gas heat\nGas usage 120 therms\nGas charges $101.00",
    "Gas instead of electric\nUsage: 120 therms\nGas charge: $101.00",
    "Your landlord pays the gas\nGas used: 75 therms\nGas charges: $66.00",
    "Moving to gas cooking\nGas used 12 therms\nGas charge $11.00",
    "Natural Gas Service\nHomes like yours used 90 therms\nGas charges: $80.00",
    "Natural Gas Service\nUsage: 90 therms\nGas charges: $80.00",
    "Natural Gas Service\nProjected use after conversion: 700 therms\nGas charges: $610.00",
    "Natural Gas Service\nNew lines on your street. Gas used 50 therms\nGas charges: $45.00",
    "Gas, for your information\nUsage 100 therms\nGas charge $88.00",
]
ASIDES: dict[str, str] = {
    **{f"gas_aside_{n}": GAS_BILL + text + "\n" + TOTAL for n, text in enumerate(_ASIDES_ELEC, 1)},
    **{f"electric_aside_{n}": ELEC_BILL + text + "\n" + TOTAL for n, text in enumerate(_ASIDES_GAS, 1)},
    **{f"aside_first_{n}": HEAD + text + "\n\n" + gas() + TOTAL for n, text in enumerate(_ASIDES_ELEC[:6], 1)},
    **{f"aside_no_meter_bill_{n}": HEAD + PERIOD + "Gas used: 412 therms\nGas charges: $388.20\n" + text + "\n" + TOTAL
       for n, text in enumerate(_ASIDES_ELEC[:6], 1)},
}
assert len(ASIDES) >= 30


def _workbook(text: str, path: Path) -> None:
    book = openpyxl.Workbook()
    for line in text.replace("\f", "\n").split("\n"):
        book.active.append([float(c) if re.fullmatch(r"\d{2,6}", c) else c for c in line.split("\t")] if line else [])
    book.save(path)


def _read(tmp_path: Path, text: str, form: str) -> dict[str, Any]:
    service = PipelineOrchestrationService()
    if form == "pdf":
        path = tmp_path / "utility_statement.pdf"
        path.write_bytes(b"%PDF-1.4 invented")
        rows = [(n, line.replace("\t", " | ")) for n, page in enumerate(text.split("\f"), 1)
                for line in page.split("\n") if line.strip()]
        return service.process_local_document(str(path), "ENG-1", persist_run=False, prebuilt_parser_output=pdf(rows))
    path = tmp_path / f"utility_statement.{form}"
    _workbook(text, path) if form == "xlsx" else path.write_text(text)
    return service.process_local_document(str(path), "ENG-1", persist_run=False)


def _records(read: dict[str, Any]) -> list[dict[str, Any]]:
    grouped: dict[Any, dict[str, Any]] = {}
    for item in read["extraction_result"].get("items") or []:
        record = grouped.setdefault(item.get("record_index"), {"type": item.get("record_type")})
        if item.get("normalized_value") is not None and item["field_name"] in (
                "activity_quantity", "meter_number", "service_period_start", "service_address", "fuel_type"):
            record[item["field_name"]] = item["normalized_value"]
    return [grouped[k] for k in sorted(grouped, key=lambda k: k or 0)]


FORMS = ["txt", "pdf", "xlsx"]


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("name", sorted(COMBINED))
def test_a_statement_of_both_services(tmp_path: Path, name: str, form: str) -> None:
    text, expected = COMBINED[name]
    records = _records(_read(tmp_path, text, form))
    found = [(r["type"], round(float(r.get("activity_quantity") or 0), 4), r.get("meter_number"),
              r.get("service_period_start")) for r in records]
    assert sorted(found, key=str) == sorted(expected, key=str)


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("name", sorted([*SINGLE, *PRICED, *ASIDES]))
def test_a_statement_of_one_service_is_read_as_without_the_split(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, form: str) -> None:
    with_split = _records(_read(tmp_path, {**SINGLE, **PRICED, **ASIDES}[name], form))
    assert all(r["type"] is None for r in with_split), with_split
    monkeypatch.setattr(cs, "find", lambda *a, **k: None)
    assert with_split == _records(_read(tmp_path, {**SINGLE, **PRICED, **ASIDES}[name], form))
