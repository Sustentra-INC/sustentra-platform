"""Green-e is taken only from the residual mix's own name; certificate wordings name no source. Fictional data only."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ef_source
from backend.app.services.methodology_gwp import choice_from_records
from backend.tests.services.calc_trace.recalc_scenarios import _elec_record
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_methodology_gate import _gwp_row
from backend.tests.services.test_recalculation_lines import _engagement, _service

GREEN_E, HUB25 = "green_e_residual_mix_2025", "epa_ghg_hub_2025"
NOT_THE_MIX = ("Green-e renewable energy certificates", "RECs (Green-e)", "European residual mix",
               "Residual mix not available", "Green-e wind RECs", "Green-e verified RECs", "Green-e tariff",
               "residual mix (aib)", "Green-e certified RECs", "Green-e certified", "Green-e Energy", "AIB residual mix")
THE_MIX = ("Green-e", "Residual mix", "Green-e residual mix", "Green-e Residual Mix Emissions Rates",
           "2025 Green-e Residual Mix Emissions Rates (2023 Data)", "Green e residual mix, eGRID subregions",
           "Green-e® Residual Mix Emissions Rates 2025.", "Green-e Energy Residual Mix Emissions Rates")


def _choice(*words: str | dict[str, Any]) -> dict[str, Any]:
    rows = {f"{ef_source.ROW_PREFIX[s]}:{i}": {"decision": {"status": "accepted", "value": (
        w if isinstance(w, dict) else {"database": w})}} for s in ef_source.SCOPES for i, w in enumerate(words)}
    return ef_source.choice_from_records(rows)


def _result(*words: str) -> dict[str, Any]:
    engagement = _engagement(recalculation={})
    engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row()})
    engagement["methodology_ef_sources"] = _choice(*words)
    store = FakeStore()
    store.add_document("ELEC", "CT-S2-ELEC", [_elec_record(800, start="2025-01-01", end="2025-12-31")])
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


def test_the_picked_source_is_still_read_whatever_the_words() -> None:
    picked = {"database": "Green-e certified RECs", "source_id": GREEN_E}
    assert _choice("EPA Hub 2025", picked)["s2"]["accepted_source_ids"] == [HUB25, GREEN_E]


def test_the_mix_by_name_does_move_the_market_based_figure() -> None:
    assert _figures(_result("EPA Hub 2025", "Green-e residual mix")) != _figures(_result("EPA Hub 2025"))
