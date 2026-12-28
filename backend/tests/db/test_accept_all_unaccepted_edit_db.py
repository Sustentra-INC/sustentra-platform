# ruff: noqa: F811
"""Accept all never accepts the document's own values over an edit of the record that was saved and not accepted: the
document is left for the reviewer and every value it would have accepted says why. The edit stays as it is."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from backend.app.api import review_bulk
from backend.tests.db.test_document_record_db import (  # noqa: F401
    DOC, add_document, co2, decisions, make_engagement, put, record_of, seeded, store, total_co2, undo, url,
)
from backend.tests.db.test_engagements import BASE, ORG_A, _call, call, pytestmark  # noqa: F401


@pytest.fixture
def engagement_id(store: Any) -> str:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    return engagement_id


def bulk(engagement_id: str, tail: str = "") -> str:
    return f"{BASE}/{engagement_id}/documents/{DOC}/accept-all{tail}"


def preview(engagement_id: str, token: str = "a_member") -> dict[str, Any]:
    response = call("GET", bulk(engagement_id, "/preview"), token)
    assert response.status_code == 200, response.text
    return response.json()


def accept_all(engagement_id: str, token: str = "a_member", body: dict[str, Any] | None = None) -> Any:
    return call("POST", bulk(engagement_id), token, body or {})


def edit(page: dict[str, Any], number: Any = "104") -> dict[str, Any]:
    record = page["record"]
    return {**record, "quantity": {**record["quantity"], "number": number}, "version": page["version"]}


def left(answer: dict[str, Any]) -> set[str]:
    return {s["reason"] for s in answer["skipped"]}


@pytest.mark.parametrize("editor, presser", [("a_member", "a_member"), ("a_admin", "a_member"), ("a_member", "a_admin")])
def test_accept_all_leaves_a_document_with_an_edit_not_accepted(
        store: Any, engagement_id: str, editor: str, presser: str) -> None:
    would = preview(engagement_id)["would_accept"]
    assert would
    assert put(engagement_id, edit(record_of(engagement_id, editor)), editor).status_code == 200

    seen = preview(engagement_id, presser)
    assert (seen["would_accept"], left(seen)) == (0, {"edit_not_accepted"})
    assert seen["held"] == {"edit_not_accepted": would} and seen["values"] == would
    done = accept_all(engagement_id, presser, {"expected_count": 0})
    assert done.status_code == 200, done.text
    assert (done.json()["accepted"], left(done.json())) == (0, {"edit_not_accepted"})
    assert decisions() == []
    now = record_of(engagement_id)
    assert now["record"]["quantity"]["number"] == 104 and now["accepted"] is None


def test_an_edit_equal_to_the_documents_values_does_not_hold_accept_all(store: Any, engagement_id: str) -> None:
    assert put(engagement_id, edit(record_of(engagement_id))).status_code == 200
    assert put(engagement_id, edit(record_of(engagement_id), "100.0")).status_code == 200
    done = accept_all(engagement_id)
    assert done.status_code == 200 and done.json()["accepted"] and "edit_not_accepted" not in left(done.json()), done.text
    assert co2(store, engagement_id) == total_co2(100)


def test_an_edit_kept_after_undo_accept_holds_accept_all(store: Any, engagement_id: str) -> None:
    assert put(engagement_id, edit(record_of(engagement_id))).status_code == 200
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    undo(engagement_id)
    assert record_of(engagement_id)["record"]["quantity"]["number"] == 104
    assert left(preview(engagement_id)) == {"edit_not_accepted"}


def together(first: tuple[str, str, str, Any], then: tuple[str, str, str, Any], monkeypatch: pytest.MonkeyPatch,
             module: Any, holds: str) -> tuple[Any, Any]:
    """``then`` is sent once ``first`` is inside ``holds``, a step it takes with the engagement's lock held."""

    real = getattr(module, holds)
    entered = threading.Event()

    async def slow(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        await asyncio.sleep(0.5)
        return await real(*args, **kwargs)

    monkeypatch.setattr(module, holds, slow)

    async def run() -> tuple[Any, Any]:
        one = asyncio.create_task(_call(*first))
        while not entered.is_set():
            assert not one.done(), one.result().text
            await asyncio.sleep(0.01)
        monkeypatch.setattr(module, holds, real)
        two = await _call(*then)
        return await one, two

    return asyncio.run(run())


@pytest.mark.parametrize("expected", [True, False])
def test_a_save_landing_just_before_a_colleagues_accept_all_stays(
        store: Any, engagement_id: str, monkeypatch: pytest.MonkeyPatch, expected: bool) -> None:
    body = {"expected_count": preview(engagement_id, "a_admin")["would_accept"]} if expected else {}
    saved, done = together(("PUT", url(engagement_id), "a_member", edit(record_of(engagement_id))),
                           ("POST", bulk(engagement_id), "a_admin", body),
                           monkeypatch, review_bulk.record_api, "_save")
    assert saved.status_code == 200, saved.text
    if expected:  # the page counted before the save: it is told, and counts again
        assert done.status_code == 409 and done.json() == {"detail": "count_changed", "current_count": 0}, done.text
    else:
        assert done.status_code == 200 and left(done.json()) == {"edit_not_accepted"}, done.text
    assert decisions() == []
    assert record_of(engagement_id)["record"]["quantity"]["number"] == 104


def test_a_save_arriving_during_a_colleagues_accept_all_is_refused(
        store: Any, engagement_id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    page = record_of(engagement_id)
    done, saved = together(("POST", bulk(engagement_id), "a_admin", {}),
                           ("PUT", url(engagement_id), "a_member", edit(page)),
                           monkeypatch, review_bulk, "_checked_document")
    assert done.status_code == 200 and done.json()["accepted"], done.text
    assert saved.status_code == 409 and saved.json()["detail"] == "record_out_of_date", saved.text
    assert co2(store, engagement_id) == total_co2(100)
