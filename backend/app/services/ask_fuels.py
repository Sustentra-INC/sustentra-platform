"""The fuels an answer or a line can name, taken from the product's own lists: the emission factor fuels (stationary and
vehicle), the words a company writes for them (``line_suggest``) and the short names the calculation and the extractor
use. A "word" here stands for the set of EPA fuels it can mean; ``fit`` says how well it names a line's fuel."""

from __future__ import annotations

import re
from functools import lru_cache

from backend.app.reference.emission_factor_loader import (
    emission_factor_source,
    emission_factor_source_ids,
    fuel_key_map,
    is_available,
)
from backend.app.services import ask_words
from backend.app.services.reviewed_evidence import MOBILE_AUTO, STATIONARY_AUTO
from backend.app.services.vehicle_data import FACTOR_FUEL


def key_of(text: str) -> str:
    """A fuel's name as it is compared: "Residual Fuel Oil No. 6", "residual-fuel-oil-no-6" and "... #6" are one."""

    text = re.sub(r"#\s*", " no ", text.lower()).replace(".", " ")
    return " ".join(re.sub(r"\bno(?=\d)", "no ", re.sub(r"[^a-z0-9]+", " ", text)).split())


@lru_cache(maxsize=1)
def _words() -> tuple[dict[str, frozenset[str]], dict[str, frozenset[str]], dict[str, frozenset[str]]]:
    """word -> the fuels it can mean, the fuels it is a name of, and, for a factor source's own name, that fuel."""

    # imported here: at the top they close an import cycle for whoever imports the Ask modules first
    from backend.app.services import ef_source  # noqa: F401 - loads the methodology modules in the order that works
    from backend.app.services.line_suggest import _ALIASES, _COALS, _DIESEL_OILS, _FUEL_OILS

    names = [f["canonical_name"] for f in fuel_key_map()["fuels"]]
    for source in emission_factor_source_ids():
        if is_available(source):
            names += [r["fuel_type"] for r in emission_factor_source(source).data.get("mobile_co2") or []]
    words: dict[str, set[str]] = {}
    own: dict[str, set[str]] = {}
    listed: dict[str, set[str]] = {}

    def add(word: str, *fuels: str) -> None:
        words.setdefault(key_of(word), set()).update(fuels)

    for name in dict.fromkeys(names):
        add(name, name)
        own.setdefault(key_of(name), set()).add(name)
        listed.setdefault(key_of(name), set()).add(name)
        short = re.match(r"^(.*?)\s*\(([^)]*)\)$", name)
        if short and short[1] != "Mixed":
            # "Biodiesel (100%)", "Liquefied Petroleum Gases (LPG)": the name without its brackets, and the initials
            forms = [short[1], re.sub(r"\bGases$", "Gas", short[1])]
            forms += [short[2]] if re.fullmatch(r"[A-Z]{3}", short[2]) else []
            for word in forms:
                add(word, name)
                own.setdefault(key_of(word), set()).add(name)
                listed.setdefault(key_of(word), set()).add(name)
    for found in _ALIASES.values():
        for word, fuels in found.items():
            if word != "oil no":
                add(word, *fuels)
    for long, short_name in FACTOR_FUEL.items():
        add(short_name, *words.get(key_of(long), {long}))
        own.setdefault(key_of(short_name), set()).update(own.get(key_of(long), set()))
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
    return ({word: frozenset(fuels) for word, fuels in words.items()},
            {word: frozenset(fuels) for word, fuels in own.items()},
            {word: frozenset(fuels) for word, fuels in listed.items()})


def is_refrigerant(word: str) -> bool:
    return re.fullmatch(r"R-?\d{2,3}[A-Za-z]{0,2}", word.strip(), re.IGNORECASE) is not None


def known(word: str) -> bool:
    """Whether this is the name of a fuel, an energy type or a refrigerant, and nothing else."""

    return key_of(word) in _words()[0] or key_of(word) in ("electricity", "steam", "heating", "cooling") or is_refrigerant(word)


@lru_cache(maxsize=1)
def pattern() -> re.Pattern[str]:
    """Any fuel word in a sentence; the longest wins ("compressed natural gas" is not "natural gas")."""

    def one(word: str) -> str:
        parts = [r"(?:no\.?\s*|#\s*)" if p == "no" else re.escape(p) for p in word.split()]
        out = parts[0]
        for before, part in zip(word.split(), parts[1:], strict=False):
            out += (r"" if before == "no" else r"(?:[\s()<>.-]+)") + part
        return out

    longest_first = "|".join(one(w) for w in sorted(_words()[0], key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9])(?:{longest_first})(?![A-Za-z0-9])(?:%?\))?", re.IGNORECASE)


def in_words(word: str) -> str:
    """A fuel as a document names it, inside a sentence: as it is when it is a fuel's name, in quotation marks otherwise."""

    return word if not word or known(word) else ask_words.quoted(word, 80)


def fit(word: str, fuel: str) -> int:
    """How well a sentence's word names a line's fuel: 0 not at all, up to 5 for the line's own name."""

    meant, names, listed = _words()
    if not meant.get(word, frozenset()) & meant.get(fuel, frozenset()):
        return 0
    if word == fuel:
        return 5
    if names.get(word, frozenset()) & names.get(fuel, frozenset()):
        return 4  # both are names of one fuel ("LPG" and "Liquefied Petroleum Gases")
    if f" {word} " in f" {fuel} ":
        return 3  # "fuel oil" on a "Distillate Fuel Oil No. 2" line
    # a word for the line's own fuel before one that only shares a looser word with it: "heating oil" is the
    # distillate line's, not the "Diesel Fuel" line's
    return 2 if meant[word] & (listed.get(fuel) or meant[fuel]) else 1


def in_key(level2: str) -> str:
    """The fuel a line's Level 2 key names ("distillate-fuel-oil-no-2", "fleet-diesel"), or ""."""

    whole = key_of(level2)
    if whole in _words()[0]:
        return whole
    found = [key_of(m.group(0)) for m in pattern().finditer(whole)]
    return max(found, key=len) if found else ""
