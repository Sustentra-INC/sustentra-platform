"""A second reading of a usage table (past rows with no figure, under a repeated header) only ever adds to the first;
every row it adds, and quarter rows beside their months, are flagged for the reviewer."""

from __future__ import annotations

import copy
import random
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.tests.services.test_blank_quantity_rows import FORMATS, KINDS, _file, _records


def _values(kind: str, folder: Path, rows: list[list[object]], fmt: str = "csv") -> list[float | None]:
    found = [r["activity_quantity"]["normalized_value"] for r in _records(kind, folder, rows, fmt)]
    return [None if v is None else round(v / KINDS[kind][4], 6) for v in found]  # as printed


def _counted(kind: str, folder: Path, rows: list[list[object]], fmt: str = "csv") -> list[float | None]:
    """The values "Accept all" would take: those not flagged as a possible double count."""

    found = [r["activity_quantity"] for r in _records(kind, folder, rows, fmt)]
    return [None if q["normalized_value"] is None else round(q["normalized_value"] / KINDS[kind][4], 6)
            for q in found if "possible_double_count" not in q["validation_flags"]]


def _head(kind: str) -> list[object]:
    return ["Start date", "End date", f"Usage ({KINDS[kind][3]})"]


def _month(q: int, value: object, year: int = 2025) -> list[object]:
    return [f"{year}-{q:02d}-01", f"{year}-{q:02d}-28", value]


@pytest.mark.parametrize("figure", [120, -40])
def test_a_line_under_the_total_that_does_not_say_it_is_money_is_read(tmp_path: Path, figure: int) -> None:
    rows = [_head("gas"), _month(1, 100), _month(2, 110), _month(3, 120), ["Total", "", 330],
            ["2025-09-17", "", figure]]
    assert _values("gas", tmp_path, rows) == [100, 110, 120, figure]


@pytest.mark.parametrize("fmt", FORMATS)
def test_a_month_under_the_total_is_still_read(tmp_path: Path, fmt: str) -> None:
    rows = [_head("gas"), _month(1, 100), _month(2, 110), _month(3, 120), ["Total", "", 330], _month(4, 130)]
    assert _values("gas", tmp_path, rows, fmt) == [100, 110, 120, 130]


@pytest.mark.parametrize("header", [["Meter", "Usage (therms)"], ["Site", "Therms"]])
def test_a_table_with_no_dates_is_read_past_a_blank(tmp_path: Path, header: list[str]) -> None:
    names = ["M-1", "M-2", "M-3"] if header[0] == "Meter" else ["North Plant", "South Plant", "East Plant"]
    rows = [header, *[[n, v] for n, v in zip(names, [100, "", 300])]]
    assert _values("gas", tmp_path, rows) == [100, None, 300]


@pytest.mark.parametrize("below", [["Rate per therm", "0.85"], ["Summary", "900"], ["Delivery charge", "$12.00"]])
def test_a_block_under_a_table_with_no_dates_stays_out(tmp_path: Path, below: list[str]) -> None:
    rows = [["Meter", "Usage (therms)"], ["M-1", 100], ["M-2", 200], ["M-3", ""], below]
    assert [v for v in _values("gas", tmp_path, rows) if v] == [100, 200]


def _named(q: int) -> str:
    return date(2025, q, 1).strftime("%B %Y")


