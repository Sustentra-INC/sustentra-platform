"""Reviewed evidence, as the recalculation and the Evidence page both read it.

A leaf module (it imports nothing of the services): the canonical types the recalculation
handles, a document's extracted values grouped into records with their latest review decision,
the reviewer's per-document decisions (set aside, facility), the Setup facility match and the
EPA fuel name for an extracted fuel code.
"""

from __future__ import annotations

import math
from functools import lru_cache
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from collections.abc import Callable, Mapping
from typing import Any, Iterable, NamedTuple

from backend.app.domain import fuel_units
from backend.app.reference.emission_factor_loader import EmissionFactorReference
from backend.app.services import printed_values
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.facility_identifiers import clean_account, chosen_sentence, match_by_identifier, matches_sentence, name_matches_sentence
from backend.app.services.printed_values import Printed

STATIONARY = "CT-S1-FUELQTY"
MOBILE = "CT-S1-MOBFUEL"
ELECTRICITY = "CT-S2-ELEC"
REFRIGERANT = "CT-S1-REFRSVC"
THERMAL = "CT-S2-THERMAL"
REVIEWED = ("accepted", "edited")
NOT_FOR_PLACEMENT = ("rejected", "needs_more_evidence")  # a decision that says do not use this value
RETRACTED = "retracted"  # B-1: a reviewer took back a value they added; see ``without_retracted``
ADDED_BY_REVIEWER = "added_by_reviewer"  # B-1 phase 2: validation flag of a candidate a reviewer made (the read had none)
AI_SUGGESTED = "ai_suggested"  # validation flag of a value Claude read (services/ai_extraction.py)
# Validation flag on a field whose edit or reject carried over a re-read where the extracted value changed.
VALUE_CHANGED = "extracted_value_changed_since_review"
# The review screen's words for a decision that no longer applies to the re-read value.
REREAD_NOTE = "The document was re-read and this value changed. Review it again."
# PRO-124: on the decisions of a document's accepted total (``services/document_total``), which are on candidates of the
# total itself and on no value of the read.
DOCUMENT_TOTAL = "document_total"
PERIOD_FIELDS = ("service_period_start", "service_period_end")
# The document types whose records carry a date (a service period, transaction date or service date): only they
# can be ``date_missing`` (BE-15d). A document of any other type has no date to miss.
DATED_TYPES = frozenset({STATIONARY, MOBILE, ELECTRICITY, REFRIGERANT, THERMAL})
# The types whose records carry a service period (two dates) that must be accepted before the record counts (E6).
PERIOD_TYPES = frozenset({STATIONARY, ELECTRICITY, THERMAL})
# Identifier fields never feed a number (spec A13), so the schedule's Source identifiers counts what Claude read
# in them before a reviewer has decided. Nothing else reads these values: best() and reviewed() stay blank.
AI_IDENTIFIER_FIELDS = ("meter_number", "account_number", "service_address", "statement_date")

# The fields the numbers depend on: when the read finds none, the reviewer still gets a card to enter it, so the field
# is a value to review even though nothing was read (``value_counts``). The Extraction Review screen's
# ``KEY_FIELDS`` is this list; a test keeps the two equal.
MUST_ENTER_FIELDS = frozenset({
    "fuel_type", "activity_quantity", "activity_unit", "service_period_start", "service_period_end",
    "transaction_date", "facility_name", "service_address",
    "refrigerant_type", "refrigerant_added", "refrigerant_recovered", "equipment_capacity", "service_date",
})

# Unambiguous extractor fuel codes -> EPA names. Everything else asks the reviewer.
STATIONARY_AUTO = {
    "natural_gas": "Natural Gas", "kerosene": "Kerosene", "diesel": "Distillate Fuel Oil No. 2",
    # a fuel-oil grade the document names (heating oil, No. 2, distillate, No. 4/5/6); plain "fuel_oil" asks the reviewer
    "distillate_fuel_oil_no_1": "Distillate Fuel Oil No. 1", "distillate_fuel_oil_no_2": "Distillate Fuel Oil No. 2",
    "distillate_fuel_oil_no_4": "Distillate Fuel Oil No. 4", "residual_fuel_oil_no_5": "Residual Fuel Oil No. 5",
    "residual_fuel_oil_no_6": "Residual Fuel Oil No. 6",
}
MOBILE_AUTO = {
    "diesel": "Diesel Fuel",
    "gasoline": "Motor Gasoline",
    "cng": "Compressed Natural Gas (CNG)",
    "lng": "Liquefied Natural Gas (LNG)",
    "jet_fuel": "Kerosene-Type Jet Fuel",
}


def to_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = re.sub(r"[,\s$]", "", value)
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def to_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None




def _norm_text(value: Any) -> str:
    """Case, punctuation (dashes included), accents' form and whitespace removed, so only the words and numbers
    are compared. Letters of any script are kept."""

    return _norm_str(str(value or ""))


