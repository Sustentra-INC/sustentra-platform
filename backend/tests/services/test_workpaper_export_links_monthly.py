"""DB-11: the workpaper's links back to its sources, and its Monthly sheet. Fictional data only; every expected
figure is worked by hand in the comment beside it."""

from __future__ import annotations

import io
from datetime import date
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.services import calculation_lines as cl
from backend.app.services.workpaper_export_service import (
    build_workbook,
    build_workbook_with_fingerprint,
    reconciliation_entries,
)

LINE = "s1:stationary:natural-gas:fac-harbor"


def _row(document_id: str, file_name: str, quantity: float) -> dict[str, Any]:
    return {"document_id": document_id, "file_name": file_name, "quantity": quantity, "unit": "therms",
            "counted_quantity": quantity, "share_in_period": 1, "candidate_id": f"c-{document_id}"}


def _recalculation(*, with_documents: bool = True) -> dict[str, Any]:
    rows = [_row("doc-1", "harbor-bill-a.pdf", 310.0), _row("doc-2", "=harbor-bill-b.pdf", 200.0)]
    node = lambda label, step: {"step": step, "label": label, "kind": "category", "scope": "scope1",  # noqa: E731
                                "unit": "t CO2e", "formula": "x", "co2e_t": 1.0, "status": "complete", "terms": [],
                                "missing": [], "lower_bound": False, "flags": [], "counted_as_zero": []}
    nodes = {key: node(key, "step_1a") for key in
             ("stationary_combustion_total", "mobile_combustion_total", "fugitive_total", "scope1_total",
              "inventory_location_total")}
    nodes["inventory_location_total"]["step"] = "step_2"
    output = lambda key, row: {"key": key, "label": key, "workbook_row": row, "requirement": "Optional",  # noqa: E731
                               "unit": "t CO2e", "reported": 1.0, "recalculated": 1.0, "status": "within_tolerance",
                               "missing": [], "counted_as_zero": []}
    return {
        "calculation_lines": [{"key": LINE, "category": "stationary", "level2": "Natural gas", "label": "Harbor plant",
                               "step1": {"rows": rows if with_documents else []}}],
        "categories": {"fugitive_refrigerants": {"details": {"inputs": [{"fuel": "R-410A", "documents": [
            {"document_id": "doc-3", "record": "leak-log.pdf (record 1)", "quantity": 2, "unit": "lb",
             "share_in_period": 1}]}]}}},
        "comparisons": [{"key": "scope1_total", "data_point": "Scope 1 (Total)", "unit": "t CO2e", "reported": 1.0,
                         "recalculated": 1.0, "status": "within_tolerance"},
                        {"key": "scope1_hfcs", "data_point": "Scope 1 HFCs", "unit": "t", "reported": None,
                         "recalculated": None, "status": "not_recalculated"},
                        {"key": "scope1_oddity", "data_point": "Scope 1 oddity", "unit": "t", "reported": None,
                         "recalculated": None, "status": "not_recalculated"}],
        "rollup": {"categories": {}, "nodes": nodes,
                   "steps": [{"key": "step_1a", "label": "1a", "node_keys": list(nodes)[:4]},
                             {"key": "step_2", "label": "2", "node_keys": ["inventory_location_total"]}],
                   "final_outputs": [output("scope1_total", 22), output("stationary_combustion_total", 43),
                                     output("mobile_combustion_total", 44), output("fugitive_total", 46)]},
    }


def _register() -> dict[str, Any]:
    docs = [{"document_id": d, "file_name": n, "canonical_type_id": None, "candidate_count": 1}
            for d, n in (("doc-3", "leak-log.pdf"), ("doc-1", "harbor-bill-a.pdf"), ("doc-2", "=harbor-bill-b.pdf"))]
    return {"documents": docs, "values": []}


def _build(recalculation: dict[str, Any] | None = None, **extra: Any) -> Any:
    data = build_workbook(engagement={"name": "Fictional Co FY2025"}, recalculation=_recalculation() if recalculation is None else recalculation,
                          register=_register(), items=[], exported_by="a@example.test", **extra)
    return load_workbook(io.BytesIO(data))


def _where(sheet: Any, row: int, column: int) -> str | None:
    link = sheet.cell(row=row, column=column).hyperlink
    return link.location if link else None


def _row_of(sheet: Any, text: str, column: int = 2) -> int:
    return next(c.row for c in sheet[get_letter(column)] if c.value == text)


def get_letter(index: int) -> str:
    return "ABCDEFGHIJ"[index - 1]


