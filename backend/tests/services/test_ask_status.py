"""A state said of a document or a value is held to its record (invented data)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from backend.app.services import ask_status
from backend.app.services.ask_sustentra import MARKER, grounded
from backend.app.services.ask_tools import percent, tonnes


def doc(name: str, *values: tuple[int, bool], **flags: bool) -> ask_status.DocState:
    return ask_status.DocState(name, tuple((Decimal(n), ok) for n, ok in values), **flags)


STATES = {"W": doc("waiting.pdf", (11, False)), "A": doc("done.pdf", (12, True)),
          "P": doc("part.pdf", (13, True), (14, False)), "D": doc("twice.pdf", (15, True), flagged=True),
          "X": doc("old.pdf", (16, True), withdrawn=True, aside=True)}


@pytest.mark.parametrize("answer", [
    "waiting.pdf is accepted and holds 11 therms [doc:W].",
    "waiting.pdf holds 11 therms. It is accepted [doc:W].",
    "waiting.pdf holds 11 therms, accepted [doc:W].",
    "The 11 therms are accepted [doc:W].",
    "Kent used 11 accepted therms [doc:W].",
    "All documents are accepted [doc:A].",
    "Nothing is waiting for review [doc:A].",
    "None of the values is accepted [doc:A].",
    "part.pdf is fully accepted [doc:P].",
    "The 14 therms are accepted [doc:P].",
    "done.pdf is not accepted yet [doc:A].",
    "done.pdf is waiting for review [doc:A].",
    "done.pdf has been withdrawn [doc:A].",
    "done.pdf is set aside [doc:A].",
    "done.pdf is a possible duplicate [doc:A].",
    "twice.pdf is not a duplicate [doc:D].",
    "old.pdf has not been withdrawn [doc:X].",
    "waiting.pdf is partly accepted [doc:W].",
    "done.pdf is accepted and waiting.pdf is accepted [doc:A][doc:W].",
    "waiting.pdf has no duplicates and is accepted [doc:W].",
])
def test_a_false_state_is_refused(answer: str) -> None:
    assert ask_status.problems(answer, ["doc:W"] if "doc:" not in answer else [], STATES, MARKER)


@pytest.mark.parametrize("answer", [
    "done.pdf is accepted and holds 12 therms [doc:A].",
    "waiting.pdf is not accepted yet [doc:W].",
    "waiting.pdf is waiting for review and holds 11 therms [doc:W].",
    "waiting.pdf has not been accepted [doc:W].",
    "waiting.pdf is still to be reviewed; done.pdf is accepted [doc:W][doc:A].",
    "done.pdf is accepted but waiting.pdf is waiting [doc:A][doc:W].",
    "The 13 therms are accepted, and the 14 therms are not yet accepted [doc:P].",
    "part.pdf is partly accepted [doc:P].",
    "Not every document is accepted [doc:P].",
    "twice.pdf is a possible duplicate [doc:D].",
    "done.pdf is not a duplicate [doc:A].",
    "done.pdf has no duplicates and is accepted [doc:A].",
    "No values are pending [doc:A].",
    "old.pdf was withdrawn and set aside [doc:X].",
    "Only accepted values are counted [line:s1:x].",
    "A value counts once it is accepted [doc:W].",
    "The boundary approach is accepted [eng:setup].",
    "One request is waiting on the client [req:1].",
    "The exclusion is waiting for Accept on Methodology review [meth:x].",
    "Kent used 11 therms of natural gas [doc:W].",
])
def test_a_true_state_passes(answer: str) -> None:
    assert ask_status.problems(answer, [], STATES, MARKER) == []


def test_what_is_not_nothing_is_never_zero() -> None:
    assert tonnes(0.3) == 0.3 and tonnes(-0.2) == -0.2 and tonnes(0) == 0 and percent(0.004) == 0.004
    assert not grounded("0", {Decimal("0.0000002")}) and not grounded("0.0", {Decimal("0.03")})
    assert not grounded("0", {Decimal("0.3")}, {(Decimal(0), 0)}) and grounded("0", {Decimal(0)})
