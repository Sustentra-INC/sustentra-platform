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
             "million cubic feet": 10**6, "MMscf": 10**6, "MM Btu": 10**6, "MMBtu": 10**6, "million Btu": 10**6}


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


@pytest.mark.parametrize("label", ["kWh net", "gross kWh", "kWh per day", "kWh per month", "kWh/month", "$/kWh",
                                   "imperial gallons", "UK gallons", "gallons at 60F", "gallons at 14.73 psia", "MMBtu LHV",
                                   "therms (HHV)", "Hundred Cubic Feet (therms)", "kWh of therms", "kWh widgets", "kWh x",
                                   "kWh @ peak", "CCF (Mcf)", "thousand lbs", "M lb", "thousand btu"])
def test_a_unit_with_wording_that_can_change_the_figure_is_not_read(label: str) -> None:
    assert fu.leaves_words_out(label)


HARMLESS = ["{u}(s)", "{u}'s", "{u} used", "{u} usage", "{u} use", "{u} consumed", "{u} consumption", "billed {u}",
            "{u} metered", "{u} delivered", "{u} purchased", "{u} received", "total {u}", "actual {u}", "estimated {u}",
            "US {u}", "U.S. {u}", "{u} of", "{u} on peak", "{u} off-peak", "{u} on/off peak", "{u} (used)"]


@pytest.mark.parametrize("wording", HARMLESS)
def test_harmless_wording_keeps_the_unit(wording: str) -> None:
    for unit in ("kWh", "therm", "gallon", "lbs", "short tons", "cubic feet", "MMBtu"):
        label = wording.format(u=unit)
        assert not fu.leaves_words_out(label), label
        assert fu.unit_named(label) == fu.canonical_unit(unit), label


def test_every_marker_beside_harmless_wording_is_still_not_read() -> None:
    for (unit, _), marker, wording in itertools.product(UNITS.items(), MARKERS, HARMLESS):
        label = wording.format(u=marker.format(u=unit))
        if fu.unit_named(label) is None or marker.format(u=unit) in OWN_UNITS:
            continue
        # "10 US gal", "estimated MM kWh": whatever the wording, a marker is never dropped
        assert fu.leaves_words_out(label), label


@pytest.mark.parametrize(("label", "fuel", "refused"), [
    ("gallons of diesel", "diesel-fuel", False), ("gallons of diesel", "motor-gasoline", True),
    ("therms of natural gas", "natural-gas", False), ("therms of natural gas", "propane", True),
    ("gal of gas", "motor-gasoline", False), ("gal of gas", "diesel-fuel", True),
    ("gal of LPG", "propane", False), ("gal of fuel oil", "distillate-fuel-oil-no-2", False),
    ("short tons of coal", "bituminous", False), ("short tons of coal", "wood-and-wood-residuals", True),
    ("kWh of gas", "electricity", True), ("gal fuel", "diesel-fuel", False)])
def test_a_fuel_name_must_fit_the_fuel_it_is_typed_for(label: str, fuel: str, refused: bool) -> None:
    assert fu.leaves_words_out(label, fuel=fuel) is refused


@pytest.mark.parametrize("unit", ["MMBtu/scf", "therm/ccf", "therms/CCF", "Btu per scf", "MMBtu/thousand cubic feet",
                                  "therm/hundred cubic feet", "MMBtu/scf (HHV)", "MMBtu/scf HHV", "therm/ccf used",
                                  "MMBtu per gallon of diesel", "MMBtu", "therms"])
def test_a_heat_content_unit_read_whole(unit: str) -> None:
    assert not rec.partly_read_unit("CT-S1-FUELQTY", "heat_content", unit)


@pytest.mark.parametrize("unit", ["MMBtu/'000 scf", "therm/000s ccf", "thousand therms/ccf", "MMBtu/1000 scf",
                                  "MMBtu per million scf", "therm/ccf x 100", "MMBtu/scf (LHV)", "k Btu/scf", "MMBtu/thousand lbs",
                                  "MMBtu/M lb", "thousand Btu/scf"])
def test_a_heat_content_unit_with_a_marker_on_either_side(unit: str) -> None:
    assert rec.partly_read_unit("CT-S1-FUELQTY", "heat_content", unit)


@pytest.mark.parametrize("unit", ["thousand lbs", "'000 kg", "lb x 1000", "million pounds", "thousand oz", "'000 g", "M lb"])
def test_a_refrigerant_mass_with_a_marker(unit: str) -> None:
    assert rec.partly_read_unit("CT-S1-REFRSVC", "refrigerant_added", unit)


@pytest.mark.parametrize("unit", ["lb", "lbs", "(lbs)", "pounds", "oz", "ounces", "kg", "g", "grams"])
def test_a_refrigerant_mass_as_written(unit: str) -> None:
    assert not rec.partly_read_unit("CT-S1-REFRSVC", "refrigerant_added", unit)


def test_kbtu_written_out_is_read_only_where_the_reader_knows_it() -> None:
    assert not fu.heat_leaves_words_out("thousand Btu/scf", thermal_energy=True)  # the company workbook column
    assert fu.heat_leaves_words_out("thousand Btu/scf")


@pytest.mark.parametrize(("unit", "refused"), [("lbs used", False), ("lb", False), ("thousand lbs", True),
                                               ("'000 lb used", True), ("M lb", True)])
def test_a_refrigerant_mass_beside_wording(unit: str, refused: bool) -> None:
    assert rec.partly_read_unit("CT-S1-REFRSVC", "refrigerant_added", unit) is refused
