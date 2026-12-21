"""AI-first for stationary other fuels (propane, diesel, fuel oil...: the ``other_fuels`` spec of ``CT-S1-FUELQTY``).

Fake AI only: no network, no paid call, no database. Every document here is fictional, written for these tests."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ai_first_extraction as af
from backend.app.services.ai_extraction import AI_DISAGREES, AI_SUGGESTED
from backend.tests.services.test_ai_first_extraction import FakeAI, accept_all, by, pdf, rd, rules, run, settings
from backend.tests.services.test_ai_first_type_specs import GATE_SAMPLES

GAS = af.GAS_TYPE
ON = {"ai_first_types": "other_fuels"}

PROPANE_TICKET = [(1, "Ridgeline Propane Co - Delivery Ticket"), (1, "Account Number RP-3310"),
                  (1, "Ship To Harbor Warehouse, 9 Quay Road"),
                  (1, "Ticket No | Delivery Date | Product | Gallons Delivered"),
                  (1, "T-5521 | 03/14/2025 | Propane | 412.5")]
DIESEL_INVOICE = [(1, "Lakeside Fuel Supply - Invoice"), (1, "Invoice Number INV-8841"), (1, "Ship To 4 Mill Road"),
                  (1, "Delivery Date | Product | Gallons Delivered"),
                  (1, "02/10/2025 | Diesel | 1,200"), (1, "02/24/2025 | Heating Oil | 800.5")]
FUEL_TABLE = [(1, "Harbor Campus Fuel Deliveries 2025"), (1, "Delivery Date | Fuel | Quantity | Unit"),
              (1, "01/08/2025 | Propane | 300 | gal"), (1, "01/08/2025 | Diesel | 500 | gal"),
              (1, "02/12/2025 | Propane | 280 | gal"), (1, "Total | All fuels | 1,080 | gal")]
KEROSENE_TICKET = [(1, "Dunmore Kerosene Ltd - Delivery Ticket"), (1, "Delivery Date | Product | Litres Delivered"),
                   (1, "05/02/2025 | Kerosene | 600")]
GAS_AND_PROPANE = [(1, "Harbor Campus Energy Deliveries 2025"), (1, "Delivery Date | Fuel | Quantity | Unit"),
                   (1, "01/08/2025 | Propane | 300 | gal"), (1, "01/09/2025 | Natural Gas | 900 | therm")]
FORKLIFT_TABLE = [(1, "Harbor Campus Fuel 2025"), (1, "Month | Forklift propane (gal) | Boiler propane (gal)"),
                  (1, "January | 40 | 300")]
GAS_STATEMENT = [(1, "Northwind Gas Company - Natural Gas Annual Statement"), (1, "Account Number NW-4410-2291"),
                 (1, "Billing Period Start | Billing Period End | Usage (Therms)"),
                 (1, "01/01/2025 | 01/31/2025 | 1,840")]


class Doc:
    """The line alias of each cell, as ``pdf`` numbers them (L1, L2... one per cell), by row and column."""

    def __init__(self, rows: list[tuple[int, str]]) -> None:
        self.cells: dict[tuple[int, int], tuple[str, str]] = {}
        n = 0
        for r, (_, text) in enumerate(rows):
            for c, cell in enumerate(text.split(" | ")):
                n += 1
                self.cells[(r, c)] = (cell, f"L{n}")

    def reading(self, field: str, r: int, c: int, unit: str = "", value: str | None = None) -> dict[str, str]:
        text, alias = self.cells[(r, c)]
        return rd(field, value or text, text, alias, unit)


def table_reply(rows: list[tuple[int, str]], first: int, *, kind: str = "fuel_table", unit_col: int | None = None,
                unit: str = "gal", fuel_col: int = 1, qty_col: int = 2, date_col: int = 0,
                fuel_values: dict[int, str] | None = None, extra: list[dict[str, Any]] | None = None,
                skip: set[int] | None = None, last: int | None = None) -> dict[str, Any]:
    """One record per row from ``first`` to ``last`` (default: to the end): date as period start and end, fuel, quantity."""

    doc = Doc(rows)
    records = []
    for r in range(first, (last if last is not None else len(rows) - 1) + 1):
        if r in (skip or set()):
            continue
        fuel_text = (fuel_values or {}).get(r)
        records.append({"readings": [
            doc.reading("service_period_start", r, date_col), doc.reading("service_period_end", r, date_col),
            doc.reading("fuel_type", r, fuel_col, value=fuel_text), doc.reading("activity_quantity", r, qty_col, unit)]})
    return {"document_kind": kind, "kind_quote": rows[0][1], "kind_line": "L1", "document_values": [],
            "records": records + (extra or [])}


def table_run(rows: list[tuple[int, str]], reply: dict[str, Any], **over: Any) -> tuple[af.AiFirstOutcome, dict[str, Any]]:
    return run(GAS, rows, FakeAI(reply), **{**ON, **over})


# --- the spec ---------------------------------------------------------------------------------------------------

def test_the_spec_is_a_second_one_of_the_fuel_type_and_opt_in() -> None:
    spec = af.OTHER_FUELS_SPEC
    assert (spec.type_id, spec.spec_id, spec.aliases, spec.opt_in) == (GAS, "other_fuels", ("other_fuels",), True)
    assert af.specs_of(GAS) == [af.NATURAL_GAS, spec]
    assert spec.kind_value == af.FROM_RECORD and spec.allowed_kind_values == af.OTHER_FUELS
    assert spec.kinds == {"fuel_delivery", "fuel_table"} and spec.document_kinds == ("fuel_delivery", "fuel_table", "other")
    assert spec.reopens_halts and not spec.merge


@pytest.mark.parametrize(("value", "chosen"), [
    ("natural_gas,electricity", {GAS, af.ELECTRICITY_TYPE}),  # the gas spec's id is the type id
    ("CT-S1-FUELQTY,CT-S2-ELEC", {GAS, af.ELECTRICITY_TYPE}),  # a type id never reaches the opt-in spec
    ("CT-S1-FUELQTY", {GAS}),
    ("other_fuels", {"other_fuels"}),
    ("OTHER_FUELS, electricity", {"other_fuels", af.ELECTRICITY_TYPE}),
    ("natural_gas, other_fuels", {GAS, "other_fuels"}),
])
def test_only_its_own_name_switches_it_on(value: str, chosen: set[str]) -> None:
    assert af.chosen_specs(settings(ai_first_types=value)) == chosen


def test_gas_and_electricity_settings_do_not_read_propane() -> None:
    po = pdf(PROPANE_TICKET)
    propane_rules = rules(GAS, po)
    for value in ("natural_gas,electricity", "CT-S1-FUELQTY,CT-S2-ELEC", "natural_gas"):
        assert not af.wanted(settings(ai_first_types=value), GAS, propane_rules, po)
    assert af.wanted(settings(**ON), GAS, propane_rules, po)
    assert not af.wanted(settings(ai_first_types=""), GAS, propane_rules, po)


def test_gas_bills_still_go_to_the_gas_spec_and_not_to_other_fuels() -> None:
    po = pdf(GAS_STATEMENT)
    gas_rules = rules(GAS, po)
    assert af.spec_for(GAS, gas_rules, po) is af.NATURAL_GAS
    assert not af.is_other_fuel_document(gas_rules, po)
    assert not af.wanted(settings(**ON), GAS, gas_rules, po)  # only other_fuels is on: a gas bill is today's read
    assert af.wanted(settings(ai_first_types="natural_gas,other_fuels"), GAS, gas_rules, po)


# --- the gates ----------------------------------------------------------------------------------------------------

def _sample(rows: list[tuple[int, str]]) -> tuple[str, dict[str, Any], dict[str, Any]]:
    po = pdf(rows)
    return GAS, rules(GAS, po), po


FUEL_SAMPLES = [_sample(r) for r in (PROPANE_TICKET, DIESEL_INVOICE, FUEL_TABLE, KEROSENE_TICKET, GAS_AND_PROPANE,
                                     GAS_STATEMENT, FORKLIFT_TABLE)]


def test_gates_never_overlap_on_delivery_tickets_invoices_and_fuel_tables() -> None:
    samples = [*GATE_SAMPLES, *FUEL_SAMPLES]
    assert af.overlapping_gates(samples) == []
    taken = [af.spec_for(*s).spec_id if af.spec_for(*s) else None for s in FUEL_SAMPLES]  # type: ignore[arg-type]
    assert taken == ["other_fuels"] * 4 + [None, GAS, "other_fuels"]  # gas beside propane: today's reader


@pytest.mark.parametrize("fuels", [["propane"], ["diesel"], ["fuel_oil"], ["distillate_fuel_oil_no_2"],
                                   ["residual_fuel_oil_no_6", "diesel"], ["kerosene"], ["coal", "biomass"], []])
def test_the_gate_takes_documents_whose_fuels_it_reads(fuels: list[str]) -> None:
    rule_result = {"items": [{"field_name": "fuel_type", "normalized_value": f} for f in fuels]}
    assert af.is_other_fuel_document(rule_result, {}) and not af.is_gas_bill(rule_result, {})


@pytest.mark.parametrize("fuels", [["natural_gas"], ["natural_gas", "propane"], ["biogas"], ["biodiesel"],
                                   ["propane", "biodiesel"]])
def test_the_gate_leaves_gas_and_biofuels_to_the_others(fuels: list[str]) -> None:
    rule_result = {"items": [{"field_name": "fuel_type", "normalized_value": f} for f in fuels]}
    assert not af.is_other_fuel_document(rule_result, {})


def test_a_document_the_rules_read_no_fuel_from_is_the_other_fuels_unless_it_speaks_of_gas() -> None:
    assert af.is_other_fuel_document({"items": []}, {"text_blocks": [{"text": "Delivery of something"}]})
    assert not af.is_other_fuel_document({"items": []}, {"text_blocks": [{"text": "Natural gas usage 1,840 therms"}]})


# --- the prompt and the reply schema ----------------------------------------------------------------------------

def test_the_prompt_names_deliveries_and_the_exclusions_and_the_kinds() -> None:
    spec = af.OTHER_FUELS_SPEC
    from backend.app.services.extraction_target_service import ExtractionTargetService
    fields = af.asked_fields(ExtractionTargetService().get_targets_for_canonical_type(GAS), spec)
    prompt = af.system_prompt(GAS, fields, spec=spec)
    assert "You read a propane, diesel, fuel oil, kerosene, coal or biomass delivery ticket, invoice or fuel table" in prompt
    assert "(fuel_delivery, fuel_table, or other)" in prompt
    assert "one record per fuel delivery" in prompt and "fuel_type" in prompt
    assert "gives it as both" in prompt and "service_period_start and service_period_end" in prompt
    assert "vehicles, forklifts, a fleet or mobile equipment" in prompt and "subtotals, totals" in prompt
    assert "on-peak" not in prompt and "Claude" not in prompt
    schema = af.output_model(tuple(str(f["field_id"]) for f in fields), spec.document_kinds).model_json_schema()
    assert schema["properties"]["document_kind"]["enum"] == ["fuel_delivery", "fuel_table", "other"]


# --- reading ------------------------------------------------------------------------------------------------------

def test_a_propane_delivery_ticket_is_one_record_that_agrees_with_the_rules() -> None:
    doc = Doc(PROPANE_TICKET)
    reply = {"document_kind": "fuel_delivery", "kind_quote": "Ridgeline Propane Co - Delivery Ticket", "kind_line": "L1",
             "document_values": [doc.reading("account_number", 1, 0, value="RP-3310")
                                 | {"quote": "Account Number RP-3310", "line": "L2"}],
             "records": [{"readings": [
                 doc.reading("service_period_start", 4, 1), doc.reading("service_period_end", 4, 1),
                 doc.reading("fuel_type", 4, 2), doc.reading("activity_quantity", 4, 3, "gal")]}]}
    ai = FakeAI(reply)
    outcome, ctx = run(GAS, PROPANE_TICKET, ai, **ON)
    assert outcome.ran and outcome.held is None and not ctx["fallback"]
    items = outcome.outcome.result["items"]
    quantity = by(items, "activity_quantity")[None]
    assert (quantity["normalized_value"], quantity["unit"], quantity["raw_value"]) == (412.5, "gal", "412.5")
    assert by(items, "fuel_type")[None]["normalized_value"] == "propane"
    assert by(items, "service_period_start")[None]["normalized_value"] == "2025-03-14"
    assert by(items, "service_period_end")[None]["normalized_value"] == "2025-03-14"
    assert not any(AI_DISAGREES in i["validation_flags"] for i in items)
    assert quantity["source_reference"]["bounding_box"] is not None
    assert "propane" in ai.calls[0]["system"] and "Claude" not in ai.calls[0]["system"]
    rule_quantity = by(ctx["rules"]["items"], "activity_quantity")[None]
    assert quantity["normalized_value"] == rule_quantity["normalized_value"] and quantity["unit"] == rule_quantity["unit"]


def test_a_diesel_invoice_reads_diesel_and_heating_oil_and_the_grade_is_left_for_a_person() -> None:
    reply = table_reply(DIESEL_INVOICE, 4, kind="fuel_delivery", unit_col=None, fuel_col=1, qty_col=2)
    outcome, ctx = table_run(DIESEL_INVOICE, reply)
    assert outcome.ran and outcome.held is None  # fuel_oil and the rules' "No. 2 oil" are one family: no contradiction
    items = outcome.outcome.result["items"]
    assert {i: q["normalized_value"] for i, q in by(items, "activity_quantity").items()} == {1: 1200, 2: 800.5}
    assert by(items, "fuel_type")[1]["normalized_value"] == "diesel"
    oil = by(items, "fuel_type")[2]
    assert oil["normalized_value"] == "fuel_oil" and oil["ai_alternative"]["value"] == "distillate_fuel_oil_no_2"
    assert AI_DISAGREES in oil["validation_flags"]  # the more specific grade is a person's to pick, never silently lost
    assert not any(AI_DISAGREES in i["validation_flags"] for i in items if i["field_name"] == "activity_quantity")


def test_a_multi_fuel_table_is_one_record_per_fuel_row_and_the_total_row_is_no_record() -> None:
    reply = table_reply(FUEL_TABLE, 2, unit_col=3, last=4)
    outcome, ctx = table_run(FUEL_TABLE, reply)
    assert outcome.ran and outcome.held is None
    items = outcome.outcome.result["items"]
    assert outcome.outcome.result["record_count"] == 3
    assert {i: q["normalized_value"] for i, q in by(items, "activity_quantity").items()} == {1: 500, 2: 300, 3: 280}
    assert {i: f["normalized_value"] for i, f in by(items, "fuel_type").items()} == {1: "diesel", 2: "propane", 3: "propane"}
    # the two same-day deliveries (propane and diesel on 8 January) are told apart by their fuel, never merged or crossed
    # (records are ordered by their period, then their key: the diesel of 8 January comes before its propane)
    assert by(items, "fuel_type")[1]["record_key"].startswith("r1:diesel")
    assert not any(i["validation_flags"] and set(i["validation_flags"]) & {af.AI_DID_NOT_READ, AI_SUGGESTED,
                                                                          af.POSSIBLE_DOUBLE_COUNT,
                                                                          af.AI_RULES_CONTRADICT} for i in items)
    assert 1080 not in {q["normalized_value"] for q in by(items, "activity_quantity").values()}
    plan = accept_all(outcome.outcome.result)
    assert len([c for c in plan.accept if c["field_name"] == "activity_quantity"]) == 3


@pytest.mark.parametrize("total", ["All fuels", "Total", "Grand total", "Subtotal", "Sub-total", "Total fuel"])
def test_a_total_row_the_ai_reads_as_a_record_is_dropped_and_the_others_stand(total: str) -> None:
    rows = [r if i != 5 else (1, f"Total | {total} | 1,080 | gal") for i, r in enumerate(FUEL_TABLE)]
    reply = table_reply(rows, 2, unit_col=3, last=5)  # the "Total" row read as a fourth record
    outcome, _ = table_run(rows, reply)
    assert outcome.held is None and outcome.outcome.result["record_count"] == 3
    items = outcome.outcome.result["items"]
    assert not any(i["raw_value"] == "1,080" for i in items if i["field_name"] == "activity_quantity")
    assert {q["normalized_value"] for q in by(items, "activity_quantity").values()} == {300, 500, 280}
    assert any("total_row 1" in w for w in outcome.outcome.warnings)  # counted among the dropped readings
    assert len(accept_all(outcome.outcome.result).accept) > 0


def test_each_record_keeps_its_own_fuel_a_record_of_a_disallowed_fuel_holds_the_document() -> None:
    reply = table_reply(FUEL_TABLE, 2, unit_col=3, last=4, fuel_values={3: "Natural Gas"})
    outcome, _ = table_run(FUEL_TABLE, reply)
    assert outcome.held and "fuel other than" in outcome.held and "Claude" not in outcome.held
    items = outcome.outcome.result["items"]
    assert all(af.AI_RULES_CONTRADICT in i["validation_flags"] for i in items)
    assert accept_all(outcome.outcome.result).accept == []


def test_an_electricity_row_never_gives_a_fuel_quantity() -> None:
    kwh = table_reply(FUEL_TABLE, 2, unit_col=3, last=4)
    kwh["records"][2]["readings"][3]["unit"] = "kWh"  # a kWh quantity on a fuel row
    outcome, _ = table_run(FUEL_TABLE, kwh)
    items = outcome.outcome.result["items"]
    assert outcome.outcome.result["record_count"] == 3
    third = by(items, "activity_quantity")[3]  # the rules' own reading stands, flagged as one the AI did not read
    assert third["unit"] == "gal" and af.AI_DID_NOT_READ in third["validation_flags"]
    assert any("unit_not_allowed" in w for w in outcome.outcome.warnings)


def test_a_document_the_ai_does_not_read_as_a_delivery_or_table_is_held() -> None:
    reply = table_reply(FUEL_TABLE, 2, unit_col=3, last=4)
    reply["document_kind"] = "other"
    outcome, _ = table_run(FUEL_TABLE, reply)
    assert outcome.held and "did not read all of this document" in outcome.held


def test_a_kind_word_of_another_spec_is_refused_by_the_reply_schema() -> None:
    """The spec's own enum: the AI cannot answer ``natural_gas_bill`` here; the call fails and the rules stand."""

    reply = table_reply(FUEL_TABLE, 2, unit_col=3, last=4, kind="natural_gas_bill")
    outcome, ctx = table_run(FUEL_TABLE, reply)
    assert any(w.startswith("ai_unavailable") for w in outcome.outcome.warnings)  # the schema refuses the reply
    assert outcome.held is None and len(outcome.outcome.result["items"]) == len(ctx["rules"]["items"])  # rules stand


