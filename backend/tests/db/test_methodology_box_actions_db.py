"""PR 2 of 4, actions on a whole Methodology box (PRO-37 Accept box, PRO-35 box history, PRO-33 note on a box, PRO-31
client request on a box), through the real app and Postgres RLS. No AI call is made anywhere in this file.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import io
import json
import os
from typing import Any

import asyncpg
import pytest
from sqlalchemy.exc import DBAPIError

from backend.app.services import consolidation_basis, ef_source, methodology_gwp
from backend.tests.methodology_gate_support import ef_accepted
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    _admin,
    _call,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.db.test_methodology_boxes_db import decided, pick, seed
from backend.tests.db.test_methodology_review import SUGGESTION, act, add_row, no_known_values, record, review, suggest  # noqa: F401 - no_known_values is an autouse fixture
from backend.tests.services.test_engagement_recalculation_service import _engagement as _plain_engagement
from backend.tests.services.test_engagement_recalculation_service import _own
from backend.tests.services.test_engagement_recalculation_service import _service as _plain_service
from backend.tests.services.test_methodology_gwp import _fridge_store
from backend.tests.services.test_recalculation_lines import GAS_KC, _by_key, _engagement, _gas_store, _service

STATIONARY, MOBILE, PROCESS, FUGITIVE = (f"category:scope1:{k}" for k in ("stationary", "mobile", "process", "fugitive"))


def accept_box(eid: str, box: str, token: str = "a_member") -> Any:
    return call("POST", f"{BASE}/{eid}/methodology-review/boxes/{box}/accept", token)


def history(eid: str, box: str, token: str = "a_member", query: str = "") -> Any:
    return call("GET", f"{BASE}/{eid}/methodology-review/boxes/{box}/history{query}", token)


def box_events() -> list[dict[str, Any]]:
    rows = asyncio.run(_admin("SELECT actor_user_id, metadata::text AS metadata FROM audit_logs "
                              "WHERE event_type = 'methodology_box_accepted' ORDER BY created_at, id"))
    return [{"actor": str(r["actor_user_id"]), **json.loads(r["metadata"])} for r in rows]


def decision_events() -> int:
    return asyncio.run(_admin("SELECT count(*) AS n FROM audit_logs WHERE event_type = 'methodology_decision'"))[0]["n"]


def sug(value: Any) -> dict[str, Any]:
    return {**SUGGESTION, "value": value}


def without_box(history_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in e.items() if k not in ("box", "at")} for e in history_events]


def comparable(rec: dict[str, Any]) -> dict[str, Any]:
    """A stored record without the clock: what must be equal between a box Accept and a field Accept."""

    return {"suggestion": rec["suggestion"], "status": rec["decision"]["status"], "value": rec["decision"]["value"],
            "value_history": rec["value_history"], "history": without_box(rec["history"]),
            "by": rec["decision"]["by"]}


# --- Accept a whole box ---------------------------------------------------------------------------------------------

def test_accepting_a_box_at_once_or_line_by_line_stores_the_same() -> None:
    boxed, single = create()["id"], create(name="Second")["id"]
    for eid in (boxed, single):
        suggest(eid, STATIONARY, sug("Yes"))
        suggest(eid, MOBILE, sug("No"))
        suggest(eid, FUGITIVE, sug("Not detected"))
    done = accept_box(boxed, "scope1")
    assert done.status_code == 200, done.text
    body = done.json()
    for field_id in (STATIONARY, MOBILE, FUGITIVE):
        assert act(single, field_id, "accept").status_code == 200
    assert body["accepted"] == [FUGITIVE, MOBILE, STATIONARY]  # in field id order, the order the rows are locked in
    assert [f["field_id"] for f in body["fields"]] == body["accepted"]
    for field_id in (STATIONARY, MOBILE, FUGITIVE):
        a, b = record(boxed, field_id), record(single, field_id)
        assert comparable(a) == comparable(b)
        assert a["decision"]["status"] == "accepted" and a["decision"]["by"]["login"] == "member@acme.test"
        assert [e["box"] for e in a["history"]] == ["scope1"]  # the field's own history says it came from the box
        assert [e["box"] for e in b["history"]] == ["scope1"]


def test_the_response_and_one_audit_event_name_ids_only() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, {**sug("Yes"), "quote": "A secret quote the audit log must never hold"})
    suggest(eid, MOBILE, sug("No"))
    body = accept_box(eid, "scope1").json()
    assert body["box"] == "scope1" and body["label"] == "Scope 1 emission categories"
    [event] = box_events()
    assert event["box"] == "scope1" and event["count"] == 2 and event["field_ids"] == [MOBILE, STATIONARY]
    assert set(event) == {"actor", "box", "count", "field_ids", "at"}  # no value, quote, reason or label
    assert "secret" not in json.dumps(event) and decision_events() == 0  # one box event instead of one per field


def test_skipped_fields_say_why() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))  # accepted by the box
    suggest(eid, MOBILE, sug("No"))
    assert act(eid, MOBILE, "accept").status_code == 200  # already decided
    suggest(eid, PROCESS, sug("No"))
    assert act(eid, PROCESS, "edit", {"value": "Yes"}).status_code == 200  # edited waits for Accept: the box gives it
    # FUGITIVE has no record at all: nothing to accept
    body = accept_box(eid, "scope1").json()
    assert body["accepted"] == [PROCESS, STATIONARY]
    skipped = {s["field_id"]: s for s in body["skipped"]}
    assert set(skipped) == {MOBILE, FUGITIVE}
    assert skipped[MOBILE]["code"] == "already_decided" and skipped[MOBILE]["reason"] == "'Scope 1 Mobile Combustion' is already accepted."
    assert skipped[FUGITIVE]["code"] == "nothing_to_accept" and skipped[FUGITIVE]["label"] == "Scope 1 Fugitive Emissions"
    # the box re-accepted the edited value: accepted, the value kept, the "edited" marker stays
    decision = record(eid, PROCESS)["decision"]
    assert decision["status"] == "accepted" and decision["value"] == "Yes" and decision["edited"] is True
    # no row is made for a field with nothing on it
    assert asyncio.run(_admin("SELECT count(*) AS n FROM workpaper_items WHERE item_key = $1", FUGITIVE))[0]["n"] == 0


def test_hidden_fields_and_a_hidden_box_are_not_accepted() -> None:
    eid = create()["id"]
    suggest(eid, "boundary:acquisitions", sug("Acquired a plant in March"))  # an optional field with a value shows
    suggest(eid, "boundary:leased_space", sug("Leases are excluded"))
    assert act(eid, "boundary:leased_space", "revert").status_code == 409  # pending: nothing to revert (it stays shown)
    suggest(eid, "category:scope1:stationary", sug("Yes"))
    seed(eid, "scopes:covered", decided([pick("Scope 2 market-based")]))  # Scope 1 is not covered: its box is hidden
    refused = accept_box(eid, "scope1")
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert (detail["code"], detail["box"], detail["message"]) == (
        "box_hidden", "scope1", "Nothing in 'Scope 1 emission categories' is waiting to be accepted.")
    assert {x["code"] for x in detail["skipped"]} == {"not_shown"} and len(detail["skipped"]) == 4  # the same entries as a 200
    assert record(eid, STATIONARY)["decision"] is None
    body = accept_box(eid, "boundary").json()
    assert "boundary:acquisitions" in body["accepted"] and "boundary:leased_space" in body["accepted"]
    reasons = {s["field_id"]: s["code"] for s in body["skipped"]}
    assert reasons["scopes:covered"] == "already_decided" and reasons["reporting_period"] == "nothing_to_accept"
    # an optional field with no value is not on the page: skipped as not shown
    assert accept_box(create(name="Third")["id"], "base_year").status_code == 409
    eid2 = create(name="Fourth")["id"]
    suggest(eid2, "base_year:year", sug(2020))
    skipped = {s["field_id"]: s["code"] for s in accept_box(eid2, "base_year").json()["skipped"]}
    assert skipped == {"base_year:policy": "nothing_to_accept", "base_year:restatement": "not_shown"}


def test_a_field_that_cannot_be_accepted_is_skipped_and_the_rest_accept() -> None:
    eid = create()["id"]
    suggest(eid, "consolidation_approach", sug("Equity Share"))
    suggest(eid, "reporting_period", sug("not a date range"))  # a suggestion that does not fit the field now
    row = add_row(eid, "entities").json()["field_id"]  # an entity row: not on the page (PRO-4)
    body = accept_box(eid, "boundary").json()
    assert body["accepted"] == ["consolidation_approach"]
    by_code = {s["field_id"]: s["code"] for s in body["skipped"]}
    assert by_code["reporting_period"] == "cannot_accept" and row not in by_code
    assert next(s for s in body["skipped"] if s["field_id"] == "reporting_period")["reason"]  # a sentence, not a code
    assert record(eid, "reporting_period")["decision"] is None and record(eid, "reporting_period")["history"] == []
    assert record(eid, "consolidation_approach")["decision"]["status"] == "accepted"
    # rows are part of their box: a read-in factor source row is accepted with the Emission factors box
    suggest(eid, "factor:scope1:ab12cd34ef56", sug({"database": "EPA GHG Emission Factors Hub", "edition": "2025"}))
    assert accept_box(eid, "factors_scope1").json()["accepted"] == ["factor:scope1:ab12cd34ef56"]


def test_nothing_is_half_saved_when_a_save_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.api import methodology_review as api

    eid = create()["id"]
    for field_id in (STATIONARY, MOBILE, PROCESS):
        suggest(eid, field_id, sug("Yes"))
    real, saves = api._save, []

    async def failing(db: Any, engagement: Any, field_id: str, rec: Any, user: Any) -> Any:
        if len(saves) == 2:
            raise RuntimeError("the database went away")
        saves.append(field_id)
        return await real(db, engagement, field_id, rec, user)

    monkeypatch.setattr(api, "_save", failing)
    with pytest.raises(RuntimeError):
        accept_box(eid, "scope1")
    assert len(saves) == 2  # two were written inside the transaction ...
    monkeypatch.undo()
    for field_id in (STATIONARY, MOBILE, PROCESS):  # ... and none of them is there
        assert record(eid, field_id)["decision"] is None and record(eid, field_id)["history"] == []
    assert box_events() == []
    assert accept_box(eid, "scope1").status_code == 200  # and the box still accepts afterwards


def test_a_record_too_full_to_take_another_event_is_skipped_not_failed() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    seed(eid, MOBILE, {"suggestion": sug("No"), "history": [], "value_history": [], "padding": "x" * (32 * 1024)})
    body = accept_box(eid, "scope1").json()
    assert body["accepted"] == [STATIONARY]
    assert (MOBILE, "history_full") in [(s["field_id"], s["code"]) for s in body["skipped"]]
    assert record(eid, STATIONARY)["decision"]["status"] == "accepted"


def test_two_box_accepts_at_once_make_one_event_per_field() -> None:
    eid = create()["id"]
    for field_id in (STATIONARY, MOBILE, PROCESS, FUGITIVE):
        suggest(eid, field_id, sug("Yes"))

    async def together() -> list[Any]:
        return list(await asyncio.gather(*(
            _call("POST", f"{BASE}/{eid}/methodology-review/boxes/scope1/accept", who)
            for who in ("a_admin", "a_member"))))

    answers = asyncio.run(together())  # no deadlock: both answer
    assert 200 in [a.status_code for a in answers] and all(a.status_code in (200, 409) for a in answers)
    for field_id in (STATIONARY, MOBILE, PROCESS, FUGITIVE):
        rec = record(eid, field_id)
        assert rec["decision"]["status"] == "accepted" and len(rec["history"]) == 1  # decided once, one event


# --- the calculation: the GWP box ------------------------------------------------------------------------------------

def rows_of(eid: str) -> dict[str, dict[str, Any]]:
    out = asyncio.run(_admin("SELECT item_key, payload FROM workpaper_items WHERE engagement_id = $1::uuid AND kind = 'methodology'", eid))
    return {r["item_key"]: (json.loads(r["payload"]) if isinstance(r["payload"], str) else r["payload"]) for r in out}


_HUB = {"database": "EPA GHG Emission Factors Hub", "edition": "2025", "source_id": "epa_ghg_hub_2025"}
# Claire's Q2: a figure needs the factor sources accepted too. These tests move the GWP set or the share, so the sources
# are taken as accepted (Hub 2025, what the engine used before Accept was required).
ACCEPTED_SOURCES = {f"factor:scope{n}:accepted": {"decision": {"status": "accepted", "value": _HUB}} for n in (1, 2)}
ACCEPTED_AR5 = {"gwp": {"decision": {"status": "accepted", "value": {"set": "AR5", "horizon": "100-year"}}}}


def gas_total(records: dict[str, dict[str, Any]]) -> tuple[Any, Any, Any]:
    """Kansas City Plant natural gas, 65,000 MMBtu, through the engine, with the choices read from these records (the
    factor sources accepted). Each figure is None while the GWP set is not accepted (Claire's Q2)."""

    engagement = _engagement(recalculation={})
    engagement["methodology_gwp"] = methodology_gwp.choice_from_records(records)
    engagement["methodology_ef_sources"] = ef_source.choice_from_records({**records, **ACCEPTED_SOURCES})
    engagement[consolidation_basis.ATTACHED] = consolidation_basis.basis_from_records(records)
    gas = _by_key(_service(_gas_store()).recalculate(engagement, _own))[GAS_KC]["results"]["gas_co2e_t"]
    return gas["CO2"], gas["CH4"], gas["N2O"]


def test_box_accept_of_the_gwp_box_moves_the_calculation_exactly_as_accepting_the_field_does() -> None:
    boxed, single = create()["id"], create(name="Second")["id"]
    for eid in (boxed, single):
        suggest(eid, "gwp", sug({"set": "AR4", "horizon": "100-year"}))
    # a suggestion is not a choice, and (Claire's Q2) nothing is worked on the default AR5: no CO2e until Accept
    assert gas_total(rows_of(boxed)) == (None, None, None)
    assert accept_box(boxed, "gwp").json()["accepted"] == ["gwp"]
    assert act(single, "gwp", "accept").status_code == 200
    # once accepted AR4 drives it: CH4 0.065 x 25 = 1.625 t, N2O 0.0065 x 298 = 1.937 t; 3,448.9 + 1.625 + 1.937 = 3,452.462 t
    after_box, after_single = gas_total(rows_of(boxed)), gas_total(rows_of(single))
    assert after_box == after_single == pytest.approx((3448.9, 1.625, 1.937))
    assert sum(after_box) == pytest.approx(3452.462)
    assert comparable(record(boxed, "gwp")) == comparable(record(single, "gwp"))
    assert methodology_gwp.choice_from_records(rows_of(boxed)) == methodology_gwp.choice_from_records(rows_of(single))
    assert methodology_gwp.choice_from_records(rows_of(boxed))["set"] == "AR4"


def test_box_accept_of_the_emission_factor_box_moves_the_scope_2_source_as_the_field_does() -> None:
    boxed, single = create()["id"], create(name="Second")["id"]
    row = "factor:scope2:ab12cd34ef56"
    for eid in (boxed, single):
        suggest(eid, row, sug({"database": "EPA GHG Emission Factors Hub", "edition": "2024"}))
        assert ef_source.choice_from_records(rows_of(eid))["s2"]["source_id"] != "epa_ghg_hub_2024"  # pending: the default
    accept_box(boxed, "factors_scope2")
    act(single, row, "accept")
    chosen = ef_source.choice_from_records(rows_of(boxed))
    assert chosen == ef_source.choice_from_records(rows_of(single)) and chosen["s2"]["source_id"] == "epa_ghg_hub_2024"


# --- permissions ------------------------------------------------------------------------------------------------------

def test_permissions_for_accept_and_history() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    assert accept_box(eid, "scope1", "provider").status_code == 403
    assert accept_box(eid, "scope1", "b_member").status_code == 404
    assert history(eid, "scope1", "b_member").status_code == 404
    assert history(eid, "scope1", "provider").status_code == 200  # support can read
    assert record(eid, STATIONARY)["decision"] is None and box_events() == []
    unknown = accept_box(eid, "scope2")  # the old combined group is not a box
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == {"code": "box_not_found", "message": "That section isn't on the Methodology Review screen."}
    assert history(eid, "nope").status_code == 404 and history(eid, "nope").json()["detail"]["code"] == "box_not_found"
    assert call("PATCH", f"{BASE}/{eid}", body={"status": "archived"}).status_code == 200
    archived = accept_box(eid, "scope1")
    assert archived.status_code == 409 and archived.json()["detail"] == "Engagement is archived."
    assert record(eid, STATIONARY)["decision"] is None
    assert history(eid, "scope1").status_code == 200  # reading an archived engagement is fine


def test_history_query_is_checked() -> None:
    eid = create()["id"]
    assert history(eid, "scope1", query="?limit=0").status_code == 422
    assert history(eid, "scope1", query="?limit=201").status_code == 422
    assert history(eid, "scope1", query="?limit=5").json() == {"box": "scope1", "label": "Scope 1 emission categories", "items": []}


# --- history ----------------------------------------------------------------------------------------------------------

def test_history_merges_the_fields_and_the_box_newest_first_with_who_and_what_changed() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    suggest(eid, PROCESS, sug("Yes"))
    suggest(eid, FUGITIVE, sug("Not detected"))
    assert act(eid, STATIONARY, "edit", {"value": "No"}, "a_admin").status_code == 200
    assert act(eid, MOBILE, "accept", None, "a_member").status_code == 200
    assert accept_box(eid, "scope1", "a_admin").status_code == 200  # process and fugitive
    assert act(eid, STATIONARY, "revert", None, "a_member").status_code == 200
    items = history(eid, "scope1").json()["items"]
    assert [i["scope"] for i in items] == ["field", "box", "field", "field", "field", "box", "field", "field"]
    revert, boxed, via_a, via_b, via_c, mobile_box, mobile, edit = items
    assert (mobile_box["action"], mobile_box["field_ids"]) == ("accept_box", [MOBILE])
    # the box also re-accepted the edited stationary value, so the revert goes back to that edit (the decision before it)
    assert (revert["action"], revert["field_id"], revert["by"]["login"], revert["restored"]) == ("revert", STATIONARY, "member@acme.test", "previous")
    assert (revert["from_text"], revert["to_text"]) == ("No", "No") and revert["label"] == "Scope 1 Stationary Combustion"
    assert revert["text"] == "Reverted 'Scope 1 Stationary Combustion': No → No"
    assert (boxed["action"], boxed["count"], boxed["by"]["login"]) == ("accept_box", 3, "admin@acme.test")
    assert boxed["field_ids"] == [FUGITIVE, PROCESS, STATIONARY] and boxed["text"] == "Accepted 3 items in 'Scope 1 emission categories'"
    assert {via_a["field_id"], via_b["field_id"], via_c["field_id"]} == {PROCESS, FUGITIVE, STATIONARY}
    assert via_a["via_box_accept"] and via_b["via_box_accept"] and via_c["via_box_accept"]
    assert (mobile["action"], mobile["from_text"], mobile["to_text"], mobile["by"]["login"]) == ("accept", "No", "No", "member@acme.test")
    assert (edit["action"], edit["from_text"], edit["to_text"], edit["edited"], edit["by"]["login"]) == ("edit", "Yes", "No", True, "admin@acme.test")
    assert [i["at"] for i in items] == sorted((i["at"] for i in items), reverse=True)
    assert all(i["at"].endswith("Z") and i["box"] in ("scope1",) for i in items)
    assert len(history(eid, "scope1", query="?limit=3").json()["items"]) == 3
    assert history(eid, "gases").json()["items"] == []  # another box has none of it


def test_history_follows_a_row_added_and_removed_and_words_the_values() -> None:
    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "100-year"}))
    row = add_row(eid, "gwp").json()["field_id"]
    assert act(eid, row, "edit", {"value": {"set": "AR6", "horizon": "100-year"}}).status_code == 200
    assert act(eid, "gwp", "reject", {"reason": "Wrong set"}).status_code == 200
    assert call("DELETE", f"{BASE}/{eid}/methodology-review/{row}", "a_member").status_code == 200
    items = history(eid, "gwp").json()["items"]
    assert [(i["action"], i["field_id"]) for i in items] == [("remove_row", row), ("reject", "gwp"), ("edit", row), ("add_row", row)]
    assert items[1]["to_text"] == "rejected" and "(AR5), 100-year" in items[1]["from_text"] and "Wrong set" not in json.dumps(items)
    assert items[2]["to_text"].endswith("100-year") and items[2]["from_text"] == "nothing"
    assert items[3]["text"] == "Added a row: GWP set"


