"""Refrigerant and fire-suppression gas names, and the masses written next to them.

Service records name gases loosely ("R410A", "R-410a", "Puron", "HFC134a", "R-134A",
"FM-200", "Freon 22"). ``find_refrigerant`` returns the name the EPA GHG Emission Factors
Hub uses (Table 11 "HFC-134a", "SF6"; Table 12 "R-410A"), so the GWP lookup is exact, and
the gas family. CFCs, HCFCs and halons are Montreal Protocol gases: the GHG Protocol does
not count them in Scope 1, so the recalculation lists them instead of adding them.

``parse_mass`` reads refrigerant amounts ("4.5 lbs", "4 lb 8 oz", "72 oz", "2.1 kg",
"500 g") into lb or kg; ounces and grams are converted because emission math works in
lb / kg / tonnes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Pure HFCs in the Hub's Table 11, by R-number suffix ("R-134a" is "HFC-134a").
_HFC = ("23", "32", "41", "125", "134", "134a", "143", "143a", "152", "152a", "161", "227ea", "236cb", "236ea",
        "236fa", "245ca", "245fa", "365mfc", "43-10mee",
        "227ca", "245cb", "245ea", "245eb", "263fb", "272ca", "329p")
_HCFC = ("21", "22", "31", "123", "124", "141b", "142b", "225ca", "225cb")
_CFC = ("11", "12", "13", "113", "114", "115", "500", "502", "503")
# Natural and low-GWP refrigerants: not in the Hub tables; the reviewer gives the GWP.
_OTHER = {"717": "R-717 (ammonia)", "290": "R-290 (propane)", "600": "R-600 (butane)",
          "600a": "R-600a (isobutane)", "1270": "R-1270 (propylene)", "1234yf": "R-1234yf",
          "1234ze": "R-1234ze", "1233zd": "R-1233zd", "514a": "R-514A"}

# Trade names seen on HVAC and fire-suppression paperwork.
_TRADE_NAMES: tuple[tuple[str, str, str], ...] = (
    (r"\bfm[- ]?200\b|\bhfc[- ]?227\b", "HFC-227ea", "hfc"),
    (r"\bfe[- ]?13\b", "HFC-23", "hfc"),
    (r"\bfe[- ]?25\b", "HFC-125", "hfc"),
    (r"\bfe[- ]?36\b", "HFC-236fa", "hfc"),
    (r"\bpuron\b|\bgenetron az[- ]?20\b|\bsuva 410a\b", "R-410A", "blend"),
    (r"\bhalon[- ]?(?:1211|1301|2402)\b", "Halon", "halon"),
    (r"\bnovec[- ]?1230\b", "FK-5-1-12 (Novec 1230)", "other"),
)

_FAMILY_WORDS: tuple[tuple[str, str], ...] = (
    (r"\bsul(?:ph|f)ur hexafluoride\b|\bsf[6₆]\b", "SF6"),
    (r"\bnitrogen trifluoride\b|\bnf3\b", "NF3"),
    (r"\bcf4\b|\bpfc[- ]?14\b|\btetrafluoromethane\b", "PFC-14"),
    (r"\bc2f6\b|\bpfc[- ]?116\b|\bhexafluoroethane\b", "PFC-116"),
)

# SF6 spellings staging did not know: a record so written keeps its line key and what was saved under the written name.
_NEW_SF6 = re.compile(r"\bsulfur hexafluoride\b|\bsf₆")

_R_NUMBER = re.compile(r"(?<![a-z0-9])(?:r|refrigerant|freon|hfc|hcfc|cfc)[- ]?(\d{2,4}(?:-10mee)?[a-z]{0,3})(?![a-z0-9])")
_CO2 = re.compile(r"(?<![a-z0-9])(?:r[- ]?744|co2|carbon dioxide)(?![a-z0-9])")


# What a record's refrigerant field may say in words. None of these is an HFC or a PFC.
_OUTSIDE_WORDS: tuple[tuple[str, str], ...] = (
    (r"(?<![a-z])(?:ammonia|nh3)(?![a-z0-9])", _OTHER["717"]),
    (r"(?<![a-z])iso[- ]?butane(?![a-z])", _OTHER["600a"]),
    (r"(?<![a-z])(?<!fluoro)(?<!fluoro-)(?<!fluoro )(?<!iso-)(?<!iso )butane(?![a-z])", _OTHER["600"]),
    (r"(?<![a-z])iso[- ]?pentane(?![a-z])", "R-601a (isopentane)"),
    (r"(?<![a-z])(?<!fluoro)(?<!fluoro-)(?<!fluoro )propane(?![a-z])", _OTHER["290"]),
    (r"(?<![a-z])(?<!fluoro)(?<!fluoro-)(?<!fluoro )propylene(?![a-z])(?! glycol)", _OTHER["1270"]),
)
# An HFO keeps its own name and isomer: the GWP Values document lists them that way.
_HFO = re.compile(r"(?<![a-z0-9])(hfo|hcfo)[- ]?(\d{4}[a-z]{0,3})(\([ez]\))?(?![a-z0-9])")
# Perfluorocarbons by name or R-number.
_PFC = re.compile(r"(?<![a-z0-9])(?:pfc[- ]?(?:c[- ]?(?=318))?(c216|31[- ]10|41[- ]12|51[- ]14|61[- ]16|71[- ]18|91[- ]18|"
                  r"1114|1216|318|218|116|14)|r[- ]?c?[- ]?(318|218|116|14))(?![a-z0-9])")
# A second number written onto the first: "R-32/125", "R-404A+507A".
_SHORTHAND = re.compile(r"(?<![a-z0-9])(?:r|hfc|hcfc|cfc|hfo)[- ]?\d{2,4}[a-z]{0,3}\s*[/+&]\s*(\d{2,4}[a-z]{0,3})"
                        r"(?![a-z0-9]|\.\d|\s*%)(?!\s*(?:lbs?|oz|kg|g|pounds?)(?![a-z]))")
# A gas named only as the one being replaced ("R-404A replaces R-22") is not part of the record.
_OLD_GAS = r"(?:(?:r|refrigerant|freon|hfc|hcfc|cfc|halon)[- ]?\d{2,4}[a-z]{0,3}|sf[6₆]|nf3|co2)(?![a-z0-9])"
_REPLACED = re.compile(rf"(?<![a-z0-9])(?:(?:replaces|replacement for|retrofit from|formerly)\s+{_OLD_GAS}"
                       rf"|{_OLD_GAS}\s+replacement(?=\s*[:)]))")


@dataclass(frozen=True)
class Refrigerant:
    name: str  # the EPA Hub's name when it has one ("R-410A", "HFC-134a", "SF6"), else as written
    family: str  # hfc | pfc | sf6 | nf3 | co2 | blend | hcfc | cfc | halon | other | mixture
    raw: str  # the text it was read from
    canonical: str | None = None  # the gas the reference knows it as, when ``name`` is only how it was written
    barred: tuple[str, ...] = ()  # a mixture's parts that rule out one GWP for the whole

    @property
    def gas(self) -> str:
        return self.canonical or self.name

    @property
    def outside(self) -> bool:
        """Not one of the seven gases: listed as excluded and never counted."""

        return self.family in ("cfc", "hcfc", "halon", "other")

    @property
    def montreal(self) -> bool:
        """CFCs, HCFCs and halons: Montreal Protocol gases, outside the GHG Protocol's Scope 1."""

        return self.family in ("cfc", "hcfc", "halon")


