# ruff: noqa: F811
"""Open flag 356: a deploy can move a signed line's figure with no input changing. The signature keeps the figure it was
given on, and reads as changed after sign-off when the line no longer shows that figure. Real app, Postgres and RLS;
fictional data only."""

from __future__ import annotations

import asyncio
import time
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.app.services import evidence_cache, signoff_service
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.db import test_record_reference_facility_db as shared
from backend.tests.db.test_record_facility_lines_review_db import FACILITIES, bill
from backend.tests.db.test_document_record_db import seeded, store  # noqa: F401
from backend.tests.db.test_engagement_signoffs import (  # noqa: F401
    LINE,
    actions,
    create,
    lines,
    post,
    second_member,
    stale_of,
)
from backend.tests.db.test_engagements import BASE, _admin, _call, call, pytestmark  # noqa: F401


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> dict[str, float | None]:
    """The figure each line shows, as one recalculation answers it (the engine is not under test here)."""

    figures: dict[str, float | None] = {LINE: 41.547}

    async def run(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"calculation_lines": [{"key": key, "results": None if t is None else {"total_co2e_t": t}}
                                      for key, t in figures.items()]}

    monkeypatch.setattr(recalculation_api, "run_recalculation", run)
    return figures


def read(engagement: str) -> dict[str, Any]:
    return stale_of(engagement, "calc_line", LINE)


@pytest.mark.parametrize("now", [28.818, None], ids=["another_figure", "no_figure"])
def test_a_signed_line_whose_figure_moved_reads_as_changed_since(lines: list[str], shown: dict, now: Any) -> None:
    engagement = create()["id"]
    assert post(engagement, "calc_line", LINE).status_code == 201
    assert read(engagement)["stale"] is False
    shown[LINE] = now
    state = read(engagement)
    assert state["signed"] is True and state["stale"] is True
    assert (state["stale_parts"], state["stale_reason"]) == (["lines"], "calculation lines")
    again = post(engagement, "calc_line", LINE)
    assert again.status_code == 201 and again.json()["stale"] is False
    assert actions(engagement) == ["signed", "cancelled", "signed"]


@pytest.mark.parametrize("now", [41.547, 41.547 + 1e-12, 41.5499], ids=["same", "residue", "same_as_shown"])
def test_a_signed_line_that_shows_the_same_figure_stays_signed(lines: list[str], shown: dict, now: float) -> None:
    engagement = create()["id"]
    post(engagement, "calc_line", LINE)
    shown[LINE] = now
    assert read(engagement)["stale"] is False
    assert post(engagement, "calc_line", LINE).json()["detail"] == "already_signed"


def test_a_figure_on_the_edge_of_a_rounding_step_is_not_a_change(lines: list[str], shown: dict) -> None:
    engagement = create()["id"]
    shown[LINE] = 41.545
    post(engagement, "calc_line", LINE)
    shown[LINE] = 41.545 + 1e-11
    assert read(engagement)["stale"] is False


def test_another_person_takes_over_a_line_whose_figure_moved(lines: list[str], shown: dict) -> None:
    engagement = create()["id"]
    post(engagement, "calc_line", LINE)
    assert post(engagement, "calc_line", LINE, token="a_member_2").status_code == 409
    shown[LINE] = 28.818
    assert post(engagement, "calc_line", LINE, token="a_member_2").status_code == 201


