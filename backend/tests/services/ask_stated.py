"""Facts as a model would state them, for the scripted replies of these tests."""

from __future__ import annotations

from typing import Any


def stated(words: str, *subjects: tuple[str, ...], kind: str = "figure", **fields: str) -> dict[str, Any]:
    """One fact: each subject is (id, value, unit), the last two optional."""

    return {"kind": kind, "words": words,
            "subjects": [dict(zip(("id", "value", "unit"), s, strict=False)) for s in subjects], **fields}
