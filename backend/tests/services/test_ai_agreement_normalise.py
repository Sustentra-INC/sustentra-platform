"""B2: the AI agreement ignores differences of unit and printed form, and only those.

13,620 therm is 1,362 MMBtu, 318.4 MWh is 318,400 kWh, "Feb 04, 2025" is 2025-02-04, "NATURAL GAS" is natural_gas. A
different name, a different quantity and units with no fixed factor (ccf and therm) stay a disagreement. No network,
no AI call, no database."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ai_value_check as avc
from backend.app.services.ai_extraction import (
    AI_DISAGREES,
    AskField,
    Verified,
    alternative_agrees,
    merge,
    parse_day,
    values_agree,
)
from backend.app.services.ai_record_fill import CheckCoverage
from backend.app.services.review_bulk_service import AI_DISAGREES_REASON, plan_accept_all
from backend.tests.api.test_review_bulk import _item


def _agree(name: str, value_type: str, rule: Any, rule_unit: Any, ai: Any, ai_unit: Any = None) -> bool:
    return values_agree(name, value_type, rule, rule_unit, ai, ai_unit)


# --- numbers with units --------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("rule", "rule_unit", "ai", "ai_unit"), [
    (1362, "MMBtu", 13620, "therm"),
    (318.4, "MWh", 318400, "kWh"),
    (318400, "kWh", 318.4, "MWh"),
    (1362, "MMBtu", "13,620", "Therms"),
    (1362, "MMBtu", 13619, "therm"),  # the printed value rounded: inside the tolerance of a conversion
    (500, "gal", 500, "gal"),
])
def test_equal_quantities_agree_once_the_unit_is_converted(rule: Any, rule_unit: str, ai: Any, ai_unit: str) -> None:
    assert _agree("activity_quantity", "quantity", rule, rule_unit, ai, ai_unit)


@pytest.mark.parametrize(("rule", "rule_unit", "ai", "ai_unit"), [
    (1362, "MMBtu", 1400, "therm"),  # 1,400 therm is 140 MMBtu
    (318.4, "MWh", 318.4, "kWh"),  # 0.3184 MWh
    (6692, "ccf", 6939.6, "therm"),  # no fixed factor: kept as it was
    (1362, "MMBtu", 1362, "gal"),  # another kind of unit
    (1362, "MMBtu", 13700, "therm"),  # 0.6% off: outside the tolerance
    (100, "gal", 101, "gal"),  # same unit: exact, no tolerance
])
def test_different_quantities_and_units_with_no_factor_still_disagree(rule: Any, rule_unit: str, ai: Any,
                                                                      ai_unit: str) -> None:
    assert not _agree("activity_quantity", "quantity", rule, rule_unit, ai, ai_unit)


# --- dates ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("printed", ["Feb 04, 2025", "February 4, 2025", "02/04/2025", "4 Feb 2025", "2025-02-04",
                                     "Feb 4th, 2025", "2025-02-04T00:00:00"])
def test_a_date_agrees_in_any_common_printed_form(printed: str) -> None:
    assert parse_day(printed) is not None
    assert _agree("statement_date", "date", "2025-02-04", None, printed)


def test_another_day_or_a_partial_date_does_not_agree() -> None:
    assert not _agree("statement_date", "date", "2025-02-04", None, "Feb 05, 2025")
    assert parse_day("October 1") is None
    assert not _agree("statement_date", "date", "2025-02-04", None, "October 4")


# --- text ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("ai", ["NATURAL GAS", "natural-gas", "Natural Gas ", "nat gas"])
def test_a_fuel_agrees_across_case_space_and_underscore(ai: str) -> None:
    assert _agree("fuel_type", "string", "natural_gas", None, ai)


def test_another_fuel_does_not_agree() -> None:
    assert not _agree("fuel_type", "string", "natural_gas", None, "PROPANE")


def test_a_different_name_stays_a_disagreement_and_punctuation_does_not_make_one() -> None:
    assert not _agree("facility_name", "string", "Halvorsen Cold Storage Inc.", None, "Halvorsen Fresno DC")
    assert _agree("facility_name", "string", "Halvorsen Cold Storage Inc.", None, "HALVORSEN  COLD STORAGE INC")


def test_an_id_is_not_loosened_beyond_case_and_separators() -> None:
    assert _agree("account_number", "string", "12-345", None, "12 345")
    assert not _agree("account_number", "string", "12345", None, "12346")


# --- the check's labels --------------------------------------------------------------------------------------------

def _rule(field: str, value: Any, unit: str | None = None, record: int = 0) -> dict[str, Any]:
    return {"candidate_id": f"c::{field}::{record}", "field_name": field, "normalized_value": value,
            "raw_value": str(value), "unit": unit, "record_index": record}


def _ai(field: str, value: Any, unit: str | None = None, record: int = 0) -> dict[str, Any]:
    return {**_rule(field, value, unit, record), "validation_flags": ["ai_suggested"]}


_UNIT_TARGETS = [{"field_id": "activity_quantity", "value_type": "quantity"},
                 {"field_id": "activity_unit", "value_type": "string"}]


def test_compare_labels_a_converted_quantity_a_printed_date_and_a_fuel_as_agreeing() -> None:
    assert avc.compare(_rule("activity_quantity", 1362, "MMBtu"), [_ai("activity_quantity", 13620, "therm")],
                       "quantity")["state"] == avc.AGREE
    assert avc.compare(_rule("statement_date", "2025-02-04"), [_ai("statement_date", "Feb 04, 2025")],
                       "date")["state"] == avc.AGREE
    assert avc.compare(_rule("fuel_type", "natural_gas"), [_ai("fuel_type", "NATURAL GAS")],
                       "string")["state"] == avc.AGREE


def test_compare_keeps_a_real_name_disagreement_and_a_truly_different_quantity() -> None:
    name = avc.compare(_rule("facility_name", "Halvorsen Cold Storage Inc."),
                       [_ai("facility_name", "Halvorsen Fresno DC")], "string")
    assert name["state"] == avc.DISAGREE
    qty = avc.compare(_rule("activity_quantity", 1362, "MMBtu"), [_ai("activity_quantity", 1400, "therm")], "quantity")
    assert qty["state"] == avc.DISAGREE


def test_the_unit_is_not_a_disagreement_of_its_own_when_the_quantity_agrees() -> None:
    rule = {"items": [_rule("activity_quantity", 318.4, "MWh"), _rule("activity_unit", "MWh")]}
    ai = {"items": [_ai("activity_quantity", 318400, "kWh"), _ai("activity_unit", "kWh")]}
    labels = avc.labels_for(rule, ai, CheckCoverage(), _UNIT_TARGETS)
    assert {k: v["state"] for k, v in labels.items()} == {"c::activity_quantity::0": avc.AGREE,
                                                          "c::activity_unit::0": avc.AGREE}


def test_the_unit_stays_a_disagreement_when_the_quantity_does() -> None:
    rule = {"items": [_rule("activity_quantity", 318.4, "MWh"), _rule("activity_unit", "MWh")]}
    ai = {"items": [_ai("activity_quantity", 400000, "kWh"), _ai("activity_unit", "kWh")]}
    labels = avc.labels_for(rule, ai, CheckCoverage(), _UNIT_TARGETS)
    assert labels["c::activity_quantity::0"]["state"] == avc.DISAGREE
    assert labels["c::activity_unit::0"]["state"] == avc.DISAGREE


# --- the usual read (merge) raises the flag ------------------------------------------------------------------------

def _ask(name: str, value_type: str, units: tuple[str, ...] = ()) -> AskField:
    return AskField(name=name, label=name, value_type=value_type, units=units, role="check", target={})


def _read(field: AskField, normalized: Any, unit: str | None = None) -> Verified:
    return Verified(field, str(normalized), normalized, unit, {"source_reference_id": f"S-{field.name}"}, 0.9)


def _merged(pairs: list[tuple[AskField, Any, str | None, Any, str | None]]) -> list[dict[str, Any]]:
    """(field, rules' value, rules' unit, AI's value, AI's unit) per field of one record."""

    items = [{**_rule(f.name, rv, ru, 1), "validation_flags": []} for f, rv, ru, _, _ in pairs]
    found = {f.name: [_read(f, ai, au)] for f, _, _, ai, au in pairs}
    out, _ = merge({"evidence_id": "E", "document_id": "D", "items": items}, found,
                   {f.name: f for f, *_ in pairs}, 1)
    return list(out["items"])


def _flagged(items: list[dict[str, Any]]) -> set[str]:
    return {i["field_name"] for i in items if AI_DISAGREES in i["validation_flags"]}


def test_the_usual_read_flags_only_the_real_disagreements_of_a_bill() -> None:
    units = ("MMBtu", "therm")
    qty, unit = _ask("activity_quantity", "quantity", units), _ask("activity_unit", "string", units)
    fuel, day, name = _ask("fuel_type", "string"), _ask("statement_date", "date"), _ask("facility_name", "string")
    items = _merged([
        (qty, 1362, "MMBtu", 13620, "therm"),
        (unit, "MMBtu", None, "therm", None),
        (fuel, "natural_gas", None, "NATURAL GAS", None),
        (day, "2025-02-04", None, "Feb 04, 2025", None),
        (name, "Halvorsen Cold Storage Inc.", None, "Halvorsen Fresno DC", None),
    ])
    assert _flagged(items) == {"facility_name"}


def test_the_usual_read_flags_a_unit_whose_quantity_differs() -> None:
    units = ("MMBtu", "therm")
    qty, unit = _ask("activity_quantity", "quantity", units), _ask("activity_unit", "string", units)
    items = _merged([(qty, 1362, "MMBtu", 1400, "therm"), (unit, "MMBtu", None, "therm", None)])
    assert _flagged(items) == {"activity_quantity", "activity_unit"}


def test_mwh_and_kwh_of_one_quantity_raise_nothing() -> None:
    units = ("MWh", "kWh")
    qty, unit = _ask("activity_quantity", "quantity", units), _ask("activity_unit", "string", units)
    items = _merged([(qty, 318.4, "MWh", 318400, "kWh"), (unit, "MWh", None, "kWh", None)])
    assert _flagged(items) == set()


# --- serve time: results stored before the fix ---------------------------------------------------------------------

def _stored_bill() -> list[dict[str, Any]]:
    quantity = _item("D", "activity_quantity", 1362, unit="MMBtu", flags=["ai_disagrees"])
    quantity["ai_alternative"] = {"value": 13620, "unit": "therm"}
    unit = _item("D", "activity_unit", "MMBtu", flags=["ai_disagrees"])
    unit["ai_alternative"] = {"value": "therm", "unit": None}
    fuel = _item("D", "fuel_type", "natural_gas", flags=["ai_disagrees"])
    fuel["ai_alternative"] = {"value": "NATURAL GAS", "unit": None}
    facility = _item("D", "facility_name", "Halvorsen Cold Storage Inc.", flags=["ai_disagrees"])
    facility["ai_alternative"] = {"value": "Halvorsen Fresno DC", "unit": None}
    return [quantity, unit, fuel, facility]


def test_a_stored_flag_on_equal_values_no_longer_holds_accept_all_and_a_real_one_still_does() -> None:
    items = _stored_bill()
    assert [alternative_agrees(i, items) for i in items] == [True, True, True, False]
    plan = plan_accept_all([{"canonical_type_id": "CT-S1-FUELQTY", "items": items}], [], document_id="D",
                           evidence_id="EV-1")
    held = [s["field"] for s in plan.skipped if s.get("reason") == AI_DISAGREES_REASON]
    assert held == [items[3]["candidate_id"]]


# --- review round: false agreements are worse than false disagreements -------------------------------------------

@pytest.mark.parametrize(("rule", "ai"), [
    ("diesel", "renewable diesel"), ("diesel", "Diesel Exhaust Fluid"), ("propane", "renewable propane"),
    ("fuel_oil", "residual oil"),
])
def test_a_longer_fuel_phrase_is_another_fuel(rule: str, ai: str) -> None:
    assert not _agree("fuel_type", "string", rule, None, ai)


@pytest.mark.parametrize(("field", "rule", "ai"), [
    ("facility_name", "Acme", "Acme Fresno Plant"),
    ("facility_name", "Halvorsen Cold Storage", "Halvorsen Cold Storage Fresno DC"),
    ("service_address", "123 Main St", "123 Main St Unit 4"),
    ("supplier_name", "PG&E", "PG"),
    ("supplier_name", "Acme", "Acme Fresno Plant"),
    ("facility_name", "Acme", "Acme Inc"),
])
def test_a_longer_or_shorter_name_or_address_is_another_one(field: str, rule: str, ai: str) -> None:
    assert not _agree(field, "string", rule, None, ai)
    assert not _agree(field, "string", ai, None, rule)


def test_a_supplier_may_add_only_a_legal_suffix_and_pg_and_e_is_one_name() -> None:
    assert _agree("supplier_name", "string", "Acme", None, "ACME, Inc.")
    assert _agree("supplier_name", "string", "PG&E", None, "pg & e")
    assert _agree("service_address", "string", "123 Main St.", None, "123 MAIN ST")


@pytest.mark.parametrize(("rule", "rule_unit", "ai", "ai_unit"), [
    (1362, "MMBtu", 13685, "therm"),
    (100, "kg", 220.4, "lb"),
    (100, "gal", 378.5, "L"),
])
def test_a_rounded_conversion_must_stay_inside_the_printed_precision(rule: Any, rule_unit: str, ai: Any,
                                                                     ai_unit: str) -> None:
    assert not _agree("activity_quantity", "quantity", rule, rule_unit, ai, ai_unit)


def test_the_conversion_that_is_exact_to_the_printed_digits_agrees() -> None:
    assert _agree("activity_quantity", "quantity", 100, "kg", 220.46, "lb")
    assert _agree("activity_quantity", "quantity", 1362, "MMBtu", 13620, "therm")
    assert _agree("activity_quantity", "quantity", 318.4, "MWh", 318400, "kWh")


def test_a_unit_field_must_match_the_unit_of_the_ais_own_quantity() -> None:
    units = ("MWh", "kWh")
    qty, unit = _ask("activity_quantity", "quantity", units), _ask("activity_unit", "string", units)
    items = _merged([(qty, 318.4, "MWh", 318.4, "MWh"), (unit, "MWh", None, "kWh", None)])
    assert _flagged(items) == {"activity_unit"}
    stored = _stored_bill()[:2]
    stored[0]["normalized_value"], stored[0]["unit"] = 318.4, "MWh"
    stored[0]["ai_alternative"] = {"value": 318.4, "unit": "MWh"}
    stored[1]["normalized_value"] = "MWh"
    stored[1]["ai_alternative"] = {"value": "kWh", "unit": None}
    assert not alternative_agrees(stored[1], stored)
    rule = {"items": [_rule("activity_quantity", 318.4, "MWh"), _rule("activity_unit", "MWh")]}
    ai = {"items": [_ai("activity_quantity", 318.4, "MWh"), _ai("activity_unit", "kWh")]}
    labels = avc.labels_for(rule, ai, CheckCoverage(), _UNIT_TARGETS)
    assert labels["c::activity_unit::0"]["state"] == avc.DISAGREE


@pytest.mark.parametrize("field", ["account_number", "meter_number", "invoice_number", "site_id"])
def test_identifiers_compare_as_text_never_as_numbers(field: str) -> None:
    assert not _agree(field, "string", "0012345", None, "12345")
    assert not _agree(field, None, "0012345", None, "12345")
    assert _agree(field, "string", "12-345", None, "12 345")
    item = _item("D", field, "0012345", flags=["ai_disagrees"])
    item["ai_alternative"] = {"value": "12345", "unit": None}
    assert not alternative_agrees(item, [item])


def test_a_date_range_or_a_string_around_a_date_is_not_that_date() -> None:
    assert not _agree("statement_date", "date", "2025-02-04", None, "2025-02-04 / 2025-03-05")
    assert parse_day("2025-02-04 / 2025-03-05") is None
    assert parse_day("2025-02-04") is not None


def test_two_names_for_one_fuel_agree_and_a_stored_disagreement_between_them_is_not_shown():
    from backend.app.services.ai_extraction import text_agrees, without_same_fuel_disagreements

    assert text_agrees("fuel_type", "Ultra Low Sulfur Diesel", "Distillate Fuel Oil No. 2")
    assert text_agrees("fuel_type", "gasoline", "Motor Gasoline")
    assert not text_agrees("fuel_type", "renewable diesel", "Distillate Fuel Oil No. 2")
    assert not text_agrees("fuel_type", "propane", "diesel")

    def item(value, other):
        return {"field_name": "fuel_type", "normalized_value": value, "validation_flags": ["ai_disagrees"],
                "ai_alternative": {"value": other, "unit": None}}

    same, other = without_same_fuel_disagreements(
        [item("diesel", "Distillate Fuel Oil No. 2"), item("diesel", "Natural Gas")])
    assert same["validation_flags"] == [] and "ai_alternative" not in same
    assert other["validation_flags"] == ["ai_disagrees"] and other["ai_alternative"]["value"] == "Natural Gas"
