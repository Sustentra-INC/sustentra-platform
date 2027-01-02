"""Flag 134: finding a residual mix mention took about 20 s on 160,000 characters. The linear search gives what the one
pattern gave."""

from __future__ import annotations

import random
import re
import time

from backend.app.services import ef_source

ONE_PATTERN = re.compile(r"\bresidual[\s-]*mix|\badjusted[\s-]+system[\s-]+mix"
                         r"|\bgreen[\s-]*e\b.*\bresidual\b|\bresidual\b.*\bgreen[\s-]*e\b", re.I | re.S)
PIECES = ["green", "-", " ", "e", "E", "Green-e", "residual", "Residual", "mix", "residual mix", "adjusted", "system",
          "AIB", "x", "\n", ".", "greene", "residuals", "s", "2025", "Adjusted System Mix", "green - e"]


def test_the_search_and_the_removal_are_the_patterns_own() -> None:
    rng = random.Random(134)
    for _ in range(40_000):
        text = "".join(rng.choice(PIECES) + rng.choice(["", " ", " ", "-"]) for _ in range(rng.randint(0, 14)))
        assert ef_source._mentions_residual_mix(text) == bool(ONE_PATTERN.search(text)), text
        assert ef_source._without_residual_mix(text) == ONE_PATTERN.sub(" ", text), text


def test_a_long_text_is_searched_at_once() -> None:
    for text in ("green-e " * 40_000, "residual " * 40_000, "green-e residual " * 20_000, "green " + "-" * 160_000):
        started = time.monotonic()
        ef_source._mentions_residual_mix(text)
        ef_source._without_residual_mix(text)
        assert time.monotonic() - started < 5
