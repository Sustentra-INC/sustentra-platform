"""PRO-97 golden snapshots of the Halvorsen test world (see ``pro97_golden_support`` and ``_halvorsen_world``).

The world is built once, through the real app on Postgres, with its bills placed by hand: then it is read with no
consolidation approach and again under each approach. Its facilities sit on two grid regions (CAMX, NWPP). Fresno is
at 100%, Reno is a 40% joint venture and Boise is at 0%.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest

from backend.app.core.config import get_settings
from backend.tests.conftest import one_line_per_facility
from backend.tests import pro97_golden_support as golden
from backend.tests.db import _halvorsen_world as halvorsen

pytest.importorskip("asyncpg")
pytest.importorskip("httpx")

pytestmark = pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") and os.environ.get("TEST_APP_DATABASE_URL")),
    reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set",
)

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
