"""Ask Sustentra: how a lookup's result is written for the model, how sources are named, and the general answer's text."""

from __future__ import annotations

import pytest

from backend.app.services import ask_sustentra as ask
from backend.app.services.ask_sustentra import Evidence, Ref


def test_a_long_result_is_cut_and_says_so() -> None:
    result = {"documents": [{"ref": f"doc:D{i}", "file_name": f"file-{i}.pdf", "note": "x" * 100} for i in range(500)],
              "count": 500}
    text, cut = ask.fit(result, 5000)
    assert cut and len(text) <= 5000 and '"not_all_shown"' in text and '"total":500' in text
    assert '"count":500' in text


def test_a_short_result_is_left_alone() -> None:
    text, cut = ask.fit({"count": 1, "documents": [{"ref": "doc:D1"}]})
    assert not cut and text == '{"count":1,"documents":[{"ref":"doc:D1"}]}'


def test_ref_shapes_and_the_marker_pattern() -> None:
    assert ask.doc_ref("D1", page=3) == "doc:D1#p3" and ask.doc_ref("D1") == "doc:D1"
    assert ask.doc_ref("D1", sheet="Fuel", cell="B12") == "doc:D1#Fuel!B12"
    assert ask.MARKER.findall("see [doc:D1#p3] and [line:a:b] but not [link](x) or [hello]") == ["doc:D1#p3", "line:a:b"]
    evidence = Evidence()
    evidence.add_ref(Ref("not a ref", "x", "x"))
    evidence.add_ref(Ref("doc:ok", "document", "ok"))
    assert list(evidence.refs) == ["doc:ok"]


def test_a_cell_on_a_sheet_with_spaces_is_one_token_and_can_be_cited() -> None:
    ref = ask.doc_ref("D7", sheet="Fuel Use 2024", cell="B4")
    assert ref == "doc:D7#Fuel_Use_2024!B4"
    evidence = Evidence()
    evidence.add_ref(Ref(ref, "document", "Fuel Use 2024!B4", document_id="D7", sheet="Fuel Use 2024", cell="B4"))
    assert list(evidence.refs) == [ref] and ask.MARKER.findall(f"cell [{ref}]") == [ref]


def test_small_floats_are_shown_in_plain_decimals() -> None:
    text, _ = ask.fit({"ef": 0.000053, "big": 1.5e20})
    assert "e-" not in text and "e+" not in text and '"ef":0.000053' in text


@pytest.mark.parametrize("gap", ["\u034f", "\ufe0f", "\u3164", "\u115f", "\u1160", "\uffa0", "\u0301", "\u20dd",
                                 "\U000e0100", "\u180b", "\ue000", "\u200b", "\u00ad", "\u2060"])
def test_an_invisible_character_between_digits_is_seen(gap: str) -> None:
    assert ask.hides_digits(f"Total 9{gap}8{gap}7 t."), repr(gap)


def test_invisible_characters_away_from_digits_are_only_removed() -> None:
    assert not ask.hides_digits("Kent\u200b used 310 MMBtu\u00ad.")
    assert ask.normal("a\u3164b\u034fc\ufe0fd\ue000e") == "abcde"
