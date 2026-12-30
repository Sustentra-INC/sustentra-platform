"""EXT-002 - deterministic extraction for CT-S1-MOBFUEL (mobile fuel transactions).

Handles fleet fuel-card statements, pump receipts and fleet fuel invoices (gasoline,
diesel, biodiesel blends, ethanol blends, CNG/LNG, propane/autogas).

Grain follows the Scope 1 schema's ``fuel_transaction`` (S1-MOB-110 / S1-MOB-410): a
statement yields one record per fuel transaction line; non-fuel lines (car wash, DEF /
AdBlue, motor oil, merchandise) are skipped. Fields:

    core         fuel_type, activity_quantity, activity_unit, transaction_date
    conditional  merchant_or_supplier, fueling_location, vehicle_or_equipment_id
    optional     transaction_id, account_number (card numbers are masked), biofuel_blend_pct

The layout engine (visual rows, label/value lookup, tables, bounding boxes) is the
EXT-001 one; this module supplies the mobile vocabulary and record assembly.

Distance / odometer readings are not extracted here: the schema keeps them in
CT-S1-TRANSACT (S1-MOB-050/120).
"""

from __future__ import annotations

import math
import re
from contextvars import ContextVar
from dataclasses import replace
from datetime import date, timedelta
from collections.abc import Sequence
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services.stationary_combustion_extractor import (
    _ALL_LABELS as _BASE_LABELS,
)
from backend.app.services.stationary_combustion_extractor import (
    CONF_DOCUMENT_SCAN,
    CONF_LETTERHEAD,
    CONF_TABLE,
    ELECTRIC_UNITS,
    HALT_UNREADABLE,
    HALT_UNSUPPORTED,
    _DAY_FIRST,
    _LEGAL_SUFFIXES,
    _MONTHS,
    _TOTAL_ROW_WORDS,
    _blank_dates,
    Cell,
    ExtractionOutcome,
    Located,
    Row,
    StationaryCombustionExtractor,
    UsageRecord,
    _is_customer,
    _norm,
    parse_date,
    parse_dates,
    parse_number,
    record_number,
    slash_dates_are_day_first,
)

CANONICAL_TYPE_ID = "CT-S1-MOBFUEL"

RECORD_FIELDS = ("fuel_type", "activity_quantity", "activity_unit", "transaction_date", "merchant_or_supplier",
                 "fueling_location", "vehicle_or_equipment_id", "transaction_id", "biofuel_blend_pct", "card_number")
DOCUMENT_FIELDS = ("account_number",)


def biodiesel_blend_fuel(pct: int | float) -> str:
    """The fuel code of a diesel blend below B100, as the document names it ("b20", "b5"): not one of the
    auto-matched fuels, so a reviewer picks the fuel. A blend of exactly 100 is B100: the fuel "biodiesel", which the
    emission factors hold as "Biodiesel (100%)", as a line that names biodiesel or B100 itself already reads."""

    if float(pct) >= 100:
        return "biodiesel"
    return f"b{int(pct)}" if float(pct) == int(pct) else "biodiesel_blend"


# --- fuel vocabulary ------------------------------------------------------------------
# Non-fuel lines, even when they name a fuel ("Federal excise tax - diesel", "DEF"):
# a line matching these is never a fuel line.
_HARD_NON_FUEL = (
    r"diesel exhaust fluid|exhaust fluid|exh\.? ?fluid|\bdef\b|\bdef(?=\d)|ad ?blue|\burea\b|car ?wash|\bwash\b|"
    r"oil change|motor oil|engine oil|lubricant|washer fluid|windshield|"
    r"fuel filter|coolant|antifreeze|grease|"
    r"merchandise|snacks?|convenience|tank rental|cylinder deposit"
)
_MONEY = r"\bfees?\b|\btax(?:es)?\b|\bexcise\b|surcharge|\bdeposit\b|\bdiscount\b|\brebate\b"
HARD_NON_FUEL_PATTERNS = re.compile(_HARD_NON_FUEL, re.IGNORECASE)  # never a fuel line, whatever else the line has
MONEY_PATTERNS = re.compile(_MONEY, re.IGNORECASE)  # a fee, tax or discount line, unless the line is a fuel purchase
NON_FUEL_PATTERNS = re.compile(f"{_HARD_NON_FUEL}|{_MONEY}", re.IGNORECASE)
# How a fuel line describes its own tax or fee status ("Diesel - tax exempt", "Off-road Diesel Tax Free", "Unleaded
# (incl. excise)", "Diesel w/ discount"): the fuel is still the fuel, so these phrases are left out before the words
# above are looked for. "Federal excise tax - diesel" and "Fuel surcharge" have none of them and stay non-fuel.
_TAX_STATUS = re.compile(
    r"\b(?:tax(?:es)?|excise|duty|fees?)[\s-]*(?:exempt|free|paid|included|incl\.?|inclusive)\b|"
    r"\bnon[\s-]?taxable\b|"
    r"(?<![a-z0-9])(?:incl(?:uding|uded|udes)?\.?|with|w/|plus|less|excl(?:uding|uded)?\.?|without|w/o|no|before|after)\s*"
    r"(?:the\s+)?(?:federal\s+|state\s+|road\s+)?(?:excise\s+)?(?:tax(?:es)?|excise|fees?|surcharges?|discounts?|rebates?)\b",
    re.IGNORECASE,
)


def is_non_fuel(text: Any) -> bool:
    """The text names a non-fuel item (DEF, a car wash, oil, merchandise, a tax or a fee line), a fuel's own tax-status
    wording left aside. Every reader of the lines uses this, never ``NON_FUEL_PATTERNS`` directly."""

    return NON_FUEL_PATTERNS.search(_TAX_STATUS.sub(" ", str(text))) is not None


# (pattern, fuel_type) - most specific first; patterns are matched on normalized lower text.
MOBILE_FUELS: tuple[tuple[str, str], ...] = (
    (r"renewable diesel|\bhvo\b|\br99\b|\br100\b", "renewable_diesel"),
    (r"\bb100\b|biodiesel", "biodiesel"),
    (r"^b\d{1,2}$", "diesel"),  # a bare "B20" product code; "B20 diesel" is handled above
    (r"ultra low sulfur diesel|\bulsd\b|dyed diesel|\bdiesel\b|\bdsl\b|\bdiesel #?2\b", "diesel"),
    (r"flex ?fuel", "e85"),
    (r"compressed natural gas|\bcng\b", "cng"),
    (r"liquefied natural gas|\blng\b", "lng"),
    (r"\bpropane\b|\blpg\b|autogas|liquefied petroleum gas", "propane"),
    (r"\bjet[ -]?a\b|jet fuel|\bavtur\b", "jet_fuel"),
    (r"\bavgas\b|aviation gasoline|100ll", "aviation_gasoline"),
    (r"unleaded|\bunld?\b|gasoline|\bpetrol\b|midgrade|mid-grade|"
     r"regular unleaded|premium unleaded|super unleaded|\breg unl\b", "gasoline"),
    # Pump grade names alone ("Regular", "Plus 89", "Premium 93", "UNLD"): only when the
    # text is the grade itself (optionally with octane / ethanol code), not a sentence.
    (r"^(?:regular|reg|premium|prem|super|plus|mid ?grade)(?: (?:8[5-9]|9[0-4]))?\s*(?:w/|with|\+)\s*\w[\w ]*$|"
     r"^(?:regular|reg|premium|prem|super|plus|mid|mid ?grade|unld|unl)(?: (?:8[5-9]|9[0-4]))?(?: e\d{1,2})?$|"
     r"^(?:8[5-9]|9[0-4]) octane$|\b(?:regular|premium|super|plus|mid) (?:8[5-9]|9[0-4])\b", "gasoline"),
)
_GRADE_CONTEXT = r"gas|unleaded|unld|fuel|ethanol|flex|petrol|regular|premium|super|plus|\bmid\b"
_MOBILE_FUEL_RE: tuple[tuple[re.Pattern[str], str], ...] = tuple((re.compile(p), f) for p, f in MOBILE_FUELS)
_BLEND_RE = re.compile(r"\b([be])(\d{1,3})\b")

# Signals that a fuel document is about vehicles/equipment rather than a building.
MOBILE_CUES = re.compile(
    r"\bvehicle\b|\bfleet\b|fuel card|\bcard\b|\bdriver\b|odometer|\bpump\b|\bunit #|\bunit no\b|\bfuel island\b|\bbox truck\b|"
    r"license plate|\bplate\b|\bmerchant\b|\bstation\b|price/gal|\bppg\b|/gal\b|\bforklift\b|\bvin\b",
    re.IGNORECASE,
)

# Explicit context that decides stationary vs mobile when the classifier cannot.
# Decisive cues count on their own; supporting cues only in pairs (an address's
# "Unit #4" or a company called "Fleet Street Gas" must not flip a gas bill).
DECISIVE_MOBILE_CUES = re.compile(
    r"fuel ?card|fleet card|odometer|\bforklifts?\b|license plate|\bmpg\b|"
    r"\b(?:vehicle|fleet|truck|equipment)\s+fuel(?:l)?ing\b|\bfuel(?:l)?ing\s+(?:of\s+)?(?:vehicles|trucks|fleet)\b|"
    r"\bfuel island\b|\bbox truck\b", re.I)
SUPPORTING_MOBILE_CUES = re.compile(
    r"\bfleet\b(?!\s+(?:energy|services?|solutions|systems|fuels?|oil|petroleum|supply|propane|co\b|inc\b|llc\b|corp))|"
    r"\bvehicles?\b|\bpump\b|\btruck stop\b|"
    r"\bunit #(?=[ \t]*(?:$|[a-z]{1,4}-?\d))|\bunit no\.?(?=[ \t]*(?:$|[a-z]{1,4}-?\d))",
    re.I | re.M,
)
DECISIVE_STATIONARY_CUES = re.compile(
    r"\bboilers?\b|\bfurnaces?\b|\bgenerators?\b|heating oil|day tank|\btherms?\b|\bstandby\b|space heating", re.I
)
SUPPORTING_STATIONARY_CUES = re.compile(
    r"space heat|\bkiln|\bbuilding\b|service address|\bpremises\b|\bmeter (?:number|#|id|reading)", re.I
)


# --- mobile or stationary: where the fuel is used -----------------------------------------------------------------
# A wrong category is worse than a halt, so a document that shows both is held for a reviewer. The decision reads a
# signal only from where the fuel goes or what burns it: a ship-to / deliver-to line, a tank or equipment description,
# product-use text ("fuel for the plant"). It never reads one from a party: the customer or remit address, a merchant,
# vendor, supplier or loading point, or a company's name ("Northside Facility Services LLC", "Radiant Fuels"). Mobile
# cues are read the same way, and a sentence about payment ("fuel card accepted") or a negation ("not for vehicles") is
# not vehicle context.
_ISSUER_WORDS = frozenset({"card", "cards", "fuel", "network", "payments", "payment", "bank", "fleet", "energy", "services"})

# Where the fuel is delivered or used: the text after one of these, up to the next label or column gap.
_USE_LABEL = (
    r"\b(?:deliver(?:ed|y)?|ship(?:ped)?|dispensed|fill(?:ed)?)\s+(?:to|at|into)\b"
    r"|\b(?:service|delivery|use|installation)\s+(?:location|site|address|point)\b"
    r"|\b(?:location|site|facility(?:\s+name)?|tank|equipment|application|end\s+use|use|purpose|appliance)\s*"
    r"(?:#|no\.?|id)?\s*:"
    r"|\bfuel(?:ed)?\s+for\b|\bfor\s+use\b|\bused\s+(?:for|in|at|by)\b|\bto\s+(?:heat|keep|run|power|fire|supply)\b"
    r"|\b(?:memo|instructions?)\s*:"
)
# A free-text note on the statement ("Notes: ...", "Remarks: ...", "Comments: ..."): what the sender wrote beside the
# fuel lines, not a delivery or use line. Where the fuel lines carry per-transaction vehicle evidence it says nothing
# of where the fuel is used ("process questions to fleet desk", "block heaters on the trucks"); without it, it is read
# like any use line.
_NOTE_LABEL = r"\b(?:notes?|remarks?|comments?)\s*:"
# A party to the sale, or where the fuel was loaded: never where it is used.
_PARTY_LABEL = (
    r"\b(?:customer|account|cardholder|card\s+holder|company|merchant|vendor|station|supplier|carrier|hauler|issuer|"
    r"remit(?:tance)?)\s*(?:name|no\.?|number|#|id|address)?\s*[:#]"
    r"|\b(?:bill(?:ed)?|sold|remit|mail|pay|invoice)\s+to\b|\bterminal\b|\borigin\b|\bloaded\s+at\b|\bloading\b"
    r"|\brack\b|\bship(?:ped)?\s+from\b|\brefinery\b|\bbol\b"
)
_LABELS = re.compile(f"(?P<note>{_NOTE_LABEL})|(?P<use>{_USE_LABEL})|(?P<party>{_PARTY_LABEL})", re.I)
_CELL_GAP = re.compile(r"\t|\s{2,}|\|")

# Fuel-burning equipment (an engine or block heater is a vehicle's accessory, not a fuel burner): stationary wherever it is named, a customer's or account's line included ("Account: 4471
# Springfield Plant boiler house"); only a business's name ("Boiler Supply Co") or a street ("Furnace Rd") is not.
_EQUIPMENT = re.compile(
    r"\bboilers?\b|\bfurnaces?\b|\b(?:emergency\s+|standby\s+)?generators?\b|\bgen-?sets?\b|(?<!block[ -])(?<!engine[ -])\bheaters?\b|"
    r"\bspace\s+heat(?:ing|ers?)?\b|\bradiant\s+heat\w*|\bkilns?\b|\bfire\s+pump\b|\bdock\s+heat\w*|\bday\s+tanks?\b|"
    r"\bheating\s+oil\b|\btherms?\b|\basme\b",
    re.I,
)
# Use and site words. In a delivery, use or notes line every one counts ("Deliver to: Plant 4 oven burner", "Fuel for
# the plant to keep the process lines warm", "Notes: keeps the warehouse warm"). In any other line that is not an
# address, a company's name or a party's part they count too, but a bare "process" or "heat" there is a column or a
# fee ("processing fee", "heat content"), so only the plain equipment and use phrases do.
_USE_WORDS = re.compile(
    r"\bprocess(?:ing)?\b|\bovens?\b|\bburners?\b|\bdryers?\b|\bheat(?:ing)?\b|\bwarm\b",
    re.I,
)
_LINE_USE_WORDS = re.compile(
    r"\bovens?\b|\bburners?\b|\bdryers?\b|\bkeeps?\b[^.;\n]{0,40}\bwarm\b|"
    r"\bprocess\s+(?:lines?|heat(?:ing)?|dryers?|ovens?|burners?|steam|equipment|water)\b",
    re.I,
)
_SITE_WORDS = re.compile(
    r"\bplants?\b|(?<!fleet )\bfacilit(?:y|ies)\b(?!\s+(?:fuel\s+)?cards?\b)|\bbuildings?\b|\boffices?\b|\bpremises\b|\bwarehouses?\b|\bbasement\b|"
    r"\bboiler\s+(?:room|house)\b|\bfactory\b|\bschool\b|\bhospital\b",
    re.I,
)
# A storage tank the fuel is delivered into: a numbered tank, an aboveground storage tank (AST, in any case), a
# storage, basement, process or site tank.
_TANK = re.compile(
    r"\btanks?\s*(?:#|no\.?|number)?\s*:?\s*[a-z]{0,3}-?\d+\b|\bast(?:s|-?\d+)?\b|"
    r"\babove[- ]?ground\s+(?:fuel\s+|storage\s+)?tanks?\b|\bstorage\s+tanks?\b|"
    r"\b(?:basement|process|site|heating|oil|fuel\s+oil|propane)\s+tanks?\b",
    re.I,
)
# A tank named as the fleet's own ("bulk tank 1 (vehicle fueling)", "the on-site tank for yard equipment"), unless
# the text denies it ("not for vehicles").
# The words must follow the tank directly ("Tank 3 feeds the shop, vehicle fueling is from Tank 1" says nothing of
# tank 3).
_FLEET_TANK_TAIL = re.compile(
    r"^\s*[(,:-]?\s*(?:(?:not|no|never|non|except|excluding)\s+)?(?:(?:used\s+)?for\s+(?:the\s+)?|feeds?\s+(?:the\s+)?)?"
    r"(?:on-?road\s+|fleet\s+)?(?:vehicles?|fleet|trucks?|forklifts?|yard\s+equipment|mobile\s+equipment)\b", re.I)
