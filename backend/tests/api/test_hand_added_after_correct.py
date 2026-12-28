"""PRO-138 follow-up: a value added by hand and then decided on through the review route keeps what made it hand-added,
so the page, which builds its card from those markers, still shows what is counted. Fictional data only.

Hand-worked: January 100 + February 120 MMBtu read; March, added by hand, 80. At 53.06 kg CO2 per MMBtu the totals are
220 -> 11.6732 t, 300 -> 15.918 t, 310 -> 16.4486 t.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.services.review_bulk_service import candidate_of
from backend.tests.added_values_support import DOCUMENT, EVIDENCE, gas_bill_items
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_added_values import (  # noqa: F401
    MISSED,
    PAGE,
    URL,
    Env,
    _add_record,
    _co2,
    _statement,
    add,
    client,
    env,
)

MARKERS = ("reviewer_entered", "added_by_reviewer", "added_record", "entered_group", "reviewed_location")
NONE, ADDED, CORRECTED = 11.6732, 15.918, 16.4486


@pytest.fixture
def march(env: Env, client: TestClient) -> dict:  # noqa: F811
    """The decision that added March's quantity (80), with a place on page 1."""

    _statement(env)
    first = _add_record(client, MISSED)[1]
    record = first["added_record"]
    return client.post(URL, json={"field_name": "activity_quantity", "record": record, "value": "80", "unit": "MMBtu",
                                  "location": PAGE, "note": "where it is"}).json()


def put(client: TestClient, added: dict, decision: str = "edited", value: str | None = None) -> Any:  # noqa: F811
    body: dict[str, Any] = {"candidate": added["candidate_snapshot"], "decision": decision, "reviewer_note": "checked"}
    if value is not None:
        body |= {"reviewed_value": value, "reviewed_unit": "MMBtu"}
    return client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review", json=body)


def listed(client: TestClient, added: dict) -> list[dict]:  # noqa: F811
    rows = client.get(f"/v1/documents/{DOCUMENT}/reviews").json()
    return [d for d in rows if d["candidate_id"] == added["candidate_id"]]


def shown(client: TestClient, added: dict) -> dict:  # noqa: F811
    live = [d for d in listed(client, added) if d["live"]]
    assert len(live) == 1, live
    return live[0]


def markers(decision: dict) -> dict:
    return {k: decision[k] for k in MARKERS}


def test_a_correction_keeps_the_markers_however_often(env: Env, client: TestClient, march: dict) -> None:  # noqa: F811
    for value, total in (("90", CORRECTED), ("80", ADDED), ("90", CORRECTED)):
        saved = put(client, march, value=value).json()
        assert markers(saved) == markers(march) and markers(shown(client, march)) == markers(march)
        assert round(_co2(env), 4) == total
        assert env.events[-1]["event_type"] == "review_value_edited"  # a Correct, not another adding


def test_rejected_accepted_and_corrected_again(env: Env, client: TestClient, march: dict) -> None:  # noqa: F811
    put(client, march, value="90")
    for decision, value, total in (("rejected", None, NONE), ("edited", "90", CORRECTED), ("rejected", None, NONE),
                                   ("accepted", None, ADDED)):  # accepted: the value as first entered
        assert put(client, march, decision, value).status_code == 200
        assert markers(shown(client, march)) == markers(march)
        assert round(_co2(env), 4) == total
    assert shown(client, march)["reviewed_value"] == 80.0


def test_removed_stays_gone(env: Env, client: TestClient) -> None:  # noqa: F811
    _statement(env)
    added = _add_record(client, MISSED)[1]
    put(client, added, value="90")
    put(client, added, "rejected")
    put(client, added, value="90")
    assert client.delete(f"{URL}/{shown(client, added)['review_decision_id']}").status_code == 200
    assert not [d for d in listed(client, added) if d["live"]]
    assert round(_co2(env), 4) == NONE
    late = put(client, added, value="95")  # a page still showing the card
    assert late.status_code == 404
    assert round(_co2(env), 4) == NONE and not [d for d in listed(client, added) if d["live"]]


