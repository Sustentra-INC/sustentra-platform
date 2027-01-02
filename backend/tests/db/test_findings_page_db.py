"""PRO-198: Findings and conclusions through the real app and Postgres RLS: the typed fields (save, who and when, two
people, hostile text), who can read and write them, where they never show, the page's Accept and Review, and the review
trail.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user).
"""

# ruff: noqa: F811 (tests take the imported ``store`` fixture as an argument)
from __future__ import annotations

import asyncio
import io
import json
import uuid
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.services import findings_page
from backend.tests.db.test_engagements import APP_URL, BASE, ORG_B, _admin, _call, asyncpg, call, pytestmark, seeded  # noqa: F401
from backend.tests.db.test_engagement_signoffs import (  # noqa: F401 - fixtures
    ORG_A,
    add_value_decision,
    audit,
    create,
    events,
    lines,
    post,
    second_member,
    set_item,
    states,
    LINE,
)



@pytest.fixture(autouse=True)
def no_rows_left() -> Any:
    """0067's downgrade is refused while a findings_field row exists, and migration tests downgrade this database."""

    yield
    asyncio.run(_admin("DELETE FROM workpaper_items WHERE kind = 'findings_field'"))


PAGE = "findings_and_conclusions"
HOSTILE = "<script>alert(1)</script> =HYPERLINK(\"x\") \u202e ✓\n\n\ttrailing  "


def fields(engagement: str, token: str = "a_member") -> dict[str, dict[str, Any]]:
    response = call("GET", f"{BASE}/{engagement}/findings-fields", token)
    assert response.status_code == 200, response.text
    return {f["field"]: f for f in response.json()["items"]}


def save(engagement: str, field: str = "conclusions", value: str = "Fine.", base: int = 0,
         token: str = "a_member") -> Any:
    return call("PUT", f"{BASE}/{engagement}/findings-fields/{field}", token, {"value": value, "base_version": base})


def trail(engagement: str, token: str = "a_member") -> dict[str, dict[str, Any]]:
    response = call("GET", f"{BASE}/{engagement}/review-trail", token)
    assert response.status_code == 200, response.text
    return {p["page"]: p for p in response.json()["items"]}


def get(engagement: str, path: str = "", token: str = "a_member") -> Any:
    response = call("GET", f"{BASE}/{engagement}{path}", token)
    assert response.status_code == 200, response.text
    return response.json()


def seen(engagement: str, token: str = "a_member") -> dict[str, Any]:
    """What the page shows, read over the API as the page reads it (the basis before everything else)."""

    basis = get(engagement, "/review-basis", token)["basis"]
    row = get(engagement, token=token)
    settings = row["settings"] or {}
    fields = {f["field"]: f["version"] for f in get(engagement, "/findings-fields", token)["items"]}
    findings = [i["payload"] for i in get(engagement, "/workpaper-items?kind=finding", token)["items"]]
    accepted = [s["target_key"] for s in get(engagement, "/signoffs", token)["items"]
                if s["target_type"] == "calc_line" and any(not p["stale"] for p in s["signatures"])]
    overview = {
        "company_name": row["client_name"] or "", "engagement_name": row["name"],
        "period_start": row["reporting_period_start"] or "", "period_end": row["reporting_period_end"] or "",
        "regulation": settings.get("regulation", ""),
        "methodology": settings.get("methodology", "GHG Protocol Corporate Standard"),
        "assurance_standard": settings.get("assuranceStandard", "ISO 14064-3"),
        "data_scope": settings.get("dataScope", "Scope 1 & 2"),
        "assurance_level": settings.get("assuranceLevel", ""), "materiality": "5",
    }
    return {"basis": basis, "fields": fields, "overview": overview, "accepted": accepted,
            "findings": [{"data_point_id": f["dataPointId"], "label": f["dataPointLabel"],
                          "sentence": f["sentence"], "status": f["status"]} for f in findings]}


