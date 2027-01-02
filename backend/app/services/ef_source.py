"""The emission factor source of a calculation (BE-11e): per scope from the Methodology review, per line as a pick.

The sources are listed in ``reference-data/emission-factors/sources.json`` (``emission_factor_loader``). Only those with
``available: true`` are loaded and can give a number. There is no default source: the source is the user's decision,
accepted on Methodology review, and the system never picks or switches one (product owner, 24 Dec 2026).

* **Per scope and table.** Each Scope 1 / Scope 2 factor row of the Methodology review (``factor:scope1:*``,
  ``factor:scope2:*``) holds the company's free text (``database``; an older row may still hold an ``edition``) and may
  hold a structured ``source_id``. A confirmed (accepted) row names a source: its ``source_id`` when set, else the id
  the free text maps to (``normalise``). Each table of a scope (``SCOPE_TABLES``) is calculated on the only accepted
  source that supplies it. Nothing accepted, a source that is not loaded yet, or several to choose between leave the
  figures that need a factor empty, with why.
* **Per line.** A line's ``ef_source`` choice (a decision on the line) picks another source for it: every gas of the
  line, and with it the line, its category and its scope totals. A stationary line can be moved to any of
  ``STATIONARY_SOURCE_IDS`` once a source is accepted (Claire's calculation panel spec, 28 Dec 2026); every other line
  to an accepted source only, and a pick of one that is not leaves the line empty.
* **Matching.** A factor row is found by emission category, then fuel, then gas, then unit (``availability``). A source
  with no row for the fuel, no value for a gas, or no factor in the unit the line is measured in gives no factor:
  the line is never calculated from another source in its place (``NO_FACTOR``).

The GWP set is not touched here (a stationary line's own: ``line_gwp``).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain import fuel_units
from backend.app.reference.emission_factor_loader import (  # noqa: F401 - DEFAULT_SOURCE_ID is re-read by decisions
    DEFAULT_SOURCE_ID, KNOWN_SOURCE_IDS, NO_SOURCE, NO_SOURCE_NAME, OFFERED_SOURCE_IDS, SOURCE_EDITIONS, SOURCE_PATHS, EmissionFactorNotFoundError,
    emission_factor_source, fuel_key, is_available, source_catalog, source_supplies,
)
from backend.app.services import line_gwp, workpaper_item_service

KIND = "methodology"
SOURCE_IDS: tuple[str, ...] = tuple(SOURCE_PATHS)  # the sources whose values are loaded (retired ones included)
# The loaded sources a calculation line can be calculated on. A residual mix (Green-e) is no line's source: it is read by
# market-based electricity only, and only when accepted.
LINE_SOURCE_IDS: tuple[str, ...] = tuple(s for s in SOURCE_IDS if source_catalog()[s]["supplies"] != ["electricity_residual"])
# The sources of the calculation panel's dropdown (Claire's spec, rows 13 and 41), accepted on Methodology review or not.
STATIONARY_SOURCE_IDS: tuple[str, ...] = ("epa_ghg_hub_2025", "epa_ghg_hub_2024", "epa_40cfr98_subpart_c")
PANEL_NAME = {"epa_ghg_hub_2025": "EPA GHG Emission Factors Hub 2025"}  # as the spec's dropdown says it, like Hub 2024's own name
# The sources a list offers (a scope's, a line's): loaded and not retired. The ids a stored decision may name are
# ``KNOWN_SOURCE_IDS`` (they also hold the retired ones and those not loaded yet).
OFFERED_IDS: tuple[str, ...] = OFFERED_SOURCE_IDS
SCOPES = ("s1", "s2")
ROW_PREFIX = {"s1": "factor:scope1", "s2": "factor:scope2"}
SCOPE_LABEL = {"s1": "Scope 1", "s2": "Scope 2"}
# What the system calls a source: its file name without the extension (sources.json ``name``).
SHORT_LABEL = {sid: entry["name"] for sid, entry in source_catalog().items()}
SHORT_EDITION = {sid: entry["short_citation"] for sid, entry in source_catalog().items()}  # a trace's year
# The tables each scope reads: Scope 1 stationary and mobile fuels, Scope 2 grid electricity and steam and heat.
SCOPE_TABLES = {"s1": ("stationary", "mobile"), "s2": ("electricity_location", "steam_heat")}
LEAD_TABLE = {"s1": "stationary", "s2": "electricity_location"}  # the table that names the scope's ``source_id``
CHOICE_ID = "ef_source"  # the line choice
STATIONARY = "stationary_combustion"  # the emission category the factor tables below are for

NO_FACTOR = "no_factor_in_source"  # the coded reason: the chosen source has no factor for the fuel, gas or unit
GAS_KEYS = {"CO2": ("co2_kg_per_mmbtu", "co2_kg_per_unit"), "CH4": ("ch4_g_per_mmbtu", "ch4_g_per_unit"),
            "N2O": ("n2o_g_per_mmbtu", "n2o_g_per_unit")}
GASES = tuple(GAS_KEYS)

# Why a scope (or one of its tables) has no source: nothing accepted, text that maps to no source (or to several), more
# than one accepted source to choose between, or an accepted source whose values are not loaded yet. The system never
# picks, switches or defaults a source (product owner, 24 Dec 2026): the figures that need one stay empty.
NO_DECISION, UNMAPPED, SEVERAL, AMBIGUOUS = "no_decision", "unmapped", "several_sources", "ambiguous"
NOT_LOADED = "source_not_loaded"
# the code a line and its trace carry for it
UNCONFIRMED_FLAG, AMBIGUOUS_FLAG = "ef_source_unconfirmed", "ef_source_ambiguous"
NOT_LOADED_FLAG, SEVERAL_FLAG = "ef_source_not_loaded", "ef_source_not_picked"
NOT_ACCEPTED_FLAG = "ef_source_not_accepted"  # a line pinned to a source that is not one of the accepted ones
FOLLOW_SCOPE = "follow_scope"  # a line's stored choice to follow its scope's source (no pick of its own)
# the scope table each family of calculation line reads (cooling reads none: it is not calculated)
FAMILY_TABLE = {"stationary": "stationary", "mobile": "mobile", "electricity": "electricity_location",
                "steam": "steam_heat", "heat": "steam_heat"}

_CFR = re.compile(r"\b(40\s*cfr|cfr\s*(part\s*)?98|part\s*98|subpart\s*c|c-1|c-2)\b", re.I)
_HUB = re.compile(r"\b(hub|ghg\s+emission\s+factors|emission\s+factors\s+hub)\b", re.I)
_EGRID = re.compile(r"\begrid", re.I)
_GREEN_E = re.compile(r"\bgreen[\s-]*e\b|\bresidual\s+mix\b", re.I)
_UK = re.compile(r"\b(desnz|beis|defra)\b|\buk\s+gov(ernment)?\b|\bgovernment\s+(ghg\s+)?conversion\s+factors\b", re.I)
_YEAR = re.compile(r"(?<!\d)(20\d\d)(?!\d)")
_EGRID_YEAR = re.compile(r"\begrid\s*20\d\d", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|june?|july?|aug|sep|oct|nov|dec)[a-z]*\.?"
_RELEASED = r"(?:released|published|issued|updated)\s+(?:in\s+)?"
# the release date written after "eGRID2023" (kept: the name and edition, group 1)
_EGRID_RELEASE = re.compile(
    rf"(\begrid\s*2023(?:\s*rev\.?\s*\d+)?)(?:\s*\(\s*(?:{_RELEASED})?(?:{_MONTH}\s+)?(?:\d{{1,2}},?\s+)?20\d\d(?:\s+release)?\s*\)"
    rf"|\s*,?\s*(?:{_RELEASED}(?:{_MONTH}\s+)?|{_MONTH}\s+)20\d\d(?:\s+release)?)", re.I)
_PATTERNS = {"cfr": _CFR, "hub": _HUB, "egrid": _EGRID, "green_e": _GREEN_E, "uk": _UK}
_FAMILY_NAME = {"cfr": "40 CFR Part 98", "hub": "EPA GHG Emission Factors Hub", "egrid": "eGRID",
                "green_e": "Green-e residual mix", "uk": "UK Government conversion factors"}
_SOURCE_OF = {"cfr": "epa_40cfr98_subpart_c", "egrid": "egrid_2023", "green_e": "green_e_residual_mix_2025",
              "uk": "desnz_ghg_conversion_2026"}  # the families with one source each
_GREEN_E_CERTIFIED = re.compile(r"\bgreen[\s-]*e\b[®™]?[\s-]*(?:energy\s+)?(?:certified|certification|certificates?|recs?\b)",
                                re.I)
_AIB = re.compile(r"\bAIB\b")
# A plain list of sources (``_plain_list``): [what it is for:] name [for ...] (mark name ...)*. ``own`` holds the years
# of the source itself; a Hub may describe itself by its table and eGRID in parentheses after it.
_EPA = r"(?:the\s+)?(?:u\.?s\.?\s+)?(?:epa(?:['’]s)?\s+)?"
_DESCRIPTION = r"(?:table\s*\d+|egrid(?:\s*20\d\d)?(?:\s+(?:sub-?regions?|rates|factors|data))?)"
_NAMES = {family: re.compile(rf"(?P<own>{name})(?![\w-]){after}", re.I) for family, name, after in (
    ("hub", rf"(?:20\d\d\s+)?{_EPA}(?:20\d\d\s+)?(?:(?:ghg\s+)?emission\s+factors\s+hub|ghg\s+emission\s+factors|"
            r"(?:ghg\s+)?hub)(?:\s+20\d\d|\s*\(\s*20\d\d\s*\))?",
     rf"(?:\s*\(\s*{_DESCRIPTION}(?:\s*,\s*{_DESCRIPTION})*\s*\))?"),
    ("egrid", rf"{_EPA}egrid(?:\s*20\d\d)?(?:\s*rev\.?\s*\d+)?", ""),
    ("green_e", r"(?:the\s+)?(?:20\d\d\s+)?(?:green[\s-]*e(?![\w])[®™]?(?:\s+residual\s+mix(?:\s+emissions?)?(?:\s+rates?)?)?"
                r"|residual\s+mix)(?:\s*\(\s*20\d\d(?:\s+data)?\s*\))?", ""),
    ("cfr", rf"{_EPA}(?:(?:40\s*)?cfr\s*(?:part\s*)?98|part\s*98|40\s*cfr|subpart\s*c)(?:,?\s*subpart\s*c)?"
            r"(?:\s*\(\s*tables?\s*c-1(?:\s*and\s*c-2)?\s*\)|\s+tables?\s*c-1(?:\s*and\s*c-2)?)?", ""),
    ("uk", r"(?:the\s+)?(?:20\d\d\s+)?(?:uk\s+)?(?:government\s+(?:ghg\s+)?conversion\s+factors(?:\s+for\s+company\s+"
           r"reporting)?|(?:desnz|beis|defra)(?:\s+(?:ghg\s+)?conversion\s+factors)?)(?:\s+20\d\d)?", ""))}
_USE = (r"(?:(?:stationary|mobile)(?:\s+and\s+(?:stationary|mobile))?(?:\s+(?:combustion|fuels?|sources?))?|"
        r"fuels?(?:\s+combustion)?|(?:grid\s+|purchased\s+)?electricity|steam(?:\s+and\s+heat)?|heat|"
        r"(?:location|market)[\s-]+based(?:\s+(?:electricity|emissions))?|scope\s*[12])")
_PREFIX = re.compile(rf"(?:{_USE}\s*:\s*)?", re.I)
_PURPOSE = re.compile(rf"(?:\s+for\s+(?:the\s+)?{_USE}(?![\w-])|\s*\(\s*{_USE}\s*\))?", re.I)
_LIST_MARK = re.compile(r"(?:\s*(?:[,;+&\n]|\band\b))+\s*", re.I)
_END = re.compile(r"\s*\.?\s*$")
_EGRID_ASIDE = re.compile(r"\([^()]*egrid[^()]*\)", re.I)
_NO_PARTICULAR_SOURCE = re.compile(
    r"(?=.*\b(epa|environmental\s+protection\s+agency|emission\s+factors?)\b)"
    r"(?:\b(?:the|u\.?s\.?|united\s+states|epa(?:['’]s)?|environmental\s+protection\s+agency|ghg|greenhouse\s+gas|"
    r"emissions?|factors?|database|20\d\d)\b|[\s,.()\-])+", re.I)
# Green-e is taken only from words that are the residual mix's own name: once the name and the words that describe it
# (its rates, year, table, region) are taken out, nothing may be left. Certificates, tariffs, another market's residual
# mix or "not available" name no source.
_DASHES = str.maketrans({**dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-"), "®": " ", "™": " ", "©": " "})
# What counts as mentioning one: also Green-e's own column heading ("Adjusted System Mix") and "residual" beside Green-e.
_MIX_WORDS = re.compile(r"\bresidual[\s-]*mix|\badjusted[\s-]+system[\s-]+mix", re.I)
_GREEN_E_WORD = re.compile(r"\bgreen[\s-]*e\b", re.I)
_RESIDUAL_WORD = re.compile(r"\bresidual\b", re.I)
_MIX_NAME = re.compile(r"\bgreen[\s-]*e(?:\s+energy(?=[\s-]+residual))?\b|\bresidual[\s-]*mix\b", re.I)
_MIX_FILLER = re.compile(
    r"\b(?:the|u\.?s\.?|emissions?|rates?|factors?|table|data|edition|published|by|for|market[\s-]*based|"
    r"(?:egrid(?:20\d\d)?[\s-]*)?sub-?regions?|20\d\d)(?!\w)", re.I)

# Sources with one edition: the id and the years the free text may carry for it.
EGRID, GREEN_E, UK_GOV = "egrid_2023", "green_e_residual_mix_2025", "desnz_ghg_conversion_2026"
_ONE_EDITION = {EGRID: {"2023"}, GREEN_E: {"2025", "2023"}, UK_GOV: {"2026"}}


_FAMILY_SOURCE = {"egrid": EGRID, "green_e": GREEN_E, "uk": UK_GOV}  # the families that have one source each


def _residual_mix_spans(text: str) -> Iterator[tuple[int, int]]:
    """The stretches of ``text`` that mention a residual mix, left to right: its name, or everything from "Green-e" to
    the last "residual" after it (or from "residual" to the last "Green-e"). Each word is looked for once over the
    text: one pattern with ``.*`` between them took seconds on a long text."""

    names = [m.span() for m in _MIX_WORDS.finditer(text)]
    green = [m.span() for m in _GREEN_E_WORD.finditer(text)]
    residual = [m.span() for m in _RESIDUAL_WORD.finditer(text)]
    name = first_green = first_residual = 0
    position = 0
    while True:
        while name < len(names) and names[name][0] < position:
            name += 1
        while first_green < len(green) and green[first_green][0] < position:
            first_green += 1
        while first_residual < len(residual) and residual[first_residual][0] < position:
            first_residual += 1
        found: list[tuple[int, int]] = [names[name]] if name < len(names) else []
        if first_green < len(green) and residual and residual[-1][0] >= green[first_green][1]:
            found.append((green[first_green][0], residual[-1][1]))
        if first_residual < len(residual) and green and green[-1][0] >= residual[first_residual][1]:
            found.append((residual[first_residual][0], green[-1][1]))
        if not found:
            return
        start, end = min(found, key=lambda span: span[0])  # of two that start together, the name is the one taken
        yield start, end
        position = end


def _mentions_residual_mix(text: str) -> bool:
    return next(_residual_mix_spans(text), None) is not None


def _without_residual_mix(text: str) -> str:
    """``text`` with each mention of a residual mix replaced by a space."""

    kept: list[str] = []
    position = 0
    for start, end in _residual_mix_spans(text):
        kept += [text[position:start], " "]
        position = end
    return "".join([*kept, text[position:]])


def _is_the_residual_mix(text: str) -> bool:
    rest, named = _MIX_NAME.subn(" ", text)
    return bool(named) and not re.search(r"[^\W_]", _MIX_FILLER.sub(" ", rest))


def _residual_unread(rows: list[dict[str, Any]]) -> str | None:
    """Why there is no market-based figure: an accepted Scope 2 row mentions a residual mix and is not read as the one
    Sustentra has. No other row's source stands in for it."""

    words = [" ".join(" ".join(str(v.get(k) or "") for k in ("database", "edition")).split()) for v in rows
             if v.get("source_id") not in KNOWN_SOURCE_IDS
             and _mentions_residual_mix(f"{v.get('database') or ''} {v.get('edition') or ''}".translate(_DASHES))
             and GREEN_E not in sources_named(v.get("database"), v.get("edition")).taken]
    if not words:
        return None
    named = ", ".join(f"\u201c{w}\u201d" for w in dict.fromkeys(words))
    return (f"No market-based figure: it isn't clear which residual mix the accepted {named} means. Sustentra has the "
            f"2025 Green-e residual mix.")


