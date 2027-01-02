"""The sites the company lists as out of scope are kept with the accepted facility list, through the API (Postgres
RLS): written by the Accept only, replaced by the next one, given back by its undo. The documents are fakes."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.api import methodology_review as api
from backend.app.services import facility_tables
from backend.app.services.methodology_gwp import SUPPORTED_HORIZON
from backend.tests.db import test_signoff_line_db as signed_lines
from backend.tests.db.test_client_portal import engagement_with_contacts, invited_client, req
from backend.tests.db.test_document_record_db import store as bills  # noqa: F401
from backend.tests.db.test_engagements import BASE, _admin, call, create, pytestmark, seeded  # noqa: F401
from backend.tests.db.test_facility_list_db import chosen_of, listed, listing, send
from backend.tests.db.test_facility_shares_db import approach
from backend.tests.db.test_methodology_review import review
from backend.tests.db.test_methodology_box_undo_db import accept_boundary_box, undo
from backend.tests.services.test_excluded_sites import drawn, gas, same_figures, steam

RENO = facility_tables.row_of("Reno Depot", {"document_id": "d1", "file_name": "Facility list.xlsx", "quote": "Reno Depot"},
                              excluded=True, reason="sold 2024")
SPARKS = facility_tables.row_of("Sparks Yard", {"document_id": "d1", "file_name": "Facility list.xlsx", "quote": "Sparks Yard"},
                                excluded=True, reason="closed")


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The company's workbook rows; change the list to stand for another document."""

    found = [RENO]
    doc = SimpleNamespace(document_id="d1", document={"file_name": "Facility list.pdf"},
                          canonical_type_id="CT-GHG-FACSRCLIST", slots=[],
                          records=[listed("Kent Cannery"), listed("Kent Plant")])

    async def loaded(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(api, "_loaded", loaded)
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: list(found))
    return found


def settings_of(eid: str) -> dict[str, Any]:
    return call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]


def left_out(eid: str) -> list[str]:
    return [s["name"] for s in (settings_of(eid).get("facilityList") or {}).get("excluded") or []]


def accept_list(eid: str) -> None:
    done = send(eid, *chosen_of(eid))
    assert done.status_code == 200, done.text


def fresh() -> str:
    eid = create(settings={})["id"]
    approach(eid, "Operational Control")
    return eid


def test_the_accept_keeps_them_and_a_newer_document_replaces_them(rows: list[Any]) -> None:
    eid = fresh()
    assert left_out(eid) == []  # nothing before the Accept
    accept_list(eid)
    assert left_out(eid) == ["Reno Depot"]
    rows[:] = [SPARKS]
    assert listing(eid)["state"] == "pending" and left_out(eid) == ["Reno Depot"]  # until it is accepted
    accept_list(eid)
    assert left_out(eid) == ["Sparks Yard"]
    rows[:] = []
    accept_list(eid)
    assert "excluded" not in settings_of(eid)["facilityList"]


def test_a_list_accepted_without_them_gains_them_by_accepting_again(rows: list[Any]) -> None:
    eid = fresh()
    accept_list(eid)
    asyncio.run(_admin("UPDATE engagements SET settings = settings #- '{facilityList,excluded}' "
                       f"WHERE id = '{eid}'::uuid"))  # as one accepted before this
    assert left_out(eid) == [] and listing(eid)["state"] == "accepted"
    assert review(eid).json()["facility_shares"]["state"] == "pending"  # so the screen shows its Accept again
    accept_boundary_box(eid)  # what the box's Accept sends for a list already accepted
    assert left_out(eid) == ["Reno Depot"]
    assert review(eid).json()["facility_shares"]["state"] == "accepted"


def test_the_lists_own_accept_brings_them_to_a_list_accepted_before(rows: list[Any]) -> None:
    eid = fresh()
    accept_list(eid)
    asyncio.run(_admin("UPDATE engagements SET settings = settings #- '{facilityList,excluded}' "
                       f"WHERE id = '{eid}'::uuid"))
    body = {"signature": listing(eid)["signature"], "facilities": settings_of(eid)["facilities"]}
    done = call("POST", f"{BASE}/{eid}/methodology-review/facility-shares/accept", "a_member", body)
    assert done.status_code == 200 and done.json()["state"] == "accepted", done.text
    assert left_out(eid) == ["Reno Depot"]
    assert review(eid).json()["facility_shares"]["state"] == "accepted"


