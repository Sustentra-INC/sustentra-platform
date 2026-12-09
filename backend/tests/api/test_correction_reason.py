"""E8 (R34): a correction through the review PUT needs a reason only when it replaces a value the field already has, by
the highlighter's rule (the reading has a non-blank value, or an accepted or edited decision stands on it). Filling a
field the read left empty keeps the note optional. Rejected still needs its reason (400); a control character is
``note_invalid``. In-memory stores; fictional data."""

from __future__ import annotations

from typing import Any

import pytest

from backend.tests.api.test_review_bulk import _item, env  # noqa: F401 - the fixture, reused by name

URL = "/v1/evidence/EV-1/fields/activity_quantity/review"
READ_VALUE = 49740


def _put(env: dict[str, Any], item: dict[str, Any], decision: str = "edited", **extra: Any) -> Any:  # noqa: F811
    body = {"candidate": item, "decision": decision, **extra}
    if decision == "edited":
        body.setdefault("reviewed_value", 49470)
        body.setdefault("reviewed_unit", "MMBtu")
    return env["client"].put(URL, json=body)


def _stored(env: dict[str, Any]) -> int:  # noqa: F811
    return len(env["client"].get("/v1/documents/D/reviews").json())


def _read(env: dict[str, Any], value: Any) -> dict[str, Any]:  # noqa: F811
    item = _item("D", "activity_quantity", value, unit="MMBtu")
    env["add"]("D", [item])
    return item


def test_an_edit_over_a_read_value_needs_a_reason_and_keeps_the_read_value(env) -> None:  # noqa: F811
    item = _read(env, READ_VALUE)
    for missing in ({}, {"reviewer_note": None}, {"reviewer_note": ""}, {"reviewer_note": "   \t "}):
        refused = _put(env, item, **missing)
        assert (refused.status_code, refused.json()) == (422, {"detail": "reason_required"}), missing
    assert _stored(env) == 0  # nothing was stored
    saved = _put(env, item, reviewer_note="  Meter read twice, bill shows 49,470  ")
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["reviewed_value"] == 49470 and body["reviewer_note"] == "Meter read twice, bill shows 49,470"
    assert body["candidate_snapshot"]["normalized_value"] == READ_VALUE  # the extracted value stays on record


@pytest.mark.parametrize("note", [
    "​", "﻿", "⁠", "‎", "᠎", "ㅤ", "ᅟ", "ᅠ", "ﾠ",
    " ", " ", " ", " ", " ​​﻿ "])
def test_an_invisible_only_reason_is_no_reason_on_a_read_value(env, note) -> None:  # noqa: F811
    item = _read(env, READ_VALUE)
    refused = _put(env, item, reviewer_note=note)
    assert (refused.status_code, refused.json()) == (422, {"detail": "reason_required"})
    assert _stored(env) == 0


def test_an_edit_over_an_earlier_edit_needs_a_reason_too(env) -> None:  # noqa: F811
    item = _read(env, None)  # the read has no value: the first fill needs no reason ...
    assert _put(env, item, reviewed_value=100).status_code == 200
    again = _put(env, item, reviewed_value=120)  # ... but now a decision stands on the value
    assert (again.status_code, again.json()) == (422, {"detail": "reason_required"})
    assert _put(env, item, reviewed_value=120, reviewer_note="Credit note applied").status_code == 200


def test_an_edit_over_an_accepted_value_needs_a_reason(env) -> None:  # noqa: F811
    item = _read(env, READ_VALUE)
    assert _put(env, item, "accepted").status_code == 200
    assert _put(env, item, reviewed_value=1).status_code == 422


@pytest.mark.parametrize("empty", [None, "", "   "])
def test_an_edit_on_an_empty_reading_needs_no_reason(env, empty) -> None:  # noqa: F811
    item = _read(env, empty)
    saved = _put(env, item)
    assert saved.status_code == 200, saved.text
    assert saved.json()["reviewed_value"] == 49470 and saved.json()["reviewer_note"] is None


