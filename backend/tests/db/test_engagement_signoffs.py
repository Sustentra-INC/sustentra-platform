"""BE-3: reviewer sign-off through the real app and Postgres RLS: sign, cancel, sign again, the add-only history,
409s, the concurrent double sign, initials, stale, org isolation, archived engagements, hostile input, audit and
the table's privileges.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.api import evidence_tree
from backend.app.core.security_primitives import hash_token
from backend.app.services import signoff_service
from backend.tests.db.test_engagement_comments import raw
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_MEMBER,
    APP_URL,
    BASE,
    ORG_A,
    _admin,
    asyncpg,
    call,
    create as _create,
    pytestmark,
    seeded,
)

A_MEMBER_2 = uuid.UUID("aaaaaaaa-4444-0000-0000-0000000000e1")


def create(token: str = "a_member", **fields: Any) -> dict:
    """An engagement, with the second org-A member on it too (BE-9: members see only what they are added to)."""

    made = _create(token, **fields)
    if token != "b_member":
        asyncio.run(_admin("INSERT INTO engagement_members (org_id, engagement_id, user_id) VALUES ($1, $2, $3)",
                           ORG_A, uuid.UUID(made["id"]), A_MEMBER_2))
    return made
LINE = "s1:stationary:F1"


@pytest.fixture(autouse=True)
def second_member(seeded: None) -> None:  # noqa: F811
    """A second org-A member (not an admin), with a session."""

    async def seed() -> None:
        await _admin("INSERT INTO users (id, org_id, email, role, full_name) "
                     "VALUES ($1, $2, 'two@acme.test', 'org_member', 'Taylor Quinn')", A_MEMBER_2, ORG_A)
        now = datetime.now(UTC)
        await _admin("INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
                     "VALUES ($1, $2, $3, $4, $5, $4)", A_MEMBER_2, ORG_A, hash_token("a_member_2"), now,
                     now + timedelta(days=1))

    asyncio.run(seed())


@pytest.fixture
def lines(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The lines the system creates for the engagement (the evidence tree itself is not under test)."""

    keys = [LINE, "s2:electricity:F1"]
    monkeypatch.setattr(evidence_tree, "system_line_keys", lambda *a, **k: set(keys))
    return keys


def url(engagement_id: str, *rest: str) -> str:
    return "/".join([f"{BASE}/{engagement_id}/signoffs", *rest])


def post(engagement_id: str, target_type: str = "page", target_key: str = "verification", action: str = "sign",
         token: str = "a_member", **extra: Any) -> Any:
    return call("POST", url(engagement_id), token,
                {"target_type": target_type, "target_key": target_key, "action": action, **extra})


def states(engagement_id: str, token: str = "a_member") -> dict[tuple[str, str], dict[str, Any]]:
    response = call("GET", url(engagement_id), token)
    assert response.status_code == 200, response.text
    return {(s["target_type"], s["target_key"]): s for s in response.json()["items"]}


def events(engagement_id: str, query: str = "") -> list[dict[str, Any]]:
    response = call("GET", url(engagement_id, "history") + query, "a_member")
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


def audit(event: str) -> list[Any]:
    return asyncio.run(_admin("SELECT actor_user_id, target_id, metadata::text AS metadata FROM audit_logs "
                              "WHERE event_type = $1 ORDER BY created_at, id", event))


def set_team(engagement_id: str, team: list[dict[str, Any]]) -> None:
    asyncio.run(_admin("UPDATE engagements SET settings = settings || jsonb_build_object('engagementTeam', $2::jsonb) "
                       "WHERE id = $1::uuid", engagement_id, json.dumps(team)))


def add_value_decision(engagement_id: str, when: datetime) -> None:
    async def run() -> None:
        doc = f"doc-{uuid.uuid4().hex[:8]}"
        rec = json.dumps({"org_id": str(ORG_A), "document_id": doc, "engagement_id": engagement_id})
        await _admin("INSERT INTO s1_documents (org_id, document_id, engagement_id, record) VALUES ($1, $2, $3, $4::jsonb)",
                     ORG_A, doc, engagement_id, rec)
        dec = json.dumps({"org_id": str(ORG_A), "document_id": doc, "review_decision_id": f"d-{doc}"})
        await _admin("INSERT INTO s1_review_decisions (org_id, review_decision_id, document_id, record, created_at) "
                     "VALUES ($1, $2, $3, $4::jsonb, $5)", ORG_A, f"d-{doc}", doc, dec, when)

    asyncio.run(run())


def add_line_decision(engagement_id: str, line_key: str, when: datetime) -> None:
    payload = json.dumps({"line_key": line_key, "stream": "choice|x|", "seq": 1})
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_at, updated_at) "
        "VALUES ($1, $2::uuid, 'calc_line', $3, $4::jsonb, $5, $5)",
        ORG_A, engagement_id, uuid.uuid4().hex, payload, when))


def methodology_payload(key: str, value: str | None) -> str:
    decision = {"status": "accepted", "value": value} if value is not None else None
    return json.dumps({"field_id": key, "suggestion": None, "decision": decision, "history": []})


def add_methodology_field(engagement_id: str, key: str, when: datetime, decided: bool = True,
                          value: str = "x") -> None:
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_at, updated_at) "
        "VALUES ($1, $2::uuid, 'methodology', $3, $4::jsonb, $5, $5) "
        "ON CONFLICT (engagement_id, kind, item_key) DO UPDATE SET payload = EXCLUDED.payload, updated_at = now()",
        ORG_A, engagement_id, key, methodology_payload(key, value if decided else None), when))


