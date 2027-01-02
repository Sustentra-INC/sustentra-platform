"""Methodology review: sizes, null characters, suggestions and reverting added rows (pure)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from backend.app.services import methodology_review as m
from backend.app.services.request_service import Actor
from backend.app.services.workpaper_item_service import MAX_PAYLOAD_BYTES, payload_size

ACTOR = Actor(user_id="u1", name="Ada Admin", login="ada@acme.test")
NOW = datetime(2026, 11, 11, 9, 30, tzinfo=UTC)
SUGGESTION = {"value": "Yes", "quote": "q", "document_id": "d", "file_name": "r.pdf", "source_reference": "p. 4",
              "origin": "ai", "model": "m", "request_id": "r", "suggested_at": "2026-11-11T09:00:00.000Z"}


def field(field_id: str) -> dict:
    found = m.catalog_field(field_id)
    assert found is not None
    return found


def test_text_with_a_null_character_is_refused() -> None:
    with pytest.raises(m.MethodologyInvalid, match="null character"):
        m.validate_value(field("exclusion:boundary"), "a\x00b")
    with pytest.raises(m.MethodologyInvalid):
        m.validate_value(m.row_field("entity:abcd1234"), {  # type: ignore[arg-type]
            "name": "a\x00", "facilities": [], "equity_share_pct": 1, "financial_control": 1,
            "included": "Yes"})


def test_payload_size_counts_utf8_bytes() -> None:
    assert payload_size({"a": "é"}) == len('{"a": "é"}'.encode())
    assert payload_size({"a": "😀"}) == len('{"a": "😀"}'.encode())


def test_with_suggestion_sets_only_the_suggestion_and_validates_it() -> None:
    f = field("category:scope1:stationary")
    decided = m.edit(m.new_record(f["field_id"]), f, "No", ACTOR, NOW)
    proposed = m.with_suggestion(decided, f, {**SUGGESTION, "value": "Yes"})
    assert proposed["suggestion"]["value"] == "Yes"
    assert proposed["decision"] == decided["decision"] and proposed["history"] == decided["history"]
    assert decided["suggestion"] is None
    with pytest.raises(m.MethodologyInvalid):
        m.with_suggestion(decided, f, {**SUGGESTION, "value": "Maybe"})


def test_a_worst_case_record_fits_and_history_is_trimmed_to_make_room() -> None:
    f = field("calculation:approach")
    big = "😀" * m.MAX_TEXT  # 4 bytes per character
    record = {**m.new_record(f["field_id"]), "suggestion": {**SUGGESTION, "value": big, "quote": "😀" * 1000}}
    for _ in range(80):
        record = m.edit(record, f, big, ACTOR, NOW)
        assert payload_size(record) <= MAX_PAYLOAD_BYTES
    assert 0 < len(record["history"]) <= m.MAX_HISTORY
    # the previous value was too large to keep: Revert says so (409) instead of quietly going somewhere else
    assert record.get("previous_lost") is True and "value_history" not in record
    with pytest.raises(m.MethodologyConflict, match=r"can no longer be restored \(it was too large to keep\)\. Edit the value instead\."):
        m.revert(record, f, ACTOR, NOW)
    small = m.edit(record, f, "short", ACTOR, NOW)  # a new decision whose predecessor does fit clears the flag
    assert small.get("previous_lost") is not True or "value_history" not in small


def test_history_keeps_only_the_newest_50_events() -> None:
    f = field("exclusion:boundary")
    record = m.new_record("exclusion:boundary")
    for n in range(70):
        record = m.edit(record, f, f"p{n}", ACTOR, NOW)
    assert len(record["history"]) == 50 and record["history"][-1]["to"] == "p69"


def test_the_largest_entity_value_fits_twice_with_a_quote() -> None:
    entity = m.row_field("entity:abcd1234")
    value = {"name": "😀" * 200, "facilities": ["😀" * m.MAX_FACILITY] * m.MAX_FACILITIES,
             "equity_share_pct": 100, "financial_control": 100, "included": "Yes"}
    record = {**m.new_row("entity:abcd1234", ACTOR, NOW),
              "suggestion": {**SUGGESTION, "value": value, "quote": "😀" * 1000}}
    edited = m.edit(record, entity, value, ACTOR, NOW)  # type: ignore[arg-type]
    assert payload_size(edited) <= MAX_PAYLOAD_BYTES


def test_reverting_an_added_row_restores_the_blank_value() -> None:
    row = m.new_row("factor:scope2:abcd1234", ACTOR, NOW)
    definition = m.row_field("factor:scope2:abcd1234")
    edited = m.edit(row, definition, {"database": "EPA", "edition": "1"}, ACTOR, NOW)  # type: ignore[arg-type]
    reverted = m.revert(edited, definition, ACTOR, NOW)  # type: ignore[arg-type]
    assert reverted["decision"]["value"] == {"database": ""}


def test_a_suggestion_is_bounded_and_a_max_length_edit_still_fits() -> None:
    f = field("calculation:approach")
    huge = {**SUGGESTION, "value": "é" * m.MAX_TEXT, "quote": "é" * 25_000, "file_name": "f" * 900,
            "model": "m" * 500, "request_id": "r" * 500, "extra": "x" * 50_000,
            "source_reference": {"source_reference_id": "s" * 900, "page_number": 4, "bounding_box": {"x": 1},
                                 "parser_block_ids": ["a"] * 1000, "text_snippet": "t" * 900, "junk": "j" * 9000}}
    bounded = m.bound_suggestion(f, huge)
    assert len(bounded["quote"]) == 1000 and bounded["quote_truncated"] is True
    assert len(bounded["file_name"]) == 255 and len(bounded["model"]) == len(bounded["request_id"]) == 100
    assert "extra" not in bounded
    assert set(bounded["source_reference"]) == {"source_reference_id", "page_number", "text_snippet"}
    assert len(bounded["source_reference"]["source_reference_id"]) == 200
    assert payload_size(bounded) <= m.MAX_SUGGESTION_BYTES
    record = m.with_suggestion(m.new_record(f["field_id"]), f, huge)
    for _ in range(60):
        record = m.edit(record, f, "😀" * m.MAX_TEXT, ACTOR, NOW)
    assert payload_size(record) <= MAX_PAYLOAD_BYTES and record["decision"]["status"] == "edited"


def test_a_short_quote_is_not_flagged_and_a_string_reference_is_clipped() -> None:
    f = field("exclusion:boundary")
    bounded = m.bound_suggestion(f, {**SUGGESTION, "value": "2025", "source_reference": "p" * 500})
    assert "quote_truncated" not in bounded and len(bounded["source_reference"]) == 200


def test_a_suggestion_that_stays_too_big_is_refused() -> None:
    entity = m.row_field("entity:abcd1234")
    value = {"name": "😀" * 200, "facilities": ["😀" * 100] * 20, "equity_share_pct": 1, "financial_control": 1,
             "included": "Yes"}
    with pytest.raises(m.MethodologyInvalid, match="too long"):
        m.bound_suggestion(entity, {**SUGGESTION, "value": value})  # type: ignore[arg-type]


def test_lone_surrogates_are_refused() -> None:
    with pytest.raises(m.MethodologyInvalid, match="can't be saved"):
        m.validate_value(field("exclusion:boundary"), "a\ud800b")
    assert m.bound_suggestion(field("exclusion:boundary"), {**SUGGESTION, "value": "x", "quote": "a\ud800b"})["quote"] == "a?b"


def test_the_new_fields_fit_twice_with_a_suggestion_and_a_long_history() -> None:
    """PR 1 of 4 (Methodology boxes): the worst case of each new field (4-byte characters at the longest allowed
    length) with a suggestion, a decision and 50 events stays inside the 32 KB record, and Revert still works."""

    for field_id, big in (("base_year:policy", "😀" * m.MAX_TEXT), ("base_year:restatement", "😀" * m.MAX_TEXT),
                          ("scope2:instruments", "😀" * m.MAX_TEXT)):
        f = field(field_id)
        record = {**m.new_record(field_id), "suggestion": {**SUGGESTION, "value": big, "quote": "😀" * 1000}}
        for _ in range(60):
            record = m.edit(record, f, big, ACTOR, NOW)
            assert payload_size(record) <= MAX_PAYLOAD_BYTES
        assert len(record["history"]) <= m.MAX_HISTORY
    year = field(m.BASE_YEAR_ID)
    record = {**m.new_record(m.BASE_YEAR_ID), "suggestion": {**SUGGESTION, "value": 2019}}
    for n in range(60):
        record = m.edit(record, year, 1990 + n % 30, ACTOR, NOW)
    assert payload_size(record) < 8 * 1024 and len(record["history"]) == m.MAX_HISTORY
    other = field("calculation:source_records")  # "Other" with ten free additions and the company's wording
    value = [{"option": o, "wording": "😀" * m.MAX_WORDING} for o in m.SOURCE_RECORD_OPTIONS]
    value += [{"option": f"Own {i}", "wording": "😀" * m.MAX_WORDING} for i in range(m.MAX_FREE_OPTIONS)]
    cleaned = m.validate_value(other, value)
    record = m.edit(m.edit(m.new_record(other["field_id"]), other, cleaned, ACTOR, NOW), other, cleaned, ACTOR, NOW)
    assert payload_size(record) <= MAX_PAYLOAD_BYTES


def test_a_scopes_value_with_a_stored_scope_2_fits_after_it_is_read_as_two_options() -> None:
    f = field(m.SCOPES_ID)
    stored = [{"option": "Scope 1", "wording": "😀" * m.MAX_WORDING}, {"option": "Scope 2", "wording": "😀" * m.MAX_WORDING}]
    value = m.validate_value(f, stored)
    assert [e["option"] for e in value] == ["Scope 1", "Scope 2 location-based", "Scope 2 market-based"]
    record = m.edit(m.edit(m.new_record(m.SCOPES_ID), f, value, ACTOR, NOW), f, value, ACTOR, NOW)
    assert payload_size(record) <= MAX_PAYLOAD_BYTES


# --- PRO-199: a replaced value (``from``) never costs an event ---------------------------------------------------
@pytest.mark.parametrize("size", [100, 300, 600, 1000, 1900])
def test_replaced_values_give_way_before_an_event_does(size: int, monkeypatch: pytest.MonkeyPatch) -> None:
    def run() -> list[dict]:
        f = field("boundary:acquisitions")
        record = {**m.new_record("boundary:acquisitions"), "suggestion": {"value": "Alpha", "confidence": 1}}
        steps = []
        for i in range(25):
            record = m.edit(record, f, f"{i:03d} " + "x" * size, ACTOR, NOW + timedelta(minutes=2 * i))
            steps.append(record)
            record = m.accept(record, f, ACTOR, NOW + timedelta(minutes=2 * i + 1))
            steps.append(record)
        return steps

    here = run()
    monkeypatch.setattr(m, "_replaced_value", lambda record: None)  # a history with no replaced values in it
    without = run()
    for mine, plain in zip(here, without):
        assert payload_size(mine) <= MAX_PAYLOAD_BYTES
        assert [{k: v for k, v in e.items() if k != "from"} for e in mine["history"]] == plain["history"]


def test_replaced_values_give_way_to_a_new_suggestion(monkeypatch: pytest.MonkeyPatch) -> None:
    f = field("boundary:acquisitions")
    held: dict = {}

    async def insert_item(db: object, **kw: object) -> None:
        return None

    async def get_items(*args: object, **kw: object) -> list[dict]:
        return [{"payload": held["record"]}]

    async def update_payload(db: object, eid: object, kind: str, key: str, payload: dict, user: object) -> dict:
        return {"payload": payload}

    for fake in (insert_item, get_items, update_payload):
        monkeypatch.setattr(m.workpaper_item_service, fake.__name__, fake)

    def proposed() -> dict:
        record = {**m.new_record("boundary:acquisitions"), "suggestion": {**SUGGESTION, "value": "Alpha"}}
        for i in range(6):
            record = m.edit(record, f, f"{i:03d} " + "x" * 1000, ACTOR, NOW + timedelta(minutes=2 * i))
            record = m.accept(record, f, ACTOR, NOW + timedelta(minutes=2 * i + 1))
        held["record"] = m.revert(record, f, ACTOR, NOW + timedelta(hours=1))  # back to waiting
        suggestion = {**SUGGESTION, "value": "y" * 1900, "quote": "q" * 2000}
        saved = asyncio.run(m.save_suggestion(None, org_id=uuid.uuid4(), engagement_id=uuid.uuid4(),  # type: ignore[arg-type]
                                              field_id=f["field_id"], suggestion=suggestion, user_id=None))
        assert saved is not None and payload_size(saved) <= MAX_PAYLOAD_BYTES
        return saved

    here = proposed()
    monkeypatch.setattr(m, "_replaced_value", lambda record: None)  # as a history with no replaced values in it
    plain = proposed()
    assert [{k: v for k, v in e.items() if k != "from"} for e in here["history"]] == plain["history"]
    assert here["suggestion"] == plain["suggestion"]
