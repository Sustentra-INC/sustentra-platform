"""PRO-101: one record per document, with one Accept.

The record is what Claire's "Document review" sheet (rows 11-29) lists in the Record and Reference information boxes:
the fuel, the period or date, the activity quantity (number and unit stored separately), a second quantity, other
values, a description and Reference information (label and value pairs).

Where it lives. The values the read found, and the reviewer's decisions on them, are the existing candidates and review
decisions: the record is built on them, not beside them. What the reviewer changes in the boxes is kept as the draft on
the document's saved decision (kind ``document``, key ``documentRecord``) until Accept. Accept writes the same review
decisions a field-by-field accept writes (``accepted``, or ``edited`` where the reviewer changed the value), so every
reader of reviewed evidence (the recalculation, the Evidence tree, Verification) sees an accepted record as it saw the
accepted fields. Undo accept (and any edit after Accept) takes those decisions back (``retracted``).

PRO-102: each value can carry the highlight location the reviewer gave on the document (the shapes of
``api/added_values``: page box, sheet cell, line), a pair's number and unit each their own. They are kept in the request's
shape (``kind`` ``page`` with ``page`` and ``region``, ``cell`` with ``sheet`` and ``cell``, ``line`` with ``line``) and
become the decisions' ``reviewed_location`` when the record is accepted (``to_place``).

This module is pure: it reads no store and writes none.
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Any
from uuid import uuid4

from backend.app.domain import fuel_units
from backend.app.services.bill_alternate import ALTERNATE_FIELD
from backend.app.services.reviewed_evidence import (
    ELECTRICITY,
    MOBILE,
    REVIEWED,
    STATIONARY,
    resolve_decisions,
    to_number,
)

KEY = "documentRecord"  # on the document's saved decision (kind ``document``)

PERIOD, DATE = "period", "date"
HEAT_CONTENT, CARBON_CONTENT, OTHER_VALUE, OTHER_VALUE_UNIT = "heat_content", "carbon_content", "other_value", "other_value_unit"
VEHICLE_TYPE, MODEL_YEAR, DISTANCE = "vehicle_type", "model_year", "distance"
OTHER_TYPES = (HEAT_CONTENT, CARBON_CONTENT, VEHICLE_TYPE, MODEL_YEAR, DISTANCE, OTHER_VALUE, OTHER_VALUE_UNIT)
NAMED_LABELS = {HEAT_CONTENT: "Heat content (HHV)", CARBON_CONTENT: "Carbon content (CC)", VEHICLE_TYPE: "Vehicle type",
                MODEL_YEAR: "Model year", DISTANCE: "Distance"}
HAS_UNIT = (HEAT_CONTENT, CARBON_CONTENT, DISTANCE, OTHER_VALUE_UNIT)  # a number and a unit; the others hold one value
VALUE_ONLY = (VEHICLE_TYPE, MODEL_YEAR, OTHER_VALUE)
GENERIC_LABELS = {OTHER_VALUE: "Other (value)", OTHER_VALUE_UNIT: "Other (value + unit)"}  # offered in every category
SECOND = "quantity_second"  # the "Add a value" option for the second quantity

MAX_TEXT = 200
MAX_DESCRIPTION = 2000
MAX_OTHER_VALUES = 30
MAX_REFERENCE = 50

# The sheet's "Fields by emission category" table (Document review, rows 42-49), the one place the labels live.
# ``quantity``: the activity quantity's label (its second quantity reads "<label> (second)"); ``also``: a further
# activity quantity the category lists (Mobile: Distance), added from "Add a value"; ``other``: the category's other
# values, in the sheet's order; ``reference``: the Reference information the sheet lists as typical.
# Fugitive Sources, Process and Biogenic are "Delayed" in the sheet and have no entry.
STATIONARY_CATEGORY, MOBILE_CATEGORY, ELECTRICITY_CATEGORY, INSTRUMENTS_CATEGORY = (
    "stationary", "mobile", "electricity", "contractual_instruments")
CATEGORIES: dict[str, dict[str, Any]] = {
    STATIONARY_CATEGORY: {
        "name": "Stationary Combustion", "quantity": "Fuel quantity", "also": (),
        "other": (HEAT_CONTENT, CARBON_CONTENT),
        "reference": (
            "Supplier, utility, contractor or landlord name",
            "Facility or site name",
            "Service, delivery or site address",
            "Account number (including the supplier's account number on unbundled bills)",
            "Meter number",
            "Invoice, statement, ticket or work order number",
            "Vehicle or unit ID (fuel card records)",
            "Generator or equipment ID",
            "Registry and serial range (certificate retirement statements)",
            "Beneficiary (certificate retirement statements)",
        ),
    },
    MOBILE_CATEGORY: {
        "name": "Mobile Combustion", "quantity": "Fuel quantity", "also": (DISTANCE,),
        "other": (HEAT_CONTENT, CARBON_CONTENT, VEHICLE_TYPE, MODEL_YEAR), "reference": (),
    },
    ELECTRICITY_CATEGORY: {
        "name": "Purchased energy (electricity)", "quantity": "Electricity quantity", "also": (), "other": (),
        "reference": (),
    },
    INSTRUMENTS_CATEGORY: {
        "name": "Contractual instruments", "quantity": "Certificates retired", "also": (), "other": (), "reference": (),
    },
}

# The document types that have a record, and where the read puts each value: ``category`` (a key of CATEGORIES),
# ``fuel``: the field the Fuel box shows; ``reference``: the read's fields for the category's Reference information
# (field name, index in the category's reference list). The sheet names no document type for Contractual instruments.
TYPES: dict[str, dict[str, Any]] = {
    STATIONARY: {
        "category": STATIONARY_CATEGORY,
        "fuel": "fuel_type", "dates": ("service_period_start", "service_period_end"), "date": None,
        "reference": (("supplier_name", 0), ("facility_name", 1), ("service_address", 2), ("account_number", 3),
                      ("meter_number", 4)),
    },
    MOBILE: {
        "category": MOBILE_CATEGORY,
        "fuel": "fuel_type", "dates": ("service_period_start", "service_period_end"), "date": "transaction_date",
        "reference": (),
    },
    ELECTRICITY: {
        "category": ELECTRICITY_CATEGORY,
        "fuel": "energy_type", "dates": ("service_period_start", "service_period_end"), "date": None,
        "reference": (),
    },
}

# The other values the read has a field for (carbon content, distance and the generic values have none)
FIELD_OF_OTHER = {HEAT_CONTENT: "heat_content", VEHICLE_TYPE: "vehicle_type", MODEL_YEAR: "model_year"}


def _category(canonical_type_id: str) -> dict[str, Any]:
    return CATEGORIES[TYPES[canonical_type_id]["category"]]


def _reference_of(canonical_type_id: str) -> tuple[tuple[str, str], ...]:
    """(read field, label) of the Reference information the read can fill for this type."""

    labels = _category(canonical_type_id)["reference"]
    return tuple((name, labels[i]) for name, i in TYPES[canonical_type_id]["reference"])


def _others_of(canonical_type_id: str) -> tuple[str, ...]:
    return tuple(o for o in _category(canonical_type_id)["other"] if o in FIELD_OF_OTHER)


def allowed_other_types(category_key: str) -> tuple[str, ...]:
    """The other-value types a record of this category accepts: its own, its further quantity, and the two generic ones."""

    config = CATEGORIES[category_key]
    return (*config["other"], *config["also"], OTHER_VALUE, OTHER_VALUE_UNIT)


def category_fields(category_key: str) -> dict[str, Any]:
    """What the page renders for a category (sheet rows 20-23): the activity quantity's labels, the options of "Add a
    value" in the sheet's order (the second quantity, the category's other values, Other (value), Other (value + unit))
    and the Reference information typical for it."""

    config = CATEGORIES[category_key]
    quantity = config["quantity"]
    options = [{"type": SECOND, "label": f"{quantity} (second)", "has_unit": True}]
    for kind in (*config["also"], *config["other"]):
        options.append({"type": kind, "label": NAMED_LABELS[kind], "has_unit": kind in HAS_UNIT})
    for kind in (OTHER_VALUE, OTHER_VALUE_UNIT):
        options.append({"type": kind, "label": GENERIC_LABELS[kind], "has_unit": kind in HAS_UNIT})
    return {"category": config["name"], "quantity_label": quantity, "quantity_second_label": f"{quantity} (second)",
            "add_a_value": options, "reference_labels": list(config["reference"])}


def fields_of(canonical_type_id: str) -> dict[str, Any]:
    return category_fields(TYPES[canonical_type_id]["category"])


class RecordInvalid(ValueError):
    """A value the record cannot hold; the message is the code the route answers with (422)."""


def supported(canonical_type_id: Any) -> bool:
    return str(canonical_type_id or "") in TYPES


def record_index_of(items: list[dict[str, Any]]) -> Any:
    """The one record of the document the record is built on: the read's first record (None for a single-record read)."""

    indexes: list[int] = [i["record_index"] for i in items if isinstance(i.get("record_index"), int)]
    return min(indexes) if indexes else None


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _standing(items: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> dict[str, tuple[Any, Any]]:
    """Field name -> (value, unit) as the document stands now: the reviewer's accepted or edited value, else what the
    read found. A rejected or more-evidence decision leaves the field empty."""

    out: dict[str, tuple[Any, Any]] = {}
    for item, resolved in zip(items, resolve_decisions(items, decisions)):
        name = str(item.get("field_name"))
        decision = resolved.decision
        if decision is not None and decision.get("decision") in REVIEWED:
            value, unit = decision.get("reviewed_value"), decision.get("reviewed_unit") or item.get("unit")
        elif decision is not None:
            value, unit = None, None
        else:
            value, unit = item.get("normalized_value"), item.get("unit")
        if name not in out or (_blank(out[name][0]) and not _blank(value)):
            out[name] = (value, unit)
    return out


# Why a quantity made of several records is empty: nothing is converted or assumed, so it is not added up.
UNITS_DIFFER, UNIT_MISSING, NUMBER_MISSING = "units_differ", "unit_missing", "number_missing"


def quantity_gap(stands: list[dict[str, tuple[Any, Any]]]) -> str | None:
    """Why the total of these records' quantities is empty, or None when it is not, or when there is one record (its own
    boxes show what it lacks). ``stands``: each record's values as they stand (``_standing``)."""

    if len(stands) < 2:
        return None
    units: set[str] = set()
    no_number = False
    for stand in stands:
        number, unit = stand.get("activity_quantity", (None, None))
        if _blank(unit):
            unit = stand.get("activity_unit", (None, None))[0]
        if _blank(unit) and _blank(number):  # nothing was read for it: neither is missing beside the other
            no_number = True
        elif _blank(unit):
            return UNIT_MISSING
        else:
            text = str(unit).strip()
            units.add(str(fuel_units.canonical_unit(text) or fuel_units.find_unit(text) or text.casefold()))
            no_number = no_number or _number(number) is None
    if len(units) > 1:
        return UNITS_DIFFER
    return NUMBER_MISSING if no_number else None


def _places(items: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> dict[str, dict[str, Any] | None]:
    """Field name -> the highlight location (in the record's form) of the decision that stands on it, as the reviewer gave
    it (``reviewed_location``); None where the standing decision has none."""

    out: dict[str, dict[str, Any] | None] = {}
    for item, resolved in zip(items, resolve_decisions(items, decisions)):
        name = str(item.get("field_name"))
        place = resolved.decision.get("reviewed_location") if resolved.decision is not None \
            and resolved.decision.get("decision") in REVIEWED else None
        if name not in out or (out[name] is None and isinstance(place, dict) and place):
            out[name] = from_place(place) if isinstance(place, dict) and place.get("kind") else None
    return out


def derived(canonical_type_id: str, items: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> dict[str, Any]:
    """The record as the read and the decisions so far give it (when the reviewer has not changed it in the boxes)."""

    config = TYPES[canonical_type_id]
    stand = _standing(items, decisions)
    places = _places(items, decisions)

    def value(name: str | None) -> Any:
        found = stand.get(name or "")
        return None if found is None or _blank(found[0]) else found[0]

    def place(name: str | None) -> dict[str, Any] | None:
        return places.get(name or "") if value(name) is not None else None

    start, end = (value(n) for n in config["dates"])
    single = value(config["date"])
    kind = DATE if single is not None and start is None and end is None else PERIOD
    quantity = stand.get("activity_quantity", (None, None))
    unit = quantity[1] if not _blank(quantity[1]) else value("activity_unit")
    second = stand.get(ALTERNATE_FIELD)
    others = []
    for named in _others_of(canonical_type_id):
        found = stand.get(FIELD_OF_OTHER[named])
        if found is not None and not _blank(found[0]):
            if named in HAS_UNIT:
                others.append({"id": f"other-{named}", "type": named, "label": NAMED_LABELS[named],
                               "number": _number(found[0]), "unit": found[1] if not _blank(found[1]) else None,
                               "value": None, "number_location": place(FIELD_OF_OTHER[named]), "unit_location": None,
                               "location": None})
            else:
                others.append({"id": f"other-{named}", "type": named, "label": NAMED_LABELS[named],
                               "number": None, "unit": None, "value": str(found[0]).strip(),
                               "number_location": None, "unit_location": None, "location": place(FIELD_OF_OTHER[named])})
    reference = [{"id": f"ref-{name}", "label": label, "value": str(value(name)), "location": place(name)}
                 for name, label in _reference_of(canonical_type_id) if value(name) is not None]
    return {
        "fuel": None if value(config["fuel"]) is None else str(value(config["fuel"])),
        "date_kind": kind,
        "period_start": None if kind == DATE or start is None else str(start)[:10],
        "period_end": None if kind == DATE or end is None else str(end)[:10],
        "date": None if kind == PERIOD or single is None else str(single)[:10],
        "fuel_location": place(config["fuel"]),
        "period_location": None if kind == DATE else (place(config["dates"][0]) or place(config["dates"][1])),
        "date_location": None if kind == PERIOD else place(config["date"] or config["dates"][0]),
        "quantity": {"number": _number(quantity[0]), "unit": None if _blank(unit) else str(unit),
                     "number_location": place("activity_quantity"), "unit_location": place("activity_unit")},
        "quantity_second": None if second is None or _blank(second[0]) else
        {"number": _number(second[0]), "unit": None if _blank(second[1]) else str(second[1]),
         "number_location": place(ALTERNATE_FIELD), "unit_location": None},
        "other_values": others,
        "description": None,
        "reference": reference,
    }


def _number(value: Any) -> Any:
    if _blank(value):
        return None
    number = to_number(value)
    if number is None or not math.isfinite(number):
        return None
    return int(number) if float(number).is_integer() and not isinstance(value, float) else number


def _text(value: Any, limit: int = MAX_TEXT) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > limit or any(ord(c) < 32 and c not in "\n\t" for c in text):
        raise RecordInvalid("value_invalid")
    return text


PLAIN_NUMBER = re.compile(r"^(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")


def _checked_number(value: Any) -> Any:
    """A plain number: digits with an optional decimal point, thousands commas only in groups of three. Never negative,
    never a currency sign, a space or a comma used as the decimal mark (422 ``value_invalid``)."""

    if _blank(value):
        return None
    if isinstance(value, bool):
        raise RecordInvalid("value_invalid")
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value < 0:
            raise RecordInvalid("value_invalid")
        return value
    text = str(value).strip()
    if not PLAIN_NUMBER.match(text):
        raise RecordInvalid("value_invalid")
    number = float(text.replace(",", ""))
    return int(number) if "." not in text else number


def _checked_date(value: Any) -> str | None:
    text = _text(value)
    if text is None:
        return None
    try:
        date.fromisoformat(text)
    except ValueError:
        raise RecordInvalid("value_invalid") from None
    return text


def _place(raw: Any) -> dict[str, Any] | None:
    """A highlight location as the route validated it (the request's shape), or None."""

    return dict(raw) if isinstance(raw, dict) and raw else None


def _pair(raw: Any) -> dict[str, Any]:
    raw = raw or {}
    return {"number": _checked_number(raw.get("number")), "unit": _text(raw.get("unit"), 40),
            "number_location": _place(raw.get("number_location")), "unit_location": _place(raw.get("unit_location"))}


def checked(raw: dict[str, Any], canonical_type_id: str, kept: set[str] | None = None) -> dict[str, Any]:
    """The record the reviewer sent, trimmed and validated, with an id on every other value and reference pair that has
    none. Empty fields are kept (the reviewer may be half way through): Accept is what needs them filled. Only the other
    values the document's category offers are accepted, and those the stored version already holds (``kept``). Raises ``RecordInvalid`` (``value_invalid``, ``duplicate_value``,
    ``too_many_values``, ``id_repeated``)."""

    allowed = {*allowed_other_types(TYPES[canonical_type_id]["category"]), *(kept or set())}

    others_in = raw.get("other_values") or []
    reference_in = raw.get("reference") or []
    if len(others_in) > MAX_OTHER_VALUES or len(reference_in) > MAX_REFERENCE:
        raise RecordInvalid("too_many_values")
    used: set[str] = set()

    def identity(given: Any, prefix: str) -> str:
        if given:
            text = str(given)
            if text in used:
                raise RecordInvalid("id_repeated")
            used.add(text)
            return text
        while True:
            fresh = f"{prefix}-{uuid4().hex[:8]}"
            if fresh not in used:
                used.add(fresh)
                return fresh

    kind = raw.get("date_kind") or PERIOD
    others: list[dict[str, Any]] = []
    named_seen: set[str] = set()
    for one in others_in:
        kind_of = one.get("type")
        if kind_of not in allowed:
            raise RecordInvalid("value_invalid")
        if kind_of in NAMED_LABELS:
            if kind_of in named_seen:
                raise RecordInvalid("duplicate_value")
            named_seen.add(kind_of)
        pair = _pair(one) if kind_of in HAS_UNIT else {"number": None, "unit": None, "number_location": None,
                                                        "unit_location": None}
        others.append({
            "id": identity(one.get("id"), "v"), "type": kind_of,
            "label": NAMED_LABELS.get(kind_of) or _text(one.get("label")),
            **pair,
            "value": _text(one.get("value")) if kind_of in VALUE_ONLY else None,
            "location": _place(one.get("location")) if kind_of in VALUE_ONLY else None,
        })
    second = raw.get("quantity_second")
    return {
        "fuel": _text(raw.get("fuel")),
        "date_kind": kind,
        "period_start": _checked_date(raw.get("period_start")) if kind == PERIOD else None,
        "period_end": _checked_date(raw.get("period_end")) if kind == PERIOD else None,
        "date": _checked_date(raw.get("date")) if kind == DATE else None,
        "fuel_location": _place(raw.get("fuel_location")),
        "period_location": _place(raw.get("period_location")) if kind == PERIOD else None,
        "date_location": _place(raw.get("date_location")) if kind == DATE else None,
        "quantity": _pair(raw.get("quantity")),
        "quantity_second": None if second is None else _pair(second),
        "other_values": others,
        "description": _text(raw.get("description"), MAX_DESCRIPTION),
        "reference": [{"id": identity(one.get("id"), "r"), "label": _text(one.get("label")),
                       "value": _text(one.get("value")), "location": _place(one.get("location"))}
                      for one in reference_in],
    }


def places_of(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Every highlight location the record holds."""

    found = [record.get(k) for k in ("fuel_location", "period_location", "date_location")]
    for name in ("quantity", "quantity_second"):
        pair = record.get(name)
        found += [pair.get("number_location"), pair.get("unit_location")] if isinstance(pair, dict) else []
    for one in record.get("other_values") or []:
        found += [one.get("number_location"), one.get("unit_location"), one.get("location")]
    found += [one.get("location") for one in record.get("reference") or []]
    return [p for p in found if isinstance(p, dict)]


def map_places(record: dict[str, Any], change: Any) -> dict[str, Any]:
    """The record with every highlight location it holds replaced by ``change(location)``."""

    def one(place: Any) -> Any:
        return change(place) if isinstance(place, dict) else place

    def pair(value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        return {**value, "number_location": one(value.get("number_location")),
                "unit_location": one(value.get("unit_location"))}

    return {
        **record,
        **{k: one(record.get(k)) for k in ("fuel_location", "period_location", "date_location")},
        "quantity": pair(record.get("quantity")), "quantity_second": pair(record.get("quantity_second")),
        "other_values": [{**o, "number_location": one(o.get("number_location")),
                          "unit_location": one(o.get("unit_location")), "location": one(o.get("location"))}
                         for o in record.get("other_values") or []],
        "reference": [{**r, "location": one(r.get("location"))} for r in record.get("reference") or []],
    }


def to_place(location: dict[str, Any] | None) -> dict[str, Any] | None:
    """A location of the record in the form a review decision keeps as ``reviewed_location`` (and the read's source
    reference): the same as ``validated_location`` of ``api/added_values`` answers."""

    if not location:
        return None
    if location.get("kind") == "page":
        return {"kind": "page", "page_number": location["page"], "bounding_box": dict(location["region"])}
    if location.get("kind") == "cell":
        return {"kind": "cell", "sheet_name": location.get("sheet"), "cell_or_range": location["cell"]}
    return {"kind": "line", "line": location["line"]}


def from_place(place: dict[str, Any]) -> dict[str, Any]:
    """The inverse of ``to_place``: what the record keeps."""

    if place.get("kind") == "page":
        return {"kind": "page", "page": place["page_number"], "region": dict(place["bounding_box"])}
    if place.get("kind") == "cell":
        return {"kind": "cell", "sheet": place.get("sheet_name"), "cell": place["cell_or_range"]}
    return {"kind": "line", "line": place["line"]}


def _located(draft: dict[str, Any]) -> dict[str, Any]:
    """A draft saved before PRO-102 holds no highlight locations: each slot is there, empty."""

    def pair(value: Any) -> Any:
        return value if not isinstance(value, dict) else {"number_location": None, "unit_location": None, **value}

    return {
        **{k: None for k in ("fuel_location", "period_location", "date_location")}, **draft,
        "quantity": pair(draft.get("quantity")), "quantity_second": pair(draft.get("quantity_second")),
        "other_values": [{"number_location": None, "unit_location": None, "location": None, **o} if isinstance(o, dict)
                         else o for o in draft.get("other_values") or []],
        "reference": [{"location": None, **r} if isinstance(r, dict) else r for r in draft.get("reference") or []],
    }


def upgraded(canonical_type_id: str, draft: dict[str, Any]) -> dict[str, Any]:
    """A draft saved under PRO-101 held a mobile document's vehicle type and model year as Reference pairs
    (``ref-vehicle_type``, ``ref-model_year``); they are other values now, with the same value."""

    draft = _located(draft)
    if not isinstance(draft.get("reference"), list) or not isinstance(draft.get("other_values"), list):
        return draft
    allowed = allowed_other_types(TYPES[canonical_type_id]["category"])
    moved = [p for p in draft["reference"] if isinstance(p, dict) and p.get("id") in ("ref-vehicle_type", "ref-model_year")
             and str(p["id"])[4:] in allowed]
    if not moved:
        return draft
    have = {o.get("type") for o in draft["other_values"] if isinstance(o, dict)}
    others = list(draft["other_values"])
    for pair in moved:
        kind = str(pair["id"])[4:]
        if kind not in have:
            others.append({"id": f"other-{kind}", "type": kind, "label": NAMED_LABELS[kind], "number": None, "unit": None,
                           "value": pair.get("value"), "number_location": None, "unit_location": None,
                           "location": pair.get("location")})
    return {**draft, "other_values": others, "reference": [p for p in draft["reference"] if p not in moved]}


def missing_fields(record: dict[str, Any]) -> list[str]:
    """What Accept needs and the record lacks (sheet rows 18-22 and the mockup): the fuel, the period's two dates or the
    date, the quantity's number and unit, the second quantity's number and unit when it is shown, and each other value's
    label and value (number and unit when it has a unit). Reference information and the description are not required."""

    out: list[str] = []
    if record["fuel"] is None:
        out.append("fuel")
    if record["date_kind"] == PERIOD:
        out += [f for f in ("period_start", "period_end") if record[f] is None]
    elif record["date"] is None:
        out.append("date")
    for name in ("quantity", "quantity_second"):
        pair = record[name]
        if pair is None:
            continue
        out += [f"{name}.{part}" for part in ("number", "unit") if pair[part] is None]
    for one in record["other_values"]:
        if one["label"] is None:
            out.append(f"other_values.{one['id']}.label")
        if one["type"] in VALUE_ONLY:
            if one["value"] is None:
                out.append(f"other_values.{one['id']}.value")
        else:
            out += [f"other_values.{one['id']}.{part}" for part in ("number", "unit") if one[part] is None]
    return out


def decision_values(canonical_type_id: str, record: dict[str, Any]) -> list[tuple[str, Any, str | None, dict[str, Any] | None]]:
    """(field name, value, unit, place) for each value of the record the read has a field for: what Accept decides on.
    ``place`` is the highlight location the record holds for that value (the decision's ``reviewed_location``), or None:
    a pair's number is on its own field, the unit of the activity quantity on ``activity_unit``. Other values and pairs
    the reviewer made have no field, and the description has none: they are kept with the record."""

    config = TYPES[canonical_type_id]
    out: list[tuple[str, Any, str | None, dict[str, Any] | None]] = []
    if record["fuel"] is not None:
        out.append((config["fuel"], record["fuel"], None, to_place(record.get("fuel_location"))))
    if record["date_kind"] == PERIOD:
        for name, key in zip(config["dates"], ("period_start", "period_end")):
            if record[key] is not None:
                out.append((name, record[key], None, to_place(record.get("period_location"))))
    elif record["date"] is not None:
        out.append((str(config["date"] or config["dates"][0]), record["date"], None, to_place(record.get("date_location"))))
    quantity = record["quantity"]
    if quantity["number"] is not None:
        out.append(("activity_quantity", quantity["number"], quantity["unit"], to_place(quantity.get("number_location"))))
    if quantity["unit"] is not None:
        out.append(("activity_unit", quantity["unit"], None, to_place(quantity.get("unit_location"))))
    second = record["quantity_second"]
    if second is not None and second["number"] is not None:
        out.append((ALTERNATE_FIELD, second["number"], second["unit"], to_place(second.get("number_location"))))
    for one in record["other_values"]:
        field = FIELD_OF_OTHER.get(one["type"])
        if field and one["type"] in HAS_UNIT and one["number"] is not None:
            out.append((field, one["number"], one["unit"], to_place(one.get("number_location"))))
        elif field and one["type"] in VALUE_ONLY and one["value"] is not None:
            out.append((field, one["value"], None, to_place(one.get("location"))))
    named = dict(_reference_of(canonical_type_id))
    for pair in record["reference"]:
        name = str(pair["id"]).removeprefix("ref-") if str(pair["id"]).startswith("ref-") else ""
        if name in named and pair["value"] is not None:
            out.append((name, pair["value"], None, to_place(pair.get("location"))))
    return out


ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def same_value(a: Any, b: Any) -> bool:
    """Whether two values are the same figure, the same date (by its date part: ``2025-01-01`` is ``2025-01-01T00:00:00``)
    or the same words (case and spaces aside)."""

    if _blank(a) and _blank(b):
        return True
    if _blank(a) or _blank(b):
        return False
    if ISO_DATE.match(str(a).strip()) and ISO_DATE.match(str(b).strip()):
        return str(a).strip()[:10] == str(b).strip()[:10]
    x, y = to_number(a), to_number(b)
    if x is not None and y is not None:
        return math.isclose(x, y, rel_tol=0, abs_tol=1e-12)
    return str(a).strip().casefold() == str(b).strip().casefold()


def record_fields(canonical_type_id: str) -> set[str]:
    """Every field name a record of this type can hold a decision on (what Accept decides, or takes back when the value
    was removed from the record)."""

    config = TYPES[canonical_type_id]
    names = {config["fuel"], *config["dates"], "activity_quantity", "activity_unit", ALTERNATE_FIELD,
             *(FIELD_OF_OTHER[o] for o in _others_of(canonical_type_id)), *(n for n, _ in _reference_of(canonical_type_id))}
    if config["date"]:
        names.add(config["date"])
    return names


def overlay(canonical_type_id: str, draft: dict[str, Any], items: list[dict[str, Any]], decisions: list[dict[str, Any]],
            fields: set[str]) -> tuple[dict[str, Any], list[str]]:
    """The draft with the value of each field in ``fields`` (decided one by one since the draft was saved) taken from the
    decisions as they stand, and the names of the record's values that changed: ``fuel``, ``period_start``,
    ``period_end``, ``date``, ``quantity.number``, ``quantity.unit``, ``quantity_second``, ``other-heat_content``,
    ``ref-<field>``. Only the exact value of each field is replaced: every other value of the draft is kept."""

    config = TYPES[canonical_type_id]
    stand = _standing(items, decisions)
    current = derived(canonical_type_id, items, decisions)
    places = _places(items, decisions)  # a value decided one by one takes the place of that decision, not the draft's

    def value(name: str) -> Any:
        found = stand.get(name)
        return None if found is None or _blank(found[0]) else found[0]

    def place(name: str) -> dict[str, Any] | None:
        return places.get(name) if value(name) is not None else None

    out = {**draft, "quantity": {**draft["quantity"]}}
    changed: list[str] = []
    kind = out["date_kind"]
    for name in sorted(fields):
        if name == config["fuel"]:
            out["fuel"] = None if value(name) is None else str(value(name))
            out["fuel_location"] = place(name)
            changed.append("fuel")
        elif name in config["dates"] or name == config["date"]:
            key = None
            if name == config["dates"][0]:
                key = "period_start" if kind == PERIOD else ("date" if kind == DATE and config["date"] is None else None)
            elif name == config["dates"][1]:
                key = "period_end" if kind == PERIOD else None
            elif kind == DATE:
                key = "date"
            if key is not None:
                out[key] = None if value(name) is None else str(value(name))[:10]
                if key in ("period_start", "period_end"):
                    out["period_location"] = place(config["dates"][0]) or place(config["dates"][1])  # as derived() picks it
                elif key == "date":
                    out["date_location"] = place(name)
                changed.append(key)
        elif name == "activity_quantity":
            out["quantity"]["number"] = _number(value(name))
            out["quantity"]["number_location"] = place(name)
            found = stand.get(name)
            if found is not None and not _blank(found[1]):
                out["quantity"]["unit"] = str(found[1])
            changed.append("quantity.number")
        elif name == "activity_unit":
            out["quantity"]["unit"] = None if value(name) is None else str(value(name))
            out["quantity"]["unit_location"] = place(name)
            changed.append("quantity.unit")
        elif name == ALTERNATE_FIELD:
            out["quantity_second"] = current["quantity_second"]
            changed.append("quantity_second")
        elif name in FIELD_OF_OTHER.values():
            other = next(k for k, v in FIELD_OF_OTHER.items() if v == name)
            out["other_values"] = [o for o in out["other_values"] if o["type"] != other] + \
                [o for o in current["other_values"] if o["type"] == other]
            changed.append(f"other-{other}")
        else:
            pair_id = f"ref-{name}"
            out["reference"] = [p for p in out["reference"] if p["id"] != pair_id] + \
                [p for p in current["reference"] if p["id"] == pair_id]
            changed.append(pair_id)
    return out, changed
