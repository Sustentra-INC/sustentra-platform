"""What a box that is not on the page holds is said nowhere else; and the GWP use note, no longer on the page."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from backend.app.services import methodology_assistant as assistant
from backend.app.services import methodology_gwp
from backend.app.services import methodology_review as rules
from backend.app.services.review_field import Actor
from backend.app.services.workpaper_export_service import _method_rows

ACTOR = Actor(user_id="u1", name="Reviewer", login="r@example.test")
NOW = datetime(2026, 12, 30, tzinfo=UTC)


def _with(field_id: str, value: Any) -> dict[str, Any]:
    field = rules.catalog_field(field_id) or rules.row_field(field_id)
    assert field is not None
    return rules.with_suggestion(rules.new_record(field_id), field, {"value": value, "origin": "ai", "quote": "words here"})


def test_a_hidden_box_is_left_out_of_the_workpaper_and_of_the_assistant() -> None:
    records = {"scopes:covered": _with("scopes:covered", [{"option": "Scope 2 location-based", "wording": ""}]),
               "category:location:steam": _with("category:location:steam", "Yes"),
               "category:market:steam": _with("category:market:steam", "Yes")}
    assert set(rules.on_page(records)) == {"scopes:covered", "category:location:steam"}
    labels = [r[1] for r in _method_rows([{"kind": "methodology", "item_key": k, "payload": v} for k, v in records.items()])]
    assert "Location-based Purchased Steam" in labels and "Market-based Purchased Steam" not in labels
    assert "category:market:steam" not in [r["field_key"] for r in assistant.summary(records)["suggestions"]]
    assert assistant.explain_matches(records, field="category:market:steam")["matches"] == []
    records.pop("scopes:covered")  # no scopes at all: every box shows
    assert "category:market:steam" in rules.on_page(records)


def _gwp(note: str, set_: str = "AR5", field_id: str = "gwp") -> dict[str, Any]:
    return _with(field_id, {"set": set_, "horizon": "100-year", "applies_to": note})


def _accept(record: dict[str, Any], field_id: str = "gwp", *, only_set: bool = False) -> dict[str, Any]:
    field = rules.catalog_field(field_id) or rules.row_field(field_id)
    assert field is not None
    return rules.accept(record, field, ACTOR, NOW, only_set=only_set)


def test_the_form_has_no_use_note_and_a_save_keeps_none_even_from_an_older_client() -> None:
    field = rules.catalog_field("gwp")
    assert field is not None and [p["key"] for p in field["parts"]] == ["set", "horizon"]
    row = rules.row_field("gwp:abcd1234")
    assert row is not None and [p["key"] for p in row["parts"]] == ["set", "horizon"]
    for note in ("refrigerants only", "embedded in supplier factors", "default"):
        edited = rules.edit(_gwp(note), field, {"set": "AR5", "horizon": "100-year", "applies_to": note}, ACTOR, NOW)
        assert edited["decision"]["value"] == {"set": "AR5", "horizon": "100-year"}


def test_an_accept_keeps_no_note_that_would_block_or_ignore_the_only_set_unseen() -> None:
    for note in ("refrigerants only", "embedded in supplier factors"):
        record = _accept(_gwp(note), only_set=True)
        assert record["decision"]["value"] == {"set": "AR5", "horizon": "100-year"}
        assert record["suggestion"]["value"]["applies_to"] == note  # what was read stays
        choice = methodology_gwp.choice_from_records({"gwp": record})
        assert choice["set"] == "AR5" and methodology_gwp.accepted(choice)


def test_an_embedded_set_beside_another_stays_information_and_blocks_nothing() -> None:
    note = "embedded in supplier factors"
    records = {"gwp": _gwp(""), "gwp:abcd1234": _gwp(note, "AR4", "gwp:abcd1234")}
    assert not rules.only_gwp_set("gwp:abcd1234", records)
    records = {key: _accept(record, key, only_set=rules.only_gwp_set(key, records)) for key, record in records.items()}
    assert records["gwp:abcd1234"]["decision"]["value"]["applies_to"] == note
    both = methodology_gwp.choice_from_records(records)
    assert both["set"] == "AR5" and both["info"] == [f"AR4 ({note}): information only, it drives no calculation."]
    # saved by a reviewer the note is gone, and it counts like any other set
    field = rules.row_field("gwp:abcd1234")
    assert field is not None
    saved = rules.edit(records["gwp:abcd1234"], field, {"set": "AR4", "horizon": "100-year"}, ACTOR, NOW)
    records["gwp:abcd1234"] = _accept(saved, "gwp:abcd1234")
    assert methodology_gwp.choice_from_records(records)["message"] == methodology_gwp.KEEP_ONE


def test_a_refrigerants_note_beside_another_set_is_refused_with_the_existing_message() -> None:
    records = {"gwp": _accept(_gwp("")), "gwp:abcd1234": _accept(_gwp("refrigerants only", "AR4", "gwp:abcd1234"), "gwp:abcd1234")}
    assert methodology_gwp.choice_from_records(records)["message"] == methodology_gwp.KEEP_ONE


def test_a_rejected_or_empty_row_is_not_another_set() -> None:
    empty = rules.new_record("gwp:abcd1234")
    rejected = rules.reject(_gwp("", "AR4", "gwp:efgh5678"), rules.row_field("gwp:efgh5678"), "not ours", ACTOR, NOW)
    assert rules.only_gwp_set("gwp", {"gwp": _gwp(""), "gwp:abcd1234": empty, "gwp:efgh5678": rejected})


def test_an_empty_or_general_note_is_kept_and_gives_the_same_figures() -> None:
    for note in ("", "default", "unless otherwise stated"):
        record = _accept(_gwp(note))
        assert record["decision"]["value"].get("applies_to", "") == note
        assert methodology_gwp.choice_from_records({"gwp": record})["set"] == "AR5"
