from __future__ import annotations

from typing import Any

import pytest

from backend.tests.methodology_gate_support import FORCED, GATE_OPEN as _GATE_OPEN
from backend.tests.db._db_contract import (
    DatabaseContractError,
    required_database_mode_from_env,
    validate_required_database_setup,
)


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("database")
    group.addoption(
        "--require-test-db",
        action="store_true",
        default=False,
        help=(
            "Fail early unless TEST_DATABASE_URL/TEST_APP_DATABASE_URL point to a reachable, "
            "migrated, disposable PostgreSQL test database."
        ),
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "requires_test_db: marks tests that rely on TEST_DATABASE_URL and TEST_APP_DATABASE_URL",
    )
    config.addinivalue_line("markers", "methodology_gate: close the Methodology gate even when nothing is attached")


def _is_required_database_mode(config: pytest.Config) -> bool:
    return bool(config.getoption("--require-test-db")) or required_database_mode_from_env()


def pytest_collection_finish(session: pytest.Session) -> None:
    if not _is_required_database_mode(session.config):
        return

    has_db_tests = any(
        item.nodeid.replace("\\", "/").startswith("backend/tests/db/")
        for item in session.items
    )
    if not has_db_tests:
        return

    try:
        validate_required_database_setup(required=True)
    except DatabaseContractError as exc:
        raise pytest.UsageError(f"Required test-database validation failed: {exc}") from exc


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    """Say it out loud when the DB tests were skipped by the disposable-data gate.

    Without this, a local run with TEST_DATABASE_URL set but TEST_DB_DISPOSABLE unset
    looks green while ~270 integration tests never ran.
    """
    skipped = terminalreporter.stats.get("skipped", [])
    gated = sum(1 for report in skipped if "TEST_DB_DISPOSABLE" in str(report.longrepr))
    if gated:
        terminalreporter.write_sep(
            "!", f"{gated} DB integration tests were SKIPPED: set TEST_DB_DISPOSABLE=1 (disposable test DB only)",
            yellow=True,
        )


# --- Claire's Q2 (16 Dec): recomputed figures wait for Accept on Methodology review ---------------------------------
# The tests written before the rule work an engagement with no Methodology choice attached and check the arithmetic:
# for those, and only those, the gate is open for the choice not attached (every label, flag and default is
# unchanged). A test that attaches a choice (``methodology_gwp`` for the GWP set, ``methodology_ef_sources`` for the
# emission factor sources; the default included), or loads one from stored Methodology rows, sees that choice gated as
# production does; ``@pytest.mark.methodology_gate`` closes the gate for every engagement.


@pytest.fixture(autouse=True)
def _no_methodology_choice_attached_calculates_as_before(request: pytest.FixtureRequest,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("methodology_gate"):
        return
    from backend.app.services import methodology_gate, methodology_gwp
    from backend.app.services.engagement_recalculation_service import EngagementRecalculationService

    gate_of, recalculate, attach = methodology_gate.gate_of, EngagementRecalculationService.recalculate, \
        methodology_gwp.attach_choice

    def gate(*args: Any, **kwargs: Any) -> methodology_gate.Gate:
        found = gate_of(*args, **kwargs)
        return methodology_gate.Gate(found.missing - _GATE_OPEN.get() - FORCED.get())

    def open_when_nothing_attached(self: Any, engagement: dict, *args: Any, **kwargs: Any) -> dict:
        unattached = set()
        if "methodology_gwp" not in engagement:
            unattached.add(methodology_gate.GWP)
        if "methodology_ef_sources" not in engagement:
            unattached |= {methodology_gate.EF_S1, methodology_gate.EF_S2}
        token = _GATE_OPEN.set(frozenset(unattached))
        try:
            return recalculate(self, engagement, *args, **kwargs)
        finally:
            _GATE_OPEN.reset(token)

    async def attach_only_stored(db: Any, engagement: dict) -> dict:  # no stored Methodology row: nothing attached
        from backend.app.services import ef_source, workpaper_item_service

        # the rows production reads anyway, seen on their way (no statement of our own: the scale test counts them)
        seen: list[str] = []
        list_items = workpaper_item_service.list_items

        async def seeing(*args: Any, **kwargs: Any) -> Any:
            rows = await list_items(*args, **kwargs)
            seen.extend(str(r["item_key"]) for r in rows)
            return rows

        workpaper_item_service.list_items = seeing  # type: ignore[assignment]
        try:
            out = await attach(db, engagement)
        finally:
            workpaper_item_service.list_items = list_items  # type: ignore[assignment]
        gwp, ef = out["methodology_gwp"], out["methodology_ef_sources"]
        keep = dict(engagement)
        if gwp["source"] != "default" or gwp.get("info") or any(
                k == methodology_gwp.FIELD_ID or k.startswith(f"{methodology_gwp.FIELD_ID}:") for k in seen):
            keep["methodology_gwp"] = gwp  # a stored GWP row, accepted or not, is the Q2 case: never opened
        if not all(s.get("origin") == "default" and s.get("row") is None for s in ef.values()) or any(
                k.startswith(tuple(f"{p}:" for p in ef_source.ROW_PREFIX.values())) for k in seen):
            keep["methodology_ef_sources"] = ef  # a stored factor row, accepted or not: never opened
        return keep

    monkeypatch.setattr(methodology_gate, "gate_of", gate)
    monkeypatch.setattr(EngagementRecalculationService, "recalculate", open_when_nothing_attached)
    monkeypatch.setattr(methodology_gwp, "attach_choice", attach_only_stored)
