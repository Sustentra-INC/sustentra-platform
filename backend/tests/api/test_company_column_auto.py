"""The company's workbook is read by itself for the Company row (``api/company_column_auto.py``): once, by the rules only,
after the response, never over what a reviewer decided or an earlier read found. Fictional workbook."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import company_column as company_api
from backend.app.api import company_column_auto as auto
from backend.app.api import methodology_review
from backend.app.main import app
from backend.app.services import evidence_cache
from backend.app.services.company_column import column
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_calculation_line_review import Rows, rows  # noqa: F401 - the fixture
from backend.tests.api.test_company_column_api import BASE, WITH_FACILITIES, company  # noqa: F401 - the fixture
from backend.tests.api.test_recalculation import wired  # noqa: F401 - the fixture
from backend.tests.services.test_calculation_lines import GAS_KC, GAS_STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

RECALCULATION = "/v1/engagements/ENG-1/recalculation"


class Background:
    """The background reader: jobs wait until ``run``, as they do behind a response."""

    def __init__(self) -> None:
        self.jobs: list[Callable[[Any], Any]] = []

    def run(self) -> None:
        jobs = list(self.jobs)
        self.jobs.clear()
        for job in jobs:
            asyncio.run(job(None))


@pytest.fixture
def background(monkeypatch: pytest.MonkeyPatch, company: Rows) -> Background:  # noqa: F811
    later = Background()
    state: dict[str, Any] = {"engagement": {**WITH_FACILITIES, "org_id": ORG_A}, "enabled": True}

    @asynccontextmanager
    async def transaction(sessions: Any, org_id: Any) -> AsyncIterator[None]:
        yield None

    async def context(sessions: Any, caller: Any, engagement_id: str) -> tuple[Any, Any]:
        return state["engagement"], state["enabled"]

    class NoPaidCall:
        def fill(self, *args: Any, **kw: Any) -> None:
            raise AssertionError("the automatic read never asks Sustentra's AI")

    monkeypatch.setattr(methodology_review, "_start_background", later.jobs.append)
    monkeypatch.setattr(methodology_review, "_short_transaction", transaction)
    monkeypatch.setattr(methodology_review, "_auto_read_context", context)
    monkeypatch.setattr(company_api, "current_ai", NoPaidCall)
    monkeypatch.setattr(auto, "write_audit_event", company.audit_event)
    monkeypatch.setattr(company_api.documents_api, "latest_pipeline_runs",
                        lambda engagement_id: {"WB-1": {"canonical_type_id": "CT-GHG-WORKBOOK"}})
    monkeypatch.setattr(auto, "_next", {})
    monkeypatch.setattr(auto, "_running", set())
    later.state = state  # type: ignore[attr-defined]
    return later


def something_changed() -> None:
    """In the app any change moves the kept result's stamp; the fakes have none, so it is dropped here."""

    evidence_cache.RECALCULATION.clear()


def shown(client: TestClient) -> dict[str, dict[str, Any]]:
    trace = client.get(f"{RECALCULATION}/lines/{GAS_KC}/trace").json()["trace"]
    return {v["id"]: v for v in trace["company_values"]}


def test_the_workbook_is_read_after_the_response_and_only_once(act_as, company: Rows, background: Background) -> None:  # noqa: ANN001, F811
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        first = client.get(RECALCULATION).json()
        assert company.events == [] and len(background.jobs) == 1  # answered before anything was read
        background.run()
        assert shown(client)["activity.total"]["status"] == "suggested"
        written = copy.deepcopy(company.events)
        assert {e["target_id"] for e in written} == {"located"} and GAS_KC in {e["line_key"] for e in written}
        assert all(e["record"]["ai"] == "off" for e in written)
        for _ in range(3):
            something_changed()
            again = client.get(RECALCULATION).json()
            background.run()
        assert company.events == written
        for before, after in zip(first["calculation_lines"], again["calculation_lines"], strict=True):
            assert after["results"] == before["results"] and after["reported_total_co2e_t"] == before["reported_total_co2e_t"]
    events = [a for a in company.audit if a["event_type"] == "company_workbook_located"]
    assert len(events) == 1 and events[0]["metadata"]["automatic"] is True and events[0]["actor_user_id"] is None
    assert "1000" not in repr(events[0]["metadata"])