# --- notes on a box ---------------------------------------------------------------------------------------------------

def note(eid: str, key: str, body: str = "A note", token: str = "a_member") -> Any:
    return call("POST", f"{BASE}/{eid}/comments", token, {"target_type": "methodology_section", "target_key": key, "body": body})


def test_boxes_carry_the_note_key_and_request_key_and_notes_on_a_box_are_read_where_notes_are_read() -> None:
    eid = create()["id"]
    boxes = {b["box"]: b for b in review(eid).json()["boxes"]}
    assert all(b["notes_key"] == b["box"] and b["request_key"] == f"box:{b['box']}" for b in boxes.values())
    assert note(eid, "boundary", "Written before this change under the group id").status_code == 201
    assert note(eid, "scope2_market", "Check the PPA contract").status_code == 201
    listed = call("GET", f"{BASE}/{eid}/comments?target_type=methodology_section&target_key=boundary", "a_member").json()["items"]
    assert [c["body"] for c in listed] == ["Written before this change under the group id"]
    assert boxes["boundary"]["notes_key"] == listed[0]["target_key"]  # the box key is the key the old note was filed under
    assert review(eid).json()["unplaced_notes"] == []
    # the activity feed names the box
    feed = call("GET", f"{BASE}/{eid}/activity?types=comment_added", "a_member").json()["items"]
    assert any("Scope 2 market-based" in i["summary"] for i in feed), feed
    # and so does the Excel workpaper's Notes sheet
    from openpyxl import load_workbook

    exported = call("GET", f"{BASE}/{eid}/export", "a_member")
    assert exported.status_code == 200, exported.text
    sheet = load_workbook(io.BytesIO(exported.content))["Notes"]
    text = json.dumps([list(r) for r in sheet.iter_rows(values_only=True)], default=str)
    assert "Methodology review, section: Scope 2 market-based" in text and "Methodology review, section: Organizational boundary" in text
    assert "Check the PPA contract" in text and "Written before this change" in text
    assert call("GET", f"{BASE}/{eid}/comments?target_type=methodology_section&target_key=boundary", "b_member").status_code == 404


