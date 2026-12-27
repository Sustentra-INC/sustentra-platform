"""PRO-125: Sustentra's AI names the boundary approach accepted on Methodology review, never the old Setup field."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.services import ask_tools, workpaper_item_service


@pytest.mark.parametrize(("payload", "expected"), [
    ({"decision": {"value": "Financial Control", "status": "accepted"}}, "Financial Control"),
    (None, "not set"),
])
def test_the_accepted_approach_wins_over_the_setup_field(monkeypatch: pytest.MonkeyPatch, payload: Any,
                                                         expected: str) -> None:
    async def get_items(*_: Any, **__: Any) -> list[dict[str, Any]]:
        return [{"item_key": "consolidation_approach", "payload": payload}] if payload else []

    monkeypatch.setattr(workpaper_item_service, "get_items", get_items)
    engagement = {"id": "b339bc32-b18d-4c98-90c4-8aa645f80358", "settings": {"boundaryApproach": "Operational control"}}
    ctx = ask_tools.Context(engagement, None, None)  # type: ignore[arg-type]
    out = asyncio.run(ask_tools.get_engagement(ctx, None, None, []))  # type: ignore[arg-type]
    assert out["assurance"]["boundaryApproach"] == expected
