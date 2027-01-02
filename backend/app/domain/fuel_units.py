"""Fuel quantity units for Scope 1 stationary combustion (EXT-001).

Parses the unit labels found on fuel bills and delivery tickets into canonical units
and converts between units of the same dimension.

Policy (Scope 1 schema S1-STC-010/080/110 store the physical quantity + its unit; the
heat-content conversion is a separate, HHV-driven calculation step, S1-STC-020):

* energy units (therm, Dth, kWh, MWh, GJ, Btu) are converted to MMBtu, which is exact;
* gas volume (scf, ccf, Mcf, MMcf, m3), liquid volume (gal, L, bbl), mass
  (lb, kg, short ton, metric ton) and fuel equivalents (GGE, DGE) keep their
  canonical unit. Turning them into energy
  needs the fuel's heating value, so extraction never does it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

ENERGY = "energy"
GAS_VOLUME = "gas_volume"
LIQUID_VOLUME = "liquid_volume"
MASS = "mass"
FUEL_EQUIVALENT = "fuel_equivalent"  # GGE / DGE (CNG, LNG, propane sold as gallon equivalents)

# Canonical unit -> (dimension, size in the dimension's base unit).
# Bases: energy = MMBtu, gas volume = scf, liquid volume = gal (US), mass = kg.
_UNITS: dict[str, tuple[str, Decimal]] = {
    "MMBtu": (ENERGY, Decimal("1")),
    "Dth": (ENERGY, Decimal("1")),  # dekatherm = 10 therms = 1,000,000 Btu
    "therm": (ENERGY, Decimal("0.1")),  # 100,000 Btu
    "Btu": (ENERGY, Decimal("0.000001")),
    "kBtu": (ENERGY, Decimal("0.001")),  # 1,000 Btu (district energy bills)
    "ton_hour": (ENERGY, Decimal("0.012")),  # a ton of cooling for an hour: 12,000 Btu (chilled water)
    "kWh": (ENERGY, Decimal("0.003412141633")),  # 3,412.141633 Btu (IT)
    "MWh": (ENERGY, Decimal("3.412141633")),
    "GJ": (ENERGY, Decimal("0.9478171203")),
    "scf": (GAS_VOLUME, Decimal("1")),
    "ccf": (GAS_VOLUME, Decimal("100")),
    "Mcf": (GAS_VOLUME, Decimal("1000")),
    "MMcf": (GAS_VOLUME, Decimal("1000000")),
    "m3": (GAS_VOLUME, Decimal("35.31466672")),  # 1 m3 = 35.31466672 ft3
    "gal": (LIQUID_VOLUME, Decimal("1")),
    "L": (LIQUID_VOLUME, Decimal("0.2641720524")),  # 1 L = 1 / 3.785411784 gal
    "bbl": (LIQUID_VOLUME, Decimal("42")),
    "kg": (MASS, Decimal("1")),
    "lb": (MASS, Decimal("0.45359237")),
    "klb": (MASS, Decimal("453.59237")),  # 1,000 lb (steam is often billed in Mlb)
    "short_ton": (MASS, Decimal("907.18474")),
    "metric_ton": (MASS, Decimal("1000")),
    # Equivalents are defined by energy content of a *different* fuel; they are kept as
    # stated and never converted (the factor depends on the reference fuel's HHV).
    "GGE": (FUEL_EQUIVALENT, Decimal("1")),
    "DGE": (FUEL_EQUIVALENT, Decimal("1")),
}

# Unit each dimension is normalized to during extraction (None = keep as stated).
_NORMALIZED_UNIT: dict[str, str | None] = {
    ENERGY: "MMBtu",
    GAS_VOLUME: None,
    LIQUID_VOLUME: None,
    MASS: None,
    FUEL_EQUIVALENT: None,
}

# Alias (lower-case, spaces collapsed, trailing '.' removed) -> canonical unit.
_ALIASES: dict[str, str] = {}


def _alias(canonical: str, *aliases: str) -> None:
    for alias in (canonical, *aliases):
        _ALIASES[alias.lower()] = canonical


_alias("MMBtu", "mmbtus", "mm btu", "mmbtu's", "million btu", "mbtu (millions)")
_alias("Dth", "dth", "dths", "dekatherm", "dekatherms", "decatherm", "decatherms", "dt")
_alias("therm", "therms", "thm", "thms")
_alias("Btu", "btus", "british thermal units")
_alias("kWh", "kwh", "kwhs", "kw h", "kilowatt hour", "kilowatt hours", "kilowatt-hour", "kilowatt-hours")
_alias("MWh", "mwh", "megawatt hour", "megawatt hours")
_alias("GJ", "gj", "gigajoule", "gigajoules")
_alias("scf", "cf", "cu ft", "cu. ft", "cubic feet", "cubic foot", "ft3", "ft³", "standard cubic feet")
_alias("ccf", "hcf", "ccfs", "hundred cubic feet", "100 cubic feet", "100 cf")
_alias("Mcf", "mcf", "mcfs", "mscf", "thousand cubic feet", "1000 cubic feet")
_alias("MMcf", "mmcf", "mmscf", "million cubic feet")
_alias("m3", "m³", "cubic meter", "cubic meters", "cubic metre", "cubic metres", "cu m", "sm3", "nm3")
_alias("gal", "gals", "gallon", "gallons", "us gal", "us gallon", "us gallons", "gl")
_alias("L", "l", "liter", "liters", "litre", "litres", "ltr", "ltrs", "lt")
_alias("bbl", "bbls", "barrel", "barrels")
_alias("kg", "kgs", "kilogram", "kilograms")
_alias("lb", "lbs", "pound", "pounds")
_alias("short_ton", "ton", "tons", "short ton", "short tons", "st")
_alias("metric_ton", "tonne", "tonnes", "metric ton", "metric tons", "mt", "t")
_alias("GGE", "gge", "gasoline gallon equivalent", "gasoline gallon equivalents")
_alias("DGE", "dge", "diesel gallon equivalent", "diesel gallon equivalents")

# District energy units (kBtu, ton-hours of cooling, thousands of pounds of steam) are known
# only to the thermal extractor: in the shared table they would also score fuel-log and
# electricity columns ("Chilled Water (Ton-Hrs)" next to "Natural Gas (Therms)") as quantities.
_THERMAL_ALIASES: dict[str, str] = {}
for _canonical, *_names in (
    ("kBtu", "kbtu", "kbtus", "thousand btu"),
    ("ton_hour", "ton-hour", "ton-hours", "ton hour", "ton hours", "ton-hr", "ton-hrs", "tonhr", "tonhrs"),
    # No number-bearing aliases ("1,000 lbs"): they would match a quantity of 1,000 pounds itself.
    ("klb", "klbs", "mlb", "mlbs", "m lb", "m lbs", "k lb", "k lbs", "thousand lb", "thousand lbs",
     "thousand pounds"),
):
    for _name in (_canonical, *_names):
        _THERMAL_ALIASES[_name.lower()] = _canonical


def _token_re(aliases: dict[str, str]) -> re.Pattern[str]:
    # Longest aliases first so "cubic feet" wins over "cf" and "mmbtu" over "btu".
    return re.compile(
        r"(?<![A-Za-z0-9])("
        + "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))
        + r")(?![A-Za-z0-9])",
        re.IGNORECASE,
    )


_UNIT_TOKEN_RE = _token_re(_ALIASES)
_THERMAL_TOKEN_RE = _token_re({**_ALIASES, **_THERMAL_ALIASES})
# Aliases too ambiguous to trust when scanning free text (only accepted as a whole cell).
_AMBIGUOUS_IN_TEXT = {"l", "t", "mt", "st", "dt", "lt", "gl", "cf", "ton", "tons"}


_TWO_UNITS = {"lt", "ton", "tons", "t", "st", "mt", "dt", "gl"}  # long tons or litres; short, long or metric tons


def names(certain: bool = False) -> dict[str, list[str]]:
    """The units a quantity can be in, each with every way of writing it that is read as that unit. ``certain``: without
    those a person can also mean another unit by."""

    out: dict[str, list[str]] = {}
    for alias, unit in _ALIASES.items():
        if certain and alias in _TWO_UNITS:
            continue
        out.setdefault(unit, []).append(alias)
    return out


def is_ambiguous_in_text(word: str) -> bool:
    """Whether ``word`` is a unit alias too ambiguous to trust outside a cell of its own ("St", "T", "L", "CF",
    "Ton": a street, a letter, a cubic foot)."""

    return word.strip(".,:;").lower() in _AMBIGUOUS_IN_TEXT


class UnitError(ValueError):
    """Raised for unknown units or conversions across dimensions."""


@dataclass(frozen=True)
class NormalizedQuantity:
    value: float
    unit: str
    dimension: str
    original_value: float
    original_unit: str
    converted: bool


# A UK (imperial) gallon is 1.2 US gallons. It is no unit we hold: never read as "gal", so no figure is calculated.
_IMPERIAL_GALLON_RE = re.compile(
    r"(?<![A-Za-z])(?:ukg(?:al)?s?(?![A-Za-z])|(?:imperial|imp\.?|u\.?k\.?|british(?!\s+columbia))[\s-]*gal(?:lon)?s?(?![A-Za-z])"
    r"|gal(?:lon)?s?\.?\s*(?:[\(\[,]\s*)?(?:imperial|imp\.?|u\.?k\.?|british(?!\s+columbia))(?![A-Za-z]))", re.IGNORECASE)


_BRACKETED_FIGURE_RE = re.compile(r"\s*[\(\[][^()\[\]]*\d[^()\[\]]*[\)\]]")


def _without_uk_equivalent(text: str) -> str:
    """"1,000 litres (220 imperial gallons)" states litres: the bracketed UK figure only restates it."""

    return _BRACKETED_FIGURE_RE.sub(
        lambda m: "" if _IMPERIAL_GALLON_RE.search(m.group(0)) else m.group(0), text)


def is_imperial_gallon(text: str | None) -> bool:
    return text is not None and _IMPERIAL_GALLON_RE.search(_without_uk_equivalent(str(text).replace("_", " "))) is not None


def canonical_unit(text: str | None, thermal: bool = False) -> str | None:
    """Canonical unit for a whole label ("Therms" -> "therm"), or None if unknown.
    ``thermal`` also knows the district energy units (kBtu, ton-hours, Mlb of steam)."""

    if text is None or is_imperial_gallon(text):
        return None
    key = " ".join(_without_uk_equivalent(str(text)).strip().rstrip(".").replace("(", " ").replace(")", " ").split()).lower()
    return _ALIASES.get(key) or (_THERMAL_ALIASES.get(key) if thermal else None)


def find_unit(text: str | None, thermal: bool = False) -> str | None:
    """First recognizable unit mentioned inside free text ("32,400 MMBtu" -> "MMBtu")."""

    if not text or is_imperial_gallon(text):
        return None
    text = _without_uk_equivalent(text)
    whole = canonical_unit(text, thermal)
    if whole is not None:
        return whole
    for match in (_THERMAL_TOKEN_RE if thermal else _UNIT_TOKEN_RE).finditer(str(text)):
        token = match.group(1).lower()
        if token in _AMBIGUOUS_IN_TEXT:
            continue
        return _ALIASES.get(token) or _THERMAL_ALIASES[token]
    return None


def unit_named(text: str | None, thermal: bool = False) -> str | None:
    """The unit a printed or typed quantity unit stands for, as the recalculation reads it: the whole label ("Therms",
    "CCF"), else a unit mentioned in it; None when it names none."""

    return canonical_unit(text, thermal) or find_unit(text, thermal)


_UNIT_AND_UNIT = re.compile(r"^(.+?)\s*\((.+)\)$")  # "Therms (thm)"
_PER = re.compile(r"\s*/\s*|\s+per\s+", re.IGNORECASE)


def whole_unit(text: str, thermal: bool = False) -> str | None:
    """The unit the WHOLE of a label stands for, with no word or marker left over ("kWh", "(kWh)", "Therms (thm)",
    "hundred cubic feet"); None otherwise."""

    words = re.sub(r"(?i)\bu\.s\.", "US", " ".join(str(text).split())).rstrip(".")
    unit = _ALIASES.get(words.lower()) or canonical_unit(words, thermal)
    if unit is None and (pair := _UNIT_AND_UNIT.match(words)):
        first, second = canonical_unit(pair.group(1), thermal), canonical_unit(pair.group(2), thermal)
        unit = first if first == second else None
    return unit


# The only wording that may stand beside a unit and change nothing about it. Anything else (a digit, "thousand", "net",
# "imperial", "per month", "$", another unit) is wording the calculation would drop and that can change the figure.
HARMLESS_WORDS = frozenset({"used", "usage", "use", "consumed", "consumption", "billed", "metered", "delivered",
                             "purchased", "received", "total", "actual", "estimated", "us", "of"})
_FUEL_WORDS = frozenset({"gas", "natural", "diesel", "propane", "gasoline", "fuel", "oil", "coal", "lpg"})
_PEAK = re.compile(r"(?<![a-z])(?:on\s*/\s*off|on|off)[\s-]*peak(?![a-z])")
_HHV_WORDS = re.compile(r"\(\s*higher heating value\s*\)|(?<![a-z])hhv(?![a-z])", re.IGNORECASE)
_PUNCTUATION = re.compile(r"[\s()\[\].,:;\-\u2013\u2014_/'\u2019\"]*")


def _fuel_fits(word: str, fuel: str) -> bool:
    """Whether a fuel word typed beside a unit can be said of ``fuel`` ("natural_gas", "Diesel", "electricity")."""

    named = set(re.findall(r"[a-z]+", fuel.lower()))
    propane = bool(named & {"propane", "lpg", "liquefied"})
    return {"fuel": True,
            "natural": "natural" in named,
            "gas": propane or "gasoline" in named or ("gas" in named and "oil" not in named),
            "oil": bool(named & {"oil", "diesel"}),
            "diesel": bool(named & {"diesel", "distillate"}),
            "gasoline": "gasoline" in named,
            "propane": propane, "lpg": propane,
            "coal": bool(named & {"coal", "bituminous", "anthracite", "lignite"})}[word]


def _only_harmless_wording(text: str, thermal: bool, fuel: str | None) -> bool:
    """Whether ``text`` is one unit, written once or more, with nothing beside it but punctuation and harmless words.
    A fuel word must fit ``fuel`` where the caller knows it."""

    pattern = _THERMAL_TOKEN_RE if thermal else _UNIT_TOKEN_RE
    words = _PEAK.sub(" ", re.sub(r"\bu\.s\.", "us ", " ".join(text.split()).lower()))
    units = {_ALIASES.get(m.group(1).lower()) or _THERMAL_ALIASES[m.group(1).lower()] for m in pattern.finditer(words)}
    if units != {unit_named(text, thermal)}:
        return False
    rest = re.sub(rf"(?:{pattern.pattern})(?:\(s\)|['\u2019]s(?![a-z]))?", " ", words, flags=re.IGNORECASE)
    for word in re.findall(r"[a-z]+", rest):
        if word not in HARMLESS_WORDS and not (word in _FUEL_WORDS and (fuel is None or _fuel_fits(word, fuel))):
            return False
    return _PUNCTUATION.fullmatch(re.sub(r"[a-z]+", "", rest)) is not None


def leaves_words_out(text: str, thermal: bool = False, fuel: str | None = None) -> bool:
    """Whether ``unit_named`` would read a unit in ``text`` by dropping words that can change the figure: "'000 kWh",
    "thousand therms", "MM gal", "hundreds of cubic feet" or "kWh per day" read as the bare unit. ``thermal`` and
    ``fuel``: those of whatever will read the value."""

    return (unit_named(text, thermal) is not None and whole_unit(text, thermal) is None
            and not _only_harmless_wording(text, thermal, fuel))


def heat_leaves_words_out(text: str, thermal_energy: bool = False, fuel: str | None = None) -> bool:
    """``leaves_words_out`` of a heat content's unit, each side of "<energy>/<unit>" by itself: in "MMBtu/'000 scf" the
    marker is on the side it is per. Every heat content is on the higher heating value, so "HHV" says nothing more.
    No reader knows "thousand lbs" on the side it is per; ``thermal_energy``: the reader knows kBtu."""

    parts = _PER.split(_PEAK.sub(" ", _HHV_WORDS.sub(" ", str(text)).lower()).replace("( )", " ").strip())
    return any(leaves_words_out(part.strip(), thermal_energy and at == 0, fuel) for at, part in enumerate(parts))


def dimension_of(unit: str) -> str:
    try:
        return _UNITS[unit][0]
    except KeyError as exc:
        raise UnitError(f"unknown unit: {unit!r}") from exc


def convert(value: float | int | Decimal, from_unit: str, to_unit: str) -> float:
    """Convert between canonical units of the same dimension (rounded to 6 decimals, for display)."""

    return float(round(_convert(value, from_unit, to_unit), 6))


def convert_exact(value: float | int | Decimal, from_unit: str, to_unit: str) -> float:
    """``convert`` without rounding, for calculations.

    Emissions math must not round intermediate quantities: 20 lb is 0.0090718474 t, and
    rounding it to 0.009072 t shifts a 22,800 GWP result by about 8 lb CO2e.
    """

    return float(_convert(value, from_unit, to_unit))


def _convert(value: float | int | Decimal, from_unit: str, to_unit: str) -> Decimal:
    from_dim, from_size = _UNITS.get(from_unit, (None, None))
    to_dim, to_size = _UNITS.get(to_unit, (None, None))
    if from_dim is None or from_size is None:
        raise UnitError(f"unknown unit: {from_unit!r}")
    if to_dim is None or to_size is None:
        raise UnitError(f"unknown unit: {to_unit!r}")
    if from_dim == FUEL_EQUIVALENT and from_unit != to_unit:
        raise UnitError(f"{from_unit} is a fuel equivalent; it is not convertible without a heating value")
    if from_dim != to_dim:
        raise UnitError(
            f"cannot convert {from_unit} ({from_dim}) to {to_unit} ({to_dim}) without a heating value"
        )
    return Decimal(str(value)) * from_size / to_size


def heat_content_mmbtu_per(value: float | int | Decimal, energy_unit: str, per_unit: str, to_unit: str) -> float:
    """A heat content of ``value`` ``energy_unit`` per ``per_unit`` (1.030 therm per ccf), as MMBtu per ``to_unit``
    (0.00103 per scf). Exact, never rounded: a Btu or therm figure is energy, and ``per_unit`` and ``to_unit`` must
    measure the same thing (gas volume, liquid volume or mass)."""

    if dimension_of(energy_unit) != ENERGY:
        raise UnitError(f"{energy_unit} is not a unit of energy")
    energy = _convert(Decimal(str(value)), energy_unit, "MMBtu")
    return float(energy * _convert(1, to_unit, per_unit))


def normalize_quantity(value: float | int, unit_text: str) -> NormalizedQuantity:
    """Canonicalize ``unit_text`` and apply the extraction normalization policy."""

    unit = canonical_unit(unit_text) or find_unit(unit_text)
    if unit is None:
        raise UnitError(f"unknown unit: {unit_text!r}")
    dimension = dimension_of(unit)
    target = _NORMALIZED_UNIT[dimension] or unit
    converted_value = convert(value, unit, target) if target != unit else float(value)
    return NormalizedQuantity(
        value=converted_value,
        unit=target,
        dimension=dimension,
        original_value=float(value),
        original_unit=unit,
        converted=target != unit,
    )


SUPPORTED_UNITS: tuple[str, ...] = tuple(_UNITS)