def _from_number(number: str, prefix: str, raw: str) -> Refrigerant | None:
    low = number.lower()
    if prefix == "hcfc" or (prefix != "hfc" and low in _HCFC):
        return Refrigerant(f"HCFC-{low}", "hcfc", raw)
    if prefix == "cfc" or (prefix != "hfc" and low in _CFC):
        return Refrigerant(f"R-{low.upper()}" if low in ("500", "502", "503") else f"CFC-{low}", "cfc", raw)
    if low in _HFC:
        return Refrigerant(f"HFC-{low}", "hfc", raw)
    if low in _OTHER:
        return Refrigerant(_OTHER[low], "other", raw)
    if low == "744":
        return Refrigerant("CO2", "co2", raw)
    # Zeotropic (4xx) and azeotropic (5xx) blends: R-404A, R-407C, R-410A, R-454B, R-507A.
    if re.fullmatch(r"[45]\d\d[a-z]?", low):
        return Refrigerant(f"R-{low.upper()}", "blend", raw)
    return None


def find_refrigerant(text: str) -> Refrigerant | None:
    """The first refrigerant or fire-suppression gas named in ``text``, or None."""

    low = " ".join(str(text).lower().split())
    for pattern, name, family in _TRADE_NAMES:
        match = re.search(pattern, low)
        if match:
            return Refrigerant(match.group(0).title() if family == "halon" else name, family, match.group(0))
    for pattern, name in _FAMILY_WORDS:
        match = re.search(pattern, low)
        if match:
            return Refrigerant(name, "pfc" if name.startswith("PFC") else name.lower(), match.group(0))
    for match in _R_NUMBER.finditer(low):
        prefix = re.match(r"[a-z]+", match.group(0))
        found = _from_number(match.group(1), prefix.group(0) if prefix else "r", match.group(0))
        if found is not None:
            return found
    match = _CO2.search(low)
    if match:
        return Refrigerant("CO2", "co2", match.group(0))
    return None


