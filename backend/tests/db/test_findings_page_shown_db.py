# ruff: noqa: F811
"""PRO-198: a sign-off of Findings and conclusions covers what the signer's page showed. Real app, Postgres and RLS;
fictional data only."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.api import recalculation
from backend.tests.db import test_record_reference_facility_db as real
from backend.tests.db.test_document_record_db import seeded, store  # noqa: F401
from backend.tests.db.test_engagement_signoffs import (  # noqa: F401
    LINE,
    actions,
    add_value_decision,
    create,
    lines,
    post,
    second_member,
    set_item,
    states,
)
from backend.tests.db.test_engagements import BASE, _admin, call, pytestmark  # noqa: F401
from backend.tests.db.test_findings_page_db import (  # noqa: F401
    PAGE,
    accept,
    get,
    no_rows_left,
    review,
    save,
    seen,
    trail,
)
from backend.tests.db.test_record_facility_lines_review_db import FACILITIES, bill
from backend.tests.db.test_signoff_figure_db import shown  # noqa: F401

FINDING = {"id": "F1", "dataPointId": "vr:s1-stationary", "dataPointLabel": "Stationary combustion",
           "sentence": "Gas is overstated.", "cause": "meter", "magnitude": "3", "status": "Open"}


def sign(engagement: str, role: str, what: dict[str, Any], token: str = "a_member") -> Any:
    return post(engagement, "page", PAGE, "sign", token, role=role, shown=what)


def patch(engagement: str, **settings: Any) -> None:
    now = get(engagement)["settings"]
    response = call("PATCH", f"{BASE}/{engagement}", "a_member", {"settings": {**now, **settings}})
    assert response.status_code == 200, response.text


def refused(response: Any, fields: list[str] | None = None) -> None:
    assert (response.status_code, response.json()) == (409, {"detail": "page_changed", "fields": fields or []}), \
        response.text


def put_finding(engagement: str, **changes: Any) -> None:
    response = call("PUT", f"{BASE}/{engagement}/workpaper-items/finding/F1", "a_member",
                    {"payload": {**FINDING, **changes}})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("role", ["preparer", "reviewer"])
def test_what_another_person_saved_since_is_never_signed(role: str) -> None:
    engagement = create()["id"]
    assert save(engagement, value="What A read").status_code == 200
    stale_page = seen(engagement)
    assert save(engagement, value="What B wrote", base=1, token="a_member_2").status_code == 200
    refused(sign(engagement, role, stale_page), ["conclusions"])
    assert actions(engagement) == []
    assert sign(engagement, role, seen(engagement)).status_code == 201
    assert actions(engagement) == ["signed"]


@pytest.mark.parametrize("role", ["preparer", "reviewer"])
def test_a_sign_off_of_this_page_must_say_what_was_on_screen(role: str) -> None:
    engagement = create()["id"]
    save(engagement)
    nothing = post(engagement, "page", PAGE, role=role)
    assert (nothing.status_code, nothing.json()) == (422, {"detail": "shown_required"})
    what = seen(engagement)
    unknown = sign(engagement, role, {**what, "fields": {**what["fields"], "conclusion": 1}})
    assert (unknown.status_code, unknown.json()) == (422, {"detail": "invalid_shown"})
    assert actions(engagement) == []
    assert sign(engagement, role, what).status_code == 201
    assert post(engagement, "page", PAGE, "cancel", role=role).status_code == 201  # taking it back names nothing


def test_the_other_targets_need_no_shown_and_ignore_one(lines: list[str], shown: dict) -> None:
    engagement = create()["id"]
    for target in (("page", "verification"), ("page", "methodology_review"), ("verification_block", "scope1"),
                   ("calc_line", LINE)):
        assert post(engagement, *target).status_code == 201
        assert post(engagement, *target, "cancel").status_code == 201
        other = {"basis": "", "fields": {"nothing": 1}, "overview": {}, "findings": [], "accepted": []}
        assert post(engagement, *target, shown=other).status_code == 201


def test_one_recalculation_answers_a_whole_request(lines: list[str], shown: dict,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    engagement = create()["id"]
    assert post(engagement, "calc_line", LINE).status_code == 201
    run, asked = recalculation.run_recalculation, []

    async def counted(*args: Any, **kwargs: Any) -> Any:
        asked.append(1)
        return await run(*args, **kwargs)

    for role in ("preparer", "reviewer"):
        what = seen(engagement)
        with monkeypatch.context() as counting:
            counting.setattr(recalculation, "run_recalculation", counted)
            assert sign(engagement, role, what).status_code == 201
            assert len(asked) == 1
            asked.clear()
    with monkeypatch.context() as counting:
        counting.setattr(recalculation, "run_recalculation", counted)
        page = trail(engagement)[PAGE]
        assert [page["accepted"][0]["stale"], page["reviewed"][0]["stale"]] == [False, False]
        assert len(asked) == 1
        asked.clear()
        shown[LINE] = 28.818  # the next request works it out again
        assert trail(engagement)[PAGE]["accepted"][0]["stale_parts"] == ["lines"]
        assert len(asked) == 1


def test_an_accepted_line_stays_accepted_here_when_only_another_line_changes(lines: list[str], shown: dict) -> None:
    """A line is signed on its own inputs (PR 724): this page counts it as accepted by the same rule as the list of
    sign-offs it is drawn from, and a change of another line outdates the page for that change alone."""

    engagement = create()["id"]
    assert post(engagement, "calc_line", LINE).status_code == 201
    set_item(engagement, "calc_line", "other-1", {"line_key": "s2:electricity:F1", "target": "x", "target_id": "y"})
    what = seen(engagement)
    assert what["accepted"] == [LINE]
    assert sign(engagement, "preparer", what).status_code == 201
    set_item(engagement, "calc_line", "own-1", {"line_key": LINE, "target": "x", "target_id": "y"})
    what = seen(engagement)
    assert what["accepted"] == []
    assert sign(engagement, "reviewer", what).status_code == 201


def test_setup_findings_and_values_changed_since_the_page_was_read_are_refused() -> None:
    engagement = create()["id"]
    changes = [
        lambda: patch(engagement, regulation="SB 253"),
        lambda: put_finding(engagement),
        lambda: put_finding(engagement, sentence="Gas is understated."),
        lambda: add_value_decision(engagement, __import__("datetime").datetime.now(__import__("datetime").UTC)),
    ]
    for change in changes:
        old = seen(engagement)
        change()
        refused(sign(engagement, "preparer", old))
    assert actions(engagement) == []
    assert sign(engagement, "preparer", seen(engagement)).status_code == 201


def test_a_line_shown_accepted_must_still_be_accepted_and_show_the_same_figure(lines: list[str], shown: dict) -> None:
    engagement = create()["id"]
    assert post(engagement, "calc_line", LINE).status_code == 201
    old = seen(engagement)
    assert old["accepted"] == [LINE]
    shown[LINE] = 28.818  # the figure moves with no input changing
    refused(sign(engagement, "preparer", old))
    shown[LINE] = 41.547
    assert post(engagement, "calc_line", LINE, "cancel").status_code == 201
    refused(sign(engagement, "reviewer", old))
    assert sign(engagement, "reviewer", seen(engagement)).status_code == 201


def outdated(engagement: str) -> list[list[str]]:
    page = trail(engagement)[PAGE]
    return [page["accepted"][0]["stale_parts"], page["reviewed"][0]["stale_parts"]]


def signed_both() -> str:
    engagement = create()["id"]
    put_finding(engagement)
    assert accept(engagement).status_code == 201
    assert review(engagement).status_code == 201
    assert outdated(engagement) == [[], []]
    return str(engagement)


def set_data_scope(engagement: str, value: str) -> None:
    asyncio.run(_admin("UPDATE engagements SET settings = settings || jsonb_build_object('dataScope', $2::text) "
                       "WHERE id = $1::uuid", engagement, value))


@pytest.mark.parametrize(("change", "part"), [
    ({"client_name": "Acme Foods Holdings"}, "settings"), ({"name": "Another name"}, "settings"),
    ({"reporting_period_end": "2024-11-30"}, "settings"),
    *[({"settings": {key: value}}, "settings") for key, value in (
        ("regulation", "SB 253"), ("methodology", "Another"), ("assuranceStandard", "ISAE 3410"),
        ("dataScope", "Scope 1"), ("assuranceLevel", "Reasonable assurance"))],
], ids=["company", "engagement", "period", "regulation", "methodology", "standard", "scope", "level"])
def test_what_the_overview_shows_outdates_accept_and_review(change: dict[str, Any], part: str) -> None:
    engagement = signed_both()
    if "dataScope" in change.get("settings", {}):  # only an older engagement has another stored
        set_data_scope(engagement, change["settings"]["dataScope"])
    elif "settings" in change:
        patch(engagement, **change["settings"])
    else:
        assert call("PATCH", f"{BASE}/{engagement}", "a_member", change).status_code == 200
    assert outdated(engagement) == [[part], [part]]


def test_saving_a_default_the_overview_already_showed_outdates_nothing() -> None:
    engagement = signed_both()
    patch(engagement, methodology="GHG Protocol Corporate Standard", assuranceStandard="ISO 14064-3",
          dataScope="Scope 1 & 2")
    assert outdated(engagement) == [[], []]


def test_an_accepted_line_outdates_accept_and_review_and_so_does_its_undo(lines: list[str], shown: dict) -> None:
    engagement = signed_both()
    assert post(engagement, "calc_line", LINE).status_code == 201
    assert outdated(engagement) == [["lines"], ["lines"]]
    assert accept(engagement).status_code == 201 and review(engagement).status_code == 201
    assert outdated(engagement) == [[], []]
    assert post(engagement, "calc_line", LINE, "cancel").status_code == 201
    assert outdated(engagement) == [["lines"], ["lines"]]


def test_what_the_page_does_not_show_outdates_nothing() -> None:
    engagement = signed_both()
    put_finding(engagement, cause="another cause", magnitude="9", withClientSince="2026-01-01")
    response = call("PUT", f"{BASE}/{engagement}/workpaper-items/document/doc-9", "a_member",
                    {"payload": {"documentId": "doc-9", "note": "read me", "notes": [{"id": "n1", "text": "a note"}]}})
    assert response.status_code == 200, response.text
    assert outdated(engagement) == [[], []]
    set_item(engagement, "document", "doc-9", {"documentId": "doc-9", "disposition": "withdrawn",
                                              "notes": [{"id": "n1", "text": "a note"}]})
    assert outdated(engagement) == [["documents"], ["documents"]]


def test_undoing_the_second_accept_leaves_none() -> None:
    engagement = create()["id"]
    assert accept(engagement).status_code == 201
    save(engagement, value="Changed")
    assert accept(engagement, token="a_member_2").status_code == 201
    undone = accept(engagement, "cancel", token="a_member_2")
    assert undone.status_code == 201, undone.text
    assert (undone.json()["signed"], undone.json()["by"], undone.json()["signatures"]) == (False, None, [])
    assert trail(engagement)[PAGE]["accepted"] == []


def test_a_persons_saves_of_one_field_show_as_one_activity_entry() -> None:
    engagement = create()["id"]
    for version, value in enumerate(("a", "ab", "abc")):
        assert save(engagement, value=value, base=version).status_code == 200
    assert save(engagement, "limitations", "x").status_code == 200
    assert save(engagement, value="abcd", base=3, token="a_member_2").status_code == 200
    items = [i for i in get(engagement, "/activity")["items"] if "Findings and conclusions" in i["summary"]]
    assert [i.get("count", 1) for i in items] == [1, 1, 3]
    kept = asyncio.run(_admin("SELECT count(*) AS n FROM audit_logs WHERE event_type = 'workpaper_item_saved'"))
    assert kept[0]["n"] >= 5


def test_the_basis_of_real_documents_holds_still_until_something_changes(store: Any,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """The figures come from the engine itself here: two reads of one state give one fingerprint."""

    monkeypatch.setattr(real, "FACILITIES", FACILITIES)
    engagement = real.set_up(store, bill("Toledo Plant"))
    first = seen(engagement)
    assert get(engagement, "/recalculation")["documents_considered"] >= 1
    get(engagement, "/evidence-tree")
    assert get(engagement, "/review-basis")["basis"] == first["basis"]
    assert sign(engagement, "preparer", first).status_code == 201
    old = seen(engagement)
    patch(engagement, materialityThreshold="4%")
    refused(sign(engagement, "reviewer", old))


def test_another_orgs_page_has_no_basis_and_a_failed_run_signs_nothing(lines: list[str], shown: dict,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    engagement = create()["id"]
    assert call("GET", f"{BASE}/{engagement}/review-basis", "b_member").status_code == 404
    old = seen(engagement)

    async def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("no figures")

    monkeypatch.setattr(recalculation, "run_recalculation", broken)
    response = sign(engagement, "preparer", old)
    assert (response.status_code, response.json()) == (503, {"detail": "figure_unavailable"})
    assert actions(engagement) == [] and states(engagement) == {}
