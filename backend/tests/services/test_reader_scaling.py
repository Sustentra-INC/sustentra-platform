"""PRO-155: reading time grows with the rows, not with their square. Each step that now keeps what it has seen is
checked against the plain version that looks at every row above, on generated input."""

from __future__ import annotations

import math
import random
import time
from datetime import date, timedelta
from typing import Any

from backend.app.services import table_layout
from backend.app.services.electricity_extractor import ElectricityExtractor
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.stationary_combustion_extractor import (
    CANONICAL_TYPE_ID,
    Cell,
    Row,
    StationaryCombustionExtractor,
    _RunningSum,
)


def test_each_row_takes_the_nearest_service_heading_above_it_on_its_page() -> None:
    texts = ["Electric Service", "Gas Service", "Water", "Fuel adjustment clause", "12 kWh", "M-1",
             "the gas meter is read every month by our own technician", "Unit 3 water", "Steam", ""]
    reader, rng = ElectricityExtractor(), random.Random(1)
    for _ in range(400):
        page, rows = 1, []
        for index in range(rng.randint(1, 25)):
            page += rng.random() < 0.15
            cells = [Cell(rng.choice(texts), page, None, None, None, None, index) for _ in range(rng.randint(1, 3))]
            rows.append(Row(cells=cells, page=page, index=index, hidden=rng.random() < 0.1))
        expected = []
        for row in rows:
            found = True
            for above in range(row.index, -1, -1):
                if rows[above].page != row.page:
                    break
                named = reader._service_named(rows[above])
                if named is not None:
                    found = named
                    break
            expected.append(found)
        assert reader._electric_sections(rows) == expected


def test_a_running_sum_is_exactly_fsum() -> None:
    rng = random.Random(2)
    figures = [0.1, 0.2, 1e16, 1.0, -1e16, 3.3, 5e-324, 1e300, -1e300, 0.0]
    for _ in range(300):
        picked = [rng.choice(figures) * rng.choice([1, -1, 0.5]) for _ in range(rng.randint(1, 30))]
        total = _RunningSum()
        for figure in picked:
            total.add(figure)
        assert total.value() == math.fsum(picked)
    total = _RunningSum()
    for figure in (1.0, math.inf, None):
        total.add(figure)
    assert total.value() == math.inf and total.without == 1 and total.count == 3


def test_a_row_adds_up_the_rows_above_it_as_sum_would() -> None:
    rng = random.Random(3)
    for _ in range(300):
        values = [rng.choice([0.1, 0.2, 0.3, 1.0, 7.5, 100.0, math.nan, -2.0]) for _ in range(rng.randint(3, 20))]
        above = table_layout._Above(values)
        for index in sorted(rng.sample(range(2, len(values) + 1), 2)):
            exact = sum(v for v in values[:index] if not math.isnan(v))
            for value in (exact, exact * 1.004, exact * 1.006, exact + 1):
                if value == 0:
                    continue
                wanted = abs(exact - value) <= table_layout.SUM_TOLERANCE * abs(value)
                assert above.adds_to(index, value) == wanted


def test_the_rows_inside_a_period_are_the_ones_the_pairwise_look_finds() -> None:
    rng = random.Random(4)

    def day() -> date:
        return date(2025, 1, 1) + timedelta(days=rng.choice([0, 30, 31, 59, 89, 180, 364]))

    for _ in range(500):
        periods: list[tuple[date, date] | None] = [
            None if rng.random() < 0.1 else (day(), day()) for _ in range(rng.randint(1, 30))]  # some run backwards
        covered = table_layout._covered_rows(periods)
        for index, found in enumerate(periods):
            if found is None:
                continue
            plain = [o for o, g in enumerate(periods)
                     if o != index and g is not None and found[0] <= g[0] and g[1] <= found[1] and g != found]
            assert sorted(covered(found)) == plain


def _read(text: str) -> Any:
    parser_output = {
        "document_id": "D", "pages": [{"page_number": 1, "text": text}],
        "text_blocks": [{"block_id": "b1", "page_number": 1, "text": text, "confidence": None,
                         "bounding_box": None, "source_reference_id": None}],
        "tables": [], "key_value_pairs": [], "source_references": [],
    }
    targets = ExtractionTargetService().get_targets_for_canonical_type(CANONICAL_TYPE_ID)
    return StationaryCombustionExtractor().extract(parser_output, targets, "EV")


def test_a_long_log_is_read_in_time() -> None:
    """3,000 rows took minutes; a few seconds now. The limit is far above that, for a slow machine."""

    text = "Generator Run Log - Diesel\nDate\tLocation\tRun Hours\tFuel Used (gal)\n" + "".join(
        f"01/{i % 28 + 1:02d}/2025\tPlant {i % 7}\t{1 + i % 5}\t{10 + i % 50}\n" for i in range(3000))
    started = time.monotonic()
    outcome = _read(text)
    assert time.monotonic() - started < 60
    assert sum(c["field_name"] == "activity_quantity" for c in outcome.candidates) == 3000


def test_a_long_table_of_totals_with_nothing_after_them_is_read_in_time() -> None:
    text = ("Fuel Log\nDate\tSite\tFuel Type\tQuantity (gal)\n01/02/2025\tA\tDiesel\t5\n" + "Total\t\t\t5\n" * 3000)
    started = time.monotonic()
    outcome = _read(text)
    assert time.monotonic() - started < 30
    assert [c["normalized_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"] == [5]