def _outside_named(low: str) -> list[tuple[int, str, str]]:
    """(position, name, matched text) of each HFO, HCFO, unsaturated R-1xxx, hydrocarbon or ammonia in ``low``."""

    found = [(m.start(), f"{m.group(1).upper()}-{m.group(2)}{(m.group(3) or '').upper()}", m.group(0))
             for m in _HFO.finditer(low)]
    for m in _R_NUMBER.finditer(low):
        if re.fullmatch(r"1[1-4]\d\d[a-z]{0,3}", m.group(1)) and not _HFO.search(m.group(0)):
            found.append((m.start(), _OTHER.get(m.group(1), f"R-{m.group(1)}"), m.group(0)))
    for pattern, name in _OUTSIDE_WORDS:
        found.extend((m.start(), name, m.group(0)) for m in re.finditer(pattern, low))
    return sorted(found)


def _key(name: str) -> str:
    """One key per substance: "R-1234yf" and "HFO-1234yf" are one gas, and an HFO's isomer may be left off."""

    return re.sub(r"\([ez]\)$", "", re.sub(r"^(?:hfo|hcfo|r)-(?=1\d{3})", "", name.lower()))


def _named(low: str) -> list[str]:
    """Every different gas ``low`` names, in the order it first names them."""

    found: list[tuple[int, str]] = [(start, name) for start, name, _ in _outside_named(low)]
    for pattern, name, family in _TRADE_NAMES:
        found.extend((m.start(), m.group(0).title() if family == "halon" else name) for m in re.finditer(pattern, low))
    for pattern, name in _FAMILY_WORDS:
        found.extend((m.start(), name) for m in re.finditer(pattern, low))
    pfc = [(m.start(), m.end(), f"PFC-{(m.group(1) or m.group(2)).replace(' ', '-')}") for m in _PFC.finditer(low)]
    found.extend((start, name) for start, _, name in pfc)
    numbers = [(m.start(), m.group(1), re.match(r"[a-z]+", m.group(0)), m.group(0)) for m in _R_NUMBER.finditer(low)
               if not any(m.start() < end and start < m.end() for start, end, _ in pfc)]
    # a second number written onto the first ("R-32/125")
    numbers += [(m.start(1), m.group(1), None, m.group(1)) for m in _SHORTHAND.finditer(low)
                if m.group(1) in {*_HFC, *_HCFC, *_CFC, *_OTHER} or re.fullmatch(r"[45]\d\d[a-z]?", m.group(1))]
    for start, number, prefix, raw in numbers:
        gas = _from_number(number, prefix.group(0) if prefix else "r", raw)
        if gas is not None:
            found.append((start, gas.name))
    found.extend((m.start(), "CO2") for m in _CO2.finditer(low))
    out: dict[str, str] = {}
    for _, name in sorted(found):
        out.setdefault(_key(name), name)
    return list(out.values())


