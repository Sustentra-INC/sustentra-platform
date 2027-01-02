from __future__ import annotations

import smtplib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import botocore.client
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
    config.addinivalue_line("markers", "company_wide_default: no facility line plan, in a module that runs with one")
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


@pytest.fixture(autouse=True)
def no_real_email(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """No test may reach a real mail server. A test replaces the sender (or the transport class); one that gets as far
    as an SMTP connection or an SES call fails. The failure is raised after the test, because the app's sender
    swallows delivery errors. Yields the attempts, for the guard's own test."""

    attempts: list[str] = []

    def smtp_connect(*_args: Any, **_kwargs: Any) -> Any:
        attempts.append("SMTP")
        raise OSError("tests must not send email (SMTP)")

    api_call = botocore.client.BaseClient._make_api_call

    def aws_call(client: Any, operation: str, params: Any) -> Any:
        if client.meta.service_model.service_name in ("ses", "sesv2"):
            attempts.append("SES")
            raise OSError("tests must not send email (SES)")
        return api_call(client, operation, params)

    monkeypatch.setattr(smtplib.SMTP, "connect", smtp_connect)
    monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", aws_call)
    yield attempts
    if attempts:
        pytest.fail(f"this test reached a real email transport ({', '.join(attempts)}): replace the sender")


# --- Methodology review choices: nothing is defaulted --------------------------------------------------------------
# The tests of the arithmetic work an engagement with no Methodology choice attached: for those, and only those, AR5 and
# the 2025 Hub are attached as accepted. A test that attaches a choice, or loads one from stored Methodology rows, keeps
# it; ``@pytest.mark.methodology_gate`` leaves every engagement as production would, with nothing accepted.


# PRO-97: the default line is one Company-wide line. These modules were written for one line per facility, which is now
# what a company's line plan gives; they run with that plan. The default itself: services/test_company_wide_default.py.
_TESTS = Path(__file__).parent
_ONE_LINE_PER_FACILITY = frozenset({
    "api/test_heat_content_box.py",
    "api/test_heat_content_keeps_changes.py",
    "db/test_document_record_db.py",
    "db/test_facility_list_db.py",
    "api/test_calculation_line_review.py",
    "api/test_document_total_kept_warnings.py",
    "api/test_value_totals.py",
    "services/calc_trace/test_blend_decisions.py",
    "services/calc_trace/test_calculation_panel_review.py",
    "services/calc_trace/test_refrigerant_names.py",
    "services/test_audit_log_names.py",
    "services/test_scope_waiting_words.py",
    "db/test_calc_line_preview_db.py",
    "db/test_ai_agreement_ask_db.py",
    "db/test_ask_sustentra_db.py",
    "db/test_consolidation_mapping_db.py",
    "db/test_document_total_sequences_db.py",
    "db/test_two_quantities_record_db.py",
    "db/test_single_date_periods_db.py",
    "db/test_single_date_sequences_db.py",
    "db/test_evidence_actions.py",
    "db/test_evidence_fuels.py",
    "db/test_evidence_general.py",
    "db/test_evidence_scale_db.py",
    "db/test_exact_duplicate_totals_db.py",
    "db/test_golden_pro97_db.py",
    "db/test_halvorsen_e2e.py",
    "db/test_hand_supersede.py",
    "db/test_methodology_box_actions_db.py",
    "db/test_methodology_issues_db.py",
    "db/test_multisite_placement_db.py",
    "db/test_request_categories.py",
    "db/test_request_file_placement.py",
    "db/test_vehicle_group_ids.py",
    "db/test_workpaper_copies.py",
    "db/test_category_lock_db.py",
    "db/test_company_column_db.py",
    "db/test_ef_source_line_pick_db.py",
    "api/test_category_lock_api.py",
    "api/test_company_column_api.py",
    "api/test_company_column_auto.py",
    "services/company_column/test_company_method.py",
    "services/company_column/test_company_panel.py",
    "services/company_column/test_company_records_and_heat.py",
    "api/test_document_total_sequences.py",
    "api/test_evidence_tree.py",
    "api/test_partly_read_api.py",
    "api/test_recalculation.py",
    "api/test_workpaper_monthly_route.py",
    "services/calc_trace/test_calc_trace_decisions.py",
    "services/calc_trace/test_calc_trace_electricity_region.py",
    "services/calc_trace/test_calc_trace_fugitive.py",
    "services/calc_trace/test_calc_trace_fugitive_material_balance.py",
    "services/calc_trace/test_calc_trace_fugitive_screening.py",
    "services/calc_trace/test_calc_trace_lines.py",
    "services/calc_trace/test_calc_trace_mobile.py",
    "services/calc_trace/test_ef_source.py",
    "services/calc_trace/test_ef_sources_used.py",
    "services/calc_trace/test_line_totals.py",
    "services/calc_trace/test_stationary_all_fields_editable.py",
    "services/calc_trace/test_stationary_bill_hhv_matching.py",
    "services/calc_trace/test_stationary_equations.py",
    "services/calc_trace/test_stationary_method_defaults.py",
    "services/calc_trace/test_stationary_panel_shape.py",
    "services/calc_trace/test_stationary_step1_equations.py",
    "services/calc_trace/test_stationary_unit_conversion.py",
    "services/test_accepted_values.py",
    "services/test_account_label_and_annex_name.py",
    "services/test_ai_value_check_surfaces.py",
    "services/test_be11k_records_as_accepted.py",
    "services/test_calculation_lines.py",
    "services/test_category_lock.py",
    "services/test_company_side.py",
    "services/test_date_missing.py",
    "services/test_decision_carryover.py",
    "services/test_duplicate_flags.py",
    "services/test_engagement_recalculation_service.py",
    "services/test_facility_address_note_on_number.py",
    "services/test_facility_identifiers.py",
    "services/test_facility_placement_cases.py",
    "services/test_facility_placement_layouts.py",
    "services/test_full_quantity.py",
    "services/test_general_placement.py",
    "services/test_golden_pro97.py",
    "services/test_line_fuel.py",
    "services/test_line_plan.py",
    "services/test_market_based_residual.py",
    "services/test_meter_and_statement_date.py",
    "services/test_methodology_boxes_no_number_change.py",
    "services/test_methodology_gate.py",
    "services/test_methodology_gwp.py",
    "services/test_no_default_source.py",
    "services/test_pro97_review_fixes.py",
    "services/test_quality_counted_state.py",
    "services/test_recalculation_lines.py",
    "services/test_recalculation_lines_company.py",
    "services/test_schedule_v2.py",
    "services/test_scope2_source.py",
    "services/test_share_totals.py",
    "services/test_shared_line_shares.py",
    "services/test_two_quantities_on_a_bill.py",
    "services/test_unassigned_not_counted.py",
    "services/test_workpaper_summary_counts.py",
    "services/test_workpaper_trace_sheets.py",
    "services/test_year_end_bills.py",
})


def one_line_per_facility(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every split Level 2 with no plan of its own gets one line per facility. A module-scoped world fixture calls
    this itself: it is built before the per-test fixture below."""

    from backend.app.services import calculation_lines as cl
    from backend.app.services import line_plan

    planned = cl.planned_lines

    def facility_plan(category, level2, label, plan, facilities):
        found = planned(category, level2, label, plan, facilities)
        if found or not cl.split_by_documents(category, level2) or category == "mobile":
            return found
        return [(line_plan.PlannedLine("facility", cl.facility_anchor_id(f), str(f.get("name"))),
                 cl.facility_line(category, level2, label, f)) for f in facilities]

    monkeypatch.setattr(cl, "planned_lines", facility_plan)


@pytest.fixture(autouse=True)
def _one_line_per_facility(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if (request.node.get_closest_marker("company_wide_default") or not request.path.is_relative_to(_TESTS)
            or request.path.relative_to(_TESTS).as_posix() not in _ONE_LINE_PER_FACILITY):
        return
    one_line_per_facility(monkeypatch)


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
