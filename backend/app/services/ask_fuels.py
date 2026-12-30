"""The fuels an answer or a line can name, taken from the product's own lists: the emission factor fuels (stationary and
vehicle), the words a company writes for them (``line_suggest``) and the short names the calculation and the extractor
use. A "word" here stands for the set of EPA fuels it can mean; two words agree when their sets meet."""

from __future__ import annotations

import re
from functools import lru_cache

from backend.app.reference.emission_factor_loader import (
    emission_factor_source,
    emission_factor_source_ids,
    fuel_key_map,
    is_available,
)
from backend.app.services.line_suggest import _ALIASES, _COALS, _DIESEL_OILS, _FUEL_OILS
from backend.app.services.reviewed_evidence import MOBILE_AUTO, STATIONARY_AUTO
from backend.app.services.vehicle_data import FACTOR_FUEL


def key_of(text: str) -> str:
    """A fuel's name as it is compared: "Residual Fuel Oil No. 6", "residual-fuel-oil-no-6" and "... #6" are one."""

    text = re.sub(r"#\s*", " no ", text.lower()).replace(".", " ")
    return " ".join(re.sub(r"\bno(?=\d)", "no ", re.sub(r"[^a-z0-9]+", " ", text)).split())


@lru_cache(maxsize=1)
def _words() -> dict[str, frozenset[str]]:
    names = [f["canonical_name"] for f in fuel_key_map()["fuels"]]
    for source in emission_factor_source_ids():
        if is_available(source):
            names += [r["fuel_type"] for r in emission_factor_source(source).data.get("mobile_co2") or []]
    words: dict[str, set[str]] = {}

    def add(word: str, *fuels: str) -> None:
        words.setdefault(key_of(word), set()).update(fuels)

    for name in dict.fromkeys(names):
        add(name, name)
        short = re.match(r"^(.*?)\s*\(([^)]*)\)$", name)
        if short and short[1] != "Mixed":
            add(short[1], name)  # "Biodiesel (100%)", "Liquefied Petroleum Gases (LPG)"
            add(re.sub(r"\bGases$", "Gas", short[1]), name)
            if re.fullmatch(r"[A-Z]{3}", short[2]):
                add(short[2], name)
    for found in _ALIASES.values():
        for word, fuels in found.items():
            if word != "oil no":
                add(word, *fuels)
    for long, short_name in FACTOR_FUEL.items():
        add(short_name, *words.get(key_of(long), {long}))
    for code, name in (*STATIONARY_AUTO.items(), *MOBILE_AUTO.items()):
        add(code.replace("_", " "), name)
    # ordinary short forms the lists above do not hold
    add("diesel fuel", "Diesel Fuel", *_DIESEL_OILS)
    add("distillate fuel oil", *_DIESEL_OILS)
    for word in ("residual oil", "residual fuel oil"):
        add(word, *(f for f in _FUEL_OILS if f.startswith("Residual")))
    for fuel in _FUEL_OILS:
        number = fuel.rsplit(" ", 1)[1]
        kind = fuel.split()[0].lower()
        for word in (f"{kind} no {number}", f"no {number} {kind} fuel oil", f"no {number} oil", f"no {number} fuel oil"):
            add(word, fuel)
    for fuel in _COALS:
        if not fuel.startswith("Mixed"):
            add(f"{fuel} coal", fuel)
    return {word: frozenset(fuels) for word, fuels in words.items()}


@lru_cache(maxsize=1)
def pattern() -> re.Pattern[str]:
    """Any fuel word in a sentence; the longest wins ("compressed natural gas" is not "natural gas")."""

    def one(word: str) -> str:
        parts = [r"(?:no\.?\s*|#\s*)" if p == "no" else re.escape(p) for p in word.split()]
        out = parts[0]
        for before, part in zip(word.split(), parts[1:], strict=False):
            out += (r"" if before == "no" else r"(?:[\s()<>.-]+)") + part
        return out

    longest_first = "|".join(one(w) for w in sorted(_words(), key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9])(?:{longest_first})(?![A-Za-z0-9])(?:%?\))?", re.IGNORECASE)


def agree(one: str, other: str) -> bool:
    return bool(_words().get(one, frozenset()) & _words().get(other, frozenset()))


def in_key(level2: str) -> str:
    """The fuel a line's Level 2 key names ("distillate-fuel-oil-no-2", "fleet-diesel"), or ""."""

    whole = key_of(level2)
    if whole in _words():
        return whole
    found = [key_of(m.group(0)) for m in pattern().finditer(whole)]
    return max(found, key=len) if found else ""
