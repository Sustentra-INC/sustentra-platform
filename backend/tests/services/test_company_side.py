"""A line's company side comes from the company's workbook when a reviewer confirmed it there, else from Setup
(Sky, 15 Dec; Claire, 16 Dec): ``company_column.company_side.choose`` is the one rule. Never the recomputed side."""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.services import ef_source
from backend.app.services.company_column import column, company_side
from backend.app.services.company_column import values as cv
from backend.app.services.company_column.values import Found, LineLocated
from backend.app.services.methodology_gwp import choice_from_records, no_choice
from backend.app.services.request_service import Actor
from backend.app.services import workpaper_export_service
from backend.tests.services.test_calculation_lines import _gas as _gas_record
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_methodology_gate import _ef_rows, _gwp_row
from backend.tests.services.test_recalculation_lines import GAS_KC, GAS_STL, _by_key, _engagement, _gas_store, _service

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
ACTOR = Actor(user_id="U-1", name="Rita Reviewer", login="rita@example.test")
CELLS = {("WB-1", "Calc", "N30"): "1234.5", ("WB-1", "Calc", "G25"): "60000"}
TOTAL = Found("total", 1234.5, "t CO2e", "Calc", "N30", "1234.5", "rules", "the line's total")
ACTIVITY = Found("activity.total", 60000.0, "MMBtu", "Calc", "G25", "60000", "rules", "the line's activity total")


def _read(document_id: str, sheet: str, cell: str) -> str | None:
    return CELLS.get((document_id, sheet, cell))


def _located(*found: Found) -> dict[str, Any]:
    return column.located_record(LineLocated({f.value_id: f for f in found}, {}), document_id="WB-1",
                                 file_name="company.xlsx", at="2026-12-16T12:00:00.000Z",
                                 by={"name": "Rita", "login": "r"}, ai="off", read_in_part=False, level=cv.LINE)


def _decide(record: dict[str, Any], value_id: str, action: str, **kw: Any) -> dict[str, Any]:
    spec = cv.spec(value_id, cv.LINE)
    assert spec is not None
    return column.decide(record, spec, action, read_cell=_read, actor=ACTOR, now=NOW, **kw)


def _events(line_key: str, located: dict[str, Any] | None, **records: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if located is not None:
        out.append({"target": "company", "line_key": line_key, "target_id": "located", "record": located})
    out += [{"target": "company", "line_key": line_key, "target_id": vid.replace("_", "."), "record": rec}
            for vid, rec in records.items()]
    return out


def _accepted_total(located: dict[str, Any] | None = None) -> dict[str, Any]:
    located = located or _located(TOTAL)
    return _decide(column.seeded(None, "total", located), "total", "accept")


def _run(events: list[dict[str, Any]] | None, *, gated: bool = False, **recalculation: Any) -> dict[str, Any]:
    engagement = _engagement(recalculation=recalculation)
    if not gated:
        engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row()})
        engagement["methodology_ef_sources"] = ef_source.choice_from_records(_ef_rows("s1", "s2"))
    else:
        engagement["methodology_gwp"] = no_choice()
    if events is not None:
        engagement[company_side.ATTACHED] = events
    return _service(_gas_store()).recalculate(engagement, _own)


# --- the rule ------------------------------------------------------------------------------------------------------
def test_choose_prefers_confirmed_workbook_figures_then_typed_then_none() -> None:
    workbook = company_side.WorkbookFigures(total_co2e_t=10.0)
    assert company_side.choose(5.0, {"quantity": 1, "unit": "MMBtu"}, workbook) == company_side.CompanySide(
        10.0, None, "workbook")  # the whole line from one place: no typed activity beside a workbook total
    assert company_side.choose(5.0, None, company_side.WorkbookFigures()).source == "typed"
    assert company_side.choose(None, None, None) == company_side.CompanySide()


def test_accepted_workbook_total_beats_the_typed_one() -> None:
    located = _located(TOTAL)
    kc = _by_key(_run(_events(GAS_KC, located, total=_accepted_total(located)), reported_lines={GAS_KC: 3000.0}))[GAS_KC]
    assert kc["reported_total_co2e_t"] == pytest.approx(1234.5)
    assert kc["difference_t"] == pytest.approx(kc["results"]["total_co2e_t"] - 1234.5)
    assert kc["company_source"] == "workbook"