_NEGATED = re.compile(r"\b(?:not|no|never|non|except|excluding|without)\b", re.I)
# Money on a statement is read in the currency it is printed in, never converted: "$", "US$", "C$", "CA$", "CAD", "€",
# "EUR", "£", "GBP", "MX$", "MXN" (and "USD") before or after a figure, or in a price/amount column's header. The code
# only decides which plausibility limit a price is held to (``_PRICE_CEILING``); no quantity or figure changes.
_CURRENCY_CODES = {"USD": "USD", "CAD": "CAD", "EUR": "EUR", "GBP": "GBP", "MXN": "MXN"}
_CURRENCY_MARK = (r"(?:(?:US|CA|CAD|CDN|C|MX|MEX|A|AU|NZ)\$|[$€£]|(?<![A-Za-z])(?:USD|CAD|EUR|GBP|MXN)(?![A-Za-z]))")
_CURRENCY_RE = re.compile(_CURRENCY_MARK, re.IGNORECASE)
_CURRENCY_OF_MARK = (
    (re.compile(r"mxn|mx\$|mex\$", re.IGNORECASE), "MXN"),
    (re.compile(r"cad|ca\$|cdn\$|c\$", re.IGNORECASE), "CAD"),
    (re.compile(r"eur|€", re.IGNORECASE), "EUR"),
    (re.compile(r"gbp|£", re.IGNORECASE), "GBP"),
)
# What a price per gallon (or litre) may be before it is no price: a total or an amount sits under the column.
_PRICE_CEILING = {"MXN": 500.0}
_DEFAULT_PRICE_CEILING = 25.0
# The most an amount may be per unit of volume (the ratio check of a short line); the same shape.
_RATIO_CEILING = {"MXN": 400.0}
_DEFAULT_RATIO_CEILING = 10.0


def currency_of(*texts: str | None) -> str:
    """The currency a price is printed in, from its cell and its column header: "USD" unless a mark says otherwise.
    Nothing is converted."""

    for text in texts:
        found = _CURRENCY_RE.search(text or "")
        if found is None:
            continue
        mark = found.group(0)
        for pattern, code in _CURRENCY_OF_MARK:
            if pattern.fullmatch(mark):
                return code
        return "USD"
    return "USD"


_NEGATION = re.compile(r"\b(?:not|no|never|non|except|excluding|without)\b[^.;\n]{0,30}$", re.I)
# The words after a match that make it part of a business name ("Radiant Heating Co", "Plant City Fuels").
_NAME_TAIL = re.compile(
    r"^\s*(?:&\s*\w+\s*)?(?:fuels?|petroleum|energy|propane|services?|supply|supplies|solutions|systems|co\b|company|"
    r"inc\b|llc\b|corp\b|group|distributors?|distributing|station|stop|mart|market|ltd\b|works|repair|rentals?|sales|"
    r"rd\b|road|st\b|street|ave\b|avenue|blvd|dr\b|drive|ln\b|lane|way\b|hwy|highway)", re.I)
_STREET = re.compile(
    r"\b\d+[a-z]?\s+(?:[a-z0-9.'-]+\s+){0,4}(?:rd|road|st|street|ave|avenue|blvd|boulevard|dr|drive|ln|lane|way|hwy|"
    r"highway|pkwy|parkway|ct|court|pl|place|cir|circle|ter|terrace|trl|trail|pike)\b\.?|\bp\.?\s*o\.?\s+box\b",
    re.I,
)
# A sentence about how the seller is paid, not about the vehicle the fuel went into.
_PAYMENT_BOILERPLATE = re.compile(r"\baccept(?:ed|s)?\b|\bon\s+file\b|\bwelcome\b|\bhonou?red\b|\bnot\s+required\b",
                                  re.I)

_HELD_PRODUCTS: ContextVar[set[str] | None] = ContextVar("mobile_held_products", default=None)
# an additive or a treatment named on a line: "Diesel Additive", "Diesel Anti-Gel", "Unleaded w/ Fuel Treatment"
_ADDITIVE = re.compile(r"additi\w*|anti-? ?gel|fuel treatment|\btreat(?:ed|ment)\b|injector cleaner|\bcleaner\b|techron",
                       re.IGNORECASE)
_HELD_LINES: ContextVar[dict[int, str] | None] = ContextVar("mobile_held_lines", default=None)
PERIOD_FROM_CYCLE = "period_from_statement_cycle"  # a line with no date of its own: dated by its statement's cycle
CYCLE_YEAR_END = "statement_cycle_crosses_year_end"  # that cycle runs over a year end: the line may belong to either year
UNDATED_LINE = "undated_line_not_read"  # a line with a quantity and no date was not read as a purchase: not informational

USE = "use"
NOTE = "note"
PARTY = "party"
OTHER = "other"


def _corpus_text(parser_output: dict) -> str:
    texts = [str(p.get("text") or "") for p in parser_output.get("pages") or [] if isinstance(p, dict)]
    if not any(texts):
        texts = [str(b.get("text") or "") for b in parser_output.get("text_blocks") or [] if isinstance(b, dict)]
    return "\n".join(texts)


def _segments(text: str) -> list[tuple[str, str]]:
    """(kind, text) for each part of the document: the text from a use label on is USE (NOTE for a notes, remarks or
    comments label), from a party label on PARTY, and any other cell OTHER. A part runs to the next label or column gap; a label with nothing after it hands its kind
    to the next cell ("Deliver to:" | "Plant 3")."""

    parts: list[tuple[str, str]] = []
    pending: str | None = None
    for line in text.splitlines():
        for cell in _CELL_GAP.split(line):
            if not cell.strip():
                continue
            kind = pending or OTHER
            pending = None
            position = 0
            for match in _LABELS.finditer(cell):
                if cell[position:match.start()].strip():
                    parts.append((kind, cell[position:match.start()]))
                kind = NOTE if match.group("note") else USE if match.group("use") else PARTY
                position = match.start()
            rest = cell[position:]
            parts.append((kind, rest))
            label = _LABELS.match(rest)
            if kind != OTHER and label is not None and not re.sub(r"[\W_]+", "", rest[label.end():]):
                pending = kind
    return parts


def _is_party_shaped(text: str) -> bool:
    """A company name (a legal suffix) or a street address: who, not where the fuel is used."""

    words = set(re.sub(r"[\W_]+", " ", text.casefold()).split())
    return bool(words & _LEGAL_SUFFIXES) or bool(_STREET.search(text))


def _words(pattern: re.Pattern[str], text: str) -> list[str]:
    return [" ".join(m.group(0).lower().split()) for m in pattern.finditer(text) if not _NAME_TAIL.match(text[m.end():])]


def _tank_key(words: str) -> str:
    return re.sub(r"[\W_]+", "", words.lower())


def _tanks(text: str) -> list[tuple[str, bool]]:
    """(words, the fleet's own tank) for each storage tank named in the text: a tank is the fleet's when the words
    right after it say so ("Yard Tank 1 (vehicle fueling)"), unless they deny it ("not for vehicles")."""

    found = []
    for match in _TANK.finditer(text):
        tail = text[match.end():]
        if _NAME_TAIL.match(tail):
            continue
        fleet = _FLEET_TANK_TAIL.match(tail)
        found.append((" ".join(match.group(0).lower().split()), fleet is not None and not _NEGATED.search(fleet.group(0))))
    return found


def stationary_evidence(parser_output: dict) -> list[tuple[str, str]]:
    """(kind, words) of every stationary signal, kind being "equipment" (fuel-burning equipment or use), "tank" (a
    storage tank the fuel goes into) or "site" (a plant, facility or building the fuel is used at). Equipment is read
    from every line; tanks, sites and use words never from a party's part, an address or a company's name. A tank the
    document itself names as the fleet's ("Yard Tank 1 (vehicle fueling)") is not one, wherever it is named."""

    segments = _segments(_corpus_text(parser_output))
    found: list[tuple[str, str]] = [("equipment", w) for _, text in segments for w in _words(_EQUIPMENT, text)]
    if any(kind == NOTE for kind, _ in segments) and has_mobile_structure(parser_output):
        # A note ("Remarks: process questions to fleet desk") beside fuel lines that each show a vehicle, a card or an
        # odometer gives no soft use word or site; fuel-burning equipment named in it still counts (above).
        segments = [(kind, text) for kind, text in segments if kind != NOTE]
    parts = [(kind, text) for kind, text in segments
             if not (kind == PARTY or (kind == OTHER and _is_party_shaped(text)))]
    fleet_tanks = {_tank_key(words) for _, text in parts for words, fleet in _tanks(text) if fleet}
    for kind, text in parts:
        found += [("tank", words) for words, fleet in _tanks(text) if not fleet and _tank_key(words) not in fleet_tanks]
        found += [("equipment", w) for w in _words(_USE_WORDS if kind in (USE, NOTE) else _LINE_USE_WORDS, text)]
        found += [("site", w) for w in _words(_SITE_WORDS, text)]
    return found


def has_mobile_structure(parser_output: dict) -> bool:
    """Per-transaction vehicle evidence: at least two fuel lines that each carry a card, or a vehicle under a vehicle
    column (not a bare "Unit" holding tank names), or a table with an odometer, driver or plate column. One bulk
    delivery into a tank or to a site is not mobile structure, whatever its footer says; nor are fills at several
    places (a heating-oil route delivers to schools and offices)."""

    return MobileCombustionExtractor().has_per_line_vehicle_evidence(parser_output)


def has_stationary_signal(parser_output: dict) -> bool:
    """True when the document says the fuel is used at a site. Fuel-burning equipment always counts. A storage tank or
    a site counts unless the fuel lines themselves carry per-transaction vehicle evidence (a fleet log printed at a
    plant, a card statement mailed to a building)."""

    evidence = stationary_evidence(parser_output)
    if any(kind == "equipment" for kind, _ in evidence):
        return True
    return bool(evidence) and not has_mobile_structure(parser_output)


def stationary_signal_words(parser_output: dict) -> list[str]:
    return sorted({words for _, words in stationary_evidence(parser_output)})


def has_decisive_mobile_cue(parser_output: dict) -> bool:
    """A cue that is vehicle context on its own (a fuel card, an odometer, a forklift, "vehicle fueling"), read where
    the fuel is used: not in a party's name or address, a payment sentence ("fuel card accepted") or a negation."""

    for kind, text in _segments(_corpus_text(parser_output)):
        if kind == PARTY or _is_party_shaped(text) or _PAYMENT_BOILERPLATE.search(text):
            continue
        if any(not _NEGATION.search(text[:m.start()]) for m in DECISIVE_MOBILE_CUES.finditer(text)):
            return True
    return False


def may_switch_to_mobile(parser_output: dict) -> bool:
    """A document typed otherwise may be read as mobile only with vehicle evidence (per-line structure or a decisive
    cue in context) and no stationary signal."""

    if has_stationary_signal(parser_output):
        return False
    return has_mobile_structure(parser_output) or has_decisive_mobile_cue(parser_output) or (
        MobileCombustionExtractor().has_retail_fills(parser_output))


def fuel_use_cues(parser_output: dict) -> tuple[list[str], list[str]]:
    """(mobile cues, stationary cues) that are strong enough to act on.

    A side counts only with a decisive cue or at least two distinct supporting cues;
    otherwise its list is empty.
    """

    texts: list[str] = [str(p.get("text") or "") for p in parser_output.get("pages") or [] if isinstance(p, dict)]
    if not any(texts):
        texts = [str(b.get("text") or "") for b in parser_output.get("text_blocks") or [] if isinstance(b, dict)]
    corpus = "\n".join(texts)

    def side(decisive: re.Pattern[str], supporting: re.Pattern[str]) -> list[str]:
        strong = {" ".join(m.group(0).lower().split()) for m in decisive.finditer(corpus)}
        weak = {" ".join(m.group(0).lower().split()) for m in supporting.finditer(corpus)}
        return sorted(strong | weak) if strong or len(weak) >= 2 else []

    return (side(DECISIVE_MOBILE_CUES, SUPPORTING_MOBILE_CUES),
            side(DECISIVE_STATIONARY_CUES, SUPPORTING_STATIONARY_CUES))


def names_combusted_fuel(parser_output: dict) -> bool:
    """True when any line names a stationary or mobile fuel."""

    from backend.app.services.stationary_combustion_extractor import detect_fuel

    texts = [str(p.get("text") or "") for p in parser_output.get("pages") or [] if isinstance(p, dict)]
    texts += [str(b.get("text") or "") for b in parser_output.get("text_blocks") or [] if isinstance(b, dict)]
    lines = [line for text in texts for line in text.splitlines()]
    return any(normalize_mobile_fuel(line) or detect_fuel(line) for line in lines)


# --- labels ---------------------------------------------------------------------------
MERCHANT_LABELS: tuple[tuple[str, ...], ...] = (
    ("merchant name", "merchant", "station name", "station", "sold by", "vendor", "supplier", "site name"),
)
LOCATION_LABELS: tuple[tuple[str, ...], ...] = (
    ("station address", "merchant address", "site address", "fueling location", "fuelling location", "location",
     "address", "city/state", "city"),
)
BLEND_LABELS: tuple[tuple[str, ...], ...] = (
    ("biofuel blend", "biodiesel blend", "ethanol blend", "fuel blend", "blend", "biodiesel %", "ethanol %"),
)
VEHICLE_LABELS: tuple[tuple[str, ...], ...] = (
    ("vehicle id", "vehicle #", "vehicle no", "vehicle number", "vehicle", "unit #", "unit no", "unit number",
     "asset id", "asset #", "asset", "equipment id", "equipment", "truck #", "truck no", "fleet #"),
)
TRANSACTION_ID_LABELS: tuple[tuple[str, ...], ...] = (
    ("transaction #", "transaction no", "transaction id", "transaction number", "trans #", "trans no", "trans id",
     "txn #", "txn no", "txn id", "receipt #", "receipt no", "receipt number", "invoice #", "invoice no",
     "invoice number", "ticket #", "ticket no", "ticket number", "sale #", "sale no", "sale number", "slip #",
     "slip no", "reference #", "reference no", "reference number", "ref #", "ref no", "auth code",
     "authorization code", "approval code"),
)
DATE_LABELS: tuple[tuple[str, ...], ...] = (
    ("transaction date", "purchase date", "sale date", "fueling date", "fill date", "date/time", "date"),
)
CARD_LABELS: tuple[tuple[str, ...], ...] = (
    ("card number", "card no", "card #", "fleet card", "fuel card", "account number", "account no", "account #",
     "customer number", "customer no", "account", "card"),
)
QUANTITY_LABELS: tuple[tuple[str, ...], ...] = (
    # labels that carry the unit first; a bare "Qty" can belong to a coffee
    ("total gallons", "total litres", "total liters", "gallons", "litres", "liters", "volume", "fuel quantity",
     "total propane weight", "gge", "dge"),
    ("quantity", "qty"),
)
FUEL_LABELS: tuple[tuple[str, ...], ...] = (("product", "fuel type", "fuel grade", "grade", "fuel", "description"),)

# Statement columns kept on each record.
EXTRA_COLUMNS: dict[str, tuple[str, ...]] = {
    "vehicle": ("unit #", "unit no", "unit number", "unit", "vehicle", "vehicle #", "vehicle id", "veh #", "asset",
                "asset #", "asset id", "equipment", "truck #", "truck"),
    "card": ("card", "card #", "card no", "card number", "card last 4"),
    # a periodic fuel log (no card) names the facility of each line in a column of its own
    "facility": ("facility", "facility name"),
    # location and transaction are matched before merchant: "site city" / "merchant city" / "site address" are
    # a place, not the merchant's name, and a header is claimed by the first group that names it
    "location": ("site city", "site location", "site address", "site state", "merchant city", "merchant location",
                 "merchant address", "station city", "station location", "station address", "city", "city/state",
                 "city, st", "location", "address", "state"),
    "transaction": ("transaction #", "trans #", "transaction id", "trans id", "transaction no", "transaction number",
                    "trans no", "trans ref", "txn #", "txn id", "txn no", "receipt #", "receipt no",
                    "invoice", "invoice #", "ticket #", "ticket no", "ref #", "ref no", "reference",
                    "reference no", "reference number", "auth code", "authorization code", "approval code",
                    "slip #", "slip no", "sale #", "sale no"),
    "merchant": ("merchant", "merchant name", "station", "station name", "vendor", "site", "site name"),
    "blend": ("blend", "blend %", "blend pct", "blend percent", "biodiesel %", "ethanol %", "bio %", "biofuel %",
              "biofuel blend", "biodiesel blend", "ethanol blend", "bio blend"),
}
DATE_HEADERS = ("date", "transaction date", "trans date", "purchase date", "date/time", "posted", "post date",
                "sale date", "fill date", "delivery date", "month")
