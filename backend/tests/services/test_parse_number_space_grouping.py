"""A space (or no-break / narrow no-break space) as the thousands mark, European/French/Canadian style.

Only a text that is wholly the grouped number counts; anything with other words or numbers keeps the old reading."""

import pytest

from backend.app.services import ai_extraction
from backend.app.services.stationary_combustion_extractor import parse_number


@pytest.mark.parametrize("text, value", [
    ("186 420", 186420.0),
    ("186 420", 186420.0),
    ("186 420", 186420.0),
    ("1 234", 1234.0),
    ("1 234 567", 1234567.0),
    ("186 420,5", 186420.5),
    ("186 420,50", 186420.5),
    ("1 234.5", 1234.5),
    ("  186 420  ", 186420.0),
    ("(186 420)", -186420.0),
    ("-186 420", -186420.0),
    ("186 420 CR", -186420.0),
    ("186 420-", -186420.0),
    ("186 420 gal", 186420.0),
    ("186 420 kWh", 186420.0),
    ("3 450 gal", 3450.0),
])
def test_space_grouped_whole_cell(text, value):
    # a cell known to hold a quantity (it sits under a usage/quantity/unit header): ``quantity=True``. A bare cell elsewhere
    # ("30 450": days and usage; "2 024": a year) is not merged, see test_a_bare_cell_is_merged_only_in_a_quantity_column.
    assert parse_number(text, quantity=True) is not None
    assert parse_number(text, quantity=True)[0] == value
    if any(unit in text for unit in ("gal", "kWh")):
        assert parse_number(text)[0] == value  # a unit word in the text itself is enough


@pytest.mark.parametrize("text, value", [
    ("Meter 12 345 kWh", 12.0),      # a label before it: not one number
    ("Qty 3 450 gal", 3.0),
    ("Units 2 100 120", 2.0),
    ("12 345 2025", 12.0),           # last group has 4 digits
    ("1 23", 1.0),
    ("12 3456", 12.0),
    ("1 2345", 1.0),
    ("012 345", 12.0),               # leading zero: an id, not a quantity
    ("555 123 4567", 555.0),         # phone number: last group has 4 digits
    ("1 234 abc 567", 1.0),
    ("186 420 and 500", 186.0),
    ("186 420 gal 500", 186.0),
    ("1 234,5678 9", 1.0),
    ("(186 420", 186.0),             # unbalanced parenthesis
])
def test_not_grouped(text, value):
    got = parse_number(text)
    assert got is not None
    assert got[0] == value


def test_plain_numbers_unchanged():
    assert parse_number("1,234.5")[0] == 1234.5
    assert parse_number("1.234,5")[0] == 1234.5
    assert parse_number("12,5")[0] == 12.5
    assert parse_number("(1,234)")[0] == -1234.0
    assert parse_number("42 gal")[0] == 42.0
    assert parse_number("no number") is None


@pytest.mark.parametrize("text, value", [("186 420", 186420.0), ("186\u202f420", 186420.0), ("1 234 567", 1234567.0),
                                         ("186 420,5", 186420.5), ("1 23", None), ("12 3456", None),
                                         ("12 345 2025", None), ("Meter 12 345", None), ("555 123 4567", None)])
def test_ai_extraction_parse_number_already_whole_value_only(text, value):
    # ai_extraction reads the whole value through printed_numbers, which already takes space groups; no change needed.
    assert ai_extraction.parse_number(text) == value


@pytest.mark.parametrize("text, first", [("30 450", 30.0), ("2 024", 2.0), ("186 420", 186.0), ("(186 420)", 186.0), ("186 420 CR", 186.0)])
def test_a_bare_cell_is_merged_only_in_a_quantity_column(text, first):
    assert parse_number(text)[0] == first
