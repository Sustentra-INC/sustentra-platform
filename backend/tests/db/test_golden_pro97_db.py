"""PRO-97 golden snapshots of the Halvorsen test world (see ``pro97_golden_support`` and ``_halvorsen_world``).

The world is built once, through the real app on Postgres, with its bills placed by hand: then it is read with no
consolidation approach and again under each approach. Its facilities sit on two grid regions (CAMX, NWPP). Fresno is
at 100%, Reno is a 40% joint venture and Boise is at 0%.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterator
from typing import Any

import pytest

from backend.app.core.config import get_settings
from backend.app.services import calculation_lines as cl
from backend.tests.conftest import one_line_per_facility
from backend.tests import pro97_golden_support as golden
from backend.tests.db import _halvorsen_world as halvorsen

pytest.importorskip("asyncpg")
pytest.importorskip("httpx")

pytestmark = pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") and os.environ.get("TEST_APP_DATABASE_URL")),
    reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set",
)

_PLANNED = cl.planned_lines  # as the product has it, before ``world`` patches it for this module

SHARES = {"F-FRESNO": {"sharePct": 100}, "F-RENO": {"sharePct": 40, "jointVenturePct": 40}, "F-BOISE": {"sharePct": 0}}
SETUP: dict[str, Any] = {**halvorsen.SETUP,
                         "facilities": [{**f, **SHARES[f["facilityId"]]} for f in halvorsen.SETUP["facilities"]]}
ACCEPTED = tuple(approach for _, approach in golden.APPROACHES if approach)
# Single-facility bills a reviewer places by hand, so every facility line carries figures.
HAND_PLACED = {"EDGE_out_of_period_FresnoDC_Gas_2024-11.pdf": "F-FRESNO", "BoiseDepot_Gas_2025-04_05_06_bundled.pdf": "F-BOISE",
               "BoiseDepot_Electricity_kWh_2025.csv": "F-BOISE",
               "EDGE_crosses_year_end_RenoPlant_Electric_2024-12-15_to_2025-01-14.pdf": "F-RENO"}


@pytest.fixture(scope="module")
def world() -> Iterator[dict[str, Any]]:
    """No AI and no Textract, whatever the environment has."""

    patch = pytest.MonkeyPatch()
    for name in ("ANTHROPIC_API_KEY", "AI_API_KEY"):
        patch.delenv(name, raising=False)
    one_line_per_facility(patch)  # the expectations here are of one line per facility
    patch.setenv("AI_SUGGESTIONS_ENABLED", "false")
    patch.setenv("TEXTRACT_ENABLED", "false")
    get_settings.cache_clear()
    try:
        yield halvorsen.build_world(HAND_PLACED, approaches=ACCEPTED, setup=SETUP)
    finally:
        patch.undo()
        get_settings.cache_clear()


@pytest.fixture(scope="module")
def company_wide(world: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """The same world under the product's default (PRO-97): one Company-wide line per fuel and energy type."""

    patch = pytest.MonkeyPatch()
    for name in ("ANTHROPIC_API_KEY", "AI_API_KEY"):
        patch.delenv(name, raising=False)
    patch.setenv("AI_SUGGESTIONS_ENABLED", "false")
    patch.setenv("TEXTRACT_ENABLED", "false")
    patch.setattr(cl, "planned_lines", _PLANNED)
    get_settings.cache_clear()
    try:
        yield halvorsen.build_world(HAND_PLACED, approaches=ACCEPTED, setup=SETUP)
    finally:
        patch.undo()
        get_settings.cache_clear()


@pytest.mark.parametrize(("short", "approach"), golden.APPROACHES)
def test_company_wide_lines_give_the_same_totals(world: dict[str, Any], company_wide: dict[str, Any], short: str,
                                                 approach: str | None) -> None:
    def read(built: dict[str, Any]) -> dict[str, Any]:
        snapshot = built["hand_placed"] if approach is None else built["approaches"][approach]
        return golden.figures(snapshot["recalculation"])

    before, after = read(world), read(company_wide)
    anchors = {line["anchor_kind"] for line in company_wide["hand_placed"]["tree"]["lines"]
               if line["category"] in ("stationary_combustion", "stationary") and not line["created_by_user"]}
    assert anchors == {"company"}
    moved = _moved({k: before[k] for k in ("scope_totals", "categories")},
                   {k: after[k] for k in ("scope_totals", "categories")})
    assert not moved, "\n".join(moved[:40])


def _moved(before: Any, after: Any, path: str = "") -> list[str]:
    """Where two nests of totals differ by more than 1e-9 (a sum made in another order is not a change)."""

    if isinstance(before, dict) and isinstance(after, dict):  # details and steps name the lines, which differ by design
        return [m for k in sorted((set(before) | set(after)) - {"details", "steps"}) for m in _moved(before.get(k), after.get(k), f"{path}.{k}")]
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        return [m for i, (a, b) in enumerate(zip(before, after)) for m in _moved(a, b, f"{path}[{i}]")]
    if isinstance(before, float) and isinstance(after, (int, float)):
        return [] if math.isclose(before, after, rel_tol=1e-9, abs_tol=1e-9) else [f"{path}: {before} -> {after}"]
    return [] if before == after else [f"{path}: {before!r} -> {after!r}"]


@pytest.mark.parametrize(("short", "approach"), golden.APPROACHES)
def test_figures_are_unchanged(world: dict[str, Any], short: str, approach: str | None) -> None:
    snapshot = world["hand_placed"] if approach is None else world["approaches"][approach]
    assert snapshot["recalculation"]["consolidation_approach"] == approach
    golden.check(f"halvorsen_{short}", golden.with_group_names(
        golden.figures(snapshot["recalculation"]), world["hand_placed"]["tree"]["vehicle_groups"]))


def test_evidence_lines_are_unchanged(world: dict[str, Any]) -> None:
    assert world["hand_placed"]["http"] == dict.fromkeys(HAND_PLACED, 200)
    for name, tree in (("halvorsen_tree_as_read", world["tree"]), ("halvorsen_tree", world["hand_placed"]["tree"])):
        golden.check(name, golden.with_group_names(golden.tree_lines(tree), tree["vehicle_groups"]))
