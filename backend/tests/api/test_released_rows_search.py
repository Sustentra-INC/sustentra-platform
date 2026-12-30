"""PRO-137: the search for the rows an accepted total was built from works each record out once. Its answer is that of
working every choice out whole."""

from __future__ import annotations

import random
from collections import Counter
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest

from backend.app.services import document_total as dt
from backend.app.services.read_trail import with_read_trail
from backend.app.services.reviewed_evidence import reviews_for_latest_type
from backend.tests.api.test_rows_of_a_second_read_ai_first import _page, _read, _store

HEAD = "Start date,End date,Usage (therms)\n"


def _file(rng: random.Random) -> tuple[str, list[tuple[str, str, str]]]:
    rows = [(f"2025-{m:02d}-01", f"2025-{m:02d}-28", str(1000 + 10 * m)) for m in range(1, rng.randint(2, 4))]
    text = HEAD + "".join(",".join(r) + "\n" for r in rows) + "Total,,9000\n" + HEAD
    for at in range(rng.randint(1, 6)):
        month = rng.randint(1, 6)  # a period can come twice: the same identity on two records
        usage = "" if rng.random() < 0.2 else str(1000 + 10 * month + rng.choice((0, 0, 1)))
        row = (f"2025-{month:02d}-01", f"2025-{month:02d}-28", usage)
        rows.append(row)
        text += ",".join(row) + "\n"
    return text, rows


def _whole(canonical: str, items: list[dict[str, Any]], reviews: list[dict[str, Any]], kept: list[dict[str, Any]],
           wanted: str) -> frozenset[Any]:
    """The search as first written: the digest of the whole document for every choice."""

    if dt.built_from(canonical, items, reviews) == wanted:
        return frozenset()
    held = {i.get("record_index") for i in items} - {i.get("record_index") for i in kept}
    figures = [i.get("record_index") for i in items if i.get("record_index") in held
               and i.get("field_name") == "activity_quantity" and i.get("normalized_value") is not None]
    tries = [frozenset(held), frozenset(figures)]
    tries += [frozenset(c) for n in range(len(figures) - 1, 0, -1) for c in combinations(figures, n)]
    return next((r for r in tries if dt.built_from(canonical, dt._unmarked(items, r), reviews) == wanted), frozenset())


def test_every_choice_of_rows_is_found_as_working_it_out_whole_finds_it(tmp_path: Path,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    seen: Counter[str] = Counter()
    for seed in range(300):
        rng = random.Random(seed)
        text, rows = _file(rng)
        first = _read(tmp_path, text, rows, rng.choice(("all", "fails", "some")))
        with monkeypatch.context() as patch:
            page = _page(patch, first)
            if rng.random() < 0.7:
                page.accept()
            for item in rng.sample(first, min(len(first), rng.randint(0, 5))):
                if item["field_name"] in ("activity_quantity", "service_period_end", "facility_name"):
                    how = rng.choice(("accepted", "edited", "rejected"))
                    value = {"activity_quantity": 7, "service_period_end": "2025-09-30"}.get(item["field_name"], "Yard")
                    page.decide(item, how, value if how == "edited" else None,
                                "MMBtu" if how == "edited" and item["field_name"] == "activity_quantity" else None)
                    seen["decided"] += 1
            if rng.random() < 0.7:
                page.accept()
                _store(page, _read(tmp_path, text, rows, rng.choice(("all", "fails", "some", "wrong"))))
            results = page.store.results["DOC-HL"]
            reviews = reviews_for_latest_type(results, page.decisions())
            canonical = results[-1]["canonical_type_id"]
            items = results[-1]["items"]
            if len(results) > 1 and rng.random() < 0.7:  # as the server serves a re-read: the earlier read on its items
                times = ("2025-01-01T00:00:00+00:00", "2030-01-01T00:00:00+00:00")
                items = with_read_trail([{**r, "created_at": at} for r, at in zip(results, times)])[-1]["items"]
                seen["re-read"] += 1
        kept = dt.rec.without_held(items, reviews)
        held = sorted({i["record_index"] for i in items} - {i["record_index"] for i in kept})
        if not held:
            continue
        seen["held"] += 1
        choices = [frozenset(c) for n in range(len(held) + 1) for c in combinations(held, n)]
        for choice in choices:
            wanted = dt.built_from(canonical, dt._unmarked(items, choice), reviews)
            assert dt._released_by(canonical, items, kept, reviews, wanted) == _whole(canonical, items, reviews, kept,
                                                                                     wanted), (seed, choice, text)
            seen["choices"] += 1
        assert dt._released_by(canonical, items, kept, reviews, "none") == frozenset()
    assert seen["held"] > 20 and seen["choices"] > 200 and seen["decided"] > 50 and seen["re-read"] > 10, seen