@lru_cache(maxsize=32768)
def _norm_str(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


# USPS street-suffix, directional and unit abbreviations (Publication 28), written out -> abbreviated. Both sides
# of a comparison are put in the abbreviated form, so "Road" and "Rd", "East" and "E" are the same word.
_STREET_ABBREVIATIONS = {
    "alley": "aly", "avenue": "ave", "av": "ave", "boulevard": "blvd", "circle": "cir", "court": "ct",
    "drive": "dr", "expressway": "expy", "freeway": "fwy", "highway": "hwy", "lane": "ln", "parkway": "pkwy",
    "place": "pl", "plaza": "plz", "road": "rd", "square": "sq", "street": "st", "terrace": "ter", "trail": "trl",
    "turnpike": "tpke", "way": "way", "mall": "mall", "loop": "loop", "pike": "pike", "crossing": "xing",
    "center": "ctr", "centre": "ctr", "route": "rte", "suite": "ste", "apartment": "apt", "floor": "fl",
    "room": "rm", "north": "n", "south": "s", "east": "e", "west": "w", "northeast": "ne", "northwest": "nw",
    "southeast": "se", "southwest": "sw",
}
_STREET_SUFFIXES = frozenset(_STREET_ABBREVIATIONS.values()) - {"ste", "apt", "fl", "rm", "n", "s", "e", "w", "ne",
                                                                  "nw", "se", "sw", "hwy", "rte"}
_ROUTE_WORDS = frozenset({"hwy", "rte"})  # "Highway 99", "State Route 9": the route number ends the street
_DIRECTIONS = frozenset({"n", "s", "e", "w", "ne", "nw", "se", "sw"})
# Read as a unit only right after the street ("Ste 300", "# 4", "Unit 4") and only when a short token follows that
# is not a postal code: "FL 33101" is Florida and "Ste. Genevieve" is a town.
_UNIT_WORDS = frozenset({"ste", "apt", "unit", "rm", "fl"})
_CORPORATE_SUFFIXES = frozenset({"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co",
                                 "company", "plc", "gmbh", "ag", "sa"})
_NAME_SEPARATOR = re.compile(r"\s[-\u2010-\u2015\u2212]\s")  # " - ", " \u2013 ", " \u2014 ": a dash with spaces round it
_PO_BOX = re.compile(r"\bp\.?\s?o\.?\s*box\s*\w+|\bpost\s+office\s+box\s*\w+")
_HOUSE_NUMBER = re.compile(r"^\d+[a-z]?$")


def _company_key(value: Any) -> str:
    words = _norm_text(value).split()
    while words and words[-1] in _CORPORATE_SUFFIXES:
        words.pop()
    return " ".join(words)


_ATTENTION_SUFFIX = re.compile(
    r"(?:attn|attention|accounts? payable|accounts? receivable|ap|a p|accounting|accounting dept|accounts payable dept|"
    r"billing|billing dept|billing department|finance|finance dept|remit|remittance|invoices?|c o|care of)(?: .*)?")


def _is_company(name: Any, company: Any) -> bool:
    """Whether ``name`` is the engagement's own company, as a bill-to line prints it: the name itself, or the name
    before a comma ("Acme Brewing Co., Accounts Payable")."""

    key = _company_key(company)
    if not key:
        return False
    text = str(name or "")
    while True:  # "Acme Brewing Co., Accounts Payable": an attention suffix is dropped, a site after the comma is not
        head, comma, tail = text.rpartition(",")
        if not comma or not _ATTENTION_SUFFIX.fullmatch(_norm_text(tail)):
            break
        text = head
    return _company_key(text) == key


def _facility_names(name: Any, company: Any) -> set[str]:
    """What a bill's facility name may be called: as written, and without a leading "Company - " when that
    company is the engagement's own (the site name is what follows the dash)."""

    names = {_norm_text(name)} - {""}
    company_key = _company_key(company)
    if company_key and name:
        parts = _NAME_SEPARATOR.split(str(name), maxsplit=1)
        if len(parts) == 2 and _company_key(parts[0]) == company_key and _norm_text(parts[1]):
            names.add(_norm_text(parts[1]))
    return names


_GENERIC_SITE_WORDS = frozenset({
    "plant", "facility", "site", "warehouse", "depot", "building", "office", "offices", "location", "mill", "store",
    "dc", "center", "centre", "campus", "yard", "branch", "factory", "farm", "station", "terminal", "hq", "headquarters",
    "north", "south", "east", "west", "main", "central", "unit", "shop", "lab", "restaurant", "clinic", "hub"})


def with_address(name: str, address: str) -> str:
    """The name a facility is listed under when another one has the same name (PRO-121)."""

    return f"{name} ({address})"


def without_address(name: Any, address: Any) -> str:
    """The name as the company writes it, without what ``with_address`` added."""

    text, end = " ".join(str(name or "").split()), f" ({' '.join(str(address or '').split())})"
    return text[:-len(end)] if len(end) > 3 and text.casefold().endswith(end.casefold()) else text


def _setup_names(facility: dict[str, Any], company: Any) -> set[str]:
    """What a Setup facility may be called on a bill: its name, and its name without the words it shares with the
    engagement's company at the front ("Brannock Dairy Fresno Distribution Center" of "Brannock Dairy Foods Inc." is
    also "Fresno Distribution Center", the way the bill's own site line writes it)."""

    full = _norm_text(without_address(facility.get("name"), facility.get("address")))
    names = {full, _norm_text(facility.get("name"))} - {""}
    company_words = _company_key(company).split()
    words = full.split()
    shared = 0
    while shared < min(len(words), len(company_words)) and words[shared] == company_words[shared]:
        shared += 1
    rest = words[shared:]
    if shared and rest and not (len(rest) == 1 and rest[0] in _GENERIC_SITE_WORDS):
        names.add(" ".join(rest))  # never a lone generic word ("Plant"): it would fit every plant of the company
    return names


def _generic_name_target(name: Any, found: dict[str, Any], facilities: list[dict[str, Any]],
                         company: Any) -> dict[str, Any] | None:
    """A bill's facility name that is only a generic site word ("Plant", "Warehouse") never places a record by
    itself (``_setup_names``). When it is, with the engagement's company in front, exactly the full name of a Setup
    facility other than ``found`` (the one the address placed), the name and the address point at two facilities:
    that other facility, else None."""

    text = _norm_text(name)
    company_key = _company_key(company)
    if text not in _GENERIC_SITE_WORDS or not company_key or _is_company(name, company):
        return None
    others = [f for f in facilities if f is not found and _norm_text(f.get("name")) == f"{company_key} {text}"]
    return others[0] if len(others) == 1 else None


def _segments(address: Any, drop_po_box: bool) -> list[list[str]]:
    """The address as comma-separated segments of lower-case words in the USPS spelling. "#" is a unit word.
    A PO box is dropped when asked: its number is never a house number."""

    text = unicodedata.normalize("NFKC", str(address or "")).casefold().replace("#", " unit ")
    if drop_po_box:
        text = _PO_BOX.sub(" ", text)
    out = []
    for part in re.split(r"[,;\n]", text):
        words = [_STREET_ABBREVIATIONS.get(w, w) for w in re.findall(r"\w+", part)]
        if words:
            out.append(words)
    return out


def _is_street_line(words: list[str]) -> bool:
    return bool(words) and bool(_HOUSE_NUMBER.match(words[0])) and any(w in _STREET_SUFFIXES for w in words[2:])


class _Address:
    """A street address split into street (house number to its end), unit, and the rest (city, state, postal
    code). ``street`` is None when no house number could be found."""

    def __init__(self, address: Any) -> None:
        self.full = _segments(address, drop_po_box=False)  # with its commas: "St, West Sacramento" is not "St W, Sacramento"
        self.street: list[str] | None = None
        self.unit: str | None = None
        self.rest: list[str] = []
        segments = _segments(address, drop_po_box=True)
        starts = [(si, wi) for si, seg in enumerate(segments) for wi, w in enumerate(seg)
                  if _HOUSE_NUMBER.match(w) and wi + 1 < len(seg) and not seg[wi + 1][0].isdigit()]
        if not starts:
            return
        # the house number is the one on a line with a street suffix ("3M Company, 100 Main St"). With none, there
        # is no street: a postal code is not a house number ("Hauptstrasse 5, 8001 Zürich"), so only equal text matches
        found = next(((a, b) for a, b in starts if any(w in _ROUTE_WORDS for w in segments[a][b + 1:])
                      or any(w in _STREET_SUFFIXES for w in segments[a][b + 2:])), None)
        if found is None:
            return
        si, wi = found
        words = segments[si][wi:]
        end = len(words)
        route = next((i for i, w in enumerate(words) if i >= 1 and w in _ROUTE_WORDS), None)
        suffix = next((i for i, w in enumerate(words) if i >= 2 and w in _STREET_SUFFIXES), None)
        if route is not None and (suffix is None or route < suffix):
            end = route + 2 if route + 1 < len(words) and words[route + 1].isdigit() else route + 1
        elif suffix is not None:
            end = suffix + 1
            if end < len(words) and words[end] in _DIRECTIONS:  # only with no comma between: "St W", not "St, West ..."
                end += 1
        self.street = words[:end]
        rest = words[end:]
        for seg in segments[si + 1:]:
            if not _is_street_line(seg):  # two street lines: the first is the address
                rest += seg
        if len(rest) >= 2 and rest[0] in _UNIT_WORDS and len(rest[1]) <= 4 and not re.fullmatch(r"\d{5}", rest[1]):
            self.unit = rest[1]
            rest = rest[2:]
        self.rest = rest


def _names_a_place(segments: list[list[str]]) -> bool:
    """Equal text identifies a place only when it has a number or at least three words: "Fresno, CA" is a city."""

    words = [w for seg in segments for w in seg]
    return len(words) >= 3 or any(w[0].isdigit() for w in words)


def _address_rank(bill: _Address, setup: _Address) -> int | None:
    """How well a bill's address fits a Setup address: 0 the same (unit too), 1 the same with a unit the bill has and
    Setup has not; None when they are not the same place. Word for word, once spelled the same way, with the house
    number never optional. One side may stop after the street (or its unit); what both give must agree."""

    if bill.full and bill.full == setup.full and _names_a_place(setup.full):
        return 0
    if bill.street is None or setup.street is None or bill.street != setup.street:
        return None
    short, long = sorted((bill.rest, setup.rest), key=len)
    if long[:len(short)] != short:
        return None
    if setup.unit is not None:
        return 0 if bill.unit == setup.unit else None  # Setup names a suite: the bill must name the same one
    return 0 if bill.unit is None else 1  # a suite on the bill that Setup does not have is ignored


_US_STATES = {
    "al": "Alabama", "ak": "Alaska", "az": "Arizona", "ar": "Arkansas", "ca": "California", "co": "Colorado",
    "ct": "Connecticut", "de": "Delaware", "dc": "District of Columbia", "fl": "Florida", "ga": "Georgia",
    "hi": "Hawaii", "id": "Idaho", "il": "Illinois", "in": "Indiana", "ia": "Iowa", "ks": "Kansas",
    "ky": "Kentucky", "la": "Louisiana", "me": "Maine", "md": "Maryland", "ma": "Massachusetts",
    "mi": "Michigan", "mn": "Minnesota", "ms": "Mississippi", "mo": "Missouri", "mt": "Montana",
    "ne": "Nebraska", "nv": "Nevada", "nh": "New Hampshire", "nj": "New Jersey", "nm": "New Mexico",
    "ny": "New York", "nc": "North Carolina", "nd": "North Dakota", "oh": "Ohio", "ok": "Oklahoma",
    "or": "Oregon", "pa": "Pennsylvania", "ri": "Rhode Island", "sc": "South Carolina", "sd": "South Dakota",
    "tn": "Tennessee", "tx": "Texas", "ut": "Utah", "vt": "Vermont", "va": "Virginia", "wa": "Washington",
    "wv": "West Virginia", "wi": "Wisconsin", "wy": "Wyoming",
}
_STATE_BY_NAME = {name.lower(): code for code, name in _US_STATES.items()}


class Place(NamedTuple):
    """An address in the parts that are compared, each spelled one way; "" where it is not given."""

    street: str
    unit: str
    city: str
    state: str
    postal_code: str
    country: str


_US = (["united", "states", "of", "america"], ["united", "states"], ["usa"], ["us"])


def place_of(address: Any) -> Place:
    found = _Address(address)
    words = list(found.rest) if found.street is not None else [w for seg in found.full for w in seg]
    country = next((name for name in _US if words[-len(name):] == name), [])
    words = words[:len(words) - len(country)]
    postal = ""
    if len(words) > 1 and re.fullmatch(r"\d{4}", words[-1]) and re.fullmatch(r"\d{5}", words[-2]):  # ZIP+4
        words.pop()
    if words and re.fullmatch(r"\d{5}", words[-1]):
        postal = words.pop()
    state = ""
    for size in (2, 1):
        name = " ".join(words[-size:]) if len(words) >= size else ""
        if code := _STATE_BY_NAME.get(name) or (name if name in _US_STATES else ""):
            state, words = code, words[:-size]
            break
    return Place(" ".join(found.street or []), found.unit or "", " ".join(words), state, postal, "us" if country else "")


def same_address(one: Any, other: Any) -> bool:
    """Whether two addresses are one place: the same street (or none in either), every part both give is the same, and one
    of them only leaves parts out ("2 B Rd, 98032" may not be in "2 B Rd, Reno"), unless street and city are the same. With
    no street the city must be in both. A US country says nothing the other parts do not."""

    a, b = place_of(one), place_of(other)
    if not any(a) or not any(b):
        return False
    street, city = a.street == b.street, bool(a.city) and a.city == b.city
    parts = list(zip(a, b))[:-1]
    shorter = any(all(x or not y for x, y in pairs) for pairs in (parts, [(y, x) for x, y in parts]))
    return a == b or (street and (bool(a.street) or city) and all(x == y for x, y in zip(a, b) if x and y)
                      and (shorter or (bool(a.street) and city)))


_NOT_THE_SITE = re.compile(
    r"\b(?:remit|mail|pay|send)\s+(?:payments?\s+)?to\b|\bp\.?\s?o\.?\s*box\b|\bpost\s+office\s+box\b", re.I)


def _service_part(address: Any) -> str:
    """The part of a printed address that can be a site: what comes before a "Remit to", "Mail to", "Pay to" or
    PO box. A PO box is where payments go, never where the facility is, so it is no evidence of a conflict."""

    match = _NOT_THE_SITE.search(str(address or ""))
    return str(address or "")[:match.start()] if match else str(address or "")


def _state_of(address: Any) -> str | None:
    """The US state an address ends in (its two-letter code), or None: read from the last words after any ZIP
    code and country are set aside. Only the end of the address is read, so a street called "Virginia Ave" or a
    city called "Washington" is never a state."""

    words = [w for seg in _segments(address, drop_po_box=False) for w in seg]
    while words and (words[-1] in ("usa", "us") or re.fullmatch(r"\d{4,5}", words[-1])):
        words.pop()
    if len(words) >= 2 and " ".join(words[-2:]) in _STATE_BY_NAME:
        return _STATE_BY_NAME[" ".join(words[-2:])]
    if words and words[-1] in _STATE_BY_NAME:
        return _STATE_BY_NAME[words[-1]]
    return words[-1] if words and words[-1] in _US_STATES else None


def address_conflict(bill_address: Any, setup_address: Any) -> str | None:
    """A plain phrase ("in Virginia") when a bill's printed address is plainly not the Setup facility's: the
    states differ, or the street differs and so does the city. None when they agree, or when either gives too
    little to tell (no state, a street-only bill): that is never a conflict, so a bill stays where it was."""

    bill_address, setup_address = _service_part(bill_address), _service_part(setup_address)
    if not bill_address.strip() or not setup_address.strip():
        return None
    bill_state, setup_state = _state_of(bill_address), _state_of(setup_address)
    if bill_state and setup_state and bill_state != setup_state:
        return f"in {_US_STATES[bill_state]}"
    bill, setup = _Address(bill_address), _Address(setup_address)
    if bill.street is None or setup.street is None or bill.street == setup.street:
        return None
    noise = {*_US_STATES, "usa", "us"}
    city = lambda a: {w for w in a.rest if not w[0].isdigit() and w not in noise}  # noqa: E731
    bill_city, setup_city = city(bill), city(setup)
    if bill_city and setup_city and not bill_city & setup_city:
        return "in " + " ".join(w.capitalize() for w in bill.rest if w in bill_city)
    return None


def _other_sites_the_address_points_at(address: Any, found: dict[str, Any],
                                       facilities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Setup facilities OTHER than ``found`` that a bill's printed address points at, when the bill's name placed it
    on ``found`` and the address does not fit ``found``. Two evidences, neither needing a city or a state:
    the street (house number and street, as ``_address_rank`` compares it) is another facility's; or the address is
    a PO box with a city and state that belong to another facility (the box itself is never evidence of the site)."""

    others = [f for f in facilities if f is not found]
    service = _service_part(address)
    if service.strip():
        bill = _Address(service)
        mine = _Address(found.get("address"))
        if bill.street is not None and _address_rank(bill, mine) is None:
            by_street = [f for f in others
                         if f.get("address") and _address_rank(bill, _Address(f.get("address"))) is not None]
            if by_street:
                return by_street
    text = str(address or "")
    box = re.search(r"\bp\.?\s?o\.?\s*box\b|\bpost\s+office\s+box\b", text, re.I)
    if box is None:
        return []
    place = re.sub(r"^[\s#\d-]*", "", text[box.end():])
    state = _state_of(place)
    if not state or state == _state_of(found.get("address")):
        return []
    noise = {*_US_STATES, "usa", "us"}

    def words(a: Any) -> set[str]:
        return {w for seg in _segments(a, drop_po_box=True) for w in seg if not w[0].isdigit() and w not in noise}

    bill_city = words(place)
    same = [f for f in others if _state_of(f.get("address")) == state]
    return [f for f in same if not bill_city or not words(f.get("address")) or bill_city & words(f.get("address"))]


def printed_place(address: Any, limit: int = 120) -> str:
    """How a printed address is named in a note to a reviewer: its city and state ("Seattle, WA") when it ends in
    them (commas, semicolons and line breaks all separate parts), else the address line itself, whitespace-
    collapsed. A long one is cut with an ellipsis and keeps its state."""

    service = _service_part(address)
    line = " ".join(service.split())
    parts = [p.strip() for p in re.split(r"[,;\n]", service) if p.strip()]
    state = re.sub(r"[\s\d-]+$", "", parts[-1]).strip() if parts else ""  # "WA 98104" -> "WA"
    known = bool(state) and state.casefold() in {*_US_STATES, *_STATE_BY_NAME}
    if known and len(parts) >= 2 and not any(c.isdigit() for c in parts[-2]):
        city, tail = " ".join(parts[-2].split()), state
        return f"{city}, {tail}" if len(city) + len(tail) + 2 <= limit else f"{city[:max(limit - len(tail) - 4, 1)].rstrip()}\u2026, {tail}"
    if len(line) <= limit:
        return line
    ending = _state_of(line)
    tail = ending.upper() if ending else ""
    room = limit - 1 - (len(tail) + 2 if tail else 0)
    return line[:room].rstrip() + "\u2026" + (f", {tail}" if tail else "")


def near_names(name: Any, facilities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Setup facilities whose name begins with the bill's whole name, or the other way round, word for word
    ("Facility A" and "Facility A - Albany"). Only ever a suggestion for a person: never a placement."""

    bill = _norm_text(name)
    if len(bill) < 3:
        return []
    found = []
    for facility in facilities:
        setup = _norm_text(facility.get("name"))
        if setup and bill != setup and (setup.startswith(bill + " ") or bill.startswith(setup + " ")):
            found.append(facility)
    return found


def match_facility(name: Any, address: Any, facilities: list[dict[str, Any]],
                   company: Any = None) -> dict[str, Any] | None:
    """The Setup facility a bill belongs to by name or address, or None (see ``match_facility_state``)."""

    return match_facility_state(name, address, facilities, company)[0]


def match_facility_state(name: Any, address: Any, facilities: list[dict[str, Any]],
                         company: Any = None) -> tuple[dict[str, Any] | None, bool]:
    """(facility, ambiguous): a match, or no facility and whether the name or address pointed at more than one.
    A match is (facility, False); nothing at all is (None, False); a name on several facilities that the address
    does not settle, or a street two sites share, is (None, True). The account step never runs on ambiguous.

    The Setup facility a bill belongs to, by the same name or the same street address, never by a near miss.

    Names are compared after case, punctuation and whitespace are set aside, and a leading "Company - " is
    dropped when the company is the engagement's own (``company``). Addresses are compared word for word after
    the USPS spellings (Road/Rd, Boulevard/Blvd, East/E) are made the same; a unit on the bill that Setup does
    not have is ignored, and the house number must be the same. Every facility that fits is collected: the one
    whose unit agrees is preferred, and when more than one is still left (a street-only bill on a street two
    sites share) nothing is matched. None when nothing matches clearly."""

    bill_names = _facility_names(name, company)
    company_key = _company_key(company)
    if bill_names and company_key and _is_company(name, company) \
            and not any(_setup_names(f, company) & bill_names for f in facilities):
        # the bill's "facility" is the engagement's own company (a bill-to read as the site), and no Setup facility
        # carries that name: it says nothing about which site, so the address and meter decide
        bill_names = set()
    narrowed = False
    if bill_names:
        named = [f for f in facilities if _setup_names(f, company) & bill_names]
        if len(named) == 1:
            return named[0], False
        if named:  # one name on several facilities ("Plant #1", "Plant 1"): the address chooses among them
            facilities = named
            narrowed = True
    if address:
        bill = _Address(address)
        ranked = [(rank, f) for f in facilities if f.get("address")
                  if (rank := _address_rank(bill, _Address(f.get("address")))) is not None]
        if ranked:
            best = min(rank for rank, _ in ranked)
            top = [f for rank, f in ranked if rank == best]
            return (top[0], False) if len(top) == 1 else (None, True)
    return None, narrowed


def resolve_fuel_name(ref: EmissionFactorReference, kind: str, code: str, quantity_unit: str | None,
                      fuel_choices: dict[str, str]) -> tuple[str | None, list[str]]:
    """The EPA fuel name for an extracted fuel code (kind: "stationary" or "mobile") and the
    flags that say how it was found; None when only the reviewer can choose it."""

    chosen = fuel_choices.get(f"{kind}:{code}")
    names = ref.stationary_fuel_types() if kind == "stationary" else [r["fuel_type"] for r in ref.data["mobile_co2"]]
    lower = {n.lower(): n for n in names}
    if chosen and chosen.lower() in lower:
        return lower[chosen.lower()], ["fuel_chosen_by_reviewer"]
    if code.lower() in lower:  # reviewer typed an EPA name while editing
        return lower[code.lower()], []
    auto = (STATIONARY_AUTO if kind == "stationary" else MOBILE_AUTO).get(code)
    if kind == "stationary" and code == "propane" and quantity_unit:
        dimension = fuel_units.dimension_of(quantity_unit)
        auto = {fuel_units.LIQUID_VOLUME: "Propane", fuel_units.GAS_VOLUME: "Propane Gas"}.get(dimension)
    if auto:
        flags = ["fuel_auto_matched"]
        if code == "diesel" and kind == "stationary":
            flags.append("diesel_matched_to_distillate_fuel_oil_no_2")
        return auto, flags
    return None, []


def resolve_setup_facility(facilities: list[dict[str, Any]], decisions: dict[str, dict[str, Any]],
                           document_id: str, facility_name: Any, address: Any,
                           company: Any = None) -> dict[str, Any] | None:
    """The reviewer's facility for a document, else a clear name/address match."""

    chosen = (decisions.get(document_id) or {}).get("facilityId")
    if chosen:
        for facility in facilities:
            if facility.get("facilityId") == chosen:
                return facility
    return match_facility(facility_name, address, facilities, company)


@dataclass(frozen=True)
class FacilityPlacement:
    """Where one record's facility comes from. ``how`` says which step placed it. ``note`` says, in a plain
    sentence, why nothing was placed when the account or meter number had something to say about it;
    ``ambiguous`` is set when the numbers point at two or more facilities."""

    facility: dict[str, Any] | None = None
    how: str | None = None
    note: str | None = None
    ambiguous: bool = False
    # What a reviewer is told about the placement (the Evidence tree row's ``facility_basis``): ``by`` is
    # ``reviewer``, ``facility_name``, ``service_address``, ``account_number`` or ``meter_number``; ``reason`` is a
    # plain sentence. ``candidates`` are the facilities an ambiguous number points at.
    by: str | None = None
    reason: str | None = None
    candidates: tuple[dict[str, Any], ...] = ()
    # Placed by a number although the printed address differs: (``account`` or ``meter``, the printed place). The
    # Evidence tree row words the note from these (a row can hold several records).
    address_differs: tuple[str, str] | None = None
    # The name matched a Setup facility but the printed address plainly is not its address: nothing is placed (a
    # person decides) and ``note`` says so. ``candidates`` are that facility and the one the address points at.
    conflict: bool = False
    # The facility a record's own row names when the reviewer placed its whole document on another one (a document of
    # several sites): the record is left unplaced (``conflict``) and this says where its row points.
    row_names: dict[str, Any] | None = None


@dataclass
class DocumentPlaces:
    """The places a document's rows name: each distinct (facility name, service address) pair a record gives for
    placement, and whether the document is mobile fuel. Shared by every record of the document
    (``group_reviewed_records``); which Setup facilities they resolve to is worked out once per set of facilities."""

    pairs: tuple[tuple[Any, Any], ...]
    mobile: bool = False
    _resolved: dict[Any, frozenset[str]] = field(default_factory=dict)

    def facility_ids(self, facilities: list[dict[str, Any]], company: Any) -> frozenset[str]:
        """The distinct Setup facilities the rows resolve to (rows that name nothing, or match nothing or several, add
        none)."""

        key = (tuple((str(f.get("facilityId")), str(f.get("name")), str(f.get("address"))) for f in facilities),
               str(company))
        if key not in self._resolved:
            self._resolved[key] = frozenset(
                str(found.get("facilityId")) for name, address in self.pairs
                if (found := _row_site(facilities, name, address, self.mobile, company)) is not None)
        return self._resolved[key]


def _row_site(facilities: list[dict[str, Any]], name: Any, address: Any, mobile: bool,
              company: Any) -> dict[str, Any] | None:
    """The one Setup facility a row's own name and address point at, by the rules ``place_on_facility`` places by: a
    mobile row only by the facility's exact full name (a supplier's depot is no site); otherwise the name and address
    match (``match_facility_state``). None when nothing, or more than one facility, matches."""

    if mobile:
        wanted = " ".join(str(name or "").casefold().split())
        exact = [f for f in facilities if wanted and " ".join(str(f.get("name") or "").casefold().split()) == wanted]
        return exact[0] if len(exact) == 1 else None
    if not (_norm_text(name) or _norm_text(address)):
        return None
    found, _ = match_facility_state(name, address, facilities, company)
    return found


def _own_row_elsewhere(facilities: list[dict[str, Any]], record: Any, chosen: dict[str, Any],
                       company: Any) -> dict[str, Any] | None:
    """The Setup facility a record's own row names when it is not ``chosen`` (the facility a reviewer chose for the
    whole document), in a document whose rows resolve to two or more distinct Setup facilities; None otherwise. A
    single-site document (however its rows spell the site) is the reviewer's to correct as a whole: never asked here."""

    places = getattr(record, "document_places", None)
    if getattr(record, "record_index", None) is None or not isinstance(places, DocumentPlaces):
        return None
    if len(places.facility_ids(facilities, company)) < 2:
        return None
    found = _row_site(facilities, record.for_placement("facility_name"), record.for_placement("service_address"),
                      places.mobile, company)
    if found is None or found.get("facilityId") == chosen.get("facilityId"):
        return None
    return found


def place_on_facility(facilities: list[dict[str, Any]], decisions: dict[str, dict[str, Any]], document_id: str,
                      record: ReviewedRecord, company: Any = None) -> FacilityPlacement:
    """The one place a record's Setup facility is decided: the reviewer's choice, else the facility name and
    address (``match_facility_state``, with the engagement's ``company``), else (PROVISIONAL, see
    ``facility_identifiers``) the account or meter number.

    The number is used only when the name and address steps found nothing at all (not when they were ambiguous)
    and the bill gives no name and no address. A bill whose name or address matched nothing is never placed by
    its number: it gets a note that names the facility the number is listed on and asks for a choice. Values a
    reviewer rejected, or that only Claude read, are not read here.

    The reviewer's choice is for the whole document. In a document whose rows resolve to two or more Setup facilities
    (a workbook of two sites), a record whose own row names another Setup facility is not placed by it: it is left
    unplaced, with a note and ``row_names`` (``_own_row_elsewhere``). A wrong facility is worse than none."""

    chosen = (decisions.get(document_id) or {}).get("facilityId")
    if chosen:
        for facility in facilities:
            if facility.get("facilityId") == chosen:
                own_site = _own_row_elsewhere(facilities, record, facility, company)
                if own_site is not None:  # a document of several sites: the row's own site is never overridden
                    # Left unplaced, with no facility to choose: another choice for the whole document would only
                    # move the conflict to the rows of the other site.
                    return FacilityPlacement(
                        note=f"This row names {own_site.get('name')}, but the whole document was placed on "
                             f"{facility.get('name')}. Remove the document's facility choice, or move this row to "
                             f"{own_site.get('name')}.", conflict=True, row_names=own_site)
                return FacilityPlacement(facility, "Chosen by the reviewer", by="reviewer",
                                         reason=chosen_sentence(facility.get("name")))
    if getattr(record, "facility_lines_disagree", False):
        return FacilityPlacement()  # nothing else on the record places it either: the reviewer chooses
    name, address = record.for_placement("facility_name"), record.for_placement("service_address")
    if getattr(record, "canonical_type_id", None) == MOBILE and _norm_text(name):
        # A mobile record's facility column can hold a supplier's depot ("Boise Depot"): only the facility's exact full
        # name in Setup places it, never a shortened name, an alias or a partial match.
        def same(text: Any) -> str:
            return " ".join(str(text or "").casefold().split())

        exact = [f for f in facilities if same(f.get("name")) == same(name)]
        if len(exact) == 1:
            return FacilityPlacement(exact[0], "Facility name in Methodology review", by="facility_name",
                                     reason=name_matches_sentence("Facility name", exact[0].get("name")))
        return FacilityPlacement()
    found, ambiguous = match_facility_state(name, address, facilities, company)
    if found is not None:
        by_name = match_facility(name, None, facilities, company) is found
        where = address_conflict(address, found.get("address")) if by_name and address else None
        points_elsewhere = _other_sites_the_address_points_at(address, found, facilities) \
            if by_name and address and where is None else []
        if where is not None or points_elsewhere:  # the name says X, the address says somewhere else: never placed silently
            by_number = match_by_identifier(
                clean_account(record.for_placement("account_number"))
                if record.for_placement("account_number") is not None else None,
                record.for_placement("meter_number"), facilities)
            if by_number.facility is found and not by_number.ambiguous:  # the number agrees with the name: place it
                return FacilityPlacement(  # placed as before; the note only tells the reviewer about the address
                    found, by_number.reason, by=f"{by_number.kind}_number",
                    reason=matches_sentence(by_number.kind, found.get("name")),
                    address_differs=(by_number.kind or "", printed_place(address)) if found.get("address") else None)
            other: dict[str, Any] | None
            if points_elsewhere:  # a street, or a PO box's city and state, that is another facility's
                other = points_elsewhere[0]
            else:
                other = match_facility(None, address, [f for f in facilities if f is not found], company)
            why = f"matches {other.get('name')}" if other is not None else f"is {where}"
            return FacilityPlacement(
                note=f"Facility name matches {found.get('name')} but the address {why}. Choose the facility.",
                candidates=(found, *(points_elsewhere or ([other] if other is not None else []))), conflict=True)
        elsewhere = match_by_identifier(
            clean_account(record.for_placement("account_number"))
            if record.for_placement("account_number") is not None else None,
            record.for_placement("meter_number"), facilities)
        shortened = by_name and _norm_text(name) != _norm_text(found.get("name"))  # a name matched only in its short form
        if (not by_name or shortened) and elsewhere.facility is not None and elsewhere.facility is not found \
                and not elsewhere.ambiguous:
            # the account or meter number is listed on another facility than the one the address (or a shortened name)
            # found: the signals contradict, so nobody is placed (a wrong facility is worse than none). A full facility
            # name still outweighs a number on another facility (the number is provisional).
            basis = (f"facility name ({' '.join(str(name).split())})" if by_name
                     else f"service address ({' '.join(str(address).split())})")
            return FacilityPlacement(
                note=f"{elsewhere.what} is listed on {elsewhere.facility.get('name')}, but this bill's {basis} "
                     f"matches {found.get('name')}. Choose the facility.",
                candidates=(found, elsewhere.facility), conflict=True)
        if not by_name:
            named = _generic_name_target(name, found, facilities, company)
            if named is not None:  # a lone generic word ("Plant") that is exactly another facility's own name
                return FacilityPlacement(
                    note=f"Facility name ({' '.join(str(name).split())}) is the name of {named.get('name')}, but the "
                         f"address matches {found.get('name')}. Choose the facility.",
                    candidates=(found, named), conflict=True)
        return FacilityPlacement(
            found, "Facility name in Methodology review" if by_name else "Service address in Methodology review",
            by="facility_name" if by_name else "service_address",
            reason=name_matches_sentence("Facility name" if by_name else "Service address", found.get("name")))
    if ambiguous:
        return FacilityPlacement()
    account = record.for_placement("account_number")  # a bill saved before the label was dropped still matches
    by_number = match_by_identifier(clean_account(account) if account is not None else None,
                                    record.for_placement("meter_number"), facilities)
    if by_number.ambiguous:
        return FacilityPlacement(note=by_number.ambiguous + ". Choose the facility.", ambiguous=True,
                                 candidates=by_number.candidates)
    if by_number.facility is None:
        near = near_names(name, facilities) if not _norm_text(address) else []
        return FacilityPlacement(candidates=tuple(near)) if near else FacilityPlacement()
    own_company = _is_company(name, company)
    given = (_norm_text(address) and ("address", address)
             or (not own_company) and _norm_text(name) and ("facility name", name) or None)  # the company is no site's name
    if given is None:
        return FacilityPlacement(by_number.facility, by_number.reason, by=f"{by_number.kind}_number",
                                 reason=matches_sentence(by_number.kind, by_number.facility.get("name")))
    shown = " ".join(str(given[1]).split())
    return FacilityPlacement(note=f"{by_number.what} is listed on {by_number.facility.get('name')}, but this bill's "
                                  f"{given[0]} ({shown}) is not in Methodology review. Choose the facility.")


def value_counts(name: str, *, decided: bool, blank: bool, ai_pending: bool = False, conflict: bool = False,
                 reread_changed: bool = False, not_found: bool = False) -> bool:
    """THE definition of "a value to review" for one candidate of a field: the Evidence tree's counts, the document
    review's counts and Accept all all ask it (``ReviewedField.counts_as_value`` and ``plan_accept_all``). A value
    is something a person can decide: one that has a decision already, one that was read (or is pending from
    Sustentra's AI), two disagreeing reads, one a re-read changed under a decision, a field the read missed that
    the reviewer must enter (``field_not_found``, or one of ``MUST_ENTER_FIELDS``). Any other empty field is
    nothing: no card, no count, nothing held back."""

    return decided or not blank or ai_pending or conflict or reread_changed or not_found or name in MUST_ENTER_FIELDS


# On the first decision an Accept writes on a record: the values the read has for the record that the accepted record
# does not hold, {field name: [each value as read]}.
LEFT_OUT = "left_out"
# A date an Accept left out of the record is gone for every reader of it
DATE_FIELDS = (*PERIOD_FIELDS, "transaction_date")


NO_PLACE, TAKEN_OUT = "no_place", "taken_out"
# What can place a record on a facility. One the reviewer took out of the accepted record places it no longer; the two
# that also name it (a label, the grid region question) are gone for every reader.
NAME_FIELDS = ("facility_name", "service_address")
PLACEMENT_FIELDS = (*NAME_FIELDS, "account_number", "meter_number")
FACILITY_LINES_DISAGREE = "Choose the facility in Supporting documents."


def outside_record(canonical_type_id: str, items: list[dict[str, Any]], resolved: Iterable[Resolution]) -> list[str | None]:
    """THE rule for what a document's record leaves out of the review counts, one answer per item: a value the record has
    no place for (``no_place``: the bill's statement date), which nobody can decide there, and a value the reviewer took
    out of the record they accepted (``taken_out``), while that Accept stands and the read still says the same. It stays stored and is no value to
    review: the counts (``ReviewedField.counts_as_value``), Accept all and the review screen's items all ask this. A type
    with no record is reviewed value by value, so nothing of it is left out. An EMPTY, undecided value of a field the
    record has no box for (a gas bill's equipment capacity, one of ``MUST_ENTER_FIELDS`` for a refrigerant log) is
    ``no_place`` too: there is nowhere to enter it, unless its record is reviewed value by value (``_one_by_one``)."""

    from backend.app.services.bill_alternate import BASIS_FIELD
    from backend.app.services.document_record import TYPES, record_fields

    if canonical_type_id not in TYPES:
        return [None] * len(items)
    boxes = {*record_fields(canonical_type_id), BASIS_FIELD}  # which of two quantities counts is a choice
    places = {*boxes, *MUST_ENTER_FIELDS}
    resolved = list(resolved)
    apart = _one_by_one(canonical_type_id, items, resolved)
    taken_out: dict[Any, dict[str, Any]] = {}
    for item, found in zip(items, resolved):
        # the Accept says it on one of its decisions: deciding that value again on its own brings nothing back
        for decision in [*found.history, *([found.decision] if found.decision is not None else [])]:
            if isinstance(decision.get(LEFT_OUT), dict):
                taken_out.setdefault(item.get("record_index"), {}).update(decision[LEFT_OUT])
    out: list[str | None] = []
    for item, found in zip(items, resolved):
        name, gone = str(item.get("field_name")), taken_out.get(item.get("record_index"), {})
        taken = found.decision is None and name in gone and item.get("normalized_value") in gone[name]
        nowhere = (name not in boxes and found.decision is None and _blank(item.get("normalized_value"))
                   and item.get("record_index") not in apart)
        out.append(NO_PLACE if name not in places or nowhere else TAKEN_OUT if taken else None)
    return out


def _one_by_one(canonical_type_id: str, items: list[dict[str, Any]], resolved: list[Resolution]) -> set[Any]:
    """The record numbers that may be reviewed value by value beside the document's record, where every field has a
    place: when the records differ in fuel, facility or address they are not added up and the record holds only the
    first; and one whose quantity was rejected is left out of a total. (``document_total.shape`` also asks Setup; two
    spellings of one place read as apart here, which only keeps a value counted.)"""

    from backend.app.services.document_record import TYPES, record_index_of

    fuel = TYPES[canonical_type_id]["fuel"]
    places: dict[Any, dict[str, str]] = {}
    rejected: set[Any] = set()
    for item, found in zip(items, resolved):
        index, name = item.get("record_index"), str(item.get("field_name"))
        if index is None:
            continue
        mine = places.setdefault(index, {})
        decision = found.decision or {}
        if name == "activity_quantity" and decision.get("decision") == "rejected":
            rejected.add(index)
        if name in (fuel, "facility_name", "service_address"):
            value = decision.get("reviewed_value") or item.get("normalized_value")
            if not _blank(value):
                mine[name] = " ".join(str(value).casefold().split())
    if len(places) < 2:
        return set()
    if len({tuple(sorted(p.items())) for p in places.values()}) > 1:
        return set(places) - {record_index_of(items)}
    return rejected


@dataclass
class ReviewedField:
    name: str
    extracted: Any
    unit: str | None
    status: str  # accepted | edited | rejected | needs_more_evidence | unreviewed
    value: Any  # the value to use: reviewed value, else None
    source_reference: dict[str, Any] | None
    candidate_id: str | None = None
    reviewer: str | None = None  # the latest decision's reviewer (login) and time, when there is one
    reviewed_at: Any = None
    history: list[dict[str, Any]] = field(default_factory=list)  # every decision on it, oldest first
    # Claude read two different values for this field (ai_conflict) and the reviewer accepted both:
    # the field counts as unreviewed until one of them is rejected.
    conflict: bool = False
    # A reviewer's decision exists on an earlier read of this value but no longer applies (the document
    # was re-read and the record or its value changed): the field is unreviewed until it is reviewed again.
    reread_changed: bool = False
    flags: list[str] = field(default_factory=list)  # e.g. VALUE_CHANGED
    # What Claude read here, not yet decided by a reviewer (identifier fields only; see AI_IDENTIFIER_FIELDS).
    # Never an input to a calculation: best(), reviewed() and unit_of() do not see it.
    ai_reads: list[Any] = field(default_factory=list)
    # Sustentra's AI read a value here that nobody has decided yet (hidden from ``best()``, awaiting acceptance).
    ai_pending: bool = False
    # What Sustentra's AI suggested, while ``ai_pending`` (never an input to a calculation; B-11 only compares it
    # with the fuel of the line a person placed the record on)
    ai_value: Any = None
    # The read missed a required field (``field_not_found``): nobody can see a value there, but the reviewer must
    # enter one, so it counts as a value to review (see ``counts_as_value``).
    not_found_required: bool = False
    # The agreement check's state for a value the rules read (``ai_value_check``: agree, disagree, ai_silent, not_checked;
    # None: no check was made) and, on a disagreement, what Sustentra's AI read instead ({value, unit, source_reference}).
    # Display only: no calculation reads either.
    ai_check: str | None = None
    ai_alternative: dict[str, Any] | None = None
    read_unit: str | None = None  # the unit as read: ``unit`` is the reviewer's once they have decided
    outside_record: bool = False  # the document's record leaves it out (``outside_record``): no value to review
    taken_out: bool = False  # a placement value the reviewer took out of the accepted record
    # The other candidates of this field when the read gave it several (Sustentra's AI read it too, ``ai_conflict``):
    # the field stands for one of them (``_one_field``), but each is a value on the review screen with its own
    # decision, so the counts go through ``each()``. Empty for a field with one candidate.
    siblings: list["ReviewedField"] = field(default_factory=list, repr=False, compare=False)
    # The id of the review decision that applies to this value (None when none does): what a document record's
    # sign-off is checked against (``accepted_values``).
    decision_id: str | None = None
    # The place a reviewer gave when saving this value (``reviewed_location`` of the decision that applies), else None.
    reviewed_location: dict[str, Any] | None = None
    # Decided before a unit was read by its name (no ``unit_by_name``): which quantity counts stays as it was then.
    unit_as_typed: bool = False
    # PRO-161: what the document prints for the stored figure, where it is stored in another unit. Shown only.
    printed: Printed | None = field(default=None, repr=False, compare=False)

    @property
    def counts_as_value(self) -> bool:
        """Whether this candidate is a value in the review counts (values / accepted / to review / issues): see
        ``value_counts``."""

        return not self.outside_record and value_counts(self.name, decided=self.status != "unreviewed", blank=_blank(self.extracted),
                            ai_pending=self.ai_pending, conflict=self.conflict, reread_changed=self.reread_changed,
                            not_found=self.not_found_required)

    def each(self) -> list["ReviewedField"]:
        """Every candidate the review screen lists for this field, once per candidate id."""

        seen: set[str] = set()
        out: list[ReviewedField] = []
        for candidate in (self, *self.siblings):
            if candidate.candidate_id is not None:
                if candidate.candidate_id in seen:
                    continue
                seen.add(candidate.candidate_id)
            out.append(candidate)
        return out


@dataclass
class ReviewedRecord:
    document_id: str
    file_name: str | None
    canonical_type_id: str
    record_index: int | None
    fields: dict[str, ReviewedField]
    # E7 (R40): a bill that printed the same usage twice (volume and energy). ``activity_quantity`` is the pair that
    # counts and ``alternate_quantity`` the other; ``swapped`` says the one read second is counting, ``basis_decided``
    # that a person chose (the line's company unit never overrides a person).
    swapped: bool = False
    basis_decided: bool = False
    other_unit: ReviewedField | None = None
    # The places the document's rows name (``DocumentPlaces``, set by ``group_reviewed_records``). When they resolve to
    # two or more Setup facilities, a facility chosen for the whole document never moves a record whose own row names
    # another one.
    document_places: DocumentPlaces | None = None
    # An Accept left a date out of this record and the read now gives that date otherwise (``shown_date``)
    date_returned: bool = False
    # The accepted record names two different facilities: neither counts, nor the one the reviewer deleted
    facility_lines_disagree: bool = False
    # The one facility its typed lines name, where they spell it differently and so gave the field no value
    typed_facility: str | None = None
    # Likewise the address its typed lines give, where no line of the read holds one
    typed_address: str | None = None
    # PRO-124: this is the document's accepted total (``services/document_total``), counted instead of its read records
    holds_total: bool = False
    # Of an accepted total: the records it counts, with the values its Accept took (a suggestion of Sustentra's AI among
    # them). The data quality checks and the months of a line look at these, so a total hides nothing they would show.
    parts: list["ReviewedRecord"] = field(default_factory=list, repr=False, compare=False)

    @property
    def period_dated(self) -> bool:
        """A mobile record holding a total over several purchases is dated by its service period, not by one
        purchase's transaction date; so is one whose transaction date an Accept left out."""

        transaction = self.fields.get("transaction_date")
        if self.canonical_type_id != MOBILE:
            return False
        return (self.holds_total and transaction is None) or (transaction is not None and transaction.outside_record)

    @property
    def has_alternate(self) -> bool:
        return "alternate_quantity" in self.fields and "activity_quantity" in self.fields

    def swap_alternate(self) -> None:
        """Count the other quantity: the two swap names, and the unit field with them. Only one ever counts."""

        quantity, alternate = self.fields["activity_quantity"], self.fields["alternate_quantity"]
        self.fields["activity_quantity"] = replace(alternate, name="activity_quantity")
        self.fields["alternate_quantity"] = replace(quantity, name="alternate_quantity")
        unit = self.fields.get("activity_unit")
        shown = self.other_unit or ReviewedField(
            name="activity_unit", extracted=alternate.unit, unit=None, status=alternate.status,
            value=alternate.unit if alternate.status in REVIEWED else None, source_reference=alternate.source_reference)
        if unit is not None:
            self.fields["activity_unit"], self.other_unit = shown, unit
        self.swapped = not self.swapped
        for part in self.parts:  # a total counts in its other unit: so do the records it adds up
            if part.has_alternate:
                part.swap_alternate()

    def may_swap_to_alternate(self, explicit: bool) -> bool:
        """Whether the other quantity may count instead. Never one a person rejected (or asked for more evidence on):
        the accepted quantity keeps counting. One nobody has decided yet counts only when a person chose it
        (``explicit``; the record then waits for its acceptance) or when the counting quantity is not accepted either."""

        other, current = self.fields["alternate_quantity"], self.fields["activity_quantity"]
        if other.status in ("rejected", "needs_more_evidence"):
            return False
        return other.status in REVIEWED or explicit or current.status not in REVIEWED

    def count_dimension(self, dimension: str) -> None:
        """The line counts in ``dimension`` (its company unit's): when a person has not chosen and only the other
        quantity is in it, that one counts."""

        if not self.has_alternate or self.basis_decided:
            return

        def of(item: ReviewedField) -> str | None:
            if not item.unit:
                return None
            unit = str(item.unit)
            try:
                return fuel_units.dimension_of(unit if item.unit_as_typed else fuel_units.unit_named(unit) or unit)
            except fuel_units.UnitError:
                return None

        if (of(self.fields["activity_quantity"]) != dimension and of(self.fields["alternate_quantity"]) == dimension
                and self.may_swap_to_alternate(explicit=False)):
            self.swap_alternate()

    @property
    def label(self) -> str:
        name = self.file_name or self.document_id
        return name if self.record_index is None else f"{name} (record {self.record_index})"

    def reviewed(self, name: str) -> Any:
        item = self.fields.get(name)
        return item.value if item is not None and item.status in REVIEWED else None

    def best(self, name: str) -> Any:
        """Reviewed value when there is one, else the extracted value (descriptive fields)."""

        item = self.fields.get(name)
        if name == "facility_name" and self.typed_facility is not None:
            return self.typed_facility
        if name == "service_address" and self.typed_address is not None:
            return self.typed_address
        if item is None or (item.outside_record and name in DATE_FIELDS) or (item.taken_out and name in NAME_FIELDS) or (
                self.facility_lines_disagree and name == "facility_name"):
            return None
        return item.value if item.status in REVIEWED else item.extracted

    def shown_date(self, name: str) -> Any:
        """A date as the tree, the schedules, request files and data checks show it: ``best``, except where a later read
        put a date back beside the one an Accept had left alone. The two were never one period, so both are the read's
        as they are now; a read whose end is before its start gives the start alone."""

        if not self.date_returned or name not in PERIOD_FIELDS:
            return self.best(name)
        start, end = (None if (f := self.fields.get(n)) is None or f.outside_record else f.extracted
                      for n in PERIOD_FIELDS)
        first, last = to_date(start), to_date(end)
        if name == PERIOD_FIELDS[0]:
            return start
        return None if first and last and last < first else end

    def date_present(self, name: str) -> bool:
        """Whether this date field has an accepted date: an accepted or edited one, or one the rules read that
        nobody rejected. A rejected date is no date, even though the rules read one, and neither is an AI
        suggestion nobody has decided: a suggestion is not an accepted date (one definition of ``date_missing``
        for the Step 1 rows, the Evidence flag and accept-all)."""

        item = self.fields.get(name)
        if item is None or item.outside_record:  # taken out of the accepted record: an end date turned into a date
            return False
        if item.status in REVIEWED:
            return to_date(item.value) is not None
        if item.status == "rejected":
            return False
        return to_date(item.extracted) is not None

    def dated(self, name: str) -> Any:
        """The value of a date field that counts as a date (``date_present``), else None: a rejected date and an
        undecided AI suggestion give nothing, so no reader works from a date nobody accepted."""

        return self.best(name) if self.date_present(name) else None

    def missing_dates(self) -> list[str]:
        """The sides of this record's date with no date, ``"start"`` / ``"end"`` (BE-15d). A one-sided service
        period lists the other side only; it is not ``date_missing``."""

        names: tuple[str, ...]
        if self.canonical_type_id == MOBILE and not self.period_dated:
            names = ("transaction_date",)
        elif self.canonical_type_id == REFRIGERANT:
            names = ("service_date",)
        else:
            names = PERIOD_FIELDS
        absent = [n for n in names if not self.date_present(n)]
        if len(names) == 1:
            return ["start", "end"] if absent else []
        return [side for side, n in zip(("start", "end"), names) if n in absent]

    def unaccepted_period_fields(self) -> list[str]:
        """The service period fields of this record that the rules read and that nobody has accepted or rejected (E6,
        R30): the record waits for them before it counts. A period with nothing read, one Sustentra's AI only
        suggested (it is no date until accepted: BE-15d), or one a reviewer rejected, is not waited for: that is
        ``date_missing`` (the record counts undated, the red dot). Only the
        types with a service period (stationary, electricity, steam and hot or chilled water); a mobile
        transaction date or a refrigerant service date is not one."""

        if self.canonical_type_id not in PERIOD_TYPES:
            return []
        waiting = []
        for name in PERIOD_FIELDS:
            item = self.fields.get(name)
            if item is None or item.outside_record or item.status in REVIEWED or item.status == "rejected":
                continue
            if to_date(item.extracted) is not None:  # an AI suggestion is hidden (``extracted`` None): date_missing
                waiting.append(name)
        return waiting

    @property
    def date_missing(self) -> bool:
        """The ONE definition of "date missing": no accepted service period (no date, a rejected period, or one that
        only exists as an undecided AI suggestion). Step 1 rows, the Evidence flag and accept-all all read this. It is not a
        warning and never changes what the recalculation counts (that is BE-11k's)."""

        return len(self.missing_dates()) == 2

    def for_placement(self, name: str) -> Any:
        """The value that may decide which facility a bill belongs to: reviewed, or read by the rules
        (``best``), but nothing a reviewer rejected or asked for more evidence on."""

        item = self.fields.get(name)
        if name == "facility_name" and self.typed_facility is not None:
            return self.typed_facility
        if name == "service_address" and self.typed_address is not None:
            return self.typed_address
        if item is None or item.taken_out or item.status in NOT_FOR_PLACEMENT:
            return None
        return self.best(name)

    def unit_of(self, name: str) -> str | None:
        item = self.fields.get(name)
        return item.unit if item is not None else None

    def identifiers(self, name: str) -> list[tuple[Any, bool]]:
        """The values of an identifier field for the schedule's Source identifiers, each with whether Claude
        read it: the reviewed or rule-read value, else what Claude read and nobody has decided yet. Only for
        display: use ``best`` for anything that feeds a number."""

        item = self.fields.get(name)
        if item is None:
            return []
        value = self.best(name)
        if value not in (None, ""):
            return [(value, False)]
        return [(read, True) for read in item.ai_reads if read not in (None, "")]


def latest_decisions(decisions: Any) -> dict[str, dict]:
    """The latest review decision per candidate id (later entries win). This is the raw per-id
    lookup; what applies to an extracted item is ``resolve_decisions`` / ``effective_decision``."""

    return {str(d.get("candidate_id")): d for d in decisions}


# ---------------------------------------------------------------------------------------------
# Which decision applies to an extracted item
#
# A decision is stored under a candidate id built from the field and the record's *index*
# (``...::{field}::r{n}``). A re-read can renumber the records, so the id alone cannot say the
# decision was made on this value. ``effective_decision`` is the one place that decides.
# ---------------------------------------------------------------------------------------------
_RECORD_INDEX_SEGMENT = re.compile(r"^r\d+(?::|$)")
# ``...::r2`` and Claude's alternative candidates ``...::r2::ai2``
_INDEX_SUFFIX = re.compile(r"::r(\d+)(?:::ai\d+)?$")
_PLAIN_NUMBER = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_THOUSANDS_NUMBER = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")


@dataclass
class EffectiveDecision:
    """``decision`` is the stored decision when it applies to the item, else None. ``same_record``: the
    decision was made on this record (an accept whose value changed is the same record, but does not apply)."""

    decision: dict | None
    applies: bool
    value_changed: bool = False  # an edit/reject carried over although the extracted value changed
    same_record: bool = False


@dataclass
class Resolution:
    """What a re-read left of the reviewer's decisions on one extracted item."""

    decision: dict | None = None  # the latest decision that applies, else None (unreviewed)
    value_changed: bool = False
    reread_changed: bool = False  # decisions exist on this record but none applies any more
    # Every decision made on this record, oldest first. The ones a re-read made void are copies marked
    # ``superseded_by_reread: True``; the stored decisions are never changed or removed.
    history: list[dict] = field(default_factory=list)


# The key under which the latest read's items say which record of each earlier read they were (``read_trail``). Never
# stored with a decision and never sent to a client.
READ_TRAIL = "read_trail"
READ_AT = "read_at"  # on a served item and a decision's snapshot: when the read it came from was stored


def record_key_of(container: Any) -> str | None:
    """The ``record_key`` of an extracted item or a decision's candidate snapshot."""

    if not isinstance(container, dict):
        return None
    key = container.get("record_key")
    if not key and isinstance(container.get("source_reference"), dict):
        key = container["source_reference"].get("record_key")
    return str(key) if key else None


@lru_cache(maxsize=65536)
def _identity_of(record_key: str) -> str | None:
    rest = _RECORD_INDEX_SEGMENT.sub("", record_key, count=1).strip()
    return rest or None


def record_identity(record_key: str | None) -> str | None:
    """A record key without its leading ``r{index}`` segment: the hint and the service period,
    which stay the same when a re-read renumbers the records. None when nothing is left."""

    if not record_key:
        return None
    return _identity_of(str(record_key))  # the same keys come round for every item and decision: worked out once


def _index_of(decision: dict[str, Any]) -> int | None:
    """The record index a decision was made on: the snapshot's ``record_index`` when it has one, else
    the ``::r{n}`` (or ``::r{n}::ai{m}``) end of its candidate id. None for a single-record document."""

    snapshot = decision.get("candidate_snapshot")
    if isinstance(snapshot, dict) and isinstance(snapshot.get("record_index"), int) \
            and not isinstance(snapshot.get("record_index"), bool):
        return int(snapshot["record_index"])
    found = _INDEX_SUFFIX.search(str(decision.get("candidate_id") or ""))
    return int(found.group(1)) if found else None


def _doc_of(record: dict[str, Any]) -> str:
    return str(record.get("document_id"))


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _number(value: Any) -> float | None:
    """A number, or text that is one: digits, an optional decimal part, and commas only as thousands
    separators ("1,234.5"). "12 34" is not a number, so it never equals 1234."""

    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, str):
        text = value.strip()
        if _THOUSANDS_NUMBER.match(text):
            text = text.replace(",", "")
        if _PLAIN_NUMBER.match(text):
            return float(text)
    return None


def same_value(a: Any, b: Any) -> bool:
    """Numbers compare numerically (58.92 equals "58.92"), the rest as trimmed text; blank equals only blank."""

    if _blank(a) or _blank(b):
        return _blank(a) and _blank(b)
    na, nb = _number(a), _number(b)
    if na is not None and nb is not None:
        return math.isclose(na, nb, rel_tol=1e-9, abs_tol=1e-9)
    return str(a).strip() == str(b).strip()


def _same_unit(a: Any, b: Any) -> bool:
    def norm(u: Any) -> str | None:
        return None if _blank(u) else str(u).strip().casefold()

    return norm(a) == norm(b)


def _keys_by_record(records: list[dict[str, Any]]) -> dict[tuple[str, int | None], str]:
    """A record's key as its items carry it, by document and record index: Claude's alternative
    candidates (``::ai2``) have none of their own, so they take the key of the record they sit in."""

    out: dict[tuple[str, int | None], str] = {}
    for rec in records:
        key = record_key_of(rec)
        if key:
            index = rec.get("record_index") if "record_index" in rec else _index_of(rec)
            out.setdefault((_doc_of(rec), index), key)
    return out


def item_periods(items: Iterable[dict[str, Any]]) -> dict[tuple[str, Any], tuple[Any, Any]]:
    """Each record's service period as the re-read extracted it, by document and ``record_index``."""

    found: dict[tuple[str, Any], dict[str, Any]] = {}
    for item in items:
        name = item.get("field_name")
        if name in PERIOD_FIELDS:
            found.setdefault((_doc_of(item), item.get("record_index")), {})[name] = item.get("normalized_value")
    return {k: (p.get("service_period_start"), p.get("service_period_end")) for k, p in found.items()}


def decision_period(decisions: list[dict], position: int) -> tuple[Any, Any]:
    """The service period a decision was made on, from the snapshots of the decisions on the same
    record's period fields (the nearest in the list, which is time order). ``(None, None)`` when the
    reviewer never decided them. Used only when a record key is missing."""

    index, doc = _index_of(decisions[position]), _doc_of(decisions[position])
    out: list[Any] = []
    for name in PERIOD_FIELDS:
        best: tuple[int, Any] | None = None
        for i, other in enumerate(decisions):
            snap = other.get("candidate_snapshot")
            if not isinstance(snap, dict) or (snap.get("field_name") or other.get("field_name")) != name \
                    or _index_of(other) != index or _doc_of(other) != doc:
                continue
            distance = abs(i - position)
            if best is None or distance <= best[0]:
                best = (distance, snap.get("normalized_value"))
        out.append(None if best is None else best[1])
    return out[0], out[1]


def _decision_key(decisions: list[dict], position: int) -> str | None:
    """The record key a decision was made on: its own snapshot's, else the nearest decision on the same
    record (same document and index) that has one."""

    own = record_key_of(decisions[position].get("candidate_snapshot"))
    if own:
        return own
    index, doc = _index_of(decisions[position]), _doc_of(decisions[position])
    best: tuple[int, str] | None = None
    for i, other in enumerate(decisions):
        key = record_key_of(other.get("candidate_snapshot"))
        if key and ADDED_BY_REVIEWER in ((other.get("candidate_snapshot") or {}).get("validation_flags") or []):
            continue  # a value added by hand sits on the index it was made on: after a re-read that may be another record
        if key and _index_of(other) == index and _doc_of(other) == doc \
                and (best is None or abs(i - position) <= best[0]):
            best = (abs(i - position), key)
    return None if best is None else best[1]


def effective_decision(item: dict[str, Any], decision: dict[str, Any], *,
                       item_key: str | None = None, decided_key: str | None = None,
                       item_period: tuple[Any, Any] | None = None,
                       decided_period: tuple[Any, Any] | None = None,
                       twin: bool = False) -> EffectiveDecision:
    """Whether a stored review decision applies to an extracted item of the latest read.

    It applies only when it was made on the same document, field and record:
      * the record keys, without their ``r{index}`` segment (hint and service period), are equal.
        ``item_key`` / ``decided_key`` are the keys of the record the item / decision sits in (given by
        ``resolve_decisions``; they default to the ones the item and the snapshot carry). When either
        side has no key the service periods are compared instead (``item_period`` and ``decided_period``:
        ``(start, end)`` as the read and the review saw them; a side the review never decided is not compared), and
        the decision must sit under the item's own candidate id. A decision with no period evidence at all cannot be told apart from its record:
        it is kept (the value rule below still protects an accept);
      * an accept also needs the accepted value to be unchanged (value and unit, numbers numerically);
      * an edit, a reject or "needs more evidence" carries over when the record is the same, even
        if the extracted value changed (``value_changed`` says so, for a validation flag). On ``twin``
        records (the read has several with the same hint and period) it carries over only if the value
        is unchanged, since the record cannot be told from its twin.
    A decision with no candidate snapshot cannot be compared: it applies by candidate id on a
    single-record document and never on a multi-record one. Nothing is ever deleted: a decision that
    does not apply stays in the history."""

    none = EffectiveDecision(None, False)
    same_id = str(decision.get("candidate_id")) == str(item.get("candidate_id"))
    snapshot = decision.get("candidate_snapshot")
    if not isinstance(snapshot, dict) or not snapshot:
        single = item.get("record_index") is None and _index_of(decision) is None
        ok = same_id and single
        return EffectiveDecision(decision if ok else None, ok, same_record=ok)
    if _doc_of(decision) != _doc_of(item) and decision.get("document_id") is not None \
            and item.get("document_id") is not None:
        return none
    field_name = snapshot.get("field_name") or decision.get("field_name")
    if field_name is not None and str(field_name) != str(item.get("field_name")):
        return none
    decided_key = decided_key if decided_key is not None else record_key_of(snapshot)
    item_key = item_key if item_key is not None else record_key_of(item)
    decided_id, read_id = record_identity(decided_key), record_identity(item_key)
    if decided_id and read_id:
        same_record = decided_id == read_id
    elif not decided_key and not item_key and _index_of(decision) is None and item.get("record_index") is None:
        same_record = True  # a single-record document before and after
    else:
        # a side the reviewer never decided is no evidence: a date accepted alone does not say the other one changed
        same_record = same_id and all(decided is None or decided == read for decided, read
                                      in zip(decided_period or (None, None), item_period or (None, None)))
    if not same_record:
        return none
    unchanged = same_value(snapshot.get("normalized_value"), item.get("normalized_value")) \
        and _same_unit(snapshot.get("unit"), item.get("unit"))
    if decision.get("decision") == "accepted":
        return EffectiveDecision(decision if unchanged else None, unchanged, same_record=True)
    if twin and not unchanged:
        return EffectiveDecision(None, False, same_record=True)
    return EffectiveDecision(decision, True, value_changed=not unchanged, same_record=True)


def retracted_ids(reviews: Iterable[dict[str, Any]]) -> set[str]:
    """Ids of the decisions a ``retracted`` decision takes back (B-1). A retraction can itself be taken back (undoing an
    Accept gives back what it removed): a retraction taken back by a standing retraction takes nothing back, so the
    decision it targeted stands again."""

    targets = {str(d["review_decision_id"]): str(d["retracts_review_decision_id"]) for d in reviews
               if d.get("decision") == RETRACTED and d.get("retracts_review_decision_id")}
    by_target: dict[str, list[str]] = {}
    for rid, target in targets.items():
        by_target.setdefault(target, []).append(rid)
    standing: dict[str, bool] = {}

    def stands(rid: str, seen: frozenset[str] = frozenset()) -> bool:
        if rid not in standing:
            standing[rid] = rid not in seen and not any(
                stands(r, seen | {rid}) for r in by_target.get(rid, []))
        return standing[rid]

    return {target for rid, target in targets.items() if stands(rid)}


def without_retracted(reviews: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The decisions that can still apply: the ``retracted`` decisions themselves and the decisions they take back
    are left out (the same objects, in the same order). A value a reviewer added and then removed is back to what it
    was before: an earlier decision on it applies again, and with none it is unreviewed. A candidate a reviewer made
    (B-1 phase 2) whose every adding was taken back is gone with all its decisions, an acceptance of it included: removal
    fully undoes. Nothing is deleted: the history keeps all of it. A retraction of an unknown id takes nothing back."""

    decisions = list(reviews)
    gone = retracted_ids(decisions)
    if not gone:
        return decisions
    entered: dict[str, list[str]] = {}
    for d in decisions:
        snapshot = d.get("candidate_snapshot")
        if d.get("reviewer_entered") and d.get("decision") == "edited" and isinstance(snapshot, dict) \
                and ADDED_BY_REVIEWER in (snapshot.get("validation_flags") or []):
            entered.setdefault(str(d.get("candidate_id")), []).append(str(d.get("review_decision_id")))
    dead = {cid for cid, ids in entered.items() if all(i in gone for i in ids)}
    return [d for d in decisions if d.get("decision") != RETRACTED and str(d.get("review_decision_id")) not in gone
            and str(d.get("candidate_id")) not in dead]


def added_candidates(reviews: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The candidates reviewers made (B-1 phase 2) that still have a decision: candidate id -> the candidate as the
    server built it when the first of its decisions was saved (the snapshot), in the order they were made. A candidate
    whose every decision was taken back is not here."""

    out: dict[str, dict[str, Any]] = {}
    for decision in without_retracted(reviews):
        snapshot = decision.get("candidate_snapshot")
        if isinstance(snapshot, dict) and ADDED_BY_REVIEWER in (snapshot.get("validation_flags") or []):
            out.setdefault(str(decision.get("candidate_id")), snapshot)
    return out


def items_with_added(items: list[dict[str, Any]], reviews: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The read's items followed by the values reviewers added that the read had no candidate for (B-1 phase 2), each as
    an item, so a hand-added record is a record like any the read made: the tree, the schedule, the recalculation, the
    data quality checks and the export see it, and a decision on it applies by its candidate id.

    A record a reviewer built is known by its stable identity (``added_record``, ``added-<12 hex>``), never by a position:
    it is numbered after the read's records, in the order the records were made, and a re-read that finds more records only
    moves the number (every item carries ``record_key`` ``r<number>:<identity>``, and a decision is matched to its record by
    that identity), so two records never merge and no decision is lost. A value added to a record the read made keeps that
    record's index. ``reviews`` are the decisions that can apply. Without added values ``items`` is returned as it is."""

    reviews = list(reviews)
    added = added_candidates(reviews)
    known = {str(i.get("candidate_id")) for i in items}
    fresh = [dict(snapshot) for cid, snapshot in added.items() if cid not in known]
    if not fresh:
        return items
    top = top_record_index(items)
    number: dict[str, int] = {}
    read_records: dict[str, dict[Any, str]] = {}  # identity of a read record -> the index and key of each that has it
    keys: dict[tuple[str, Any], str | None] = {}
    for read in items:
        key = record_key_of(read)
        keys.setdefault((_doc_of(read), read.get("record_index")), key)
        if key and record_identity(key):
            read_records.setdefault(str(record_identity(key)), {}).setdefault(read.get("record_index"), key)
    trails = _trails(items)
    made: dict[str, dict[str, Any]] = {}  # the decision each value was added by
    for decision in without_retracted(reviews):
        made.setdefault(str(decision.get("candidate_id")), decision)
    placed: list[dict[str, Any]] = []
    for item in fresh:
        identity = item.get("added_record")
        if identity:
            if identity not in number:
                top += 1
                number[identity] = top
            item["record_index"] = number[identity]
            item["record_key"] = f"r{number[identity]}:{identity}"
            placed.append(item)
            continue
        document = _doc_of(item)
        read_then = _read_of(made[str(item.get("candidate_id"))], trails.get(document))
        if read_then is not None:
            # added to a record of an earlier read: it goes on the record that one is now, or on none
            now = _records_now(trails[document], read_then)
            if item.get("record_index") not in now:
                continue
            item["record_index"] = now[item.get("record_index")]
            item["record_key"] = keys.get((document, item["record_index"]))
        elif record_identity(record_key_of(item)):
            # added on this read: the record with the same hint and period, at its own number when several have them
            found = read_records.get(str(record_identity(record_key_of(item))), {})
            if not found:
                continue
            index = item.get("record_index") if item.get("record_index") in found else next(iter(found))
            item["record_index"], item["record_key"] = index, found[index]
        placed.append(item)
    return [*items, *placed]


def top_record_index(items: list[dict[str, Any]]) -> int:
    """The highest record index among the items (0 when none has one)."""

    return max([int(i["record_index"]) for i in items if isinstance(i.get("record_index"), int)], default=0)


def added_record_numbers(items: list[dict[str, Any]]) -> dict[str, int]:
    """Identity -> current record index of every hand-added record among ``items`` (from ``items_with_added``)."""

    return {str(i["added_record"]): int(i["record_index"]) for i in items
            if i.get("added_record") and isinstance(i.get("record_index"), int)}


def place_of_value(value: Any) -> tuple[Any, ...] | None:
    """Where a value (an item, or the snapshot a decision was made on) stands in the file: (sheet, page, cell, box).
    None when the read found nothing there."""

    ref = value.get("source_reference") if isinstance(value, dict) else None
    if not isinstance(ref, dict):
        return None
    cell, box = ref.get("cell_or_range"), ref.get("bounding_box")
    if isinstance(box, dict) and all(isinstance(box.get(k), (int, float)) for k in ("x", "y", "width", "height")):
        return ref.get("sheet_name"), ref.get("page_number"), cell, (box["x"], box["y"], box["width"], box["height"])
    return (ref.get("sheet_name"), ref.get("page_number"), cell, None) if cell else None


def _is_alternative(candidate_id: Any) -> bool:
    return bool(re.search(r"::ai\d+$", str(candidate_id)))


def _trails(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each document's earlier reads, as ``read_trail.with_read_trail`` put them on its latest items."""

    return {_doc_of(i): i[READ_TRAIL] for i in items if i.get(READ_TRAIL)}


def _when(value: Any) -> datetime | None:
    moment = _moment(value)
    return moment if moment is None or moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _read_of(decision: dict[str, Any], trail: dict[str, Any] | None) -> dict[str, Any] | None:
    """The earlier read a decision was made on. None when that is the latest read; ``{}`` when it cannot be told.

    The decision names the read its page showed (``READ_AT``, taken only when it is a read of this document). One
    saved without it was made on the last read stored before it, if that read has its value where the page showed it (on the
    same record, when a read has that record's key), and else on the newest read that does."""

    if trail is None:
        return None
    reads = [*trail["earlier"], {"at": trail["at"], "items": trail["now"]}]
    snapshot = decision.get("candidate_snapshot")
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    named = _when(snapshot.get(READ_AT))
    found = next((r for r in reversed(reads) if _when(r["at"]) == named), None) if named is not None else None
    made = _when(decision.get("reviewed_at"))
    if found is None:
        if not trail["earlier"] or made is None:
            return None  # one stored read: the decision was made on it, also if it is older
        timed = next((r for r in reversed(reads) if (at := _when(r["at"])) is not None and at <= made), None)
        place, key = place_of_value(snapshot), record_key_of(snapshot)

        def shows(read: dict[str, Any], same_record: bool) -> bool:
            return any(isinstance(i, dict) and str(i.get("candidate_id")) == str(decision.get("candidate_id"))
                       and place_of_value(i) == place and (not same_record or record_key_of(i) == key)
                       for i in read["items"])

        def read_showing(same_record: bool) -> dict[str, Any] | None:
            if timed is not None and shows(timed, same_record):
                return timed
            return next((r for r in reversed(reads) if shows(r, same_record)), None)

        # nothing to look for: no place, or one the reviewer marked for a value the read did not find
        if place is None or ADDED_BY_REVIEWER in (snapshot.get("validation_flags") or []):
            found = timed
        else:
            # a fuel or unit read from a column header has the same place on every record: its record's key tells them
            # apart. When no read has it there with that key, the place alone tells
            found = (read_showing(True) if key is not None else None) or read_showing(False)
    if found is None:
        return {}
    return None if found is reads[-1] else found


def _records_now(trail: dict[str, Any], read: dict[str, Any]) -> dict[Any, Any]:
    """Record of an earlier read -> the same record in the latest one; none of them when that read is not stored."""

    from backend.app.services.read_trail import record_map

    return record_map(trail, read) if read else {}


@dataclass
class _Placement:
    """A decision made on an earlier read: the item it is on now (``certain``), or the one to ask about again."""

    items: list[int]
    certain: bool


def _placed_by_read(items: list[dict[str, Any]], decisions: list[dict]) -> dict[int, _Placement]:
    """A decision made on an earlier read follows its record to where that record is now, never its record number. A
    decision made on the latest read, and one on a record added by hand, is not here: it is matched by its candidate id
    and record key. Keyed by the decision's position."""

    trails = _trails(items)
    if not trails:
        return {}  # one read of every document: nearly always
    of_field: dict[tuple[str, str], list[int]] = {}
    for at, item in enumerate(items):
        of_field.setdefault((_doc_of(item), str(item.get("field_name"))), []).append(at)
    placed: dict[int, _Placement] = {}
    lost: list[tuple[int, list[int], list[int]]] = []  # decisions whose record the latest read cannot tell
    made: dict[str, dict[str, Any]] = {}  # the decision each added value was added by
    for decision in without_retracted(decisions):
        made.setdefault(str(decision.get("candidate_id")), decision)
    for i, decision in enumerate(decisions):
        snapshot = decision.get("candidate_snapshot")
        if not isinstance(snapshot, dict) or not snapshot or snapshot.get("added_record") or decision.get("added_record"):
            continue
        document, name = _doc_of(decision), str(snapshot.get("field_name") or decision.get("field_name"))
        # a value added to a record keeps the record number of the read it was added on, however often it is edited
        added = ADDED_BY_REVIEWER in (snapshot.get("validation_flags") or [])
        basis = made.get(str(decision.get("candidate_id")), decision) if added else decision
        read = _read_of(basis, trails.get(document))
        pool = of_field.get((document, name), [])
        if read is None or not pool:
            continue
        candidate, index = str(decision.get("candidate_id")), _index_of(decision)
        same = [at for at in pool if str(items[at].get("candidate_id")) == candidate]
        hits = []
        now = _records_now(trails[document], read)
        if index in now:
            hits = [at for at in pool if items[at].get("record_index") == now[index]
                    and _is_alternative(items[at].get("candidate_id")) == _is_alternative(candidate)]
            hits = [at for at in hits if str(items[at].get("candidate_id")) == candidate] or hits
        if hits:
            placed[i] = _Placement(hits[:1], True)
        else:
            lost.append((i, same, pool))
    held = {at for where in placed.values() for at in where.items}
    for i, same, pool in lost:  # asked about again on a value no other earlier decision holds
        placed[i] = _Placement((([at for at in same if at not in held]) or
                                [at for at in pool if at not in held] or pool)[:1], False)
    return placed


def resolve_decisions(items: list[dict[str, Any]], reviews: Iterable[dict[str, Any]]) -> list[Resolution]:
    """For each extracted item (same order), the reviewer decision that applies to it.

    The candidate id finds the decisions made on the same field and record index; a decision whose
    record moved to another index in a re-read is found through its record key (hint and period), when
    that identifies one record of the read. Decisions are matched within their own document only.
    The latest decision that applies wins."""

    # B-1: a value a reviewer added and removed is as if never added. A document's total (PRO-124) is no decision on any
    # value of the read: only ``document_total`` reads it.
    decisions = [d for d in without_retracted(reviews) if not d.get(DOCUMENT_TOTAL)]
    decided_keys = [_decision_key(decisions, i) for i in range(len(decisions))]
    by_id: dict[str, list[int]] = {}
    by_record: dict[tuple[str, str, str | None], list[int]] = {}  # the decisions on a field of a record, by its identity
    for i, d in enumerate(decisions):
        by_id.setdefault(str(d.get("candidate_id")), []).append(i)
        snap = d.get("candidate_snapshot")
        named = snap.get("field_name") if isinstance(snap, dict) else None
        by_record.setdefault((_doc_of(d), str(named or d.get("field_name")), record_identity(decided_keys[i])),
                             []).append(i)
    periods = item_periods(items)
    read_keys = _keys_by_record(items)
    decided_periods: dict[int, tuple[Any, Any]] = {}
    item_key_of = [record_key_of(i) or read_keys.get((_doc_of(i), i.get("record_index"))) for i in items]
    identities = Counter((_doc_of(i), str(i.get("field_name")), record_identity(k))
                         for i, k in zip(items, item_key_of) if record_identity(k))
    placed = _placed_by_read(items, decisions)
    on_item: dict[int, list[int]] = {}
    for i, placement in placed.items():
        for at in placement.items:
            on_item.setdefault(at, []).append(i)
    out: list[Resolution] = []
    for at, (item, item_key) in enumerate(zip(items, item_key_of)):
        direct = [] if item.get("candidate_id") is None else by_id.get(str(item.get("candidate_id")), [])
        read_id = record_identity(item_key)
        twin = bool(read_id) and identities[(_doc_of(item), str(item.get("field_name")), read_id)] > 1
        moved: list[int] = []
        if read_id and not twin:
            moved = [i for i in by_record.get((_doc_of(item), str(item.get("field_name")), read_id), []) if i not in direct]
        considered = sorted({i for i in [*direct, *moved] if i not in placed} | set(on_item.get(at, ())))
        applying: list[tuple[int, EffectiveDecision]] = []
        history: list[dict] = []
        for i in considered:
            # The period a decision was made on matters only when a record key is missing on either side
            # (effective_decision compares keys first); finding it reads every decision of the document,
            # so it is not worked out for the common case.
            if not (read_id and record_identity(decided_keys[i])) and i not in decided_periods:
                decided_periods[i] = decision_period(decisions, i)
            where = placed.get(i)
            if where is None:
                verdict = effective_decision(
                    item, decisions[i], item_key=item_key, decided_key=decided_keys[i],
                    item_period=periods.get((_doc_of(item), item.get("record_index"))),
                    decided_period=decided_periods.get(i, (None, None)), twin=twin)
            elif where.certain:  # the same record of the file, and no twin to mistake it for
                verdict = effective_decision(item, decisions[i], item_key="r1:place", decided_key="r1:place")
            else:
                verdict = EffectiveDecision(None, False, same_record=True)
            if verdict.applies:
                applying.append((i, verdict))
                history.append(decisions[i])
            elif verdict.same_record:
                history.append({**decisions[i], "superseded_by_reread": True})
        if applying:
            out.append(Resolution(applying[-1][1].decision, applying[-1][1].value_changed, False, history))
        else:
            out.append(Resolution(None, False, bool(considered), history))
    return out


def all_decisions(decisions: Any) -> dict[str, list[dict]]:
    """Every review decision per candidate id, in the order given (oldest first)."""

    out: dict[str, list[dict]] = {}
    for decision in decisions:
        out.setdefault(str(decision.get("candidate_id")), []).append(decision)
    return out


def applicable_decisions(items: list[dict[str, Any]], reviews: Iterable[dict[str, Any]],
                         read_documents: set[str] | None = None) -> list[dict[str, Any]]:
    """The stored decisions (oldest first) that apply to some item of the latest read: every decision
    on a record that still matches, not only the latest (the superseded copies are not the stored objects).
    ``read_documents``: the documents the items come from; a decision on another document is kept as it
    is (there is no read to judge it by). None judges every decision."""

    decisions = [d for d in reviews]
    kept = {id(h) for r in resolve_decisions(items, decisions) if r.decision is not None for h in r.history}
    return [d for d in decisions
            if id(d) in kept or (read_documents is not None and _doc_of(d) not in read_documents)]


def latest_items_per_document(results: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items of each document's latest extraction result (``results`` oldest first, any documents)."""

    latest: dict[str, dict[str, Any]] = {}
    for result in results:
        latest[str(result.get("document_id"))] = result
    return [item for result in latest.values() for item in result.get("items") or []]


def stale_decision_ids(items: list[dict[str, Any]], reviews: Iterable[dict[str, Any]],
                       read_documents: set[str] | None = None) -> set[str]:
    """Ids of the stored decisions that no longer apply to any item of the latest read."""

    decisions = [d for d in reviews]
    kept = {id(d) for d in applicable_decisions(items, decisions, read_documents)}
    return {str(d.get("review_decision_id")) for d in decisions if id(d) not in kept and d.get("review_decision_id")}


def _moment(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def reviews_for_latest_type(results: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The decisions that can apply to the document's latest read. A read as another document type
    (a re-read after a move onto a line of another type, or a type the reviewer set) is a new set of values:
    a decision made before it was stored does not apply to it, whatever record index or field name it shares.
    It stays in the record. ``results`` oldest first. A decision or read with no usable time is kept, and a read
    that had no type (nothing was identified) is not a type change."""

    cutoff = None
    for earlier, later in zip(results, results[1:]):
        before, after = earlier.get("canonical_type_id"), later.get("canonical_type_id")
        if before and after and before != after:
            cutoff = _moment(later.get("created_at")) or cutoff
    if cutoff is None:
        return reviews
    out = []
    for decision in reviews:
        made = _moment(decision.get("reviewed_at"))
        if made is not None and made.tzinfo is None and cutoff.tzinfo is not None:
            made = made.replace(tzinfo=cutoff.tzinfo)
        if made is not None and cutoff.tzinfo is None and made.tzinfo is not None:
            made = made.replace(tzinfo=None)
        if made is None or made >= cutoff:
            out.append(decision)
    return out


def reviews_for_latest_types(results: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``reviews_for_latest_type`` for the reads of several documents (an evidence's): each document's decisions are
    judged by that document's own reads. Decisions on a document with no read here are kept."""

    by_document: dict[str, list[dict[str, Any]]] = {}
    for result in results:
        by_document.setdefault(str(result.get("document_id")), []).append(result)
    kept = []
    for document_id, own in by_document.items():
        theirs = [d for d in reviews if str(d.get("document_id")) == document_id]
        kept.extend(reviews_for_latest_type(own, theirs))
    kept_ids = {id(d) for d in kept}
    return [d for d in reviews if id(d) in kept_ids or str(d.get("document_id")) not in by_document]


def mark_reread_items(items: list[dict[str, Any]], reviews: Iterable[dict[str, Any]],
                      canonical_type_id: str = "") -> list[dict[str, Any]]:
    """Copies of the extracted items for the review screen. An item whose earlier decision no longer
    applies gets ``review_reread_changed: true`` (the screen says "Review it again"); an item whose
    edit or reject carried over although the value changed gets VALUE_CHANGED in ``validation_flags``.
    One the document's record leaves out of the counts (``outside_record``) gets ``outside_record``, saying which.
    Every other item comes back unchanged."""

    out: list[dict[str, Any]] = []
    reviews = list(reviews)
    decided = resolve_decisions(items, reviews)
    # with the records reviewers added, as the counts and Accept all have them; those come after the read's items
    whole = items_with_added(items, reviews)
    outsides = outside_record(canonical_type_id, whole, resolve_decisions(whole, reviews))[:len(items)]
    for item, resolved, outside in zip(items, decided, outsides):
        if outside:
            item = {**item, "outside_record": outside}
        if resolved.reread_changed:
            out.append({**item, "review_reread_changed": True})
        elif resolved.value_changed:
            out.append({**item, "validation_flags": [*(item.get("validation_flags") or []), VALUE_CHANGED]})
        else:
            out.append(item)
    return out


def mark_review_targets(items: list[dict[str, Any]], reviews: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The stored decisions (every one, oldest first, none removed) for the review screen. A decision that
    applies to an item under another candidate id (its record moved in a re-read) carries
    ``applies_to_candidate_id``; one that applies to no item of the latest read (it matches nothing, or its
    record is the same but a re-read changed the accepted value) carries it as None.
    A decision that applies to its own candidate is returned as stored."""

    decisions = [d for d in reviews]
    target: dict[int, str] = {}
    for item, resolved in zip(items, resolve_decisions(items, decisions)):
        if resolved.decision is not None:  # every decision on the record, not only the latest one
            for held in resolved.history:
                target[id(held)] = str(item.get("candidate_id"))
    out: list[dict[str, Any]] = []
    for decision in decisions:
        goes_to = target.get(id(decision))
        out.append(decision if goes_to == str(decision.get("candidate_id"))
                   else {**decision, "applies_to_candidate_id": goes_to})
    return out


@lru_cache(maxsize=1)
def unit_fields() -> frozenset[str]:
    """The fields whose value is a number in a unit (the page's ``UNIT_FIELDS``; a test keeps the two equal)."""

    return frozenset({c.field_id for c in ExtractionTargetService().configs
                      if c.value_type == "quantity" and c.expected_units} | {"alternate_quantity"})


def reviewed_field(item: dict[str, Any], resolved: Resolution, with_history: bool = False) -> ReviewedField:
    """One extracted value with the review decision that applies to it."""

    review = resolved.decision
    status = str(review.get("decision")) if review else "unreviewed"
    value = None
    ai_reads: list[Any] = []
    ai_pending = False
    ai_value: Any = None
    extracted = item.get("normalized_value")
    unit = item.get("unit")
    # A value added by hand holds the unit it was first added with; on a field that has none, clearing it sticks.
    if ADDED_BY_REVIEWER in (item.get("validation_flags") or []) and str(item.get("field_name")) not in unit_fields():
        unit = None
    if review and status in REVIEWED:
        value = review.get("reviewed_value")
        unit = review.get("reviewed_unit") or unit
    elif AI_SUGGESTED in (item.get("validation_flags") or []):
        # Claude's suggestion is not evidence until a reviewer accepts or edits it: nothing
        # downstream (best(), unit_of(), the calculation) may read it before then.
        if status == "unreviewed" and str(item.get("field_name")) in AI_IDENTIFIER_FIELDS:
            ai_reads = [extracted]  # shown under Source identifiers only, labelled as Claude's reading
        ai_pending = status == "unreviewed" and not _blank(extracted)
        ai_value = extracted if ai_pending else None
        extracted, unit = None, None
    return ReviewedField(
        name=str(item.get("field_name")), extracted=extracted, unit=unit, read_unit=item.get("unit"),
        status=status, value=value, source_reference=item.get("source_reference"),
        candidate_id=None if item.get("candidate_id") is None else str(item.get("candidate_id")),
        reviewer=review.get("reviewer_id") if review else None,
        reviewed_at=review.get("reviewed_at") if review else None,
        decision_id=str(review["review_decision_id"]) if review and review.get("review_decision_id") else None,
        reviewed_location=review.get("reviewed_location") if review and isinstance(review.get("reviewed_location"), dict) else None,
        history=list(resolved.history) if with_history else [],
        reread_changed=resolved.reread_changed,
        flags=[VALUE_CHANGED] if resolved.value_changed else [], ai_reads=ai_reads,
        ai_pending=ai_pending, ai_value=ai_value,
        not_found_required="field_not_found" in (item.get("validation_flags") or []),
        unit_as_typed=bool(review and status in REVIEWED and not review.get("unit_by_name")),
        ai_check=_ai_check_state(item),
        ai_alternative=dict(item["ai_alternative"]) if isinstance(item.get("ai_alternative"), dict) else None)


def group_reviewed_records(document: dict[str, Any], canonical_type_id: str, items: list[dict[str, Any]],
                           reviews: Iterable[dict[str, Any]], with_history: bool = False) -> list[ReviewedRecord]:
    """One document's extracted items grouped into records (by ``record_index``), each field
    carrying the review decision that applies to it (and, with ``with_history``, every decision on it).
    ``reviews``: the document's stored decisions, oldest first. These are the records the read made and reviewers
    added; which of them count when the document has an accepted total is ``document_total.counted``'s answer."""

    document_id = str(document.get("document_id"))
    reviews = list(reviews)
    items = items_with_added(items, reviews)  # B-1 phase 2: the records reviewers made by hand
    candidates: dict[int | None, dict[str, list[ReviewedField]]] = {}
    decided = resolve_decisions(items, reviews)
    printed = printed_values.of_items(items)
    for item, resolved, outside in zip(items, decided, outside_record(canonical_type_id, items, decided)):
        value = reviewed_field(item, resolved, with_history)
        value.printed = printed.get(id(item))
        value.outside_record = outside is not None
        value.taken_out = outside == TAKEN_OUT and value.name in PLACEMENT_FIELDS
        candidates.setdefault(item.get("record_index"), {}).setdefault(str(item.get("field_name")), []).append(value)
    grouped = {record: {name: _one_field(same) for name, same in fields.items()}
               for record, fields in candidates.items()}
    records = [ReviewedRecord(document_id, document.get("file_name"), canonical_type_id, record_index, fields)
               for record_index, fields in grouped.items()]
    left = [(d, set(d[LEFT_OUT]) & set(DATE_FIELDS)) for d in without_retracted(reviews) if d.get(LEFT_OUT)]
    for record in records:
        record.date_returned = any(
            _index_of(d) == record.record_index
            and any((f := record.fields.get(n)) is not None and not f.outside_record and f.status == "unreviewed"
                    and to_date(f.extracted) is not None  # a date the read no longer gives has not come back
                    for n in names)
            for d, names in left)
        if record.has_alternate:
            _apply_basis(record)
    pairs: dict[tuple[str, str], tuple[Any, Any]] = {}  # each distinct place once (a 5,000-row log names a few)
    for record in records:
        name, address = record.for_placement("facility_name"), record.for_placement("service_address")
        if _norm_text(name) or _norm_text(address):
            pairs.setdefault((_norm_text(name), _norm_text(address)), (name, address))
        # A row whose line was taken out still says the document holds its site: that protects the other rows from a
        # choice made for the whole document. It places nothing.
        gone = [f.extracted if f is not None and f.taken_out else None
                for f in (record.fields.get(n) for n in NAME_FIELDS)]
        if any(_norm_text(v) for v in gone):
            pairs.setdefault((_norm_text(gone[0]), _norm_text(gone[1])), (gone[0], gone[1]))
    places = DocumentPlaces(tuple(pairs.values()), mobile=canonical_type_id == MOBILE)
    for record in records:
        record.document_places = places
    return records


def _ai_check_state(item: dict[str, Any]) -> str | None:
    """The agreement check's state written on an item (``ai_value_check``), None when it has none."""

    found = item.get("ai_check")
    state = found.get("state") if isinstance(found, dict) else None
    return str(state) if state else None


def _apply_basis(record: ReviewedRecord) -> None:
    """E7: the quantity that counts on a bill with two (``quantity_basis``): a person's choice (accepted or edited),
    else the reader's default (the unit the bill bills in)."""

    item = record.fields.get("quantity_basis")
    if item is None:
        return
    decided = item.status in REVIEWED
    basis = item.value if decided and item.value in ("primary", "alternate") else item.extracted
    record.basis_decided = decided and item.value in ("primary", "alternate")
    if basis == "alternate" and record.may_swap_to_alternate(explicit=record.basis_decided):
        record.swap_alternate()
    elif (not record.basis_decided and record.fields["activity_quantity"].status in ("rejected", "needs_more_evidence")
          and record.fields["alternate_quantity"].status in REVIEWED):
        record.swap_alternate()  # the first quantity was turned down and the second one is accepted: it counts


def _one_field(same: list[ReviewedField]) -> ReviewedField:
    """The field of several candidates that share it (Claude's ai_conflict gives a field two).
    The one with an accepted or edited decision counts, so a rejected sibling never hides an
    accepted value; two reviewed with different values leave the field unreviewed (``conflict``).
    With none reviewed, the last one stands, as before."""

    if len(same) == 1:
        return same[0]
    reviewed = [f for f in same if f.status in REVIEWED]
    if not reviewed:
        last = same[-1]
        if any(f.ai_reads for f in same):  # two Claude readings stay two readings
            last.ai_reads = [read for f in same for read in f.ai_reads]
        last.siblings = [f for f in same if f is not last]
        return last
    first = reviewed[0]
    if all(f.value == first.value and f.unit == first.unit for f in reviewed):
        chosen = reviewed[-1]
        chosen.siblings = [f for f in same if f is not chosen]
        return chosen
    return ReviewedField(name=first.name, extracted=None, unit=None, status="unreviewed", value=None,
                         source_reference=first.source_reference, candidate_id=first.candidate_id, conflict=True,
                         outside_record=first.outside_record, taken_out=first.taken_out)


def _own_set_aside(decision: Any) -> str | None:
    """``withdrawn`` or ``duplicate`` when this decision alone leaves its document out, else None."""

    if not isinstance(decision, dict):
        return None
    rels = decision.get("relationships")
    if decision.get("disposition") == "withdrawn":
        return "withdrawn"
    if any(isinstance(r, dict) and r.get("kind") == "duplicate" for r in (rels if isinstance(rels, list) else [])):
        return "duplicate"
    return None


# Marks ``add_exact_copies`` puts on derived relationships; tuples, so no stored JSON can carry them
_STANDS = ("stands",)  # a ``superseded_by`` that holds whatever becomes of the newer file it names
_VOID = ("void",)  # a claim that goes round a loop through a part of a split file, read as no claim


def _claims(decisions: Mapping[str, Any]) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """(old, new) as the reviewers' decisions claim it, and those ``add_exact_copies`` says hold whatever ``new`` is."""

    claimed: set[tuple[str, str]] = set()
    standing: set[tuple[str, str]] = set()
    for document_id, decision in decisions.items():
        rels = decision.get("relationships") if isinstance(decision, dict) else None
        for rel in rels if isinstance(rels, list) else []:
            if not isinstance(rel, dict) or not rel.get("otherDocumentId") or rel.get("void") == _VOID:
                continue
            other = str(rel["otherDocumentId"])
            if rel.get("kind") == "supersedes":
                claimed.add((other, str(document_id)))
            elif rel.get("kind") == "superseded_by":
                (standing if rel.get("stands") == _STANDS else claimed).add((str(document_id), other))
    return claimed, standing


def _reaches(pairs: Iterable[tuple[str, str]], start: str, goal: str) -> bool:
    successors: dict[str, set[str]] = {}
    for old, new in pairs:
        successors.setdefault(old, set()).add(new)
    seen: set[str] = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node == goal:
            return True
        if node not in seen:
            seen.add(node)
            stack.extend(successors.get(node, ()))
    return False


def _no_loops(pairs: set[tuple[str, str]]) -> list[tuple[str, str]]:
    """``pairs`` without a document naming itself and without the claims that go round a loop, sorted."""

    successors: dict[str, set[str]] = {}
    for old, new in pairs:
        successors.setdefault(old, set()).add(new)

    def comes_back(old: str, new: str) -> bool:
        seen: set[str] = set()
        stack = [new]
        while stack:
            node = stack.pop()
            if node == old:
                return True
            if node not in seen:
                seen.add(node)
                stack.extend(successors.get(node, ()))
        return False

    return [(old, new) for old, new in sorted(pairs) if not comes_back(old, new)]


def supersede_edges(decisions: dict[str, dict[str, Any]]) -> dict[str, str]:
    """old document id -> the document that replaces it, from the reviewers' decisions.

    A replacement is written from either side: the newer document's decision has ``supersedes`` the old one (what
    save/replace from a request writes), or the old document's decision has ``superseded_by`` the newer one (a
    reviewer marking it by hand). Both mean the same. A replacement that is itself withdrawn or marked a duplicate
    replaces nothing (the old document counts again), unless ``add_exact_copies`` says it stands, because an identical
    file takes its place. A document naming itself, and a claim that would make two documents replace each other
    (directly or round a longer loop), are ignored, so a bad save can never put every document of a loop out of the
    totals. With two candidates the first newer id, in sorted order, is kept (one that stands first)."""

    claimed, standing = _claims(decisions)
    found: dict[str, str] = {}
    for old, new in sorted(standing):
        found.setdefault(old, new)
    for old, new in _no_loops({(old, new) for old, new in claimed if _own_set_aside(decisions.get(new)) is None}):
        found.setdefault(old, new)
    return found


def superseded_ids(decisions: dict[str, dict[str, Any]]) -> set[str]:
    """Documents another document's decision says it supersedes, or whose own decision says it is superseded."""

    return set(supersede_edges(decisions))


def set_aside_reason(decisions: dict[str, dict[str, Any]], document_id: str, superseded: set[str]) -> str | None:
    """Why the reviewer's decisions leave a document out (withdrawn, duplicate, superseded), else None."""

    decision = decisions.get(document_id) or {}
    rels = decision.get("relationships")
    relationships = [r for r in (rels if isinstance(rels, list) else []) if isinstance(r, dict)]
    if decision.get("disposition") == "withdrawn":
        return "withdrawn"
    if any(r.get("kind") == "duplicate" for r in relationships):
        return "duplicate"
    if document_id in superseded:
        return "superseded"
    return None


def decides_set_aside(decisions: dict[str, dict[str, Any]]) -> bool:
    """Whether any decision withdraws, duplicates or replaces a document (the only ones a part inherits)."""

    for decision in decisions.values():
        if not isinstance(decision, dict):
            continue
        rels = decision.get("relationships")
        if decision.get("disposition") == "withdrawn" or any(
                isinstance(r, dict) and r.get("kind") in ("duplicate", "supersedes", "superseded_by")
                for r in (rels if isinstance(rels, list) else [])):
            return True
    return False


RETIRED_PREFIX = "retired:"  # an exact-copy original that is really a retired table part
NOT_DUPLICATE = "not_duplicate"  # a reviewer's relationship on an exact copy's decision: count this file after all


def exact_copies(documents: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """copy document id -> the document it is a byte-identical copy of, from the documents' own records (B6)."""

    return {str(d["document_id"]): ("retired:" if d.get("split_retired") else "") + str(d["exact_duplicate_of"])
            for d in documents if d.get("document_id") and d.get("exact_duplicate_of")}


def _counting(members: list[str], live: Callable[[str], bool], restored: Callable[[str], bool],
              standing: Mapping[str, Any], parts: Mapping[str, list[tuple[str, int]]]) -> str | None:
    """The file of a group that counts: the first live one. It gives way only when no person has judged a figure of it:
    to one with an accepted or typed figure, and, when it is a failed upload, to one that was read. The documents split
    off a file hold its figures, so they are its own here; one a reviewer set aside by itself counts as judged, and its
    figures as none. The first one stays when figures of the group count without it: those of a restored file, which
    would then count twice, and those of a part of a part, which stays counted whatever becomes of its file
    (``inherit_for_parts`` goes one level down)."""

    alive = [m for m in members if live(m)]
    if not alive or alive[0] not in standing:
        return alive[0] if alive else None

    def holds(member: str, name: str) -> bool:
        return getattr(standing[member], name) or any(
            live(part) and getattr(standing[part], name) for part, _ in parts.get(member, ()))

    def judged(member: str) -> bool:
        return holds(member, "judged") or any(not live(part) for part, _ in parts.get(member, ()))

    first = alive[0]
    others = [m for m in alive if m in standing]
    if (judged(first) or any(restored(m) and holds(m, "values") for m in others)
            or any(depth > 1 and live(part) and standing[part].values
                   for m in members for part, depth in parts.get(m, ()))):
        return first
    found = next((m for m in others if holds(m, "values")), None)
    if found is None and standing[first].failed_upload and not parts.get(first):
        found = next((m for m in others if holds(m, "read") and not (standing[m].failed_upload and not parts.get(m))),
                     None)
    return found or first


def _replacements_of_copies(
    decisions: Mapping[str, Any], groups: Mapping[str, list[str]], parts: Mapping[str, list[tuple[str, int]]],
    parents: Mapping[str, str], retired: Mapping[str, str], restored: Callable[[str], bool],
) -> tuple[set[str], list[tuple[str, str, str]], dict[str, str], set[tuple[str, str]]]:
    """What the replacements mean where files are identical: a replacement is of and by the bytes, not the one file a
    person happened to name. Returns the documents a replacement holds against; (old, new, group of new) for each
    replacement by a file that has identical ones, or of one; group -> a member named as replaced, for each group whose
    other files are replaced with it; and the claims that go round a loop through a part."""

    file_of = {member: member for members in groups.values() for member in members}
    file_of.update({part: member for member in list(file_of) for part, _ in parts.get(member, ())})
    group_of = {member: group for group, members in groups.items() for member in members}

    def content(document_id: str) -> str:  # a part stands for its file
        file = file_of.get(document_id) or parents.get(document_id, document_id)
        return group_of.get(file, file)

    def gone(document_id: str) -> bool:
        return document_id in retired or _own_set_aside(decisions.get(document_id)) is not None

    def gone_with_its_file(document_id: str) -> bool:  # a part of a file with no identical one, which is set aside
        parent = parents.get(document_id)
        return parent is not None and document_id not in file_of and gone(parent)

    claimed, _ = _claims(decisions)
    made = {(old, new) for old, new in claimed if not gone(new) and not gone_with_its_file(new)}
    direct = set(_no_loops(made))
    # A loop ignored here stays ignored by every reader: setting copies aside below must not break it open again, or
    # the counting file could be replaced by what is left of it
    looped = {(old, new) for old, new in made - direct if content(old) in groups or content(new) in groups}
    # Two files that replace each other through a part are a loop like any other: ``supersede_edges`` cannot see it
    top = {new: file_of.get(new) or parents.get(new) or new for _, new in direct}
    straight = set(_no_loops({(old, top[new]) for old, new in direct if old != top[new]}))
    void = {(old, new) for old, new in direct
            if old != top[new] and (old, top[new]) not in straight and (old in group_of or top[new] in group_of)}
    direct -= void
    void |= looped
    holding = set(direct)
    of_copies: list[tuple[str, str, str]] = []
    for old, new in sorted(claimed - void):
        group = group_of.get(file_of.get(new, ""))
        if old == new or group is None:
            continue  # ``new`` has no identical file: its claim is read as it stands
        part = file_of[new] != new
        if (part and gone(new)) or (not gone(new) and (old, new) not in direct):
            continue  # a part taken out by itself, or a claim that goes round a loop
        if content(old) == group and (gone(new) or gone(file_of[new])):
            holding.discard((old, new))  # "use that identical file instead", and a person set that one aside
            continue
        # who of the identical files can stand for ``new``: not one a person set aside, not ``old``, and not one that
        # ``old`` itself replaced
        free = [m for m in groups[group] if m != old and not gone(m) and not _reaches(holding, m, old)]
        if not free and (part or gone(new)):
            holding.discard((old, new))  # its bytes are gone altogether: it holds against nothing
            continue
        if gone(new):
            holding.add((old, free[0]))
        of_copies.append((old, new, group))

    named = {old for old, _ in holding}
    # A file with identical ones that was read as replaced here stays replaced for every reader, whatever loop a claim
    # on a part closes once parts have inherited: the counting file was chosen on that.
    said = {(old, new) for old, new, _ in of_copies}
    of_copies.extend((old, new, group_of.get(file_of.get(new, ""), ""))
                     for old, new in sorted(direct & holding) if old in group_of and (old, new) not in said)
    across = [(old, new) for old, new in sorted(holding) if content(old) != content(new)]  # lots of bytes
    between = {(content(old), content(new)) for old, new in across}
    replaced_by_others = {old for old, _ in across}
    replaced: dict[str, str] = {}
    for old, new in across:
        group = group_of.get(old)  # a whole file: which part of another copy a part is, is not known
        if group is None or restored(old):
            continue
        came_back = any(  # a later file with these bytes replaces what replaced them: they count again, once
            content(newer) == group and _reaches(between, group, content(older))
            and newer not in replaced_by_others and not gone(newer)
            for older, newer in across)
        if not came_back:
            replaced.setdefault(group, old)
    return named, of_copies, replaced, void


def _old_bill_chosen(
    decisions: dict[str, dict[str, Any]], groups: Mapping[str, list[str]], parts: Mapping[str, list[tuple[str, int]]],
    parents: Mapping[str, str], retired: Mapping[str, str], restored: Callable[[str], bool],
) -> dict[str, dict[str, Any]]:
    """A person who marks a correction as a duplicate of the very bill it replaced chooses the old bill: the mark is of
    the bytes. Every file identical to the correction is set aside with it (a restored one still counts by itself), and
    the replacement is read as not made. Not where another bill has since replaced the correction, which would bring the
    old one back beside it; nor where no file of the old bill is left to count. Derived, so taking the mark back undoes
    all of it."""

    group_of = {member: group for group, members in groups.items() for member in members}
    top = {part: member for member in group_of for part, _ in parts.get(member, ())}

    def content(document_id: str) -> str:  # a part stands for its file
        file = top.get(document_id) or parents.get(document_id, document_id)
        return group_of.get(file, file)

    def left(bill: str) -> bool:  # a file of it that no person set aside
        return any(m not in retired and _own_set_aside(decisions.get(m)) is None for m in groups.get(bill, [bill]))

    claimed = _claims(decisions)[0]
    replaced = {(content(old), content(new)) for old, new in claimed if content(old) != content(new)}
    marked: dict[tuple[str, str], str] = {}  # (correction, old bill) -> the file of the correction the person marked
    for document_id, decision in sorted(decisions.items()):
        rels = decision.get("relationships") if isinstance(decision, dict) else None
        for rel in rels if isinstance(rels, list) else []:
            if isinstance(rel, dict) and rel.get("kind") == "duplicate" and not rel.get("exact") \
                    and rel.get("otherDocumentId"):
                pair = (content(document_id), content(str(rel["otherDocumentId"])))
                if document_id in group_of and (pair[1], pair[0]) in replaced:  # a whole file: a part speaks for itself
                    marked.setdefault(pair, document_id)
    targets: dict[str, list[str]] = {}  # correction -> the old bills it is marked as
    for bill, old in _no_loops(set(marked)):  # two bills each marked as the other say nothing
        targets.setdefault(bill, []).append(old)
    chosen = set(targets)

    def stands(bill: str, old: str) -> bool:  # ``old`` set aside by a mark of its own leads on to a still older bill
        return (old in chosen or left(old)) and not any(
            was == bill and now != old and now not in chosen and left(now) for was, now in replaced)

    # each mark by itself: a correction marked as two bills stands by either
    while dropped := {bill for bill in chosen if not any(stands(bill, old) for old in targets[bill])}:
        chosen -= dropped
    marks = [(bill, old) for bill in sorted(chosen) for old in targets[bill] if stands(bill, old)]
    if not marks:
        return decisions

    out = dict(decisions)
    cancelled = {(old, new) for old, new in claimed if (content(new), content(old)) in marks}
    for document_id, decision in decisions.items():
        rels = decision.get("relationships") if isinstance(decision, dict) else None
        if isinstance(rels, list) and any(_claims({document_id: {"relationships": [r]}})[0] & cancelled for r in rels):
            out[document_id] = {**decision, "relationships": [
                {**r, "void": _VOID} if _claims({document_id: {"relationships": [r]}})[0] & cancelled else r
                for r in rels]}
    for bill, old in marks:  # a file once set aside is passed over by the next mark
        for member in groups[bill]:
            own = dict(out.get(member) or {})
            if restored(member) or _own_set_aside(own) is not None:
                continue
            rels = own.get("relationships")
            own["relationships"] = [*(rels if isinstance(rels, list) else []),
                                    {"kind": "duplicate", "otherDocumentId": marked[(bill, old)], "exact": True}]
            out[member] = own
    return out


def add_exact_copies(decisions: dict[str, dict[str, Any]], copies: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """``decisions`` with every file but one of each group of byte-identical files set aside as a duplicate of the one
    that counts (B6). ``copies``: copy document id -> the first document stored with those bytes (``exact_copies``),
    in upload order. The document that counts is the first of the group (the original, then its copies in upload
    order) that a reviewer has not set aside (withdrawn, marked a duplicate, superseded), unless nobody has judged a
    figure of it or of a part of it and another has one (``_counting``): so a copy is never put aside
    for the sake of an original nobody counts, and if the original is withdrawn later, the first live copy counts
    instead. Exactly one live document of the group counts; when the whole group is set aside, nothing is added.
    Derived at read time, never stored: a reviewer's own decisions stay as they are. The relationship is marked
    ``exact`` so a page can say "Exact copy of <file>". A file a reviewer restored (``not_duplicate`` on its own
    decision) is left alone and counts.

    Identical files are replaced and replace together (``_replacements_of_copies``): what a file replaces stays replaced
    while any identical file of it is left that a person has not set aside, and a file identical to a replaced one does
    not count either. The one exception is a person's duplicate mark that chooses the old bill (``_old_bill_chosen``)."""

    if not copies:
        return decisions
    groups: dict[str, list[str]] = {}
    retired: dict[str, str] = {}
    for copy_id, original in copies.items():
        if original.startswith(RETIRED_PREFIX):  # a table part that was retired (MVP-440): never counts, never restorable
            retired[copy_id] = original[len(RETIRED_PREFIX):]
            continue
        groups.setdefault(original, [original]).append(copy_id)

    def restored(document_id: str) -> bool:
        rels = (decisions.get(document_id) or {}).get("relationships")
        return any(isinstance(r, dict) and r.get("kind") == NOT_DUPLICATE for r in (rels if isinstance(rels, list) else []))

    parts: Mapping[str, list[tuple[str, int]]] = getattr(copies, "parts", {})
    decisions = _old_bill_chosen(
        decisions, groups, parts, getattr(copies, "parents", {}), retired, restored)
    superseded, of_copies, replaced, void = _replacements_of_copies(
        decisions, groups, parts, getattr(copies, "parents", {}), retired, restored)
    out = dict(decisions)
    for document_id, decision in decisions.items() if void else ():
        rels = decision.get("relationships") if isinstance(decision, dict) else None
        if isinstance(rels, list) and any(_claims({document_id: {"relationships": [r]}})[0] & void for r in rels):
            out[document_id] = {**decision, "relationships": [
                {**r, "void": _VOID} if _claims({document_id: {"relationships": [r]}})[0] & void else r for r in rels]}

    def add(document_id: str, relationship: dict[str, Any]) -> None:
        own = dict(out.get(document_id) or {})
        rels = own.get("relationships")
        own["relationships"] = [*(rels if isinstance(rels, list) else []), relationship]
        out[document_id] = own

    counts: dict[str, str] = {}
    for group, members in groups.items():
        named = replaced.get(group)

        def live(document_id: str) -> bool:
            if named is not None and document_id in members and not restored(document_id):
                return False
            return set_aside_reason(decisions, document_id, superseded) is None

        if named is not None:
            for member in members:
                if not restored(member) and set_aside_reason(decisions, member, superseded) is None:
                    add(member, {"kind": "duplicate", "otherDocumentId": named, "exact": True})
        counting = _counting(members, live, restored, getattr(copies, "standing", {}), parts)
        if counting is None:
            continue  # every file of the group is already set aside by a reviewer, or replaced
        counts[group] = counting
        for member in members:
            if member != counting and not restored(member) and live(member):
                add(member, {"kind": "duplicate", "otherDocumentId": counting, "exact": True})
    for old, new, group in of_copies:
        add(old, {"kind": "superseded_by", "otherDocumentId": counts.get(group, new), "stands": _STANDS})
    for part, parent in retired.items():
        own = dict(out.get(part) or {})
        listed = own.get("relationships")
        rels = [r for r in (listed if isinstance(listed, list) else [])
                if not (isinstance(r, dict) and r.get("kind") == NOT_DUPLICATE)]  # a restore of a retired part is ignored
        own["relationships"] = [*rels, {"kind": "duplicate", "otherDocumentId": parent, "exact": True}]
        out[part] = own
    return out


def resolved_contents(
    decisions: dict[str, dict[str, Any]], copies: Mapping[str, str], parents: Mapping[str, str],
) -> list[list[Any]]:
    """What identical files and replacements come to, by content, for a sign-off's basis: a plain upload can change it
    and saves nothing. A content is a group of identical files, or one file; a part of a split file goes with its file.
    ``decisions``: those in force (``add_exact_copies``, ``inherit_for_parts``).

    Listed, as [content, files of it that count, parts of those that are set aside, replaced]: only a content that has
    identical files or that a replacement names, and only where it does not simply count once. So a copy that changes
    nothing lists nothing new, and an engagement with neither lists nothing."""

    retired = {part for part, original in copies.items() if original.startswith(RETIRED_PREFIX)}
    group_of = {copy: original for copy, original in copies.items() if copy not in retired}
    group_of.update({original: original for original in list(group_of.values())})

    def file_of(document_id: str) -> str:
        seen = {document_id}
        while (parent := parents.get(document_id)) is not None and parent not in seen:
            seen.add(parent)
            document_id = parent
        return document_id

    def content(document_id: str) -> str:
        file = file_of(document_id)
        return group_of.get(file, file)

    claimed, standing = _claims(decisions)
    involved = {*group_of.values(), *(content(d) for pair in claimed | standing for d in pair)}
    if not involved:
        return []
    superseded = superseded_ids(decisions)

    def counts(document_id: str) -> bool:
        return set_aside_reason(decisions, document_id, superseded) is None

    files: dict[str, set[str]] = {key: set() for key in involved}
    for document_id in (*group_of, *involved):
        key = group_of.get(document_id, document_id)
        if key in files:
            files[key].add(document_id)
    parts: dict[str, list[str]] = {}
    for part in parents:
        if part not in retired:
            parts.setdefault(file_of(part), []).append(part)
    replaced = {content(d) for d in superseded}
    out: list[list[Any]] = []
    for key in sorted(involved):
        counting = [file for file in files[key] if counts(file)]
        parts_out = sum(1 for file in counting for part in parts.get(file, ()) if not counts(part))
        if len(counting) != 1 or parts_out:
            out.append([key, len(counting), parts_out, key in replaced])
    return out


def inherit_for_parts(decisions: dict[str, dict[str, Any]], parents: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """``decisions`` with each part of a split file set aside when its parent file is (DB-10): withdrawn, a duplicate, or
    superseded by another file. ``parents``: part document id -> the file it was split from. The decisions are derived,
    never stored, so a part comes back with its parent when the parent is reinstated. A part's own decisions stay as
    they are and add to what it inherits. A file superseded by a corrected file sets its parts aside while the corrected
    file's own parts count, so a corrected bundle never counts twice."""

    if not parents:
        return decisions
    replaced_by = supersede_edges(decisions)  # old -> new, a replacement that is itself set aside replaces nothing
    out = dict(decisions)
    for part, parent in parents.items():
        decision = decisions.get(parent) or {}
        rels = decision.get("relationships")
        inherited: list[dict[str, Any]] = [
            {"kind": "duplicate", "otherDocumentId": str(r.get("otherDocumentId") or parent)}
            for r in (rels if isinstance(rels, list) else []) if isinstance(r, dict) and r.get("kind") == "duplicate"]
        if parent in replaced_by:
            inherited.append({"kind": "superseded_by", "otherDocumentId": replaced_by[parent]})
        withdrawn = decision.get("disposition") == "withdrawn"
        if not inherited and not withdrawn:
            continue
        own = dict(decisions.get(part) or {})
        own_rels = own.get("relationships")
        own["relationships"] = [*(own_rels if isinstance(own_rels, list) else []), *inherited]
        if withdrawn:
            own["disposition"] = "withdrawn"
        out[part] = own
    # A file that is still replaced once its parts have inherited takes them with it, whatever becomes of the newer
    # file that is named (an identical one may stand for it). One level down, as above.
    stood = {old for old, _ in _claims(decisions)[1]}  # replaced where files are identical
    still = supersede_edges(out)
    for part, parent in parents.items():
        if parent in stood and parent in replaced_by and parent in still:
            own = dict(out.get(part) or {})
            own["relationships"] = [*(own.get("relationships") or []),
                                    {"kind": "superseded_by", "otherDocumentId": still[parent], "stands": _STANDS}]
            out[part] = own
    return out
