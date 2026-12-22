"""AI-first per-type specs (task 5): the refactor to one ``TypeSpec`` per type changed nothing the AI is asked.

``fixtures/ai_first_prompts_golden.json`` was captured from origin/staging before the refactor (system prompt with and
without the sheet rule, and the strict reply schema, for natural gas and electricity with the catalog's targets). A
change to a prompt or schema must be deliberate: regenerate the file and bump that spec's ``version``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from backend.app.services import ai_first_extraction as af
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.tests.services.test_ai_first_extraction import FakeAI, gas_reply, gas_statement, run, settings

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "ai_first_prompts_golden.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("spec_id", [af.GAS_TYPE, af.ELECTRICITY_TYPE, af.OTHER_FUELS_ID, af.FLEET_FUEL_ID,
                                     af.REFRIGERANT_ID, af.THERMAL_ID])
def test_prompt_and_schema_are_byte_for_byte_the_golden_ones(spec_id: str) -> None:
    """Gas and electricity: captured before the refactor. Other fuels, fleet fuel, refrigerant and thermal: captured when each was added (tasks 6, 7, 9 and 8)."""

    spec = af.SPECS[spec_id]
    type_id = spec.type_id
    fields = af.asked_fields(ExtractionTargetService().get_targets_for_canonical_type(type_id), spec)
    names = tuple(str(f["field_id"]) for f in fields)
    golden = GOLDEN[spec_id]
    assert list(names) == golden["fields"]
    assert af.system_prompt(type_id, fields, spec=spec) == golden["prompt"]
    assert af.system_prompt(type_id, fields, sheets=True, spec=spec) == golden["prompt_sheets"]
    schema = af.output_model(names, spec.document_kinds).model_json_schema()
    assert json.dumps(schema, sort_keys=True, ensure_ascii=False) == json.dumps(golden["schema"], sort_keys=True,
                                                                               ensure_ascii=False)


def test_reply_schema_stays_strict() -> None:
    schema = af.output_model(("activity_quantity",)).model_json_schema()
    assert schema["additionalProperties"] is False
    assert all(d.get("additionalProperties") is False for d in schema["$defs"].values())


def test_supported_types_and_aliases_come_from_the_registry() -> None:
    assert af.SUPPORTED_TYPES == (af.GAS_TYPE, af.ELECTRICITY_TYPE, af.MOBILE_TYPE, af.REFRIGERANT_TYPE, af.THERMAL_TYPE)
    assert tuple(af.SPECS) == (af.GAS_TYPE, af.ELECTRICITY_TYPE, "other_fuels", "fleet_fuel", "refrigerant", "thermal")
    assert af.ALIASES == {"natural_gas": af.GAS_TYPE, "gas": af.GAS_TYPE, "electricity": af.ELECTRICITY_TYPE,
                          "electric": af.ELECTRICITY_TYPE, "other_fuels": af.GAS_TYPE,
                          "fleet_fuel": af.MOBILE_TYPE, "refrigerant": af.REFRIGERANT_TYPE,
                          "thermal": af.THERMAL_TYPE}
    assert af.UTILITY == {af.GAS_TYPE: "natural gas", af.ELECTRICITY_TYPE: "electricity",
                          af.MOBILE_TYPE: "vehicle fuel", af.REFRIGERANT_TYPE: "refrigerant",
                          af.THERMAL_TYPE: "purchased steam, hot water or chilled water"}
    assert af.ACCEPTED_KINDS == {af.GAS_TYPE: frozenset({"natural_gas_bill", "gas_and_electricity_bill"}),
                                 af.ELECTRICITY_TYPE: frozenset({"electricity_bill", "gas_and_electricity_bill"}),
                                 af.MOBILE_TYPE: frozenset({"fuel_card_statement", "fuel_log"}),
                                 af.REFRIGERANT_TYPE: frozenset({"service_record", "refrigerant_log"}),
                                 af.THERMAL_TYPE: frozenset({"thermal_bill"})}


def test_quantity_policies_are_the_old_ones() -> None:
    assert af.canonical_quantity(af.ELECTRICITY_TYPE, 12450, "kWh") == (12.45, "MWh", True)
    assert af.canonical_quantity(af.ELECTRICITY_TYPE, 3, "MWh") == (3, "MWh", False)
    assert af.canonical_quantity(af.GAS_TYPE, 100, "therm")[1] == "MMBtu"


def test_a_spec_is_checked_when_built() -> None:
    with pytest.raises(ValueError):
        af.TypeSpec(type_id="X", version=1, aliases=(), utility="x", kinds=frozenset({"x_bill"}),
                    kind_field="fuel_type", kind_value="x", quantity=af.quantity_as_fuel)
    with pytest.raises(ValueError):
        af.TypeSpec(type_id="X", version=1, aliases=(), utility="x", kinds=frozenset({"other"}),
                    kind_field="fuel_type", kind_value="x", quantity=af.quantity_as_fuel, contradictions=("nope",))
    with pytest.raises(ValueError):
        af.register(af.SPECS[af.GAS_TYPE])


def test_the_spec_version_is_in_the_resume_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    """A spec whose prompt or fields change bumps its version, and the saved parts of the old spec are not replayed."""

    digests: list[str] = []

    def capture(scope, feature, digest, *args, **kwargs):
        digests.append(digest)
        return None

    monkeypatch.setattr(af.ai_read_progress, "open_log", capture)
    rows = gas_statement()
    run(af.GAS_TYPE, rows, FakeAI(gas_reply(rows)))
    run(af.GAS_TYPE, rows, FakeAI(gas_reply(rows)))
    monkeypatch.setitem(af.SPECS, af.GAS_TYPE, replace(af.SPECS[af.GAS_TYPE], version=2))
    run(af.GAS_TYPE, rows, FakeAI(gas_reply(rows)))
    assert len(digests) == 3
    assert digests[0] == digests[1] != digests[2]


# --- options for the types still to come (tasks 6-9): toy specs, registered only here --------------------------------


def _value(name: str, normalized: Any) -> af.Value:
    return af.Value(name, str(normalized), normalized, None, {"source_reference_id": f"s::{name}::{normalized}"}, 0.8,
                    True)


def _record(**values: Any) -> af.AiRecord:
    record = af.AiRecord()
    for name, normalized in values.items():
        record.add(_value(name, normalized))
    return record


def _rule(**values: Any) -> dict[str, dict[str, Any]]:
    return {name: {"field_name": name, "normalized_value": v} for name, v in values.items()}


def _toy(**over: Any) -> af.TypeSpec:
    values: dict[str, Any] = dict(
        type_id=af.GAS_TYPE, spec_id="toy-fuel-log", version=1, aliases=(), utility="fuel", noun="log",
        period_words="purchase", kinds=frozenset({"fuel_log"}), document_kinds=("fuel_log", "other"),
        kind_field="fuel_type", kind_value=af.FROM_RECORD, quantity=af.quantity_as_fuel,
        gate=lambda rules, parsed: not af.is_gas_bill(rules, parsed))
    values.update(over)
    return af.TypeSpec(**values)


@pytest.fixture
def toy() -> Iterator[af.TypeSpec]:
    """A toy second spec of ``CT-S1-FUELQTY``. The real other-fuels spec takes the same documents as the toy's gate
    (everything but a gas bill), so it steps aside while a toy is registered."""

    order = list(af.SPECS)
    real = af.SPECS.pop(af.OTHER_FUELS_ID)
    spec = af.register(_toy())
    try:
        yield spec
    finally:
        af.SPECS.pop(spec.spec_id)
        af.SPECS[real.spec_id] = real
        for spec_id in order:  # the registry's order is part of its contract (the type's first spec reads without a document)
            af.SPECS[spec_id] = af.SPECS.pop(spec_id)


PROPANE_RULES: dict[str, Any] = {"items": [{"field_name": "fuel_type", "normalized_value": "propane"}]}
GAS_RULES: dict[str, Any] = {"items": [{"field_name": "fuel_type", "normalized_value": "natural_gas"}]}


def test_several_specs_of_one_type_are_chosen_by_their_gate(toy: af.TypeSpec) -> None:
    assert af.spec_for(af.GAS_TYPE, GAS_RULES, {}) is af.NATURAL_GAS
    assert af.spec_for(af.GAS_TYPE, PROPANE_RULES, {}) is toy
    assert af.spec_for(af.GAS_TYPE) is af.NATURAL_GAS  # without the document: the type's first spec
    assert af.specs_of(af.GAS_TYPE) == [af.NATURAL_GAS, toy]
    assert af.supported_types() == (af.GAS_TYPE, af.ELECTRICITY_TYPE, af.MOBILE_TYPE, af.REFRIGERANT_TYPE,
                                     af.THERMAL_TYPE)  # one type, two specs
    assert af.wanted(settings(), af.GAS_TYPE, PROPANE_RULES, {})


def test_a_propane_document_is_the_other_fuels_spec_s_and_only_when_it_is_switched_on() -> None:
    assert af.spec_for(af.GAS_TYPE, PROPANE_RULES, {}) is af.OTHER_FUELS_SPEC
    assert not af.wanted(settings(), af.GAS_TYPE, PROPANE_RULES, {})  # the type id does not reach an opt-in spec
    assert af.wanted(settings(ai_first_types="other_fuels"), af.GAS_TYPE, PROPANE_RULES, {})


def test_a_spec_has_its_own_kinds_noun_and_period_words() -> None:
    spec = _toy(records_rule=None)
    fields = [{"field_id": "activity_quantity", "field_label": "Quantity"}]
    prompt = af.system_prompt(af.GAS_TYPE, fields, spec=spec)
    assert "You read a fuel log a company" in prompt
    assert "(fuel_log, or other)" in prompt
    assert "one record per purchase of fuel usage, and one per meter or site when the log covers several." in prompt
    assert "values printed once for the whole log" in prompt
    custom = af.system_prompt(af.GAS_TYPE, fields, spec=_toy(records_rule="one record per fill-up."))
    assert "- records: one record per fill-up.\n" in custom and "on-peak" not in custom
    schema = af.output_model(("activity_quantity",), spec.document_kinds).model_json_schema()
    assert schema["properties"]["document_kind"]["enum"] == ["fuel_log", "other"]
    with pytest.raises(ValueError):
        _toy(kinds=frozenset({"natural_gas_bill"}))  # not among the spec's own kinds


def test_kind_value_a_set_or_each_record_s_own() -> None:
    contradiction = af.AiFirstExtraction._contradiction
    read = af.Read(kinds=[("fuel_log", "Fuel log", "L1")], records=[_record(fuel_type="diesel"),
                                                                     _record(fuel_type="propane")])
    assert contradiction(read, [], [], _toy(kind_value=af.FROM_RECORD)) == []
    assert contradiction(read, [], [], _toy(kind_value=frozenset({"diesel", "propane"}))) == []
    assert contradiction(read, [], [], _toy(kind_value=frozenset({"diesel"}))) == [
        "Sustentra's AI read a fuel other than fuel"]
    for kind_value in (af.FROM_RECORD, frozenset({"diesel", "propane"})):
        assert af.AiFirstExtraction._kind_value(read, _toy(kind_value=kind_value), [], "D") is None  # nothing filled
    filled = af.AiFirstExtraction._kind_value(read, _toy(kind_value="diesel"), [], "D")
    assert filled is not None and (filled.field, filled.normalized) == ("fuel_type", "diesel")


def test_never_merge_keeps_two_fill_ups_of_one_day_apart() -> None:
    one = _record(transaction_date="2026-03-02", meter_number="VAN-7", activity_quantity=40)
    two = _record(transaction_date="2026-03-02", meter_number="VAN-7", activity_quantity=35)
    dated = _toy(period=("transaction_date",))
    assert len(af.merge_records([[one], [two]], dated)) == 1
    assert len(af.merge_records([[one], [two]], replace(dated, merge=False))) == 2


def test_a_single_date_period_matches_and_pair_last_can_be_off() -> None:
    dated = _toy(period=("transaction_date",))
    ai = [_record(transaction_date="2026-03-02"), _record(transaction_date="2026-03-09")]
    rules = [_rule(transaction_date="2026-03-09"), _rule(transaction_date="2026-03-02")]
    assert sorted(af.match(ai, rules, dated)) == [(0, 1), (1, 0)]
    lone_ai, lone_rule = [_record(transaction_date="2026-03-02")], [_rule(transaction_date="2026-04-30")]
    assert af.match(lone_ai, lone_rule, dated) == [(0, 0)]
    assert af.match(lone_ai, lone_rule, replace(dated, pair_last=False)) == [(0, None), (None, 0)]
    with pytest.raises(ValueError):
        _toy(period=())


def test_the_quantity_policy_sees_its_record(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    def policy(number: float, unit: str, record: Any) -> tuple[int | float, str, bool]:
        seen.append(dict(record))
        return af.quantity_as_fuel(number, unit, record)

    assert af.canonical_quantity(af.GAS_TYPE, 10, "gal", {"fuel_type": "diesel"}, _toy(quantity=policy))[1] == "gal"
    assert seen == [{"fuel_type": "diesel"}]
    monkeypatch.setitem(af.SPECS, af.GAS_TYPE, replace(af.NATURAL_GAS, quantity=policy))
    rows = gas_statement()
    outcome, _ = run(af.GAS_TYPE, rows, FakeAI(gas_reply(rows)))
    assert outcome.ran and len(seen) > 1
    assert all("service_period_start" in record for record in seen[1:])  # each quantity with its own record's readings


def test_contradiction_fields_are_the_spec_s() -> None:
    spec = _toy(kind_value=af.FROM_RECORD, fuel_field="refrigerant_gas", facility_field="equipment_id",
                meter_field="charge_tag")
    read = af.Read(kinds=[("fuel_log", "Log", "L1")],
                   records=[_record(refrigerant_gas="R-410A", equipment_id="RTU-1", charge_tag="T1")])
    rules = [_rule(refrigerant_gas="R-22", equipment_id="RTU-2", charge_tag="T9")]
    assert af.AiFirstExtraction._contradiction(read, rules, [(0, 0)], spec) == [
        "the two readers read a different fuel", "the two readers read a different facility",
        "the two readers read a different meter for the same record"]
    same = [_rule(refrigerant_gas="R-410A", equipment_id="RTU-1", charge_tag="T1")]
    assert af.AiFirstExtraction._contradiction(read, same, [(0, 0)], spec) == []


def test_version_one_keeps_the_pre_spec_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    """A spec at version 1 adds nothing to the digest: reads in progress before specs resume after this deploys."""

    seen: list[list[Any]] = []
    real = af.ai_read_cache.digest

    def capture(feature: str, settings_: Any, parts: list[Any]) -> str:
        seen.append(parts)
        return real(feature, settings_, parts)

    monkeypatch.setattr(af.ai_read_cache, "digest", capture)
    rows = gas_statement()
    run(af.GAS_TYPE, rows, FakeAI(gas_reply(rows)))
    assert seen[0][:3] == ["ai_first_parts", af.VERSION, af.GAS_TYPE]
    monkeypatch.setitem(af.SPECS, af.GAS_TYPE, replace(af.NATURAL_GAS, version=2))
    run(af.GAS_TYPE, rows, FakeAI(gas_reply(rows)))
    assert seen[1][:4] == ["ai_first_parts", af.VERSION, f"spec:{af.GAS_TYPE}:2", af.GAS_TYPE]


# --- rollout per spec, exclusive gates, merge by source line, allowed fuels, record keys --------------------------------

@pytest.mark.parametrize(("value", "specs"), [
    ("CT-S1-FUELQTY", {af.GAS_TYPE, "toy-fuel-log"}),  # a type id: every spec of the type
    ("ct-s1-fuelqty", {af.GAS_TYPE, "toy-fuel-log"}),
    ("natural_gas", {af.GAS_TYPE}),  # a spec's alias: that spec only
    ("gas", {af.GAS_TYPE}),
    ("toy-fuel-log", {"toy-fuel-log"}),  # a spec id: that spec only
    ("CT-S2-ELEC", {af.ELECTRICITY_TYPE}),
    ("electricity, natural_gas", {af.ELECTRICITY_TYPE, af.GAS_TYPE}),
    ("propane, CT-X", set()),
])
def test_ai_first_types_switches_on_specs(toy: af.TypeSpec, value: str, specs: set[str]) -> None:
    assert af.chosen_specs(settings(ai_first_types=value)) == specs


def test_gas_alone_leaves_the_other_fuel_spec_off(toy: af.TypeSpec) -> None:
    assert af.wanted(settings(ai_first_types="natural_gas"), af.GAS_TYPE, GAS_RULES, {})
    assert not af.wanted(settings(ai_first_types="natural_gas"), af.GAS_TYPE, PROPANE_RULES, {})
    assert af.wanted(settings(ai_first_types="toy-fuel-log"), af.GAS_TYPE, PROPANE_RULES, {})
    assert not af.wanted(settings(ai_first_types="toy-fuel-log"), af.GAS_TYPE, GAS_RULES, {})


@pytest.mark.parametrize("value", ["CT-S1-FUELQTY", "CT-S2-ELEC", "natural_gas", "electricity",
                                   "CT-S1-FUELQTY,CT-S2-ELEC"])
def test_today_s_values_keep_their_meaning(value: str) -> None:
    chosen = af.chosen_types(settings(ai_first_types=value))
    expected = {"CT-S1-FUELQTY": {af.GAS_TYPE}, "natural_gas": {af.GAS_TYPE}, "CT-S2-ELEC": {af.ELECTRICITY_TYPE},
                "electricity": {af.ELECTRICITY_TYPE}}.get(value, {af.GAS_TYPE, af.ELECTRICITY_TYPE})
    assert chosen == expected
    assert af.chosen_specs(settings(ai_first_types=value)) == expected


GATE_SAMPLES: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
    (af.GAS_TYPE, GAS_RULES, {}), (af.GAS_TYPE, PROPANE_RULES, {}), (af.GAS_TYPE, {"items": []}, {}),
    (af.GAS_TYPE, {"items": []}, {"text_blocks": [{"text": "Natural gas usage 1,840 therms"}]}),
    (af.GAS_TYPE, {"items": [{"field_name": "fuel_type", "normalized_value": "natural_gas"},
                             {"field_name": "fuel_type", "normalized_value": "diesel"}]}, {}),
    (af.ELECTRICITY_TYPE, {"items": []}, {}),
    (af.MOBILE_TYPE, {"items": []}, {}),
    (af.MOBILE_TYPE, {"items": [{"field_name": "fuel_type", "normalized_value": "diesel"}]}, {}),
    (af.REFRIGERANT_TYPE, {"items": []}, {}),
    (af.REFRIGERANT_TYPE, {"items": [{"field_name": "refrigerant_type", "normalized_value": "R-410A"}]}, {}),
    (af.THERMAL_TYPE, {"items": []}, {}),
    (af.THERMAL_TYPE, {"items": [{"field_name": "energy_type", "normalized_value": "steam"}]}, {}),
]


def test_the_registered_gates_are_mutually_exclusive(toy: af.TypeSpec) -> None:
    assert af.overlapping_gates(GATE_SAMPLES) == []


def test_the_real_gates_are_mutually_exclusive_on_every_sample() -> None:
    assert [s.spec_id for s in af.specs_of(af.GAS_TYPE)] == [af.GAS_TYPE, af.OTHER_FUELS_ID]
    assert af.overlapping_gates(GATE_SAMPLES) == []


def test_overlapping_gates_are_found_and_gateless_twins_refused() -> None:
    greedy = af.register(_toy(spec_id="toy-greedy", gate=lambda rules, parsed: True))
    try:
        assert af.overlapping_gates(GATE_SAMPLES)[0] == (0, [af.GAS_TYPE, "toy-greedy"])
    finally:
        af.SPECS.pop(greedy.spec_id)
    with pytest.raises(ValueError):
        af.register(_toy(type_id=af.ELECTRICITY_TYPE, spec_id="toy-elec-2", gate=None))


def test_combine_checks_with_the_spec_that_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """``combine`` never re-picks: a toy spec without the ``fuel`` contradiction, chosen by ``_read``, is the one used."""

    def never(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("combine must not choose the spec again")

    read = af.Read(kinds=[("fuel_log", "Log", "L1")], records=[_record(fuel_type="diesel", activity_quantity=5)],
                   spec=_toy(kind_value=af.FROM_RECORD, contradictions=("kind",)))
    monkeypatch.setattr(af, "spec_for", never)
    rule_result = {"items": [{"field_name": "fuel_type", "normalized_value": "propane", "record_index": None}]}
    targets = [{"field_id": "fuel_type"}, {"field_id": "activity_quantity"}]
    _, _, held, _ = af.AiFirstExtraction(None).combine(read, rule_result, targets, af.GAS_TYPE, [])  # type: ignore[arg-type]
    assert held is None  # NATURAL_GAS would hold it ("a different fuel"); the toy spec does not check fuel


def _row(date: str, qty: int, line: str, located: bool = True) -> af.AiRecord:
    record = _record(transaction_date=date, meter_number="VAN-7")
    record.add(af.Value("activity_quantity", str(qty), qty, "gal", {"source_reference_id": line}, 0.8, located))
    return record


def test_no_merge_still_joins_a_row_read_in_two_parts() -> None:
    spec = _toy(period=("transaction_date",), merge=False)
    repeated = af.merge_records([[_row("2026-03-02", 40, "p1:l9")], [_row("2026-03-02", 40, "p1:l9")]], spec)
    assert len(repeated) == 1 and not repeated[0].conflicts
    two = af.merge_records([[_row("2026-03-02", 40, "p1:l9")], [_row("2026-03-02", 35, "p2:l1")]], spec)
    assert len(two) == 2  # two fill-ups the same day, on two printed rows
    unplaced = af.merge_records([[_row("2026-03-02", 40, "x", False)], [_row("2026-03-02", 40, "x", False)]], spec)
    assert len(unplaced) == 2  # no line to prove it is the same row: both kept for a person


def test_from_record_with_an_allowed_set_still_holds_another_fuel() -> None:
    contradiction = af.AiFirstExtraction._contradiction
    spec = _toy(kind_value=af.FROM_RECORD, allowed_kind_values=frozenset({"diesel", "gasoline"}))
    ok = af.Read(kinds=[("fuel_log", "Log", "L1")], records=[_record(fuel_type="diesel"), _record(fuel_type="gasoline")])
    bad = af.Read(kinds=[("fuel_log", "Log", "L1")], records=[_record(fuel_type="diesel"), _record(fuel_type="coal")])
    assert contradiction(ok, [], [], spec) == []
    assert contradiction(bad, [], [], spec) == ["Sustentra's AI read a fuel other than fuel"]
    assert af.AiFirstExtraction._kind_value(ok, spec, [], "D") is None  # each record keeps its own fuel


def test_the_record_key_uses_the_spec_s_key_fields() -> None:
    get = _record(vehicle_id="VAN 7", meter_number="M-1", transaction_date="2026-03-02").get
    assert af._key_text(2, get) == "r2:M-1"
    assert af._key_text(2, get, ("transaction_date",), ("vehicle_id", "meter_number")) == "r2:VAN_7:2026-03-02..2026-03-02"
