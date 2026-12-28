"""PRO-4: a waiting entity row is listed nowhere as waiting: not by Sustentra's AI, not in the Excel workpaper. An
accepted one is still listed, because it can still carry an equity % to a facility."""

from __future__ import annotations

from typing import Any

from backend.app.services import consolidation_basis
from backend.app.services import methodology_assistant as meth
from backend.app.services import workpaper_export_service as export

ROW = "entity:abcd1234"
SUGGESTION = {"value": {"name": "Acme Foods", "facilities": [], "equity_share_pct": 40, "financial_control": None,
                        "included": "Yes"},
              "quote": "Acme Foods is 40 % owned.", "document_id": "d1", "file_name": "report.pdf", "origin": "ai"}


def stored(status: str | None) -> dict[str, Any]:
    decision = None if status is None else {"status": status, "value": SUGGESTION["value"],
                                            "by": {"name": "Ada"}, "at": "2026-12-01T00:00:00.000Z"}
    return {"field_id": ROW, "suggestion": SUGGESTION, "decision": decision, "history": []}


def rows(status: str | None) -> list[list[Any]]:
    return export._method_rows([{"kind": "methodology", "item_key": ROW, "payload": stored(status)}])


def test_a_waiting_entity_row_is_in_neither_list() -> None:
    for status in (None, "edited"):
        assert meth.summary({ROW: stored(status)})["suggestions"] == []
        assert meth.explain_matches({ROW: stored(status)}, "Acme Foods")["matches"] == []
        assert rows(status) == []


def test_an_accepted_entity_row_is_still_listed() -> None:
    assert [r["field_key"] for r in meth.summary({ROW: stored("accepted")})["suggestions"]] == [ROW]
    assert len(rows("accepted")) == 1


def test_the_calculation_gives_a_shared_name_no_carried_share_either() -> None:
    entity = {"field_id": ROW, "facilities": ["Acme Plant"], "equity_share_pct": 40}
    basis = {"approach": "Equity Share", "entities": [entity], "facility_shares": {}}
    alone = consolidation_basis.resolve({**basis, "facility_names": ["Acme Plant"]}, "Acme Plant", "F1")
    shared = consolidation_basis.resolve({**basis, "facility_names": ["Acme Plant", "Acme Plant"]}, "Acme Plant", "F1")
    assert alone.pct == 40.0 and shared.unmapped and shared.pct == 0.0
