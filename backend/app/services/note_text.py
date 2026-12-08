"""One rule for the text of a reviewer's note or reason (B-1 highlighter, the value review PUT, and any correction reason).

* A note may not contain a control character other than a line feed or a tab (``NoteInvalid``): a NUL cannot be stored in
  the JSONB record and would be a 500, and the other controls are never typed text.
* A *reason* must show at least one visible character: a note made only of spaces, zero-width or direction marks, format
  characters or blank-looking fillers (U+180E, U+3164, U+115F, U+1160, U+FFA0) is no reason.

``clean_note`` is the one entry point: it trims, refuses controls, and answers None for a note with nothing visible, so
"no note" and "an invisible note" are the same thing to every caller. Pure: no store, no request.
"""

from __future__ import annotations

import unicodedata

# Unicode general categories that draw nothing: control, format, space separator, line and paragraph separators.
INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Zs", "Zl", "Zp"})
# Characters that render blank although they are letters or marks (and the Mongolian vowel separator).
BLANK_LOOKING = frozenset({"᠎", "ㅤ", "ᅟ", "ᅠ", "ﾠ"})
ALLOWED_CONTROLS = frozenset({"\n", "\t"})


class NoteInvalid(ValueError):
    """The note holds a control character (NUL included) that cannot be stored."""

    code = "note_invalid"


def is_visible(char: str) -> bool:
    return char not in BLANK_LOOKING and unicodedata.category(char) not in INVISIBLE_CATEGORIES


def has_visible_character(text: str) -> bool:
    return any(is_visible(c) for c in text)


def has_forbidden_control(text: str) -> bool:
    """A Cc control character other than ``\\n`` and ``\\t`` (a carriage return, a NUL, an escape ...)."""

    return any(unicodedata.category(c) == "Cc" and c not in ALLOWED_CONTROLS for c in text)


def clean_note(text: str | None) -> str | None:
    """The note trimmed, or None when it has no visible character (so it is no reason). Raises ``NoteInvalid`` for a
    control character other than a line feed or a tab, wherever it is in the text (checked before the trim)."""

    if text is None:
        return None
    if has_forbidden_control(text):
        raise NoteInvalid("The note contains a character that cannot be saved.")
    trimmed = text.strip()
    return trimmed if has_visible_character(trimmed) else None
