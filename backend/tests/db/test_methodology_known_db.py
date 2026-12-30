"""Methodology review values made from what the engagement already knows (``services/methodology_known``), through the
real app and Postgres RLS: Setup's period and data scope, and the categories that have supporting documents.
No AI call is made. Where the documents are placed is a fake ``Loaded`` (the tree is tested elsewhere).

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.api import evidence_tree as tree_api
from backend.app.services import methodology_known as known
from backend.tests.db.test_engagements import call, create, pytestmark, seeded  # noqa: F401
from backend.tests.db.test_methodology_review import BASE, act, record, review

SETUP = {"dataScope": "Scope 1 & 2",
         "facilities": [{"facilityId": "f1", "name": "Kansas City Plant", "address": "100 Main St, Kansas City, MO"},
                        {"facilityId": "f2", "name": "Omaha DC", "address": "9 Dock Rd, Omaha, NE"},
                        {"facilityId": "f3", "name": "Head office"}]}

PLACED: dict[str, Any] = {"targets": []}


def doc(document_id: str, file_name: str, *targets: str) -> Any:
    return SimpleNamespace(document_id=document_id, document=SimpleNamespace(get=lambda k, d=None: file_name if k == "file_name" else d),
                           slots=[SimpleNamespace(target=t) for t in targets],
                           canonical_type_id=None, records=[])


@pytest.fixture(autouse=True)
def fake_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    PLACED["docs"] = []

    async def loaded_for(db: Any, engagement: Any, user: Any, service: Any, stamp: Any) -> Any:
        return SimpleNamespace(docs=PLACED["docs"]), {}

    async def stamp(db: Any, engagement: Any, fresh: bool = False) -> None:
        return None

    monkeypatch.setattr(tree_api, "loaded_for", loaded_for)
    monkeypatch.setattr(tree_api.EvidenceTreeService, "cache_stamp", lambda self, db, engagement, fresh=False: stamp(db, engagement))


def make() -> str:
    eid = create(settings=SETUP, reporting_period_start="2025-01-01", reporting_period_end="2025-12-31")["id"]
    review(eid)  # opening the page makes the suggestions
    return eid


def test_setup_fills_period_and_scopes_as_pending_suggestions_with_their_origin() -> None:
    eid = make()
    period = record(eid, "reporting_period")
    assert period["suggestion"]["origin"] == "setup" and period["suggestion"]["value"]["start"] == "2025-01-01"
    assert period["suggestion"]["value"]["end"] == "2025-12-31" and period["decision"] is None
    assert period["suggestion"]["from"].startswith("Engagement setup") and "explanation" not in period
    scopes = record(eid, "scopes:covered")["suggestion"]["value"]
    assert [s["option"] for s in scopes] == ["Scope 1", "Scope 2 location-based", "Scope 2 market-based"]
    assert record(eid, "boundary:entities")["suggestion"] is None  # PRO-121: Setup's facilities suggest nothing


def test_categories_with_a_document_are_included_citing_the_documents() -> None:
    eid = make()
    PLACED["docs"] = [doc("d1", "Boiler log.pdf", "s1:stationary:natural-gas:fac-f1"), doc("d2", "Gas bill.pdf", "stationary:general"),
                      doc("d3", "Fleet fuel.xlsx", "s1:mobile:diesel:vehicle-1"),
                      doc("d4", "Electric bill.pdf", "s2:purchased_energy:electricity:fac-f1"),
                      doc("d5", "Notes.pdf", "supporting_unassigned")]
    stationary = record(eid, "category:scope1:stationary")["suggestion"]
    assert stationary["value"] == "Yes" and stationary["origin"] == "evidence" and stationary["from"] == "Supporting documents"
    assert [d["file_name"] for d in stationary["documents"]] == ["Boiler log.pdf", "Gas bill.pdf"] and stationary["documents_total"] == 2
    assert record(eid, "category:scope1:mobile")["suggestion"]["value"] == "Yes"
    assert record(eid, "category:location:electricity")["suggestion"]["documents"][0]["file_name"] == "Electric bill.pdf"
    assert record(eid, "category:market:electricity")["suggestion"]["origin"] == "evidence"
    assert record(eid, "category:scope1:fugitive")["suggestion"] is None
    assert record(eid, "category:location:steam")["suggestion"] is None


def test_an_accepted_value_is_never_overwritten_and_a_pending_one_follows_setup_and_the_documents() -> None:
    eid = make()
    PLACED["docs"] = [doc("d1", "Boiler log.pdf", "s1:stationary:natural-gas:fac-f1")]
    review(eid)
    assert act(eid, "reporting_period", "accept").status_code == 200
    assert act(eid, "category:scope1:stationary", "reject", {"reason": "Not ours"}).status_code == 200
    changed = call("PATCH", f"{BASE}/{eid}", "a_member",
                   {"reporting_period_start": "2024-07-01", "reporting_period_end": "2025-06-30",
                    "settings": {**SETUP, "facilities": SETUP["facilities"][:1]}})
    assert changed.status_code == 200, changed.text
    period = record(eid, "reporting_period")
    assert period["decision"]["status"] == "accepted" and period["decision"]["value"]["start"] == "2025-01-01"
    assert period["suggestion"]["value"]["start"] == "2025-01-01"  # the accepted value stands; nothing is silently changed
    assert record(eid, "category:scope1:stationary")["decision"]["status"] == "rejected"  # a rejection is not undone
    PLACED["docs"] = []
    assert record(eid, "category:scope1:stationary")["suggestion"] is not None  # rejected: left alone


def test_a_pending_category_suggestion_goes_when_its_documents_go_and_an_ai_suggestion_is_kept() -> None:
    eid = make()
    PLACED["docs"] = [doc("d1", "Boiler log.pdf", "s1:stationary:natural-gas:fac-f1"), doc("d2", "Fleet.pdf", "s1:mobile:diesel:v1")]
    assert record(eid, "category:scope1:stationary")["suggestion"] is not None
    ai = {"value": "No", "quote": "We do not report mobile combustion.", "document_id": "x", "file_name": "report.pdf",
          "source_reference": None, "origin": "ai", "model": "m", "request_id": "r", "suggested_at": "2026-12-01T10:00:00.000Z"}
    from backend.tests.db.test_methodology_boxes_db import seed

    seed(eid, "category:scope1:mobile", {"suggestion": ai})
    PLACED["docs"] = []
    assert record(eid, "category:scope1:stationary")["suggestion"] is None
    mobile = record(eid, "category:scope1:mobile")["suggestion"]
    assert mobile["origin"] == "ai" and mobile["value"] == "No"


def test_yes_from_documents_wins_over_a_pending_ai_not_detected_but_not_over_a_decision() -> None:
    from backend.tests.db.test_methodology_boxes_db import decided, seed

    eid = make()
    ai = {"value": "Not detected", "quote": "q", "document_id": "x", "file_name": "r.pdf", "source_reference": None,
          "origin": "ai", "model": "m", "request_id": "r", "suggested_at": "2026-12-01T10:00:00.000Z"}
    seed(eid, "category:scope1:stationary", {"suggestion": ai})
    seed(eid, "category:scope1:mobile", {"suggestion": ai, **decided("No")})
    PLACED["docs"] = [doc("d1", "Boiler log.pdf", "s1:stationary:natural-gas:fac-f1"), doc("d2", "Fleet.pdf", "s1:mobile:diesel:v1")]
    assert record(eid, "category:scope1:stationary")["suggestion"]["origin"] == "evidence"
    mobile = record(eid, "category:scope1:mobile")
    assert mobile["suggestion"]["origin"] == "ai" and mobile["decision"]["value"] == "No"


def test_a_refresh_that_fails_still_returns_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(known, "refresh", boom)
    eid = create(settings=SETUP, reporting_period_start="2025-01-01", reporting_period_end="2025-12-31")["id"]
    response = review(eid)
    assert response.status_code == 200 and len(response.json()["fields"]) > 0
    assert record(eid, "reporting_period")["suggestion"] is None


def test_accepting_a_known_value_is_an_ordinary_accept() -> None:
    eid = make()
    assert act(eid, "scopes:covered", "accept").status_code == 200
    assert record(eid, "scopes:covered")["decision"]["status"] == "accepted"
    assert review(eid, "a_member").status_code == 200 and BASE


def test_nothing_is_suggested_for_what_setup_leaves_empty() -> None:
    eid = create(settings={}, reporting_period_start=None, reporting_period_end=None)["id"]
    for field in ("reporting_period", "scopes:covered", "boundary:entities", "category:scope1:stationary"):
        assert record(eid, field)["suggestion"] is None


# --- pure rules ------------------------------------------------------------------------------------------------------

def test_data_scope_words_and_empty_facilities() -> None:
    eng = {"settings": {"dataScope": "Scope 1 & 2"}, "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31"}
    assert len(known.from_setup(eng)["scopes:covered"]["value"]) == 3
    assert "boundary:entities" not in known.from_setup(eng)
    assert known.from_setup({"settings": {"dataScope": "Scope 1"}})["scopes:covered"]["value"] == [{"option": "Scope 1", "wording": ""}]
    assert known.from_setup({"settings": {"dataScope": "Scope 3"}}) == {}


def test_a_locked_category_does_not_count() -> None:
    loaded = SimpleNamespace(docs=[doc("d1", "a.pdf", "s1:stationary:gas:fac-1")])
    assert known.placed_categories(loaded, {"enabledCategories": ["mobile"]}) == {}
    assert "category:scope1:stationary" in known.placed_categories(loaded, {})


def test_bills_suggest_no_market_based_category_while_scopes_covered_leaves_that_method_out() -> None:
    eid = make()
    PLACED["docs"] = [doc("d4", "Electric bill.pdf", "s2:purchased_energy:electricity:fac-f1")]
    review(eid)  # Setup's scope names both methods: both boxes are suggested
    assert record(eid, "category:market:electricity")["suggestion"]["origin"] == "evidence"
    location_only = [{"option": "Scope 1", "wording": ""}, {"option": "Scope 2 location-based", "wording": ""}]
    assert act(eid, "scopes:covered", "edit", {"value": location_only}).status_code == 200
    assert act(eid, "scopes:covered", "accept").status_code == 200
    page = review(eid).json()
    assert record(eid, "category:market:electricity")["suggestion"] is None  # taken back, and the box is not shown
    assert record(eid, "category:location:electricity")["suggestion"]["value"] == "Yes"
    assert next(b for b in page["boxes"] if b["box"] == "scope2_market")["shown"] is False
    assert act(eid, "scopes:covered", "revert").status_code == 200
    assert act(eid, "scopes:covered", "revert").status_code == 200  # back to Setup's both
    review(eid)
    assert record(eid, "category:market:electricity")["suggestion"]["origin"] == "evidence"