def test_a_signature_stored_without_a_figure_reads_as_it_did(lines: list[str], shown: dict,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    engagement = create()["id"]
    with monkeypatch.context() as before:  # as signed before the figure was kept
        before.setattr(signoff_service, "_stored_form", lambda now: {
            k: v for k, v in now.items() if k not in (signoff_service.LINE_SCOPE, signoff_service.FIGURE)})
        post(engagement, "calc_line", LINE)
    stored = asyncio.run(_admin("SELECT basis ? 'figure' AS kept FROM engagement_signoffs WHERE target_type = 'calc_line'"))
    assert [row["kept"] for row in stored] == [False]
    shown[LINE] = 28.818
    assert read(engagement)["stale"] is False


def failing(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("no figures")

    monkeypatch.setattr(recalculation_api, "run_recalculation", broken)


def test_a_run_that_fails_calls_no_signed_line_current(lines: list[str], shown: dict,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    engagement = create()["id"]
    post(engagement, "calc_line", LINE)
    with monkeypatch.context() as broken:
        failing(broken)
        state = read(engagement)
        assert state["signed"] is True and (state["stale_parts"], state["stale_reason"]) == (["lines"], "calculation lines")
        for token in ("a_member", "a_member_2"):  # the holder's "Sign again" and another person taking it over
            refused = post(engagement, "calc_line", LINE, token=token)
            assert (refused.status_code, refused.json()) == (503, {"detail": "figure_unavailable"})
        assert actions(engagement) == ["signed"]
    assert read(engagement)["stale"] is False


def test_a_run_that_fails_takes_no_new_signature_and_lets_one_be_cancelled(
        lines: list[str], shown: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    engagement = create()["id"]
    post(engagement, "calc_line", LINE)
    failing(monkeypatch)
    assert post(engagement, "calc_line", "s2:electricity:F1").status_code == 503
    gone = post(engagement, "calc_line", LINE, action="cancel")
    assert gone.status_code == 201 and (gone.json()["signed"], gone.json()["stale"]) == (False, False)
    assert actions(engagement) == ["signed", "cancelled"]


@pytest.mark.parametrize("blocked", ["period_blocked", "gwp_blocked"])
def test_a_run_that_shows_no_figures_calls_no_signed_line_current(
        lines: list[str], shown: dict, monkeypatch: pytest.MonkeyPatch, blocked: str) -> None:
    engagement = create()["id"]
    post(engagement, "calc_line", LINE)

    async def nothing(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {blocked: "not set", "calculation_lines": []}

    monkeypatch.setattr(recalculation_api, "run_recalculation", nothing)
    assert read(engagement)["stale_parts"] == ["lines"]


@pytest.mark.parametrize(("signed", "now", "changed"), [
    # the panel writes two decimals by toFixed (105.125 reads 105.13), the list one (105.75 reads 105.8)
    (105.125, 105.1246, True), (105.7499999, 105.75, True), (105.755, 105.7556, True), (105.755, 105.7546, False),
    (3.255, 3.2546, False), (1.005, 1.0046, False),
    # below 1 t the browser's number format: 0.0012345 reads 0.001235
    (0.0012345, 0.001235, False), (0.0012345, 0.0012344, True),
])
def test_a_figure_on_half_a_step_is_read_as_the_screen_writes_it(lines: list[str], shown: dict, signed: float,
                                                                 now: float, changed: bool) -> None:
    engagement = create()["id"]
    shown[LINE] = signed
    post(engagement, "calc_line", LINE)
    shown[LINE] = now
    assert read(engagement)["stale"] is changed


@pytest.mark.parametrize(("signed", "now"), [
    (12_345_678.0, 12_345_678.01), (12_345_678.0, 12_345_677.99), (987_654_321.25, 987_654_321.26),  # over 10 million t
    (41.547, 41.557), (0.0012, 0.0048), (0.0012, 0.001201), (0.25, 0.2501), (0.0000012, 0.0000013), (0.5, 0.51),
])
def test_a_small_or_large_figure_that_moved_reads_as_changed(lines: list[str], shown: dict, signed: float,
                                                             now: float) -> None:
    engagement = create()["id"]
    shown[LINE] = signed
    post(engagement, "calc_line", LINE)
    shown[LINE] = now
    assert read(engagement)["stale_parts"] == ["lines"]


@pytest.mark.parametrize(("signed", "now"), [
    (12_345_678.905, 12_345_678.905 + 4e-9), (987_654_321.125, 987_654_321.125 + 3e-7),
    (0.0012345, 0.0012345 + 4e-19), (0.25005, 0.25005 + 1e-16), (0.0012, 0.00120001), (1.0, 1.0 - 1e-15),
    (0.0, 1e-17),
])
def test_float_noise_on_a_small_or_large_figure_is_not_a_change(lines: list[str], shown: dict, signed: float,
                                                                now: float) -> None:
    engagement = create()["id"]
    shown[LINE] = signed
    post(engagement, "calc_line", LINE)
    shown[LINE] = now
    assert read(engagement)["stale"] is False


def test_the_real_run_is_what_is_kept_and_compared(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real engine and line keys: the signature keeps the total Results answers, and a run that then answers
    another one (as after a deploy) makes it read as changed."""

    monkeypatch.setattr(shared, "FACILITIES", FACILITIES)
    engagement = shared.set_up(store, bill("Toledo Plant"))
    shared.accept(engagement)
    results = call("GET", f"{BASE}/{engagement}/recalculation", "a_member")
    assert results.status_code == 200, results.text
    (line,) = [ln for ln in results.json()["calculation_lines"] if (ln["results"] or {}).get("total_co2e_t")]
    total = line["results"]["total_co2e_t"]
    assert post(engagement, "calc_line", line["key"]).status_code == 201
    (kept,) = asyncio.run(_admin("SELECT basis ->> 'figure' AS figure FROM engagement_signoffs"))
    assert float(kept["figure"]) == total
    assert stale_of(engagement, "calc_line", line["key"])["stale"] is False

    real = EngagementRecalculationService.recalculate

    def moved(self: Any, *args: Any, **kwargs: Any) -> Any:
        answer = real(self, *args, **kwargs)
        for found in answer["calculation_lines"]:
            if found["results"]:
                found["results"]["total_co2e_t"] *= 28.818 / 41.547
        return answer

    monkeypatch.setattr(EngagementRecalculationService, "recalculate", moved)
    evidence_cache.RECALCULATION.clear()  # a deploy starts a new process
    assert stale_of(engagement, "calc_line", line["key"])["stale_parts"] == ["lines"]


def test_results_the_list_and_the_export_share_one_run_and_never_an_older_one(
        store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shared, "FACILITIES", FACILITIES)
    engagement = shared.set_up(store, bill("Toledo Plant"))
    shared.accept(engagement)
    results = call("GET", f"{BASE}/{engagement}/recalculation", "a_member").json()
    (line,) = [ln for ln in results["calculation_lines"] if (ln["results"] or {}).get("total_co2e_t")]
    assert post(engagement, "calc_line", line["key"]).status_code == 201

    runs: list[float] = []
    real = EngagementRecalculationService.recalculate

    def counted(self: Any, *args: Any, **kwargs: Any) -> Any:
        runs.append(1)
        time.sleep(0.2)  # long enough for the other request to arrive while this one works
        return real(self, *args, **kwargs)

    async def stamped(self: Any, db: Any, engagement: dict, *, fresh: bool = False) -> str | None:
        """The real stamp: the in-memory stores of this test give none of their own, so nothing would be kept."""

        return await evidence_cache.stamp(
            db, engagement, SimpleNamespace(documents_stamp=lambda _: repr(store.documents)),
            SimpleNamespace(extraction_stamp=lambda _: repr(store.results)),
            SimpleNamespace(engagement_stamp=lambda _: ""), fresh=fresh)

    monkeypatch.setattr(EngagementRecalculationService, "cache_stamp", stamped)
    monkeypatch.setattr(EngagementRecalculationService, "recalculate", counted)

    async def together() -> list[Any]:
        return list(await asyncio.gather(_call("GET", f"{BASE}/{engagement}/recalculation", "a_member"),
                                         _call("GET", f"{BASE}/{engagement}/signoffs", "a_member")))

    evidence_cache.RECALCULATION.clear()
    assert [r.status_code for r in asyncio.run(together())] == [200, 200]
    assert len(runs) == 1

    evidence_cache.RECALCULATION.clear()
    runs.clear()
    exported = call("GET", f"{BASE}/{engagement}/export", "a_member")
    assert exported.status_code == 200, exported.text
    assert len(runs) == 1

    # a change after the kept run: the next read works it out again
    changed = call("PATCH", f"{BASE}/{engagement}", "a_member", {"reporting_period_end": "2025-11-30"})
    assert changed.status_code == 200, changed.text
    runs.clear()
    asyncio.run(together())
    assert len(runs) == 1


def test_a_line_cannot_be_signed_while_the_run_shows_no_figures(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A signature then would hold no figure, and read current once one appeared."""

    monkeypatch.setattr(shared, "FACILITIES", FACILITIES)
    engagement = shared.set_up(store, bill("Toledo Plant"))
    shared.accept(engagement)
    results = call("GET", f"{BASE}/{engagement}/recalculation", "a_member")
    (line,) = [ln for ln in results.json()["calculation_lines"] if (ln["results"] or {}).get("total_co2e_t")]
    period = "UPDATE engagements SET reporting_period_start = $2, reporting_period_end = $3 WHERE id = $1::uuid"
    asyncio.run(_admin(period, engagement, None, None))  # an engagement stored without a period
    refused = post(engagement, "calc_line", line["key"])
    assert (refused.status_code, refused.json()) == (503, {"detail": "figure_unavailable"})
    asyncio.run(_admin(period, engagement, date(2025, 1, 1), date(2025, 12, 31)))
    assert post(engagement, "calc_line", line["key"]).status_code == 201
