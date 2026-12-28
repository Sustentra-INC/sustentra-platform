"""BE-11j: a Notes thread on each box (trace block) of a calculation line's panel, through the real app and Postgres.

The recalculation engine is replaced by lines with hand-made traces (the engine has its own tests); the comments
rules (engagement guard, versions, tombstones, audit) are the real ones.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user); skipped locally without them.
"""

from __future__ import annotations

import asyncio
import copy
import json
from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.app.services import comment_service
from backend.tests.db.test_client_portal import engagement_with_contacts, invited_client, req
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)

LINE = "s1:stationary:natural-gas:fac-kc01"
OTHER = "s1:stationary:diesel:fac-kc01"
LOCKED = "s1:mobile:gasoline:fac-kc01"
LONG = "s1:" + "k" * 197
BLOCKS = ["activity", "conversion", "emissions.CO2", "emissions.CO2#2", "results.gas.CO2.mass", "results.gas_total"]
SECRET = "NOTE-TEXT-ZEBRA-4417"


def bk(line_key: str, block_id: str) -> str:
    key = comment_service.box_key(line_key, block_id)
    assert key is not None
    return key


CALLS: list[str] = []  # one entry per full (traced) engine run


def trace(line: str, ids: list[str] = BLOCKS) -> dict[str, Any]:
    half = len(ids) // 2
    return {"line_key": line, "panel": "stationary", "state": "complete", "blocking": [], "choices": [], "inputs": {},
            "steps": [{"id": "a", "n": 1, "title": "A", "blocks": [{"id": i, "label": i} for i in ids[:half]]},
                      {"id": "b", "n": None, "title": "B", "blocks": [{"id": i, "label": i} for i in ids[half:]]}],
            "result": {"unit": "t CO2e", "company": None, "recomputed": 1.0, "difference": None},
            "method_mismatch": False, "flags": []}


@pytest.fixture(autouse=True)
def lines(monkeypatch: pytest.MonkeyPatch) -> None:
    CALLS.clear()
    comment_service.BOX_INDEX.clear()

    async def fake(db: Any, engagement: dict, user: Any, **kw: Any) -> dict:
        CALLS.append("run")
        return {"calculation_lines": [
            {"key": LINE, "trace": trace(LINE)}, {"key": OTHER, "trace": trace(OTHER, ["activity"])},
            {"key": LONG, "trace": trace(LONG)},
            {"key": LOCKED, "trace": None, "locked": True},
            {"key": "s1:stationary:untraceable:f", "trace": None}]}

    monkeypatch.setattr(recalculation_api, "traced_recalculation", fake)
    monkeypatch.setattr(recalculation_api, "run_recalculation", fake)


def notes(eid: str, key: str | None = None, body: str = SECRET, token: str = "a_member") -> Any:
    return call("POST", f"{BASE}/{eid}/comments", token,
                {"target_type": "calc_box", "target_key": key or bk(LINE, "activity"), "body": body})


def counts(eid: str, line: str = LINE) -> dict[str, int]:
    response = call("GET", f"{BASE}/{eid}/recalculation/lines/{line}/trace", "a_member")
    assert response.status_code == 200, response.text
    assert SECRET not in response.text  # counts only, never a note's text
    return {b["id"]: b["notes_count"] for s in response.json()["trace"]["steps"] for b in s["blocks"]}


def test_create_list_edit_delete_keeps_versions_and_the_tombstone() -> None:
    eid = create()["id"]
    key = bk(LINE, "activity")
    made = notes(eid)
    assert made.status_code == 201, made.text
    note = made.json()
    assert (note["target_type"], note["target_key"], note["body"]) == ("calc_box", key, SECRET)
    listed = call("GET", f"{BASE}/{eid}/comments?target_type=calc_box&target_key={key}", "a_member").json()
    assert [i["id"] for i in listed["items"]] == [note["id"]] and listed["total"] == 1
    edited = call("PATCH", f"{BASE}/{eid}/comments/{note['id']}", "a_member", {"body": "changed"})
    assert edited.status_code == 200 and edited.json()["edited"] is True
    versions = call("GET", f"{BASE}/{eid}/comments/{note['id']}/versions", "a_member").json()["items"]
    assert [v["body"] for v in versions] == [SECRET, "changed"]
    gone = call("DELETE", f"{BASE}/{eid}/comments/{note['id']}", "a_member")
    assert gone.status_code == 200 and gone.json()["deleted"] is True and gone.json()["body"] is None
    rows = asyncio.run(_admin("SELECT body, deleted_at FROM engagement_comments WHERE id = $1::uuid", note["id"]))
    assert rows[0]["body"] == "changed" and rows[0]["deleted_at"] is not None  # the row stays
    events = asyncio.run(_admin("SELECT event_type, metadata::text AS m FROM audit_logs WHERE event_type LIKE "
                                "'comment\\_%' ORDER BY created_at, id"))
    assert [e["event_type"] for e in events] == ["comment_added", "comment_edited", "comment_deleted"]
    assert all("calc_box" in e["m"] and key in e["m"] and "changed" not in e["m"] and SECRET not in e["m"]
               for e in events)


