# ruff: noqa: F811
"""PRO-134: two people with the same record open. An autosave that arrives after a colleague's Accept does not take it
back, and an Accept does not approve a colleague's newer save. The requests that race are sent at the same time."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import pytest

from backend.app.api import document_record
from backend.tests.db.test_document_record_db import (  # noqa: F401
    add_document, co2, make_engagement, put, record_of, seeded, store, total_co2, undo, url,
)
from backend.tests.db.test_engagements import ORG_A, _call, call, pytestmark  # noqa: F401


@pytest.fixture
def engagement_id(store: Any) -> str:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    return engagement_id


def opened(engagement_id: str) -> dict[str, Any]:
    """The record as a page holds it from here on."""

    return record_of(engagement_id)


def edit(page: dict[str, Any], number: str = "160") -> dict[str, Any]:
    record = page["record"]
    return {**record, "quantity": {**record["quantity"], "number": number}, "version": page["version"]}


def accept_from(engagement_id: str, page: dict[str, Any]) -> Any:
    return call("POST", url(engagement_id, "/accept"), "a_member", {"version": page["version"]})


def together(first: tuple[str, str, Any], then: tuple[str, str, Any], monkeypatch: pytest.MonkeyPatch,
             holds: str) -> tuple[Any, Any]:
    """Two requests at the same time: ``then`` is sent once ``first`` is inside ``holds``, a step it takes with the
    engagement's lock held, which is made slow."""

    real = getattr(document_record, holds)
    entered = threading.Event()

    if holds == "_accept":
        def slow(*args: Any, **kwargs: Any) -> Any:
            entered.set()
            time.sleep(0.5)
            return real(*args, **kwargs)
    else:
        async def slow(*args: Any, **kwargs: Any) -> Any:
            entered.set()
            await asyncio.sleep(0.5)
            return await real(*args, **kwargs)
    monkeypatch.setattr(document_record, holds, slow)

    async def run() -> tuple[Any, Any]:
        one = asyncio.create_task(_call(first[0], first[1], "a_member", first[2]))
        while not entered.is_set():
            assert not one.done(), f"the first request ended before {holds}: {one.result().text}"
            await asyncio.sleep(0.01)
        monkeypatch.setattr(document_record, holds, real)
        two = await _call(then[0], then[1], "a_member", then[2])
        return await one, two

    return asyncio.run(run())


def refused(response: Any) -> None:
    assert response.status_code == 409 and response.json()["detail"] == "record_out_of_date", response.text