def test_the_rules_check_holds_a_different_fuel_and_flags_a_different_quantity() -> None:
    reply = table_reply(FUEL_TABLE, 2, unit_col=3, last=4, fuel_values={4: "Diesel"})  # 12 Feb: the AI read propane as diesel
    outcome, _ = table_run(FUEL_TABLE, reply)
    assert outcome.held and "different fuel" in outcome.held and accept_all(outcome.outcome.result).accept == []
    # a quantity from another printed line: kept with the rules' value beside it, never in bulk
    rows = FUEL_TABLE + [(1, "Corrected delivery 01/08/2025 Diesel 480 gal")]
    reply = table_reply(rows, 2, unit_col=3, last=4)
    doc = Doc(rows)
    text, alias = doc.cells[(6, 0)]
    reply["records"][1]["readings"][3] = rd("activity_quantity", "480", text, alias, "gal")
    outcome, _ = table_run(rows, reply)
    quantity = by(outcome.outcome.result["items"], "activity_quantity")[1]  # the 8 January diesel row
    assert quantity["normalized_value"] == 480 and AI_DISAGREES in quantity["validation_flags"]
    assert quantity["ai_alternative"]["value"] == 500 and quantity["ai_alternative"]["read_by"] == "rules"
    assert quantity["candidate_id"] not in {c["candidate_id"] for c in accept_all(outcome.outcome.result).accept}


