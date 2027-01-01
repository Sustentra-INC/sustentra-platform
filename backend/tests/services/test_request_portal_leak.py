"""The client portal's answers hold none of the team's own facts about a request: the conclusion, its result and
reason, the reminder and who it is assigned to. The portal builds each answer field by field; this fails if one of
them is ever copied over. No database: the reads the portal makes are replaced."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.services import client_portal_service as portal
from backend.app.services import request_conclusion as rc
from backend.app.services import request_list_service as lists
from backend.app.services import request_reply_service as replies
from backend.app.services import request_service as rs
from backend.app.services import workpaper_item_service

AT = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)
TEAM = rs.Actor(user_id="SECRET-USER-ID", name="SECRET-CLOSER", login="secret-closer@acme.test")
SENDER = rs.Actor(user_id="u-1", name="Ann Lee", login="ann@acme.test")
REQUEST_KEYS = {"id", "requestNumber", "title", "text", "type", "status", "createdAt", "sentAt", "lastActivityAt",
                "replyCount", "fileCount"}
BANNED = ("SECRET", "secret-closer", "conclusion", "result", "reason", "reminder", "assignee", "followup",
          "misstatement", "outcome", "material", "corrected")


def _asks() -> list[dict[str, Any]]:
    """A closed request with a conclusion, an open one with a reminder, and a reopened one (old conclusion kept)."""

    def sent(ask_id: str) -> dict[str, Any]:
        body = {"type": "clarify", "whatIsNeeded": "Please explain", "assignees": ["SECRET-ASSIGNEE"],
                "source": {"origin": "requests_tab", "itemLabel": "Gap"}}
        ask = rs.send({ask_id: rs.new_ask(ask_id, body, SENDER, AT)}, 1, None, SENDER, AT)[ask_id]
        return {**ask, "reminder": lists.reminder(7, TEAM, AT)}

    def closed(ask_id: str) -> dict[str, Any]:
        return rc.conclude(sent(ask_id), outcome="misstatement", corrected=False, material=True,
                           reason="SECRET-REASON", drafted_by_ai=True, actor=TEAM, at=AT)

    return [closed("ASK-1"), sent("ASK-2"), rs.reopen(closed("ASK-3"), SENDER, AT + timedelta(days=1))]


def _check(answer: Any) -> None:
    text = json.dumps(answer, default=str)
    for word in BANNED:
        assert word.lower() not in text.lower(), f"the client can read {word!r}"


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    found = {a["id"]: a for a in _asks()}

    async def list_items(*_args: Any, **_kw: Any) -> list[dict[str, Any]]:
        return [{"item_key": k, "payload": a} for k, a in found.items()]

    async def activity(*_args: Any, **_kw: Any) -> dict[str, rs.Activity]:
        return {}

    async def thread(_db: Any, _engagement: Any, ask_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return found[ask_id], []

    async def recorded_from(*_args: Any) -> frozenset[str]:
        return frozenset()

    async def visible_counts(*_args: Any) -> dict[str, tuple[int, int]]:
        return {}

    monkeypatch.setattr(portal, "recorded_from", recorded_from)
    monkeypatch.setattr(portal, "visible_counts", visible_counts)
    monkeypatch.setattr(workpaper_item_service, "list_items", list_items)
    monkeypatch.setattr(replies, "activity", activity)
    monkeypatch.setattr(replies, "thread", thread)
    return found


def _client() -> Any:
    return SimpleNamespace(id=uuid.uuid4(), email="client@client.test")


def test_the_clients_request_list_holds_none_of_it(stored: dict[str, dict[str, Any]]) -> None:
    groups = asyncio.run(portal.requests_of(None, {"id": uuid.uuid4(), "settings": {}}, _client()))  # type: ignore[arg-type]
    asks = [r for g in groups for r in g["requests"]]
    assert len(asks) == 3 and all(set(r) == REQUEST_KEYS for r in asks)
    _check(groups)


def test_the_clients_thread_holds_none_of_it(stored: dict[str, dict[str, Any]]) -> None:
    user = _client()
    for ask_id in stored:
        answer = asyncio.run(portal.thread_of(None, {"id": uuid.uuid4()}, ask_id, user))  # type: ignore[arg-type]
        assert set(answer) == {"request", "replies"} and set(answer["request"]) == REQUEST_KEYS
        _check(answer)