def test_an_autosave_that_arrives_after_a_colleagues_accept_is_refused(
        store: Any, engagement_id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    typing = opened(engagement_id)
    accepted, saved = together(("POST", url(engagement_id, "/accept"), {"version": typing["version"]}),
                               ("PUT", url(engagement_id), edit(typing)), monkeypatch, "_accept")
    assert accepted.status_code == 200, accepted.text
    refused(saved)
    now = opened(engagement_id)
    assert now["accepted"] and now["record"]["quantity"]["number"] == 100
    assert co2(store, engagement_id) == total_co2(100)


def test_an_edit_made_on_the_record_shown_as_accepted_still_takes_the_accept_back(store: Any,
                                                                                  engagement_id: str) -> None:
    assert accept_from(engagement_id, opened(engagement_id)).status_code == 200
    seen = opened(engagement_id)
    assert seen["accepted"]
    saved = put(engagement_id, edit(seen))
    assert saved.status_code == 200 and saved.json()["accepted"] is None, saved.text
    assert saved.json()["record"]["quantity"]["number"] == 160


def test_after_undo_accept_the_page_that_had_not_seen_the_accept_saves(store: Any, engagement_id: str) -> None:
    typing = opened(engagement_id)
    assert accept_from(engagement_id, typing).status_code == 200
    refused(put(engagement_id, edit(typing)))
    assert undo(engagement_id)["accepted"] is None
    saved = put(engagement_id, edit(typing))
    assert saved.status_code == 200 and saved.json()["record"]["quantity"]["number"] == 160, saved.text


@pytest.mark.parametrize("saved_before", [False, True])
def test_an_accept_from_a_page_that_has_not_seen_a_colleagues_save_approves_nothing(
        store: Any, engagement_id: str, monkeypatch: pytest.MonkeyPatch, saved_before: bool) -> None:
    if saved_before:
        assert put(engagement_id, edit(opened(engagement_id), "150")).status_code == 200
    reading = opened(engagement_id)
    saved, accepted = together(("PUT", url(engagement_id), edit(reading)),
                               ("POST", url(engagement_id, "/accept"), {"version": reading["version"]}),
                               monkeypatch, "_save")
    assert saved.status_code == 200, saved.text
    refused(accepted)
    assert opened(engagement_id)["accepted"] is None
    assert accept_from(engagement_id, opened(engagement_id)).status_code == 200
    assert co2(store, engagement_id) == total_co2(160)


def test_an_accept_after_a_colleague_saved_and_accepted_says_so(store: Any, engagement_id: str) -> None:
    reading = opened(engagement_id)
    assert put(engagement_id, edit(reading)).status_code == 200
    assert accept_from(engagement_id, opened(engagement_id)).status_code == 200
    refused(accept_from(engagement_id, reading))
    assert co2(store, engagement_id) == total_co2(160)


@pytest.mark.parametrize("saved_before", [False, True])
def test_a_double_click_on_accept_accepts_once_and_says_nothing(
        store: Any, engagement_id: str, monkeypatch: pytest.MonkeyPatch, saved_before: bool) -> None:
    if saved_before:  # the person's own autosave, then their own Accept
        saved = put(engagement_id, edit(opened(engagement_id)))
        assert saved.status_code == 200, saved.text
        page = saved.json()
    else:
        page = opened(engagement_id)
    body = {"version": page["version"]}
    one, two = together(("POST", url(engagement_id, "/accept"), body), ("POST", url(engagement_id, "/accept"), body),
                        monkeypatch, "_accept")
    assert (one.status_code, two.status_code) == (200, 200), (one.text, two.text)
    assert one.json()["accepted"] == two.json()["accepted"]
    assert co2(store, engagement_id) == total_co2(160 if saved_before else 100)


def test_one_persons_saves_one_after_another_are_not_refused(store: Any, engagement_id: str) -> None:
    page = opened(engagement_id)
    for number in ("110", "120", "130"):
        saved = put(engagement_id, edit(page, number))
        assert saved.status_code == 200, saved.text
        page = saved.json()
        assert page["version"] == opened(engagement_id)["version"]
    assert accept_from(engagement_id, page).status_code == 200


def test_every_answer_carries_the_version_the_next_read_gives(store: Any, engagement_id: str) -> None:
    """Else the page would see a change after its own save, Accept or Undo, and say so."""

    def same(response: Any) -> dict[str, Any]:
        assert response.status_code == 200, response.text
        assert response.json()["version"] == opened(engagement_id)["version"]
        return response.json()

    page = same(put(engagement_id, edit(opened(engagement_id))))
    page = same(accept_from(engagement_id, page))
    page = same(put(engagement_id, edit(page, "170")))  # takes the Accept back
    page = same(accept_from(engagement_id, page))
    page = same(call("POST", url(engagement_id, "/undo-accept"), "a_member"))
    same(accept_from(engagement_id, page))


def undo_from(engagement_id: str, page: dict[str, Any] | None) -> Any:
    body = None if page is None else {"version": page["version"]}
    return call("POST", url(engagement_id, "/undo-accept"), "a_member", body)


def test_undo_from_a_page_that_has_not_seen_a_newer_accept_takes_nothing_back(store: Any, engagement_id: str) -> None:
    seen = accept_from(engagement_id, opened(engagement_id)).json()
    newer = put(engagement_id, edit(opened(engagement_id)))  # a colleague changes it and accepts again
    assert newer.status_code == 200, newer.text
    assert accept_from(engagement_id, opened(engagement_id)).status_code == 200
    refused(undo_from(engagement_id, seen))
    assert opened(engagement_id)["accepted"] and co2(store, engagement_id) == total_co2(160)
    assert undo_from(engagement_id, opened(engagement_id)).status_code == 200
    assert opened(engagement_id)["accepted"] is None


@pytest.mark.parametrize("sends", [True, False])
def test_undo_right_after_accept_and_from_a_page_that_sends_no_version(store: Any, engagement_id: str,
                                                                        sends: bool) -> None:
    seen = accept_from(engagement_id, opened(engagement_id)).json()
    undone = undo_from(engagement_id, seen if sends else None)
    assert undone.status_code == 200 and undone.json()["accepted"] is None, undone.text