def test_edited_workbook_value_beats_typed_and_is_converted_to_tonnes() -> None:
    located = _located(TOTAL)
    edited = _decide(_accepted_total(located), "total", "edit", value=2_000_000, unit="kg CO2e")
    kc = _by_key(_run(_events(GAS_KC, located, total=edited), reported_lines={GAS_KC: 3000.0}))[GAS_KC]
    assert kc["reported_total_co2e_t"] == pytest.approx(2000.0)
    assert kc["company_source"] == "workbook"


def test_an_accepted_workbook_activity_is_run_through_the_lines_factors() -> None:
    located = _located(ACTIVITY)
    activity = _decide(column.seeded(None, "activity.total", located), "activity.total", "accept")
    kc = _by_key(_run(_events(GAS_KC, located, activity_total=activity),
                      reported_activity={GAS_KC: {"quantity": 1, "unit": "MMBtu"}}))[GAS_KC]
    assert kc["company"]["activity"] == {"quantity": 60000.0, "unit": "MMBtu"}
    assert kc["results"]["company_total_co2e_t"] == pytest.approx(kc["results"]["total_co2e_t"] * 60000 / 65000)
    assert kc["company_source"] == "workbook"


@pytest.mark.parametrize("state", ["rejected", "pending"])
def test_rejected_or_pending_workbook_values_fall_back_to_typed(state: str) -> None:
    located = _located(TOTAL)
    record = column.seeded(None, "total", located)
    if state == "rejected":
        record = _decide(record, "total", "reject", reason="the quarter, not the year")
    kc = _by_key(_run(_events(GAS_KC, located, total=record), reported_lines={GAS_KC: 3000.0}))[GAS_KC]
    assert kc["reported_total_co2e_t"] == 3000.0 and kc["company_source"] == "typed"


def test_revert_restores_the_previous_state() -> None:
    located = _located(TOTAL)
    accepted = _accepted_total(located)
    edited = _decide(accepted, "total", "edit", value=999, unit="t CO2e")
    back = _decide(edited, "total", "revert")  # to the accepted 1,234.5
    kc = _by_key(_run(_events(GAS_KC, located, total=back), reported_lines={GAS_KC: 3000.0}))[GAS_KC]
    assert kc["reported_total_co2e_t"] == pytest.approx(1234.5) and kc["company_source"] == "workbook"
    pending = _decide(back, "total", "revert")  # to the suggestion only: no company value
    kc = _by_key(_run(_events(GAS_KC, located, total=pending), reported_lines={GAS_KC: 3000.0}))[GAS_KC]
    assert kc["reported_total_co2e_t"] == 3000.0 and kc["company_source"] == "typed"


def test_no_company_figure_at_all_leaves_the_company_side_empty() -> None:
    result = _run([])
    for line in result["calculation_lines"]:
        assert line["company_source"] is None and line["reported_total_co2e_t"] is None
        assert line["company"] is None and "company_total_co2e_t" not in (line["results"] or {})


def test_a_workbook_value_with_no_usable_unit_is_not_used_and_is_flagged() -> None:
    located = _located(TOTAL, ACTIVITY)
    total = _decide(column.seeded(None, "total", located), "total", "edit", value=50, unit="gal")
    activity = _decide(column.seeded(None, "activity.total", located), "activity.total", "edit", value=7,
                       unit="widgets")
    kc = _by_key(_run(_events(GAS_KC, located, total=total, activity_total=activity),
                      reported_lines={GAS_KC: 3000.0}))[GAS_KC]
    assert kc["reported_total_co2e_t"] == 3000.0 and kc["company_source"] == "typed"
    assert company_side.UNUSABLE_FLAG in kc["flags"]
    assert {u["id"] for u in kc["company_workbook_unusable"]} == {"total", "activity.total"}