def _family(name: str) -> str:
    """The family of a gas by the name ``_named`` gives it."""

    if name.startswith("Halon"):
        return "halon"
    for prefix, family in (("HCFC-", "hcfc"), ("CFC-", "cfc"), ("HFC-", "hfc"), ("PFC-", "pfc"), ("SF6", "sf6"),
                           ("NF3", "nf3"), ("CO2", "co2")):
        if name.startswith(prefix):
            return family
    if name in ("R-500", "R-502", "R-503"):
        return "cfc"
    return "blend" if re.fullmatch(r"R-[45]\d\d[A-Z]?", name) and name != "R-514A" else "other"


_HYDROCARBONS = {_OTHER["290"], _OTHER["600"], _OTHER["600a"], _OTHER["1270"], "R-601a (isopentane)"}


def _listed_blend(blend: str, others: list[str]) -> bool:
    """True when ``blend`` is a blend whose make-up the reference holds and every one of ``others`` is a part of it."""

    # here, not at the top: the reference reads refrigerant names with this module
    from backend.app.reference.emission_factor_loader import default_emission_factor_reference

    parts = default_emission_factor_reference().blend_parts(blend) if _family(blend) == "blend" else None
    if parts is None:
        return False
    components = {_key(name) for part, _ in parts for name in _named(part.lower())}
    return all(_key(name) in components for name in others)


def _bracketed_make_up(blend: str, low: str) -> bool:
    """True when ``blend`` is a blend we hold no make-up for and every other gas in ``low`` is an HFC, PFC or HFO in
    brackets after it ("R-454B (R-32/R-1234yf)")."""

    from backend.app.reference.emission_factor_loader import default_emission_factor_reference

    if _family(blend) != "blend" or default_emission_factor_reference().blend_parts(blend) is not None:
        return False
    plain = re.sub(r"\([ez]\)", "", low)  # an isomer's brackets are part of its name
    parts = [n for inside in re.findall(r"\(([^()]*)\)", plain) for n in _named(inside)]
    return (_named(re.sub(r"\([^()]*\)", " ", plain)) == [blend]
            and all(_family(n) in ("hfc", "pfc") or _key(n).startswith(("1234", "1336")) for n in parts))


def read_refrigerant(value: str) -> Refrigerant | None:
    """What a record's refrigerant field names, the whole field:

    * one gas, with or without a "%" or a purity: that gas;
    * a blend whose make-up the reference holds, followed only by its own parts: that blend;
    * a blend we hold no make-up for, followed in brackets only by HFCs, PFCs or HFOs: that blend;
    * only gases outside the seven: excluded;
    * any other list of gases: a mixture, whose make-up is not known.

    ``name`` is the one ``find_refrigerant`` gives, else the text (line keys and saved GWPs are kept by it);
    ``gas`` is the gas the reference knows it as. A gas named only as the one being replaced is left out."""

    text = " ".join(str(value).split())
    low = text.lower()
    current = _REPLACED.sub(" ", low)
    replaced = current != low and bool(_named(current))  # another gas is left, so the old one is not the record's
    if replaced:
        low = " ".join(current.split())
    names = _named(low)
    staged = find_refrigerant(low if replaced else text)
    if not names:
        return staged
    named = staged if find_refrigerant(_NEW_SF6.sub(" ", low)) else None  # None: the key is the text as written
    if len(names) == 1:
        gas = names[0]
    elif _listed_blend(names[0], names[1:]) or _bracketed_make_up(names[0], low):
        gas = names[0]
        named = Refrigerant(gas, "blend", low)
    else:
        families = [_family(n) for n in names]
        if all(f in ("cfc", "hcfc", "halon", "other") for f in families):
            family = "other" if "other" in families else families[0]
            return Refrigerant(text, family, low)
        barred = tuple(n for n, f in zip(names, families) if f in ("cfc", "hcfc", "halon") or n in _HYDROCARBONS)
        return Refrigerant(text.upper(), "mixture", low, barred=barred)
    return Refrigerant(named.name if named else text, _family(gas), low, gas)