def accept(engagement: str, action: str = "sign", token: str = "a_member") -> Any:
    what = {"shown": seen(engagement)} if action == "sign" else {}
    return post(engagement, "page", PAGE, action, token, role="preparer", **what)


def review(engagement: str, token: str = "a_member") -> Any:
    return post(engagement, "page", PAGE, "sign", token, shown=seen(engagement))


def names(people: list[dict[str, Any]] | None) -> list[str]:
    return [p["name"] for p in people or []]


def test_a_field_saves_with_who_and_when_and_reads_back_as_typed() -> None:
    engagement = create()["id"]
    assert fields(engagement) == {}
    made = save(engagement, value=HOSTILE)
    assert made.status_code == 200, made.text
    assert made.json()["version"] == 1 and made.json()["updated_by"] == "member@acme.test"
    assert made.json()["updated_at"] and fields(engagement)["conclusions"]["value"] == HOSTILE
    second = save(engagement, value="Second", base=1, token="a_member_2")
    assert (second.json()["version"], second.json()["updated_by"]) == (2, "Taylor Quinn")
    cleared = save(engagement, value="", base=2)
    assert (cleared.json()["version"], cleared.json()["value"]) == (3, "")


def test_two_people_editing_never_loses_either_text() -> None:
    engagement = create()["id"]
    save(engagement, value="Mine")
    refused = save(engagement, value="Theirs, written over nothing", base=0, token="a_member_2")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "field_changed"
    assert (refused.json()["current"]["value"], refused.json()["current"]["version"]) == ("Mine", 1)
    assert fields(engagement)["conclusions"]["value"] == "Mine"
    # a save whose answer was lost, sent again: no conflict, and who and when do not move
    again = save(engagement, value="Mine", base=0, token="a_member_2")
    assert (again.status_code, again.json()["version"], again.json()["updated_by"]) == (200, 1, "member@acme.test")


def test_racing_first_saves_write_one_and_refuse_the_rest() -> None:
    engagement = create()["id"]

    async def race() -> list[Any]:
        url = f"{BASE}/{engagement}/findings-fields/conclusions"
        return list(await asyncio.gather(
            *[_call("PUT", url, "a_member", {"value": f"v{i}", "base_version": 0}) for i in range(6)]))

    assert sorted(r.status_code for r in asyncio.run(race())) == [200] + [409] * 5


@pytest.mark.parametrize(("typed", "kept"), [
    ("1,234.50", "1234.50"), ("-12", "-12"), ("\u22123.5", "-3.5"), (" 0 ", "0"), ("", ""), ("1,000,000", "1000000"),
])
def test_number_fields_keep_the_number(typed: str, kept: str) -> None:
    engagement = create()["id"]
    response = save(engagement, "corrected_location", typed)
    assert response.status_code == 200, response.text
    assert response.json()["value"] == kept


@pytest.mark.parametrize(("field", "value", "code"), [
    ("uncorrected_market", "1,5", "invalid_number"), ("uncorrected_market", "abc", "invalid_number"),
    ("uncorrected_market", "NaN", "invalid_number"), ("uncorrected_market", "1e9", "invalid_number"),
    ("uncorrected_market", "9" * 31, "invalid_number"), ("uncorrected_market", "١٢", "invalid_number"),
    ("conclusions", "a\u0000b", "invalid_value"), ("conclusions", "x" * 20_001, "value_too_long"),
    ("something_else", "x", "invalid_field"),
])
def test_what_is_refused(field: str, value: str, code: str) -> None:
    engagement = create()["id"]
    response = save(engagement, field, value)
    assert (response.status_code, response.json()) == (422, {"detail": code})
    assert fields(engagement) == {}


def test_the_longest_text_is_kept_whole_and_a_lone_surrogate_is_refused() -> None:
    engagement = create()["id"]
    long = "é" * 20_000
    assert save(engagement, value=long).status_code == 200
    assert fields(engagement)["conclusions"]["value"] == long
    with pytest.raises(findings_page.FieldRefused):
        findings_page.clean_value("conclusions", "\ud800")