def _families(text: str) -> set[str]:
    """Which families of source the text names, for the mapping: ``cfr``, ``hub``, ``egrid``, ``green_e``, ``uk``. Only a
    source whose values are loaded can make text ambiguous: a mention of a family that is not loaded yet beside a
    loaded one is ignored, so text that mapped before still maps the same, and so is a residual mix mention beside
    another source. An eGRID mention beside the Hub or Green-e is not another source (both describe themselves by it),
    nor beside 40 CFR 98 (fuels; eGRID has electricity only)."""

    text = text.translate(_DASHES)
    found = set()
    if _CFR.search(text):
        found.add("cfr")
    if _HUB.search(text):
        found.add("hub")
    if _GREEN_E.search(text):
        found.add("green_e")
    if _UK.search(text):
        found.add("uk")
    if _EGRID.search(text) and not found & {"hub", "green_e", "cfr"}:
        found.add("egrid")
    loaded = {f for f in found if f not in _FAMILY_SOURCE or is_available(_FAMILY_SOURCE[f])}
    if len(found) > 1:
        loaded.discard("green_e")  # a residual mix beside another source supplies another table: it does not compete
    return loaded or found


def names_several(database: Any, edition: Any = None) -> bool:
    """True when the free text names more than one of the sources (the Hub and 40 CFR 98, Green-e and DESNZ...) that
    compete with each other."""

    return len(_families(f"{database or ''} {edition or ''}")) > 1


