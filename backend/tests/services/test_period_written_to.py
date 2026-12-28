"""A period whose first date leaves its year to the second, written with "to". Invented text."""

from __future__ import annotations

import pytest

from backend.app.services.stationary_combustion_extractor import parse_dates


@pytest.mark.parametrize("printed", ["May 1 to May 31, 2024", "May 1 through May 31, 2024", "May 1 - 31, 2024",
                                     "May 1 to 31, 2024"])
def test_a_period_whose_first_date_has_no_year(printed: str) -> None:
    assert parse_dates(printed) == ["2024-05-01", "2024-05-31"]


def test_a_period_across_the_new_year() -> None:
    assert parse_dates("December 16 to January 15, 2025") == ["2024-12-16", "2025-01-15"]


def test_words_around_to_are_not_a_range() -> None:
    assert parse_dates("Room 3 to May 31, 2024") == ["2024-05-31"]
