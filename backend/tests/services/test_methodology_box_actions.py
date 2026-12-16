"""PR 2 of 4, actions on a whole Methodology box (pure): the box's Accept plan, the history entries and the box
request key. The same behaviour through the app and Postgres is in ``tests/db/test_methodology_box_actions_db.py``."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services import methodology_boxes as boxes
from backend.app.services import methodology_review as m
from backend.app.services import request_tree_service as tree
from backend.app.services.request_service import Actor

ACTOR = Actor(user_id="u1", name="Ada Admin", login="ada@acme.test")
NOW = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)


def pending(field_id: str, suggested: Any = None, history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"field_id": field_id, "suggestion": {"value": suggested, "quote": "q"} if suggested is not None else None,
            "decision": None, "history": history or []}


def plan(box: str, stored: dict[str, dict[str, Any]]) -> tuple[list[str], dict[str, str]]:
    accepted, skipped = boxes.plan_accept(box, stored, ACTOR, NOW, 2025)
    return [i for i, _ in accepted], {s["field_id"]: s["code"] for s in skipped}


def test_every_box_has_a_request_key_and_a_group_for_the_requests_tree() -> None:
    page = m.page_boxes({})
    assert [b["request_key"] for b in page] == [f"box:{b['box']}" for b in page]
    groups = {g for g, _ in m.GROUPS}
    for b in page:
        assert m.box_of_request_key(b["request_key"]) == b["box"]
        assert tree.methodology_group_of(b["request_key"]) in groups  # every box files under a node the tree has
    assert tree.methodology_group_of("box:scope2_location") == tree.methodology_group_of("box:scope2_market") == "scope2"
    assert tree.methodology_group_of("box:gwp") == "gwp" and tree.methodology_group_of("gwp") == "gwp"  # a line still files by its group
    assert tree.methodology_group_of("box:scope2") is None and tree.methodology_group_of("box:") is None
    assert m.box_of_request_key("gwp") is None and m.box_of_request_key(7) is None


def test_every_field_and_row_id_names_its_box() -> None:
    for field in m.CATALOG:
        assert m.box_of_field(field["field_id"]) == field["box"]
    assert m.box_of_field("factor:scope2:ab12cd34ef56") == "factors_scope2" and m.box_of_field("factor:scope1:ab12cd34ef56") == "factors_scope1" and m.box_of_field("gwp:ab12cd34ef56") == "gwp"
    assert m.box_of_field("entity:ab12cd34ef56") == "boundary" and m.box_of_field("nothing") is None


def test_the_plan_accepts_what_is_pending_and_names_why_it_left_the_rest() -> None:
    stored = {
        "category:scope1:stationary": pending("category:scope1:stationary", "Yes"),
        "category:scope1:mobile": {**pending("category:scope1:mobile", "No"), "decision": {"status": "accepted", "value": "No"}},
        "category:scope1:fugitive": pending("category:scope1:fugitive"),
    }
    accepted, why = plan("scope1", stored)
    assert accepted == ["category:scope1:stationary"]
    assert why == {"category:scope1:mobile": "already_decided", "category:scope1:fugitive": "nothing_to_accept",
                   "category:scope1:process": "nothing_to_accept"}


def test_the_plan_of_a_hidden_scope_box_leaves_everything() -> None:
    covered = {"decision": {"status": "accepted", "value": [{"option": "Scope 1", "wording": ""}]}}
    stored = {m.SCOPES_ID: {**pending(m.SCOPES_ID), **covered}, "category:market:electricity": pending("category:market:electricity", "Yes")}
    accepted, why = plan("scope2_market", stored)
    assert accepted == [] and set(why.values()) == {"not_shown"}


def test_a_box_accept_stores_what_a_field_accept_stores() -> None:
    record = pending("category:scope1:stationary", "Yes")
    [(field_id, updated)] = boxes.plan_accept("scope1", {field_id_: record for field_id_ in [record["field_id"]]}, ACTOR, NOW, 2025)[0]
    one = m.accept(record, m.catalog_field(field_id) or {}, ACTOR, NOW, 2025)
    assert updated["history"][-1].pop("box") == "scope1"
    assert updated == one


def test_a_box_with_no_row_that_has_an_issue_lists_no_open_lines() -> None:
    assert boxes.open_issue_lines("gwp", {"gwp": pending("gwp", {"set": "AR5", "horizon": "100-year"})}, {}) == []


def test_a_row_left_out_of_its_box_when_removed_and_kept_in_the_history() -> None:
    row = "gwp:ab12cd34ef56"
    removed = {**pending(row), "removed": True, "history": [{"at": "2026-12-08T09:00:00.000Z", "by": {"name": "A", "login": "a"}, "action": "add_row"}]}
    assert row not in boxes.field_ids_of("gwp", {row: removed}) and row in boxes.field_ids_of("gwp", {row: {**removed, "removed": False}})
    assert [e["field_id"] for e in boxes.merge_history("gwp", {row: removed}, [], 10)] == [row]


@pytest.mark.parametrize("field_id, value, words", [
    ("category:scope1:stationary", "Yes", "Yes"),
    ("base_year:year", 2019, "2019"),
    ("gwp", {"set": "AR5", "horizon": "100-year"}, "IPCC Fifth Assessment Report (AR5), 100-year"),
    ("reporting_period", {"start": "2025-01-01", "end": "2025-12-31", "basis": "Calendar year"}, "2025-01-01 to 2025-12-31 (Calendar year)"),
    ("scopes:covered", [{"option": "Scope 1", "wording": ""}, {"option": "Scope 2", "wording": "power"}],
     "Scope 1; Scope 2 location-based (power); Scope 2 market-based (power)"),
    ("factor:scope2:ab12cd34ef56", {"database": "EPA Hub", "edition": "2024"}, "EPA Hub, 2024"),
    ("category:scope1:stationary", None, "nothing"),
    ("gwp", {"unexpected": 1}, '{"unexpected": 1}'),  # not the shape the field takes: shown as stored, never an error
])
def test_values_in_plain_words(field_id: str, value: Any, words: str) -> None:
    field = m.catalog_field(field_id) or m.row_field(field_id)
    assert field is not None and boxes.value_words(field, value) == words


def test_a_field_with_dropped_events_does_not_guess_where_the_first_kept_one_started() -> None:
    field = m.catalog_field("category:scope1:stationary")
    assert field is not None
    event = {"at": "2026-12-08T09:00:00.000Z", "by": {"name": "A", "login": "a"}, "action": "edit", "to": "No"}
    full = {**pending(field["field_id"], "Yes"), "history": [dict(event) for _ in range(50)]}  # a record at its cap
    short = {**pending(field["field_id"], "Yes"), "history": [event]}
    assert boxes.field_entries(field, full)[0]["from_text"] == "unknown" and boxes.field_entries(field, full)[1]["from_text"] == "No"
    assert boxes.field_entries(field, short)[0]["from_text"] == "Yes"


def test_a_record_that_lost_events_to_make_room_says_unknown_and_the_flag_is_set_on_the_trim() -> None:
    field = m.catalog_field("category:scope1:stationary")
    assert field is not None
    event = {"at": "2026-12-08T09:00:00.000Z", "by": {"name": "A", "login": "a"}, "action": "edit", "to": "No"}
    trimmed = {**pending(field["field_id"], "Yes"), "history": [event], "history_trimmed": True}  # dropped to fit 32 KB
    assert boxes.field_entries(field, trimmed)[0]["from_text"] == "unknown"
    # the flag is set by the rules when an action had to drop an event (here the 50-event cap)
    full = {**pending(field["field_id"], "Yes"), "history": [dict(event) for _ in range(50)]}
    assert m.edit(full, field, "Yes", ACTOR, NOW)["history_trimmed"] is True
    assert "history_trimmed" not in m.edit(pending(field["field_id"], "Yes"), field, "Yes", ACTOR, NOW)
    assert "history_trimmed" not in m.public(m.edit(full, field, "Yes", ACTOR, NOW))


def test_the_lock_order_is_fixed_fields_then_rows_and_busy_errors_are_recognised() -> None:
    fixed, rows = boxes.lock_order(["entity:abcd1234ef56", "reporting_period", "consolidation_approach", "entity:aaaa1111"])
    assert fixed == ["consolidation_approach", "reporting_period"] and rows == ["entity:aaaa1111", "entity:abcd1234ef56"]

    class Err(Exception):
        sqlstate = "40P01"

    class Wrapped(Exception):
        orig = Err()

    assert boxes.is_busy(Wrapped()) and not boxes.is_busy(ValueError("x"))


def test_a_scope_2_source_with_no_scope_2_tables_is_left_and_scope_2_stays_as_it_was() -> None:
    from backend.app.services import ef_source
    from backend.tests.services.test_scope2_source import LB, MIXED, NYUP25, RFCE25, mixed_store, run

    cfr = "factor:scope2:cfr000000001"
    hub = "factor:scope1:hub000000001"
    stored = {cfr: pending(cfr, {"database": "40 CFR Part 98 Subpart C", "edition": ""}),
              hub: pending(hub, {"database": "EPA GHG Emission Factors Hub", "edition": "2025"})}
    accepted, why = plan("factors_scope1", stored)
    assert accepted == [hub] and why == {}  # the normal Hub row still accepts, in the Scope 1 box
    accepted_2, why_2 = plan("factors_scope2", stored)
    assert accepted_2 == [] and why_2 == {cfr: "would_stop_calculation"}
    skipped = boxes.plan_accept("factors_scope2", stored, ACTOR, NOW, 2025)[1]
    assert skipped[0]["reason"].startswith("Accept this source on its own: Sustentra has no Scope 2 electricity (eGRID")
    # Scope 2 location-based: 1,200 x 241.563 + 800 x 597.073 = 767,534.0 lb CO2e / 2,204.62 = 348.1479 t, before and after
    expected = (1200 * NYUP25 + 800 * RFCE25) / LB
    after = {**stored, **dict(boxes.plan_accept("factors_scope1", stored, ACTOR, NOW, 2025)[0])}

    def scope_2(records: dict) -> float:
        source = ef_source.choice_from_records(records)["s2"]["source_id"]
        category = run(mixed_store(), source, **MIXED)["categories"].get("purchased_electricity_location_based")
        return float(category["total_co2e"]) if category else 0.0

    assert scope_2(stored) == pytest.approx(expected, rel=1e-12) == pytest.approx(348.1479, abs=1e-4)
    assert scope_2(after) == scope_2(stored)  # the click left Scope 2 exactly as it was
    # the same row accepted by itself does stop it (the reviewer's own call), so the guard is the point
    single = {**stored, cfr: m.accept(stored[cfr], m.row_field(cfr) or {}, ACTOR, NOW, 2025)}
    assert scope_2(single) == 0.0  # accepted by itself, all purchased electricity is set aside