def test_final_outputs_data_points_and_roll_up_link_to_the_first_sources_row() -> None:
    book = _build()
    sources = book["Sources"]
    # note line is row 1, header row 2: the line's two bills are rows 3 and 4, the leak log (not on a line) row 5
    assert [sources.cell(row=r, column=3).value for r in (3, 4, 5)] == [
        "harbor-bill-a.pdf", "=harbor-bill-b.pdf", "leak-log.pdf"]
    final = book["Final outputs"]
    assert _where(final, _row_of(final, "stationary_combustion_total"), 2) == "'Sources'!A3"
    assert _where(final, _row_of(final, "fugitive_total"), 2) == "'Sources'!A5"
    assert _where(final, _row_of(final, "scope1_total"), 2) == "'Sources'!A3"  # the first of its categories' rows
    assert _where(final, _row_of(final, "mobile_combustion_total"), 2) is None  # no documents: no link
    points = book["Data points"]
    assert _where(points, _row_of(points, "Scope 1 (Total)"), 2) == "'Sources'!A3"
    assert _where(points, _row_of(points, "Scope 1 HFCs"), 2) == "'Sources'!A5"  # HFCs come from the fugitive source
    assert _where(points, _row_of(points, "Scope 1 oddity"), 2) is None  # a data point that is no roll-up row
    roll = book["Roll-up"]
    assert _where(roll, _row_of(roll, "fugitive_total"), 2) == "'Sources'!A5"
    assert _where(roll, _row_of(roll, "inventory_location_total"), 2) == "'Sources'!A3"
    assert _where(roll, _row_of(roll, "mobile_combustion_total"), 2) is None


def test_each_sources_row_links_to_its_document_on_the_evidence_sheet() -> None:
    book = _build()
    sources, evidence = book["Sources"], book["Evidence"]
    # Evidence order here is leak-log (row 2), bill a (row 3), bill b (row 4)
    assert [_where(sources, r, 3) for r in (3, 4, 5)] == ["'Evidence'!A3", "'Evidence'!A4", "'Evidence'!A2"]
    for row in (3, 4, 5):
        target = int(_where(sources, row, 3).rsplit("A", 1)[1])
        assert evidence.cell(row=target, column=1).value == sources.cell(row=row, column=3).value


def test_a_file_name_that_starts_with_an_equals_sign_stays_text_and_still_links() -> None:
    cell = _build()["Sources"]["C4"]
    assert cell.value == "=harbor-bill-b.pdf" and cell.data_type == "s" and cell.hyperlink is not None


def test_links_survive_sheet_protection() -> None:
    book = _build()
    for name in ("Final outputs", "Sources"):
        sheet = book[name]
        assert sheet.protection.sheet is True and not sheet.protection.selectLockedCells  # locked cells stay clickable
    assert _where(book["Sources"], 3, 3) == "'Evidence'!A3"


def test_a_line_with_no_documents_has_no_link_and_no_row_to_point_at() -> None:
    book = _build(_recalculation(with_documents=False))
    final = book["Final outputs"]
    assert _where(final, _row_of(final, "stationary_combustion_total"), 2) is None
    assert _where(final, _row_of(final, "scope1_total"), 2) == "'Sources'!A3"  # the leak log is now the first row
    assert book["Sources"]["C3"].value == "leak-log.pdf"


def test_no_lines_at_all_builds_without_links() -> None:
    book = _build({}, monthly={})
    assert [s.title for s in book.worksheets if s.title in ("Monthly", "Sources")] == ["Sources", "Monthly"]
    assert book["Monthly"].max_row == 2  # the note and the header only
    assert not any(c.hyperlink for sheet in book.worksheets for row in sheet.iter_rows() for c in row)


def _schedule() -> dict[str, list[dict[str, Any]]]:
    year = (date(2025, 1, 1), date(2025, 12, 31))
    bill = cl.Covered(date(2025, 1, 15), date(2025, 2, 14), 310.0, "therms", True, "doc-1")
    return {LINE: cl.month_coverage(year, [bill]),
            "s1:stationary:natural-gas:fac-annex": cl.month_coverage(year, [
                cl.Covered(date(2025, 3, 1), date(2025, 3, 31), 100.0, "therms", True, "doc-9"),
                cl.Covered(date(2025, 4, 1), date(2025, 4, 30), 50.0, "therms", False, "doc-8")])}


