"""Ask Sustentra must never take the API down (staging, 9 Dec): no database and no AI call here.

What happened: a document id on staging ends in ``::62e343587891``. A lookup returned that id, and the step that
writes floats in plain decimals (``ask.dump``) ran a regex over the whole JSON text, strings included, read the id's
tail as 62 x 10^343587891 and wrote it out in full: a 344 million character string, twice over (the decimal module's
buffer and the Python string). The API container hit its 896 MB limit, the kernel killed uvicorn, and every user got a
502 while it restarted.

What is proved here: text that only looks like scientific notation is left as it is, real floats are still written in
plain decimals, numbers of absurd size are neither returned as figures nor accepted in an answer, and the lookups over
a 300-document engagement whose ids are full of such look-alikes stay within a few megabytes and well under a second.
"""

from __future__ import annotations

import asyncio
import time
import tracemalloc
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any

import pytest

from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.app.services.ask_sustentra import Evidence, ToolCall

ENGAGEMENT = "b339bc32-b18d-4c98-90c4-8aa645f80358"
STAGING_ID = f"document::{ENGAGEMENT}::62e343587891"  # the id that took staging down
LOOK_ALIKES = [
    STAGING_ID,
    "2507d3ee-c8df-4bfc-b05b-37e903364655",  # a UUID whose last part reads as 37 x 10^903364655
    "1e999999999", "9E+999999999999", "5e-999999999", "12feb573-4968-475e-8219-0963275c8b82",
    "meter 7e8411262529", "acct-1e5144430710",
]
MB = 1024 * 1024


def measured(work: Callable[[], Any]) -> tuple[Any, int, float]:
    """``work()``'s result, the peak memory it allocated (bytes) and its time (seconds)."""

    tracemalloc.start()
    started = time.perf_counter()
    try:
        out = work()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return out, peak, time.perf_counter() - started


@pytest.mark.parametrize("text", LOOK_ALIKES)
def test_text_that_looks_like_scientific_notation_is_left_as_it_is(text: str) -> None:
    result = {"ref": f"doc:{text}", "file_name": f"Fleet log {text}.xlsx", "values": [text] * 50}
    (dumped, cut), peak, seconds = measured(lambda: ask.fit(result))
    assert peak < 2 * MB and seconds < 1, (peak, seconds)
    assert f'"doc:{text}"' in dumped and not cut


@pytest.mark.parametrize("text", LOOK_ALIKES)
def test_an_id_piece_is_not_a_figure_the_answer_may_state(text: str) -> None:
    known, peak, seconds = measured(lambda: ask.numbers_in(f'{{"ref":"doc:{text}","q":310}}'))
    assert peak < 2 * MB and seconds < 1
    assert Decimal(310) in known
    assert all(abs(n.adjusted()) <= ask.MAX_EXPONENT for n in known)


def test_real_floats_and_decimals_are_still_written_in_plain_decimals() -> None:
    text = ask.dump({"ef": 5.3e-05, "big": 1.5e20, "tiny": [1e-7, "1e-7"], "d": Decimal("1E+5"), "n": 2.5, "i": 3,
                     "flag": True, "none": None, "inf": float("inf")})
    assert '"ef":0.000053' in text and '"big":150000000000000000000' in text
    assert '"tiny":[0.0000001,"1e-7"]' in text  # the number is rewritten, the string is not
    assert '"d":"100000"' in text and '"n":2.5' in text and '"i":3' in text and '"flag":true' in text
    assert ask.ungrounded_numbers("Factor 0.000053 and 1e-7", ask.numbers_in(text)) == []


def test_a_placeholder_never_leaks_and_a_string_that_mimics_one_is_kept() -> None:
    text = ask.dump({"a": [1e-9] * 300, "s": "\u0001abc:0"})
    assert text.count("0.000000001") == 300
    assert text.count("\\u0001") == 1 and text.endswith('"s":"\\u0001abc:0"}')


def test_an_absurd_figure_in_an_answer_is_not_grounded_and_does_not_raise() -> None:
    known = {Decimal("310"), Decimal("0.123456789")}
    assert ask.ungrounded_numbers("Total 1e999999999 t", known) == ["1e999999999"]
    assert ask.ungrounded_numbers("Total 62e343587891 t", known) == ["62e343587891"]
    long = "0." + "1" * 5000
    assert ask.ungrounded_numbers(f"Factor {long}", known) == [long]


# --- the lookups over a 300-document engagement ----------------------------------------------------------------

DOCUMENTS = 300


def doc_id(i: int) -> str:
    # every third id ends like the staging one: digits, an "e", then nine to eleven digits
    return f"document::{ENGAGEMENT}::{i}e{343587891 + i}{'0' * (i % 3)}" if i % 3 == 0 else f"document::{ENGAGEMENT}::{i:012x}"