def test_a_fuel_misread_on_a_day_with_two_fuels_holds_the_document() -> None:
    reply = table_reply(FUEL_TABLE, 2, unit_col=3, last=4, fuel_values={3: "Propane"})  # 8 Jan: the diesel row read as propane
    outcome, _ = table_run(FUEL_TABLE, reply)
    assert outcome.held and "different fuel" in outcome.held
    assert accept_all(outcome.outcome.result).accept == []


def test_a_row_the_ai_missed_is_kept_from_the_rules_and_flagged() -> None:
    reply = table_reply(FUEL_TABLE, 2, unit_col=3, last=4, skip={3})
    outcome, _ = table_run(FUEL_TABLE, reply)
    items = outcome.outcome.result["items"]
    diesel = next(i for i in items if i["field_name"] == "activity_quantity" and i["normalized_value"] == 500)
    assert af.AI_DID_NOT_READ in diesel["validation_flags"]


def test_litres_are_kept_as_litres_like_the_rules() -> None:
    doc = Doc(KEROSENE_TICKET)
    reply = {"document_kind": "fuel_delivery", "kind_quote": KEROSENE_TICKET[0][1], "kind_line": "L1",
             "document_values": [], "records": [{"readings": [
                 doc.reading("service_period_start", 2, 0), doc.reading("service_period_end", 2, 0),
                 doc.reading("activity_quantity", 2, 2, "L")]}]}
    outcome, ctx = run(GAS, KEROSENE_TICKET, FakeAI(reply), **ON)
    quantity = by(outcome.outcome.result["items"], "activity_quantity")[None]
    assert (quantity["normalized_value"], quantity["unit"]) == (600, "L")
    assert quantity["normalized_value"] == by(ctx["rules"]["items"], "activity_quantity")[None]["normalized_value"]