def _with_quarters(kind: str, header: str, blank: tuple[int, ...] = ()) -> list[list[object]]:
    rows: list[list[object]] = [[header, f"Usage ({KINDS[kind][3]})", "Cost"]]
    for q in range(12):
        month = q + 1
        rows.append([_named(month), "" if month in blank else 100, "$5.00"])
        if month % 3 == 0:
            rows.append([f"Q{month // 3} 2025", 300 - 100 * sum(month - b in (0, 1, 2) for b in blank), "$15.00"])
    return rows


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("header", ["Month", "Billing month", "Period"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_quarter_rows_beside_their_months_are_not_counted_again(tmp_path: Path, kind: str, header: str, fmt: str) -> None:
    assert _counted(kind, tmp_path, _with_quarters(kind, header), fmt) == [100] * 12


@pytest.mark.parametrize("kind", list(KINDS))
def test_a_blank_month_beside_quarter_rows_stays_and_reading_goes_on(tmp_path: Path, kind: str) -> None:
    rows = _with_quarters(kind, "Month", blank=(6,))
    found = _values(kind, tmp_path, rows)
    assert found[:8] == [100, 100, 100, 300, 100, 100, None, 200] and len(found) == 16
    assert _counted(kind, tmp_path, rows) == [100] * 5 + [None]  # what comes after waits for the reviewer


def test_a_quarter_or_year_whose_months_are_not_listed_is_read(tmp_path: Path) -> None:
    months = [[_named(q), 100, "$5"] for q in range(1, 4)]
    rows = [["Month", "Usage (therms)", "Cost"], *months, ["Q2 2025", 310, "$1"], ["Q3 2025", 320, "$1"],
            ["2024", 1100, "$1"]]
    assert _values("gas", tmp_path, rows) == [100, 100, 100, 310, 320, 1100]


def test_a_blank_quarter_in_a_table_of_quarters_does_not_end_it(tmp_path: Path) -> None:
    rows = [["Quarter", "Usage (therms)", "Cost"], ["Q1 2025", 300, "$1"], ["Q2 2025", "", "$1"],
            ["Q3 2025", 320, "$1"], ["Q4 2025", 330, "$1"]]
    assert _values("gas", tmp_path, rows) == [300, None, 320, 330]


_SITE = ["Facility", "Start date", "End date", "Usage (therms)"]


def _at(site: str, q: int, value: object, year: int = 2025) -> list[object]:
    return [site, *_month(q, value, year)]


def _block(site: str, value: int, year: int = 2025) -> list[list[object]]:
    return [_at(site, q, value, year) for q in (1, 2, 3)]


@pytest.mark.parametrize("total", ["Subtotal", "Total", "North total"])
@pytest.mark.parametrize("second", [
    _block("South Yard", 200), _block("North Plant", 200), _block("Late Street Depot", 200),
    _block("Credit Union Tower", 200), [_at("South Yard", 1, 200), _at("", 2, 200), _at("", 3, 200)],
    _block("South Yard", 200, 2024), _block("North Plant", 200, 2026)])
def test_a_second_block_under_a_total_is_read(tmp_path: Path, total: str, second: list[list[object]]) -> None:
    rows = [_SITE, *_block("North Plant", 100), [total, "", "", 300], *second]
    assert _values("gas", tmp_path, rows) == [100] * 3 + [200] * 3


def test_a_second_block_of_months_under_its_own_header_is_read(tmp_path: Path) -> None:
    head = ["Month", "Usage (therms)", "Cost"]
    months = [[_named(q), 100, "$5"] for q in (1, 2, 3)]
    rows = [head, *months, ["Subtotal", 300, ""], head, *months]
    assert _values("gas", tmp_path, rows) == [100] * 6
    assert _counted("gas", tmp_path, rows) == [100] * 3


@pytest.mark.parametrize("year", [2024, 2025])
def test_last_years_or_the_same_table_again_is_flagged(tmp_path: Path, year: int) -> None:
    head = ["Month", "Usage (therms)", "Cost"]
    block = [[date(year, q, 1).strftime("%B %Y"), 90, "$5"] for q in (1, 2, 3)]
    first = [[_named(q), 100, "$5"] for q in (1, 2, 3)]
    rows = [head, *first, ["Total", 300, "$15"], head, *block, ["Total", 270, "$15"]]
    assert _counted("gas", tmp_path, rows) == [100] * 3
    assert _values("gas", tmp_path, rows) == [100] * 3 + [90] * 3


@pytest.mark.parametrize("first", ["H1", "M-1", "Main"])
def test_a_building_named_like_a_half_year_is_a_building(tmp_path: Path, first: str) -> None:
    rows = [["Building", "Start date", "End date", "Usage (therms)"], *_block("Annex", 100), *_block(first, 200)]
    assert _values("gas", tmp_path, rows) == [100] * 3 + [200] * 3


def test_a_quarter_is_compared_with_its_own_meter_only(tmp_path: Path) -> None:
    head = ["Meter", "Month", "Usage (therms)"]
    months = [["M-1", _named(q), 100] for q in (1, 2, 3)]
    assert _values("gas", tmp_path, [head, *months, ["M-2", "Q1 2025", 900]]) == [100] * 3 + [900]
    both = [head, *months, ["M-1", "Q1 2025", 300], *[["M-2", r[1], 100] for r in months], ["M-2", "Q1 2025", 300]]
    assert _counted("gas", tmp_path, both) == [100] * 6


@pytest.mark.parametrize("figure", [330, 200])
def test_a_quarter_with_only_some_months_listed(tmp_path: Path, figure: int) -> None:
    rows = [["Month", "Usage (therms)", "Cost"], [_named(1), 100, "$5"], [_named(2), 100, "$5"], ["Q1 2025", figure, "$1"]]
    assert _counted("gas", tmp_path, rows) == [100, 100]


def test_a_tenant_billed_by_the_quarter_is_read(tmp_path: Path) -> None:
    rows = [["Tenant", *_head("gas")], *[["T-1", *_month(q, 100)] for q in (1, 2, 3)],
            ["T-2", "2025-01-01", "2025-03-31", 500]]
    assert _values("gas", tmp_path, rows) == [100, 100, 100, 500]


def test_a_year_alone_under_a_table_is_a_caption(tmp_path: Path) -> None:
    head = ["Month", "Usage (therms)", "Cost"]
    months = [[_named(q), 100, "$5"] for q in range(1, 13)]
    rows = [head, *months, ["2024", "", ""], *[[_named(q).split()[0], 90, "$5"] for q in range(1, 4)]]
    assert _values("gas", tmp_path, rows) == [100] * 12


def test_a_correction_under_the_total_is_counted(tmp_path: Path) -> None:
    rows = [_head("gas"), _month(1, 100), _month(2, 100), _month(3, 100), ["Total", "", 300], _month(3, -30)]
    assert _values("gas", tmp_path, rows) == [100, 100, 100, -30]


@pytest.mark.parametrize("word", ["Paid", "Late read", "Due", "Tax exempt", "Corrected", "Adjusted", "Rebilled",
                                  "Service charges billed", "Credit applied", "Includes late fee", "Payment received"])
@pytest.mark.parametrize("above", ["Posted", ""])
def test_a_status_or_note_under_the_total_never_costs_the_row(tmp_path: Path, word: str, above: str) -> None:
    if word == "Payment received" and not above:
        return  # a payment's words in a column the rows above leave empty: that is the payment line
    rows = [[*_head("gas"), "Status"], *[[*_month(q, 100), above] for q in (1, 2, 3)], ["Total", "", 300, ""],
            [*_month(4, 130), word], [*_month(5, 140), above]]
    assert _values("gas", tmp_path, rows) == [100, 100, 100, 130, 140]


@pytest.mark.parametrize("header, value", [("Supplier", "Balance Energy"), ("Tenant", "New Balance"),
                                           ("Location", "County Tax Building"), ("Service address", "9 Credit Union Way")])
def test_a_money_word_inside_a_name_never_costs_the_row(tmp_path: Path, header: str, value: str) -> None:
    rows = [[*_head("gas"), header], *[[*_month(q, 100), "Mill"] for q in (1, 2, 3)], ["Total", "", 300, ""],
            [*_month(4, 130), value], [*_month(5, 140), value]]
    assert _values("gas", tmp_path, rows) == [100, 100, 100, 130, 140]


def test_a_second_block_with_only_end_dates_is_read(tmp_path: Path) -> None:
    rows = [_head("gas"), _month(1, 100), _month(2, 110), ["Total", "", 210], ["", "2025-03-28", 130],
            ["", "2025-04-28", 140]]
    assert _values("gas", tmp_path, rows) == [100, 110, 130, 140]


@pytest.mark.parametrize("header", ["Invoice", "Invoice number"])
def test_quarters_beside_months_with_invoice_numbers_and_a_blank_month(tmp_path: Path, header: str) -> None:
    rows: list[list[object]] = [["Month", "Usage (therms)", header]]
    for month in range(1, 13):
        rows.append([_named(month), "" if month == 5 else 100, f"INV-{month}"])
        if month % 3 == 0:
            rows.append([f"Q{month // 3} 2025", 200 if month == 6 else 300, ""])
    assert _counted("gas", tmp_path, rows) == [100] * 4 + [None, 100]  # what comes after waits for the reviewer
    assert len(_values("gas", tmp_path, rows)) == 16


def test_a_site_named_like_the_weather_is_a_site(tmp_path: Path) -> None:
    rows = [["Site", "Usage (therms)"], ["North", 100], ["Degree Day Cafe", 200], ["South", 300]]
    assert _values("gas", tmp_path, rows) == [100, 200, 300]


def _random_table(seed: int) -> tuple[str, str, list[list[object]]]:
    """Blank first months, notes, money words and signs, subtotals, quarter rows, several sites."""

    r = random.Random(seed)
    kind = list(KINDS)[seed % len(KINDS)]
    shape = r.choice(["dated", "month", "site"])
    head: list[object] = {"dated": ["Start date", "End date"], "month": ["Month"],
                          "site": ["Facility", "Start date", "End date"]}[shape]
    head += [f"Usage ({KINDS[kind][3]})", "Notes"]
    rows = [head]
    for block in range(r.randint(1, 3)):
        site = [r.choice(["North Plant", "South Yard", "Deposit", "Mill"])] if shape == "site" else []
        total = 0
        first = r.choice([1, 4])
        for q in range(first, first + r.randint(2, 7)):
            value: object = r.choice([100 + q, 200 + q, "", "n/a", f"${q}0"]) if r.random() < 0.25 or q == first else 100 + q
            total += value if isinstance(value, int) else 0
            when = [_named(q)] if shape == "month" else _month(q, "")[:2]
            note = r.choice(["", "", "", "Late fee", "Paid", "Balance due", "estimated"])
            rows.append([*site, *when, value, note])
            if q % 3 == 0 and r.random() < 0.4:
                quarter = [f"Q{q // 3} 2025"] if shape == "month" else [f"2025-{q - 2:02d}-01", f"2025-{q:02d}-28"]
                rows.append([*site, *quarter, r.choice([300 + 3 * q - 3, 500]), ""])
        if r.random() < 0.6:
            rows.append([r.choice(["Total", "Subtotal", "Total usage"]), *[""] * (len(head) - 3), total, ""])
        if r.random() < 0.3:
            rows.append(r.choice([["Payment received", *[""] * (len(head) - 3), 45, ""], head, [""] * len(head)]))
    return kind, FORMATS[seed // 3 % len(FORMATS)], rows


@pytest.mark.parametrize("start", range(0, 300, 25))
def test_nothing_the_first_reading_has_is_lost_or_changed(tmp_path: Path, start: int,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """The first reading is the one made with ``_reads_on`` off; the reader as used holds all of it, with the same
    flags, and flags every record it adds."""

    read = StationaryCombustionExtractor.extract
    compared: list[int] = []

    def checked(self: StationaryCombustionExtractor, *args: Any) -> Any:
        alone = copy.copy(self)._extract_document(*args)
        outcome = read(self, *args)
        first = [(key or self._said(values), values) for key, values in self._by_record(alone)]
        for key, values in self._by_record(outcome):
            same = next((pair for pair in first if pair[0] == (key or self._said(values))), None)
            if same is None:
                assert all("possible_double_count" in c["validation_flags"] for c in values), values
                continue
            first.remove(same)
            assert [sorted(c["validation_flags"]) for c in values] == [sorted(c["validation_flags"]) for c in same[1]]
        assert not first, first
        compared.append(len(self._by_record(alone)))
        return outcome

    monkeypatch.setattr(StationaryCombustionExtractor, "extract", checked)  # electricity and thermal inherit it
    for seed in range(start, start + 25):
        kind, fmt, rows = _random_table(seed)
        folder = tmp_path / str(seed)
        folder.mkdir()
        parsed = ParserService().parse_document(_file(folder, fmt, rows), document_id="D", processing_run_id="R")
        KINDS[kind][0]().extract(parsed, ExtractionTargetService().get_targets_for_canonical_type(KINDS[kind][1]), "E")
    assert len(compared) == 25 and sum(compared) > 50
