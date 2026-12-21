"""AI-first per-type specs (task 5): the refactor to one ``TypeSpec`` per type changed nothing the AI is asked.

``fixtures/ai_first_prompts_golden.json`` was captured from origin/staging before the refactor (system prompt with and
without the sheet rule, and the strict reply schema, for natural gas and electricity with the catalog's targets). A
change to a prompt or schema must be deliberate: regenerate the file and bump that spec's ``version``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.app.services import ai_first_extraction as af
from backend.app.services.extraction_target_service import ExtractionTargetService

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "ai_first_prompts_golden.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("type_id", [af.GAS_TYPE, af.ELECTRICITY_TYPE])
def test_prompt_and_schema_are_byte_for_byte_the_pre_refactor_ones(type_id: str) -> None:
    spec = af.SPECS[type_id]
    fields = af.asked_fields(ExtractionTargetService().get_targets_for_canonical_type(type_id), spec)
    names = tuple(str(f["field_id"]) for f in fields)
    golden = GOLDEN[type_id]
    assert list(names) == golden["fields"]
    assert af.system_prompt(type_id, fields) == golden["prompt"]
    assert af.system_prompt(type_id, fields, sheets=True) == golden["prompt_sheets"]
    schema = af.output_model(names).model_json_schema()
    assert json.dumps(schema, sort_keys=True, ensure_ascii=False) == json.dumps(golden["schema"], sort_keys=True,
                                                                               ensure_ascii=False)


def test_reply_schema_stays_strict() -> None:
    schema = af.output_model(("activity_quantity",)).model_json_schema()
    assert schema["additionalProperties"] is False
    assert all(d.get("additionalProperties") is False for d in schema["$defs"].values())


def test_supported_types_and_aliases_come_from_the_registry() -> None:
    assert af.SUPPORTED_TYPES == tuple(af.SPECS) == (af.GAS_TYPE, af.ELECTRICITY_TYPE)
    assert af.ALIASES == {"natural_gas": af.GAS_TYPE, "gas": af.GAS_TYPE, "electricity": af.ELECTRICITY_TYPE,
                          "electric": af.ELECTRICITY_TYPE}
    assert af.UTILITY == {af.GAS_TYPE: "natural gas", af.ELECTRICITY_TYPE: "electricity"}
    assert af.ACCEPTED_KINDS == {af.GAS_TYPE: frozenset({"natural_gas_bill", "gas_and_electricity_bill"}),
                                 af.ELECTRICITY_TYPE: frozenset({"electricity_bill", "gas_and_electricity_bill"})}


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

    from dataclasses import replace

    from backend.tests.services.test_ai_first_extraction import FakeAI, gas_reply, gas_statement, run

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