def _one_source(families: set[str], years_of: str) -> str | None:
    """The source of text that reads as one family: the family's edition by the years in ``years_of``, or None."""

    if len(families) != 1:
        return None
    (family,) = families
    if family == "green_e" and not _is_the_residual_mix(years_of.translate(_DASHES)):
        return None
    if family == "cfr":
        return "epa_40cfr98_subpart_c"
    found = set(_YEAR.findall(years_of))
    if family == "hub":
        if len(found) == 1 and found <= {"2024", "2025"}:
            return "epa_ghg_hub_2025" if "2025" in found else "epa_ghg_hub_2024"
        return None
    source_id = _FAMILY_SOURCE[family]
    return source_id if found <= _ONE_EDITION[source_id] else None


def _without_look_alikes(text: str) -> str:
    """``text`` without what reads like the Green-e residual mix and is not: Green-e certified certificates, and the
    AIB's residual mix."""

    text = _GREEN_E_CERTIFIED.sub(" ", text)
    return _without_residual_mix(text) if _AIB.search(text) else text


def _read_as_one(raw: str) -> str | None:
    """The one source the text reads as when it is not a plain list of sources."""

    found = _one_source(_families(raw), raw)
    return None if found == GREEN_E and not _GREEN_E.search(_without_look_alikes(raw)) else found