def set_item(engagement_id: str, kind: str, key: str, payload: dict[str, Any]) -> None:
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "VALUES ($1, $2::uuid, $3, $4, $5::jsonb) "
        "ON CONFLICT (engagement_id, kind, item_key) DO UPDATE SET payload = EXCLUDED.payload, updated_at = now()",
        ORG_A, engagement_id, kind, key, json.dumps(payload)))


def set_settings(engagement_id: str, key: str, value: Any) -> None:
    asyncio.run(_admin("UPDATE engagements SET settings = settings || jsonb_build_object($2::text, $3::jsonb) "
                       "WHERE id = $1::uuid", engagement_id, key, json.dumps(value)))


# --- sign, cancel, sign again --------------------------------------------------------

def test_sign_cancel_sign_again_and_the_history_is_in_order() -> None:
    engagement = create()["id"]
    assert states(engagement) == {}

    first = post(engagement, note="  looks right ")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["signed"] is True and body["role"] == "reviewer" and body["stale"] is False
    assert body["by"]["name"] == "member@acme.test" and body["by"]["user_id"] == str(A_MEMBER)
    assert body["by"]["initials"] == "M" and body["stale_reason"] is None
    assert states(engagement)[("page", "verification")]["signed"] is True

    refused = post(engagement, action="cancel", token="a_member_2")  # PRO-79: only one's own
    assert (refused.status_code, refused.json()) == (409, {"detail": "not_signed"})
    cancelled = post(engagement, action="cancel")
    assert cancelled.status_code == 201, cancelled.text
    assert cancelled.json()["signed"] is False and cancelled.json()["by"] is None
    assert states(engagement)[("page", "verification")]["signed"] is False

    again = post(engagement, token="a_member_2")
    assert again.status_code == 201 and again.json()["by"]["name"] == "Taylor Quinn"
    assert again.json()["by"]["initials"] == "TQ"

    log = events(engagement)
    assert [(e["action"], e["name"], e["role"]) for e in log] == [
        ("signed", "member@acme.test", "reviewer"), ("cancelled", "member@acme.test", "reviewer"),
        ("signed", "Taylor Quinn", "reviewer")]
    assert log[0]["note"] == "looks right" and log[1]["note"] is None
    assert log[0]["at"] <= log[1]["at"] <= log[2]["at"]
    # the same person may sign what they prepared: no role gate
    assert post(engagement, target_key="methodology_review").status_code == 201


def test_history_filters_by_target_and_validates_the_filters() -> None:
    engagement = create()["id"]
    post(engagement)
    post(engagement, target_key="methodology_review")
    post(engagement, target_type="verification_block", target_key="scope1")
    assert len(events(engagement)) == 3
    only = events(engagement, "?target_type=page&target_key=verification")
    assert [(e["target_type"], e["target_key"]) for e in only] == [("page", "verification")]
    assert len(events(engagement, "?target_type=verification_block")) == 1
    assert call("GET", url(engagement, "history") + "?target_type=nope", "a_member").json() == {
        "detail": "invalid_target_type"}
    assert call("GET", url(engagement, "history") + "?target_key=a/b", "a_member").json() == {
        "detail": "invalid_target_key"}


def test_blocks_and_lines_sign_independently(lines: list[str]) -> None:
    engagement = create()["id"]
    for target_type, key in (("verification_block", "scope1"), ("verification_block", "scope2"),
                             ("verification_block", "scope1:stationary"), ("calc_line", LINE)):
        assert post(engagement, target_type, key).status_code == 201, key
    got = states(engagement)
    assert len(got) == 4 and all(s["signed"] for s in got.values())
    assert post(engagement, "calc_line", LINE, "cancel").status_code == 201
    assert states(engagement)[("calc_line", LINE)]["signed"] is False
    assert states(engagement)[("verification_block", "scope1")]["signed"] is True


# --- 409s ------------------------------------------------------------------------------

def test_already_signed_and_not_signed_are_409_with_codes() -> None:
    engagement = create()["id"]
    refused = post(engagement, action="cancel")
    assert refused.status_code == 409 and refused.json() == {"detail": "not_signed"}
    assert post(engagement).status_code == 201
    dup = post(engagement)
    assert dup.status_code == 409
    assert dup.json()["detail"] == "already_signed"
    assert dup.json()["current"]["signed"] is True and dup.json()["current"]["by"]["user_id"] == str(A_MEMBER)
    assert len(events(engagement)) == 1
    assert post(engagement, action="cancel").status_code == 201
    assert post(engagement, action="cancel").json() == {"detail": "not_signed"}
    assert len(events(engagement)) == 2


def test_concurrent_double_sign_makes_one_event() -> None:
    engagement = create()["id"]

    async def race(action: str, count: int) -> list[Any]:
        from backend.tests.db.test_engagements import _call

        body = {"target_type": "page", "target_key": "verification", "action": action}
        return list(await asyncio.gather(*[_call("POST", url(engagement), "a_member", body) for _ in range(count)]))

    results = asyncio.run(race("sign", 8))
    assert sorted(r.status_code for r in results) == [201] + [409] * 7
    assert {r.json()["detail"] for r in results if r.status_code == 409} == {"already_signed"}
    assert [e["action"] for e in events(engagement)] == ["signed"]

    results = asyncio.run(race("cancel", 6))
    assert sorted(r.status_code for r in results) == [201] + [409] * 5
    assert [e["action"] for e in events(engagement)] == ["signed", "cancelled"]
    assert len(audit("signoff_signed")) == 1 and len(audit("signoff_cancelled")) == 1


