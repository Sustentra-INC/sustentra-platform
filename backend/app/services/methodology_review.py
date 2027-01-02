"""Methodology review (the page that checks the client's stated boundary and methods): the
fixed list of decision fields and the rules for a reviewer's actions on them, as pure
functions (``save_suggestion`` is the one database call, for the AI task).
``backend/app/api/methodology_review.py`` locks, saves and audits.

Each field is one ``workpaper_items`` row (kind ``methodology``, item_key = field id):

    {field_id, suggestion: null | {value, quote, document_id, file_name, source_reference,
                                   origin: "ai", model, request_id, suggested_at, reason?},
     decision: null | {status: pending|accepted|edited|rejected, value, reason?, by, at},
     history: [{at, by, action, to?}] (newest 50),
     value_history: [decision, ...] (the decisions before the current one, oldest first, at most 10),
     user_added?: true, removed?: true}

A suggestion is only a proposal (written by the AI task through ``save_suggestion``). The workpaper value
of a field is its decision's ``value`` when the status is accepted or edited; a rejected
decision keeps no value.

    from \\ action        accept     edit     reject     revert
    none / pending        accepted   edited   rejected   409
    accepted / edited     409        edited   409        the decision before this one
    rejected              409        edited   409        the decision before this one

Revert goes back to the PREVIOUS value: every accept, edit or reject pushes the decision it replaces onto
``value_history``, and a revert pops the last one and makes it the decision again (its own status and value). With no
previous decision it restores the detected value (the suggestion stays on the field, pending, ready to accept), and with
no suggestion either the field is empty (a reviewer-added row goes back to its blank value). A previous decision that
was saved but cannot be restored (it no longer validates, or was too large to keep: ``previous_lost``) refuses the
revert with a 409 sentence; it never quietly falls back. The history event of a revert says what was actually
restored: ``restored`` is previous, detected or empty.

Boxes: the screen is drawn as boxes (``BOXES``, in Claire's sheet order). Every catalog definition carries its ``box``;
``page_boxes`` lists each box with its fields, its row groups and whether it is shown (the three scope boxes follow
Scopes covered). A box is a view of the fields: nothing is stored on it, and the groups (``GROUPS``) stay as they were
so a note or a request filed under a group keeps its place.

Rows (entities, emission-factor sources) are added by the reviewer under a server-made id
and removed only if the reviewer added them; a removed row is marked, never deleted, so the
record stays complete. Refusals are plain sentences, because the frontend shows them as is.
"""

from __future__ import annotations

import copy
import json
import re
import unicodedata
import uuid
from urllib.parse import urlsplit
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.reference import emission_factor_loader
from backend.app.reference.emission_factor_loader import GWP_SETS  # the one list of GWP sets
from backend.app.services import review_field, workpaper_item_service
from backend.app.services.request_service import Actor, stamp
from backend.app.services.review_field import (  # the state machine lives in review_field; these names stay here
    ACCEPTED as ACCEPTED,
    EDITED as EDITED,
    HISTORY_ROOM as HISTORY_ROOM,
    MAX_HISTORY as MAX_HISTORY,
    MAX_REASON as MAX_REASON,
    MAX_VALUE_HISTORY as MAX_VALUE_HISTORY,
    PENDING as PENDING,
    REJECTED as REJECTED,
    STATUSES as STATUSES,
)
from backend.app.services.workpaper_item_service import MAX_PAYLOAD_BYTES, payload_size

KIND = "methodology"
# The ids a stored factor row may name: every source in sources.json (a retired source, or one whose values are not
# loaded yet, stays valid). The editor offers only those the list offers (EF_SOURCE_OFFERED).
EF_SOURCE_IDS = emission_factor_loader.KNOWN_SOURCE_IDS
EF_SOURCE_OFFERED = emission_factor_loader.OFFERED_SOURCE_IDS

CONSOLIDATION_APPROACHES = ("Equity Share", "Financial Control", "Operational Control")
INCLUSIONS = ("Yes", "No", "Not detected")
# "Not stated": the set is named and the document gives no horizon for it ("AR5" alone).
GWP_HORIZONS = ("100-year", "20-year", "500-year", "Not stated")
GWP_SET_LABELS = {
    "AR4": "IPCC Fourth Assessment Report (AR4)",
    "AR5": "IPCC Fifth Assessment Report (AR5)",
    "AR6": "IPCC Sixth Assessment Report (AR6)",
}
YES_NO = ("Yes", "No")
# The gas rows have their own value set; it is kept apart from the category Yes / No / Not detected.
GAS_STATUSES = ("Included", "Declared absent", "Not mentioned")
GASES = (("co2", "CO2"), ("ch4", "CH4"), ("n2o", "N2O"), ("hfcs", "HFCs"), ("pfcs", "PFCs"), ("sf6", "SF6"),
         ("nf3", "NF3"))
GAS_IDS = tuple(f"gas:{key}" for key, _ in GASES)


MAX_TEXT = 2000
BOUNDARY_SENTENCE_ID = "boundary:entities"
MAX_APPLIES_TO = 200  # a GWP set's use note, in the company's words
MAX_FACILITIES = 20
MAX_FACILITY = 100
MAX_ADDED_ROWS = 200
MAX_FROM_BYTES = 4 * 1024  # an edit's old value kept on its history event; larger, it is not kept
MAX_SUGGESTION_BYTES = 8 * 1024  # the value and its quote; the per-entry quotes have their own room
MAX_ENTRIES = 10  # entries in an entry_list value
MAX_SOURCE_TYPE = 60
MAX_METHOD = 300
MAX_EVIDENCE = 20  # per-entry quotes on one suggestion
MAX_OPTION = 60
MAX_WORDING = 200  # the company's own wording beside a selected option
MAX_FREE_OPTIONS = 10  # free additions beside the listed options
# The instrument types Scope 2 market-based was a list of; it is free text now (``scope2:instruments``), and a value saved
# as a list is read as text (``upgrade_instruments``).
INSTRUMENT_OPTIONS = ("RECs or other energy attribute certificates", "PPA or VPPA",
                      "Green tariff or utility program", "Supplier-specific rate", "Residual mix", "None")
# "Other" (sheet row 23: "Other (Text)"): the company's own words go in the option's wording; free additions stay too.
SOURCE_RECORD_OPTIONS = ("Utility invoices", "Meter readings", "Fuel cards", "Fuel receipts or logs",
                         "Landlord reports", "Lease agreements", "Other")
# Scopes covered (sheet row 10, ruling Q5): exactly these three. Sustentra calculates Scope 1 and Scope 2 only.
SCOPE_OPTIONS = ("Scope 1", "Scope 2 location-based", "Scope 2 market-based")
# What an older save may hold: "Scope 2" is read as both Scope 2 options; "Scope 3" and "Not stated" are kept as stored
# and shown, and only a Revert may bring one back.
LEGACY_SCOPE_OPTIONS = ("Scope 2", "Scope 3", "Not stated")
SCOPE_2_BOTH = ("Scope 2 location-based", "Scope 2 market-based")
# Options that stand alone: the explicit answer for "the document names none", chosen by the reviewer (there is
# nothing to quote for it), never together with another option and never one of the reviewer's own additions.
STANDALONE_OPTIONS = ("None", "Not stated")
SCOPES_ID = "scopes:covered"
INSTRUMENTS_ID = "scope2:instruments"
BASE_YEAR_ID = "base_year:year"
PROCESS_ID = "calculation:process"  # free text + a weblink (sheet row 22): the value is {"text", "url"}
MAX_URL = 2000
MIN_BASE_YEAR = 1990  # ruling Q7; the latest is the engagement's reporting-period end year
MAX_EVIDENCE_QUOTE = 1000  # as long as the quote Claude is checked against
# The quotes of one list suggestion. Sized so the record always fits MAX_PAYLOAD_BYTES with a decision of the
# same field: when the quotes do not fit, the suggestion carries fewer entries, never an entry without its quote.
MAX_EVIDENCE_BYTES = 12 * 1024
MAX_QUOTE = 1000
# What a suggestion may carry: key -> longest text. Anything else is dropped.
_SUGGESTION_TEXT = {"quote": MAX_QUOTE, "document_id": 100, "file_name": 255, "model": 100, "request_id": 100,
                    "origin": 20, "suggested_at": 40, "reason": 240, "from": 80}
# source_reference keeps the keys of contracts/source_reference.schema.json that are plain text or a page.
_SOURCE_REFERENCE_TEXT = ("source_reference_id", "document_id", "sheet_name", "cell_or_range", "text_snippet",
                          "source_kind")
MAX_SOURCE_REFERENCE_TEXT = 200
# Sizes are bounded so a record always fits MAX_PAYLOAD_BYTES (32 KB, counted in UTF-8): in the
# worst case a decision and a suggestion each hold at most about 9 KB, a quote about 4 KB, and
# the history is trimmed (oldest events first) to whatever room is left, so a field can never
# become too big to change.