def _plain_list(raw: str) -> list[str] | None:
    """The sources of text that is nothing but source names, each with its own year, edition or release date and at
    most what it is for, joined by plain list marks. None for any other text: a word this does not know could deny or
    replace a source. "or" is not a list."""

    text = _EGRID_RELEASE.sub(r"\1", raw).strip()
    found: dict[str, str] = {}
    at = 0
    while True:
        at = _PREFIX.match(text, at).end()  # type: ignore[union-attr]  # may match nothing, never fails
        names = [(m.end(), family, m) for family, pattern in _NAMES.items() if (m := pattern.match(text, at))]
        if not names:
            return None
        end, family, match = max(names, key=lambda n: n[0])
        source_id = _one_source({family}, match["own"])
        if source_id is None or found.setdefault(family, source_id) != source_id:
            return None
        at = _PURPOSE.match(text, end).end()  # type: ignore[union-attr]
        if _END.match(text, at):
            return list(found.values())
        mark = _LIST_MARK.match(text, at)
        if not mark:
            return None
        at = mark.end()


@dataclass(frozen=True)
class Named:
    """What a row's free text names: the sources taken as accepted, and those it mentions that were not taken (the
    source's id, None when its edition can't be told, and the name to say it by)."""

    taken: tuple[str, ...] = ()
    not_taken: tuple[tuple[str | None, str], ...] = ()


def sources_named(database: Any, edition: Any = None) -> Named:
    """Every source a Methodology row's free text names. There is no default, and no source is taken that the text does
    not name.

    Several are taken only from a plain list of source names (``_plain_list``). Any other text reads as the one source
    it did before (``_read_as_one``), or none: an unclear row never turns an empty figure into a number. A source that
    has a table of the one the text already read as is not added to it: that would empty a figure."""

    raw = f"{database or ''} {edition or ''}".translate(_DASHES)
    before = _read_as_one(raw)
    listed = _plain_list(raw)
    if listed is None:
        taken = [before] if before else []
    elif before is None or before == GREEN_E:
        taken = listed
    else:
        taken = [s for s in listed if s == before or not _share_a_table(s, before)]
    said = _without_look_alikes(raw)
    mentioned = [family for family, pattern in _PATTERNS.items() if pattern.search(said)]
    if len(mentioned) < 2:
        return Named(tuple(taken))
    left: list[tuple[str | None, str]]
    if listed is not None:  # recognised as a whole: only a source kept out above is left
        left = [(s, label_of(s)) for s in listed if s not in taken]
    else:
        held = {_family_of(s) for s in taken}
        left = [(source_id, label_of(source_id) if source_id else _FAMILY_NAME[f])
                for f in mentioned if f not in held for source_id in (_SOURCE_OF.get(f),)]
    return Named(tuple(taken), tuple(left))


def _family_of(source_id: str) -> str:
    return next((f for f, s in _SOURCE_OF.items() if s == source_id), "hub")


def _share_a_table(a: str, b: str) -> bool:
    return bool(set(source_catalog()[a]["supplies"]) & set(source_catalog()[b]["supplies"]))


def normalise(database: Any, edition: Any = None) -> str | None:
    """The one source id a Methodology row's free text reads as, or None when it names none of the listed sources, or
    several with none to put first (``sources_named`` gives them all). The id may be one that is not loaded yet (the
    DESNZ conversion factors): ``scope_choice`` never uses such a source for a number.

    "40 CFR Part 98 Subpart C" is Subpart C whatever the year. The EPA Hub is read by its edition year: 2025 or 2024; any
    other year, or none, is None. eGRID, Green-e / "residual mix" and
    DESNZ / BEIS / DEFRA / "UK Government conversion factors" have one edition each: no year, or that edition's year,
    maps; another year is None. In a plain list of sources each year is its own source's, and a release date after
    "eGRID2023" is not an edition. ``edition`` is only read from a
    row stored before the Year column was dropped."""

    taken = sources_named(database, edition).taken
    if len(taken) < 2:
        return taken[0] if taken else None
    before = _read_as_one(f"{database or ''} {edition or ''}".translate(_DASHES))
    if before is not None and before != GREEN_E:
        return before
    others = [s for s in taken if s != GREEN_E]
    return others[0] if len(others) == 1 and not names_several(database, edition) else None


def states_a_source(value: Any) -> bool:
    """True when a factor row's value names something as its source (words, or a picked id)."""

    if not isinstance(value, Mapping):
        return False
    return value.get("source_id") in KNOWN_SOURCE_IDS or bool(str(value.get("database") or "").strip())


def source_of_row(value: Any) -> str | None:
    """The listed source a factor row's value names: its ``source_id`` when set, else what its words map to."""

    if not isinstance(value, Mapping):
        return None
    explicit = value.get("source_id")
    return explicit if explicit in KNOWN_SOURCE_IDS else normalise(value.get("database"), value.get("edition"))


def sources_of_row(value: Any) -> Named:
    """Every source a factor row's value names: its ``source_id`` when set, and then nothing its words add; else what
    its words name (``sources_named``)."""

    if not isinstance(value, Mapping):
        return Named()
    explicit = value.get("source_id")
    if explicit in KNOWN_SOURCE_IDS:
        return Named((str(explicit),))
    return sources_named(value.get("database"), value.get("edition"))


def label_of(source_id: str) -> str:
    return SHORT_LABEL.get(source_id, source_id) if source_id != NO_SOURCE else NO_SOURCE_NAME


