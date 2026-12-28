"""PRO-97 with PRO-124: an accepted document total on a Company-wide line counts at its bill's facility's share."""

from __future__ import annotations

import pytest

from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.services import consolidation_basis as cb
from backend.app.services import line_plan
from backend.tests.db.test_document_record_db import (
    DOC, KENT, accept, make_engagement, meter, rows_of, seeded, store, total_co2,  # noqa: F401
)
from backend.tests.db.test_engagements import BASE, ORG_A, call, pytestmark  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _engagement, _service
from backend.tests.services.test_line_plan import _entry, _plan

COMPANY = "s1:stationary:natural-gas:company"


def _counted(store: FakeStore, engagement_id: str) -> dict:  # noqa: F811
    settings = {**call("GET", f"{BASE}/{engagement_id}", "a_member").json()["settings"],
                "facilities": [{**KENT, "sharePct": 40, "jointVenturePct": 40,
                                "controlShare": {"approach": "Financial Control", "pct": 40}}],
                line_plan.SETTINGS_KEY: _plan(stationary__natural_gas=[_entry()])}
    engagement = {**_engagement(), "id": engagement_id, "settings": settings,
                  cb.ATTACHED: {"approach": "Financial Control", "entities": [], "mapping": {}, "control_shares": {"F1": 40.0},
                                "facility_shares": cb.facility_shares(settings),
                                "facility_jv": cb.joint_ventures(settings)}}
    moves = {DOC: {"placements": [{"from": "supporting:unassigned", "to": COMPANY}]}}
    with scoped(S1Scope.tenant(ORG_A)):
        return _service(store).recalculate(engagement, lambda record: True, moves)


@pytest.mark.parametrize("nameless", [False, True], ids=["both_rows_name_it", "second_row_names_none"])
def test_an_accepted_total_counts_at_its_facilitys_share(store: FakeStore, nameless: bool) -> None:  # noqa: F811
    engagement_id = make_engagement()
    second = meter(50, "GM-2")
    if nameless:
        del second["facility_name"]
    rows_of(store, engagement_id, [meter(100, "GM-1"), second])
    accept(engagement_id)
    quantity = 100 if nameless else 150  # a record on no facility is never added to one that is (PRO-124)
    result = _counted(store, engagement_id)
    line = next(ln for ln in result["calculation_lines"] if ln["key"] == COMPANY)
    assert [r["counted_quantity"] for r in line["step1"]["rows"]] == [quantity]  # the one accepted record
    assert line["consolidated_share_pct"] == 40
    assert line["results"]["mass_t"]["CO2"] == total_co2(quantity)
    assert result["categories"]["stationary_combustion"]["total_mass_t"]["CO2"] == total_co2(quantity * 0.4)