GROUPS = (
    ("boundary", "Organizational boundary"),
    ("gases", "Gases covered"),
    ("scope1", "Scope 1 emission categories"),
    ("scope2", "Scope 2 emission categories"),
    ("biogenic", "Biogenic emissions"),
    ("exclusions", "Exclusions"),
    ("factors", "Emission factors source"),
    ("gwp", "GWP source"),
    ("calculation", "Calculation methodology"),
    ("base_year", "Base year and recalculation"),
)

# Row groups, where a reviewer can add rows: (field id prefix, kind, page group, label).
ROW_GROUPS: dict[str, tuple[str, str, str, str]] = {
    "entities": ("entity", "entity", "boundary", "Entity"),
    "factor:scope1": ("factor:scope1", "factor", "factors", "Scope 1 emission factor source"),
    "factor:scope2": ("factor:scope2", "factor", "factors", "Scope 2 emission factor source"),
    # A report may name more than one GWP set: the first is the fixed "gwp" field, each other is a row.
    "gwp": ("gwp", "gwp", "gwp", "GWP set"),
}
_ROW_ID = re.compile(r"^(entity|factor:scope1|factor:scope2|gwp):[a-z0-9]{4,32}$")


# The refusals are the state machine's own (review_field), under the names this page has always used.
MethodologyConflict = review_field.ReviewConflict  # the state does not allow the action (HTTP 409)
MethodologyInvalid = review_field.ReviewInvalid  # the input does not fit the field (HTTP 422)


_GROUP_LABELS = dict(GROUPS)

# The boxes of the page, in the order of Claire's sheet (column A) and the rulings' list (Q1). A box is a view: it holds
# fixed fields (``BOX_FIELDS``, in the sheet's row order) and row groups, and says whether it is shown. Scopes covered
# sits inside the Organizational boundary box. Where a box is also a group it keeps the group's id, so a note filed
# under the group stays on the box; ``scope2_location``, ``scope2_market`` and ``base_year`` are new ids (the old
# combined ``scope2`` group has no box: its notes are listed as no longer shown, ``Q2``).
BOXES = (
    ("boundary", "Organizational boundary"),
    ("gases", "Gases covered"),
    ("scope1", "Scope 1 emission categories"),
    ("scope2_location", "Scope 2 location-based"),
    ("scope2_market", "Scope 2 market-based"),
    ("biogenic", "Biogenic emissions"),
    ("exclusions", "Exclusions"),
    ("factors_scope1", "Scope 1 emission factors source"),
    ("factors_scope2", "Scope 2 emission factors source"),
    ("gwp", "GWP source"),
    ("calculation", "Calculation methodology"),
    ("base_year", "Base year and recalculation"),
)
BOX_LABELS = dict(BOXES)
_PURCHASED = ("electricity", "heating", "steam", "cooling")
BOX_FIELDS: dict[str, tuple[str, ...]] = {
    # sheet rows 3, 4, (5: the facility list, drawn from ``services/facility_list``; the entity sentence is its field), 6, 7, 8, 10
    "boundary": ("reporting_period", "consolidation_approach", "boundary:entities", "exclusion:boundary",
                 "boundary:acquisitions", "boundary:leased_space", "scopes:covered"),
    "gases": tuple(f"gas:{key}" for key, _ in GASES),  # row 9
    "scope1": tuple(f"category:scope1:{k}" for k in ("stationary", "mobile", "process", "fugitive")),  # row 11
    "scope2_location": tuple(f"category:location:{k}" for k in _PURCHASED),  # row 12
    "scope2_market": (*(f"category:market:{k}" for k in _PURCHASED), "scope2:instruments"),  # rows 13, 14
    "biogenic": ("category:biogenic:direct", "category:biogenic:indirect"),  # row 15
    "exclusions": ("exclusion:inventory", "exclusion:materiality"),  # rows 17, 24
    "factors_scope1": (),  # row 19: rows only (one box for Scope 1 ...
    "factors_scope2": (),  # ... and one for Scope 2)
    "gwp": ("gwp",),  # row 19
    "calculation": ("calculation:approach", "calculation:process", "calculation:estimation",
                    "calculation:source_records"),  # rows 20 to 23
    "base_year": ("base_year:year", "base_year:policy", "base_year:restatement"),  # rows 25 to 27
}
_BOX_OF = {field_id: box for box, ids in BOX_FIELDS.items() for field_id in ids}
# The group (so the Requests tree node ``methodology:<group>``) a box files its client requests under. A box that is a
# group is filed there; the two new Scope 2 boxes go to the old combined ``scope2`` group's node.
BOX_GROUP = {"scope2_location": "scope2", "scope2_market": "scope2",
             "factors_scope1": "factors", "factors_scope2": "factors"}
# The one box of the old page that was split in two: ``factors`` (Emission factors source) is now ``factors_scope1`` and
# ``factors_scope2``. Nothing stored is rewritten: a client request filed on ``box:factors`` stays in the Requests tree
# under the ``factors`` group, a note stays listed as no longer shown (``unplaced_notes``), and the audit events of a
# whole-box Accept made on ``factors`` are read into the box that holds the rows they accepted (``LEGACY_BOX_ROW_PREFIX``).
LEGACY_BOX = "factors"
LEGACY_BOX_LABEL = "Emission factors source"
LEGACY_BOX_ROW_PREFIX = {"factors_scope1": "factor:scope1:", "factors_scope2": "factor:scope2:"}
# The box each row group sits in (a row group may share its page group with another box: factor rows are in ``factors``).
ROW_GROUP_BOX = {"entities": "boundary", "factor:scope1": "factors_scope1", "factor:scope2": "factors_scope2",
                 "gwp": "gwp"}
BOX_REQUEST_PREFIX = "box:"  # a client request on a whole box names it ``source.fieldKey = "box:<box id>"``
# The scope boxes that follow Scopes covered (rows 11 to 13, column F), and the option each needs.
SCOPE_BOX_OPTION = {"scope1": "Scope 1", "scope2_location": "Scope 2 location-based",
                    "scope2_market": "Scope 2 market-based"}

# The editors of a row kind, so a blank row can be drawn: key in the value, label, part kind.
_PARTS: dict[str, list[dict[str, Any]]] = {
    "entity": [
        {"key": "name", "label": "Entity name", "kind": "text"},
        {"key": "facilities", "label": "Facilities", "kind": "list"},
        {"key": "equity_share_pct", "label": "Equity share (%, if stated)", "kind": "percent"},
        {"key": "financial_control", "label": "Financial control (%, if stated)", "kind": "percent"},
        # Claire C-M2: the per-entity Yes / No is "Included". It has its own key: before this change
        # ``operational_control`` held what the report quoted about operational control, which must not read as Included.
        {"key": "included", "label": "Included", "kind": "enum", "allowed": list(YES_NO), "optional": True},
        # What the report quoted about operational control, shown separately and only when it was quoted.
        {"key": "control_quoted", "label": "Operational control (as quoted)", "kind": "enum", "allowed": list(YES_NO),
         "optional": True, "show_if_present": True},
    ],
    "factor": [
        # PRO-7: no Year column. A stored ``edition`` is still accepted and ignored.
        {"key": "database", "label": "Database", "kind": "text"},
        # BE-11e: the source the calculation reads for this scope. The company's words above stay as written; when
        # this is blank the calculation maps them (``ef_source.normalise``); if they name no source, or one whose values
        # are not loaded, nothing that needs a factor is calculated (there is no default source).
        {"key": "source_id", "label": "Emission factor source used", "kind": "enum",
         "allowed": list(EF_SOURCE_OFFERED), "optional": True,
         # PRO-115: the name each offered id is shown as (the catalog's name), so no screen shows the raw id.
         # Named for every id a row may hold, so a retired one shows by name on the row that has it.
         "allowed_labels": {sid: emission_factor_loader.source_catalog()[sid]["name"] for sid in EF_SOURCE_IDS}},
    ],
    "multiselect": [
        {"key": "option", "label": "Option", "kind": "text"},
        {"key": "wording", "label": "The company's wording", "kind": "text"},
    ],
    "entry_list": [
        {"key": "source_type", "label": "Source type", "kind": "text"},
        {"key": "method", "label": "Estimation method", "kind": "text"},
    ],
    "gwp": [
        {"key": "set", "label": "Assessment report", "kind": "enum", "allowed": list(GWP_SETS)},
        {"key": "horizon", "label": "Time horizon", "kind": "enum", "allowed": list(GWP_HORIZONS)},
        {"key": "applies_to", "label": "Applies to (use note)", "kind": "text"},
    ],
}