def test_a_value_a_reviewer_typed_or_accepted_is_never_touched(act_as, company: Rows, background: Background,  # noqa: ANN001, F811
                                                               wired: FakeStore) -> None:  # noqa: F811
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        client.get(RECALCULATION)
        background.run()
        assert client.post(f"{BASE}/values/activity.total", json={"line_key": GAS_KC, "action": "edit", "value": 990,
                                                                  "unit": "MMBtu"}).status_code == 200
        assert client.post(f"{BASE}/values/total", json={"line_key": GAS_KC, "action": "accept"}).status_code == 200
        kept = copy.deepcopy(company.events)
        wired.add_document("G2", "CT-S1-FUELQTY", [_gas(5, plant="St Louis Plant")], org_id=str(ORG_A))  # a new line
        something_changed()
        client.get(RECALCULATION)
        background.run()
        assert company.events[:len(kept)] == kept
        assert [e["line_key"] for e in company.events[len(kept):]] == [GAS_STL]
        values = shown(client)
        assert (values["activity.total"]["status"], values["activity.total"]["value"]) == ("edited", 990)
        assert values["total"]["status"] == "accepted"


def test_what_a_read_with_the_ai_found_is_not_replaced_by_the_rules(act_as, company: Rows, background: Background) -> None:  # noqa: ANN001, F811
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        client.get(RECALCULATION)
        background.run()
        for event in company.events:
            event["record"]["ai"] = "used"
            event["record"]["found"].pop("activity.total", None)
        before = copy.deepcopy(company.events)
        something_changed()
        client.get(RECALCULATION)
        background.run()
        assert company.events == before


@pytest.mark.parametrize("case", ["none", "two", "set_aside", "switched_off", "archived", "locked", "support"])
def test_when_nothing_is_read(act_as, company: Rows, background: Background, monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001, F811
                              case: str) -> None:
    act_as("provider_admin" if case == "support" else "org_member", None if case == "support" else ORG_A)
    state = background.state  # type: ignore[attr-defined]
    runs = {"none": {"LOG": {"canonical_type_id": "CT-S1-REFRIG-LOG"}},
            "two": {k: {"canonical_type_id": "CT-GHG-WORKBOOK"} for k in ("WB-1", "WB-2")}}.get(case)
    if runs is not None:
        monkeypatch.setattr(company_api.documents_api, "latest_pipeline_runs", lambda engagement_id: runs)
    if case == "set_aside":
        monkeypatch.setattr(company_api.documents_api, "set_aside_states", lambda decisions: {"WB-1": "withdrawn"})
    if case == "switched_off":
        state["enabled"] = False
    if case == "archived":
        state["engagement"] = None  # archived between the answer and the read
    if case == "locked":
        state["engagement"] = {**state["engagement"], "settings": {
            **state["engagement"]["settings"], "enabledCategories": ["mobile"]}}
    with TestClient(app) as client:
        assert client.get(RECALCULATION).status_code == 200
        background.run()
    assert company.events == [] and company.audit == []


