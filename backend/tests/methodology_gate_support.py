"""Claire's Q2 (16 Dec) in tests: which Methodology choices a test treats as accepted although none is.

The autouse fixture in ``backend/tests/conftest.py`` opens the gate for a choice an engagement does not attach. A test
of the factor or GWP arithmetic that attaches a default choice on purpose (to compare it with another) opens the gate
for it with ``gate_open()``. The gate itself is tested in ``services/test_methodology_gate.py``.
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager

EVERY = frozenset({"gwp_set", "ef_source_s1", "ef_source_s2"})
# the choices the engagement in the current recalculation does not attach (set by the conftest fixture)
GATE_OPEN: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar("methodology_gate_open", default=frozenset())
# the choices a test opened on purpose with ``gate_open``
FORCED: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar("methodology_gate_forced", default=frozenset())


@contextmanager
def gate_open(choices: frozenset[str] = EVERY) -> Iterator[None]:
    token = FORCED.set(FORCED.get() | choices)
    try:
        yield
    finally:
        FORCED.reset(token)
