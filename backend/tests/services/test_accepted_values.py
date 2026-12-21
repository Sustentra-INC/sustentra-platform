"""PRO-105: the line's Accepted values table (Claire's "Data Point Review" sheet, rows 8-15 and F2:H10)."""

from __future__ import annotations

from typing import Any

from backend.app.services import document_record as rec
from backend.tests.services.test_calculation_lines import GAS_KC, _engagement, _gas, _tree_service
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own


def _store(*bills: tuple[str, dict]) -> FakeStore:
    store = FakeStore()
    for document_id, record in bills:
        store.add_document(document_id, "CT-S1-FUELQTY", [record])
        store.reviews[document_id] = [{**r, "review_decision_id": f"{r['candidate_id']}#1"} for r in store.reviews[document_id]]
    return store


def _draft(store: FakeStore, document_id: str, start: str | None, end: str | None, quantity: float, **extra: Any) -> dict:
    return {"fuel": "Natural gas", "date_kind": "period", "period_start": start, "period_end": end, "date": None,
            "quantity": {"number": quantity, "unit": "MMBtu"}, "quantity_second": None, "other_values": [],
            "description": None, "reference": [], **extra}


def _signed(store: FakeStore, document_id: str, draft: dict, by: str = "Ana Reyes", at: str = "2025-04-02T10:00:00Z",
            ids: list[str] | None = None) -> dict:
    live = ids if ids is not None else [r["review_decision_id"] for r in store.reviews[document_id]]
    return {rec.KEY: {"draft": draft, "accepted": {"by": by, "user_id": "u1", "at": at, "decision_ids": live}}}


def _table(store: FakeStore, decisions: dict) -> dict:
    schedule = _tree_service(store).schedule(_engagement(), _own, GAS_KC, decisions)
    assert schedule is not None
    return schedule["accepted_values"]


def test_one_row_per_accepted_record_sorted_by_period_with_the_sheets_columns() -> None:
    store = _store(("BILL-B", _gas(280, "2025-02-16", "2025-03-15")), ("BILL-A", _gas(310, "2025-01-16", "2025-02-15")),
                   ("BILL-N", _gas(90, "2025-04-01", "2025-04-30")))
    decisions = {
        "BILL-B": _signed(store, "BILL-B", _draft(store, "BILL-B", "2025-02-16", "2025-03-15", 280,
                                                    description="Winter bill", other_values=[
                                                        {"id": "o1", "type": "heat_content", "label": "Heat content (HHV)",
                                                         "number": 1036, "unit": "Btu/scf", "value": None}])),
        "BILL-A": _signed(store, "BILL-A", _draft(store, "BILL-A", "2025-01-16", "2025-02-15", 310,
                                                    quantity_second={"number": 3100, "unit": "therm"})),
    }  # BILL-N has no sign-off: not shown
    table = _table(store, decisions)
    assert table["columns"] == ["period_date", "activity_quantity", "other_values", "description", "source", "accepted_by"]
    first, second = table["rows"]
    assert first["period_date"] == "01/16/25 – 02/15/25" and second["period_date"] == "02/16/25 – 03/15/25"
    assert first["activity_quantity"] == [{"number": 310, "unit": "MMBtu"}, {"number": 3100, "unit": "therm"}]
    assert first["other_values"] == [] and first["description"] is None
    assert second["other_values"] == [{"label": "Heat content (HHV)", "number": 1036, "unit": "Btu/scf", "value": None}]
    assert second["description"] == "Winter bill"
    assert first["source"] == {"document_id": "BILL-A", "file_name": "BILL-A.pdf",
                               "candidate_id": "BILL-A:1:activity_quantity", "page": 1, "sheet": None, "cell": None}
    assert first["accepted_by"] == {"name": "Ana Reyes", "at": "2025-04-02T10:00:00Z"}
    assert "days" not in first and set(first) == {"period_date", "activity_quantity", "other_values", "description",
                                                  "source", "accepted_by"}


def test_a_single_date_and_no_date_and_the_optional_columns_hide_when_empty() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")), ("BILL-B", _gas(280, "2025-02-16", "2025-03-15")))
    decisions = {
        "BILL-A": _signed(store, "BILL-A", _draft(store, "BILL-A", None, None, 310, date_kind="date", date="2025-03-05")),
        "BILL-B": _signed(store, "BILL-B", _draft(store, "BILL-B", None, None, 280)),
    }
    table = _table(store, decisions)
    assert table["columns"] == ["period_date", "activity_quantity", "source", "accepted_by"]
    assert [r["period_date"] for r in table["rows"]] == ["03/05/25", None]  # a record with no date goes last


def test_a_record_whose_accept_no_longer_stands_is_not_shown() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")), ("BILL-B", _gas(280, "2025-02-16", "2025-03-15")))
    decisions = {"BILL-A": _signed(store, "BILL-A", _draft(store, "BILL-A", "2025-01-16", "2025-02-15", 310)),
                 "BILL-B": _signed(store, "BILL-B", _draft(store, "BILL-B", "2025-02-16", "2025-03-15", 280),
                                   ids=["a-decision-that-was-taken-back"])}
    assert [r["source"]["document_id"] for r in _table(store, decisions)["rows"]] == ["BILL-A"]
    assert _table(_store(("BILL-A", _gas())), {}) == {"columns": ["period_date", "activity_quantity", "source", "accepted_by"],
                                                       "rows": []}


def test_the_days_column_is_gone_and_the_older_keys_stay() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")))
    schedule = _tree_service(store).schedule(_engagement(), _own, GAS_KC, {})
    assert schedule is not None
    assert "days" not in schedule["rows"][0]["date"] and "days" not in schedule["values"][0]
    assert {"values", "rows", "coverage", "columns", "history"} <= set(schedule)
