"""PR 1 of 4, Methodology boxes and new fields, through the real app and Postgres RLS: ``boxes`` on the GET, which
rows and boxes show, the base year, Scopes covered and the instrument types read from what older engagements stored,
and the notes on the old combined Scope 2 section. No AI call is made anywhere in this file.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.db.test_methodology_review import act, events, record, review, suggest
from backend.tests.db.test_methodology_review import no_known_values  # noqa: F401 - autouse fixture

SCOPE_BOXES = ("scope1", "scope2_location", "scope2_market")


def pick(option: str, wording: str = "") -> dict[str, str]:
    return {"option": option, "wording": wording}


def seed(engagement_id: str, field_id: str, payload: dict[str, Any]) -> None:
    """A record as an engagement made before this change stored it."""

    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "SELECT org_id, id, 'methodology', $2, $3::jsonb FROM engagements WHERE id = $1::uuid "
        "ON CONFLICT (engagement_id, kind, item_key) DO UPDATE SET payload = EXCLUDED.payload",
        engagement_id, field_id, json.dumps({"field_id": field_id, "suggestion": None, "decision": None, "history": [], **payload})))


def stored(engagement_id: str, field_id: str) -> dict[str, Any]:
    rows = asyncio.run(_admin("SELECT payload FROM workpaper_items WHERE engagement_id = $1::uuid AND kind = 'methodology' "
                              "AND item_key = $2", engagement_id, field_id))
    payload = rows[0]["payload"]
    return json.loads(payload) if isinstance(payload, str) else payload


def decided(value: Any, status: str = "accepted") -> dict[str, Any]:
    return {"decision": {"status": status, "value": value, "by": {"name": "Old", "login": "old@acme.test"}, "at": "2026-11-01T10:00:00.000Z"}}


def boxes(engagement_id: str) -> dict[str, dict[str, Any]]:
    return {b["box"]: b for b in review(engagement_id).json()["boxes"]}


def note(engagement_id: str, key: str, body: str = "A note") -> Any:
    return call("POST", f"{BASE}/{engagement_id}/comments", "a_member",
                {"target_type": "methodology_section", "target_key": key, "body": body})


# --- the GET ---------------------------------------------------------------------------------------------------------

def test_get_has_the_boxes_in_the_sheets_order_and_every_catalog_entry_names_its_box() -> None:
    eid = create()["id"]
    body = review(eid).json()
    assert [b["box"] for b in body["boxes"]] == ["boundary", "gases", "scope1", "scope2_location", "scope2_market", "biogenic",
                                                 "exclusions", "factors_scope1", "factors_scope2", "gwp", "calculation", "base_year"]
    assert [b["label"] for b in body["boxes"]][-3:] == ["GWP source", "Calculation methodology", "Base year and recalculation"]
    by_box = {b["box"]: b for b in body["boxes"]}
    assert by_box["base_year"]["field_ids"] == ["base_year:year", "base_year:policy", "base_year:restatement"]
    assert by_box["boundary"]["field_ids"][-1] == "scopes:covered" and by_box["scope2_market"]["field_ids"][-1] == "scope2:instruments"
    assert by_box["factors_scope1"]["row_groups"] == ["factor:scope1"] and by_box["factors_scope2"]["row_groups"] == ["factor:scope2"]
    assert by_box["boundary"]["row_groups"] == ["entities"]
    assert all(b["shown"] for b in body["boxes"])  # nothing is read yet: every scope box shows (ruling Q6)
    assert all(b["notes_key"] == b["box"] for b in body["boxes"])
    box_of = {i: b["box"] for b in body["boxes"] for i in b["field_ids"]}
    assert all(c["box"] == box_of[c["field_id"]] for c in body["catalog"])
    assert {"group": "base_year", "label": "Base year and recalculation"} in body["groups"]
    assert [g["group"] for g in body["groups"]][:9] == ["boundary", "gases", "scope1", "scope2", "biogenic", "exclusions", "factors",
                                                        "gwp", "calculation"]  # the groups stay as they were
    assert body["unplaced_notes"] == []
    # a row the reviewer adds says which box it sits in
    added = call("POST", f"{BASE}/{eid}/methodology-review/rows", "a_member", {"group": "factor:scope2"}).json()
    assert added["field"]["box"] == "factors_scope2"
    assert next(c for c in review(eid).json()["catalog"] if c["field_id"] == added["field_id"])["box"] == "factors_scope2"


def test_an_engagement_made_before_the_change_keeps_every_old_key_and_value() -> None:
    eid = create()["id"]
    seed(eid, "consolidation_approach", decided("Operational Control"))
    seed(eid, "exclusion:inventory", decided("Data centres are excluded", "edited"))
    seed(eid, "category:scope1:stationary", {"suggestion": {"value": "Yes", "quote": "q", "document_id": "d", "file_name": "r.pdf"}})
    seed(eid, "gwp", decided({"set": "AR5", "horizon": "100-year"}))
    body = review(eid).json()
    assert {"prefill_ran_at", "auto_read", "fields", "catalog", "groups", "row_groups", "ef_sources", "ai"} <= set(body)
    assert body["row_groups"] == ["entities", "factor:scope1", "factor:scope2", "gwp"]
    assert record(eid, "consolidation_approach")["decision"]["value"] == "Operational Control"
    assert record(eid, "exclusion:inventory")["decision"] == {**decided("Data centres are excluded", "edited")["decision"]}
    assert record(eid, "category:scope1:stationary")["suggestion"]["value"] == "Yes"
    assert record(eid, "gwp")["decision"]["value"] == {"set": "AR5", "horizon": "100-year"}
    assert all({"field_id", "suggestion", "decision", "history", "value_history", "user_added", "display_state", "shown"} <= set(f)
               for f in body["fields"])


def test_reading_the_page_writes_nothing() -> None:
    eid = create()["id"]
    review(eid)
    assert asyncio.run(_admin("SELECT count(*) AS n FROM workpaper_items"))[0]["n"] == 0


# --- Scopes covered decides the three scope boxes -------------------------------------------------------------------

def shown_boxes(engagement_id: str) -> list[str]:
    return [name for name, b in boxes(engagement_id).items() if name in SCOPE_BOXES and b["shown"]]


def test_the_scope_boxes_follow_scopes_covered_and_all_show_without_a_value() -> None:
    eid = create()["id"]
    assert shown_boxes(eid) == list(SCOPE_BOXES)  # no value at all
    suggest(eid, "scopes:covered", {"value": [pick("Scope 1"), pick("Scope 2 location-based")], "quote": "q"})
    assert shown_boxes(eid) == ["scope1", "scope2_location"]  # the AI's reading, undecided
    assert act(eid, "scopes:covered", "edit", {"value": [pick("Scope 2 market-based")]}).status_code == 200
    assert shown_boxes(eid) == list(SCOPE_BOXES)  # an edit waits for Accept: it counts as nothing (Claire, 9 Dec)
    assert act(eid, "scopes:covered", "accept").status_code == 200
    assert shown_boxes(eid) == ["scope2_market"]  # accepted again: the reviewer's word wins
    both = [pick("Scope 1"), pick("Scope 2 location-based"), pick("Scope 2 market-based")]
    assert act(eid, "scopes:covered", "edit", {"value": both}).status_code == 200
    assert shown_boxes(eid) == list(SCOPE_BOXES)  # the new edit removed the acceptance
    assert act(eid, "scopes:covered", "accept").status_code == 200
    assert shown_boxes(eid) == list(SCOPE_BOXES)
    assert act(eid, "scopes:covered", "revert").status_code == 200  # back to the edit before the accept: waiting
    assert shown_boxes(eid) == list(SCOPE_BOXES)
    assert act(eid, "scopes:covered", "revert").status_code == 200  # back to the accepted market-based value
    assert shown_boxes(eid) == ["scope2_market"]
    assert act(eid, "scopes:covered", "revert").status_code == 200  # its edit, waiting
    assert shown_boxes(eid) == list(SCOPE_BOXES)
    assert act(eid, "scopes:covered", "revert").status_code == 200  # and to the AI's reading
    assert shown_boxes(eid) == ["scope1", "scope2_location"]
    assert act(eid, "scopes:covered", "reject", {"reason": "Not what the report says"}).status_code == 200
    assert shown_boxes(eid) == list(SCOPE_BOXES)  # rejected: no value again


def test_a_stored_scope_2_shows_both_scope_2_boxes_and_is_never_rewritten() -> None:
    eid = create()["id"]
    old = [pick("Scope 1", "Scope 1"), pick("Scope 2", "purchased power"), pick("Scope 3")]
    seed(eid, "scopes:covered", decided(old))
    assert shown_boxes(eid) == list(SCOPE_BOXES)
    value = record(eid, "scopes:covered")["decision"]["value"]
    assert value == [pick("Scope 1", "Scope 1"), pick("Scope 2 location-based", "purchased power"),
                     pick("Scope 2 market-based", "purchased power"), pick("Scope 3")]  # Scope 3 is kept and shown
    assert stored(eid, "scopes:covered")["decision"]["value"] == old  # the stored record is untouched
    # a suggestion of the old shape reads the same way, and Accept of it saves the two new options
    other = create(name="Second")["id"]
    suggest(other, "scopes:covered", {"value": [pick("Scope 1"), pick("Scope 2")], "quote": "q", "document_id": "d", "file_name": "r.pdf"})
    assert [v["option"] for v in record(other, "scopes:covered")["suggestion"]["value"]] == [
        "Scope 1", "Scope 2 location-based", "Scope 2 market-based"]
    accepted = act(other, "scopes:covered", "accept")
    assert accepted.status_code == 200, accepted.text
    assert [v["option"] for v in accepted.json()["decision"]["value"]] == ["Scope 1", "Scope 2 location-based", "Scope 2 market-based"]


def test_accept_all_in_the_boundary_box_does_not_stop_on_an_older_scopes_suggestion() -> None:
    eid = create()["id"]
    suggest(eid, "scopes:covered", {"value": [pick("Scope 1"), pick("Scope 2"), pick("Scope 3")], "quote": "q",
                                    "document_id": "d", "file_name": "r.pdf"})  # what the older prompt stored
    suggest(eid, "boundary:acquisitions", {"value": "Bought Kent in March", "quote": "q"})
    evidence = [{"label": "Scope 1", "quote": "q1"}, {"label": "Scope 2", "quote": "q2"}, {"label": "Scope 3", "quote": "q3"}]
    stored_before = stored(eid, "scopes:covered")
    stored_before["suggestion"]["evidence"] = evidence
    seed(eid, "scopes:covered", stored_before)
    before = stored(eid, "scopes:covered")["suggestion"]
    accepted = act(eid, "scopes:covered", "accept")
    assert accepted.status_code == 200, accepted.text
    assert [v["option"] for v in accepted.json()["decision"]["value"]] == ["Scope 1", "Scope 2 location-based", "Scope 2 market-based"]
    after = stored(eid, "scopes:covered")
    assert after["suggestion"] == before  # the AI's suggestion is kept as written, Scope 3 and its evidence included
    assert [v["option"] for v in after["suggestion"]["value"]] == ["Scope 1", "Scope 2", "Scope 3"]
    assert [e["label"] for e in after["suggestion"]["evidence"]] == ["Scope 1", "Scope 2", "Scope 3"]
    assert [v["option"] for v in after["decision"]["value"]] == ["Scope 1", "Scope 2 location-based", "Scope 2 market-based"]
    assert act(eid, "boundary:acquisitions", "accept").status_code == 200  # the one after it is not left pending
    only = create(name="Only")["id"]
    suggest(only, "scopes:covered", {"value": [pick("Scope 3")], "quote": "q"})
    nothing = act(only, "scopes:covered", "accept")
    assert nothing.status_code == 409 and "nothing to accept" in nothing.json()["detail"].lower()
    assert shown_boxes(only) == list(SCOPE_BOXES)  # a value naming no current scope: all three show


def test_a_new_save_may_only_use_the_three_options_but_revert_brings_back_a_stored_scope_3() -> None:
    eid = create()["id"]
    for bad in ([pick("Scope 3")], [pick("Scope 1"), pick("Not stated")], [pick("Scope 4")], [], "Scope 1"):
        refused = act(eid, "scopes:covered", "edit", {"value": bad})
        assert refused.status_code == 422 and refused.json()["detail"].startswith("'Scopes covered': "), bad
    assert "Sustentra calculates Scope 1 and Scope 2" in act(eid, "scopes:covered", "edit", {"value": [pick("Scope 3")]}).json()["detail"]
    assert record(eid, "scopes:covered")["decision"] is None  # nothing was written
    old = create(name="Old")["id"]
    seed(old, "scopes:covered", decided([pick("Scope 1"), pick("Scope 3")]))
    assert act(old, "scopes:covered", "edit", {"value": [pick("Scope 1")]}).status_code == 200
    back = act(old, "scopes:covered", "revert")
    assert back.status_code == 200, back.text
    assert [v["option"] for v in back.json()["decision"]["value"]] == ["Scope 1", "Scope 3"] and back.json()["decision"]["status"] == "accepted"
    # an old "Scope 2" sent by an editor that has not changed yet is read as both
    ok = act(old, "scopes:covered", "edit", {"value": [pick("Scope 2")]})
    assert ok.status_code == 200 and [v["option"] for v in ok.json()["decision"]["value"]] == [
        "Scope 2 location-based", "Scope 2 market-based"]


# --- rows that follow the sheet's column F ---------------------------------------------------------------------------

def test_instrument_types_are_text_shown_with_the_market_box_and_an_old_list_reads_as_text() -> None:
    eid = create()["id"]
    catalog = {c["field_id"]: c for c in review(eid).json()["catalog"]}
    assert catalog["scope2:instruments"]["kind"] == "text" and "allowed" not in catalog["scope2:instruments"]
    assert catalog["scope2:instruments"]["required"] is False and catalog["scope2:instruments"]["box"] == "scope2_market"
    assert record(eid, "scope2:instruments")["shown"] is True  # its box shows: Scopes covered holds nothing
    assert act(eid, "scopes:covered", "edit", {"value": [pick("Scope 1"), pick("Scope 2 location-based")]}).status_code == 200
    assert act(eid, "scopes:covered", "accept").status_code == 200
    assert record(eid, "scope2:instruments")["shown"] is False and boxes(eid)["scope2_market"]["shown"] is False
    assert act(eid, "scopes:covered", "edit", {"value": [pick("Scope 2 market-based")]}).status_code == 200
    assert act(eid, "scopes:covered", "accept").status_code == 200
    assert record(eid, "scope2:instruments")["shown"] is True
    saved = act(eid, "scope2:instruments", "edit", {"value": "  PPA with Windkraft Nord; unbundled EACs  "})
    assert saved.status_code == 200 and saved.json()["decision"]["value"] == "PPA with Windkraft Nord; unbundled EACs"
    for bad in (7, None, ["PPA"], "x" * 2001):
        refused = act(eid, "scope2:instruments", "edit", {"value": bad})
        assert refused.status_code == 422 and refused.json()["detail"].startswith("'Scope 2 instrument types (market-based)': "), bad

    old = create(name="Old")["id"]
    stored_list = [pick("RECs or other energy attribute certificates", "unbundled EACs"), pick("PPA or VPPA"), pick("Residual mix")]
    text = "RECs or other energy attribute certificates (unbundled EACs); PPA or VPPA; Residual mix"
    seed(old, "scope2:instruments", {**decided(stored_list), "suggestion": {"value": stored_list, "quote": "q"},
                                      "history": [{"at": "x", "by": {}, "action": "accept", "to": stored_list}]})
    shown = record(old, "scope2:instruments")
    assert shown["decision"]["value"] == text and shown["suggestion"]["value"] == text and shown["history"][0]["to"] == text
    assert stored(old, "scope2:instruments")["decision"]["value"] == stored_list  # never rewritten
    assert act(old, "scope2:instruments", "edit", {"value": "Green tariff"}).status_code == 200
    back = act(old, "scope2:instruments", "revert")  # Revert to an old list value works, and shows as text
    assert back.status_code == 200, back.text
    assert back.json()["decision"]["value"] == text and back.json()["decision"]["status"] == "accepted"


def test_the_gas_rows_always_show_and_the_optional_rows_are_hidden_until_they_have_a_value() -> None:
    eid = create()["id"]
    fields = {f["field_id"]: f for f in review(eid).json()["fields"]}
    assert fields["gas:co2"]["shown"] is True and fields["boundary:acquisitions"]["shown"] is False
    assert fields["base_year:restatement"]["shown"] is False
    assert fields["base_year:year"]["shown"] is True and fields["base_year:policy"]["shown"] is True  # must appear
    assert all(fields[f"gas:{g}"]["shown"] is True for g in ("co2", "ch4", "n2o", "hfcs", "pfcs", "sf6", "nf3"))  # Claire, 9 Dec
    assert all("shown_with_any" not in f and f["required"] is True
               for f in review(eid).json()["catalog"] if f["field_id"].startswith("gas:"))
    assert act(eid, "gas:co2", "reveal").status_code == 422  # must appear: nothing to add
    suggest(eid, "gas:co2", {"value": "Included", "quote": "We report CO2."})
    assert record(eid, "gas:co2")["shown"] is True and record(eid, "gas:nf3")["shown"] is True
    revealed = act(eid, "base_year:restatement", "reveal")
    assert revealed.status_code == 200 and record(eid, "base_year:restatement")["shown"] is True
    assert act(eid, "base_year:year", "reveal").status_code == 422  # must appear: nothing to add
    assert act(eid, "base_year:policy", "reveal").status_code == 422
    other = create(name="Second")["id"]
    assert act(other, "base_year:restatement", "edit", {"value": "Restated 2023 Scope 2"}).status_code == 200
    assert record(other, "base_year:restatement")["shown"] is True  # a value shows it


# --- the base year ---------------------------------------------------------------------------------------------------

def test_the_base_year_is_a_whole_number_from_1990_to_the_period_end_year() -> None:
    eid = create()["id"]  # the period ends in 2024
    for good, expected in ((2019, 2019), ("2019", 2019), (1990, 1990), (2024, 2024), (" 2020 ", 2020)):
        saved = act(eid, "base_year:year", "edit", {"value": good})
        assert saved.status_code == 200, (good, saved.text)
        assert saved.json()["decision"]["value"] == expected and saved.json()["decision"]["status"] == "edited"
    for bad in (1989, 2025, 19, "19", "2019 x", "", None, 2019.5, True, [2019], {"year": 2019}):
        refused = act(eid, "base_year:year", "edit", {"value": bad})
        assert refused.status_code == 422 and refused.json()["detail"].startswith("'Base year': "), bad
    assert "can't be before 1990" in act(eid, "base_year:year", "edit", {"value": 1989}).json()["detail"]
    assert "can't be after 2024, the year the reporting period ends" in act(eid, "base_year:year", "edit", {"value": 2025}).json()["detail"]
    assert record(eid, "base_year:year")["decision"]["value"] == 2020  # the refusals wrote nothing: the last good edit stands


def test_with_no_reporting_period_the_latest_base_year_is_the_current_year() -> None:
    from datetime import UTC, datetime

    eid = create(reporting_period_start=None, reporting_period_end=None)["id"]
    now = datetime.now(UTC).year
    assert act(eid, "base_year:year", "edit", {"value": now}).status_code == 200
    assert act(eid, "base_year:year", "edit", {"value": now + 1}).status_code == 422


def test_a_base_year_suggestion_is_accepted_and_reverted_like_any_other_field() -> None:
    eid = create()["id"]
    suggest(eid, "base_year:year", {"value": 2019, "quote": "Our base year is 2019", "document_id": "d", "file_name": "r.pdf",
                                    "source_reference": "p. 4", "origin": "ai", "model": "m", "request_id": "r"})
    accepted = act(eid, "base_year:year", "accept")
    assert accepted.status_code == 200 and accepted.json()["decision"]["value"] == 2019 and "model" not in accepted.json()["suggestion"]
    assert act(eid, "base_year:year", "edit", {"value": 2020}).json()["decision"]["status"] == "edited"
    assert act(eid, "base_year:year", "revert").json()["decision"]["value"] == 2019  # accept -> edit -> revert
    suggest(eid, "base_year:policy", {"value": "Recalculate above 5%", "quote": "q"})
    assert act(eid, "base_year:policy", "accept").json()["decision"]["value"] == "Recalculate above 5%"
    # a stored suggestion past the period's end year can't be accepted: the reviewer is told why
    late = create(name="Late")["id"]
    suggest(late, "base_year:year", {"value": 2031, "quote": "base year 2031"})
    refused = act(late, "base_year:year", "accept")
    assert refused.status_code == 409 or refused.status_code == 422
    assert "after 2024" in refused.json()["detail"]
    assert [e for e in events() if '"base_year:year"' in e["metadata"]]  # the actions were audited
    assert all("2019" not in e["metadata"] and "Recalculate" not in e["metadata"] for e in events())  # ids and codes only


def test_other_is_a_source_record_option_and_free_additions_stay() -> None:
    eid = create()["id"]
    saved = act(eid, "calculation:source_records", "edit", {"value": [pick("Utility invoices"), pick("other", "Supplier statements"),
                                                                       pick("Delivery notes")]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["decision"]["value"] == [pick("Utility invoices"), pick("Other", "Supplier statements"), pick("Delivery notes")]
    catalog = {c["field_id"]: c for c in review(eid).json()["catalog"]}
    assert catalog["calculation:source_records"]["allowed"][-1] == "Other" and catalog["calculation:source_records"]["free"] is True


# --- the old combined Scope 2 section --------------------------------------------------------------------------------

def test_notes_on_the_old_scope_2_section_are_listed_as_no_longer_shown_and_never_moved() -> None:
    eid = create()["id"]
    assert note(eid, "scope2", "Check the REC invoices").status_code == 201
    assert note(eid, "scope2", "Market-based needs the contract").status_code == 201
    assert note(eid, "gwp", "AR5 or AR6?").status_code == 201  # a box: stays on its box
    assert note(eid, "scope2_market", "A note on the new box").status_code == 201
    gone = note(eid, "scope2", "Deleted soon")
    assert call("DELETE", f"{BASE}/{eid}/comments/{gone.json()['id']}", "a_member").status_code == 200  # a deleted note is not counted
    body = review(eid).json()
    assert [(n["notes_key"], n["notes_count"]) for n in body["unplaced_notes"]] == [("scope2", 2)]
    assert body["unplaced_notes"][0]["latest_note_at"].startswith("20") and "Check the REC" not in json.dumps(body["unplaced_notes"])
    assert {b["notes_key"] for b in body["boxes"]} >= {"gwp", "scope2_market"}
    assert "scope2" not in {b["box"] for b in body["boxes"]}
    # still readable under its own key: nothing moved
    listed = call("GET", f"{BASE}/{eid}/comments?target_type=methodology_section&target_key=scope2", "a_member").json()["items"]
    assert len(listed) == 3 and sum(1 for c in listed if c["deleted"]) == 1
    other = create(name="Second")["id"]
    assert review(other).json()["unplaced_notes"] == []  # another engagement's notes are not counted