PRODUCT_HEADERS = ("product", "description", "fuel", "fuel type", "grade", "fuel grade", "item")

# Card-number shapes only: 15-19 contiguous digits, or 4-4-4-4(-3) groups with one
# separator. Column-joined text ("03/02/2026  1012  4471 2209") is not a card.
_PAN_RE = re.compile(r"(?<![\d/.-])(?:\d{13,19}|\d{4}([ -])\d{4}\1\d{4}\1(\d{4})(?:\1\d{1,3})?)(?![\d/.-])")
# A card number already masked on the page ("****1234", "xxxx-1234", "ending in 1234")
_MASKED_CARD_RE = re.compile(r"(?:[*xX\u2022\u00b7]{2,}[\s-]*|\bending\s+(?:in\s+)?)\d{3,4}\b", re.IGNORECASE)
_RECEIPT_QTY_RE = re.compile(
    r"(?<![\d.,])(?P<qty>\d{1,4}(?:[.,]\d{1,3}))\s*(?P<unit>gallons?|gals?|g|litres?|liters?|ltrs?|l|gge|dge)\b"
    r"\s*(?:@|x\b|at\b)",
    re.IGNORECASE,
)


_NOT_A_FUEL_CODE = re.compile(r"\b(?:bay|pump|lane|gate|stall|dock|door|bus|route|rte|hwy|room|suite|ste|apt|bldg|building)\s*#?$")
_CODE_RE = re.compile(r"\b(?:bd|b|e)-(\d{1,3})\b|\bbd(\d{1,3})\b")
_PCT = r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*(?:%|percent|pct)"
_BIODIESEL_PCT_RE = (re.compile(_PCT + r"\s*(?:bio ?diesel|biodiesel|bio\b)"),
                     re.compile(r"bio ?diesel(?: blend)?\s*[:@(-]?\s*" + _PCT))
_ETHANOL_PCT_RE = (re.compile(_PCT + r"\s*(?:ethanol|etoh)(?![\s-]*free)"),
                    re.compile(r"ethanol(?: blend)?\s*[:@(-]?\s*" + _PCT))


def _spaced_codes(low: str) -> str:
    """"b-20", "bd20", "e-10" -> "b20", "e10" (a code printed with a hyphen or as BD20)."""

    def fix(match: re.Match[str]) -> str:
        letter = "e" if match.group(0).startswith("e") else "b"
        return f"{letter}{match.group(1) or match.group(2)}"

    return _CODE_RE.sub(fix, low)


def _num(text: str) -> int | float:
    value = float(text)
    return int(value) if value == int(value) else value


def parse_biofuel_blend(text: str, fuel: str | None = None) -> dict[str, Any] | None:
    """{"blend_pct": 20, "base": "diesel", "bio": "biodiesel"} for a stated blend ("B20", "BD20", "Diesel B5",
    "20% biodiesel", "E10", "Unleaded 10% ethanol", "E85"), or None. A percent outside 1-100 (ethanol 1-85) or a
    bare code that is not a fuel ("Bay B12") is not a blend. A fuel quantity is never read here."""

    low = _spaced_codes(_without_ruled_out(_norm(str(text))))
    if is_non_fuel(low):
        return None
    candidates: list[tuple[str, int | float]] = []
    for regex in _BIODIESEL_PCT_RE:
        if found := regex.search(low):
            candidates.append(("biodiesel", _num(found.group(1))))
    for regex in _ETHANOL_PCT_RE:
        if found := regex.search(low):
            candidates.append(("ethanol", _num(found.group(1))))
    if re.search(r"ethanol[- ]free|\bno ethanol|non[- ]ethanol", low):
        candidates = [c for c in candidates if c[0] != "ethanol"]
    codes = _stated_blend_codes(low)  # "Bay B12", "Pump B-12", a range "B6-B20", "approved up to B20" are no blend
    if len({pct for letter, pct in codes if letter == "b"}) > 1:
        return None  # two different blends on one line: no one of them is this line's
    for letter, code_pct in codes:
        if letter == "b" and (re.search(r"diesel|ulsd|\bdsl\b|\bbio", low) or re.fullmatch(r"b\d{1,3}", low)):
            candidates.append(("biodiesel", code_pct))
        elif letter == "e" and (re.search(_GRADE_CONTEXT, low) or re.fullmatch(r"e\d{1,3}", low)):
            candidates.append(("ethanol", code_pct))
    for bio, pct in candidates:
        if not 0 < pct <= (100 if bio == "biodiesel" else 85):
            continue
        if fuel is not None and (fuel in ("diesel", "biodiesel")) != (bio == "biodiesel"):
            continue
        base: str | None = "diesel" if bio == "biodiesel" else "gasoline"
        if bio == "biodiesel" and pct == 100:
            base = None
        return {"blend_pct": pct, "base": base, "bio": bio}
    return None


def normalize_mobile_fuel(text: str) -> tuple[str, int | float | None, str] | None:
    """The fuel as before, with the stated blend read by ``parse_biofuel_blend`` (the fuel type of a line is not
    changed by it: a calculation never sees a different fuel because of this)."""

    hit = _normalize_core(text)
    if hit is None:
        return None
    blend = parse_biofuel_blend(text, hit[0])
    if blend is None:  # only a bare "biodiesel" / "B100" keeps the blend the core read; a guarded code is no blend
        return hit if hit[1] == 100 else (hit[0], None, hit[2])
    return hit[0], blend["blend_pct"], hit[2]


_BLEND_NOT_STATED = re.compile(
    r"(?:\bup\s*to|\bmax(?:imum)?|\bapproved|\bcompatible|\bcapable|\brated|\bsuitable|\ballowed|\blimit(?:ed)?|"
    r"\bok(?:ay)?\s+for|\bwarranty|\bto|\bupto)\W*$")
_BLEND_NOT_STATED_AFTER = re.compile(r"^\s*(?:approved|compatible|capable|ok\b|rated|suitable|allowed)")


def _stated_blend_codes(low: str) -> list[tuple[str, int]]:
    """The "B5" / "E10" codes a product text states as its own blend, in order: not a bay or pump number, not a
    range ("B6-B20"), and not a blend the text only allows ("approved up to B20", "B20 compatible")."""

    found: list[tuple[str, int]] = []
    for match in _BLEND_RE.finditer(low):
        before, after = low[:match.start()], low[match.end():]
        if _NOT_A_FUEL_CODE.search(before) or re.match(r"-\s*[be]?\d", after) or re.search(r"[\d.]-$", before):
            continue
        if _BLEND_NOT_STATED.search(before[-24:]) or _BLEND_NOT_STATED_AFTER.match(after):
            continue
        found.append((match.group(1), int(match.group(2))))
    return found


_RULED_OUT_CLAUSE = re.compile(
    r"\b(?:diesel|gasoline|gas|unleaded|ethanol|biodiesel|propane|cng|lng)\b(?:\s+\w+){0,2}\s+"
    r"(?:excluded|removed|n/a|not\s+applicable|discontinued)\b|"
    r"\(?\b(?:not|never|excluding|except|without|other\s+than)\b[^()\n;,]{0,40}\)?"
    r"|\(?\bno\s+(?!\.?\s*#?\s*[1-6]\b)(?:\w+\s+)?(?:diesel|gasoline|gas|unleaded|ethanol|e\d{1,2}|biodiesel|propane|cng|lng|additives?|anti-? ?gel)\b[^()\n;,]{0,20}\)?")


def _without_ruled_out(low: str) -> str:
    """The text with a fuel it names only to rule it out removed ("Diesel (not E10 gasoline)", "no gasoline")."""

    return _RULED_OUT_CLAUSE.sub(" ", low)


def _normalize_core(text: str) -> tuple[str, int | None, str] | None:
    """(fuel_type, biofuel_blend_pct, matched text) for a product description, or None.

    B100 / "biodiesel" -> biodiesel (100); Bxx -> diesel with a xx% biodiesel blend;
    E10/E15 -> gasoline with ethanol blend; E51-E85 / flex fuel -> e85. Lines naming a
    non-fuel item (DEF/AdBlue, car wash, motor oil, taxes, fees...) are never fuel.
    """

    if is_non_fuel(text):
        return None
    low = re.sub(r"\b([be])-(\d{1,3})\b", r"\1\2", _without_ruled_out(_norm(str(text))))  # "B-5" is the B5 code ("BD5" stays no fuel line)
    codes = _stated_blend_codes(low)
    if len({digits for letter, digits in codes if letter == "b"}) > 1:
        return None  # "B5 / B20" on one line: two blends, no one of them is this line's: a person reads it
    # A stated biodiesel blend below B100 is diesel with a blend share, even when the
    # product says "biodiesel" ("B20 Biodiesel").
    for letter, pct in codes:
        if letter == "b" and 1 <= pct < 100 and ("diesel" in low or re.fullmatch(r"b\d{1,2}", low)):
            return "diesel", pct, f"b{pct}"
        # Ethanol blends: E51-E85 is "e85" (mostly ethanol); E1-E50 is gasoline with a blend share.
        if letter == "e" and (re.search(_GRADE_CONTEXT, low) or re.fullmatch(r"e\d{1,2}", low)):
            if 51 <= pct <= 85:
                return "e85", pct, f"e{pct}"
            if 1 <= pct <= 50:
                return "gasoline", pct, f"e{pct}"
    for pattern, fuel in _MOBILE_FUEL_RE:
        match = pattern.search(low)
        if match is None:
            continue
        blend: int | None = None
        for letter, pct in codes:
            if letter == "b" and fuel in ("diesel", "biodiesel") and 1 <= pct <= 100:
                blend = pct
            elif letter == "e" and fuel in ("gasoline", "e85") and 1 <= pct <= 100:
                blend = pct
        if fuel == "biodiesel" and blend is None:
            blend = 100
        return fuel, blend, match.group(0)
    return None


def mask_card_numbers(text: Any) -> Any:
    """Replace card-number shapes with ****last4."""

    if not isinstance(text, str):
        return text
    text = _PAN_RE.sub(lambda m: "****" + _last4(m), text)
    # a Luhn-valid 13-19 digit run is a card whatever sits next to it ("R-4111111111111111", "4111111111111111/1225")
    return _DIGIT_RUN.sub(lambda m: "****" + m.group(0)[-4:] if _luhn(m.group(0)) else m.group(0), text)


_DIGIT_RUN = re.compile(r"(?<!\d)\d{13,19}(?!\d)")


def _luhn(digits: str) -> bool:
    total = 0
    for position, char in enumerate(reversed(digits)):
        n = int(char)
        if position % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def has_card_number(text: str) -> bool:
    """True when the text holds a card-number shape or a Luhn-valid 13-19 digit run."""

    return bool(_PAN_RE.search(text)) or any(_luhn(m.group(0)) for m in _DIGIT_RUN.finditer(text))


def _last4(match: re.Match[str]) -> str:
    """The last four digits of a card number: the fourth group of a grouped number (a trailing group is not part of
    the card), otherwise the last four digits of the run."""

    return match.group(2) if match.group(2) else re.sub(r"\D", "", match.group(0))[-4:]


def masked_card(text: str) -> str | None:
    """A card as "****" and its last four digits, whatever its length ("4471", "****0417", a 13-, 14- or 16-digit
    number, a grouped one with a trailing group); None when the text holds no digits."""

    found = _PAN_RE.search(text)
    if found is not None:
        return "****" + _last4(found)
    digits = re.sub(r"\D", "", text)
    return "****" + digits[-4:] if digits else None