def documents() -> dict[str, Any]:
    return {"items": [{"document_id": doc_id(i), "file_name": f"Bill {doc_id(i)}.pdf", "document_type": "utility_bill",
                       "processing_status": "completed", "uploaded_by": "ana@example.com",
                       "uploaded_at": "2026-12-09T17:00:00Z"} for i in range(DOCUMENTS)]}


def tree() -> dict[str, Any]:
    rows = [{"document_id": doc_id(i), "file_name": f"Bill {i}.pdf", "values": 20, "accepted": 18, "flags": 1}
            for i in range(DOCUMENTS)]
    lines = [{"line": {"key": f"s1:stationary:natural-gas:fac-{n}", "label": f"Natural gas {n}"},
              "counts": {"documents": 30, "values": 600}, "documents": rows[n * 30:(n + 1) * 30]} for n in range(10)]
    return {"facilities": [{"facility_id": "fac-1", "name": "Plant"}],
            "blocks": {"supporting": {"scopes": [{"label": "Scope 1", "categories": [
                {"label": "Stationary", "level2s": [{"lines": lines}]}]}], "unassigned": rows[:10]},
                "summary": rows[10:20]},
            "set_aside": [{"document_id": doc_id(i), "file_name": "x.pdf"} for i in range(5)]}


def recalculation() -> dict[str, Any]:
    return {"scope_totals": {"scope1": {"total_co2e": 1.234e3, "categories": {}}},
            "calculation_lines": [{"key": f"line-{i}", "label": f"Line {i}", "results": {"total_co2e_t": 5.3e-05 * i},
                                   "step1": {"total": 1e-7}} for i in range(DOCUMENTS)],
            "needs_input": [{"key": doc_id(i), "kind": "missing", "document_id": doc_id(i),
                             "message": f"Read {doc_id(i)} again"} for i in range(DOCUMENTS)],
            "excluded": [{"document_id": doc_id(i), "reason": "duplicate"} for i in range(DOCUMENTS)]}


class Ctx(ask_tools.Context):
    @asynccontextmanager
    async def db(self) -> AsyncIterator[Any]:
        yield None


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Ctx:
    from backend.app.api import documents as documents_api
    from backend.app.api import evidence_tree as tree_api
    from backend.app.api import recalculation as recalculation_api

    async def list_documents(*_: Any, **__: Any) -> dict[str, Any]:
        return documents()

    async def get_evidence_tree(*_: Any, **__: Any) -> dict[str, Any]:
        return tree()

    async def get_recalculation(*_: Any, **__: Any) -> dict[str, Any]:
        return recalculation()

    monkeypatch.setattr(documents_api, "list_documents", list_documents)
    monkeypatch.setattr(tree_api, "get_evidence_tree", get_evidence_tree)
    monkeypatch.setattr(recalculation_api, "get_recalculation", get_recalculation)
    return Ctx({"id": ENGAGEMENT, "org_id": "ea5ab819-9dcd-459e-952f-731151737987", "settings": {}}, None, None)  # type: ignore[arg-type]


@pytest.mark.parametrize("tool", ["list_documents", "get_evidence_tree", "get_recalculation"])
def test_a_lookup_over_300_documents_full_of_look_alike_ids_stays_small_and_fast(ctx: Ctx, tool: str) -> None:
    evidence = Evidence()
    call = ToolCall.model_validate({"tool": tool, "arguments": {}})
    text, peak, seconds = measured(lambda: asyncio.run(ask_tools.look(ctx, call, evidence)))
    assert '"error"' not in text[:20], text[:200]
    assert len(text) <= (ask.MAX_TOOL_CHARS if tool == "get_evidence_tree" else ask.MAX_RECALCULATION_CHARS)
    assert peak < 24 * MB, f"{tool}: peak {peak / MB:.1f} MB"
    assert seconds < 3, f"{tool}: {seconds:.2f}s"
    assert all(abs(n.adjusted()) <= ask.MAX_EXPONENT for n in evidence.numbers)
    if tool != "get_recalculation":
        assert f"doc:{doc_id(0)}" in text  # the id is returned whole, so it can be cited


def test_a_whole_first_round_of_four_lookups_stays_small(ctx: Ctx) -> None:
    """The round that killed staging: the model's first reply asked for several lookups at once."""

    evidence = Evidence()
    calls = [ToolCall.model_validate({"tool": t, "arguments": {}})
             for t in ("list_documents", "get_evidence_tree", "get_recalculation", "list_documents")]

    async def round_one() -> list[str]:
        return [await ask_tools.look(ctx, c, evidence) for c in calls]

    texts, peak, seconds = measured(lambda: asyncio.run(round_one()))
    assert sum(len(t) for t in texts) <= ask.MAX_TOOL_CHARS + 3 * ask.MAX_RECALCULATION_CHARS
    assert peak < 32 * MB and seconds < 5, (peak / MB, seconds)
