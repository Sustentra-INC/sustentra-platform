from __future__ import annotations

from typing import Any

import pytest

from backend.tests.methodology_gate_support import ef_accepted, gwp_accepted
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


# --- Methodology review choices: nothing is defaulted --------------------------------------------------------------
# The tests of the arithmetic work an engagement with no Methodology choice attached: for those, and only those, AR5 and
# the 2025 Hub are attached as accepted. A test that attaches a choice, or loads one from stored Methodology rows, keeps
# it; ``@pytest.mark.methodology_gate`` leaves every engagement as production would, with nothing accepted.


@pytest.fixture(autouse=True)
def _accepted_choices_when_none_is_attached(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("methodology_gate"):
        return
    from backend.app.services import methodology_gwp
    from backend.app.services.engagement_recalculation_service import EngagementRecalculationService

    recalculate, attach = EngagementRecalculationService.recalculate, methodology_gwp.attach_choice

    def accepted_when_nothing_attached(self: Any, engagement: dict, *args: Any, **kwargs: Any) -> dict:
        engagement = {"methodology_gwp": gwp_accepted(), "methodology_ef_sources": ef_accepted(), **engagement}
        return recalculate(self, engagement, *args, **kwargs)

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
        keep = dict(engagement)
        gwp, ef = out["methodology_gwp"], out["methodology_ef_sources"]
        if gwp["source"] != "none" or any(k == methodology_gwp.FIELD_ID or k.startswith(f"{methodology_gwp.FIELD_ID}:")
                                          for k in seen):
            keep["methodology_gwp"] = out["methodology_gwp"]  # a stored GWP row, accepted or not
        if any(s["origin"] != "none" for s in ef.values()) or any(
                k.startswith(tuple(f"{p}:" for p in ef_source.ROW_PREFIX.values())) for k in seen):
            keep["methodology_ef_sources"] = out["methodology_ef_sources"]  # a stored factor row, accepted or not
        return keep

    monkeypatch.setattr(EngagementRecalculationService, "recalculate", accepted_when_nothing_attached)
    monkeypatch.setattr(methodology_gwp, "attach_choice", attach_only_stored)