def test_other_orgs_viewers_and_archived_engagements() -> None:
    engagement = create()["id"]
    save(engagement)
    for method, path, body in (("GET", "findings-fields", None), ("GET", "review-trail", None),
                               ("PUT", "findings-fields/conclusions", {"value": "x", "base_version": 1})):
        other = call(method, f"{BASE}/{engagement}/{path}", "b_member", body)
        assert (other.status_code, other.json()) == (404, {"detail": "engagement_not_found"}), path
        assert call(method, f"{BASE}/{engagement}/{path}", None, body).status_code == 401, path
    # a provider admin reads and cannot write
    assert fields(engagement, "provider")["conclusions"]["value"] == "Fine."
    assert save(engagement, value="x", base=1, token="provider").status_code == 403
    assert trail(engagement, "provider")
    asyncio.run(_admin("UPDATE engagements SET status = 'archived' WHERE id = $1::uuid", engagement))
    refused = save(engagement, value="x", base=1)
    assert (refused.status_code, refused.json()) == (409, {"detail": "engagement_archived"})
    assert fields(engagement)["conclusions"]["value"] == "Fine."


def test_the_database_keeps_another_org_out_of_the_rows() -> None:
    engagement = create()["id"]
    save(engagement)

    async def as_org(org: uuid.UUID) -> tuple[int, str, int]:
        conn = await asyncpg.connect(APP_URL)
        try:
            await conn.execute("SELECT set_config('app.tenant_id', $1, false)", str(org))
            seen = await conn.fetchval("SELECT count(*) FROM workpaper_items WHERE kind = 'findings_field'")
            changed = await conn.execute(
                "UPDATE workpaper_items SET payload = '{}'::jsonb WHERE kind = 'findings_field'")
            try:
                await conn.execute(
                    "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
                    "VALUES ($1, $2::uuid, 'findings_field', 'limitations', '{}'::jsonb)", ORG_A, engagement)
                inserted = 1
            except asyncpg.exceptions.InsufficientPrivilegeError:
                inserted = 0
            return seen, changed, inserted
        finally:
            await conn.close()

    assert asyncio.run(as_org(ORG_B)) == (0, "UPDATE 0", 0)
    assert fields(engagement)["conclusions"]["value"] == "Fine."


def test_the_text_is_in_the_audit_trail_by_name_only() -> None:
    engagement = create()["id"]
    save(engagement, value="SECRET TEXT")
    [row] = audit("workpaper_item_saved")
    assert "SECRET" not in row["metadata"] and json.loads(row["metadata"])["item_key"] == "conclusions"
    feed = call("GET", f"{BASE}/{engagement}/activity", "a_member").json()
    assert any(i["summary"].endswith("saved changes to Findings and conclusions") for i in feed["items"])
    assert "SECRET" not in json.dumps(feed)


def test_the_fields_show_in_no_list_no_export_and_make_no_other_sign_off_outdated(lines: list[str]) -> None:
    engagement = create()["id"]
    post(engagement)
    post(engagement, "page", "methodology_review")
    post(engagement, "calc_line", LINE)
    save(engagement, value="ONLY ON THIS PAGE")
    assert call("GET", f"{BASE}/{engagement}/workpaper-items", "a_member").json()["items"] == []
    refused = call("GET", f"{BASE}/{engagement}/workpaper-items?kind=findings_field", "a_member")
    assert refused.status_code == 422
    assert call("PUT", f"{BASE}/{engagement}/workpaper-items/findings_field/conclusions", "a_member",
                {"payload": {"value": "around the rules"}}).status_code == 422
    for kind in ("ask", "finding", "examination", "document"):
        assert call("GET", f"{BASE}/{engagement}/workpaper-items?kind={kind}", "a_member").json()["items"] == []
    assert not any(s["stale"] for s in states(engagement).values())
    exported = call("GET", f"{BASE}/{engagement}/export", "a_member")
    assert exported.status_code == 200, exported.text
    book = load_workbook(io.BytesIO(exported.content), read_only=True)
    text = " ".join(str(cell) for sheet in book for row in sheet.iter_rows(values_only=True) for cell in row)
    assert "ONLY ON THIS PAGE" not in text and "findings_field" not in text