# Labels this system showed before the database names were adopted (Claire, 16 Dec 2026), by the name each is shown as now.
# A stored value (a saved recalculation, a workpaper line, a trace citation) that still carries one is read as the new name.
# The retired Hub 2024 and 40 CFR 98 sources are not among the five names and keep theirs.
LEGACY_NAMES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:U\.?S\.?\s+)?EPA\s+GHG\s+Emission\s+Factors\s+Hub\s+2025\b", re.I), "2025 GHG Emission Factors Hub"),
    (re.compile(r"\b(?:U\.?S\.?\s+)?EPA\s+GHG\s+Emission\s+Factors\s+Hub\b(?!\s+20\d\d)", re.I), "2025 GHG Emission Factors Hub"),
    (re.compile(r"\bGreen-e\s+residual\s+mix\b(?!\s+emissions)", re.I), "2025 Green-e Residual Mix Emissions Rates (2023 Data)"),
    (re.compile(r"\bEPA\s+Power\s+Profiler\s+ZIP\s+Code\s+Tool\s+v14\.2\s+\(eGRID2023\s+rev\s+1\)", re.I), "eGRID2023"),
)


def current_name(text: str) -> str:
    """``text`` with any label this system used to show for an emission factor source replaced by its database name now
    ("EPA GHG Emission Factors Hub 2025, Table 6, row 353" reads "2025 GHG Emission Factors Hub, Table 6, row 353")."""

    for pattern, name in LEGACY_NAMES:
        text = pattern.sub(name, text)
    return text


def edition_of(source_id: str) -> str:
    """The edition text a trace cites. Not part of any list payload (the Year column is dropped)."""

    return SOURCE_EDITIONS.get(source_id, source_id)


def source_entry(source_id: str) -> dict[str, Any]:
    """What the list says about one source in the shape the API serves: id, name, available, supplies."""

    entry = source_catalog()[source_id]
    return {"id": source_id, "name": entry["name"], "available": entry["available"],
            "supplies": list(entry["supplies"])}