@pytest.mark.parametrize(("number", "unit", "expected"), [
    (412.5, "gal", (412.5, "gal", False)), (600, "L", (600, "L", False)), (250, "kg", (250, "kg", False)),
    (2, "short_ton", (2, "short_ton", False)), (30, "therm", (3, "MMBtu", True)), (2, "MMBtu", (2, "MMBtu", False))])
def test_quantities_are_stored_as_the_rule_reader_stores_them(number: float, unit: str, expected: tuple[Any, ...]) -> None:
    from backend.app.domain import fuel_units
    got = af.canonical_quantity(GAS, number, unit, {"fuel_type": "Propane"}, af.OTHER_FUELS_SPEC)
    assert got == expected
    normalized = fuel_units.normalize_quantity(number, unit)
    assert (got[0], got[1]) == (af._clean(normalized.value), normalized.unit)  # the same call the rules make


@pytest.mark.parametrize("unit", ["kWh", "MWh"])
def test_electric_units_are_not_a_fuel_quantity(unit: str) -> None:
    with pytest.raises(ValueError):
        af.canonical_quantity(GAS, 5, unit, {}, af.OTHER_FUELS_SPEC)


# --- the holds the rules make are kept --------------------------------------------------------------------------

def test_a_forklift_or_fleet_table_the_rules_hold_is_never_read_by_the_ai() -> None:
    po = pdf(FORKLIFT_TABLE)
    held_rules = rules(GAS, po)
    assert held_rules["halt_reason"] and not held_rules.get("halt_ai_may_read")
    assert not af.wanted(settings(**ON), GAS, held_rules, po)