def test_accept_and_review_of_the_page(lines: list[str]) -> None:
    engagement = create()["id"]
    first = accept(engagement)
    assert first.status_code == 201 and first.json()["role"] == "preparer", first.text
    assert states(engagement) == {}  # an Accept is not a sign-off
    assert accept(engagement, token="a_member_2").json()["detail"] == "already_signed"
    assert review(engagement, token="a_member_2").status_code == 201
    page = trail(engagement)[PAGE]
    assert names(page["accepted"]) == ["member@acme.test"] and names(page["reviewed"]) == ["Taylor Quinn"]
    assert page["accepted"][0]["mine"] is True and page["reviewed"][0]["mine"] is False

    save(engagement, value="Changed after both")
    page = trail(engagement)[PAGE]
    assert page["accepted"][0]["stale_parts"] == ["conclusions"] == page["reviewed"][0]["stale_parts"]
    assert states(engagement)[("page", PAGE)]["stale_reason"] == "findings and conclusions"
    # an outdated Accept is given again by whoever is there; anyone with write access undoes it
    assert accept(engagement, token="a_member_2").status_code == 201
    assert names(trail(engagement)[PAGE]["accepted"]) == ["Taylor Quinn"]
    assert trail(engagement)[PAGE]["accepted"][0]["stale"] is False
    assert accept(engagement, "cancel").status_code == 201
    assert trail(engagement)[PAGE]["accepted"] == []
    assert accept(engagement, "cancel").json()["detail"] == "not_signed"


def test_a_registered_finding_makes_the_page_outdated_and_not_verification() -> None:
    engagement = create()["id"]
    post(engagement)
    review(engagement)
    set_item(engagement, "finding", "FND-1", {"id": "FND-1", "sentence": "x"})
    assert states(engagement)[("page", PAGE)]["stale_parts"] == ["findings"]
    assert states(engagement)[("page", "verification")]["stale"] is False


def test_only_this_page_and_documents_have_an_accept() -> None:
    engagement = create()["id"]
    for key in ("verification", "methodology_review"):
        assert post(engagement, "page", key, role="preparer").json() == {"detail": "invalid_role"}
    assert accept(engagement, token="b_member").status_code == 404
    assert accept(engagement, token="provider").status_code == 403


def test_the_review_trail_lists_each_person_once_on_each_page(lines: list[str]) -> None:
    engagement = create()["id"]
    empty = trail(engagement)
    assert list(empty) == ["supporting_documents", "methodology_review", "verification", PAGE]
    assert empty["methodology_review"]["accepted"] is None
    assert all(p["reviewed"] == [] and p["accepted"] in (None, []) for p in empty.values())

    post(engagement, "page", "methodology_review")
    post(engagement, "calc_line", LINE)
    post(engagement, "page", "verification")
    post(engagement, "verification_block", "scope1")
    post(engagement, "verification_block", "scope1", token="a_member_2")
    got = trail(engagement)
    assert names(got["methodology_review"]["reviewed"]) == ["member@acme.test"]
    assert names(got["verification"]["accepted"]) == ["member@acme.test"]
    assert names(got["verification"]["reviewed"]) == ["member@acme.test", "Taylor Quinn"]
    latest = states(engagement)[("verification_block", "scope1")]["signatures"][0]["at"]
    assert got["verification"]["reviewed"][0]["at"] == latest  # each person's latest date
    assert got["supporting_documents"] == {"page": "supporting_documents", "accepted": [], "reviewed": []}

    add_value_decision(engagement, __import__("datetime").datetime.now(__import__("datetime").timezone.utc))
    got = trail(engagement)
    assert all(p["stale"] and p["stale_reason"] == "values" for p in got["verification"]["reviewed"])
    assert got["methodology_review"]["reviewed"][0]["stale"] is False