# --- client requests on a box ----------------------------------------------------------------------------------------

def mark(eid: str, key: str, token: str = "a_member", **fields: Any) -> Any:
    body = {"id": "ASK-x", "type": "clarify", "whatIsNeeded": "Please confirm the boundary",
            "source": {"origin": "methodology_row", "fieldKey": key, "itemLabel": "Organizational boundary",
                       "facilityName": None, "period": "FY 2025"}, **fields}
    return call("POST", f"{BASE}/{eid}/requests", token, body)


def asks(eid: str) -> list[dict[str, Any]]:
    return [i["payload"] for i in call("GET", f"{BASE}/{eid}/workpaper-items?kind=ask").json()["items"]]


def methodology_tree(eid: str) -> dict[str, list[str]]:
    body = call("GET", f"{BASE}/{eid}/requests/tree?tab=methodology", "a_member").json()
    found: dict[str, list[str]] = {}

    def visit(node: dict[str, Any]) -> None:
        if node["requests"]:
            found[node["key"]] = [r["id"] for r in node["requests"]]
        for child in node["children"]:
            visit(child)

    for node in [*body["nodes"], body["uncategorised"]]:
        visit(node)
    return found


def test_a_client_request_on_a_box_is_one_open_request_filed_on_the_boxs_node() -> None:
    eid = create()["id"]
    first, second = mark(eid, "box:boundary"), mark(eid, "box:boundary", id="ASK-other", whatIsNeeded="Asked again")
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["id"] == first.json()["id"] == "ASK-METH-box:boundary" and len(asks(eid)) == 1
    assert methodology_tree(eid) == {"methodology:boundary": ["ASK-METH-box:boundary"]}
    # a box that is not a group id goes to the node of its group: Scope 2 market-based files under Scope 2
    assert mark(eid, "box:scope2_market").status_code == 201 and mark(eid, "box:base_year").status_code == 201
    assert methodology_tree(eid) == {"methodology:boundary": ["ASK-METH-box:boundary"], "methodology:scope2": ["ASK-METH-box:scope2_market"],
                                     "methodology:base_year": ["ASK-METH-box:base_year"]}
    # it goes through the same send, resolve and reopen as any request, with the one-open-request lock
    sent = call("POST", f"{BASE}/{eid}/requests/send", "a_member", {"askIds": ["ASK-METH-box:boundary"]})
    assert sent.status_code == 200, sent.text
    assert call("POST", f"{BASE}/{eid}/requests/ASK-METH-box:boundary/resolve", "a_member", {}).status_code == 200
    newer = mark(eid, "box:boundary")
    assert newer.status_code == 201 and newer.json()["id"] == "ASK-METH-box:boundary-2"
    refused = call("POST", f"{BASE}/{eid}/requests/ASK-METH-box:boundary/reopen", "a_member")
    assert refused.status_code == 409 and "already has an open request" in refused.json()["detail"]