def test_a_layout_the_rules_cannot_read_is_reopened_only_for_the_no_fuel_halt() -> None:
    rows = [(1, "Misc notes"), (1, "Nothing about fuel")]
    po = pdf(rows)
    halted = rules(GAS, po)
    assert halted["halt_reason"] and halted.get("halt_ai_may_read")  # "no fuel named anywhere"
    assert af.wanted(settings(**ON), GAS, halted, po)
    other = {**halted, "halt_ai_may_read": False}
    assert not af.wanted(settings(**ON), GAS, other, po)  # a deliberate hold stays closed
    assert not af.wanted(settings(ai_first_types="natural_gas,electricity"), GAS, halted, po)


def test_mixed_gas_and_propane_stays_with_the_rules() -> None:
    po = pdf(GAS_AND_PROPANE)
    mixed = rules(GAS, po)
    assert af.spec_for(GAS, mixed, po) is None
    assert not af.wanted(settings(ai_first_types="natural_gas,other_fuels"), GAS, mixed, po)


def test_a_vehicle_line_the_ai_reads_that_the_rules_did_not_is_kept_for_a_person_only() -> None:
    rows = FUEL_TABLE[:5] + [(1, "Fleet diesel for delivery vans (gal) | 90")]
    reply = table_reply(rows, 2, unit_col=3, last=4)
    doc = Doc(rows)
    extra = {"readings": [doc.reading("fuel_type", 5, 0, value="diesel"), doc.reading("activity_quantity", 5, 1, "gal")]}
    reply["records"].append(extra)
    outcome, _ = table_run(rows, reply)
    items = outcome.outcome.result["items"]
    vans = [i for i in items if i["field_name"] == "activity_quantity" and i["raw_value"] == "90"]
    assert vans and AI_SUGGESTED in vans[0]["validation_flags"]
    assert vans[0]["candidate_id"] not in {c["candidate_id"] for c in accept_all(outcome.outcome.result).accept}


