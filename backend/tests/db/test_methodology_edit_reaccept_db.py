"""MVP-436 through the real app and Postgres (Claire, 9 Dec): all seven gases always show; an edit removes acceptance
and the calculation uses the default until it is accepted again; the "edited" marker stays; the box Accept re-accepts
edited fields; Revert keeps the marker right.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.tests.db.test_engagements import BASE, call, create, pytestmark, seeded  # noqa: F401 - `seeded` is autouse
from backend.tests.db.test_methodology_review import act, no_known_values, record, review  # noqa: F401 - autouse fixture

AR6 = {"set": "AR6", "horizon": "100-year"}
NOT_SET = "GWP set not accepted in Methodology review"
GASES = [f"gas:{g}" for g in ("co2", "ch4", "n2o", "hfcs", "pfcs", "sf6", "nf3")]
SCOPE1 = ["category:scope1:stationary", "category:scope1:mobile", "category:scope1:process", "category:scope1:fugitive"]


def results(eid: str) -> dict[str, Any]:
    return call("GET", f"{BASE}/{eid}/recalculation", "a_member").json()


def test_all_seven_gases_show_on_an_empty_page_as_must_appear_rows() -> None:
    eid = create()["id"]
    body = review(eid).json()
    shown = {f["field_id"]: f["shown"] for f in body["fields"]}
    assert all(shown[g] is True for g in GASES)
    defs = {c["field_id"]: c for c in body["catalog"] if c["field_id"].startswith("gas:")}
    assert list(defs) == GASES and all(d["required"] is True and "shown_with_any" not in d for d in defs.values())
    assert all("shown_with_any" not in c for c in body["catalog"])  # the mechanism is gone from the catalog


@pytest.mark.methodology_gate  # as production: nothing attached for an engagement with nothing accepted
def test_an_edit_leaves_the_field_unaccepted_and_the_calculation_without_it_until_it_is_accepted_again() -> None:
    eid = create()["id"]
    assert results(eid)["gwp_label"] == NOT_SET
    first = act(eid, "gwp", "edit", {"value": AR6})
    assert first.status_code == 200 and first.json()["decision"]["status"] == "edited"
    assert results(eid)["gwp_set"] is None and results(eid)["gwp_label"] == NOT_SET  # waiting: contributes nothing
    accepted = act(eid, "gwp", "accept")
    assert accepted.status_code == 200
    decision = accepted.json()["decision"]
    assert decision["status"] == "accepted" and decision["value"] == AR6 and decision["edited"] is True
    assert results(eid)["gwp_set"] == "AR6" and results(eid)["gwp_label"] == "AR6 · 100-year (Methodology review)"
    # a second edit of an accepted field removes the acceptance again, and the marker stays after the next accept
    again = act(eid, "gwp", "edit", {"value": {"set": "AR4", "horizon": "100-year"}})
    assert again.json()["decision"]["status"] == "edited"
    assert results(eid)["gwp_label"] == NOT_SET
    assert act(eid, "gwp", "accept").json()["decision"]["edited"] is True
    assert act(eid, "gwp", "accept").status_code == 409  # accepted already


def test_a_re_accepted_edit_is_in_force_everywhere_and_the_marker_stays_through_the_history() -> None:
    eid = create()["id"]
    assert act(eid, "category:scope1:mobile", "edit", {"value": "Yes"}).status_code == 200
    accepted = act(eid, "category:scope1:mobile", "accept").json()
    assert accepted["decision"]["status"] == "accepted" and accepted["decision"]["edited"] is True
    assert [e["action"] for e in accepted["history"]] == ["edit", "accept"]
    assert record(eid, "category:scope1:mobile")["decision"]["edited"] is True  # what GET returns for the frontend marker


def test_revert_keeps_the_edited_flag_correct_at_every_step() -> None:
    eid = create()["id"]
    f = "category:scope1:process"
    assert act(eid, f, "edit", {"value": "No"}).status_code == 200
    assert act(eid, f, "accept").status_code == 200  # accepted, edited: true
    assert act(eid, f, "edit", {"value": "Yes"}).status_code == 200
    back = act(eid, f, "revert").json()["decision"]  # the accepted "No", which carried the marker
    assert back["status"] == "accepted" and back["value"] == "No" and back["edited"] is True
    back = act(eid, f, "revert").json()["decision"]  # the first edit, still waiting
    assert back["status"] == "edited" and back["value"] == "No"
    pending = act(eid, f, "revert").json()["decision"]  # nothing before it: pending, no marker
    assert pending["status"] == "pending" and "edited" not in pending
    # an acceptance that was never edited has no marker after a revert either
    other = create()["id"]
    from backend.tests.db.test_methodology_review import SUGGESTION, suggest
    suggest(other, f, {**SUGGESTION, "value": "Yes"})
    assert act(other, f, "accept").json()["decision"].get("edited") is None
    assert act(other, f, "edit", {"value": "No"}).status_code == 200
    restored = act(other, f, "revert").json()["decision"]
    assert restored["status"] == "accepted" and restored["value"] == "Yes" and "edited" not in restored


def test_the_box_accept_re_accepts_edited_fields_and_skips_only_the_already_accepted() -> None:
    eid = create()["id"]
    from backend.tests.db.test_methodology_review import SUGGESTION, suggest
    for field_id in SCOPE1:
        suggest(eid, field_id, {**SUGGESTION, "value": "Yes"})
    assert act(eid, SCOPE1[1], "edit", {"value": "No"}).status_code == 200  # edited, waiting
    assert act(eid, SCOPE1[2], "accept").status_code == 200  # accepted already
    done = call("POST", f"{BASE}/{eid}/methodology-review/boxes/scope1/accept", "a_member")
    assert done.status_code == 200, done.text
    body = done.json()
    assert sorted(body["accepted"]) == sorted([SCOPE1[0], SCOPE1[1], SCOPE1[3]])
    assert [s["field_id"] for s in body["skipped"] if s["code"] == "already_decided"] == [SCOPE1[2]]
    edited = record(eid, SCOPE1[1])["decision"]
    assert edited["status"] == "accepted" and edited["value"] == "No" and edited["edited"] is True  # the edited value is kept
    assert record(eid, SCOPE1[0])["decision"].get("edited") is None  # a plain suggestion has no marker