def test_a_request_on_an_unknown_box_is_404_and_old_per_line_requests_still_work() -> None:
    eid = create()["id"]
    unknown = mark(eid, "box:scope2")
    assert unknown.status_code == 404 and unknown.json()["detail"]["code"] == "box_not_found"
    assert mark(eid, "box:").status_code == 404 and asks(eid) == []
    line = mark(eid, "consolidation_approach")  # an old per-line target
    assert line.status_code == 201 and line.json()["id"] == "ASK-METH-consolidation_approach"
    assert mark(eid, "consolidation_approach").status_code == 200
    assert methodology_tree(eid) == {"methodology:boundary": ["ASK-METH-consolidation_approach"]}
    boxed = mark(eid, "box:boundary")  # the box and its line are separate requests
    assert boxed.status_code == 201 and len(asks(eid)) == 2
    assert mark(eid, "box:boundary", "b_member").status_code == 404


# --- the 409 when nothing could be accepted ------------------------------------------------------------------------

def test_nothing_to_accept_is_a_409_that_says_why() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    assert act(eid, STATIONARY, "accept").status_code == 200
    refused = accept_box(eid, "scope1")
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert (detail["code"], detail["box"]) == ("nothing_to_accept", "scope1")
    by_id = {x["field_id"]: x["code"] for x in detail["skipped"]}
    assert by_id == {STATIONARY: "already_decided", MOBILE: "nothing_to_accept", PROCESS: "nothing_to_accept",
                     FUGITIVE: "nothing_to_accept"}
    assert all(x["reason"] and x["label"] for x in detail["skipped"]) and len(box_events()) == 1  # the first Accept only


