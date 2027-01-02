# ruff: noqa: F811
"""Open flag 356: a deploy can move a signed line's figure with no input changing. The signature keeps the figure it was
given on, and reads as changed after sign-off when the line no longer shows that figure. Real app, Postgres and RLS;
fictional data only."""

from __future__ import annotations

import asyncio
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
from backend.tests.db.test_engagements import BASE, _admin, call, pytestmark  # noqa: F401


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
        async def none(*args: Any, **kwargs: Any) -> None:
            return None

        before.setattr(signoff_service, "line_figures", none)
        post(engagement, "calc_line", LINE)
    stored = asyncio.run(_admin("SELECT basis ? 'figure' AS kept FROM engagement_signoffs WHERE target_type = 'calc_line'"))
    assert [row["kept"] for row in stored] == [False]
    shown[LINE] = 28.818
    assert read(engagement)["stale"] is False


def test_a_run_that_fails_leaves_the_list_readable(lines: list[str], shown: dict,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    engagement = create()["id"]
    post(engagement, "calc_line", LINE)

    async def broken(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("no figures")

    monkeypatch.setattr(recalculation_api, "run_recalculation", broken)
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