# --- fuel names -------------------------------------------------------------------------------------------------

ALLOWED = ["natural_gas", "fuel_oil", "propane", "diesel", "coal", "biomass"]


@pytest.mark.parametrize(("printed", "fuel"), [
    ("Propane", "propane"), ("LPG", "propane"), ("liquefied petroleum gas", "propane"), ("Diesel", "diesel"),
    ("Diesel Fuel", "diesel"), ("ULSD", "diesel"), ("Ultra-Low Sulfur Diesel", "diesel"), ("Heating Oil", "fuel_oil"),
    ("No. 2 Heating Oil", "fuel_oil"), ("Fuel Oil #2", "fuel_oil"), ("Distillate", "fuel_oil"),
    ("Natural Gas", "natural_gas"), ("Coal", "coal"),
    ("Kerosene", None),  # not in the catalog's fuel list yet
    ("Biodiesel B20", None), ("Renewable Diesel Fuel", None), ("Renewable natural gas", None),
    ("Diesel Engine Gen", None), ("Springfield", None),
    ("Diesel #2", "diesel"), ("Dyed Diesel", "diesel"), ("No. 2 Diesel", "diesel"), ("Red Diesel", "diesel"),
    ("Wood Pellets", "biomass"), ("Wood Chips", "biomass"), ("biomass", "biomass"),
    ("Anthracite Coal", "coal"), ("Bituminous", "coal"), ("Sub-bituminous coal", "coal"),
    ("Gasoline", None), ("Natural Gas - Rate B1", "natural_gas"), ("Diesel B20", None), ("B5 Biodiesel", None)])
