"""PRO-122: contractual instruments show no Level 3 on the page. The line underneath is unchanged: same key, and a
document on it moves no total."""

from __future__ import annotations

from types import SimpleNamespace

from backend.app.api.evidence_actions import _place_label
from backend.app.services import calculation_lines as cl
from backend.app.services.request_file_service import folders_of
from backend.tests.services.test_calculation_lines import _engagement, _gas, _line, _tree
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_recalculation_lines import _service

PPA = "s2:contractual:ppas:company"


def _settings() -> dict:
    lines = cl.normalize_evidence_lines(
        [_line(category="contractual", level2_label="PPAs", anchor_kind="company", anchor_id=None, label="Company-wide")])
    return {"evidenceLines": lines}


def test_the_company_wide_line_keeps_its_key_and_moves_no_total() -> None:
    store = FakeStore()
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas()])
    store.add_document("PPA", "CT-S1-PROCACT", [{"production_quantity": (9, "t")}])  # nothing calculates it
    move = {"PPA": {"placements": [{"from": cl.SUPPORTING_UNASSIGNED, "to": PPA}]}}

    tree = _tree(store, move, **_settings())
    [contractual] = [c for s in tree["blocks"]["supporting"]["scopes"] for c in s["categories"]
                     if c["category"] == "contractual"]
    [level2] = contractual["level2s"]
    assert [(n["line"]["key"], [d["document_id"] for d in n["documents"]]) for n in level2["lines"]] == [(PPA, ["PPA"])]

    without = _service(store).recalculate(_engagement(), _own, None)
    placed = _service(store).recalculate(_engagement(**_settings()), _own, move)
    assert placed["comparisons"] == without["comparisons"]
    assert placed["calculation_lines"] == without["calculation_lines"] and without["calculation_lines"]


def test_the_folder_path_and_place_label_of_a_company_wide_line_end_at_the_instrument_type() -> None:
    company, on_site = [cl.make_line("contractual", "ppas", "PPAs", kind, anchor, label, created_by_user=True)
                        for kind, anchor, label in (("company", cl.COMPANY_ANCHOR, "Company-wide"),
                                                    ("facility", "fac-kc01", "Kent solar"))]
    loaded = SimpleNamespace(lines=[company, on_site], facilities=[])
    paths = {f.key: list(f.path) for f in folders_of(loaded, None)}  # type: ignore[arg-type]
    assert company.key == PPA
    assert paths[PPA] == ["Scope 2", "Contractual instruments", "PPAs"]
    assert paths[on_site.key] == ["Scope 2", "Contractual instruments", "PPAs", "Kent solar"]  # keeps its Level 3
    assert _place_label(loaded, PPA) == "PPAs"  # type: ignore[arg-type]
    assert _place_label(loaded, on_site.key) == "PPAs · Kent solar"  # type: ignore[arg-type]
