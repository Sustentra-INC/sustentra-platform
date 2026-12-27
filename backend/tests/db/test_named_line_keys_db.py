"""PRO-97: the key of a line a reviewer names is its own for good, through the real routes."""

from __future__ import annotations

from backend.tests.db.test_engagements import BASE, call
from backend.tests.db.test_evidence_actions import FakeStore, make_engagement, path, seeded, store  # noqa: F401


def _add(engagement_id: str, label: str, category: str = "stationary", level2: str = "Propane"):
    return call("POST", path(engagement_id, "evidence-lines"), "a_member",
                {"category": category, "level2_label": level2, "anchor_kind": "custom", "label": label})


def _settings(engagement_id: str) -> dict:
    return call("GET", f"{BASE}/{engagement_id}", "a_member").json()["settings"]


def test_a_renamed_or_deleted_lines_key_is_never_given_out_again(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement(store)
    first = _add(engagement_id, "Boiler").json()["line"]["key"]
    assert first == "s1:stationary:propane:own-boiler"
    assert _add(engagement_id, "boiler").status_code == 409  # the label is taken, however it is written
    line = path(engagement_id, f"evidence-lines/{first}")
    assert call("PATCH", line, "a_member", {"label": "Kitchen"}).status_code == 200
    second = _add(engagement_id, "Boiler")
    assert second.status_code == 201
    assert second.json()["line"]["key"] == f"{first}-2"
    assert call("PATCH", line, "a_member", {"label": "Boiler"}).status_code == 409  # shown on the other line
    assert call("PATCH", line, "a_member", {"label": "a\x00b"}).status_code == 422
    assert call("DELETE", line, "a_member").status_code == 200
    assert _settings(engagement_id)["retiredLineKeys"] == [first]
    third = _add(engagement_id, "Burner").json()["line"]["key"]
    assert third == "s1:stationary:propane:own-burner"
    again = _add(engagement_id, "Kitchen")
    assert again.status_code == 201 and again.json()["line"]["key"] == "s1:stationary:propane:own-kitchen"
    # a settings save never writes or drops what is retired
    saved = call("PATCH", f"{BASE}/{engagement_id}", "a_member",
                 {"settings": {"facilities": _settings(engagement_id)["facilities"], "retiredLineKeys": []}})
    assert saved.status_code == 200
    assert _settings(engagement_id)["retiredLineKeys"] == [first]
    # deleting the fuel retires its lines' keys too
    gone = call("DELETE", path(engagement_id, "evidence-fuels/stationary/propane"), "a_member")
    assert gone.status_code == 200, gone.text
    assert f"{first}-2" in _settings(engagement_id)["retiredLineKeys"]