def test_another_lines_or_the_engagement_wide_values_do_not_reach_this_line() -> None:
    located = _located(TOTAL)
    events = _events(GAS_STL, located, total=_accepted_total(located))
    events += [{**e, "line_key": cv.ENGAGEMENT_KEY} for e in _events(GAS_KC, located, total=_accepted_total(located))]
    lines = _by_key(_run(events, reported_lines={GAS_KC: 3000.0}))
    assert lines[GAS_KC]["reported_total_co2e_t"] == 3000.0 and lines[GAS_KC]["company_source"] == "typed"
    assert lines[GAS_STL]["company_source"] == "workbook"


def test_the_recomputed_side_is_untouched_by_a_workbook_figure() -> None:
    located = _located(TOTAL, ACTIVITY)
    activity = _decide(column.seeded(None, "activity.total", located), "activity.total", "accept")
    plain = _by_key(_run(None))[GAS_KC]
    with_wb = _by_key(_run(_events(GAS_KC, located, total=_accepted_total(located), activity_total=activity)))[GAS_KC]
    for key in ("sum_co2e_t", "total_co2e_t", "mass_t", "gas_co2e_t"):
        assert with_wb["results"][key] == plain["results"][key]
    assert with_wb["step1"] == plain["step1"]


def test_the_methodology_gate_empties_recomputed_while_the_company_side_shows() -> None:
    located = _located(TOTAL)
    kc = _by_key(_run(_events(GAS_KC, located, total=_accepted_total(located)), gated=True))[GAS_KC]
    assert kc["results"]["total_co2e_t"] is None and kc["difference_t"] is None
    assert kc["recomputed_awaiting"]["reason"] == "methodology_not_accepted"
    assert kc["reported_total_co2e_t"] == pytest.approx(1234.5) and kc["company_source"] == "workbook"


# --- what the workpaper and Sustentra's AI read ----------------------------------------------------------------------
def test_the_workpaper_lists_each_lines_company_figure_and_where_it_came_from() -> None:
    located = _located(TOTAL)
    result = _run(_events(GAS_KC, located, total=_accepted_total(located)), reported_lines={GAS_STL: 5.0})
    rows = workpaper_export_service._company_rows(result)  # noqa: SLF001
    by_source = {r[-2]: r for r in rows}
    assert by_source["Company workbook (confirmed)"][2] == pytest.approx(1234.5)
    assert by_source["Typed on Verification"][2] == 5.0
    assert workpaper_export_service._company_rows(_run([])) == []  # noqa: SLF001 - no sheet for none


def test_the_workpaper_file_has_the_company_figures_sheet() -> None:
    located = _located(TOTAL)
    content = workpaper_export_service.build_workbook(
        engagement={"name": "FY2025", "client_name": "Acme Foods", "settings": {}},
        recalculation=_run(_events(GAS_KC, located, total=_accepted_total(located))), register={}, items=[],
        exported_by="member@acme.test")
    book = load_workbook(io.BytesIO(content))
    sheet = book["Company figures"]
    values = [[c.value for c in row] for row in sheet.iter_rows(min_row=3)]
    assert values[0][-2] == "Company workbook (confirmed)"


