# ruff: noqa: F811
"""BE-15d: accept-all holds back the values of a record with no date (reason ``date_missing``).

Same in-memory stores as test_review_bulk.py (its ``env`` fixture). The red dot on Data Point Review is in
tests/services/test_date_missing.py.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.tests.api.test_category_lock_api import _lock_stationary
from backend.tests.api.test_review_bulk import URL, _item, _post, env  # noqa: F401 - the fixture


def _cid(doc: str, field_name: str, index: int = 1) -> str:
    return f"candidate::EV-1::{doc}::{field_name}::r{index}"


def _undated(doc: str, index: int = 1) -> list[dict[str, Any]]:
    """One bill record whose period was not found: the extractor's candidate is empty and flagged
    ``field_not_found`` (informational, never a warning)."""

    return [
        _item(doc, "fuel_type", "natural_gas", index=index),
        _item(doc, "activity_quantity", 310.5, index=index, unit="MMBtu"),
        _item(doc, "activity_unit", "MMBtu", index=index),
        _item(doc, "service_period_start", None, index=index, flags=["field_not_found"]),
        _item(doc, "service_period_end", None, index=index, flags=["field_not_found"]),
    ]


def _dated(doc: str, index: int = 1) -> list[dict[str, Any]]:
    return [
        _item(doc, "fuel_type", "natural_gas", index=index),
        _item(doc, "activity_quantity", 100.0, index=index, unit="MMBtu"),
        _item(doc, "service_period_start", "2025-01-01", index=index),
        _item(doc, "service_period_end", "2025-01-31", index=index),
    ]


def _preview(env: dict[str, Any], doc: str, **params: Any) -> dict[str, Any]:
    response = env["client"].get(URL.format(doc=doc) + "/preview", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _single(env: dict[str, Any], doc: str, field_name: str, items: list[dict[str, Any]], decision: str = "accepted"):
    item = next(i for i in items if i["field_name"] == field_name)
    candidate = {k: item[k] for k in ("candidate_id", "evidence_id", "document_id", "field_name", "display_label",
                                       "normalized_value", "unit", "confidence", "source_reference",
                                       "validation_flags")}
    candidate["raw_value"] = item["normalized_value"]
    extra = {"reviewer_note": "wrong"} if decision == "rejected" else {}
    return env["client"].put(f"/v1/evidence/EV-1/fields/{field_name}/review",
                             json={"candidate": candidate, "decision": decision, **extra})


def test_an_undated_bill_is_held_back_and_the_preview_counts_it(env: dict[str, Any]) -> None:
    env["add"]("D", _undated("D"))
    preview = _preview(env, "D")
    assert preview["would_accept"] == 0 and preview["fields"] == []
    # the quantity, fuel and unit are held for the date; the two empty period candidates are simply empty
    assert preview["held"] == {"date_missing": 3, "empty": 2}
    by_field = {s["field"].split("::")[-2]: s for s in preview["skipped"]}
    assert by_field["activity_quantity"] == {"field": _cid("D", "activity_quantity"), "reason": "date_missing"}
    # a red dot, not a warning: the held value carries no warning codes and is not reported as flagged
    assert all("warning_codes" not in s and s["reason"] != "flagged" for s in preview["skipped"])
    posted = _post(env, "D").json()
    assert posted["accepted"] == 0 and posted["held"] == preview["held"]
    assert env["repository"].list_all() == []  # nothing written


def test_the_user_can_still_accept_an_undated_value_one_at_a_time_and_it_then_counts(env: dict[str, Any]) -> None:
    items = _undated("D")
    env["add"]("D", items)
    assert _single(env, "D", "activity_quantity", items).status_code == 200
    saved = env["repository"].list_all()
    assert [(r["field_name"], r["decision"], r["reviewed_value"]) for r in saved] == [
        ("activity_quantity", "accepted", 310.5)]
    # it is decided now: accept-all leaves it as decided and still holds the other two for the date
    preview = _preview(env, "D")
    assert preview["would_accept"] == 0
    assert preview["held"] == {"already_decided": 1, "date_missing": 2, "empty": 2}
    assert env["client"].get("/v1/documents/D/reviews").status_code == 200


def test_include_flagged_lifts_the_hold_and_the_preview_matches_the_post(env: dict[str, Any]) -> None:
    env["add"]("D", _undated("D"))
    preview = _preview(env, "D", include_flagged="true")
    assert preview["would_accept"] == 3 and preview["held"] == {"empty": 2}
    posted = _post(env, "D", {"include_flagged": True, "expected_count": preview["would_accept"]}).json()
    assert posted["accepted"] == 3 and posted["accepted_fields"] == preview["fields"]


def test_a_one_sided_period_is_dated(env: dict[str, Any]) -> None:
    items = [i for i in _dated("D") if i["field_name"] != "service_period_end"]
    env["add"]("D", items)
    assert _preview(env, "D")["would_accept"] == 3


def test_a_rejected_period_counts_as_undated_but_the_quantity_can_still_be_accepted(env: dict[str, Any]) -> None:
    items = _dated("D")
    env["add"]("D", items)
    assert _preview(env, "D")["would_accept"] == 4  # dated: everything is taken
    for name in ("service_period_start", "service_period_end"):
        assert _single(env, "D", name, items, "rejected").status_code == 200
    preview = _preview(env, "D")
    assert preview["would_accept"] == 0
    assert preview["held"] == {"date_missing": 2, "already_decided": 2}
    assert _single(env, "D", "activity_quantity", items).status_code == 200  # the user's call
    assert _preview(env, "D")["held"] == {"date_missing": 1, "already_decided": 3}


def test_an_ai_period_not_yet_accepted_is_missing(env: dict[str, Any]) -> None:
    items = [i for i in _dated("D") if not i["field_name"].startswith("service_period")]
    items += [_item("D", "service_period_start", "2025-01-01", flags=["ai_suggested"]),
              _item("D", "service_period_end", "2025-01-31", flags=["ai_suggested"])]
    env["add"]("D", items)
    preview = _preview(env, "D")
    # an AI suggestion is not an accepted date: the record is date_missing, so fuel and quantity wait for the user
    assert preview["held"] == {"ai_reading": 2, "date_missing": 2} and preview["would_accept"] == 0


def test_only_the_undated_record_of_a_multi_record_file_is_held(env: dict[str, Any]) -> None:
    env["add"]("D", [*_dated("D", 1), *_undated("D", 2)])
    preview = _preview(env, "D")
    assert preview["fields"] == [_cid("D", "fuel_type", 1), _cid("D", "activity_quantity", 1),
                                 _cid("D", "service_period_start", 1), _cid("D", "service_period_end", 1)]
    assert preview["held"] == {"date_missing": 3, "empty": 2}
    posted = _post(env, "D").json()
    assert posted["accepted"] == 4 and {s["field"].split("::")[-1] for s in posted["skipped"]} == {"r2"}


def test_a_locked_category_is_still_skipped_whole(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    env["add"]("D", _undated("D"))
    _lock_stationary(env, monkeypatch, "D", place="stationary")  # BE-14
    preview = _preview(env, "D")
    assert preview["would_accept"] == 0 and preview["held"] == {"category_locked": 5}
    posted = _post(env, "D", {"include_flagged": True}).json()
    assert posted["accepted"] == 0 and posted["held"] == {"category_locked": 5}