def _field(field_id: str, group: str, label: str, kind: str, allowed: Any = None,
           required: bool = True) -> dict[str, Any]:
    """A field definition. ``required`` is Claire's "Must appear" (always on the page); false is
    "Only if the company has a value" (hidden until a suggestion or decision exists, or the
    reviewer adds it). Every field in the spec's sheet today is "Must appear"; so is every row
    and anything the spec does not list."""

    field: dict[str, Any] = {"field_id": field_id, "group": group, "group_label": _GROUP_LABELS[group],
                             "label": label, "kind": kind, "user_added": False, "required": required,
                             "box": _BOX_OF.get(field_id, group)}  # a row sits in the box of its group
    if allowed is not None:
        field["allowed"] = allowed
    if kind in _PARTS:
        field["parts"] = copy.deepcopy(_PARTS[kind])
    return field


def _static_fields() -> list[dict[str, Any]]:
    fields = [
        _field("reporting_period", "boundary", "Reporting period", "date_range"),
        _field("consolidation_approach", "boundary", "Organizational boundary approach", "enum",
               list(CONSOLIDATION_APPROACHES)),
        # Sheet row 10: Scope 1, Scope 2 location-based and Scope 2 market-based (ruling Q5).
        _field(SCOPES_ID, "boundary", "Scopes covered", "multiselect", list(SCOPE_OPTIONS)),
        # "Only if the company has a value" (spec rows 5 and 6): hidden until there is a value or "Add an item".
        _field("boundary:acquisitions", "boundary", "Acquisitions and divestitures", "text", required=False),
        _field("boundary:leased_space", "boundary", "Treatment of leased space", "text", required=False),
    ]
    # Spec row 9, the fallback: a document that gives only the boundary sentence and names no entity shows that
    # sentence here, marked "Boundary sentence only", instead of Not detected.
    entities = _field(BOUNDARY_SENTENCE_ID, "boundary", "Entities and facilities in the boundary", "text")
    entities["value_note"] = "Boundary sentence only"
    fields.append(entities)
    # Sheet row 14: free text, only if the company reports a market-based Scope 2 number: the row shows with its
    # box (Scope 2 market-based), once it has a value, or once the reviewer adds it.
    instruments = _field(INSTRUMENTS_ID, "scope2", "Scope 2 instrument types (market-based)", "text", required=False)
    instruments["shown_with_box"] = "scope2_market"
    fields.append(instruments)
    # Sheet row 9 (column F, "Must appear"; Claire, 9 Dec and 20 Nov): all seven gases always show, one line per gas,
    # "Not mentioned" among the statuses, whatever the documents say.
    for key, name in GASES:
        fields.append(_field(f"gas:{key}", "gases", f"Gas: {name}", "enum", list(GAS_STATUSES)))
    scope1 = {"stationary": "Stationary Combustion", "mobile": "Mobile Combustion",
              "process": "Process Emissions", "fugitive": "Fugitive Emissions"}
    for key, name in scope1.items():
        fields.append(_field(f"category:scope1:{key}", "scope1", f"Scope 1 {name}", "enum", list(INCLUSIONS)))
    purchased = {"electricity": "Purchased Electricity", "heating": "Purchased Heating",
                 "steam": "Purchased Steam", "cooling": "Purchased Cooling"}
    for basis, prefix in (("location", "Location-based"), ("market", "Market-based")):
        for key, name in purchased.items():
            fields.append(_field(f"category:{basis}:{key}", "scope2", f"{prefix} {name}", "enum", list(INCLUSIONS)))
    fields.append(_field("category:biogenic:direct", "biogenic", "Direct Biogenic", "enum", list(INCLUSIONS)))
    fields.append(_field("category:biogenic:indirect", "biogenic", "Indirect Biogenic", "enum", list(INCLUSIONS)))
    fields += [
        _field("exclusion:boundary", "exclusions", "Regions or specific facilities excluded from organizational boundary",
               "text"),
        _field("exclusion:inventory", "exclusions",
               "Facilities, operations and/or emissions sources excluded from this inventory", "text"),
        _field("exclusion:materiality", "exclusions", "Sources excluded based on the materiality threshold", "text"),
    ]
    gwp = _field("gwp", "gwp", "GWP source", "gwp", {"set": list(GWP_SETS), "horizon": list(GWP_HORIZONS)})
    gwp["allowed_labels"] = {"set": dict(GWP_SET_LABELS)}
    fields.append(gwp)
    fields += [
        _field("calculation:approach", "calculation", "Calculation approach", "text"),
        _field(PROCESS_ID, "calculation", "Process-specific calculations, including tools or models used", "text"),
        # "Only if the company has a value" (spec row 19): one entry per source type.
        _field("calculation:estimation", "calculation", "Estimation method for missing data", "entry_list",
               required=False),
    ]
    # Sheet row 23: the listed records (and "Other"), and any the company names beyond them.
    records = _field("calculation:source_records", "calculation", "Source records", "multiselect",
                     list(SOURCE_RECORD_OPTIONS), required=False)
    records["free"] = True
    fields.append(records)
    # Sheet rows 25 to 27 (a new box): the year must appear (an integer, ruling Q7), the policy must appear, the
    # restatement only if the company has a value.
    fields += [
        _field(BASE_YEAR_ID, "base_year", "Base year", "year"),
        _field("base_year:policy", "base_year", "Recalculation policy", "text"),
        _field("base_year:restatement", "base_year", "Restatement disclosed, with reason", "text", required=False),
    ]
    for field in fields:
        if field["field_id"] == PROCESS_ID:
            field["link"] = True  # free text plus a weblink: the value is {"text", "url"}
    return fields


CATALOG: tuple[dict[str, Any], ...] = tuple(_static_fields())
_BY_ID = {f["field_id"]: f for f in CATALOG}


def catalog_field(field_id: str) -> dict[str, Any] | None:
    """The fixed field with this id, or None (rows are not in the fixed catalog)."""

    field = _BY_ID.get(field_id)
    return copy.deepcopy(field) if field else None


def row_field(field_id: str) -> dict[str, Any] | None:
    """The definition of a reviewer-added row from its id, or None if the id is not a row's."""

    match = _ROW_ID.match(field_id)
    if not match:
        return None
    prefix, kind, group, label = next(g for g in ROW_GROUPS.values() if g[0] == match.group(1))
    allowed: Any = None
    if kind == "entity":
        allowed = {"included": list(YES_NO), "control_quoted": list(YES_NO)}
    elif kind == "gwp":
        allowed = {"set": list(GWP_SETS), "horizon": list(GWP_HORIZONS)}
    field = _field(field_id, group, label, kind, allowed)
    field["box"] = ROW_GROUP_BOX[next(name for name, spec in ROW_GROUPS.items() if spec[0] == prefix)]
    if prefix == "factor:scope1":  # fuels: the sources of the spec's row 13, never one of electricity alone
        from backend.app.services import ef_source  # late, as below

        next(p for p in field["parts"] if p["key"] == "source_id")["allowed"] = list(ef_source.STATIONARY_SOURCE_IDS)
    if kind == "gwp":
        field["allowed_labels"] = {"set": dict(GWP_SET_LABELS)}
    field["user_added"] = True
    return field


def new_row_id(group: str) -> str:
    """A fresh id for a row in ``group`` (entities, factor:scope1, factor:scope2)."""

    if group not in ROW_GROUPS:
        raise MethodologyInvalid("Rows can be added to the entities, the emission factor sources and the GWP sets.")
    return f"{ROW_GROUPS[group][0]}:{uuid.uuid4().hex[:12]}"


def upgrade_entity_value(value: Any) -> Any:
    """An entity value saved before "Included" had its own key: its ``operational_control`` was what the report
    quoted about operational control, so it moves to ``control_quoted`` and ``included`` stays null until a reviewer
    confirms it. Anything else is returned unchanged. Applied when a value is read and when it is validated."""

    if not isinstance(value, dict) or "included" in value or "operational_control" not in value:
        return value
    out = {k: v for k, v in value.items() if k != "operational_control"}
    out["included"] = None
    if value["operational_control"] in YES_NO and "control_quoted" not in value:
        out["control_quoted"] = value["operational_control"]
    return out


def upgrade_scopes(value: Any) -> Any:
    """A Scopes covered value saved before Scope 2 was split: its "Scope 2" is read as both Scope 2 options (the
    company's wording kept on each; an option already there is not repeated). "Scope 3" and "Not stated" stay as
    stored. Anything else is returned unchanged. Applied when a value is read and when it is validated; never written
    back."""

    if not isinstance(value, list) or not any(isinstance(e, dict) and e.get("option") == "Scope 2" for e in value):
        return value
    have = {e.get("option") for e in value if isinstance(e, dict)}
    out: list[Any] = []
    for entry in value:
        if isinstance(entry, dict) and entry.get("option") == "Scope 2":
            out += [{**entry, "option": option} for option in SCOPE_2_BOTH if option not in have]
        else:
            out.append(entry)
    return out


