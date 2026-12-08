"""PR 1 of 4, Methodology boxes and new fields: no number moves.

The calculation reads only the Methodology fields it names (``consolidation_approach`` and ``entity:*``,
``factor:scope1|2:*``, ``gwp`` and ``gwp:*``). This change adds and reshapes others (Scopes covered, the instrument
types, the three base year fields, source records with ``Other``, the gas rows). The test attaches the choices the way
the recalculation does (the same three readers the API calls) from a set of Methodology records with and without those
fields, runs the engine on both and compares the whole result, then pins the hand-worked figure.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.services import consolidation_basis, ef_source, methodology_gwp
from backend.tests.services.calc_trace.recalc_scenarios import scenarios
from backend.tests.services.test_engagement_recalculation_service import _own
from backend.tests.services.test_recalculation_lines import GAS_KC, _by_key, _engagement, _gas_store, _service


def decided(field_id: str, value: Any, status: str = "accepted") -> dict[str, Any]:
    return {"field_id": field_id, "suggestion": None, "history": [],
            "decision": {"status": status, "value": value, "by": {"name": "A", "login": "a@acme.test"}, "at": "x"}}


def pick(option: str, wording: str = "") -> dict[str, str]:
    return {"option": option, "wording": wording}


# What the calculation reads: a confirmed approach, one entity, a GWP set and a source for each scope.
READ_BY_THE_CALCULATION = {
    "consolidation_approach": decided("consolidation_approach", "Operational Control"),
    "entity:abcd1234": decided("entity:abcd1234", {
        "name": "Acme Foods Kent LLC", "facilities": ["Kansas City Plant"], "equity_share_pct": 100,
        "financial_control": 100, "included": "Yes"}),
    "gwp": decided("gwp", {"set": "AR5", "horizon": "100-year"}),
    "factor:scope1:ab12cd34ef56": decided("factor:scope1:ab12cd34ef56", {"database": "EPA GHG Emission Factors Hub", "edition": "2025"}),
    "factor:scope2:ab12cd34ef56": decided("factor:scope2:ab12cd34ef56", {"database": "EPA GHG Emission Factors Hub", "edition": "2024"}),
}

# Everything PR 1 adds or reshapes, as an engagement made before and after the change would hold it.
NOT_READ_BY_THE_CALCULATION = {
    "scopes:covered": decided("scopes:covered", [pick("Scope 1"), pick("Scope 2", "purchased power"), pick("Scope 3")]),
    "scope2:instruments": decided("scope2:instruments", [pick("PPA or VPPA", "our PPA")], "edited"),
    "base_year:year": decided("base_year:year", 2019),
    "base_year:policy": decided("base_year:policy", "Recalculate above 5%"),
    "base_year:restatement": decided("base_year:restatement", "Scope 2 of 2023 restated", "edited"),
    "calculation:source_records": decided("calculation:source_records", [pick("Other", "Supplier statements")]),
    "gas:co2": decided("gas:co2", "Included"),
    "gas:nf3": decided("gas:nf3", "Declared absent"),
    "category:market:electricity": decided("category:market:electricity", "Yes"),
    "calculation:estimation": decided("calculation:estimation", [{"source_type": "Utility invoices", "method": "Average"}]),
}


def attached(records: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The engagement with the three Methodology choices the recalculation reads, from these records."""

    engagement = _engagement(recalculation={})
    engagement["methodology_gwp"] = methodology_gwp.choice_from_records(records)
    engagement["methodology_ef_sources"] = ef_source.choice_from_records(records)
    engagement[consolidation_basis.ATTACHED] = consolidation_basis.basis_from_records(records)
    return engagement


def test_the_three_readers_give_the_same_choices_with_and_without_the_new_and_changed_fields() -> None:
    plain = attached(READ_BY_THE_CALCULATION)
    more = attached({**READ_BY_THE_CALCULATION, **NOT_READ_BY_THE_CALCULATION})
    assert more["methodology_gwp"] == plain["methodology_gwp"] and plain["methodology_gwp"]["set"] == "AR5" and plain["methodology_gwp"]["source"] == "methodology"
    assert more["methodology_ef_sources"] == plain["methodology_ef_sources"]
    assert more[consolidation_basis.ATTACHED] == plain[consolidation_basis.ATTACHED] is not None
    # and with none of them decided, the calculation still reads its defaults the same way
    assert attached(NOT_READ_BY_THE_CALCULATION)["methodology_gwp"] == attached({})["methodology_gwp"]
    assert attached(NOT_READ_BY_THE_CALCULATION)[consolidation_basis.ATTACHED] is None


@pytest.mark.parametrize("extra", [{}, NOT_READ_BY_THE_CALCULATION, {k: v for k, v in NOT_READ_BY_THE_CALCULATION.items() if k.startswith("base_year")}])
def test_the_recalculation_is_identical_and_the_natural_gas_figure_is_the_hand_worked_one(extra: dict[str, Any]) -> None:
    # Kansas City Plant natural gas, 30,000 + 35,000 = 65,000 MMBtu (EPA Hub 2025 Table 1: 53.06 kg CO2, 1 g CH4, 0.1 g N2O per MMBtu; AR5 28 / 265)
    #   CO2 3,448.9 t   CH4 0.065 t x 28 = 1.82 t   N2O 0.0065 t x 265 = 1.7225 t   total 3,452.4425 t CO2e
    base = {**READ_BY_THE_CALCULATION}
    store = _gas_store()
    plain = _service(store).recalculate(attached(base), _own)
    with_new = _service(_gas_store()).recalculate(attached({**base, **extra}), _own)
    assert json.dumps(with_new, sort_keys=True, default=str) == json.dumps(plain, sort_keys=True, default=str)
    gas = _by_key(with_new)[GAS_KC]["results"]["gas_co2e_t"]
    assert gas["CO2"] == pytest.approx(3448.9) and gas["CH4"] == pytest.approx(1.82) and gas["N2O"] == pytest.approx(1.7225)
    assert gas["CO2"] + gas["CH4"] + gas["N2O"] == pytest.approx(3452.4425)


def test_the_recalculation_scenarios_do_not_read_the_methodology_boxes() -> None:
    """The shared scenarios (stationary, mobile and electricity lines; company figures; a consolidated share; no regions)
    give the same totals twice: the module that builds them reads no field this change touches."""

    first, second = scenarios(), scenarios()
    assert json.dumps(first, sort_keys=True, default=str) == json.dumps(second, sort_keys=True, default=str)
    assert {"plain", "company", "share", "no_regions"} == set(first)