def test_the_monthly_sheet_splits_a_bill_over_two_months_by_days() -> None:
    sheet = _build(monthly=_schedule())["Monthly"]
    header = [c.value for c in sheet[2]]
    assert header == ["Category", "Line", "Month", "Quantity", "Unit", "Status", "Documents", "Notes"]
    rows = {(r[1].value, r[2].value): [c.value for c in r] for r in sheet.iter_rows(min_row=3)}
    name = "Natural gas, Harbor plant"
    # 15 Jan to 14 Feb is 31 days: 17 in January (15th to 31st), 14 in February (1st to 14th)
    jan, feb = rows[(name, "2025-01")], rows[(name, "2025-02")]
    assert jan[3] == pytest.approx(310.0 * 17 / 31, rel=1e-12) and jan[3] == pytest.approx(170.0, rel=1e-12)
    assert feb[3] == pytest.approx(310.0 * 14 / 31, rel=1e-12) and feb[3] == pytest.approx(140.0, rel=1e-12)
    assert jan[3] + feb[3] == pytest.approx(310.0, rel=1e-12)
    assert (jan[4], jan[5], feb[5]) == ("therms", "Counted in part", "Counted in part")  # each month holds only part
    assert rows[(name, "2025-03")][5] == "No document" and rows[(name, "2025-03")][3] is None
    categories = [r[0].value for r in sheet.iter_rows(min_row=3)]
    assert (categories.count("Stationary combustion"), categories.count("Not on a line")) == (12, 12)  # 12 months each
    # the second line, named as its key because it is not a calculation line of this run
    assert rows[("s1:stationary:natural-gas:fac-annex", "2025-03")][3] == pytest.approx(100.0, rel=1e-12)
    assert rows[("s1:stationary:natural-gas:fac-annex", "2025-03")][5] == "Counted"
    assert rows[("s1:stationary:natural-gas:fac-annex", "2025-04")][5] == "Not reviewed"
    assert rows[("s1:stationary:natural-gas:fac-annex", "2025-04")][3] is None


def test_the_monthly_sheet_writes_a_quantity_exactly_as_given_with_no_rounding() -> None:
    odd = 1234.56789012345678
    sheet = _build(monthly={LINE: [{"month": "2025-06", "status": "counted", "quantity": odd, "unit": "therms",
                                    "document_ids": ["doc-1", "doc-2"], "flags": ["unconverted"],
                                    "waiting_on": ["Unit"]}]})["Monthly"]
    row = [c.value for c in sheet[3]]
    assert row[3] == odd and row[6] == 2
    assert row[7] == "part is in another unit and could not be added; waiting for: Unit"


def test_without_monthly_there_is_no_monthly_sheet_and_the_fingerprint_is_the_same() -> None:
    recalculation, register = _recalculation(), _register()
    args = {"engagement": {"name": "x"}, "recalculation": recalculation, "register": register, "items": [],
            "exported_by": "a@example.test"}
    plain, fingerprint = build_workbook_with_fingerprint(**args)
    none_bytes, none_fingerprint = build_workbook_with_fingerprint(**args, monthly=None)
    assert none_fingerprint == fingerprint
    assert "Monthly" not in load_workbook(io.BytesIO(none_bytes)).sheetnames
    _, with_monthly = build_workbook_with_fingerprint(**args, monthly=_schedule())
    assert with_monthly != fingerprint


def test_a_long_line_name_goes_into_the_monthly_sheet_whole() -> None:
    label = "Harbor " + "x" * 80
    recalculation = _recalculation()
    recalculation["calculation_lines"][0]["label"] = label
    sheet = _build(recalculation, monthly={LINE: _schedule()[LINE][:1]})["Monthly"]
    assert sheet["B3"].value == f"Natural gas, {label}"



def test_a_line_that_feeds_no_total_shows_why_and_no_quantity() -> None:
    recalculation = _recalculation()
    recalculation["calculation_lines"] = [
        {"key": "locked-line", "category": "purchased_energy", "level2": "Electricity",
         "label": "Electricity, Harbor plant", "locked": True, "status": "locked"},
        {"key": "net-line", "category": "stationary", "level2": "Natural gas", "label": "Annex",
         "status": "negative_activity_total"}]
    counted = {"month": "2025-01", "status": "counted", "quantity": 20.0, "unit": "therms", "document_ids": ["d"]}
    entries = [counted, *reconciliation_entries(
        {"unit": "therms", "line_total": 20.0, "outside_period": 0.0, "undated": 0.0})]
    sheet = _build(recalculation, monthly={"locked-line": entries, "net-line": entries})["Monthly"]
    rows = [[c.value for c in r] for r in sheet.iter_rows(min_row=3)]
    assert [(r[1], r[2], r[3], r[4], r[5]) for r in rows] == [
        ("Electricity, Harbor plant", "2025-01", None, None, "Not counted: category locked"),  # name said once
        ("Natural gas, Annex", "2025-01", None, None, "Not counted: accepted records add up to 0 or less")]


def test_reconciliation_rows_follow_the_months_of_a_counting_line() -> None:
    entries = [{"month": "2025-01", "status": "counted_in_part", "quantity": 160.0, "unit": "therms",
                "document_ids": ["d"]}, *reconciliation_entries(
                    {"unit": "therms", "line_total": 750.0, "outside_period": 230.0, "undated": 40.0})]
    sheet = _build(monthly={LINE: entries})["Monthly"]
    rows = [[c.value for c in r] for r in sheet.iter_rows(min_row=3)]
    assert [(r[2], r[3], r[4]) for r in rows] == [
        ("2025-01", 160.0, "therms"), ("Outside the reporting period (not counted)", 230.0, "therms"),
        ("No dates on the bill", 40.0, "therms"), ("Line total (activity, before ownership share)", 750.0, "therms")]
    assert rows[1][5] is None and "equal it" in sheet["A1"].value