# --- GWP: the box accepts every row, as there is no other Accept (PRO-120) -------------------------------------------

def line_total(records: dict[str, dict[str, Any]], kc_share: float | None = None) -> tuple[Any, float]:
    """The Kansas City Plant natural gas line's total in t CO2e, and the GWP choice it was calculated with.
    ``kc_share``: the share entered on Kansas City Plant's facility row (PRO-20)."""

    engagement = _engagement(recalculation={})
    if kc_share is not None:
        engagement["settings"]["facilities"] = [{**f, "sharePct": kc_share} if f["facilityId"] == "fac-kc01" else f
                                                for f in engagement["settings"]["facilities"]]
    has_gwp = any(k == "gwp" or k.startswith("gwp:") for k in records)
    engagement["methodology_gwp"] = methodology_gwp.choice_from_records(records if has_gwp else ACCEPTED_AR5)
    engagement["methodology_ef_sources"] = ef_source.choice_from_records({**records, **ACCEPTED_SOURCES})
    found = consolidation_basis.basis_from_records(records)
    engagement[consolidation_basis.ATTACHED] = found and {
        **found, "facility_shares": consolidation_basis.facility_shares(engagement["settings"])}
    result = _service(_gas_store()).recalculate(engagement, _own)
    return result["gwp_blocked"], _by_key(result)[GAS_KC]["results"]["total_co2e_t"]


