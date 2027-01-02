"""Methodology: the Emission factors source box is two boxes (Scope 1, Scope 2), and Process-specific calculations
carries a weblink (Claire's sheet, rows 19 and 22). Pure: no database."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services import activity_log
from backend.app.services import methodology_boxes as boxes
from backend.app.services import methodology_review as m
from backend.app.services import request_tree_service as tree


def test_two_boxes_each_hold_their_own_scope_rows_and_no_old_box_remains() -> None:
    by_box = {b["box"]: b for b in m.page_boxes({})}
    assert "factors" not in by_box
    order = [b["box"] for b in m.page_boxes({})]
    assert order.index("exclusions") < order.index("factors_scope1") < order.index("factors_scope2") < order.index("gwp")
    assert by_box["factors_scope1"]["label"] == "Scope 1 emission factors source"
    assert by_box["factors_scope2"]["label"] == "Scope 2 emission factors source"
    assert by_box["factors_scope1"]["row_groups"] == ["factor:scope1"]
    assert by_box["factors_scope2"]["row_groups"] == ["factor:scope2"]
    assert by_box["factors_scope1"]["request_key"] == "box:factors_scope1"


def test_a_row_sits_in_the_box_of_its_scope_and_the_box_holds_only_its_own_rows() -> None:
    s1, s2 = "factor:scope1:ab12cd34ef56", "factor:scope2:ab12cd34ef56"
    assert m.row_field(s1)["box"] == "factors_scope1" and m.row_field(s2)["box"] == "factors_scope2"
    assert m.row_field(s1)["group"] == "factors"  # the page group (requests, prefill) is unchanged
    stored = {s1: {"field_id": s1}, s2: {"field_id": s2}}
    assert boxes.field_ids_of("factors_scope1", stored) == [s1]
    assert boxes.field_ids_of("factors_scope2", stored) == [s2]
    assert m.BOX_GROUP["factors_scope1"] == m.BOX_GROUP["factors_scope2"] == "factors"


def _legacy_row(ids: list[str]) -> dict[str, Any]:
    return {"metadata": {"box": "factors", "count": len(ids), "field_ids": ids, "at": "2026-12-01T10:00:00Z"},
            "created_at": datetime(2026, 12, 1, 10, tzinfo=UTC), "actor_email": "ada@acme.test", "actor_name": "Ada"}


def test_an_accept_made_on_the_old_box_is_read_into_the_scope_box_that_holds_its_rows() -> None:
    row = _legacy_row(["factor:scope1:aaaaaaaaaaaa", "factor:scope1:bbbbbbbbbbbb", "factor:scope2:cccccccccccc"])
    one = boxes.box_entries([row], "factors_scope1")
    two = boxes.box_entries([row], "factors_scope2")
    assert [(e["count"], e["field_ids"]) for e in one] == [(2, ["factor:scope1:aaaaaaaaaaaa", "factor:scope1:bbbbbbbbbbbb"])]
    assert [(e["count"], e["field_ids"]) for e in two] == [(1, ["factor:scope2:cccccccccccc"])]
    assert one[0]["text"] == "Accepted 2 items in 'Scope 1 emission factors source'"
    # an old Accept that took only Scope 1 rows is not in the Scope 2 box, and the other boxes are untouched
    only_one = _legacy_row(["factor:scope1:aaaaaaaaaaaa"])
    assert boxes.box_entries([only_one], "factors_scope2") == []
    current = {"metadata": {"box": "gwp", "count": 1, "field_ids": ["gwp"]}, "created_at": datetime(2026, 12, 2, tzinfo=UTC)}
    assert len(boxes.box_entries([current], "gwp")) == 1


def test_the_old_box_key_still_reads_in_the_activity_log_and_the_request_tree() -> None:
    assert activity_log._legacy_box_label("factors") == "Emission factors source"
    assert activity_log._legacy_box_label("gwp") is None
    # a request filed before the split sits on the Methods section, above both factor boxes
    assert tree.methodology_node_of("box:factors") == "methodology:section:methods"
    assert tree.methodology_node_of("box:factors_scope1") == "methodology:factors_scope1"
    assert tree.methodology_node_of("box:gwp") == "methodology:gwp"


# --- Process-specific calculations: free text + weblink -----------------------------------------------------------------

PROCESS = "calculation:process"


def test_the_process_field_is_marked_as_taking_a_link() -> None:
    assert m.catalog_field(PROCESS)["link"] is True and "link" not in m.catalog_field("calculation:approach")


def test_text_and_link_are_saved_together_and_a_missing_link_means_none() -> None:
    field = m.catalog_field(PROCESS)
    ok = m.validate_value(field, {"text": "  Boiler model v3  ", "url": " https://example.org/models/boiler?v=3 "})
    assert ok == {"text": "Boiler model v3", "url": "https://example.org/models/boiler?v=3"}
    assert m.validate_value(field, {"text": "Spreadsheet"}) == {"text": "Spreadsheet", "url": ""}
    assert m.validate_value(field, {"text": "x", "url": "http://example.org"})["url"] == "http://example.org"
    assert m.validate_value(field, "plain words") == {"text": "plain words", "url": ""}  # an older value or a read


@pytest.mark.parametrize("url", ["javascript:alert(1)", "JavaScript:alert(1)", "data:text/html,hi", "ftp://example.org/a",
                                 "file:///etc/passwd", "//example.org/x", "example.org", "https://", "https://exa mple.org",
                                 "https://example.org/\nx", "https://example.org/" + "a" * 2000, "vbscript:x",
                                 "http://[::1", "https://example.org/\u202etxt.exe", "https://example.org/a\u00a0b",
                                 "https://example.org/a\u200bb"])
def test_a_link_that_is_not_a_web_address_is_refused(url: str) -> None:
    with pytest.raises(m.MethodologyInvalid):
        m.validate_value(m.catalog_field(PROCESS), {"text": "Model", "url": url})


def test_the_value_must_have_text_and_nothing_else_but_url() -> None:
    field = m.catalog_field(PROCESS)
    for bad in ({"url": "https://example.org"}, {"text": "x", "href": "https://example.org"}, {"text": 5}, 7, None,
                {"text": "x", "url": 5}):
        with pytest.raises(m.MethodologyInvalid):
            m.validate_value(field, bad)


def test_other_text_fields_still_take_plain_text_only() -> None:
    assert m.validate_value(m.catalog_field("calculation:approach"), "Activity data x factor") == "Activity data x factor"
    with pytest.raises(m.MethodologyInvalid):
        m.validate_value(m.catalog_field("calculation:approach"), {"text": "x", "url": "https://example.org"})


def test_a_value_stored_as_plain_text_is_read_as_text_with_no_link() -> None:
    stored = {"field_id": PROCESS, "suggestion": {"value": "Boiler model"}, "decision": {"status": "accepted", "value": "Old words"},
              "history": [{"action": "edit", "to": "Old words"}], "value_history": [{"value": "Older"}]}
    out = m.public(stored)
    assert out["suggestion"]["value"] == {"text": "Boiler model", "url": ""}
    assert out["decision"]["value"] == {"text": "Old words", "url": ""}
    assert out["history"][0]["to"] == {"text": "Old words", "url": ""}
    assert out["value_history"][0]["value"] == {"text": "Older", "url": ""}
    assert stored["decision"]["value"] == "Old words"  # the stored record is not touched


def test_the_box_history_reads_a_process_value_as_text_then_its_link() -> None:
    field = m.catalog_field(PROCESS)
    assert boxes.value_words(field, "Old plain words") == "Old plain words"  # saved before the link existed
    assert boxes.value_words(field, {"text": "Boiler model", "url": ""}) == "Boiler model"
    assert boxes.value_words(field, {"text": "Boiler model", "url": "https://example.org/b"}) == "Boiler model (https://example.org/b)"
    assert "{" not in boxes.value_words(field, {"text": "x", "url": ""})


def test_a_legacy_box_request_key_is_known_but_is_not_a_box() -> None:
    assert m.is_legacy_box_request_key("box:factors") and not m.is_legacy_box_request_key("box:gwp")
    assert m.box_of_request_key("box:factors") is None