# --- R-4: the emission factor source of each scope, and lines the source has no factor for -------------------------
H24 = {"id": "epa_ghg_hub_2024", "label": "EPA GHG Emission Factors Hub 2024",
       "edition": "Hub 2024 (last modified June 5, 2024)"}
H25 = {"id": "epa_ghg_hub_2025", "label": "EPA GHG Emission Factors Hub 2025",
       "edition": "Hub 2025 (last modified January 15, 2025)"}
BLOCKED_MESSAGE = "40 CFR Part 98 Subpart C (Tables C-1 and C-2) has no electricity (eGRID subregion) factors"


def _summary(sheet: Any) -> dict[str, Any]:
    return {r[0].value: r[1].value for r in sheet.iter_rows(min_row=2, max_col=2)}


def test_the_summary_prints_each_scopes_source_from_ef_sources_used() -> None:
    recalculation = _recalculation()
    recalculation["ef_sources_used"] = {"scopes": {"scope1": [H25], "scope2_location": [H24],
                                                   "scope2_market": [H24]}, "categories": {}}
    summary = _summary(_build(recalculation)["Summary"])
    assert "Emission factors" not in summary
    assert summary["Emission factors, Scope 1"] == f"{H25['label']} ({H25['edition']})"
    assert summary["Emission factors, Scope 2 location-based"] == f"{H24['label']} ({H24['edition']})"
    assert summary["Emission factors, Scope 2 market-based"] == f"{H24['label']} ({H24['edition']})"
    assert "Scope 2 not calculated" not in summary


def test_a_blocked_scope_says_not_calculated_and_why() -> None:
    recalculation = _recalculation()
    recalculation["ef_sources_used"] = {"scopes": {"scope1": [H25], "scope2_location": [], "scope2_market": []},
                                        "categories": {}}
    recalculation["needs_input"] = [{"kind": "scope2_ef_source", "key": "scope2_ef_source:purchased_electricity",
                                     "message": BLOCKED_MESSAGE + ", so it is not calculated."}]
    summary = _summary(_build(recalculation)["Summary"])
    assert summary["Emission factors, Scope 2 location-based"] == "Not calculated"
    assert summary["Emission factors, Scope 2 market-based"] == "Not calculated"
    assert summary["Emission factors, Scope 1"].startswith(H25["label"])
    assert summary["Scope 2 not calculated"].startswith(BLOCKED_MESSAGE)


def test_a_response_with_no_sources_used_does_not_claim_hub_2025() -> None:
    recalculation = _recalculation()
    summary = _summary(_build(recalculation)["Summary"])
    assert summary["Emission factors"] == "Not available"


def test_a_line_the_scope_2_source_has_no_factor_for_is_not_counted_in_monthly_and_sources() -> None:
    recalculation = _recalculation()
    recalculation["calculation_lines"] = [
        {"key": "s2:purchased_energy:electricity:fac-a", "category": "purchased_energy", "level2": "Electricity",
         "label": "Electricity, Harbor plant", "status": "no_factor_in_source", "reason": "no_factor_in_source",
         "results": None, "flags": ["no_factor_in_source"],
         "step1": {"rows": [{**_row("doc-1", "harbor-bill-a.pdf", 1200.0), "unit": "MWh"}]}},
        {"key": "net-line", "category": "stationary", "level2": "Natural gas", "label": "Annex",
         "status": "negative_activity_total", "results": None,
         "step1": {"rows": [_row("doc-2", "=harbor-bill-b.pdf", -5.0)]}}]
    counted = {"month": "2025-01", "status": "counted", "quantity": 1200.0, "unit": "MWh", "document_ids": ["doc-1"]}
    book = _build(recalculation, monthly={"s2:purchased_energy:electricity:fac-a": [counted], "net-line": [counted]})
    monthly = [[c.value for c in r] for r in book["Monthly"].iter_rows(min_row=3)]
    assert [r[5] for r in monthly] == [
        "Not counted: the emission factor source chosen for Scope 2 has no factor for it",
        "Not counted: accepted records add up to 0 or less"]
    assert all(r[3] is None for r in monthly)  # no quantity shown as counted
    sources = [[c.value for c in r] for r in book["Sources"].iter_rows(min_row=3)]
    by_line = {r[1]: r[7] for r in sources if r[1] and r[2]}
    assert by_line["Electricity, Electricity, Harbor plant"] == (
        "not counted: the emission factor source chosen for Scope 2 has no factor for it")
    assert by_line["Natural gas, Annex"] == "not counted: the accepted records add up to 0 or less"