def test_the_activity_log_names_the_box() -> None:
    eid = create()["id"]
    notes(eid)
    items = call("GET", f"{BASE}/{eid}/activity", "a_member").json()["items"]
    added = [i for i in items if i["event_type"] == "comment_added"]
    assert len(added) == 1 and "added a comment on a box of a calculation line" in json.dumps(added[0])
    assert SECRET not in json.dumps(items)
    filtered = call("GET", f"{BASE}/{eid}/activity?target_type=calc_box", "a_member")
    assert filtered.status_code == 200 and len(filtered.json()["items"]) == 1


def test_an_unknown_block_or_line_or_shape_is_refused() -> None:
    eid = create()["id"]
    unknown = notes(eid, bk(LINE, "step9"))
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "calc_box_not_found"})
    missing_line = notes(eid, bk("s1:stationary:coal:nope", "activity"))
    assert (missing_line.status_code, missing_line.json()) == (404, {"detail": "calc_line_not_found"})
    for bad in ("activity", f"{LINE}:activity", "g" * 40 + ":activity", bk(LINE, "activity")[:41]):
        refused = notes(eid, bad)
        assert (refused.status_code, refused.json()) == (422, {"detail": "invalid_target_key"}), bad
    # a block of another line is not a block of this one
    assert notes(eid, bk(OTHER, "conversion")).status_code == 404
    assert call("GET", f"{BASE}/{eid}/comments", "a_member").json()["items"] == []


def test_another_engagements_line_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    mine, theirs = create()["id"], create()["id"]
    mine_only = bk("s1:stationary:coal:only-mine", "activity")

    async def per_engagement(db: Any, engagement: dict, user: Any, **kw: Any) -> dict:
        found = [{"key": "s1:stationary:coal:only-mine", "trace": trace("s1:stationary:coal:only-mine")}]
        return {"calculation_lines": found if str(engagement["id"]) == mine else []}

    monkeypatch.setattr(recalculation_api, "traced_recalculation", per_engagement)
    assert notes(mine, mine_only).status_code == 201
    refused = notes(theirs, mine_only)
    assert (refused.status_code, refused.json()) == (404, {"detail": "calc_line_not_found"})
    # another org's engagement is 404 before any key is read
    other_org = call("POST", f"{BASE}/{mine}/comments", "b_member",
                     {"target_type": "calc_box", "target_key": mine_only, "body": "x"})
    assert other_org.status_code == 404


def test_a_client_user_gets_404_and_never_sees_a_note() -> None:
    eid, ids = engagement_with_contacts()
    assert notes(eid).status_code == 201
    from backend.tests.db.test_client_portal import DANA
    token = invited_client(eid, ids[DANA["email"]])
    key = bk(LINE, "activity")
    assert req("POST", f"{BASE}/{eid}/comments", token,
               body={"target_type": "calc_box", "target_key": key, "body": "hi"}).status_code == 404
    assert req("GET", f"{BASE}/{eid}/comments?target_type=calc_box&target_key={key}", token).status_code == 404
    assert req("GET", f"{BASE}/{eid}/recalculation/lines/{LINE}/trace", token).status_code == 404


def test_counts_land_on_the_right_blocks_and_ignore_deleted_notes() -> None:
    eid = create()["id"]
    assert set(counts(eid).values()) == {0} and set(counts(eid)) == set(BLOCKS)
    first = notes(eid, bk(LINE, "activity"), "one").json()
    notes(eid, bk(LINE, "activity"), "two")
    assert notes(eid, bk(LINE, "emissions.CO2#2"), "second fuel run").status_code == 201  # "#" is "-" in a key
    notes(eid, bk(LINE, "results.gas_total"), "total")
    notes(eid, bk(OTHER, "activity"), "other line")
    notes(eid, bk(LONG, "activity"), "a 200-character line key")
    assert counts(eid) == {"activity": 2, "conversion": 0, "emissions.CO2": 0, "emissions.CO2#2": 1,
                           "results.gas.CO2.mass": 0, "results.gas_total": 1}
    assert counts(eid, OTHER) == {"activity": 1}
    assert counts(eid, LONG)["activity"] == 1 and counts(eid, LONG)["conversion"] == 0
    assert "-23" in bk(LINE, "emissions.CO2#2") and len(bk(LONG, "results.gas.CO2.mass")) <= 200
    call("DELETE", f"{BASE}/{eid}/comments/{first['id']}", "a_member")
    assert counts(eid)["activity"] == 1
    # another engagement's notes do not count here
    other = create()["id"]
    assert counts(other)["activity"] == 0