def test_a_later_highlight_and_its_corrections_go_together(env: Env, client: TestClient, march: dict) -> None:  # noqa: F811
    put(client, march, value="90")
    assert client.delete(f"{URL}/{shown(client, march)['review_decision_id']}").status_code == 200
    assert shown(client, march)["reviewed_value"] == 80.0 and round(_co2(env), 4) == ADDED  # as first added
    assert client.delete(f"{URL}/{shown(client, march)['review_decision_id']}").status_code == 200
    assert not [d for d in listed(client, march) if d["live"]] and round(_co2(env), 4) == NONE


def test_one_remove_takes_a_value_and_its_corrections(env: Env, client: TestClient) -> None:  # noqa: F811
    _statement(env)
    added = _add_record(client, MISSED)[1]
    put(client, added, value="90")
    put(client, added, value="95")
    assert client.delete(f"{URL}/{shown(client, added)['review_decision_id']}").status_code == 200
    assert not [d for d in listed(client, added) if d["live"]]
    assert round(_co2(env), 4) == NONE


def test_two_people(env: Env, client: TestClient, march: dict, act_as: Any) -> None:  # noqa: F811
    put(client, march, value="90")
    act_as("org_admin", ORG_A)
    assert put(client, march, value="95").status_code == 200
    seen = shown(client, march)
    assert markers(seen) == markers(march) and seen["reviewer_id"].startswith("org_admin")
    assert client.delete(f"{URL}/{march['review_decision_id']}").status_code == 200  # the first person's older page
    assert shown(client, march)["reviewed_value"] == 80.0  # their highlight and its corrections went, not the adding


def test_a_read_again_after_the_correction(env: Env, client: TestClient, march: dict) -> None:  # noqa: F811
    put(client, march, value="90")
    env.read(env.store.results[DOCUMENT][-1]["items"])
    assert markers(shown(client, march)) == markers(march)
    assert round(_co2(env), 4) == CORRECTED


def test_a_decision_stored_without_the_markers_shows_them_and_can_be_removed(
        env: Env, client: TestClient, march: dict) -> None:  # noqa: F811
    for decision, value in (("edited", "90"), ("rejected", None), ("edited", "90")):  # as saved before this change
        env.service.submit_decision(march["candidate_snapshot"], decision, "member@example.com", value,
                                    "MMBtu" if value else None, "checked", str(ORG_A))
    stored = [dict(d) for d in env.saved()]
    assert markers(shown(client, march)) == markers(march)
    latest = client.get(f"/v1/candidates/{march['candidate_id']}/reviews/latest").json()
    assert markers(latest) == markers(march)
    by_evidence = client.get(f"/v1/evidence/{EVIDENCE}/reviews").json()
    assert all(markers(d) == markers(march) for d in by_evidence
               if d["candidate_id"] == march["candidate_id"] and d["live"])
    assert env.saved() == stored and round(_co2(env), 4) == CORRECTED  # read only: nothing rewritten
    assert client.delete(f"{URL}/{shown(client, march)['review_decision_id']}").status_code == 200
    # the highlight and its corrections went; the rejection stands on the value as first added, as it would today
    assert shown(client, march)["decision"] == "rejected" and round(_co2(env), 4) == NONE
    original = next(d for d in listed(client, march) if d["decision"] == "edited" and "removed_by_decision_id" not in d)
    assert client.delete(f"{URL}/{original['review_decision_id']}").status_code == 200
    assert round(_co2(env), 4) == NONE and not [d for d in listed(client, march) if d["live"]]


def test_a_correction_of_a_stored_one_takes_the_markers_up_again(env: Env, client: TestClient, march: dict) -> None:  # noqa: F811
    env.service.submit_decision(march["candidate_snapshot"], "edited", "member@example.com", "90", "MMBtu", "old",
                                str(ORG_A))
    assert markers(put(client, march, value="85").json()) == markers(march)
    assert env.saved()[-1]["reviewer_entered"] is True


def test_a_read_value_gets_no_markers(env: Env, client: TestClient) -> None:  # noqa: F811
    items = gas_bill_items(103.7, plant="Kansas City Plant")
    env.read(items)
    claimed = {**candidate_of(items[1]), "validation_flags": ["added_by_reviewer"]}
    saved = client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review", json={
        "candidate": claimed, "decision": "edited", "reviewed_value": "104", "reviewed_unit": "MMBtu",
        "reviewer_note": "n", "reviewer_entered": True, "added_by_reviewer": True}).json()
    assert saved["reviewer_entered"] is False and saved["added_by_reviewer"] is False
