"""PRO-42 and PRO-39 through the real app and Postgres: edit and revert on one field of each kind, fixed and row.

The rules themselves are proved on every field in ``tests/services/test_methodology_edit_revert_every_field.py``;
this runs a sample (the first catalog field of each kind, and one row of each row group) through the routes, the
stored record and the audit trail. The sample is picked from the catalog, so a new kind is picked up here too.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.services import methodology_review as rules
from backend.tests.db.test_engagements import create, pytestmark, seeded  # noqa: F401 - `seeded` is autouse
from backend.tests.db.test_methodology_review import act, add_row, events, record, suggest
from backend.tests.services.test_methodology_edit_revert_every_field import GENERATORS

FIRST_OF_KIND: dict[str, str] = {}
for _field in rules.CATALOG:
    FIRST_OF_KIND.setdefault(_field["kind"], _field["field_id"])

# The sample also holds the odd ones out: a multiselect with free additions, and the year field.
SAMPLE = [pytest.param(("fixed", field_id), id=f"{kind}:{field_id}") for kind, field_id in FIRST_OF_KIND.items()]
SAMPLE += [pytest.param(("fixed", "calculation:source_records"), id="multiselect-free:calculation:source_records"),
           pytest.param(("fixed", "base_year:year"), id="year:base_year:year")]
SAMPLE += [pytest.param(("row", group), id=f"row:{group}") for group in rules.ROW_GROUPS]


def _target(engagement_id: str, sample: tuple[str, str]) -> tuple[str, dict[str, Any]]:
    kind, name = sample
    field_id = add_row(engagement_id, name).json()["field"]["field_id"] if kind == "row" else name
    definition = rules.catalog_field(field_id) or rules.row_field(field_id)
    assert definition is not None
    return field_id, definition


def test_sample_covers_every_catalog_kind() -> None:
    assert set(FIRST_OF_KIND) == {f["kind"] for f in rules.CATALOG}
    assert set(FIRST_OF_KIND) <= set(GENERATORS)


@pytest.mark.parametrize("sample", SAMPLE)
def test_edit_then_revert_through_the_routes(sample: tuple[str, str]) -> None:
    eid = create()["id"]
    field_id, field = _target(eid, sample)
    first, second = GENERATORS[field["kind"]](field)
    cleaned = {k: rules.validate_value(field, v, max_year=2024) for k, v in (("a", first), ("b", second))}
    is_row = sample[0] == "row"

    # PRO-42: edit with a valid value saves it, with who and when.
    edited = act(eid, field_id, "edit", {"value": first})
    assert edited.status_code == 200, edited.text
    decision = edited.json()["decision"]
    assert (decision["status"], decision["value"]) == ("edited", cleaned["a"])
    assert decision["by"]["login"] == "member@acme.test" and decision["at"].endswith("Z")
    stored = record(eid, field_id)
    assert stored["decision"] == decision
    assert stored["history"][-1]["action"] == "edit" and stored["history"][-1]["by"]["login"] == "member@acme.test"

    # Editing again over an earlier edit works the same way, and an earlier decision is kept for Revert.
    assert act(eid, field_id, "edit", {"value": second}, token="a_admin").json()["decision"]["value"] == cleaned["b"]

    # PRO-39: revert goes back to the previous value and the history says so.
    back = act(eid, field_id, "revert")
    assert back.status_code == 200, back.text
    assert (back.json()["decision"]["status"], back.json()["decision"]["value"]) == ("edited", cleaned["a"])
    assert back.json()["history"][-1]["action"] == "revert" and back.json()["history"][-1]["restored"] == "previous"

    # Reverting again goes back to before the first edit: empty (a row's blank value), as nothing was suggested.
    empty = act(eid, field_id, "revert")
    assert empty.status_code == 200, empty.text
    assert empty.json()["decision"]["status"] == "pending"
    assert empty.json()["decision"]["value"] == (rules.blank_value(field_id) if is_row else None)
    assert empty.json()["history"][-1]["restored"] == "empty"

    # Nothing left to revert: the existing sentence, and nothing is written.
    before = events()
    refused = act(eid, field_id, "revert")
    assert refused.status_code == 409
    assert refused.json()["detail"] == f"'{field['label']}' is already pending, so there is nothing to revert."
    assert events() == before

    # The audit trail has each action, and the reverts say what they restored (never the value).
    metadata = [json.loads(r["metadata"]) for r in events() if json.loads(r["metadata"])["field_id"] == field_id]
    assert [(x["action"], x.get("restored")) for x in metadata if x["action"] != "add_row"] == [
        ("edit", None), ("edit", None), ("revert", "previous"), ("revert", "empty")]


@pytest.mark.parametrize("sample", [p for p in SAMPLE if p.values[0][0] == "fixed"])
def test_edit_an_accepted_value_and_revert_to_the_suggestion(sample: tuple[str, str]) -> None:
    eid = create()["id"]
    field_id, field = _target(eid, sample)
    first, second = GENERATORS[field["kind"]](field)
    suggest(eid, field_id, {"value": first, "quote": "q", "document_id": "d", "file_name": "r.pdf",
                            "source_reference": "p. 4", "origin": "ai", "request_id": "r",
                            "suggested_at": "2026-11-11T09:00:00.000Z"})

    accepted = act(eid, field_id, "accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["decision"]["status"] == "accepted"
    edited = act(eid, field_id, "edit", {"value": second})  # works as today
    assert edited.status_code == 200, edited.text
    assert edited.json()["decision"]["status"] == "edited"

    back = act(eid, field_id, "revert")
    assert back.json()["decision"]["status"] == "accepted"
    assert back.json()["history"][-1]["restored"] == "previous"
    pending = act(eid, field_id, "revert")
    assert pending.json()["decision"]["status"] == "pending"
    assert pending.json()["history"][-1]["restored"] == "detected"  # nothing earlier: the suggestion, still there
    assert pending.json()["suggestion"]["value"] == first
