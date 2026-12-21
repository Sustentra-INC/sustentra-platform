"""AI-first for fleet fuel (vehicle fuel card statements, fuel logs, pump receipts: the ``fleet_fuel`` spec of
``CT-S1-MOBFUEL``).

Fake AI only: no network, no paid call, no database. Every document here is fictional, written for these tests."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.domain import fuel_units
from backend.app.services import ai_first_extraction as af
from backend.app.services.ai_extraction import AI_DISAGREES, AI_SUGGESTED
from backend.app.services.ai_locator import row_lines
from backend.tests.services.test_ai_extraction import _sheet
from backend.tests.services.test_ai_first_extraction import FakeAI, accept_all, by, pdf, rd, rules, run, settings, targets
from backend.tests.services.test_ai_first_other_fuels import Doc
from backend.tests.services.test_ai_first_type_specs import GATE_SAMPLES

MOB = af.MOBILE_TYPE
ON = {"ai_first_types": "fleet_fuel"}

# Date | Card | Vehicle | Merchant | Product | Gallons | Amount
HEAD = [(1, "Ironbridge Fleet Fuel Card - Monthly Statement"), (1, "Account Number FC-90417"),
        (1, "Statement Period 03/01/2025 - 03/31/2025"),
        (1, "Date | Card | Vehicle | Merchant | Product | Gallons | Amount")]
FILL_1 = (1, "03/03/2025 | 4417 | Unit 12 | Pinecrest Fuel | Unleaded | 14.2 | 49.70")
FILL_2 = (1, "03/03/2025 | 4417 | Unit 12 | Pinecrest Fuel | Unleaded | 8.0 | 28.00")  # same vehicle, same day
DIESEL = (1, "03/03/2025 | 4418 | Unit 07 | Harbor Truck Stop | Diesel | 31.5 | 118.12")
WASH = (1, "03/05/2025 | 4418 | Unit 07 | Harbor Truck Stop | Car Wash | 1 | 9.00")
BLEND = (1, "03/07/2025 | 4419 | Unit 03 | Pinecrest Fuel | Diesel B20 | 22.0 | 80.00")
TOTAL = (1, "Total | - | - | - | - | 75.7 | 285.82")
STATEMENT = [*HEAD, FILL_1, FILL_2, DIESEL, WASH, BLEND, TOTAL]
FIRST = len(HEAD)  # the index of the first purchase row


def purchase(doc: Doc, r: int, *, fuel: str | None = None, quantity: str | None = None, unit: str = "gal",
             vehicle: bool = True) -> dict[str, Any]:
    """One record the AI reads from row ``r`` of a card statement: date, card, vehicle, fuel and quantity."""

    readings = [doc.reading("transaction_date", r, 0), doc.reading("card_number", r, 1),
                doc.reading("merchant_or_supplier", r, 3), doc.reading("fuel_type", r, 4, value=fuel), doc.reading("activity_quantity", r, 5, unit, value=quantity)]
    if vehicle:
        readings.insert(2, doc.reading("vehicle_or_equipment_id", r, 2))
    return {"readings": readings}


def statement_reply(rows: list[tuple[int, str]], wanted: list[int], *, kind: str = "fuel_card_statement",
                    extra: list[dict[str, Any]] | None = None, **over: Any) -> dict[str, Any]:
    doc = Doc(rows)
    return {"document_kind": kind, "kind_quote": rows[0][1], "kind_line": "L1",
            "document_values": [doc.reading("account_number", 1, 0, value="FC-90417")
                                | {"quote": "Account Number FC-90417", "line": "L2"}],
            "records": [purchase(doc, r, **over.get(r, {})) for r in wanted] + (extra or [])}


def statement_run(rows: list[tuple[int, str]], reply: dict[str, Any], **over: Any) -> tuple[af.AiFirstOutcome, dict[str, Any]]:
    return run(MOB, rows, FakeAI(reply), **{**ON, **over})


GOOD = statement_reply(STATEMENT, [FIRST, FIRST + 1, FIRST + 2, FIRST + 4])  # the purchases, not the car wash or the total


def items_of(outcome: af.AiFirstOutcome, field: str) -> list[dict[str, Any]]:
    return [i for i in outcome.outcome.result["items"] if i["field_name"] == field]


# --- the spec ---------------------------------------------------------------------------------------------------

def test_the_spec_is_its_own_opt_in_spec_of_the_mobile_fuel_type() -> None:
    spec = af.FLEET_FUEL_SPEC
    assert (spec.type_id, spec.spec_id, spec.aliases, spec.opt_in) == (MOB, "fleet_fuel", ("fleet_fuel",), True)
    assert af.specs_of(MOB) == [spec]
    assert spec.period == ("transaction_date",) and not spec.merge and not spec.pair_last
    assert spec.kind_value == af.FROM_RECORD and spec.allowed_kind_values == af.MOBILE_FUEL_VALUES
    assert spec.kinds == {"fuel_card_statement", "fuel_log"} and not spec.reopens_halts
    assert spec.key_fields[0] == "vehicle_or_equipment_id" and spec.identity[0] == "vehicle_or_equipment_id"
    assert {"gasoline", "diesel", "biodiesel", "cng", "lng", "propane", "b20", "biodiesel_blend"} <= spec.allowed_kind_values  # type: ignore[operator]


@pytest.mark.parametrize(("value", "chosen"), [
    ("CT-S1-MOBFUEL", set()),  # the type id never switches it on
    ("CT-S1-FUELQTY,CT-S2-ELEC,CT-S1-MOBFUEL", {af.GAS_TYPE, af.ELECTRICITY_TYPE}),
    ("fleet_fuel", {"fleet_fuel"}), ("FLEET_FUEL", {"fleet_fuel"}),
    ("natural_gas, other_fuels, fleet_fuel", {af.GAS_TYPE, "other_fuels", "fleet_fuel"}),
])
def test_only_its_own_name_switches_it_on(value: str, chosen: set[str]) -> None:
    assert af.chosen_specs(settings(ai_first_types=value)) == chosen


def test_the_mobile_type_id_does_not_read_a_statement_and_the_alias_does() -> None:
    po = pdf(STATEMENT)
    mobile_rules = rules(MOB, po)
    assert not af.wanted(settings(ai_first_types="CT-S1-MOBFUEL"), MOB, mobile_rules, po)
    assert not af.wanted(settings(ai_first_types=""), MOB, mobile_rules, po)
    assert af.wanted(settings(**ON), MOB, mobile_rules, po)


def test_the_gate_set_stays_exclusive_with_the_mobile_samples_added() -> None:
    po = pdf(STATEMENT)
    samples = [*GATE_SAMPLES, (MOB, rules(MOB, po), po)]
    assert af.overlapping_gates(samples) == []
    assert af.spec_for(MOB, rules(MOB, po), po) is af.FLEET_FUEL_SPEC
    assert [af.spec_for(*s) for s in samples if s[0] == MOB] == [af.FLEET_FUEL_SPEC] * 3  # type: ignore[arg-type]


def test_the_prompt_asks_for_one_record_per_purchase_and_leaves_out_what_is_no_fuel() -> None:
    ai = FakeAI(GOOD)
    statement_run(STATEMENT, GOOD)
    run(MOB, STATEMENT, ai, **ON)
    system = ai.calls[0]["system"]
    assert "vehicle fuel card statement, log or receipt" in system
    assert "one record per fuel purchase" in system and "Two fill-ups on one day are two records" in system
    assert "car washes" in system and "totals" in system and "payments" in system
    assert "fuel_card_statement, fuel_log, or other" in system
    assert "Claude" not in system
    assert "service_period_start" not in system  # a purchase has a date, not a period
    assert "vehicle_or_equipment_id" in system and "transaction_date" in system


# --- a card statement: several vehicles, same-day fill-ups ------------------------------------------------------

def test_a_card_statement_is_one_record_per_purchase_and_agrees_with_the_rules() -> None:
    outcome, ctx = statement_run(STATEMENT, GOOD)
    assert outcome.ran and outcome.held is None and not ctx["fallback"]
    quantities = by(outcome.outcome.result["items"], "activity_quantity")
    assert sorted(quantities) == [1, 2, 3, 4]
    assert [quantities[i]["normalized_value"] for i in (1, 2, 3, 4)] == [14.2, 8, 31.5, 22]
    assert all(quantities[i]["unit"] == "gal" for i in quantities)
    fuels = by(outcome.outcome.result["items"], "fuel_type")
    assert [fuels[i]["normalized_value"] for i in (1, 2, 3, 4)] == ["gasoline", "gasoline", "diesel", "b20"]
    assert "value_not_in_allowed_values" in fuels[4]["validation_flags"]  # a blend: the catalog has none, a person picks
    vehicles = by(outcome.outcome.result["items"], "vehicle_or_equipment_id")
    assert [vehicles[i]["normalized_value"] for i in (1, 2, 3, 4)] == ["Unit 12", "Unit 12", "Unit 07", "Unit 03"]
    dates = by(outcome.outcome.result["items"], "transaction_date")
    assert [dates[i]["normalized_value"] for i in (1, 2, 3, 4)] == ["2025-03-03", "2025-03-03", "2025-03-03", "2025-03-07"]
    for item in outcome.outcome.result["items"]:
        assert AI_DISAGREES not in item["validation_flags"] and af.POSSIBLE_DOUBLE_COUNT not in item["validation_flags"]
    assert quantities[1]["source_reference"]["bounding_box"] is not None


def test_two_fill_ups_of_one_vehicle_on_one_day_stay_two_records_each_matched_to_its_own_rule_row() -> None:
    outcome, ctx = statement_run(STATEMENT, GOOD)
    mine = {i["record_index"]: i["normalized_value"] for i in items_of(outcome, "activity_quantity")}
    assert mine[1] == 14.2 and mine[2] == 8  # not merged into one, not swapped
    rule_quantities = [i["normalized_value"] for i in ctx["rules"]["items"] if i["field_name"] == "activity_quantity"]
    assert sorted(rule_quantities) == [8, 14.2, 22, 31.5]
    core = ("activity_quantity", "fuel_type", "transaction_date", "vehicle_or_equipment_id")
    assert not [i for i in outcome.outcome.result["items"]
                if i["field_name"] in core and "ai_did_not_read" in i["validation_flags"]]  # every rule row met its record


def test_two_identical_fill_ups_the_same_day_are_two_matched_records() -> None:
    twin = (1, "03/12/2025 | 4418 | Unit 07 | Harbor Truck Stop | Diesel | 29.8 | 111.75")
    rows = [*HEAD, FILL_1, twin, twin]
    reply = statement_reply(rows, [FIRST, FIRST + 1, FIRST + 2])
    outcome, ctx = statement_run(rows, reply)
    quantities = items_of(outcome, "activity_quantity")
    assert [q["normalized_value"] for q in quantities] == [14.2, 29.8, 29.8]
    assert not any(AI_SUGGESTED in q["validation_flags"] or "ai_did_not_read" in q["validation_flags"] for q in quantities)
    assert not any(af.POSSIBLE_DOUBLE_COUNT in i["validation_flags"] for i in outcome.outcome.result["items"])
    assert len([i for i in ctx["rules"]["items"] if i["field_name"] == "activity_quantity"]) == 3


def test_a_car_wash_and_a_total_row_the_ai_reads_as_records_are_dropped_and_the_purchases_stand() -> None:
    doc = Doc(STATEMENT)
    wash = purchase(doc, FIRST + 3, unit="")  # "Car Wash | 1": the AI reads it as a purchase
    wash["readings"] = [r for r in wash["readings"] if r["field_name"] != "activity_quantity"] + [
        doc.reading("activity_quantity", FIRST + 3, 5, "gal")]
    total = {"readings": [doc.reading("vehicle_or_equipment_id", FIRST + 5, 0, value="Total"),
                          doc.reading("fuel_type", FIRST + 5, 0, value="Total"),
                          doc.reading("activity_quantity", FIRST + 5, 5, "gal")]}
    reply = statement_reply(STATEMENT, [FIRST, FIRST + 1, FIRST + 2, FIRST + 4], extra=[wash, total])
    outcome, _ = statement_run(STATEMENT, reply)
    assert outcome.held is None
    assert sorted(by(outcome.outcome.result["items"], "activity_quantity")) == [1, 2, 3, 4]
    summary = " ".join(str(w) for w in outcome.outcome.warnings) + str(outcome.outcome.result.get("notes"))
    assert "total_row 1" in summary


@pytest.mark.parametrize("printed", ["Car Wash", "Diesel Exhaust Fluid", "DEF", "Motor Oil", "Snacks", "Fuel Tax"])
def test_a_line_that_is_no_fuel_is_never_a_record(printed: str) -> None:
    assert af.drop_non_fuel_line({"fuel_type": printed}) == "non_fuel_line"


@pytest.mark.parametrize("printed", ["Diesel", "Unleaded", "Regular 87", "B20", "Propane", "CNG"])
def test_a_fuel_line_is_kept(printed: str) -> None:
    assert af.drop_non_fuel_line({"fuel_type": printed}) is None


def test_a_total_on_the_vehicle_column_is_dropped() -> None:
    assert af.drop_non_fuel_line({"vehicle_or_equipment_id": "Grand Total", "fuel_type": "Diesel"}) == "total_row"
    assert af.drop_non_fuel_line({"vehicle_or_equipment_id": "Unit 5", "fuel_type": "Diesel"}) is None


def test_a_non_fuel_record_is_counted_as_dropped_in_the_summary() -> None:
    doc = Doc(STATEMENT)
    wash = {"readings": [doc.reading("transaction_date", FIRST + 3, 0), doc.reading("fuel_type", FIRST + 3, 4),
                         doc.reading("activity_quantity", FIRST + 3, 5, "gal")]}
    reply = statement_reply(STATEMENT, [FIRST, FIRST + 1, FIRST + 2, FIRST + 4], extra=[wash])
    outcome, _ = statement_run(STATEMENT, reply)
    summary = " ".join(str(w) for w in outcome.outcome.warnings) + str(outcome.outcome.result.get("notes"))
    assert len(items_of(outcome, "activity_quantity")) == 4 and "non_fuel_line 1" in summary


# --- fuels --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("printed", "stored"), [
    ("Unleaded", "gasoline"), ("Regular Unleaded", "gasoline"), ("Premium Unleaded", "gasoline"), ("UNLD", "gasoline"),
    ("Gasoline", "gasoline"), ("Diesel", "diesel"), ("ULSD", "diesel"), ("Dyed Diesel", "diesel"),
    ("Diesel B20", "b20"), ("B5 Diesel", "b5"), ("B100", "biodiesel"), ("Biodiesel", "biodiesel"),
    ("CNG", "cng"), ("Compressed Natural Gas", "cng"), ("LNG", "lng"), ("Propane", "propane"), ("Autogas", "propane"),
    ("LPG", "propane"), ("Renewable Diesel", "renewable_diesel"), ("Flex Fuel", "e85"),
    ("Jet A", "jet_fuel"), ("Hydrogen", "hydrogen"), ("Electric", "electric"), ("Gas", "natural_gas")])
def test_fuel_names_as_the_mobile_rules_store_them(printed: str, stored: str) -> None:
    assert af.mobile_fuel_of(printed) == stored


@pytest.mark.parametrize(("printed", "allowed"), [
    ("Unleaded", True), ("Diesel B20", True), ("B100", True), ("CNG", True), ("Renewable Diesel", True),
    ("Hydrogen", False), ("Electric", False), ("Gas", False), ("Kerosene", False)])
def test_what_the_rules_reader_does_not_read_as_a_vehicle_fuel_is_outside_the_allowed_set(printed: str, allowed: bool) -> None:
    assert (af.mobile_fuel_of(printed) in af.MOBILE_FUEL_VALUES) is allowed


def test_an_unknown_fuel_is_kept_as_printed_and_holds_the_document() -> None:
    rows = [*HEAD, FILL_1, (1, "03/09/2025 | 4420 | Unit 21 | Quayside Gas | Hydrogen | 6.0 | 90.00")]
    reply = statement_reply(rows, [FIRST, FIRST + 1])
    outcome, _ = statement_run(rows, reply)
    assert outcome.held and "fuel other than" in outcome.held and "Claude" not in outcome.held
    fuels = by(outcome.outcome.result["items"], "fuel_type")
    assert fuels[2]["normalized_value"] == "hydrogen" and fuels[2]["raw_value"] == "Hydrogen"
    assert accept_all(outcome.outcome.result).accept == []


def test_a_blend_the_catalog_does_not_list_is_kept_for_a_person_not_held() -> None:
    outcome, _ = statement_run(STATEMENT, GOOD)
    assert outcome.held is None
    blend = next(i for i in items_of(outcome, "fuel_type") if i["raw_value"] == "Diesel B20")
    assert blend["normalized_value"] == "b20" and "value_not_in_allowed_values" in blend["validation_flags"]
    assert blend["candidate_id"] not in {c["candidate_id"] for c in accept_all(outcome.outcome.result).accept}


# --- the rules check ----------------------------------------------------------------------------------------------

def test_a_different_quantity_keeps_the_ais_flagged_with_the_rules_value_and_accept_all_skips_it() -> None:
    def rules_say_31(result: dict[str, Any]) -> None:
        for item in result["items"]:
            if item["field_name"] == "activity_quantity" and item["normalized_value"] == 31.5:
                item["normalized_value"] = 31.0

    outcome, _ = run(MOB, STATEMENT, FakeAI(GOOD), rules_edit=rules_say_31, **ON)
    quantity = next(i for i in items_of(outcome, "activity_quantity") if i["normalized_value"] == 31.5)
    assert AI_DISAGREES in quantity["validation_flags"] and quantity["ai_alternative"]["value"] == 31.0
    assert quantity["ai_alternative"]["read_by"] == "rules"
    assert quantity["candidate_id"] not in {c["candidate_id"] for c in accept_all(outcome.outcome.result).accept}
    agreeing = next(i for i in items_of(outcome, "activity_quantity") if i["normalized_value"] == 14.2)
    assert AI_DISAGREES not in agreeing["validation_flags"]


def test_a_row_the_ai_misses_is_kept_from_the_rules_and_flagged() -> None:
    reply = statement_reply(STATEMENT, [FIRST, FIRST + 1, FIRST + 4])  # the diesel fill-up is missed
    outcome, _ = statement_run(STATEMENT, reply)
    missed = [i for i in items_of(outcome, "activity_quantity") if i["normalized_value"] == 31.5]
    assert missed and "ai_did_not_read" in missed[0]["validation_flags"]
    assert missed[0]["candidate_id"] not in {c["candidate_id"] for c in accept_all(outcome.outcome.result).accept}
    assert len(items_of(outcome, "activity_quantity")) == 4


def test_a_purchase_only_the_ai_read_is_a_suggestion_for_a_person() -> None:
    rows = [*HEAD, FILL_1, FILL_2, DIESEL, BLEND]
    ai_rows = [*rows, (1, "03/20/2025 | 4417 | Unit 12 | Pinecrest Fuel | Unleaded | 9.9 | 34.65")]

    def drop_last(result: dict[str, Any]) -> None:  # the rules never saw the 03/20 purchase
        result["items"] = [i for i in result["items"] if i.get("record_index") != 5]

    reply = statement_reply(ai_rows, [FIRST, FIRST + 1, FIRST + 2, FIRST + 3, FIRST + 4])
    outcome, _ = run(MOB, ai_rows, FakeAI(reply), rules_edit=drop_last, **ON)
    suggested = [i for i in items_of(outcome, "activity_quantity") if i["normalized_value"] == 9.9]
    assert suggested and AI_SUGGESTED in suggested[0]["validation_flags"]


def test_a_different_fuel_than_the_rules_holds_the_document() -> None:
    def rules_say_diesel(result: dict[str, Any]) -> None:
        for item in result["items"]:
            if item["field_name"] == "fuel_type" and item["record_index"] == 1:
                item["normalized_value"] = "diesel"

    outcome, _ = run(MOB, STATEMENT, FakeAI(GOOD), rules_edit=rules_say_diesel, **ON)
    assert outcome.held and "different fuel" in outcome.held
    assert accept_all(outcome.outcome.result).accept == []


def test_a_document_the_ai_does_not_read_as_a_statement_or_log_is_held() -> None:
    reply = statement_reply(STATEMENT, [FIRST, FIRST + 1, FIRST + 2, FIRST + 4], kind="other")
    outcome, _ = statement_run(STATEMENT, reply)
    assert outcome.held and "did not read all of this document" in outcome.held


def test_a_kind_word_of_another_spec_is_refused_by_the_reply_schema() -> None:
    reply = statement_reply(STATEMENT, [FIRST], kind="fuel_delivery")
    outcome, ctx = statement_run(STATEMENT, reply)
    assert any(w.startswith("ai_unavailable") for w in outcome.outcome.warnings)  # the schema refuses the reply
    assert outcome.held is None and len(outcome.outcome.result["items"]) == len(ctx["rules"]["items"])  # rules stand


# --- the rules' holds stay -------------------------------------------------------------------------------------

EV_STATEMENT = [(1, "Voltway EV Charging - Fleet Statement"), (1, "Date | Vehicle | kWh | Amount"),
                (1, "03/03/2025 | Van 2 | 40.5 | 12.00")]
NO_FUEL = [(1, "Misc notes"), (1, "Nothing about fuel")]


@pytest.mark.parametrize("rows", [EV_STATEMENT, NO_FUEL])
def test_a_document_the_mobile_rules_halt_on_is_never_read_by_the_ai(rows: list[tuple[int, str]]) -> None:
    po = pdf(rows)
    halted = rules(MOB, po)
    assert halted["halt_reason"] and not halted.get("halt_ai_may_read")
    assert not af.wanted(settings(**ON), MOB, halted, po)
    assert not af.wanted(settings(**ON), MOB, {**halted, "halt_ai_may_read": True}, po)  # the spec does not reopen halts


# --- quantities ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("number", "unit", "expected"), [
    (14.2, "gal", (14.2, "gal", False)), (44.0, "L", (44, "L", False)), (30, "kg", (30, "kg", False)),
    (2, "MMBtu", (2, "MMBtu", False)), (10, "therm", (1, "MMBtu", True))])
def test_quantities_are_stored_as_the_mobile_rules_store_them(number: float, unit: str, expected: tuple[Any, ...]) -> None:
    got = af.canonical_quantity(MOB, number, unit, {"fuel_type": "diesel"}, af.FLEET_FUEL_SPEC)
    assert got == expected
    normalized = fuel_units.normalize_quantity(number, unit)
    assert (got[0], got[1]) == (af._clean(normalized.value), normalized.unit)


@pytest.mark.parametrize("unit", ["kWh", "MWh"])
def test_electricity_is_no_fuel_quantity(unit: str) -> None:
    with pytest.raises(ValueError):
        af.canonical_quantity(MOB, 5, unit, {}, af.FLEET_FUEL_SPEC)


def test_a_distance_is_no_quantity_of_fuel_the_catalog_has_it_only_as_an_ai_only_field() -> None:
    names = [str(t["field_id"]) for t in targets(MOB)]
    assert "distance" not in names  # ai_only fields are not asked here: nothing in this spec reads odometers or miles
    quantity = next(t for t in targets(MOB) if t["field_id"] == "activity_quantity")
    assert "mi" not in quantity["expected_units"] and "km" not in quantity["expected_units"]


# --- a card statement longer than a part: a row repeated across the break is counted once -----------------------

def test_a_row_printed_on_both_sides_of_a_part_boundary_is_counted_once() -> None:
    page_two = (2, "03/08/2025 | 4418 | Unit 07 | Harbor Truck Stop | Diesel | 30.2 | 113.25")
    tail = (2, "03/09/2025 | 4418 | Unit 07 | Harbor Truck Stop | Diesel | 30.2 | 113.25")  # a genuine second row
    rows = [*HEAD, FILL_1, FILL_2, page_two, tail]
    first = statement_reply(rows, [FIRST, FIRST + 1, FIRST + 2])
    second = statement_reply(rows, [FIRST + 2, FIRST + 3])  # the last row of part 1 is read again in part 2
    second["document_values"] = []
    ai = FakeAI(first, second)
    outcome, _ = run(MOB, rows, ai, ai_window_pages=1, **ON)
    assert len(ai.calls) == 2
    quantities = items_of(outcome, "activity_quantity")
    assert [q["normalized_value"] for q in quantities] == [14.2, 8, 30.2, 30.2]  # the repeat is one, the next row stays


def test_two_genuine_rows_that_read_alike_in_two_parts_are_two_records() -> None:
    same_a = (1, "03/12/2025 | 4418 | Unit 07 | Harbor Truck Stop | Diesel | 29.8 | 111.75")
    same_b = (2, "03/12/2025 | 4418 | Unit 07 | Harbor Truck Stop | Diesel | 29.8 | 111.75")
    rows = [*HEAD, same_a, same_b]
    ai = FakeAI(statement_reply(rows, [FIRST]), {**statement_reply(rows, [FIRST + 1]), "document_values": []})
    outcome, _ = run(MOB, rows, ai, ai_window_pages=1, **ON)
    assert len(items_of(outcome, "activity_quantity")) == 2


# --- fuel logs: CSV and XLSX --------------------------------------------------------------------------------------

LOG = {("Log", 1): ["Date", "Vehicle", "Fuel", "Litres", "Odometer"],
       ("Log", 2): ["2025-04-02", "VAN-4", "Diesel", "58.2", "41210"],
       ("Log", 3): ["2025-04-02", "VAN-4", "Diesel", "12.5", "41388"],
       ("Log", 4): ["2025-04-09", "VAN-9", "Unleaded", "44.0", "10231"]}


def log_reply(output: dict[str, Any], rows: tuple[int, ...], unit: str = "L", kind: str = "fuel_log") -> dict[str, Any]:
    at = {line.text: line.alias for line in row_lines(output)}
    records = []
    for r in rows:
        cells = LOG[("Log", r)]
        row_text = " | ".join(cells)
        records.append({"readings": [rd("transaction_date", cells[0], cells[0], at[row_text]),
                                     rd("vehicle_or_equipment_id", cells[1], cells[1], at[row_text]),
                                     rd("fuel_type", cells[2], cells[2], at[row_text]),
                                     rd("activity_quantity", cells[3], cells[3], at[row_text], unit)]})
    return {"document_kind": kind, "kind_quote": "Litres", "kind_line": at[" | ".join(LOG[("Log", 1)])],
            "document_values": [], "records": records}


def log_run(reply: dict[str, Any], output: dict[str, Any], **over: Any) -> tuple[af.AiFirstOutcome, dict[str, Any]]:
    from backend.app.services.ai_extraction import AiExtraction, AssistOutcome
    from backend.tests.services.test_ai_first_extraction import ORG, FakeLedger

    rule_result = rules(MOB, output)
    extraction = AiExtraction(settings=settings(**{**ON, **over}), client_factory=lambda s: FakeAI(reply), ledger=FakeLedger())
    outcome = af.AiFirstExtraction(extraction).run(
        parser_output=output, rule_result=rule_result, targets=targets(MOB), canonical_type_id=MOB, file_name="log.csv",
        org_id=ORG, engagement_id="ENG-1", started=None, fallback=lambda: AssistOutcome(rule_result))
    return outcome, rule_result


def test_a_fuel_log_in_litres_keeps_litres_and_two_fill_ups_one_day_stay_two() -> None:
    output = _sheet(LOG)
    outcome, rule_result = log_run(log_reply(output, (2, 3, 4)), output)
    assert outcome.ran and outcome.held is None, outcome.held
    quantities = items_of(outcome, "activity_quantity")
    assert [(q["normalized_value"], q["unit"]) for q in quantities] == [(58.2, "L"), (12.5, "L"), (44, "L")]
    assert [f["normalized_value"] for f in items_of(outcome, "fuel_type")] == ["diesel", "diesel", "gasoline"]
    assert [v["normalized_value"] for v in items_of(outcome, "vehicle_or_equipment_id")] == ["VAN-4", "VAN-4", "VAN-9"]
    assert not any(AI_DISAGREES in i["validation_flags"] or AI_SUGGESTED in i["validation_flags"]
                   for i in outcome.outcome.result["items"])
    assert len([i for i in rule_result["items"] if i["field_name"] == "activity_quantity"]) == 3  # the rules read the same


def test_a_fuel_log_with_an_odometer_never_reads_it_as_a_quantity() -> None:
    output = _sheet(LOG)
    reply = log_reply(output, (2,))
    at = {line.text: line.alias for line in row_lines(output)}
    reply["records"][0]["readings"][-1] = rd("activity_quantity", "41210", "41210", at["2025-04-02 | VAN-4 | Diesel | 58.2 | 41210"], "L")
    outcome, _ = log_run(reply, output)
    quantity = items_of(outcome, "activity_quantity")
    assert not any(q["normalized_value"] == 41210 and AI_DISAGREES not in q["validation_flags"]
                   and AI_SUGGESTED not in q["validation_flags"] for q in quantity)  # at most flagged, never plain


# --- the pairing of many same-day rows ---------------------------------------------------------------------------

def _ai_row(date: str, vehicle: str, quantity: float, line: str, fuel: str = "diesel") -> af.AiRecord:
    record = af.AiRecord()
    for name, value in (("transaction_date", date), ("vehicle_or_equipment_id", vehicle), ("fuel_type", fuel)):
        record.add(af.Value(name, str(value), value, None, {}, 0.8, True))
    record.add(af.Value("activity_quantity", str(quantity), quantity, "gal", {"source_reference_id": line}, 0.8, True))
    return record


def _rule_row(date: str, vehicle: str, quantity: float) -> dict[str, dict[str, Any]]:
    def item(value: Any, unit: str | None = None) -> dict[str, Any]:
        return {"normalized_value": value, "unit": unit, "raw_value": str(value), "validation_flags": []}

    return {"transaction_date": item(date), "vehicle_or_equipment_id": item(vehicle), "activity_quantity": item(quantity, "gal")}


def test_many_rows_on_one_day_pair_by_vehicle_and_quantity_not_by_order() -> None:
    ai = [_ai_row("2025-03-03", "Unit 12", 8, "a"), _ai_row("2025-03-03", "Unit 07", 31.5, "b"),
          _ai_row("2025-03-03", "Unit 12", 14.2, "c")]
    rule = [_rule_row("2025-03-03", "Unit 12", 14.2), _rule_row("2025-03-03", "Unit 12", 8),
            _rule_row("2025-03-03", "Unit 07", 31.5)]
    pairs = af.match(ai, rule, af.FLEET_FUEL_SPEC)
    assert sorted(pairs) == [(0, 1), (1, 2), (2, 0)]


def test_identical_same_day_rows_pair_in_order_and_an_extra_one_stays_alone() -> None:
    ai = [_ai_row("2025-03-12", "Unit 07", 29.8, "a"), _ai_row("2025-03-12", "Unit 07", 29.8, "b"),
          _ai_row("2025-03-12", "Unit 07", 29.8, "c")]
    rule = [_rule_row("2025-03-12", "Unit 07", 29.8), _rule_row("2025-03-12", "Unit 07", 29.8)]
    pairs = af.match(ai, rule, af.FLEET_FUEL_SPEC)
    assert pairs[:2] == [(0, 0), (1, 1)] and pairs[2:] == [(2, None)]  # no "one left on each side" pairing


@pytest.mark.parametrize(("a", "b", "same"), [
    ("Unit 012", "12", True), ("UNIT #12", "unit 12", True), ("Truck 7", "007", True), ("veh. 12", "No. 12", True),
    ("12", "12A", False), ("Trailer 12", "Truck 12", False), ("Trailer 12", "12", False), ("Unit 12", "Unit 21", False),
    ("VAN-4", "van4", True), ("VAN-4", "VAN-9", False), ("A12", "12", False)])
def test_vehicle_ids_compare_without_unit_words_case_and_leading_zeros_only_for_digits(a: str, b: str, same: bool) -> None:
    assert (af.vehicle_code(a) == af.vehicle_code(b)) is same


def test_a_vehicle_printed_as_a_bare_number_pairs_and_agrees_with_the_rules_unit_012() -> None:
    ai = [_ai_row("2025-03-03", "12", 14.2, "a")]
    rule = [_rule_row("2025-03-03", "Unit 012", 14.2), _rule_row("2025-03-03", "Unit 07", 31.5)]
    assert af.match(ai, rule, af.FLEET_FUEL_SPEC)[0] == (0, 0)
    rule_item = {"normalized_value": "Unit 012", "validation_flags": []}
    value = af.Value("vehicle_or_equipment_id", "12", "12", None, {}, 0.8, True)
    assert af._agrees("vehicle_or_equipment_id", {"value_type": "string"}, rule_item, value)
    assert value.normalized == "12"  # what is stored is what the AI read, as printed


def test_a_vehicle_12_and_12a_never_pair_and_never_agree() -> None:
    ai = [_ai_row("2025-03-03", "12A", 14.2, "a")]
    rule = [_rule_row("2025-03-03", "12", 14.2)]
    assert sorted(af.match(ai, rule, af.FLEET_FUEL_SPEC), key=str) == sorted([(0, None), (None, 0)], key=str)
    value = af.Value("vehicle_or_equipment_id", "12A", "12A", None, {}, 0.8, True)
    assert not af._agrees("vehicle_or_equipment_id", {"value_type": "string"}, {"normalized_value": "12"}, value)


def test_a_vehicle_printed_with_an_asset_class_word_stays_apart_on_one_document() -> None:
    ai = [_ai_row("2025-03-03", "Trailer 12", 14.2, "a")]
    rule = [_rule_row("2025-03-03", "Truck 12", 14.2)]
    assert sorted(af.match(ai, rule, af.FLEET_FUEL_SPEC), key=str) == sorted([(0, None), (None, 0)], key=str)


def test_a_record_with_no_vehicle_on_one_side_still_pairs_on_day_and_quantity() -> None:
    ai = [_ai_row("2025-03-03", "", 14.2, "a")]
    rule = [_rule_row("2025-03-03", "Unit 12", 14.2), _rule_row("2025-03-03", "Unit 07", 31.5)]
    assert af.match(ai, rule, af.FLEET_FUEL_SPEC)[0] == (0, 0)


def test_fleet_rows_of_one_day_never_pair_across_two_different_vehicles() -> None:
    ai = [_ai_row("2025-03-03", "U07", 20, "a"), _ai_row("2025-03-03", "U12", 10, "b"),
          _ai_row("2025-03-03", "U12", 20, "c"), _ai_row("2025-03-03", "U07", 30, "d")]
    rule = [_rule_row("2025-03-03", "U12", 10), _rule_row("2025-03-03", "U12", 20),
            _rule_row("2025-03-03", "U07", 10), _rule_row("2025-03-03", "U07", 30)]
    pairs = dict(af.match(ai, rule, af.FLEET_FUEL_SPEC))
    assert pairs[1] == 0 and pairs[2] == 1 and pairs[3] == 3
    assert pairs.get(0) in (None, 2)  # U07 20 is never U12 20 (rule 1)
    assert 1 not in [j for i, j in pairs.items() if i == 0]


def test_a_vehicle_the_rules_did_not_read_does_not_pull_another_vehicles_row() -> None:
    ai = [_ai_row("2025-03-03", "U07", 99, "a"), _ai_row("2025-03-03", "U12", 5, "b")]
    rule = [_rule_row("2025-03-03", "U12", 5)]
    pairs = af.match(ai, rule, af.FLEET_FUEL_SPEC)
    assert (1, 0) in pairs and (0, None) in pairs


def _facility_row(facility: str, quantity: float, line: str) -> af.AiRecord:
    record = af.AiRecord()
    for name, value in (("service_period_start", "2025-02-10"), ("service_period_end", "2025-02-10"),
                        ("facility_name", facility), ("fuel_type", "propane")):
        record.add(af.Value(name, str(value), value, None, {}, 0.8, True))
    record.add(af.Value("activity_quantity", str(quantity), quantity, "gal", {"source_reference_id": line}, 0.8, True))
    return record


def _facility_rule(facility: str, quantity: float) -> dict[str, dict[str, Any]]:
    def item(value: Any, unit: str | None = None) -> dict[str, Any]:
        return {"normalized_value": value, "unit": unit, "raw_value": str(value), "validation_flags": []}

    return {"service_period_start": item("2025-02-10"), "service_period_end": item("2025-02-10"),
            "facility_name": item(facility), "fuel_type": item("propane"), "activity_quantity": item(quantity, "gal")}


def test_other_fuels_same_day_rows_never_pair_across_two_different_sites() -> None:
    ai = [_facility_row("North", 500, "a"), _facility_row("North", 300, "b"), _facility_row("South", 500, "c"),
          _facility_row("South", 200, "d")]
    rule = [_facility_rule("North", 450), _facility_rule("North", 300), _facility_rule("South", 500),
            _facility_rule("South", 200)]
    pairs = dict(af.match(ai, rule, af.OTHER_FUELS_SPEC))
    assert pairs[1] == 1 and pairs[2] == 2 and pairs[3] == 3
    assert pairs[0] != 2  # North 500 is not South 500


def test_a_quantity_read_differently_pairs_with_the_one_row_left_so_the_difference_is_flagged_not_doubled() -> None:
    ai = [_ai_row("2025-03-03", "Unit 12", 14.3, "a"), _ai_row("2025-03-03", "Unit 12", 8, "b")]
    rule = [_rule_row("2025-03-03", "Unit 12", 14.2), _rule_row("2025-03-03", "Unit 12", 8)]
    pairs = af.match(ai, rule, af.FLEET_FUEL_SPEC)
    assert sorted(pairs) == [(0, 0), (1, 1)]  # the exact one first, then the day's last pair: the field check flags 14.3


def test_a_day_with_two_unmatched_rows_each_side_is_left_unpaired_rather_than_guessed() -> None:
    ai = [_ai_row("2025-03-03", "Unit 12", 14.3, "a"), _ai_row("2025-03-03", "Unit 12", 9.9, "b")]
    rule = [_rule_row("2025-03-03", "Unit 12", 14.2), _rule_row("2025-03-03", "Unit 12", 8)]
    assert sorted(af.match(ai, rule, af.FLEET_FUEL_SPEC), key=str) == sorted(
        [(0, None), (1, None), (None, 0), (None, 1)], key=str)


def test_other_specs_pair_as_before() -> None:
    ai = [af.AiRecord()]
    ai[0].add(af.Value("service_period_start", "x", "2025-01-01", None, {}, 0.8, True))
    ai[0].add(af.Value("service_period_end", "x", "2025-01-31", None, {}, 0.8, True))
    rule = [{"service_period_start": {"normalized_value": "2025-01-01", "validation_flags": []},
             "service_period_end": {"normalized_value": "2025-01-31", "validation_flags": []}}]
    assert af.match(ai, rule, af.NATURAL_GAS) == [(0, 0)]


# --- the answer-key harness and the fictional set --------------------------------------------------------------

def test_the_spec_is_in_the_harness_run() -> None:
    from backend.tools.accuracy import ai_first_compare as cmp

    assert "fleet_fuel" in cmp.switched_on().split(",")
    assert "fleet_fuel" in af.chosen_specs(settings(ai_first_types=cmp.switched_on()))


# --- a card number is never stored ---------------------------------------------------------------------------------

LUHN_CARD = "4111111111111111"  # a Luhn-valid test number: fictional


def _masked_doc(rows: list[tuple[int, str]]) -> Doc:
    """The document as the AI is shown it: every card number as ****last4."""

    return Doc([(page, text.replace(LUHN_CARD, "****1111")) for page, text in rows])


def test_the_ai_is_shown_the_card_masked_its_quote_locates_and_it_agrees_with_the_rules() -> None:
    rows = [*HEAD, (1, f"03/03/2025 | {LUHN_CARD} | Unit 12 | Pinecrest Fuel | Unleaded | 14.2 | 49.70")]
    doc = _masked_doc(rows)
    assert doc.cells[(FIRST, 1)][0] == "****1111"
    reply = statement_reply(rows, [FIRST])
    reply["records"][0] = purchase(doc, FIRST)
    ai = FakeAI(reply)
    outcome, ctx = run(MOB, rows, ai, **ON)
    assert LUHN_CARD not in str(ai.calls[0]["content"]) and "****1111" in str(ai.calls[0]["content"])
    assert LUHN_CARD not in str(outcome.outcome.result)
    flags = [f for i in outcome.outcome.result["items"] for f in i["validation_flags"]]
    assert "ai_quote_not_found" not in flags and AI_DISAGREES not in flags and outcome.held is None
    card = next(i for i in items_of(outcome, "card_number"))
    assert card["normalized_value"] == "****1111" and card["raw_value"] == "****1111"
    for rule in (i for i in ctx["rules"]["items"] if i["field_name"] == "card_number" and i["normalized_value"]):
        assert rule["normalized_value"] == card["normalized_value"]  # the rules mask it the same way


def test_a_card_in_another_cell_or_a_grouped_number_is_masked_in_what_the_ai_is_shown() -> None:
    rows = [*HEAD, (1, f"03/03/2025 | 4111 1111 1111 1111 | Unit 12 card {LUHN_CARD} | Pinecrest Fuel | Unleaded | 14.2 | 49.70")]
    ai = FakeAI(statement_reply([*HEAD, FILL_1], [FIRST]))
    run(MOB, rows, ai, **ON)
    shown = str(ai.calls[0]["content"])
    assert LUHN_CARD not in shown and "4111 1111 1111 1111" not in shown


GROUPED = "4111 1111 1111 1111"


def _texts(po: dict[str, Any]) -> str:
    from backend.app.services.ai_locator import document_lines, row_lines

    return " || ".join(line.text for build in (document_lines, row_lines) for line in build(po))


@pytest.mark.parametrize("line", [
    f"Account Number {GROUPED}", f"Account Number {LUHN_CARD}", f"Meter Number {LUHN_CARD}", f"NMI {LUHN_CARD}",
    f"MPAN {GROUPED}", f"ESI ID {GROUPED} 12", f"Statement Number {LUHN_CARD}", f"Invoice Number {GROUPED}",
    f"PO Number {LUHN_CARD}", f"Account {GROUPED}", f"Customer Number {LUHN_CARD}", f"Card Account Number {LUHN_CARD}"])
def test_a_number_labelled_account_meter_nmi_mpan_esi_statement_invoice_or_po_is_never_masked(line: str) -> None:
    for title in ("Northwind Gas Company - Natural Gas Statement", "Northwind Electric - Bill", "Ironbridge Fleet Fuel Card"):
        assert line in _texts(pdf([(1, title), (1, line), (1, "Usage 1,200 kWh")]))


@pytest.mark.parametrize(("line", "kept"), [
    (f"Card Number {LUHN_CARD}", "****1111"), (f"Fuel Card {GROUPED}", "****1111"), (f"Card # {GROUPED}", "****1111"),
    ("Cardholder card 4111-1111-1111-1111", "****1111"), ("Credit card 4111 1111 1111 1111 110", "****1110")])
def test_a_card_labelled_luhn_number_is_masked_grouped_or_not(line: str, kept: str) -> None:
    shown = _texts(pdf([(1, "Ironbridge Fleet Fuel Card - Statement"), (1, line)]))
    assert kept in shown and "4111 1111" not in shown and LUHN_CARD not in shown and "4111-1111" not in shown
    assert "1111 1111 1111 1111 1" not in shown


def test_the_last_four_are_the_whole_numbers_true_last_four_and_a_number_over_19_digits_is_left() -> None:
    from backend.app.services.ai_locator import mask_cards

    assert mask_cards("4111 1111 1111 1111 110") == "****1110"  # 19 digits: not the fourth group
    assert mask_cards("4111111111111111110") == "****1110"
    assert mask_cards("4111 1111 1111 1111 1111") == "4111 1111 1111 1111 1111"  # 20 digits
    assert mask_cards("4111 1111 1111 1112") == "4111 1111 1111 1112"  # not Luhn-valid: not a card
    assert mask_cards("order 12 of 4111 1111") == "order 12 of 4111 1111"


def test_a_luhn_number_in_the_card_column_of_a_fleet_statement_is_masked_and_other_columns_are_not() -> None:
    rows = [*HEAD, (1, f"03/03/2025 | {LUHN_CARD} | Unit 12 | Pinecrest Fuel | Unleaded | 14.2 | 49.70")]
    assert "****1111" in _texts(pdf(rows)) and LUHN_CARD not in _texts(pdf(rows))
    elsewhere = [*HEAD[:3], (1, "Date | Card | Vehicle | Account | Product | Gallons | Amount"),
                 (1, f"03/03/2025 | 4417 | Unit 12 | {LUHN_CARD} | Unleaded | 14.2 | 49.70")]
    assert LUHN_CARD in _texts(pdf(elsewhere))  # an Account column keeps its number, whatever the document is


def test_a_luhn_number_in_the_card_column_of_a_csv_and_an_xlsx_is_masked() -> None:
    import csv
    import tempfile
    from pathlib import Path

    from backend.app.adapters.parsers.csv_parser import CsvParser

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "log.csv"
        with path.open("w", newline="") as handle:
            csv.writer(handle).writerows([["Date", "Card", "Vehicle", "Litres", "Account"],
                                          ["2025-04-02", LUHN_CARD, "VAN-4", "58.2", LUHN_CARD]])
        parsed = CsvParser().parse(str(path), document_id="D", processing_run_id="R")
    output = parsed.model_dump() if hasattr(parsed, "model_dump") else parsed
    row = next(t for t in _texts(output).split(" || ") if t.startswith("2025-04-02"))
    assert row == "2025-04-02 | ****1111 | VAN-4 | 58.2 | " + LUHN_CARD  # the Account column keeps its number
    sheet = _sheet({("Log", 1): ["Date", "Card", "Vehicle", "Account"], ("Log", 2): ["2025-04-02", LUHN_CARD, "VAN-4", LUHN_CARD]})
    shown = _texts(sheet)
    assert "2025-04-02 | ****1111 | VAN-4 | " + LUHN_CARD in shown


def test_a_header_line_of_column_names_with_card_makes_every_16_digit_number_of_the_document_a_card() -> None:
    rows = [(1, "Ironbridge Fleet Fuel - Statement"), (1, "Date Card Vehicle Fuel Gallons"),
            (1, f"03/03/2025 {LUHN_CARD} Unit 12 Unleaded 14.2"), (1, f"03/04/2025 {GROUPED} Unit 07 Diesel 31.5")]
    shown = _texts(pdf(rows))
    assert LUHN_CARD not in shown and GROUPED not in shown and shown.count("****1111") >= 2
    assert "Date Card Vehicle Fuel Gallons" in shown


def test_a_card_header_on_page_one_covers_the_rows_of_page_two_and_a_later_part() -> None:
    rows = [*HEAD, (1, "03/03/2025 | 4417 | Unit 12 | Pinecrest Fuel | Unleaded | 14.2 | 49.70"),
            (2, f"Unit 07 trip card record {LUHN_CARD} Diesel 31.5"), (3, f"{GROUPED} Unit 03 Diesel 22.0")]
    shown = _texts(pdf(rows))
    assert LUHN_CARD not in shown and GROUPED not in shown


def test_a_document_with_no_card_header_keeps_every_number_whatever_its_digits() -> None:
    bill = pdf([(1, "Northwind Electric - Bill"), (1, "Pay by credit card or cheque"), (1, f"Reference {LUHN_CARD}"),
                (1, f"Barcode {GROUPED}"), (1, LUHN_CARD)])
    shown = _texts(bill)
    assert LUHN_CARD in shown and GROUPED in shown
    labelled = pdf([(1, "Ironbridge Fleet Fuel - Statement"), (1, "Date | Card | Vehicle | Account"),
                    (1, f"Account Number {LUHN_CARD}"), (1, f"Customer {GROUPED}"), (1, f"Invoice {LUHN_CARD}")])
    assert _texts(labelled).count(LUHN_CARD) >= 2 and GROUPED in _texts(labelled)  # card document, account wording: kept


def test_a_csv_header_with_a_digit_is_a_header_and_a_section_row_does_not_replace_it() -> None:
    import csv
    import tempfile
    from pathlib import Path

    from backend.app.adapters.parsers.csv_parser import CsvParser

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "log.csv"
        with path.open("w", newline="") as handle:
            csv.writer(handle).writerows([["Date", "Card # (16)", "Vehicle", "Litres"], ["Truck A", "", "", ""],
                                          ["2025-04-02", LUHN_CARD, "VAN-4", "58.2"]])
        parsed = CsvParser().parse(str(path), document_id="D", processing_run_id="R")
    output = parsed.model_dump() if hasattr(parsed, "model_dump") else parsed
    shown = _texts(output)
    assert "****1111" in shown and LUHN_CARD not in shown
    from backend.app.services.ai_locator import _is_card_label

    assert _is_card_label("Card # (16)") and _is_card_label("Card No. 16") and not _is_card_label("Truck A")


@pytest.mark.parametrize("label", ["Acct/Card", "Account / Card", "Card/Acct", "Account/Card Number"])
def test_a_label_that_pairs_account_and_card_is_a_card_label(label: str) -> None:
    assert LUHN_CARD not in _texts(pdf([(1, f"{label} {LUHN_CARD}")]))
    sheet = _texts(_sheet({("Log", 1): ["Date", label, "Vehicle"], ("Log", 2): ["2025-04-02", LUHN_CARD, "VAN-4"]}))
    assert LUHN_CARD not in sheet and "****1111" in sheet


def test_gas_and_electricity_bills_with_grouped_account_numbers_read_exactly_as_before() -> None:
    from backend.tests.services.test_ai_first_extraction import GAS, ELEC_BILL, elec_reply, gas_reply, gas_statement

    rows = gas_statement()
    rows[1] = (1, f"Account Number {GROUPED}")
    reply = gas_reply(rows)
    reply["document_values"][0] = rd("account_number", GROUPED, f"Account Number {GROUPED}", "L2")
    ai = FakeAI(reply)
    outcome, _ = run(GAS, rows, ai)
    assert GROUPED in str(ai.calls[0]["content"])
    flags = [f for i in outcome.outcome.result["items"] for f in i["validation_flags"]]
    assert AI_DISAGREES not in flags and "ai_quote_not_found" not in flags and outcome.held is None
    account = next(i for i in outcome.outcome.result["items"] if i["field_name"] == "account_number" and i["normalized_value"])
    assert account["normalized_value"] == GROUPED
    bill = [*ELEC_BILL[:1], (1, f"Account Number {GROUPED}"), *ELEC_BILL[2:]]
    elec = elec_reply()
    elec["document_values"] = [rd("account_number", GROUPED, f"Account Number {GROUPED}", "L2")]
    ai = FakeAI(elec)
    outcome, _ = run(af.ELECTRICITY_TYPE, bill, ai)
    assert GROUPED in str(ai.calls[0]["content"]) and outcome.held is None
    assert not [i for i in outcome.outcome.result["items"] if AI_DISAGREES in i["validation_flags"]]


def test_other_specs_keep_their_values_as_printed() -> None:
    assert not af.OTHER_FUELS_SPEC.mask_cards and not af.NATURAL_GAS.mask_cards and af.FLEET_FUEL_SPEC.mask_cards


# --- fuel lines with tax or fee wording are fuel; DEF and fuel surcharges are not ------------------------------------

REAL_FUEL = ["Diesel - tax exempt", "Off-road Diesel Tax Free", "Unleaded (incl. excise)", "Diesel incl. federal excise tax",
             "Regular Unleaded w/ discount", "Diesel (tax paid)"]
NOT_FUEL = ["DEF", "Diesel Exhaust Fluid", "Fuel Surcharge", "Federal excise tax - diesel", "Car Wash", "Processing fee",
            "Discount", "Motor oil"]


@pytest.mark.parametrize("text", REAL_FUEL)
def test_the_rules_reader_reads_a_fuel_line_with_tax_wording_as_fuel(text: str) -> None:
    from backend.app.services.mobile_combustion_extractor import is_non_fuel, normalize_mobile_fuel

    assert not is_non_fuel(text) and normalize_mobile_fuel(text) is not None


@pytest.mark.parametrize("text", NOT_FUEL)
def test_the_rules_reader_still_skips_non_fuel_lines(text: str) -> None:
    from backend.app.services.mobile_combustion_extractor import is_non_fuel, normalize_mobile_fuel

    assert is_non_fuel(text) and normalize_mobile_fuel(text) is None


@pytest.mark.parametrize("text", REAL_FUEL)
def test_the_ai_never_drops_a_fuel_line_for_its_tax_wording(text: str) -> None:
    assert af.drop_non_fuel_line({"fuel_type": text, "activity_quantity:unit": "gal"}) is None
    assert af.drop_non_fuel_line({"fuel_type": text}) is None


@pytest.mark.parametrize("text", NOT_FUEL)
def test_the_ai_drops_non_fuel_lines_with_no_fuel_quantity(text: str) -> None:
    assert af.drop_non_fuel_line({"fuel_type": text}) == "non_fuel_line"


@pytest.mark.parametrize("text", ["DEF", "Diesel Exhaust Fluid", "Car Wash"])
def test_def_and_the_like_drop_even_with_gallons(text: str) -> None:
    assert af.drop_non_fuel_line({"fuel_type": text, "activity_quantity:unit": "gal"}) == "non_fuel_line"


def test_a_fuel_with_a_fee_word_and_gallons_is_a_purchase() -> None:
    assert af.drop_non_fuel_line({"fuel_type": "Diesel fuel surcharge", "activity_quantity:unit": "gal"}) is None
    assert af.drop_non_fuel_line({"fuel_type": "Diesel fuel surcharge"}) == "non_fuel_line"


def test_a_statement_with_a_tax_exempt_line_reads_that_purchase_in_both_readers() -> None:
    rows = [*HEAD, (1, "03/03/2025 | 4417 | Unit 12 | Pinecrest Fuel | Diesel - tax exempt | 14.2 | 40.00")]
    reply = statement_reply(rows, [FIRST])
    outcome, ctx = statement_run(rows, reply)
    assert [i["normalized_value"] for i in ctx["rules"]["items"] if i["field_name"] == "activity_quantity"] == [14.2]
    assert [i["normalized_value"] for i in items_of(outcome, "activity_quantity")] == [14.2]
    assert outcome.held is None