def test_the_gwp_box_accepts_two_general_sets_and_the_calculation_is_then_blocked() -> None:
    eid = create()["id"]
    row = "gwp:ab12cd34ef56"
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "100-year"}))
    suggest(eid, row, sug({"set": "AR6", "horizon": "100-year"}))
    body = accept_box(eid, "gwp").json()
    assert body["accepted"] == ["gwp", row] and body["skipped"] == []
    assert not methodology_gwp.choice_from_records(rows_of(eid))["supported"]  # one set per engagement: blocked
    assert act(eid, row, "reject", {"reason": "Not the set used"}).status_code == 409  # accepted: revert first
    assert act(eid, row, "revert").status_code == 200
    assert line_total(rows_of(eid))[0] is None


def test_the_gwp_box_with_one_set_accepts_it_and_moves_the_number_as_the_field_does() -> None:
    eid, other = create()["id"], create(name="Second")["id"]
    for e in (eid, other):
        suggest(e, "gwp", sug({"set": "AR4", "horizon": "100-year"}))
    assert accept_box(eid, "gwp").json()["accepted"] == ["gwp"]
    act(other, "gwp", "accept")
    # 3,448.9 + 0.065 x 25 + 0.0065 x 298 = 3,452.462 t CO2e (default AR5: 3,452.4425)
    assert line_total(rows_of(eid)) == line_total(rows_of(other)) == (None, pytest.approx(3452.462))


