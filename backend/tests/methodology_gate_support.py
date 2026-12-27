"""Methodology review choices for tests. There is no default GWP set and no default emission factor source: an
engagement with nothing accepted calculates nothing that needs one. A test of the factor or GWP arithmetic that attaches
no choice gets the accepted ones below from the autouse fixture in ``backend/tests/conftest.py``; the gate itself is
tested in ``services/test_methodology_gate.py`` and ``services/test_no_default_source.py``.
"""

from __future__ import annotations

from typing import Any

from backend.app.services import ef_source, methodology_gwp

HUB = "epa_ghg_hub_2025"


def gwp_accepted(gwp_set: str = "AR5") -> methodology_gwp.GwpChoice:
    return methodology_gwp.choice_from_records(
        {"gwp": {"decision": {"status": "accepted", "value": {"set": gwp_set, "horizon": "100-year"}}}})


def factor_rows(scope: str, *source_ids: str) -> dict[str, dict[str, Any]]:
    """Accepted Methodology factor rows of one scope, one per source."""

    return {f"{ef_source.ROW_PREFIX[scope]}:{source_id}": {"decision": {"status": "accepted", "value": {
        "database": ef_source.label_of(source_id), "source_id": source_id}}} for source_id in source_ids}


def ef_accepted(s1: tuple[str, ...] = (HUB,), s2: tuple[str, ...] = (HUB,)) -> dict[str, dict[str, Any]]:
    return ef_source.choice_from_records({**factor_rows("s1", *s1), **factor_rows("s2", *s2)})
