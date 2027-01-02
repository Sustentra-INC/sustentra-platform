"""A typed unit with a marker or extra words is read whole, at its true size, or not at all: never as the bare unit.

The expected sizes are written here by hand, apart from ``fuel_units``: what one of a label is, in the base unit below.
"""

from __future__ import annotations

import itertools
from decimal import Decimal

import pytest

from backend.app.domain import fuel_units as fu
from backend.app.services import document_record as rec
from backend.app.services.extraction_target_service import ExtractionTargetService

# unit as written -> (base unit, how much of the base one of it is)
UNITS = {"kWh": ("kWh", "1"), "MWh": ("kWh", "1000"), "therms": ("therm", "1"), "therm": ("therm", "1"),
         "CCF": ("scf", "100"), "Mcf": ("scf", "1000"), "scf": ("scf", "1"), "cubic feet": ("scf", "1"),
         "cubic meters": ("m3", "1"), "gal": ("gal", "1"), "gallons": ("gal", "1"), "litres": ("L", "1"),
         "MMBtu": ("MMBtu", "1"), "Btu": ("Btu", "1"), "lbs": ("lb", "1"), "kg": ("kg", "1")}
# marker as a person or a bill writes it -> what it multiplies by; {u} is the unit
MARKERS = {
    "'000 {u}": 1000, "\u2019000 {u}": 1000, "'000s {u}": 1000, "000s {u}": 1000, "(000) {u}": 1000, "(000s) {u}": 1000,
    "('000) {u}": 1000, "thousand {u}": 1000, "thousands {u}": 1000, "thousands of {u}": 1000, "x1000 {u}": 1000,
    "x 1,000 {u}": 1000, "1000 {u}": 1000, "1,000 {u}": 1000, "k {u}": 1000,
    "{u} '000": 1000, "{u} \u2019000": 1000, "{u} 000s": 1000, "{u} (000)": 1000, "{u} ('000)": 1000, "{u} (000s)": 1000,
    "{u} thousand": 1000, "{u} thousands": 1000, "{u} (thousands)": 1000, "{u} in thousands": 1000, "{u} x1000": 1000,
    "{u} x 1000": 1000, "{u} x 1,000": 1000, "{u} \u00d7 1000": 1000, "{u} (x1000)": 1000,
    "million {u}": 10**6, "millions of {u}": 10**6, "MM {u}": 10**6, "MM{u}": 10**6, "{u} (millions)": 10**6,
    "M {u}": 1000, "hundred {u}": 100, "hundreds of {u}": 100, "100 {u}": 100, "{u} x 100": 100, "10 {u}": 10,
    "billion {u}": 10**9, "{u} x 10": 10,
}
# the unit's own size in its base unit, as the app holds it, to compare a reading with
BASE_OF_APP = {"kWh": "kWh", "therm": "therm", "scf": "scf", "m3": "m3", "gal": "gal", "L": "L", "MMBtu": "MMBtu",
               "Btu": "Btu", "lb": "lb", "kg": "kg"}
# the labels among the combinations that name a unit of their own, and its size in the base unit: fixed conventions
OWN_UNITS = {"thousand cubic feet": 1000, "1000 cubic feet": 1000, "hundred cubic feet": 100, "100 cubic feet": 100,
             "million cubic feet": 10**6, "million Btu": 10**6}


def test_no_marker_is_ever_dropped() -> None:
    read_at_true_size, refused = 0, 0
    for (unit, (base, size)), (marker, times) in itertools.product(UNITS.items(), MARKERS.items()):
        label = marker.format(u=unit)
        found = fu.unit_named(label)
        if found is None:  # unknown, as before: refused
            refused += 1
            continue
        if fu.leaves_words_out(label):
            refused += 1
            continue
        expected = Decimal(OWN_UNITS.get(label, None) or Decimal(size) * times)
        got = Decimal(str(fu.convert_exact(1, found, BASE_OF_APP[base])))
        assert float(got) == pytest.approx(float(expected)), label
        read_at_true_size += 1
    # the generated labels that are units of their own are read; every other marker is refused
    assert read_at_true_size >= 4 and refused > 600


@pytest.mark.parametrize("label", sorted(OWN_UNITS))
def test_a_unit_of_its_own_counts_at_its_own_size(label: str) -> None:
    base = "Btu" if "Btu" in label else "scf"
    assert not fu.leaves_words_out(label)
    assert fu.convert_exact(1, str(fu.unit_named(label)), base) == pytest.approx(OWN_UNITS[label])


def test_every_way_of_writing_a_unit_is_read_whole() -> None:
    written = [alias for aliases in fu.names().values() for alias in aliases]
    written += [u.upper() for u in written] + [f"({u})" for u in written if "(" not in u] + [f"{u}." for u in written]
    written += ["Therms (thm)", "CCF (ccf)", "Hundred Cubic Feet (CCF)", "U.S. gallons", "kWh (kilowatt hours)"]
    assert [u for u in written if fu.leaves_words_out(u)] == []
    thermal = ["Mlb", "klb", "M lbs", "thousand pounds", "kBtu", "ton-hours"]
    assert [u for u in thermal if fu.leaves_words_out(u, thermal=True)] == []
    offered = [u for c in ExtractionTargetService().configs if c.field_id == "activity_quantity" for u in c.expected_units]
    assert [u for u in offered if fu.leaves_words_out(u, thermal=True)] == []


@pytest.mark.parametrize("label", ["kWh used", "gallons of diesel", "kWh per day", "kWh/month", "therms billed",
                                   "Hundred Cubic Feet (therms)", "CCF (gas)", "MMBtu (LHV)", "thousand lbs", "M lb"])
def test_a_unit_with_words_left_over_is_not_read(label: str) -> None:
    assert fu.leaves_words_out(label)


@pytest.mark.parametrize("unit", ["MMBtu/scf", "therm/ccf", "therms/CCF", "Btu per scf", "MMBtu/thousand cubic feet",
                                  "therm/hundred cubic feet", "MMBtu/scf (HHV)", "MMBtu", "therms"])
def test_a_heat_content_unit_read_whole(unit: str) -> None:
    assert not rec.partly_read_unit("CT-S1-FUELQTY", "heat_content", unit)


@pytest.mark.parametrize("unit", ["MMBtu/'000 scf", "therm/000s ccf", "thousand therms/ccf", "MMBtu/1000 scf",
                                  "MMBtu per million scf", "therm/ccf x 100", "MMBtu/scf (LHV)", "k Btu/scf"])
def test_a_heat_content_unit_with_a_marker_on_either_side(unit: str) -> None:
    assert rec.partly_read_unit("CT-S1-FUELQTY", "heat_content", unit)


@pytest.mark.parametrize("unit", ["thousand lbs", "'000 kg", "lb x 1000", "million pounds", "thousand oz", "'000 g", "M lb"])
def test_a_refrigerant_mass_with_a_marker(unit: str) -> None:
    assert rec.partly_read_unit("CT-S1-REFRSVC", "refrigerant_added", unit)


@pytest.mark.parametrize("unit", ["lb", "lbs", "(lbs)", "pounds", "oz", "ounces", "kg", "g", "grams"])
def test_a_refrigerant_mass_as_written(unit: str) -> None:
    assert not rec.partly_read_unit("CT-S1-REFRSVC", "refrigerant_added", unit)


def test_the_documents_own_words_are_not_typed() -> None:
    assert not rec.typed_unit_refused("CT-S1-FUELQTY", "activity_quantity", "kWh used", ["KWH  used"])
    assert rec.typed_unit_refused("CT-S1-FUELQTY", "activity_quantity", "'000 kWh", ["kWh"])
