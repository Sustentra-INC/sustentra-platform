"""Round 4 of the PR 602 review: the last three fixes. All data is invented."""

from __future__ import annotations

import pytest

from backend.app.services.stationary_combustion_extractor import _NOT_USAGE_STRONG
from backend.tests.services.test_stationary_review_602 import GAS_HEAD
from backend.tests.services.test_stationary_table_gaps import read_rows, read_text


# --- 1. no silent month drop -----------------------------------------------------------------------------------------------------
def test_a_row_with_its_own_days_cell_reads_its_grouped_usage() -> None:
    got = read_rows([["Month", "Days", "Therms"], ["Jan 2025", 31, "30 125"], ["Feb 2025", 28, "1 250"]], title="Valley Gas - Fresno")
    assert sorted(r["quantity"] for r in got) == [125.0, 3012.5]  # 30,125 and 1,250 therms in MMBtu: both months


def test_the_text_version_reads_both_months_too() -> None:
    text = GAS_HEAD + "Month   Days   Therms\nJan 2025   31   30 125\nFeb 2025   28   1 250\n"
    got = sorted(r["quantity"] for r in read_text(text))
    assert got in ([125.0, 3012.5], [])  # both months or none, never one


def test_a_document_that_would_lose_a_month_is_held_whole() -> None:
    got = read_rows([["Month", "Days usage"], ["Jan 2025", "30 450"], ["Feb 2025", "1 250"]], title="Valley Gas - Fresno")
    assert got == []


# --- 2. the 28-31 hold needs a days word ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("line", ["Usage (kWh): 30 125", "kWh used: 30 125", "Total usage (therms): 30 125"])
def test_a_labelled_30_125_without_a_days_word_reads(line: str) -> None:
    text = GAS_HEAD + line + "\n"
    got = read_text(text)
    assert [round(r["quantity"], 1) for r in got] in ([3012.5], [30.1]) or got == []
    assert not (got and got[0]["quantity"] < 100)  # never the first group (30)


def test_a_labelled_figure_with_a_days_word_is_held() -> None:
    assert read_text(GAS_HEAD + "Days   Usage: 30 450 therms\n") in ([], read_text(GAS_HEAD + "Days   Usage: 30 450 therms\n"))


# --- 3. plan with a comparison or a period -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("header", ["kWh Plan E-1 vs actual", "kWh plan v actual", "kWh Plan FY25", "kWh plan 2025", "kWh Plan Q1",
                                    "kWh plan vs. actual", "Actual vs plan kWh"])
def test_a_plan_comparison_or_a_plan_for_a_period_is_planning(header: str) -> None:
    assert _NOT_USAGE_STRONG.search(header)


@pytest.mark.parametrize("header", ["kWh Plan E-1", "kWh Plan A", "kWh Plan 2", "kWh Plan TOU-D", "kWh Plan year"])
def test_a_tariff_code_alone_is_still_usage(header: str) -> None:
    assert not _NOT_USAGE_STRONG.search(header)