def test_a_resolved_20_year_horizon_is_accepted_by_the_box_and_blocks_the_calculation() -> None:
    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "20-year"}))
    assert accept_box(eid, "gwp").status_code == 409  # the open issue stops the box
    assert act(eid, "gwp", "resolve").status_code == 200
    assert accept_box(eid, "gwp").json()["accepted"] == ["gwp"]
    assert not methodology_gwp.choice_from_records(rows_of(eid))["supported"]


# --- the boundary box: the approach and the entity share --------------------------------------------------------------

def test_box_accept_of_the_boundary_box_moves_the_share_as_accepting_the_fields_does() -> None:
    boxed, single = create()["id"], create(name="Second")["id"]
    entity = {"name": "Acme Foods Kent LLC", "facilities": ["Kansas City Plant"], "equity_share_pct": 50,
              "financial_control": 100, "included": "Yes", "control_quoted": "No"}
    row = "entity:abcd1234ef56"
    for e in (boxed, single):
        suggest(e, "consolidation_approach", sug("Equity Share"))
        suggest(e, row, sug(entity))
    # nothing is confirmed: every share is 100 %, 3,452.4425 t (the 50 % on the facility row waits for the approach)
    assert line_total(rows_of(boxed), 50) == (None, pytest.approx(3452.4425))
    assert accept_box(boxed, "boundary").json()["accepted"] == ["consolidation_approach"]  # never the entity row (PRO-4)
    act(single, "consolidation_approach", "accept")
    # Equity Share, the facility row at 50 % (PRO-20: the entity's 50 % no longer decides it): 3,452.4425 x 0.5 =
    # 1,726.22125 t, the same either way
    assert line_total(rows_of(boxed), 50) == line_total(rows_of(single), 50) == (None, pytest.approx(1726.22125))


# --- the audit trail ---------------------------------------------------------------------------------------------------

def test_the_activity_filter_on_one_field_also_finds_the_box_accepts_that_included_it() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    suggest(eid, PROCESS, sug("No"))
    assert act(eid, PROCESS, "reject", {"reason": "Not in the report"}).status_code == 200
    assert accept_box(eid, "scope1").status_code == 200  # stationary and mobile
    def kinds(query: str) -> list[str]:
        return [i["event_type"] for i in call("GET", f"{BASE}/{eid}/activity{query}", "a_member").json()["items"]]
    assert kinds(f"?target_type=methodology_field&target_id={STATIONARY}") == ["methodology_box_accepted"]
    assert kinds(f"?target_type=methodology_field&target_id={MOBILE}") == ["methodology_box_accepted"]
    assert kinds(f"?target_type=methodology_field&target_id={PROCESS}") == ["methodology_decision"]  # not in the box event
    assert sorted(kinds("?target_type=methodology_field")) == ["methodology_box_accepted", "methodology_decision"]
    assert "methodology_box_accepted" not in kinds("?target_type=engagement")


# --- locks: the AI read and a box Accept ---------------------------------------------------------------------------------