def upgrade_instruments(value: Any) -> Any:
    """A Scope 2 instrument types value saved as a list of options is read as the text a person would write:
    "RECs or other energy attribute certificates (their wording); PPA or VPPA" (an option with no wording of its own is
    just the option). Text is returned unchanged. Applied when a value is read and when it is validated; never written
    back."""

    if not isinstance(value, list) or not all(isinstance(e, dict) and isinstance(e.get("option"), str) for e in value):
        return value  # not a list of options as this field once stored them: left as it is, so it is refused as text
    parts = []
    for entry in value:
        wording = entry.get("wording")
        parts.append(f"{entry['option']} ({wording})" if isinstance(wording, str) and wording.strip() else entry["option"])
    return "; ".join(parts)


def upgrade_process(value: Any) -> Any:
    """Process-specific calculations was plain text; it is ``{"text", "url"}`` now. A stored string is read as the text
    with no link. Anything else is returned unchanged. Applied when a value is read and when it is validated; never
    written back."""

    return {"text": value, "url": ""} if isinstance(value, str) else value


def upgrade_value(field_id: str, value: Any) -> Any:
    """``value`` as it is shown now, for a field whose shape or options changed. Other fields: unchanged."""

    if field_id == SCOPES_ID:
        return upgrade_scopes(value)
    if field_id == INSTRUMENTS_ID:
        return upgrade_instruments(value)
    if field_id == PROCESS_ID:
        return upgrade_process(value)
    if str(field_id).startswith("entity:"):
        return upgrade_entity_value(value)
    return value


def blank_value(field_id: str) -> Any:
    """What a new row holds until the reviewer fills it in."""

    if field_id.startswith("entity:"):
        return {"name": "", "facilities": [], "equity_share_pct": None, "financial_control": None,
                "included": None}
    if field_id.startswith("gwp:"):
        return {"set": "", "horizon": ""}
    return {"database": ""}


# --- value validation -------------------------------------------------------------------

def _fail(field: Mapping[str, Any], problem: str) -> MethodologyInvalid:
    return MethodologyInvalid(f"'{field['label']}': {problem}")


