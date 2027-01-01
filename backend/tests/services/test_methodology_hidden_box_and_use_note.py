"""What a box that is not on the page holds is said nowhere else; and the GWP use note, no longer on the page."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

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


def _accept(record: dict[str, Any], field_id: str = "gwp") -> dict[str, Any]:
    field = rules.catalog_field(field_id) or rules.row_field(field_id)
    assert field is not None
    return rules.accept(record, field, ACTOR, NOW)


NOTE = "embedded in supplier factors"


def test_the_form_has_no_use_note_and_a_save_keeps_the_stored_one_while_the_set_is_the_same() -> None:
    field = rules.catalog_field("gwp")
    assert field is not None and [p["key"] for p in field["parts"]] == ["set", "horizon"]
    row = rules.row_field("gwp:abcd1234")
    assert row is not None and [p["key"] for p in row["parts"]] == ["set", "horizon"]
    for note in ("refrigerants only", NOTE, "default"):
        edited = rules.edit(_gwp(note), field, {"set": "AR5", "horizon": "100-year"}, ACTOR, NOW)
        assert edited["decision"]["value"] == {"set": "AR5", "horizon": "100-year", "applies_to": note}
        again = rules.edit(edited, field, {"set": "AR5", "horizon": "20-year", "applies_to": "sent by a client"}, ACTOR, NOW)
        assert again["decision"]["value"]["applies_to"] == note
        other = rules.edit(_gwp(note), field, {"set": "AR4", "horizon": "100-year", "applies_to": note}, ACTOR, NOW)
        assert other["decision"]["value"] == {"set": "AR4", "horizon": "100-year"}  # a new set starts with none


def test_an_accept_drops_a_refrigerants_note_and_a_later_save_does_not_bring_back_a_lost_one() -> None:
    record = _accept(_gwp("refrigerants only"))
    assert record["decision"]["value"] == {"set": "AR5", "horizon": "100-year"}
    assert record["suggestion"]["value"]["applies_to"] == "refrigerants only"  # what was read stays
    assert methodology_gwp.accepted(methodology_gwp.choice_from_records({"gwp": record}))
    field = rules.catalog_field("gwp")
    assert field is not None
    saved = rules.edit(record, field, {"set": "AR5", "horizon": "100-year"}, ACTOR, NOW)
    assert saved["decision"]["value"] == {"set": "AR5", "horizon": "100-year"}


def test_a_set_embedded_in_factors_alone_never_becomes_the_inventorys() -> None:
    record = _accept(_gwp(NOTE))
    assert record["decision"]["value"]["applies_to"] == NOTE
    choice = methodology_gwp.choice_from_records({"gwp": record})
    assert not methodology_gwp.accepted(choice) and choice == {**methodology_gwp.no_choice(), "info": choice["info"]}
    assert choice["info"] == [f"AR5 ({NOTE}): information only, it drives no calculation."]


def test_an_embedded_row_saved_unchanged_and_reverted_stays_information_only() -> None:
    records = {"gwp": _accept(_gwp("")), "gwp:abcd1234": _accept(_gwp(NOTE, "AR4", "gwp:abcd1234"), "gwp:abcd1234")}
    field = rules.row_field("gwp:abcd1234")
    assert field is not None
    saved = rules.edit(records["gwp:abcd1234"], field, {"set": "AR4", "horizon": "100-year"}, ACTOR, NOW)
    for row in (_accept(saved, "gwp:abcd1234"), rules.revert(saved, field, ACTOR, NOW)):
        choice = methodology_gwp.choice_from_records({**records, "gwp:abcd1234": row})
        assert choice["set"] == "AR5" and choice["info"] == [f"AR4 ({NOTE}): information only, it drives no calculation."]
    # a row whose set changes is a set like any other
    changed = _accept(rules.edit(records["gwp:abcd1234"], field, {"set": "AR6", "horizon": "100-year"}, ACTOR, NOW), "gwp:abcd1234")
    assert methodology_gwp.choice_from_records({**records, "gwp:abcd1234": changed})["message"] == methodology_gwp.KEEP_ONE


def test_a_refrigerants_note_beside_another_set_is_refused_with_the_existing_message() -> None:
    records = {"gwp": _accept(_gwp("")), "gwp:abcd1234": _accept(_gwp("refrigerants only", "AR4", "gwp:abcd1234"), "gwp:abcd1234")}
    assert methodology_gwp.choice_from_records(records)["message"] == methodology_gwp.KEEP_ONE


def test_an_empty_or_general_note_is_kept_and_gives_the_same_figures() -> None:
    for note in ("", "default", "unless otherwise stated"):
        record = _accept(_gwp(note))
        assert record["decision"]["value"].get("applies_to", "") == note
        assert methodology_gwp.choice_from_records({"gwp": record})["set"] == "AR5"


def test_an_unaccepted_suggestion_never_removes_an_accepted_answer_from_the_workpaper() -> None:
    market = rules.catalog_field("category:market:electricity")
    assert market is not None
    records = {"scopes:covered": _with("scopes:covered", [{"option": "Scope 2 location-based", "wording": ""}]),
               "category:market:electricity": rules.accept(_with("category:market:electricity", "Yes"), market, ACTOR, NOW),
               "category:market:steam": _with("category:market:steam", "Yes")}

    def labels() -> list[str]:
        return [r[1] for r in _method_rows([{"kind": "methodology", "item_key": k, "payload": v} for k, v in records.items()])]

    assert "Market-based Purchased Electricity" in labels() and "Market-based Purchased Steam" not in labels()
    scopes = rules.catalog_field("scopes:covered")
    assert scopes is not None
    records["scopes:covered"] = rules.accept(records["scopes:covered"], scopes, ACTOR, NOW)
    assert "Market-based Purchased Electricity" not in labels()  # the reviewer's own scopes leave the box off


@pytest.mark.parametrize("through, accepted_between", [("AR6", False), ("AR5", True), ("AR5", False)])
def test_a_set_changed_and_changed_back_has_its_note_again(through: str, accepted_between: bool) -> None:
    field = rules.row_field("gwp:abcd1234")
    assert field is not None

    def save(record: dict[str, Any], set_: str) -> dict[str, Any]:
        return rules.edit(record, field, {"set": set_, "horizon": "100-year"}, ACTOR, NOW)

    for start in (_gwp(NOTE, "AR4", "gwp:abcd1234"), _accept(_gwp(NOTE, "AR4", "gwp:abcd1234"), "gwp:abcd1234")):
        changed = save(start, through)
        assert "applies_to" not in changed["decision"]["value"]
        if accepted_between:
            changed = _accept(changed, "gwp:abcd1234")
        assert save(changed, "AR4")["decision"]["value"] == {"set": "AR4", "horizon": "100-year", "applies_to": NOTE}
    # a refrigerants note an Accept dropped stays dropped
    dropped = _accept(_gwp("refrigerants only", "AR4", "gwp:abcd1234"), "gwp:abcd1234")
    assert save(save(dropped, through), "AR4")["decision"]["value"] == {"set": "AR4", "horizon": "100-year"}
    fresh = _gwp("refrigerants only", "AR4", "gwp:abcd1234")
    assert save(save(fresh, through), "AR4")["decision"]["value"] == {"set": "AR4", "horizon": "100-year"}
