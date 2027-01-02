"""Flag 373: a record whose fuel only Sustentra's AI read is shown beside its document's other records on that fuel.
Display only: where it is filed, what a move saves and what counts do not change."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import evidence_actions as actions
from backend.app.api import evidence_tree as tree_api
from backend.app.main import app
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_evidence_tree import ENGAGEMENT, wired  # noqa: F401 - the fixture
from backend.tests.services.test_calculation_lines import _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _service

LINE = "s1:stationary:natural-gas:company"
GENERAL = "stationary:general"
OTHER = "supporting:unassigned"


def _add(store: FakeStore, third: str | None, second: str = "natural_gas", accepted: bool = True) -> None:
    records = [_gas(100), _gas(200, "2025-02-01", "2025-02-28", fuel=second),
               _gas(400, "2025-03-01", "2025-03-31", fuel=third or "natural_gas")]
    store.add_document("A", "CT-S1-FUELQTY", records, org_id=str(ORG_A), decision="accepted" if accepted else None)
    place = {i["candidate_id"]: i["record_index"] for result in store.results["A"] for i in result["items"]}
    for review in store.reviews["A"]:  # a real decision's snapshot says which record it was made on
        review["candidate_snapshot"]["record_index"] = place[review["candidate_id"]]
    ai = [i for result in store.results["A"] for i in result["items"]
          if i["record_index"] == 3 and i["field_name"] == "fuel_type"]
    for item in ai:
        item["validation_flags"] = ["ai_suggested"]
        if third is None:
            item["normalized_value"] = None
    store.reviews["A"] = [r for r in store.reviews["A"] if r["candidate_id"] != ai[0]["candidate_id"]]


@pytest.fixture
def http(act_as, wired: FakeStore, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN001, ANN201, F811
    """The real tree and move routes over the in-memory stores: the saved document decision is kept between calls."""

    saved: dict[str, dict[str, Any]] = {}

    async def decisions(db, engagement):  # noqa: ANN001, ANN202
        return dict(saved)

    async def locked(db, engagement_id):  # noqa: ANN001, ANN202
        return (await tree_api._visible(db, engagement_id, _Anyone()))

    async def save(db, **values):  # noqa: ANN001, ANN202
        saved[values["item_key"]] = values["payload"]

    async def nothing(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return None

    monkeypatch.setattr(tree_api, "document_decisions", decisions)
    monkeypatch.setattr(tree_api, "stored_document_decisions", decisions)
    monkeypatch.setattr(actions, "_locked", locked)
    monkeypatch.setattr(actions, "_audit", nothing)
    monkeypatch.setattr(actions.workpaper_item_service, "save_item", save)
    app.dependency_overrides[actions.require_open_engagement] = lambda: {}
    wired.documents.clear()  # only document A
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        yield client, wired, saved
    app.dependency_overrides.pop(actions.require_open_engagement, None)


class _Anyone:
    is_provider = True


def _shown(client: TestClient) -> dict[str, int]:
    """Place -> how many of document A's values its row there holds."""

    tree = client.get("/v1/engagements/ENG-1/evidence-tree").json()
    found: dict[str, int] = {}
    for scope in tree["blocks"]["supporting"]["scopes"]:
        for category in scope["categories"]:
            places = [(line["line"]["key"], line["documents"]) for l2 in category["level2s"] for line in l2["lines"]]
            places.append((category["general"]["key"], category["general"]["documents"]))
            for key, rows in places:
                found.update({key: r["values"] // 6 for r in rows if r["document_id"] == "A"})
    found.update({OTHER: r["values"] // 6 for r in tree["blocks"]["supporting"]["unassigned"] if r["document_id"] == "A"})
    return found


def _move(client: TestClient, source: str, target: str) -> None:
    answer = client.post("/v1/engagements/ENG-1/documents/A/placements", json={"from": source, "to": target})
    assert answer.status_code == 200, answer.text


def _total(store: FakeStore, saved: dict) -> float:
    result = _service(store).recalculate(ENGAGEMENT, lambda record: True, saved)
    return round((result["categories"]["stationary_combustion"] or {"total_co2e": 0})["total_co2e"], 4)


def test_an_ai_suggested_fuel_like_the_others_is_shown_on_their_line(http) -> None:  # noqa: ANN001
    client, store, saved = http
    _add(store, "natural_gas")
    assert _shown(client) == {LINE: 3}


@pytest.mark.parametrize("third", ["diesel", "unknown_fuel", None])
def test_another_or_no_fuel_stays_unassigned(http, third: str | None) -> None:  # noqa: ANN001
    client, store, _ = http
    _add(store, third)
    assert _shown(client) == {LINE: 2, GENERAL: 1}


def test_a_document_of_two_fuels_is_left_as_it_was(http) -> None:  # noqa: ANN001
    client, store, _ = http
    _add(store, "natural_gas", second="diesel")
    assert _shown(client).get(GENERAL) == 1


def test_a_persons_move_is_shown_where_they_put_it_and_no_figure_is_lost(http) -> None:  # noqa: ANN001
    client, store, saved = http
    _add(store, "natural_gas")
    counted = _total(store, saved)
    assert counted > 0
    _move(client, LINE, OTHER)  # the row a person sees
    assert saved["A"]["placements"] == [{"from": LINE, "to": OTHER}]  # saved as it was before
    assert _shown(client) == {OTHER: 3}
    _move(client, OTHER, LINE)
    assert _shown(client) == {LINE: 3} and _total(store, saved) == counted


def test_a_move_out_of_unassigned_keeps_its_counted_figure_when_moved_again(http) -> None:  # noqa: ANN001
    """A person had put the record on the line before this: moving the document on again keeps that saved step."""

    client, store, saved = http
    _add(store, "natural_gas")
    saved["A"] = {"documentId": "A", "placements": [{"from": GENERAL, "to": LINE}],
                  "placedOn": {LINE: {"by": "Ana Reyes", "at": "2026-12-02T10:00:00+00:00"}}}
    before = _total(store, saved)
    assert before > _total(store, {})  # their move is what counts the third record (B-11)
    _move(client, LINE, OTHER)
    _move(client, OTHER, LINE)
    assert _shown(client) == {LINE: 3} and _total(store, saved) == before


def test_a_record_a_person_put_in_unassigned_stays_there(http) -> None:  # noqa: ANN001
    client, store, _ = http
    _add(store, "natural_gas")
    _move(client, LINE, GENERAL)
    assert _shown(client) == {GENERAL: 3}
