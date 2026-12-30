"""Bills with a service period, read by get_document_values. No tests of its own."""

from __future__ import annotations

from types import SimpleNamespace as NS
from typing import Any

import pytest

from backend.app.api import engagements as engagements_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import recalculation as recalculation_api
from backend.app.services import calculation_lines as cl
from backend.app.services.ask_sustentra import Evidence
from backend.tests.services.test_ask_faults import answers
from backend.tests.services.test_ask_review import read
from backend.tests.services.test_ask_subjects import SITES


def evidence(monkeypatch: pytest.MonkeyPatch, bills: list[tuple[Any, ...]],
             lines: dict[tuple[str, str], float] | None = None) -> Evidence:
    """Each bill: (document id, period start, period end, MMBtu[, site, fuel]); Kent's natural gas where not said.
    ``lines``: (site, fuel) -> the line's whole MMBtu, read by get_recalculation."""

    def item(value: Any, unit: str | None = None) -> Any:
        return NS(status="accepted", value=value, extracted=value, unit=unit, source_reference=None, ai_check=None,
                  flags=[])

    states = []
    for did, start, end, amount, *where in bills:
        site, fuel = where or ("F1", "natural-gas")
        record = NS(document_id=did, record_index=0, label=f"{did}.pdf", parts=[], holds_total=False,
                    fields={"activity_quantity": item(amount, "MMBtu"), "service_period_start": item(start),
                            "service_period_end": item(end)})
        states.append(NS(document={"file_name": f"{did}.pdf"}, document_id=did, canonical_type_id="CT-S1-FUELQTY",
                         records=[record], slots=[cl.Slot(f"s1:stationary:{fuel}:{site}", {0})], facility_ids=[site]))
    loaded = NS(docs=states, aside=[], lines=[])

    async def visible(*_: Any) -> dict[str, Any]:
        return SITES

    async def stamp(*_: Any) -> str:
        return "s"

    async def loaded_for(*_: Any) -> tuple[Any, dict[str, Any]]:
        return loaded, {}

    monkeypatch.setattr(engagements_api, "_visible", visible)
    monkeypatch.setattr(tree_api, "_service", lambda: NS(cache_stamp=stamp))
    monkeypatch.setattr(tree_api, "loaded_for", loaded_for)
    answers(monkeypatch, recalculation_api, "get_recalculation", {"calculation_lines": [
        {"key": f"s1:stationary:{fuel}:{site}", "label": "Kent Cannery" if site == "F1" else "Tacoma Works",
         "level2": fuel, "scope": "s1", "counts_toward": "stationary",
         "step1": {"total": {"quantity": total, "unit": "MMBtu"}}} for (site, fuel), total in (lines or {}).items()]})
    held = Evidence()
    if lines:
        read(monkeypatch, held, "get_recalculation", SITES)
    for did, *_ in bills:
        read(monkeypatch, held, "get_document_values", SITES, document_id=did)
    return held