def test_the_counts_cost_one_query_for_the_line(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import comment_service

    eid = create()["id"]
    notes(eid)
    notes(eid, bk(LINE, "results.gas_total"), "two")
    statements: list[str] = []
    real = comment_service.box_note_counts

    async def spy(db: Any, engagement_id: Any, line_key: str) -> dict[str, int]:
        from sqlalchemy import event

        sync = db.sync_session.get_bind()
        record = lambda conn, cursor, statement, *a: statements.append(statement)  # noqa: E731
        event.listen(sync, "before_cursor_execute", record)
        try:
            return await real(db, engagement_id, line_key)
        finally:
            event.remove(sync, "before_cursor_execute", record)

    monkeypatch.setattr(comment_service, "box_note_counts", spy)
    assert counts(eid)["activity"] == 1  # six boxes, two with notes
    assert len(statements) == 1 and "engagement_comments" in statements[0]


def test_a_locked_or_untraceable_line_takes_no_note() -> None:
    eid = create()["id"]
    locked = notes(eid, bk(LOCKED, "activity"))
    assert (locked.status_code, locked.json()) == (409, {"detail": "category_locked"})
    untraceable = notes(eid, bk("s1:stationary:untraceable:f", "activity"))
    assert (untraceable.status_code, untraceable.json()) == (404, {"detail": "calc_box_not_found"})
    assert asyncio.run(_admin("SELECT count(*) AS n FROM engagement_comments"))[0]["n"] == 0


def test_a_locked_line_keeps_the_notes_it_had_and_the_trace_is_not_changed() -> None:
    eid = create()["id"]
    plain = call("GET", f"{BASE}/{eid}/recalculation/lines/{LINE}/trace", "a_member").json()["trace"]
    stripped = copy.deepcopy(plain)
    stripped.pop("company_values", None)  # BE-11c: the company column, added by the trace endpoint (display only)
    assert set(stripped.pop("box_notes")) == {"method", "step3"}  # the threads of the boxes that are no block (PRO-112)
    assert stripped.pop("unplaced_notes") == []  # G2: the notes on boxes no longer shown (none here)
    for step in stripped["steps"]:
        for block in step["blocks"]:
            del block["notes_count"], block["notes_key"]
    assert stripped == trace(LINE)  # only notes_count, notes_key, unplaced_notes and company_values were added


def test_every_block_carries_the_key_to_post_and_it_works_as_given() -> None:
    eid = create()["id"]
    got = call("GET", f"{BASE}/{eid}/recalculation/lines/{LINE}/trace", "a_member").json()["trace"]
    blocks = [b for s in got["steps"] for b in s["blocks"]]
    assert [b["id"] for b in blocks] == BLOCKS and all(b["notes_key"] == bk(LINE, b["id"]) for b in blocks)
    for block in blocks:
        assert notes(eid, block["notes_key"], f"on {block['id']}").status_code == 201
    assert set(counts(eid).values()) == {1}


def test_the_escaping_is_one_to_one() -> None:
    ids = ["a#2", "a-232", "a-23", "a%232", "x..y", "x.-2ey", "x.", "x-2e-2e", "é", "-", "-2d", "a b", "a_b", "a/b"]
    keys = [comment_service.box_key(LINE, i) for i in ids]
    assert len(set(keys)) == len(ids)
    for key in keys:
        assert key is not None and comment_service.TARGET_KEY.fullmatch(key) and ".." not in key
    assert comment_service.box_key(LINE, "z" * 200) is None  # does not fit: the block takes no notes


def test_a_create_does_not_run_the_full_engine_once_the_trace_was_read(monkeypatch: pytest.MonkeyPatch) -> None:
    eid = create()["id"]
    call("GET", f"{BASE}/{eid}/recalculation/lines/{LINE}/trace", "a_member")
    assert len(CALLS) == 1
    for n in range(3):
        assert notes(eid, bk(LINE, "activity"), f"note {n}").status_code == 201
    assert len(CALLS) == 1  # the boxes the trace run kept answered all three
    # a cold index runs it once, then keeps it
    comment_service.BOX_INDEX.clear()
    assert notes(eid, bk(LINE, "conversion")).status_code == 201 and len(CALLS) == 2
    assert notes(eid, bk(LINE, "conversion"), "again").status_code == 201 and len(CALLS) == 2


def test_a_double_submit_and_a_bad_shape_cost_no_lookup() -> None:
    eid = create()["id"]
    assert notes(eid).status_code == 201 and len(CALLS) == 1
    CALLS.clear()
    comment_service.BOX_INDEX.clear()
    assert notes(eid).status_code == 200 and CALLS == []  # the double-submit answer comes first
    assert notes(eid, "nope").status_code == 422 and CALLS == []


def test_creates_are_rate_limited_per_person_with_a_coded_429(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(comment_service, "CREATE_PER_HOUR", 2)
    eid = create()["id"]
    assert [notes(eid, bk(LINE, "activity"), f"n{n}").status_code for n in range(2)] == [201, 201]
    refused = notes(eid, bk(LINE, "activity"), "n2")
    assert (refused.status_code, refused.json()) == (429, {"detail": "too_many_comments"})
    assert refused.headers["retry-after"] == "60"
    assert call("GET", f"{BASE}/{eid}/comments", "a_member").json()["total"] == 2
