"""Flag 65: an accepted source that cannot be read opens nothing. Every total is what it was at 080531fa, before the
new message, and the reason is said instead of "Awaiting Accept". Fictional data only."""

from __future__ import annotations

import io
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.services import ef_source, methodology_gate
from backend.app.services.methodology_gwp import choice_from_records
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.services.calc_trace.recalc_scenarios import _diesel_purchase, _elec_record, _gas_record
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own, _refrigerant
from backend.tests.services.test_methodology_gate import _gwp_row
from backend.tests.services.test_recalculation_lines import _engagement, _service

NAMES = {"no such source": "Our own factors", "no such edition": "eGRID2022",
         "year unclear": "EPA Hub", "two years": "EPA Hub 2024 and Hub 2025",
         "which: only EPA": "EPA", "which: factors": "EPA Emission Factors",
         "which: either": "EPA Hub 2025 or eGRID2023", "which: denied": "eGRID2023; not EPA Hub 2025",
         "which: two sources": "Hub 2025 and 40 CFR 98"}


def _documents(store: FakeStore, kind: str) -> None:
    if kind.startswith("refrigerant"):
        store.add_document("LOG", "CT-S1-REFRSVC", [_refrigerant("R-410A", "2025-04-01", added=10)])
    if kind == "refrigerant and gas":
        store.add_document("GAS", "CT-S1-FUELQTY", [_gas_record(500, "2025-01-01", "2025-01-31")])
    if kind == "electricity":
        store.add_document("ELEC", "CT-S2-ELEC", [_elec_record(800, start="2025-01-01", end="2025-12-31")])
    if kind == "mobile":
        store.add_document("FLEET", "CT-S1-MOBFUEL", [_diesel_purchase(600)])


def _result(kind: str, words: str) -> dict[str, Any]:
    rows = {f"{ef_source.ROW_PREFIX[s]}:x": {"decision": {"status": "accepted", "value": {"database": words}}}
            for s in ef_source.SCOPES}
    engagement = _engagement(recalculation={})
    engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row()})
    engagement["methodology_ef_sources"] = ef_source.choice_from_records(rows)
    store = FakeStore()
    _documents(store, kind)
    return _service(store).recalculate(engagement, _own, with_traces=True)


def totals(result: dict[str, Any]) -> dict[str, Any]:
    scopes = {k: (v or {}).get("total_co2e") for k, v in result["scope_totals"].items()}
    nodes = {k: v["co2e_t"] for k, v in result["rollup"]["nodes"].items() if v.get("co2e_t") is not None}
    return {"scopes": {k: round(v, 3) for k, v in scopes.items() if v is not None},
            "nodes": {k: round(v, 3) for k, v in sorted(nodes.items())}}


# Run on 080531fa with this file's ``_result``: no scope and no rollup node had a total, for any of these.
AT_080531FA: dict[str, Any] = {"scopes": {}, "nodes": {}}


@pytest.mark.parametrize("kind", ["refrigerant", "refrigerant and gas", "electricity", "mobile"])
@pytest.mark.parametrize("name", list(NAMES))
def test_no_total_opens_and_the_reason_is_said(kind: str, name: str) -> None:
    result = _result(kind, NAMES[name])
    assert totals(result) == AT_080531FA
    gate = result["methodology_gate"]
    assert gate["awaiting"] == ["ef_source_s1", "ef_source_s2"]
    said = gate["unread"]["ef_source_s1"]
    assert "Awaiting Accept" not in said and said in gate["messages"]
    for category in gate["categories"].values():
        if category["awaiting"]:
            assert "Awaiting Accept" not in category["message"]
    for line in result["calculation_lines"]:
        assert "Awaiting Accept" not in (line.get("recomputed_awaiting") or {}).get("message", "")
    book = load_workbook(io.BytesIO(build_workbook(engagement={"name": "E", "settings": {}}, recalculation=result,
                                                   register={}, items=[], exported_by="x")))
    cells = " ".join(str(c.value) for sheet in book for row in sheet.iter_rows() for c in row if c.value)
    assert "Awaiting Accept" not in cells


@pytest.mark.parametrize("kind", ["refrigerant", "refrigerant and gas", "electricity", "mobile"])
def test_the_same_documents_do_give_totals_with_a_source_that_is_read(kind: str) -> None:
    assert totals(_result(kind, "EPA Hub 2025"))["scopes"]


def test_an_accepted_row_with_no_source_read_never_opens_the_gate() -> None:
    choice = {s: {"origin": "methodology", "accepted_source_ids": [], "tables": {}} for s in ef_source.SCOPES}
    gwp = choice_from_records({"gwp": _gwp_row()})
    assert methodology_gate.gate_of(gwp, choice).missing == {methodology_gate.EF_S1, methodology_gate.EF_S2}