def test_the_database_refuses_a_second_event_with_the_same_sequence_number() -> None:
    engagement = create()["id"]
    post(engagement)

    async def duplicate() -> None:
        conn = await asyncpg.connect(APP_URL)
        try:
            await conn.execute("SELECT set_config('app.tenant_id', $1, false)", str(ORG_A))
            await conn.execute(
                "INSERT INTO engagement_signoffs (org_id, engagement_id, target_type, target_key, action, role, "
                "seq_no, name, initials) VALUES ($1, $2::uuid, 'page', 'verification', 'signed', 'reviewer', 1, 'x', 'X')",
                ORG_A, engagement)
        finally:
            await conn.close()

    with pytest.raises(asyncpg.exceptions.UniqueViolationError):
        asyncio.run(duplicate())


# --- initials --------------------------------------------------------------------------

def test_initials_come_from_the_team_entry_by_email() -> None:
    engagement = create()["id"]
    set_team(engagement, [{"id": "t1", "name": "Someone Else", "email": "MEMBER@acme.test", "initials": "ZX"}])
    assert post(engagement).json()["by"]["initials"] == "ZX"
    assert events(engagement)[0]["initials"] == "ZX"


def test_initials_fall_back_to_the_team_entry_by_name_then_derive() -> None:
    engagement = create()["id"]
    set_team(engagement, [{"id": "t1", "name": "Taylor Quinn", "email": "other@elsewhere.test", "initials": "TQQ"}])
    assert post(engagement, token="a_member_2").json()["by"]["initials"] == "TQQ"  # by exact name
    assert post(engagement, "page", "methodology_review").json()["by"]["initials"] == "M"  # derived from the email
    assert post(engagement, "page", "methodology_review", "cancel").status_code == 201
    asyncio.run(_admin("UPDATE users SET full_name = 'Łukasz Ørsted' WHERE id = $1", A_MEMBER))
    assert post(engagement, "page", "methodology_review").json()["by"] == {"name": "Łukasz Ørsted", "initials": "ŁØ", "user_id": str(A_MEMBER)}


def test_a_name_with_no_letter_stores_empty_initials() -> None:
    engagement = create()["id"]
    asyncio.run(_admin("UPDATE users SET full_name = '123 456', email = '12345@acme.test' WHERE id = $1", A_MEMBER))
    made = post(engagement)
    assert made.status_code == 201, made.text
    assert made.json()["by"] == {"name": "123 456", "initials": "", "user_id": str(A_MEMBER)}
    assert events(engagement)[0]["initials"] == ""


# --- stale -----------------------------------------------------------------------------

NOW = datetime.now(UTC)


def stale_of(engagement: str, target_type: str = "page", target_key: str = "verification") -> dict[str, Any]:
    return states(engagement)[(target_type, target_key)]


def test_a_fresh_sign_off_is_not_stale_and_earlier_changes_do_not_count() -> None:
    engagement = create()["id"]
    add_value_decision(engagement, NOW)
    add_methodology_field(engagement, "boundary:approach", NOW)
    set_item(engagement, "document", "doc-1", {"facility_id": "F1"})
    post(engagement)
    post(engagement, target_key="methodology_review")
    for key in ("verification", "methodology_review"):
        got = stale_of(engagement, "page", key)
        assert got["stale"] is False and got["stale_reason"] is None and got["stale_parts"] == []


def test_a_value_decision_after_the_sign_off_makes_verification_stale_not_methodology() -> None:
    engagement = create()["id"]
    post(engagement)
    post(engagement, "verification_block", "scope1")
    post(engagement, target_key="methodology_review")
    add_value_decision(engagement, NOW)
    for target in (("page", "verification"), ("verification_block", "scope1")):
        got = stale_of(engagement, *target)
        assert got["stale"] is True and got["signed"] is True
        assert got["stale_reason"] == "values" and got["stale_parts"] == ["values"]
    assert stale_of(engagement, "page", "methodology_review")["stale"] is False


def actions(engagement: str) -> list[str]:
    return [e["action"] for e in events(engagement)]


@pytest.mark.parametrize("target_type,target_key", [("page", "verification"), ("verification_block", "scope1"),
                                                    ("calc_line", LINE)])
def test_sign_again_is_one_request_that_replaces_the_stale_signature(lines: list[str], target_type: str,
                                                                      target_key: str) -> None:
    """Open flag 176."""

    engagement = create()["id"]
    post(engagement, target_type, target_key)
    add_value_decision(engagement, datetime.now(UTC))
    add_line_decision(engagement, LINE, datetime.now(UTC))
    assert stale_of(engagement, target_type, target_key)["stale"] is True
    again = post(engagement, target_type, target_key)
    assert again.status_code == 201, again.text
    assert again.json()["signed"] is True and again.json()["stale"] is False
    assert actions(engagement) == ["signed", "cancelled", "signed"]
    assert post(engagement, target_type, target_key).json()["detail"] == "already_signed"


def test_sign_again_that_fails_part_way_keeps_the_earlier_review(monkeypatch: pytest.MonkeyPatch) -> None:
    engagement = create()["id"]
    post(engagement)
    add_value_decision(engagement, datetime.now(UTC))
    real, calls = signoff_service.compute_basis, []

    async def fails_the_second_time(*args: Any) -> dict[str, str]:
        calls.append(1)
        if len(calls) > 1:  # the first says the signature is stale; the second is the new one's
            raise RuntimeError("no basis")
        return await real(*args)

    monkeypatch.setattr(signoff_service, "compute_basis", fails_the_second_time)
    try:
        assert post(engagement).status_code == 500
    except RuntimeError:
        pass
    monkeypatch.undo()
    assert len(calls) == 2 and actions(engagement) == ["signed"]
    assert stale_of(engagement)["signed"] is True


def test_a_calc_line_decision_makes_every_verification_target_stale(lines: list[str]) -> None:
    engagement = create()["id"]
    post(engagement)
    post(engagement, "calc_line", LINE)
    add_line_decision(engagement, LINE, NOW)
    assert stale_of(engagement)["stale_reason"] == "calculation lines"
    assert stale_of(engagement, "calc_line", LINE)["stale"] is True