class MobileCombustionExtractor(StationaryCombustionExtractor):
    """Builds CT-S1-MOBFUEL candidates: one record per fuel transaction."""

    CANONICAL_TYPE_ID = CANONICAL_TYPE_ID
    RUN_LOG_WITHOUT_FUEL = False  # a run log with no fuel named is stationary fuel use only
    CHECKS_UNIT_FIT = False  # the fuel-and-unit fit rule is the combusted fuels' alone
    # A fleet card statement is read as the issuer's (19 Nov ruling): the party that bills the client is the issuer
    # on the letterhead, so it is the supplier and the account printed in the header is the account. The station of
    # each transaction (and its city) is where the fuel was dispensed, and each masked card is its own field; both
    # are kept per transaction and feed no number. False reads the station as the merchant and the card as the account.
    CARD_STATEMENT_AS_ISSUER = True
    SKIP_QUANTITYLESS_DATED_ROWS = True  # oil / parts lines on a fuel-card statement carry no quantity
    HEADLINE_QUANTITY = False  # only the natural gas reader reads a number in large type over a unit
    SUMS_METERS = False
    PERIOD_ROWS = False  # quarters and months listed one per row are read only for stationary fuel
    TWO_COLUMN_CSV = False  # a two-column CSV is read for stationary fuel only (a receipt read must not be preempted)
    INLINE_TOTAL_QUANTITY = False  # ... or "TOTAL 1,273.1 THERMS" inside a line of a statement
    FUEL_LABEL_GROUPS = FUEL_LABELS
    QUANTITY_LABEL_GROUPS = QUANTITY_LABELS
    ID_HEADERS = ()
    PRODUCT_HEADERS = PRODUCT_HEADERS
    DATE_HEADERS = DATE_HEADERS
    # On fleet statements a bare "Unit" column is the vehicle and "Units" the quantity.
    UNIT_HEADERS = ("uom", "unit of measure", "u/m")
    EXTRA_COLUMNS = EXTRA_COLUMNS
    QTY_EXCLUDE = StationaryCombustionExtractor.QTY_EXCLUDE + ("odometer", "miles", "mpg", "km", "ppg", "/gal",
                                                               "price/", "per gal", "per litre", "per liter", "cylinder size", "capacity",
                                                               "tank size")
    ALL_LABELS = _BASE_LABELS + tuple(
        label
        for group in (MERCHANT_LABELS + LOCATION_LABELS + VEHICLE_LABELS + TRANSACTION_ID_LABELS + DATE_LABELS
                      + CARD_LABELS + QUANTITY_LABELS + FUEL_LABELS)
        for label in group
    )

    def _date_order_texts(self, rows: Sequence[Row]) -> list[str]:
        """On a card statement the transaction dates decide the order, not the dates in the header prose (a due date
        can be printed month-first on a statement whose lines are day-first)."""

        lines = [c.text for r in rows if len(r.cells) >= 4 for c in r.cells[:1]
                 if re.fullmatch(r"\d{1,2}/\d{1,2}(?:/\d{2,4})?", c.text.strip())]
        return lines or super()._date_order_texts(rows)

    _SHORT_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})(?![\d/.\-])")

    # a date with a month name and no year: "04-Mar", "4 Mar", "04MAR", "Mar 4", "Mar-04", "Mar. 4"
    _MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
    _NAMED_SHORT_DATE = re.compile(
        rf"^(?:(?P<d1>\d{{1,2}})[\s.\-/]*(?P<m1>{_MONTH_ALT})\.?|(?P<m2>{_MONTH_ALT})\.?[\s.\-/]*(?P<d2>\d{{1,2}}))"
        r"(?![\w/.\-]*\d)(?![a-z])", re.IGNORECASE)
    _YEAR_CELL = re.compile(r"^(?:19|20)\d{2}$")
    _MONTH_CELL = re.compile(rf"^(?:{_MONTH_ALT})\.?$", re.IGNORECASE)
    _DAY_CELL = re.compile(r"^\d{1,2},?$")
    _NUMERIC_SHORT_CELL = re.compile(r"^\d{1,2}[/-]\d{1,2}[/-]?$")

    def _rows(self, parser_output: dict) -> list[Row]:
        return self._with_statement_years(self._merge_split_dates(super()._rows(parser_output)))

    @staticmethod
    def _joined(first: Cell, second: Cell, text: str) -> Cell:
        """One cell for two neighbours: the text given, the box spanning both, the first one's place."""

        box = first.box
        if first.box and second.box:
            left = min(first.box["left"], second.box["left"])
            top = min(first.box["top"], second.box["top"])
            right = max(first.box["left"] + first.box["width"], second.box["left"] + second.box["width"])
            bottom = max(first.box["top"] + first.box["height"], second.box["top"] + second.box["height"])
            box = {**first.box, "left": left, "top": top, "width": right - left, "height": bottom - top}
        return replace(first, text=text, box=box, raw_text=None)

    def _joined_many(self, cells: Sequence[Cell], text: str) -> Cell:
        new = cells[0]
        for extra in cells[1:]:
            new = self._joined(new, extra, text)
        return replace(new, text=text, raw_text=None)

    def _split_date_at(self, cells: Sequence[Cell], position: int) -> tuple[str, int] | None:
        """(date text, number of cells) when the cells from ``position`` hold one date in two or three pieces and
        neither the first piece nor the next one is a date alone."""

        if position + 1 >= len(cells):
            return None
        text, following = cells[position].text.strip(), cells[position + 1].text.strip()
        if parse_date(text) is not None or parse_date(following) is not None:
            return None
        third = cells[position + 2].text.strip() if position + 2 < len(cells) else ""
        year = third if self._YEAR_CELL.match(third) else ""
        found: tuple[str, int] | None = None
        if self._MONTH_CELL.match(text) and self._DAY_CELL.match(following):
            found = (f"{text} {following.rstrip(',')} {year}".strip(), 3 if year else 2)
        elif self._DAY_CELL.match(text) and self._MONTH_CELL.match(following):
            found = (f"{text.rstrip(',')} {following} {year}".strip(), 3 if year else 2)
        elif self._NUMERIC_SHORT_CELL.match(text) and self._YEAR_CELL.match(following):
            found = (f"{text.rstrip('/-')}/{following}", 2)
        elif self._NAMED_SHORT_DATE.match(text) and self._YEAR_CELL.match(following):
            found = (f"{text} {following}", 2)
        if found is None:
            return None
        if parse_date(found[0]) is not None:
            return found
        # a date with no year: the statement's period gives it one. Only at the start of the line (a driver named May
        # beside a gallons cell of 12 is not a date)
        named = self._NAMED_SHORT_DATE.match(found[0])
        return found if position == 0 and named is not None and named.end() == len(found[0]) else None

    def _merge_split_dates(self, rows: list[Row]) -> list[Row]:
        """A date a line prints across cells ("04" | "Mar", "Mar" | "04" | "2025", "03/04" | "2025", or a Month | Day
        (| Year) header over numbers) is one date. Spreadsheet cells are never joined (each holds its own column); a
        group is joined only when the pieces together read as a date and neither does alone."""

        where = self._month_day_header(rows)
        for row in rows:
            if any(c.column for c in row.cells):
                continue
            merged: list[Cell] = []
            position = 0
            changed = False
            while position < len(row.cells):
                hit = self._split_date_at(row.cells, position)
                if hit is not None:
                    text, count = hit
                    merged.append(self._joined_many(row.cells[position:position + count], text))
                    position += count
                    changed = True
                else:
                    merged.append(row.cells[position])
                    position += 1
            if changed:
                row.cells = [replace(c, part=i) for i, c in enumerate(merged, start=1)] if all(
                    c.part for c in row.cells) else merged
        if where is not None:
            self._join_month_day_columns(rows, where)
        return rows

    @staticmethod
    def _month_day_header(rows: Sequence[Row]) -> tuple[int, int] | None:
        """(row index, cell position) of a header that names "Month | Day" as neighbouring columns."""

        for row in rows[:60]:
            if any(c.column for c in row.cells) or len(row.cells) < 4:
                continue
            texts = [c.text.strip().lower() for c in row.cells]
            for position in range(len(texts) - 1):
                if texts[position] == "month" and texts[position + 1] == "day":
                    return row.index, position
        return None

    def _join_month_day_columns(self, rows: list[Row], where: tuple[int, int]) -> None:
        header_index, position = where
        header = next((r for r in rows if r.index == header_index), None)
        if header is None:
            return
        width = len(header.cells)
        count = 3 if position + 2 < width and header.cells[position + 2].text.strip().lower() == "year" else 2
        header.cells = [*header.cells[:position], self._joined_many(header.cells[position:position + count], "Date"),
                        *header.cells[position + count:]]
        body = [r for r in rows if r.index > header_index and len(r.cells) == width and not any(c.column for c in r.cells)]
        for row in body:
            parts = [c.text.strip() for c in row.cells[position:position + count]]
            if not (parts[0].isdigit() and parts[1].isdigit()) or (count == 3 and not self._YEAR_CELL.match(parts[2])):
                continue
            text = "/".join(parts)
            row.cells = [*row.cells[:position], self._joined_many(row.cells[position:position + count], text),
                         *row.cells[position + count:]]
        for row in [header, *body]:
            if all(c.part for c in row.cells):
                row.cells = [replace(c, part=i) for i, c in enumerate(row.cells, start=1)]

    @staticmethod
    def _statement_span(rows: Sequence[Row]) -> tuple[date, date] | None:
        """The period a statement covers, from its header: the first line holding two full dates ("Billing period
        04/01/2025 - 06/30/2025", "Cycle 01/20/25 to 02/19/25"), else one year back from a lone statement date."""

        for row in rows[:40]:
            if any(MobileCombustionExtractor._SHORT_DATE.match(c.text)
                   or MobileCombustionExtractor._NAMED_SHORT_DATE.match(c.text.strip()) for c in row.cells):
                break  # the transactions start: the header is above
            found = parse_dates(row.text)
            if len(found) >= 2:
                first, last = sorted(date.fromisoformat(d) for d in found[:2])
                return first, last
        for row in rows[:40]:
            if re.search(r"statement date|closing date|date of statement|as of", row.text, re.IGNORECASE):
                found = parse_dates(row.text)
                if found:
                    end = date.fromisoformat(found[0])
                    return end - timedelta(days=366), end
        return None

    _DATE_HEADER = re.compile(r"^(?:(?:transaction|trans|posting|post|purchase|fuel|fill|service)\s+)?date\b", re.IGNORECASE)

    def _named_date_cells(self, rows: Sequence[Row]) -> list[Cell]:
        """The cells that may hold a date written with a month name and no year: the date column of the table above the
        line (else the line's first cell), never a location, note or driver cell that happens to read "Jun 3"."""

        found: list[Cell] = []
        date_column: int | None = None
        for row in rows:
            heads = [i for i, c in enumerate(row.cells) if self._DATE_HEADER.match(c.text.strip())]
            if heads and len(row.cells) >= 3 and not any(re.search(r"\d", c.text) for c in row.cells):
                date_column = heads[0]
                continue
            index = date_column if date_column is not None and date_column < len(row.cells) else 0
            if row.cells and self._NAMED_SHORT_DATE.match(row.cells[index].text.strip()):
                found.append(row.cells[index])
        return found

    def _with_statement_years(self, rows: list[Row]) -> list[Row]:
        """A transaction list that prints dates without a year ("01/24", "24-Jan", "Jan 24") gets the year the
        statement's own period gives it, so the line is a dated purchase like any other. Nothing changes without
        such a period."""

        short = [c for row in rows for c in row.cells if self._SHORT_DATE.match(c.text)]
        named = self._named_date_cells(rows)
        if not short and not named:
            return rows
        span = self._statement_span(rows)
        if span is None:
            return rows
        first, last = span
        day_first = any(int(m.group(1)) > 12 >= int(m.group(2)) for c in short if (m := self._SHORT_DATE.match(c.text))) \
            and not any(int(m.group(2)) > 12 >= int(m.group(1)) for c in short if (m := self._SHORT_DATE.match(c.text)))

        def in_span(month: int, day: int) -> date | None:
            options: list[date] = []
            for year in range(first.year - 1, last.year + 2):  # a line just over a year end of the cycle
                try:
                    options.append(date(year, month, day))
                except ValueError:
                    continue
            if not options:
                return None
            chosen = min(options, key=lambda d: 0 if first <= d <= last else min(abs((d - first).days), abs((d - last).days)))
            if not first - timedelta(days=45) <= chosen <= last + timedelta(days=45):
                return None  # a month the statement cannot hold: not a date of this statement
            return chosen

        for cell in short:
            match = self._SHORT_DATE.match(cell.text)
            if match is None:
                continue
            month, day = (int(match.group(2)), int(match.group(1))) if day_first else (int(match.group(1)), int(match.group(2)))
            chosen = in_span(month, day)
            if chosen is not None:
                cell.text = f"{month:02d}/{day:02d}/{chosen.year}" + cell.text[match.end():]
        for cell in named:
            match = self._NAMED_SHORT_DATE.match(cell.text.strip())
            if match is None:
                continue
            month = _MONTHS[(match.group("m1") or match.group("m2")).lower().rstrip(".")]
            chosen = in_span(month, int(match.group("d1") or match.group("d2")))
            if chosen is not None:
                # ISO: neither a day-first nor a month-first reading can turn it; the rest of the cell stays after it
                stripped = cell.text.strip()
                cell.text = chosen.isoformat() + stripped[match.end():]
        return rows

    # A card section's banner on a statement grouped by card: "CARD ****4470 ACME FOODS LLC UNIT V-204 DRIVER H. Lee"
    _CARD_BANNER = re.compile(
        r"^(?:card|cardholder)\s*(?:no\.?|number|#)?\s*(?P<card>[*xX\u2022#]*\s*\d[\d*xX\u2022 -]{2,})"
        r"(?:\s+(?P<holder>.+?))?\s*$", re.IGNORECASE)
    _BANNER_VEHICLE = re.compile(r"\b(?:unit|vehicle|veh|asset|truck)\s*(?:no\.?|#)?\s*[:#]?\s*([A-Za-z0-9][\w-]*\d[\w-]*)",
                                 re.IGNORECASE)
    _BANNER_HOLDER_END = re.compile(r"\s+(?:unit|vehicle|veh|asset|truck|driver|plate)\b", re.IGNORECASE)

    def _statement_customers(self, rows: Sequence[Row]) -> list[str]:
        """The company the statement is addressed to: a company name in the header block (not the issuer on the
        first line), before any transaction or card section."""

        names: list[str] = []
        for row in rows[1:14]:
            if self._CARD_BANNER.match(row.cells[0].text) or any(self._SHORT_DATE.match(c.text) for c in row.cells):
                break
            for cell in row.cells:
                text = cell.text.strip()
                words = set(re.sub(r"[\W_]+", " ", text.casefold()).split())
                if (words & _LEGAL_SUFFIXES and not words & _ISSUER_WORDS and len(text) < 80 and not re.search(r"\d{3,}|@|www\.|\$|:", text)
                        and self._looks_like_org_name(text)):
                    names.append(text)
        return names

    def _read_card_sections(
        self, rows: Sequence[Row], records: list[UsageRecord]
    ) -> tuple[list[UsageRecord], list[tuple[str, str]], list[tuple[str, str]]]:
        """Lines of a statement grouped by card take the vehicle their section banner names. The lines of a card whose
        holder is clearly another company are left out (with a note) only when the statement has a clear customer
        identity AND at least one of its cards positively matches it (so the identity is confirmed by the statement
        itself); a holder that merely differs is kept and flagged for a check. Returns (kept lines, left out
        (card, holder), to check (card, holder))."""

        if not records:
            return records, [], []
        banner_of: dict[int, Row | None] = {}
        current: Row | None = None
        for row in rows:
            if len(row.cells) == 1 and self._CARD_BANNER.match(row.cells[0].text.strip()):
                current = row
            banner_of[row.index] = current
        if current is None:
            return records, [], []
        customers = self._statement_customers(rows)
        holders: list[tuple[UsageRecord, Row | None, str, str, str]] = []  # record, banner, card, holder, verdict
        for record in records:
            line = record.quantity.row
            banner = banner_of.get(line.index) if line is not None else None
            match = self._CARD_BANNER.match(banner.cells[0].text.strip()) if banner is not None else None
            if match is None or banner is None:
                holders.append((record, None, "", "", "unknown"))
                continue
            holder = self._BANNER_HOLDER_END.split((match.group("holder") or "").strip())[0].strip()
            words = set(re.sub(r"[\W_]+", " ", holder.casefold()).split())
            verdict = "unknown"
            if customers and words & _LEGAL_SUFFIXES:
                verdict = "own" if _is_customer(holder, customers) else "other"
            holders.append((record, banner, masked_card(match.group("card")) or "", holder, verdict))
        confirmed = any(v == "own" for *_, v in holders)
        kept: list[UsageRecord] = []
        left_out: dict[str, str] = {}
        to_check: dict[str, str] = {}
        for record, banner, card, holder, verdict in holders:
            if verdict == "other":
                if confirmed:
                    left_out.setdefault(card, holder)
                    continue
                to_check.setdefault(card, holder)
            if banner is not None:
                vehicle = self._BANNER_VEHICLE.search(banner.cells[0].text)
                if vehicle is not None and "vehicle" not in record.extra:
                    record.extra["vehicle"] = Located(vehicle.group(1), [banner.cells[0]], banner, CONF_TABLE,
                                                      context=banner.cells[0].text)
            kept.append(record)
        return kept, sorted(left_out.items()), sorted(to_check.items())

    def _names_fuel_and_additive(self, text: str) -> bool:
        """A line that names a fuel AND an additive or treatment is neither a fuel purchase nor a non-fuel line to drop
        unseen: it is held for a person, with a note. (An additive a line rules out - "Diesel Clear (no additive)" -
        is not named.)"""

        if _ADDITIVE.search(_without_ruled_out(_norm(text))) is None or normalize_mobile_fuel(text) is None:
            return False
        held = _HELD_PRODUCTS.get()
        if held is not None:
            held.add(" ".join(text.split())[:60])
        return True

    def _fuel(self, text: str) -> tuple[str, str] | None:
        if self._names_fuel_and_additive(text):
            return None
        hit = normalize_mobile_fuel(text)
        return (hit[0], hit[2]) if hit else None

    def _quantity_header_score(self, text: str) -> int:
        if text.strip(" :#") in ("units", "unit qty", "qty units", "gallons/units"):
            return 3
        return super()._quantity_header_score(text)

    def _cell_fuels(self, text: str) -> set[str]:
        """Every fuel one cell names ("gasoline pickups, a diesel truck"), a fuel it only rules out left aside."""

        if is_non_fuel(text):
            return set()
        low = _without_ruled_out(_norm(text))
        found: set[str] = set()
        for pattern, fuel in _MOBILE_FUEL_RE:
            if (match := pattern.search(low)) is not None:
                found.add(fuel)
                low = low[:match.start()] + " " + low[match.end():]
        if (hit := normalize_mobile_fuel(text)) is not None:
            found.add(hit[0])
        return found

    def _scan_fuel(self, rows: Sequence[Row]) -> tuple[Located | None, bool]:
        """The fuel named in the text (the one a table's own header names, else the first), and whether the text
        disagrees with itself: a header that names two fuels ("Gasoline / Diesel (gal)"), or a header and another
        line of the document naming different fuels. A bare code like "B12" (a bus or a bay) is not a fuel."""

        in_header: dict[str, Located] = {}
        elsewhere: dict[str, Located] = {}
        first: Located | None = None
        for row in rows:
            header_row = len(row.cells) >= 3 and any(self._quantity_header_score(_norm(c.text)) > 0 for c in row.cells)
            for cell in row.cells:
                low = _norm(cell.text)
                if re.fullmatch(r"[be]\d{1,2}", low) or not (fuels := self._cell_fuels(cell.text)):
                    continue
                located = Located(cell.text, [cell], row, CONF_DOCUMENT_SCAN)
                first = first or located
                target = in_header if header_row and self._quantity_header_score(low) > 0 else elsewhere
                for fuel in fuels:
                    target.setdefault(fuel, located)
        conflict = len(in_header) > 1 or bool(in_header and set(elsewhere) - set(in_header))
        if in_header:
            return next(iter(in_header.values())), conflict
        return first, False

    def _document_fuel(self, rows: Sequence[Row]) -> Located | None:
        labeled = self._find_labeled(rows, self.FUEL_LABEL_GROUPS, accept=lambda v: self._fuel(v) is not None,
                                     accept_bare=lambda v: self._fuel(v) is not None)
        if labeled is not None:
            return labeled
        return self._scan_fuel(rows)[0]

    def _fuel_in_conflict(self, rows: Sequence[Row]) -> bool:
        """The document's fuel is not decided: no "Fuel:" line, and its table header and its text name different fuels."""

        labeled = self._find_labeled(rows, self.FUEL_LABEL_GROUPS, accept=lambda v: self._fuel(v) is not None,
                                     accept_bare=lambda v: self._fuel(v) is not None)
        return labeled is None and self._scan_fuel(rows)[1]

    def confirms(self, parser_output: dict) -> bool:
        """Content check: a mobile fuel, a quantity in a fuel unit, and a vehicle/fleet cue."""

        rows = self._rows(parser_output)
        if not any(MOBILE_CUES.search(cell.text) for row in rows for cell in row.cells):
            return False
        return super().confirms(parser_output)

    _PER_LINE_VEHICLE_HEADER = re.compile(r"\bodometer\b|\bodo\b|\bdriver\b|\bplate\b|\bmiles\b|\bmileage\b", re.I)
    # A column that names vehicles. "Unit", "Asset" or "Equipment" alone can hold tanks ("AST-1", "1", "2") and is
    # not vehicle evidence by itself.
    _VEHICLE_HEADER = re.compile(r"\b(?:vehicles?|veh|trucks?|tractors?|plates?|fleet|card|odometer|odo|driver)\b", re.I)
    _TANK_NAME = re.compile(r"\btanks?\b|\bast\b|^ast-?\d|\bday\s+tank", re.I)

    # --- a statement line that is short of a cell -------------------------------------------------------------------
    # A line of plain text with fewer cells than its header (a blank cell leaves no gap in text) is placed by what its
    # cells are, never by order alone: a date under a date column, a figure under a figure column, an id (it has a
    # digit) under a vehicle or card column, never a name. The left-to-right reading stands when every cell fits and its
    # quantity times price is its amount (or that cannot be checked): a line missing its last columns reads as staging
    # always did. Otherwise the one placement that fits is taken; with none, or several, the line is held (noted) and
    # no quantity is read from it.
    _DATE_COLUMN = re.compile(r"\b(?:date|posted|day)\b")
    _ID_COLUMN = re.compile(r"\b(?:vehicle|veh|unit|truck|asset|equipment|card|plate)\b")
    _PRICE_COLUMN = re.compile(r"\bprice\b|\bppu\b|\bppg\b|\brate\b|/\s*gal|per\s+gal")
    _AMOUNT_COLUMN = re.compile(r"\b(?:amount|amt|total|cost|net|gross)\b")
    _QUANTITY_COLUMN = re.compile(r"\b(?:qty|quantity|gal|gals|gallons?|litres?|liters?|ltrs?|volume)\b")
    _FIGURE_COLUMN = re.compile(r"\b(?:odometer|odo|miles|mileage|mpg|tax|taxes|discount|tip)\b")
    _FIGURE = re.compile(rf"^(?:{_CURRENCY_MARK}\s*)?-?\(?\d[\d,]*(?:\.\d+)?\)?\s*(?:gal\w*|l|litres?|liters?|{_CURRENCY_MARK})?$",
                         re.IGNORECASE)

    def _column_kind(self, header: str) -> str:
        low = _norm(header)
        if self._DATE_COLUMN.search(low):
            return "date"
        figure = bool(self._PRICE_COLUMN.search(low) or self._AMOUNT_COLUMN.search(low)
                      or self._QUANTITY_COLUMN.search(low) or self._FIGURE_COLUMN.search(low))
        if figure:
            return "figure"
        if self._ID_COLUMN.search(low):
            return "id"
        if low.strip(" :#") in PRODUCT_HEADERS:
            return "product"
        return "text"

    def _cell_fits(self, cell: Cell, kind: str) -> bool:
        text = cell.text.strip()
        if kind == "date":
            return parse_date(text) is not None
        if kind == "figure":
            return self._FIGURE.match(text) is not None and parse_date(text) is None
        if kind == "id":
            return bool(re.search(r"\d", text)) and len(text.split()) <= 2 and len(text) <= 24 and parse_date(text) is None
        if kind == "product":
            return self._FIGURE.match(text) is None
        return True

    def _quantity_adds_up(self, placed: dict[int, Cell], header_cells: Sequence[Cell]) -> bool | None:
        """Whether quantity times price is the amount on this placement; None when a column or a figure is missing."""

        def column(pattern: re.Pattern[str], exclude: re.Pattern[str] | None = None) -> float | None:
            for index, head in enumerate(header_cells):
                low = _norm(head.text)
                if pattern.search(low) and not (exclude and exclude.search(low)) and index in placed:
                    number = parse_number(placed[index].text)
                    return number[0] if number else None
            return None

        quantity = column(self._QUANTITY_COLUMN, self._PRICE_COLUMN)
        price = column(self._PRICE_COLUMN)
        amount = column(self._AMOUNT_COLUMN, re.compile(r"\btax"))
        if price is not None and price > self._price_ceiling(placed, header_cells):
            return False  # no fuel costs 25 a gallon (500 in pesos): a total or an amount sits under the price column
        if quantity is None or price is None or amount is None:
            return None
        return abs(quantity * price - amount) <= max(0.02, 0.01 * abs(amount))

    def _price_ceiling(self, placed: dict[int, Cell], header_cells: Sequence[Cell]) -> float:
        """The most a price may be on this line, in the currency it is printed in (no conversion)."""

        for index, head in enumerate(header_cells):
            if self._PRICE_COLUMN.search(_norm(head.text)) and index in placed:
                return _PRICE_CEILING.get(currency_of(placed[index].text, head.text), _DEFAULT_PRICE_CEILING)
        return _DEFAULT_PRICE_CEILING

    def _placements(self, cells: Sequence[Cell], kinds: Sequence[str], limit: int = 60) -> list[dict[int, Cell]]:
        """Up to ``limit`` ways to put the cells, in their order, under distinct columns they fit."""

        found: list[dict[int, Cell]] = []

        def place(position: int, slot: int, so_far: dict[int, Cell]) -> None:
            if len(found) >= limit:
                return
            if position == len(cells):
                found.append(dict(so_far))
                return
            for index in range(slot, len(kinds) - (len(cells) - position) + 1):
                if self._cell_fits(cells[position], kinds[index]):
                    so_far[index] = cells[position]
                    place(position + 1, index + 1, so_far)
                    del so_far[index]

        place(0, 0, {})
        return found

    def _price_missing_layout(self, assigned: dict[int, Cell], header_cells: Sequence[Cell], kinds: Sequence[str],
                              fitting: Sequence[dict[int, Cell]]) -> dict[int, Cell] | None:
        """The left-to-right layout of a line that fills the quantity column and lacks only a price-like column: the
        cells up to the price stay where they are and the rest move one column right, so the amount sits under the last
        money column. Only when that layout is one the line fits; a line that disagrees in any other way is not it."""

        quantity = next((i for i, h in enumerate(header_cells) if self._QUANTITY_COLUMN.search(_norm(h.text))
                         and not self._PRICE_COLUMN.search(_norm(h.text))), None)
        if quantity is None or quantity not in assigned or not self._cell_fits(assigned[quantity], kinds[quantity]):
            return None
        for price, head in enumerate(header_cells):
            if price <= quantity or not self._PRICE_COLUMN.search(_norm(head.text)) or self._AMOUNT_COLUMN.search(_norm(head.text)):
                continue
            if price not in assigned or len(assigned) != len(header_cells) - 1:
                continue
            placed = {i if i < price else i + 1: c for i, c in assigned.items()}
            if any(not self._cell_fits(c, kinds[i]) for i, c in placed.items()):
                continue
            last_money = max((i for i, h in enumerate(header_cells) if self._AMOUNT_COLUMN.search(_norm(h.text))), default=None)
            if last_money is None or last_money not in placed or max(placed) != last_money:
                continue
            volume, money = parse_number(placed[quantity].text), parse_number(placed[last_money].text)
            ceiling = _RATIO_CEILING.get(currency_of(placed[last_money].text, header_cells[last_money].text),
                                         _DEFAULT_RATIO_CEILING)
            if volume is None or money is None or volume[0] <= 0 or not 0.2 <= money[0] / volume[0] <= ceiling:
                continue  # an amount that is no plausible price for this volume: the quantity may be a price
            if self._quantity_adds_up(placed, header_cells) is False or not any(
                    all(p.get(i) is c for i, c in placed.items()) and len(p) == len(placed) for p in fitting):
                continue
            return placed
        return None

    def _assign_columns(self, row: Row, header_cells: Sequence[Cell]) -> dict[int, Cell]:  # type: ignore[override]
        assigned = StationaryCombustionExtractor._assign_columns(row, header_cells)
        if row.sheet_row is not None or not StationaryCombustionExtractor._shifted_row(row, header_cells):
            return assigned
        kinds = [self._column_kind(h.text) for h in header_cells]
        if (len(row.cells) > len(kinds)
                or all(self._cell_fits(c, kinds[i]) for i, c in assigned.items()) and self._quantity_adds_up(
                    assigned, header_cells) is not False):
            return assigned
        fitting = [p for p in self._placements(row.cells, kinds) if self._quantity_adds_up(p, header_cells) is not False]

        def weak(placed: dict[int, Cell]) -> int:  # a plain figure under an id column fits, but only just
            return sum(1 for i, c in placed.items() if kinds[i] == "id" and self._FIGURE.match(c.text.strip()))

        if fitting:
            best = min(weak(p) for p in fitting)
            fitting = [p for p in fitting if weak(p) == best]
        left_to_right = self._price_missing_layout(assigned, header_cells, kinds, fitting)
        if left_to_right is not None:
            return left_to_right
        if len(fitting) == 1:
            return fitting[0]
        if fitting:
            # several fit: only the columns every one of them agrees on are read; when they differ in figure columns
            # alone (a price, an amount, an odometer) and agree on the quantity, the quantity is still read
            shared = {i: c for i, c in fitting[0].items() if all(p.get(i) is c for p in fitting[1:])}
            differing = {i for p in fitting for i in p} - set(shared)
            quantity = next((i for i, h in enumerate(header_cells) if self._QUANTITY_COLUMN.search(_norm(h.text))
                             and not self._PRICE_COLUMN.search(_norm(h.text))), None)
            if quantity in shared and all(kinds[i] == "figure" for i in differing):
                return shared
        held = _HELD_LINES.get()
        if held is not None and parse_date(row.cells[0].text) is not None and any(
                self._FIGURE.match(c.text.strip()) for c in row.cells):
            held.setdefault(row.index, " ".join(row.text.split())[:90])
        return {}

    def _usage_records(self, rows: list[Row]) -> list[UsageRecord]:
        token = _DAY_FIRST.set(slash_dates_are_day_first(self._date_order_texts(rows)))
        try:
            records = self._quantity_records(rows)
            records, _, _ = self._read_card_sections(rows, records)
        finally:
            _DAY_FIRST.reset(token)
        return records

    @staticmethod
    def _header_above(rows: Sequence[Row], records: Sequence[UsageRecord]) -> Row | None:
        lines = [r.quantity.row for r in records if r.quantity.row is not None]
        if not lines:
            return None
        first = min(line.index for line in lines)
        return next((rows[i] for i in range(first - 1, max(-1, first - 4), -1) if len(rows[i].cells) >= 3), None)

    def has_per_line_vehicle_evidence(self, parser_output: dict) -> bool:
        """Two or more fuel lines that each carry a card, or a vehicle (not a tank's name) under a column that names
        vehicles, or that sit under an odometer, driver or plate column."""

        rows = self._rows(parser_output)
        records = self._usage_records(rows)
        if len(records) < 2:
            return self._vehicle_table_in_text(rows)
        if sum(1 for r in records if r.extra.get("card")) >= 2:
            return True
        header = self._header_above(rows, records)
        header_text = " ".join(c.text for c in header.cells) if header is not None else ""
        if self._PER_LINE_VEHICLE_HEADER.search(header_text):
            return True
        vehicles = [v for r in records if (v := r.extra.get("vehicle")) is not None and not self._TANK_NAME.search(v.raw)]
        if len(vehicles) >= 2 and (self._VEHICLE_HEADER.search(header_text) or any(
                self._VEHICLE_HEADER.search(v.context or "") for v in vehicles)):
            return True
        return self._vehicle_table_in_text(rows)

    def has_retail_fills(self, parser_output: dict) -> bool:
        """Dated fills at two or more named places (merchant or location columns)."""

        rows = self._rows(parser_output)
        records = self._usage_records(rows)
        sites = {_norm(located.raw) for r in records for key in ("merchant", "location")
                 if (located := r.extra.get(key)) is not None and r.start is not None}
        return len(sites) >= 2

    _VEHICLE_COLUMN = re.compile(r"\b(?:vehicle|veh|card|odometer|odo|driver|plate|truck)\b", re.I)
    _QUANTITY_COLUMN = re.compile(r"\b(?:gallons?|gal|litres?|liters?|qty|quantity|volume)\b", re.I)
    _DATED_LINE = re.compile(r"^\s*\d{1,4}[/.-]\d{1,2}(?:[/.-]\d{2,4})?\b")

    def _vehicle_table_in_text(self, rows: Sequence[Row]) -> bool:
        """The same structure when the table's columns ran together into one line of text: a header naming a date, a
        vehicle / card / odometer / driver column and a quantity, with two or more dated lines under it."""

        for position, row in enumerate(rows):
            text = row.text
            if not (re.search(r"\bdate\b", text, re.I) and self._QUANTITY_COLUMN.search(text)
                    and self._VEHICLE_COLUMN.search(text)):
                continue
            dated = 0
            for line in rows[position + 1:position + 60]:
                if not self._DATED_LINE.match(line.text):
                    break
                dated += 1
            if dated >= 2:
                return True
        return False

    # ---------------------------------------------------------------------------------
    def _extract(self, rows: list[Row], parser_output: dict, targets: Sequence[dict], evidence_id: str,
                 document_id: str) -> ExtractionOutcome:
        held: dict[int, str] = {}
        products: set[str] = set()
        token = _HELD_LINES.set(held)
        product_token = _HELD_PRODUCTS.set(products)
        try:
            outcome = self._extract_core(rows, parser_output, targets, evidence_id, document_id)
        finally:
            _HELD_LINES.reset(token)
            _HELD_PRODUCTS.reset(product_token)
        for name in sorted(products):
            outcome.notes.append(f"Check: a line for \"{name}\" names a fuel and an additive or treatment. It is held, not "
                                 "counted as fuel: a person decides whether any of it is fuel.")
        for text in held.values():
            outcome.notes.append(f"Check: the line \"{text}\" was not read: its cells do not fit the table's columns one "
                                 "way only (a cell is missing), so no quantity is taken from it. Read it by hand.")
        return outcome

    def _extract_core(self, rows: list[Row], parser_output: dict, targets: Sequence[dict], evidence_id: str,
                      document_id: str) -> ExtractionOutcome:
        if not any(cell.text.strip() for row in rows for cell in row.cells):
            return ExtractionOutcome(candidates=[], halt_reason={
                "code": HALT_UNREADABLE,
                "message": "No readable text was found in the document (for example a photographed receipt "
                "while OCR is off, or an empty file). Upload a text-based PDF or enable OCR.",
            })
        doc_fuel = self._document_fuel(rows)
        records, subtotal_notes = self._quantity_records_and_notes(rows)
        records, skipped_cards, checked_cards = self._read_card_sections(rows, records)
        # On a statement whose lines carry dates, a line with none is never counted as a purchase (it is a total or a
        # stray line, not a fuelling): it is held with a note, as before the cycle dating.
        held_undated: list[str] = []
        if any(r.start is not None or r.end is not None for r in records):
            for r in records:
                if r.start is None and r.end is None:
                    line = " ".join(mask_card_numbers(r.quantity.row.text if r.quantity.row else r.quantity.raw).split())
                    held_undated.append(f"Check: the line \"{line}\" has no date on a statement whose other lines are dated. "
                                        "It is not read as a purchase; check whether it belongs to a fuelling above it.")
            records = [r for r in records if r.start is not None or r.end is not None]
        unit_hint = self._document_unit(rows)
        units = {fuel_units.find_unit(r.unit_raw or (unit_hint.raw if unit_hint else "")) for r in records}
        if records and units <= ELECTRIC_UNITS:
            return ExtractionOutcome(candidates=[], halt_reason={
                "code": HALT_UNSUPPORTED,
                "message": "The quantities are electricity (kWh) - for example EV charging. Purchased "
                "electricity is Scope 2, not mobile combustion.",
            })
        if doc_fuel is None:
            return ExtractionOutcome(candidates=[], halt_reason={
                "code": HALT_UNSUPPORTED,
                "message": "No vehicle fuel (gasoline, diesel, biodiesel, ethanol blend, CNG, LNG, propane or "
                "jet fuel) is named in the document, so it is not mobile-combustion evidence.",
            })

        if (any(r.fuel is None and r.fuel_stated is None for r in records) or not records) and self._fuel_in_conflict(rows):
            return ExtractionOutcome(candidates=[], halt_reason={
                "code": HALT_UNSUPPORTED,
                "message": "The document names different fuels (a table header and its text disagree, or a header names "
                "two) and these lines name none of their own, so which fuel they are is not clear. It is held for a "
                "reviewer.",
            })

        self._resolve_empty_fuel(rows, records)
        if records and self._unread_table_of_another_fuel(rows, records):
            return ExtractionOutcome(candidates=[], halt_reason={
                "code": HALT_UNSUPPORTED,
                "message": "The document names different fuels (a table header and its text disagree, or a header names "
                "two) and these lines name none of their own, so which fuel they are is not clear. It is held for a "
                "reviewer.",
            })
        issuer = self._issuer(rows)
        # a single pump receipt's own address; never a statement's (a card or location column, or the word
        # "statement" / "account summary", means a statement: its letterhead is the issuer's)
        single_receipt = len(records) <= 1 and not any(
            "card" in r.extra or "location" in r.extra for r in records) and not any(
            re.search(r"\bstatement\b|account summary", cell.text, re.IGNORECASE)
            for row in rows for cell in row.cells)
        document = {
            "merchant_or_supplier": self._merchant(rows),
            "fueling_location": (self._find_labeled(rows, LOCATION_LABELS, accept=lambda v: len(v) > 2)
                                 or (self._receipt_location(rows) if single_receipt else None)),
            "blend": self._find_labeled(rows, BLEND_LABELS, accept=lambda v: self._blend_text(v) is not None),
            "vehicle_or_equipment_id": (
                self._find_labeled(rows, VEHICLE_LABELS, accept=lambda v: bool(re.search(r"\d", v)),
                                   accept_bare=self._looks_like_id)
                # receipts print "Unit: T-118" for the vehicle; a unit of measure has no digits
                or self._find_labeled(rows, (("unit",),), accept=self._looks_like_vehicle_id)
            ),
            "transaction_id": self._find_labeled(rows, TRANSACTION_ID_LABELS, accept=self._looks_like_id,
                                                 accept_bare=self._looks_like_id),
            "account_number": self._find_labeled(rows, CARD_LABELS, accept=self._looks_like_id,
                                                 accept_bare=self._looks_like_id),
            "statement_date": self._statement_date(rows),
            # A card statement: the issuer on the letterhead and the account printed on it
            "issuer": issuer,
            "statement_account": self._statement_account(rows),
        }
        doc_date = self._find_labeled(rows, DATE_LABELS, accept=lambda v: parse_date(v) is not None)
        if doc_date is None:
            doc_date = self._date_in_text_line(rows) or self._document_period(rows)[0]

        candidates: list[dict] = []
        undated_notes: list[str] = []
        record_list: list[UsageRecord | None] = list(records) if records else [None]
        multi = len(record_list) > 1
        # A line with no date of its own on a statement takes the statement's billing cycle, flagged.
        # Only a statement none of whose transaction lines has a date: on a dated statement an undated line is a total
        # or a stray line, and a cycle date would count it as one more purchase.
        cycle = (self._statement_cycle(rows) if (multi or any("card" in r.extra for r in records))
                 and not any(r.start is not None or r.end is not None for r in records) else None)
        cycle_records: list[int] = []
        for index, record in enumerate(record_list, start=1):
            from_cycle = cycle is not None and record is not None and record.start is None and record.end is None
            period = (cycle[0], cycle[1]) if from_cycle and cycle is not None else (doc_date, doc_date)
            values = self._record_values(record, period, doc_fuel, unit_hint, rows)
            fuel_loc = record.fuel if record and record.fuel else doc_fuel
            if record is not None and record.fuel_empty:
                fuel_loc = record.fuel_stated or Located("", [], None, 0.0)
            normalized_fuel = normalize_mobile_fuel(fuel_loc.raw)
            type_fuel = self._blend_named_fuel(normalized_fuel, fuel_loc, record, document)
            record_index = index if multi else None
            record_key = self._mobile_record_key(index, record, values) if multi else None
            record_candidates: list[dict] = []
            for target in targets:
                field_id = str(target.get("field_id") or "")
                if field_id in ("facility_name", "service_period_start", "service_period_end") and not (
                        self._has_facility(record) if field_id == "facility_name"
                        else from_cycle or self._has_period(record, values)):
                    continue  # optional: only where the table prints a facility column, or a month or period column
                if field_id == "card_number" and not (
                        self.CARD_STATEMENT_AS_ISSUER and record is not None and "card" in record.extra
                        and document.get("issuer") is not None):
                    continue  # optional and display-only: a placeholder only where there is a card to show
                record_candidates.append(self._mobile_candidate(
                    target, field_id, record, values, document, normalized_fuel, fuel_loc, document_id,
                    evidence_id, record_key, record_index, parser_output, type_fuel))
            if from_cycle and cycle is not None:
                # no date of its own: the line is dated by its statement's cycle, and a cycle over a year end may put
                # it in either year
                crossing = cycle[2].year != cycle[3].year
                for candidate in record_candidates:
                    if candidate["field_name"] in ("transaction_date", "activity_quantity", "service_period_start",
                                                   "service_period_end"):
                        extra = [PERIOD_FROM_CYCLE, *([CYCLE_YEAR_END] if crossing else [])]
                        candidate["validation_flags"] = [*candidate["validation_flags"],
                                                         *(f for f in extra if f not in candidate["validation_flags"])]
                cycle_records.append(index)
            if multi:
                label = self._mobile_record_display(index, record, values)
                for candidate in record_candidates:
                    candidate["display_label"] = f"{candidate['display_label']} ({label})"
                    candidate["source_reference"]["record_key"] = record_key
            undated = record.extra.get("undated_line") if record is not None else None
            if undated is not None:
                # a line with a quantity and no date under a total line was not read as a purchase: the record next to it
                # is flagged so a person looks, and the line is named in the notes
                for candidate in record_candidates:
                    if candidate["field_name"] == "activity_quantity" and UNDATED_LINE not in candidate["validation_flags"]:
                        candidate["validation_flags"] = [*candidate["validation_flags"], UNDATED_LINE]
                undated_notes.append(f"Check: an undated line with a quantity ({mask_card_numbers(undated.raw)}) follows a "
                                     f"total line next to record {index}. It is not read as a purchase; check whether it "
                                     "belongs to that fuelling.")
            candidates.extend(record_candidates)
        for candidate in candidates:  # never keep full card numbers anywhere
            candidate["raw_value"] = mask_card_numbers(candidate["raw_value"])
            candidate["normalized_value"] = mask_card_numbers(candidate["normalized_value"])
            candidate["display_label"] = mask_card_numbers(candidate.get("display_label"))
            ref = candidate["source_reference"]
            for key in ("text_snippet", "context"):
                if key in ref:
                    ref[key] = mask_card_numbers(ref.get(key))
        notes = [f"Left out the lines of card {card}: it is held by {holder}, not by this account's customer."
                 for card, holder in skipped_cards]
        notes += [f"Check: card {card} is held by {holder}, which differs from this account's customer. Its lines are kept."
                  for card, holder in checked_cards]
        if cycle_records and cycle is not None:
            crossing = cycle[2].year != cycle[3].year
            shown = ", ".join(str(i) for i in cycle_records[:12]) + (" and others" if len(cycle_records) > 12 else "")
            notes.append(
                f"Check: record(s) {shown} have no date of their own; their period is the statement cycle "
                f"{cycle[2].isoformat()} to {cycle[3].isoformat()}"
                + (", which runs over a year end, so each may belong to either year." if crossing else "."))
        notes += subtotal_notes + undated_notes + held_undated
        return ExtractionOutcome(candidates=candidates, records=len(record_list) if records else 0, notes=notes)

    # ---------------------------------------------------------------------------------
    def _fuels_named(self, text: str) -> set[str]:
        return set() if re.fullmatch(r"[be]\d{1,2}", _norm(text)) else self._cell_fuels(text)

    def _mobile_candidate(self, target: dict, field_id: str, record: UsageRecord | None, values: dict[str, Any],
                          document: dict[str, Located | None], normalized_fuel: tuple[str, int | float | None, str] | None,
                          fuel_loc: Located, document_id: str, evidence_id: str, record_key: str | None,
                          record_index: int | None, parser_output: dict,
                          type_fuel: tuple[str, int | float | None, str] | None = None) -> dict:
        args = (document_id, evidence_id, record_key, record_index)
        if field_id in ("activity_quantity", "activity_unit", "service_period_start", "service_period_end"):
            return self._record_candidate(target, values, *args, parser_output)
        if field_id == "transaction_date":
            hit = values.get("service_period_start")
            if hit is None:
                return self._missing(target, *args)
            located, iso = hit
            return self._candidate(target, located, located.raw, iso, None, *args, parser_output, [])
        if field_id == "fuel_type":
            chosen = type_fuel or normalized_fuel
            if chosen is None:
                return self._missing(target, *args)
            flags = []
            fuel_value = chosen[0]
            if fuel_value == "diesel" and chosen[1] is not None and chosen[1] <= 100:
                # A biodiesel blend (B2, B5, B20, B99) is not plain diesel, and the emission factors have no blend
                # category (only "Biodiesel (100%)"): the fuel is the exact blend as the document prints it, which
                # no emission factor matches, so the reviewer chooses; the blend share is kept.
                fuel_value = biodiesel_blend_fuel(chosen[1])
            allowed = (target.get("normalization") or {}).get("allowed_values") or []
            if allowed and fuel_value not in allowed:
                flags.append("value_not_in_allowed_values")
            if chosen[1] is not None and chosen[1] < 100:
                flags.append("biofuel_blend")
            return self._candidate(target, fuel_loc, fuel_loc.raw, fuel_value, None, *args, parser_output,
                                   flags)
        if field_id == "biofuel_blend_pct":
            return self._blend_candidate(target, record, type_fuel or normalized_fuel, fuel_loc, document, *args,
                                         parser_output)
        if field_id == "statement_date":  # the statement's own date (display only), never a transaction date
            return self._candidate_for_text(target, document.get("statement_date"), *args, parser_output, field_id)
        column = {"merchant_or_supplier": "merchant", "fueling_location": "location",
                  "vehicle_or_equipment_id": "vehicle", "transaction_id": "transaction",
                  "account_number": "card", "card_number": "card", "facility_name": "facility"}.get(field_id)
        if column is None:
            return self._missing(target, *args, ["unsupported_extraction_method"])
        located = record.extra.get(column) if record is not None else None
        card_statement = self.CARD_STATEMENT_AS_ISSUER and record is not None and "card" in record.extra
        statement = card_statement and document.get("issuer") is not None
        if statement and field_id == "merchant_or_supplier":
            located = document["issuer"]  # the card issuer, not the station of each transaction
        elif statement and field_id == "fueling_location":
            located = self._station(record.extra.get("merchant") if record is not None else None, located)
        elif card_statement and field_id == "account_number" and document.get("statement_account") is not None:
            # the account, not each transaction's card number; it needs no letterhead to be the account
            located = document["statement_account"]
        if located is None:
            located = document.get(field_id)
        if field_id == "transaction_id" and located is not None and (
                parse_date(located.raw) is not None or has_card_number(located.raw)):
            return self._missing(target, *args)  # a date or a card is not a transaction id
        masked: list[str] = []
        if located is not None and field_id == "card_number":
            card = masked_card(located.raw)  # always "****" and the card's own last four digits
            if card is None:
                return self._missing(target, *args)
            located = Located(card, located.cells, located.row, located.confidence, located.label_cell,
                              context=mask_card_numbers(located.context))
            masked.append("card_number_masked")
        elif located is not None and field_id == "account_number" and (
                _PAN_RE.search(located.raw) or _MASKED_CARD_RE.search(located.raw)):
            masked.append("card_number_masked")  # a card, not an account: the reviewer is told to check it
        candidate = self._candidate_for_text(target, located, *args, parser_output, field_id)
        candidate["validation_flags"].extend(masked)
        return candidate

    @staticmethod
    def _has_facility(record: UsageRecord | None) -> bool:
        """A facility column on a periodic fuel log: lines of a fuel by month or date, with no card and no vehicle of
        their own. Never on a card statement ("facility" can be a station or a unit there), and never on a fleet log by
        vehicle, where it is the truck's home base and the fuel is counted by vehicle, not by facility: a wrong
        facility is worse than none."""

        return (record is not None and "facility" in record.extra
                and "card" not in record.extra and "vehicle" not in record.extra)

    @staticmethod
    def _has_period(record: UsageRecord | None, values: dict[str, Any]) -> bool:
        """The line's own dates cover a month or a period (a month or period column, a date range in its row), not one
        day: its two dates differ. A period the document's header prints for every line is not the line's own. The
        transaction date is still read, as before: the mobile calculation counts a record by it."""

        if record is None or record.start is None or record.end is None:
            return False
        start, end = values.get("service_period_start"), values.get("service_period_end")
        # entirely inside one calendar month, so it can never disagree with how the transaction date counts
        return bool(start and end and start[1] != end[1] and start[1][:7] == end[1][:7])

    @staticmethod
    def _blend_text(text: str) -> dict[str, Any] | None:
        """A blend printed alone in a cell or after a label: "B20", "20%", "20", "20% biodiesel", "E10"."""

        stated = parse_biofuel_blend(text)
        if stated is not None:
            return stated
        bare = re.fullmatch(r"\s*(\d{1,3}(?:\.\d+)?)\s*(?:%|percent)?\s*", text)
        if bare is not None and 0 < float(bare.group(1)) <= 100:
            return {"blend_pct": _num(bare.group(1)), "base": None, "bio": None}
        return None

    def _statement_cycle(self, rows: Sequence[Row]) -> tuple[Located, Located, date, date] | None:
        """The billing cycle a statement prints ("Billing period 03/01/2025 - 03/31/2025", "Cycle 12/20/24 to
        01/19/25", "Statement period: Dec 20, 2024 - Jan 19, 2025"): (where its first date and its last date are
        printed, the first date, the last date). A statement date or a due date is not a cycle."""

        start, end = self._document_period(rows)
        pair: tuple[Located, Located, list[str]] | None = None
        if start is not None and (start is end or end is None):
            if len(found := parse_dates(start.raw)) >= 2:
                pair = (start, start, found)
        elif start is not None and end is not None:
            first, last = parse_dates(start.raw), parse_dates(end.raw)
            if first and last:
                pair = (start, end, [first[0], last[-1]])
        elif end is not None and len(found := parse_dates(end.raw)) >= 2:
            pair = (end, end, found)
        if pair is None:
            for row in rows[:40]:
                if not re.search(r"\bcycle\b|\bperiod\b", row.text, re.IGNORECASE) or re.search(
                        r"\bdue\b|\bpayment\b|\bprevious\b", row.text, re.IGNORECASE):
                    continue
                found = parse_dates(row.text)
                if len(found) >= 2:
                    cell = next((c for c in row.cells if len(parse_dates(c.text)) >= 2), row.cells[0])
                    located = Located(cell.text, [cell], row, CONF_DOCUMENT_SCAN, context=row.text)
                    pair = (located, located, found)
                    break
        if pair is None:
            return None
        try:
            first_date, last_date = date.fromisoformat(pair[2][0]), date.fromisoformat(pair[2][-1])
        except ValueError:
            return None
        if not first_date <= last_date or (last_date - first_date).days > 400:
            return None
        return pair[0], pair[1], first_date, last_date

    def _blend_named_fuel(self, normalized: tuple[str, int | float | None, str] | None, fuel_loc: Located,
                          record: UsageRecord | None, document: dict[str, Located | None],
                          ) -> tuple[str, int | float | None, str] | None:
        """A diesel line whose product names no blend, but whose own Blend column (or a blend the document states once)
        gives a share below 100, is that blend: B5 beside "Diesel" is the B5 fuel, never plain diesel."""

        if normalized is None or normalized[0] not in ("diesel", "biodiesel"):
            return normalized
        if parse_biofuel_blend(fuel_loc.raw, normalized[0]) is not None or (
                normalized[0] == "diesel" and normalized[1] is not None):
            return normalized  # the product states its own blend
        for source in ((record.extra.get("blend") if record is not None else None), document.get("blend")):
            found = self._blend_text(source.raw) if source is not None else None
            if found is not None and found["bio"] != "ethanol" and (
                    0 < found["blend_pct"] < 100 or (found["blend_pct"] == 100 and normalized[0] == "diesel")):
                return "diesel", found["blend_pct"], normalized[2]
        return normalized

    def _blend_candidate(self, target: dict, record: UsageRecord | None,
                         normalized_fuel: tuple[str, int | float | None, str] | None, fuel_loc: Located,
                         document: dict[str, Located | None], document_id: str, evidence_id: str,
                         record_key: str | None, record_index: int | None, parser_output: dict) -> dict:
        """The share of biodiesel or ethanol a line states: in its product ("B20 Biodiesel", "20% biodiesel",
        "Unleaded E10"), else in its own Blend column, else in a blend the document states once. The result is
        a percent; the fuel component ({blend_pct, base, bio}) is kept on the source reference. It changes no
        quantity and no fuel type."""

        args = (document_id, evidence_id, record_key, record_index)
        fuel = normalized_fuel[0] if normalized_fuel else None
        located: Located | None = None
        blend: dict[str, Any] | None = None
        if normalized_fuel is not None and normalized_fuel[1] is not None:
            blend = parse_biofuel_blend(fuel_loc.raw, fuel)
            located = fuel_loc
            if blend is None:  # a bare "biodiesel" (100%): the pre-existing reading
                blend = {"blend_pct": normalized_fuel[1], "base": None, "bio": "biodiesel"}
        if blend is None:
            for source in ((record.extra.get("blend") if record is not None else None), document.get("blend")):
                if source is None:
                    continue
                found = self._blend_text(source.raw)
                if found is None:
                    continue
                if found["bio"] is None:  # a bare number: the bio component of this line's own fuel
                    bio = {"diesel": "biodiesel", "biodiesel": "biodiesel", "gasoline": "ethanol",
                           "e85": "ethanol"}.get(fuel or "")
                    if bio is None:
                        continue
                    found = {**found, "bio": bio, "base": "diesel" if bio == "biodiesel" else "gasoline"}
                elif fuel is not None and (fuel in ("diesel", "biodiesel")) != (found["bio"] == "biodiesel"):
                    continue  # a diesel blend printed once is not the blend of a gasoline line
                blend, located = found, source
                break
        if blend is None or located is None:
            return self._missing(target, *args)
        if blend["base"] is None and blend["bio"] == "biodiesel" and blend["blend_pct"] < 100:
            blend = {**blend, "base": "diesel"}
        candidate = self._candidate(target, located, located.raw, blend["blend_pct"], "%", *args, parser_output, [])
        candidate["source_reference"]["biofuel"] = {"blend_pct": blend["blend_pct"], "base": blend["base"],
                                                    "bio": blend["bio"]}
        return candidate

    _STATES = (r"(?:A[LKZR]|C[AOT]|D[EC]|FL|GA|HI|I[ADLN]|K[SY]|LA|M[ADEINOST]|N[CDEHJMVY]|O[HKR]|P[AR]|RI|S[CD]|"
               r"T[NX]|UT|V[AT]|W[AIVY]|ON|QC|BC|AB|MB|NS|NB)")
    # a street name never holds a fuel, pump or quantity word ("12 Gallons Diesel Dr", "Pump 4 Self Serve Ln")
    _NAME_WORD = (r"(?:(?!(?:gal|gals|gallons?|litres?|liters?|diesel|unleaded|regular|premium|pump|self|serve|"
                  r"fuel|total|unit|product|sale|price|ppg|amount|qty)\b)[A-Za-z0-9.'-]+\s+)")
    _STREET_LINE = re.compile(
        r"\b\d{1,6}\s+" + _NAME_WORD + r"{1,4}(?:st|street|rd|road|ave|avenue|blvd|boulevard|dr|drive|ln|lane|"
        r"pkwy|parkway|ct|court|pl|place)\b\.?(?!\w)"
        r"|\b\d{1,6}\s+" + _NAME_WORD + r"{0,3}(?:route|rte|hwy|highway)\s+\d{1,3}\b"
        r"|^(?:route|rte|hwy|highway)\s+\d{1,3}(?:,\s*[A-Z][A-Za-z .'-]+\s+" + _STATES + r")?$",
        re.IGNORECASE)
    _CITY_STATE_ZIP = re.compile(
        r"\b[A-Z][A-Za-z.'-]+(?: [A-Za-z.'-]+){0,3},\s*" + _STATES + r"\s+(?:\d{5}(?:-\d{4})?|[A-Z]\d[A-Z] ?\d[A-Z]\d)\b")
    # directly under a street line: "Plattsburgh NY" / "Plattsburgh, NY"
    _CITY_STATE = re.compile(r"[A-Z][A-Za-z.'-]+(?: [A-Za-z.'-]+){0,3},?\s+" + _STATES + r"$")

    def _receipt_location(self, rows: Sequence[Row]) -> Located | None:
        """Where a single pump receipt was printed: its street or "City, ST" line, from the top of the first page.
        Not used for a statement (the address on its letterhead is the issuer's)."""

        for row in rows[:14]:
            if len(row.cells) != 1 or (row.page or 1) != 1:
                continue
            text = row.cells[0].text.strip()
            if (len(text) > 90 or has_card_number(text) or parse_date(text) is not None or "@" in text
                    or _CURRENCY_RE.search(text) or re.match(r"[A-Za-z #/]{2,25}:", text)
                    or re.search(r"\b(?:id|co)$", text, re.IGNORECASE)):
                continue  # a "Label: value" line, a company or an id is not an address
            if self._STREET_LINE.search(text) or self._CITY_STATE_ZIP.search(text):
                following = rows[row.index + 1] if row.index + 1 < len(rows) else None
                if (following is not None and len(following.cells) == 1 and following.page == row.page
                        and self._STREET_LINE.search(text) and not self._CITY_STATE_ZIP.search(text)
                        and not re.search(rf"{self._STATES}$", text)
                        and self._CITY_STATE.fullmatch(following.cells[0].text.strip())):
                    place = following.cells[0]
                    return Located(f"{text}, {place.text.strip()}", [row.cells[0], place], row, CONF_DOCUMENT_SCAN,
                                   context=f"{text} {place.text.strip()}")
                return Located(text, [row.cells[0]], row, CONF_DOCUMENT_SCAN, context=text)
        return None

    @staticmethod
    def _station(merchant: Located | None, place: Located | None) -> Located | None:
        """Where a card transaction was fuelled: the station's name and its city, as the statement prints them."""

        if merchant is None or place is None:
            return merchant or place
        if place.raw.casefold() in merchant.raw.casefold():
            return merchant
        return Located(f"{merchant.raw}, {place.raw}", [*merchant.cells, *place.cells], merchant.row,
                       min(merchant.confidence, place.confidence), context=merchant.context)

    # Delivery, transaction, ship and service dates are the date of the fuel; a due, statement, print or invoice date,
    # or a terms line, is not.
    _DATE_WORD = re.compile(
        r"(?<![A-Za-z])(?P<label>(?:delivery|delivered|transaction|ticket|ship(?:ping|ped)?|service|sale|fill|fuel(?:ing)?)"
        r"\s+date|date\s+(?:delivered|shipped)|(?<!due )(?<!print )(?<!statement )(?<!invoice )(?<!order )date)\b"
        r"\s*[:#]?\s*",
        re.IGNORECASE,
    )

    _NOT_THE_FUEL_DATE = re.compile(r"\b(?:due|payment|print(?:ed)?|statement|invoice|order|terms?)\s*[:#-]?\s*$", re.I)

    def _date_in_text_line(self, rows: Sequence[Row]) -> Located | None:
        """A date printed after a delivery / transaction / ship / service DATE inside a line of plain text ("TKT#
        SR0304-7712 DATE 03/04/2025 TERMINAL Boise Rack"). A bare DATE counts only when the line holds no due, terms
        or statement wording; a due-date-only ticket gives no date (the record is held, as with any undated one)."""

        found: list[tuple[int, Located]] = []
        for row in rows[:30]:
            for position, cell in enumerate(row.cells):
                low = cell.text.lower()
                for match in self._DATE_WORD.finditer(cell.text):
                    hit = parse_date(cell.text[match.end():])
                    if hit is None or hit[1] != 0:
                        continue
                    specific = " " in match.group("label").strip()
                    if not specific and re.search(r"\bdue\b|\bterms?\b|\bnet \d+|statement|invoice|print", low):
                        continue
                    if not specific:
                        # "DUE" and "DATE 04/03/2025" in two cells: the word before the bare DATE decides
                        before = cell.text[:match.start()]
                        if not before.strip() and position > 0:
                            before = row.cells[position - 1].text
                        if self._NOT_THE_FUEL_DATE.search(before):
                            continue
                    located = Located(cell.text[match.end():][:hit[2]], [cell], row, CONF_DOCUMENT_SCAN, context=cell.text)
                    found.append((0 if specific else 1, located))
        return min(found, key=lambda f: f[0])[1] if found else None

    def _issuer(self, rows: Sequence[Row]) -> Located | None:
        """The organisation at the top of a laid-out card statement: the largest text near the top of page 1 (a
        guess at the first line of plain text is not enough to say who issued a card)."""

        found = self._letterhead(rows)
        return found if found is not None and found.confidence >= CONF_LETTERHEAD else None

    _STATEMENT_ACCOUNT = re.compile(
        r"(?<![\w])(?:account|acct)\s*(?:no\.?|number|#)?\s*[:#]?\s+(?P<id>[A-Za-z0-9][A-Za-z0-9-]*\d[A-Za-z0-9-]*)(?![\w-])",
        re.IGNORECASE)

    _ACCOUNT_LABEL = re.compile(r"(?:account|acct)\s*(?:no\.?|number|#)?\s*:?", re.IGNORECASE)

    def _statement_account(self, rows: Sequence[Row]) -> Located | None:
        """The account a statement prints in its header ("Account QF-6620-1187 · Statement date 10/03/2025"): an
        identifier of five characters or more after "Account", never a card number (those are in the table)."""

        for row in rows[:12]:
            for position, cell in enumerate(row.cells):
                match = self._STATEMENT_ACCOUNT.search(cell.text)
                if match is not None and len(match.group("id")) >= 5 and not _PAN_RE.search(match.group("id")):
                    return Located(match.group("id"), [cell], row, CONF_DOCUMENT_SCAN, context=cell.text)
                # a laid-out header puts the label and its value in two cells ("Account:" ... "AB-1234-0001")
                if self._ACCOUNT_LABEL.fullmatch(cell.text.strip()) and position + 1 < len(row.cells):
                    value = row.cells[position + 1]
                    token = value.text.strip().split()[0] if value.text.strip() else ""
                    if (len(token) >= 5 and re.search(r"\d", token) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", token)
                            and not _PAN_RE.search(token)):
                        return Located(token, [cell, value], row, CONF_DOCUMENT_SCAN, context=row.text)
        return None

    def _merchant(self, rows: Sequence[Row]) -> Located | None:
        labeled = self._find_labeled(rows, MERCHANT_LABELS, accept=self._looks_like_org_name, allow_next_row=False)
        if labeled is not None:
            return labeled
        letterhead = self._letterhead(rows)
        if letterhead is not None:
            return letterhead
        # Plain-text receipts: the first line is the station name ("ROUTE 9 FUEL STOP").
        for row in rows[:2]:
            text = row.cells[0].text
            if (len(row.cells) == 1 and self._looks_like_org_name(text) and parse_date(text) is None
                    and not re.search(r"\d{3,}", text)):
                name = re.split(r"\s+[-\u2013\u2014|]\s+", text)[0].strip()
                return Located(name, [row.cells[0]], row, CONF_DOCUMENT_SCAN, context=text)
        return None

    @staticmethod
    def _looks_like_vehicle_id(value: str) -> bool:
        token = value.split()[0] if value.split() else ""
        return bool(re.fullmatch(r"[A-Za-z]{0,4}[- ]?\d[\w-]*", token)) and fuel_units.canonical_unit(token) is None

    @staticmethod
    def _looks_like_id(value: str) -> bool:
        token = value.split()[0] if value.split() else ""
        return bool(re.search(r"\d", token)) and parse_date(value) is None and not re.match(rf"{_CURRENCY_MARK}\s?\d", value, re.IGNORECASE)

    def _quantity_records(self, rows: Sequence[Row]) -> list[UsageRecord]:
        return self._quantity_records_and_notes(rows)[0]

    def _quantity_records_and_notes(self, rows: Sequence[Row]) -> tuple[list[UsageRecord], list[str]]:
        records = super()._quantity_records(rows)
        records = self._one_record_per_delivery(rows, records) if records else (
            self._receipt_records(rows) or self._delivery_line_records(rows))
        for record in records:
            # A "Unit" column holding GAL / L is a unit of measure, not a vehicle.
            vehicle = record.extra.get("vehicle")
            if vehicle is not None and fuel_units.canonical_unit(vehicle.raw) is not None:
                del record.extra["vehicle"]
                if record.unit_raw is None:
                    record.unit_raw, record.unit_located = vehicle.raw, vehicle
        return self._without_subtotal_rows(records)

    # --- subtotal rows and undated lines ------------------------------------------------------------------------
    # A dated line that only restates the transactions above it ("03/31/25  Daily total  410.2") is not a purchase:
    # counted, it would double the day. It is found by what it says (a daily, weekly or sub total label) and by what it
    # is (its quantity is the sum of the same day's lines, and it names no vehicle, card or station while they do).
    # A label that is only a total: "Daily total", "Week ending 03/28 total", "Week 13 total", "Monthly sub total",
    # "Card total", "****4470 Total", a bare "Total" or "Subtotal".
    _SUBTOTAL_LABEL = re.compile(
        r"^(?:[\w*#./-]*\d[\w*#./-]*\s+)?"
        r"(?:(?:daily|day|weekly|week|wk|monthly|month|date|card|vehicle|unit)(?:\s+(?:ending|of|no|number))?"
        r"(?:\s+[\w*#./-]*\d[\w*#./-]*)?\s+)?"
        r"(?:sub-?\s?)?totals?$")
    # "Total for 03/31/25", "Total by card": a total of what follows. "Total for Less Fuel" names a station.
    _SUBTOTAL_OF = re.compile(r"^(?:sub-?\s?)?totals?\s+(?:for|by)(?:\s+(?P<what>.*))?$")
    _SUBTOTAL_OF_PLAIN = re.compile(r"^(?:(?:the|each|per)\s+)*(?:date|day|week|month|card|vehicle|unit|product|fuel)?$")
    _IDENTITY_COLUMNS = ("vehicle", "card", "merchant", "location", "transaction")
    _SUM_TOLERANCE = 0.0005

    @staticmethod
    def _label_text(text: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[:;,#*]+", " ", _blank_dates(_norm(text)))).strip(" -")

    _STRONG_START = re.compile(r"^(?:daily|day|weekly|week|wk|monthly|month|date)\b")

    @classmethod
    def _label_kind(cls, label: str, row: Row, cell: Any, quantity_cells: set[int]) -> str | None:
        """"strong" for a label that is only a total of a day, week, month, card or sub total (a purchase never reads
        so); "conditional" for a bare "Total", or a total behind a number ("76 Total", "Card 4470 Total"): a station
        or a vehicle can be called so; "of" for "Total for / by <name>"."""

        of = cls._SUBTOTAL_OF.match(label)
        if of is not None:
            return "strong" if cls._SUBTOTAL_OF_PLAIN.match((of.group("what") or "").strip()) else "of"
        if cls._SUBTOTAL_LABEL.match(label) is None:
            return None
        if re.fullmatch(r"totals?", label) is not None:
            return "conditional"
        if re.fullmatch(r"sub-?\s?totals?", label) is not None or cls._STRONG_START.match(label) or not re.search(r"\d", label):
            return "strong"
        return "conditional"

    @classmethod
    def _total_labels(cls, record: UsageRecord) -> list[tuple[str, Any]]:
        row = record.quantity.row
        if row is None:
            return []
        quantity_cells = {id(c) for c in record.quantity.cells}
        found = []
        for cell in row.cells:
            label = cls._label_text(cell.text)
            if id(cell) in quantity_cells or not label or len(label.split()) > 6:
                continue
            kind = cls._label_kind(label, row, cell, quantity_cells)
            if kind is not None:
                found.append((kind, cell))
        return found

    @classmethod
    def _is_subtotal_label_row(cls, record: UsageRecord) -> bool:
        """A dated line with a total label in one of its cells. A label that is only a total of a day, week, month,
        card or sub total drops the line even when it repeats the vehicle and card. A bare "Total", a total behind a
        number, and "Total for / by" followed by a name drop it only when the line names no card or vehicle of its own
        and every other cell is a number or a date (a station or a vehicle called Total, "76 Total", is a purchase);
        with a card or vehicle of its own it needs the sum (``_is_conditional_total``)."""

        row = record.quantity.row
        if row is None:
            return False
        quantity_cells = {id(c) for c in record.quantity.cells}
        own_identity = "card" in record.extra or "vehicle" in record.extra
        for kind, cell in cls._total_labels(record):
            if kind == "strong":
                return True
            if not own_identity and all(
                    other is cell or id(other) in quantity_cells or not _blank_dates(other.text).strip(" -/")
                    or parse_number(_blank_dates(other.text)) is not None for other in row.cells):
                return True
        return False

    @classmethod
    def _is_conditional_total(cls, record: UsageRecord) -> bool:
        """A line with a conditional total label and a card or vehicle of its own: a subtotal only if its quantity is
        the sum of the lines above it."""

        return ("card" in record.extra or "vehicle" in record.extra) and any(
            kind != "strong" for kind, _ in cls._total_labels(record))

    @staticmethod
    def _sums_the_lines_above(records: Sequence[UsageRecord], position: int, dropped: set[int]) -> bool:
        """The quantity of ``records[position]`` is the sum of the kept lines right above it (two or more, back to some
        line) or of the lines above it that carry its own card."""

        total = record_number(records[position])
        above = [r for r in records[:position] if id(r) not in dropped]
        if total is None:
            return False
        card = records[position].extra.get("card")
        pools = [above[-k:] for k in range(2, len(above) + 1)]
        if card is not None:
            same = [r for r in above if (c := r.extra.get("card")) is not None and _norm(c.raw) == _norm(card.raw)]
            pools.append(same if len(same) >= 2 else [])
        for pool in pools:
            quantities = [record_number(r) for r in pool]
            if pool and all(q is not None for q in quantities):
                value = math.fsum(q[0] for q in quantities if q is not None)
                if value > 0 and abs(total[0] - value) <= max(MobileCombustionExtractor._SUM_TOLERANCE * value, 0.01):
                    return True
        return False

    def _sums_the_days_lines(self, records: Sequence[UsageRecord], dropped: set[int]) -> set[int]:
        """The lines that are the sum of the other lines of their own date: the first or last line of the day's run,
        two or more lines to sum, one unit, and no vehicle, card or station of their own while those lines have one
        (a table with no such column at all is judged by the sum and the position alone)."""

        days: dict[str, list[int]] = {}
        for position, record in enumerate(records):
            if id(record) not in dropped and record.start is not None:
                days.setdefault(_norm(record.start.raw), []).append(position)
        found: set[int] = set()
        for positions in days.values():
            if len(positions) < 3 or positions[-1] - positions[0] + 1 != len(positions):
                continue  # fewer than two lines and their sum, or another day's lines between them
            for position in (positions[-1], positions[0]):
                record = records[position]
                others = [records[q] for q in positions if q != position]
                quantities = [record_number(r) for r in (record, *others)]
                if any(q is None for q in quantities) or len({_norm(r.unit_raw or "") for r in (record, *others)}) != 1:
                    continue
                values = [q[0] for q in quantities if q is not None]
                same_fuel = [v for r, v in zip(others, values[1:]) if r.fuel is not None and record.fuel is not None
                             and _norm(r.fuel.raw) == _norm(record.fuel.raw)]
                if not any(abs(values[0] - total) <= max(self._SUM_TOLERANCE * total, 0.01)
                           for total in (math.fsum(values[1:]), math.fsum(same_fuel)) if total > 0):
                    continue
                if any(key in record.extra for key in self._IDENTITY_COLUMNS) and any(
                        key in r.extra for r in others for key in self._IDENTITY_COLUMNS):
                    continue  # it names a vehicle or card of its own: a purchase that happens to equal the others' sum
                if not any(key in r.extra for r in (record, *others) for key in self._IDENTITY_COLUMNS) and (
                        record.fuel is not None):
                    continue  # no identity column at all: a line that names a product is a fill, whatever its sum
                found.add(id(record))
                break
        return found

    @staticmethod
    def _undated_subtotals(records: Sequence[UsageRecord], dropped: set[int]) -> set[int]:
        """The lines with no date of their own whose quantity is the sum of the dated lines above them for the same card,
        the same vehicle (one line is enough): an unlabelled card or vehicle subtotal, never a purchase."""

        found: set[int] = set()
        for position, record in enumerate(records):
            total = record_number(record)
            if id(record) in dropped or record.start is not None or record.end is not None or total is None:
                continue
            keys: list[tuple[str, str]] = [(k, _norm(c.raw)) for k in ("card", "vehicle")
                                           if (c := record.extra.get(k)) is not None and _norm(c.raw)]
            for key, value in keys:
                pool = [r for r in records[:position] if id(r) not in dropped and id(r) not in found
                        and (r.start is not None or r.end is not None)
                        and ((c := r.extra.get(key)) is not None and _norm(c.raw) == value)]
                numbers = [record_number(r) for r in pool]
                if pool and all(n is not None for n in numbers):
                    value_sum = math.fsum(n[0] for n in numbers if n is not None)
                    if value_sum > 0 and abs(total[0] - value_sum) <= max(MobileCombustionExtractor._SUM_TOLERANCE * value_sum, 0.01):
                        found.add(id(record))
                        break
        return found

    def _without_subtotal_rows(self, records: list[UsageRecord]) -> tuple[list[UsageRecord], list[str]]:
        """The records without their subtotal lines, and a note for each line left out."""

        dropped = {id(r) for r in records if self._is_subtotal_label_row(r)}
        dropped |= self._sums_the_days_lines(records, dropped)
        dropped |= {id(r) for p, r in enumerate(records) if id(r) not in dropped and self._is_conditional_total(r)
                    and self._sums_the_lines_above(records, p, dropped)}
        dropped |= self._undated_subtotals(records, dropped)
        if not dropped:
            return records, []
        kept = [r for r in records if id(r) not in dropped]
        notes: list[str] = []
        for position, record in enumerate(records):
            if id(record) not in dropped:
                continue
            line = " ".join(mask_card_numbers(record.quantity.row.text if record.quantity.row else record.quantity.raw).split())
            notes.append(f"Left out a subtotal line ({line}): it restates the transactions around it, so it is not another "
                         "purchase.")
            carried = record.extra.get("undated_line")
            if carried is not None:  # an undated line noted on it goes to the nearest line kept
                nearest = next((r for r in reversed(records[:position]) if id(r) not in dropped),
                               next((r for r in records[position:] if id(r) not in dropped), None))
                if nearest is not None:
                    self._note_undated_line(nearest, carried)
        return kept, notes

    @staticmethod
    def _note_undated_line(record: UsageRecord, line: Located) -> None:
        held = record.extra.get("undated_line")
        if held is None:
            record.extra["undated_line"] = line
        elif line.raw not in held.raw:
            record.extra["undated_line"] = replace(held, raw=f"{held.raw} | {line.raw}", cells=[*held.cells, *line.cells])

    def _table_records_core(self, rows: Sequence[Row], header_row: Row, columns: dict[str, int]) -> list[UsageRecord]:
        records = super()._table_records_core(rows, header_row, columns)
        records = self._with_table_facility(header_row, columns, records)
        return self._with_undated_lines_noted(rows, header_row, columns, records)

    _FACILITY_HEADERS = ("facility", "facility name")

    def _with_table_facility(self, header_row: Row, columns: dict[str, int],
                             records: list[UsageRecord]) -> list[UsageRecord]:
        """The facility column is kept only for a table with no vehicle and no card column (a periodic fuel log), whatever
        a row's own cells hold, and only when its header is exactly "Facility" or "Facility name" ("Facility
        (supplier)" is not one)."""

        index = columns.get("facility")
        if index is None:
            return records
        header = _norm(header_row.cells[index].text).strip(" :#") if index < len(header_row.cells) else ""
        if header not in self._FACILITY_HEADERS or "vehicle" in columns or "card" in columns:
            for record in records:
                record.extra.pop("facility", None)
        return records

    def _with_undated_lines_noted(self, rows: Sequence[Row], header_row: Row, columns: dict[str, int],
                                  records: list[UsageRecord]) -> list[UsageRecord]:
        """A line with a quantity and no date under a total line, inside a table that goes on with dated lines, is not
        read as a purchase (it may be the continuation of one, or a second fuel line of it). It is never dropped
        without a trace: it is noted on the nearest purchase above it (else below), and that record is flagged."""

        lines = [r.quantity.row.index for r in records if r.quantity.row is not None]
        if not lines or "quantity" not in columns:
            return records
        header_cells = header_row.cells
        read = set(lines)
        after_total = False
        for row in rows[header_row.index + 1:max(lines)]:
            if row.index in read or row.page != header_row.page:
                continue
            assigned = self._assign_columns(row, header_cells)
            date_cells = [assigned[columns[k]] for k in ("date", "start", "end", "range", "label_period")
                          if k in columns and columns[k] in assigned]
            first = _norm(row.cells[0].text)
            dated = any(parse_date(c.text) for c in row.cells)
            if self._total_label_at(row, date_cells) is not None or (
                    not dated and any(first == w or first.startswith(w + " ") for w in _TOTAL_ROW_WORDS)):
                after_total = True
                continue
            if dated:
                after_total = False
                continue
            quantity = assigned.get(columns["quantity"])
            if not after_total or quantity is None or parse_number(quantity.text) is None:
                continue
            product = assigned.get(columns["product"]) if "product" in columns else None
            unit = assigned.get(columns["unit"]) if "unit" in columns else None
            if (product is not None and self._fuel(product.text) is None) or (
                    unit is not None and self._canonical_unit(unit.text) is None):
                continue  # oil, parts, a rental: not a fuel quantity
            above = [r for r in records if r.quantity.row is not None and r.quantity.row.index < row.index]
            below = [r for r in records if r.quantity.row is not None and r.quantity.row.index > row.index]
            owner = max(above, key=lambda r: r.quantity.row.index if r.quantity.row else -1) if above else (
                min(below, key=lambda r: r.quantity.row.index if r.quantity.row else 0) if below else None)
            if owner is not None:
                self._note_undated_line(owner, Located(" ".join(row.text.split()), [quantity], row, CONF_TABLE,
                                                       context=row.text))
        return records

    _COMPARTMENT_HEADER = re.compile(r"^(?:comp(?:artment)?s?|cmpt|cmp|compt)\.?(?:\s*(?:no|#))?$", re.IGNORECASE)

    def _one_record_per_delivery(self, rows: Sequence[Row], records: list[UsageRecord]) -> list[UsageRecord]:
        """A delivery loaded in compartments ("Comp. | Product | Gross gal | Net gal", one line each, then a total)
        is one delivery: the table's own total replaces the compartments when it equals their sum and the product is
        the same. Anything else is kept as read."""

        first, last = records[0].quantity.row, records[-1].quantity.row
        if len(records) < 2 or first is None or last is None or first.index < 1:
            return records
        header = rows[first.index - 1]
        if not header.cells or not self._COMPARTMENT_HEADER.match(header.cells[0].text.strip()):
            return records
        if len({_norm(r.fuel.raw) if r.fuel else "" for r in records}) != 1:
            return records
        if last.index + 1 >= len(rows):
            return records
        total_row = rows[last.index + 1]
        if not re.match(r"^total", _norm(total_row.cells[0].text)):
            return records
        parsed = [record_number(r) for r in records]
        if not all(parsed):
            return records
        wanted = math.fsum(p[0] for p in parsed if p)
        for cell in total_row.cells[1:]:
            hit = parse_number(cell.text)
            if hit is not None and abs(hit[0] - wanted) <= max(0.0005 * wanted, 0.01):
                head = records[0]
                return [replace(head, quantity=Located(hit[1], [cell], total_row, CONF_TABLE, context=total_row.text),
                                extra=dict(head.extra))]
        return records

    # "ULSD #2   5,485 gal   3.5520   19,482.72": a billed fuel line whose quantity times price is its amount
    _DELIVERY_LINE_RE = re.compile(
        r"(?P<qty>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?P<unit>gallons?|gals?|litres?|liters?|ltrs?)\s+"
        rf"(?:{_CURRENCY_MARK}\s?)?(?P<price>\d+\.\d+)\s+(?:{_CURRENCY_MARK}\s?)?"
        r"(?P<amount>\d{1,3}(?:,\d{3})*\.\d{2}|\d+\.\d{2})\s*$", re.IGNORECASE)

    def _delivery_line_records(self, rows: Sequence[Row]) -> list[UsageRecord]:
        """Bulk delivery tickets printed as plain text: one record per billed fuel line (quantity, unit, price,
        amount). A line that is not a fuel (a fee) or whose figures do not multiply out is not read."""

        records: list[UsageRecord] = []
        for row in rows:
            line = row.text
            match = self._DELIVERY_LINE_RE.search(line)
            if match is None or is_non_fuel(line) or self._names_fuel_and_additive(line):
                continue
            label = line[:match.start()].strip()
            qty, price, amount = (float(match.group(g).replace(",", "")) for g in ("qty", "price", "amount"))
            if self._fuel(label) is None or abs(qty * price - amount) > max(0.005 * amount, 0.02):
                continue
            # the cell that holds the quantity (a whole line when the ticket is plain text)
            cell = next((c for c in row.cells if match.group("qty") in c.text), row.cells[0])
            records.append(UsageRecord(
                quantity=Located(match.group("qty").replace(",", ""), [cell], row, CONF_TABLE, context=line),
                unit_raw=match.group("unit"), unit_located=None, hint=None,
                fuel=Located(label, [row.cells[0]], row, CONF_TABLE)))
        return records

    def _receipt_records(self, rows: Sequence[Row]) -> list[UsageRecord]:
        """Pump receipts: one record per "12.457 G @ $3.459/G" line.

        The product is on the same line or the line just above; lines for non-fuel
        products (DEF, washer fluid...) are skipped. Single-letter units are only
        accepted before a price.
        """

        records: list[UsageRecord] = []
        for position, row in enumerate(rows):
            for cell in row.cells:
                match = _RECEIPT_QTY_RE.search(cell.text)
                if match is None:
                    continue
                product_cells = [c for c in row.cells if c is not cell] + [cell]
                above = rows[position - 1] if position > 0 and rows[position - 1].page == row.page else None
                if above is not None and not any(_RECEIPT_QTY_RE.search(c.text) for c in above.cells):
                    product_cells += above.cells
                if any(is_non_fuel(c.text) or self._names_fuel_and_additive(c.text) for c in product_cells):
                    continue
                fuel_cell = next((c for c in product_cells if self._fuel(c.text) is not None), None)
                fuel = None
                if fuel_cell is not None:
                    fuel_row = row if fuel_cell in row.cells else above
                    fuel = Located(fuel_cell.text, [fuel_cell], fuel_row, CONF_TABLE)
                unit = match.group("unit")
                records.append(UsageRecord(
                    quantity=Located(match.group("qty"), [cell], row, CONF_DOCUMENT_SCAN + 0.1, context=row.text),
                    unit_raw={"g": "gal", "l": "L"}.get(unit.lower(), unit),
                    unit_located=None,
                    hint=None,
                    fuel=fuel,
                ))
        return records

    @staticmethod
    def _mobile_record_display(index: int, record: UsageRecord | None, values: dict[str, Any]) -> str:
        parts = [f"record {index}"]
        date_hit = values.get("service_period_start")
        if date_hit:
            parts.append(date_hit[1])
        if record is not None:
            vehicle = record.extra.get("vehicle")
            if vehicle is not None:
                parts.append(vehicle.raw.strip())
        return " · ".join(parts)

    @staticmethod
    def _mobile_record_key(index: int, record: UsageRecord | None, values: dict[str, Any]) -> str:
        parts = [f"r{index}"]
        date_hit = values.get("service_period_start")
        if date_hit:
            parts.append(date_hit[1])
        if record is not None:
            for key in ("vehicle", "transaction"):
                located = record.extra.get(key)
                if located is not None:
                    parts.append(re.sub(r"\s+", "_", mask_card_numbers(located.raw.strip())))
        return ":".join(parts)