def test_undo_of_the_boxs_accept_takes_them_back(rows: list[Any]) -> None:
    eid = fresh()
    accept_boundary_box(eid)
    assert left_out(eid) == ["Reno Depot"]
    assert undo(eid, "boundary").status_code == 200
    assert left_out(eid) == [] and listing(eid)["state"] == "pending"


def facility_list_body(eid: str) -> Any:
    signature, chosen = chosen_of(eid)
    return {"signature": signature, "facilities": chosen}


def test_no_settings_save_writes_them(rows: list[Any]) -> None:
    forged = {"signature": "s", "removed": [], "excluded": [{"name": "Kent Cannery"}]}
    eid = create(settings={"facilityList": forged})["id"]
    assert "facilityList" not in settings_of(eid)
    approach(eid, "Operational Control")
    accept_list(eid)
    stored = settings_of(eid)["facilityList"]
    current = call("GET", f"{BASE}/{eid}", "a_member").json()
    for token in ("a_member", "a_admin"):
        call("PATCH", f"{BASE}/{eid}", token, {"settings": {**current["settings"], "facilityList": forged},
                                              "facilities_rev": current["facilities_rev"]})
        assert settings_of(eid)["facilityList"] == stored
    other = call("PATCH", f"{BASE}/{eid}", "b_member", {"settings": {"facilityList": forged}})
    assert other.status_code == 404
    assert call("POST", f"{BASE}/{eid}/methodology-review/facility-shares/accept", "b_member",
                facility_list_body(eid)).status_code == 404
    assert settings_of(eid)["facilityList"] == stored


def test_a_client_writes_nothing(rows: list[Any]) -> None:
    eid, ids = engagement_with_contacts()
    from backend.tests.db.test_client_portal import DANA

    token = invited_client(eid, ids[DANA["email"]])
    before = settings_of(eid).get("facilityList")
    assert req("PATCH", f"{BASE}/{eid}", token,
               body={"settings": {"facilityList": {"excluded": [{"name": "Kent Cannery"}]}}}).status_code in (403, 404)
    assert req("POST", f"{BASE}/{eid}/methodology-review/facility-shares/accept", token,
               body={}).status_code in (403, 404)
    assert settings_of(eid).get("facilityList") == before


KENT = {"facilityId": "F1", "name": "Kent Cannery", "address": "12 Dock Rd, Albany, NY 12207", "gridRegion": "NYUP"}
TYPED_RENO = {"facilityId": "F2", "name": "Reno Depot", "address": "9 Port Way, Albany, NY 12207", "gridRegion": "NYUP"}
RENO_IN_FULL = facility_tables.row_of(
    "Reno Depot", {"document_id": "d1", "file_name": "Facility list.xlsx", "quote": "Reno Depot"}, excluded=True,
    reason="sold 2024", address=TYPED_RENO["address"], accounts=["AC-900100"], meters=["M-778899"])