def test_sign_offs_made_before_identical_files_counted_once_read_as_changed(
        lines: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Figures moved with no new save (identical files count once), so the rules version before it is out of date."""

    engagement = create()["id"]
    targets = (("calc_line", LINE), ("verification_block", "scope1"), ("page", "verification"))
    with monkeypatch.context() as before:
        before.setattr(signoff_service, "CALCULATION_RULES_VERSION", "2027-01-01-older-accepts")
        for target in targets:
            assert post(engagement, *target).status_code == 201
            assert stale_of(engagement, *target)["stale"] is False
    for target in targets:
        got = stale_of(engagement, *target)
        assert got["signed"] is True and got["stale"] is True and "rules" in got["stale_parts"], target


def test_gwp_ar5_to_ar6_after_the_sign_off_is_stale_with_reason_methodology() -> None:
    engagement = create()["id"]
    add_methodology_field(engagement, "gwp:version", NOW, value="AR5")
    post(engagement)
    post(engagement, "verification_block", "scope2")
    post(engagement, target_key="methodology_review")
    assert stale_of(engagement)["stale"] is False
    add_methodology_field(engagement, "gwp:version", NOW, value="AR6")
    for target in (("page", "verification"), ("verification_block", "scope2"), ("page", "methodology_review")):
        got = stale_of(engagement, *target)
        assert got["stale"] is True and got["stale_reason"] == "methodology" and got["stale_parts"] == ["methodology"]


def test_bookkeeping_untouched_rows_and_suggestions_are_not_methodology_changes() -> None:
    engagement = create()["id"]
    add_methodology_field(engagement, "boundary:approach", NOW)
    post(engagement, target_key="methodology_review")
    add_methodology_field(engagement, "meta:state", NOW)  # the engagement's bookkeeping row
    add_methodology_field(engagement, "gwp:source", NOW, decided=False)  # nobody touched it
    # a read refreshing a suggestion
    asyncio.run(_admin("UPDATE workpaper_items SET payload = jsonb_set(payload, '{suggestion}', "
                       "'{\"value\": \"y\"}'), updated_at = now() WHERE item_key = 'boundary:approach'"))
    assert stale_of(engagement, "page", "methodology_review")["stale"] is False


def test_a_recalculation_settings_change_makes_verification_stale() -> None:
    engagement = create()["id"]
    set_settings(engagement, "recalculation", {"grid_region": "RFCE"})
    post(engagement)
    post(engagement, target_key="methodology_review")
    assert stale_of(engagement)["stale"] is False
    set_settings(engagement, "recalculation", {"grid_region": "CAMX"})
    got = stale_of(engagement)
    assert got["stale"] is True and got["stale_reason"] == "engagement settings"
    assert got["stale_parts"] == ["settings"]
    assert stale_of(engagement, "page", "methodology_review")["stale"] is False


def test_facility_grid_region_materiality_and_evidence_lines_changes_make_verification_stale() -> None:
    for key, value in (
        ("facilities", [{"facilityId": "F1", "name": "Kent Cannery", "gridRegion": "CAMX"}]),
        ("materialityThreshold", 2),
        ("evidenceLines", [{"key": "rev:custom:1", "name": "New name"}]),
    ):
        engagement = create()["id"]
        set_settings(engagement, "facilities", [{"facilityId": "F1", "name": "Kent Cannery", "gridRegion": "RFCE"}])
        set_settings(engagement, "materialityThreshold", 5)
        set_settings(engagement, "evidenceLines", [{"key": "rev:custom:1", "name": "Old name"}])
        post(engagement)
        assert stale_of(engagement)["stale"] is False
        set_settings(engagement, key, value)
        got = stale_of(engagement)
        assert got["stale"] is True, key
        assert got["stale_reason"] == "engagement settings" and got["stale_parts"] == ["settings"], key


def test_contact_team_and_text_edits_do_not_make_anything_stale() -> None:
    engagement = create()["id"]
    set_team(engagement, [{"id": "t1", "name": "Dana Reyes", "email": "dana@acme.test", "title": "Manager"}])
    set_settings(engagement, "clientContacts", [{"id": "c1", "name": "Pat", "email": "pat@client.test"}])
    post(engagement)
    post(engagement, target_key="methodology_review")
    post(engagement, "verification_block", "scope1")
    set_team(engagement, [{"id": "t1", "name": "Dana Reyes", "email": "dana@acme.test", "title": "Director",
                           "initials": "DR"}])
    set_settings(engagement, "clientContacts", [{"id": "c1", "name": "Pat Lee", "email": "pat.lee@client.test"}])
    set_settings(engagement, "clientContact", {"name": "Pat Lee"})
    set_settings(engagement, "requestCategories", [{"id": "r1", "name": "Fuel"}])
    set_settings(engagement, "evidenceFolders", [{"id": "f1", "name": "Summaries"}])
    set_settings(engagement, "scopeBoundaryStatement", "Operational control")
    set_settings(engagement, "verifierEmail", "v@firm.test")
    set_settings(engagement, "assuranceLevel", "Reasonable")
    for target in (("page", "verification"), ("page", "methodology_review"), ("verification_block", "scope1")):
        got = stale_of(engagement, *target)
        assert got["stale"] is False and got["stale_parts"] == [], target


def test_moving_a_document_makes_verification_stale() -> None:
    engagement = create()["id"]
    set_item(engagement, "document", "doc-1", {"facility_id": "F1", "set_aside": False})
    post(engagement)
    assert stale_of(engagement)["stale"] is False
    set_item(engagement, "document", "doc-1", {"facility_id": "F2", "set_aside": False})
    got = stale_of(engagement)
    assert got["stale"] is True and got["stale_reason"] == "documents"
    assert got["stale_parts"] == ["documents"]


def test_a_comment_or_a_request_does_not_make_anything_stale() -> None:
    engagement = create()["id"]
    post(engagement)
    post(engagement, target_key="methodology_review")
    made = call("POST", f"{BASE}/{engagement}/comments", "a_member",
                {"target_type": "page", "target_key": "verification", "body": "Looks fine to me"})
    assert made.status_code == 201
    set_item(engagement, "ask", "ask-1", {"title": "Send the invoices"})
    assert stale_of(engagement)["stale"] is False
    assert stale_of(engagement, "page", "methodology_review")["stale"] is False


def test_a_methodology_accept_committing_after_the_sign_off_makes_it_stale() -> None:
    from backend.tests.db.test_engagements import ADMIN_URL, _call

    engagement = create()["id"]

    async def interleave() -> int:
        conn = await asyncpg.connect(ADMIN_URL)
        tx = conn.transaction()
        await tx.start()  # the reviewer's accept starts first ...
        try:
            await conn.execute(
                "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
                "VALUES ($1, $2::uuid, 'methodology', 'gwp:version', $3::jsonb)",
                ORG_A, engagement, methodology_payload("gwp:version", "AR6"))
            body = {"target_type": "page", "target_key": "methodology_review", "action": "sign"}
            signed = await _call("POST", url(engagement), "a_member", body)  # ... the sign-off reads the old state
            other = await _call("POST", url(engagement), "a_member", {**body, "target_key": "verification"})
            assert other.status_code == 201
        finally:
            await tx.commit()  # ... and the accept commits after it
            await conn.close()
        return int(signed.status_code)

    assert asyncio.run(interleave()) == 201
    got = stale_of(engagement, "page", "methodology_review")
    assert got["signed"] is True and got["stale"] is True and got["stale_reason"] == "methodology"
    assert stale_of(engagement)["stale_parts"] == ["methodology"]


def test_cancelling_and_signing_again_takes_a_new_basis() -> None:
    engagement = create()["id"]
    post(engagement)
    add_value_decision(engagement, NOW)
    assert stale_of(engagement)["stale"] is True
    assert post(engagement, action="cancel").json()["stale"] is False  # a cancelled target is never stale
    again = post(engagement)
    assert again.status_code == 201 and again.json()["stale"] is False
    assert stale_of(engagement)["stale"] is False


def test_a_line_that_no_longer_exists_can_still_be_cancelled(lines: list[str]) -> None:
    engagement = create()["id"]
    assert post(engagement, "calc_line", LINE).status_code == 201
    lines.clear()  # the line is gone (renamed or removed)
    cancelled = post(engagement, "calc_line", LINE, "cancel")
    assert cancelled.status_code == 201 and cancelled.json()["signed"] is False
    assert post(engagement, "calc_line", LINE).json() == {"detail": "line_not_found"}


def test_a_reviewer_line_in_the_settings_can_be_signed() -> None:
    engagement = create()["id"]
    set_settings(engagement, "evidenceLines", [{"key": "rev:custom:1"}])
    assert post(engagement, "calc_line", "rev:custom:1").status_code == 201


# --- isolation, archived, roles --------------------------------------------------------

def test_another_orgs_engagement_is_404_on_every_route() -> None:
    engagement = create()["id"]
    post(engagement)
    for method, path, body in (
        ("GET", url(engagement), None),
        ("GET", url(engagement, "history"), None),
        ("POST", url(engagement), {"target_type": "page", "target_key": "verification", "action": "sign"}),
        ("POST", url(engagement), {"target_type": "page", "target_key": "verification", "action": "cancel"}),
    ):
        response = call(method, path, "b_member", body)
        assert response.status_code == 404 and response.json() == {"detail": "engagement_not_found"}, (method, path)
    assert call("GET", url("not-a-uuid"), "a_member").status_code == 404
    assert call("GET", url(str(uuid.uuid4())), "a_member").json() == {"detail": "engagement_not_found"}
    assert len(events(engagement)) == 1


def test_a_non_member_of_the_engagement_gets_404_engagement_not_found() -> None:
    engagement = _create()["id"]  # only its creator is on it; the second org member is not
    post(engagement)
    for method, path, body in (
        ("GET", url(engagement), None),
        ("GET", url(engagement, "history"), None),
        ("POST", url(engagement), {"target_type": "page", "target_key": "verification", "action": "cancel"}),
        ("POST", url(engagement), {"target_type": "page", "target_key": "methodology_review", "action": "sign"}),
    ):
        response = call(method, path, "a_member_2", body)
        assert response.status_code == 404 and response.json() == {"detail": "engagement_not_found"}, (method, path)
    assert len(events(engagement)) == 1  # nothing was written by the refused calls


def test_an_archived_engagement_is_read_only() -> None:
    engagement = create()["id"]
    post(engagement)
    assert call("PATCH", f"{BASE}/{engagement}", "a_member", {"status": "archived"}).status_code == 200
    for action in ("sign", "cancel"):
        response = post(engagement, action=action)
        assert response.status_code == 409 and response.json() == {"detail": "engagement_archived"}
    assert states(engagement)[("page", "verification")]["signed"] is True
    assert len(events(engagement)) == 1


def test_provider_reads_but_cannot_write_and_signed_out_is_401() -> None:
    engagement = create()["id"]
    post(engagement)
    assert call("GET", url(engagement), "provider").status_code == 200
    assert call("GET", url(engagement, "history"), "provider").status_code == 200
    assert post(engagement, action="cancel", token="provider").status_code == 403
    assert call("GET", url(engagement), None).status_code == 401
    assert post(engagement, token=None).status_code == 401  # type: ignore[arg-type]


# --- hostile input ----------------------------------------------------------------------

@pytest.mark.parametrize("key", ["", " ", "a b", "a/b", "../x", "a" * 201, "é", "a‮b", "key\n", "<script>",
                                 "a;b", "nope"])
def test_a_bad_page_key_is_422_and_leaves_nothing(key: str) -> None:
    engagement = create()["id"]
    response = post(engagement, "page", key)
    assert response.status_code == 422 and response.json() == {"detail": "invalid_target_key"}
    assert events(engagement) == [] and audit("signoff_signed") == []


@pytest.mark.parametrize("key", ["", "a b", "a/b", "a" * 201, "é", "x\x00y"])
def test_a_bad_block_key_is_422(key: str) -> None:
    engagement = create()["id"]
    response = call("POST", url(engagement), "a_member",
                    {"target_type": "verification_block", "target_key": key, "action": "sign"})
    assert response.status_code == 422, response.text
    assert events(engagement) == []


def test_a_lone_surrogate_is_422_not_500() -> None:
    engagement = create()["id"]
    bad_key = raw("POST", url(engagement), "a_member",
                  '{"target_type": "verification_block", "target_key": "a\\ud800b", "action": "sign"}')
    assert bad_key.status_code == 422 and bad_key.json() == {"detail": "invalid_target_key"}
    bad_note = raw("POST", url(engagement), "a_member",
                   '{"target_type": "page", "target_key": "verification", "action": "sign", "note": "a\\ud800b"}')
    assert bad_note.status_code == 422 and bad_note.json() == {"detail": "invalid_note"}
    assert events(engagement) == []


def test_block_keys_of_the_allowed_charset_and_length() -> None:
    engagement = create()["id"]
    assert post(engagement, "verification_block", "scope1:Mobile.Fuel-1_x").status_code == 201
    assert post(engagement, "verification_block", "a" * 200).status_code == 201


def test_type_action_note_and_field_errors() -> None:
    engagement = create()["id"]
    assert post(engagement, "nope").json() == {"detail": "invalid_target_type"}
    assert post(engagement, action="approve").json() == {"detail": "invalid_action"}
    assert post(engagement, note="x" * 501).json() == {"detail": "invalid_note"}
    assert post(engagement, note="x\x00y").json() == {"detail": "invalid_note"}
    assert call("POST", url(engagement), "a_member", {"target_type": "page", "target_key": "verification",
                                                     "action": "sign", "note": 5}).status_code == 422
    assert call("POST", url(engagement), "a_member", {"target_type": "page"}).status_code == 422
    assert call("POST", url(engagement), "a_member", {}).status_code == 422
    assert call("POST", url(engagement), "a_member", {"target_type": "page", "target_key": "verification",
                                                     "action": "sign", "role": "preparer"}).status_code == 422
    assert events(engagement) == []
    # a 500-character, emoji and blank-note are fine
    assert post(engagement, note="é" * 500).status_code == 201
    assert post(engagement, "page", "methodology_review", note="   ").status_code == 201
    assert [e["note"] for e in events(engagement)] == ["é" * 500, None]
    assert post(engagement, "page", "methodology_review", "cancel", note="🙂 unicode ok").status_code == 201
    assert events(engagement)[-1]["note"] == "🙂 unicode ok"


def test_an_unknown_line_key_is_404_line_not_found(lines: list[str]) -> None:
    engagement = create()["id"]
    response = post(engagement, "calc_line", "s1:nothing:F9")
    assert response.status_code == 404 and response.json() == {"detail": "line_not_found"}
    assert post(engagement, "calc_line", "bad key").json() == {"detail": "invalid_target_key"}
    assert events(engagement) == []


def test_an_unknown_line_key_on_a_real_engagement_without_data_is_404() -> None:
    engagement = create()["id"]  # the real engine, no documents: there are no lines
    response = post(engagement, "calc_line", LINE)
    assert response.status_code == 404 and response.json() == {"detail": "line_not_found"}


# --- audit and the table ------------------------------------------------------------------

def test_audit_events_carry_the_target_and_role_never_the_note() -> None:
    engagement = create()["id"]
    post(engagement, "verification_block", "scope1", note="the private reasoning")
    post(engagement, "verification_block", "scope1", "cancel", note="another private reason")
    for event in ("signoff_signed", "signoff_cancelled"):
        rows = audit(event)
        assert len(rows) == 1, event
        assert rows[0]["actor_user_id"] == A_MEMBER
        assert json.loads(rows[0]["metadata"]) == {"engagement_id": engagement, "target_type": "verification_block",
                                                   "target_key": "scope1", "role": "reviewer"}
        assert "private" not in rows[0]["metadata"]


def test_a_refused_write_leaves_no_audit_event_and_no_row() -> None:
    engagement = create()["id"]
    post(engagement, action="cancel")
    post(engagement, "page", "nope")
    assert audit("signoff_signed") == [] and audit("signoff_cancelled") == []
    assert asyncio.run(_admin("SELECT count(*) AS n FROM engagement_signoffs"))[0]["n"] == 0


def test_the_app_role_cannot_update_or_delete_events_and_rls_hides_other_orgs() -> None:
    engagement = create()["id"]
    post(engagement)

    async def attempt(sql: str, org: uuid.UUID = ORG_A) -> Any:
        conn = await asyncpg.connect(APP_URL)
        try:
            await conn.execute("SELECT set_config('app.tenant_id', $1, false)", str(org))
            return await conn.fetch(sql)
        finally:
            await conn.close()

    for sql in ("UPDATE engagement_signoffs SET action = 'cancelled'", "DELETE FROM engagement_signoffs",
                "TRUNCATE engagement_signoffs"):
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            asyncio.run(attempt(sql))
    assert len(asyncio.run(attempt("SELECT id FROM engagement_signoffs"))) == 1
    assert asyncio.run(attempt("SELECT id FROM engagement_signoffs", uuid.uuid4())) == []


def test_sign_and_cancel_show_in_the_activity_feed() -> None:
    """DA-4: the real routes write signoff_signed / signoff_cancelled where the Activity log finds them."""

    engagement = create()["id"]
    assert post(engagement).status_code == 201
    assert post(engagement, action="cancel").status_code == 201
    feed = call("GET", f"{BASE}/{engagement}/activity", "a_member")
    assert feed.status_code == 200, feed.text
    got = [i for i in feed.json()["items"] if i["event_type"].startswith("signoff_")]
    assert [i["event_type"] for i in got] == ["signoff_cancelled", "signoff_signed"]
    assert [i["label"] for i in got] == ["Sign-off cancelled", "Signed off"]
    assert got[1]["target"] == {"type": "page", "id": "verification", "name": "Data point review"}
    assert got[1]["summary"].endswith("signed off Data point review")
    assert call("GET", f"{BASE}/{engagement}/activity", "b_member").status_code == 404


def test_the_workpaper_export_has_a_sign_offs_sheet_with_the_latest_sign_offs(lines: list[str]) -> None:
    """E5 (R98b) through the real app: the e2e report found no sign-off in any sheet."""

    import io


    engagement = create()["id"]
    assert post(engagement, note="Reviewed with the client").status_code == 201
    assert post(engagement, "page", "methodology_review").status_code == 201
    assert post(engagement, "verification_block", "scope1").status_code == 201
    assert post(engagement, "verification_block", "scope2").status_code == 201
    assert post(engagement, "verification_block", "scope2", "cancel").status_code == 201  # cancelled: not listed
    add_value_decision(engagement, NOW)  # after the signing: everything on the verification side is now stale
    response = call("GET", f"{BASE}/{engagement}/export", "a_member")
    assert response.status_code == 200, response.text
    sheet = load_workbook(io.BytesIO(response.content))["Sign-offs"]
    rows = [[c.value for c in r] for r in sheet.iter_rows(min_row=3)]
    assert [(r[0], r[1], r[6], r[7]) for r in rows] == [
        ("Data point review (verification)", "Page", "Changed since signing", "values"),
        ("Methodology review", "Page", "Current", None),
        ("Data point review, block: scope1", "Data point review block", "Changed since signing", "values")]
    assert all(r[2] and r[4] == "Reviewer" and r[5].endswith(" UTC") for r in rows)  # who, role, when in UTC


# --- a line's supporting documents (PRO-77) --------------------------------------------------


@pytest.fixture
def evidence(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    """Each line's values as the evidence tree gives them (the tree itself is not under test here)."""

    found = {LINE: {"values": 2, "to_review": 0, "basis": {"values": "v1"}},
             "s2:electricity:F1": {"values": 3, "to_review": 1, "basis": {"values": "w1"}},
             "s1:stationary:empty": {"values": 0, "to_review": 0, "basis": {"values": "none"}}}

    async def lines_now(*args: Any, **kwargs: Any) -> dict[str, dict[str, Any]]:
        return {key: dict(line) for key, line in found.items()}

    monkeypatch.setattr(signoff_service, "evidence_lines", lines_now)
    return found


def test_a_line_evidence_sign_off_is_its_own_target(lines: list[str], evidence: dict) -> None:
    engagement = create()["id"]
    assert post(engagement, "calc_line", LINE).status_code == 201  # what Accept on the calculation panel writes
    assert ("evidence_line", LINE) not in states(engagement)
    signed = post(engagement, "evidence_line", LINE)
    assert signed.status_code == 201, signed.text
    assert signed.json()["signed"] is True and signed.json()["stale"] is False
    assert set(states(engagement)) == {("calc_line", LINE), ("evidence_line", LINE)}
    assert post(engagement, "evidence_line", LINE, "cancel").status_code == 201
    assert states(engagement)[("evidence_line", LINE)]["signed"] is False


@pytest.mark.parametrize(("key", "status", "code"), [
    ("s2:electricity:F1", 409, "line_not_reviewed"),
    ("s1:stationary:empty", 409, "line_not_reviewed"),
    ("s1:stationary:gone", 404, "line_not_found"),
])
def test_a_line_is_signed_only_once_it_has_values_and_none_are_left(evidence: dict, key: str, status: int,
                                                                    code: str) -> None:
    engagement = create()["id"]
    response = post(engagement, "evidence_line", key)
    assert (response.status_code, response.json()["detail"]) == (status, code)
    assert states(engagement) == {}


def test_a_line_evidence_sign_off_goes_stale_only_when_that_lines_values_change(evidence: dict) -> None:
    engagement = create()["id"]
    assert post(engagement, "evidence_line", LINE).status_code == 201
    add_value_decision(engagement, NOW)  # a decision that leaves this line's values as they were
    evidence["s2:electricity:F1"]["basis"] = {"values": "w2"}
    assert stale_of(engagement, "evidence_line", LINE)["stale"] is False
    evidence[LINE]["basis"] = {"values": "v2"}
    now = stale_of(engagement, "evidence_line", LINE)
    assert now["stale"] is True and now["stale_parts"] == ["values"]
    del evidence[LINE]  # the line is gone: still stale, still cancellable
    assert stale_of(engagement, "evidence_line", LINE)["stale"] is True
    assert post(engagement, "evidence_line", LINE, "cancel").status_code == 201


# --- several reviewers (PRO-79) --------------------------------------------------------------


def signers(state: dict[str, Any]) -> list[tuple[str, bool, bool]]:
    return [(s["name"], s["mine"], s["stale"]) for s in state["signatures"]]


def test_a_second_reviewer_adds_to_the_first_and_each_signs_once() -> None:
    engagement = create()["id"]
    assert post(engagement).status_code == 201
    second = post(engagement, token="a_member_2")
    assert second.status_code == 201, second.text
    assert signers(second.json()) == [("member@acme.test", False, False), ("Taylor Quinn", True, False)]
    assert second.json()["by"]["name"] == "Taylor Quinn"  # the current fields are the latest signer's
    mine = states(engagement)[("page", "verification")]
    assert signers(mine) == [("member@acme.test", True, False), ("Taylor Quinn", False, False)]
    assert mine["signatures"][0]["at"] <= mine["signatures"][1]["at"]

    twice = post(engagement, token="a_member_2")
    assert (twice.status_code, twice.json()["detail"]) == (409, "already_signed")
    assert signers(twice.json()["current"]) == [("member@acme.test", False, False), ("Taylor Quinn", True, False)]
    assert len(events(engagement)) == 2


def test_two_people_signing_at_once_both_count() -> None:
    engagement = create()["id"]

    async def both() -> list[Any]:
        return await asyncio.gather(asyncio.to_thread(post, engagement, token="a_member"),
                                    asyncio.to_thread(post, engagement, token="a_member_2"))

    assert [r.status_code for r in asyncio.run(both())] == [201, 201]
    assert len(states(engagement)[("page", "verification")]["signatures"]) == 2


def test_cancelling_takes_back_only_ones_own() -> None:
    engagement = create()["id"]
    post(engagement)
    post(engagement, token="a_member_2")
    left = post(engagement, action="cancel").json()
    assert left["signed"] is True and signers(left) == [("Taylor Quinn", False, False)]
    assert post(engagement, action="cancel").json() == {"detail": "not_signed"}
    none = post(engagement, action="cancel", token="a_member_2").json()
    assert none["signed"] is False and none["by"] is None and none["signatures"] == []
    assert [(e["action"], e["name"]) for e in events(engagement)] == [
        ("signed", "member@acme.test"), ("signed", "Taylor Quinn"), ("cancelled", "member@acme.test"),
        ("cancelled", "Taylor Quinn")]


def test_a_change_marks_the_signatures_made_before_it_and_not_the_later_ones() -> None:
    engagement = create()["id"]
    post(engagement)
    add_value_decision(engagement, datetime.now(UTC))
    after = post(engagement, token="a_member_2").json()
    assert [s["stale"] for s in after["signatures"]] == [True, False] and after["stale"] is False
    now = states(engagement)[("page", "verification")]
    assert [s["stale_parts"] for s in now["signatures"]] == [["values"], []]
    post(engagement, action="cancel")  # sign again: cancel one's own, then sign
    again = post(engagement).json()
    assert signers(again) == [("Taylor Quinn", False, False), ("member@acme.test", True, False)]


def test_archived_and_another_organisation_take_no_second_signature() -> None:
    engagement = create()["id"]
    post(engagement)
    assert post(engagement, token="b_member").status_code == 404
    asyncio.run(_admin("UPDATE engagements SET status = 'archived' WHERE id = $1::uuid", engagement))
    assert post(engagement, token="a_member_2").json() == {"detail": "engagement_archived"}
    assert post(engagement, action="cancel").json() == {"detail": "engagement_archived"}
    assert signers(states(engagement)[("page", "verification")]) == [("member@acme.test", True, False)]


def test_a_cancel_of_someone_elses_sign_off_saved_before_several_reviewers_still_counts() -> None:
    def event(action: str, user: str) -> dict[str, Any]:
        return {"action": action, "user_id": user, "name": user}

    old = [event("signed", "a"), event("cancelled", "b")]
    assert signoff_service.standing(old) == []
    assert [e["user_id"] for e in signoff_service.standing([*old, event("signed", "c"), event("signed", "a")])] == ["c", "a"]


def test_the_workbook_lists_each_reviewer_in_signing_order() -> None:
    engagement = create()["id"]
    post(engagement)
    post(engagement, token="a_member_2")
    response = call("GET", f"{BASE}/{engagement}/export", "a_member")
    assert response.status_code == 200, response.text
    sheet = load_workbook(io.BytesIO(response.content))["Sign-offs"]
    assert [r[2].value for r in sheet.iter_rows(min_row=3)] == ["member@acme.test", "Taylor Quinn"]


def test_a_calculation_line_is_accepted_once_and_again_only_when_it_needs_review(lines: list[str]) -> None:
    engagement = create()["id"]
    assert post(engagement, "calc_line", LINE).status_code == 201
    second = post(engagement, "calc_line", LINE, token="a_member_2")
    assert (second.status_code, second.json()["detail"]) == (409, "already_signed")
    assert post(engagement, "calc_line", LINE, "cancel", token="a_member_2").json() == {"detail": "not_signed"}
    add_value_decision(engagement, datetime.now(UTC))
    again = post(engagement, "calc_line", LINE, token="a_member_2")
    assert again.status_code == 201, again.text
    assert signers(again.json()) == [("Taylor Quinn", True, False)]
    assert post(engagement, "calc_line", LINE, "cancel", token="a_member_2").json()["signed"] is False


@pytest.mark.parametrize(("key", "name"), [("verification", "Data point review"), ("methodology_review", "Methodology review")])
def test_the_activity_log_names_the_page_signed(key: str, name: str) -> None:
    engagement = create()["id"]
    post(engagement, target_key=key)
    post(engagement, target_key=key, action="cancel")
    feed = call("GET", f"{BASE}/{engagement}/activity", "a_member").json()["items"]
    got = [i for i in feed if i["event_type"].startswith("signoff_")]
    assert got[0]["summary"].endswith(f"cancelled the sign-off of {name}")
    assert got[1]["summary"].endswith(f"signed off {name}") and got[1]["target"]["name"] == name