def test_fuel_names_as_the_catalog_s_fuels(printed: str, fuel: str | None) -> None:
    assert af.fuel_of(printed, ALLOWED) == fuel


def test_a_synonym_inside_another_word_is_not_a_fuel() -> None:
    assert af.fuel_of("Engine oil", ALLOWED) is None  # "ng" is in "engine": no longer natural gas
    assert af.fuel_of("Heating", ALLOWED) is None


def test_fuel_families_and_agreement() -> None:
    assert af.fuels_agree("fuel_oil", "distillate_fuel_oil_no_2") and af.fuels_agree("Diesel", "diesel")
    assert not af.fuels_agree("diesel", "distillate_fuel_oil_no_2") and not af.fuels_agree("propane", "diesel")
    assert not af.fuels_agree("diesel", "biodiesel")


# --- the golden prompt and the comparison harness ---------------------------------------------------------------

def test_the_spec_is_in_the_harness_run_without_changing_the_type_setting() -> None:
    from backend.tools.accuracy import ai_first_compare as cmp
    assert "other_fuels" in cmp.switched_on()
    assert af.chosen_specs(settings(ai_first_types=cmp.switched_on())) == {GAS, af.ELECTRICITY_TYPE, "other_fuels", "fleet_fuel", "refrigerant", "thermal"}