def test_a_box_accept_and_the_ai_reads_lock_pattern_on_the_boundary_box_do_not_deadlock() -> None:
    """The read locks its fixed fields, then (a moment later) the rows. With the box taking its records in the order
    ``fixed fields, then rows`` the two never wait on each other in a circle: no deadlock, no 500."""

    eid = create()["id"]
    row = "entity:abcd1234ef56"
    suggest(eid, "reporting_period", sug({"start": "2025-01-01", "end": "2025-12-31", "basis": "Calendar year"}))
    suggest(eid, "consolidation_approach", sug("Equity Share"))
    suggest(eid, row, sug({"name": "Acme Foods Kent LLC", "facilities": ["Kansas City Plant"], "equity_share_pct": 50,
                           "financial_control": 100, "included": "Yes", "control_quoted": "No"}))

    async def run() -> Any:
        read = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        lock = ("SELECT 1 FROM workpaper_items WHERE engagement_id = $1::uuid AND kind = 'methodology' "
                "AND item_key = $2 FOR UPDATE")
        try:
            tx = read.transaction()
            await tx.start()
            await read.fetch(lock, eid, "reporting_period")  # the read holds a fixed field ...
            box = asyncio.ensure_future(_call("POST", f"{BASE}/{eid}/methodology-review/boxes/boundary/accept", "a_member"))
            await asyncio.sleep(1.5)  # ... the box waits for it ...
            await read.fetch(lock, eid, row)  # ... and the read then wants a row: the old order was a deadlock here
            await tx.commit()
            return await asyncio.wait_for(box, 20)
        finally:
            await read.close()

    result = asyncio.run(run())
    assert result.status_code == 200, result.text
    assert {"reporting_period", "consolidation_approach"} <= set(result.json()["accepted"])
    assert row not in result.json()["accepted"]


def test_a_deadlock_or_lock_timeout_is_a_409_busy_try_again_never_a_500(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import methodology_boxes as boxes

    class Deadlock(Exception):
        sqlstate = "40P01"

    async def failing(*_a: Any, **_k: Any) -> Any:
        raise DBAPIError("SELECT", {}, Deadlock("deadlock detected"))

    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    monkeypatch.setattr(boxes, "lock_records", failing)
    busy = accept_box(eid, "scope1")
    assert busy.status_code == 409 and busy.json()["detail"] == {
        "code": "busy_try_again", "message": "Someone else is saving this section. Try again."}
    monkeypatch.undo()
    assert record(eid, STATIONARY)["decision"] is None and accept_box(eid, "scope1").status_code == 200


def test_the_emission_factor_box_accepts_a_scope_2_source_with_no_scope_2_tables() -> None:
    eid = create()["id"]
    cfr = "factor:scope2:cfr000000001"
    suggest(eid, cfr, sug({"database": "40 CFR Part 98 Subpart C", "edition": ""}))
    assert accept_box(eid, "factors_scope2").json()["accepted"] == [cfr]
    assert record(eid, cfr)["decision"]["status"] == "accepted"


def _figures(eid: str) -> tuple[float | None, float | None]:
    """Scope 1 of the fuel example and of the refrigerant example, on the GWP rows the engagement holds now."""

    out = []
    for engagement, service in ((_engagement(recalculation={}), _service(_gas_store())), (_plain_engagement(), _plain_service(_fridge_store()))):
        engagement["methodology_gwp"] = methodology_gwp.choice_from_records(rows_of(eid))
        engagement["methodology_ef_sources"] = ef_accepted()
        total = service.recalculate(engagement, _own)["scope_totals"]["scope1"]
        out.append(None if total is None else total["total_co2e"])
    return out[0], out[1]


def test_a_box_accepted_with_no_horizon_calculates_nothing_until_one_is_picked() -> None:
    """29 Dec ("No defaults"): Accept works as before, and no horizon is assumed."""

    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "Not stated"}))
    assert accept_box(eid, "gwp").status_code == 200
    assert _figures(eid) == (None, None)
    assert act(eid, "gwp", "edit", {"value": {"set": "AR5", "horizon": "100-year"}}).status_code == 200
    assert accept_box(eid, "gwp").status_code == 200
    assert _figures(eid) == (pytest.approx(3478.99975), pytest.approx(8.727117198799998))


@pytest.mark.parametrize("note", ["inside CEDA factors", "for refrigerants"])
def test_a_gwp_box_with_a_row_that_has_no_horizon_is_accepted_whole(note: str) -> None:
    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "100-year"}))
    seed(eid, "gwp:aa11", {"suggestion": sug({"set": "AR5", "horizon": "Not stated", "applies_to": note})})
    done = accept_box(eid, "gwp")
    assert done.status_code == 200, done.text
    assert sorted(done.json()["accepted"]) == ["gwp", "gwp:aa11"]


def test_a_box_accepted_before_with_no_horizon_keeps_its_decision_and_calculates_nothing() -> None:
    eid = create()["id"]
    seed(eid, "gwp", decided({"set": "AR5", "horizon": "Not stated"}))
    before = record(eid, "gwp")["decision"]
    assert _figures(eid) == (None, None)
    assert record(eid, "gwp")["decision"] == before
