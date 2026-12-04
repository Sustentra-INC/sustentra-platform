"""BE-11n on the 500-document engagement of MVP-160, through the real app and Postgres (``app_user``, RLS on): a preview
saves nothing (no row, no audit event), runs the engine only as often as it must, and costs a small multiple of a normal
recalculation.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user); skipped locally without them."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from backend.app.services import evidence_cache
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.db import _evidence_scale as scale

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set"
)
DOCUMENTS = 500
MAX_TIMES_A_RECALCULATION = 6  # cold: the answer it starts from, one engine run per change, and the line worked once


@pytest.fixture(scope="module")
def get() -> Iterator[Callable[..., Any]]:
    with scale.wired_app(APP_URL or "") as client:
        yield client


@pytest.fixture(scope="module")
def engagement(get: Callable[..., Any]) -> str:
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    return scale.seed(ADMIN_URL or "", DOCUMENTS)


def stored(sql: str) -> int:
    return int(scale.run_admin(ADMIN_URL or "", sql)[0][0])


def counts() -> tuple[int, int]:
    return (stored("SELECT count(*) FROM workpaper_items WHERE kind = 'calc_line'"),
            stored("SELECT count(*) FROM audit_logs WHERE event_type = 'calc_line_decision'"))


def cold() -> None:
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()


def test_a_preview_on_500_documents_saves_nothing_and_costs_a_few_recalculations(
        get: Callable[..., Any], engagement: str, monkeypatch: pytest.MonkeyPatch) -> None:
    base = f"/api/v1/engagements/{engagement}"
    line = f"{base}/recalculation/lines/{scale.GAS_LINE}"
    shown = get(f"{line}/trace")
    assert shown.status_code == 200, shown.text[:300]
    activity = shown.json()["trace"]["inputs"]["activity.total"]
    unit = activity["recomputed"]["unit"]
    body = {"changes": [{"target": "input", "id": "activity.total", "side": "recomputed", "action": "edit",
                         "value": activity["recomputed"]["value"] * 2, "unit": unit, "reason": "Second meter"}]}

    runs: list[int] = []
    real = EngagementRecalculationService.recalculate

    def counting(self: Any, *args: Any, **kwargs: Any) -> Any:
        runs.append(1)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(EngagementRecalculationService, "recalculate", counting)
    before = counts()

    cold()
    started = time.perf_counter()
    plain = get(f"{base}/recalculation")
    recalculation_s = time.perf_counter() - started
    assert plain.status_code == 200 and len(runs) == 1  # the normal recalculation: one engine run
    runs.clear()

    cold()
    started = time.perf_counter()
    first = get(f"{line}/preview", scale.TOKEN, body)
    cold_s = time.perf_counter() - started
    assert first.status_code == 200, first.text[:300]
    assert len(runs) == 3  # the answer it starts from, the move checked on the line, the line worked with it
    runs.clear()

    started = time.perf_counter()
    warm = get(f"{line}/preview", scale.TOKEN, body)  # the starting answer is kept: only the line is worked again
    warm_s = time.perf_counter() - started
    assert warm.status_code == 200 and len(runs) == 2
    assert cold_s < MAX_TIMES_A_RECALCULATION * recalculation_s, (cold_s, recalculation_s)
    print(f"500 documents: recalculation {recalculation_s:.2f}s, preview cold {cold_s:.2f}s, warm {warm_s:.2f}s")

    data = warm.json()
    assert data["preview"] is True and data["persisted"] is False
    assert data["after"]["line_total_co2e_t"] == pytest.approx(2 * data["before"]["line_total_co2e_t"], rel=1e-12)
    assert counts() == before  # no decision row, no audit event
    assert get(f"{base}/recalculation").json()["scope_totals"] == plain.json()["scope_totals"]  # nothing moved


def test_a_five_change_preview_stays_within_its_budget(get: Callable[..., Any], engagement: str) -> None:
    """Five changes (the most a request takes) is five engine runs plus the line worked once, over 500 documents."""

    base = f"/api/v1/engagements/{engagement}"
    line = f"{base}/recalculation/lines/{scale.GAS_LINE}"
    shown = get(f"{line}/trace").json()["trace"]
    activity = shown["inputs"]["activity.total"]
    rows = activity.get("rows") or []
    changes = [{"target": "input", "id": f"activity.total/{r['id']}", "side": "recomputed", "action": "edit",
                "value": float(r["recomputed"]["value"]) * 2, "unit": activity["recomputed"]["unit"], "reason": "x"}
               for r in rows[:5]]
    assert len(changes) == 5
    before = counts()
    cold()
    started = time.perf_counter()
    plain = get(f"{base}/recalculation")
    recalculation_s = time.perf_counter() - started
    started = time.perf_counter()
    answer = get(f"{line}/preview", scale.TOKEN, {"changes": changes})
    five_s = time.perf_counter() - started
    assert answer.status_code == 200, answer.text[:300]
    print(f"500 documents: recalculation {recalculation_s:.2f}s, five-change preview {five_s:.2f}s")
    assert five_s < 12 * recalculation_s, (five_s, recalculation_s)  # N + 2 runs, never more
    assert counts() == before and plain.status_code == 200