def test_an_invisible_note_on_an_empty_reading_is_just_no_note(env) -> None:  # noqa: F811
    item = _read(env, None)
    saved = _put(env, item, reviewer_note="​")
    assert saved.status_code == 200 and saved.json()["reviewer_note"] is None


def test_a_reject_still_needs_its_reason_as_before(env) -> None:  # noqa: F811
    for empty in (None, READ_VALUE):
        item = _read(env, empty)
        for note in ({}, {"reviewer_note": "​"}):
            refused = _put(env, item, "rejected", **note)
            assert (refused.status_code, refused.json()) == (
                400, {"detail": "Say why the value is rejected: a reason is required."})
    assert _stored(env) == 0


@pytest.mark.parametrize("note", ["ok\x00", "\x00", "a\x01b", "a\x7fb", "a\u0085b", "a\x1bb"])
def test_a_control_character_is_note_invalid_everywhere(env, note) -> None:  # noqa: F811
    for empty in (None, READ_VALUE):
        item = _read(env, empty)
        for decision in ("edited", "rejected", "accepted"):
            refused = _put(env, item, decision, reviewer_note=note)
            assert (refused.status_code, refused.json()) == (422, {"detail": "note_invalid"}), (decision, note)
    assert _stored(env) == 0


def test_a_reason_keeps_its_newline_and_tab_and_is_capped_at_1000(env) -> None:  # noqa: F811
    item = _read(env, READ_VALUE)
    saved = _put(env, item, reviewer_note="\u200bok\u200b\nline two\tend")
    assert saved.status_code == 200 and saved.json()["reviewer_note"] == "\u200bok\u200b\nline two\tend"
    assert _put(env, item, reviewer_note="r" * 1000).status_code == 200
    assert _put(env, item, reviewer_note="r" * 1001).status_code == 422


def _basis(env: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    item = _item("D", "quantity_basis", "primary")
    env["add"]("D", [item])
    return item


def _put_basis(env: dict[str, Any], item: dict[str, Any], **extra: Any) -> Any:  # noqa: F811
    return env["client"].put("/v1/evidence/EV-1/fields/quantity_basis/review", json={
        "candidate": item, "decision": "edited", "reviewed_value": "alternate", **extra})


def test_choosing_which_printed_quantity_counts_needs_no_reason(env) -> None:  # noqa: F811
    """E8 follow-up: quantity_basis is a choice between two printed values, not a correction of a misread one."""

    item = _basis(env)
    saved = _put_basis(env, item)
    assert saved.status_code == 200, saved.text
    assert saved.json()["reviewed_value"] == "alternate" and saved.json()["reviewer_note"] is None
    assert _put_basis(env, item, reviewed_value="primary").status_code == 200  # over its own earlier choice too
    kept = _put_basis(env, item, reviewer_note="  The bill bills in therms  ")
    assert kept.status_code == 200 and kept.json()["reviewer_note"] == "The bill bills in therms"


def test_every_other_field_still_needs_the_reason_over_a_read_value(env) -> None:  # noqa: F811
    item = _read(env, READ_VALUE)
    refused = _put(env, item)
    assert (refused.status_code, refused.json()) == (422, {"detail": "reason_required"})
    from backend.app.api.reviews import REASON_EXEMPT_FIELDS

    assert REASON_EXEMPT_FIELDS == {"quantity_basis"}


@pytest.mark.parametrize("note", ["ok\x00", "\x00", "a\x01b", "a\x1bb"])
def test_quantity_basis_still_cleans_its_note(env, note) -> None:  # noqa: F811
    item = _basis(env)
    refused = _put_basis(env, item, reviewer_note=note)
    assert (refused.status_code, refused.json()) == (422, {"detail": "note_invalid"})
    assert _stored(env) == 0