def test_a_blend_rate_is_a_blend_only_beside_diesel() -> None:
    assert af.fuel_of("Natural Gas - Rate B1", ALLOWED) == "natural_gas"
    assert af.fuel_of("Natural Gas Rate B12", ALLOWED) == "natural_gas"
    assert af.fuel_of("Diesel B20", ALLOWED) is None and af.fuel_of("B20 Diesel", ALLOWED) is None


def _table_with(fuel: str) -> tuple[list[tuple[int, str]], dict[str, Any]]:
    rows = [r if i != 4 else (1, f"02/12/2025 | {fuel} | 280 | gal") for i, r in enumerate(FUEL_TABLE)]
    return rows, table_reply(rows, 2, unit_col=3, last=4)


@pytest.mark.parametrize("fuel", ["Gasoline", "Diesel B20", "Jet A", "Renewable Diesel"])
# (a biodiesel the rules read never reaches this spec: the gate leaves it to them)
def test_a_fuel_nothing_maps_to_holds_the_document_not_a_record_without_a_fuel(fuel: str) -> None:
    rows, reply = _table_with(fuel)
    outcome, _ = table_run(rows, reply)
    assert outcome.held and "fuel other than" in outcome.held and "Claude" not in outcome.held
    assert accept_all(outcome.outcome.result).accept == []


@pytest.mark.parametrize(("fuel", "stored"), [("Diesel #2", "diesel"), ("Dyed Diesel", "diesel"),
                                              ("Wood Pellets", "biomass"), ("Anthracite Coal", "coal"),
                                              ("Kerosene", "kerosene")])
def test_the_fuels_the_rules_reader_knows_are_read_not_held(fuel: str, stored: str) -> None:
    rows, reply = _table_with(fuel)
    outcome, _ = table_run(rows, reply)
    assert not outcome.held
    record = [i for i in outcome.outcome.result["items"] if i["field_name"] == "fuel_type" and i["raw_value"] == fuel]
    assert record and record[0]["normalized_value"] == stored


def test_an_unknown_fuel_on_a_gas_bill_is_still_dropped_as_before() -> None:
    from backend.app.services.extraction_target_service import ExtractionTargetService
    target = next(t for t in ExtractionTargetService().get_targets_for_canonical_type(GAS) if t["field_id"] == "fuel_type")
    allowed = [str(a) for a in (target.get("normalization") or {}).get("allowed_values") or []]
    assert allowed and af.fuel_of("Gasoline", allowed) is None  # only a several-fuels spec keeps it, to hold


@pytest.mark.parametrize(("fuel", "listed"), [("Gasoline", False), ("Diesel B20", False), ("Propane", True),
                                              ("Kerosene", False), ("Dyed Diesel", True)])
def test_a_fuel_outside_the_catalog_s_list_carries_value_not_in_allowed_values(fuel: str, listed: bool) -> None:
    rows, reply = _table_with(fuel)
    outcome, _ = table_run(rows, reply)
    flags = next(i["validation_flags"] for i in outcome.outcome.result["items"]
                 if i["field_name"] == "fuel_type" and i["raw_value"] == fuel)
    assert ("value_not_in_allowed_values" in flags) is (not listed)