# --- the scope's source, from the Methodology review ---------------------------------------------------------
def _confirmed(record: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not record or record.get("removed"):
        return None
    decision = record.get("decision") or {}
    value = decision.get("value")
    if decision.get("status") == "accepted" and isinstance(value, Mapping):
        return dict(value)
    return None


def line_flag(flag: str | None) -> str | None:
    """The code a line and its trace carry for why it has no source."""

    return {NO_DECISION: UNCONFIRMED_FLAG, UNMAPPED: UNCONFIRMED_FLAG, AMBIGUOUS: AMBIGUOUS_FLAG,
            NOT_LOADED: NOT_LOADED_FLAG, SEVERAL: SEVERAL_FLAG}.get(str(flag))


def not_available(source_id: str) -> str:
    return f"{label_of(source_id)} isn't available in Sustentra yet."


def not_accepted_why(source_id: str) -> str:
    return f"{label_of(source_id)} isn't an accepted source on Methodology review."


def _unread_because(words: str) -> str:
    """Why an accepted row's words name no source: ``which`` (no one source is meant: only "EPA" or "emission factors",
    or more than one named), ``year`` (the source is known, its year is missing, doubled or only a date) or
    ``unknown``."""

    outside = _EGRID_ASIDE.sub(" ", words)  # "(eGRID2023)" describes the source before it
    if sum(bool(p.search(outside)) for p in _PATTERNS.values()) > 1:
        return "which"
    families = _families(words)
    if not families:
        return "which" if _NO_PARTICULAR_SOURCE.fullmatch(words) else "unknown"
    years = set(_YEAR.findall(words))
    # the year written on "eGRID2023" is eGRID's, so a Hub beside it may have none of its own
    if families == {"hub"} and len(set(_YEAR.findall(_EGRID_YEAR.sub(" ", words)))) != 1:
        return "year"
    if families == {"egrid"} and years and not _EGRID_YEAR.search(words):
        return "year"  # "EPA eGRID (June 2025)": a date, not the edition
    return "year" if len(years) > 1 else "unknown"


def unknown_message(names: list[str]) -> str:
    """An accepted row whose words name no source Sustentra can read: said as why, never as something left to accept."""

    said: dict[str, list[str]] = {}
    for name in dict.fromkeys(names):
        quoted = f"“{name if len(name) <= 80 else name[:79].rstrip() + '…'}”"
        said.setdefault(_unread_because(name), []).append(quoted)
    out = [f"The year of the accepted source {name} is unclear." for name in said.get("year", [])]
    out += [f"It isn't clear which source the accepted “{name[1:-1]}” means." for name in said.get("which", [])]
    unknown = said.get("unknown", [])
    if len(unknown) == 1:
        out.append(f"The accepted source {unknown[0]} isn't one Sustentra has.")
    elif unknown:
        out.append(f"The accepted sources {', '.join(unknown)} aren't ones Sustentra has.")
    return " ".join(out)


def several_message(scope: str) -> str:
    return f"More than one emission factor source is accepted for {SCOPE_LABEL[scope]}. Choose one on the line."


def no_scope(scope: str, flag: str = NO_DECISION) -> dict[str, Any]:
    """A scope with no source: every figure that needs one is empty."""

    return {"scope": scope, "source_id": None, "origin": "none", "flag": flag, "row": None, "label": None,
            "text": None, "accepted_source_ids": [], "other_source_ids": [], "unmapped_text": [], "not_loaded": [],
            "not_taken": [],
            "tables": {t: {"source_id": None, "origin": "none", "flag": flag, "message": None}
                       for t in SCOPE_TABLES[scope]}}


def no_choice() -> dict[str, dict[str, Any]]:
    return {scope: no_scope(scope) for scope in SCOPES}


def _table_source(accepted: list[str], table: str, scope: str) -> dict[str, Any]:
    """The source one table of a scope is calculated on: the only accepted source that supplies it. An accepted source
    that has no such table competes for nothing; when none supplies it, a single accepted source still names the table
    (the calculation reports the missing table). Several: the reviewer picks on the line. Not loaded: nothing."""

    competing = [s for s in accepted if source_catalog()[s]["supplies"] != ["electricity_residual"]] or accepted
    supplying = [s for s in competing if source_supplies(s, table)] or competing
    if len(supplying) != 1:
        return {"source_id": None, "origin": "methodology", "flag": SEVERAL, "message": several_message(scope)}
    if not is_available(supplying[0]):
        return {"source_id": None, "origin": "methodology", "flag": NOT_LOADED,
                "message": not_available(supplying[0])}
    return {"source_id": supplying[0], "origin": "methodology", "flag": None, "message": None}


def scope_choice(records: Mapping[str, Mapping[str, Any]], scope: str) -> dict[str, Any]:
    """One scope's source from the stored Methodology records (rows in stored order, oldest first).

    ``accepted_source_ids``: every source an accepted row names (``sources_of_row``). ``not_taken``: what a row mentions
    beside them without clearly naming it as a source. ``tables``: the source each table of the scope is
    calculated on, None with a ``flag`` and ``message`` when the system would have to choose or cannot read it.
    ``source_id`` is the lead table's."""

    prefix = ROW_PREFIX[scope]
    rows = [(k, v) for k, r in records.items() if k.startswith(f"{prefix}:") and (v := _confirmed(r)) is not None]
    if not rows:
        return no_scope(scope)
    residual = _residual_unread([v for _, v in rows]) if scope == "s2" else None
    unread_mix = {"residual_unread": residual} if residual else {}
    mapped: list[tuple[str, str, str]] = []  # (row id, source id, the row's own words)
    unmapped: list[str] = []
    ambiguous = False
    left: list[tuple[str | None, str]] = []
    for row_id, value in rows:
        words = " ".join(str(value.get(k) or "").strip() for k in ("database", "edition")).strip()
        named = sources_of_row(value)
        left.extend(named.not_taken)
        if not named.taken:
            unmapped.append(words)
            ambiguous = ambiguous or names_several(value.get("database"), value.get("edition"))
        mapped.extend((row_id, found, words) for found in named.taken)
    taken = {m[1] for m in mapped}
    not_taken = [{"source_id": source_id, "name": name} for source_id, name in dict.fromkeys(left)
                 if source_id not in taken]
    if not mapped:
        out = no_scope(scope, AMBIGUOUS if ambiguous else UNMAPPED)
        out.update(row=rows[0][0], text=" ".join(unmapped[0].split()) or None, unmapped_text=unmapped,
                   not_taken=not_taken, **unread_mix)
        names = [n for words in unmapped if (n := " ".join(words.split()))]
        if names:  # accepted, but read as no source: the gate stays closed, saying why instead of asking for an accept
            for table in out["tables"].values():
                table["message"] = unknown_message(names)
        return out
    accepted = list(dict.fromkeys(m[1] for m in mapped))
    tables = {t: _table_source(accepted, t, scope) for t in SCOPE_TABLES[scope]}
    lead = tables[LEAD_TABLE[scope]]
    source_id = lead["source_id"]
    row, _, words = next((m for m in mapped if m[1] == source_id), mapped[0])
    return {"scope": scope, "source_id": source_id, "origin": "methodology", "flag": lead["flag"], "row": row,
            "label": label_of(source_id) if source_id else None, "text": words or None,
            "accepted_source_ids": accepted, "other_source_ids": [s for s in accepted if s != source_id],
            "unmapped_text": unmapped, "not_loaded": [s for s in accepted if not is_available(s)],
            "not_taken": not_taken, "tables": tables,
            **unread_mix}


def pickable(source_id: str, table: str, accepted: Iterable[str]) -> bool:
    """Whether a line reading ``table`` can be moved to the source, once its scope has an accepted one."""

    accepted = tuple(accepted)
    return source_id in accepted or (bool(accepted) and table == "stationary" and source_id in STATIONARY_SOURCE_IDS)


def table_source(choice: Mapping[str, Any], table: str, pin: str | None = None) -> tuple[str, str | None, str | None]:
    """(source id, flag, message) a line reading ``table`` of this scope is calculated on: ``NO_SOURCE`` with why when
    it has none. A reviewer's pin on the line counts when a source is accepted for the scope and the pin is one of them,
    or, on a stationary line, one of the panel's (``pickable``)."""

    accepted = choice.get("accepted_source_ids") or []
    if choice.get("origin") != "methodology" or not accepted:
        found = (choice.get("tables") or {}).get(table) or {}
        return NO_SOURCE, str(choice.get("flag") or NO_DECISION), found.get("message")
    if pin is not None:
        if not pickable(pin, table, accepted):
            return NO_SOURCE, NOT_ACCEPTED_FLAG, (f"{label_of(pin)} isn't an accepted source for "
                                                  f"{SCOPE_LABEL[str(choice['scope'])]}. Choose an accepted one.")
        return (pin, None, None) if is_available(pin) else (NO_SOURCE, NOT_LOADED, not_available(pin))
    found = choice["tables"][table]
    if found["source_id"] is None:
        return NO_SOURCE, found["flag"], found["message"]
    return str(found["source_id"]), None, None


def not_loaded_items(choice: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The open items for sources a scope accepted that are listed but not loaded yet: one per scope and source."""

    return [{"kind": "ef_source_not_loaded", "key": f"ef_source_not_loaded:{scope}:{source_id}", "scope": scope,
             "ef_source": source_id, "message": not_available(source_id)}
            for scope, found in choice.items() for source_id in found.get("not_loaded") or []]


def not_taken_items(choice: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The open items for names an accepted row mentions that were not taken as a source: one per scope and name."""

    return [{"kind": "ef_source_not_taken", "key": f"ef_source_not_taken:{scope}:{item['source_id'] or item['name']}",
             "scope": scope, "ef_source": item["source_id"],
             "message": (f"Methodology review mentions {item['name']} with another source, and it wasn't taken as one. "
                         "If it is a source, enter it on its own row and accept it.")}
            for scope, found in choice.items() for item in found.get("not_taken") or []]


def choice_from_records(records: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    return {scope: scope_choice(records, scope) for scope in SCOPES}


async def load_choice(db: AsyncSession, engagement_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    rows = await workpaper_item_service.list_items(db, engagement_id, KIND)
    return choice_from_records({str(r["item_key"]): r["payload"] for r in rows
                                if str(r["item_key"]).startswith(tuple(f"{p}:" for p in ROW_PREFIX.values()))})


def of_engagement(engagement: Mapping[str, Any] | None, scope: str = "s1") -> dict[str, Any]:
    """The scope's choice as a caller attached it (``methodology_ef_sources``), no source when none was."""

    attached = (engagement or {}).get("methodology_ef_sources")
    found = attached.get(scope) if isinstance(attached, Mapping) else None
    return dict(found) if isinstance(found, Mapping) and "tables" in found else no_scope(scope)


def line_source(choices: Mapping[str, Mapping[str, Any]], family: str,
                pin: str | None) -> tuple[str, str | None, str | None]:
    """``table_source`` for a line of ``family`` ("stationary", "mobile", "electricity", "steam" or "heat")."""

    scope = "s1" if family in ("stationary", "mobile") else "s2"
    return table_source(choices.get(scope) or no_scope(scope), FAMILY_TABLE[family], pin)


# --- a line's override, from its decisions ----------------------------------------------------------------
STREAM = f"choice|{CHOICE_ID}|"


def line_override(records: Mapping[str, Mapping[str, Any]] | None) -> str | None:
    """The source a reviewer pinned a line to: the value of an accepted or edited ``ef_source`` decision that names
    one of the loaded sources and is the line's own (``line_gwp.is_pick``). Anything else follows the scope:
    ``follow_scope`` (the reviewer switched the line back), and an old pick with no reason, which is what a pick of the
    scope's own source was. Checked here, at every recompute, not only when it is posted."""

    record = (records or {}).get(STREAM)
    decision = record.get("decision") if isinstance(record, Mapping) else None
    if not isinstance(decision, Mapping) or decision.get("status") not in ("accepted", "edited"):
        return None
    value = decision.get("value")
    if not isinstance(value, str) or value not in LINE_SOURCE_IDS or not line_gwp.is_pick(decision):
        return None
    return value


def has_decision(records: Mapping[str, Mapping[str, Any]] | None) -> bool:
    """True when a decided ``ef_source`` choice of any kind is stored for the line."""

    record = (records or {}).get(STREAM)
    decision = record.get("decision") if isinstance(record, Mapping) else None
    return isinstance(decision, Mapping) and decision.get("status") in ("accepted", "edited")


def hhv_available(records: Mapping[str, Mapping[str, Any]] | None, unit: str) -> float | None:
    """The heat content (MMBtu per ``unit``) a reviewer decided for the line, or None. A line's heat content for factor
    matching is ``calc_trace.stationary.matching_hhv``, which takes this first and then the line's accepted bill heat
    content (C6)."""

    record = (records or {}).get("input|hhv|recomputed")
    decision = record.get("decision") if isinstance(record, Mapping) else None
    if not isinstance(decision, Mapping) or decision.get("status") not in ("accepted", "edited"):
        return None
    value, given = decision.get("value"), str(decision.get("unit") or "")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    if given and given.replace(" ", "") not in (f"MMBtu/{unit}", f"MMBtuper{unit}"):
        return None
    return float(value)


# --- matching a factor row: category -> fuel -> gas -> unit ---------------------------------------------------
HHV_IMPLAUSIBLE = "hhv_implausible"  # the coded reason: the line's heat content is outside what EPA's own figure allows


def reason_of(missing: str | None) -> str:
    return HHV_IMPLAUSIBLE if missing == "hhv" else NO_FACTOR


def hhv_range(fuel: str, unit: str) -> tuple[float, float, float] | None:
    """(low, high, typical): the heat content (MMBtu per ``unit``) a line's Eq. 2 may take for ``fuel``, from EPA's
    typical figure and the band a site HHV is held to (``stationary.HHV_BAND``), or None with no figure to check."""

    from backend.app.services.calc_trace.stationary import HHV_BAND

    try:
        typical = emission_factor_source(DEFAULT_SOURCE_ID).stationary_fuel_by_key(fuel_key(fuel)).get(
            "heat_content_hhv") or {}
    except EmissionFactorNotFoundError:
        typical = {}
    per = str(typical.get("unit", "")).split(" per ", 1)[-1]
    canonical = {"short ton": "short_ton", "scf": "scf", "gallon": "gal"}.get(per, per)
    if not typical.get("value") or canonical != unit:
        return None
    value = float(typical["value"])
    return HHV_BAND[0] * value, HHV_BAND[1] * value, value


def plain_unit(unit: str) -> str:
    """A unit as a message says it: "short ton", never the stored "short_ton"."""

    return unit.replace("_", " ")


def hhv_problem(fuel: str, unit: str, value: float) -> str | None:
    """None when a heat content (MMBtu per ``unit``) may drive a line's Eq. 2, else why not. The same check as a site HHV
    on the Hub path (``stationary.check_site``): within 0.5x to 2x of EPA's typical heat content for the fuel (a
    Btu / MMBtu slip is not); with no typical figure to check against it cannot be taken."""

    found = hhv_range(fuel, unit)
    if found is None:
        return f"No reference heat content for {fuel} per {plain_unit(unit)} to check {value:g} against."
    low, high, typical = found
    if not low <= value <= high:
        return (f"A heat content of {value:g} MMBtu per {plain_unit(unit)} is outside {low:g} to {high:g}, around the "
                f"{typical:g} EPA gives for {fuel}. Check the unit (MMBtu, not Btu), then correct it on this line.")
    return None


AS_ENERGY = "Enter the quantity as energy (MMBtu)"
HHV_HINT = "enter the fuel's heat content (HHV) on this line to use Eq. 2, or choose another factor source for this line."


def no_unit_factor_why(source_id: str, fuel: str, unit: str) -> str | None:
    """Why ``fuel`` measured in ``unit`` has no Eq. 1 in this source (it publishes per-MMBtu factors only), or None. A
    heat content (HHV) is then what the line needs, for Eq. 2."""

    if source_id == DEFAULT_SOURCE_ID or source_id not in SOURCE_IDS:
        return None
    why = str(availability(source_id, fuel, unit).why or "")
    return why.split(f" {AS_ENERGY}", 1)[0] if AS_ENERGY in why else None


HHV_STREAM = "input|hhv|recomputed"


def basis_of_decision(record: Mapping[str, Any] | None) -> dict[str, Any]:
    """What was stored with a line's decision when it was made (``calc_line_review.basis_of``), {} for none."""

    decision = record.get("decision") if isinstance(record, Mapping) else None
    raw = decision.get("basis") if isinstance(decision, Mapping) else None
    try:
        found = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        found = None
    return found if isinstance(found, dict) else {}


def part_of(record: Mapping[str, Any] | None) -> tuple[str, ...] | None:
    """The (fuel, unit) part of the line a decision was made for (PRO-132). None: not said, as on every decision saved
    before parts were."""

    part = basis_of_decision(record).get("part")
    return tuple(str(p) for p in part) if isinstance(part, list) and len(part) == 2 else None


def heat_run(source_id: str, runs: Iterable[tuple[str, ...]],
             records: Mapping[str, Mapping[str, Any]] | None) -> tuple[str, ...] | None:
    """The one (fuel, unit) part of a line whose heat content is entered on the line (PRO-132). A line has one heat
    content: when several of its parts need one, it is the part of the value already entered, else none. A part in a unit EPA
    gives no heat content for can take none (``hhv_problem``), so it is not offered one: only one already saved is shown,
    for the reviewer to take back."""

    needing = [r for r in dict.fromkeys(runs) if len(r) == 2 and no_unit_factor_why(source_id, r[0], r[1])]
    if len(needing) > 1:
        needing = [r for r in needing if hhv_available(records, r[1]) is not None]
    if len(needing) > 1:
        part = part_of((records or {}).get(HHV_STREAM))
        needing = [r for r in needing if r == part]
    needing = [r for r in needing if hhv_range(r[0], r[1]) is not None or hhv_available(records, r[1]) is not None] \
        if len(needing) == 1 else []
    return needing[0] if needing else None


def hhv_is_anothers(run: tuple[str, ...], records: Mapping[str, Mapping[str, Any]] | None) -> bool:
    """True when the heat content entered on the line was entered for another fuel in the same unit, on the line still or
    not: ``run`` then waits for its own. One saved before that was stored says no fuel: it stays used for each of them, so no
    figure it gives goes empty."""

    part = part_of((records or {}).get(HHV_STREAM))
    return part is not None and part != run and hhv_available(records, run[1]) is not None


def mixed_line_why(why: str, source_id: str, fuel: str, printed: str) -> str:
    """PRO-128: each part of a line takes its own heat content, so only a part that can take none (``why`` then ends by
    asking for the quantity as energy) is told to move the bills in that unit to their own line."""

    units = plain_unit(printed) or "that unit"
    if why.endswith(f"{AS_ENERGY}."):
        return f"{why[:-1]}, or move the {units} bills of {fuel} to their own calculation line."
    return why


@dataclass(frozen=True)
class Availability:
    available: bool
    missing: str | None = None  # "category" | "fuel" | "gas" | "unit" | "hhv"
    why: str | None = None
    basis: str | None = None  # "per_energy" | "per_unit" when available


def _unit_name(unit: str) -> str:
    return {"gal": "gallon", "scf": "scf", "short_ton": "short ton", "MMBtu": "MMBtu"}.get(unit, unit)


def availability(source_id: str, fuel: str, unit: str, category: str = STATIONARY,
                 hhv: float | None = None) -> Availability:
    """Whether ``source_id`` has a factor for every gas of ``fuel`` in ``unit`` (the unit the line is measured in,
    one of ``fuel_units``): the category, then the fuel, then each gas, then the unit. Never a nearest match.
    The equation decides the basis: a quantity in a physical unit takes the per-unit factor (Eq. 1); where the source
    has none, a heat content for the line (``hhv``, per ``unit``) opens Eq. 2, which takes the per-MMBtu factors."""

    name = label_of(source_id)
    if category != STATIONARY:
        return Availability(False, "category", f"{name} is used for stationary combustion factors only.")
    try:
        row = emission_factor_source(source_id).stationary_fuel_by_key(fuel_key(fuel))
    except EmissionFactorNotFoundError:
        return Availability(False, "fuel", f"{name} has no factor for {fuel}.")
    try:
        dimension = fuel_units.dimension_of(unit)
    except fuel_units.UnitError:
        return Availability(False, "unit", f"{name} has no factor for a quantity in {unit}.")
    if dimension == fuel_units.ENERGY:
        table, basis, index = row.get("per_energy") or {}, "per_energy", 0
    else:
        per_unit = row.get("per_unit")
        if not per_unit and hhv is not None and all(row.get("per_energy", {}).get(k[0]) is not None
                                                      for k in GAS_KEYS.values()):
            wrong = hhv_problem(fuel, unit, hhv)  # every heat content that drives a number is checked, here
            if wrong is not None:
                return Availability(False, "hhv", wrong)
            return Availability(True, basis="per_energy_eq2")
        if not per_unit:
            # with no EPA heat content in this unit none can be entered (``heat_run``), and no other source has a factor
            # for it either: only what the reviewer can do is said
            todo = f"{AS_ENERGY}, {HHV_HINT}" if hhv_range(fuel, unit) is not None else f"{AS_ENERGY}."
            return Availability(False, "unit", (
                f"{name} has no per-{_unit_name(unit)} factor for {fuel}: it publishes per-MMBtu factors only. {todo}"))
        epa_unit = {"short ton": "short_ton", "scf": "scf", "gallon": "gal"}.get(str(per_unit.get("unit")))
        if epa_unit is None or fuel_units.dimension_of(epa_unit) != dimension:
            return Availability(False, "unit", (
                f"{name} gives {fuel} per {per_unit.get('unit')}, which a quantity in {_unit_name(unit)} "
                "cannot be converted to without a heat content."))
        table, basis, index = per_unit, "per_unit", 1
    for gas, keys in GAS_KEYS.items():
        if table.get(keys[index]) is None:
            return Availability(False, "gas", f"{name} has no {gas} factor for {fuel} in {_unit_name(unit)}.")
    return Availability(True, basis=basis)


def issue(source_id: str, fuel: str, unit: str, why: str, missing: str, hhv: float | None = None) -> dict[str, Any]:
    """The open item of a line a source cannot calculate: the coded reason, what is missing, and the sources that can."""

    found = hhv_range(fuel, unit) if missing in ("hhv", "unit") else None
    extra: dict[str, Any] = {}
    if missing == "hhv" and hhv is not None:
        extra["entered"] = hhv
    if found is not None:
        extra["expected_range"] = [found[0], found[1]]
    return {**extra, "reason": reason_of(missing), "missing": missing, "ef_source": source_id, "fuel": fuel, "unit": unit, "message": why,
            "options": [s for s in dict.fromkeys((*OFFERED_IDS, *STATIONARY_SOURCE_IDS)) if s != source_id and availability(s, fuel, unit, hhv=hhv).available]}