def _text(field: Mapping[str, Any], value: Any, *, required: bool = False, limit: int = MAX_TEXT,
          name: str = "the value") -> str:
    if not isinstance(value, str):
        raise _fail(field, f"{name} must be text.")
    if "\x00" in value:
        raise _fail(field, f"{name} can't contain a null character.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise _fail(field, f"{name} contains a character that can't be saved.") from None
    clean = value.strip()
    if required and not clean:
        raise _fail(field, f"{name} can't be blank.")
    if len(clean) > limit:
        raise _fail(field, f"{name} is too long (at most {limit} characters).")
    return clean


def _text_with_link(field: Mapping[str, Any], value: Any) -> dict[str, str]:
    """``{"text", "url"}``: the text as any free text, the link blank or an http or https address (never javascript:,
    data: or the like), without spaces, at most ``MAX_URL`` characters. ``url`` may be left out (no link)."""

    if not isinstance(value, dict) or "text" not in value or not set(value) <= {"text", "url"}:
        raise _fail(field, "the value must be an object with text, and optionally url.")
    text = _text(field, value["text"])
    url = _text(field, value.get("url", ""), limit=MAX_URL, name="the link")
    if url:
        bad = _fail(field, "the link must be a web address starting with http:// or https://.")
        # no spaces, control characters or invisible format characters (Cf, Zs: a right-to-left override and the like)
        if any(c.isspace() or ord(c) < 32 or ord(c) == 127 or unicodedata.category(c) in ("Cf", "Zs") for c in url):
            raise bad
        try:
            parts = urlsplit(url)
            host = parts.hostname
        except ValueError:  # "http://[::1" and the like
            raise bad from None
        if parts.scheme.lower() not in ("http", "https") or not host:
            raise bad
    return {"text": text, "url": url}


def _only(field: Mapping[str, Any], value: Any, keys: tuple[str, ...]) -> Mapping[str, Any]:
    if not isinstance(value, dict) or set(value) != set(keys):
        raise _fail(field, "the value must be an object with exactly " + ", ".join(keys) + ".")
    return value


def _percent(field: Mapping[str, Any], value: Any, name: str, *, optional: bool = False) -> int | float | None:
    """A number from 0 to 100; ``None`` (not stated) only where the percentage is optional."""

    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 100:
        raise _fail(field, f"{name} must be a number from 0 to 100" + (", or left blank." if optional else "."))
    return value


_ISO_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def parse_iso_date(text: Any) -> date | None:
    """A real calendar date written YYYY-MM-DD (ASCII digits only), or None."""

    if not isinstance(text, str) or not _ISO_DATE.match(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


PERIOD_BASES = ("Calendar year", "Fiscal year", "Not stated")


def year_start_for(end: date) -> date:
    """The first day of the twelve months that finish on ``end``: the day after the same date a year
    earlier (2024-12-31 gives 2024-01-01; 2025-06-30 gives 2024-07-01)."""

    nxt = end + timedelta(days=1)
    try:
        return nxt.replace(year=nxt.year - 1)
    except ValueError:  # the day after a 28 February in a leap year is 29 February, which the year before lacks
        return date(nxt.year - 1, 3, 1)


def period_basis(start: date, end: date) -> str:
    """What the two dates make of the period: a calendar year (1 January to 31 December), a fiscal
    year (twelve months that are not the calendar year) or not stated (any other length)."""

    if start.year == end.year and (start.month, start.day) == (1, 1) and (end.month, end.day) == (12, 31):
        return PERIOD_BASES[0]
    return PERIOD_BASES[1] if start == year_start_for(end) else PERIOD_BASES[2]


IMPLIED_FROM_TITLE = "calendar year, year from title"


def _date_range(field: Mapping[str, Any], value: Any) -> dict[str, Any]:
    """Start and end dates. ``start_implied`` / ``end_implied`` (true only) mark a date the report does not print;
    ``implied_from`` says how both were worked out (only ``IMPLIED_FROM_TITLE``). ``basis`` is one of PERIOD_BASES:
    the one the caller gives when it is valid (Claude's, from the quote's own words: "fiscal year" gives Fiscal
    year), else worked out from the two dates, so a reviewer's edit of two dates always gets a fresh basis."""

    if (not isinstance(value, dict) or not {"start", "end"} <= set(value)
            or not set(value) <= {"start", "end", "start_implied", "end_implied", "implied_from", "basis"}):
        raise _fail(field, "enter both a start date and an end date, written YYYY-MM-DD.")
    start, end = parse_iso_date(value["start"]), parse_iso_date(value["end"])
    if start is None:
        raise _fail(field, "the start date is not a real date. Write it as YYYY-MM-DD, for example 2025-01-01.")
    if end is None:
        raise _fail(field, "the end date is not a real date. Write it as YYYY-MM-DD, for example 2025-12-31.")
    if end < start:
        raise _fail(field, "the end date can't be before the start date.")
    out: dict[str, Any] = {"start": start.isoformat(), "end": end.isoformat()}
    for key in ("start_implied", "end_implied"):
        flag = value.get(key, False)
        if not isinstance(flag, bool):
            raise _fail(field, "an implied flag must be true or false.")
        if flag:
            out[key] = True
    if "implied_from" in value:
        if value["implied_from"] != IMPLIED_FROM_TITLE:
            raise _fail(field, "the implied-from note is not one this page writes.")
        out["implied_from"] = IMPLIED_FROM_TITLE
    given = value.get("basis")
    out["basis"] = given if given in PERIOD_BASES else period_basis(start, end)
    return out


def _entry_list(field: Mapping[str, Any], value: Any) -> list[dict[str, str]]:
    """Entries of {source_type, method}: one per source type (compared ignoring case and spacing)."""

    if not isinstance(value, list) or len(value) > MAX_ENTRIES:
        raise _fail(field, f"enter a list of at most {MAX_ENTRIES} entries.")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in value:
        data = _only(field, entry, ("source_type", "method"))
        source = _text(field, data["source_type"], required=True, limit=MAX_SOURCE_TYPE, name="the source type")
        key = " ".join(source.casefold().split())
        if key in seen:
            raise _fail(field, f"'{source}' appears twice. Keep one entry per source type.")
        seen.add(key)
        out.append({"source_type": source,
                    "method": _text(field, data["method"], required=True, limit=MAX_METHOD, name="the method")})
    return out


def _multiselect(field: Mapping[str, Any], value: Any) -> list[dict[str, str]]:
    """Selected options, each with the company's own wording (may be blank). A field with free
    additions also takes options that are not in its list. "None" stands alone."""

    allowed: list[str] = field["allowed"]
    free = bool(field.get("free"))
    if not isinstance(value, list) or len(value) > len(allowed) + (MAX_FREE_OPTIONS if free else 0):
        raise _fail(field, "choose from the listed options" + (f", and add at most {MAX_FREE_OPTIONS} of your own." if free else "."))
    by_key = {" ".join(a.casefold().split()): a for a in allowed}
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    extra = 0
    for entry in value:
        data = _only(field, entry, ("option", "wording"))
        option = _text(field, data["option"], required=True, limit=MAX_OPTION, name="the option")
        key = " ".join(option.casefold().split())
        if key in by_key:
            option = by_key[key]
            if option == "Other" and not str(data["wording"]).strip():
                raise _fail(field, "write the company's own words for 'Other' (what are the source records?).")
        elif free:
            alone = next((o for o in STANDALONE_OPTIONS if o.casefold() == key), None)
            if alone:  # a listed answer where the field has it, never a free option
                raise _fail(field, f"'{alone}' can't be added as an option of your own.")
            extra += 1
            if extra > MAX_FREE_OPTIONS:
                raise _fail(field, f"add at most {MAX_FREE_OPTIONS} options of your own.")
        else:
            raise _fail(field, "choose options from the list: " + ", ".join(allowed) + ".")
        if key in seen:
            raise _fail(field, f"'{option}' is chosen twice.")
        seen.add(key)
        out.append({"option": option, "wording": _text(field, data["wording"], limit=MAX_WORDING,
                                                          name="the company's wording")})
    standalone = [a for a in STANDALONE_OPTIONS if a in allowed]
    if not out:  # a decision needs an option: "None" / "Not stated" is the explicit empty answer where the field has it
        raise _fail(field, "choose at least one option" + (f", or {standalone[0]} if " + (
            "there are none." if standalone[0] == "None" else "the document does not say.") if standalone else
            ", or reject this row if the company has none."))
    if len(out) > 1 and any(o["option"] in STANDALONE_OPTIONS for o in out):
        alone = next(o["option"] for o in out if o["option"] in STANDALONE_OPTIONS)
        raise _fail(field, f"'{alone}' can't be chosen together with other options.")
    return out


def period_end_year(engagement: Mapping[str, Any] | None) -> int:
    """The latest base year: the year the engagement's reporting period ends, else the current year."""

    end = (engagement or {}).get("reporting_period_end")
    parsed = end if isinstance(end, date) else parse_iso_date(str(end)[:10]) if end else None
    return parsed.year if parsed is not None else datetime.now(UTC).year


def _year(field: Mapping[str, Any], value: Any, max_year: int) -> int:
    """A year as a whole number, 1990 to ``max_year`` (the reporting period's end year). A four-digit string is read as
    its number; anything else (blank, a decimal, a date, text) is refused."""

    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}", value.strip()):
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail(field, "enter a year as four digits, for example 2019.")
    if value < MIN_BASE_YEAR:
        raise _fail(field, f"the year can't be before {MIN_BASE_YEAR}.")
    if value > max_year:
        raise _fail(field, f"the year can't be after {max_year}, the year the reporting period ends.")
    return value


def _scopes(field: Mapping[str, Any], value: Any, restoring: bool) -> list[dict[str, str]]:
    """Scopes covered: the three options. A stored "Scope 2" is read as both Scope 2 options; "Scope 3" and
    "Not stated" are refused on a new save (they are not options any more) but kept when a Revert restores them."""

    value = upgrade_scopes(value)
    if not restoring and isinstance(value, list):
        old = next((e.get("option") for e in value if isinstance(e, dict) and e.get("option") in LEGACY_SCOPE_OPTIONS), None)
        if old is not None:
            raise _fail(field, f"'{old}' can't be chosen. Sustentra calculates Scope 1 and Scope 2, so choose from "
                               + ", ".join(SCOPE_OPTIONS) + ".")
    allowed = [*SCOPE_OPTIONS, *(o for o in LEGACY_SCOPE_OPTIONS if o != "Scope 2")] if restoring else list(SCOPE_OPTIONS)
    return _multiselect({**field, "allowed": allowed}, value)


def validate_value(field: Mapping[str, Any], value: Any, *, restoring: bool = False,
                   max_year: int | None = None) -> Any:
    """The value cleaned for its field, or MethodologyInvalid with a sentence. ``restoring``: a Revert putting back an
    earlier decision, which may hold what a new save no longer may (a stored Scope 3). ``max_year``: the latest base
    year (``period_end_year``), the current year when not given."""

    kind = field["kind"]
    if field["field_id"] == SCOPES_ID:
        return _scopes(field, value, restoring)
    if kind == "year":
        return _year(field, value, max_year if max_year is not None else datetime.now(UTC).year)
    if field["field_id"] == INSTRUMENTS_ID:
        value = upgrade_instruments(value)  # saved as a list before it was text: Accept and Revert of an old value work
    if kind == "multiselect":
        return _multiselect(field, value)
    if kind == "entry_list":
        return _entry_list(field, value)
    if kind == "date_range":
        return _date_range(field, value)
    if field["field_id"] == PROCESS_ID:
        return _text_with_link(field, upgrade_process(value))
    if kind == "text":
        return _text(field, value)
    if kind == "enum":
        if not isinstance(value, str) or value not in field["allowed"]:
            raise _fail(field, "choose one of " + ", ".join(field["allowed"]) + ".")
        return value
    if kind == "gwp":
        if not isinstance(value, dict) or not {"set", "horizon"} <= set(value) or not set(value) <= {"set", "horizon", "applies_to"}:
            raise _fail(field, "the value must be an object with set and horizon, and optionally applies_to.")
        if value["set"] not in GWP_SETS or value["horizon"] not in GWP_HORIZONS:
            raise _fail(field, f"the set must be one of {', '.join(GWP_SETS)} and the horizon one of "
                               f"{', '.join(GWP_HORIZONS)}.")
        out = {"set": value["set"], "horizon": value["horizon"]}
        note = _text(field, value.get("applies_to", ""), limit=MAX_APPLIES_TO, name="the use note")
        if note:  # left out when blank, so a value without one keeps the shape it always had
            out["applies_to"] = note
        return out
    if kind == "factor":
        has_source = isinstance(value, dict) and "source_id" in value
        # A value stored before the Year column was dropped still carries an ``edition``: accepted, then ignored.
        legacy = isinstance(value, dict) and "edition" in value
        data = _only(field, value, ("database", *(("edition",) if legacy else ()), *(("source_id",) if has_source else ())))
        if legacy and not isinstance(data["edition"], str):
            raise _fail(field, "the edition must be text.")
        database = data["database"]
        filled = False
        if (has_source and data["source_id"] in EF_SOURCE_IDS and (database is None or (isinstance(database, str) and not database.strip()))):
            # PRO-115: choosing a listed source names the database too (the catalog's own name), so a row whose
            # database was left blank saves instead of failing with "the database can't be blank".
            from backend.app.services import ef_source  # late: ef_source imports the loader, not this module

            database = ef_source.label_of(data["source_id"])
            filled = True
        out = {"database": _text(field, database, required=True, limit=200, name="the database")}
        if legacy and not filled:  # a catalog name already says its edition
            # No part keeps the edition, but the year the company gave is part of its words for the source ("EPA Hub"
            # + "2024" is Hub 2024): it is joined to the name, so an older suggestion or edit still names the same
            # source when it is accepted. Left out when the name holds it already or the name would get too long.
            edition = " ".join(data["edition"].split())
            joined = f"{out['database']} {edition}"
            if edition and edition.lower() not in out["database"].lower() and len(joined) <= 200:
                out["database"] = joined
        if has_source and data["source_id"] is not None:  # left out when blank, so a value keeps the shape it had
            if data["source_id"] not in EF_SOURCE_IDS:
                raise _fail(field, "the emission factor source must be one of " + ", ".join(EF_SOURCE_IDS) + ".")
            out["source_id"] = data["source_id"]
        return out
    if kind == "entity":
        value = upgrade_entity_value(value)
        keys: tuple[str, ...] = ("name", "facilities", "equity_share_pct", "financial_control", "included")
        if isinstance(value, dict) and "control_quoted" in value:
            keys = (*keys, "control_quoted")
        data = _only(field, value, keys)
        facilities = data["facilities"]
        if not isinstance(facilities, list) or len(facilities) > MAX_FACILITIES:
            raise _fail(field, f"facilities must be a list of at most {MAX_FACILITIES} names.")
        if data["included"] is not None and data["included"] not in YES_NO:
            raise _fail(field, "included must be Yes or No, or left blank when the document does not say.")
        if data.get("control_quoted") is not None and data["control_quoted"] not in YES_NO:
            raise _fail(field, "operational control must be Yes or No, or left out when the document does not quote it.")
        entity = {
            "name": _text(field, data["name"], required=True, limit=200, name="the name"),
            "facilities": [_text(field, f, required=True, limit=MAX_FACILITY, name="a facility name") for f in facilities],
            # Both percentages are optional: null means the document does not give it.
            "equity_share_pct": _percent(field, data["equity_share_pct"], "equity share", optional=True),
            "financial_control": _percent(field, data["financial_control"], "financial control", optional=True),
            "included": data["included"],
        }
        if data.get("control_quoted") is not None:  # only when quoted, so a value keeps the shape it always had
            entity["control_quoted"] = data["control_quoted"]
        return entity
    raise AssertionError(f"unknown field kind {kind}")  # pragma: no cover


# --- records and actions ------------------------------------------------------------------

_by = review_field.by


def new_record(field_id: str) -> dict[str, Any]:
    """A field with nothing suggested and nothing decided."""

    return {"field_id": field_id, "suggestion": None, "decision": None, "history": []}


def new_row(field_id: str, actor: Actor, now: datetime) -> dict[str, Any]:
    """A row the reviewer added: a pending decision holding its blank value."""

    record = new_record(field_id)
    record["user_added"] = True
    record["decision"] = {"status": PENDING, "value": blank_value(field_id), "by": _by(actor), "at": stamp(now)}
    record["history"] = [{"at": stamp(now), "by": _by(actor), "action": "add_row"}]
    return record


status_of = review_field.status_of


def is_entity_row(field_id: str) -> bool:
    """An entity row. PRO-4: the page draws none, so no route may accept one (nobody would see the percentage). A row
    accepted before still carries its equity % (``consolidation_basis.carried_share``)."""

    return field_id.startswith("entity:")


def is_hidden_waiting(field_id: str, record: Mapping[str, Any]) -> bool:
    """An entity row not decided yet (or edited): it can never be accepted now, so nothing lists it as waiting."""

    return is_entity_row(field_id) and status_of(record) in (PENDING, EDITED)


def _validator(field: Mapping[str, Any], max_year: int | None = None, restoring: bool = False) -> Any:
    return lambda value: validate_value(field, value, restoring=restoring, max_year=max_year)


def _note_trim(before: Mapping[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Mark a record whose oldest history events were dropped to make room (the 50-event cap or the 32 KB limit), so
    the box history does not guess where its first kept event started. Additive, never shown in ``public``."""

    if len(after.get("history") or []) < len(before.get("history") or []) + 1:
        after["history_trimmed"] = True
    return after


def accept(record: Mapping[str, Any], field: Mapping[str, Any], actor: Actor, now: datetime,
           max_year: int | None = None, box: str | None = None) -> dict[str, Any]:
    """Take the suggestion's value, or the value already set on the field. An ``edited`` field is accepted again here
    (MVP-436, Claire 9 Dec): its edited value stays and the decision is ``accepted`` with ``edited: true``, the marker.
    ``box``: the whole-box Accept that made it, written on the history event."""

    original = record
    if field["field_id"] == SCOPES_ID and isinstance(record.get("suggestion"), Mapping):
        # An older read may have suggested Scope 3 or Not stated, which are not options now: Accept takes the rest of the
        # suggestion (a person's own save still refuses them), and with nothing left there is nothing to accept.
        suggestion = dict(record["suggestion"])
        value = upgrade_scopes(suggestion.get("value"))
        if isinstance(value, list):
            kept = [e for e in value if not (isinstance(e, dict) and e.get("option") in LEGACY_SCOPE_OPTIONS)]
            record = {**record, "suggestion": {**suggestion, "value": kept} if kept else None}
    accepted = _note_trim(record, review_field.accept(record, field["label"], _validator(field, max_year), actor, now,
                                                      event_extra={"box": box} if box else None, reaccept_edited=True))
    if record is not original:  # only the decision was trimmed: the suggestion stays as the AI wrote it, with its evidence
        accepted["suggestion"] = copy.deepcopy(original["suggestion"])
    return accepted


def edit(record: Mapping[str, Any], field: Mapping[str, Any], value: Any, actor: Actor,
         now: datetime, max_year: int | None = None) -> dict[str, Any]:
    """Save the reviewer's value. It is ``edited``, which waits for Accept: it reaches no calculation and no
    Verification page until accepted again (``edited: true`` stays on the decision after that)."""

    value = _carry_edition(record, field, value)
    return _note_trim(record, review_field.edit(record, _validator(field, max_year), value, actor, now,
                                                extra={"edited": True}, event_extra=_replaced_value(record)))


def _replaced_value(record: Mapping[str, Any]) -> dict[str, Any] | None:
    """``{"from": value}``, the value an edit replaces, for its history event (PRO-199, the activity log's "old → new"):
    the decision's, else the suggestion's. None where there is none (nothing decided or suggested, or after a Set aside),
    where the move before already says it (``activity_changes`` reads it from there, so the record does not hold it
    twice), and for a value too large to keep again."""

    decision, suggestion = record.get("decision"), record.get("suggestion")
    if decision:
        value = decision.get("value")
    else:
        value = suggestion.get("value") if isinstance(suggestion, Mapping) else None
    moves = [m for m in record.get("history") or [] if m.get("action") in ("edit", "accept", "revert", "reject")]
    before = moves[-1] if moves else {}
    said = before.get("action") == "edit" or before.get("restored") == "previous"
    if value is None or (said and before.get("to") == value):
        return None
    return {"from": value} if workpaper_item_service.payload_size({"from": value}) <= MAX_FROM_BYTES else None


def _carry_edition(record: Mapping[str, Any], field: Mapping[str, Any], value: Any) -> Any:
    """The Year column is gone, so a client no longer sends ``edition``. A factor row decided earlier with an edition
    keeps its year when it is saved again without one: the stored edition is carried into the value (it is then joined
    to the words by ``validate_value``), when that is what keeps the row naming its source. The year is not carried
    onto words that name a source by themselves ("DESNZ"), nor where it would make no source of them."""

    if field.get("kind") != "factor" or not isinstance(value, dict) or "edition" in value:
        return value
    edition = None
    # the decided value first, else the AI's suggestion the reviewer is editing before any decision
    for held in ((record.get("decision") or {}).get("value"), (record.get("suggestion") or {}).get("value")):
        if isinstance(held, dict) and isinstance(held.get("edition"), str) and held["edition"].strip():
            edition = held["edition"]
            break
    database = value.get("database")
    if not isinstance(edition, str) or not edition.strip() or not isinstance(database, str):
        return value
    from backend.app.services import ef_source  # late: ef_source imports the loader, not this module

    if ef_source.normalise(database) is None and ef_source.normalise(database, edition) is not None:
        return {**value, "edition": edition}
    return value


def reject(record: Mapping[str, Any], field: Mapping[str, Any], reason: Any, actor: Actor,
           now: datetime) -> dict[str, Any]:
    return _note_trim(record, review_field.reject(record, field["label"], reason, actor, now))


def revert(record: Mapping[str, Any], field: Mapping[str, Any], actor: Actor, now: datetime,
           max_year: int | None = None) -> dict[str, Any]:
    """Go back to the PREVIOUS value (see the module docstring). When the previous decision was saved but cannot be
    restored (it no longer validates, is not a decision, or was too large to keep) the revert is refused with 409:
    it never quietly falls back to the detected value or to empty. An earlier value that a new save no longer allows
    (a stored Scope 3, a list of instrument types, which reads as text) is restored all the same."""

    return _note_trim(record, review_field.revert(record, field["label"], _validator(field, max_year, restoring=True),
                                                  lambda: blank_value(field["field_id"]), actor, now))


def remove(record: Mapping[str, Any], field: Mapping[str, Any], actor: Actor, now: datetime) -> dict[str, Any]:
    """Mark a reviewer-added row removed. Rows that come from the report can only be rejected."""

    if not record.get("user_added"):
        raise MethodologyConflict(
            f"'{field['label']}' comes from the report, so it can't be removed. Reject it instead.")
    out = copy.deepcopy(dict(record))
    out["removed"] = True
    out["history"] = review_field.fit([*record.get("history", []), {"at": stamp(now), "by": _by(actor), "action": "remove_row"}],
                          out)
    return out


# Which of the prefill's calls (``methodology_prefill.PART_OUTPUTS``) finds the rows of each group.
ROW_GROUP_PART = {"entities": "boundary", "factor:scope1": "factors", "factor:scope2": "factors", "gwp": "factors"}


def group_of_row(field_id: str) -> str | None:
    """The row group a row id belongs to (``factor:scope1:ab12...`` is ``factor:scope1``), None for a fixed field."""

    match = _ROW_ID.match(field_id)
    return next((g for g, spec in ROW_GROUPS.items() if spec[0] == match.group(1)), None) if match else None


def untouched_suggestion(record: Mapping[str, Any]) -> bool:
    """A row only a read made and nobody has touched: not added by a reviewer, no decision (not even a pending
    one), no history of any reviewer action, no earlier decision to revert to. Only such a row may be replaced
    by a later read."""

    return not (record.get("user_added") or record.get("removed") or record.get("decision")
                or record.get("history") or record.get("value_history") or record.get("previous_lost"))


def replaced_by_read(record: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """The row marked removed, because a later read no longer suggests it (never deleted, like any removed row)."""

    out = copy.deepcopy(dict(record))
    out["removed"] = True
    out["replaced_by_read"] = stamp(now)
    return out


def with_suggestion(record: Mapping[str, Any], field: Mapping[str, Any], suggestion: Mapping[str, Any]
                    ) -> dict[str, Any]:
    """The record with a proposal on it: only ``suggestion`` changes (its value is validated and
    cleaned); the decision and history stay as they are."""

    out = copy.deepcopy(dict(record))
    out["suggestion"] = bound_suggestion(field, suggestion)
    return out


def _clip(value: Any, limit: int) -> str | None:
    """Text cut to ``limit`` characters, without null characters or lone surrogates."""

    if not isinstance(value, str):
        return None
    return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")[:limit]


def _bound_reference(reference: Any) -> Any:
    if isinstance(reference, Mapping):
        kept: dict[str, Any] = {k: _clip(reference[k], MAX_SOURCE_REFERENCE_TEXT)
                                for k in _SOURCE_REFERENCE_TEXT if isinstance(reference.get(k), str)}
        page = reference.get("page_number")
        if isinstance(page, int) and not isinstance(page, bool):
            kept["page_number"] = page
        return kept
    return _clip(reference, MAX_SOURCE_REFERENCE_TEXT)


def _bound_evidence(items: list[Any]) -> list[dict[str, Any]]:
    """The quote behind each entry or option of a list suggestion: label, quote and where it was read."""

    out: list[dict[str, Any]] = []
    for item in items[:MAX_EVIDENCE]:
        if not isinstance(item, Mapping):
            continue
        raw_quote = item.get("quote")
        entry: dict[str, Any] = {"label": _clip(item.get("label"), 100) or "",
                                 "quote": _clip(raw_quote, MAX_EVIDENCE_QUOTE) or "",
                                 "document_id": _clip(item.get("document_id"), 100) or "",
                                 "file_name": _clip(item.get("file_name"), 255) or ""}
        if isinstance(raw_quote, str) and len(raw_quote) > MAX_EVIDENCE_QUOTE:
            entry["quote_truncated"] = True
        if isinstance(item.get("reason"), str) and item["reason"].strip():
            entry["reason"] = _clip(item["reason"], 240)
        reference = item.get("source_reference")
        if isinstance(reference, Mapping):  # only where it was read: page, sheet, cell (no snippet or box)
            kept: dict[str, Any] = {k: _clip(reference[k], 100) for k in ("sheet_name", "cell_or_range")
                                    if isinstance(reference.get(k), str)}
            page = reference.get("page_number")
            if isinstance(page, int) and not isinstance(page, bool):
                kept["page_number"] = page
            entry["source_reference"] = kept
        elif isinstance(reference, str):
            entry["source_reference"] = _clip(reference, 100)
        out.append(entry)
    return out


def _bound_conflict(answer: Mapping[str, Any]) -> dict[str, Any]:
    """Another answer for the field, as stored with the suggestion: its value as text, quote, document and page."""

    value = answer.get("value")
    page, part = answer.get("page"), answer.get("part")
    return {"value": _clip(value if isinstance(value, str) else json.dumps(value, default=str), 200) or "",
            "quote": _clip(answer.get("quote"), MAX_EVIDENCE_QUOTE) or "",
            "document_id": _clip(answer.get("document_id"), 100) or "",
            "file_name": _clip(answer.get("file_name"), 255) or "",
            "page": page if isinstance(page, int) and not isinstance(page, bool) else None,
            "part": part if isinstance(part, int) and not isinstance(part, bool) else None}


def bound_suggestion(field: Mapping[str, Any], suggestion: Mapping[str, Any]) -> dict[str, Any]:
    """The suggestion with a validated value and every other part bounded: the quote is cut to
    MAX_QUOTE characters (``quote_truncated: true``), the other texts to their limits, the
    source reference to the contract's plain keys, and unknown keys are dropped. MethodologyInvalid
    if the result is still over MAX_SUGGESTION_BYTES."""

    out: dict[str, Any] = {"value": validate_value(field, suggestion["value"])}
    for key, limit in _SUGGESTION_TEXT.items():
        if key in suggestion:
            raw = suggestion[key]
            out[key] = _clip(raw, limit)
            if key == "quote" and isinstance(raw, str) and len(raw) > limit:
                out["quote_truncated"] = True
    if "source_reference" in suggestion:
        out["source_reference"] = _bound_reference(suggestion["source_reference"])
    documents = suggestion.get("documents")
    if isinstance(documents, list):
        # A suggestion made from what the engagement knows (``methodology_known``): the documents it came from.
        out["documents"] = [{"document_id": _clip(d.get("document_id"), 100) or "", "file_name": _clip(d.get("file_name"), 255) or ""}
                            for d in documents[:5] if isinstance(d, Mapping)]
        total = suggestion.get("documents_total")
        out["documents_total"] = total if isinstance(total, int) and not isinstance(total, bool) else len(out["documents"])
    conflicts = suggestion.get("conflicts")
    if suggestion.get("conflicting") and isinstance(conflicts, list) and conflicts:
        # Another part of the documents states a different answer (MVP-237): kept with its quote and page.
        out["conflicting"] = True
        out["conflict_note"] = _clip(suggestion.get("conflict_note"), 500) or ""
        out["conflicts"] = [_bound_conflict(c) for c in conflicts[:5] if isinstance(c, Mapping)]
    evidence = suggestion.get("evidence")
    if isinstance(evidence, list) and isinstance(out["value"], list):
        kept_evidence = _bound_evidence(evidence)
        entries: list[Any] = out["value"]
        total = len(entries)
        del entries[len(kept_evidence):]  # an entry without a quote is never kept
        del kept_evidence[len(entries):]
        while kept_evidence and payload_size({"e": kept_evidence}) > MAX_EVIDENCE_BYTES:
            kept_evidence.pop()  # the last entry goes with its quote
            entries.pop()
        if not entries and total:
            raise MethodologyInvalid(f"The suggestion for '{field['label']}' is too long to record.")
        out["evidence"] = kept_evidence
        if len(entries) < total:
            out["entries_omitted"] = total - len(entries)
    elif isinstance(evidence, list) and isinstance(out["value"], dict):
        out["evidence"] = _bound_evidence(evidence)  # a value made from two quotes (a period from its wording and its title)
    if payload_size({k: v for k, v in out.items() if k != "evidence"}) > MAX_SUGGESTION_BYTES:
        raise MethodologyInvalid(f"The suggestion for '{field['label']}' is too long to record.")
    return out


async def save_suggestion(db: AsyncSession, *, org_id: uuid.UUID, engagement_id: uuid.UUID, field_id: str,
                          suggestion: Mapping[str, Any], user_id: uuid.UUID | None) -> dict[str, Any] | None:
    """Put a proposal on a field's stored record under a row lock, so it cannot overwrite a
    reviewer's concurrent decision. A fixed field gets its row if it has none. None when the
    field does not exist (an unknown id, or a row that is missing or removed). Raises
    MethodologyInvalid for a value the field does not allow."""

    field = catalog_field(field_id) or row_field(field_id)
    if field is None:
        return None
    if catalog_field(field_id) is not None:
        await workpaper_item_service.insert_item(
            db, org_id=org_id, engagement_id=engagement_id, kind=KIND, item_key=field_id,
            payload=new_record(field_id), user_id=user_id)
    found = await workpaper_item_service.get_items(db, engagement_id, KIND, [field_id], for_update=True)
    if not found or found[0]["payload"].get("removed"):
        return None
    updated = with_suggestion(found[0]["payload"], field, suggestion)
    history = updated.get("history") or []
    for i, event in enumerate(history):  # replaced values give way, oldest first; no event is dropped for a proposal
        if payload_size(updated) <= MAX_PAYLOAD_BYTES:
            break
        history[i] = {k: v for k, v in event.items() if k != "from"}
    if payload_size(updated) > MAX_PAYLOAD_BYTES:
        raise MethodologyInvalid(f"The suggestion for '{field['label']}' is too long to record.")
    row = await workpaper_item_service.update_payload(db, engagement_id, KIND, field_id, updated, user_id)
    return row["payload"]


# --- page state: the prefill marker and the optional rows a reviewer revealed ---------------------

META_KEY = "meta:state"  # one extra item per engagement, never a field: {prefill_ran_at, revealed}
NOT_CHECKED, NOT_DETECTED, HAS_VALUE = "not_checked", "not_detected", "has_value"


# The fields the page had when prefill first shipped. A prefill recorded before it stored which fields
# it covered is taken to have covered these and no others, so a row added later reads "Not checked yet".
LEGACY_PREFILL_COVERED = frozenset({
    "reporting_period", "consolidation_approach",
    *(f"category:scope1:{k}" for k in ("stationary", "mobile", "process", "fugitive")),
    *(f"category:{b}:{k}" for b in ("location", "market") for k in ("electricity", "heating", "steam", "cooling")),
    "category:biogenic:direct", "category:biogenic:indirect",
    "exclusion:boundary", "exclusion:inventory", "exclusion:materiality",
    "gwp", "calculation:approach", "calculation:process",
})


def new_meta() -> dict[str, Any]:
    return {"prefill_ran_at": None, "prefill_covered": [], "prefill_fingerprint": None, "revealed": []}


def has_value(record: Mapping[str, Any]) -> bool:
    """Something is on the row: a suggestion, or a decision that carries a value or a verdict
    (a reverted field is back to nothing)."""

    if record.get("suggestion"):
        return True
    decision = record.get("decision")
    if not decision:
        return False
    return bool(decision["status"] != PENDING or decision.get("value") is not None)


def display_state(record: Mapping[str, Any], meta: Mapping[str, Any]) -> str:
    """not_checked (no prefill has finished, nothing on the row), not_detected (a prefill
    finished and found nothing, no decision), or has_value."""

    if has_value(record):
        return HAS_VALUE
    if not meta.get("prefill_ran_at"):
        return NOT_CHECKED
    covered = meta.get("prefill_covered")
    covered_ids = set(covered) if covered else LEGACY_PREFILL_COVERED  # a run that did not look at this field says nothing
    return NOT_DETECTED if record.get("field_id") in covered_ids else NOT_CHECKED


def covered_scopes(records: Mapping[str, Mapping[str, Any]]) -> list[str] | None:
    """The scope options Scopes covered holds now, or None when it holds nothing (ruling Q6): the reviewer's accepted
    value, else (while undecided) the AI's suggestion. An edited value waits for Accept and counts as nothing (Claire,
    9 Dec); a rejected field, or one with no suggestion, has no value.
    A stored "Scope 2" counts as both Scope 2 options."""

    record = records.get(SCOPES_ID)
    if not record:
        return None
    decision = record.get("decision")
    status = decision.get("status") if decision else None
    if status == ACCEPTED:
        value = decision.get("value") if decision else None
    elif status in (None, PENDING):
        value = (decision or {}).get("value") or (record.get("suggestion") or {}).get("value")
    else:
        return None
    value = upgrade_scopes(value)
    options = [e["option"] for e in value if isinstance(e, dict) and e.get("option") in SCOPE_OPTIONS] \
        if isinstance(value, list) else []
    return options or None  # a value naming no current scope (Not stated, Scope 3 alone) is no value


def box_shown(box: str, records: Mapping[str, Mapping[str, Any]]) -> bool:
    """Whether a box is on the page. Only the three scope boxes can be hidden (sheet rows 11 to 13, column F): each is
    shown when Scopes covered includes its scope; with no value in Scopes covered at all, all three show (ruling Q6)."""

    wanted = SCOPE_BOX_OPTION.get(box)
    if wanted is None:
        return True
    options = covered_scopes(records)
    return options is None or wanted in options


def page_boxes(records: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The boxes of the page in the sheet's order: ``{box, label, field_ids, row_groups, shown, notes_key}``.
    ``field_ids`` are the fixed fields in the sheet's row order; ``row_groups`` the groups whose rows sit in the box
    (their rows come in ``fields`` with the box on their definition). ``notes_key`` is the ``target_key`` of a
    ``methodology_section`` note on the box (the box id, which is the group id where a box is a group)."""

    return [{"box": box, "label": label, "field_ids": list(BOX_FIELDS[box]),
             "row_groups": [name for name in ROW_GROUPS if ROW_GROUP_BOX[name] == box],
             "shown": box_shown(box, records), "notes_key": box, "request_key": f"{BOX_REQUEST_PREFIX}{box}"}
            for box, label in BOXES]


def is_legacy_box_request_key(key: Any) -> bool:
    """``box:factors``: a request filed on the old combined Emission factors box. It may be read and reopened, never
    made again."""

    return key == BOX_REQUEST_PREFIX + LEGACY_BOX


def box_of_request_key(key: Any) -> str | None:
    """The box a request's ``fieldKey`` names (``box:gwp`` is ``gwp``), None when it is not a box key or names no box."""

    if not isinstance(key, str) or not key.startswith(BOX_REQUEST_PREFIX):
        return None
    box = key[len(BOX_REQUEST_PREFIX):]
    return box if box in BOX_LABELS else None


def box_of_row(field_id: str) -> str | None:
    """The box a reviewer-added or read row sits in (a Scope 1 factor source row is in ``factors_scope1``), None for a fixed field."""

    group = group_of_row(field_id)
    return ROW_GROUP_BOX[group] if group else None


def box_of_field(field_id: str) -> str | None:
    """The box of any field id, fixed or row."""

    return _BOX_OF.get(field_id) or box_of_row(field_id)


def is_shown(field: Mapping[str, Any], record: Mapping[str, Any], meta: Mapping[str, Any],
             records: Mapping[str, Mapping[str, Any]] | None = None) -> bool:
    """Must-appear rows always show. An optional one shows once it has a value or the reviewer revealed it with
    "Add an item"; one that follows a box (``shown_with_box``) also shows while that box is shown. The seven gases
    are must-appear rows. Whether the box itself is on the page is ``box_shown``: a row inside a hidden box goes
    with the box."""

    if bool(field.get("required", True)) or has_value(record) or field["field_id"] in meta.get("revealed", []):
        return True
    others = records or {}
    follows = field.get("shown_with_box")
    return bool(follows) and box_shown(str(follows), others)


def _without_model(suggestion: Any) -> Any:
    """The stored suggestion keeps the model id for the ledger; no customer sees which model read the document."""

    if not isinstance(suggestion, dict):
        return suggestion
    return {k: v for k, v in suggestion.items() if k != "model"}


_UPGRADED = (SCOPES_ID, INSTRUMENTS_ID, PROCESS_ID)


def _with_accepted(record: Mapping[str, Any]) -> Any:
    """The decision as the API returns it. One accepted before ``accepted`` was kept gets it from the record's own
    history, only where that is certain (PRO-172): an ``accept`` event by the same person at exactly the decision's time,
    and no Revert since (a Revert moves the decision's ``by`` and ``at`` to whoever reverted). Read only: nothing is
    written to the stored record."""

    decision = record.get("decision")
    if not isinstance(decision, Mapping) or decision.get("status") != review_field.ACCEPTED or "accepted" in decision:
        return decision
    by, at = decision.get("by"), decision.get("at")
    if not isinstance(by, Mapping) or not at:
        return decision

    def who(person: Any) -> Any:
        return (person.get("login") or person.get("name")) if isinstance(person, Mapping) else None

    moves = [e for e in record.get("history") or [] if isinstance(e, Mapping)
             and e.get("action") in ("accept", "edit", "reject", "revert")]
    if not moves or moves[-1]["action"] == "revert" or not who(by):
        return decision
    if not any(e["action"] == "accept" and e.get("at") == at and who(e.get("by")) == who(by) for e in moves):
        return decision
    return {**decision, "accepted": {"by": dict(by), "at": at}}


def decided_on(record: Mapping[str, Any]) -> tuple[Any, Any]:
    """Who made the standing decision, and when, as the page says it (PRO-172). An accepted one says its Accept; where
    none was kept and a Revert came last, ``by`` and ``at`` are the reverter's, so neither is given."""

    decision = _with_accepted(record)
    if not isinstance(decision, Mapping):
        return None, None
    if decision.get("status") == review_field.ACCEPTED:
        kept = decision.get("accepted")
        if isinstance(kept, Mapping):
            return kept.get("by"), kept.get("at")
        moves = [e for e in record.get("history") or [] if isinstance(e, Mapping)
                 and e.get("action") in ("accept", "edit", "reject", "revert")]
        if moves and moves[-1]["action"] == "revert":
            return None, None
    return decision.get("by"), decision.get("at")


def public(record: Mapping[str, Any]) -> dict[str, Any]:
    """A stored record as the API returns it."""

    out = {"field_id": record["field_id"], "suggestion": _without_model(record.get("suggestion")),
           "decision": _with_accepted(record),
           # ``from`` is the activity log's own (an edit's old value): not part of this answer
           "history": [{k: v for k, v in e.items() if k != "from"} for e in record.get("history", [])],
           "value_history": record.get("value_history", []),
           "user_added": bool(record.get("user_added"))}
    field_id = str(record["field_id"])
    if field_id.startswith("entity:") or field_id in _UPGRADED:
        # Saved before the shape or the options changed (entity "Included", Scope 2 split, instrument types as text):
        # read as the field is now, in the value of the suggestion, the decision, every earlier decision and every
        # history event. The stored record is not touched.
        for key in ("suggestion", "decision"):
            if isinstance(out[key], dict) and "value" in out[key]:
                out[key] = {**out[key], "value": upgrade_value(field_id, out[key]["value"])}
        out["value_history"] = [{**e, "value": upgrade_value(field_id, e.get("value"))} if isinstance(e, dict) else e
                                for e in out["value_history"]]
        if field_id in _UPGRADED:
            out["history"] = [{**e, "to": upgrade_value(field_id, e["to"])} if isinstance(e, dict) and "to" in e else e
                              for e in out["history"]]
    return out
