"""Facts as a model would state them, for the scripted replies of these tests."""

from __future__ import annotations

import json
from typing import Any

from backend.app.services import ask_sustentra as ask


async def agrees(system: str, content: str) -> ask.Judgement:
    """A second reading that finds every sentence in the records (the checks before it are what these tests try)."""

    return ask.Judgement.model_validate({"verdicts": [
        {"sentence": s["sentence"], "follows": True} for s in json.loads(content)["sentences"]]})


def stated(words: str, *subjects: tuple[str, ...], kind: str = "figure", **fields: str) -> dict[str, Any]:
    """One fact: each subject is (id, value, unit), the last two optional."""

    return {"kind": kind, "words": words,
            "subjects": [dict(zip(("id", "value", "unit"), s, strict=False)) for s in subjects], **fields}