def test_a_workbook_that_cannot_be_read_breaks_nothing(act_as, company: Rows, background: Background,  # noqa: ANN001, F811
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    act_as("org_member", ORG_A)

    def broken(*args: Any) -> None:
        raise ValueError("not a workbook")

    parse = auto.locator.parse_workbook
    monkeypatch.setattr(auto.locator, "parse_workbook", broken)
    with TestClient(app) as client:
        assert client.get(RECALCULATION).status_code == 200
        background.run()
        assert company.events == [] and auto._running == set()
        monkeypatch.setattr(auto.locator, "parse_workbook", parse)
        something_changed()
        client.get(RECALCULATION)
        background.run()
        assert company.events  # tried again


def test_which_workbook() -> None:
    assert auto.choose(None, ["A"], [], False) == "A" and auto.choose(None, ["A", "B"], [], False) is None
    assert auto.choose("B", ["A", "B"], [], True) == "B"  # of several, the one last read
    assert auto.choose("HAND", ["A"], [], True) == "HAND"  # a reviewer read another spreadsheet: theirs stands
    assert auto.choose("OLD", ["NEW"], ["OLD"], True) == "NEW"  # a replaced workbook gives way to the new one
    assert auto.choose("GONE", ["A"], [], False) == "A"


def test_a_workbook_read_by_older_rules_is_read_again_and_keeps_what_the_ai_found(act_as, company: Rows,  # noqa: ANN001, F811
                                                                                 background: Background) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        client.get(RECALCULATION)
        background.run()
        line = next(e for e in company.events if e["line_key"] == GAS_KC)
        line["record"].pop("reader")
        line["record"]["found"]["share"] = {"origin": "ai", "value": 1.0, "unit": "fraction", "source": {}}
        something_changed()
        client.get(RECALCULATION)
        background.run()
        now = [e for e in company.events if e["line_key"] == GAS_KC][-1]
        assert now["seq"] == 2 and now["record"]["reader"] == column.READER and now["record"]["found"]["share"]["origin"] == "ai"
        something_changed()
        client.get(RECALCULATION)
        background.run()
        assert len([e for e in company.events if e["line_key"] == GAS_KC]) == 2


@pytest.mark.parametrize("damage", [lambda whole: whole[: len(whole) // 2], lambda whole: b"not a workbook at all"])
def test_a_workbook_that_no_longer_opens_keeps_what_was_read(act_as, company: Rows, background: Background,  # noqa: ANN001, F811
                                                             tmp_path: Path, damage: Callable[[bytes], bytes]) -> None:
    """Review of e070ef95, 2, with a really damaged file: the parser answers "failed", it does not raise."""

    path = tmp_path / "company.xlsx"
    whole = path.read_bytes()
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        path.write_bytes(damage(whole))
        client.get(RECALCULATION)
        background.run()
        assert company.events == [] and company.audit == []
        assert shown(client)["activity.total"]["status"] == "not_searched"  # never "not found": nothing was read
        refused = client.post(f"{BASE}/locate", json={"document_id": "WB-1"})
        assert refused.status_code == 422 and refused.json()["detail"] == "The workbook could not be read."
        assert company.events == []

        path.write_bytes(whole)
        something_changed()
        client.get(RECALCULATION)
        background.run()
        assert shown(client)["activity.total"]["status"] == "suggested"  # it was tried again
        for event in company.events:  # as older rules read it: due another read
            event["record"].pop("reader")
        before = copy.deepcopy(company.events)
        path.write_bytes(damage(whole))
        something_changed()
        client.get(RECALCULATION)
        background.run()
        assert company.events == before and background.jobs == [] and auto._running == set()  # and it asks for no other run
        assert client.post(f"{BASE}/locate", json={"document_id": "WB-1"}).status_code == 422
        assert company.events == before and shown(client)["activity.total"]["suggestion"]["value"] == 1000


def test_a_total_the_new_read_gives_elsewhere_can_be_accepted_again(act_as, company: Rows,  # noqa: ANN001, F811
                                                                    background: Background) -> None:
    """A total that stopped counting shows as a suggestion, so Accept takes it: the old decision does not refuse it."""

    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        client.get(RECALCULATION)
        background.run()
        body = {"line_key": GAS_KC, "action": "accept"}
        assert client.post(f"{BASE}/values/activity.total", json=body).status_code == 200
        decided = next(e for e in company.events if e["target_id"] == "activity.total")
        for part in ("decision", "suggestion"):  # as it was taken: another cell, another figure
            decided["record"][part].update({"value": 505.0})
        decided["record"]["decision"]["cell"] = "Z99"
        decided["record"]["suggestion"]["source"]["cell"] = "Z99"
        read = next(e for e in company.events if e["target_id"] == "located" and e["line_key"] == GAS_KC)
        read["record"]["refused"] = [f"{decided['record']['suggestion']['source']['sheet']}!99"]  # a vehicles' row
        assert shown(client)["activity.total"]["status"] == "suggested"
        again = client.post(f"{BASE}/values/activity.total", json=body)
        assert again.status_code == 200, again.text
        assert shown(client)["activity.total"]["status"] == "accepted"


def test_a_workbook_moved_to_summary_documents_is_read(act_as, company: Rows, background: Background,  # noqa: ANN001, F811
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Its type stays a fuel record: the move is what says it is the company's workbook."""

    from backend.app.api import evidence_tree

    async def decisions(db: Any, engagement: Any) -> dict[str, dict[str, Any]]:
        return {"WB-1": {"placements": [{"from": "supporting:unassigned", "to": "block:summary"}]}}

    act_as("org_member", ORG_A)
    monkeypatch.setattr(company_api.documents_api, "latest_pipeline_runs",
                        lambda engagement_id: {"WB-1": {"canonical_type_id": "CT-S1-FUELQTY"}})
    monkeypatch.setattr(evidence_tree, "document_decisions", decisions)
    monkeypatch.setattr(company_api, "_reads_as_workbook", lambda document_id, user: True)
    with TestClient(app) as client:
        client.get(RECALCULATION)
        background.run()
    assert {e["target_id"] for e in company.events} == {"located"}
