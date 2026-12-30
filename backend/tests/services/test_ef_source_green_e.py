"""Green-e is taken only from the residual mix's own name; certificate wordings name no source. Fictional data only."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ef_source
from backend.app.services.methodology_gwp import choice_from_records
from backend.tests.services.calc_trace.recalc_scenarios import _elec_record, _gas_record
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own, _refrigerant
from backend.tests.services.test_methodology_gate import _gwp_row
from backend.tests.services.test_recalculation_lines import _engagement, _service

GREEN_E, HUB25 = "green_e_residual_mix_2025", "epa_ghg_hub_2025"
NOT_THE_MIX = ("Green-e renewable energy certificates", "RECs (Green-e)", "Green-e wind RECs", "Green-e verified RECs",
               "Green-e tariff", "Green-e certified RECs", "Green-e certified", "Green-e Energy", "Green-e 2022")
UNREAD_MIX = ("Green-e residual emissions rates", "Green-e Adjusted System Mix",
              "European residual mix", "Residual mix not available", "Residual mix not used", "residual mix (aib)",
              "AIB residual mix", "Green-e residual mix 2022", "2024 Green-e Residual Mix Emissions Rates",
              "Green-e certified residual mix", "Green-e / AIB residual mix")
THE_MIX = ("Green-e", "Residual mix", "Green-e residual mix", "Green-e Residual Mix Emissions Rates",
           "2025 Green-e Residual Mix Emissions Rates (2023 Data)", "Green e residual mix, eGRID subregions",
           "Green-e® Residual Mix Emissions Rates 2025.", "Green-e Energy Residual Mix Emissions Rates",
           "Green-e 2025 residual mix", "Green-e 2025 Residual Mix Emissions Rates", "Residual mix (Green-e)",
           "Residual mix - Green-e", "Green-e: residual mix", "Green-e (residual mix)", "Green-e residual-mix",
           "Green-e™ Residual Mix", "Green-e ® Residual Mix", "Green\u2011e residual mix", "Green\u2013e residual mix",
           "Green\u2011e", "Green\u2013e", "US Green-e residual mix", "Green-e residual mix (market-based)",
           "Green-e residual mix for market-based", "Green-e residual mix by eGRID subregion",
           "Green-e residual mix, published 2025", "Green-e Residual Mix Emissions Rates Table")
MARKET = "purchased_electricity_market_based"


def _choice(*words: str | dict[str, Any]) -> dict[str, Any]:
    rows = {f"{ef_source.ROW_PREFIX[s]}:{i}": {"decision": {"status": "accepted", "value": (
        w if isinstance(w, dict) else {"database": w})}} for s in ef_source.SCOPES for i, w in enumerate(words)}
    return ef_source.choice_from_records(rows)


def _result(*words: str, certificates: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    engagement = _engagement(recalculation={"certificates": certificates} if certificates else {})
    engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row()})
    engagement["methodology_ef_sources"] = _choice(*words)
    store = FakeStore()
    store.add_document("ELEC", "CT-S2-ELEC", [_elec_record(800, start="2025-01-01", end="2025-12-31")])
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas_record(500, "2025-01-01", "2025-01-31")])
    store.add_document("LOG", "CT-S1-REFRSVC", [_refrigerant("R-410A", "2025-04-01", added=10)])
    return _service(store).recalculate(engagement, _own)


def _figures(result: dict[str, Any]) -> tuple[Any, Any]:
    return result["categories"], result["scope_totals"]


@pytest.mark.parametrize("words", NOT_THE_MIX)
def test_other_wordings_change_nothing(words: str) -> None:
    assert ef_source.normalise(words) is None
    assert _choice("EPA Hub 2025", words)["s2"]["accepted_source_ids"] == [HUB25]
    assert _figures(_result("EPA Hub 2025", words)) == _figures(_result("EPA Hub 2025"))
    assert _choice(words)["s2"]["origin"] == "none"  # alone it opens nothing


@pytest.mark.parametrize("words", THE_MIX)
def test_the_residual_mix_by_name_is_still_read(words: str) -> None:
    assert ef_source.normalise(words) == GREEN_E
    assert _choice("EPA Hub 2025", words)["s2"]["accepted_source_ids"] == [HUB25, GREEN_E]
    named = _result("EPA Hub 2025", "Green-e residual mix")
    assert _figures(_result("EPA Hub 2025", words)) == _figures(named)
    assert "residual_unread" not in _choice(words)["s2"]


@pytest.mark.parametrize("words", UNREAD_MIX)
def test_a_residual_mix_that_cannot_be_read_leaves_market_based_empty_and_says_why(words: str) -> None:
    said = _choice(words)["s2"]["residual_unread"]
    assert words in said and said.startswith("No market-based figure")

    beside = _result("EPA Hub 2025", words)
    hub = _result("EPA Hub 2025")
    assert beside["categories"][MARKET]["total_co2e"] is None
    assert beside["categories"][MARKET]["details"]["residual_unread"] == said
    assert beside["scope_totals"]["scope2_market"]["total_co2e"] is None
    assert hub["scope_totals"]["scope2_market"]["total_co2e"] is not None
    assert beside["rollup"]["nodes"]["scope2_market_total"]["co2e_t"] is None
    [market] = [c for c in beside["comparisons"] if c["key"] == "scope2_market_total"]
    assert market["recalculated"] is None and market["message"] == said
    for key in ("purchased_electricity_location_based", "stationary_combustion", "fugitive_refrigerants"):
        assert beside["categories"][key]["total_co2e"] == hub["categories"][key]["total_co2e"] is not None
    assert beside["scope_totals"]["scope1"] == hub["scope_totals"]["scope1"]

    # certificates for part of it still leave the rest without a factor (certificates for all of it give their own 0)
    covered = _result("EPA Hub 2025", words, certificates=[{"label": "REC", "mwh": 300}])
    assert covered["rollup"]["nodes"]["scope2_market_total"]["co2e_t"] is None

    alone = _result(words)
    assert not (alone["scope_totals"]["scope2_market"] or {}).get("total_co2e")
    if ef_source.normalise(words) == HUB25:  # the row names the Hub too: its location-based figures work
        assert alone["categories"][MARKET]["details"]["residual_unread"] == said
    else:  # nothing else was read: nothing is calculated, and market-based says why too
        assert alone["scope_totals"]["scope2_market"] is None
        assert said in alone["methodology_gate"]["categories"][MARKET]["message"]


def test_the_picked_source_is_still_read_whatever_the_words() -> None:
    picked = {"database": "Green-e certified residual mix", "source_id": GREEN_E}
    choice = _choice("EPA Hub 2025", picked)["s2"]
    assert choice["accepted_source_ids"] == [HUB25, GREEN_E] and "residual_unread" not in choice


def test_the_mix_by_name_does_move_the_market_based_figure() -> None:
    assert _figures(_result("EPA Hub 2025", "Green-e residual mix")) != _figures(_result("EPA Hub 2025"))


@pytest.mark.parametrize("words", ("eGRID2023 and Green-e residual mix", "EPA Hub 2025 and Green-e residual mix"))
def test_a_plain_list_naming_the_mix_reads_both(words: str) -> None:
    choice = _choice(words)["s2"]
    assert GREEN_E in choice["accepted_source_ids"] and len(choice["accepted_source_ids"]) == 2
    assert "residual_unread" not in choice