def test_ask_sustentra_reads_the_company_figure_and_its_source(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.api import recalculation as recalculation_api
    from backend.app.services import ask_tools
    from backend.app.services.ask_sustentra import Evidence, ToolCall

    located = _located(TOTAL)
    result = _run(_events(GAS_KC, located, total=_accepted_total(located)), reported_lines={GAS_STL: 5.0})

    async def get_recalculation(*_: Any, **__: Any) -> dict[str, Any]:
        return result

    class Ctx(ask_tools.Context):
        @asynccontextmanager
        async def db(self) -> AsyncIterator[Any]:
            yield None

    monkeypatch.setattr(recalculation_api, "get_recalculation", get_recalculation)
    ctx = Ctx({"id": "b339bc32-b18d-4c98-90c4-8aa645f80358", "org_id": "ea5ab819-9dcd-459e-952f-731151737987",
               "settings": {}}, None, None)  # type: ignore[arg-type]
    text = asyncio.run(ask_tools.look(ctx, ToolCall.model_validate({"tool": "get_recalculation", "arguments": {}}),
                                      Evidence()))
    lines = {ln["line_key"]: ln for ln in json.loads(text)["lines"]}
    assert lines[GAS_KC]["company_source"] == "workbook"
    assert lines[GAS_KC]["reported_total_co2e_t"] == 1235  # whole tonnes, as the screens show it
    assert "co2e_t_computed_by_sustentra_from_company_activity" in lines[GAS_KC]
    assert lines[GAS_STL]["company_source"] == "typed"


# --- review of #616 ------------------------------------------------------------------------------------------------
def test_a_negative_total_or_an_activity_of_another_kind_than_the_line_is_not_used_and_falls_back() -> None:
    located = _located(TOTAL, ACTIVITY)
    total = _decide(column.seeded(None, "total", located), "total", "edit", value=-5, unit="t CO2e")
    activity = _decide(column.seeded(None, "activity.total", located), "activity.total", "edit", value=7, unit="kg")
    kc = _by_key(_run(_events(GAS_KC, located, total=total, activity_total=activity),
                      reported_lines={GAS_KC: 3000.0}))[GAS_KC]
    assert kc["reported_total_co2e_t"] == 3000.0 and kc["company_source"] == "typed"
    reasons = {u["id"]: u["message"] for u in kc["company_workbook_unusable"]}
    assert "below 0" in reasons["total"] and "another kind" in reasons["activity.total"]


def test_before_methodology_accept_the_co2e_computed_from_the_companys_activity_is_empty_too() -> None:
    located = _located(TOTAL, ACTIVITY)
    activity = _decide(column.seeded(None, "activity.total", located), "activity.total", "accept")
    kc = _by_key(_run(_events(GAS_KC, located, total=_accepted_total(located), activity_total=activity),
                      gated=True))[GAS_KC]
    assert kc["reported_total_co2e_t"] == pytest.approx(1234.5)  # the company's own stated figure stays
    assert kc["results"]["company_total_co2e_t"] is None and kc["results"]["difference_to_company_t"] is None
    assert kc["results"]["company_gas_co2e_t"] is None
    assert kc["company"]["results"]["total_co2e_t"] is None
    for row in kc["step3"]["gases"]:
        assert row["co2e_t"] is None and row["company_co2e_t"] is None and row["difference_to_company_t"] is None
    assert all(row["co2e_t"] is None for row in kc["company"]["step3"]["gases"])
    assert kc["company"]["activity"] == {"quantity": 60000.0, "unit": "MMBtu"}  # the company's own activity stays


@pytest.mark.parametrize("gated", [False, True])
def test_a_line_with_only_workbook_figures_shows_no_recomputed_number_anywhere(gated: bool) -> None:
    key = "s1:stationary:natural-gas:fac-stl2"
    store = FakeStore()
    store.add_document("OTHER", "CT-S1-FUELQTY", [_gas_record(10)])
    located = _located(TOTAL)
    engagement = _engagement(recalculation={})
    if not gated:
        engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row()})
        engagement["methodology_ef_sources"] = ef_source.choice_from_records(_ef_rows("s1", "s2"))
    engagement[company_side.ATTACHED] = _events(key, located, total=_accepted_total(located))
    line = _by_key(_service(store).recalculate(engagement, _own, with_traces=True))[key]
    assert "no_evidence" in line["flags"] and line["company_source"] == "workbook"
    assert line["reported_total_co2e_t"] == pytest.approx(1234.5)
    assert line["results"]["total_co2e_t"] is None and line["results"]["sum_co2e_t"] is None
    assert line["difference_t"] is None
    assert all(row.get("co2e_t") is None for row in line["step3"]["gases"])
    if line.get("trace"):
        assert line["trace"]["result"]["recomputed"] is None


def test_a_workbook_key_that_matches_no_line_is_named_workbook() -> None:
    located = _located(TOTAL)
    result = _run(_events("s1:stationary:natural-gas:fac-nowhere", located, total=_accepted_total(located)))
    assert result["calculation_line_inputs"]["unknown_line_keys"] == [
        {"setting": "workbook", "key": "s1:stationary:natural-gas:fac-nowhere"}]
