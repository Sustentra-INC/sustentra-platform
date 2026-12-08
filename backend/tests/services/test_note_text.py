"""The one rule for the text of a note or reason (services/note_text.py)."""

from __future__ import annotations

import pytest

from backend.app.services.note_text import NoteInvalid, clean_note, has_forbidden_control, has_visible_character

INVISIBLE = ["​", "﻿", "⁠", "‎", "᠎", "ㅤ", "ᅟ", "ᅠ", "ﾠ", " ", "　",
             " ", " ", "­", "‏", "‮", " ", "\n", "\t", "​﻿ ⁠"]
CONTROLS = ["\x00", "\x01", "\x07", "\x1b", "\r", "\x7f", "\x85"]


@pytest.mark.parametrize("char", INVISIBLE)
def test_a_note_of_invisible_characters_is_no_reason(char: str) -> None:
    assert has_visible_character(char) is False
    assert clean_note(char) is None and clean_note(f"{char}{char}") is None and clean_note(None) is None


@pytest.mark.parametrize("control", CONTROLS)
def test_a_control_character_is_refused_wherever_it_is(control: str) -> None:
    assert has_forbidden_control(control) is True
    for text in (control, f"ok{control}", f"{control}ok", f"o{control}k", f" {control} "):
        with pytest.raises(NoteInvalid):
            clean_note(text)


def test_a_visible_note_is_trimmed_and_kept_whole() -> None:
    assert clean_note("  the bill says 120  ") == "the bill says 120"
    assert clean_note("ok​") == "ok​"  # a visible character is enough
    assert clean_note("Ünïcode ✓ 数据") == "Ünïcode ✓ 数据"
    assert clean_note("  line 1\nline 2\t ") == "line 1\nline 2"
    assert has_forbidden_control("line\nbreak\ttab") is False