def test_excluded_listed_and_excluded_again_keeps_the_first_id(rows: list[Any], monkeypatch: pytest.MonkeyPatch) -> None:
    doc = SimpleNamespace(document_id="d1", document={"file_name": "Facility list.pdf"},
                          canonical_type_id="CT-GHG-FACSRCLIST", slots=[],
                          records=[listed("Kent Cannery"), listed("Reno Depot")])

    async def loaded(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(api, "_loaded", loaded)
    eid = create(settings={"facilities": [KENT, TYPED_RENO]})["id"]
    approach(eid, "Operational Control")

    def accept(found: list[Any]) -> tuple[list[str], list[str | None]]:
        rows[:] = found
        if listing(eid)["state"] == "pending":
            accept_list(eid)
        else:
            accept_boundary_box(eid)
        settings = settings_of(eid)
        return ([f["facilityId"] for f in settings["facilities"]],
                [s.get("facilityId") for s in (settings.get("facilityList") or {}).get("excluded") or []])

    assert accept([]) == (["F1", "F2"], [])
    assert accept([RENO_IN_FULL]) == (["F1"], ["F2"])
    assert accept([]) == (["F1", "F2"], [])
    assert accept([RENO_IN_FULL]) == (["F1"], ["F2"])
    asyncio.run(_admin("UPDATE engagements SET settings = settings #- '{facilityList,excluded}' "
                       f"WHERE id = '{eid}'::uuid"))  # as accepted before the sites left out were kept
    assert accept([RENO_IN_FULL]) == (["F1"], ["F2"])


@pytest.mark.parametrize("seed", range(6))
def test_what_the_accept_route_stores_shows_the_figures_of_the_counted_bills_alone(rows: list[Any], seed: int) -> None:
    eid = create(settings={"facilities": [KENT]})["id"]
    approach(eid, "Operational Control")
    rows[:] = [RENO_IN_FULL]
    accept_list(eid)
    kept, left, held = drawn(seed)
    stored = settings_of(eid)["facilityList"]
    assert [s["name"] for s in stored["excluded"]] == ["Reno Depot"]
    same_figures(kept, left, held={**held, "settings": {**held["settings"], "facilityList": stored}})


# --- a total typed for a line, then the list that leaves one of its sites out --------------------------------------------
SIGNED = (("calc_line", "s1:stationary:natural-gas:company"), ("page", "verification"), ("verification_block", "scope1"))
GAS = SIGNED[0][1]
NOT_APPLIED = ("Not applied: this line holds facilities with different shares. Correct the record in Supporting "
               "documents.")


def gas_line(eid: str) -> dict[str, Any]:
    """The line as the page's loading summary has it, with its working as the page then reads it."""

    run = signed_lines.ok("GET", f"{BASE}/{eid}/recalculation")
    line = next(line for line in run["calculation_lines"] if line["key"] == GAS)
    return {**line, "trace": signed_lines.ok("GET", f"{BASE}/{eid}/recalculation/lines/{GAS}/trace")["trace"]}


def sign_all(eid: str) -> None:
    for kind, key in SIGNED:
        done = signed_lines.post(eid, kind, key)
        assert done.status_code == 201, (kind, key, done.text)
    assert changed(eid) == set()


def changed(eid: str) -> set[tuple[str, str]]:
    found = signed_lines.states(eid)
    return {target for target in SIGNED if found[target]["stale"]}


def type_total(eid: str, value: float) -> Any:
    return call("POST", f"{BASE}/{eid}/calculation-lines/{GAS}/inputs/activity.total/recomputed", "a_member",
                {"action": "edit", "value": value, "unit": "MMBtu", "reason": "From the supplier's letter"})


def two_sites_gas(store: Any) -> str:
    """Kent's 300 MMBtu and Reno's 210, uploaded and accepted, on the company's gas line."""

    settings = {"facilities": [KENT, {"facilityId": "F2", "name": "Reno Depot", "gridRegion": "NYUP"}]}
    eid = create(settings=settings, reporting_period_start="2025-01-01", reporting_period_end="2025-12-31")["id"]
    approach(eid, "Operational Control")
    signed_lines.method(eid, "gwp", {"set": "AR5", "horizon": SUPPORTED_HORIZON})
    for document, quantity, site in (("D1", 300, "Kent Cannery"), ("D2", 210, "Reno Depot")):
        record = signed_lines.gas(quantity, site)
        signed_lines.add(store, eid, document, "CT-S1-FUELQTY",
                         {**record, "activity_quantity": (quantity, "MMBtu"), "activity_unit": ("MMBtu", None)})
        signed_lines.accept(eid, document)
    return eid


def add_reviewed(store: Any, eid: str, document: str, kind: str, record: dict[str, Any]) -> None:
    """A bill with every value accepted (for the types whose document has no Accept of its own)."""

    signed_lines.add(store, eid, document, kind, record)
    org = store.documents[-1]["org_id"]
    for n, item in enumerate(store.results[document][0]["items"]):
        decision = {"review_decision_id": f"{document}-{n}", "document_id": document, "org_id": org, "decision": "accepted",
                    **{k: item[k] for k in ("candidate_id", "evidence_id", "field_name")},
                    "candidate_snapshot": {k: v for k, v in item.items() if k != "record_index"},
                    "reviewed_value": item["normalized_value"], "reviewed_unit": item["unit"],
                    "reviewer_email": "reviewer@acme.test", "created_at": "2026-01-01T00:00:00+00:00"}
        asyncio.run(_admin(
            "INSERT INTO s1_review_decisions (org_id, review_decision_id, candidate_id, evidence_id, document_id, "
            "field_name, record) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7::jsonb)", org, f"{document}-{n}",
            item["candidate_id"], item["evidence_id"], document, item["field_name"], json.dumps(decision)))


@pytest.mark.parametrize("fuel", ["gas", "steam"])
def test_the_line_of_a_left_out_site_is_signed_for_steam_as_for_gas(rows: list[Any], bills: Any, fuel: str) -> None:  # noqa: F811
    """The line stays listed at 0 t: it is among the lines to accept, so it can be, and its bill is still under it."""

    settings = {"facilities": [KENT, {"facilityId": "F2", "name": "Reno Depot", "gridRegion": "NYUP"}]}
    eid = create(settings=settings, reporting_period_start="2025-01-01", reporting_period_end="2025-12-31")["id"]
    approach(eid, "Operational Control")
    signed_lines.method(eid, "gwp", {"set": "AR5", "horizon": SUPPORTED_HORIZON})
    kind, record = {"gas": gas, "steam": steam}[fuel](50, "Reno Depot")
    add_reviewed(bills, eid, "D1", kind, record)
    key = {"gas": GAS, "steam": "s2:purchased_energy:steam:f2"}[fuel]
    signatures = (("calc_line", key), ("evidence_line", key))

    def shown() -> tuple[float, str | None]:
        run = signed_lines.ok("GET", f"{BASE}/{eid}/recalculation")
        assert [line["key"] for line in run["calculation_lines"]] == [key]
        tree = signed_lines.ok("GET", f"{BASE}/{eid}/evidence-tree")["blocks"]["supporting"]
        under = [(line["line"]["key"], d["document_id"]) for scope in tree["scopes"] for c in scope["categories"]
                 for level2 in c["level2s"] for line in level2["lines"] for d in line["documents"]]
        assert under == [(key, "D1")] and not [d for s in tree["scopes"] for c in s["categories"]
                                               for d in c["general"]["documents"]]
        assert call("GET", f"{BASE}/{eid}/calculation-lines/{key}/schedule", "a_member").status_code == 200
        return run["calculation_lines"][0]["results"]["total_co2e_t"]

    def stale() -> list[bool]:
        found = signed_lines.states(eid)
        return [found[target]["stale"] for target in signatures]

    assert shown() > 0
    for target in signatures:
        assert signed_lines.post(eid, *target).status_code == 201
    accept_boundary_box(eid)  # the list that leaves Reno out
    assert left_out(eid) == ["Reno Depot"] and shown() == 0
    assert stale() == [True, False]  # its figure changed, its bill did not
    assert signed_lines.post(eid, "calc_line", key).status_code == 201
    assert stale() == [False, False]
    assert undo(eid, "boundary").status_code == 200
    assert shown() > 0 and stale() == [True, False]
    assert signed_lines.post(eid, "calc_line", key).status_code == 201 and stale() == [False, False]


PER_MMBTU = (53.06 + 0.001 * 28 + 0.0001 * 265) / 1000  # t CO2e of natural gas (EPA Hub 2025 Table 1, AR5)


def test_a_typed_total_stops_counting_with_the_accept_and_every_signature_asks_again(rows: list[Any], bills: Any) -> None:  # noqa: F811
    eid = two_sites_gas(bills)
    assert gas_line(eid)["results"]["total_co2e_t"] == pytest.approx(510 * PER_MMBTU)
    assert type_total(eid, 520).status_code == 200
    assert gas_line(eid)["results"]["total_co2e_t"] == pytest.approx(520 * PER_MMBTU)
    sign_all(eid)

    accept_boundary_box(eid)  # the list that leaves Reno out
    assert left_out(eid) == ["Reno Depot"]
    line = gas_line(eid)
    assert line["results"]["total_co2e_t"] == pytest.approx(300 * PER_MMBTU)
    assert line["decisions"]["applied"] == [] and [d["message"] for d in line["decisions"]["not_applied"]] == [NOT_APPLIED]
    assert line["step1"]["total"]["quantity"] == line["trace"]["inputs"]["activity.total"]["recomputed"]["value"] == 510
    assert changed(eid) == set(SIGNED)
    sign_all(eid)  # of the counted bill's figure

    refused = type_total(eid, 450)  # typed with Reno left out: refused with the same sentence, and nothing moves
    assert refused.status_code == 409 and refused.json()["detail"] == NOT_APPLIED
    assert gas_line(eid)["results"]["total_co2e_t"] == pytest.approx(300 * PER_MMBTU) and changed(eid) == set()

    assert undo(eid, "boundary").status_code == 200
    assert left_out(eid) == []
    line = gas_line(eid)  # it replaced the 510 the line adds up to again
    assert line["results"]["total_co2e_t"] == pytest.approx(520 * PER_MMBTU)
    assert [d["id"] for d in line["decisions"]["applied"]] == ["activity.total"] and line["decisions"]["not_applied"] == []
    assert changed(eid) == set(SIGNED)
