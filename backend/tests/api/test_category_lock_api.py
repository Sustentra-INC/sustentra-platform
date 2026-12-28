# ruff: noqa: F811
"""BE-14: the emission category lock on value review (single and accept-all).

Same in-memory stores and engagement stub as test_review_bulk.py (its ``env`` fixture); the database-backed
routes are in tests/db/test_category_lock_db.py.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import review_bulk
from backend.app.api import reviews as reviews_api
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_review_bulk import _bill, _post, env  # noqa: F401 - the fixture


def _lock_stationary(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch, doc: str, *, place: str | None) -> None:
    """The engagement enables only mobile combustion, so stationary combustion is locked; ``doc`` is placed in
    the General folder of ``place`` (its category), or left unplaced."""

    settings = {"enabledCategories": ["mobile"]}

    async def lock(db: Any, engagement_id: str) -> dict[str, Any]:
        return {"id": engagement_id, "org_id": ORG_A, "status": "active", "settings": settings}

    async def guard(*args: Any) -> dict[str, Any]:  # the preview's and the POST's engagement guards
        return await lock(None, next(a for a in args if isinstance(a, str)))

    monkeypatch.setattr(review_bulk, "_lock_engagement", lock)
    monkeypatch.setattr(review_bulk, "_visible", guard)
    monkeypatch.setattr(review_bulk, "require_open_engagement", guard)
    monkeypatch.setattr(reviews_api.engagement_service, "get_engagement", lock)

    async def one_decision(db: Any, engagement_id: Any, kind: str, keys: Any, **_: Any) -> list[dict[str, Any]]:
        return [{"payload": env["decisions"][k]} for k in keys if k in env["decisions"]]

    monkeypatch.setattr(reviews_api.workpaper_item_service, "get_items", one_decision)
    if place:
        env["decisions"][doc] = {"documentId": doc, "placements": [{"from": "*", "to": f"{place}:general"}]}


def _unplace(env: dict[str, Any], doc: str) -> None:
    """Move ``doc`` off every line (PRO-97: left alone, a gas bill is on the Company-wide natural gas line)."""

    env["decisions"][doc] = {"documentId": doc, "placements": [{"from": "*", "to": "supporting:unassigned"}]}


def _single(env: dict[str, Any], doc: str, field_name: str, decision: str = "accepted", **extra: Any):
    item = next(i for i in _bill(doc) if i["field_name"] == field_name)
    candidate = {k: item[k] for k in ("candidate_id", "evidence_id", "document_id", "field_name", "display_label",
                                       "normalized_value", "unit", "confidence", "source_reference",
                                       "validation_flags")}
    candidate["raw_value"] = item["normalized_value"]
    return env["client"].put(f"/v1/evidence/EV-1/fields/{field_name}/review",
                             json={"candidate": candidate, "decision": decision, **extra})


def test_accept_all_skips_every_value_of_a_document_in_a_locked_category(env: dict[str, Any],
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    env["add"]("D", _bill("D"))
    env["decide"]("D", "candidate::EV-1::D::fuel_type::r1")
    _lock_stationary(env, monkeypatch, "D", place="stationary")
    preview = env["client"].get("/v1/engagements/ENG-1/documents/D/accept-all/preview").json()
    assert preview["would_accept"] == 0
    before = len(env["repository"].list_all())
    response = _post(env, "D")
    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] == 0 and body["accepted_fields"] == []
    reasons = {s["field"].split("::")[-2]: s["reason"] for s in body["skipped"]}
    assert reasons.pop("fuel_type") == "already_decided"  # an earlier decision keeps its own reason
    assert set(reasons.values()) == {"category_locked"} and len(reasons) == 5
    assert len(env["repository"].list_all()) == before  # nothing written


def test_accept_all_still_accepts_in_an_enabled_category_and_when_unplaced(env: dict[str, Any],
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    env["add"]("M", _bill("M"))
    env["add"]("U", _bill("U"))
    _lock_stationary(env, monkeypatch, "M", place="mobile")  # mobile is enabled; U has no category at all
    _unplace(env, "U")
    assert _post(env, "M").json()["accepted"] == 6
    assert _post(env, "U").json()["accepted"] == 6


def test_a_single_accept_or_edit_in_a_locked_category_is_409(env: dict[str, Any],
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    env["add"]("D", _bill("D"))
    _lock_stationary(env, monkeypatch, "D", place="stationary")
    before = len(env["repository"].list_all())
    accepted = _single(env, "D", "activity_quantity")
    assert accepted.status_code == 409 and accepted.json() == {"detail": "category_locked"}
    edited = _single(env, "D", "activity_quantity", "edited", reviewed_value=12, reviewed_unit="MMBtu")
    assert edited.status_code == 409 and edited.json() == {"detail": "category_locked"}
    assert len(env["repository"].list_all()) == before  # nothing written
    # not creating a number: rejecting (with its reason) and asking for more evidence stay allowed
    assert _single(env, "D", "activity_quantity", "rejected", reviewer_note="wrong page").status_code == 200
    assert _single(env, "D", "fuel_type", "needs_more_evidence", reviewer_note="send the bill").status_code == 200
    assert env["client"].get("/v1/documents/D/reviews").status_code == 200  # reading too


def test_a_single_accept_works_in_an_enabled_category_and_when_unplaced(env: dict[str, Any],
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    env["add"]("M", _bill("M"))
    env["add"]("U", _bill("U"))
    _lock_stationary(env, monkeypatch, "M", place="mobile")
    _unplace(env, "U")
    assert _single(env, "M", "activity_quantity").status_code == 200
    assert _single(env, "U", "activity_quantity").status_code == 200  # on no category: nothing to lock


def test_another_orgs_document_is_not_looked_up_for_the_lock(env: dict[str, Any],
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.tests.api.conftest import ORG_B

    env["add"]("X", _bill("X"), org=ORG_B)
    _lock_stationary(env, monkeypatch, "X", place="stationary")
    response = _single(env, "X", "activity_quantity")
    assert response.status_code == 404  # the document is not visible: not 409, which would say it exists


def test_a_single_accept_reads_one_document_not_the_whole_tree(env: dict[str, Any],
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.api import evidence_tree as tree_api
    from backend.app.services.evidence_tree_service import EvidenceTreeService

    env["add"]("D", _bill("D"))
    _lock_stationary(env, monkeypatch, "D", place="stationary")

    def whole_tree(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the whole tree must not be loaded to accept one value")

    monkeypatch.setattr(EvidenceTreeService, "load", whole_tree)
    monkeypatch.setattr(tree_api, "loaded_for", whole_tree)
    assert _single(env, "D", "activity_quantity").json() == {"detail": "category_locked"}


def test_a_lock_check_that_fails_is_a_409_never_a_500_and_never_lets_the_accept_through(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services.evidence_tree_service import EvidenceTreeService

    env["add"]("D", _bill("D"))
    _lock_stationary(env, monkeypatch, "D", place="stationary")

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(EvidenceTreeService, "document_targets", broken)
    before = len(env["repository"].list_all())
    response = _single(env, "D", "activity_quantity")
    assert response.status_code == 409 and response.json() == {"detail": "category_check_failed"}
    assert len(env["repository"].list_all()) == before
    # rejecting never needs the check
    assert _single(env, "D", "activity_quantity", "rejected", reviewer_note="wrong page").status_code == 200


def test_without_a_lock_nothing_is_checked_and_nothing_is_caught(env: dict[str, Any],
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services.evidence_tree_service import EvidenceTreeService

    env["add"]("D", _bill("D"))

    async def open_engagement(db: Any, engagement_id: str) -> dict[str, Any]:
        return {"id": engagement_id, "org_id": ORG_A, "status": "active", "settings": {}}

    def never(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("no lock: no check")

    async def nothing_saved(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:  # read to place the record, lock or not
        return []

    monkeypatch.setattr(reviews_api.engagement_service, "get_engagement", open_engagement)
    monkeypatch.setattr(reviews_api.workpaper_item_service, "get_items", nothing_saved)
    monkeypatch.setattr(EvidenceTreeService, "document_targets", never)
    assert _single(env, "D", "activity_quantity").status_code == 200
    # an error while there is no lock is not turned into a lock answer: it propagates as it always did
    async def broken(db: Any, engagement_id: str) -> dict[str, Any]:
        raise RuntimeError("database down")

    monkeypatch.setattr(reviews_api.engagement_service, "get_engagement", broken)
    with pytest.raises(RuntimeError):
        _single(env, "D", "fuel_type")


def test_a_lock_timeout_while_a_lock_is_set_is_busy_try_again_and_other_read_errors_are_check_failed(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy.exc import DBAPIError

    env["add"]("D", _bill("D"))
    _lock_stationary(env, monkeypatch, "D", place="stationary")

    class Orig(Exception):
        pgcode = "55P03"

    async def timed_out(*args: Any, **kwargs: Any) -> Any:
        raise DBAPIError("select", {}, Orig("lock"))

    monkeypatch.setattr(reviews_api.workpaper_item_service, "get_items", timed_out)
    response = _single(env, "D", "activity_quantity")
    assert response.status_code == 409 and response.json() == {"detail": "busy_try_again"}

    async def other(*args: Any, **kwargs: Any) -> Any:
        raise DBAPIError("select", {}, Exception("connection reset"))

    monkeypatch.setattr(reviews_api.workpaper_item_service, "get_items", other)
    response = _single(env, "D", "activity_quantity")
    assert response.status_code == 409 and response.json() == {"detail": "category_check_failed"}
