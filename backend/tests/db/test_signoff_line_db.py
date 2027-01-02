# ruff: noqa: F811
"""A calculation line's sign-off goes stale only when something that line uses changes (``line_signoff_basis``), and
every line's does when a change cannot be tied to particular lines. Real app, engine, Postgres and RLS; fictional data
only."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services import signoff_service
from backend.app.services.engagement_recalculation_service import DATA_POINT_CATALOGUE
from backend.app.services.methodology_gwp import SUPPORTED_HORIZON
from backend.tests.added_values_support import extraction_result, item
from backend.tests.db.test_document_record_db import record_of, seeded, store, url  # noqa: F401
from backend.tests.db.test_engagement_signoffs import post, second_member, states  # noqa: F401
from backend.tests.db.test_engagements import BASE, ORG_A, _admin, _call, call, pytestmark  # noqa: F401
from backend.tests.services.test_calculation_lines import _elec, _gas

KENT = {"facilityId": "F1", "name": "Kent Cannery", "gridRegion": "NWPP"}
TACOMA = {"facilityId": "F2", "name": "Tacoma Works", "gridRegion": "NWPP"}
A = "s1:stationary:natural-gas:company"  # the company's gas line: Kent's bills
B = "s1:stationary:natural-gas:f2"  # a line the reviewer added for Tacoma's gas
C = "s2:purchased_energy:electricity:company"  # electricity: Kent's bill
TACOMA_LINE = {"category": "stationary", "level2_label": "Natural gas", "anchor_kind": "facility", "anchor_id": "F2",
               "label": "Gas at Tacoma"}
ALL = (A, B, C)


def add(store: Any, engagement: str, document: str, kind: str, values: dict[str, tuple]) -> None:
    """One bill as the pipeline gives it, nothing on it accepted yet. ``values``: field -> (value, unit)."""

    evidence = f"EV-{document}"
    items = [item(name, value, unit, document_id=document, evidence_id=evidence)
             for name, (value, unit) in values.items()]
    store.documents.append({"document_id": document, "engagement_id": engagement, "org_id": str(ORG_A),
                            "evidence_id": evidence, "file_name": f"{document}.pdf", "mime_type": "application/pdf",
                            "processing_status": "completed"})
    store.results[document] = [extraction_result(items, str(ORG_A), canonical_type_id=kind, document_id=document,
                                                 evidence_id=evidence)]
    store.reviews[document] = []
    record = json.dumps({"org_id": str(ORG_A), "document_id": document, "engagement_id": engagement})
    asyncio.run(_admin("INSERT INTO s1_documents (org_id, document_id, engagement_id, record) "
                       "VALUES ($1, $2, $3, $4::jsonb) ON CONFLICT DO NOTHING", ORG_A, document, engagement, record))


def gas(quantity: int, plant: str, month: str = "01") -> dict:
    return _gas(quantity, f"2025-{month}-01", f"2025-{month}-28", plant)


def method(engagement: str, key: str, value: Any) -> None:
    payload = {"field_id": key, "suggestion": None, "decision": {"status": "accepted", "value": value}, "history": []}
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "VALUES ($1, $2::uuid, 'methodology', $3, $4::jsonb) "
        "ON CONFLICT (engagement_id, kind, item_key) DO UPDATE SET payload = EXCLUDED.payload, updated_at = now()",
        ORG_A, engagement, key, json.dumps(payload)))


def lines_of(engagement: str) -> dict[str, float | None]:
    answer = call("GET", f"{BASE}/{engagement}/recalculation", "a_member")
    assert answer.status_code == 200, answer.text
    return {ln["key"]: (ln["results"] or {}).get("total_co2e_t") for ln in answer.json()["calculation_lines"]}


@pytest.fixture
def signed(store: Any) -> str:
    """Two gas lines and an electricity line, each with accepted bills and each signed; D9 is a bill of Tacoma's
    that nobody has accepted yet."""

    body = {"name": "FY2025", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
            "settings": {"facilities": [KENT, TACOMA]}}
    made = call("POST", BASE, "a_member", body)
    assert made.status_code == 201, made.text
    engagement = made.json()["id"]
    asyncio.run(_admin("INSERT INTO engagement_members (org_id, engagement_id, user_id) VALUES ($1, $2, $3)",
                       ORG_A, uuid.UUID(engagement), uuid.UUID("aaaaaaaa-4444-0000-0000-0000000000e1")))
    method(engagement, "gwp", {"set": "AR5", "horizon": SUPPORTED_HORIZON})
    add(store, engagement, "D1", "CT-S1-FUELQTY", gas(100, "Kent Cannery"))
    add(store, engagement, "D2", "CT-S1-FUELQTY", gas(200, "Tacoma Works"))
    add(store, engagement, "D3", "CT-S2-ELEC", _elec(50, "Kent Cannery"))
    add(store, engagement, "D4", "CT-S1-FUELQTY", gas(30, "Kent Cannery", "03"))
    add(store, engagement, "D9", "CT-S1-FUELQTY", gas(40, "Tacoma Works", "02"))
    ok("POST", f"{BASE}/{engagement}/evidence-lines", TACOMA_LINE)
    for document in ("D2", "D9"):
        move(engagement, document, A, B)
    for document in ("D1", "D2", "D3", "D4"):
        accept(engagement, document)
    assert set(ALL) <= set(lines_of(engagement)), lines_of(engagement)
    for key in ALL:
        assert post(engagement, "calc_line", key).status_code == 201, key
    assert stale(engagement) == set()
    return engagement


def stale(engagement: str) -> set[str]:
    found = states(engagement)
    return {key for key in ALL if found[("calc_line", key)]["stale"]}


def parts(engagement: str, key: str) -> list[str]:
    return list(states(engagement)[("calc_line", key)]["stale_parts"])


def sign_again(engagement: str, *keys: str) -> None:
    for key in keys:
        assert post(engagement, "calc_line", key).status_code == 201, key
    assert stale(engagement) == set()


def ok(method_: str, path: str, body: Any = None) -> Any:
    answer = call(method_, path, "a_member", body)
    assert answer.status_code in (200, 201), answer.text
    return answer.json()


def move(engagement: str, document: str, source: str, target: str) -> None:
    ok("POST", f"{BASE}/{engagement}/documents/{document}/placements", {"from": source, "to": target})


def accept(engagement: str, document: str) -> None:
    ok("POST", url(engagement, "/accept", document))


def patch_settings(engagement: str, **changes: Any) -> None:
    read = ok("GET", f"{BASE}/{engagement}")
    saved = ok("PATCH", f"{BASE}/{engagement}",
               {"settings": {**read["settings"], **changes}, "facilities_rev": read["facilities_rev"]})
    assert not saved.get("facilities_not_saved"), saved["facilities_not_saved"]
    kept = ok("GET", f"{BASE}/{engagement}")["settings"]
    assert all(len(kept[name]) == len(value) for name, value in changes.items() if name == "facilities"), kept


def test_accepting_a_bill_onto_a_line_and_undoing_it(signed: str) -> None:
    accept(signed, "D9")  # a bill added to Tacoma's line
    assert stale(signed) == {B}
    assert "values" in parts(signed, B)
    sign_again(signed, B)
    ok("POST", url(signed, "/undo-accept", "D9"))
    assert stale(signed) == {B}
    accept(signed, "D9")  # accepted again: still changed since it was signed
    assert stale(signed) == {B}
    sign_again(signed, B)


def test_a_value_edited_on_a_bill(signed: str) -> None:
    record = record_of_document(signed, "D1")
    record["quantity"] = {**record["quantity"], "number": 101}
    ok("PUT", url(signed, "", "D1"), record)
    assert stale(signed) == {A}
    accept(signed, "D1")
    assert stale(signed) == {A}


def record_of_document(engagement: str, document: str) -> dict:
    return ok("GET", url(engagement, "", document))["record"]


def test_a_bill_moved_between_two_lines_and_moved_back(signed: str) -> None:
    move(signed, "D4", A, B)
    assert stale(signed) == {A, B}
    sign_again(signed, A, B)
    move(signed, "D4", B, A)
    assert stale(signed) == {A, B}


def test_a_bill_withdrawn_from_a_line(signed: str) -> None:
    ok("PUT", f"{BASE}/{signed}/workpaper-items/document/D4",
       {"payload": {"documentId": "D4", "disposition": "withdrawn"}})
    assert stale(signed) == {A}


def test_a_bill_accepted_that_sits_on_no_line_changes_nothing(signed: str, store: Any) -> None:
    add(store, signed, "D8", "CT-S1-FUELQTY", gas(5, "Kent Cannery", "04"))
    move(signed, "D8", A, "supporting:unassigned")
    assert stale(signed) == set()  # it came and went
    accept(signed, "D8")
    assert stale(signed) == set()


def test_the_site_list_as_it_affects_a_line(signed: str) -> None:
    patch_settings(signed, facilities=[KENT, TACOMA, {"facilityId": "F3", "name": "Olympia Depot"}])
    assert stale(signed) == set()
    patch_settings(signed, facilities=[KENT, {**TACOMA, "address": "9 Dock Road"}])
    assert stale(signed) == {B}
    assert parts(signed, B) == ["settings"]


def test_the_share_of_one_facility(signed: str) -> None:
    method(signed, "consolidation_approach", "operational_control")  # everyone's: the approach is not one line's
    assert stale(signed) == set(ALL)
    sign_again(signed, *ALL)
    share = {"approach": "operational_control", "pct": 0}
    asyncio.run(_admin(
        "UPDATE engagements SET settings = settings || jsonb_build_object('facilities', $2::jsonb, 'facilityShares', "
        "$3::jsonb) WHERE id = $1::uuid", signed, json.dumps([KENT, {**TACOMA, "controlShare": share}]),
        json.dumps({"approach": "operational_control", "shares": {"F2": 0}})))
    assert stale(signed) == {B}


def test_one_lines_source_and_gwp_and_the_engagements_gwp(signed: str) -> None:
    pick = f"{BASE}/{signed}/calculation-lines/{B}/choices/gwp_set"
    ok("POST", pick, {"action": "choose", "option_id": "AR6"})
    assert stale(signed) == {B}
    sign_again(signed, B)
    ok("POST", pick, {"action": "revert"})  # undone: still changed since it was signed
    assert stale(signed) == {B}
    sign_again(signed, B)
    method(signed, "gwp", {"set": "AR6", "horizon": SUPPORTED_HORIZON})
    assert stale(signed) == set(ALL)
    assert all("methodology" in parts(signed, key) for key in ALL)


def test_what_no_line_can_be_tied_to_makes_every_line_stale(signed: str, monkeypatch: pytest.MonkeyPatch) -> None:
    ok("PATCH", f"{BASE}/{signed}", {"reporting_period_end": "2025-11-30"})
    assert stale(signed) == set(ALL)
    sign_again(signed, *ALL)
    patch_settings(signed, outOfScopeDataPoints=[DATA_POINT_CATALOGUE[0][0]])
    assert stale(signed) == set(ALL)
    sign_again(signed, *ALL)
    patch_settings(signed, assuranceLevel="limited")  # what the sign-off never counted
    assert stale(signed) == set()
    method(signed, "base_year", "2019")
    assert stale(signed) == set(ALL)
    sign_again(signed, *ALL)
    asyncio.run(_admin("INSERT INTO s1_documents (org_id, document_id, engagement_id, record) "
                       "VALUES ($1, 'GONE', $2, $3::jsonb)", ORG_A, signed,
                       json.dumps({"org_id": str(ORG_A), "document_id": "GONE", "engagement_id": signed})))
    asyncio.run(_admin("INSERT INTO s1_review_decisions (org_id, review_decision_id, document_id, record, created_at) "
                       "VALUES ($1, 'd-gone', 'GONE', $2::jsonb, $3)", ORG_A,
                       json.dumps({"org_id": str(ORG_A), "document_id": "GONE", "review_decision_id": "d-gone"}),
                       datetime.now(UTC)))
    assert stale(signed) == set(ALL)  # a decision on a document the tree does not know
    sign_again(signed, *ALL)
    monkeypatch.setattr(signoff_service, "CALCULATION_RULES_VERSION", "a-later-one")
    assert stale(signed) == set(ALL)
    assert all(parts(signed, key) == ["rules"] for key in ALL)


def test_the_companys_figure_typed_for_one_line(signed: str) -> None:
    patch_settings(signed, recalculation={"reported_lines": {B: 12.5}})
    assert stale(signed) == {B}


def test_a_signature_from_before_lines_had_their_own_reads_as_it_did(signed: str,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ALL:
        assert post(signed, "calc_line", key, "cancel").status_code == 201
    with monkeypatch.context() as before:  # stored as the code before this one stored it
        before.setattr(signoff_service, "_stored_form", lambda now: {
            k: v for k, v in now.items() if k != signoff_service.LINE_SCOPE})
        for key in ALL:
            assert post(signed, "calc_line", key).status_code == 201
    stored = asyncio.run(_admin("SELECT basis ->> 'scope' AS scope FROM engagement_signoffs "
                                "ORDER BY at DESC LIMIT 3"))
    assert [row["scope"] for row in stored] == [None] * 3
    assert stale(signed) == set()
    accept(signed, "D9")  # its old rule: a change on another line reaches it
    assert stale(signed) == set(ALL)
    ok("POST", url(signed, "/undo-accept", "D9"))
    assert stale(signed) == set(ALL)  # never turned back to current
    assert post(signed, "calc_line", A).status_code == 201  # signed again, it has its line's own basis
    assert A not in stale(signed)
    accept(signed, "D9")
    assert A not in stale(signed)


def test_two_people_at_once(signed: str) -> None:
    for key in (A, B):
        assert post(signed, "calc_line", key, "cancel").status_code == 201

    async def together() -> list[Any]:
        return list(await asyncio.gather(
            _call("POST", url(signed, "/accept", "D9"), "a_member"),
            _call("POST", f"{BASE}/{signed}/signoffs", "a_member_2",
                  {"target_type": "calc_line", "target_key": A, "action": "sign"}),
            _call("POST", f"{BASE}/{signed}/signoffs", "a_admin",
                  {"target_type": "calc_line", "target_key": B, "action": "sign"})))

    assert [r.status_code for r in asyncio.run(together())] == [200, 201, 201]
    assert A not in stale(signed)
    # B was signed before or after the accept: current only if it holds the figure with the new bill
    (kept,) = asyncio.run(_admin("SELECT basis ->> 'figure' AS figure FROM engagement_signoffs "
                                 "WHERE target_key = $1 AND action = 'signed' ORDER BY seq_no DESC LIMIT 1", B))
    assert (B in stale(signed)) == (float(kept["figure"]) != lines_of(signed)[B])
