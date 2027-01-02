"""EXT-001 - deterministic extraction for CT-S1-FUELQTY (stationary fuel quantity).

Handles natural gas / heating fuel bills, fuel delivery tickets and bulk fuel
statements. Works from ``parser_output`` lines (PDF text layer or Textract LINEs,
each with a page-normalized bounding box) and rebuilds the page's visual rows so that
label/value pairs and usage tables can be read the way a person reads them.

Output: ``extraction_candidate`` dicts (contracts/extraction_candidate.schema.json).
A bill can contain several meters or service periods; each becomes its own *record*
and every field of a record gets its own candidate, tagged with ``record_key`` /
``record_index`` (single-record documents keep ``record_index`` = None so their
candidate ids are unchanged).

Units follow ``backend.app.domain.fuel_units``: energy is converted to MMBtu; gas,
liquid and mass quantities keep their (canonical) unit because converting them needs
a heating value (Scope 1 schema S1-STC-020), which is not extraction's job.

The extractor halts instead of guessing when the document has no text
(``unreadable_document``) or carries no fuel signal at all (``unsupported_document``,
e.g. a water bill that has meters, CCF and a billing period).
"""

from __future__ import annotations

import bisect
import copy
import logging
import math
import re
from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from decimal import Decimal
from datetime import date, timedelta
from typing import Any, Callable, Sequence

from backend.app.domain import fuel_units
from backend.app.services.printed_total import rounding
from backend.app.services.facility_identifiers import clean_account, same_number
from backend.app.services import bill_alternate as alternate_bill
from backend.app.services import bill_notes, printed_values
from backend.app.services.extraction_target_service import DISPLAY_ONLY_FIELDS
from backend.app.services.document_parts import WORKBOOK_REASON, read_in_part
from backend.app.services.reviewed_evidence import ADDED_ROW

_LOG = logging.getLogger("sustentra.stationary_extractor")

CANONICAL_TYPE_ID = "CT-S1-FUELQTY"

HALT_UNREADABLE = "unreadable_document"
HALT_UNSUPPORTED = "unsupported_document"

RECORD_FIELDS = ("fuel_type", "activity_quantity", "activity_unit", "service_period_start", "service_period_end")
ACCOUNT_SUMMARY_NOTE = ("A statement of account in this file restates the invoices that are in it too (same account "
                        "and period, and its total agrees with theirs to within 0.5%), so it was not counted as a "
                        "reading of its own.")
SUMMARY_TOLERANCE = 0.005
STATEMENT_TOTAL_FIELD = "statement_total_check"
STATEMENT_TOTAL_LABEL = "Statement of account total differs from its invoices"
DOCUMENT_FIELDS = ("facility_name", "service_address", "supplier_name", "account_number", "meter_number",
                   "statement_date")
KNOWN_FIELDS = RECORD_FIELDS + DOCUMENT_FIELDS
# Why a value is empty (``empty_reason`` on a candidate), and the flag on a record whose own value is not the header's.
NOT_PRINTED = "not_printed"
NOT_READ = "not_read"
DIFFERS_FROM_HEADER = "differs_from_header"
UNIT_FROM_DOCUMENT_LINE = "unit_from_document_line"  # the unit is a line of the sheet or page, not the table's own: not informational
DOCUMENT_UNIT_NOT_FIT = "document_unit_not_fit"  # that line's unit cannot be this fuel's: no unit is taken
# A header that is never a usage column. Strong words always drop it (a difference, a running total, a past period, a
# stock level, a share); weak words (a part of the use: time-of-use, solar, generated, exported) drop it only when the
# header says no usage word ("Billed kWh (on-peak + off-peak)", "Usage net of solar (kWh)" are read).
_NOT_USAGE_STRONG_RE = re.compile(
    r"\b(?:variance|difference|diff|ytd|year to date|to date|prior|previous|last year|remaining|"
    r"inventory|balance|percent|on hand)\b|%|\bover\s*/\s*\(?under\)?|\bover\s*\(under\)|\(over\)\s*under")
# A number somebody expects or allows for, never what was used: target, budget, plan, forecast, projection. ("Estimated" is
# not here: a utility's estimated read is billed usage, read and flagged; beside an actual column it is not read either, see
# ``_PLANNED_OR_ESTIMATED_HEADER``.) It drops a column only when it is the column's subject ("Budget kWh", "Plan kWh",
# "Target therms", "Projected usage"): a tariff or plan NAME after the usage word, in brackets or behind a dash ("kWh (Plan
# E-1)", "Usage (kWh) - Rate plan TOU-D", "Usage (budget plan)"), only names the rate the usage was billed under.
_PLANNING_WORD = re.compile(r"\b(?:target\w*|budget\w*|plan|plans|planned|forecast\w*|projected|projections?)\b")
# A tariff or billing plan NAME: "Rate plan ...", "budget plan", "budget billing", or "Plan" followed by a code ("Plan E-1", "Plan
# TOU-D"). A bare "plan" ("Gallons - plan", "kWh (plan)") is a planned number.
_TARIFF_PLAN_WORD = re.compile(
    r"\b(?:(?:rate|billing|service|pricing|tariff|budget)\s+(?:billing\s+)?plans?|budget\s+billing)\b")
_USAGE_OR_UNIT = re.compile(
    r"\b(?:usage|use|used|consumption|consumed|quantity|qty|volume|kwh|mwh|gwh|kw|therms?|dth|dekatherms?|mmbtu|btu|ccf|mcf|"
    r"cf|gal|gallons?|litres?|liters?|units?)\b")


_TARIFF_CODE_RE = re.compile(
    r"[\s(:-]*(?:[a-z]{1,4}-[a-z0-9]+|[a-z]{1,2}\d\w*|[a-z]|\d\w*|year)(?![a-z0-9])")


_VS_ACTUAL_RE = re.compile(r"\bvs?\.?\s+actuals?\b")
_PLAN_PERIOD_RE = re.compile(r"[\s(:-]*(?:fy\s?\d{2,4}|q\s?[1-4]|h\s?[12]|(?:19|20)\d{2})(?![a-z0-9])")  # a plan for a period, not a tariff


def _planning_is_subject(text: str) -> bool:
    """A planning word is the column's subject when it comes before the usage or unit word ("Budget kWh", "Plan kWh"), or is
    a bare forecast, projected, budget or target after it ("kWh (forecast)"). "Plan" after the usage word followed by
    anything ("Plan E-1", "Plan 2", "Plan A", "Plan year") or behind a qualifier ("Rate plan", "budget plan") is a tariff name."""

    low = " ".join(text.lower().split())
    unit = _USAGE_OR_UNIT.search(low)
    tariff_spans = [t.span() for t in _TARIFF_PLAN_WORD.finditer(low)]
    if _PLANNING_WORD.search(low) and _VS_ACTUAL_RE.search(low):
        return True  # "kWh Plan E-1 vs actual": a comparison of the plan with the actual, never the actual
    for m in _PLANNING_WORD.finditer(low):
        if unit is None or m.start() < unit.start():
            return True  # "Budget kWh", "Plan kWh", "Target therms", "Projected usage"; no usage word at all: "Budget amount"
        if any(a <= m.start() < z for a, z in tariff_spans):
            continue  # "Rate plan TOU-D", "budget plan", "budget billing", "Plan E-1"
        if m.group(0) in ("plan", "plans") and not _PLAN_PERIOD_RE.match(low, m.end()) and _TARIFF_CODE_RE.match(low, m.end()):
            continue  # "Plan 2", "Plan A", "Plan E-1", "Plan TOU-D", "Plan year": a tariff code follows
        return True  # "kWh (forecast)", "Gallons - plan"
    return False


class _NotUsageStrong:
    """``_NOT_USAGE_STRONG.search(header)``: a header that is never a usage column (see ``_planning_is_subject``)."""

    @staticmethod
    def search(text: str) -> bool:
        return bool(_NOT_USAGE_STRONG_RE.search(text.lower()) or _planning_is_subject(text))


_NOT_USAGE_STRONG = _NotUsageStrong()
_TIME_OF_USE = re.compile(r"\b(?:on[- ]peak|off[- ]peak|mid[- ]peak|shoulder)\b")
_TOTAL_WORD = re.compile(r"\bboth\b|\+")  # a header that adds the parts up; "Total on-peak kWh" is still one part
_BARE_PEAK = re.compile(r"\bpeak\b")  # "Peak kWh" beside "Off-peak kWh": the first of the time-of-use parts
_NOT_USAGE_WEAK = re.compile(r"\b(?:solar|generated|exported)\b")
_USAGE_WORD = re.compile(r"\b(?:actual|used|usage|consumption|consumed|delivered|billed|purchased|net)\b")
_BLANK_PART = ("", "-", "\u2014", "\u2013")  # a time-of-use part printed as blank or a dash: zero use


# Does the document talk of net, exported, credited or generated energy? Then a hyphen glued to a number ("Net kWh-850") is a
# real minus sign, never a separator. Set for the length of one ``extract`` call.
_NET_WORDING_RE = re.compile(
    r"\bnet\s+(?:meter\w*|energy|usage|use|kwh|metering)\b|\bnem\b|\bexport\w*|\bsolar\b|\bgeneration\s+credit|\bgenerated\b|"
    r"\breceived\s+kwh|\bsell-?back\b|\bdelivered to grid\b|\bto grid\b|\bpv\b|\bnet\s+(?:of\s+)?generation\b|"
    r"\breturned\s+energy\b|\bsold\s+back\b|\bdistributed\s+generation\b|\boutflow\b|\bfeed-?\s?in\b|\bnet\s+billing\b|"
    r"\bphotovoltaic\b",
    re.IGNORECASE)
# Only a label that says total or usage ("Total usage", "Usage", "Total consumption") may drop a glued hyphen; a bare unit label
# ("kWh-850") keeps today's reading (a minus, flagged ``negative_quantity``).
_GROSS_USAGE_LABEL_RE = re.compile(r"\b(?:total|usage|use|used|consumption|consumed|billed)\b")
_GLUED_HYPHEN_RE = re.compile(r"^\s*[A-Za-z][A-Za-z \t()/.]*[A-Za-z)]-\s?\d")
SIGN_AMBIGUOUS = "sign_ambiguous"
POSSIBLE_SUMMARY = "possible_summary_or_continuation"  # the screen's "possible summary line"
# What a row that adds up the rows above calls itself. Only read together with the arithmetic.
_SUM_ROW_LABEL = re.compile(
    r"\b(?:sum|(?:sub-?\s?)?totals?|annual(?:ly)?|yearly|year|grand|overall|combined|cumulative|aggregate|ytd|12[- ]?months?|"
    r"twelve[- ]months?)\b|^\s*\u03a3", re.IGNORECASE)
# The other words such a label may hold. Any word besides ("total output rates", "Grand Ave") and it is no such label.
_SUM_ROW_FILLER = re.compile(
    r"\b(?:fy|cy)(?=\d)|\b(?:usage|use|used|consumption|billed|natural|gas|fuel|electricity|energy|therms?|kwh|mwh|gallons?|ccf|mmbtu|"
    r"for|the|of|to|date|fy|cy|calendar|fiscal|period|months?|meters?|sites?|all|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|"
    r"apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b", re.IGNORECASE)


_SUM_SURE_RE = re.compile(r"\b(?:sum|(?:sub-?\s?)?totals?|grand)\b|^\s*\u03a3", re.IGNORECASE)
_FIGURE_RE = re.compile(r"[$\u20ac\u00a3]?\s*\(?-?\s*\d[\d,.\s]*\)?\s*%?")  # a cell that is only a number or an amount


def is_sum_label(text: str) -> bool:
    """Whether a cell says only that its row is a total ("Sum", "Annual usage", "2025 Total (therms)")."""

    return bool(_SUM_ROW_LABEL.search(text)) and not re.search(r"[^\W\d_]", _SUM_ROW_FILLER.sub("", _SUM_ROW_LABEL.sub("", text)))
_COUNT_HEADER_RE = re.compile(r"\b(?:cylinders?|bottles?|cylinder\s+exchanges?|counts?|number\s+of)\b")
_DOC_NET_WORDING: ContextVar[bool] = ContextVar("stationary_doc_net_wording", default=True)


def _net_wording(parser_output: Any) -> bool:
    stack = [parser_output]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if _NET_WORDING_RE.search(item):
                return True
        elif isinstance(item, dict):
            stack.extend(v for k, v in item.items() if k not in ("document_id", "processing_run_id", "parser_name"))
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return False


# A greenhouse gas, and the words for what was emitted: a mass under one of these is what a fuel gave off, never the fuel
# ("methane" by volume is a fuel and stays one; "emission unit" is a piece of equipment).
_GAS = (r"(?:co[2₂](?:[ -]?e(?:q(?:uiv(?:alent)?)?)?)?|ch[4₄]|n[2₂]o|carbon dioxide(?: equivalents?)?|nitrous oxide|methane|"
        r"hfcs?|pfcs?|sf6|nf3)")
_GAS_WORD = re.compile(rf"(?<![a-z0-9]){_GAS}(?![a-z0-9])", re.IGNORECASE)
# a cell that is only the gas: "CH4", "CO2e (kg)", "Biogenic CO2", "Total GHG emissions"
_GAS_NAME = re.compile(rf"(?:(?:total|biogenic|fossil|direct) )*{_GAS}(?: (?:emissions?|total|mass))*(?: ?\([^()]{{0,20}}\))?"
                       r"(?: (?:kg|t|mt|lbs?|tonnes?|metric tons?|short tons?))?", re.IGNORECASE)
# a column that is nothing but emissions: "GHG emissions (t)", "Total emissions (kg)"
_EMISSIONS_COLUMN = re.compile(
    r"(?:(?:total|ghg|greenhouse gas|direct|biogenic|scope ?\d) )*(?:emissions?|ghgs?|greenhouse gas(?:es)?)"
    r"(?: (?:total|mass))?(?: ?\(?(?:kg|t|mt|lbs?|tonnes?|metric tons?|short tons?)(?: co2 ?e)?\)?)?", re.IGNORECASE)


def _is_gas_name(text: str) -> bool:
    return _GAS_NAME.fullmatch(_norm(text.replace("_", " ")).strip(" :;,.*")) is not None


def _burns(unit: str | None) -> bool:
    """A unit a fuel is measured in and a gas given off is not: a volume or an energy."""

    return unit is not None and fuel_units.dimension_of(unit) != "mass"


def _not_usage_header(text: str) -> bool:
    spoken = text.replace("_", " ").strip(" :;,.*")
    if ((_GAS_WORD.search(spoken) or _EMISSIONS_COLUMN.fullmatch(spoken)) and not _burns(fuel_units.find_unit(text))):
        return True
    return bool(_NOT_USAGE_STRONG.search(text) or (_NOT_USAGE_WEAK.search(text) and not _USAGE_WORD.search(text)))


# Fuel families of a header or a fuel cell: one family is one fuel for the "column names another fuel" test.
_FUEL_FAMILIES = (
    ("propane", re.compile(r"\b(?:propane|lpg|lp gas)\b")),
    ("gasoline", re.compile(r"\b(?:gasoline|petrol|unleaded)\b")),
    ("diesel", re.compile(r"\b(?:diesel|biodiesel|distillate|gas oil|ulsd|heating oil|fuel oil(?: ?#? ?2)?|no\.? ?2|b\d{1,2})\b|#2")),
    ("natural_gas", re.compile(r"\b(?:natural gas|nat gas|ng|gas)\b")),
)


def _fuel_family(text: str) -> str | None:
    low = _norm(text)
    return next((name for name, pattern in _FUEL_FAMILIES if pattern.search(low)), None)


_ACTUAL_WORD = re.compile(r"\b(?:actual|used|usage|consumption|consumed|delivered|billed|purchased)\b")
# A quantity header that is not the actual use: planned, budgeted, ordered, forecast or estimated (words, not substrings)
_PLANNED_OR_ESTIMATED_HEADER = re.compile(r"\b(?:budget\w*|ordered|planned|forecast\w*|est|estimat\w*)\b")
FUEL_COLUMN_NOT_FOUND = "fuel_column_not_found"  # side-by-side fuel columns, none names this row's fuel; not informational
SUMMED_TIME_OF_USE = "summed_time_of_use"  # no total column: the quantity is the sum of the time-of-use columns; not informational
ESTIMATED_QUANTITY = "estimated_quantity"  # the table's quantity header says estimated: a person checks
NET_QUANTITY = "net_of_generation_quantity"  # electricity: only a net usage line was read; on-site generation may be netted off: a person checks
PLANNED_QUANTITY = "planned_quantity"  # a 3+ column table's quantity header says budget/ordered/planned/forecast: not informational
HEADER_UNIT_NOT_FIT = "header_unit_not_fit"  # the table's own unit cannot be this fuel's: kept as printed, a person checks
METER_ID_LENGTH_DIFFERS = "meter_id_length_differs"  # a meter read after a Total only as the next number (G-9 -> G-10)
POSSIBLE_DOUBLE_COUNT = "possible_double_count"  # not informational: bulk accept skips it
SECOND_READ_MAX_ROWS = 5_000  # two reads of more could run past the reader's time limit
FACILITY_FROM_TAB_NAME = "facility_from_tab_name"  # weak: the sheet's tab name, nothing printed on the sheet
_IDENTIFYING_COLUMNS = frozenset({"date", "start", "end", "range", "label_period", "id", "meter"})
# A line that prices a block of the usage (tiers, time-of-use periods): its quantity is a part of the usage, never a repeat.
_BLOCK_LINE = re.compile(r"\b(?:first|next|over|above|under|up to|additional|remaining|thereafter|tier|block|step|"
                         r"(?:on|off|mid|part|super)[- ]?peak|shoulder|summer|winter)\b")
_BLOCK_NAME = re.compile(_BLOCK_LINE.pattern[:-2] + r"(?:\s+(?P<n>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?))?\b")


def _block_names(record: "UsageRecord") -> frozenset[str]:
    """The blocks a charges line's own words name ("first 50", "next 1,000", "tier 2", "summer"), as written; empty when
    it names none. The quantity's own cell is never read (its digits are not a block's number), and a year is not one."""

    row = record.quantity.row
    if row is None:
        return frozenset()
    names: set[str] = set()
    for cell in row.cells:
        if any(cell is q for q in record.quantity.cells) or not re.search(r"[a-z]", _norm(cell.text)):
            continue
        for m in _BLOCK_NAME.finditer(_norm(cell.text)):
            number = m.group("n")
            year = number is not None and re.fullmatch(r"(?:19|20)\d{2}", number) is not None
            text = m.group(0)[: m.start("n") - m.start()] if year else m.group(0)
            names.add(" ".join(text.split()))
    return frozenset(names)


# A statement's own title: "Natural Gas Statement", "Your Propane Service Bill" (a few words, no figures).
_SERVICE_TITLE = re.compile(r"^(?:your |monthly |annual )?[a-z][a-z ]{2,30} (?:service )?(?:statement|bill|invoice)$")
_MONEY_TOTAL = re.compile(r"[$\u20ac\u00a3]|\b(?:amount|due|balance|charges?|bill|pay|payment|cost)\b", re.IGNORECASE)
_CHARGE_HEADER = re.compile(r"\b(?:rate|amount|price|charges?)\b")
_LEADING_FLAT_LINES = 3 # flat charge lines (label and amount only) a charges table may list before its first usage line
MAX_SHEETS_READ = 50 # sheets of one workbook read as parts of their own (the parser's cell caps already span all)

# Confidence by how a value was located (then capped by the parser's own confidence).
CONF_SAME_CELL = 0.92
CONF_NEXT_CELL = 0.9
CONF_TABLE = 0.88
CONF_NEXT_ROW = 0.8
CONF_FOOTER_SUPPLIER = 0.45  # a name read only from a footer or a copyright line: below the review threshold
CONF_LETTERHEAD = 0.75
CONF_DOCUMENT_SCAN = 0.7
CONF_INHERITED = 0.85  # record field taken from the document header (e.g. statement period)
CONF_MISSING = 0.2

_MAX_SNIPPET = 240

# --- labels (priority order; earlier groups win) -----------------------------------------
# The facility is the place the fuel or gas was used: a labelled facility or site, else the name in a
# labelled service / delivery / ship-to block. The company that is billed (bill to, sold to, customer) is
# only a last resort: a ship-to block that repeats it names the site on its next line.
FACILITY_LABELS: tuple[tuple[str, ...], ...] = (
    ("facility name", "facility", "site name", "site", "premises name", "premises", "premise name", "premise", "plant",
     "location name"),
)
SITE_LOCATION_LABELS: tuple[tuple[str, ...], ...] = (
    ("service location", "service site", "delivery location", "delivery site", "site location",
     "ship to name", "ship to", "deliver to", "delivered to", "service at"),
)
BILL_TO_LABELS: tuple[tuple[str, ...], ...] = (
    ("customer name", "customer", "sold to", "bill to", "billed to", "invoice to", "account name",
     "account holder", "service name"),
)
# Who a bill asks to be paid: the organisation named there is a candidate for the supplier, after the
# letterhead and the labelled reads. (Not a bank, a lockbox or a PO box: those are where, not who.)
REMIT_LABELS: tuple[tuple[str, ...], ...] = (
    ("remit payment to", "remit to", "make checks payable to", "payable to"),
)
# When a document names no site at all, the company on the bill is the facility, as on a utility bill to a
# single plant (the golden set's SC-03 and SC-05). Set False to leave such a document with no facility,
# so it waits in Unassigned supporting evidence until a reviewer picks one.
BILL_TO_NAME_IS_LAST_RESORT_FACILITY = True
_BILL_NUMBER_LINE = re.compile(r"\s*(?:invoice|account)\b", re.IGNORECASE)
ADDRESS_LABELS: tuple[tuple[str, ...], ...] = (
    ("service address", "service location", "premises address", "site address", "facility address",
     "delivery address", "delivered to", "deliver to", "ship to", "service at"),
    ("location", "account address"),
)
# A block under one of these headings names the site the bill is for, as lines in the column below it:
# the customer, then the site name (optional), the street, and the city / postal code. A "MAILING ADDRESS"
# block beside it is never read.
SERVICE_BLOCK_HEADINGS = ("service for", "service to", "service site", "service premise", "service premises")
# A bare heading with the block in the column beneath it ("BILL TO" left, "SERVICE ADDRESS" right): the lines
# under it are the site's name and address, and the bill-to column beside it is never read as the site.
SERVICE_ADDRESS_HEADINGS = ("service address", "service location", "service at", "premises", "premises address",
                            "service premises address")
SERVICE_POINT_LABELS: tuple[tuple[str, ...], ...] = (
    ("service point", "point of service", "meter location", "service point address"),
)
_BRACKETED_STREET = re.compile(r"\((\d+[\w/-]*\s+[^()]{3,})\)")  # "(875 LYELL AVE, ROCHESTER NY)"
_STREET_LINE_RE = re.compile(r"^\d+[\w/-]*\s+\S")
_POSTAL_LINE_RE = re.compile(r"(?:^\d{4,6}\s+\S|\d{4,6}(?:-\d{4})?\s*$)")  # "Tacoma, WA 98421" or "8001 Zürich"
_BLOCK_LINES = 6
_BLOCK_COLUMN_TOLERANCE = 0.02


ACCOUNT_LABELS: tuple[tuple[str, ...], ...] = (
    ("account number", "account no", "account no.", "account #", "acct number", "acct no", "acct no.", "acct. no.",
     "acct #", "acct.", "acct", "customer account", "customer acct", "customer number", "customer no",
     "customer no.", "customer #", "cust no", "cust no.", "cust. no.", "cust #", "client number", "client no",
     "client no.", "billing account", "service account", "account id", "account"),
)
# A meter number is read from a labelled field only. A bare "meter" label also starts "Meter Reading", "Meter
# Charges" and "Meter 1 - Tacoma" (a heading): none of those has a value that looks like an identifier, so they are
# never read. The labels that name the number (without the bare word) are what the other fields' lookups treat as a
# label when they look for their own value in the next cell.
METER_NUMBER_LABELS: tuple[tuple[str, ...], ...] = (
    ("meter number", "meter no", "meter no.", "meter #", "meter id", "meter serial number", "meter serial no",
     "meter serial", "meter nbr", "meter num"),
)
METER_LABELS: tuple[tuple[str, ...], ...] = (METER_NUMBER_LABELS[0] + ("meter",),)
# Only so that a due date next to a statement date is recognised as another label, never read as a value.
DUE_DATE_LABELS: tuple[tuple[str, ...], ...] = (
    ("due date", "payment due date", "payment due", "pay by", "due by", "due on", "amount due by"),
)
# A usage table's meter column ("Meter", "Steam Meter", "Meter No."): not "Hour Meter" (a run-time reading).
_METER_HEADER = re.compile(
    r"(?:(?:steam|gas|electric|electricity|chilled water|hot water|heat|btu|utility|service) )?meter"
    r"(?: (?:number|no|id|#))?")
_RANGE_AFTER_DATE = re.compile(r"\s*(?:[-\u2010-\u2015\u2212]|to\b|through\b|thru\b|until\b)", re.IGNORECASE)
_PHONE = re.compile(r"^\+?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}$|^\+\d[\d\s().-]{8,}$|^\d{3}[\s.-]\d{4}$")
BILL_DATE_LABELS: tuple[tuple[str, ...], ...] = (
    ("statement date", "invoice date", "bill date", "billing date", "date issued", "issue date", "date of issue"),
)
# What a bill calls its own date: the labels the data quality check already knows, an abbreviation, and a report date.
# Never a bare "Date" (a delivery ticket's date is its delivery date) and never a due date.
STATEMENT_DATE_LABELS: tuple[tuple[str, ...], ...] = (BILL_DATE_LABELS[0] + ("stmt date", "stmt. date", "report date"),)
BILL_NUMBER_LABELS: tuple[tuple[str, ...], ...] = (
    ("invoice number", "invoice no", "invoice no.", "invoice #", "statement number", "statement no", "statement no.",
     "statement #", "bill number", "bill no", "bill no.", "invoice id"),
)


_READING_UNITS = frozenset({"kwh", "mwh", "kw", "wh", "therm", "therms", "thm", "thms", "ccf", "mcf", "scf", "cf", "mmbtu",
                            "btu", "kbtu", "mlb", "lb", "lbs", "kg", "gal", "gals", "gallon", "gallons", "l", "liters",
                            "litres", "m3", "m\u00b3", "gj", "hcf"})


def meter_value(value: str) -> str | None:
    """The meter number at the start of ``value`` ("GM-0127764 PREV 40,211 CURR 41,447" gives "GM-0127764"), or None.
    The same guard as an account number: at least 3 characters, a digit, not a date or an amount, and not a phone
    number ("Meter Reader Line: (555) 123-4567")."""

    tokens = value.split()
    if not tokens:
        return None
    first = tokens[0].strip(".,;:()[]")
    if len(first) < 3 or not re.search(r"\d", first) or first.startswith("$") or parse_date(first) is not None:
        return None
    # A reading is not a number: comma grouping, a decimal, or a unit after it ("45,210", "3,701.1", "45210 kWh").
    if re.fullmatch(r"[\d,]*\d[,.]\d[\d,.]*", first) or (len(tokens) > 1 and tokens[1].strip(".,;:()").lower() in _READING_UNITS):
        return None
    if any(_PHONE.match(" ".join(tokens[:n])) for n in (1, 2, 3)):
        return None
    return first


def statement_date_value(value: str) -> tuple[str, str] | None:
    """(printed text, ISO date) when ``value`` starts with a single date. A range ("01/01/2025 - 01/31/2025", a
    service period) is not a statement date, and neither is a date with other words in front of it."""

    hit = parse_date(value)
    if hit is None or value[:hit[1]].strip(" :#-") != "" or _RANGE_AFTER_DATE.match(value[hit[2]:]):
        return None
    return value[hit[1]:hit[2]], hit[0]


_HEAT_NUMBER = r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_HEAT_PER = r"(?P<per>ccf|hcf|mcf|scf|cf|gal(?:lons?)?|short\s+tons?|lbs?)"
# A printed heat content, tried in this order: "THERM FACTOR 1.030", "x 1.0371 therm factor", "1.05 therms per CCF".
_HEAT_PATTERNS = (
    re.compile(rf"\b(?P<kind>therm|btu)\s+factor\b\s*[:=#]?\s*{_HEAT_NUMBER}", re.IGNORECASE),
    re.compile(rf"{_HEAT_NUMBER}\s*(?P<energy>therms?|btus?|mmbtus?)\s*(?:/|per)\s*{_HEAT_PER}\b", re.IGNORECASE),
    re.compile(rf"{_HEAT_NUMBER}\s*(?P<kind>therm|btu)\s+factor\b", re.IGNORECASE),
)
HEAT_CONTENT_FIELD = "heat_content"
HEAT_CONTENT_LABEL = "Heat content"
# What a printed natural gas heat content can be, per the unit it is read in: a number outside it is not a heat content
# (an account number, a rate), and is not read. therm/ccf, Btu/cf, and MMBtu/scf after conversion.
_HEAT_SANE_PER_SCF = (0.0005, 0.002)


def heat_content_value(text: str) -> tuple[str, float, str] | None:
    """The heat content printed in ``text`` as ``(the number as printed, MMBtu per unit, the unit)``, or None.

    "THERM FACTOR 1.030" and "1.05 therms per CCF" are therms per ccf, "Btu factor 1,030" is Btu per cubic foot, and a
    figure with its own "per <unit>" keeps it. A gas volume is given per scf (EPA's unit for natural gas), a liquid
    or a mass per the unit it was printed against. A value outside what a heat content can be is not one."""

    found = heat_content_as_printed(text)
    return found[:3] if found is not None else None


def heat_content_as_printed(text: str) -> tuple[str, float, str, str, str | None] | None:
    """``heat_content_value`` with the two words of the unit as printed: ("1.05", 0.00105, "MMBtu/scf", "therms", "CCF").
    The last is None for a "therm factor" or a "Btu factor", which does not say per what."""

    for pattern in _HEAT_PATTERNS:
        found = pattern.search(text)
        if found is None:
            continue
        printed = found.group("num")
        number = float(printed.replace(",", ""))
        groups = found.groupdict()
        if groups.get("kind"):
            energy, per = ("therm", "ccf") if groups["kind"].lower() == "therm" else ("Btu", "scf")
        else:
            energy = fuel_units.canonical_unit(groups["energy"]) or ""
            per = fuel_units.canonical_unit(re.sub(r"\s+", " ", groups["per"]).lower()) or ""
        try:
            to_unit = "scf" if fuel_units.dimension_of(per) == fuel_units.GAS_VOLUME else per
            value = fuel_units.heat_content_mmbtu_per(number, energy, per, to_unit)
        except fuel_units.UnitError:
            continue
        if to_unit == "scf" and not _HEAT_SANE_PER_SCF[0] <= value <= _HEAT_SANE_PER_SCF[1]:
            continue
        if value <= 0:
            continue
        words = (groups["energy"], " ".join(groups["per"].split())) if not groups.get("kind") else (energy, None)
        return printed, value, f"MMBtu/{to_unit}", *words
    return None


def _plausible_account(value: str) -> bool:
    """An account is an identifier: a few tokens at most, and not a phone number ("Account: call 555-123-4567")."""

    text = value.strip()
    return len(text.split()) <= 3 and _PHONE.match(text) is None


def _looks_like_account(value: str) -> bool:
    """An account number has at least four digits and is mostly digits (letters and dashes only around them)."""

    chars = [c for c in value if c.isalnum()]
    digits = sum(1 for c in chars if c.isdigit())
    return digits >= 4 and digits * 2 >= len(chars)


_EMAIL_HEADING = re.compile(r"\s*(?:subject|re|fw|fwd)\s*:", re.IGNORECASE)  # an email's subject line
SUPPLIER_LABELS: tuple[tuple[str, ...], ...] = (
    ("supplier", "utility", "provider", "vendor", "issued by", "company", "distributor"),
)
FUEL_LABELS: tuple[tuple[str, ...], ...] = (
    ("fuel type", "fuel", "commodity", "product", "service type"),
)
RANGE_PERIOD_LABELS: tuple[tuple[str, ...], ...] = (
    ("service period", "billing period", "service dates", "billing dates", "period of service",
     "usage period", "read period", "statement period", "period"),
)
START_LABELS: tuple[tuple[str, ...], ...] = (
    ("bill start date", "billing start date", "billing period start", "period start date", "service start date",
     "period start", "service start", "start date", "service from", "from date", "from"),
)
END_LABELS: tuple[tuple[str, ...], ...] = (
    ("bill end date", "billing end date", "billing period end", "period end date", "service end date",
     "period end", "service end", "end date", "service to", "through", "to date", "to"),
)
DELIVERY_DATE_LABELS: tuple[tuple[str, ...], ...] = (("delivery date", "date delivered", "delivered on", "fill date"),)
QUANTITY_LABELS: tuple[tuple[str, ...], ...] = (
    ("total usage", "billed usage", "total consumption", "gas used", "net gallons", "gallons delivered",
     "total gallons", "quantity delivered", "litres delivered", "liters delivered", "usage", "consumption",
     "quantity",
     # a gas bill's label-value row that names the billed volume by its unit: "Billed CCF | 1,000"
     "billed ccf", "billed hcf", "billed mcf", "billed volume"),
    # a weighed load: its net weight, never the gross or the tare. Only when nothing states the fuel's own quantity
    ("net weight", "net tons", "net wt", "tons delivered"),
)
DOCUMENT_TITLE_WORDS = ("invoice", "statement", "bill", "ticket", "receipt", "notice", "summary", "report",
                        "usage", "record", "overview", "delivery", "history")
# The last word of a first-line letterhead when nothing else marks it (no larger type)
LETTERHEAD_END_WORDS = frozenset({
    "inc", "llc", "ltd", "limited", "co", "corp", "corporation", "company", "utility", "utilities", "power",
    "energy", "electric", "gas", "water", "department", "authority", "cooperative", "co-op", "district",
    "board"})
ORG_HINTS = (" inc", " llc", " ltd", " co.", " company", " corp", "utilities", " utility", " energy", " gas",
             " fuel", " oil", " propane", " power", " services", " transport")

# --- fuel vocabulary -------------------------------------------------------------------
FUEL_KEYWORDS: tuple[tuple[str, str], ...] = (
    # Biogenic fuels first so "renewable natural gas" / "biodiesel" are not read as fossil.
    # biogas / biodiesel / kerosene are outside the seed's allowed_values and get flagged.
    ("renewable natural gas", "biogas"),
    ("landfill gas", "biogas"),
    ("digester gas", "biogas"),
    ("biogas", "biogas"),
    ("biodiesel", "biodiesel"),
    ("ultra low sulfur diesel", "diesel"),
    ("ulsd", "diesel"),
    ("diesel", "diesel"),
    ("heating oil", "fuel_oil"),
    ("fuel oil", "fuel_oil"),
    ("#2 oil", "fuel_oil"),
    ("no. 2 oil", "fuel_oil"),
    ("residual oil", "fuel_oil"),
    ("distillate", "fuel_oil"),
    ("kerosene", "kerosene"),
    ("propane", "propane"),
    ("lpg", "propane"),
    ("liquefied petroleum gas", "propane"),
    ("hd-5", "propane"),
    ("natural gas", "natural_gas"),
    ("nat gas", "natural_gas"),
    ("gas service", "natural_gas"),
    ("gas supply", "natural_gas"),
    ("gas company", "natural_gas"),
    ("gas utility", "natural_gas"),
    ("gas utilities", "natural_gas"),
    ("gas transport", "natural_gas"),
    ("therm", "natural_gas"),
    ("therms", "natural_gas"),
    ("dekatherm", "natural_gas"),
    ("dekatherms", "natural_gas"),
    # Petroleum coke is its own EPA fuel, never coal.
    ("petroleum coke", "petroleum_coke_solid"),
    ("pet coke", "petroleum_coke_solid"),
    ("pet-coke", "petroleum_coke_solid"),
    ("petcoke", "petroleum_coke_solid"),
    ("anthracite", "coal"),
    ("bituminous", "coal"),
    ("coal", "coal"),
    ("wood pellets", "biomass"),
    ("wood pellet", "biomass"),
    ("wood chips", "biomass"),
    ("firewood", "biomass"),
    ("biomass", "biomass"),
)
# Keywords match whole words only: "therm" does not match "thermostat" or "Thermo Fuel".
_FUEL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])"), fuel) for keyword, fuel in FUEL_KEYWORDS
)
# "Coal 20%, Natural Gas 40%": an electricity fuel-mix disclosure, not a combusted fuel.
_PERCENT_NEAR = re.compile(r"\d\s*%")
# Electricity is Scope 2: a kWh/MWh quantity alone never confirms stationary combustion.
ELECTRIC_UNITS = frozenset({"kWh", "MWh"})

# --- usage tables ----------------------------------------------------------------------
_QTY_EXCLUDE = ("read", "factor", "heat value", "heat content", "price", "rate", "amount", "charge", "cost",
                "$", "days", "multiplier", "pressure", "tax", "total amount", "balance",
                "capacity", "tank", "size", "level", "efficiency",
                "co2", "emission",  # an emissions column is not usage
                " per day", " per month", " per hour", " per week", " per year")  # a rate over time is not usage
# "Meter Read Date", "Meter Reading": a reading or its date, never the id of the meter.
_READ_HEADER = re.compile(r"meter\s+read")
# The headers that name the meter itself: only an id under one of these is tagged a meter (``record_id_kind``).
_METER_ID_HEADERS = ("meter", "meter number", "meter id", "meter #", "meter no")
_ID_HEADERS = ("meter number", "meter id", "meter #", "meter no", "meter", "tank", "invoice", "ticket", "delivery no")
_UNIT_HEADERS = ("unit", "units", "uom", "unit of measure")
_PRODUCT_HEADERS = ("product", "description", "fuel", "commodity", "item")
_START_HEADERS = ("from", "start", "previous read date", "prev read date", "start date", "period start",
                  "cycle start", "service start", "from date",
                  # portal exports: "Bill Start Date", "Billing Period Start", "Service From"
                  "bill start", "bill start date", "billing start", "billing start date", "bill period start",
                  "billing period start", "billing period start date", "period start date", "service start date",
                  "service from", "service from date", "usage start date")
_END_HEADERS = ("to", "end", "current read date", "pres read date", "end date", "period end", "through",
                "cycle end", "service end", "to date",
                "bill end", "bill end date", "billing end", "billing end date", "bill period end",
                "billing period end", "billing period end date", "period end date", "service end date",
                "service to", "service to date", "through date", "usage end date")
_RANGE_HEADERS = ("service period", "period", "billing period", "service dates")
_DATE_HEADERS = ("date", "delivery date", "read date", "invoice date", "date posted", "posting date",
                 "transaction date", "date delivered", "ship date", "date shipped")
_SHIP_DATE_HEADERS = ("ship date", "date shipped")
# A usage table ends at its summary row: "Total", or a yearly roll-up such as "Annual quantity" /
# "Year to date", which would double count the rows above it if read as one more record.
_QUANTITY_WORDS = ("usage", "consumption", "consumed", "delivered", "billed", "used", "issued", "dispensed",
                   "pumped", "added", "fuel", "quantity", "qty", "volume")
_PERIOD_LABEL_HEADERS = ("month", "quarter", "period", "year", "billing month", "billing period", "reporting year",
                         "calendar year", "reporting period")  # not "fiscal year": its start month is the company's
_PER_HUNDRED_RE = re.compile(r"/\s*\d+\s*[a-z]+")
# A "Description" column is the product column only when no column is headed by the fuel itself.
_GENERIC_PRODUCT_HEADERS = ("description", "item")
_FUEL_PRODUCT_HEADERS = ("fuel", "fuel type", "fuel grade", "grade", "product", "commodity")
_TOTAL_ROW_WORDS = ("total", "totals", "subtotal", "grand total", "annual", "year to date", "ytd", "year total")
# A label cell that is only a total: "STATEMENT TOTAL", "Grand total", "Total", "Summary by product". It sits in
# whichever column the statement puts it (often not the first), so any cell of a row that is just this label marks
# the row as a total, never a transaction.
_TOTAL_LABEL_CELL_RE = re.compile(
    r"(?:(?:statement|grand|sub-?|account|invoice|fleet|period|quarter(?:ly)?|monthly|annual|overall|card)\s*)?"
    r"totals?(?:\s+(?:gallons?|litres?|liters?|usage|quantity|volume|fuel))?\s*:?"
    r"|summary(?:\s+by\s+\w+)?\s*:?")
_QUARTER_WORD = (r"(?:q\s?[1-4]|[1-4]\s?q|(?:quarter|qtr\.?)\s*[1-4]|[1-4](?:st|nd|rd|th)\s+(?:quarter|qtr\.?)"
                 r"|(?:first|second|third|fourth)\s+(?:quarter|qtr\.?)|h\s?[12]|[12]\s?h|(?:first|second)\s+half"
                 r"|(?:1st|2nd)\s+half)(?:\s*[-,/]?\s*(?:fy|cy)?\s*(?:19|20)?\d{2})?")
# "Q1 total", "Q2 subtotal", "Total Q1", "Quarter 1 - subtotal", "H1 total": a quarter's (or half's) total line inside a
# table of months. It restates the months above it and is never a reading, nor the end of the table.
QUARTER_TOTAL_RE = re.compile(
    rf"^\W*(?:{_QUARTER_WORD}\s*[-:–—]?\s*(?:sub-?\s?totals?|totals?)|(?:sub-?\s?totals?|totals?)\s*(?:for\s+|of\s+)?[-:–—]?\s*"
    rf"{_QUARTER_WORD})\W*$", re.I)
_TOTAL_WORD_IN_LABEL_RE = re.compile(r"\b(?:sub-?)?totals?\s*(?:\([^)]*\))?\s*:?$")  # ends in total: "Total kWh" is a usage row
# In a run log, a carried-forward line (no date) repeats figures already counted: it is skipped and the table
# goes on. Whole phrases only: a meter "BAL 7" or a run called "Balance test" is a real line.
_CARRIED_ROW_PHRASES = ("b/f", "c/f", "brought forward", "carried forward", "opening balance", "closing balance",
                        "balance b/f", "balance c/f")

# A generator run log: one line per run, with the hours it ran and the fuel added afterwards. It names no
# fuel in its columns, so the fuel is left for the reviewer rather than guessed.
_RUN_HOURS_RE = re.compile(r"\b(?:run(?:ning)?\s*(?:hours|hrs|time)|hours\s+run|runtime)\b")
_FUEL_ADDED_RE = re.compile(
    r"\b(?:gal(?:lon)?s?|lit(?:re|er)s?|fuel)\s*(?:added|refilled|filled|put in)\b"
    r"|\b(?:added|refill(?:ed)?)\s*\(?(?:gal(?:lon)?s?|lit(?:re|er)s?)\b"
)
# A "used" column counts only when its whole header is a plain one, with nothing but a unit beside the words.
_UNITS = r"(?:gal(?:lon)?s?|l|lit(?:re|er)s?|ccf|mcf|scf|therms?|mmbtu)"
_FUEL_USED_RE = re.compile(
    rf"(?:(?:fuel|diesel|propane|gasoline|natural gas|gas|fuel oil|heating oil)|(?:gal(?:lon)?s?|lit(?:re|er)s?))"
    rf" (?:used|consumed|burned)(?: ?\({_UNITS}\)|,? {_UNITS})?")
# Another column that could be the quantity.
_OTHER_QUANTITY_RE = re.compile(
    r"\b(?:gal(?:lon)?s?|lit(?:re|er)s?|l|ccf|mcf|scf|therms?|mmbtu|dth|m3|kg|lbs?|quantity|qty|usage|volume|amount|"
    r"consumption)\b"
    r"|\b(?:fuel|diesel|propane)\s+(?:metered|delivered)\b|\btotal\s+(?:fuel|diesel|propane)\b|\brefill|\bdeliver"
    r"|\brefrigerant")
# Beside a Unit column any column of numbers could be one, so only these may stand beside the used column there.
_UNIT_HEADER_RE = re.compile(r"(?:unit|units|uom|unit of measure)")
_NO_QUANTITY_HEADER_RE = re.compile(
    r"date|time|run (?:hours|time)|runtime.*|hour meter.*|fuel|fuel type|generator(?: id)?|equipment(?: id)?|location|"
    r"site|reason.*|notes?|comments?|operator|type|id")
# A level, a before/after reading or a stock figure is not fuel added.
_NOT_ADDED_RE = re.compile(r"\b(?:level|before|after|on hand|remaining|balance|capacity|start|end|opening|closing)\b")
# What a run log is about, and what rules it out: a vehicle, a machine or a fleet is not a standby generator.
_RUN_LOG_STATIONARY_RE = re.compile(
    r"\b(?:generators?|gensets?|standby|day tank|boilers?|furnaces?|fire pump|emergency power|emergency gen|"
    r"dg set)\b|\bgen(?:[- ]?\d|\s+set\b|erator)")
_RUN_LOG_MOBILE_RE = re.compile(
    r"\b(?:vehicles?|fleet|odometer|miles?|mileage|mpg|telematics|excavators?|loaders?|bulldozers?|backhoes?|"
    r"forklifts?|tractors?|trucks?|cranes?|fuel card|skid steers?|dozers?|graders?|pickups?|vans?|rentals?|"
    r"light towers?|compressors?)\b")

_MONTHS = {
    m: i
    for i, names in enumerate(
        (
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
            ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
            ("oct", "october"), ("nov", "november"), ("dec", "december"),
        ),
        start=1,
    )
    for m in names
}
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
_MONTHS_BUT_MAY = "|".join(name for name in sorted(_MONTHS, key=len, reverse=True) if name != "may")
# How a line without geometry splits into parts (tabs, 2+ spaces, pipes); the source pane
# splits lines the same way (frontend utils/sourceAnchor.ts).
_LINE_PARTS_RE = re.compile(r"\t+|\s{2,}|\s*\|\s*")
_CSV_BLOCK_PREFIX = "csv_parser-"

_DATE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})"),
    re.compile(r"(?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4}|\d{2})(?!\d)"),
    # 02-17-25 / 02-17-2025 - dashes between month, day and year, read like the slash form (month first unless the
    # document is day-first or the first number cannot be a month)
    re.compile(r"(?<![\d-])(?P<us>)(?P<m>\d{1,2})-(?P<d>\d{1,2})-(?P<y>\d{4}|\d{2})(?![\d-])"),
    re.compile(rf"(?P<mon>{_MONTH_RE})\.?\s+(?P<d>\d{{1,2}}),?\s+(?P<y>\d{{4}})", re.IGNORECASE),
    re.compile(rf"(?P<d>\d{{1,2}})[\s-](?P<mon>{_MONTH_RE})\.?[\s-],?(?P<y>\d{{4}}|\d{{2}})(?!\d)", re.IGNORECASE),
    # 14.03.2026 - dotted dates are day-first wherever they are used
    re.compile(r"(?<![\d.])(?P<d>\d{1,2})\.(?P<m>\d{1,2})\.(?P<y>\d{4}|\d{2})(?![\d.])"),
    # Jan-2025 - a month column in a monthly log: the first day of that month
    re.compile(rf"(?<![\w-])(?P<mon>{_MONTH_RE})-(?P<y>\d{{4}})(?![\w-])", re.IGNORECASE),
)
# "October 1 - 31, 2025", "Oct 1 \u2013 31, 2025", "September 28 - October 27, 2025", "Dec 16 - Jan 15, 2026",
# "March 1 to March 31, 2025":
# a range whose first date has no year of its own. The year is the end date's; a first month after the
# last month ("Dec 16 - Jan 15") is the year before. English month names only: another language's
# names do not match, so such a range simply is not read.
_SHORT_RANGE_RE = re.compile(
    rf"(?<![\w])(?P<m1>{_MONTH_RE})\.?\s+(?P<d1>\d{{1,2}})(?:\s*[-\u2013\u2014]\s*|\s+(?:to|through|thru)\s+)"
    rf"(?:(?P<m2>{_MONTH_RE})\.?\s+)?(?P<d2>\d{{1,2}}),?\s+(?P<y>\d{{4}})(?!\d)", re.IGNORECASE)
_NUMBER_RE = re.compile(
    r"(?P<open>\()?(?:(?<![A-Za-z0-9])(?P<sign>-))?(?<![\w.,])"
    r"(?P<num>\d{1,3}(?:[,.]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
    r"(?!\d)(?P<close>\))?(?P<trail>-(?![\w\d])|\s?CR\b)?"
)
# A cell that is only a number written with a space (or no-break / narrow no-break space) as the thousands mark,
# the European/French/Canadian way: "186 420", "1 234 567", "186 420,5", "(186 420)", "186 420 CR", "186 420 gal".
# The first group is 1-3 digits with no leading zero and every later group is exactly 3, so "1 23", "12 3456"
# and "012 345" are not grouped. Only the whole text may be the number (optionally with a sign, a currency mark,
# a trailing credit mark and one unit word): "Meter 12 345 kWh" or "Units 2 100 120" is not one number.
_SPACE_GROUPED_RE = re.compile(
    r"\s*(?P<open>\()?\s*(?P<sign>-)?\s*[$\u20ac\u00a3]?\s*"
    r"(?P<num>[1-9]\d{0,2}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?)"
    r"(?![\d.,])\s*(?P<close>\))?(?P<trail>-|\s?CR\b)?"
    r"(?:\s*(?P<unit>[A-Za-z\u00b5][A-Za-z\u00b3\u00b2/.\u00b5]{0,11}))?\s*",
)
_EXPORTED_FROM_RE = re.compile(
    r"\bexported (?:from|by)\s+(.+?)(?:\s+(?:business |customer |online |web )?(?:portal|account|website)\b|\s+on\s|\s+\d{1,2}/\d{1,2}/\d{2,4}|$)",
    re.IGNORECASE)
# A footer that names the organisation behind a portal export: "Data exported 07/08/2025 from Sierra Basin Energy Co.
# MyAccount portal." or "\u00a9 2025 Sierra Basin Energy Co. All rights reserved". A lower candidate than the letterhead.
_FOOTER_EXPORT_RE = re.compile(
    r"\bexported(?:\s+(?:on\s+)?\d{1,2}[/.]\d{1,2}[/.]\d{2,4})?\s+(?:from|by)\s+(.+?)"
    r"(?:\s+(?:my\s?account|(?:business |customer |online |web )?(?:portal|account|website))\b|\s+on\s|\.\s|$)",
    re.IGNORECASE)
_FOOTER_COPYRIGHT_RE = re.compile(r"\u00a9\s*(?:\d{4}(?:\s*[-\u2013]\s*\d{4})?\s+)?(.+?)(?:\.?\s+all rights\b|\s*[|\u00b7]|$)",
                                 re.IGNORECASE)
# An email's header lines (the body that follows holds the bill's own letterhead).
# A line that credits the software behind a portal or a bill, and the vendors known to be behind them: "Powered by Itron",
# "\u00a9 Oracle Utilities". Never the supplier.
_VENDOR_LINE = re.compile(
    r"\b(?:powered by|built by|developed by|software|platform|cloud|technologies|systems)\b"
    r"|\b(?:oracle|itron|sap|opower|bidgely|zuora|hansen|landis)\b", re.IGNORECASE)
_FORWARDED = re.compile(r"\bfwd?:|forwarded message|original message", re.IGNORECASE)
# A line one of these labels opens names a party (or a place) of the bill, never the issuer's letterhead
_PARTY_LINE = re.compile(
    r"\s*(?:customer|client|bill(?:ed)? to|sold to|ship(?:ped)? to|service (?:for|to|address|location)|rental site|"
    r"site|attn|attention|prepared for|account (?:name|holder))\s*:", re.IGNORECASE)
# "Prepared for Juniper Ridge Foods LLC", "Bill to ...", "Sold to ...", "Customer name ...", "Customer: ...": the line
# names the customer, never the supplier, with or without a colon. A bare "Customer" needs one ("Customer Choice Energy"
# is a company).
_CUSTOMER_LINE = re.compile(
    r"\s*(?:(?:prepared for|bill(?:ed)? to|sold to|customer name)\b\s*(?::|\s[-\u2013\u2014]\s)?|customer\s*(?::|\s[-\u2013\u2014]\s))"
    r"\s*(?P<name>\S.*)", re.IGNORECASE)
# "Acme Equipment Hire - Customer Fuel Report": the issuer, a dash, then what kind of document it is
_REPORT_TITLE = re.compile(r"\s[-\u2013\u2014]\s.*\b(?:report|statement|invoice|bill|summary)\b", re.IGNORECASE)
_GREETING = re.compile(r"\s*(?:hello|dear|hi|hey|good (?:morning|afternoon|evening))\b", re.IGNORECASE)
_MAIL_HEADER = re.compile(r"\s*(?:from|to|cc|bcc|sent|date|subject|reply-to|return-path)\s*:", re.IGNORECASE)
_SLASH_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})(?!\d)")


# =========================================================================================
# Layout model
# =========================================================================================
# Where each reference id first appears in a parser output's references (as a scan from the top finds it). A large
# workbook has hundreds of thousands of references and a candidate per value: finding each by a scan made a
# 25,000-row export take about an hour (RD-2). Only positions are kept, never the output; the index belongs to one
# list (its identity, length and end items), and every hit is checked against the list in hand.
_REFERENCE_INDEX: dict[str, Any] = {"of": None, "positions": {}}


def _first_reference(parser_output: dict, reference_id: Any) -> dict | None:
    references = parser_output.get("source_references", []) or []
    if not isinstance(reference_id, str):  # not what the parsers give: a plain scan, as before
        return next((r for r in references if isinstance(r, dict) and r.get("source_reference_id") == reference_id),
                    None)
    of = (id(references), len(references), id(references[0]) if references else 0,
          id(references[-1]) if references else 0)
    if _REFERENCE_INDEX["of"] != of:
        positions: dict[str, int] = {}
        for index, reference in enumerate(references):
            key = reference.get("source_reference_id") if isinstance(reference, dict) else None
            if isinstance(key, str) and key not in positions:
                positions[key] = index
        _REFERENCE_INDEX.update(of=of, positions=positions)
    position = _REFERENCE_INDEX["positions"].get(reference_id)
    if position is None:
        return None
    found = references[position]
    if isinstance(found, dict) and found.get("source_reference_id") == reference_id:
        return found
    _REFERENCE_INDEX["of"] = None  # the list changed under the index: scan, and index again next time
    return next((r for r in references if isinstance(r, dict) and r.get("source_reference_id") == reference_id), None)


def _column_letters(column: int) -> str:
    letters = ""
    while column > 0:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


@dataclass
class Cell:
    text: str
    page: int | None
    box: dict[str, float] | None  # parser box {left, top, width, height}
    block_id: str | None
    source_reference_id: str | None
    confidence: float | None
    order: int
    column: int | None = None  # spreadsheet column (A = 1), when the cell came from a sheet
    # Lines without geometry (CSV rows, Word/text lines): which part of the line this cell is
    # (1 = first), so the source pane can mark the exact spot. For a CSV row it is the column.
    part: int | None = None
    # The line as the parser gave it, before runs of spaces were collapsed (boxed lines only)
    raw_text: str | None = None
    # A CSV row's own cells as the CSV parser read them (a value may hold " | " or a line break); None for anything else
    csv_cells: tuple[str, ...] | None = None

    @property
    def left(self) -> float:
        return self.box["left"] if self.box else 0.0

    @property
    def right(self) -> float:
        return self.box["left"] + self.box["width"] if self.box else 0.0

    @property
    def center_y(self) -> float:
        return self.box["top"] + self.box["height"] / 2 if self.box else 0.0

    @property
    def height(self) -> float:
        return self.box["height"] if self.box else 0.0


@dataclass
class Row:
    cells: list[Cell]
    page: int | None
    index: int = 0
    sheet: str | None = None  # the worksheet a spreadsheet row is on (None for every other source)
    sheet_row: int | None = None  # its row number on that sheet (a blank row is a gap between two numbers)
    hidden: bool = False  # a spreadsheet row the sheet hides (or a filter hides): the client did not see it
    delimiter: str | None = None  # a CSV/TSV row: the file's field separator when it is not a comma

    @property
    def text(self) -> str:
        return "  ".join(cell.text for cell in self.cells)

    @property
    def top(self) -> float:
        return min((c.box["top"] for c in self.cells if c.box), default=0.0)


@dataclass
class Located:
    """A value plus where it came from."""

    raw: str
    cells: list[Cell]  # value cell(s): bounding box + block ids
    row: Row | None
    confidence: float
    label_cell: Cell | None = None
    context: str | None = None  # snippet override
    last_resort: bool = False  # the bill's customer, taken as the facility only because nothing else was named


@dataclass
class UsageRecord:
    quantity: Located
    unit_raw: str | None
    unit_located: Located | None
    hint: str | None
    start: Located | None = None
    end: Located | None = None
    fuel: Located | None = None
    table_header: int | None = None  # table lines: the row index of the table's header
    fuel_empty: bool = False  # the table's fuel column is empty on this line: no other line's fuel is taken
    fuel_stated: Located | None = None  # ... unless the document states it (heading, caption, quantity header)
    extra: dict[str, Located] = field(default_factory=dict)  # subclass EXTRA_COLUMNS values
    energy: str | None = None  # thermal bills: the energy type told from this line (steam / hot_water / chilled_water)
    quantity_header: str | None = None  # table lines: the header of the quantity's own column (not the whole header row)
    hint_kind: str | None = None  # "meter" when ``hint`` came from a meter column, "other" for an invoice, ticket or tank id
    total_check: str | None = None  # a statement of account whose total differs from its invoices': kept, and flagged
    unit_note: str | None = None  # the unit came from a note on the sheet: "applied", or "not_fit" when it cannot fit the fuel
    id_length_differs: bool = False  # its id is the previous meter's number plus one in more digits: flagged for review
    unit_conflict: bool = False  # a unit line and the super-header state different units: neither is taken
    super_unit: Located | None = None  # the unit stated by the header cell above the quantity header (a two-row header)
    doc_unit: str | None = None  # its unit came from a unit line of the sheet or page: "applied", or "not_fit" (none taken)
    estimated: bool = False  # a table whose quantity header says estimate(d): read, flagged
    fuel_column_missing: bool = False  # side-by-side fuel columns and none names this row's fuel: today's pick, flagged
    weight_unsure: bool = False  # a weight that may not be the row's total (``_unsure_weights``, ``_check_weights``)
    holds: tuple[str, ...] = ()  # further flags of this record's quantity, each for a person to clear
    summed_tou: bool = False  # its quantity is the sum of on-peak/off-peak columns (no total column): flagged
    planned: bool = False  # a 3+ column table whose quantity header says budget/ordered/planned/forecast: read, flagged
    header_unit_not_fit: bool = False  # its own unit (column header or cell) cannot be this fuel's: flagged, not changed
    double_count: str | None = None  # a sheet's line that another sheet may repeat: kept, flagged possible_double_count
    layout_wide: bool = False  # read by table_layout from a table with several quantity columns, or a pivot or long format
    net_generation: bool = False  # read from a "Net usage" line only: energy net of on-site generation, flagged
    quantity_cell: bool = False  # its quantity was read from a cell known to hold a quantity: a space-grouped "1 250" is one number
    may_be_summary: bool = False  # it adds up the rows above and has no date or meter of its own: kept, flagged
    sign_ambiguous: bool = False  # a hyphen glued to the number was taken for a separator, not a minus sign: flagged for review
    # A dated table row whose quantity is blank or unreadable: its quantity stays empty. Such rows are not in the
    # readers' lists (no rule that adds, compares or dedupes figures sees them); each hangs off the row read beside it.
    no_quantity: bool = False
    blank_before: tuple["UsageRecord", ...] = ()
    blank_after: tuple["UsageRecord", ...] = ()


def with_blank_rows(records: Sequence[Any]) -> list[Any]:
    """The records in table order, each with the rows beside it that had no quantity."""

    return [r for record in records
            for r in ((record,) if record is None else (*record.blank_before, record, *record.blank_after))]


# A quantity cell that is no one figure: digits broken by spaces that do not group thousands ("1,2 34"), or a
# pointer elsewhere ("see note 3"). Read as a number it would be a guess.
_BROKEN_FIGURE_RE = re.compile(r"\s*[\d.,]+(?:\s+[\d.,]+)+\s*")
_POINTER_RE = re.compile(r"\s*(?:see|refer)\b", re.IGNORECASE)
# A dated line under a table that is about money ("Payment received", "Late fee"), not a reading with its quantity left out.
_MONEY_LINE_RE = re.compile(r"\b(?:payments?|paid|balance|amount due|total due|credits?|adjust\w*|fees?|late|"
                            r"refunds?|deposits?|interest|tax(?:es)?)\b", re.IGNORECASE)
_NEXT_PERIOD_DAYS = 100  # a last row with no quantity is the table's own when it is no more than a quarter on


def _no_figure(cell: Cell | None) -> bool:
    return cell is None or cell.text.strip().lower() in (*_BLANK_PART, "n/a", "na", "tbd")


def _decimal_places(text: str) -> int:
    return len(text.strip().rsplit(".", 1)[1]) if re.search(r"\.\d", text) else 0


class _MetersRead:
    """What the meters of a table's records so far look like, kept as each record is added."""

    def __init__(self) -> None:
        self.shapes: set[tuple] = set()
        self.unflagged_shapes: set[tuple] = set()  # of meters not themselves read as a wider next number
        self.keys: set[str] = set()
        self.flagged_keys: set[str] = set()
        self.last_hint: str | None = None
        self.most_places = 0  # the finest usage figure read

    def add(self, record: "UsageRecord") -> None:
        self.most_places = max(self.most_places, _decimal_places(record.quantity.raw))
        if not record.hint:
            return
        self.last_hint = record.hint
        shape = StationaryCombustionExtractor._id_shape(record.hint)
        key = StationaryCombustionExtractor._meter_key(record.hint)
        self.shapes.add(shape)
        self.keys.add(key)
        if record.id_length_differs:
            self.flagged_keys.add(key)
        else:
            self.unflagged_shapes.add(shape)


class _TableShape:
    """What the rows read so far look like. Once a row with no quantity has been passed over, reading goes on only to
    rows that look the same: a caption, another table, last year's rows or a yearly figure ends it, as a blank did."""

    def __init__(self) -> None:
        self.cells: dict[int, str] | None = None  # column -> "date" or "text", as every row so far fills it
        self.words: set[str] = set()  # their text cells
        self.spans: dict[tuple[str, ...], list[tuple[str, str]]] = {}  # the periods each site or meter already has
        self.starts: list[str] = []  # the first day of each row, in file order
        self.fuel_named = True  # every row's fuel cell names a fuel
        self.unseen: list[dict[int, Cell]] = []  # rows read and not yet added: a table with no blank never needs them
        self.ahead = (0, False)  # the last look ahead: where it stopped, and whether a quantity was found there

    def copy(self) -> _TableShape:
        other = _TableShape()
        other.__dict__.update(self.__dict__)
        other.words, other.starts = set(self.words), list(self.starts)
        other.spans = {k: list(v) for k, v in self.spans.items()}
        return other

    def descending(self) -> bool:
        return len(self.starts) > 1 and self.starts[1] < self.starts[0]


def _kind(text: str) -> str:
    text = text.strip()
    if parse_date(text) is not None or _whole_month(text):
        return "date"
    return "number" if parse_number(text) is not None else "text"


def _only_a_date(text: str) -> tuple[str, str] | None:
    """(first day, last day) when the cell holds nothing but a date, a month or a range of two dates."""

    text = text.strip()
    if month := _whole_month(text):
        return month[0], month[1]
    short = _SHORT_RANGE_RE.fullmatch(text)
    if short is not None:
        return _short_range(short)
    found: list[str] = []
    for part in re.split(r"\s+(?:to|through|thru|-)\s+|\s*[–—]\s*", text, flags=re.IGNORECASE):
        part = re.sub(r"[ T]00:00(?::00)?$", "", part.strip())
        hit = parse_date(part)
        if hit is None or hit[1] != 0 or hit[2] != len(part):
            return None
        found.append(hit[0])
    return (found[0], found[-1]) if len(found) <= 2 else None


@dataclass
class ExtractionOutcome:
    candidates: list[dict]
    halt_reason: dict[str, str] | None = None
    records: int = 0
    notes: list[str] = field(default_factory=list)
    # True only for a halt that means "this layout was not recognised / no quantity found". AI-first may read such a
    # document; every other halt (a deliberate hold, steam, mixed fuels, no text) stays closed.
    ai_may_read: bool = False

    def __post_init__(self) -> None:
        # A display-only field the bill does not print is left out, not kept as a missing placeholder.
        self.candidates = [c for c in self.candidates if not (
            c.get("field_name") in DISPLAY_ONLY_FIELDS and c.get("raw_value") is None
            and c.get("normalized_value") is None)]


def _blank_dates(text: str) -> str:
    for pattern in _DATE_PATTERNS:
        text = pattern.sub(" ", text)
    return text


# Words in the label above or beside a date that say it is not the service period.
_NOT_A_SERVICE_PERIOD = ("next", "due", "pay by", "statement", "bill date", "billing date", "issued")
_RANGE_SEPARATOR = re.compile(r"^\s*(?:[-\u2013\u2014]|to|through)\s*", re.IGNORECASE)


def _only_a_date_range(text: str) -> bool:
    """Whether ``text`` is exactly a date, a dash (or "to", "through") and a date, 20 to 100 days long. The
    first date may leave its year to the second ("October 1 - 31, 2025"). Anything else in it, two dates with
    no dash between them included, is not a range."""

    if _SHORT_RANGE_RE.fullmatch(text):
        dates = parse_dates(text)
    elif (first := parse_date(text)) is not None and first[1] == 0 and (gap := _RANGE_SEPARATOR.match(text[first[2]:])):
        tail = text[first[2] + gap.end():]
        second = parse_date(tail)
        if second is None or second[1] != 0 or tail[second[2]:].strip():
            return False
        dates = [first[0], second[0]]
    else:
        return False
    return len(dates) == 2 and 20 <= (date.fromisoformat(dates[1]) - date.fromisoformat(dates[0])).days <= 100


def _labelled_as(rows: Sequence[Row], cell: Cell, words: Sequence[str]) -> bool:
    """Whether the text directly above ``cell`` or just to its left contains one of ``words`` (a label such
    as "Next scheduled meter read" or "Current reading"). Cells without geometry have no neighbours."""

    box = cell.box
    if box is None:
        return False
    above: tuple[float, str] | None = None
    left: tuple[float, str] | None = None
    for row in rows:
        if row.page != cell.page:
            continue
        for other in row.cells:
            if other is cell or other.box is None:
                continue
            bottom = other.box["top"] + other.box["height"]
            rise = box["top"] - bottom
            if -0.005 <= rise <= max(cell.height, 0.03) and other.left < cell.right and other.right > cell.left:
                if above is None or rise < above[0]:
                    above = (rise, other.text)
            beside = cell.left - other.right
            if -0.005 <= beside <= 0.15 and abs(other.center_y - cell.center_y) <= max(cell.height, other.height) / 2:
                if left is None or beside < left[0]:
                    left = (beside, other.text)
    return any(_has_word(found[1], word) for found in (above, left) if found for word in words)


def _names_a_month(text: str) -> bool:
    """Whether ``text`` names a month. "May" counts only beside a day number or a year ("you may pay online" is
    a sentence)."""

    if re.search(rf"\b(?:{_MONTHS_BUT_MAY})\b", text, re.IGNORECASE):
        return True
    return re.search(r"\bmay\s+\d{1,2}\b|\b\d{1,2}\s+may\b|\bmay,?\s+(?:19|20)\d{2}\b", text, re.IGNORECASE) is not None


def _has_word(text: str, word: str) -> bool:
    """Whether ``word`` is in ``text`` as a whole word or phrase ("rate" is not in "Corporate"), ignoring a
    parenthesis that holds a number: "Your usage (31 days)" is a heading about usage, "Days in period" is about
    days. A parenthesis with only words in it ("Same month (last year)", "Tank (capacity)") says what the
    figure is, so it counts. A word with no letter or digit in it ("$") is looked for as it is."""

    low = re.sub(r"\([^)]*\d[^)]*\)", " ", text.lower())
    if not any(char.isalnum() for char in word):
        return word in low
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", low) is not None


def _third_band_floor(heights: Sequence[float]) -> float | None:
    """The smallest text height among the three tallest sizes on a page, where heights within 10% of the tallest
    of their size are one size (OCR reports a size as 0.0599, 0.0601 and 0.0602)."""

    bands: list[float] = []  # the smallest height of each band, tallest band first
    top = 0.0
    for height in sorted(set(heights), reverse=True):
        if bands and height >= 0.9 * top:
            bands[-1] = height
            continue
        bands.append(height)
        top = height
        if len(bands) > 3:
            bands.pop()
            break
    return bands[-1] if bands else None


_LEGAL_SUFFIXES = frozenset({"inc", "incorporated", "llc", "co", "company", "corp", "corporation", "ltd", "limited",
                             "gmbh", "ag", "sa", "plc"})
_UTILITY_WORDS = frozenset({"gas", "energy", "electric", "electricity", "power", "utility", "utilities", "water", "fuel",
                            "fuels", "propane", "oil", "petroleum", "heating", "cooperative", "coop", "authority",
                            "district", "light", "natural", "steam"})
# What a supplier's name ends in. A name that ends in anything else on a Remit To line is a person, a bank or a
# department, not the company.
_ORGANISATION_WORDS = frozenset({"co", "company", "inc", "llc", "ltd", "corp", "corporation", "energy", "gas", "power",
                                 "utilities", "utility", "electric", "district", "authority", "cooperative"})
_NOT_A_PAYEE = re.compile(
    r"\b(?:c/o|attn|dept|department|cent(?:er|re)|processing|payments?|lock\s?box|bank|n\.?a\.?|services?|billing|"
    r"remittance|p\.?\s?o\.?\s*box)(?!\w)", re.IGNORECASE)


def _company_words(name: str) -> list[str]:
    """A company name as comparable words: lower case, no punctuation, bracketed text or branch after a spaced
    dash ("Northgate Provisions Inc - Plant 4"), and no legal suffix (Inc, LLC, Co, Corp, Ltd...)."""

    low = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", re.split(r"\s+[-\u2013\u2014]\s+", name.casefold())[0])
    return [word for word in re.sub(r"[\W_]+", " ", low).split() if word not in _LEGAL_SUFFIXES]


def _same_company(first: str, second: str) -> bool:
    """Whether two names are one company: equal as words once case, punctuation, legal suffixes, brackets and a
    branch after a dash are gone ("Northgate Provisions Inc - Plant 4" and "NORTHGATE PROVISIONS INC"). "Sierra Basin
    Co" and "Sierra Basin Foods Inc", or "City of Lodi" and "City of Lodi Utilities", are two companies."""

    a, b = _company_words(first), _company_words(second)
    return bool(a) and a == b


def _names_a_utility(name: str) -> bool:
    return any(word in _UTILITY_WORDS for word in _company_words(name))


def _is_customer(name: str, customers: Sequence[str]) -> bool:
    """Whether ``name`` (a letterhead or a payee; a labelled supplier is only compared with ``_same_company``) is
    one of the customers or the customer's parent: the same company, one name starting with the other (the
    shorter has two words or more), the same first two words, or the same first word (four letters or more) in a
    name that says nothing about being a utility."""

    words = _company_words(name)
    for customer in customers:
        theirs = _company_words(customer)
        if _same_company(name, customer):
            return True
        short, long = sorted((words, theirs), key=len)
        if len(short) >= 2 and long[:len(short)] == short:  # "NORTHGATE ENERGY PARTNERS FRESNO CO" is the customer's
            return True
        if len(words) >= 2 and len(theirs) >= 2 and words[:2] == theirs[:2] and not _names_a_utility(name):
            return True
        if words and theirs and words[0] == theirs[0] and len(words[0]) >= 4 and not _names_a_utility(name):
            return True
    return False


# What a bill prints beside a label that is not a place: a meter or piece of equipment ("Steam Meter", "Electric Meter 2",
# "Meter No."), a commodity or rate line ("Electric Service", "Natural Gas", "Rate Schedule LGS-3"), a section heading
# ("Billing Details"). Matched on the whole value, so a site that merely contains one of the words ("Meter Street Plant")
# is still a site. No two choices match the same word, so a long hostile value cannot make it slow.
_NOT_A_SITE = re.compile(
    r"^(?:"
    r"(?:(?:steam|gas|electric(?:ity)?|water|chilled water|hot water|heat|btu|utility|service|demand|generator|equipment|"
    r"boiler|main|sub|net|check|solar|primary|secondary|totali[sz]er|revenue)\s+)*meters?(?:\s+(?:no|number|nbr|num|id|#\s*\w+|[a-z]{0,3}-?\d[\w-]*))*"
    r"|(?:rate|tariff|billing|service|account|usage|consumption|charges?)\s+(?:schedule|class|code|summary|details?|history|"
    r"information|period|type|plan|rider)(?:\s.*)?"
    r"|(?:electric(?:ity)?|natural gas|gas|steam|chilled water|hot water|water|propane|diesel|fuel oil)"
    r"(?:\s+(?:service|charges?|usage|consumption|statement|bill|supply|delivery))?"
    r"|(?:billing|account|statement|service|customer|usage|payment|contact)\s+(?:details?|summary|information|info)"
    r")$", re.IGNORECASE)


def _is_a_site_name(value: str) -> bool:
    """Whether a value read where a site is expected can be one: it has letters and is not a meter, a commodity,
    a rate or a heading (``_NOT_A_SITE``). The name before any address ("Riverside Plant, 410 Mill Road") is judged."""

    name = " ".join(value.split()).strip(" :;,.")
    head = name.split(",")[0].strip(" :;,.")
    if _is_gas_name(name):
        return False
    return _has_letters(value) and not _NOT_A_SITE.match(head) and not _NOT_A_SITE.match(name)


# A run log's "Location" column names a site only when its cell ends in a word for one ("Missoula Plant") and says
# nothing of a place inside one ("North pad", "Roof", "Boiler plant", "Building 3 basement").
_SITE_NAME_END = re.compile(
    r"\S.*\b(?:plant|works|facility|campus|depot|warehouse|mill|refinery|terminal|cent(?:er|re)|factory|foundry)(?: \d+)?")
_INSIDE_A_SITE = re.compile(
    r"\b(?:rooms?|roof\w*|basement|floor|level|pad|yard|bay|lot|area|building|bldg|wing|shed|dock|tank|house|"
    r"boiler|chiller|central|utility|power|pump\w*|compressor|generator|cooling|mechanical|maintenance|water|wastewater|"
    r"treatment|pilot|data|north|south|east|west|main|the|at|near|behind|by|outside|inside)\b")


def _is_site_of_a_run(value: str) -> bool:
    name = " ".join(value.split(",")[0].split()).strip(" .;:").casefold()
    return bool(_SITE_NAME_END.fullmatch(name)) and not _INSIDE_A_SITE.search(name) and _is_a_site_name(value)


def _has_letters(value: str) -> bool:
    return bool(re.search(r"[^\W\d_]{2}", value))


def _name_key(text: str) -> str:
    """A name compared ignoring case, punctuation and spacing."""

    return " ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())


def _is_attention_line(text: str) -> bool:
    return bool(re.match(r"^(attn|attention|c/o|care of)\b", text.strip(), re.I))


_REGION_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR "
    "PA RI SC SD TN TX UT VT VA WA WV WI WY PR GU VI AB BC MB NB NL NS NT NU ON PE QC SK YT".split())
_CITY_STATE_ZIP = re.compile(r"^(?P<city>[^\d,]+),\s*(?P<region>[A-Z]{2})(?:\s+(?:\d{5}(?:-\d{4})?|[A-Z]\d[A-Z] ?\d[A-Z]\d))?\s*$")
_HAS_POSTAL = re.compile(r"(?:\d{5}(?:-\d{4})?|[A-Z]\d[A-Z] ?\d[A-Z]\d)\s*$")
_LEGAL_SUFFIX = re.compile(r"\b(?:lp|llp|llc|inc|incorporated|co|corp|corporation|ltd|limited|plc|company)\.?$", re.I)
_BLOCK_END = re.compile(
    r"^(?:mailing|mail\b|remit|billing|bill\s+to|previous\s+balance|account\s+summary|payment|amount\s+due|"
    r"total\s+due|current\s+charges|usage|meter\b)", re.I)
_CURRENCY = re.compile(r"[$€£]\s?\d|\b\d[\d,]*\.\d{2}\b")
_LABEL_LINE = re.compile(r"^[A-Za-z][\w .&/#'-]{0,40}:(?:\s|$)")


def _is_city_line(text: str) -> bool:
    """"City, ST" with a real US state or Canadian province code (and a postal code, if any), never a company
    name that ends in a legal suffix ("Halvorsen Fresno, LP")."""

    found = _CITY_STATE_ZIP.match(text.strip())
    return found is not None and found.group("region") in _REGION_CODES \
        and not _LEGAL_SUFFIX.search(found.group("city").strip())


def _is_block_end(text: str) -> bool:
    """A line that cannot be part of an address block: a heading, a "Label:" line, an amount, or any line in
    capitals that names a section."""

    line = " ".join(text.split())
    if _BLOCK_END.match(line) or _CURRENCY.search(line) or _LABEL_LINE.match(line) or line.endswith(":"):
        return True
    return False


def _norm(text: str) -> str:
    return " ".join(str(text).lower().replace("–", "-").replace("—", "-").split())


_HYPHEN_LOOKALIKES = str.maketrans({"­": "-", "‐": "-", "‑": "-", "−": "-"})


def _plain_hyphens(text: str) -> str:
    """Soft hyphens, non-breaking hyphens and the minus sign are how many PDFs draw the hyphen in an account number, a
    date range or a negative amount ("13 Feb 2025 <soft hyphen> 12 Mar 2025"). Every rule reads them as the plain hyphen."""

    # a soft hyphen between a lower-case word and a figure ("usage<shy>1,200") is a gap, not a minus sign
    return re.sub("(?<=[a-z])\u00ad(?=\\d)", " ", text).translate(_HYPHEN_LOOKALIKES)


# =========================================================================================
# Value parsing helpers
# =========================================================================================
# Whether the document being extracted writes slash dates day-first (dd/mm/yyyy).
# A ContextVar keeps concurrent extractions (API thread pool) independent.
_DAY_FIRST: ContextVar[bool] = ContextVar("stationary_combustion_day_first", default=False)


def parse_date(text: str, day_first: bool | None = None) -> tuple[str, int, int] | None:
    """First date in ``text`` as (iso, start, end) span.

    Slash dates are month-first unless the document is day-first (or ``day_first``
    is passed) or the first number cannot be a month ("13/01/2024").
    """

    if day_first is None:
        day_first = _DAY_FIRST.get()
    best: tuple[str, int, int] | None = None
    for pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            parts = match.groupdict()
            try:
                year = int(parts["y"])
                if year < 100:
                    year += 2000
                if parts.get("mon"):
                    month, day = _MONTHS[parts["mon"].lower().rstrip(".")], int(parts.get("d") or 1)
                elif "/" in match.group(0) or parts.get("us") is not None:
                    first, second = int(parts["m"]), int(parts["d"])
                    month, day = (second, first) if day_first or first > 12 else (first, second)
                else:
                    month, day = int(parts["m"]), int(parts["d"])
                value = date(year, month, day).isoformat()
            except (KeyError, ValueError):
                continue
            if best is None or match.start() < best[1]:
                best = (value, match.start(), match.end())
            break
    return best


def _short_range(match: re.Match[str]) -> tuple[str, str] | None:
    parts = match.groupdict()
    try:
        year = int(parts["y"])
        end_month = _MONTHS[(parts["m2"] or parts["m1"]).lower().rstrip(".")]
        start_month = _MONTHS[parts["m1"].lower().rstrip(".")]
        start_year = year - 1 if start_month > end_month else year
        start = date(start_year, start_month, int(parts["d1"]))
        end = date(year, end_month, int(parts["d2"]))
    except (KeyError, ValueError):
        return None
    return (start.isoformat(), end.isoformat()) if start <= end else None


def parse_dates(text: str, day_first: bool | None = None) -> list[str]:
    short = _SHORT_RANGE_RE.search(text)
    if short is not None and (pair := _short_range(short)) is not None:
        return [*parse_dates(text[:short.start()], day_first), *pair, *parse_dates(text[short.end():], day_first)]
    found: list[str] = []
    remaining = text
    while True:
        hit = parse_date(remaining, day_first)
        if hit is None:
            return found
        found.append(hit[0])
        remaining = remaining[hit[2]:]


def _whole_month(text: str) -> list[str]:
    """[first day, last day] when ``text`` is exactly a year and month ("2025-01"), as a report's Month
    column writes it; nothing otherwise."""

    year_only = re.fullmatch(r"\s*(?:(?:calendar |reporting )?year\s+)?((?:19|20)\d{2})\s*", text, re.I)
    if year_only is not None:  # a Year column: the whole year
        return [f"{int(year_only.group(1))}-01-01", f"{int(year_only.group(1))}-12-31"]
    named = re.fullmatch(r"\s*([A-Za-z]{3,9})\.?[ -]+((?:19|20)\d{2})\s*", text)
    if named is not None and named.group(1).lower() in _MONTHS:
        year, month = int(named.group(2)), _MONTHS[named.group(1).lower()]
        last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1))
        return [date(year, month, 1).isoformat(), last.isoformat()]
    match = re.fullmatch(r"\s*(\d{4})-(0[1-9]|1[0-2])\s*", text)
    if match is None:
        return []
    year, month = int(match.group(1)), int(match.group(2))
    last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1))
    return [date(year, month, 1).isoformat(), last.isoformat()]


# A month as a table's first column writes it: "March", "Mar-24", "March 2024", "2024-03", "03/2024".
_MONTH_ALONE_RE = re.compile(
    r"\s*(?:(?:jan|feb|mar|apr|may|june?|july?|aug|sep(?:t)?|oct|nov|dec|january|february|march|april|august|september|"
    r"october|november|december)\.?(?:[ '\u2019/-]*(?:19|20)?\d\d)?|(?:19|20)\d\d[-/](?:0?[1-9]|1[0-2])|"
    r"(?:0?[1-9]|1[0-2])[-/](?:19|20)\d\d)\s*", re.I)


def _is_filled_like(shape: _TableShape, assigned: dict[int, Cell]) -> bool:
    """A "Month | usage" row filled as the rows read so far, and of their year when they name one."""

    years = {year for word in shape.words for year in re.findall(r"20\d\d", word)}
    named = set(re.findall(r"20\d\d", assigned[0].text)) if 0 in assigned else set()
    return (not (years and named and not named & years)
            and (0 not in assigned or _norm(assigned[0].text) not in shape.words)  # a month again starts another table
            and all(i in assigned and assigned[i].text.strip() and _kind(assigned[i].text) == kind
                    for i, kind in (shape.cells or {}).items() if i)
            and not any(_MONEY_LINE_RE.search(c.text) for c in assigned.values()))


def _is_blank_month_row(row: Row) -> bool:
    """A month's row with nothing entered: its month and no other text (a dash is nothing)."""

    return (len(row.cells) > 0 and _MONTH_ALONE_RE.fullmatch(row.cells[0].text) is not None
            and all(c.text.strip() in _BLANK_PART for c in row.cells[1:]))


_NET_WEIGHT_HEADERS = ("net", "net weight", "net wt", "net tons")


def _counts_cylinders(header: str) -> bool:
    """A column of how many cylinders or bottles ("Cylinders delivered", "No. of cylinders"), with no fuel unit."""

    low = " ".join(header.replace("_", " ").split())
    return (re.search(r"\b(?:cylinders?|bottles?)\b", low) is not None and fuel_units.find_unit(low) is None
            and re.search(r"\b(?:weight|wt|size|capacity|id|no$|number$|serial|type)\b", low) is None)


def _weighs(header: str) -> bool:
    """A column of weights: headed by a weight word or by a unit of mass."""

    low = " ".join(header.replace("_", " ").split())
    paren = re.search(r"\(([^()]{1,20})\)\s*$", low)
    unit = fuel_units.canonical_unit(low) or fuel_units.find_unit(low) or (
        fuel_units.canonical_unit(paren.group(1)) if paren else None)
    return (re.search(r"\b(?:weight|wt)\b", low) is not None
            or (unit is not None and fuel_units.dimension_of(unit) == fuel_units.MASS))


# a weight that is not a row's fuel total: of one item, of a pallet, with the containers, or no weight of fuel at all
_NOT_A_TOTAL_WEIGHT = re.compile(
    r"\b(?:gross|tare|empty|full|size|capacity|tank|price|cost|rate|per|shipping|each|ea|unit|pallets?)\b|\$|/")
_CYLINDER_WORD = re.compile(r"(?<!\bno )\b(?:cylinders?|bottles?|pallets?)\b(?! (?:are )?not\b)")
# a column of how many items a row delivered ("Qty", "No. of pallets"); cylinders and bottles: ``_counts_cylinders``
_COUNT_COLUMN_RE = re.compile(
    r"(?:(?:no\.?|number|count|qty|quantity) of [a-z ]+|(?:qty|quantity|count|pcs|pieces|units|cyls?|tanks|pallets|bags|drums"
    r"|totes|bales|containers|sacks|rolls|loads)(?: (?:delivered|exchanged|received|shipped|count|qty|ordered))?)")
# the same count written on a line of its own ("Cylinders delivered: 12", "12 x 33 lb")
_COUNT_LINE_RE = re.compile(
    r"\b(?:cylinders?|bottles?|pallets?|qty|quantity)(?: delivered| exchanged| count)?\s*[:=]\s*(\d+)\b(?![.,]\d| ?(?:lbs?|kg)\b)"
    r"|\b(\d+)\s*[x\u00d7]\s*\d+(?:\.\d+)?\s*-?\s*(?:lbs?|kg|pounds?)\b")
# a weight heading that is no fuel weight even for one item
_NEVER_ITEM_WEIGHT = re.compile(r"\b(?:gross|tare|empty|full|size|capacity|shipping|pallets?)\b")
# petroleum coke that is a material, not a fuel: calcined, or for anodes or electrodes
_MATERIAL_COKE_RE = re.compile(
    r"\bcalcined (?:pet(?:roleum)?[ -]?)?coke\b|\bcoke\b[ ,(\-]{1,4}calcined\b|\b(?:grade|type|form) ?:? ?calcined\b"
    r"|\banodes?\b|\belectrodes?\b")
# a figure stated in thousands of its unit ("thousand therms", "'000 kg", "therms (000)", "k gal", "in thousands").
# "Thousand cubic feet" and the M of Mcf or MMBtu are the unit's own and match none of these.
_K_UNIT = (r"(therms?|thm|ccf|mcf|mscf|mmbtu|dth|dekatherms?|(?:us )?gall?ons?|gals?|lit(?:er|re)s?|lbs?|pounds?|kgs?"
           r"|kwh|mwh|cubic met(?:er|re)s?|cubic f(?:ee|oo)t|m3|scf|btus?)\b")
_K_MARK = r"(?:['\u2019`]\s?000(?:['\u2019]?s)?|(?<![\d.,])000['\u2019]?s)"
_THOUSANDS_OF_RES = tuple(re.compile(p, re.I) for p in (
    rf"\bthousands?(?: of)? {_K_UNIT}",
    rf"(?<![\d.,]){_K_MARK}\s*(?:of )?{_K_UNIT}",
    rf"\b{_K_UNIT}\s*[(\[]\s*(?:in )?(?:thousands?|['\u2019`]?\s?000(?:['\u2019]?s)?)\s*[)\]]",
    rf"[(\[]\s*(?:thousands?|['\u2019`]?\s?000(?:['\u2019]?s)?)\s*[)\]]\s*{_K_UNIT}",
    r"\bk[ -]?(therms?|gals?|gall?ons?|dth|ccf|lit(?:er|re)s?|kgs?)\b",
    rf"\b{_K_UNIT},? in thousands\b",
    rf"\b{_K_UNIT}\W{{0,3}}[x\u00d7]\s?1[, ]?000\b",
    rf"[(\[,]\s*000\s+(?:of )?{_K_UNIT}",  # "(000 therms)"
    rf"\b{_K_UNIT}\s*,\s*{_K_MARK}",  # "(therms, '000)"
    rf"\b{_K_UNIT}\)?\s*[(\[]\s*(?:in )?(?:thousands?\b|{_K_MARK}\s*[)\]])"))
# thousands with no unit named: of the column it heads, or of whatever a note is about
_IN_THOUSANDS_RE = re.compile(
    rf"\bin thousands\b|[(\[]\s*(?:thousands?|['\u2019`]?\s?000(?:['\u2019]?s)?)\s*[)\]]|(?<![\d.,]){_K_MARK}(?![\d.,])", re.I)
_OF_MONEY_RE = re.compile(r"[$\u00a3\u20ac]|\b(?:costs?|amounts?|prices?|charges?|dollars?|usd|spend|payments?)\b", re.I)
# a note that says outright that the usage of the document is in thousands of a unit
_ALL_IN_THOUSANDS_RE = re.compile(
    rf"\b(?:usage|quantit(?:y|ies)|volumes?|consumption)\b[^.;]{{0,30}}\bin thousands of {_K_UNIT}", re.I)
# a heading that says its figures are in thousands, millions or hundreds of something
_SCALED_RE = re.compile(
    rf"\b(?:thousands|millions?|hundreds?)\b|\bthousand (?:of )?{_K_UNIT}|[(\[]\s*thousand|{_K_MARK}(?![\d.,])"
    rf"|(?<![\d.,])(?<![\d.,] )000(?=\s*(?:[)\]]|{_K_UNIT}))|[x\u00d7]\s?1[, ]?000\b|\bk[ -]?(?:therms?|gals?|dth|ccf)\b", re.I)
_OTHER_SCALE_RE = re.compile(r"\b(?:millions?|hundreds?)\b|000[, ]000", re.I)
# units with a thousand (or more) of their own, which is never applied again, and the words that only restate it
_MILLION_BTU = r"\bmillions?(?: of)? (?:btus?|british thermal units)\b"
_OWN_SCALE = {
    unit: re.compile(words, re.I) for unit, words in (
        ("Mcf", r"(?:\bthousands?|(?<![\d.,])(?:1,?000|000s?)|['\u2019`]\s?000s?|\bk)(?: of)?[ -](?:standard )?"
                r"(?:cubic f(?:ee|oo)t|cu\.? ?ft|cf)\b"),
        ("MMcf", r"\bmillions?(?: of)? (?:standard )?(?:cubic f(?:ee|oo)t|cf)\b"),
        ("MMBtu", _MILLION_BTU), ("Dth", _MILLION_BTU),
        ("klb", r"\bthousands?(?: of)? (?:pounds|lbs?)\b"))}
_RESTATED = {**_OWN_SCALE, "ccf": re.compile(r"(?:\bhundreds?(?: of)?|(?<![\d.,])100) (?:cubic f(?:ee|oo)t|cf)\b", re.I)}
# a note with no unit named speaks of the figures when it names them, or says nothing else
_ABOUT_FIGURES_RE = re.compile(r"\b(?:figures?|values?|data|usage|quantit(?:y|ies)|volumes?|consumption|units?|readings?)\b", re.I)
_SCALE_FILLER_RE = re.compile(
    r"\b(?:all|are|is|in|shown|stated|given|reported|expressed|thousands?|millions?|hundreds?|of|the|below|above|unless|"
    r"otherwise|noted|note)\b|000s?|[^a-z]+", re.I)


def scale_said(texts: Sequence[str], unit: str, unit_of: Callable[[str], str | None]) -> str | None:
    """What the words about one figure say of its scale: "times" (plainly thousands of ``unit``), "unclear" (some other
    multiplier, or not plainly of this unit: the printed figure is kept and waits for a person) or None (nothing)."""

    said: str | None = None
    for text in texts:
        if unit in _RESTATED:
            text = _RESTATED[unit].sub(" ", text)
        if not _SCALED_RE.search(text) or _OF_MONEY_RE.search(text):
            continue
        named = [unit_of(m.group(1)) for p in _THOUSANDS_OF_RES for m in p.finditer(text)]
        if (unit not in _OWN_SCALE and not _OTHER_SCALE_RE.search(text)
                and (unit in named or (not named and _IN_THOUSANDS_RE.search(text)))):
            said = "times"
        else:
            return "unclear"
    return said


# "'000", "000s" or "(000 therms)" in a header: a multiplier, not a figure that makes the row a line of data
_HEADER_MARK_RE = re.compile(rf"{_K_MARK}(?![\d.,])|(?<=[(\[,])\s*000(?=\s*(?:[)\]]|{_K_UNIT}))", re.I)
_PURE_NUMBER_RE = re.compile(r"\(?[-+]?[$\u00a3\u20ac]?\s*\d[\d.,' ]*\)?")

# flags with no words of their own on screen ("flagged by the reading"), which "Accept all" leaves for a person
PLAIN_LINE_FLAG = "read_from_a_line"
MATERIAL_COKE_FLAG = "not_fuel_use"
_WHOSE = r"(?:driver|operator|truck|tanker|trailer|tank|vehicle|pump)(?:\s*(?:no\.?|number|id))?\s*[#:.\-]?"
_WHOSE_LABEL_RE = re.compile(rf"\s*{_WHOSE}\s*", re.I)
_WHOSE_NUMBER_RE = re.compile(rf"\s*{_WHOSE}\s*\d+\s*", re.I)


def _is_a_persons_or_equipments_number(quantity: Located, rows: Sequence[Row] | None = None,
                                       in_table: bool = False) -> bool:
    """Whether the figure read as a quantity is labelled a driver, truck, operator or tank: in its own cell
    ("Driver 417"), by the cell just before it ("Driver:" | "417"), or by the heading above it ("Gallons  Driver" over
    a line with a number under "Driver" only)."""

    if not quantity.cells:
        return False
    cell = quantity.cells[-1]
    if _WHOSE_NUMBER_RE.fullmatch(cell.text) or any(_WHOSE_LABEL_RE.fullmatch(c.text) for c in quantity.cells[:-1]):
        return True
    if quantity.row is None or not re.fullmatch(r"\s*\d+\s*", cell.text):
        return False
    at = next((i for i, c in enumerate(quantity.row.cells) if c is cell), 0)
    # in a table the quantity stands under its own heading: "Pump" in the cell beside it is what used the fuel
    if at > 0 and not (in_table or _under_a_quantity_heading(cell, quantity.row, rows)) and _WHOSE_LABEL_RE.fullmatch(quantity.row.cells[at - 1].text) is not None:
        return True
    if not rows or not 0 < quantity.row.index < len(rows):
        return False
    above = rows[quantity.row.index - 1]
    if above.page != quantity.row.page or any(re.search(r"\d", c.text) for c in above.cells):
        return False
    over = [c for c in above.cells if _is_over(c, cell)]
    return len(over) == 1 and _WHOSE_LABEL_RE.fullmatch(over[0].text) is not None


def _under_a_quantity_heading(cell: Cell, row: Row, rows: Sequence[Row] | None) -> bool:
    """Whether the nearest heading line over ``cell`` on its page names a unit or a quantity in its column."""

    for above in reversed(rows[: row.index] if rows else []):
        if above.page != row.page or above.sheet != row.sheet:
            return False
        if len(above.cells) > 1 and not any(re.search(r"\d", c.text) for c in above.cells):
            return any(_is_over(c, cell) and (fuel_units.find_unit(_norm(c.text)) is not None
                                              or re.search(r"\b(?:gallons|quantity|qty|litres|liters|therms)\b", _norm(c.text)))
                       for c in above.cells)
    return False


def _is_over(heading: Cell, cell: Cell) -> bool:
    """Whether ``heading`` stands in the column of ``cell``: the same sheet or CSV column, else an overlapping width."""

    if heading.column is not None and cell.column is not None:
        return heading.column == cell.column
    if heading.box and cell.box:
        return (heading.box["left"] < cell.box["left"] + cell.box["width"]
                and cell.box["left"] < heading.box["left"] + heading.box["width"])
    return False


_RENEWABLE_GAS_RE = re.compile(r"\b(?:renewable natural gas|rng|biogas|landfill gas|digester gas)\b")
_THE_GAS_ITSELF_RE = re.compile(
    r"\b(?:natural gas|nat gas|gas commodity|commodity gas|gas supply|system (?:gas|supply)|conventional gas|fossil gas)\b")
# a whole cell that says only "Commodity": the gas itself on a bill that does not write the word gas
_PLAIN_COMMODITY_RE = re.compile(r"commodity(?: charge| usage| use| volume| supply)?")


# words over a second table of the same fuel that say it is not more fuel used
_NOT_A_SECOND_USE_RE = re.compile(
    r"\b(?:stock|on hand|levels?|capacity|remaining|balances?|budget|forecast|prior|previous|last year|comparison"
    r"|price\w*|rate|cost|per|burn|inventory|tank (?:size|gallons|volume)|(?:year|month)[- ]end"
    r"|end of (?:the )?(?:year|month))\b|[$£€]")

# a cell that gives a reference and no fuel: "see ticket 88", "PO 4411", "Gate code 1234"
_REFERENCE_NUMBER_RE = re.compile(
    r"\s*(?:see\b|(?:[a-z]+\s+)?(?:ref|reference|ticket|po|code|invoice)\b\.?\s*(?:no\.?|number)?\s*#?\s*\d)", re.I)
# the first cell of a line that is a remark about the table, not a line of it
_NOTE_LABEL_RE = re.compile(r"(?:please )?(?:notes?|remarks?|comments?|memo|nb|instructions?)\b.{0,20}")
_MONEY_COLUMN_RE = re.compile(r"\b(?:vat|gst|tax|gross|price|amount|cost|charge)\b|[$£€]")
# a weight column that names no unit, and the ways a title or the line above states it
_BARE_WEIGHT_HEADERS = ("weight", "net weight", "net wt", "net")
_STATED_WEIGHT_UNIT_RE = re.compile(
    r"\((short tons?|metric tons?|tonnes?|tons?|lbs?|pounds|kg|mt)\)"
    r"|\b(?:weights?|quantities) (?:are |shown |recorded )?in (short tons|metric tons|tonnes|tons|pounds|lbs|kg)\b"
    r"|^\(?(short tons|metric tons|tonnes|tons|pounds|lbs|kg)\)?$")
_AS_RECEIVED_RE = re.compile(r"\bas[- ]?(?:received|rec'?d)\b")
# an as-received weight that is printed, not a lab figure ("Sulfur as received 0.8%")
_AS_RECEIVED_QUANTITY_RE = re.compile(
    r"\bas[- ]?(?:received|rec'?d)\)?\s*[:=]?\s*\d[\d,.]*\s*(?:short |metric )?(?:tons?|tonnes?|lbs?|kg|mt)\b"
    r"|\b(?:weight|quantity|tons|tonnes)\b[^\d%]{0,20}\bas[- ]?(?:received|rec'?d)\b[^\d%]{0,20}\d")


def _as_received_unit(header: str) -> str | None:
    """The weight unit of an "as received" column: "As received tons", "Tonnes (as received)"."""

    low = _norm(header)
    if _AS_RECEIVED_RE.search(low) is None:
        return None
    for word in re.findall(r"[a-z]+", low):
        unit = fuel_units.canonical_unit(word)
        if unit is not None and fuel_units.dimension_of(unit) == fuel_units.MASS:
            return word
    return None

# a plain line of a bill or a delivery list: "Natural gas 1,200 therms $900", "Coal delivered 24.6 tonnes"
_LINE_FIGURE = r"(?P<figure>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*" \
    r"(?P<unit>therms?|ccf|mcf|mmbtu|dth|gallons?|gal|liters?|litres?|short tons?|metric tons?|tonnes?|tons?|lbs|kg)\b"
_FIGURE_WITH_UNIT_RE = re.compile(_LINE_FIGURE, re.I)
_FUEL_LINE_RE = re.compile(
    r"(?P<name>[A-Za-z][A-Za-z0-9 .&/#()-]{0,50}?)\s+" + _LINE_FIGURE
    + r"(?P<money>(?:\s*@\s*\$\s*[\d.,]+(?:\s*(?:/|per )\s*[a-z]+)?)?\s*\$\s*[\d,]+(?:\.\d{2})?)?\s*", re.I)
_LOAD_LINE_RE = re.compile(r"(?:truck|load|ticket|trailer|delivery)\s*#?\s*[A-Z0-9-]*\d[A-Z0-9-]*\s*:?\s+"
                           + _LINE_FIGURE + r"\s*", re.I)
_LINES_TOTAL_RE = re.compile(r"total(?: (?:for|of) [a-z0-9 ]+?| delivered| deliveries)?\s*:?\s+" + _LINE_FIGURE + r"\s*",
                             re.I)
_LINE_USE_WORD_RE = re.compile(r"\b(?:delivered|purchased|used|consumed|received|burned)\b", re.I)
_LINE_NOT_USE_RE = re.compile(
    r"\b(?:credit|balance|budget\w*|estimat\w*|quote\w*|order\w*|previous|prior|last|transport\w*|distribution|delivery"
    r"|capacity|tank|minimum|maximum|forecast\w*|plan\w*|not|no|average|contract\w*|year|ytd|to date|demand|history"
    r"|stock)\b|co2|emission", re.I)

_LABELLED_SPACED_FIGURE_RE = re.compile(
    r"[A-Za-z)]\s*:\s*(?P<figure>[1-9]\d{0,2}(?: \d{3})+)\s*(?P<unit>therms?|ccf|mcf|mmbtu|dth)\b", re.I)


# a bare "ton" may be a metric one only where the document says so of its own weights: how they are stated, what the
# scale weighs in, or "tons (metric)". A metric figure about something else (a scale's certificate, a payload, a
# sample, litres of truck fuel) says nothing. The figure keeps its short ton either way and waits for a person.
_METRIC_EVIDENCE_RE = re.compile(
    r"\btons?\s*\(metric\)|\b(?:weights?|quantities)\b[^.\d]{0,30}\b(?:metric|tonnes?)\b"
    r"|\bweigh\w*\s+(?:scale )?in (?:metric|tonnes)\b")
# "22.5 tons (20.4 tonnes)": the figure beside the ton is a short ton when the two agree as one
_TON_PAIR_RE = re.compile(
    r"(?P<short>\d[\d,]*(?:\.\d+)?)\s*(?:u\.?s\.? |short |net )?tons?\s*\(\s*(?P<metric>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?:tonnes?|mt|metric tons?)\s*\)", re.I)


def _is_a_short_ton_pair(text: str) -> bool:
    if (pair := _TON_PAIR_RE.search(text)) is None:
        return False
    short, metric = (float(pair.group(name).replace(",", "")) for name in ("short", "metric"))
    return abs(short * 0.90718474 - metric) <= max(0.06, 0.005 * metric)


def _speaks_of_metric_tons(text: str) -> bool:
    return (_METRIC_EVIDENCE_RE.search(text) is not None
            and re.search(r"co2|emission|=|\b1 (?:short |metric )?ton|conversion", text) is None)


_DISTILLATE_RE = re.compile(r"\b(?:diesel|distillate|heating oil|fuel oil|gas oil|ulsd)\b")
def _names_renewable_gas(text: str) -> bool:
    return _RENEWABLE_GAS_RE.search(text) is not None


def slash_dates_are_day_first(texts: Sequence[str]) -> bool:
    """True when some dd/mm date has dd > 12 and no mm/dd date has dd > 12."""

    day_first = month_first = False
    for text in texts:
        for match in _SLASH_DATE_RE.finditer(text):
            first, second = int(match.group(1)), int(match.group(2))
            day_first |= first > 12 >= second
            month_first |= second > 12 >= first
    return day_first and not month_first


def parse_number(text: str, *, quantity: bool = False) -> tuple[float, str] | None:
    """First number in ``text`` as (value, token as written).

    Handles both thousands conventions ("1,234.5" and "1.234,5"), a decimal comma
    ("12,5"), and credits written "(1,234)", "-1,234", "1,234-" or "1,234 CR"
    (returned negative). A space as the thousands mark ("186 420") counts only when the whole text is that
    number (``_SPACE_GROUPED_RE``): inside a line with other words or numbers it stays the first group only. And only
    for a cell known to hold a quantity: ``quantity=True`` (set by a reader when the cell sits under a usage/quantity/unit
    header, or its rows stand under a quantity header or unit), or the text carries a unit word ("186 420 gal"). A bare
    "30 450" or "2 024" anywhere else is not merged: it reads as before, the first group. (A merged "28 ... 31" first group is
    still held by the readers when the line or table says days, see ``_without_days_and_usage``.)
    """

    spaced = _SPACE_GROUPED_RE.fullmatch(text.replace("−", "-"))
    if spaced is not None and bool(spaced.group("open")) == bool(spaced.group("close")) and (quantity or spaced.group("unit")):
        digits = re.sub(r"[ \u00a0\u202f]", "", spaced.group("num")).replace(",", ".")
        value = float(digits)
        negative = bool(spaced.group("open") or spaced.group("sign") or spaced.group("trail"))
        return (-value if negative else value), text.strip()
    match = _NUMBER_RE.search(text.replace("−", "-"))
    if not match:
        return None
    token = match.group("num")
    if "," in token and "." in token:
        decimal = "," if token.rfind(",") > token.rfind(".") else "."
    elif "," in token:
        decimal = "." if re.fullmatch(r"\d{1,3}(?:,\d{3})+", token) else ","
    elif "." in token:
        decimal = "" if re.fullmatch(r"\d{1,3}(?:\.\d{3}){2,}", token) else "."
    else:
        decimal = "."
    normalized = token.replace({",": ".", ".": ",", "": "."}[decimal], "")
    if decimal == ",":
        normalized = normalized.replace(",", ".")
    try:
        value = float(normalized)
    except ValueError:
        return None
    negative = bool(match.group("open") and match.group("close")) or bool(match.group("sign")) or bool(
        match.group("trail")
    )
    return (-value if negative else value), match.group(0).strip()


class _RunningSum:
    """``math.fsum`` of figures added one at a time: the exact sum is kept, as a whole number of the smallest step a
    float has, and rounded when it is asked for. ``without`` counts the rows that had no figure."""

    _STEPS = 1 << 1074  # every finite float is a whole number of 2**-1074

    def __init__(self) -> None:
        self.count = 0
        self.without = 0
        self._exact = 0
        self._not_finite: list[float] = []

    def add(self, figure: float | None) -> None:
        self.count += 1
        if figure is None:
            self.without += 1
        elif not math.isfinite(figure):
            self._not_finite.append(figure)
        else:
            over, under = figure.as_integer_ratio()
            self._exact += over * (self._STEPS // under)

    def value(self) -> float:
        if self._not_finite:
            return math.fsum(self._not_finite)  # infinity or not a number, whatever the finite ones add to
        return self._exact / self._STEPS


def record_number(record: "UsageRecord") -> tuple[float, str] | None:
    """The number a record's quantity cell holds. A reader that parsed the cell as a known quantity (``quantity_cell``) set the
    marker on the record, so a space-grouped "186 420" is read back as one number, never as its first group."""

    return parse_number(record.quantity.raw, quantity=record.quantity_cell)


_PETCOKE = r"(?:pet(?:roleum)?[ -]?coke)"
_OTHER_COKE_RE = re.compile(r"\b(?:metallurgical|met\.?|foundry|blast[- ]furnace|coke[- ]oven) coke\b")
_ANY_COAL = r"(?:coal|anthracite|bituminous)"
_COKE_BLEND_RE = re.compile(
    rf"\b{_ANY_COAL}\b\s*(?:/|\+|&|-|and)\s*{_PETCOKE}\b|\b{_PETCOKE}\b\s*(?:/|\+|&|-|and)\s*{_ANY_COAL}\b"
    rf"|\b{_ANY_COAL}\b.{{0,20}}\b{_PETCOKE}\b.{{0,10}}\b(?:blend|mix)|\b(?:blend|mix)\w*\b.{{0,20}}\b{_PETCOKE}\b")


def detect_fuel(text: str, steam_aware: bool = False) -> tuple[str, str] | None:
    """(fuel_type, matched keyword) for the most specific fuel keyword in ``text``.

    ``steam_aware``: a heat unit ("therms") beside steam, district heat or cooling is no sign of natural gas. Off by
    default: the routing checks (``confirms``) keep reading a therm as a gas cue, so a steam bill is held by the reader,
    never re-typed on its own.

    Mentions next to a percentage (fuel-mix lines on electricity bills) are ignored.
    """

    low = _norm(text)
    if _COKE_BLEND_RE.search(low):
        return None  # "Coal / petcoke blend" is neither fuel alone: a person says which
    for pattern, fuel in _FUEL_PATTERNS:
        for match in pattern.finditer(low):
            if _PERCENT_NEAR.search(low[max(0, match.start() - 8): match.end() + 10]):
                continue
            if steam_aware and match.group(0) in UNIT_ONLY_GAS_CUES and PURCHASED_THERMAL_RE.search(low):
                continue  # "Steam (therms)": a heat unit beside steam is no sign of natural gas
            if fuel == "fuel_oil":
                fuel = precise_fuel_oil(low) or fuel
            return fuel, match.group(0)
    return None


# Purchased steam, district heat or cooling: energy bought from a utility (Scope 2), never a combusted fuel on site. A
# stationary-combustion reading never comes from a line or column that names one of these and no fuel.
PURCHASED_THERMAL_RE = re.compile(
    r"(?<![a-z0-9])(?:steam|district\s+(?:heat(?:ing)?|cooling|energy)|purchased\s+(?:heat|cooling)|chilled\s+water"
    r"|[mk]lbs?\s+(?:of\s+)?steam)(?![a-z0-9])")
# Keywords that are only a unit of heat: a "therm" says nothing about which fuel the heat came from.
UNIT_ONLY_GAS_CUES = frozenset({"therm", "therms", "dekatherm", "dekatherms"})


def names_purchased_thermal(text: str) -> bool:
    return PURCHASED_THERMAL_RE.search(_norm(text)) is not None


# Not a product: a street address ("5 Steam Plant Rd"), a company ("Downtown District Energy Inc"), or a party line ("Supplier:
# ...", "Service address: ...", "Remit to ..."). Only product, service or line-item text says what was bought.
_STREET_WORD = re.compile(
    r"(?<![a-z0-9])(?:rd|road|st|street|ave|avenue|blvd|boulevard|dr|drive|ln|lane|way|ct|court|pkwy|parkway|hwy|highway|"
    r"plaza|pl|place|terrace|trail|circle|cir|suite|ste|po\s+box)\.?(?![a-z0-9])")
_COMPANY_WORD = re.compile(
    r"(?<![a-z0-9])(?:inc|llc|ltd|corp|corporation|co|company|lp|llp|plc|gmbh|authority|cooperative|coop|association|"
    r"utilities|utility|partners|holdings)\.?(?![a-z0-9])")
_PARTY_LABEL = re.compile(
    r"^\W*(?:supplier|vendor|utility|provider|bill(?:ed)?\s+(?:to|from)|remit(?:\s+to|tance)?|pay(?:ee|\s+to)|customer|company|"
    r"name|address|service\s+address|billing\s+address|mail(?:ing)?\s+address|site|facility|location|account\s+name|"
    r"sold\s+to|ship\s+to|from|attn|contact)\b[^a-z0-9]*(?:[:#-]|$)")


_PLAIN_NAME_RE = re.compile(r"^[a-z][a-z .&'/]*$")


def names_purchased_thermal_product(text: str) -> bool:
    """``names_purchased_thermal`` for product, service or line-item text only. The word is excused (it is part of an address or
    a company name, not what was bought) only when it is the line's single steam/district/chilled mention and sits inside
    the name token itself: "Steam Plant Rd", "Downtown District Energy Inc", "Supplier: District Heating LLC". A street or
    company word elsewhere on the line ("Purchased steam - Main St plant", "Steam LLC", "Steam Co. service",
    "Service: Steam (Elm St loop)") excuses nothing. In doubt, it counts."""

    low = _norm(text)
    found = list(PURCHASED_THERMAL_RE.finditer(low))
    if not found:
        return False
    if len(found) > 1:
        return True
    m = found[0]
    label = _PARTY_LABEL.match(low)
    if label is not None and _PLAIN_NAME_RE.match(low[label.end():].strip()) and m.start() >= label.end() \
            and any(_COMPANY_WORD.fullmatch(w) or _STREET_WORD.fullmatch(w) for w in low[m.end():].split()):
        return False  # "Supplier: Downtown District Energy Inc": a party line with a company suffix, not a product
    head = re.split(r"[:;,|()\[\]]|\s-\s", low[:m.start()])[-1].split()
    tail_phrase = re.split(r"[:;,|()\[\]]|\s-\s", low[m.end():], maxsplit=1)[0].split()
    for i, word in enumerate(tail_phrase[:3]):
        if _STREET_WORD.fullmatch(word) or _COMPANY_WORD.fullmatch(word):
            if i >= 1 or head:
                return False  # a word of the name comes before the street/company word: "Steam Plant Rd", "Acme Steam Co."
            return True
    return True


_STEAM_COMPANY_RE = re.compile(
    r"(?<![a-z0-9])steam\s+(?:llc|l\.l\.c|co|company|inc|incorporated|corp|corporation|ltd|lp|llp|plc|utility|utilities|authority|"
    r"cooperative|coop)\.?(?![a-z0-9])")
_SUPPLIER_LABEL_RE = re.compile(
    r"^\W*(?:supplier|vendor|remit(?:\s+to|tance)?|pay(?:ee|\s+to)|bill(?:ed)?\s+from|sold\s+by|from|provider|utility|sender|"
    r"issued\s+by)\b[^a-z0-9]*[:#-]")
_CUSTOMER_LABEL_RE = re.compile(
    r"^\W*(?:customer|client|bill(?:ed)?\s+to|ship\s+to|sold\s+to|service\s+(?:address|name|location|for)|account\s+name|site|"
    r"facility|location|premises?|attn|contact|name|address|mail(?:ing)?\s+address|billing\s+address|company)\b[^a-z0-9]*[:#-]")


def names_steam_company(text: str, letterhead: bool = False) -> bool:
    """The supplier, sender or remit name of a bill is a steam company ("Downtown Steam LLC", "Supplier: ACME Steam Co."): the word
    "steam" stands right before the company suffix, and the line is a supplier line or (``letterhead``) the head of the bill. The
    customer or the service name does not count ("Downtown Steam Cleaning LLC" as a customer, "Bill to: Steam Plant Co"), and
    neither does a street ("Steam Plant Rd"). On a bill whose only sign of a fuel is a heat unit (therms) such a supplier is no
    evidence of natural gas: it is a steam bill."""

    low = _norm(text)
    if _STEAM_COMPANY_RE.search(low) is None or _CUSTOMER_LABEL_RE.match(low) or _STREET_WORD.search(low):
        return False
    return _SUPPLIER_LABEL_RE.match(low) is not None or (letterhead and ":" not in low)


_GAS_PHRASE_RE = re.compile(
    r"(?<![a-z0-9])(?:natural\s+gas|gas\s+(?:service|usage|supply|meter|charges?|delivery|rate|bill|cost|used)|therms?\s+of\s+gas)"
    r"(?![a-z0-9])")
_GAS_COMPANY_RE = re.compile(r"(?<![a-z0-9])gas\s+(?:co|company|corp|corporation|inc|llc|utility|utilities|ltd)\.?(?![a-z0-9])")


def names_gas_fuel(text: str, letterhead: bool = False) -> bool:
    """A cell that names natural gas as the fuel or the service ("natural gas", "gas usage", "gas meter", "therms of gas"), or, as the
    supplier or the head of the bill, a gas company ("Valley Gas Co"). "Greenhouse gas", "gas leak" and a customer's name
    ("Customer: Gas Works Brewing") do not."""

    low = _norm(text)
    if _CUSTOMER_LABEL_RE.match(low):
        return False
    low = re.sub(r"greenhouse\s+gas(?:es)?|gas\s+leaks?", " ", low)
    if _GAS_PHRASE_RE.search(low):
        return True
    named = detect_fuel(low)
    if named is not None and named[1] not in UNIT_ONLY_GAS_CUES:
        return True
    return _GAS_COMPANY_RE.search(low) is not None and (_SUPPLIER_LABEL_RE.match(low) is not None or (letterhead and ":" not in low))


# What a column of a bulk-fuel sheet says the fuel is FOR ("Forklift fuel", "Fleet", "Boiler", "Standby generators"). The
# category comes from this use, never from the fuel (propane and diesel serve both).
MOBILE_USE_RE = re.compile(
    r"(?<![a-z0-9])(?:forklifts?|fork\s+lifts?|lift\s+trucks?|fleet|vehicles?|trucks?|vans?|cars?|automobiles?|tractors?|"
    r"trailers?|buses|bus|on[- ]road|off[- ]road|mobile\s+(?:equipment|sources?|combustion)|delivery\s+(?:trucks?|vans?|vehicles?)|"
    r"loaders?|excavators?|mowers?|hi[- ]?los?|pallet\s+jacks?|material\s+handling)(?![a-z0-9])")
STATIONARY_USE_RE = re.compile(
    r"(?<![a-z0-9])(?:boilers?|furnaces?|heaters?|heating|space\s+heat\w*|process\s+heat\w*|generators?|gensets?|kilns?|ovens?|"
    r"dryers?|burners?|stationary|stand-?by|back-?up|emergency\s+power|rtus?|fryers?|retorts?|incinerators?|cogeneration|chp|hvac)"
    r"(?![a-z0-9])")


# A place or a shop, not a vehicle: "Car park boiler therms", "Fleet garage space heating", "Truck wash heater". The use is what
# the subject phrase says ("boiler", "space heating", "heater"), not the vehicle word of the place that names it.
_PLACE_OF_USE_RE = re.compile(
    r"(?<![a-z0-9])(?:car\s+park(?:ing)?|parking(?:\s+(?:lot|garage|deck|structure))?|"
    r"(?:fleet|vehicles?|trucks?|cars?|buses|bus|vans?|tractors?|trailers?|forklifts?)\s+"
    r"(?:maintenance\s+|repair\s+|service\s+)?(?:garages?|depots?|yards?|shops?|workshops?|wash|washes|bays?|terminals?|"
    r"sheds?|stops?|dealership|lots?|buildings?|facility|barns?|storage|parking)|"
    r"garage|wash(?:\s+bay)?|depot|bus\s+stop|truck\s+stop)"
    r"(?=\s+(?:space\s+)?(?:heat\w*|boilers?|furnaces?|heaters?|hvac)(?![a-z0-9]))")
# (A place is dropped only when a stationary-use word follows it: "Bus garage diesel" is still a bus's fuel.)


def use_of_header(text: str) -> str | None:
    """What a column header says the fuel is used for: ``"mobile"`` (a vehicle, forklift or fleet), ``"stationary"`` (a boiler,
    heater, generator, oven), ``"mixed"`` when it says both, None when it names no use. "Heating oil" is a fuel, not a use."""

    low = re.sub(r"heating\s+oil|heating\s+fuel\s+oil", " ", _norm(text).replace("_", " "))
    low = _PLACE_OF_USE_RE.sub(" ", low)
    mobile, stationary = MOBILE_USE_RE.search(low) is not None, STATIONARY_USE_RE.search(low) is not None
    return "mixed" if mobile and stationary else "mobile" if mobile else "stationary" if stationary else None


def is_use_count(header: str) -> bool:
    """A column of a vehicle or forklift use that is evidently a count ("Forklift propane cylinders") and states no fuel unit:
    not a fuel quantity, so a table reader neither reads it nor counts it as a mobile column beside a boiler's."""

    low = _norm(header).replace("_", " ")
    return use_of_header(low) in ("mobile", "mixed") and _COUNT_HEADER_RE.search(low) is not None \
        and fuel_units.find_unit(low) is None


# The fuel-oil grades the EPA factor table lists, by the code the reader gives a record (the Hub 2025 name as
# ``emission_factor_loader.fuel_key`` writes it). "Fuel oil" alone names no grade: it stays ``fuel_oil`` and a person
# chooses; only a document that names the grade (heating oil, No. 2, distillate, No. 4/5/6, residual with its number) is typed.
FUEL_OIL_GRADES: dict[str, str] = {
    "distillate_fuel_oil_no_1": "Distillate Fuel Oil No. 1",
    "distillate_fuel_oil_no_2": "Distillate Fuel Oil No. 2",
    "distillate_fuel_oil_no_4": "Distillate Fuel Oil No. 4",
    "residual_fuel_oil_no_5": "Residual Fuel Oil No. 5",
    "residual_fuel_oil_no_6": "Residual Fuel Oil No. 6",
}
_OIL_WORD = r"(?:fuel\s+oil|heating\s+oil|oil|distillate(?:\s+fuel(?:\s+oil)?)?|residual(?:\s+fuel)?(?:\s+oil)?|bunker(?:\s+[a-c])?)"
# A grade counts only behind a marker ("No.", "#", "number", "grade"): a bare digit beside an oil word ("fuel oil 1,186 gal",
# "residual oil 2 deliveries", "Fuel oil 2") is a quantity or a count, never a grade.
_GRADE_MARK = r"(?:grade\s*(?:no\.?|number|#)?|gr\.?\s*(?:no\.?|#)?|no\.?|number|#)"
_OIL_GRADE_AFTER = re.compile(rf"(?<![a-z0-9]){_OIL_WORD}\s*{_GRADE_MARK}\s*-?\s*([1-6])(?![0-9a-z]|\.\d)")
_OIL_GRADE_BEFORE = re.compile(rf"(?<![a-z0-9]){_GRADE_MARK}\s*-?\s*([1-6])\s*(?:-\s*)?{_OIL_WORD}(?![a-z0-9])")
# any marked grade number anywhere in the text: two different ones are a conflict ("No. 2 and No. 6 fuel oil", "heating oil (No. 4)")
_ANY_GRADE_MARK = re.compile(rf"(?<![a-z0-9]){_GRADE_MARK}\s*-?\s*([1-6])(?![0-9a-z]|\.\d|,\d)")
_OIL_BLEND_WORD = re.compile(r"(?<![a-z0-9])(?:blends?|blended|cuts?|mix|mixes|mixed|mixture|co-?mingled|and/or)(?![a-z0-9])")
_OIL_RESIDUAL_WORD = re.compile(r"(?<![a-z0-9])(?:residual|resid|bunker)(?![a-z0-9])")
# "Tank No. 2 fuel oil", "Unit #4 oil": the number names a tank, a unit or an order, not a grade of oil
_NOT_A_GRADE_PRECEDER = re.compile(
    r"(?:tank|unit|bldg|building|boiler|pump|meter|line|bay|dock|truck|account|acct|invoice|inv|ticket|order|po|route|stop|lot|"
    r"bin|drum|site|plant|room|floor|gate|door|cell|rack|location|loc)\s*(?:#|no\.?|number)?\s*$")
_OIL_NAMED_HEATING = re.compile(r"(?<![a-z0-9])heating\s+oil(?![a-z0-9])")
_OIL_NAMED_DISTILLATE = re.compile(r"(?<![a-z0-9])(?:distillate|dfo)(?![a-z0-9])")
_OIL_NAMED_NO6 = re.compile(r"(?<![a-z0-9])bunker(?:\s+c)?(?![a-z0-9])")
_OIL_GRADE_OF_NUMBER = {"1": "distillate_fuel_oil_no_1", "2": "distillate_fuel_oil_no_2", "4": "distillate_fuel_oil_no_4",
                        "5": "residual_fuel_oil_no_5", "6": "residual_fuel_oil_no_6"}


def precise_fuel_oil(low: str) -> str | None:
    """The one fuel-oil grade a product name states, or None: no grade named (plain "fuel oil", "residual oil", "Fuel oil 2"),
    a grade the factor table has no row for (No. 3), two different grades anywhere in the text, blend/cut/mix wording, or a
    grade that does not belong to the name ("heating oil (No. 4)", "residual oil No. 2"). A number counts only behind
    "No.", "#", "number" or "grade" ("Tank No. 2" is not a grade). Only a product name is typed: a line that carries any other
    number (a quantity, a date, a capacity) stays plain ``fuel_oil`` and a person chooses."""

    def usable(m: re.Match[str]) -> bool:
        return not _NOT_A_GRADE_PRECEDER.search(low[max(0, m.start() - 16): m.start()])

    marked = [m for m in _ANY_GRADE_MARK.finditer(low) if usable(m)]
    if _OIL_BLEND_WORD.search(low) or len({m.group(1) for m in marked}) > 1:
        return None
    if re.search(r"\d", _ANY_GRADE_MARK.sub(" ", low)):
        return None  # a quantity, a date or a capacity is on the line: not a product name
    grades = {m.group(1) for pattern in (_OIL_GRADE_AFTER, _OIL_GRADE_BEFORE) for m in pattern.finditer(low) if usable(m)}
    grades |= {m.group(1) for m in marked}
    heating, distillate = _OIL_NAMED_HEATING.search(low), _OIL_NAMED_DISTILLATE.search(low)
    residual = _OIL_RESIDUAL_WORD.search(low)
    codes = {_OIL_GRADE_OF_NUMBER.get(g) for g in grades}
    if heating and (grades - {"2"} or residual):
        return None
    if (heating or distillate) and not grades:
        codes.add("distillate_fuel_oil_no_2")
    if residual and not _OIL_NAMED_NO6.search(low) and (grades - {"4", "5", "6"} or (heating or distillate)):
        return None  # "residual oil No. 2": the name and the grade disagree
    if distillate and grades & {"5", "6"}:
        return None
    if _OIL_NAMED_NO6.search(low):
        if grades - {"6"}:
            return None
        codes.add("residual_fuel_oil_no_6")
    if len(codes) == 1:
        code = next(iter(codes))
        return code if code in FUEL_OIL_GRADES else None
    return None


# =========================================================================================
# Extractor
# =========================================================================================
# Two unit columns of one usage (``_pair_unit_columns``).
_ENERGY_HEADER_RE = re.compile(r"\b(therms?|dth|dekatherms?|mmbtu)\b")
_VOLUME_HEADER_RE = re.compile(r"\b(ccf|mcf|scf)\b")
_NOT_PAIRED_HEADER_RE = re.compile(r"\b(?:per|factor|rate|price|cost|amount|charges?|read(?:ing)?)\b|[$€£/]")
_FACTOR_HEADER_RE = re.compile(r"\b(?:therm factor|therms? (?:per|/) ?ccf)\b")
_PAIR_GENERIC_RE = re.compile(r"\b(?:natural|gas|used|usage|use|billed|consumption|consumed|quantity|total|metered|delivered|volume|energy)\b|[()]")
_THERMS_PER = {"therm": 1.0, "therms": 1.0, "dth": 10.0, "dekatherm": 10.0, "dekatherms": 10.0, "mmbtu": 10.0}
_CCF_PER = {"ccf": 1.0, "mcf": 10.0, "scf": 0.01}


class StationaryCombustionExtractor:
    """Builds CT-S1-FUELQTY candidates (possibly several records) from parser_output.

    The layout engine (visual rows, label/value lookup, usage tables, traceability) is
    shared with other fuel types: subclasses override the class-level vocabularies,
    ``EXTRA_COLUMNS`` and ``_fuel`` (see MobileCombustionExtractor).
    """

    CANONICAL_TYPE_ID: str = CANONICAL_TYPE_ID
    _hold_message: str | None = None  # why a table was held on purpose (shown to the reviewer as the halt reason)
    _printed_figures: dict[str, float] = {}  # a figure multiplied by 1,000 -> as printed (replaced, never changed)
    FUEL_LABEL_GROUPS: tuple[tuple[str, ...], ...] = FUEL_LABELS
    QUANTITY_LABEL_GROUPS: tuple[tuple[str, ...], ...] = QUANTITY_LABELS
    ID_HEADERS: tuple[str, ...] = _ID_HEADERS
    # a register's own "Fuel Type" column names each row's fuel (never the document's first fuel for every row)
    PRODUCT_HEADERS: tuple[str, ...] = _PRODUCT_HEADERS + ("fuel type",)
    DATE_HEADERS: tuple[str, ...] = _DATE_HEADERS
    UNIT_HEADERS: tuple[str, ...] = _UNIT_HEADERS
    QTY_EXCLUDE: tuple[str, ...] = _QTY_EXCLUDE
    # Whether a bill that leads with its quantity in large type ("1,486" over "therms used") is read. Only the
    # natural gas reader reads it: the others look for other units and layouts, and a number above a unit word
    # is too weak a sign for them.
    HEADLINE_QUANTITY = True
    SUMS_METERS = True  # a bill of several meters that prints its total is read as that total (utility bills only)
    # Quarters and months listed one per row are this document's quantities only for the stationary fuel reader, and
    # only when the document states no quantity or period of its own (see ``_reads_period_rows``).
    PERIOD_ROWS = True
    # Whether "TOTAL 1,273.1 THERMS" inside a line of a dense statement is read as the quantity (the gas reader
    # only, like the headline read).
    INLINE_TOTAL_QUANTITY = True
    # Additional table columns kept on each record: key -> header names (normalized).
    # A fuel log's "Site" / "Facility" column: each line's facility (a log can cover several).
    EXTRA_COLUMNS: dict[str, tuple[str, ...]] = {
        # first, so "Site Address" and "Premises Address" are an address and not a site name ("site", "premises")
        "address": ("service address", "service location", "site address", "premises address"),
        "site": ("site", "site name", "facility", "facility name", "plant", "building", "premises"),
        # A portal export repeats the account on every row.
        "account": ("account", "account number", "account no", "account #", "acct", "acct no", "customer account"),
    }
    ALL_LABELS: tuple[str, ...] = ()  # filled after the module-level label groups
    # A run log that names no fuel still reads as stationary fuel use (fuel left for the reviewer). Only this
    # type takes it: the other fuel and utility types keep their own content checks.
    RUN_LOG_WITHOUT_FUEL: bool = True
    # Whether a unit that cannot be the fuel's (therms on diesel, gallons on natural gas) is flagged / refused. Only the
    # combusted fuels of this extractor have that rule; electricity, thermal energy, mobile fuel and refrigerant do not.
    CHECKS_UNIT_FIT: bool = True
    # Whether a data table is also read by its layout (table_layout.py). Refrigerant service records are not: their periods
    # and amounts (added, recovered, charge) are the refrigerant reader's own.
    USES_LAYOUT: bool = True

    def _dates_day_first(self, rows: Sequence[Row]) -> bool:
        """Day-first or month-first for the document's slash and dash dates: what its dates show (a day over 12), else
        day-first for a semicolon-delimited file (the European convention, with its decimal comma) unless a date shows
        month-first. Never guessed month-first for a file written the European way."""

        texts = self._date_order_texts(rows)
        if slash_dates_are_day_first(texts):
            return True
        if not any(r.delimiter == ";" for r in rows):
            return False
        return not any(int(m.group(2)) > 12 >= int(m.group(1)) for t in texts for m in _SLASH_DATE_RE.finditer(t))

    def _date_order_texts(self, rows: Sequence[Row]) -> list[str]:
        """The cells whose slash dates settle day-first or month-first for the document (all of them here)."""

        return [c.text for r in rows for c in r.cells]

    def handles(self, targets: Sequence[dict]) -> bool:
        return bool(targets) and all(t.get("canonical_type_id") == self.CANONICAL_TYPE_ID for t in targets)

    def _fuel(self, text: str) -> tuple[str, str] | None:
        """(fuel_type, matched keyword) for a fuel this extractor accepts."""

        return detect_fuel(text)

    _plain_lines: bool = True  # off while a type is being decided (``confirms``)
    plain_lines_decide: bool = False  # the pipeline's last check only: a figure read from a line of text may type it

    def confirms(self, parser_output: dict) -> bool:
        """Content check used when the classifier is unsure: the document names a
        combusted fuel *and* states a quantity in a fuel unit (kWh/MWh do not count:
        electricity is Scope 2)."""

        self._plain_lines = self.plain_lines_decide  # a figure read from a line of text alone moves no document off its type
        rows = self._rows(parser_output)
        token = _DAY_FIRST.set(self._dates_day_first(rows))
        try:
            if self._document_fuel(rows) is None and not self._is_fuelless_run_log(rows):
                return False
            records = self._quantity_records(rows)
            unit_hint = self._document_unit(rows)
            for record in records:
                unit_text = record.unit_raw or (unit_hint.raw if unit_hint else None)
                unit = self._find_unit(unit_text) if unit_text else None
                if unit is not None and unit not in ELECTRIC_UNITS:
                    return True
            return False
        finally:
            _DAY_FIRST.reset(token)
            del self._plain_lines

    @staticmethod
    def _fuel_added_index(texts: Sequence[str]) -> int | None:
        """The column of a run log that holds the fuel added (never a level, before/after or stock column)."""

        keyed = [" ".join(t.lower().replace("_", " ").split()) for t in texts]
        for index, text in enumerate(keyed):
            # "Fuel added after run (gal)" is an added-fuel column; a bare "after" or "before" is a level column
            plain = re.sub(r"\b(?:added|refill(?:ed)?|filled)\s+(?:after|following|at the end of|at end of)\b", " ", text)
            if _FUEL_ADDED_RE.search(text) and not _NOT_ADDED_RE.search(plain):
                return index
        # no column of fuel added: the fuel each run used is the log's quantity, but only under a plain header and when
        # no other column could be the quantity. Anything else is read as before.
        used = [i for i, t in enumerate(keyed) if _FUEL_USED_RE.fullmatch(t)]
        if len(used) != 1:
            return None
        others = [t for i, t in enumerate(keyed) if i != used[0]]
        if any(_OTHER_QUANTITY_RE.search(t) and not _NOT_ADDED_RE.search(t) for t in others):
            return None
        if any(_UNIT_HEADER_RE.fullmatch(t) for t in others) and any(
                t and not (_UNIT_HEADER_RE.fullmatch(t) or _NO_QUANTITY_HEADER_RE.fullmatch(t)) for t in others):
            return None
        return used[0]

    def _is_run_log(self, rows: Sequence[Row]) -> bool:
        """A header row with a run-hours column and a fuel-added column: a generator (or pump, or boiler)
        run log."""

        for row in rows:
            if len(row.cells) < 3:
                continue
            texts = [" ".join(_norm(c.text).replace("_", " ").split()) for c in row.cells]
            if any(_RUN_HOURS_RE.search(t) for t in texts) and self._fuel_added_index(texts) is not None:
                return True
        return False

    def _is_fuelless_run_log(self, rows: Sequence[Row]) -> bool:
        """A run log that reads as a stationary one: some generator-type cue, and no vehicle, fleet or
        machine cue (an excavator's hours log is mobile equipment, not a standby generator)."""

        if not (self.RUN_LOG_WITHOUT_FUEL and self._is_run_log(rows)):
            return False
        text = " ".join(c.text for r in rows for c in r.cells).lower().replace("_", " ")
        # "driver" counts only as a column heading (a person called Driver is not a vehicle)
        headings = " ".join(
            c.text for r in rows if any(_RUN_HOURS_RE.search(_norm(x.text).replace("_", " ")) for x in r.cells)
            for c in r.cells).lower().replace("_", " ")
        return (bool(_RUN_LOG_STATIONARY_RE.search(text)) and not _RUN_LOG_MOBILE_RE.search(text)
                and not re.search(r"\bdrivers?\b", headings))

    def reads_as_generator_log(self, parser_output: dict) -> bool:
        """True for a run log of stationary equipment (run hours and fuel per run), whether or not it names the fuel."""

        return self._is_fuelless_run_log(self._rows(parser_output))

    def reads_as_fuelless_run_log(self, parser_output: dict) -> bool:
        """True when the document is a run log that names no fuel (so the reviewer must pick it)."""

        rows = self._rows(parser_output)
        return self._document_fuel(rows) is None and self._is_fuelless_run_log(rows)

    # ---------------------------------------------------------------------------------
    def extract(self, parser_output: dict, targets: Sequence[dict], evidence_id: str) -> ExtractionOutcome:
        token = _DOC_NET_WORDING.set(_net_wording(parser_output))
        try:
            reader = copy.copy(self)  # what one read notes is never seen by another that runs at the same time
            reader.__dict__.pop("_said_somewhere", None)
            reader._more_to_read, reader._run = False, None
            further = copy.copy(reader)  # before anything is noted on the reader
            outcome = reader._extract_document(parser_output, targets, evidence_id)
            outcome.notes[:] = dict.fromkeys(outcome.notes)  # two checks may find the same rows: said once
            self.__dict__.update({k: v for k, v in reader.__dict__.items()  # what the reader noted, as before
                                  if k not in ("_more_to_read", "_run", "_said_somewhere")})
            held = getattr(reader, "_hold_note", None) or (outcome.halt_reason and not outcome.ai_may_read)
            first = self._by_record(outcome)
            if self.first_reading_only or held or not reader._more_to_read or not any(figure for figure, _ in first):
                return outcome
            if len(self._rows(parser_output)) > SECOND_READ_MAX_ROWS:
                outcome.notes.append(read_in_part("the end of the workbook", WORKBOOK_REASON))
                return outcome
            # A second reading goes past rows with no figure and repeated headers. It is taken only when it holds every
            # record of the first; what it adds is flagged and waits for a person (PRO-137).
            further._reads_on = True
            longer = further._extract_document(parser_output, targets, evidence_id)
            longer.notes[:] = dict.fromkeys(longer.notes)
            return self._only_adding(first, outcome, longer)
        finally:
            _DOC_NET_WORDING.reset(token)

    _reads_on = False  # the second reading (see ``extract``)
    first_reading_only = False  # the split check asks for it (``ExtractionService``)
    _more_to_read = False  # the reading met something only the second one goes past
    _run: tuple | None = None  # the last look ahead of ``_passed_by_a_further_reading``

    @staticmethod
    def _by_record(outcome: ExtractionOutcome) -> list[tuple[tuple | None, list[dict]]]:
        """(its figure's place and every value it says, its candidates) of each record; None without a figure."""

        records: dict[Any, list[dict]] = {}
        for candidate in outcome.candidates:
            records.setdefault(candidate.get("record_index"), []).append(candidate)
        out: list[tuple[tuple | None, list[dict]]] = []
        for values in records.values():
            quantity = next((c for c in values if c["field_name"] == "activity_quantity"), None)
            key = None
            if quantity is not None and quantity["normalized_value"] is not None:
                where = quantity["source_reference"]
                key = (where.get("page_number"), where.get("sheet_name"), where.get("cell_or_range"),
                       str(where.get("bounding_box")), StationaryCombustionExtractor._said(values))
            out.append((key, values))
        return out

    @staticmethod
    def _said(values: list[dict]) -> tuple:
        return tuple(sorted((c["field_name"], str(c["normalized_value"]), str(c.get("unit"))) for c in values))

    def _only_adding(self, first: list[tuple[tuple | None, list[dict]]], outcome: ExtractionOutcome,
                     longer: ExtractionOutcome) -> ExtractionOutcome:
        """When ``longer`` holds every record of ``outcome``: those records exactly as the first reading gave them, then
        every other one of ``longer``, flagged and numbered after them. Else ``outcome``."""

        waiting = [key or (None, self._said(values)) for key, values in first]
        added: list[list[dict]] = []
        kept_keys: list[Any] = []  # the longer reading's key of each record the first one has too
        for key, values in self._by_record(longer):
            mine = key or (None, self._said(values))
            if mine in waiting:
                waiting.remove(mine)
                kept_keys.append(values[0].get("record_key"))
            else:
                added.append(values)
        if waiting or not any(c["field_name"] == "activity_quantity" and c["normalized_value"] is not None
                              for values in added for c in values):
            return outcome  # nothing more was read: empty rows alone are no reason to take the longer reading
        # The first reading's records keep their ids, keys and numbers: decisions already taken on them stay theirs.
        if len(first) == 1:  # one record had no number; beside others it would read as the whole document's fields
            for c in outcome.candidates:  # its id stays, so a decision on it still applies
                c.update(record_index=1, record_key=kept_keys[0])
                if isinstance(c.get("source_reference"), dict):
                    c["source_reference"] = {**c["source_reference"], "record_key": kept_keys[0]}
        last = max((c["record_index"] for c in outcome.candidates if c.get("record_index")), default=0)
        for index, values in enumerate(added, start=last + 1):
            for c in values:
                renamed = re.sub(r"^r\d+", f"r{index}", str(c.get("record_key") or f"r{index}"))
                base = re.sub(r"::r\d+$", "", str(c["candidate_id"]))
                c.update(record_index=index, record_key=renamed, candidate_id=f"{base}::r{index}")
                if isinstance(c.get("source_reference"), dict):
                    c["source_reference"] = {**c["source_reference"], "record_key": renamed}
                c["validation_flags"] = list(dict.fromkeys([*c["validation_flags"], POSSIBLE_DOUBLE_COUNT, ADDED_ROW]))
        longer.candidates = [*outcome.candidates, *(c for values in added for c in values)]
        longer.records = len(first) + len(added)
        return longer

    def _passed_by_a_further_reading(self, rows: Sequence[Row], position: int, row: Row, assigned: dict[int, Cell],
                                     header_cells: Sequence[Cell], quantity: int) -> bool:
        """Whether a row with no figure has a row filled like it, with a figure, further on in the same run of rows."""

        def filled(cells: dict[int, Cell]) -> dict[int, str]:
            return {i: _kind(c.text) for i, c in cells.items() if i != quantity and c.text.strip()}

        if not _no_figure(assigned.get(quantity)):
            return False  # words in the quantity cell ("gal", a header) are no usage row
        here, previous = filled(assigned), row
        if not here:
            return False
        run = self._run
        if run is not None and run[0] == (id(rows), row.sheet, row.page, tuple(here.items())) and position <= run[1]:
            return run[2]  # the rows with no figure one after another share one look ahead
        key, at, found = (id(rows), row.sheet, row.page, tuple(here.items())), position, False
        for at, below in enumerate(rows[position:], position):
            if (below.page != row.page or below.sheet != row.sheet or (
                    below.sheet_row is not None and previous.sheet_row is not None
                    and below.sheet_row - previous.sheet_row > 1)):
                break
            cells = self._assign_columns(below, header_cells)
            if filled(cells) != here:
                break
            number = cells.get(quantity)
            if number is not None and parse_number(number.text, quantity=True) is not None:
                found = True
                break
            previous = below
        self._run = (key, at, found)
        return found

    def _extract_document(self, parser_output: dict, targets: Sequence[dict], evidence_id: str) -> ExtractionOutcome:
        document_id = str(parser_output.get("document_id") or "")
        if not document_id:
            raise ValueError("parser_output must include a non-empty 'document_id'.")

        rows = self._rows(parser_output)
        token = _DAY_FIRST.set(self._dates_day_first(rows))
        try:
            paired: list[tuple[Row, Cell, Cell, str]] = []
            if self.CANONICAL_TYPE_ID == CANONICAL_TYPE_ID:
                rows, paired = self._pair_unit_columns(rows)
            outcome = self._extract(rows, parser_output, targets, evidence_id, document_id)
            hidden = [str(n) for n in parser_output.get("hidden_sheets") or []]
            if outcome.candidates and hidden:
                outcome.notes.append("Hidden sheet(s) not read: " + ", ".join(hidden[:10]) + ".")
            if outcome.candidates:
                self._note_estimated_reads(rows, outcome)
                self._note_two_units(rows, outcome)
                if paired:
                    self._note_column_alternates(paired, outcome, parser_output, evidence_id, document_id)
                    self._note_site_of_address(rows, outcome)
                else:
                    self._note_alternate_quantity(rows, outcome, parser_output, evidence_id, document_id)
                self._note_bill_ids(rows, outcome)
                self._note_unplaced_period_rows(rows, outcome)
                self._note_revised_bill(rows, outcome, parser_output, evidence_id, document_id)
            return outcome
        finally:
            _DAY_FIRST.reset(token)

    # -------------------------------------------------------------------------------------
    # What the bill says about itself (bill_notes.py): an estimated read, a revised bill
    # -------------------------------------------------------------------------------------
    @staticmethod
    def _note_estimated_reads(rows: Sequence[Row], outcome: ExtractionOutcome) -> None:
        """Flag the quantity of a bill that says a read was estimated. Never changes the value.

        A sentence about an estimated read covers the bill's quantities. A read-type cell marks its own row;
        a bill with one record has its read-type cells (often on a second page) mark that record."""

        found = bill_notes.estimated_reads(rows)
        if not found.any():
            return
        # A parser block that is one row's alone tells which row a quantity came from; a plain-text
        # document is one block for every line, so there the quantity is found by the number it prints.
        block_rows: dict[str, set[int]] = {}
        for row in rows:
            for cell in row.cells:
                if cell.block_id:
                    block_rows.setdefault(cell.block_id, set()).add(id(row))
        marked = {id(row) for row in found.marked_rows}
        quantities = [c for c in outcome.candidates if c.get("field_name") == "activity_quantity"]
        single = len({c.get("record_index") for c in quantities}) <= 1
        for candidate in quantities:
            blocks = (candidate.get("source_reference") or {}).get("parser_block_ids") or []
            own = {next(iter(ids)) for b in blocks if len(ids := block_rows.get(b, set())) == 1}
            if not own:
                printed = str(candidate.get("raw_value") or "").strip()
                own = {id(r) for r in rows if printed and printed in r.text.split()} if printed else set()
            if found.statement or (single and marked) or (own and own <= marked):
                flags = candidate.setdefault("validation_flags", [])
                if bill_notes.ESTIMATED_FLAG not in flags:
                    flags.append(bill_notes.ESTIMATED_FLAG)

    @staticmethod
    def _note_two_units(rows: Sequence[Row], outcome: ExtractionOutcome) -> None:
        """A bill that prints a conversion factor prints the usage twice (a metered volume or mass and the energy
        billed). The reader takes one number and one unit; the quantity and its unit carry ``unit_ambiguous`` so the
        reviewer checks it is the one the engagement counts. Not where the figure read is what the bill's own working
        comes to, in that unit (``bill_notes.worked_out``). Never changes the value."""

        if not bill_notes.prints_conversion(rows):
            return
        fuels = {c.get("record_index"): c.get("normalized_value")
                 for c in outcome.candidates if c.get("field_name") == "fuel_type"}
        units = {c.get("record_index"): fuel_units.unit_named(str(c.get("raw_value") or ""), thermal=True)
                 for c in outcome.candidates if c.get("field_name") == "activity_unit"}
        stated = {c.get("record_index") for c in outcome.candidates if c.get("field_name") == "activity_quantity"
                  and (printed_values.number_of(c.get("raw_value")), units.get(c.get("record_index"))) in {
                      (number, fuel_units.unit_named(unit, thermal=True))
                      for number, unit in bill_notes.worked_out(rows, fuels.get(c.get("record_index")))}}
        for candidate in outcome.candidates:
            if (candidate.get("field_name") in ("activity_quantity", "activity_unit")
                    and candidate.get("normalized_value") is not None and candidate.get("record_index") not in stated):
                flags = candidate.setdefault("validation_flags", [])
                if bill_notes.UNIT_AMBIGUOUS_FLAG not in flags:
                    flags.append(bill_notes.UNIT_AMBIGUOUS_FLAG)

    # --- one usage in two unit columns (PRO-144) ---------------------------------------------------------------
    def _pair_unit_columns(self, rows: list[Row]) -> tuple[list[Row], list[tuple[Row, Cell, Cell, str]]]:
        """A table that gives each row's usage in a volume and in energy ("CCF used | Therms billed"). Read as two
        quantities it counted twice, so the energy column is read (therms are what a gas utility bills) and the volume
        is kept beside it. Only a table that proves the two are one usage: every row with a volume has its energy, at
        the printed factor, or at a heat content that holds on every row. Returns the rows with the volume column's
        header set aside, and (row, energy cell, volume cell, volume unit) for each paired row."""

        def column(cell: Cell, at: int) -> int:
            return cell.column if cell.column is not None else at

        paired: list[tuple[Row, Cell, Cell, str]] = []
        out = list(rows)
        for position, header in enumerate(rows):
            texts = [_norm(c.text) for c in header.cells]
            found: dict[str, list[tuple[int, str, str]]] = {"energy": [], "volume": []}
            for at, text in enumerate(texts):
                if _NOT_PAIRED_HEADER_RE.search(text):
                    continue
                for kind, pattern in (("energy", _ENERGY_HEADER_RE), ("volume", _VOLUME_HEADER_RE)):
                    if len(hits := pattern.findall(text)) == 1:
                        rest = " ".join(_PAIR_GENERIC_RE.sub(" ", pattern.sub(" ", text)).split())
                        found[kind].append((at, hits[0], rest))
            if len(found["energy"]) != 1 or len(found["volume"]) != 1 or header.hidden:
                continue
            (e_at, e_unit, e_rest), (v_at, v_unit, v_rest) = found["energy"][0], found["volume"][0]
            if e_at == v_at or e_rest != v_rest:
                continue  # "North therms" and "South CCF" are two usages
            e_col, v_col = column(header.cells[e_at], e_at), column(header.cells[v_at], v_at)
            f_col = next((column(c, i) for i, c in enumerate(header.cells) if _FACTOR_HEADER_RE.search(texts[i])), None)
            table: list[tuple[Row, Cell, Cell, str]] = []
            ratios: list[float] = []
            clear = True
            for row in rows[position + 1:]:
                if row.page != header.page or row.sheet != header.sheet:
                    break
                cells = {column(c, i): c for i, c in enumerate(row.cells)}
                energy, volume = cells.get(e_col), cells.get(v_col)
                used = parse_number(volume.text) if volume is not None else None
                billed = parse_number(energy.text) if energy is not None else None
                if used is None:
                    continue
                if billed is None or energy is None or volume is None:
                    clear = False
                    break
                if used[0] == 0 and billed[0] == 0:
                    table.append((row, energy, volume, v_unit))
                    continue
                if used[0] <= 0:
                    clear = False
                    break
                ratio = billed[0] * _THERMS_PER[e_unit] / (used[0] * _CCF_PER[v_unit])
                factor = parse_number(cells[f_col].text) if f_col is not None and f_col in cells else None
                if factor is not None:
                    clear = abs(used[0] * factor[0] - billed[0]) <= max(1.5, abs(billed[0]) * 0.01)
                ratios.append(ratio)
                if not clear or not 0.8 <= ratio <= 1.25:
                    clear = False
                    break
                table.append((row, energy, volume, v_unit))
            if not clear or not ratios or (f_col is None and (len(ratios) < 2 or max(ratios) > 1.05 * min(ratios))):
                continue
            paired.extend(table)
            cells_ = list(header.cells)
            cells_[v_at] = replace(cells_[v_at], text="meter read")  # a header the readers never take as usage
            out[position] = replace(header, cells=cells_)
        return out, paired

    def _note_column_alternates(self, paired: list[tuple[Row, Cell, Cell, str]], outcome: ExtractionOutcome,
                                parser_output: dict, evidence_id: str, document_id: str) -> None:
        """Keep each row's volume as the ``alternate_quantity`` of the record read from its energy figure."""

        def place(reference: dict[str, Any]) -> str:
            return repr([reference.get(k) for k in ("page_number", "sheet_name", "cell_or_range", "bounding_box")])

        at: dict[tuple[str, str], list[tuple[Row, Cell, str]]] = {}
        for row, e, volume, unit in paired:  # in row order: a plain-text document has one place for every row
            reference = self._source_reference(parser_output, Located(e.text, [e], row, CONF_TABLE), document_id)
            at.setdefault((place(reference), e.text), []).append((row, volume, unit))
        for primary in [c for c in outcome.candidates if c.get("field_name") == "activity_quantity"]:
            hits = at.get((place(primary.get("source_reference") or {}), str(primary.get("raw_value"))))
            if not hits:
                continue
            row, volume, unit = hits.pop(0)
            number = parse_number(volume.text, quantity=True)
            if number is None:
                continue
            normalized = fuel_units.normalize_quantity(number[0], unit)
            located = Located(volume.text, [volume], row, CONF_TABLE, context=row.text)
            key, index = primary.get("record_key"), primary.get("record_index")
            label = str(primary.get("display_label") or "")
            suffix = label[label.index(" ("):] if " (" in label else ""
            added = [self._candidate(
                {"field_id": alternate_bill.ALTERNATE_FIELD, "field_label": alternate_bill.ALTERNATE_LABEL + suffix},
                located, number[1], self._clean_number(normalized.value), normalized.unit, document_id, evidence_id,
                key, index, parser_output, ["unit_converted"] if normalized.converted else []),
                self._candidate(
                {"field_id": alternate_bill.BASIS_FIELD, "field_label": alternate_bill.BASIS_LABEL + suffix},
                located, alternate_bill.PRIMARY, alternate_bill.PRIMARY, None, document_id, evidence_id, key, index,
                parser_output, [alternate_bill.TWO_QUANTITIES_FLAG])]
            if key:
                for candidate in added:
                    candidate["source_reference"]["record_key"] = key
            outcome.candidates.extend(added)

    def _note_site_of_address(self, rows: Sequence[Row], outcome: ExtractionOutcome) -> None:
        """"Service address | Alder Plant, 3105 Basin Way": such a download names its site there, not the customer."""

        header = self._facility(rows)[0]
        if header is None or not header.last_resort:
            return
        addresses = {c.get("record_index"): c for c in outcome.candidates if c.get("field_name") == "service_address"}
        for candidate in outcome.candidates:
            address = addresses.get(candidate.get("record_index")) or {}
            named = re.match(r"\s*([^,\d][^,]*?),\s*\d", str(address.get("normalized_value") or ""))
            if candidate.get("field_name") == "facility_name" and named and _is_a_site_name(named.group(1)):
                candidate.update(raw_value=named.group(1), normalized_value=named.group(1),
                                 source_reference=dict(address.get("source_reference") or {}))

    def _note_alternate_quantity(self, rows: Sequence[Row], outcome: ExtractionOutcome, parser_output: dict,
                                 evidence_id: str, document_id: str) -> None:
        """E7 (R40): a gas bill that prints the same usage in a volume and in energy ("1,000 CCF", "Billed therms:
        1,037") keeps the second quantity beside the first, as ``alternate_quantity``, and says which counts by
        default in ``quantity_basis`` (the unit the bill bills in, else the one read). Never changes the first one's
        value. Natural gas bills with one quantity only."""

        if self.CANONICAL_TYPE_ID != CANONICAL_TYPE_ID:
            return
        quantities = [c for c in outcome.candidates if c.get("field_name") == "activity_quantity"]
        if len(quantities) != 1 or quantities[0].get("normalized_value") is None or not quantities[0].get("unit"):
            return
        primary = quantities[0]
        fuel = next((c.get("normalized_value") for c in outcome.candidates if c.get("field_name") == "fuel_type"), None)
        found = alternate_bill.find_alternate(
            rows, float(primary["normalized_value"]), str(primary["unit"]), str(fuel) if fuel else None)
        number = parse_number(found.number, quantity=True) if found is not None else None
        if found is None or number is None:
            return
        try:
            normalized = fuel_units.normalize_quantity(number[0], found.unit)
        except fuel_units.UnitError:
            return
        located = Located(found.number, found.cells, found.row, CONF_NEXT_CELL - 0.1,
                          context=" ".join(c.text for c in found.cells))
        record_key, record_index = primary.get("record_key"), primary.get("record_index")
        flags = ["unit_converted"] if normalized.converted else []
        outcome.candidates.append(self._candidate(
            {"field_id": alternate_bill.ALTERNATE_FIELD, "field_label": alternate_bill.ALTERNATE_LABEL},
            located, number[1], self._clean_number(normalized.value), normalized.unit, document_id, evidence_id,
            record_key, record_index, parser_output, flags))
        printed = str((primary.get("source_reference") or {}).get("text_snippet") or "")
        # PRO-115: gas utilities bill in therms (the CCF is only the meter reading), so the therms count unless the
        # volume is the one the bill calls "billed" and the therms are not.
        # "Billed CCF | 1,000" only names the meter volume by its unit, so it does not make the volume the billed one.
        billed_volume = re.search(r"\bbilled\b(?!\s+(?:ccf|hcf|mcf|volume)\b)", printed, re.IGNORECASE) is not None \
            and re.search(r"\bbilled\b", located.context or "", re.IGNORECASE) is None
        default = alternate_bill.PRIMARY if billed_volume else alternate_bill.ALTERNATE
        outcome.candidates.append(self._candidate(
            {"field_id": alternate_bill.BASIS_FIELD, "field_label": alternate_bill.BASIS_LABEL},
            located, default, default, None, document_id, evidence_id, record_key, record_index, parser_output,
            [alternate_bill.TWO_QUANTITIES_FLAG]))

    def _bill_ids(self, rows: Sequence[Row]) -> list[str]:
        """The bill's own statement date (ISO) and invoice or statement number, as the data quality check
        needs them to tell which earlier bill a revised bill replaces. Empty when the bill prints none."""

        ids: list[str] = []
        dated = self._find_labeled(rows, BILL_DATE_LABELS, accept=lambda v: parse_date(v) is not None)
        if dated is not None and (hit := parse_date(dated.raw)) is not None:
            ids.append(hit[0])
        number = self._find_labeled(
            rows, BILL_NUMBER_LABELS, accept_bare=lambda v: bool(re.match(r"[A-Za-z0-9#-]*\d[\w-]{2,}", v)),
            accept=lambda v: any(len(t) >= 3 and re.search(r"\d", t) for t in v.split())
            and parse_date(v) is None and not v.startswith("$"))
        if number is not None and number.raw.split():
            ids.append(number.raw.split()[0].strip(".,;:").upper())
        return ids

    def _note_bill_ids(self, rows: Sequence[Row], outcome: ExtractionOutcome) -> None:
        """Keep the bill's own identifiers on its quantity's source reference (no extra value to review)."""

        ids = self._bill_ids(rows)
        if not ids:
            return
        for candidate in outcome.candidates:
            if candidate.get("field_name") == "activity_quantity":
                candidate.setdefault("source_reference", {})["bill_ids"] = list(ids)

    @staticmethod
    def _reference_key(reference: str) -> str | None:
        """A printed reference to an earlier bill as a key to match: a date as ISO, a number upper-cased."""

        if reference == bill_notes.REVISED_WITHOUT_REFERENCE:
            return None
        hit = parse_date(reference)
        return hit[0] if hit is not None and hit[1] == 0 else reference.upper()

    def _note_revised_bill(self, rows: Sequence[Row], outcome: ExtractionOutcome, parser_output: dict,
                           evidence_id: str, document_id: str) -> None:
        """When the bill says it replaces an earlier one, keep the reference on every record, so the data
        quality check can suggest marking the earlier bill as superseded (a suggestion only)."""

        revised = bill_notes.revision(rows)
        if revised is None:
            return
        located = Located(revised.reference, [revised.cell], revised.row, CONF_SAME_CELL - 0.04,
                          context=" ".join(revised.cell.text.split()))
        target = {"field_id": bill_notes.REVISES_FIELD, "field_label": bill_notes.REVISES_LABEL}
        seen: dict[tuple[Any, Any], None] = {}
        for candidate in outcome.candidates:
            seen.setdefault((candidate.get("record_key"), candidate.get("record_index")))
        key = self._reference_key(revised.reference)
        for record_key, record_index in seen:
            candidate = self._candidate(
                target, located, revised.reference, revised.reference, None, document_id, evidence_id,
                record_key, record_index, parser_output, [])
            if key is not None:
                candidate["source_reference"]["reference_key"] = key  # what to match the earlier bill's ids with
            outcome.candidates.append(candidate)

    def _extract(self, rows: list[Row], parser_output: dict, targets: Sequence[dict], evidence_id: str,
                 document_id: str) -> ExtractionOutcome:
        if not any(cell.text.strip() for row in rows for cell in row.cells):
            return ExtractionOutcome(
                candidates=[],
                halt_reason={
                    "code": HALT_UNREADABLE,
                    "message": "No readable text was found in the document (for example a scan without a "
                    "text layer while OCR is off, or an empty file). Upload a text-based PDF or enable OCR.",
                },
            )

        doc_fuel = self._document_fuel(rows)
        notes: list[str] = []
        if doc_fuel is None:
            if not self._is_fuelless_run_log(rows):
                return ExtractionOutcome(
                    candidates=[],
                    halt_reason={
                        "code": HALT_UNSUPPORTED,
                        "message": "No combusted fuel (natural gas, fuel oil, propane, diesel, coal or biomass) is "
                        "named anywhere in the document, so it is not stationary-combustion evidence "
                        "(for example a water or electricity bill).",
                    },
                    ai_may_read=not self._steam_bill(rows),
                )
            # Run hours and fuel added, but no fuel named: leave the fuel empty for the reviewer.
            doc_fuel = Located("", [], None, 0.0)
            notes.append("This run log names no fuel. Choose the fuel for each line when you review it.")

        if self.CANONICAL_TYPE_ID == CANONICAL_TYPE_ID and doc_fuel.raw and (named := detect_fuel(doc_fuel.raw)) is not None \
                and named[1] in UNIT_ONLY_GAS_CUES and self._steam_bill(rows):
            # the only sign of a fuel is a heat unit ("therms") and the document names steam, district heat or cooling:
            # purchased energy, not natural gas. Held, never typed as a combusted fuel.
            return ExtractionOutcome(
                candidates=[],
                halt_reason={
                    "code": HALT_UNSUPPORTED,
                    "message": "The document names purchased steam, district heat or cooling and no combusted fuel; "
                    "a heat unit alone (therms) does not make it natural gas. It is not stationary-combustion evidence.",
                },
            )

        unit_hint = self._document_unit(rows)
        self._hold_message = None
        records, more_notes = self._part_records(rows, unit_hint)
        notes.extend(more_notes)
        if not records and self._hold_message:
            return ExtractionOutcome(candidates=[], halt_reason={"code": HALT_UNSUPPORTED, "message": self._hold_message})
        if records and (other := self._other_service_note(rows)) is not None:
            notes.append(other)

        units = {self._find_unit(r.unit_raw or (unit_hint.raw if unit_hint else "")) for r in records}
        if records and units <= ELECTRIC_UNITS and any("electric" in _norm(r.text) for r in rows):
            return ExtractionOutcome(
                candidates=[],
                halt_reason={
                    "code": HALT_UNSUPPORTED,
                    "message": "The quantities are electricity (kWh/MWh) on an electricity bill; purchased "
                    "electricity is Scope 2, not stationary combustion.",
                },
            )

        if self.CANONICAL_TYPE_ID == CANONICAL_TYPE_ID and doc_fuel.raw and (clash := self._column_fuel_clash(doc_fuel, records)):
            return ExtractionOutcome(candidates=[], halt_reason={"code": HALT_UNSUPPORTED, "message": clash})

        parts, split_note = self._statement_parts(rows, unit_hint)
        if parts is None and split_note:
            notes.append(split_note)
        if parts is not None:  # a file of several statements: one record each, numbered in file order
            candidates: list[dict] = []
            part_notes = list(notes) + ([split_note] if split_note else [])
            first_index = 1
            inherited = self._inherited_values(rows, [part for part, *_ in parts])
            by_sheet = bool(parts[0][0]) and parts[0][0][0].sheet is not None
            for part, part_hint, part_records, more in parts:
                if self.SUMS_METERS and part_records and all(
                        self._find_unit(r.unit_raw or (part_hint.raw if part_hint else "")) in ELECTRIC_UNITS
                        for r in part_records):
                    part_notes.append("A statement of electricity in this file is not read as fuel: add it as its own "
                                      "document so that it is counted as purchased electricity.")
                    continue  # another service's statement of a bundle (electricity) is not this reader's
                candidates.extend(self._statement_candidates(
                    part, parser_output, targets, evidence_id, document_id, self._part_energy(part) or doc_fuel,
                    list(part_records), part_hint, first_index=first_index, multi=True,
                    inherited=inherited, tab=part[0].sheet if by_sheet else None))
                first_index += len(with_blank_rows(part_records))
                part_notes.extend(n for n in more if n not in part_notes)
            return ExtractionOutcome(candidates=candidates, records=first_index - 1, notes=part_notes)

        candidates = self._statement_candidates(rows, parser_output, targets, evidence_id, document_id, doc_fuel,
                                                list(records) if records else [None], unit_hint)
        if self.CANONICAL_TYPE_ID == CANONICAL_TYPE_ID and records:
            self._hold_for_unread_rows(rows, records, candidates, notes)
        return ExtractionOutcome(candidates=candidates, records=len(with_blank_rows(records)), notes=notes)

    def _weight_unit_above(self, rows: Sequence[Row], header_row: Row) -> tuple[str, Cell, Row] | None:
        """The one unit of weight stated in the three lines over a header with a "Weight" column that names none."""

        bare = [c for c in header_row.cells if _norm(c.text).strip(" :#") in _BARE_WEIGHT_HEADERS]
        if len(bare) != 1:
            return None
        found: dict[str, tuple[str, Cell, Row]] = {}
        for row in rows[max(0, header_row.index - 3):header_row.index]:
            if row.hidden or row.sheet != header_row.sheet or row.page != header_row.page:
                continue
            cells = [c for c in row.cells if c.text.strip()]
            for cell in cells:
                text = _norm(cell.text).strip(" .:")
                if (len(cells) > 1 and not _is_over(cell, bare[0])) or re.search(r"co2|emission", text):
                    continue
                for match in _STATED_WEIGHT_UNIT_RE.finditer(text):
                    stated = next(g for g in match.groups() if g)
                    unit = self._canonical_unit(stated) or self._find_unit(stated)
                    if unit is not None:
                        found[unit] = (stated, cell, row)
        return next(iter(found.values())) if len(found) == 1 else None

    def _plain_line_records(self, rows: Sequence[Row]) -> list[UsageRecord]:
        """Fuel lines of a bill ("Natural gas 1,200 therms $900", "Coal delivered 24.6 tonnes") or a list of loads
        ("Truck 101 12.5 tons"), read only when every figure with a unit in the file is one of them or their total.
        The lines are taken and the total only checks them, never both. Anything else leaves the quantity empty."""

        fuels: list[tuple[re.Match[str], Row]] = []
        loads: list[tuple[re.Match[str], Row]] = []
        totals: list[float] = []
        for row in rows:
            if row.hidden or row.sheet is not None or row.sheet_row is not None:
                continue
            text = " ".join(row.text.split())
            if _FIGURE_WITH_UNIT_RE.search(text) is None:
                continue
            if (total := _LINES_TOTAL_RE.fullmatch(text)) is not None:
                totals.append(float(total.group("figure").replace(",", "")))
            elif (load := _LOAD_LINE_RE.fullmatch(text)) is not None:
                loads.append((load, row))
            elif ((line := _FUEL_LINE_RE.fullmatch(text)) is not None and self._fuel(line.group("name")) is not None
                  and _LINE_NOT_USE_RE.search(line.group("name")) is None
                  and (line.group("money") or _LINE_USE_WORD_RE.search(line.group("name")))):
                fuels.append((line, row))
            else:
                return []  # a figure of some other kind: which ones are the usage is not clear
        if (fuels and loads) or (loads and len(loads) < 2) or not (fuels or loads) or (len(fuels) > 1 and not (
                len(fuels) == 2 and all(m.group("money") for m, _ in fuels)
                and sum(_names_renewable_gas(_norm(m.group("name"))) for m, _ in fuels) == 1)):
            return []  # two fuel lines may be one gas twice, a running total or last year: which is used is not told
        if len({_norm(m.group(0)[:m.start("figure")]) for m, _ in loads}) != len(loads):
            return []
        lines = fuels or loads
        figures = [float(m.group("figure").replace(",", "")) for m, _ in lines]
        if len({(m.group("unit").lower().rstrip("s")) for m, _ in lines}) != 1:
            return []
        if fuels and len(set(figures)) != len(figures):
            return []  # the same figure twice may be one volume billed twice
        if any(abs(total - sum(figures)) > 0.05 for total in totals):
            return []
        records = []
        for match, row in lines:
            cell, unit = row.cells[0], match.group("unit")
            records.append(UsageRecord(
                quantity=Located(match.group("figure"), list(row.cells), row, CONF_TABLE, context=row.text),
                quantity_cell=True,
                unit_raw=unit,
                unit_located=Located(unit, [cell], row, CONF_TABLE),
                hint=None,
                fuel=Located(match.group("name"), [cell], row, CONF_TABLE) if fuels else None,
            ))
        return records

    def _is_the_only_commodity_line(self, rows: Sequence[Row], header_row: Row, columns: dict[str, int],
                                    text: str) -> bool:
        """Whether ``text`` is a plain "Commodity" line and no other line under the header is the gas by name: with
        one, the two may be the same gas billed twice, and only the named one is read."""

        if not _PLAIN_COMMODITY_RE.fullmatch(_norm(text).strip(" :")):
            return False
        for row in rows[header_row.index + 1:]:
            cell = self._assign_columns(row, header_row.cells).get(columns["product"])
            if cell is not None and _THE_GAS_ITSELF_RE.search(_RENEWABLE_GAS_RE.sub(" ", _norm(cell.text))):
                return False
        return True

    def _adds_up_to_something_else(self, header: Row, column: int, under: Sequence[Row],
                                   records: Sequence[UsageRecord]) -> bool:
        """Whether the lines right under ``header`` hold figures whose sum is not the sum of what was read: a summary
        of the read lines (by unit, by building) adds up to the same and is left alone."""

        theirs: list[float] = []
        for position, row in enumerate(under):
            if row.index != header.index + 1 + position or row.sheet != header.sheet \
                    or len(row.cells) != len(header.cells):
                break  # the block under the header has ended
            if row.hidden or self._total_label_at(row) is not None:
                continue
            cell = StationaryCombustionExtractor._assign_columns(row, header.cells).get(column)
            figure = parse_number(cell.text, quantity=True) if cell is not None else None
            if figure is not None:
                theirs.append(float(figure[0]))
        ours = [(self._printed_figures.get(line.quantity.raw), parse_number(line.quantity.raw, quantity=True))
                for record in records for line in (record, *record.blank_before)]
        read = sum(float(figure[0]) if printed is None else printed for printed, figure in ours if figure is not None)
        return len(theirs) >= 2 and sum(theirs) > 0 and abs(sum(theirs) - read) > max(1.0, 0.001 * read)

    def _hold_for_unread_rows(self, rows: Sequence[Row], records: Sequence[UsageRecord], candidates: list[dict],
                              notes: list[str]) -> None:
        """Every quantity read is kept, flagged for a person, when the file has a fuel table that was not read."""

        unread = self._unread_table_of_another_fuel(rows, records) or self._unread_under_a_heading(rows, records)
        if not unread:
            return
        for candidate in candidates:
            if candidate["field_name"] == "activity_quantity" and self.PERIOD_ROWS_FLAG not in candidate["validation_flags"]:
                candidate["validation_flags"] = [*candidate["validation_flags"], self.PERIOD_ROWS_FLAG]
        notes.append(
            f"{len(unread)} of {len(records) + len(unread)} period rows were not read as records: {', '.join(unread)}. "
            "Check them against the document before accepting.")

    def _unread_under_a_heading(self, rows: Sequence[Row], records: Sequence[UsageRecord]) -> list[str]:
        """The further rows ("B (22.9)") of a column whose heading was read as a label for the figure right under it:
        a two-column PDF table ("Load | Net tons") gives its first line only."""

        if len(records) != 1:
            return []
        head_cell, line = records[0].quantity.label_cell, records[0].quantity.row
        if head_cell is None or line is None or not line.index:
            return []
        head = rows[line.index - 1]
        at = next((i for i, cell in enumerate(head.cells) if cell is head_cell), None)
        if at is None or len(head.cells) != 2 or len(line.cells) != 2:  # wider tables are read as tables
            return []
        found: list[str] = []
        for row in rows[line.index + 1:]:
            if len(row.cells) != len(head.cells) or row.sheet != head.sheet:
                break
            figure = row.cells[at].text.strip()
            if not row.hidden and self._total_label_at(row) is None and _FIGURE_RE.fullmatch(figure):
                found.append(f"{row.cells[0].text.strip()} ({figure})")
        return found

    def _unread_table_of_another_fuel(self, rows: Sequence[Row], records: Sequence[UsageRecord]) -> list[str]:
        """The rows ("2024-01-05 (300)") of a table of the file that holds a usage table whose quantity column (or title) names a fuel, with figures that were not
        read: a "Gasoline gallons" table under the "Diesel gallons" one, or a second "Diesel gallons" table under another
        header that does not add up to what was read. Reading the first alone would give a total that is too low and
        looks complete (PRO-146)."""

        def fuels(text: str) -> set[str]:
            found = self._fuels_in(text)
            if (named := self._fuel(text)) is not None:  # a reader's own fuels too (gasoline on a vehicle log)
                found.add(self._fuel_family(named[0]))
            if _DISTILLATE_RE.search(_norm(text)):  # diesel, distillate and heating oil are one family of fuel
                found = {f for f in found if not re.search(r"diesel|distillate|oil", f)} | {"diesel"}
            return found

        read_rows: set[int] = set()
        read_headers = [[_norm(c.text) for c in rows[r.table_header].cells] for r in records if r.table_header is not None]
        read_fuels: set[str] = set()
        for record in records:
            for line in (record, *record.blank_before):
                if line.quantity.row is not None:
                    read_rows.add(line.quantity.row.index)
            read_fuels |= fuels(record.quantity_header or "")
            if record.fuel is not None:
                read_fuels |= fuels(record.fuel.raw)
        if not read_fuels and (document := self._document_fuel(rows)) is not None:
            read_fuels = fuels(document.raw)  # lines that name no fuel of their own are the document's
        tables: list[tuple[Row, int, list[Row]]] = []  # each table's header, its quantity column and the rows under it
        for row in rows:
            columns = self._usage_header(row, two_columns=True)
            if columns is None and len(row.cells) == 2 and row.cells[1].column is not None:
                # "Unit | Diesel gallons": two columns with no date, so not read as a table, but a fuel and its unit
                text = _norm(row.cells[1].text)
                if self._find_unit(text) and fuels(text) and not self._not_usage(text):
                    columns = {"quantity": 1}
            if columns is not None and not any(re.search(r"\d", c.text) for c in row.cells):
                tables.append((row, columns["quantity"], []))
            elif tables:
                tables[-1][2].append(row)
        for header, column, under in tables:
            if header.hidden or any(row.index in read_rows for row in under):
                continue  # a table some line of which was read: what was left of it is that reading's own business
            # the fuel its quantity column names, else the one-cell title right above it
            named_fuels = fuels(header.cells[column].text)
            above = rows[header.index - 1] if header.index else None
            if not named_fuels and above is not None and len(above.cells) == 1 and above.sheet == header.sheet:
                named_fuels = fuels(above.text)
            if not named_fuels:
                continue
            around = " ".join(_norm(c.text) for r in (above, header) if r is not None for c in r.cells)
            if _NOT_A_SECOND_USE_RE.search(around):
                continue
            if not named_fuels.isdisjoint(read_fuels):
                # the same fuel family: held only under the same name ("Diesel" twice; never "Distillate" under it), and
                # never for the read table's own header repeated
                if self._not_usage(around) or [_norm(c.text) for c in header.cells] in read_headers:
                    continue
                # heating oil beside diesel is further use whatever it adds up to: said, never a silently low total
                read_text = [r.quantity_header or "" for r in records] + [r.fuel.raw for r in records if r.fuel]
                beside = ("heating oil" in around) != any("heating oil" in _norm(text) for text in read_text)
                if not beside and not self._adds_up_to_something_else(header, column, under, records):
                    continue
            found: list[str] = []
            for row in under:
                if row.hidden or row.sheet != header.sheet or self._total_label_at(row) is not None:
                    continue
                cell = StationaryCombustionExtractor._assign_columns(row, header.cells).get(column)
                figure = parse_number(cell.text, quantity=True) if cell is not None else None
                if figure is not None and figure[0] != 0 and cell is not None:
                    found.append(f"{row.cells[0].text.strip()} ({cell.text.strip()})")
            if found:
                return found
        return []

    # --- a file of several statements (EXT-015) -------------------------------------------------------------
    def _part_records(self, rows: Sequence[Row], unit_hint: Located | None) -> tuple[list[UsageRecord], list[str]]:
        """The usage lines of one bill or statement, with a note for anything the reviewer should check.
        The subclasses that read other things (kWh, thermal energy) override this and ``_part_energy``."""

        records = self._quantity_records(rows)
        energy = self._part_energy(rows)
        if not records and self.HEADLINE_QUANTITY:  # extraction only: classification (confirms) never reads these
            records = self._headline_quantity_records(rows)
        if not records and self.INLINE_TOTAL_QUANTITY:  # the weakest read, so it runs only when nothing else found one
            records = self._inline_total_records(rows, energy)
        return self._bill_total_of_meters(records, rows), []

    OTHER_SERVICE = "electricity"  # what the other service of a combined bill is, from this reader's side

    def _other_service_note(self, rows: Sequence[Row]) -> str | None:
        """A combined gas and electric bill is read as the one type the file was classified as; the other service is
        another document type and is not read from it. Said, so that it is not missed in silence."""

        if not self.SUMS_METERS or not self._has_other_service(rows):
            return None
        return (f"This file also holds another service ({self.OTHER_SERVICE}: a second usage table in another unit). "
                "Only this file's own type is read here: add the other service as a document of its own, for example "
                "its page on its own, so that it is counted too.")

    def _has_other_service(self, rows: Sequence[Row]) -> bool:
        from backend.app.services.electricity_extractor import ElectricityExtractor  # it imports this module

        electric = ElectricityExtractor()
        return any(electric._record_unit(r, None) in ELECTRIC_UNITS for r in electric._quantity_records(rows))

    # --- one bill of several meters: the bill's own total, not a record per meter ------------------------------
    _METER_TOTAL_RE = re.compile(
        r"\btotal\b(?:[^\d\n]{0,40}?)(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)", re.IGNORECASE)
    _BILLED_AS_RE = re.compile(
        r"=\s*(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z][A-Za-z0-9]{1,9})\b"
        r"(?:\s+(?:billed|delivered|used|consumed))?", re.IGNORECASE)
    _TOTAL_REACH = 4  # rows under a meter table in which its total is looked for

    def _bill_total_of_meters(self, records: list[UsageRecord], rows: Sequence[Row]) -> list[UsageRecord]:
        """A bill whose usage table lists several meters, and which prints the total of them right under the table
        ("Total all meters: 471,340 kWh", "Total kWh 268,260", "Total CCF 11,633 x therm factor = 12,037 THERMS
        billed"), is one reading: the bill's total. The total is taken only when it equals the meters' sum
        (so it is the sum of exactly the lines read), and the unit the bill prices by wins when it prints one
        ("= 12,037 THERMS billed"). Anything else (no total, a total that does not add up, one meter) is left
        as it was read, one record per line."""

        if not self.SUMS_METERS or len(records) < 2:
            return records
        by_table: dict[str, list[UsageRecord]] = {}
        for record in records:
            by_table.setdefault((record.quantity.context or "").split(" | ", 1)[0], []).append(record)
        out: list[UsageRecord] = []
        for table in by_table.values():
            if not self._one_place_and_period(table):
                out.extend(table)  # meters at different sites or on different periods are not one bill's reading
                continue
            table = self._without_read_total(table, out)
            meters = {_norm(r.hint) for r in table if r.hint and r.hint_kind == "meter" and r.hint.strip()}
            total = self._printed_meter_total(table, rows) if len(table) >= 2 and len(meters) == len(table) else None
            out.extend([total] if total is not None else table)
        order = {id(r): i for i, r in enumerate(records)}
        return sorted(out, key=lambda r: order.get(id(r), len(records)))

    def _one_place_and_period(self, table: list[UsageRecord]) -> bool:
        """Whether the meter lines of a table all say the same place and the same dates (a line that says none says the
        bill's). A street address or a date on a meter's own line that differs from another's means the meters are
        not one reading."""

        def trait(record: UsageRecord) -> tuple[frozenset[str], tuple[str, ...]]:
            row = record.quantity.row
            texts = [c.text for c in row.cells if c not in record.quantity.cells] if row is not None else []
            places = {_name_key(t) for t in texts if _STREET_LINE_RE.match(t) and not self._find_unit(t)}
            if (extra := record.extra.get("address")) is not None:
                places.add(_name_key(extra.raw))
            dates = tuple(d for t in texts for d in parse_dates(t))
            if record.start is not None and record.end is not None:
                dates = (*dates, *parse_dates(record.start.raw), *parse_dates(record.end.raw))
            return frozenset(places), dates

        meters = [r for r in table if r.hint and r.hint_kind == "meter"]
        return len({trait(r) for r in meters}) <= 1

    def _without_read_total(self, table: list[UsageRecord], out: list[UsageRecord]) -> list[UsageRecord]:
        """The table reader may have read the bill's total line itself as a last record ("Billing demand 1,058 kW |
        Total 509,560 kWh"): a line labelled total whose figure is the sum of the meters above it. It is then the one
        reading and the meters are dropped; the table is returned unchanged when it is not so."""

        if len(table) < 3:
            return table
        *lines, last = table
        cell = last.quantity.cells[0] if last.quantity.cells else None
        if cell is None or re.match(r"\s*total\b", cell.text, re.IGNORECASE) is None:
            return table
        numbers = [record_number(r) for r in lines]
        total = record_number(last)
        units = {self._find_unit(r.unit_raw) for r in lines if r.unit_raw}
        if (not all(numbers) or total is None or len(units) != 1 or None in units
                or not all(r.hint and r.hint_kind == "meter" for r in lines)):
            return table
        wanted = math.fsum(n[0] for n in numbers if n)
        if abs(total[0] - wanted) > SUMMARY_TOLERANCE * wanted:
            return table
        out.append(replace(last, unit_raw=lines[0].unit_raw, unit_located=lines[0].unit_located, hint=None,
                           hint_kind=None, start=lines[0].start, end=lines[0].end, fuel=lines[0].fuel))
        return []

    def _printed_meter_total(self, table: list[UsageRecord], rows: Sequence[Row]) -> UsageRecord | None:
        units = {self._find_unit(r.unit_raw) if r.unit_raw else None for r in table}
        numbers = [record_number(r) for r in table]
        last_row = max((r.quantity.row.index for r in table if r.quantity.row is not None), default=None)
        if len(units) != 1 or None in units or not all(numbers) or last_row is None:
            return None
        wanted = math.fsum(n[0] for n in numbers if n)
        page = table[-1].quantity.row.page if table[-1].quantity.row is not None else None
        for row in rows[last_row + 1:last_row + 1 + self._TOTAL_REACH]:
            if row.page != page:
                break
            for cell in row.cells:
                found = self._METER_TOTAL_RE.search(cell.text)
                if found is not None and _MONEY_TOTAL.search(cell.text[found.start():found.start("num")]):
                    continue  # "Total amount due $3,000.00" is money, not usage
                if found is None or abs(float(found.group("num").replace(",", "")) - wanted) > SUMMARY_TOLERANCE * wanted:
                    continue
                number, unit_raw, unit_cell = found.group("num"), table[0].unit_raw, table[0].unit_located
                billed = self._BILLED_AS_RE.search(cell.text, found.end())
                if billed is not None and (billed_unit := self._canonical_unit(billed.group("unit"))) is not None \
                        and billed_unit != self._canonical_unit(unit_raw or ""):
                    number, unit_raw = billed.group("num"), billed.group("unit")
                    unit_cell = Located(billed.group("unit"), [cell], row, CONF_TABLE)
                quantity = Located(number, [cell], row, CONF_TABLE, context=f"{table[0].quantity.context or ''}")
                quantity.context = f"{(table[0].quantity.context or '').split(' | ', 1)[0]} | {row.text}"
                return UsageRecord(quantity=quantity, unit_raw=unit_raw, unit_located=unit_cell, hint=None,
                                   start=table[0].start, end=table[0].end, fuel=table[0].fuel)
        return None

    def _inherited_values(self, rows: Sequence[Row], parts: Sequence[Sequence[Row]]) -> dict[str, Located | None]:
        """What a statement of a bundle that does not name its own takes from the bundle: its facility, address,
        supplier, account and meter. A value is taken only when the statements that do name one agree on it
        (two accounts in one file are two accounts: a statement that names none is not given either).
        Sheets of a workbook are never a bundle: a sheet takes nothing from another."""

        if parts and parts[0] and parts[0][0].sheet is not None:
            return {}

        def own(read: Callable[[Sequence[Row]], Located | None]) -> Located | None:
            found = {(v.raw or "").strip().lower(): v for part in parts if (v := read(part)) is not None}
            if len(found) > 1:
                return None
            return next(iter(found.values()), None) or read(rows)

        for read in (lambda r: self._address(r) or self._facility(r)[1], self._account, self._bill_meter):
            if len({(v.raw or "").strip().lower() for part in parts if (v := read(part)) is not None}) > 1:
                return {}  # the statements are at different places (or accounts): none speaks for the bundle
        facility = own(lambda r: self._facility(r)[0])
        address = own(lambda r: self._address(r) or self._facility(r)[1])
        return {"facility_name": facility, "service_address": address, "supplier_name": own(self._supplier),
                "account_number": own(self._account), "meter_number": own(self._bill_meter)}

    def _part_energy(self, rows: Sequence[Row]) -> Located | None:
        """What one statement says it is for (its fuel, or its energy type)."""

        return self._document_fuel(rows)

    def _apply_inherited(self, document_values: dict[str, Located | None], rows: Sequence[Row],
                         inherited: dict[str, Located | None] | None) -> None:
        """A statement of a bundle is one unit: when it names its own service address, account or meter and any of
        them differs from the bundle's, it takes nothing from the bundle (it is placed on what it says). Else what
        it does not name comes from the bundle."""

        if not inherited:
            return
        own_values = (("service_address", self._address(rows) or self._facility(rows)[1]),
                      ("account_number", self._account(rows)), ("meter_number", self._bill_meter(rows)))
        for name, own in own_values:
            theirs = inherited.get(name)
            if own is not None and (theirs is None or _name_key(own.raw) != _name_key(theirs.raw)):
                return
        for name, value in inherited.items():
            document_values[name] = document_values.get(name) or value

    def _record_period(self, rows: Sequence[Row], record: UsageRecord | None,
                       document_period: tuple[Located | None, Located | None],
                       ) -> tuple[Located | None, Located | None]:
        """The period printed with a record's own usage. On the page the quantity was read from, only a strong
        period counts: a labelled range at the start of a cell ("Billing Period: ..."), never a period that is
        mentioned ("Compared with last period", "Same month last year", "Rates effective ..."). Failing that, the
        nearest earlier page that states one: the statement's own cover. A page that is a notice, reminder or
        estimate (no usage, another statement) is passed over. When none is found the file's period stands
        (and a file whose period is unclear stays unclear). A reading with a period of its own keeps it."""

        from backend.app.services import statement_segments as seg  # it imports this module

        page = record.quantity.row.page if record is not None and record.quantity.row is not None else None
        if (record is None or record.start or record.end or page is None
                or (document_period[0] is None and document_period[1] is None)):
            return document_period
        pages = sorted({r.page for r in rows if r.page is not None})
        for candidate in [page, *reversed([p for p in pages if p < page])]:
            page_rows = [r for r in rows if r.page == candidate]
            if candidate != page and seg.is_notice_page(page_rows):
                continue
            row = seg.strong_period_row(page_rows)
            if row is None:
                continue
            found = self._document_period([row])
            if found[0] is not None and found[1] is not None:
                return found  # one end of a period (a "Service from" line on its own) is not the period of the page
        return document_period

    def _total_check_candidate(self, record: UsageRecord, document_id: str, evidence_id: str,
                               record_key: str | None, record_index: int | None, parser_output: dict) -> dict:
        """The open item on a record of a statement of account whose total differs from its invoices'."""

        message = record.total_check or ""
        located = Located(message, record.quantity.cells, record.quantity.row, CONF_SAME_CELL - 0.04, context=message)
        target = {"field_id": STATEMENT_TOTAL_FIELD, "field_label": STATEMENT_TOTAL_LABEL}
        return self._candidate(target, located, message, message, None, document_id, evidence_id, record_key,
                               record_index, parser_output, [])

    def _statement_parts(self, rows: list[Row], unit_hint: Located | None,
                         ) -> tuple[list[tuple[list[Row], Located | None, list[UsageRecord], list[str]]] | None,
                                    str | None]:
        """The statements of a file holding several: each part's rows, unit hint, usage records and notes,
        and a note for the reviewer when the file may hold more statements than were told apart (None for
        the parts when the file is read whole: it is a single statement, a clean cut is not possible, or
        fewer than two of its parts hold a reading)."""

        from backend.app.services.statement_segments import SPLIT_NOTE, split_statements  # it imports this module

        sheets, sheet_note = self._sheet_parts(rows, unit_hint)
        if sheets is not None or sheet_note:
            return sheets, sheet_note
        split = split_statements(rows)
        if split.parts is None:
            return None, split.note
        flags = split.summaries or (False,) * len(split.parts)
        found: list[tuple[list[Row], Located | None, list[UsageRecord], list[str]]] = []
        summary_at: set[int] = set()  # positions in ``found`` of statements of account
        for part, is_summary in zip(split.parts, flags):
            part_hint = self._document_unit(part) or unit_hint
            records, more = self._part_records(part, part_hint)
            if records:
                if is_summary:
                    summary_at.add(len(found))
                found.append((part, part_hint, records, more))
        if summary_at:
            found, dropped = self._reconcile_summaries(found, summary_at)
            if dropped:
                return found, split.note  # the invoices alone: even one is a statement read on its own pages
        if len(found) < 2:
            return None, SPLIT_NOTE
        return found, split.note

    def _sheet_parts(self, rows: Sequence[Row], unit_hint: Located | None,
                     ) -> tuple[list[tuple[list[Row], Located | None, list[UsageRecord], list[str]]] | None, str | None]:
        """A workbook whose visible sheets each hold usage lines: every sheet is read on its own rows (hidden sheets
        were never turned into rows) and nothing is ever left out. A sheet that may repeat another is kept, its lines
        flagged ``possible_double_count`` (``_flag_repeats``). The first ``MAX_SHEETS_READ`` sheets that hold usage
        are read; the note says how many were not. ``(None, note)`` when fewer than two sheets hold a reading: the
        workbook is read whole, as before. A sheet with a pivot, notes or a chart and no usage lines adds nothing."""

        names = list(dict.fromkeys(r.sheet for r in rows if r.sheet is not None))
        if len(names) < 2:
            return None, None
        found: list[tuple[list[Row], Located | None, list[UsageRecord], list[str]]] = []
        unread = 0
        repeats = self._repeating_sheets(rows)
        for name in names:
            if name in repeats:  # a consolidated sheet restates the others: counted once, on their own sheets
                continue
            part = [replace(row, index=n) for n, row in enumerate(r for r in rows if r.sheet == name)]
            part_hint = self._document_unit(part) or unit_hint
            records, more = self._part_records(part, part_hint)
            if not records:
                continue
            if len(found) >= MAX_SHEETS_READ:
                unread += 1
                continue
            found.append((part, part_hint, records, more))
        note = (f"{unread} more sheet(s) with usage lines were not read (only the first {MAX_SHEETS_READ} are)."
                if unread else None)
        if len(found) < 2:
            return None, note
        self._flag_repeats(found)
        if note:
            found[0][3].append(note)
        return found, None

    @staticmethod
    def _repeating_sheets(rows: Sequence[Row]) -> set[str]:
        """Sheets that only repeat other sheets of the workbook (see table_layout.rollup_sheets)."""

        from backend.app.services import table_layout  # it imports this module

        try:
            return table_layout.rollup_sheets(table_layout.layout_tables(rows))
        except (ValueError, KeyError, IndexError, TypeError, OverflowError, AttributeError):
            return set()

    _SUMMARY_TAB = re.compile(r"\b(?:totals?|summary|recap|annual|overall|ytd|year|yearly|grand|all|combined|consolidated|company|portfolio)\b", re.IGNORECASE)

    def _summary_like(self, part: Sequence[Row], records: Sequence[UsageRecord]) -> bool:
        """Whether a sheet looks like a summary: its tab name says total, summary, recap or year, or none of its lines
        carries a date. Judged on the tab and the dates, never on the words in the body."""

        return bool(self._SUMMARY_TAB.search(part[0].sheet or "")) or not any(r.start or r.end for r in records)

    def _flag_repeats(self, found: list[tuple[list[Row], Located | None, list[UsageRecord], list[str]]]) -> None:
        """Sheets of one workbook often repeat each other: a summary over the detail, a copied sheet, a recap. Nothing
        is dropped (two sites can print the same rows): a sheet that may repeat another keeps all its lines, each
        flagged ``possible_double_count`` with the sheet it may repeat, and no quantity counts until a person accepts it.

        Which sheet is flagged: for two sheets that repeat each other, the one that looks like a summary (tab name or no
        dated line), else the smaller, else the later; the dated detail sheet is the primary. Rules, per pair: all the
        lines of one (same dates, same amount) are on the other; or all its amounts are on the other(s) (two or more
        lines): the whole sheet is flagged. Some lines in common: only those lines, on both sheets. And a sheet that
        looks like a summary whose total equals the other sheets' total is flagged. Amounts alone count only for a sheet
        with undated lines."""

        def sig(record: UsageRecord, hint: Located | None) -> tuple[Any, ...] | None:
            amount = self._amount(record, hint)
            if amount is None:
                return None
            when = (_name_key(record.start.raw) if record.start else "", _name_key(record.end.raw) if record.end else "")
            return (when, round(amount[0], 6), amount[1])

        count = len(found)
        sigs = [[sig(r, hint) for r in records] for _, hint, records, _ in found]
        counts = [Counter(x for x in row if x is not None) for row in sigs]
        amounts = [Counter(x[1:] for x in row if x is not None) for row in sigs]
        totals: list[dict[Any, float]] = []
        for row in sigs:
            total: dict[Any, float] = {}
            for x in row:
                if x is not None:
                    total[x[2]] = total.get(x[2], 0.0) + x[1]
            totals.append(total)
        names = [str(f[0][0].sheet) for f in found]
        like = [self._summary_like(f[0], f[2]) for f in found]
        undated = [not any(r.start or r.end for r in f[2]) for f in found]
        whole: dict[int, list[int]] = {}  # sheet -> the sheets it may repeat (all its lines flagged)
        some: dict[int, dict[int, set[int]]] = {}  # sheet -> other sheet -> positions of its lines in common

        def secondary(i: int, j: int, i_in_j: bool, j_in_i: bool) -> int:
            if like[i] != like[j]:
                return i if like[i] else j
            if i_in_j != j_in_i:
                return i if i_in_j else j
            return max(i, j)

        for i in range(count):
            for j in range(i + 1, count):
                if not counts[i] or not counts[j]:
                    continue
                i_in_j, j_in_i = not (counts[i] - counts[j]), not (counts[j] - counts[i])
                # amounts alone say little when both sheets date their lines (fixed monthly deliveries repeat): only a
                # sheet with undated lines (a recap) is judged on them
                by_amount = undated[i] or undated[j]
                a_in_b = by_amount and sum(amounts[i].values()) >= 2 and not (amounts[i] - amounts[j])
                b_in_a = by_amount and sum(amounts[j].values()) >= 2 and not (amounts[j] - amounts[i])
                if i_in_j or j_in_i or a_in_b or b_in_a:
                    flagged = secondary(i, j, i_in_j or a_in_b, j_in_i or b_in_a)
                    whole.setdefault(flagged, []).append(j if flagged == i else i)
                    continue
                for first, other in ((i, j), (j, i)):
                    common = {pos for pos, x in enumerate(sigs[first]) if x is not None and counts[other][x]}
                    if common:
                        some.setdefault(first, {}).setdefault(other, set()).update(common)
        for i in range(count):
            others = [j for j in range(count) if j != i and counts[j]]
            if i in whole or not counts[i] or not others or len(totals[i]) != 1:
                continue
            if all(j in whole for j in others):
                continue  # the others are already flagged as repeats of this one: flagging it too would leave nothing
            unit = next(iter(totals[i]))
            other_total = sum(totals[j].get(unit, 0.0) for j in others)
            if other_total <= 0 or not all(set(totals[j]) <= {unit} for j in others):
                continue
            equal = abs(totals[i][unit] - other_total) <= SUMMARY_TOLERANCE * other_total
            if equal and like[i]:
                whole[i] = others
        for i in range(count):  # a sheet whose every period equals the same period summed over two or more other sheets
            if i in whole or not counts[i]:
                continue
            by_period: list[dict[Any, float]] = []
            for k in range(count):
                period_sums: dict[Any, float] = {}
                for x in sigs[k]:
                    if x is not None and x[0] != ("", ""):
                        period_sums[(x[0], x[2])] = period_sums.get((x[0], x[2]), 0.0) + x[1]
                by_period.append(period_sums)
            mine = by_period[i]
            others = [k for k in range(count) if k != i and by_period[k]]
            if len(mine) >= 2 and len(others) >= 2 and all(
                    abs(value - sum(by_period[k].get(key, 0.0) for k in others)) <= SUMMARY_TOLERANCE * value
                    for key, value in mine.items() if value > 0):
                whole[i] = [k for k in others if any(key in by_period[k] for key in mine)]
        for i, (part, _hint, records, more) in enumerate(found):
            messages: dict[int, str] = {}
            if i in whole:
                label = ", ".join(f"'{names[j]}'" for j in dict.fromkeys(whole[i]))
                text = f"may repeat sheet {label}: check before accepting"
                messages = dict.fromkeys(range(len(records)), text)
            else:
                for other, positions in some.get(i, {}).items():
                    for pos in positions:
                        messages.setdefault(pos, f"may repeat sheet '{names[other]}': check before accepting")
            for pos, text in messages.items():
                records[pos].double_count = text
            if messages:
                note = f"Sheet '{names[i]}' " + next(iter(messages.values())) + "."
                more.append(note)

    def _amount(self, record: UsageRecord, hint: Located | None) -> tuple[float, str | None] | None:
        number = record_number(record)
        if number is None:
            return None
        return number[0], self._find_unit(record.unit_raw or (hint.raw if hint else ""))

    def _reconcile_summaries(self, found: list[tuple[list[Row], Located | None, list[UsageRecord], list[str]]],
                             summary_at: set[int]) -> tuple[list[tuple[list[Row], Located | None,
                                                                       list[UsageRecord], list[str]]], bool]:
        """A statement of account beside the invoices it lists. When the file's invoices for its account cover
        its period and their quantities add up to its total (within 0.5%), it restates them and is left out.
        When they cover it but do not add up, or cover only part of it, everything is kept and every record of
        the statement of account is flagged for double counting (the flag is an open item for the category).
        A statement of account with no invoice of its account and period in the file is a reading of its own."""

        from backend.app.services import statement_segments as seg

        def first_period(part: list[Row]) -> tuple[str, str] | None:
            return next((p for r in part if (p := seg.statement_period(r)) is not None), None)

        dropped: set[int] = set()
        notes: list[str] = []
        for at in sorted(summary_at):
            part, hint, records, _ = found[at]
            accounts, period = seg.accounts_of(part), seg.summary_period(part)
            if not accounts:
                continue
            invoices = [(i, p) for i, (other, _h, _r, _m) in enumerate(found)
                        if i not in summary_at and accounts & seg.accounts_of(other)
                        and (p := first_period(other)) is not None and (period is None or seg.inside(p, period))]
            if not invoices:
                continue
            amounts = [a for r in records if (a := self._amount(r, hint)) is not None]
            billed = [a for i, _ in invoices for rec in found[i][2] if (a := self._amount(rec, found[i][1])) is not None]
            values = sorted(v for v, _ in amounts)
            total = values[-1] if len(values) > 1 and abs(values[-1] - sum(values[:-1])) <= SUMMARY_TOLERANCE * values[-1] \
                else sum(values)
            summed = sum(v for v, _ in billed)
            units = {u for _, u in amounts} | {u for _, u in billed}
            unit = next(iter(units)) if len(units) == 1 else None
            covered = period is not None and seg.covers(period, [p for _, p in invoices])
            if covered and unit is not None and total > 0 and abs(total - summed) <= SUMMARY_TOLERANCE * total:
                dropped.add(at)
                notes.append(ACCOUNT_SUMMARY_NOTE)
                continue
            label = f" {unit}" if unit else ""
            message = (f"Statement of account total {total:,.1f}{label} differs from its invoices {summed:,.1f}{label}"
                       + (" (it prints no period)" if period is None
                          else "" if covered else " (they cover only part of its period)")
                       + "; check for double counting.")
            own_period = self._document_period(part)
            for record in records:
                record.total_check = message
                if (period is not None and record.start is None and record.end is None
                        and own_period[0] is None and own_period[1] is None):
                    # no period line of its own: it keeps the span of the periods it lists (else it has none)
                    record.start = Located(period[0], record.quantity.cells, record.quantity.row,
                                           record.quantity.confidence, context=f"{period[0]} - {period[1]}")
                    record.end = Located(period[1], record.quantity.cells, record.quantity.row,
                                         record.quantity.confidence, context=f"{period[0]} - {period[1]}")
            notes.append(message)
        kept = [item for i, item in enumerate(found) if i not in dropped]
        if kept and notes:
            kept[0][3].extend(n for n in dict.fromkeys(notes) if n not in kept[0][3])
        return kept, bool(dropped)

    def _statement_candidates(self, rows: list[Row], parser_output: dict, targets: Sequence[dict], evidence_id: str,
                              document_id: str, doc_fuel: Located, record_list: Sequence[UsageRecord | None],
                              unit_hint: Located | None, *, first_index: int = 1,
                              multi: bool | None = None,
                              inherited: dict[str, Located | None] | None = None,
                              tab: str | None = None) -> list[dict]:
        """One bill's (or one statement's) candidates: its own facility, address, supplier, account and
        period, and one set of fields per usage record, numbered from ``first_index``."""

        record_list = with_blank_rows(record_list)
        self._resolve_empty_fuel(rows, [r for r in record_list if r is not None])
        self._keep_each_lines_fuel(rows, [r for r in record_list if r is not None], doc_fuel)
        document_values: dict[str, Located | None] = {
            "facility_name": None,
            "service_address": None,
            "supplier_name": self._supplier(rows),
            "account_number": self._account(rows),
            "meter_number": self._bill_meter(rows),
            "statement_date": self._statement_date(rows),
        }
        facility, address_from_facility = self._facility(rows)
        document_values["facility_name"] = facility
        document_values["service_address"] = self._address(rows) or address_from_facility
        self._apply_inherited(document_values, rows, inherited)
        tab_located = self._tab_facility(rows, tab) if document_values["facility_name"] is None else None
        if tab_located is not None:
            document_values["facility_name"] = tab_located
        period = self._document_period(rows)
        heat = self._heat_content(rows)
        volumes = printed_values.gas_volumes(row.text for row in rows) if heat is not None else []

        candidates: list[dict] = []
        reasons: dict[str, str | None] = {}
        run_headers: dict[tuple[str | None, int | None], list[Row]] | None = None  # found once, when first asked for
        multi = len(record_list) > 1 if multi is None else multi
        for index, record in enumerate(record_list, start=first_index):
            record_values = self._record_values(record, self._record_period(rows, record, period), doc_fuel, unit_hint,
                                                rows)
            record_index = index if multi else None
            record_key = self._record_key(index, record, record_values) if multi else None
            record_candidates: list[dict] = []
            for target in targets:
                field_id = str(target.get("field_id") or "")
                if field_id in DOCUMENT_FIELDS:
                    header = document_values.get(field_id)
                    own = self._record_own_value(field_id, record)
                    if field_id == "facility_name" and own is None and record is not None \
                            and (header is None or header.last_resort):  # the document names no facility of its own
                        if run_headers is None:
                            run_headers = self._run_log_headers(rows)
                        own = self._run_log_location(run_headers, record)
                    if field_id == "facility_name" and header is not None and header.last_resort and record is not None \
                            and record.extra.get("address") is not None:
                        header = None  # the customer is not a site: a record with its own address is placed by it
                    candidate = self._candidate_for_text(
                        target, own or header, document_id, evidence_id, record_key,
                        record_index, parser_output, field_id)
                    self._annotate_document_value(candidate, field_id, header, own, record, multi, rows, reasons, parser_output)
                    if tab_located is not None and header is tab_located and own is None:
                        candidate["validation_flags"] = [*candidate["validation_flags"], FACILITY_FROM_TAB_NAME]
                        candidate["source_reference"]["sheet_name"] = tab
                    record_candidates.append(candidate)
                elif field_id in RECORD_FIELDS:
                    candidate = self._record_candidate(
                        target, record_values, document_id, evidence_id, record_key, record_index, parser_output)
                    if (field_id == "fuel_type" and multi and record is not None and record.fuel is None
                            and candidate.get("raw_value") is not None):
                        stated = record.fuel_stated if record.fuel_empty else doc_fuel
                        if stated is not None and stated.cells:
                            self._mark_carried(candidate, stated, record)  # one fuel named once for the whole log
                    record_candidates.append(candidate)
                else:
                    record_candidates.append(self._missing(target, document_id, evidence_id, record_key,
                                                           record_index, ["unsupported_extraction_method"]))
            if heat is not None:  # the bill's own heat content, for each of its records (a reviewer accepts it)
                located, value, unit = heat
                heat_candidate = self._candidate(
                    {"field_id": HEAT_CONTENT_FIELD, "field_label": HEAT_CONTENT_LABEL}, located, located.raw, value,
                    unit, document_id, evidence_id, record_key, record_index, parser_output, ["unit_converted"])
                heat_candidate["source_reference"][printed_values.GAS_VOLUMES] = volumes  # what its printed unit follows from
                record_candidates.append(heat_candidate)
            if record is not None and record.unit_note:
                note_flag = "unit_from_sheet_note" if record.unit_note == "applied" else "sheet_note_unit_not_fit"
                for candidate in record_candidates:
                    if (candidate.get("field_name") in ("activity_quantity", "activity_unit")
                            and note_flag not in candidate["validation_flags"]):
                        candidate["validation_flags"] = [*candidate["validation_flags"], note_flag]
            if record is not None and record.id_length_differs:
                for candidate in record_candidates:
                    if METER_ID_LENGTH_DIFFERS not in candidate["validation_flags"]:
                        candidate["validation_flags"] = [*candidate["validation_flags"], METER_ID_LENGTH_DIFFERS]
            if record is not None and record.double_count:
                for candidate in record_candidates:
                    if POSSIBLE_DOUBLE_COUNT not in candidate["validation_flags"]:
                        candidate["validation_flags"] = [*candidate["validation_flags"], POSSIBLE_DOUBLE_COUNT]
            if record is not None and record.total_check:
                record_candidates.append(self._total_check_candidate(
                    record, document_id, evidence_id, record_key, record_index, parser_output))
            if multi:
                label = self._record_display(index, record, record_values)
                for candidate in record_candidates:
                    candidate["display_label"] = f"{candidate['display_label']} ({label})"
                    # Downstream (approved evidence, methodology values) groups by source_reference.record_key.
                    candidate["source_reference"]["record_key"] = record_key
                    if record is not None and record.hint_kind:  # what the id in the key is: a meter, or not
                        candidate["source_reference"]["record_id_kind"] = record.hint_kind
            candidates.extend(record_candidates)
        return candidates

    # =================================================================================
    # Layout
    # =================================================================================
    @staticmethod
    def _csv_row_cells(block: dict, text: str, csv_tables: list[dict]) -> tuple[str, ...] | None:
        """The parser's own cells for a CSV text block (the table row at the block's position), or None when the block is
        not a CSV row or the table row does not match the block's text (then the joined text is split as before)."""

        match = re.fullmatch(rf"{re.escape(_CSV_BLOCK_PREFIX)}r\d+-b(\d+)", str(block.get("block_id") or ""))
        if not match or not csv_tables:
            return None
        rows = csv_tables[0].get("rows")
        position = int(match.group(1)) - 1
        if not isinstance(rows, list) or not 0 <= position < len(rows) or not isinstance(rows[position], list):
            return None
        values = tuple(str(v) for v in rows[position])
        if " | ".join(v.strip() for v in values) != str(block.get("text") or ""):
            return None
        return tuple(_plain_hyphens(v) for v in values)

    def _rows(self, parser_output: dict) -> list[Row]:
        cells: list[Cell] = []
        order = 0
        sheet_positions = self._sheet_positions(parser_output)
        hidden = {str(n) for n in parser_output.get("hidden_sheets") or []}  # a hidden sheet is not what was shown
        sheet_rows: dict[tuple[str | None, int], list[Cell]] = {}
        csv_tables = [t for t in parser_output.get("tables", []) or []
                      if isinstance(t, dict) and str(t.get("table_id") or "").startswith(_CSV_BLOCK_PREFIX)]
        for block in parser_output.get("text_blocks", []) or []:
            if not isinstance(block, dict):
                continue
            text = _plain_hyphens(str(block.get("text") or ""))
            position = sheet_positions.get(str(block.get("source_reference_id") or ""))
            if position is not None:
                # A spreadsheet cell: one visual row per sheet row, columns by letter.
                if text.strip() and position[0] not in hidden:
                    order += 1
                    sheet_rows.setdefault((position[0], position[1]), []).append(Cell(
                        text=" ".join(text.split()), page=block.get("page_number"), box=None,
                        block_id=block.get("block_id"), source_reference_id=block.get("source_reference_id"),
                        confidence=self._as_conf(block.get("confidence")), order=order, column=position[2],
                    ))
                continue
            csv_cells = self._csv_row_cells(block, text, csv_tables)
            if csv_cells is not None:
                # one cell per CSV row, however many lines a quoted value spans; columns come from the parser's own cells
                order += 1
                cells.append(Cell(
                    text=text.strip() if len(text.splitlines()) <= 1 else " ".join(text.split()), page=block.get("page_number"),
                    box=None, block_id=block.get("block_id"), source_reference_id=block.get("source_reference_id"),
                    confidence=self._as_conf(block.get("confidence")), order=order, csv_cells=csv_cells,
                ))
                continue
            box = block.get("bounding_box") if isinstance(block.get("bounding_box"), dict) else None
            lines = [line for line in text.splitlines() if line.strip()]
            if box is not None and len(lines) > 1:
                box = None  # a multi-line block's box does not locate any single line
            for line in lines:
                order += 1
                cells.append(Cell(
                    text=" ".join(line.split()) if box is not None else line.strip(), page=block.get("page_number"), box=box,
                    block_id=block.get("block_id"), source_reference_id=block.get("source_reference_id"),
                    confidence=self._as_conf(block.get("confidence")), order=order,
                    raw_text=line.strip() if box is not None else None,
                ))
        if not cells:
            for page in parser_output.get("pages", []) or []:
                if not isinstance(page, dict):
                    continue
                for line in _plain_hyphens(str(page.get("text") or "")).splitlines():
                    if line.strip():
                        order += 1
                        cells.append(Cell(line.strip(), page.get("page_number"), None, None, None, None, order))

        rows: list[Row] = []
        boxed = sorted((c for c in cells if c.box), key=lambda c: (c.page or 0, c.center_y, c.left))
        for cell in boxed:
            current = rows[-1] if rows else None
            if (
                current is not None
                and current.page == cell.page
                and current.cells[-1].box is not None
                and abs(cell.center_y - sum(c.center_y for c in current.cells) / len(current.cells))
                <= 0.6 * max(min(cell.height, current.cells[0].height), 1e-6)
            ):
                current.cells.append(cell)
            else:
                rows.append(Row(cells=[cell], page=cell.page))
        rows = self._split_stacked_lines(rows)
        for row in rows:
            row.cells.sort(key=lambda c: c.left)
        # Lines without geometry: split columns on runs of 2+ spaces, tabs or pipes. A CSV row
        # is split exactly as the CSV parser joined it (" | "), so each part keeps its column.
        for cell in (c for c in cells if not c.box):
            if cell.csv_cells is not None:
                numbered = [(i, " ".join(p.split())) for i, p in enumerate(cell.csv_cells, start=1)]
            elif str(cell.block_id or "").startswith(_CSV_BLOCK_PREFIX):
                # Older output without the parser's cells. The text was stripped, which cut the separator off a row whose first or last cell is empty ("4.2 |",
                # "| 4.2"): put the spaces back so an empty edge cell is still a cell and every column keeps its place.
                numbered = [(i, " ".join(p.split())) for i, p in enumerate(f" {cell.text} ".split(" | "), start=1)]
            else:
                numbered = list(enumerate((" ".join(p.split()) for p in _LINE_PARTS_RE.split(cell.text)), start=1))
            parts = [(i, p) for i, p in numbered if p]
            csv_row = re.search(r"-r(\d+)-b\d+$", str(cell.block_id or "")) \
                if str(cell.block_id or "").startswith(_CSV_BLOCK_PREFIX) else None
            is_csv = csv_row is not None
            rows.append(Row(
                # a CSV cell's column is its position in the row (A = 1), as a spreadsheet cell's is
                cells=[Cell(p, cell.page, None, cell.block_id, cell.source_reference_id, cell.confidence, cell.order,
                            column=i if is_csv else None, part=i) for i, p in parts] or [cell],
                page=cell.page,
                sheet_row=int(csv_row.group(1)) if csv_row else None,
                delimiter=parser_output.get("delimiter") if is_csv else None,
            ))
        hidden_rows = self._hidden_row_ranges(parser_output)
        for (sheet_name, row_number), sheet_cells in sheet_rows.items():
            sheet_cells.sort(key=lambda c: c.column or 0)
            rows.append(Row(cells=sheet_cells, page=sheet_cells[0].page, sheet=sheet_name or "", sheet_row=row_number,
                            hidden=any(a <= row_number <= b for a, b in hidden_rows.get(sheet_name or "", ()))))
        rows.extend(self._table_rows(parser_output, order))
        rows.sort(key=lambda r: (r.page or 0, r.top if r.cells[0].box else 0, r.cells[0].order))
        for index, row in enumerate(rows):
            row.index = index
        return rows

    @staticmethod
    def _split_stacked_lines(rows: list[Row]) -> list[Row]:
        """Two lines printed a hair apart (a banner over a table header) can fall in one visual row. Cells of one
        line never overlap sideways, so a cell that overlaps another and sits higher is a line of its own."""

        result: list[Row] = []
        for row in rows:
            boxed = [c for c in row.cells if c.box and c.box["width"] > 0]
            upper: list[Cell] = []
            if len(boxed) > 1:
                for cell in boxed:
                    for other in boxed:
                        if other is cell or other.box is None or cell.box is None:
                            continue
                        overlap = min(cell.right, other.right) - max(cell.left, other.left)
                        if (overlap > 0.5 * min(cell.box["width"], other.box["width"])
                                and cell.box["top"] < other.box["top"]):
                            upper.append(cell)
                            break
            if upper and len(upper) < len(row.cells):
                result.append(Row(cells=upper, page=row.page))
                row.cells = [c for c in row.cells if not any(c is u for u in upper)]
            result.append(row)
        return result

    @staticmethod
    def _hidden_row_ranges(parser_output: dict) -> dict[str, list[tuple[int, int]]]:
        """sheet -> (first, last) row numbers the parser reported hidden. Rows are kept and read as before; only a
        unit line or a note in one is not used as a unit source."""

        found: dict[str, list[tuple[int, int]]] = {}
        reported = parser_output.get("hidden_rows")
        if not isinstance(reported, dict):
            return found
        for sheet, ranges in reported.items():
            for pair in ranges if isinstance(ranges, list) else []:
                if (isinstance(pair, (list, tuple)) and len(pair) == 2
                        and all(isinstance(n, int) and not isinstance(n, bool) for n in pair)):
                    found.setdefault(str(sheet), []).append((pair[0], pair[1]))
        return found

    @staticmethod
    def _sheet_positions(parser_output: dict) -> dict[str, tuple[str | None, int, int]]:
        """source_reference_id -> (sheet, row, column) for spreadsheet cells ("B12" -> 12, 2)."""

        positions: dict[str, tuple[str | None, int, int]] = {}
        for reference in parser_output.get("source_references", []) or []:
            if not isinstance(reference, dict):
                continue
            match = re.fullmatch(r"([A-Za-z]{1,3})(\d+)", str(reference.get("cell_or_range") or ""))
            if match is None or not reference.get("source_reference_id"):
                continue
            column = 0
            for letter in match.group(1).upper():
                column = column * 26 + ord(letter) - 64
            positions[str(reference["source_reference_id"])] = (reference.get("sheet_name"), int(match.group(2)),
                                                                column)
        return positions

    def _table_rows(self, parser_output: dict, order: int) -> list[Row]:
        """Rows of structured parser tables (Textract / spreadsheets) not already in text."""

        if parser_output.get("text_blocks"):
            return []
        rows: list[Row] = []
        for table in parser_output.get("tables", []) or []:
            if not isinstance(table, dict):
                continue
            for raw_row in table.get("rows") or []:
                if not isinstance(raw_row, list):
                    continue
                order += 1
                cells = [Cell(str(v).strip(), table.get("page_number"), None, None, table.get("source_reference_id"),
                              None, order) for v in raw_row if v not in (None, "") and str(v).strip()]
                if cells:
                    rows.append(Row(cells=cells, page=table.get("page_number")))
        return rows

    # =================================================================================
    # Label / value lookup
    # =================================================================================
    @staticmethod
    def _label_prefix(text: str, labels: Sequence[str]) -> tuple[str, str, bool] | None:
        """(label, remainder, had_delimiter) when ``text`` starts with one of ``labels``."""

        low = _norm(text)
        best: tuple[str, str, bool] | None = None
        for label in labels:
            if not low.startswith(label):
                continue
            rest_low = low[len(label):]
            if rest_low and rest_low[0].isalnum():
                continue  # "customer" must not match "customers"
            if best is not None and len(label) <= len(best[0]):
                continue
            raw_rest = " ".join(text.split())[len(label):]
            if raw_rest[:1] == "-" and raw_rest[1:2].isdigit() and label[-1:].isalpha() and not _DOC_NET_WORDING.get() \
                    and not _NET_WORDING_RE.search(label) and _GROSS_USAGE_LABEL_RE.search(label):
                raw_rest = raw_rest[1:]  # "Total usage-1,200": a hyphen glued between the label and the number is no minus sign
            stripped = raw_rest.lstrip()
            # "Total Usage (Therms): 1,234" - a parenthetical belongs to the label
            paren = re.match(r"\([^()]{1,30}\)\s*", stripped)
            if paren and stripped[paren.end():][:1] in (":", "#", "="):
                stripped = stripped[paren.end():]
            had_delimiter = bool(stripped) and stripped[0] in ":#=" or stripped.lower().startswith(("no.", "no:"))
            remainder = stripped.lstrip(":#=").strip() if had_delimiter else stripped.strip()
            if stripped.lower().startswith(("no.", "no:")) and label.endswith(("number", "no", "#")):
                remainder = stripped[3:].strip()
            best = (label, remainder, had_delimiter)
        return best

    def _find_labeled(
        self,
        rows: Sequence[Row],
        groups: Sequence[Sequence[str]],
        *,
        accept: Any = None,
        allow_next_row: bool = True,
        accept_bare: Any = None,
        inline: bool = False,
        inline_gap: bool = False,
        inline_only: bool = False,
    ) -> Located | None:
        """First value for the highest-priority label group.

        With ``inline``, when no cell starts with a label, a label that follows other text
        in a cell ("Total kWh Used: 41,200 kWh Service Period: 05/01/2025 to 05/31/2025",
        which OCR returns as one line) is also read; see ``_find_inline``.

        ``accept`` validates a candidate value. ``accept_bare`` (stricter) allows
        "Label value" with no delimiter, e.g. "Account Number 1234-5678"; without it
        such text is treated as a phrase ("Customer charge"), not a label.
        """
        if inline_only:
            return self._find_inline(rows, groups, accept, stop_at_gap=inline_gap)
        for labels in groups:
            for row in rows:
                for position, cell in enumerate(row.cells):
                    prefix = self._label_prefix(cell.text, labels)
                    if prefix is None:
                        continue
                    if inline_gap and cell.raw_text:
                        # a text value ends at a column gap (2+ spaces as the parser gave the line)
                        prefix = self._label_prefix(self._cut_at_gap(cell.raw_text, prefix[0]), labels) or prefix
                    _, remainder, had_delimiter = prefix
                    # 1) "Label: value" in the same cell
                    if remainder and had_delimiter:
                        value = self._trim_value(remainder)
                        if value and (accept is None or accept(value)):
                            return Located(value, [cell], row, CONF_SAME_CELL, label_cell=cell)
                        continue
                    if remainder:  # "Customer charge" - a phrase, not a label, unless strictly valid
                        value = self._trim_value(remainder)
                        if accept_bare is not None and value and accept_bare(value):
                            return Located(value, [cell], row, CONF_SAME_CELL - 0.04, label_cell=cell)
                        continue
                    # 2) value in the next cell of the same visual row (unless that cell is
                    #    another column's label or sits far away, as in a two-column header)
                    if position + 1 < len(row.cells):
                        nxt = row.cells[position + 1]
                        is_label = self._label_prefix(nxt.text, self.ALL_LABELS) is not None
                        far = cell.box is not None and nxt.box is not None and nxt.left - cell.right > 0.25
                        if not is_label and not far:
                            after = row.cells[position + 2] if position + 2 < len(row.cells) else None
                            lines = self._wrapped_value(rows, row, cell, after.left if after and after.box else 1.0)
                            lines = lines if nxt in lines else [nxt]
                            value = self._trim_value(" ".join(line.text for line in lines))
                            if value and (accept is None or accept(value)):
                                return Located(value, lines, row, CONF_NEXT_CELL, label_cell=cell,
                                               context=f"{cell.text} {value}")
                            if re.search(r"\d", nxt.text):
                                continue
                            # The neighbour is another column heading ("Invoice Date | PO Number" over a
                            # row of values): the value is below, under its own heading.
                    # 2b) a wrapped value centered on its label: no line of it is on the label's row
                    if cell.box is not None:
                        after = next((c for c in row.cells[position + 1:] if c.box is not None), None)
                        lines = self._wrapped_value(rows, row, cell, after.left if after else 1.0)
                        value = self._trim_value(" ".join(line.text for line in lines))
                        if value and (accept is None or accept(value)):
                            return Located(value, lines, row, CONF_NEXT_CELL, label_cell=cell,
                                           context=f"{cell.text} {value}")
                    # 3) label alone on its row: value directly below, left-aligned
                    if allow_next_row and cell.box is not None:
                        below = self._cell_below(rows, row, cell)
                        if below is not None:
                            value = self._trim_value(below[1].text)
                            if value and (accept is None or accept(value)):
                                return Located(value, [below[1]], below[0], CONF_NEXT_ROW, label_cell=cell,
                                               context=f"{cell.text} {below[1].text}")
        if inline:
            return self._find_inline(rows, groups, accept, stop_at_gap=inline_gap)
        return None

    @staticmethod
    def _cut_at_gap(raw: str, label: str) -> str:
        """``raw`` with its value cut at the first gap of 2+ spaces or a tab. Whitespace between
        the label and its value (or its colon) is not a gap: "Facility:  Main Plant  Meter 9"
        gives "Facility: Main Plant"."""

        head = re.match(r"\s*" + r"\s+".join(re.escape(word) for word in label.split()) + r"\s*", raw,
                        re.IGNORECASE)
        if head is None:
            return raw
        rest = raw[head.end():]
        delimiter = re.match(r"([:#=])?\s*", rest)
        assert delimiter is not None
        value = re.split(r" {2,}|\t+", rest[delimiter.end():])[0]
        return f"{raw[:head.end()].strip()}{delimiter.group(1) or ''} {value}".strip()

    # A short label ("from", "to", "period", "site") inside running text is a common word, so a
    # mid-cell label is only trusted with a colon, or (longer labels only) directly before dates.
    _INLINE_BARE_DATE_MIN_LABEL = 6

    def _find_inline(self, rows: Sequence[Row], groups: Sequence[Sequence[str]], accept: Any,
                     stop_at_gap: bool = False) -> Located | None:
        """A label that follows other text in a cell, e.g. the ``Service Period`` of
        "Total kWh Used: 41,200 kWh Service Period: 05/01/2025 to 05/31/2025".

        The label must start a word and be followed by a colon, or directly by a date when
        it is at least ``_INLINE_BARE_DATE_MIN_LABEL`` characters. The value runs to the
        next "label:" pair, if any. With ``stop_at_gap`` (text values: facility, address, account)
        it also stops at a run of 2+ spaces in the cell as the parser gave it, which separates columns.
        """

        next_label = re.compile(
            r"\s(?:" + "|".join(re.escape(label) for label in sorted(_ALL_LABELS, key=len, reverse=True))
            + r")\s*:", re.IGNORECASE)
        for labels in groups:
            pattern = re.compile(
                r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True))
                + r")(?![A-Za-z0-9])", re.IGNORECASE)
            for row in rows:
                for cell in row.cells:
                    # column gaps (runs of spaces) become \x00 markers until the value is cut
                    text = (re.sub(r" {2,}|\t+", "\x00", (cell.raw_text or cell.text).strip()) if stop_at_gap
                            else " ".join(cell.text.split()))
                    for match in pattern.finditer(text):
                        if match.start() == 0:
                            continue  # a label at the start of the cell is the ordinary case
                        rest = text[match.end():].lstrip()
                        colon = rest.startswith(":")
                        if colon:
                            value = rest[1:]
                        elif len(match.group(0)) >= self._INLINE_BARE_DATE_MIN_LABEL and (
                                (hit := parse_date(rest)) is not None and hit[1] == 0):
                            value = rest
                        else:
                            continue
                        if colon and match.group(0).lower() in ("to", "from") and (parse_date(value.strip()) or ("", 1))[1] != 0:
                            continue  # "to:" / "from:" are ordinary words unless a date follows
                        stop = next_label.search(value.replace("\x00", " "))
                        value = value[:stop.start()] if stop else value
                        if stop_at_gap:
                            value = value.lstrip("\x00").split("\x00")[0]
                        value = self._trim_value(value.replace("\x00", " "))
                        if value and (accept is None or accept(value)):
                            return Located(value, [cell], row, CONF_SAME_CELL - 0.04, label_cell=cell,
                                           context=text.replace("\x00", " "))
        return None

    @staticmethod
    def _wrapped_value(rows: Sequence[Row], row: Row, label: Cell, column_end: float) -> list[Cell]:
        """The lines of one value in a label/value table, top to bottom: the cells right of
        ``label`` and left of ``column_end`` that together span the label's height.

        A value that wraps in a table cell sits vertically centered on its label
        ("Anheuser-Busch Baldwinsville" above "Customer", "Brewery" below it), so it
        straddles visual rows. A row with a cell under the label is the next field, and a
        line nearer another field's label belongs to that field.
        """

        if label.box is None:
            return []
        nearby = [r for r in rows if r.page == row.page and abs(r.top - row.top) <= 0.1]

        def in_label_column(c: Cell) -> bool:
            return c.box is not None and c.left < label.right and c.right > label.left - 0.01

        others = [c for r in nearby if r is not row for c in r.cells if in_label_column(c)]
        lines: list[Cell] = []
        for other in nearby:
            if other is not row and any(in_label_column(c) for c in other.cells):
                continue
            for c in other.cells:
                distance = abs(c.center_y - label.center_y)
                if (c.box is not None and c is not label and label.right <= c.left < column_end
                        and distance <= 1.5 * max(label.height, c.height)
                        and all(abs(c.center_y - o.center_y) >= distance for o in others)):
                    lines.append(c)
        if not lines:
            return []
        top = min(c.box["top"] for c in lines if c.box)
        bottom = max(c.box["top"] + c.box["height"] for c in lines if c.box)
        if not top <= label.center_y <= bottom:
            return []
        return sorted(lines, key=lambda c: c.center_y)

    @staticmethod
    def _cell_below(rows: Sequence[Row], row: Row, cell: Cell) -> tuple[Row, Cell] | None:
        if row.index + 1 >= len(rows):
            return None
        nxt = rows[row.index + 1]
        if nxt.page != row.page:
            return None
        for candidate in nxt.cells:
            if candidate.box and abs(candidate.left - cell.left) < 0.02:
                if candidate.box["top"] - (cell.box["top"] + cell.box["height"]) < 3 * cell.box["height"]:  # type: ignore[index]
                    return nxt, candidate
        return None

    @staticmethod
    def _trim_value(value: str) -> str:
        return value.strip().strip(",;").strip()

    # =================================================================================
    # Document-level fields
    # =================================================================================
    def _service_block(self, rows: Sequence[Row]) -> tuple[Located | None, Located | None]:
        """(site name, address) from a "SERVICE FOR" block: the lines in the column under the heading.
        The first line is the customer, so a site name is only a line between it and the street."""

        for at, row in enumerate(rows):
            for head in row.cells:
                if not head.box or _norm(head.text).rstrip(" :") not in SERVICE_BLOCK_HEADINGS:
                    continue
                lines: list[tuple[Cell, Row]] = []
                for below in rows[at + 1: at + 1 + _BLOCK_LINES]:
                    cell = next((c for c in below.cells if c.box and below.page == row.page
                                 and abs(c.left - head.left) <= _BLOCK_COLUMN_TOLERANCE), None)
                    if cell is None:
                        break
                    lines.append((cell, below))
                    # the postal line ends the block, once a street line has come before it: a street line that
                    # starts with a four-digit house number ("4410 E JENSEN AVE") also looks like "8001 Zürich"
                    if _POSTAL_LINE_RE.search(cell.text) and any(_STREET_LINE_RE.match(c.text) for c, _ in lines[:-1]):
                        break
                street = next((i for i, (c, _) in enumerate(lines) if _STREET_LINE_RE.match(c.text)), None)
                if street is None:
                    continue
                parts = [lines[street]]
                if street + 1 < len(lines) and _POSTAL_LINE_RE.search(lines[street + 1][0].text):
                    parts.append(lines[street + 1])
                address = Located(", ".join(c.text.strip(" ,") for c, _ in parts), [c for c, _ in parts],
                                  parts[0][1], CONF_DOCUMENT_SCAN)
                name = None
                if street >= 2 and not re.search(r"\d", lines[street - 1][0].text):
                    cell, name_row = lines[street - 1]
                    name = Located(cell.text.strip(), [cell], name_row, CONF_DOCUMENT_SCAN)
                return name, address
        return None, None

    def _has_service_heading(self, rows: Sequence[Row]) -> bool:
        """Whether a bare heading with its block in the column below exists (a heading whose value sits beside it
        on its own row, or has nothing under it, is the labelled path's, where the bill-to company may still be the last resort)."""

        return any(c.box and _norm(c.text).rstrip(" :") in SERVICE_ADDRESS_HEADINGS
                   and not self._value_on_the_heading_row(row, c) and bool(self._lines_below(rows, row, c))
                   for row in rows for c in row.cells)

    def _service_address_block(self, rows: Sequence[Row]) -> tuple[Located | None, Located | None] | None:
        """(site name, address) from a bare "SERVICE ADDRESS" heading and the lines in the column under it, or
        None when the document has no such block or it gives nothing safe to use.

        The block is: an optional site name, the street, then the "City, ST" or postal line that ends it. A name is
        taken only from a line BEFORE the street (or before the city line when no street is given), never from
        anything after the block, and the bill-to column is never read. Anything that looks like a heading, a
        label or an amount ends the block."""

        bill_to = self._party_key(rows, BILL_TO_LABELS, beside=True)
        for row in rows:
            for head in row.cells:
                if not head.box or _norm(head.text).rstrip(" :") not in SERVICE_ADDRESS_HEADINGS:
                    continue
                if self._value_on_the_heading_row(row, head):
                    continue  # "Service address: | 12 Mill Rd | Due date | ..." is read by the labelled path
                name_cell: tuple[Cell, str] | None = None
                street: tuple[Cell, str] | None = None
                city: tuple[Cell, str] | None = None
                for cell, text in self._lines_below(rows, row, head):
                    if _is_attention_line(text) or _name_key(text.split(",")[0]) == bill_to \
                            or re.match(r"^p\.?\s?o\.?\s*box\b", text, re.I):
                        continue
                    if not text or _is_block_end(text) or self._label_prefix(text, self.ALL_LABELS) is not None:
                        break
                    if street is None and _STREET_LINE_RE.match(text):
                        street = (cell, text)
                    elif _is_city_line(text) and (street is not None or _HAS_POSTAL.search(text)):
                        city = (cell, text)
                        break
                    elif street is not None or name_cell is not None or text[:1].isdigit():
                        break  # a second name, or a line after the street that is not the city: the block is over
                    elif _is_a_site_name(text):
                        name_cell = (cell, text)
                name_located = address_located = None
                if name_cell is not None and (street is not None or city is not None):
                    cell, text = name_cell
                    site = Located(text, [cell], row, CONF_NEXT_CELL, label_cell=head, context=f"{head.text} {text}")
                    name_located, inline_address = self._split_name_address(site)
                    address_located = inline_address
                # A name with only a "City, ST" line (a PO box before it is never read): the city is kept as the
                # address, so placement can tell that the name and the printed place belong to different sites.
                if address_located is None and (street is not None or (name_located is not None and city is not None)):
                    parts = ([street] if street is not None else []) + ([city] if city is not None else [])
                    address_located = Located(", ".join(t for _, t in parts), [c for c, _ in parts], row,
                                              CONF_NEXT_CELL - 0.05, label_cell=head,
                                              context=f"{head.text} {', '.join(t for _, t in parts)}")
                if name_located is not None or address_located is not None:
                    return name_located, address_located
        return None

    def _value_on_the_heading_row(self, row: Row, head: Cell) -> bool:
        """Whether the heading's own row carries its value beside it ("Service address: | 12 Mill Rd"): the next
        cell to the right is close, is not a label or another heading, and is not a column of its own."""

        right = sorted((c for c in row.cells if c is not head and c.box and head.box and c.left > head.left),
                       key=lambda c: c.left)
        if not right or not right[0].text.strip():
            return False
        nxt = right[0]
        if nxt.text.rstrip().endswith((":", "#")) or self._label_prefix(nxt.text, self.ALL_LABELS) is not None \
                or _norm(nxt.text).rstrip(" :") in SERVICE_ADDRESS_HEADINGS or _is_block_end(nxt.text):
            return False
        return nxt.left - head.right <= 0.25

    def _facility(self, rows: Sequence[Row]) -> tuple[Located | None, Located | None]:
        """The place the fuel or gas was used, and its street address when the same block gives one.

        In order: a labelled facility or site; the name in a labelled service / delivery / ship-to
        block (its company line, which repeats the bill-to, and its "Attn" line are skipped); else
        the company on the bill (see ``BILL_TO_NAME_IS_LAST_RESORT_FACILITY``). A name that only repeats the
        bill-to, as a ship-to block's company line does, is never taken for the site.
        """

        under_heading = self._service_address_block(rows)
        if under_heading is not None:
            return under_heading
        has_service_heading = self._has_service_heading(rows)
        bill_to = self._party_key(rows, BILL_TO_LABELS, beside=True)
        located = self._find_labeled(rows, FACILITY_LABELS, accept=_is_a_site_name, inline=True, inline_gap=True)
        if located is not None and _name_key(located.raw.split(",")[0]) != bill_to:
            return self._split_name_address(located)
        for label_cell, row, lines in self._label_blocks(rows, SITE_LOCATION_LABELS, beside=True):
            name, address = self._site_in_block(lines, bill_to)
            if name is None:
                continue
            cell, text = name
            site = Located(text, [cell], row, CONF_NEXT_CELL, label_cell=label_cell, context=f"{label_cell.text} {text}")
            split, split_address = self._split_name_address(site)
            if split_address is None and address is not None:
                split_address = Located(address, [cell], row, CONF_NEXT_CELL - 0.05, label_cell=label_cell,
                                        context=f"{label_cell.text} {address}")
            return split, split_address
        block_name, block_address = self._service_block(rows)  # a two-column SERVICE FOR / MAILING ADDRESS block
        if block_name is not None or block_address is not None:
            return block_name, block_address
        if BILL_TO_NAME_IS_LAST_RESORT_FACILITY and not has_service_heading:  # the bill-to is never the site then
            billed = self._find_labeled(rows, BILL_TO_LABELS, accept=_has_letters, inline=True, inline_gap=True)
            if billed is not None:
                customer, customer_address = self._split_name_address(billed)
                customer.last_resort = True
                return customer, customer_address
        return None, None

    @staticmethod
    def _split_name_address(located: Located) -> tuple[Located, Located | None]:
        # "Site: Standby Generator Plant, 77 Weir Lane, Lodi, CA" -> name + address
        split = re.match(r"^(?P<name>[^,\d][^,]*?),\s*(?P<addr>\d+\s+\S.*)$", located.raw)
        if split:
            name = Located(split.group("name").strip(), located.cells, located.row, located.confidence,
                           located.label_cell, located.context)
            address = Located(split.group("addr").strip(), located.cells, located.row, located.confidence - 0.05,
                              located.label_cell, located.context)
            return name, address
        return located, None

    def _party_key(self, rows: Sequence[Row], groups: Sequence[Sequence[str]], *, beside: bool = False) -> str:
        """The name a billing-party label gives, as a comparison key ("" when the document has none)."""

        for _, _, lines in self._label_blocks(rows, groups, beside=beside):
            for _, text in lines:
                if not _is_attention_line(text) and _has_letters(text):
                    return _name_key(text.split(",")[0])
        return ""

    def _label_blocks(self, rows: Sequence[Row], groups: Sequence[Sequence[str]], *,
                      beside: bool = False) -> list[tuple[Cell, Row, list[tuple[Cell, str]]]]:
        """Each label of ``groups`` with the text lines of the block that follows it: the value on the
        label's own line, then the lines beneath it (same column, tightly spaced) or, in plain text,
        the single-cell lines after it. A line that is itself a label ends the block.

        With ``beside``, a label whose value is the next cell of its row (a two-column "Service Location | Riverside
        Plant, 410 Mill Road" layout) has that cell and the lines beneath it as its block: what sits under the
        label itself is the next label of the column ("Steam Meter"), never its value."""

        found: list[tuple[Cell, Row, list[tuple[Cell, str]]]] = []
        for labels in groups:
            for row in rows:
                for cell in row.cells:
                    prefix = self._label_prefix(cell.text, labels)
                    if prefix is None:
                        continue
                    lines: list[tuple[Cell, str]] = []
                    if prefix[1]:
                        lines.append((cell, self._trim_value(prefix[1])))
                    side = self._beside_value(row, cell) if beside and not prefix[1] else None
                    if side is not None:
                        lines.append((side, self._trim_value(side.text)))
                        lines.extend(self._wrapped_beside(rows, row, cell, side))
                    else:
                        lines.extend(self._lines_below(rows, row, cell))
                    found.append((cell, row, lines))
        return found

    def _beside_value(self, row: Row, cell: Cell) -> Cell | None:
        """The value of a two-column key / value row ("Service Location | Riverside Plant, 410 Mill Road"): the row's
        second cell, when the row has just the label and it. A row of several columns ("Delivered To: | Invoice #:") is
        headings over their own blocks, so the cell beside a label there is another label, not its value."""

        if len(row.cells) != 2 or row.cells[0] is not cell:
            return None
        nxt = row.cells[1]
        if not nxt.text.strip() or nxt.text.rstrip().endswith((":", "#")) or self._label_prefix(nxt.text, self.ALL_LABELS) is not None:
            return None
        if cell.box is not None and nxt.box is not None and nxt.left - cell.right > 0.25:
            return None
        return nxt

    def _wrapped_beside(self, rows: Sequence[Row], row: Row, label: Cell, side: Cell) -> list[tuple[Cell, str]]:
        """The lines under a value that sits beside its label, up to the next row that has a label of its own
        (the right-hand column below a value is the values of the labels below, not more of this one)."""

        room = 0
        for following in rows[row.index + 1:row.index + 7]:
            if following.page != row.page or any(
                    c.box is not None and label.box is not None and abs(c.left - label.left) < _BLOCK_COLUMN_TOLERANCE
                    for c in following.cells):
                break
            room += 1
        return self._lines_below(rows, row, side)[:room]

    def _lines_below(self, rows: Sequence[Row], row: Row, cell: Cell) -> list[tuple[Cell, str]]:
        out: list[tuple[Cell, str]] = []
        previous = cell
        for following in rows[row.index + 1:row.index + 12]:
            if following.page != row.page or len(out) >= 6:
                break
            if cell.box is not None:
                nxt = next((c for c in following.cells if c.box and abs(c.left - cell.left) < 0.02), None)
                if nxt is None or previous.box is None:
                    break
                gap = nxt.box["top"] - (previous.box["top"] + previous.box["height"])  # type: ignore[index]
                if gap > 1.5 * max(previous.height, nxt.height):
                    break
            else:
                nxt = following.cells[0] if len(following.cells) == 1 else None
                if nxt is None:
                    break
            if not nxt.text.strip() or self._label_prefix(nxt.text, self.ALL_LABELS) is not None:
                break
            out.append((nxt, self._trim_value(nxt.text)))
            previous = nxt
        return out

    @staticmethod
    def _site_in_block(lines: list[tuple[Cell, str]], bill_to: str) -> tuple[tuple[Cell, str] | None, str | None]:
        """The site name in a ship-to block, and its street address. The company line (the bill-to
        repeated), "Attn:" lines, PO boxes, street lines and "City, ST 12345" lines are not names."""

        name: tuple[Cell, str] | None = None
        street: str | None = None
        city: str | None = None
        for cell, text in lines:
            if not text or _is_attention_line(text) or _name_key(text.split(",")[0]) == bill_to:
                continue
            if re.match(r"^p\.?\s?o\.?\s*box\b", text, re.I):
                continue
            if _is_city_line(text):
                city = city or text
                continue
            if text[:1].isdigit():
                street = street or text
                continue
            if name is None and street is None and city is None and _is_a_site_name(text):
                name = (cell, text)  # only before the street: a name after it is another party's
        address = ", ".join(part for part in (street, city) if part) if street else None
        return name, address

    def _address(self, rows: Sequence[Row]) -> Located | None:
        under_heading = self._service_address_block(rows)
        if under_heading is not None and under_heading[1] is not None:
            return under_heading[1]
        return (self._find_labeled(rows, ADDRESS_LABELS,
                                   # the column beside a "Service location" heading may hold the bill's own numbers
                                   accept=lambda v: bool(re.search(r"\d", v)) and not _BILL_NUMBER_LINE.match(v),
                                   accept_bare=lambda v: bool(re.match(r"\d+\s+\S", v)), inline=True,
                                   inline_gap=True) or self._service_block(rows)[1]
                or self._point_address(rows))

    def _point_address(self, rows: Sequence[Row]) -> Located | None:
        """The street address a service point line carries in brackets: "SERVICE POINT: STEAM METER ST-12-A
        (875 LYELL AVE, ROCHESTER NY)". The last read tried, so a labelled address always wins."""

        found = self._find_labeled(rows, SERVICE_POINT_LABELS, accept=lambda v: _BRACKETED_STREET.search(v) is not None,
                                   inline=True, inline_gap=False)
        if found is None:
            return None
        match = _BRACKETED_STREET.search(found.raw)
        if match is None:
            return None
        return Located(match.group(1).strip(), found.cells, found.row, found.confidence - 0.05,
                       label_cell=found.label_cell, context=found.context)

    def _account(self, rows: Sequence[Row]) -> Located | None:
        # An account is read from a labelled field, never from an email's subject line or its prose.
        rows = [r for r in rows if not _EMAIL_HEADING.match(r.text)]

        def accept(value: str) -> bool:
            # an identifier has a token with digits in it ("Your last 6 months" is a heading, not an account)
            return (any(len(t) >= 3 and re.search(r"\d", t) for t in value.split())
                    and parse_date(value) is None and not value.startswith("$"))

        def accept_bare(value: str) -> bool:  # first token must look like an identifier
            return accept(value) and bool(re.match(r"[A-Za-z0-9#-]*\d[\w-]*", value))

        found = self._find_labeled(rows, ACCOUNT_LABELS, accept=lambda v: accept(clean_account(v)) and _plausible_account(v),
                                   accept_bare=lambda v: accept_bare(clean_account(v)) and _plausible_account(v),
                                   inline=True, inline_gap=True)
        if found is not None and clean_account(found.raw) != found.raw:
            found.raw = clean_account(found.raw)  # "SERVICE FOR: 8830-1174-562" is the account 8830-1174-562
        return found

    def _meter(self, rows: Sequence[Row]) -> Located | None:
        """A meter number from a labelled field ("Meter No.", "Meter #", "Meter: GM-0083315"), never from prose."""

        rows = [r for r in rows if not _EMAIL_HEADING.match(r.text)]
        found = self._find_labeled(rows, METER_LABELS, accept=lambda v: meter_value(v) is not None,
                                   accept_bare=lambda v: meter_value(v) is not None, inline=True, inline_gap=True)
        if found is None or (number := meter_value(found.raw)) is None:
            return None
        return Located(number, found.cells, found.row, found.confidence, label_cell=found.label_cell,
                       context=found.context)

    def _heat_content(self, rows: Sequence[Row]) -> tuple[Located, float, str] | None:
        """The heat content the bill prints for its gas ("Therm factor 1.030"), read by the rules. Two different
        ones on a bill are no one figure: nothing is read, and the reviewer enters it."""

        found: list[tuple[Located, float, str]] = []
        for row in rows:
            if _EMAIL_HEADING.match(row.text):
                continue
            hit = heat_content_value(row.text)
            if hit is not None:
                printed, value, unit = hit
                found.append((Located(printed, row.cells, row, CONF_SAME_CELL, context=row.text), value, unit))
        if not found or any((v, u) != (found[0][1], found[0][2]) for _, v, u in found):
            return None
        return found[0]

    def _bill_meter(self, rows: Sequence[Row]) -> Located | None:
        """The bill's one meter number. A bill that prints two different meter numbers (a bill of several meters)
        has no single one: each of its records keeps its own, from its own row."""

        first = self._meter(rows)
        if first is None:
            return None
        others = {_name_key(m.raw) for row in rows if (m := self._meter([row])) is not None}
        others |= {_name_key(raw) for raw in self._meters_below(rows, first)}
        return first if others <= {_name_key(first.raw)} else None

    def _meters_below(self, rows: Sequence[Row], first: Located) -> list[str]:
        """The meter numbers listed further down the column of the label ``first`` was read under: "Meter" over
        GM-111222 and GM-333444 is a bill of two meters, not of GM-111222 alone."""

        label = first.label_cell
        start = next((r for r in rows if label is not None and any(c is label for c in r.cells)), None)
        if label is None or start is None or label.box is None or first.row is start:
            return []  # the meter was read in the label's own row: what is below the label is something else
        found: list[str] = []
        row, cell = start, label
        for _ in range(25):
            below = self._cell_below(rows, row, cell)
            if below is None:
                break
            row, cell = below
            number = meter_value(cell.text)
            if number is None:
                break
            found.append(number)
        return found

    def _statement_date(self, rows: Sequence[Row]) -> Located | None:
        """The date the bill itself carries ("Statement Date", "Bill Date", "Invoice Date"). Only from a labelled field:
        never the service period, and never a due date (a label that starts "Due" is not one of these labels)."""

        rows = [r for r in rows if not _EMAIL_HEADING.match(r.text)]
        found = self._find_labeled(rows, STATEMENT_DATE_LABELS, accept=lambda v: statement_date_value(v) is not None,
                                   accept_bare=lambda v: statement_date_value(v) is not None, inline=True,
                                   inline_gap=True)
        if found is None or (hit := statement_date_value(found.raw)) is None:
            return None
        if found.label_cell is not None:  # "Due Date / Bill Date: 05/21/2025 / 05/01/2025": the first date is the due date
            text = _norm(found.label_cell.text)
            at = min((text.find(label) for label in STATEMENT_DATE_LABELS[0] if label in text), default=0)
            if any(label in text[:at] for label in DUE_DATE_LABELS[0]):
                return None
        return Located(hit[0], found.cells, found.row, found.confidence, label_cell=found.label_cell,
                       context=found.context)

    def _supplier(self, rows: Sequence[Row]) -> Located | None:
        """The company that issued the bill. Never the customer: the name a Bill To, Sold To, Customer or Service For
        label gives is the other party, whether the name repeats it exactly, with a suffix or branch added
        ("Northgate Provisions Inc - Plant 4"), or is its parent. In order: a labelled supplier, an "Exported from"
        footer, the letterhead, then the organisation on a Remit To or Payable To line."""

        # A "Service For" block is the site's (``SERVICE_BLOCK_HEADINGS``), but the first line in it that is not a
        # site is still a customer, so its name is the other party too.
        customers = [name for name in (self._party_name(rows, BILL_TO_LABELS),
                                       self._party_name(rows, (SERVICE_BLOCK_HEADINGS[:1],)), self._greeted(rows)) if name]
        customers += [m.group("name").split(",")[0].strip() for row in rows for cell in row.cells[:1]
                      if (m := _CUSTOMER_LINE.match(cell.text)) is not None]

        def other_party(found: Located | None) -> Located | None:
            if found is None or _CUSTOMER_LINE.match(found.raw) or _CUSTOMER_LINE.match(found.context or ""):
                return None
            return None if _is_customer(found.raw.split(",")[0], customers) else found

        labeled = self._find_labeled(rows, SUPPLIER_LABELS, accept=self._looks_like_org_name, allow_next_row=False,
                                     inline=True)
        if labeled is not None and any(_same_company(labeled.raw.split(",")[0], name) for name in customers):
            labeled = None  # a labelled supplier is out only when it is the customer itself, never a "parent"
        if labeled is not None and _CUSTOMER_LINE.match(labeled.raw):
            labeled = None
        if labeled is None and (exported := self._exported_from(rows)) is not None:
            return exported  # an explicit "Exported from <supplier>" beats a guess at the letterhead
        letterhead = other_party(self._letterhead(rows))
        if (letterhead is not None and letterhead.confidence < CONF_LETTERHEAD  # a guess at line one, not the largest text
                and not _names_a_utility(letterhead.raw) and self._is_addressee_block(rows, letterhead)):
            letterhead = None  # the block a statement is addressed with, and nothing in the name says utility
        if letterhead is not None and (labeled is None or labeled.row is None or labeled.row.index > 2):
            return letterhead
        if labeled is not None:
            labeled.raw = re.split(r"\s{2,}|\s+(?:GST|HST|VAT|Tax ID|EIN)\b", labeled.raw)[0].strip()
            return labeled
        return (self._exported_from(rows) or other_party(self._remit_to(rows))
                or other_party(self._from_header(rows)) or other_party(self._footer_organisation(rows)))

    @staticmethod
    def _footer_organisation(rows: Sequence[Row]) -> Located | None:
        """The organisation a portal export or a page footer names ("Data exported 07/08/2025 from Sierra Basin
        Energy Co. MyAccount portal"; "\u00a9 2025 Sierra Basin Energy Co. All rights reserved"): a lower candidate
        than the letterhead, the labels and the payee."""

        for row in reversed(rows):
            for cell in row.cells:
                for pattern in (_FOOTER_EXPORT_RE, _FOOTER_COPYRIGHT_RE):
                    match = pattern.search(cell.text)
                    if match is None or _VENDOR_LINE.search(cell.text):
                        continue
                    name = match.group(1).strip(" ,;")
                    words = re.sub(r"[^\w ]+", " ", name.casefold()).split()
                    if words and words[-1] in ("co", "inc", "corp", "ltd") and cell.text[match.end(1):match.end(1) + 1] == ".":
                        name += "."  # the abbreviation's own full stop
                    if (name and len(words) >= 2 and words[-1] in _ORGANISATION_WORDS
                            and StationaryCombustionExtractor._looks_like_org_name(name)):
                        return Located(name, [cell], row, CONF_FOOTER_SUPPLIER, context=cell.text)
        return None

    @staticmethod
    def _from_header(rows: Sequence[Row]) -> Located | None:
        """An email's "From: Display Name <address>": the display name, never the address or its angle brackets. The
        bill's own letterhead in the body is preferred (it is tried first); an address alone names nobody. A
        forwarded email (Fwd:, "Forwarded message", "Original Message") has the forwarder's From, not the sender's."""

        if any(_FORWARDED.search(row.text) for row in rows):
            return None
        for row in rows[:6]:
            if len(row.cells) != 1:
                continue
            match = re.match(r"\s*from\s*:\s*(.+)$", row.cells[0].text, re.IGNORECASE)
            if match is None:
                continue
            name = re.split(r"\s*<", match.group(1))[0].strip().strip("\"'").strip()
            if ("@" in name or not re.search(r"[^\W\d_]{2}", name)
                    or not StationaryCombustionExtractor._looks_like_org_name(name)
                    or not set(_company_words(name) + re.sub(r"[^\w ]+", " ", name.casefold()).split())
                    & (_LEGAL_SUFFIXES | _UTILITY_WORDS | _ORGANISATION_WORDS | {"light", "lights", "stadtwerke"})):
                return None  # an address names nobody, and a person's name ("Maria M\u00fcller") is not an organisation
            name = StationaryCombustionExtractor._sender_company(rows, name)
            return Located(name, [row.cells[0]], row, CONF_LETTERHEAD - 0.15, context=row.cells[0].text)
        return None

    # The mailbox a bill is sent from, not part of the company's name ("Acme Power Billing")
    _MAILBOX_WORDS = frozenset({"billing", "bills", "ebill", "e-bill", "invoices", "invoicing", "accounts",
                                "payments", "support", "notifications", "service", "services", "team", "department",
                                "customer", "online", "noreply", "no-reply", "paperless"})

    @staticmethod
    def _sender_company(rows: Sequence[Row], display_name: str) -> str:
        """The company behind an email's From display name. A role at the end ("Acme Power Billing") is the
        mailbox, not the name; when the body signs off with the company in full ("Acme Power Company - Business
        Billing"), that is the name."""

        words = display_name.split()
        while len(words) > 1 and words[-1].casefold().strip(".,") in StationaryCombustionExtractor._MAILBOX_WORDS:
            words.pop()
        if len(words) == len(display_name.split()):
            return display_name
        stem = " ".join(words)
        for row in rows:
            if len(row.cells) != 1:
                continue
            text = re.split(r"\s+[-\u2013\u2014|\u00b7]\s+|,", row.cells[0].text)[0].strip()
            if (text.casefold().startswith(stem.casefold() + " ") and len(text.split()) <= len(words) + 2
                    and text.split()[-1].casefold().strip(".") in _LEGAL_SUFFIXES | _ORGANISATION_WORDS):
                return text
        return stem

    @staticmethod
    def _greeted(rows: Sequence[Row]) -> str:
        """Who a message greets ("Hello Northgate Provisions Inc.,"): the customer, whatever else it names."""

        for row in rows[:20]:
            match = re.match(r"\s*(?:hello|dear|hi)\s+(.+?)\s*[,:]?\s*$", row.text, re.IGNORECASE) if len(row.cells) == 1 else None
            if match is not None and len(match.group(1).split()) >= 2:
                return match.group(1).rstrip(".,")
        return ""

    def _party_name(self, rows: Sequence[Row], groups: Sequence[Sequence[str]]) -> str:
        """The name a billing-party label gives, as written ("" when the document has none)."""

        for _, _, lines in self._label_blocks(rows, groups):
            for _, text in lines:
                if not _is_attention_line(text) and _has_letters(text):
                    return text.split(",")[0].strip()
        return ""

    def _remit_to(self, rows: Sequence[Row]) -> Located | None:
        """The organisation a bill asks to be paid ("REMIT TO: SIERRA BASIN ENERGY CO, PO BOX 618"): the name
        before the first comma or dash, or after "on behalf of". It must end in an organisation word (Co, Inc,
        Energy, Gas, Utilities...) and must not be where or through whom to pay: a bank, lockbox, remittance or
        payment-processing centre, a department, an "in care of" or "attention" line, a billing or services
        company, a PO box or a street. Those name no supplier."""

        for label_cell, row, lines in self._label_blocks(rows, REMIT_LABELS):
            for cell, text in lines[:1]:
                behalf = re.search(r"\bon behalf of\s+(.+)$", text, re.IGNORECASE)
                name = re.split(r"\s{2,}|,|\s+[-\u2013\u2014|]\s+", behalf.group(1) if behalf else text)[0].strip()
                name = name.rstrip(".")
                words = re.sub(r"[^\w ]+", " ", name.casefold()).split()
                if (name and not name[0].isdigit() and self._looks_like_org_name(name)
                        and words and words[-1] in _ORGANISATION_WORDS
                        and not _NOT_A_PAYEE.search(name)):
                    return Located(name, [cell], row, CONF_LETTERHEAD - 0.1, label_cell=label_cell, context=text)
        return None

    @staticmethod
    def _is_addressee_block(rows: Sequence[Row], found: Located) -> bool:
        """Whether the line a name was found on opens an address block (a street or PO box line, then a city,
        state and ZIP line) that a statement header ("ACCOUNT NO", "STMT DATE", "INVOICE") follows: the block
        a statement is addressed with, whose first line is the customer."""

        if found.row is None:
            return False
        following = [r.cells[0].text.strip() for r in rows[found.row.index + 1:found.row.index + 5] if len(r.cells) == 1]
        if len(following) < 3:
            return False
        street, city, header = following[:3]
        return (bool(re.match(r"^(?:\d|p\.?\s?o\.?\s*box\b)", street, re.I))
                and bool(re.match(r"^[^\d]+?,?\s+[A-Za-z]{2}\s+\d{5}(?:-\d{4})?$", city))
                and bool(re.match(r"^(?:account|acct|stmt|statement|invoice|bill)\b", header, re.I)))

    @staticmethod
    def _exported_from(rows: Sequence[Row]) -> Located | None:
        """A portal export's footer names the supplier: "Exported from Mill Creek Natural Gas Co. Business Portal 07/08/2025"."""

        for row in rows:
            for cell in row.cells:
                match = _EXPORTED_FROM_RE.search(cell.text)
                if match and not _VENDOR_LINE.search(match.group(1)) and not _VENDOR_LINE.search(cell.text.split("exported")[0]):
                    return Located(match.group(1).strip(), [cell], row, CONF_LETTERHEAD - 0.05, context=cell.text)
        return None

    def _letterhead(self, rows: Sequence[Row]) -> Located | None:
        """The largest text near the top of page 1, when it reads like an organization.

        Without geometry (plain text), the first of the top lines naming a company.
        """

        first_page = [r for r in rows if (r.page or 1) == (rows[0].page or 1)
                      and not _MAIL_HEADER.match(r.text)][:6] if rows else []
        cells = [c for r in first_page for c in r.cells if c.box and c.box["top"] < 0.2]
        if not cells:
            for row in first_page[:4]:
                text = row.cells[0].text
                if (_GREETING.match(text) or _FOOTER_EXPORT_RE.search(text) or _FOOTER_COPYRIGHT_RE.search(text)
                        or _VENDOR_LINE.search(text) or self._label_prefix(text, REMIT_LABELS[0]) is not None):
                    continue  # a greeting names the customer; a footer or a Remit To line is not the sender's letterhead
                if _PARTY_LINE.match(text) or _CUSTOMER_LINE.match(text):
                    continue  # "Customer: X Inc. . Site: ...": a line a party label opens names the other party
                if len(row.cells) == 1 and (
                        re.search(r"(?<!\w)(company|co\.?|inc\.?|llc|ltd\.?|corp\.?|utilities)(?!\w)", text, re.I)
                        or _REPORT_TITLE.search(text)):
                    name = re.split(r"\s+[-\u2013\u2014|\u00b7]\s+", text)[0].strip()
                    if self._looks_like_org_name(name) and (len(name.split()) >= 2 or not _REPORT_TITLE.search(text)):
                        return Located(name, [row.cells[0]], row, CONF_LETTERHEAD - 0.05, context=text)
            return None
        cell = max(cells, key=lambda c: (c.height, -c.order))
        if len(cells) < 2 or cell.height < 1.25 * min(c.height for c in cells):
            # No cell stands out by size (a lone line near the top, or all the same height, as
            # OCR often returns): fall back to the first line of the page, if it names an organization.
            return self._first_line_letterhead(first_page)
        text = cell.text
        prefix = self._label_prefix(text, SUPPLIER_LABELS[0])
        if prefix is not None and prefix[1]:
            text = prefix[1]
        if not self._looks_like_org_name(text) or _VENDOR_LINE.search(text):
            return None
        row = next(r for r in first_page if cell in r.cells)
        return Located(self._with_continuation(rows, row, cell, self._trim_value(text)), [cell], row, CONF_LETTERHEAD)

    # What a letterhead name may run on to on a second line. Anything else under it is the customer's name block, a
    # department, a tagline or an address, and never joins.
    _NAME_CONTINUATIONS = frozenset({"power and light", "gas and electric", "light and power", "electric", "light",
                                     "utilities", "utility district", "water and power"})
    _NOT_A_NAME_CONTINUATION = re.compile(
        r"\b(?:department|dept|service|services|billing|customer|inc|co|corp|llc)\b", re.IGNORECASE)

    def _with_continuation(self, rows: Sequence[Row], row: Row, cell: Cell, text: str) -> str:
        """A letterhead name that runs on to a second line directly under it ("RAINIER SOUND" over "POWER & LIGHT").
        Only a known continuation phrase joins (power & light, gas & electric, light & power, electric, light,
        utilities, utility district, water & power), never a line with department, service, billing, customer, Inc,
        Co, Corp or LLC in it (a customer's name block, "NATURAL GAS SERVICE", "BILLING DEPARTMENT"), and only when
        the line is no taller than the first and less than half a line below it."""

        words = re.sub(r"[^\w ]+", " ", text.casefold()).split()
        if cell.box is None or not words or words[-1] in LETTERHEAD_END_WORDS:
            return text
        bottom = cell.box["top"] + cell.box["height"]
        for below in rows[row.index + 1:row.index + 3]:
            if below.page != row.page:
                break
            for other in below.cells:
                if other.box is None or abs(other.left - cell.left) > 0.02:
                    continue
                gap = other.box["top"] - bottom
                line = other.text.strip()
                phrase = " ".join(re.sub(r"[^\w ]+", " ", line.casefold().replace("&", " and ")).split())
                if (0 <= gap <= 0.5 * cell.height and other.height <= cell.height and phrase in self._NAME_CONTINUATIONS
                        and not self._NOT_A_NAME_CONTINUATION.search(line) and line.isupper() == text.isupper()):
                    return f"{text} {line}"
        return text
        bottom = cell.box["top"] + cell.box["height"]
        for below in rows[row.index + 1:row.index + 3]:
            if below.page != row.page:
                break
            for other in below.cells:
                if other.box is None or abs(other.left - cell.left) > 0.02:
                    continue
                gap = other.box["top"] - bottom
                line = other.text.strip()
                parts = re.sub(r"[^\w ]+", " ", line.casefold()).split()
                if (0 <= gap <= cell.height and not re.search(r"\d", line) and 0 < len(parts) <= 4
                        and any(part in LETTERHEAD_END_WORDS or part in ("light", "lights") for part in parts)
                        and line.isupper() == text.isupper()  # a tagline in another case is not a name
                        and self._label_prefix(line, self.ALL_LABELS) is None):
                    return f"{text} {line}"
        return text

    def _first_line_letterhead(self, first_page: Sequence[Row]) -> Located | None:
        """The first line of the page when it is alone on its row and its last word is an
        organization word (``LETTERHEAD_END_WORDS``: "City Water Department", "Pacific Electric");
        stricter than ``_looks_like_org_name``, since size is no evidence."""

        row = first_page[0] if first_page else None
        if row is None or len(row.cells) != 1 or _CUSTOMER_LINE.match(row.cells[0].text):
            return None
        cell = row.cells[0]
        # "Shell Energy UK Limited, Elder House, 586-592 Elder Gate" -> the name before the address
        name = re.split(r"\s+[-\u2013\u2014|]\s+|,", cell.text)[0].strip()
        low = f" {_norm(name)}"
        titled = re.search(r"\b(?:" + "|".join(DOCUMENT_TITLE_WORDS) + r")\b", low)  # "Natural Gas Utility Bill"
        last = re.sub(r"[^\w-]", "", low.split()[-1]) if low.split() else ""  # "Ltd." -> "ltd"
        if ":" in name or titled or last not in LETTERHEAD_END_WORDS or not self._looks_like_org_name(name):
            return None
        return Located(self._trim_value(name), [cell], row, CONF_LETTERHEAD - 0.05, context=cell.text)

    @staticmethod
    def _looks_like_org_name(value: str) -> bool:
        low = f" {_norm(value)}"
        if not re.search(r"[A-Za-z]{3}", value) or re.fullmatch(r"[\d\W]+", value):
            return False
        if any(low.strip().startswith(word) for word in DOCUMENT_TITLE_WORDS) and not any(h in low for h in ORG_HINTS):
            return False
        return any(h in low for h in ORG_HINTS) or value.isupper() or len(value.split()) >= 2

    # =================================================================================
    # Fuel
    # =================================================================================
    _QUANTITY_UNIT = re.compile(r"(?:^|[\s:=])\d[\d,.]*\s*([^\W\d_]+)$")

    def _units_by_page(self, rows: Sequence[Row]) -> dict[int | None, set[str]]:
        """The units a page's cells state, by page: a unit on its own or after a figure ("therm", "500 gal")."""

        found: dict[int | None, set[str]] = {}
        for row in rows:
            for cell in row.cells:
                text = cell.text.strip()
                match = self._QUANTITY_UNIT.search(text)
                word = match.group(1) if match else text
                if len(word.split()) == 1 and not fuel_units.is_ambiguous_in_text(word) \
                        and (unit := self._canonical_unit(word)) is not None:
                    found.setdefault(row.page, set()).add(unit)
        return found

    def _titled_fuel(self, rows: Sequence[Row]) -> Located | None:
        """The fuel a statement's own title names ("Natural Gas Statement", "Propane Delivery Statement"), which the
        supplier's name ("Gas & Propane Co.") does not decide. It counts only when the title names the fuel specifically
        (a bare "Gas" does not: propane is gas too), every unit on the pages agrees with that fuel (therm, CCF, MMBtu
        for natural gas; never gallons or litres), every page that states a quantity has such a title and all the titles
        name the one fuel: one page's title is never applied to another statement's lines."""

        titles: list[tuple[Row, Cell, str]] = []
        for row in rows:
            for cell in row.cells:
                text = _norm(cell.text)
                named = self._fuel(cell.text) if _SERVICE_TITLE.match(text) else None
                if named is not None and (named[0] != "natural_gas" or "natural gas" in text):
                    titles.append((row, cell, named[0]))
        if not titles or len({fuel for _, _, fuel in titles}) != 1:
            return None
        units = self._units_by_page(rows)
        title_fuel = titles[0][2]
        if not units or not all(self._unit_fits_fuel(unit, title_fuel) for found in units.values() for unit in found):
            return None
        if not set(units) <= {row.page for row, _, _ in titles}:
            return None
        row, cell, _ = titles[0]
        return Located(cell.text, [cell], row, CONF_DOCUMENT_SCAN)

    def _keep_each_lines_fuel(self, rows: Sequence[Row], records: Sequence[UsageRecord], doc_fuel: Located) -> None:
        """A renewable gas line does not name the fuel of the other lines. A line that names it itself is it; where one
        does, a line with no fuel of its own is natural gas when it says "gas", or the document names natural gas too."""

        own = [(r, next((c for c in r.quantity.row.cells if _RENEWABLE_GAS_RE.search(_norm(c.text))), None))
               for r in records if r.quantity.row is not None]
        if self.CANONICAL_TYPE_ID != CANONICAL_TYPE_ID or not any(cell for _, cell in own):
            return
        named = self._fuel(doc_fuel.raw)
        plain = next(((row, cell) for row in rows if not row.hidden for cell in row.cells
                      if _THE_GAS_ITSELF_RE.search(_RENEWABLE_GAS_RE.sub(" ", _norm(cell.text)))), None)
        for record, cell in own:
            if record.fuel is not None or record.fuel_empty or record.quantity.row is None:
                continue
            if cell is not None:
                record.fuel = Located(cell.text, [cell], record.quantity.row, CONF_TABLE)
            elif named is not None and named[0] == "biogas":
                gas = next((c for c in record.quantity.row.cells if re.search(r"\bgas\b", _norm(c.text))), None)
                if gas is not None:
                    record.fuel = Located("natural gas", [gas], record.quantity.row, CONF_TABLE)
                elif plain is not None:
                    record.fuel = Located("natural gas", [plain[1]], plain[0], CONF_TABLE)

    def _document_fuel(self, rows: Sequence[Row]) -> Located | None:
        labeled = self._find_labeled(rows, self.FUEL_LABEL_GROUPS, accept=lambda v: self._fuel(v) is not None,
                                     accept_bare=lambda v: self._fuel(v) is not None)
        if labeled is not None:
            return labeled
        if (titled := self._titled_fuel(rows)) is not None:
            return titled
        for row in rows:
            for cell in row.cells:
                if self._fuel(cell.text) is not None:
                    return Located(cell.text, [cell], row, CONF_DOCUMENT_SCAN)
        return None

    # =================================================================================
    # Periods
    # =================================================================================
    def _document_period(self, rows: Sequence[Row]) -> tuple[Located | None, Located | None]:
        def starts_with_date(value: str) -> bool:
            hit = parse_date(value)
            return hit is not None and hit[1] == 0

        def starts_with_range(value: str) -> bool:
            return starts_with_date(value) and len(parse_dates(value)) >= 2

        # every cell-start pass first, then the mid-cell ones in the same priority order
        for inline in (False, True):
            delivery = self._find_labeled(rows, DELIVERY_DATE_LABELS, accept=lambda v: parse_date(v) is not None,
                                          accept_bare=starts_with_date, inline=inline, inline_only=inline)
            if delivery is not None:
                return delivery, delivery
            ranged = self._find_labeled(rows, RANGE_PERIOD_LABELS, accept=lambda v: len(parse_dates(v)) >= 2,
                                        accept_bare=starts_with_range, inline=inline, inline_only=inline)
            if ranged is not None:
                return ranged, ranged
            start = self._find_labeled(rows, START_LABELS, accept=lambda v: parse_date(v) is not None,
                                       accept_bare=starts_with_date, inline=inline, inline_only=inline)
            end = self._find_labeled(rows, END_LABELS, accept=lambda v: parse_date(v) is not None,
                                     accept_bare=starts_with_date, inline=inline, inline_only=inline)
            if start is not None or end is not None:
                # "Service from January 1, 2025 through January 31, 2025": one value holds both dates
                if end is None and start is not None and len(parse_dates(start.raw)) >= 2:
                    return start, start
                if start is None and end is not None and len(parse_dates(end.raw)) >= 2:
                    return end, end
                return start, end
        alone = self._standalone_range(rows)
        return (alone, alone) if alone is not None else (None, None)

    @staticmethod
    def _standalone_range(rows: Sequence[Row]) -> Located | None:
        """A period with no label, as a consumer-style bill prints it ("October 1 - 31, 2025"): a cell that
        is exactly a date, a dash (or "to", "through") and a date, 20 to 100 days long, and not labelled as a
        due, statement or next-read date. Only when the document has exactly one such range (a bill that
        also prints last year's, or a chart's, is ambiguous)."""

        found: list[tuple[Row, Cell]] = []
        for row in rows:
            for cell in row.cells:
                text = cell.text.strip().rstrip(".")
                if _only_a_date_range(text) and not _labelled_as(rows, cell, _NOT_A_SERVICE_PERIOD):
                    found.append((row, cell))
        if len(found) != 1:
            return None
        row, cell = found[0]
        return Located(cell.text.strip(), [cell], row, CONF_LETTERHEAD, context=cell.text)

    # =================================================================================
    # Quantities
    # =================================================================================
    # A two-column table (a label and a quantity) on a spreadsheet is read as usage; the electricity extractor
    # (and so the thermal one) stays on three or more columns.
    TWO_COLUMN_USAGE = True
    # A two-column table in a CSV file is read too, but only when nothing else read the file (a labeled quantity or
    # quarters and months listed one per row are read as they always were), and only by the extractors that opt in.
    TWO_COLUMN_CSV = True

    def _usage_table_records(self, rows: Sequence[Row], csv_two_columns: bool = False) -> list[UsageRecord]:
        # A two-column table is read only when the sheet has no usage table of three or more columns: a
        # two-column summary above the detail must not replace it.
        two = self.TWO_COLUMN_USAGE and not any(
            len(r.cells) >= 3 and self._usage_header(r) is not None for r in rows)
        first: list[UsageRecord] = []
        for row in rows:
            header = self._usage_header(row, two_columns=two, csv_two_columns=csv_two_columns)
            if header is None and (stated := self._weight_unit_above(rows, row)) is not None:
                # "Date | Weight" under "Coal deliveries (tons)": the column is a quantity, in the unit stated there
                named = [replace(c, text=f"{c.text} ({stated[0]})")
                         if _norm(c.text).strip(" :#") in _BARE_WEIGHT_HEADERS else c for c in row.cells]
                header = self._usage_header(replace(row, cells=named), two_columns=two, csv_two_columns=csv_two_columns)
            if header is None or (csv_two_columns and "label_period" in header):
                continue  # a CSV table of months or quarters stays with the period-row read (and its history rule)
            texts = [_norm(c.text) for c in row.cells]
            if (texts[header["quantity"]].strip(" :#") in ("quantity", "qty") and "unit" not in header
                    and not any(t.strip(" :#") in ("unit", "units", "uom") for t in texts)
                    and len(weights := self._weight_columns(texts, {header["quantity"]})) == 1
                    # the title, the header, or a line of this table ("Propane cylinder 33 lb"), never a footnote
                    and any(re.search(r"(?<!\bno )\bcylinders?\b(?! (?:are )?not\b)", _norm(c.text))
                            for r in [*rows[: row.index + 1],
                                      *(r for r in rows[row.index + 1:] if len(r.cells) == len(row.cells))]
                            for c in r.cells)):
                header["quantity"] = weights[0]  # "Quantity" of a cylinder table is how many: the weight is the fuel
            records = self._table_records(rows, row, header)
            if records and self._table_fits(records):
                return records
            first = first or records
        return first  # no table is this reader's own kind: the first one read, as before

    def _table_fits(self, records: Sequence[UsageRecord]) -> bool:
        """Whether a usage table is this reader's kind of service. A bill that holds a gas table and an electric one
        (a combined bill) is read for its own kind: the first table is not always the one."""

        return any(not (u := self._find_unit(r.unit_raw or "")) or u not in ELECTRIC_UNITS for r in records)

    def _usage_header(self, row: Row, two_columns: bool = False,
                      csv_two_columns: bool = False) -> dict[str, int] | None:
        if len(row.cells) < (2 if two_columns else 3):
            return None
        texts = [_norm(c.text) for c in row.cells]
        weighed = any(re.search(r"\btare\b", t) for t in texts)  # a weighbridge table: gross and tare are no usage
        # "Read on January 1, 2025" is a label that names a date, not a value: blank dates first.
        # "L/100 km" is a rate header, not a value
        undated = [_PER_HUNDRED_RE.sub(" ", _blank_dates(_HEADER_MARK_RE.sub(" ", t))) for t in texts]
        if any(re.search(r"\d{3}|\d,\d|\d\.\d|\d/\d", t) for t in undated):
            return None  # header rows carry labels, not values
        scores: list[tuple[int, int]] = []
        # "Peak kWh | Off-peak kWh": a bare Peak is a time-of-use part when the row has another part
        drop_peak = self.SUMS_TIME_OF_USE and any(_TIME_OF_USE.search(t) and not _TOTAL_WORD.search(t) for t in texts)
        for index, text in enumerate(texts):
            if self._not_usage(text) or (drop_peak and _BARE_PEAK.search(text) and not _TOTAL_WORD.search(text)):
                continue  # variance, year to date, prior year, inventory, on-peak, solar...: never the usage column
            if weighed and re.search(r"\b(?:tare|gross)\b", text):
                continue
            if text.strip(" :#") == "net" and not weighed and any(_MONEY_COLUMN_RE.search(t) for t in texts):
                continue  # "Net | VAT | Gross": money
            if text.strip(" :#") in self.DATE_HEADERS:
                continue  # "Date delivered" holds dates, whatever "delivered" says
            score = self._quantity_header_score(text)
            if score > 0:
                scores.append((score, index))
        sum_tou = False
        # "As received tons | Dry tons": what was burned is the as-received weight, never the dry one
        received = [i for i, t in enumerate(texts) if _as_received_unit(t) and not self._not_usage(t)]
        if len(received) == 1 and any(re.search(r"\bdry\b", t) for t in texts):
            scores = [(10, received[0])]
        counts = {i for i, t in enumerate(texts) if _counts_cylinders(t)}
        if not scores and counts and len(row.cells) >= 3 and any(t.strip(" :#") in self.DATE_HEADERS for t in texts):
            scores.append((1, min(counts)))  # a dated table of cylinder counts: its rows, with no quantity
        if not scores and self.SUMS_TIME_OF_USE and len(row.cells) >= 3:
            parts = self._tou_columns(texts)
            if parts:
                scores.append((self._quantity_header_score(texts[parts[0]]), parts[0]))
                sum_tou = True  # only time-of-use columns and no total: their sum is the quantity (flagged)
        if not scores:
            return None
        if len(row.cells) == 2 and not (all(c.column is not None for c in row.cells)
                                        and (row.sheet is not None or csv_two_columns)  # a CSV row only as a last resort
                                        and self._two_column_header_is_usage(texts, scores)):
            return None  # two columns are only read from a spreadsheet (or a CSV file), where a table is a block of columns
        columns: dict[str, int] = {"quantity": max(scores)[1]}
        columns["picked"] = columns["quantity"]  # the column its heading alone picks (``_check_weights``)
        if sum_tou:
            columns["tou_sum"] = 1
        # "Quantity | Unit" is a real quantity (a vehicle log may take "Unit" for a unit number, so the word counts too)
        with_unit_column = any(t.strip(" :#") in (*self.UNIT_HEADERS, "unit", "units", "uom") for t in texts)
        if counts and (columns["quantity"] in counts
                       or (not with_unit_column and self._find_unit(texts[columns["quantity"]]) is None)):
            # A count of cylinders is never the fuel: the weight beside it is; with none, the quantity stays empty.
            weights = self._weight_columns(texts, counts)
            if len(weights) == 1:
                columns["quantity"] = weights[0]
            elif columns["quantity"] in counts:
                columns["count_only"] = 1
        # A table with exactly one actual-quantity column and a planned, budgeted, ordered, forecast or estimated one
        # reads the actual column, whichever sits to the right. With none or several, today's pick (and its flag) stays.
        if len(row.cells) > 2 and any(_PLANNED_OR_ESTIMATED_HEADER.search(texts[i]) for _, i in scores):
            actual = [sc for sc in scores if self._is_actual_header(texts[sc[1]])]
            if len(actual) == 1:
                columns["quantity"] = actual[0][1]
        if self.RUN_LOG_WITHOUT_FUEL and any(_RUN_HOURS_RE.search(t.replace("_", " ")) for t in texts):
            added = self._fuel_added_index(texts)
            if added is not None:
                columns["quantity"] = added  # a run log's quantity is the fuel added, not a tank level
        for index, text in enumerate(texts):
            if index == columns["quantity"]:
                continue
            bare = text.strip(" :#")
            spaced = " ".join(bare.replace("_", " ").split())  # "bill_start_date" as exported
            extra = next(
                (key for key, names in self.EXTRA_COLUMNS.items()
                 if key not in columns and any(text == n or bare == n or text.startswith(n + " ") for n in names)),
                None,
            )
            if extra is not None:
                columns[extra] = index
            elif "unit" not in columns and bare in self.UNIT_HEADERS:
                columns["unit"] = index
            elif "id" not in columns and not _READ_HEADER.match(bare) and any(
                    bare == h or bare.startswith(h + " ") for h in self.ID_HEADERS):
                columns["id"] = index
            elif "product" not in columns and bare in self.PRODUCT_HEADERS:
                columns["product"] = index
            elif "range" not in columns and bare in _RANGE_HEADERS:
                columns["range"] = index
            elif "start" not in columns and spaced in _START_HEADERS:
                columns["start"] = index
            elif "end" not in columns and spaced in _END_HEADERS:
                columns["end"] = index
            elif "date" not in columns and bare in self.DATE_HEADERS and bare not in _SHIP_DATE_HEADERS:
                columns["date"] = index
            if "meter" not in columns and _METER_HEADER.fullmatch(bare):
                columns["meter"] = index  # the row's own meter number, for a bill of several meters
        if "date" not in columns:  # a ship date dates the row only when the table has no delivery or other date
            shipped = next((i for i, t in enumerate(texts) if i not in columns.values()
                            and t.strip(" :#") in _SHIP_DATE_HEADERS and t.strip(" :#") in self.DATE_HEADERS), None)
            if shipped is not None:
                columns["date"] = shipped
        # "Month | Therms" or "Month | Therms | Targeted reduction therms": the one column left besides the quantity (a column that
        # is never usage - a target, a budget, a plan, a variance - does not count) names the period of each line
        days_header = re.compile(r"(?:(?:billing|service|no\.? of|number of) )?days(?: in (?:period|cycle))?")
        left = [i for i, t in enumerate(texts) if i != columns["quantity"] and t.strip(" :#") and not self._not_usage(t)
                and not is_use_count(t) and not days_header.fullmatch(t.strip(" :#"))]
        # (a Days column beside the month label is a companion column, like a target: the month still dates the row)
        if "date" not in columns and len(left) == 1 and (
                len(texts) == 2 or any(self._not_usage(t) or is_use_count(t) or days_header.fullmatch(t.strip(" :#")) for t in texts)):
            if texts[left[0]].strip(" :#") in _PERIOD_LABEL_HEADERS:
                columns["label_period"] = left[0]  # the label column names the period
        if columns.get("product") is not None and texts[columns["product"]].strip(" :#") in _GENERIC_PRODUCT_HEADERS:
            taken = set(columns.values())
            better = next((i for i, t in enumerate(texts) if i not in taken
                           and t.strip(" :#") in _FUEL_PRODUCT_HEADERS and t.strip(" :#") in self.PRODUCT_HEADERS),
                          None)
            if better is not None:
                columns["product_alt"] = better  # taken only if its cells really name a fuel (_table_records)
        return columns

    def _weight_columns(self, texts: list[str], counts: set[int]) -> list[int]:
        """The columns of fuel weights: never a cylinder's size, nor a gross, tare, empty or full weight."""

        found = [i for i, t in enumerate(texts) if i not in counts and _weighs(t) and not self._not_usage(t)
                 and not _NOT_A_TOTAL_WEIGHT.search(t)]
        totals = [i for i in found if re.search(r"\btotal\b", texts[i])]  # "Weight (lb) | Total (lb)": the total
        return totals if len(found) > 1 and len(totals) == 1 else found

    def _two_column_header_is_usage(self, texts: list[str], scores: list[tuple[int, int]]) -> bool:
        """On a spreadsheet, a two-column table is usage only when one column is plainly a quantity (its header names a unit or a
        quantity word, score 2+) and the other is a label/period/fuel column: it has letters and is not itself
        a quantity or a unit. "Item | Notes", "Name | Phone" and "Product | Unit" are not."""

        if len(scores) != 1 or scores[0][0] < 2:
            return False
        if re.search(r"/|\bper\b|co2|emission|factor|hhv|heat (value|content)", texts[scores[0][1]]):
            return False  # a rate, factor or conversion table, not usage
        if re.search(r"budget|ordered|planned|forecast", texts[scores[0][1]]):
            return False  # a quantity that was not used: budgeted, ordered, planned or forecast
        other = texts[1 - scores[0][1]].strip(" :#")
        if other in ("row labels", "column labels") or texts[scores[0][1]].startswith(("sum of ", "count of ", "average of ")):
            return False  # a pivot table restates a table kept elsewhere
        if not _has_letters(other) or other in self.UNIT_HEADERS or other.endswith(" unit"):
            return False
        return not any(w in other for w in self.QTY_EXCLUDE)

    # Unit lookups, so a subclass can know units the others must not (the thermal
    # extractor's kBtu, ton-hours and Mlb of steam).
    def _find_unit(self, text: str | None) -> str | None:
        return fuel_units.find_unit(text)

    def _canonical_unit(self, text: str | None) -> str | None:
        return fuel_units.canonical_unit(text)

    SUMS_TIME_OF_USE = False  # the electricity reader reads on-/off-peak columns as their sum when no total is given

    def _not_usage(self, text: str) -> bool:
        """A header that is never the usage column. For the electricity reader, a time-of-use part (on-peak, off-peak,
        mid-peak, shoulder, unless the header also says total, both, all or "+") is one too: its parts are summed."""

        if _not_usage_header(text):
            return True
        return bool(self.SUMS_TIME_OF_USE and _TIME_OF_USE.search(text) and not _TOTAL_WORD.search(text))

    def _tou_columns(self, texts: Sequence[str]) -> list[int]:
        """Cell positions of the time-of-use parts, all in the dimension of the first (kWh and MWh, never kW)."""

        found: list[tuple[int, str]] = []
        has_parts = any(_TIME_OF_USE.search(t) and not _TOTAL_WORD.search(t) for t in texts)
        for i, t in enumerate(texts):
            if (((_TIME_OF_USE.search(t) or (has_parts and _BARE_PEAK.search(t))) and not _TOTAL_WORD.search(t))
                    and not _NOT_USAGE_STRONG.search(t) and self._quantity_header_score(t) > 0):
                unit = self._canonical_unit(t) or self._find_unit(t)
                if unit is not None:
                    found.append((i, unit))
        if not found:
            return []
        dimension = fuel_units.dimension_of(found[0][1])
        return [i for i, u in found if fuel_units.dimension_of(u) == dimension]

    def _is_actual_header(self, text: str) -> bool:
        """A header that says it is the actual quantity (actual, used, usage, consumption, consumed, delivered, billed,
        purchased), or is only a unit or quantity word ("Gallons", "kWh", "Quantity", "Steam (Mlb)")."""

        if _PLANNED_OR_ESTIMATED_HEADER.search(text) or self._not_usage(text):
            return False
        if _ACTUAL_WORD.search(text) or text.strip() in ("quantity", "qty"):
            return True
        if self._canonical_unit(text) is not None:
            return True
        paren = re.fullmatch(r"([a-z]+)\s*\(([^()]{1,20})\)", text.strip())
        return bool(paren and self._canonical_unit(paren.group(2)))

    def _quantity_header_score(self, text: str) -> int:
        bare = text.strip(" :#")
        if any(word in text for word in self.QTY_EXCLUDE) or bare in self.UNIT_HEADERS or bare.endswith(" unit"):
            return 0
        unit = self._canonical_unit(text) or self._find_unit(text)
        # "Imp gal": no unit we hold, so the figure is read with its unit missing. Below any column in a unit we do hold.
        imperial = unit is None and fuel_units.is_imperial_gallon(text)
        if unit is None and (any(w in text for w in (*_QUANTITY_WORDS, "weight", "net ")) or self._fuel(text) is not None):
            # "Fuel Dispensed (L)": a unit in parentheses ends a header, so even a bare "L" is the unit here,
            # but only for a header that also names a quantity ("Tank Capacity (L)" is not one). A bare "L"
            # in free text stays ambiguous: find_unit skips it.
            paren = re.search(r"\(([^()]{1,20})\)\s*$", text)
            unit = self._canonical_unit(paren.group(1)) if paren else None
        score = 0
        if any(w in text for w in ("usage", "consumption", "consumed", "delivered", "billed", "used", "issued",
                                   "dispensed", "pumped")):
            score += 4
        if any(w in text for w in ("qty", "quantity")):
            score += 3
        if "volume" in text:
            score += 1
        if imperial:
            score += 2
        if unit is not None:
            score += 2 + (1 if fuel_units.dimension_of(unit) == fuel_units.ENERGY else 0)
            if self._canonical_unit(text) is not None:
                score += 1  # the whole header is a unit, e.g. "Dth", "Gallons"
        if bare in _NET_WEIGHT_HEADERS:
            score += 1
        if "difference" in text:
            score = min(score, 1)
        return score

    def _super_header_unit(self, rows: Sequence[Row], header_row: Row, columns: dict[str, int]) -> Located | None:
        """A two-row header: the unit the cell directly above the quantity header states ("Consumption (therms)" over
        "Usage"). Only a text cell of the row just above the header, in the quantity's own column, in a row with no
        figure in it. Whether it fits the fuel is judged per record (``_record_values``)."""

        quantity = header_row.cells[columns["quantity"]]
        column = self._column_of(quantity)
        if column is None:
            return None
        # another column of the header row that reads as the quantity just as well: which column is the quantity is
        # not certain (side-by-side tables), so the cell above is not taken for it
        score = self._quantity_header_score(_norm(quantity.text))
        if any(c is not quantity and self._quantity_header_score(_norm(c.text)) >= score for c in header_row.cells):
            return None
        above = next((r for r in reversed(rows[:header_row.index])
                      if r.sheet == header_row.sheet and r.page == header_row.page), None)
        # the header block directly above: a row of two or more text cells with no digit in any (a sheet title is one
        # cell, an earlier table's data row has an id or a figure)
        if (above is None or above.hidden or len(above.cells) < 2
                or any(re.search(r"\d", c.text) for c in above.cells)):
            return None
        if (above.sheet_row is not None and header_row.sheet_row is not None
                and header_row.sheet_row - above.sheet_row != 1):
            return None  # directly above only: a blank row between is not a two-row header
        cell = next((c for c in above.cells if self._column_of(c) == column), None)
        if cell is None or re.search(r"\bper\b|/|\brate\b|\bcost\b|\bprice\b|\$", cell.text, re.I):
            return None
        paren = re.search(r"\(([^()]{1,20})\)", cell.text)
        text = paren.group(1) if paren and self._canonical_unit(paren.group(1)) else cell.text
        found = self._canonical_unit(text) or self._find_unit(cell.text)
        if found is None:
            return None
        return Located(found, [cell], above, CONF_TABLE)  # the unit actually found, so the fuel-fit check judges it

    # A transaction list (fuel card) holds dated lines with no quantity; the stationary reader stops at one.
    SKIP_QUANTITYLESS_DATED_ROWS = False

    def _table_records(self, rows: Sequence[Row], header_row: Row, columns: dict[str, int]) -> list[UsageRecord]:
        records = self._table_records_core(rows, header_row, columns)
        records = self._check_weights(rows, header_row, columns, records)
        # Side-by-side quantity columns that name different fuel families ("Diesel gallons | Propane gallons"): each row
        # reads the column that names its own fuel family. A row whose family no column names keeps today's pick and is
        # flagged. Never a skipped row. One quantity column that names a fuel is read for every row, whatever its fuel.
        texts = [_norm(c.text) for c in header_row.cells]
        family_columns: dict[int, str] = {}
        for index, text in enumerate(texts):
            family = _fuel_family(text)
            if family is not None and not self._not_usage(text) and self._quantity_header_score(text) > 0:
                family_columns[index] = family
        if len(set(family_columns.values())) < 2 or "product" not in columns:
            return records
        result: list[UsageRecord] = []
        alternatives: dict[int, dict[int, UsageRecord]] = {}
        for record in records:
            row_family = _fuel_family(record.fuel.raw) if record.fuel is not None else None
            target = next((i for i, f in family_columns.items() if f == row_family), None)
            if target is None:
                record.fuel_column_missing = True  # no column names this row's fuel: today's pick, flagged for a person
                result.append(record)
            elif target == columns["quantity"] or record.quantity.row is None:
                result.append(record)
            else:
                if target not in alternatives:
                    alternatives[target] = {r.quantity.row.index: r for r in self._table_records_core(
                        rows, header_row, {**columns, "quantity": target}) if r.quantity.row is not None}
                result.append(alternatives[target].get(record.quantity.row.index, record))
        return result

    _weight_rows: frozenset[int] = frozenset()  # the rows ``_check_weights`` would not take a weight for

    def _check_weights(self, rows: Sequence[Row], header_row: Row, columns: dict[str, int],
                       records: list[UsageRecord]) -> list[UsageRecord]:
        """A table of cylinders with a count and a weight column: the weight is the fuel only where it can be the row's
        total. A weight of one cylinder or of a pallet, or one that may be, is not taken for the total: the column the
        heading alone picks is read, with no ship date, as before either was known, and its rows are flagged for a
        person (``_weight_rows``, which also marks them when another read of the table wins). Nothing is multiplied."""

        texts = [_norm(c.text) for c in header_row.cells]
        counts = [i for i, t in enumerate(texts) if _counts_cylinders(t) or t.strip(" :#") in ("quantity", "qty")]
        weights = [i for i, t in enumerate(texts) if i not in counts and _weighs(t)]
        table = [*rows[: header_row.index + 1],
                 *(r for r in rows[header_row.index + 1:] if len(r.cells) == len(header_row.cells))]
        if not counts or not weights or not any(_CYLINDER_WORD.search(_norm(c.text)) for r in table for c in r.cells):
            return records
        chosen = columns["quantity"]
        if chosen in weights and not _NOT_A_TOTAL_WEIGHT.search(texts[chosen]):
            return records  # whether each row's weight is its total is judged on the records (``_unsure_weights``)
        kept = {**columns, "quantity": columns.get("picked", chosen)}
        if "date" in kept and texts[kept["date"]].strip(" :#") in _SHIP_DATE_HEADERS:
            del kept["date"]  # as read before either column was known
        if kept != columns:
            records = self._table_records_core(rows, header_row, kept)
        for record in records:
            record.weight_unsure = True
        self._weight_rows = self._weight_rows | {r.quantity.row.index for r in records if r.quantity.row is not None}
        return records

    def _unsure_weights(self, records: list[UsageRecord], rows: Sequence[Row]) -> None:
        """Marks each weight that may not be its row's total. Beside a count, a weight is taken as the total without a
        person only when its heading says total, or the count is 1. Every other one waits for a person, whatever its
        size: nothing is multiplied and no figure is changed."""

        headers: list[tuple[Row, list[int]]] = []
        for line in rows:
            texts = [_norm(c.text) for c in line.cells]
            counts = [i for i, t in enumerate(texts)
                      if _counts_cylinders(t) or _COUNT_COLUMN_RE.fullmatch(t.strip(" :#."))]
            if counts and len(texts) > 1 and not any(parse_number(c.text, quantity=True) for c in line.cells):
                headers.append((line, counts))
        stated = [int(m.group(1) or m.group(2)) for r in rows for m in _COUNT_LINE_RE.finditer(_norm(r.text))]
        for record in records:
            row, quantity = record.quantity.row, record.quantity
            if row is None:
                continue
            unit = (self._canonical_unit(record.unit_raw or "") or self._find_unit(record.unit_raw or "")
                    or self._find_unit(record.quantity_header or ""))
            mass = unit is not None and fuel_units.dimension_of(unit) == fuel_units.MASS
            above = [(h, counts) for h, counts in headers if h.index < row.index and h.sheet == row.sheet]
            if not above:
                if mass and any(n > 1 for n in stated) and not re.search(r"\btotal\b", _norm(row.text)):
                    record.weight_unsure = True
                continue
            header, counts = above[-1]
            cells = self._assign_columns(row, header.cells)
            printed = quantity.cells[0].text if quantity.cells else quantity.raw
            at = next((i for i, c in cells.items() if i not in counts and c.text == printed),
                      next((i for i, c in cells.items() if c.text == printed), None))
            name = _norm(header.cells[at].text) if at is not None else _norm(record.quantity_header or "")
            if not (mass or _weighs(name)) or (re.search(r"\btotal\b", name) and not _NOT_A_TOTAL_WEIGHT.search(name)):
                continue
            numbers = [parse_number(cells[i].text, quantity=True) for i in counts if i in cells and i != at]
            if not numbers and all(i == at for i in counts):
                continue  # the only counting column is the quantity itself: there is no count beside it
            single = bool(numbers) and all(n is not None and n[0] <= 1 for n in numbers)
            if not single or _NEVER_ITEM_WEIGHT.search(name):
                record.weight_unsure = True

    def _dated_rows_follow(self, rows: Sequence[Row], position: int, header_cells: Sequence[Cell],
                           columns: dict[str, int], looked: dict[int, tuple[int, int]]) -> bool:
        """Whether a later line of this table has a date and a quantity of its own: a real transaction. Only a
        table with a date column of its own is judged this way (a transaction list); other tables keep the
        rule that a total ends reading unless a new meter starts.

        ``looked`` keeps, for each header, the last look (where it started and what it found), so a table of many total
        lines is not read again from each of them."""

        if not {"date", "start", "end", "range"} & columns.keys():
            return False
        if "id" in columns and _norm(header_cells[columns["id"]].text).strip(" :#") in _METER_ID_HEADERS:
            return False  # a table of meters: after a Total, only a new meter goes on (see _starts_new_meter)
        start, found = looked.get(id(header_cells), (None, -1))
        if start is None or position < start or 0 <= found < position:
            found = -1
            for at in range(position, len(rows)):
                assigned = self._assign_columns(rows[at], header_cells)
                qty = assigned.get(columns["quantity"]) if "quantity" in columns else None
                if (qty is not None and parse_number(qty.text, quantity=True) is not None
                        and any(parse_date(c.text) for c in rows[at].cells)):
                    found = at
                    break
            looked[id(header_cells)] = (position, found)
        return found >= 0

    @staticmethod
    def _total_label_at(row: Row, date_cells: Sequence[Cell] = ()) -> int | None:
        """The column of a total label ("Total", "Statement total", "Summary") when the row is a total line, else
        None. A row with a date is a transaction (a merchant called Total, a vehicle called TOTAL). Without one it
        is a total when the label is in the first column or sits where the date should be, or when every other
        cell holds only a number or nothing."""

        if any(parse_date(c.text) for c in row.cells):
            return None
        at = next((i for i, c in enumerate(row.cells) if _TOTAL_LABEL_CELL_RE.fullmatch(_norm(c.text).strip())), None)
        if at is None:
            # "Card 0193 total", "Diesel subtotal": a label that says total, with only numbers beside it
            at = next((i for i, c in enumerate(row.cells) if _TOTAL_WORD_IN_LABEL_RE.search(_norm(c.text))
                       and all(not o.text.strip() or parse_number(o.text) is not None
                               for j, o in enumerate(row.cells) if j != i)), None)
        if at is None:
            return None
        if at == 0 or any(row.cells[at] is d for d in date_cells) or all(not c.text.strip() or parse_number(c.text) is not None
                          for i, c in enumerate(row.cells) if i != at):
            return at
        return None

    @staticmethod
    def _flat_charge_line(row: Row) -> bool:
        """A charge line with a label and a money amount only (no quantity, no rate): "Customer Charge  $55.00"."""

        if len(row.cells) != 2:
            return False
        label, amount = row.cells
        return (re.search(r"[A-Za-z]", label.text) is not None
                and re.fullmatch(r"[-(]?[$€£]\s?[\d,]+(?:\.\d+)?\)?", amount.text.strip()) is not None)

    def _row_span(self, assigned: dict[int, Cell], columns: dict[str, int],
                  document_year: int | None) -> tuple[str, str] | None:
        """The days the row covers, when every date cell it fills in the table's date columns holds only a date, a
        month or a range."""

        at = [(key, columns[key]) for key in ("start", "range", "date", "label_period", "end") if key in columns]
        if not at and columns["quantity"] != 0:  # "Month | Usage | Cost": no date column is named, the months lead the rows
            first = assigned.get(0)
            return (month[0], month[1]) if first is not None and (month := _whole_month(first.text)) else None
        found: list[str] = []
        for key, index in at:
            cell = assigned.get(index)
            if cell is None or not cell.text.strip():
                continue
            span = _only_a_date(cell.text)
            if span is None and key == "label_period":
                period = self._period_of_label(cell.text, document_year)
                span = period if isinstance(period, tuple) else None
            if span is None:
                return None
            found.extend(span)
        return (min(found), max(found)) if found else None

    @staticmethod
    def _row_identity(assigned: dict[int, Cell], columns: dict[str, int]) -> tuple[str, ...]:
        return tuple(_norm(assigned[columns[k]].text) if k in columns and columns[k] in assigned else ""
                     for k in ("site", "meter", "id", "product"))

    def _quarter_row(self, assigned: dict[int, Cell], columns: dict[str, int]) -> bool:
        """A quarter's subtotal among labelled months: it repeats their days and is no row of its own."""

        if "label_period" not in columns:  # only there are quarter rows dropped again after the read
            return False
        first = assigned.get(0)
        return first is not None and self._QUARTER_LABEL.match(" ".join(first.text.split())) is not None

    def _add_to_shape(self, shape: _TableShape, assigned: dict[int, Cell], columns: dict[str, int],
                      document_year: int | None) -> None:
        if self._quarter_row(assigned, columns):
            return
        skip = {columns["quantity"], columns.get("unit")}
        here = {i: kind for i, c in assigned.items()
                if i not in skip and c.text.strip() and (kind := _kind(c.text)) != "number"}
        shape.cells = here if shape.cells is None else {i: k for i, k in shape.cells.items() if here.get(i) == k}
        shape.words.update(_norm(c.text) for c in assigned.values())
        if "product" in columns and (cell := assigned.get(columns["product"])) is not None:
            shape.fuel_named = shape.fuel_named and self._fuel(cell.text) is not None
        span = self._row_span(assigned, columns, document_year)
        if span is not None:
            shape.spans.setdefault(self._row_identity(assigned, columns), []).append(span)
            shape.starts.append(span[0])

    def _same_shape(self, shape: _TableShape, assigned: dict[int, Cell], columns: dict[str, int],
                    document_year: int | None) -> tuple[str, str] | None:
        """The row's days when it is one more row of the table read so far: its date cells hold only dates, it fills
        what the others fill, it is no line about money, and it repeats no period and goes back no year. A quarter's
        subtotal among months passes too, with no days of its own."""

        for earlier in shape.unseen:
            self._add_to_shape(shape, earlier, columns, document_year)
        shape.unseen.clear()
        if shape.cells is not None and self._quarter_row(assigned, columns):
            return "", ""
        span = self._row_span(assigned, columns, document_year)
        if span is None:
            return None
        if any(i != columns["quantity"] and _MONEY_LINE_RE.search(c.text) and _norm(c.text) not in shape.words
               for i, c in assigned.items()):
            return None
        for i, kind in (shape.cells or {}).items():
            if i not in assigned or not assigned[i].text.strip() or _kind(assigned[i].text) != kind:
                return None
        if (shape.fuel_named and shape.cells is not None and "product" in columns
                and (cell := assigned.get(columns["product"])) is not None and cell.text.strip()
                and self._fuel(cell.text) is None):
            return None
        if any(span[0] <= end and start <= span[1]
               for start, end in shape.spans.get(self._row_identity(assigned, columns), ())):
            return None
        if shape.starts:
            year, last = span[0][:4], shape.starts[-1][:4]
            if (year > last) if shape.descending() else (year < last):
                return None
        return span

    def _is_row_without_quantity(self, rows: Sequence[Row], position: int, row: Row, assigned: dict[int, Cell],
                                 header_cells: Sequence[Cell], columns: dict[str, int], document_year: int | None,
                                 shape: _TableShape) -> bool:
        """Whether ``row``, with no quantity to read, is still a row of this table: its quantity cell is empty or an
        unreadable mark, it has the shape of the rows read so far, holds no money and no figure in another quantity
        column, and either a row of that shape with a quantity follows it, or it is the period after the last row."""

        span = self._same_shape(shape, assigned, columns, document_year)
        qty = assigned.get(columns["quantity"])
        if not span or not span[0] or (qty is not None and (re.search(r"[$€£]", qty.text) or len(qty.text.split()) > 3)):
            return False
        if any(index != columns["quantity"] and cell.text.strip() and parse_number(cell.text) is not None
               and index < len(header_cells) and self._quantity_header_score(_norm(header_cells[index].text)) > 0
               for index, cell in assigned.items() if "tou_sum" not in columns):
            return False  # side-by-side quantity columns: this row's figure is in another one
        unit = assigned.get(columns["unit"]) if "unit" in columns else None
        if unit is not None and unit.text.strip() and self._canonical_unit(unit.text) is None:
            return False
        until, found = shape.ahead
        if position > until:  # rows with no quantity one after another share one look ahead
            ahead = shape.copy()
            self._add_to_shape(ahead, assigned, columns, document_year)
            header = [_norm(c.text) for c in header_cells]
            until, found = len(rows), False
            for at in range(position, len(rows)):
                cells = self._assign_columns(rows[at], header_cells)
                if ([_norm(c.text) for c in rows[at].cells] == header
                        or self._total_label_at(rows[at], list(cells.values())) is not None):
                    continue
                if self._same_shape(ahead, cells, columns, document_year) is None:
                    until = at
                    break
                figure = cells.get(columns["quantity"])
                if "tou_sum" in columns or (figure is not None and parse_number(figure.text, quantity=True) is not None):
                    until, found = at, True
                    break
                self._add_to_shape(ahead, cells, columns, document_year)
            shape.ahead = (until, found)
        if found:
            return True
        same = shape.spans.get(self._row_identity(assigned, columns))
        if not same:
            return False
        step = (date.fromisoformat(span[0]) - date.fromisoformat(same[-1][0])).days
        return 0 < (-step if shape.descending() else step) <= _NEXT_PERIOD_DAYS

    def _table_records_core(self, rows: Sequence[Row], header_row: Row, columns: dict[str, int]) -> list[UsageRecord]:
        header_cells = header_row.cells
        header_text = header_cells[columns["quantity"]].text
        paren = re.search(r"\(([^()]{1,20})\)", header_text)
        # "Volume (L)": a unit in parentheses may be a single letter
        header_unit_text = paren.group(1) if paren and self._canonical_unit(paren.group(1)) else header_text
        header_unit = self._canonical_unit(header_unit_text) or self._find_unit(header_text)
        if header_unit is None and (received := _as_received_unit(header_text)) is not None:
            header_unit_text, header_unit = received, self._canonical_unit(received)
        if header_unit is None and header_text.strip(" :#").lower() == "net tons":
            header_unit_text, header_unit = "tons", "short_ton"
        columns = self._product_column(rows, header_row, columns)
        sheet_unit = (self._sheet_stated_unit(rows, header_row)
                      if header_unit is None and len(header_cells) == 2 and "unit" not in columns else None)
        if (header_unit is None and sheet_unit is None and "unit" not in columns
                and _norm(header_text).strip(" :#") in _BARE_WEIGHT_HEADERS):
            sheet_unit = self._weight_unit_above(rows, header_row)
        super_unit = (self._super_header_unit(rows, header_row, columns)
                      if header_unit is None and sheet_unit is None and "unit" not in columns else None)
        run_log = self.RUN_LOG_WITHOUT_FUEL and any(
            _RUN_HOURS_RE.search(_norm(c.text).replace("_", " ")) for c in header_cells)
        records: list[UsageRecord] = []
        blank: list[UsageRecord] = []  # rows with no quantity, until a read row follows them
        shape = _TableShape()  # what the rows read so far look like
        passed_blank = False
        leading_skips = 0
        after_total = False
        skip_undated = False  # under a total or summary line followed by dated lines: undated lines are not usage
        widened = False  # inside a block of a meter read as the next number: every row of it is flagged, to its Total
        meters = _MetersRead()  # of ``records``, so each row is not compared with all of them again
        looked: dict[int, tuple[int, int]] = {}  # see ``_dated_rows_follow``
        labels: dict[int, str] = {}  # a two-column table's period label, by record
        first_header = header_row.index
        fuel_header = (_norm(header_cells[columns["product"]].text).strip(" :#") if "product" in columns else "")
        document_year = self._document_year(rows) if "label_period" in columns else None
        last_top = header_row.top
        header_texts = [_norm(c.text) for c in header_cells]
        month_table = header_texts[0].strip(" :#") in ("month", "period", "billing month", "billing period")
        current_page = header_row.page
        position = header_row.index + 1
        while position < len(rows):
            row = rows[position]
            position += 1
            if row.page != current_page or (
                row.cells[0].box and header_cells[0].box
                and row.top - last_top > 4 * max(header_cells[0].height, 1e-6)
                # the line just above is this table's own header repeated (a section's header): not a page break
                and not [_norm(c.text) for c in rows[row.index - 1].cells] == header_texts
            ):
                # The table may continue under a repeated header (next page, or after a page footer).
                repeat = next(
                    (r for r in rows[row.index:row.index + 12]
                     if [_norm(c.text) for c in r.cells] == header_texts and r.index != header_row.index),
                    None,
                )
                if repeat is None or not records:
                    break
                header_row, header_cells = repeat, repeat.cells
                current_page, last_top, position = repeat.page, repeat.top, repeat.index + 1
                continue
            assigned = self._assign_columns(row, header_cells)
            first = _norm(row.cells[0].text)
            date_cells = [assigned[columns[k]] for k in ("date", "start", "end", "range", "label_period")
                          if k in columns and columns[k] in assigned]
            total_at = self._total_label_at(row, date_cells)
            dated = any(parse_date(c.text) for c in row.cells)
            words_first = None if dated else next(
                (w for w in _TOTAL_ROW_WORDS if first == w or first.startswith(w + " ")), None)
            first_is_total = total_at == 0 or (words_first is not None and words_first in ("total", "totals", "subtotal"))
            if first_is_total or total_at is not None:
                # A total or summary line is skipped, never a stop, when a dated line with a quantity follows it in
                # this table (a subtotal per card, a total per product). With none after it, it ends the table (the
                # statement total and the summary blocks below it). Undated lines under it are not transactions.
                if not self._dated_rows_follow(rows, position, header_cells, columns,
                                               looked):
                    if first_is_total:
                        widened = False
                        after_total = True
                else:
                    skip_undated = True
                continue
            if words_first is not None:
                break
            if after_total and records and [_norm(c.text) for c in row.cells] == header_texts:
                self._more_to_read = True
                if self._reads_on:
                    after_total = False  # another block under its own header
                    continue
            if skip_undated:
                if not dated:
                    continue
                skip_undated = False
            if after_total:
                # Past a Total row, reading goes on only when this row starts a new meter. A balance, payment, rate,
                # fee, history or summary line under a total is not usage.
                if not self._starts_new_meter(row, assigned, columns, meters):
                    break
                after_total = False
                # Flagged when no confirmed (unflagged) meter has this shape: G-10 after G-9, and G-11 after that G-10
                widened = self._id_shape(assigned[columns["id"]].text.strip()) not in meters.unflagged_shapes
            if (run_log and any(first == w or first.startswith(w + " ") for w in _CARRIED_ROW_PHRASES)
                    and not any(parse_date(c.text) for c in row.cells)):
                continue
            if not records and leading_skips < _LEADING_FLAT_LINES and self._flat_charge_line(row):
                leading_skips += 1  # "Demand Charge ... $3,950.00": a flat charge listed before the first usage line
                continue
            if assigned and _no_figure(assigned.get(columns["quantity"])):
                self._more_to_read = True
            quarter_label = " ".join(assigned[0].text.split()) if 0 in assigned else ""
            quarter_between = bool(self._QUARTER_LABEL.match(quarter_label) or QUARTER_TOTAL_RE.match(quarter_label))
            # A month with nothing entered never ends the table for the second reading: what it finds after it waits for
            # a person, so a total accepted before keeps its figure.
            blank_month = len(header_cells) > 1 and _is_blank_month_row(row)
            if blank_month:
                self._more_to_read = True
                blank_month = self._reads_on or not records  # nothing read yet: there is no figure to keep
            month_first = month_table and bool(_MONTH_ALONE_RE.fullmatch(row.cells[0].text))
            # a month's name in the date column is the month, not a day: the row's other dates say when it was
            dated_by = ({k: v for k, v in columns.items() if not (k == "date" and v == 0)}
                        if month_first and "start" in columns else columns)
            if (passed_blank and not blank_month and not (quarter_between and self._reads_on)
                    and ((self._same_shape(shape, assigned, dated_by, document_year) is None
                          and not (month_first and "start" not in columns and _is_filled_like(shape, assigned)))
                         or (month_table and not (quarter_between or month_first or parse_date(row.cells[0].text))))):
                break  # past a row with no quantity, only a row like the ones before it is read
            if blank_month:
                passed_blank = True  # what follows must have the table's shape: no fee, budget, other year or other table
            qty_cell = assigned.get(columns["quantity"])
            number = parse_number(qty_cell.text, quantity=True) if qty_cell is not None else None
            qty_cells = [qty_cell] if qty_cell is not None else []
            if "tou_sum" in columns:
                # only time-of-use columns: the sum of this row's parts. A blank or dash part is 0 when another part is a
                # number (blank, dash, N/A, *, text); the table ends only when no part is a number. Parts in another unit of the same dimension are
                # converted (exact) to the first part's unit.
                tou = self._tou_columns(header_texts)
                first_unit = self._canonical_unit(header_texts[tou[0]]) or self._find_unit(header_texts[tou[0]])
                amounts: list[float] = []
                parts = [assigned.get(i) for i in tou]
                bad = False
                for index, cell in zip(tou, parts):
                    if cell is None or cell.text.strip() in _BLANK_PART:
                        continue
                    n = parse_number(cell.text, quantity=True)
                    unit = self._canonical_unit(header_texts[index]) or self._find_unit(header_texts[index])
                    if n is None:
                        continue  # "N/A", "*", text: no figure printed, counts as 0 while another part is a number
                    if unit is None or first_unit is None:
                        bad = True
                        break
                    amounts.append(fuel_units.convert_exact(n[0], unit, first_unit))
                if bad:
                    break
                if amounts:
                    total = math.fsum(amounts)
                    number = (total, repr(total))
                    qty_cells = [c for c in parts if c is not None and c.text.strip() not in _BLANK_PART]
                    qty_cell = qty_cells[0]
                else:
                    number = None
            broken = ("tou_sum" not in columns and qty_cell is not None
                      and (_POINTER_RE.match(qty_cell.text) is not None
                           or (_BROKEN_FIGURE_RE.fullmatch(qty_cell.text) is not None
                               and _SPACE_GROUPED_RE.fullmatch(qty_cell.text) is None)))
            no_quantity = False
            passed_further = False
            if "tou_sum" not in columns and number is not None and qty_cell is not None:
                if (not dated and _NOTE_LABEL_RE.fullmatch(first.strip(" .:-#"))
                        and re.search(r"[A-Za-z]{2,}", qty_cell.text) and self._find_unit(qty_cell.text) is None):
                    continue  # "Note | Gate code 1234" under the table is a remark, not a line of it
                if _REFERENCE_NUMBER_RE.match(qty_cell.text) and self._find_unit(qty_cell.text) is None:
                    number = None  # "see ticket 88": a reference, never this line's figure
            if "count_only" in columns and number is not None:
                number, qty_cells, no_quantity = (0.0, ""), [], True
            elif not self.SKIP_QUANTITYLESS_DATED_ROWS and (qty_cell is None or number is None or broken):
                no_quantity = self._is_row_without_quantity(rows, position, row, assigned, header_cells, columns,
                                                            document_year, shape)
                if not no_quantity and self._reads_on and "tou_sum" not in columns:
                    no_quantity = passed_further = self._passed_by_a_further_reading(
                        rows, position, row, assigned, header_cells, columns["quantity"])
            if no_quantity:
                number, qty_cells = (0.0, ""), []  # no figure: the empty text reads as no number, never as 0
            elif qty_cell is None or number is None:
                if (self.SKIP_QUANTITYLESS_DATED_ROWS and records and dated
                        and self._dated_rows_follow(rows, position, header_cells, columns,
                                               looked)):
                    continue  # a dated purchase with no quantity (oil, parts) inside a transaction list
                if blank_month:
                    # No record and no figure: the checks on the periods read report the month as missing.
                    last_top = row.top
                    continue
                break  # a usage table's data starts right under its header
            last_top = row.top
            unit_cell = assigned.get(columns["unit"]) if "unit" in columns else None
            unit_raw = None
            unit_located = None
            from_note = False
            if unit_cell is not None:
                if self._canonical_unit(unit_cell.text) is None and not fuel_units.is_imperial_gallon(unit_cell.text):
                    continue  # e.g. "EA" for a tank rental line: not a fuel quantity
                unit_raw = unit_cell.text
                unit_located = Located(unit_cell.text, [unit_cell], row, CONF_TABLE)
            elif qty_cell is not None and self._find_unit(qty_cell.text):
                unit_raw = qty_cell.text
            elif header_unit is not None:
                unit_raw = header_unit_text
                unit_located = Located(header_cells[columns["quantity"]].text, [header_cells[columns["quantity"]]],
                                       header_row, CONF_TABLE)
            elif sheet_unit is not None:
                unit_raw = sheet_unit[0]
                unit_located = Located(sheet_unit[0], [sheet_unit[1]], sheet_unit[2], CONF_TABLE)
                from_note = True
            product_cell = assigned.get(columns["product"]) if "product" in columns else None
            fuel = None
            unnamed_gas = False
            if product_cell is not None:
                if self._fuel(product_cell.text) is None:
                    if (self.CANONICAL_TYPE_ID != CANONICAL_TYPE_ID  # fleet statements and thermal bills drop non-fuel lines
                            or _norm(header_cells[columns["product"]].text).strip(" :#") not in _FUEL_PRODUCT_HEADERS):
                        if not (self._somewhere(rows, _names_renewable_gas)
                                and (_THE_GAS_ITSELF_RE.search(_norm(product_cell.text))
                                     or self._is_the_only_commodity_line(rows, header_row, columns, product_cell.text))):
                            continue  # non-fuel line item
                        # "Gas commodity" beside a renewable gas line is that much gas too: kept, with no fuel of its own
                        unnamed_gas = True
                    # A fuel column whose cell names no fuel this reader knows: the row is kept with no fuel
                    # (flagged below), never read as the document's first fuel.
                if not unnamed_gas:
                    fuel = Located(product_cell.text, [product_cell], row, CONF_TABLE)
            hint_cell = assigned.get(columns["id"]) if "id" in columns else None
            record = UsageRecord(
                table_header=first_header,
                fuel_empty="product" in columns and (product_cell is None or not product_cell.text.strip()),
                quantity=Located(number[1], qty_cells, row, CONF_TABLE, context=self._row_context(header_row, row)),
                quantity_cell=True,
                no_quantity=no_quantity,
                unit_raw=unit_raw,
                unit_located=unit_located,
                unit_note="applied" if from_note else None,
                super_unit=super_unit if unit_raw is None else None,
                hint=hint_cell.text if hint_cell is not None else None,
                hint_kind=(None if hint_cell is None else "meter"
                           if _norm(header_cells[columns["id"]].text).strip(" :#") in _METER_ID_HEADERS
                           and parse_date(hint_cell.text) is None else "other"),
                fuel=fuel,
                # A row with fewer cells than the header, placed by order only, may have shifted: its quantity
                # column is then not certain, so the whole header row judges it (as before).
                quantity_header=None if self._shifted_row(row, header_cells) else header_text,
                summed_tou="tou_sum" in columns,
                estimated=bool(re.search(r"\b(?:est|estimat\w*)\b", _norm(header_text))),
                # two-column tables refuse these headers outright (_two_column_header_is_usage); wider ones read and flag
                planned=len(header_cells) > 2 and bool(re.search(r"\b(?:budget\w*|ordered|planned|forecast\w*)\b", _norm(header_text))),
                # the whole block of a flagged meter, not its first row only
                id_length_differs=widened or (hint_cell is not None and bool(meters.flagged_keys)
                                              and self._meter_key(hint_cell.text) in meters.flagged_keys),
            )
            for key in self.EXTRA_COLUMNS:
                cell = assigned.get(columns[key]) if key in columns else None
                if cell is not None and cell.text.strip():
                    record.extra[key] = Located(cell.text, [cell], row, CONF_TABLE,
                                                context=self._row_context(header_row, row))
            meter_cell = assigned.get(columns["meter"]) if "meter" in columns else None
            if meter_cell is not None and (meter := meter_value(meter_cell.text)) is not None:
                record.extra["meter"] = Located(meter, [meter_cell], row, CONF_TABLE,
                                                context=self._row_context(header_row, row))
            self._row_dates(record, row, assigned, columns, header_row, document_year)
            if not quarter_between:
                shape.unseen.append(assigned)  # a quarter's row is no pattern for the months
            if no_quantity and "count_only" not in columns:
                passed_blank = passed_blank or not passed_further
                blank.append(record)
                continue
            record.blank_before, blank = tuple(blank), []
            records.append(record)
            meters.add(record)
            if "label_period" in columns and (label := assigned.get(columns["label_period"])) is not None:
                labels[id(record)] = " ".join(label.text.split())
        # the product column is a fuel column when its header says so, or another line's cell in it names a fuel
        if fuel_header not in _FUEL_PRODUCT_HEADERS and not any(
                r.fuel is not None and self._fuel(r.fuel.raw) is not None for r in records):
            for record in (*records, *blank):
                for line in (record, *record.blank_before):
                    line.fuel_empty = False
        if (len(records) >= 2 and not _IDENTIFYING_COLUMNS & columns.keys()
                and any(_CHARGE_HEADER.search(_norm(h)) for h in header_texts)):
            # A charges table (description, quantity, unit, rate, amount) with no date, period or id column prices one
            # usage on several lines (delivery, supply, tax): the same quantity again is the same usage, not another.
            # The exception is a block of the usage priced on its own line ("First 50 therms 50", "Over 50 therms 50"):
            # a repeat is kept only when its own line names a block (tier, season, peak period) that differs from the
            # block of the line it repeats. Two lines of the same block, or a block word elsewhere in the table, do not
            # keep it ("Delivery - summer 3,811" and "Supply - summer 3,811" are one usage).
            seen_quantities: dict[tuple[float, str], list[frozenset[str]]] = {}
            kept = []
            for record in records:
                parsed_quantity = record_number(record)
                repeat_key = (parsed_quantity[0] if parsed_quantity else math.nan, _norm(record.unit_raw or ""))
                blocks = _block_names(record)
                if parsed_quantity is not None and repeat_key in seen_quantities:
                    if not blocks or any(blocks == earlier or not earlier for earlier in seen_quantities[repeat_key]):
                        continue
                if parsed_quantity is not None:
                    seen_quantities.setdefault(repeat_key, []).append(blocks)
                kept.append(record)
            records = kept
        records = self._without_adding_rows(records)
        if labels and any(self._MONTH_LABEL.match(t) or self._MONTH_SHORT_YEAR.match(t) for t in labels.values()):
            # months and quarters together: the quarters are subtotals of the months (as in the period-row read)
            records = self._left_out(records, [
                r for r in records
                if (self._QUARTER_LABEL.match(labels.get(id(r), "")) or QUARTER_TOTAL_RE.match(labels.get(id(r), "")))
                and not self._MONTH_LABEL.match(labels[id(r)])])
        if blank and records:
            records[-1].blank_after = tuple(blank)
        return records

    def _without_adding_rows(self, records: list[UsageRecord]) -> list[UsageRecord]:
        """``records`` without the rows that are a table's own total. A dropped row is not seen again, so only two are
        left out: one that adds up two or more rows above it and is nothing but a total label and figures (its label
        first, and not a word its column repeats), and a last row with no date, meter or word at all. Any row naming its
        own meter, site or anything else stays; one that still looks like a total is flagged. The sum is of the rows
        since the last total (a meter's subtotal) or of every row (a grand total)."""

        kept: list[UsageRecord] = []
        since = 0
        every, run = _RunningSum(), _RunningSum()  # of ``kept`` and of ``kept[since:]``
        for record in records:
            number, row = record_number(record), record.quantity.row
            above: list[UsageRecord] | None = None
            for total_of, start in ((run, since), (every, 0)):
                if (number is not None and total_of.count and not total_of.without and (summed := total_of.value()) > 0
                        and abs(number[0] - summed) <= SUMMARY_TOLERANCE * summed):
                    above = kept[start:]
                    if len(above) > 1:
                        break
            if above is not None and row is not None:
                quantity = {id(c) for c in record.quantity.cells}  # "2030" there is a figure, not a year
                others = [c for c in row.cells if id(c) not in quantity and c.text.strip()]
                words = [c for c in others if not self._repeats_above(c, kept)]
                label = bool(others) and others[0] in words and is_sum_label(others[0].text.strip())
                # "Combined" or "Annual" under a column of names may be a site: only "total" or "sum" is sure there.
                label = label and (bool(_SUM_SURE_RE.search(others[0].text)) or not self._names_above(others[0], kept))
                dates = [c for c in others if self._says_a_date(c.text.strip())]
                dated = bool(record.start or record.end or dates)
                named = [c for c in others[1 if label else 0:]
                         if c not in dates and not _FIGURE_RE.fullmatch(c.text.strip())
                         and not self._canonical_unit(c.text.strip())]
                several = len(above) > 1
                nameless = several and not dated and not record.hint and all(r.start is not None or r.hint for r in above)
                # the figure is the sum as the screen that highlights a printed total judges it
                amounts = [Decimal(str(p[0])).normalize() for r in (record, *above) if (p := record_number(r))]
                exact = abs(amounts[0] - sum(amounts[1:], Decimal(0))) <= rounding(amounts)
                total = several and label and not named and exact and (not dated or self._period_covers(record, above))
                total = total or (nameless and record is records[-1] and len(records) >= 3
                                  and all(parse_number(c.text) is not None for c in row.cells if c.text.strip()))
                if total:
                    since = len(kept)
                    run = _RunningSum()
                    if kept:  # blank rows beside it stay in the table
                        kept[-1].blank_after = (*kept[-1].blank_after, *record.blank_before, *record.blank_after)
                    continue
                # a word like "Combined" inside a name ("Combined Heat Plant") is no sign of a total
                record.may_be_summary = nameless or any(
                    is_sum_label(c.text) or _SUM_SURE_RE.search(c.text) for c in words)
            kept.append(record)
            figure = None if number is None else number[0]
            every.add(figure)
            run.add(figure)
        return kept

    def _repeats_above(self, cell: Cell, above: Sequence[UsageRecord]) -> bool:
        """Whether a row above says the same in this column: a category or a rate class then, not this row's label."""

        said = _norm(cell.text).strip()
        return any(_norm(c.text).strip() == said and self._one_above_other(c, cell)
                   for r in above if not r.may_be_summary and r.quantity.row is not None for c in r.quantity.row.cells)

    def _names_above(self, cell: Cell, above: Sequence[UsageRecord]) -> bool:
        """Whether the rows above hold words other than dates in this column."""

        return any(self._one_above_other(c, cell) and re.search(r"[^\W\d_]", c.text) and not self._says_a_date(c.text.strip())
                   for r in above if r.quantity.row is not None for c in r.quantity.row.cells)

    def _one_above_other(self, a: Cell, b: Cell) -> bool:
        """A cell of a page has no column number: it shares a column when it sits above or below the other."""

        if a.box and b.box:
            return bool(a.left < b.right and b.left < a.right)
        return self._column_of(a) == self._column_of(b)

    def _says_a_date(self, text: str) -> bool:
        return bool(parse_date(text) is not None or _whole_month(text) or self._MONTH_LABEL.match(text)
                    or self._MONTH_SHORT_YEAR.match(text) or self._QUARTER_LABEL.match(text))

    @staticmethod
    def _period_covers(record: UsageRecord, above: Sequence[UsageRecord]) -> bool:
        """Whether the row's own period holds the periods of every dated row above it ("12-month total" with dates)."""

        def day(located: Located | None) -> str | None:
            parsed = parse_date(located.raw) if located is not None else None
            return parsed[0] if parsed else None

        start, end = day(record.start), day(record.end)
        starts = [d for r in above if (d := day(r.start))]
        ends = [d for r in above if (d := day(r.end))]
        return bool(start and end and start != end and starts and ends and start <= min(starts) and end >= max(ends))

    _STATED_UNIT = re.compile(
        r"^(?:all\s+)?(?:units?(?:\s+of\s+measure)?|uom)\s*[:=\-]\s*(?P<a>[^:=]{1,25})$"
        r"|^(?:all\s+)?(?:quantit(?:y|ies)|volumes?|amounts?|usage|figures|values)\s+in\s+(?P<b>[a-z][a-z .\-]{0,24})$")
    _NOTE_QUALIFIER = re.compile(r"[,;()/]|\b(?:except|unless|but|and|or|only|per|for|excluding|other|noted|in)\b")

    def _sheet_stated_unit(self, rows: Sequence[Row], header_row: Row) -> tuple[str, Cell, Row] | None:
        """The unit a sheet states in the one or two rows directly above a two-column table whose quantity header
        names none ("All quantities in gallons", "Units: gal", or a "Unit | gal" row). The note must be on the
        table's own sheet, with no blank row and no other table row between it and the header, and say nothing
        else: a qualifier ("except", "unless", a comma clause, a second "in <unit>", parentheses) means no unit is
        taken. Anything further away is not taken."""

        if header_row.sheet_row is None:
            return None  # a PDF or text line has no row number; a CSV row has one and no sheet name
        above = {r.sheet_row: r for r in rows if r.sheet == header_row.sheet and r.sheet_row is not None
                 and header_row.sheet_row - 2 <= r.sheet_row < header_row.sheet_row}
        found: dict[str, tuple[str, Cell, Row]] = {}
        for offset in (1, 2):
            row = above.get(header_row.sheet_row - offset)
            if row is None:
                break  # a blank row: nothing further up belongs to this table
            if row.hidden:
                continue  # a hidden row is not a note the client saw: never a unit, never a boundary
            cells = row.cells
            text = unit = cell = None
            if len(cells) == 1:
                match = self._STATED_UNIT.match(" ".join(_norm(cells[0].text).split()).strip(" ."))
                if match:
                    text, cell = (match.group("a") or match.group("b")).strip(" ."), cells[0]
            elif len(cells) == 2 and _norm(cells[0].text).strip(" :") in ("unit", "units", "unit of measure", "uom"):
                text, cell = cells[1].text.strip(), cells[1]
            elif len(cells) > 1:
                return None  # another table's row sits between the note and this header
            if text is None and self._find_unit(row.text):
                return None  # a line naming another unit between a further note and the header: not clear
            if text is None and self._fuel(row.text) is not None:
                return None  # a title naming a fuel between the note and the header: a new section starts there
            if text is not None and not self._starts_within(row, header_row):
                return None  # a note beside the table, outside its columns, is not this table's
            if text is not None and not self._NOTE_QUALIFIER.search(_norm(text)):
                unit = self._canonical_unit(text)
                if unit is not None and fuel_units.dimension_of(unit) is not None:
                    found[unit] = (text, cell, row)  # type: ignore[assignment]
        return next(iter(found.values())) if len(found) == 1 else None  # two different units: none

    _METER_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9#_/.\-]*$")

    @staticmethod
    def _id_shape(text: str) -> tuple[tuple[str, ...], tuple[int, ...]]:
        """The letter runs (upper-cased) and digit-run lengths of an id: G-1 and G-2 share one, 55012 and 55013 too."""

        return (tuple(r.upper() for r in re.findall(r"[A-Za-z]+", text)),
                tuple(len(r) for r in re.findall(r"\d+", text)))

    def _next_number_id(self, text: str, previous: str | None) -> bool:
        """The one wider shape read after a Total: the same letters and a single digit run that is exactly the previous
        meter's number plus one, written without a leading zero (G-9 -> G-10, MTR-99 -> MTR-100). A different prefix,
        a jump (G-12, G-2025), a zero-padded run, a numeric-only id or an id with a suffix is never read: such rows
        are fees, taxes, riders, accounts and invoices as often as meters."""

        if previous is None:
            return False
        new, old = re.fullmatch(r"([A-Za-z]+)[\s\-_#]?(\d+)", text.strip()), re.fullmatch(r"([A-Za-z]+)[\s\-_#]?(\d+)", previous.strip())
        if new is None or old is None or new.group(1).upper() != old.group(1).upper():
            return False
        if new.group(2).startswith("0") or int(new.group(2)) != int(old.group(2)) + 1:
            return False
        return True

    @staticmethod
    def _meter_key(text: str) -> str:
        """An id for the duplicate check: letters upper-cased, digit runs by integer value (G-09, G-0009 and G-9 agree)."""

        return re.sub(r"\d+", lambda m: str(int(m.group())), re.sub(r"[\s\-_]", "", text).upper())

    def _starts_new_meter(self, row: Row, assigned: dict[int, Cell], columns: dict[str, int],
                          meters: _MetersRead) -> bool:
        """Whether ``row``, right after a Total row, begins another meter of the table: its id cell looks like an id
        (one token with a digit and a letter or hyphen, or a long number; not a date, not a plain amount), is not one
        already read, and, when the table has date columns, the row's dates read."""

        cell = assigned.get(columns["id"]) if "id" in columns else None
        if cell is None:
            return False
        text = cell.text.strip()
        if (not self._METER_TOKEN.match(text) or not re.search(r"\d", text) or parse_date(text) is not None
                or _whole_month(text) or re.fullmatch(r"\d+\.\d+", text)
                or not (re.search(r"[A-Za-z\-]", text) or len(text) >= 5)):
            return False
        if not (self._id_shape(text) in meters.shapes or self._next_number_id(text, meters.last_hint)):
            return False  # an account, invoice or rate code: not the shape of the meters already read (G-1 -> G-2)
        qty = assigned.get(columns["quantity"]) if "quantity" in columns else None
        if qty is not None:
            if "$" in qty.text or _decimal_places(qty.text) > meters.most_places:
                return False  # an amount, or a figure finer than any usage read before
        if self._meter_key(text) in meters.keys:
            return False
        dated = [columns[k] for k in ("range", "start", "end", "date") if k in columns]
        if dated and not any((c := assigned.get(i)) is not None and (parse_date(c.text) or _whole_month(c.text))
                             for i in dated):
            return False
        return True

    def _product_column(self, rows: Sequence[Row], header_row: Row, columns: dict[str, int]) -> dict[str, int]:
        """A "Description" column is the product column unless a column headed by the fuel itself ("Fuel Type")
        holds cells that really name a fuel; then that column is. A fuel column of "Y" or a code stays unused."""

        alt = columns.get("product_alt")
        if alt is None or "product" not in columns:
            return columns
        for row in rows[header_row.index + 1:header_row.index + 41]:
            if row.page != header_row.page:
                break
            first = _norm(row.cells[0].text)
            if any(first == w or first.startswith(w + " ") for w in _TOTAL_ROW_WORDS):
                break
            cell = self._assign_columns(row, header_row.cells).get(alt)
            if cell is not None and self._fuel(cell.text) is not None:
                return {**columns, "product": alt}
        return columns

    @staticmethod
    def _shifted_row(row: Row, header_cells: Sequence[Cell]) -> bool:
        """True when ``row`` was placed under the header by order alone and has fewer cells than the header:
        a blank cell may have moved the others one column to the left."""

        if len(row.cells) >= len(header_cells):
            return False
        if all(c.box for c in row.cells) and all(h.box for h in header_cells):
            return False  # placed by geometry
        if all(c.column for c in row.cells) and all(h.column for h in header_cells):
            return False  # placed by spreadsheet column
        return True

    def _row_dates(self, record: UsageRecord, row: Row, assigned: dict[int, Cell], columns: dict[str, int],
                   header_row: Row, document_year: int | None = None) -> None:
        context = self._row_context(header_row, row)
        if "label_period" in columns and (cell := assigned.get(columns["label_period"])) is not None:
            # A Month, Quarter, Period or Year column: its own year, else the year the document says it covers
            period = self._period_of_label(cell.text, document_year)
            if not isinstance(period, tuple):
                dates = _whole_month(cell.text)
                period = (dates[0], dates[1]) if dates else None
            if period is not None:
                record.start = Located(period[0], [cell], row, CONF_TABLE, context=context)
                record.end = Located(period[1], [cell], row, CONF_TABLE, context=context)
                return
            if parse_date(cell.text):  # real dates ("01/05/2024 - 02/04/2024", "2024-01-31"): read as any date cell
                record.start = record.end = Located(cell.text, [cell], row, CONF_TABLE, context=context)
            return
        if "range" in columns and (cell := assigned.get(columns["range"])) is not None and len(parse_dates(cell.text)) >= 2:
            record.start = record.end = Located(cell.text, [cell], row, CONF_TABLE, context=context)
            return
        if "start" in columns and (cell := assigned.get(columns["start"])) is not None and parse_date(cell.text):
            record.start = Located(cell.text, [cell], row, CONF_TABLE, context=context)
        if "end" in columns and (cell := assigned.get(columns["end"])) is not None and parse_date(cell.text):
            record.end = Located(cell.text, [cell], row, CONF_TABLE, context=context)
        if record.start is None and record.end is None and "date" in columns:
            cell = assigned.get(columns["date"])
            if cell is not None and (parse_date(cell.text) or _whole_month(cell.text)):
                record.start = record.end = Located(cell.text, [cell], row, CONF_TABLE, context=context)

    @staticmethod
    def _assign_columns(row: Row, header_cells: Sequence[Cell]) -> dict[int, Cell]:
        """Map each data cell to the header column it sits under."""

        assigned: dict[int, Cell] = {}
        if all(c.column for c in row.cells) and all(h.column for h in header_cells):
            by_column = {h.column: index for index, h in enumerate(header_cells)}
            return {by_column[c.column]: c for c in row.cells if c.column in by_column}
        if not all(c.box for c in row.cells) or not all(h.box for h in header_cells):
            if all(c.part for c in row.cells) and all(h.part for h in header_cells):
                # A CSV row or a delimited line keeps each cell's place, so a blank cell leaves its column
                # empty instead of shifting the cells after it left.
                by_part = {h.part: index for index, h in enumerate(header_cells)}
                return {by_part[c.part]: c for c in row.cells if c.part in by_part}
            for index, cell in enumerate(row.cells[: len(header_cells)]):
                assigned[index] = cell
            return assigned
        for cell in row.cells:
            best_index, best_score = None, None
            for index, head in enumerate(header_cells):
                overlap = min(cell.right, head.right) - max(cell.left, head.left)
                distance = abs((cell.left + cell.right) / 2 - (head.left + head.right) / 2)
                score = (overlap > 0, overlap if overlap > 0 else -distance)
                if best_score is None or score > best_score:
                    best_index, best_score = index, score
            if best_index is not None and best_index not in assigned:
                assigned[best_index] = cell
        return assigned

    @staticmethod
    def _row_context(header_row: Row, row: Row) -> str:
        return f"{header_row.text} | {row.text}"

    def _quantity_records(self, rows: Sequence[Row]) -> list[UsageRecord]:
        """Usage table rows, else a labeled quantity (subclasses add more layouts)."""

        if self.USES_LAYOUT and self._mixed_use_table(rows):
            self._hold_message = ("The table has fuel columns for a forklift or a fleet beside columns for a boiler or a generator. "
                                  "Which column is stationary combustion is not clear, so nothing was read. Check the document.")
            return []  # fuel columns for a forklift beside columns for a boiler: no reader takes a column of it
        if self.USES_LAYOUT and self.CANONICAL_TYPE_ID == CANONICAL_TYPE_ID and (
                self._mobile_column_beside_read_column(rows) or self._unit_less_mobile_column(rows)):
            self._hold_message = ("A column of the table is fuel for a forklift or a fleet (mobile combustion), and it is not clear "
                                  "which column holds stationary fuel, so nothing was read. Check the document.")
            return []
        self._weight_rows = frozenset()
        records = self._usage_table_records(rows) or self._labeled_quantity_records(rows)
        if not records and self._reads_period_rows(rows):
            records = self._period_rows_records(rows)
        if (not records and self.TWO_COLUMN_CSV and self.TWO_COLUMN_USAGE
                and any(r.sheet is None and r.sheet_row is not None and len(r.cells) == 2 for r in rows)):
            records = self._usage_table_records(rows, csv_two_columns=True)  # a CSV file: nothing else read it
        laid_out = self._layout_records(rows) if self.USES_LAYOUT else []
        if not records and not laid_out and self._plain_lines:
            if self.CANONICAL_TYPE_ID == CANONICAL_TYPE_ID:
                records = self._plain_line_records(rows)
            records = records or self._spaced_figure_printed_again(rows)
            for record in records:
                record.holds = (*record.holds, PLAIN_LINE_FLAG)
        if laid_out and (not records or (len(laid_out) > len(records) and any(r.layout_wide for r in laid_out))
                         or (len(laid_out) == len(records) and not any(r.start or r.end for r in records)
                             and all(r.start for r in laid_out))):  # the same lines, and only the layout read dates them
            records = laid_out
        for record in records:  # a row of a cylinder table whose weight may not be its total, however it was read
            if record.quantity.row is not None and record.quantity.row.index in self._weight_rows:
                record.weight_unsure = True
        self._unsure_weights(records, rows)
        return self._finish_records(records, rows)

    def _spaced_figure_printed_again(self, rows: Sequence[Row]) -> list[UsageRecord]:
        """A figure written with spaces for thousands ("27 905") that nothing else read: taken when a line prints it
        with its unit after a colon ("billed: 27 905 therms") and another line prints it again, and every such line
        agrees. Never a part of it."""

        seen = [(row, cell) for row in rows if not row.hidden for cell in row.cells]
        printed = [(row, cell, m) for row, cell in seen if (m := _LABELLED_SPACED_FIGURE_RE.search(cell.text))]
        if len({(m.group("figure"), m.group("unit").lower().rstrip("s")) for _, _, m in printed}) != 1:
            return []
        row, cell, match = printed[0]
        figure = match.group("figure")
        again = re.compile(rf"(?<![\d.,]){re.escape(figure)}(?![\d.,]| \d{{3}})")
        if sum(len(again.findall(c.text)) for _, c in seen) < 2:
            return []
        return [UsageRecord(quantity=Located(figure, [cell], row, CONF_DOCUMENT_SCAN, context=row.text),
                            unit_raw=match.group("unit"), unit_located=None, hint=None, quantity_cell=True)]

    def _finish_records(self, records: list[UsageRecord], rows: Sequence[Row]) -> list[UsageRecord]:
        records = self._without_dry_columns(self._without_gas_lines(records))
        if self.CANONICAL_TYPE_ID in (CANONICAL_TYPE_ID, "CT-S1-MOBFUEL"):  # the electricity reader has its own scales
            self._apply_thousands(records, rows)
        for record in records:
            if record.quantity.row is not None and _OTHER_COKE_RE.search(_norm(record.quantity.row.text)):
                # never read as petroleum coke: left with no fuel, which a person says
                record.fuel, record.fuel_empty, record.fuel_stated = None, True, Located("", [], None, 0.0)
        self._hold_material_coke(records, rows)
        return self._without_days_and_usage(
            self._without_context_conflicts(self._without_purchased_thermal(self._without_quarter_subtotals(records)), rows), rows)

    def _apply_thousands(self, records: list[UsageRecord], rows: Sequence[Row]) -> None:
        """A figure stated in thousands of its unit. Said plainly by the heading of the column it was read from, its unit
        cell or the words after it, it is multiplied by 1,000 (once). Said any other way, the printed figure is kept and
        waits for a person, as it does where only a note says it; a note that says outright that the usage is in thousands
        of that unit, in a file of one table, is applied too. Mcf's, MMBtu's and Dth's own thousand is never applied."""

        if not any(_SCALED_RE.search(r.text) or _IN_THOUSANDS_RE.search(r.text)
                   or any(p.search(r.text) for p in _THOUSANDS_OF_RES) for r in rows):
            return

        def unit_of(text: str | None) -> str | None:
            return (self._canonical_unit(text) or self._find_unit(text)) if text else None

        def is_labels(row: Row) -> bool:
            filled = [c.text.strip() for c in row.cells if c.text.strip()]
            return len(filled) > 1 and not any(_PURE_NUMBER_RE.fullmatch(_HEADER_MARK_RE.sub(" ", t)) for t in filled)

        labels = {i for i, r in enumerate(rows) if is_labels(r)}
        tables = sum(1 for i in labels if i + 1 < len(rows) and i + 1 not in labels and len(rows[i + 1].cells) > 1)
        at_row = {r.index: i for i, r in enumerate(rows)}
        notes = [r.text for r in rows if sum(bool(c.text.strip()) for c in r.cells) == 1]
        notes = [t for t in notes if _ABOUT_FIGURES_RE.search(t) or not _SCALE_FILLER_RE.sub("", t)
                 or any(p.search(t) for p in _THOUSANDS_OF_RES)]
        # the "000" of a "(000s therms)" heading is no quantity
        records[:] = [r for r in records if r.quantity.raw.strip("()'\u2019s ") != "000"]
        for record in records:
            row, quantity = record.quantity.row, record.quantity
            number = record_number(record)
            if row is None or number is None:
                continue
            cell = quantity.cells[0] if quantity.cells else None
            printed = cell.text if cell is not None else quantity.raw
            own = [record.unit_raw or "", record.quantity_header or "",
                   record.unit_located.raw if record.unit_located is not None else ""]
            unplaced: list[str] = []  # the headings of a table, where the figure's own column is not known
            label = quantity.label_cell
            if label is not None and self._period_of_label(label.text.strip(), 2000) is False:
                own.append(label.text)  # a labelled figure is no column's
            elif above := [i for i in labels if i < at_row.get(row.index, 0) and rows[i].sheet == row.sheet]:
                i = max(above)
                head = rows[i]
                column = None
                if not self._shifted_row(row, head.cells):
                    column = next((n for n, c in self._assign_columns(row, head.cells).items() if c is cell), None)
                while i in labels:
                    if column is None:
                        unplaced += [c.text for c in rows[i].cells]
                    elif (heading := self._assign_columns(rows[i], head.cells).get(column)) is not None:
                        own.append(heading.text)
                    i -= 1
            unit = next((u for u in map(unit_of, own) if u is not None), None)
            if unit is None:
                continue  # no unit to multiply
            after = row.text.split(printed, 1)[1].lstrip() if printed in row.text else ""
            if (m := next(filter(None, (p.match(after) for p in _THOUSANDS_OF_RES)), None)) is not None:
                own.append(m.group(0))
            said = scale_said([t for t in own if t], unit, unit_of)
            if said is None and not record.quantity_header and any(_SCALED_RE.search(t) for t in unplaced):
                said = "unclear"
            # the figure as printed, whatever an earlier read multiplied it by
            first = parse_number(printed, quantity=True)
            base = number[0]
            if first is not None and any(abs(number[0] - k * first[0]) < 1e-6 * max(1.0, abs(number[0]))
                                         for k in (1, 1_000, 1_000_000)):
                base = first[0]
            if said is None:
                noted = scale_said(notes, unit, unit_of)
                if noted is None:
                    continue
                record.holds = (*record.holds, bill_notes.UNIT_AMBIGUOUS_FLAG)
                if not (noted == "times" and tables <= 1 and any(
                        unit_of(m.group(1)) == unit for t in notes for m in _ALL_IN_THOUSANDS_RE.finditer(t))):
                    continue
                said = "times"
            elif said == "unclear":
                record.holds = (*record.holds, bill_notes.UNIT_AMBIGUOUS_FLAG)
            value = base * 1000 if said == "times" else base
            raw = f"{value:.10g}"
            if value != base:
                self._printed_figures = {**self._printed_figures, raw: base}
            if abs(value - number[0]) > 1e-9:
                record.quantity, record.quantity_cell = replace(quantity, raw=raw), True

    def _hold_material_coke(self, records: list[UsageRecord], rows: Sequence[Row]) -> None:
        """Calcined petroleum coke, or coke for anodes or electrodes, is a material: its record has no fuel and waits
        for a person. A record's own line says so, or a line that is no record's (a title, a product, a note)."""

        if not any(_MATERIAL_COKE_RE.search(_norm(r.text)) for r in rows):
            return
        taken = {r.quantity.row.index for r in records if r.quantity.row is not None}
        everywhere = any(_MATERIAL_COKE_RE.search(_norm(r.text)) for r in rows if r.index not in taken)
        petcoke = any(re.search(rf"\b{_PETCOKE}\b|\bcoke\b", _norm(r.text)) for r in rows)
        for record in records:
            own = record.quantity.row is not None and _MATERIAL_COKE_RE.search(_norm(record.quantity.row.text))
            named = detect_fuel(record.fuel.raw) if record.fuel is not None else None
            if (own or everywhere) and (named[0] == "petroleum_coke_solid" if named else petcoke):
                record.fuel, record.fuel_empty, record.fuel_stated = None, True, Located("", [], None, 0.0)
                record.holds = (*record.holds, MATERIAL_COKE_FLAG)

    def _without_dry_columns(self, records: list[UsageRecord]) -> list[UsageRecord]:
        """``records`` without those of a "Dry" column that stands beside an "As received" one: one delivery twice."""

        if not any(_AS_RECEIVED_RE.search(_norm(r.quantity_header or "")) for r in records):
            return records
        return [r for r in records if not re.search(r"\bdry\b", _norm(r.quantity_header or ""))]

    def _without_gas_lines(self, records: list[UsageRecord]) -> list[UsageRecord]:
        """``records`` without the lines of a table of emissions ("CH4 | 0.98" under "Mass (kg)"): a line that names a
        gas in a cell of its own, with a figure that is not a volume or an energy."""

        def emitted(record: UsageRecord) -> bool:
            row = record.quantity.row
            if row is None or _burns(self._canonical_unit(record.unit_raw or "") or self._find_unit(record.quantity_header or "")):
                return False
            if record.fuel is not None and self._fuel(record.fuel.raw) is not None and not _is_gas_name(record.fuel.raw):
                return False  # the line names the fuel it burned: "Propane | Methane | 120 lb"
            figure = {id(c) for c in record.quantity.cells}
            return any(id(c) not in figure and _is_gas_name(c.text) for c in row.cells)

        return [r for r in records if not emitted(r)]

    # --- one check for every format: what the title, the header and the row label of a table say -------------------------------
    _YEAR_ONLY_RE = re.compile(r"^(?:19|20)\d{2}$")
    _METADATA_LABEL_RE = re.compile(
        r"(?<![a-z0-9])(?:account|acct|phone|tel|telephone|fax|id|invoice|ticket|meter|po|ref|reference|no|number|zip|postal|"
        r"page|year|serial|contract|customer|site)(?![a-z0-9])|#")
    _NEGATORS = frozenset({"excluding", "excludes", "exclude", "excluded", "excl", "except", "excepting", "not", "no", "without",
                           "non", "ex", "than", "from", "neither", "nor", "exclusive"})
    _CONTEXT_USAGE_WORDS = frozenset({"fuel", "fuels", "usage", "use", "used", "consumption", "log", "logs", "gallons", "gallon", "gal",
                              "litres", "liters", "refuel", "refueling", "refuelling", "fill", "fills", "tank", "tanks",
                              "cylinder", "cylinders", "bottle", "bottles", "lpg", "cng", "petrol", "gasoline", "diesel", "propane",
                              "energy"})
    _DELIVERY_RE = re.compile(
        r"(?<![a-z0-9])(?:deliver\w*\s+(?:by|via|on|in|with)\s+(?:an?\s+|the\s+)?(?:\w+\s+)?(?:trucks?|tankers?|vans?)|"
        r"(?:trucks?|tankers?)\s+deliver\w*|(?:by|via)\s+(?:\w+\s+)?trucks?|(?:tank|bulk|transport)\s+trucks?)(?![a-z0-9])")
    _SITE_NAME_RE = re.compile(
        r"(?<![a-z0-9])(?:car|truck|bus|vehicle|fleet|van|tractor|trailer|forklift|auto(?:mobile)?)s?\s+"
        r"(?:wash(?:es)?|stops?|parks?|parking|garages?|depots?|yards?|shops?|dealerships?|terminals?|lots?|rentals?|"
        r"(?:maintenance|repair|service)(?:\s+(?:garages?|shops?|facility|building|bay))?)(?![a-z0-9])")

    def _cleaned_context(self, text: str, site: bool) -> str:
        """Text of a title, header or row label with what is no mobile use taken out: vehicles that deliver the fuel ("delivered
        by tank truck", "truck delivery"), and, for a title or label, a vehicle word inside the name of a site ("car wash",
        "truck stop", "fleet garage"). A negated mention is dropped by the callers ("excludes forklifts")."""

        low = _norm(text).replace("_", " ")
        low = self._DELIVERY_RE.sub(" ", low)
        if site:
            low = self._SITE_NAME_RE.sub(" ", low)
        return _PLACE_OF_USE_RE.sub(" ", low)

    def _negated(self, low: str, start: int) -> bool:
        before = re.findall(r"[a-z]+", low[:start])[-4:]
        return any(w in self._NEGATORS for w in before)

    def _mobile_in(self, text: str, header: bool = False) -> bool:
        """Whether ``text`` says a forklift, fleet or vehicle use. A header cell says it with any mobile word; a title or a row
        label only when the word stands next to a fuel or a usage word, or is the whole cell ("Forklift propane log", "Fleet
        diesel", "Forklifts"): a vehicle word inside a business name ("Fleet Feet Inc - propane") is no use."""

        low = self._cleaned_context(text, site=not header)
        for m in MOBILE_USE_RE.finditer(low):
            if self._negated(low, m.start()):
                continue
            if header:
                return True
            before = re.findall(r"[a-z0-9]+", low[:m.start()])
            after = re.findall(r"[a-z0-9]+", low[m.end():])
            near = [w for w in (before[-1:] + after[:1])]
            if not before and not after:
                return True  # the cell is nothing but the use ("Forklifts")
            if any(w in self._CONTEXT_USAGE_WORDS or detect_fuel(w) is not None for w in near):
                return True
        return False

    def _stationary_in(self, text: str) -> bool:
        low = self._cleaned_context(text, site=False)
        return any(not self._negated(low, m.start()) for m in STATIONARY_USE_RE.finditer(low))

    def _fuels_in(self, text: str) -> set[str]:
        """The fuels (by family) a title, header or label names, not those it excludes or names only by a heat unit."""

        low = _norm(text)
        found: set[str] = set()
        for pattern, fuel in _FUEL_PATTERNS:
            for m in pattern.finditer(low):
                if m.group(0) in UNIT_ONLY_GAS_CUES or self._negated(low, m.start()) \
                        or _PERCENT_NEAR.search(low[max(0, m.start() - 8): m.end() + 10]):
                    continue
                found.add(self._fuel_family(precise_fuel_oil(low) or fuel if fuel == "fuel_oil" else fuel))
        if "natural gas" not in low and "nat gas" not in low:
            found.discard("natural_gas")  # a bare "gas" ("Gas Supply Bill", "Gas (therms)") names no fuel of its own
        return found

    def _is_data_row(self, row: Row) -> bool:
        return any(c.text.strip() and not self._YEAR_ONLY_RE.match(c.text.strip()) and parse_number(c.text) is not None
                   and re.fullmatch(r"[\s$()+\-−\d.,%]+", c.text.strip()) is not None for c in row.cells)

    def _is_metadata_row(self, row: Row) -> bool:
        """A line of the sheet's head that carries a figure but is no table row: "Account | 445566", "Phone | 5551234", a lone number."""

        cells = [c.text.strip() for c in row.cells if c.text.strip()]
        numeric = [t for t in cells if re.fullmatch(r"[\s$()+\-−\d.,%]+", t)]
        if not cells or len(numeric) != 1 or len(cells) > 2:
            return False
        if len(cells) == 1:
            return True
        label = next(t for t in cells if t not in numeric)
        figure = numeric[0]
        return self._METADATA_LABEL_RE.search(_norm(label)) is not None or (
            re.fullmatch(r"\d{5,}", figure) is not None and parse_date(label) is None and not _whole_month(label))

    @staticmethod
    def _same_column(a: Cell, a_row: Row, b: Cell, b_row: Row, strict: bool = False) -> bool:
        """Whether ``b`` (a header cell) stands over ``a`` (a data cell). ``strict``: for a header line of one cell, which may be a
        title spanning many columns, the data cell must lie under the middle of the header cell's text, not just touch it."""

        if a.column is not None and b.column is not None:
            return a.column == b.column
        if a.box and b.box:
            if strict:
                middle = (b.left + b.right) / 2
                return a.left <= middle <= a.right or (b.right - b.left) <= (a.right - a.left) * 3 and min(
                    a.right, b.right) - max(a.left, b.left) > 0
            return min(a.right, b.right) - max(a.left, b.left) > 0
        if a.part is not None and b.part is not None and a.part == b.part:
            return True
        if len(a_row.cells) == len(b_row.cells):
            return a_row.cells.index(a) == b_row.cells.index(b)
        return False

    @staticmethod
    def _blank_row_between(upper: Row, lower: Row) -> bool:
        return upper.sheet_row is not None and lower.sheet_row is not None and lower.sheet_row - upper.sheet_row > 1

    def _table_head(self, rows: Sequence[Row], start: int, grid: bool) -> tuple[list[Row], list[Row]]:
        """(header rows, title rows) over the data run that begins at ``rows[start]``. The header rows are the text rows right
        over it; the title rows are every text row above them back to the previous table (a run of two or more figure rows) or
        the top of the sheet or page, with lines that carry only a figure or a label and a figure ("Account | 445566") skipped.
        A PDF page or a text bill has no title over a table: the three lines above its header count."""

        row = rows[start]
        head: list[Row] = []
        j = start - 1
        while j >= 0 and rows[j].sheet == row.sheet and rows[j].page == row.page and not self._is_data_row(rows[j]):
            if self._blank_row_between(rows[j], head[-1] if head else row) \
                    and any(len([c for c in h.cells if c.text.strip()]) == 1 for h in head):
                break  # a blank row, with a title already found under it: the lines above are another section
            head.append(rows[j])
            j -= 1
        head.reverse()
        titles: list[Row] = []
        below = head[0] if head else row
        has_title = any(len([c for c in h.cells if c.text.strip()]) == 1 for h in head)
        while j >= 0 and rows[j].sheet == row.sheet and rows[j].page == row.page:
            if self._blank_row_between(rows[j], below) and (has_title or titles):
                break  # a blank row ends the block of lines over the table once one of them is a title (another section above)
            below = rows[j]
            if self._is_data_row(rows[j]):
                if not self._is_metadata_row(rows[j]):
                    run = 1
                    while j - run >= 0 and rows[j - run].sheet == row.sheet and rows[j - run].page == row.page \
                            and self._is_data_row(rows[j - run]) and not self._is_metadata_row(rows[j - run]):
                        run += 1
                    if run >= 2:
                        break  # the previous table
            else:
                titles.append(rows[j])
            j -= 1
        titles.reverse()
        return head, (titles if grid else titles[-3:])

    def _without_context_conflicts(self, records: list[UsageRecord], rows: Sequence[Row]) -> list[UsageRecord]:
        """Stationary combustion only. A record is judged by what its table says about it, read the same way for a spreadsheet,
        a CSV, a Word table, a PDF page and text: the title lines over the table, the header over its quantity column, and
        the label cells of its own row. Each says a use (forklift or fleet against boiler or generator) and a fuel.

        * a row whose label says a forklift, a fleet or a vehicle is mobile combustion: it is left out (the stationary rows of
          the same table stay); a label that says both uses holds the document;
        * a forklift or fleet title or header holds the document unless the row label or the header says a stationary use;
        * two places that name different fuels (a title "LPG" over a "Diesel (gal)" column, a row "Fleet diesel" under a propane
          title) hold the document; the fuel of a row comes from its own label when that names one.
        A hold is a plain reason; a document that is not a table with a header (a ticket, a bill) is not judged here."""

        if self.CANONICAL_TYPE_ID != CANONICAL_TYPE_ID or not records:
            return records
        grid = self._is_grid(rows)
        position = {id(r): i for i, r in enumerate(rows)}
        run_start: dict[int, int] = {}
        previous: int | None = None
        for i, r in enumerate(rows):  # the first row of the run of figure rows each row belongs to (one pass)
            if self._is_data_row(r) and not self._is_metadata_row(r):
                same = previous is not None and rows[i - 1].sheet == r.sheet and rows[i - 1].page == r.page and run_start.get(i - 1) is not None
                run_start[i] = run_start[i - 1] if same else i
                previous = i
            else:
                previous = None
        heads: dict[int, tuple[list[Row], list[Row]]] = {}
        kept: list[UsageRecord] = []
        mobile_of: dict[int, list[UsageRecord]] = {}
        for record in records:
            row = record.quantity.row
            at = position.get(id(row)) if row is not None else None
            cell = record.quantity.cells[0] if record.quantity.cells else None
            start = run_start.get(at) if at is not None else None
            if row is None or start is None or cell is None:
                kept.append(record)
                continue
            if start not in heads:
                heads[start] = self._table_head(rows, start, grid)
            head, titles = heads[start]
            under: list[str] = []  # the header cells over the quantity column
            title_lines: list[str] = []  # lines of text over the table: titles, notes, a bill's head
            head_lines: list[str] = []  # the lines of one cell right over the header (not a "... Statement" title)
            has_header = False
            header_rows = 0
            for h in reversed(head):
                texts = [c for c in h.cells if c.text.strip()]
                if not texts:
                    continue
                if len(texts) == 1:
                    if header_rows > 0 and self._same_column(cell, row, texts[0], h, strict=True):
                        under.append(texts[0].text)  # the one cell of a two-line header ("" | "Forklift") over the column
                        header_rows += 1
                    else:
                        title_lines.append(texts[0].text)
                        if not _SERVICE_TITLE.match(_norm(texts[0].text)):
                            head_lines.append(texts[0].text)  # a name, a title or a fragment of the header right over the table
                elif len(texts) >= 2 and (header_rows == 0 or (grid and header_rows < 3)):  # (a header over a header: a group line)
                    has_header = True
                    header_rows += 1
                    under.extend(c.text for c in texts if self._same_column(cell, row, c, h))
                else:
                    title_lines.append(" ".join(c.text for c in texts))
            title_lines.extend(" ".join(c.text for c in t.cells if c.text.strip()) for t in titles)
            if not has_header or not under:
                kept.append(record)  # no header over this quantity: not a table this check can read
                continue
            fuel_cells = record.fuel.cells if record.fuel is not None else []
            labels = [c for c in row.cells if c not in record.quantity.cells and c not in fuel_cells and c.text.strip()
                      and re.search(r"[A-Za-z]{3}", c.text) and not _whole_month(c.text) and parse_date(c.text) is None]
            labels = [c for c in labels if not any(
                re.search(r"\b(?:notes?|comments?|remarks?)\b", _norm(h2.text)) and self._same_column(c, row, h2, h)
                for h in head for h2 in h.cells)]
            label_text = " ".join(c.text for c in labels)
            header_text = " ".join(under)
            row_mobile, row_stat = self._mobile_in(label_text), self._stationary_in(label_text)
            if row_mobile and row_stat:
                self._hold_message = ("A row of the table says both a forklift or a fleet (mobile combustion) and a boiler or a "
                                      "generator, so which use it is is not clear and nothing was read. Check the document.")
                return []
            if row_mobile:
                mobile_of.setdefault(start, []).append(record)
                continue  # a forklift or fleet row: mobile combustion, never stationary (see below)
            head_mobile = self._mobile_in(header_text, header=True)
            title_mobile = any(self._mobile_in(t) for t in title_lines)
            if (head_mobile or title_mobile) and not (row_stat or self._stationary_in(header_text)):
                self._hold_message = ("The title or header of the table says the fuel is for a forklift or a fleet (mobile "
                                      "combustion), so it is not filed as stationary and nothing was read. Check the document.")
                return []
            # (a statement title ("Natural Gas Statement") is no source: it never decides the fuel against a supplier's name)
            above = [t for t in title_lines if t not in head_lines and not _SERVICE_TITLE.match(_norm(t))]
            sources = [set().union(*(self._fuels_in(t) for t in above))] + [self._fuels_in(t) for t in head_lines] \
                + [self._fuels_in(header_text)]
            # (a fuel cell of its own on the row ("Fuel oil #2" under "Diesel (gal)") is the table's own business, as before)
            own = set() if record.fuel is not None else self._fuels_in(label_text)
            # "Petcoke use" over "Petcoke (tons) | Coal (tons)": a title that names one of the fuel columns names no
            # other fuel for the column beside it
            columns = [self._fuels_in(c.text) for h in head if sum(bool(c.text.strip()) for c in h.cells) > 1 for c in h.cells]
            fuel_columns = set().union(*columns)
            if len(fuel_columns) > 1:
                sources = [*(f for f in sources[:-1] if not f <= fuel_columns), sources[-1]]
            sources.append(own)
            named = [f for f in sources if f]
            if any(a.isdisjoint(b) for n, a in enumerate(named) for b in named[n + 1:]):
                self._hold_message = ("The title, the header and the row of the table name different fuels, so which fuel the "
                                      "quantities are is not clear and nothing was read. Check the document.")
                return []
            if record.fuel is None and len(own) == 1:
                fuel_cell = next((c for c in labels if self._fuels_in(c.text)), None)
                if fuel_cell is not None:
                    record.fuel = Located(fuel_cell.text, [fuel_cell], row, CONF_TABLE)  # the row's own fuel, not the document's
            kept.append(record)
        if mobile_of and not kept:
            # every row label names a forklift or a fleet and no row names a stationary use: mobile combustion, held (also when the
            # type was chosen as stationary: filing forklift fuel as stationary is the wrong category)
            self._hold_message = ("Every row of the table is named as forklift or fleet use (mobile combustion) and no row names a "
                                  "stationary use, so nothing was read as stationary. Check the document.")
        order = {id(r): i for i, r in enumerate(records)}
        return sorted(kept, key=lambda r: order[id(r)])

    _DAYS_AND_USAGE_RE = re.compile(r"^\(?-?(?:2[89]|3[01])[ \u00a0\u202f]\d{3}(?:[.,]\d+)?\)?$")
    _DAYS_WORD_RE = re.compile(r"\b(?:days?|period\s+length|billing\s+days|days\s+in\s+period)\b", re.IGNORECASE)

    def _without_days_and_usage(self, records: list[UsageRecord], rows: Sequence[Row]) -> list[UsageRecord]:
        """A bare space-grouped number whose first group is 28-31 ("30 450") may be the days of the period and the usage in one
        cell, not 30,450. It is held only when a days word stands on its line or table AND its row has no days cell of its own
        (then the days and the usage could be one cell). When the row has its own days figure ("Jan 2025 | 31 | 30 125") the
        grouping is not ambiguous. A document that loses a record this way is held whole, never read with a month missing."""

        def own_days_cell(record: UsageRecord) -> bool:
            row = record.quantity.row
            cells = [c.text.strip() for c in row.cells] if row is not None else []
            return any(re.fullmatch(r"(?:2[89]|3[01])(?:\.0)?", t) for t in cells)

        def days_word(record: UsageRecord) -> bool:
            if self._DAYS_WORD_RE.search(record.quantity.context or ""):
                return True
            row = record.quantity.row
            at = next((i for i, r in enumerate(rows) if r is row), None)
            for above in reversed(rows[max(0, (at or 0) - 6):at or 0]):  # the header row over a table
                texts = [c.text for c in above.cells if c.text.strip()]
                if len(texts) >= 2 and not any(re.search(r"\d", t) for t in texts):
                    return self._DAYS_WORD_RE.search(" ".join(texts)) is not None
            return False

        for record in records:
            raw = " ".join(record.quantity.raw.split())
            if record.quantity_cell and self._DAYS_AND_USAGE_RE.match(raw) \
                    and days_word(record) and not own_days_cell(record):
                self._hold_message = ("A figure such as '30 450' may be the days of the period and the usage in one cell, so it was "
                                      "not read as 30,450 and the document was held. Check the document.")
                return []
        return records

    def _without_quarter_subtotals(self, records: list[UsageRecord]) -> list[UsageRecord]:
        """A "Q1", "Q2 2025" or "Q1 total" line of a table that also lists the months of that quarter (two or more of them,
        read with their own dates) restates those months: it is a subtotal, never a record of its own. A table of quarters
        alone (no month of the quarter listed) keeps its quarters."""

        def label(record: UsageRecord) -> str:
            row = record.quantity.row
            return " ".join(next((c.text for c in row.cells if c.text.strip()), "").split()) if row is not None else ""

        def months(record: UsageRecord) -> set[int]:
            found: set[int] = set()
            for located in (record.start, record.end):
                hit = parse_date(located.raw) if located is not None else None
                if hit is not None:
                    found.add(int(hit[0][5:7]))
            return found

        restating = []
        for record in records:
            text = label(record)
            number = re.search(r"[1-4]", text)
            if text and number is not None and (self._QUARTER_LABEL.match(text) or QUARTER_TOTAL_RE.match(text)):
                half = re.match(r"\s*h", text, re.I) is not None
                first = (1 if number.group() == "1" else 7) if half else 3 * int(number.group()) - 2
                span = set(range(first, first + (6 if half else 3)))
                inside = sum(1 for other in records if other is not record and months(other) & span
                             and not (self._QUARTER_LABEL.match(label(other)) or QUARTER_TOTAL_RE.match(label(other))))
                if inside >= 2:
                    restating.append(record)
        return self._left_out(records, restating)

    def _left_out(self, records: list[UsageRecord], restating: list[UsageRecord]) -> list[UsageRecord]:
        """``records`` without the quarter rows that restate their months. The second reading (see ``extract``) leaves
        one out only when it equals what those months add up to; else it is read and flagged."""

        equal = self._flag_quarters(records)
        self._more_to_read = self._more_to_read or bool(restating)
        ids = {id(r) for r in restating if not self._reads_on or id(r) in equal}
        kept: list[UsageRecord] = []
        blank: list[UsageRecord] = []  # blank rows that hung on a subtotal stay with the next row read
        for record in records:
            if id(record) in ids:
                blank += [*record.blank_before, *record.blank_after] if self._reads_on else []
                continue
            if blank:
                record.blank_before, blank = (*blank, *record.blank_before), []
            kept.append(record)
        if blank and kept:
            kept[-1].blank_after = (*kept[-1].blank_after, *blank)
        return kept

    def _flag_quarters(self, records: list[UsageRecord]) -> set[int]:
        """Flags ``possible_double_count`` on every quarter row with months of its quarter listed for the same site,
        meter and other words. Returns those that equal what the months add up to."""

        every = with_blank_rows(records)  # a month with no figure is still listed
        quarters: dict[int, str] = {}  # position -> the quarter's label
        months: list[tuple[int | None, int] | None] = []
        words: list[dict[int, str]] = []  # column -> what a row says there that is no figure, date or period
        carried: list[dict[int, str]] = []  # the same, with a site given once carried down
        for at, record in enumerate(every):
            row = record.quantity.row
            cells = [(c.column if c.column is not None else i, " ".join(c.text.split()))
                     for i, c in enumerate(row.cells) if c not in record.quantity.cells] if row is not None else []
            text = next((t for _, t in cells if re.search(r"[1-4]", t)
                         and (self._QUARTER_LABEL.match(t) or QUARTER_TOTAL_RE.match(t))), "")
            days = [date.fromisoformat(hit[0]) for located in (record.start, record.end) if located is not None
                    and (hit := parse_date(located.raw)) is not None]
            month: tuple[int | None, int] | None = None
            if days and (max(days) - min(days)).days <= 34:
                middle = min(days) + (max(days) - min(days)) / 2
                month = middle.year, middle.month
            elif not days:
                month = next((m for _, t in cells if (m := self._month_of(t))), None)
            if text and not any(self._month_of(t) for _, t in cells) and not (days and month):
                quarters[at], month = text, None
            months.append(month)
            words.append({i: t.lower() for i, t in cells
                          if re.search(r"[^\W\d_]", t) and parse_date(t) is None and not self._month_of(t)
                          and not self._QUARTER_LABEL.match(t) and not QUARTER_TOTAL_RE.match(t)})
            carried.append({**(carried[-1] if carried else {}), **words[-1]})
        figures = [n[0] if (n := record_number(r)) is not None else None for r in every]
        equal: set[int] = set()
        for i, text in quarters.items():
            number = int(re.findall(r"[1-4]", text)[0])
            half = re.match(r"\s*h", text, re.I) is not None
            first = (1 if number == 1 else 7) if half else 3 * number - 2
            span = range(first, first + (6 if half else 3))
            found = re.search(r"(?:19|20)\d{2}", text)
            year = int(found.group()) if found else None
            listed = [j for j, m in enumerate(months)
                      if m is not None and m[1] in span and (year is None or m[0] is None or m[0] == year)
                      and all(carried[j].get(c) == t for c, t in words[i].items())]
            same = [j for j in listed if all(carried[j].get(c) == t for c, t in carried[i].items())]
            if listed:
                every[i].double_count = "may repeat the months listed"
            own = figures[i]
            for beside in (same, listed):
                added = math.fsum(f for j in beside if (f := figures[j]) is not None)
                if own is not None and added and abs(own - added) <= SUMMARY_TOLERANCE * abs(added):
                    equal.add(id(every[i]))
        return equal

    def _month_of(self, text: str) -> tuple[int | None, int] | None:
        """(year, month) of a month label ("January 2025", "Mar", "Jan-25"); else None."""

        text = " ".join(text.split())
        if (month := self._MONTH_LABEL.match(text)) is not None:
            year = month.group("y")
            return int(year) if year else None, _MONTHS[month.group("m").lower().rstrip(".")]
        if self._MONTH_SHORT_YEAR.match(text) is not None:
            return 2000 + int(text[-2:]), _MONTHS[re.split(r"[\s./'-]", text.lower())[0]]
        return None

    def _without_purchased_thermal(self, records: list[UsageRecord]) -> list[UsageRecord]:
        """Stationary combustion only: a line or column that is steam, district heat or cooling and names no combusted
        fuel is purchased energy (Scope 2), never natural gas just because it is billed in therms. It is not read here."""

        if self.CANONICAL_TYPE_ID != CANONICAL_TYPE_ID:
            return records
        kept = []
        for record in records:
            own = " ".join(filter(None, (record.fuel.raw if record.fuel else None, record.quantity_header)))
            if own and names_purchased_thermal(own) and detect_fuel(own, steam_aware=True) is None:  # (a "therm" beside steam is no fuel)
                continue
            kept.append(record)
        # A column that says the fuel is for a forklift, a fleet or vehicles is mobile combustion, never read here; when the
        # columns of the table name both kinds of use, nothing is read: the use is not clear, so a person decides.
        uses = {use_of_header(r.quantity_header or "") for r in kept} - {None}
        if len(uses) > 1 or "mixed" in uses:
            return []
        if uses == {"mobile"}:
            return []  # a forklift column beside a column that names no use ("Forklift propane | Propane (gal)"): never assume it is stationary
        return kept

    @staticmethod
    def _steam_bill(rows: Sequence[Row]) -> bool:
        """A bill whose only sign of a fuel is a heat unit and that names steam, district heat or cooling as a product, or has a
        steam company as its supplier with no gas named by the bill (a supplier, a letterhead, "natural gas", "gas usage")."""

        cells = [(c, ri < 2) for ri, r in enumerate(rows) for c in r.cells]
        if any(names_purchased_thermal_product(c.text) for c, _ in cells):
            return True
        return any(names_steam_company(c.text, head) for c, head in cells) \
            and not any(names_gas_fuel(c.text, head) for c, head in cells)

    @staticmethod
    def _fuel_family(code: str) -> str:
        return "fuel_oil" if code.endswith("fuel_oil") or "fuel_oil_no_" in code else code

    def _column_fuel_clash(self, doc_fuel: Located, records: Sequence[UsageRecord]) -> str | None:
        """The fuel the document's title or label names against the fuel the read column's own header names ("Warehouse - LPG"
        over a "Diesel (gal)" column). Two signals that name different fuels contradict: the document is held, the title
        never decides over the column. One of them silent, or both naming the same fuel (a fuel-oil grade is the same fuel as
        "fuel oil"), changes nothing."""

        named = detect_fuel(doc_fuel.raw)
        if named is None or named[1] in UNIT_ONLY_GAS_CUES:
            return None  # (a heat unit alone names no fuel: it is no signal to compare)
        for record in records:
            if record.fuel is not None or record.fuel_stated is not None or not record.quantity_header:
                continue
            column = detect_fuel(record.quantity_header)
            if column is not None and column[1] not in UNIT_ONLY_GAS_CUES and self._fuel_family(column[0]) != self._fuel_family(named[0]):
                return (f"The document names {named[0].replace('_', ' ')} but the column '{record.quantity_header.strip()}' names "
                        f"another fuel ({column[0].replace('_', ' ')}), so which fuel the quantities are is not clear and "
                        "nothing was read. Check the document.")
        return None

    def _mobile_column_beside_read_column(self, rows: Sequence[Row]) -> bool:
        """A usage table whose other column is a fuel for a forklift or a fleet ("Forklift propane | Propane (gal)") while the
        column it would read says no such use: which column is whose is not clear, so nothing is read (never assumed stationary)."""

        for row in rows:
            header = self._usage_header(row)
            if header is None:
                continue
            texts = [_norm(c.text) for c in row.cells]
            own = use_of_header(texts[header["quantity"]])
            if own in ("mobile", "mixed"):
                continue  # judged per record (``_without_purchased_thermal``)
            if any(i != header["quantity"] and use_of_header(t) in ("mobile", "mixed") and detect_fuel(t) is not None
                   and self._is_fuel_quantity_header(t) for i, t in enumerate(texts)):
                return True  # (a count such as "Forklift propane cylinders" is no fuel quantity: it does not hold the table)
        return False

    def _is_fuel_quantity_header(self, text: str) -> bool:
        """A header that may be a fuel quantity: anything but an evident count ("Forklift propane cylinders", "hours", "trips").
        In doubt it is a quantity, and the table is held."""

        low = _norm(text)
        return _COUNT_HEADER_RE.search(low) is None or self._find_unit(low) is not None  # a fuel unit makes it a quantity

    def _unit_less_mobile_column(self, rows: Sequence[Row]) -> bool:
        """The header row of a table ("Month | Forklift propane") names a fuel for a forklift or a fleet and no other column that is
        a fuel quantity of its own: the sheet would read that one column as a stationary fuel, but its use is mobile. Only a
        header row counts: a short row of words with no figure in it, directly above a row that holds one. A note or a line of
        text elsewhere in the document ("Forklift propane billed separately", "Forklift propane   Call today") is not one."""

        for index, row in enumerate(rows[:-1]):
            texts = [_norm(c.text) for c in row.cells if c.text.strip()]
            if not 2 <= len(texts) <= 8 or any(re.search(r"\d", t) or len(t.split()) > 6 for t in texts):
                continue
            below = rows[index + 1]
            if below.sheet != row.sheet or below.page != row.page or not any(
                    c.text.strip() and parse_number(c.text) is not None and re.search(r"\d", c.text) for c in below.cells):
                continue
            mobile = [t for t in texts if use_of_header(t) in ("mobile", "mixed") and detect_fuel(t) is not None]
            if mobile and not any(t not in mobile and use_of_header(t) not in ("mobile", "mixed") and self._is_fuel_quantity_header(t)
                                  and (detect_fuel(t) is not None or self._find_unit(t) is not None) for t in texts):
                return True
        return False

    @staticmethod
    def _is_grid(rows: Sequence[Row]) -> bool:
        from backend.app.services import table_layout  # it imports this module

        return table_layout._is_gridlike(rows)

    @staticmethod
    def _mixed_use_table(rows: Sequence[Row]) -> bool:
        from backend.app.services import table_layout  # it imports this module

        try:
            return table_layout.has_mixed_use(rows)
        except (ValueError, KeyError, IndexError, TypeError, OverflowError, AttributeError):
            return False

    @staticmethod
    def _layout_records(rows: Sequence[Row]) -> list[UsageRecord]:
        """The records of the data tables of a spreadsheet, CSV or Word document read by their layout (table_layout.py):
        a header over several rows, units on a row of their own, months down and sites across, a pivot, a long format.
        Used when the reads above find nothing, or fewer than a table with several quantity columns (or a pivot, or a long format)
        holds, which they read one column of; never for a laid-out page."""

        from backend.app.services import table_layout  # it imports this module

        try:
            return table_layout.layout_records(rows)
        except (ValueError, KeyError, IndexError, TypeError, OverflowError, AttributeError):
            _LOG.warning("table_layout_failed", exc_info=True)  # a table that cannot be read is read as before, never a halt
            return []

    # --- quarters and months listed one per row: "Q1  25,200", or inline "Q1 25,200; Q2 26,400" ---------------
    PERIOD_ROWS_FLAG = "period_rows_not_read"
    _QUARTER_LABEL = re.compile(
        r"^(?:q\s?(?P<a>[1-4])|(?:quarter|qtr\.?)\s*(?P<b>[1-4])|(?P<c>[1-4])(?:st|nd|rd|th)\s+quarter)"
        r"(?:\s*,?\s*(?P<y>(?:19|20)\d{2}))?$", re.IGNORECASE)
    _MONTH_LABEL = re.compile(
        rf"^(?P<m>{'|'.join(sorted(_MONTHS, key=len, reverse=True))})\.?(?:\s*,?\s*(?P<y>(?:19|20)\d{{2}}))?$",
        re.IGNORECASE)
    _TOTAL_LABEL = re.compile(r"^(?:annual|year|yearly|total|annual total|grand total|total for (?:the )?year)\b", re.I)
    # "Jan-25", "Mar 25": a month with a two-digit year. It is told to be a month only to drop the quarter rows beside it
    # (never read as a date: "Mar-25" may be a day).
    _MONTH_SHORT_YEAR = re.compile(rf"^(?:{'|'.join(sorted(_MONTHS, key=len, reverse=True))})\.?\s*[-/ ']\s*\d{{2}}$", re.IGNORECASE)
    _INLINE_QUARTER = re.compile(
        r"(?<![\w.])(?P<q>Q[1-4])\s*[:=\-]?\s*(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\d,]*[\w%])",
        re.IGNORECASE)

    def _period_of_label(self, label: str, year: int | None) -> tuple[str, str] | None | bool:
        """(first day, last day) of a quarter or month label (its own year, else ``year``); None when the label
        names a period but its year is unknown; False when the label is not a period at all."""

        text = " ".join(label.split())
        quarter = self._QUARTER_LABEL.match(text)
        if quarter is not None:
            number = int(quarter.group("a") or quarter.group("b") or quarter.group("c"))
            y = int(quarter.group("y")) if quarter.group("y") else year
            if y is None:
                return None
            first_month = 3 * number - 2
            last = date(y + (first_month + 2) // 12, (first_month + 2) % 12 + 1, 1) - timedelta(days=1)
            return date(y, first_month, 1).isoformat(), last.isoformat()
        month = self._MONTH_LABEL.match(text)
        if month is not None:
            number = _MONTHS[month.group("m").lower().rstrip(".")]
            y = int(month.group("y")) if month.group("y") else year
            if y is None:
                return None
            last = date(y + number // 12, number % 12 + 1, 1) - timedelta(days=1)
            return date(y, number, 1).isoformat(), last.isoformat()
        return False

    def _document_year(self, rows: Sequence[Row]) -> int | None:
        """The one year the document says it covers ("Reporting Period: 2023 Annual"); None when it names none or
        several."""

        years: set[int] = set()
        for row in rows:
            line = " ".join(cell.text for cell in row.cells)
            if re.search(r"\b(?:reporting|calendar|fiscal)?\s*(?:period|year)\b", line, re.I):
                years.update(int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b", line))
        return next(iter(years)) if len(years) == 1 else None

    _HISTORY_HEADING = re.compile(r"\bhistory\b|\b12[- ]?month\b|\btwelve[- ]month\b|\blast (?:12|twelve) months\b|"
                                  r"\bprevious (?:year|usage)\b|\bprior (?:year|usage)\b", re.I)

    def _reads_period_rows(self, rows: Sequence[Row]) -> bool:
        """Period rows are the quantities only when the document has no quantity or period of its own: a bill with
        a labelled usage or a billing period lists months as history, not as its usage."""

        if not self.PERIOD_ROWS:
            return False
        start, end = self._document_period(rows)
        return start is None and end is None and not self._labeled_quantity_records(rows)

    def _period_rows(self, rows: Sequence[Row]) -> tuple[list[tuple[Row, Cell, str, Cell | None, str | None]], list[str]]:
        """Period-labelled rows of a document: (row, label cell, label, value cell, value text) in file order,
        and the text of every total row ("Annual 106,600"). A row whose value is blank or not a number keeps its
        label: the caller must say it was not read. The table of two-cell lines is the one read; when the document
        has none, the inline lists ("Delivery Summary: Q1 25,200; Q2 26,400"). Rows under a "usage history" or
        "12-month" heading are the document's past, not its quantities. When months and quarters are both listed,
        the quarters are subtotals of the months and are left out."""

        table: list[tuple[Row, Cell, str, Cell | None, str | None]] = []
        totals: list[str] = []
        in_history = False
        for position, row in enumerate(rows):
            texts = [c.text.strip() for c in row.cells]
            if any(self._HISTORY_HEADING.search(t) for t in texts) and not any(
                    self._period_of_label(t, 2000) is not False for t in texts):
                in_history = True
                continue
            if in_history:
                continue
            if len(row.cells) == 1 and self._period_of_label(texts[0].rstrip("| "), 2000) is not False:
                # a period whose value cell is blank (the reader drops empty cells): a row of the table only when a
                # neighbouring row is one, so a lone heading "January" is not a period row
                neighbours = [rows[i] for i in (position - 1, position + 1) if 0 <= i < len(rows)]
                if any(len(n.cells) == 2 and self._period_of_label(n.cells[0].text.strip(), 2000) is not False
                       for n in neighbours):
                    table.append((row, row.cells[0], texts[0].rstrip("| "), None, ""))
                continue
            if len(row.cells) != 2:
                continue
            label_cell, value_cell = row.cells
            label = label_cell.text.strip()
            if self._period_of_label(label, 2000) is False:
                if self._TOTAL_LABEL.match(label) and value_cell.text.strip():
                    totals.append(value_cell.text)
                continue
            table.append((row, label_cell, label, value_cell, value_cell.text.strip()))
        if table:
            return self._without_subtotal_quarters(table), totals
        inline: list[tuple[Row, Cell, str, Cell | None, str | None]] = []
        for row in rows:
            for cell in row.cells:
                if self._HISTORY_HEADING.search(cell.text):
                    return inline, totals
                for match in self._INLINE_QUARTER.finditer(cell.text):
                    num = match.group("num")
                    if "," not in num and "." not in num and 1900 <= float(num) <= 2100:
                        continue  # "Q1 2023" names a year, it does not state a quantity
                    inline.append((row, cell, match.group("q"), cell, num))
        return inline, totals

    def _without_subtotal_quarters(
            self, table: list[tuple[Row, Cell, str, Cell | None, str | None]],
    ) -> list[tuple[Row, Cell, str, Cell | None, str | None]]:
        months = [entry for entry in table if self._MONTH_LABEL.match(" ".join(entry[2].split()))]
        if not months:
            return table
        return [entry for entry in table if self._MONTH_LABEL.match(" ".join(entry[2].split()))
                or not self._QUARTER_LABEL.match(" ".join(entry[2].split()))]

    def _period_rows_records(self, rows: Sequence[Row]) -> list[UsageRecord]:
        """One record per quarter (or month) of a table that lists them, one per row, with the period each covers.
        At least two rows must read: a lone labelled number is left to the labelled-quantity read. A row whose
        value is not a number is not read here; ``_note_unplaced_period_rows`` says so."""

        listed, totals = self._period_rows(rows)
        if len(listed) < 2:
            return []
        year = self._document_year(rows)
        unit_text: str | None = None
        unit_cell: Cell | None = None
        header: Row | None = None
        position = {id(row): i for i, row in enumerate(rows)}
        first = position.get(id(listed[0][0]), 0)
        if first > 0:
            header = rows[first - 1]
            for cell in header.cells:
                if self._canonical_unit(cell.text):
                    unit_text, unit_cell = cell.text.strip(), cell
        # A space-grouped number is one number only under a quantity header or a unit ("Natural gas usage 2025", "Therms"); in
        # rows with neither, "30 450" may be days and usage: it keeps the first group, as before.
        grouped_ok = bool(unit_text) or (header is not None and self._quantity_header_score(_norm(header.text)) > 0)
        records: list[UsageRecord] = []
        for row, label_cell, label, value_cell, value in listed:
            number = parse_number(value or "", quantity=grouped_ok)
            if number is None or value_cell is None or (value or "").strip().startswith("$"):
                continue
            quantity = Located(number[1], [value_cell], row, CONF_TABLE, label_cell, context=row.text)
            unit_raw = None
            if value_cell is label_cell:  # inline list: the unit follows the last quarter ("... 27,900 gallons")
                last = value_cell.text.strip().split()[-1].strip(".,;:")
                unit_raw = last if self._canonical_unit(last) else None
            period = self._period_of_label(label, year)
            start = end = None
            if isinstance(period, tuple):
                start = Located(period[0], [label_cell], row, CONF_INHERITED, label_cell, context=row.text)
                end = Located(period[1], [label_cell], row, CONF_INHERITED, label_cell, context=row.text)
            unit_located = (Located(unit_text, [unit_cell], header, CONF_NEXT_CELL)
                            if unit_text and unit_cell is not None and header is not None else None)
            records.append(UsageRecord(quantity=quantity, unit_raw=unit_raw or unit_text, unit_located=unit_located,
                                       hint=label, start=start, end=end, quantity_cell=grouped_ok))
        if len(records) < 2:
            return []
        stated_numbers = [n[0] for n in (parse_number(t) for t in totals) if n is not None]
        stated = stated_numbers[0] if stated_numbers else None
        added = sum(n[0] for n in (record_number(r) for r in records) if n is not None)
        if stated is not None and abs(stated - added) > max(0.5, abs(stated) * 1e-6) and len(records) == len(listed):
            records[0].total_check = (f"The {len(records)} periods add up to {added:,.0f}, but the document's own "
                                      f"total is {stated:,.0f}. Check the rows against the document.")
        return records

    def _note_unplaced_period_rows(self, rows: Sequence[Row], outcome: ExtractionOutcome) -> None:
        """Never lose a period silently: when the document lists quarters or months and some of them did not become a
        record (a value that is not a number, a row the read did not take), say which, in a note and a flag on every
        quantity, so the reviewer sees a gap before accepting a partial year."""

        if not self.PERIOD_ROWS or not self._reads_period_rows(rows):
            return
        listed, _ = self._period_rows(rows)
        if len(listed) < 2:
            return
        placed: list[float] = []
        for candidate in outcome.candidates:
            if candidate.get("field_name") == "activity_quantity" and candidate.get("raw_value") is not None:
                number = parse_number(str(candidate["raw_value"]), quantity=True)
                if number is not None:
                    placed.append(self._printed_figures.get(str(candidate["raw_value"]), number[0]))
        missing: list[str] = []
        for _row, _label_cell, label, _value_cell, value in listed:
            number = parse_number(value or "", quantity=True)
            if number is not None and number[0] in placed and not (value or "").strip().startswith("$"):
                placed.remove(number[0])
                continue
            missing.append(f"{label} ({value})" if value else label)
        if not missing:
            return
        outcome.notes.append(
            f"{len(missing)} of {len(listed)} period rows were not read as records: {', '.join(missing)}. "
            "Check them against the document before accepting.")
        quantities = [c for c in outcome.candidates if c.get("field_name") == "activity_quantity"]
        for candidate in quantities or outcome.candidates[:1]:
            if self.PERIOD_ROWS_FLAG not in candidate["validation_flags"]:
                candidate["validation_flags"].append(self.PERIOD_ROWS_FLAG)

    # "TOTAL 1,273.1 THERMS" in the middle of a line: TOTAL directly before the number, the unit directly after
    # it. "TOTAL AMOUNT DUE $1,474.33" and "TOTAL CHARGES 1,474.33" have a word where the number should be, a
    # "$" or no unit; "PREV 40,211 CURR 41,447" has no TOTAL.
    _INLINE_TOTAL = re.compile(
        r"(?<![\w$])total\s+(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s+(?P<unit>[^\W\d_]+)(?=\s|$)",
        re.IGNORECASE)
    # A line that is about a period other than the bill's own ("YEAR TO DATE TOTAL 14,200 THERMS", "SAME MONTH
    # LAST YEAR TOTAL 1,190 THERMS", "AVG DAILY TOTAL 41"), a year, or a month name is not the bill's usage.
    _NOT_THIS_PERIOD = re.compile(
        r"\b(?:ytd|years?|annual|months?|last|prior|previous|avg|average|daily|day|budget|estimated|est|history)\b"
        r"|\bto date\b|\b(?:19|20)\d{2}\b", re.IGNORECASE)

    _LIQUID_FUELS = frozenset({"propane", "diesel", "fuel_oil", "kerosene", "biodiesel", *FUEL_OIL_GRADES})  # where gallons are an activity unit
    # Words in the row above that make the row a column of another period ("Year to date", "Aug 2024"); a bare
    # year does not count there, because the line above a total is often the bill's own period.
    _NOT_THIS_PERIOD_ABOVE = re.compile(
        r"\b(?:ytd|years?|annual|months?|last|prior|previous|avg|average|daily|budget|estimated|est|history)\b|\bto date\b",
        re.IGNORECASE)

    def _period_header_above(self, rows: Sequence[Row], position: int, cell: Cell) -> bool:
        """Whether one of the three rows above holds, in the column of ``cell``, a period word or a month name
        ("YEAR TO DATE" over a units line over "TOTAL 14,200 THERMS"). Cells with no geometry count as the same
        column. A bare year does not count here: the line above a total is often the bill's own period."""

        for above in rows[max(0, position - 3):position]:
            if above.page != rows[position].page:
                continue
            for other in above.cells:
                if other.box is not None and cell.box is not None and not (other.left < cell.right and other.right > cell.left):
                    continue
                if self._NOT_THIS_PERIOD_ABOVE.search(other.text) or _names_a_month(other.text):
                    return True
        return False

    def _inline_total_records(self, rows: Sequence[Row], doc_fuel: Located | None = None) -> list[UsageRecord]:
        """A dense statement that states its usage inside a line: "THERM FACTOR 1.030 TOTAL 1,273.1 THERMS".
        It runs last: the labelled reads, the usage table and the headline read are tried first. Money is never
        taken (a "$", or a TOTAL that is followed by a word), nor a line about another period (year to date,
        last year, a daily average, a budget plan, an estimate, a month or a year). When the document says it
        more than once with different numbers or units, nothing is guessed."""

        fuel = (self._fuel(doc_fuel.raw) or (None,))[0] if doc_fuel is not None else None
        found: dict[tuple[float, str], tuple[Row, Cell, re.Match[str]]] = {}
        for position, row in enumerate(rows):
            # The whole row (a PDF reader puts "Year to date" and "TOTAL 14,200 THERMS" in separate cells of one
            # row) and the row directly above (column headers) say which period the total is for.
            line = " ".join(cell.text for cell in row.cells)
            if self._NOT_THIS_PERIOD.search(line) or _names_a_month(line):
                continue
            for cell in row.cells:
                if not self._INLINE_TOTAL.search(cell.text) or self._period_header_above(rows, position, cell):
                    continue
                for match in self._INLINE_TOTAL.finditer(cell.text):
                    unit = match.group("unit")
                    canonical = self._canonical_unit(unit)
                    if canonical is None or canonical in ELECTRIC_UNITS or fuel_units.is_ambiguous_in_text(unit):
                        continue
                    if fuel_units.dimension_of(canonical) == fuel_units.LIQUID_VOLUME and fuel not in self._LIQUID_FUELS:
                        continue  # "TOTAL 500 GALLONS" on a natural gas bill is not its usage
                    number = parse_number(match.group("num"))
                    if number is None or ("," not in match.group("num") and "." not in match.group("num")
                                          and 1990 <= number[0] <= 2100):
                        continue  # a bare year is not a quantity
                    found.setdefault((number[0], canonical), (row, cell, match))  # THERMS and THM are one unit
        if len(found) != 1:
            return []
        row, cell, match = next(iter(found.values()))
        quantity = Located(match.group("num"), [cell], row, CONF_NEXT_CELL - 0.1, context=cell.text)
        return [UsageRecord(quantity=quantity, unit_raw=match.group("unit"),
                            unit_located=Located(match.group("unit"), [cell], row, CONF_NEXT_CELL - 0.1), hint=None)]

    _BARE_NUMBER = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$|^\d+(?:\.\d+)?$")
    _USAGE_WORDS = frozenset({"used", "billed", "consumed", "delivered", "usage"})
    # Words in the text above or beside a number that say it is not the quantity of the bill.
    _NOT_A_QUANTITY = ("reading", "capacity", "days", "year", "rate", "average", "avg", "daily", "per day", "last",
                       "previous", "prior")
    # Words in the line right under the unit line that say the pair is not the bill's quantity ("therms" over
    # "per day", "gallons" over "tank capacity", "CCF" over "current meter reading").
    _NOT_UNDER_A_UNIT = ("per", "daily", "average", "avg", "tank", "capacity", "meter", "reading", "last", "previous",
                         "prior")

    def _headline_quantity_records(self, rows: Sequence[Row]) -> list[UsageRecord]:
        """A bill that leads with the quantity: "1,486" in large type with "therms used" directly below it.

        Only a laid-out page counts (a line of plain text carries no sign of size), and only when:
        - the number stands alone (no "$", no ID) and is at least twice as tall as the unit line under
          it, and among the three tallest sizes of text on its page (sizes within 10% of each other are
          one size, so OCR jitter does not push it out);
        - the unit line has no digit, starts with a unit that is not one of the short aliases that are
          ambiguous in free text (St, T, L, CF, Ton), and goes on with nothing or a usage word
          ("therms used"; not "therms per day", "gallons capacity", "kWh actual" or "St. Louis, MO"), and
          the line under the unit line is not a qualifier ("per day", "tank capacity", "current meter
          reading") or a date ("October 2024"; the bill's own period, a lone date range, is fine);
        - the text just above or beside the number is not a label that excludes it (a reading, a
          capacity, days, a year, a rate, an amount).
        When the document has two such pairs, nothing is guessed."""

        sizes: dict[int | None, list[float]] = {}
        for row in rows:
            for cell in row.cells:
                if cell.box is not None:
                    sizes.setdefault(row.page, []).append(cell.height)
        smallest_large = {page: _third_band_floor(heights) for page, heights in sizes.items()}
        pairs: list[tuple[Row, Cell, Row, Cell]] = []
        for position, row in enumerate(rows):
            floor = smallest_large.get(row.page)
            for cell in row.cells:
                if cell.box is None or not self._BARE_NUMBER.match(cell.text.strip()):
                    continue
                if floor is None or cell.height < floor - 1e-9:
                    continue
                below = self._unit_line_below(rows, position, cell)
                if below is not None and not _labelled_as(rows, cell, (*self.QTY_EXCLUDE, *self._NOT_A_QUANTITY)):
                    pairs.append((row, cell, *below))
        if len(pairs) != 1:
            return []
        row, number, unit_row, unit_cell = pairs[0]
        parsed = parse_number(number.text, quantity=True)  # the big number above a unit line
        if parsed is None:
            return []
        unit_word = unit_cell.text.split()[0]
        quantity = Located(parsed[1], [number], row, CONF_DOCUMENT_SCAN, context=f"{number.text} {unit_cell.text}")
        return [UsageRecord(quantity=quantity, unit_raw=unit_word,
                            unit_located=Located(unit_cell.text, [unit_cell], unit_row, CONF_NEXT_CELL), hint=None,
                            quantity_cell=True)]

    def _unit_line_below(self, rows: Sequence[Row], position: int, number: Cell) -> tuple[Row, Cell] | None:
        def is_unit_line(cell: Cell) -> bool:
            words = [word.strip(".,:;") for word in cell.text.split()]
            if not words or re.search(r"\d", cell.text) or number.height < 2 * cell.height:
                return False
            first = words[0].lower()
            return (self._canonical_unit(words[0]) is not None and not fuel_units.is_ambiguous_in_text(first)
                    and all(word.lower() in self._USAGE_WORDS for word in words[1:]) and len(words) <= 2)

        if number.box is None:
            return None
        bottom = number.box["top"] + number.box["height"]
        best: tuple[float, Row, Cell] | None = None
        for other in rows[position + 1:position + 40]:
            if other.page != rows[position].page:
                break
            for cell in other.cells:
                if cell.box is None or abs(cell.left - number.left) > 0.02:
                    continue
                gap = cell.box["top"] - bottom
                if -0.005 <= gap <= max(0.5 * number.height, 0.02) and (best is None or gap < best[0]):
                    best = (gap, other, cell)
        if best is not None and is_unit_line(best[2]) and not self._qualified_below(rows, position, best[2]):
            return best[1], best[2]
        return None

    def _qualified_below(self, rows: Sequence[Row], position: int, unit: Cell) -> bool:
        """Whether the line directly under the unit line (same column, within about a line) says the pair is not
        the bill's quantity: a qualifier word, or a date, a month and year or a year (last year's figure). A
        date range that is exactly what ``_standalone_range`` accepts is the bill's period and does not count."""

        if unit.box is None:
            return False
        bottom = unit.box["top"] + unit.box["height"]
        for other in rows[position + 1:position + 40]:
            for cell in other.cells:
                if cell is unit or cell.box is None or abs(cell.left - unit.left) > 0.02:
                    continue
                gap = cell.box["top"] - bottom
                if not -0.005 <= gap <= 1.2 * unit.height:
                    continue
                text = cell.text.strip().rstrip(".")
                if _only_a_date_range(text):
                    return False
                return (any(_has_word(text, word) for word in self._NOT_UNDER_A_UNIT)
                        or parse_date(text) is not None or _names_a_month(text)
                        or re.search(r"\b(?:19|20)\d{2}\b", text) is not None)
        return False

    def _labeled_quantity_records(self, rows: Sequence[Row],
                                  label_groups: tuple[tuple[str, ...], ...] | None = None) -> list[UsageRecord]:
        def accept(value: str) -> bool:
            return parse_number(value) is not None and not value.strip().startswith("$")

        if any(_AS_RECEIVED_QUANTITY_RE.search(_norm(r.text)) for r in rows):
            rows = [r for r in rows if not re.search(r"\bdry\b", r.text, re.I)]  # a laboratory's dry figure is not what was burned
        located = self._find_labeled(rows, label_groups or self.QUANTITY_LABEL_GROUPS, accept=accept,
                                     accept_bare=lambda v: bool(re.match(r"\(?-?\d", v)))
        if located is None:
            return []
        number = parse_number(located.raw, quantity=True)  # a labelled quantity ("Gallons delivered: 1 186")
        assert number is not None
        unit_raw = located.raw if self._find_unit(located.raw) or fuel_units.is_imperial_gallon(located.raw) else None
        if unit_raw is None:
            # "182.40 L": a whole-word unit right after the number (single letters included)
            after = located.raw.split(number[1], 1)[-1].strip().split()
            if after and self._canonical_unit(after[0]) is not None:
                unit_raw = after[0]
        if _is_a_short_ton_pair(located.raw):
            unit_raw = "short tons"
        if unit_raw is None and located.label_cell is not None:
            # "Total Usage (Therms): 1,234" - the unit is in the label
            label_paren = re.search(r"\(([^()]{1,30})\)", located.label_cell.text)
            if label_paren and self._find_unit(label_paren.group(1)):
                unit_raw = label_paren.group(1)
            elif self._find_unit(located.label_cell.text.split(":")[0]):
                unit_raw = located.label_cell.text.split(":")[0]  # "Gallons Delivered: 742.6"
        unit_located = None
        if unit_raw is None and located.row is not None:
            for cell in located.row.cells:
                if cell not in located.cells and self._canonical_unit(cell.text):
                    unit_raw, unit_located = cell.text, Located(cell.text, [cell], located.row, CONF_NEXT_CELL)
                    break
        if (unit_raw is None and located.label_cell is not None and not located.raw.split(number[1], 1)[-1].strip()
                and re.search(r"\b(?:net tons|tons delivered)\b", _norm(located.label_cell.text))):
            unit_raw = "tons"
        quantity = Located(number[1], located.cells, located.row, located.confidence, located.label_cell,
                           context=located.row.text if located.row else located.raw)
        glued = (not _DOC_NET_WORDING.get() and number[0] > 0 and located.label_cell is not None
                 and _GLUED_HYPHEN_RE.match(" ".join(located.cells[0].text.split()) if located.cells else "") is not None
                 and _GROSS_USAGE_LABEL_RE.search(_norm(located.label_cell.text)) is not None)
        return [UsageRecord(quantity=quantity, unit_raw=unit_raw, unit_located=unit_located, hint=None, quantity_cell=True,
                            sign_ambiguous=glued)]

    def _document_unit(self, rows: Sequence[Row]) -> Located | None:
        visible = [r for r in rows if not r.hidden]  # a unit line in a hidden row is not what the client saw
        located = self._find_labeled(visible, (("usage unit", "unit of measure", "unit", "units", "uom"),),
                                     accept=lambda v: self._canonical_unit(v) is not None)
        return located

    @staticmethod
    def _unit_fits_fuel(unit_text: str, fuel: str | None) -> bool:
        """Whether a unit can be the unit of this fuel's quantity: natural gas is read in energy or gas-volume units,
        any other fuel in liquid-volume or mass units. An unknown fuel or unit is not refused."""

        unit = fuel_units.canonical_unit(unit_text)
        if unit is None or fuel is None:
            return True
        dimension = fuel_units.dimension_of(unit)
        if fuel in ("natural_gas", "biogas"):  # biogas, landfill gas and renewable natural gas are gases too
            return dimension in (fuel_units.ENERGY, fuel_units.GAS_VOLUME)
        return dimension not in (fuel_units.ENERGY, fuel_units.GAS_VOLUME)

    _NUMERIC_CELL = re.compile(r"^[\s$(+\-]*\d[\d,]*(?:\.\d+)?\s*%?\)?\s*$")
    MAX_SPACER_ROWS = 2  # blank rows allowed between a unit line and its table (an export's header block, then a gap)

    def _is_numeric_cell(self, text: str) -> bool:
        return bool(self._NUMERIC_CELL.match(text))

    def _table_header_row(self, row: Row, rows: Sequence[Row]) -> Row:
        """The header row of the table a quantity row belongs to: the nearest row above (or the row itself) with
        no number in it and a quantity-like heading. The row itself when there is none (a label and its value)."""

        for candidate in reversed([r for r in rows if r.sheet == row.sheet and r.page == row.page
                                   and r.index <= row.index]):
            if (len(candidate.cells) >= 2 and not any(self._is_numeric_cell(c.text) for c in candidate.cells)
                    and any(self._quantity_header_score(_norm(c.text)) > 0 for c in candidate.cells)):
                return candidate
        return row

    def _breaks_section(self, row: Row, fuel: str | None, *, above_table: bool) -> bool:
        """Whether this row, between a unit line and its table, starts something else: a title row (one text cell)
        that names any fuel (the record's own too), a line naming a different fuel, another table's header row,
        or (above the table only) a data row that names a fuel."""

        named = self._fuel(row.text)
        numeric = any(self._is_numeric_cell(c.text) for c in row.cells)
        if len(row.cells) == 1:
            return named is not None
        if named is not None and ((named[0] != fuel and not numeric) or (numeric and above_table)):
            return True
        return not numeric and any(self._quantity_header_score(_norm(c.text)) > 0 for c in row.cells)

    def _starts_within(self, row: Row, header_row: Row) -> bool:
        """Whether a line starts in one of the header row's columns (unknown columns are not refused)."""

        first = self._column_of(row.cells[0]) if row.cells else None
        columns = [c for cell in header_row.cells if (c := self._column_of(cell)) is not None]
        return first is None or not columns or min(columns) <= first <= max(columns)

    @staticmethod
    def _column_of(cell: Cell) -> int | None:
        return cell.column if cell.column is not None else cell.part

    def _table_columns(self, header: Row, record: UsageRecord) -> list[int]:
        """The columns of the table's header row that the quantity column is part of: the run of columns around it
        with no empty column between (a second table, or a note, beside it is not part of this one)."""

        columns = sorted({c for cell in header.cells if (c := self._column_of(cell)) is not None})
        quantity = next((c for cell in record.quantity.cells if (c := self._column_of(cell)) is not None), None)
        if quantity is None or quantity not in columns:
            return columns
        group: list[int] = []
        for column in columns:
            if group and column - group[-1] > 1:
                if quantity in group:
                    break
                group = []
            group.append(column)
        return group

    def _document_unit_applies(self, unit: Located, record: UsageRecord, rows: Sequence[Row] | None,
                               fuel: str | None) -> bool:
        """Whether a unit line of the document ("Unit | therms", "Units: gal") speaks for this record's table.

        It does only on the same sheet and the same page; starting inside the table's columns; with at most two
        blank rows between it and the table's header row; and with nothing between them that starts another
        section (see ``_breaks_section``). Below or inside the table, the same holds up to the record's row.
        When it cannot be told (a row with no place, rows that were not given), the line does not apply: a missing
        unit is always acceptable, a wrong one is not."""

        unit_row, row = unit.row, record.quantity.row
        if unit_row is None or row is None or rows is None:
            return False
        if unit_row.sheet != row.sheet or unit_row.page != row.page:
            return False
        header = self._table_header_row(row, rows)
        # the unit line must start within the table's own columns
        table_columns = self._table_columns(header, record)
        label = unit.label_cell or (unit.cells[0] if unit.cells else None)
        label_column = self._column_of(label) if label is not None else None
        if table_columns and label_column is not None and not min(table_columns) <= label_column <= max(table_columns):
            return False
        above = unit_row.index < header.index
        if unit_row is row or unit_row is header:
            return True
        far = header if above else row
        low, high = sorted((unit_row.index, far.index))
        between = [r for r in rows if low < r.index < high and r.sheet == row.sheet and r.page == row.page]
        if unit_row.sheet_row is not None and far.sheet_row is not None:
            if abs(unit_row.sheet_row - far.sheet_row) - 1 - len(between) > self.MAX_SPACER_ROWS:
                return False
        if any(self._breaks_section(r, fuel, above_table=above) for r in between):
            return False
        quantity_column = self._column_of(record.quantity.cells[0]) if record.quantity.cells else None
        if self._is_another_tables_data(between, rows, quantity_column, check_headingless=above):
            return False
        if not above and self._starts_another_table_below(unit_row, rows):
            return False
        return True

    _YEAR_HEADING = re.compile(r"(?:19|20)\d\d")  # a column heading that is a year: "Year | 2024 | 2025"

    def _unit_line_reaches_super_header(self, unit: Located, record: UsageRecord, rows: Sequence[Row] | None,
                                        fuel: str | None) -> bool:
        """Whether a unit line of the document sits above the table with nothing between it and the table's header but
        the super-header row itself (which, by its own quantity word, would otherwise end the unit line's section)."""

        if rows is None or unit.row is None or record.super_unit is None or record.super_unit.row is None:
            return False
        unit_row, super_row = unit.row, record.super_unit.row
        header = self._table_header_row(record.quantity.row, rows) if record.quantity.row else None
        if (header is None or unit_row.sheet != header.sheet or unit_row.page != header.page
                or unit_row.index >= super_row.index):
            return False
        between = [r for r in rows if unit_row.index < r.index < header.index and r is not super_row
                   and r.sheet == header.sheet and r.page == header.page]
        if unit_row.sheet_row is not None and header.sheet_row is not None:
            if header.sheet_row - unit_row.sheet_row - 2 - len(between) > self.MAX_SPACER_ROWS:
                return False
        return not any(self._breaks_section(r, fuel, above_table=True) for r in between)

    def _is_heading_row(self, row: Row) -> bool:
        """Two or more text headings: no number, no digit and no fuel in any cell, none a "label:" or a sentence.
        A cell that is only a year (1900-2099) is a heading too ("Year | 2024 | 2025"), with at least one text cell."""

        return (len(row.cells) >= 2 and not row.hidden
                and all((re.search(r"[A-Za-z]", c.text) and not re.search(r"\d", c.text) and len(c.text) <= 40
                         and not c.text.rstrip().endswith(":") and self._fuel(c.text) is None)
                        or self._YEAR_HEADING.fullmatch(c.text.strip()) for c in row.cells)
                and any(re.search(r"[A-Za-z]", c.text) for c in row.cells))

    def _is_another_tables_data(self, between: Sequence[Row], rows: Sequence[Row], quantity_column: int | None = None,
                                check_headingless: bool = False) -> bool:
        """Whether the rows between a unit line and the table hold another table: a row of text headings with the
        next row filling those same columns, and one more sign that it is a table and not a block of label and
        value lines ("Customer | Example Corp", "Account | 0123-4567", "Period | 2025"): the headings are three or
        more; or two or more rows in a run fill the columns, each starting with a digit, date, month or quarter and holding a plain figure; or the data row starts with
        an id (a digit in its first cell: "Meter | Reading" then "M-1 | 2025-01-31", "Tank | Capacity" then
        "T-1 | 9000"). It is a boundary even when no fuel is named in it. A missing unit is acceptable, a wrong one
        is not."""

        def fills(row: Row, columns: list[int], other: Row) -> bool:
            filled = [c for cell in other.cells if (c := self._column_of(cell)) is not None]
            return len(columns) == len(row.cells) and len(filled) == len(other.cells) and set(columns) <= set(filled)

        # only for a unit line above the table: below it, the rows between are the table's own records
        if check_headingless and self._headingless_table(between, quantity_column):
            return True
        for position, row in enumerate(between[:-1]):
            if not self._is_heading_row(row):
                continue
            columns = [c for cell in row.cells if (c := self._column_of(cell)) is not None]
            following = between[position + 1]
            # a data row carries a figure, an id or a date; a "Site | North Plant" / "Region | East" block does not
            if not fills(row, columns, following) or not any(re.search(r"\d", c.text) for c in following.cells):
                continue
            run = 0
            for other in between[position + 1:]:
                label = other.cells[0].text.strip()
                value_first = (re.search(r"\d", label) or self._MONTH_LABEL.match(label)
                               or self._QUARTER_LABEL.match(label))  # a word label ("Account", "Meter") is no row
                if not (value_first and fills(row, columns, other)
                        and any(self._is_numeric_cell(c.text) for c in other.cells[1:])):
                    break
                run += 1
            if len(row.cells) >= 3 or run >= 2 or re.search(r"\d", following.cells[0].text):
                return True
        return False

    def _headingless_table(self, between: Sequence[Row], quantity_column: int | None) -> bool:
        """Two or more consecutive rows that fill the same two-or-more columns, each starting with an id, digit, month
        or quarter and holding a plain figure, are another table even with no heading row ("T-1 | 9000", "T-2 | 9500").
        A word label ("Account", "Tank") starts no such row, so a block of label and value lines is not one."""

        run: list[Row] = []
        for row in between:
            label = row.cells[0].text.strip() if row.cells else ""
            columns = [c for cell in row.cells if (c := self._column_of(cell)) is not None]
            # an id, date, month or quarter in ONE token ("T-1", "2025-01-31", "Jan"): "PO 4471 | 2025" is a label line
            first_ok = (re.search(r"\d", label) and not re.search(r"\s", label)) or self._MONTH_LABEL.match(label) \
                or self._QUARTER_LABEL.match(label)
            numeric_at_quantity = any(self._is_numeric_cell(c.text) and self._column_of(c) == quantity_column
                                      for c in row.cells[1:]) if quantity_column is not None else True
            fits = (len(row.cells) >= 2 and not row.hidden and len(columns) == len(row.cells) and first_ok
                    and any(self._is_numeric_cell(c.text) for c in row.cells[1:]) and numeric_at_quantity)
            if fits and run and [self._column_of(c) for c in run[-1].cells] == columns:
                run.append(row)
            elif fits:
                run = [row]
            else:
                run = []
            if len(run) >= 2:
                return True
        return False

    def _starts_another_table_below(self, unit_row: Row, rows: Sequence[Row]) -> bool:
        """A unit line below the record and directly above another table's header row (at most the spacer rows
        between) belongs to that table, not to the record above it."""

        following = next((r for r in rows if r.index > unit_row.index and r.sheet == unit_row.sheet
                          and r.page == unit_row.page), None)
        if following is None or following.hidden:
            return False
        if (unit_row.sheet_row is not None and following.sheet_row is not None
                and following.sheet_row - unit_row.sheet_row - 1 > self.MAX_SPACER_ROWS):
            return False
        if not (len(following.cells) >= 2 and not any(self._is_numeric_cell(c.text) for c in following.cells)):
            return False
        if any(self._quantity_header_score(_norm(c.text)) > 0 for c in following.cells):
            return True
        # any row of text headings with a data row under it filling the same columns ("Tank | Capacity", "T-1 | 9000")
        after = next((r for r in rows if r.index > following.index and r.sheet == unit_row.sheet
                      and r.page == unit_row.page), None)
        return (self._is_heading_row(following) and after is not None and not after.hidden
                and len(after.cells) == len(following.cells)
                and [self._column_of(c) for c in after.cells] == [self._column_of(c) for c in following.cells]
                and any(self._is_numeric_cell(c.text) for c in after.cells))

    # =================================================================================
    # Record assembly
    # =================================================================================
    @staticmethod
    def _table_spans(records: Sequence[UsageRecord]) -> dict[int, int]:
        """Each table read, as {header row index: index of its last line read}."""

        spans: dict[int, int] = {}
        for record in records:
            row = record.quantity.row
            if record.table_header is not None and row is not None:
                spans[record.table_header] = max(row.index, spans.get(record.table_header, row.index))
        return spans

    def _fuels_named(self, text: str) -> set[str]:
        hit = self._fuel(text)
        return {hit[0]} if hit else set()

    def _resolve_empty_fuel(self, rows: Sequence[Row], records: Sequence[UsageRecord]) -> None:
        """A line whose fuel cell is empty takes a fuel only where the document itself says it for that line: its
        quantity column names one ("Diesel gallons"), a section heading above it, a "Fuel:" line outside the tables,
        or one fuel named outside the tables that no line contradicts. Never another line's cell, even when every
        filled cell names the same fuel: with none of these the line has no fuel and waits for the reviewer."""

        empty = [r for r in records if r.fuel_empty]
        if not empty:
            return
        spans = self._table_spans(records)
        outside = [r for r in rows if not any(head <= r.index <= last for head, last in spans.items())]
        own = {fuel for r in records if r.fuel is not None for fuel in self._fuels_named(r.fuel.raw)}
        labeled = self._find_labeled(outside, self.FUEL_LABEL_GROUPS, accept=lambda v: self._fuel(v) is not None,
                                     accept_bare=lambda v: self._fuel(v) is not None)
        named: dict[str, Located] = {}
        for row in outside:
            for cell in row.cells:
                for fuel in self._fuels_named(cell.text):
                    named.setdefault(fuel, Located(cell.text, [cell], row, CONF_DOCUMENT_SCAN))
        by_index = {r.index: r for r in rows}
        # looked up once each, however many lines leave the cell empty: the headings of each sheet, in row order, and
        # the last line that names each fuel
        headings: dict[str | None, list[Row]] = {}
        for row in rows:
            if self._is_fuel_heading(row):
                headings.setdefault(row.sheet, []).append(row)
        last_named: dict[str, int] = {}
        for r in records:
            if r.fuel is not None and r.quantity.row is not None:
                for fuel in self._fuels_named(r.fuel.raw):
                    last_named[fuel] = max(r.quantity.row.index, last_named.get(fuel, 0))
        for record in empty:
            line = record.quantity.row
            if record.fuel_stated is not None or line is None:  # a layout read already took its column's fuel
                continue
            head = by_index.get(record.table_header) if record.table_header is not None else None
            if head is not None and record.quantity_header:
                column = next((c for c in head.cells if c.text == record.quantity_header), None)
                if column is not None and len(self._fuels_named(column.text)) == 1:
                    record.fuel_stated = Located(column.text, [column], head, CONF_DOCUMENT_SCAN)
                    continue
            above = headings.get(line.sheet, [])
            at = bisect.bisect_left(above, line.index, key=lambda r: r.index) - 1
            if at >= 0:
                heading = above[at]
                fuels = self._fuels_named(heading.cells[0].text)
                if all(fuel in fuels for fuel, last in last_named.items() if last > heading.index):
                    record.fuel_stated = Located(heading.cells[0].text, [heading.cells[0]], heading,
                                                 CONF_DOCUMENT_SCAN)
                    continue
            if labeled is not None:
                record.fuel_stated = labeled
            elif len(named) == 1 and own <= set(named):
                record.fuel_stated = next(iter(named.values()))

    def _is_fuel_heading(self, row: Row) -> bool:
        cells = [c.text for c in row.cells if c.text.strip()]
        return (len(cells) == 1 and len(cells[0].split()) <= 6 and "total" not in _norm(cells[0])
                and len(self._fuels_named(cells[0])) == 1)

    def _record_values(self, record: UsageRecord | None, period: tuple[Located | None, Located | None],
                       doc_fuel: Located, unit_hint: Located | None,
                       rows: Sequence[Row] | None = None) -> dict[str, Any]:
        values: dict[str, Any] = {"record": record}
        start_loc = record.start if record and record.start else period[0]
        end_loc = record.end if record and record.end else period[1]
        inherited_period = not (record and (record.start or record.end))
        values["service_period_start"] = self._date_value(start_loc, first=True, inherited=inherited_period and record is not None)
        values["service_period_end"] = self._date_value(end_loc, first=False, inherited=inherited_period and record is not None)

        fuel_loc = record.fuel if record and record.fuel else doc_fuel
        if record is not None and record.fuel_empty:
            fuel_loc = record.fuel_stated or Located("", [], None, 0.0)
        detected = self._fuel(fuel_loc.raw)
        values["fuel_type"] = (fuel_loc, detected[0] if detected else None)

        values["activity_quantity"] = None
        values["activity_unit"] = None
        if record is None:
            return values
        number = record_number(record)
        if number is not None and _is_a_persons_or_equipments_number(
                record.quantity, rows, in_table=record.table_header is not None or record.quantity_header is not None):
            number = None  # "Driver 417", "Tank 2": whose ticket it is, never the gallons
        fuel = detected[0] if detected else None
        if record.unit_conflict:
            unit_hint = None
        named = self._fuel(record.super_unit.cells[0].text) if record.super_unit and record.super_unit.cells else None
        if (record.super_unit is not None and not record.unit_raw and not record.unit_conflict
                and (named is None or fuel is None or named[0] == fuel)  # the cell above names another fuel: not taken
                and (not self.CHECKS_UNIT_FIT or self._unit_fits_fuel(record.super_unit.raw, fuel))):
            if (unit_hint is not None and self._unit_line_reaches_super_header(unit_hint, record, rows, fuel)
                    and (not self.CHECKS_UNIT_FIT or self._unit_fits_fuel(unit_hint.raw, fuel))
                    and self._canonical_unit(unit_hint.raw) != self._canonical_unit(record.super_unit.raw)):
                record.unit_conflict = True  # "Unit | therms" and "Consumption (CCF)": neither is taken
                unit_hint = None
            else:
                # A two-row header: the unit of the cell above the quantity header, when it can be this fuel's. Flagged
                # like a document line (unit_from_document_line); one that cannot be this fuel's is not taken.
                record.unit_raw, record.unit_located, record.doc_unit = (
                    record.super_unit.raw, record.super_unit, "applied")
                unit_hint = None
        elif record.super_unit is not None and record.unit_located is record.super_unit:
            unit_hint = None  # this record's unit was taken from its super-header (a second pass over the record)
        elif unit_hint is not None and not record.unit_raw:
            # A unit line of the document: only for a table of its own sheet and section, and only when it can be
            # this fuel's unit. Otherwise no unit is taken (unit_missing).
            if not self._document_unit_applies(unit_hint, record, rows, fuel):
                unit_hint = None
            elif self.CHECKS_UNIT_FIT and not self._unit_fits_fuel(unit_hint.raw, fuel):
                record.doc_unit = "not_fit"
                unit_hint = None
            else:
                record.doc_unit = "applied"
        elif record.unit_raw and not record.unit_note and self.CHECKS_UNIT_FIT and not self._unit_fits_fuel(record.unit_raw, fuel):
            record.header_unit_not_fit = True
        values["unit_hint"] = unit_hint  # the document line that was kept (None when out of scope or unfit)
        unit_text = record.unit_raw or (unit_hint.raw if unit_hint else None)
        unit_loc = record.unit_located or (unit_hint if unit_hint and not record.unit_raw else None)
        if unit_loc is None and record.unit_raw:
            unit_loc = Located(record.unit_raw, record.quantity.cells, record.quantity.row,
                               record.quantity.confidence, context=record.quantity.context)
        normalized = None
        if record.unit_note and unit_text and not self._unit_fits_fuel(unit_text, detected[0] if detected else None):
            record.unit_note = "not_fit"  # a note's unit that cannot be this fuel's: no unit is taken
            unit_text = None
            unit_loc = None
        # a bare "ton" on a document that says its weights are metric: kept, and held for a person to check
        values["ton_may_be_metric"] = bool(unit_text) and self._ton_may_be_metric(unit_text or "", rows or ())
        own_line = record.quantity.row.text if record.quantity.row is not None else record.quantity.context
        if values["ton_may_be_metric"] and re.search(r"\btons?\s*\(metric\)", _norm(own_line or "")):
            unit_text, unit_loc = None, None  # the figure's own unit says metric: never short tons
        if (number is not None or record.no_quantity) and unit_text:
            try:
                normalized = fuel_units.normalize_quantity(number[0] if number else 0, unit_text)
            except fuel_units.UnitError:
                normalized = None
        values["activity_quantity"] = (record.quantity, number, normalized)
        values["activity_unit"] = (unit_loc, unit_text, normalized)
        return values

    def _somewhere(self, rows: Sequence[Row], says: Callable[[str], bool]) -> bool:
        """Whether any visible cell ``says`` it: looked up once for each document, not again for every record."""

        found = self.__dict__.setdefault("_said_somewhere", {})
        seen = found.get(says)
        if seen is None or seen[0] is not rows:
            seen = found[says] = (rows, any(says(_norm(c.text)) for r in rows if not r.hidden for c in r.cells))
        return seen[1]

    def _ton_may_be_metric(self, unit_text: str, rows: Sequence[Row]) -> bool:
        """Whether a unit read as short tons only by a bare "ton" could be the metric tons the document speaks of."""

        low = _norm(unit_text)
        if "short" in low or self._find_unit(low) not in (None, "short_ton"):
            return False
        if (self._canonical_unit(low) or "short_ton") != "short_ton" or not re.search(r"\bton(?:s)?\b", low):
            return False
        return self._somewhere(rows, _speaks_of_metric_tons)

    @staticmethod
    def _date_value(located: Located | None, *, first: bool, inherited: bool) -> tuple[Located, str] | None:
        if located is None:
            return None
        dates = parse_dates(located.raw) or _whole_month(located.raw)
        if not dates:
            return None
        value = dates[0] if first else dates[-1]
        if inherited:
            located = Located(located.raw, located.cells, located.row, min(located.confidence, CONF_INHERITED),
                              located.label_cell, located.context)
        return located, value

    @staticmethod
    def _record_display(index: int, record: UsageRecord | None, values: dict[str, Any]) -> str:
        """Short reviewer-facing record label, e.g. "record 2 · meter PR-A1174 · 2024-01-30 to 2024-02-28"."""

        parts = [f"record {index}"]
        if record is not None and record.hint:
            parts.append(record.hint.strip())
        start, end = values.get("service_period_start"), values.get("service_period_end")
        if start and end and start[1] != end[1]:
            parts.append(f"{start[1]} to {end[1]}")
        elif start or end:
            parts.append((start or end)[1])  # type: ignore[index]
        return " · ".join(parts)

    @staticmethod
    def _record_key(index: int, record: UsageRecord | None, values: dict[str, Any]) -> str:
        start = values.get("service_period_start")
        end = values.get("service_period_end")
        parts = [f"r{index}"]
        if record is not None and record.hint:
            parts.append(re.sub(r"\s+", "_", record.hint.strip()))
        if start or end:
            parts.append(f"{start[1] if start else ''}..{end[1] if end else ''}")
        return ":".join(parts)

    # =================================================================================
    # Candidate building
    # =================================================================================
    def _record_candidate(self, target: dict, values: dict[str, Any], document_id: str, evidence_id: str,
                          record_key: str | None, record_index: int | None, parser_output: dict) -> dict:
        candidate = self._record_candidate_core(target, values, document_id, evidence_id, record_key, record_index,
                                                parser_output)
        record = values.get("record")
        if record is not None and candidate.get("field_name") in ("activity_quantity", "activity_unit"):
            # where the unit came from, when it is not the table's own or is not this fuel's: none of these is
            # informational, so bulk accept leaves the line to a person
            flag = (UNIT_FROM_DOCUMENT_LINE if record.doc_unit == "applied"
                    else DOCUMENT_UNIT_NOT_FIT if record.doc_unit == "not_fit"
                    else HEADER_UNIT_NOT_FIT if record.header_unit_not_fit else None)
            if flag is not None and flag not in candidate["validation_flags"]:
                candidate["validation_flags"] = [*candidate["validation_flags"], flag]
            if (record.estimated and candidate.get("field_name") == "activity_quantity"
                    and ESTIMATED_QUANTITY not in candidate["validation_flags"]):
                candidate["validation_flags"] = [*candidate["validation_flags"], ESTIMATED_QUANTITY]
            if (record.fuel_column_missing and candidate.get("field_name") == "activity_quantity"
                    and FUEL_COLUMN_NOT_FOUND not in candidate["validation_flags"]):
                candidate["validation_flags"] = [*candidate["validation_flags"], FUEL_COLUMN_NOT_FOUND]
            if record.holds and candidate.get("field_name") in ("activity_quantity", "fuel_type"):
                held = [f for f in record.holds if candidate["field_name"] == "activity_quantity" or f == MATERIAL_COKE_FLAG]
                candidate["validation_flags"] = list(dict.fromkeys([*candidate["validation_flags"], *held]))
            if (record.weight_unsure and candidate.get("field_name") == "activity_quantity"
                    and bill_notes.UNIT_AMBIGUOUS_FLAG not in candidate["validation_flags"]):
                candidate["validation_flags"] = [*candidate["validation_flags"], bill_notes.UNIT_AMBIGUOUS_FLAG]
            if (record.summed_tou and candidate.get("field_name") == "activity_quantity"
                    and SUMMED_TIME_OF_USE not in candidate["validation_flags"]):
                candidate["validation_flags"] = [*candidate["validation_flags"], SUMMED_TIME_OF_USE]
            if (record.net_generation and candidate.get("field_name") == "activity_quantity"
                    and NET_QUANTITY not in candidate["validation_flags"]):
                candidate["validation_flags"] = [*candidate["validation_flags"], NET_QUANTITY]
            if (record.sign_ambiguous and candidate.get("field_name") == "activity_quantity"
                    and SIGN_AMBIGUOUS not in candidate["validation_flags"]):
                candidate["validation_flags"] = [*candidate["validation_flags"], SIGN_AMBIGUOUS]
            if (values.get("ton_may_be_metric") and candidate.get("field_name") in ("activity_quantity", "activity_unit")
                    and candidate.get("normalized_value") is not None
                    and bill_notes.UNIT_AMBIGUOUS_FLAG not in candidate["validation_flags"]):
                candidate["validation_flags"] = [*candidate["validation_flags"], bill_notes.UNIT_AMBIGUOUS_FLAG]
            if (record.may_be_summary and candidate.get("field_name") == "activity_quantity"
                    and POSSIBLE_SUMMARY not in candidate["validation_flags"]):
                candidate["validation_flags"] = [*candidate["validation_flags"], POSSIBLE_SUMMARY]
            if (record.planned and candidate.get("field_name") == "activity_quantity"
                    and PLANNED_QUANTITY not in candidate["validation_flags"]):
                candidate["validation_flags"] = [*candidate["validation_flags"], PLANNED_QUANTITY]
        return candidate

    def _record_candidate_core(self, target: dict, values: dict[str, Any], document_id: str, evidence_id: str,
                               record_key: str | None, record_index: int | None, parser_output: dict) -> dict:
        field_id = str(target.get("field_id"))
        if field_id in ("service_period_start", "service_period_end"):
            hit = values.get(field_id)
            if hit is None:
                return self._missing(target, document_id, evidence_id, record_key, record_index)
            located, iso = hit
            start, end = values.get("service_period_start"), values.get("service_period_end")
            flags = ["period_start_after_end"] if start and end and start[1] > end[1] else []
            return self._candidate(target, located, located.raw, iso, None, document_id, evidence_id, record_key,
                                   record_index, parser_output, flags)
        if field_id == "fuel_type":
            located, fuel = values["fuel_type"]
            flags = []
            allowed = (target.get("normalization") or {}).get("allowed_values") or []
            if fuel is None:
                record = values.get("record")
                own = record.fuel if record is not None else None
                return self._missing(target, document_id, evidence_id, record_key, record_index,
                                     ["fuel_not_recognised"] if own is not None else None)
            if allowed and fuel not in allowed and fuel not in FUEL_OIL_GRADES:
                flags.append("value_not_in_allowed_values")
            raw = located.raw
            return self._candidate(target, located, raw, fuel, None, document_id, evidence_id, record_key,
                                   record_index, parser_output, flags)
        if field_id == "activity_quantity":
            hit = values.get("activity_quantity")
            if hit is None:
                return self._missing(target, document_id, evidence_id, record_key, record_index)
            located, number, normalized = hit
            if number is None:
                return self._missing(target, document_id, evidence_id, record_key, record_index)
            flags = ["negative_quantity"] if number[0] < 0 else []
            if normalized is None:
                flags.append("unit_missing")
                return self._candidate(target, located, number[1], number[0], None, document_id, evidence_id,
                                       record_key, record_index, parser_output, flags)
            if normalized.converted:
                flags.append("unit_converted")
            return self._candidate(target, located, number[1], self._clean_number(normalized.value), normalized.unit,
                                   document_id, evidence_id, record_key, record_index, parser_output, flags)
        if field_id == "activity_unit":
            hit = values.get("activity_unit")
            if hit is None or hit[0] is None or hit[2] is None:
                return self._missing(target, document_id, evidence_id, record_key, record_index)
            located, unit_text, normalized = hit
            flags = ["unit_converted"] if normalized.converted else []
            raw_unit = self._find_unit(unit_text) or unit_text
            return self._candidate(target, located, raw_unit, normalized.unit, None, document_id, evidence_id,
                                   record_key, record_index, parser_output, flags)
        return self._missing(target, document_id, evidence_id, record_key, record_index)

    def _candidate_for_text(self, target: dict, located: Located | None, document_id: str, evidence_id: str,
                            record_key: str | None, record_index: int | None, parser_output: dict,
                            field_id: str) -> dict:
        if located is None:
            return self._missing(target, document_id, evidence_id, record_key, record_index)
        value = " ".join(located.raw.split())
        if field_id == "statement_date":
            hit = parse_date(located.raw)
            if hit is None:
                return self._missing(target, document_id, evidence_id, record_key, record_index)
            value = hit[0]
        return self._candidate(target, located, located.raw, value, None, document_id, evidence_id, record_key,
                               record_index, parser_output, [])

    # --- values read once, at the top of a document or a sheet --------------------------------------------------------
    CARRIED_LABELS = {"document": "From the document header", "sheet": "From the sheet header"}
    # The fields whose "not printed" can be told from "not read": a label or a column header names each one.
    # (A supplier or a date can be printed with no label, in a letterhead, so those are not judged.)
    _EMPTY_REASON_LABELS: dict[str, tuple[tuple[str, ...], ...]] = {
        "facility_name": FACILITY_LABELS + SITE_LOCATION_LABELS + BILL_TO_LABELS + (SERVICE_BLOCK_HEADINGS,),
        "service_address": ADDRESS_LABELS + (SERVICE_BLOCK_HEADINGS,),
        "account_number": ACCOUNT_LABELS,
        "meter_number": METER_NUMBER_LABELS + (("meter",),),
    }
    _EMPTY_REASON_COLUMNS = {"facility_name": "site", "service_address": "address", "account_number": "account"}

    @staticmethod
    def _record_own_value(field_id: str, record: UsageRecord | None) -> Located | None:
        """What a record prints for itself, in its own row: its site, address, account or meter. It is never replaced
        by the document's value."""

        if record is None:
            return None
        if field_id == "facility_name":
            site = record.extra.get("site")
            return site if site is not None and _is_a_site_name(site.raw) else None
        key = {"service_address": "address", "account_number": "account", "meter_number": "meter"}.get(field_id)
        found = record.extra.get(key) if key else None
        if field_id == "account_number" and found is not None and not _looks_like_account(found.raw):
            return None  # a ledger code or a description ("6100 Fuel Expense") in an "Account" column is no account
        return found

    def _run_log_headers(self, rows: Sequence[Row]) -> dict[tuple[str | None, int | None], list[Row]]:
        """The headers of generator run logs (a "Location" and a run hours column), by sheet and page, in order."""

        found: dict[tuple[str | None, int | None], list[Row]] = {}
        for row in rows:
            texts = [" ".join(_norm(c.text).replace("_", " ").split()).strip(" :#") for c in row.cells]
            if "location" in texts and any(_RUN_HOURS_RE.search(t) for t in texts):
                found.setdefault((row.sheet, row.page), []).append(row)
        return found

    def _run_log_location(self, run_headers: dict[tuple[str | None, int | None], list[Row]],
                          record: UsageRecord) -> Located | None:
        """The site in a generator run log's "Location" column, on the record's own row."""

        row = record.quantity.row
        if row is None:
            return None
        headers = run_headers.get((row.sheet, row.page), [])
        above = bisect.bisect_left(headers, row.index, key=lambda r: r.index)  # rows are in the order of their index
        if not above:
            return None
        header = headers[above - 1]
        texts = [" ".join(_norm(c.text).replace("_", " ").split()).strip(" :#") for c in header.cells]
        column = self._column_of(header.cells[texts.index("location")])
        cell = next((c for c in row.cells if column is not None and self._column_of(c) == column), None)
        if cell is None or not _is_site_of_a_run(cell.text):
            return None
        return Located(cell.text, [cell], row, CONF_TABLE, context=cell.text)

    @staticmethod
    def _same_header_value(field_id: str, record_value: str, header_value: str) -> bool:
        """Whether a record's own value and the header's say the same thing: the same name, address or number, or one
        containing the other ("North Plant" and "North Plant, Tacoma")."""

        if field_id in ("account_number", "meter_number"):
            return same_number(record_value, header_value)  # a number is the same whole number, never a part of one
        a, b = _name_key(record_value), _name_key(header_value)
        return not a or not b or a == b or a in b or b in a

    def _mark_carried(self, candidate: dict, header: Located, record: UsageRecord) -> None:
        """Say that a record's value is the one read once in the header. ``source_reference`` already points at the
        header's own page, cell or box, which is where the reviewer is taken."""

        record_sheet = record.quantity.row.sheet if record.quantity.row is not None else None
        scope = "sheet" if header.row is not None and header.row.sheet is not None \
            and header.row.sheet == record_sheet else "document"
        reference = candidate.get("source_reference") or {}
        label = self.CARRIED_LABELS[scope]
        if scope == "document" and header.row is not None and header.row.sheet and header.row.sheet != record_sheet:
            label = f"From the header of sheet {header.row.sheet}"  # read on another sheet than the record's
        candidate["carried_from"] = {
            "scope": scope, "label": label, "page_number": reference.get("page_number"),
            "sheet_name": reference.get("sheet_name"), "cell_or_range": reference.get("cell_or_range"),
        }

    def _annotate_document_value(self, candidate: dict, field_id: str, header: Located | None, own: Located | None,
                                 record: UsageRecord | None, multi: bool, rows: Sequence[Row],
                                 reasons: dict[str, str | None], parser_output: dict) -> None:
        """What a reviewer needs to know about a document-level value on a record.

        * Nothing found: ``empty_reason`` says ``not_printed`` (no label or column for it anywhere in the document) or
          ``not_read`` (a label for it is printed, and no value was read).
        * Read once in the header, and the record prints none of its own: ``carried_from`` (only on a file of several
          records).
        * The record prints its own and the header says something else: the record's value stays, flagged
          ``differs_from_header``, with the header's value in ``header_alternative``.
        None of this accepts anything: a carried value waits for a person like any other."""

        if own is None and header is None:
            if field_id in self._EMPTY_REASON_LABELS:
                if field_id not in reasons:
                    reasons[field_id] = self._empty_reason(rows, field_id)
                candidate["empty_reason"] = reasons[field_id]
            return
        if not multi or record is None:
            return
        if own is None and header is not None and header.cells:
            self._mark_carried(candidate, header, record)
        elif own is not None and header is not None and not header.last_resort \
                and not self._same_header_value(field_id, own.raw, header.raw):
            candidate["validation_flags"] = [*candidate["validation_flags"], DIFFERS_FROM_HEADER]
            candidate["header_alternative"] = {
                "value": " ".join(header.raw.split()), "unit": None,
                "source_reference": self._source_reference(parser_output, header, str(candidate["document_id"])),
            }

    _TAB_GENERIC = re.compile(r"^(?:sheet|page|tab)\s*\d*$|^(?:data|log|summary|detail|details|recap|total|totals|notes?|pivot|"
                              r"report|fuel|usage|import|export|copy|annual|ytd|year|yearly|monthly|month|quarter|"
                              r"quarterly|fy|q[1-4])\b|^\W*\d", re.IGNORECASE)

    def _tab_facility(self, rows: Sequence[Row], tab: str | None) -> Located | None:
        """The sheet's tab name as a weak candidate for the facility, when the sheet prints none: only a name that
        reads as a site (not "Sheet1", "Summary", a fuel or a month). Flagged ``facility_from_tab_name``."""

        name = " ".join((tab or "").split())
        if not name or len(name) > 80 or not _has_letters(name) or self._TAB_GENERIC.match(name) \
                or self._fuel(name) is not None or _names_a_month(name) or not _is_a_site_name(name):
            return None
        return Located(name, [], rows[0] if rows else None, 0.3, context=f"Sheet name: {name}")

    def _empty_reason(self, rows: Sequence[Row], field_id: str) -> str:
        """``not_printed`` when no cell of the document carries a label (or column header) for the field, else
        ``not_read``: the label is there and no value was read from it."""

        labels = [label for group in self._EMPTY_REASON_LABELS[field_id] for label in group]
        column = self._EMPTY_REASON_COLUMNS.get(field_id)
        names = self.EXTRA_COLUMNS.get(column, ()) if column else ()
        for row in rows:
            for cell in row.cells:
                low = _norm(cell.text).strip(" :#")
                if low in names or self._label_prefix(cell.text, labels) is not None:
                    return NOT_READ
        if field_id in ("facility_name", "service_address"):
            for row in rows:  # a title above the table ("North Plant - Diesel Log") may name the place, unlabelled
                if len(row.cells) >= 3:
                    break
                if len(row.cells) == 1 and _has_letters(row.cells[0].text):
                    return NOT_READ
        return NOT_PRINTED

    @staticmethod
    def _clean_number(value: float) -> int | float:
        return int(value) if float(value).is_integer() else round(value, 6)

    def _candidate(self, target: dict, located: Located, raw: Any, normalized: Any, unit: str | None,
                   document_id: str, evidence_id: str, record_key: str | None, record_index: int | None,
                   parser_output: dict, flags: list[str]) -> dict:
        confidence = located.confidence
        parser_conf = [c.confidence for c in located.cells if c.confidence is not None]
        if parser_conf:
            confidence = min(confidence, min(parser_conf))
        return self._build(target, document_id, evidence_id, record_key, record_index,
                           raw=raw, normalized=normalized, unit=unit, confidence=round(confidence, 4),
                           source_reference=self._source_reference(parser_output, located, document_id),
                           flags=flags)

    def _missing(self, target: dict, document_id: str, evidence_id: str, record_key: str | None,
                 record_index: int | None, flags: list[str] | None = None) -> dict:
        field_id = str(target.get("field_id") or "")
        if flags is None:
            flags = ["field_not_found"] if target.get("required_status") in {"core", "conditional"} else []
        return self._build(target, document_id, evidence_id, record_key, record_index,
                           raw=None, normalized=None, unit=None, confidence=CONF_MISSING,
                           source_reference={
                               "source_reference_id": f"missing::{document_id}::{field_id}",
                               "document_id": document_id, "page_number": None, "sheet_name": None,
                               "cell_or_range": None, "text_snippet": None, "bounding_box": None,
                               "parser_block_ids": [],
                           },
                           flags=flags)

    def _build(self, target: dict, document_id: str, evidence_id: str, record_key: str | None,
               record_index: int | None, *, raw: Any, normalized: Any, unit: str | None, confidence: float,
               source_reference: dict, flags: list[str]) -> dict:
        field_id = str(target.get("field_id") or "")
        suffix = f"::r{record_index}" if record_index is not None else ""
        label = str(target.get("field_label") or field_id)
        return {
            "candidate_id": f"candidate::{evidence_id}::{document_id}::{field_id}{suffix}",
            "evidence_id": evidence_id,
            "document_id": document_id,
            "field_name": field_id,
            "display_label": label,
            "raw_value": raw,
            "normalized_value": normalized,
            "unit": unit,
            "confidence": confidence,
            "source_reference": source_reference,
            "validation_flags": list(flags),
            "record_key": record_key,
            "record_index": record_index,
        }

    def _source_reference(self, parser_output: dict, located: Located, document_id: str) -> dict:
        cell = located.cells[0] if located.cells else None
        resolved = None
        if cell is not None and cell.source_reference_id:
            found = _first_reference(parser_output, cell.source_reference_id)
            if found is not None:
                resolved = copy.deepcopy(found)
        boxes = [c.box for c in located.cells if c.box]
        block_ids = [c.block_id for c in located.cells if c.block_id]
        if located.label_cell is not None and located.label_cell.block_id and located.label_cell.block_id not in block_ids:
            block_ids.append(located.label_cell.block_id)
        # Same-line values keep the parser's own line snippet; values found in another
        # cell/row carry their label or table-header context instead.
        snippet_text = (
            located.context
            or (resolved or {}).get("text_snippet")
            or (located.row.text if located.row else located.raw)
        )
        reference = resolved or {
            "source_reference_id": f"inline::{document_id}::{cell.block_id if cell and cell.block_id else 'text'}",
            "document_id": document_id,
            "page_number": cell.page if cell else None,
            "sheet_name": None,
            "cell_or_range": None,
        }
        reference["page_number"] = reference.get("page_number") or (cell.page if cell else None)
        reference["text_snippet"] = self._snippet(snippet_text)
        reference["bounding_box"] = self._union_box(boxes) if boxes else reference.get("bounding_box")
        reference["parser_block_ids"] = block_ids or list(reference.get("parser_block_ids") or [])
        reference.setdefault("sheet_name", None)
        reference.setdefault("cell_or_range", None)
        reference.pop("source_kind", None)
        if cell is not None and cell.part is not None and cell.box is None:
            row = re.fullmatch(r"row (\d+)", str(reference.get("cell_or_range") or ""))
            if str(cell.block_id or "").startswith(_CSV_BLOCK_PREFIX) and row:
                reference["cell_or_range"] = f"{_column_letters(cell.part)}{row.group(1)}"  # "row 2", part 5 -> "E2"
            elif reference.get("cell_or_range") is None:
                reference["cell_or_range"] = f"part {cell.part}"
        return reference

    @staticmethod
    def _union_box(boxes: Sequence[dict[str, float]]) -> dict[str, float]:
        left = min(b["left"] for b in boxes)
        top = min(b["top"] for b in boxes)
        right = max(b["left"] + b["width"] for b in boxes)
        bottom = max(b["top"] + b["height"] for b in boxes)
        return {"x": round(left, 6), "y": round(top, 6), "width": round(right - left, 6), "height": round(bottom - top, 6)}

    @staticmethod
    def _snippet(text: Any) -> str | None:
        if text is None:
            return None
        collapsed = " ".join(str(text).split())
        return collapsed if len(collapsed) <= _MAX_SNIPPET else collapsed[: _MAX_SNIPPET - 1].rstrip() + "…"

    @staticmethod
    def _as_conf(value: Any) -> float | None:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number / 100 if number > 1 else number


ALL_LABEL_GROUPS: tuple[tuple[str, ...], ...] = (
    FACILITY_LABELS + SITE_LOCATION_LABELS + BILL_TO_LABELS + ADDRESS_LABELS + ACCOUNT_LABELS + SUPPLIER_LABELS + FUEL_LABELS + RANGE_PERIOD_LABELS
    + START_LABELS + END_LABELS + DELIVERY_DATE_LABELS + QUANTITY_LABELS
    + METER_NUMBER_LABELS + STATEMENT_DATE_LABELS + DUE_DATE_LABELS
)
_ALL_LABELS: tuple[str, ...] = tuple(label for group in ALL_LABEL_GROUPS for label in group)
StationaryCombustionExtractor.ALL_LABELS = _ALL_LABELS