def is_mixture(value: str) -> bool:
    """A written list of gases whose make-up is not known (``read_refrigerant``)."""

    found = read_refrigerant(value)
    return found is not None and found.family == "mixture"


# =========================================================================================
# Masses
# =========================================================================================
_NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
_LB = r"(?:lbs?\.?|pounds?|#)"
_OZ = r"(?:oz\.?|ounces?)"
_KG = r"(?:kgs?\.?|kilograms?)"
_G = r"(?:g|grams?)"
_LB_OZ = re.compile(rf"(?<![\d.]){_NUM}\s*{_LB}\s*,?\s*(?:and\s+)?{_NUM}\s*{_OZ}(?![a-z])", re.I)
_SINGLE = re.compile(rf"(?<![\d.]){_NUM}\s*(?:({_LB})|({_OZ})|({_KG})|({_G}))(?![a-z0-9])", re.I)
_SPACE_GROUPED = re.compile(rf"\s*[1-9]\d{{0,2}}(?:[ \u00a0\u202f]\d{{3}})+(?:\.\d+)?\s*(?:{_LB}|{_OZ}|{_KG}|{_G})\.?\s*", re.I)
_BARE = re.compile(rf"^\s*{_NUM}\s*$")


@dataclass(frozen=True)
class Mass:
    value: float
    unit: str  # "lb" or "kg"
    raw: str
    converted: bool = False  # ounces -> lb or grams -> kg


def _num(text: str) -> float:
    return float(text.replace(",", ""))


def parse_mass(text: str, default_unit: str | None = None) -> Mass | None:
    """A refrigerant amount in lb or kg. A bare number takes ``default_unit`` (from a
    column header such as "Added (lb)"); without one it is not a mass."""

    raw = str(text)
    if _SPACE_GROUPED.fullmatch(raw):  # "1 250 lb" is 1,250 lb, not 250
        raw = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3})", "", raw)
    match = _LB_OZ.search(raw)
    if match:
        return Mass(_num(match.group(1)) + _num(match.group(2)) / 16, "lb", match.group(0), converted=True)
    match = _SINGLE.search(raw)
    if match:
        value = _num(match.group(1))
        if match.group(2):
            return Mass(value, "lb", match.group(0))
        if match.group(3):
            return Mass(value / 16, "lb", match.group(0), converted=True)
        if match.group(4):
            return Mass(value, "kg", match.group(0))
        return Mass(value / 1000, "kg", match.group(0), converted=True)
    match = _BARE.match(raw)
    if match and default_unit:
        unit = mass_unit(default_unit)
        if unit == "oz":
            return Mass(_num(match.group(1)) / 16, "lb", raw.strip(), converted=True)
        if unit == "g":
            return Mass(_num(match.group(1)) / 1000, "kg", raw.strip(), converted=True)
        if unit in ("lb", "kg"):
            return Mass(_num(match.group(1)), unit, raw.strip())
    return None


def mass_unit(text: str | None) -> str | None:
    """lb / oz / kg / g named in a header or label ("Added (lbs)", "Qty (kg)"), else None."""

    if not text:
        return None
    low = str(text).lower()
    if re.search(r"(?<![a-z])(?:lbs?|pounds?)(?![a-z])", low):
        return "lb"
    if re.search(r"(?<![a-z])(?:oz|ounces?)(?![a-z])", low):
        return "oz"
    if re.search(r"(?<![a-z])(?:kgs?|kilograms?)(?![a-z])", low):
        return "kg"
    if re.search(r"(?<![a-z])(?:g|grams?)(?![a-z])", low):
        return "g"
    return None
