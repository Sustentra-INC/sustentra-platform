"""PRO-101: one record per document, with one Accept.

The record is what Claire's "Document review" sheet (rows 11-29) lists in the Record and Reference information boxes:
the document's Level 2 (Scope 1 only, held under ``fuel``), the period or date, the activity quantity (number and unit stored separately), a second quantity, other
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

PRO-124: a document has one record. Where the read found several usage figures (two meters, twelve months), the record
holds their total and the period from the earliest start to the latest end. Accepted, that total is kept apart from the
read's records (``services/document_total``), which then do not count.

This module is pure: it reads no store and writes none.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import uuid4

from backend.app.domain import fuel_units
from backend.app.domain.refrigerants import mass_unit
from backend.app.services import printed_total
from backend.app.services import printed_values as pv
from backend.app.services.bill_alternate import ALTERNATE_FIELD
from backend.app.services.reviewed_evidence import (
    ADDED_ROW,
    THERMAL,
    ELECTRICITY,
    MOBILE,
    REVIEWED,
    STATIONARY,
    Resolution,
    ReviewedRecord,
    _norm_text,
    group_reviewed_records,
    resolve_decisions,
    to_date,
    to_number,
    reviewed_unit_of,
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
YEAR = re.compile(r"^[1-9]\d{3}$")

# The sheet's "Fields by emission category" table (Document review, rows 42-49), the one place the labels live.
# ``quantity``: the activity quantity's label (its second quantity reads "<label> (second)"); ``also``: a further
# activity quantity the category lists (Mobile: Distance), added from "Add a value"; ``other``: the category's other
# values, in the sheet's order.
# Fugitive Sources, Process and Biogenic are "Delayed" in the sheet and have no entry.
STATIONARY_CATEGORY, MOBILE_CATEGORY, ELECTRICITY_CATEGORY, INSTRUMENTS_CATEGORY = (
    "stationary", "mobile", "electricity", "contractual_instruments")
# Reference information: one list shared by every category (the sheet's cell is merged across them all).
REFERENCE_LABELS = (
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
)
CATEGORIES: dict[str, dict[str, Any]] = {
    STATIONARY_CATEGORY: {
        "name": "Stationary Combustion", "quantity": "Fuel quantity", "also": (),
        "other": (HEAT_CONTENT, CARBON_CONTENT),
    },
    MOBILE_CATEGORY: {
        "name": "Mobile Combustion", "quantity": "Fuel quantity", "also": (DISTANCE,),
        "other": (HEAT_CONTENT, CARBON_CONTENT, VEHICLE_TYPE, MODEL_YEAR),
    },
    ELECTRICITY_CATEGORY: {
        "name": "Purchased energy (electricity)", "quantity": "Electricity quantity", "also": (), "other": (),
    },
    INSTRUMENTS_CATEGORY: {
        "name": "Contractual instruments", "quantity": "Certificates retired", "also": (), "other": (),
    },
}

# The document types that have a record, and where the read puts each value: ``category`` (a key of CATEGORIES),
# ``fuel``: the read's fuel field; ``level2``: whether the record shows the document's Level 2 (Scope 1 only; for
# electricity the read's energy type is kept for the calculation and never shown); ``reference``: the read's fields for
# Reference information (field name, index in REFERENCE_LABELS). The sheet names no document type for Contractual
# instruments.
TYPES: dict[str, dict[str, Any]] = {
    STATIONARY: {
        "category": STATIONARY_CATEGORY, "level2": True,
        "fuel": "fuel_type", "dates": ("service_period_start", "service_period_end"), "date": None,
        "reference": (("supplier_name", 0), ("facility_name", 1), ("service_address", 2), ("account_number", 3),
                      ("meter_number", 4)),
    },
    MOBILE: {
        "category": MOBILE_CATEGORY, "level2": True,
        "fuel": "fuel_type", "dates": ("service_period_start", "service_period_end"), "date": "transaction_date",
        "reference": (("merchant_or_supplier", 0), ("facility_name", 1), ("account_number", 3),
                      ("vehicle_or_equipment_id", 6)),
    },
    ELECTRICITY: {
        "category": ELECTRICITY_CATEGORY, "level2": False,
        "fuel": "energy_type", "dates": ("service_period_start", "service_period_end"), "date": None,
        "reference": (("supplier_name", 0), ("facility_name", 1), ("service_address", 2), ("account_number", 3),
                      ("meter_number", 4)),
    },
}

# The other values the read has a field for (carbon content and the generic values have none)
FIELD_OF_OTHER = {HEAT_CONTENT: "heat_content", VEHICLE_TYPE: "vehicle_type", MODEL_YEAR: "model_year",
                  DISTANCE: "distance"}


def _category(canonical_type_id: str) -> dict[str, Any]:
    return CATEGORIES[TYPES[canonical_type_id]["category"]]


def _reference_of(canonical_type_id: str) -> tuple[tuple[str, str], ...]:
    """(read field, label) of the Reference information the read can fill for this type."""

    return tuple((name, REFERENCE_LABELS[i]) for name, i in TYPES[canonical_type_id]["reference"])


def _others_of(canonical_type_id: str) -> tuple[str, ...]:
    config = _category(canonical_type_id)
    return tuple(o for o in (*config["also"], *config["other"]) if o in FIELD_OF_OTHER)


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
            "add_a_value": options, "reference_labels": list(REFERENCE_LABELS)}


def unit_words(canonical_type_id: str) -> dict[str, Any]:
    """The units a quantity can be in (``unreadable_unit``) and the two halves of a heat content's, each in its
    standard spelling with the other ways it is written, for the page to offer as one is typed (PRO-161). A spelling that
    can be another unit ("LT", a bare "ton") is not among them: it stays as it was typed."""

    words = [(unit, {"unit": pv.UNIT_WORDS[unit], "names": names}) for unit, names in fuel_units.names(certain=True).items()]
    of = {unit: fuel_units.dimension_of(unit) for unit, _ in words}
    return {
        "quantity": [w for u, w in words if canonical_type_id != ELECTRICITY or u in ("kWh", "MWh")],
        "heat_content": {"energy": [w for u, w in words if of[u] == fuel_units.ENERGY],
                         "per": [w for u, w in words if of[u] in HEAT_PER]}}


def fields_of(canonical_type_id: str) -> dict[str, Any]:
    config = TYPES[canonical_type_id]
    return {**category_fields(config["category"]), "level2": config["level2"], "units": unit_words(canonical_type_id)}


HEAT_PER = (fuel_units.GAS_VOLUME, fuel_units.LIQUID_VOLUME, fuel_units.MASS)


class RecordInvalid(ValueError):
    """A value the record cannot hold; the message is the code the route answers with (422)."""


def supported(canonical_type_id: Any) -> bool:
    return str(canonical_type_id or "") in TYPES


def without_held(items: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``items`` without the records only the reader's second reading found (PRO-137) whose quantity no person has
    accepted or edited yet: the document's record and its total hold none of them. They are reviewed one by one."""

    second = [i for i in items if i.get("field_name") == "activity_quantity"
              and ADDED_ROW in (i.get("validation_flags") or [])]
    if not second:
        return items
    held = {i.get("record_index") for i, r in zip(second, resolve_decisions(second, decisions))
            if r.decision is None or r.decision.get("decision") not in REVIEWED}
    return [i for i in items if i.get("record_index") not in held]


def record_index_of(items: list[dict[str, Any]]) -> Any:
    """The one record of the document the record is built on: the read's first record (None for a single-record read)."""

    indexes: list[int] = [i["record_index"] for i in items if isinstance(i.get("record_index"), int)]
    return min(indexes) if indexes else None


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def standing(items: list[dict[str, Any]], resolutions: list[Resolution]) -> dict[str, tuple[Any, Any]]:
    """Field name -> (value, unit) as the items stand now: the reviewer's accepted or edited value, else what the
    read found. A rejected or more-evidence decision leaves the field empty. Of two readings of one field the reviewed one
    stands, as it does where the values are counted. ``resolutions``: of the same items."""

    out: dict[str, tuple[Any, Any]] = {}
    reviewed: set[str] = set()
    for item, resolved in zip(items, resolutions):
        name = str(item.get("field_name"))
        decision = resolved.decision
        if decision is not None and decision.get("decision") in REVIEWED:
            value, unit = decision.get("reviewed_value"), reviewed_unit_of(decision, item)
            if name not in reviewed:
                reviewed.add(name)
                out[name] = (value, unit)
                continue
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


def records_of(items: list[dict[str, Any]]) -> tuple[list[list[dict[str, Any]]], list[dict[str, Any]]]:
    """(the read's records in order, the items that belong to none of them: document-level fields beside numbered
    records)."""

    groups: dict[Any, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(item.get("record_index"), []).append(item)
    loose = groups.pop(None, [])
    numbered = [groups[k] for k in sorted(groups)]
    if loose and (not numbered or any(i.get("field_name") == "activity_quantity" for i in loose)):
        return [loose, *numbered], []
    return numbered, loose


def _same_unit_key(unit: Any) -> str:
    text = str(unit).strip()
    return str(fuel_units.canonical_unit(text) or fuel_units.find_unit(text) or text.casefold())


def _total(stands: list[dict[str, tuple[Any, Any]]], name: str, unit_field: str | None = None) -> tuple[Any, Any]:
    """(sum, unit) of one quantity over every record. Nothing is converted or assumed: units that differ (or are
    missing) give (None, None), and a record with no number gives (None, unit)."""

    numbers: list[Decimal] = []
    units: dict[str, str] = {}
    complete = True
    for stand in stands:
        value, unit = stand.get(name, (None, None))
        if _blank(unit) and unit_field:
            unit = stand.get(unit_field, (None, None))[0]
        if _blank(unit):
            return None, None
        units.setdefault(_same_unit_key(unit), str(unit))
        number = _number(value)
        if number is None:
            complete = False
        else:
            numbers.append(Decimal(str(number)))
    if len(units) != 1:
        return None, None
    unit = next(iter(units.values()))
    if not complete:
        return None, unit
    total = sum(numbers, Decimal(0))
    return (int(total) if total == total.to_integral_value() else float(total)), unit


def _other_quantity_first(stand: dict[str, tuple[Any, Any]]) -> dict[str, tuple[Any, Any]]:
    """The values of a record whose second quantity is the one that counts, with the two quantities exchanged."""

    first, second = stand.get("activity_quantity", (None, None)), stand[ALTERNATE_FIELD]
    unit = first[1] if not _blank(first[1]) else stand.get("activity_unit", (None, None))[0]
    return {**stand, "activity_quantity": second, "activity_unit": (second[1], None), ALTERNATE_FIELD: (first[0], unit)}


def counting_quantities(canonical_type_id: str, items: list[dict[str, Any]],
                        decisions: list[dict[str, Any]]) -> tuple[set[Any], set[Any]]:
    """(the records whose second quantity is the one that counts (E7), the records whose quantity that counts was
    rejected), as ``record_index``. The one place the record judges either, by the rule the values are counted by
    (``group_reviewed_records``): a bill whose first quantity was rejected and whose second was accepted counts. Of a
    figure read twice, one reading left standing is enough."""

    records = group_reviewed_records({}, canonical_type_id, items, decisions)
    return {r.record_index for r in records if r.swapped}, {r.record_index for r in records if is_turned_down(r)}


def is_turned_down(record: ReviewedRecord) -> bool:
    """Whether the quantity of the record that counts was rejected (``counting_quantities``): no total holds its figures."""

    quantity = record.fields.get("activity_quantity")
    return quantity is not None and all(f.status == "rejected" for f in (quantity, *quantity.siblings))


def turned_over(record: dict[str, Any]) -> dict[str, Any]:
    """The record with its two quantities in each other's place (E7): the main one is the one that counts. Done twice
    gives the record back. A draft, a sign-off and the decisions keep each quantity where the read has it."""

    second = record.get("quantity_second") or {key: None for key in record["quantity"]}
    first = record["quantity"]
    return {**record, "quantity": second, "quantity_second": first if any(v is not None for v in first.values()) else None}


def turned_names(names: list[str]) -> list[str]:
    """The names of changed values (``overlay``, ``differences``) for a record shown ``turned_over``."""

    out: list[str] = []
    for name in names:
        for found in (("quantity_second",) if name.startswith("quantity.") else
                      ("quantity.number", "quantity.unit") if name == "quantity_second" else (name,)):
            if found not in out:
                out.append(found)
    return out


def has_another_figure(record: ReviewedRecord) -> bool:
    """Whether the record has a second quantity or a distance that nobody rejected."""

    return any(f.counts_as_value and f.status != "rejected"
               for name in (ALTERNATE_FIELD, FIELD_OF_OTHER[DISTANCE]) if name in record.fields
               for f in record.fields[name].each())


def added_up(canonical_type_id: str, items: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> int:
    """How many of the document's records its total adds up: those with a usage figure nobody rejected."""

    turned_down = counting_quantities(canonical_type_id, items, decisions)[1]
    return sum(1 for r in records_of(items)[0] if r[0].get("record_index") not in turned_down
               and any(i.get("field_name") in ("activity_quantity", "distance") for i in r))


def _merged(canonical_type_id: str, items: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> tuple[
        dict[str, tuple[Any, Any]], dict[str, dict[str, Any] | None], list[tuple[str, str]], bool]:
    """(the document's values, their highlight places, further Reference values, whether it totals several records).

    One read record: its own values. Several: quantities (and distance) are summed, the period runs from the earliest
    start to the latest end, a value the records disagree on is left empty, and every different Reference value is kept
    (``further``: field name and value, after the first). A record whose quantity a reviewer rejected is not added."""

    records, loose = records_of(items)
    if len(records) <= 1:
        mine = records[0] if records else loose
        return standing(mine, resolve_decisions(mine, decisions)), _places(mine, decisions), [], False
    config = TYPES[canonical_type_id]
    resolved_of = {id(i): r for i, r in zip(items, resolve_decisions(items, decisions))}  # worked out once for them all

    def stand_of(some: list[dict[str, Any]]) -> dict[str, tuple[Any, Any]]:
        return standing(some, [resolved_of[id(i)] for i in some])

    stands = [stand_of(r) for r in records]
    swapped, turned_down = counting_quantities(canonical_type_id, items, decisions)
    stands = [_other_quantity_first(s) if r[0].get("record_index") in swapped else s for r, s in zip(records, stands)]
    usage = [s for r, s in zip(records, stands) if r[0].get("record_index") not in turned_down
             and ("activity_quantity" in s or "distance" in s)]
    everywhere = [*stands, stand_of(loose)]

    def distinct(name: str, among: list[dict[str, tuple[Any, Any]]]) -> list[tuple[Any, Any]]:
        found: dict[str, tuple[Any, Any]] = {}
        for stand in among:
            value, unit = stand.get(name, (None, None))
            if not _blank(value):
                found.setdefault(f"{str(value).strip().casefold()}|{str(unit or '').casefold()}", (value, unit))
        return list(found.values())

    merged: dict[str, tuple[Any, Any]] = {}
    places = _places(records[0], decisions)
    for name in ("activity_quantity", "activity_unit", ALTERNATE_FIELD, *FIELD_OF_OTHER.values(), *config["dates"],
                 *([config["date"]] if config["date"] else [])):
        places.pop(name, None)  # one record's highlight is not the total's

    fuels = distinct(config["fuel"], everywhere)
    if len(fuels) == 1:
        merged[config["fuel"]] = fuels[0]
    mixed = len(fuels) > 1
    if usage:
        number, unit = (None, None) if mixed else _total(usage, "activity_quantity", "activity_unit")
        merged["activity_quantity"] = (number, unit)
        merged["activity_unit"] = (unit, None)
        if not mixed:
            second = _total(usage, ALTERNATE_FIELD)
            if second[0] is not None:
                merged[ALTERNATE_FIELD] = second
            distance = _total(usage, "distance")
            if distance[0] is not None:
                merged["distance"] = distance
        for name in (FIELD_OF_OTHER[HEAT_CONTENT], FIELD_OF_OTHER[VEHICLE_TYPE], FIELD_OF_OTHER[MODEL_YEAR]):
            found = distinct(name, usage)
            if len(found) == 1 and all(not _blank(s.get(name, (None, None))[0]) for s in usage):
                merged[name] = found[0]

    starts: list[date] = []
    ends: list[date] = []
    single_days_only = True
    for stand in usage:
        start, end = (to_date(stand.get(n, (None, None))[0]) for n in config["dates"])
        day = to_date(stand.get(config["date"] or "", (None, None))[0])
        single_days_only = single_days_only and start is None and end is None
        starts += [d for d in [start or day] if d is not None]
        ends += [d for d in [end or day] if d is not None]
    if config["date"] and single_days_only and starts and min(starts) == max(ends):
        merged[config["date"]] = (starts[0].isoformat(), None)
    else:
        if starts:
            merged[config["dates"][0]] = (min(starts).isoformat(), None)
        if ends:
            merged[config["dates"][1]] = (max(ends).isoformat(), None)

    further: list[tuple[str, str]] = []
    for name, _label in _reference_of(canonical_type_id):
        found = distinct(name, everywhere)
        if found:
            merged[name] = found[0]
            further += [(name, str(value)) for value, _unit in found[1:]]
    return merged, places, further, True


def as_printed(items: list[dict[str, Any]], decisions: list[dict[str, Any]], canonical_type_id: str,
               why: list[str] | None = None) -> tuple[list[tuple[str, pv.Printed]], list[dict[str, Any]]]:
    """(what the document prints for the record's stored figures, the totals its table prints), PRO-161. Shown only: the
    record keeps its figures as they are stored.

    The first is (``quantity`` or ``heat_content``, the pair) for each quantity of a record and for their sum: a total of
    months in therms is stored in MMBtu and reads "43,067" therms. The second has one for each quantity whose figures are
    one column with a total under it: ``quantity`` or ``quantity_second``, the total's ``number`` and ``place``, the
    ``sum`` of the figures as printed, their ``unit``, and whether the two are the same (``matches``). Where they are not,
    it is there only when the figures as they were read were not that total either and none was rejected. ``why``: given
    a list, it is told why a total the read has is not shown."""

    found = pv.of_items(items)
    values = [("heat_content" if i.get("field_name") == pv.HEAT else "quantity", found[id(i)]) for i in items if id(i) in found]
    records, _loose = records_of(items)
    if len(records) < 2:
        return values, []
    resolved_of = {id(i): r for i, r in zip(items, resolve_decisions(items, decisions))}
    swapped, turned_down = counting_quantities(canonical_type_id, items, decisions)
    usage = []
    for record in records:
        if record[0].get("record_index") in turned_down or not any(i.get("field_name") == pv.QUANTITY for i in record):
            continue
        stand = standing(record, [resolved_of[id(i)] for i in record])
        usage.append((record, _other_quantity_first(stand) if record[0].get("record_index") in swapped else stand))
    sums: list[tuple[str, pv.Printed]] = []
    printed: list[dict[str, Any]] = []
    for slot, name in (("quantity", pv.QUANTITY), ("quantity_second", ALTERNATE_FIELD)):
        figures: list[pv.Figure] = []
        columns: set[str] = set()
        for record, stand in usage:
            value, unit = stand.get(name, (None, None))
            if _blank(unit) and name == pv.QUANTITY:
                unit = stand.get("activity_unit", (None, None))[0]
            number = _number(value)
            read = next((i for i in record if i.get("field_name") in (pv.QUANTITY, ALTERNATE_FIELD)
                         and pv.same(i.get("normalized_value"), number)
                         and (_blank(i.get("unit")) or str(i.get("unit")) == str(unit))), None)
            turned = record[0].get("record_index") in swapped  # a figure a person changed stands where the read's was
            columns.add(str(read.get("field_name")) if read is not None else name if not turned else
                        ALTERNATE_FIELD if name == pv.QUANTITY else pv.QUANTITY)
            figures.append(pv.Figure(number, unit, None if read is None else found.get(id(read)),
                                     None if read is None else pv.figure_of(read.get("raw_value"))))
        number, unit = _total([s for _, s in usage], name, "activity_unit" if name == pv.QUANTITY else None)
        if (pair := pv.total(figures, number, unit)) is not None:
            sums.append(("quantity", pair))
        note = next((place for record in records for i in record if columns == {i.get("field_name")}
                     and isinstance(place := (i.get("source_reference") or {}).get(printed_total.KEY), dict)), None)
        added = pv.summed(figures) if note is not None and len(figures) > 1 else None
        theirs = pv.number_of(note.get("number")) if note is not None else None
        if note is not None and added is not None and theirs is not None:
            parts = [*(f.amount for f in figures), theirs]
            matches = abs(theirs - added[0]) <= printed_total.rounding([p for p in parts if p is not None])
            every = sum(1 for i in items if columns == {i.get("field_name")} and i.get("normalized_value") is not None)
            if matches or (note.get(printed_total.DIFFERS) and len(figures) == every):
                printed.append({"field": slot, "number": pv.plain(theirs), "sum": pv.plain(added[0]), "unit": added[1], "matches": matches,
                                "place": {k: v for k, v in note.items() if k not in ("number", printed_total.DIFFERS)}})
            elif why is not None:
                why.append(f"{slot}:sum_is_not_the_total")
        elif why is not None and figures:
            why.append(f"{slot}:" + ("no_total_for_its_figures" if note is None else "figures_cannot_be_added"))
    return [*sums, *values], printed  # a sum first: it can be the same figure as one record's


def _printed_day(items: list[dict[str, Any]], names: tuple[str, str]) -> tuple[date, dict[str, Any]] | None:
    """(the day, where it is printed) when the read's start and end of one record are one printed date (PRO-176: a
    delivery ticket), else None. Two places, or one place that prints a range, are a period of one day."""

    from backend.app.services.stationary_combustion_extractor import parse_dates  # it imports a lot

    pair = [i for n in names if (i := next((one for one in items if one.get("field_name") == n
                                            and not _blank(one.get("normalized_value"))), None)) is not None]
    if len(pair) < 2:
        return None
    day = to_date(pair[0].get("normalized_value"))
    if day is None or to_date(pair[1].get("normalized_value")) != day:
        return None
    refs = [i.get("source_reference") or {} for i in pair]
    places = [tuple(r.get(k) for k in ("page_number", "sheet_name", "cell_or_range", "bounding_box")) for r in refs]
    if places[0] != places[1] or all(v is None for v in places[0][2:]):  # a page alone does not say it is one place
        return None
    if any(len(parse_dates(str(i.get("raw_value") or ""))) > 1 for i in pair):
        return None
    line = str(refs[0].get("text_snippet") or "")
    if parse_dates(line).count(day.isoformat()) > 1:
        return None
    return day, refs[0]


def one_printed_date(canonical_type_id: str, items: list[dict[str, Any]],
                     decisions: list[dict[str, Any]]) -> tuple[date, dict[str, Any] | None] | None:
    """(the day, its highlight location) when every record the document's record is built from was read with one and
    the same printed date, for a type whose read keeps that date as a period. The location is None where the records
    print it in several places."""

    config = TYPES[canonical_type_id]
    if config["date"]:  # a fuel purchase has its transaction date
        return None
    records, loose = records_of(items)
    if len(records) > 1:
        turned_down = counting_quantities(canonical_type_id, items, decisions)[1]
        records = [r for r in records if r[0].get("record_index") not in turned_down
                   and any(i.get("field_name") in config["dates"] and not _blank(i.get("normalized_value")) for i in r)]
    else:
        records = records or [loose]
    found = [_printed_day(r, config["dates"]) for r in records]
    if not found or any(f is None for f in found) or len({f[0] for f in found if f}) != 1:
        return None
    locations = [_read_location(f[1]) for f in found if f]
    return found[0][0], locations[0] if all(x == locations[0] for x in locations) else None  # type: ignore[index]


def _read_location(reference: dict[str, Any]) -> dict[str, Any] | None:
    """Where a value was read, in the record's form."""

    if reference.get("page_number") and isinstance(reference.get("bounding_box"), dict):
        return {"kind": "page", "page": reference["page_number"], "region": dict(reference["bounding_box"])}
    if reference.get("cell_or_range"):
        return {"kind": "cell", "sheet": reference.get("sheet_name"), "cell": reference["cell_or_range"]}
    return None


def derived(canonical_type_id: str, items: list[dict[str, Any]], decisions: list[dict[str, Any]],
            level2: str | None = None) -> dict[str, Any]:
    """The record as the read and the decisions so far give it (when the reviewer has not changed it in the boxes).
    ``items``: every item of the document; ``level2``: the name of the Level 2 the document sits in."""

    config = TYPES[canonical_type_id]
    stand, places, further, _several = _merged(canonical_type_id, items, decisions)

    def value(name: str | None) -> Any:
        found = stand.get(name or "")
        return None if found is None or _blank(found[0]) else found[0]

    def place(name: str | None) -> dict[str, Any] | None:
        return places.get(name or "") if value(name) is not None else None

    start, end = (value(n) for n in config["dates"])
    single = value(config["date"])
    kind = DATE if single is not None and start is None and end is None else PERIOD
    printed = None
    if start is not None and same_value(start, end):
        printed = one_printed_date(canonical_type_id, items, decisions)
        if printed is not None:
            kind, single = DATE, start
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
                               "number": None, "unit": None, "value": _shown_text(named, found[0]),
                               "number_location": None, "unit_location": None, "location": place(FIELD_OF_OTHER[named])})
    reference = [{"id": f"ref-{name}", "label": label, "value": str(value(name)), "location": place(name)}
                 for name, label in _reference_of(canonical_type_id) if value(name) is not None]
    labels = dict(_reference_of(canonical_type_id))
    reference += [{"id": f"ref-{name}-r{n}", "label": labels[name], "value": found, "location": None}
                  for n, (name, found) in enumerate(further, start=2)]
    return {
        "fuel": level2 if config["level2"] else None,
        "date_kind": kind,
        "period_start": None if kind == DATE or start is None else str(start)[:10],
        "period_end": None if kind == DATE or end is None else str(end)[:10],
        "date": None if kind == PERIOD or single is None else str(single)[:10],
        "fuel_location": place(config["fuel"]) if config["level2"] else None,
        "period_location": None if kind == DATE else (place(config["dates"][0]) or place(config["dates"][1])),
        "date_location": None if kind == PERIOD else place(config["date"] or config["dates"][0])
        or (printed[1] if printed is not None and to_date(start) == printed[0] else None),
        "quantity": {"number": _number(quantity[0]), "unit": None if _blank(unit) else str(unit),
                     "number_location": place("activity_quantity"), "unit_location": place("activity_unit")},
        "quantity_second": None if second is None or _blank(second[0]) else
        {"number": _number(second[0]), "unit": None if _blank(second[1]) else str(second[1]),
         "number_location": place(ALTERNATE_FIELD), "unit_location": None},
        "other_values": others,
        "description": None,
        "reference": reference,
    }


def _shown_text(kind: str, value: Any) -> str:
    if kind == MODEL_YEAR and isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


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


def _checked_number(value: Any, credit: bool = False) -> Any:
    """A plain number: digits with an optional decimal point, thousands commas only in groups of three. Never a currency
    sign, a space or a comma used as the decimal mark (422 ``value_invalid``), and negative only where the document's own
    figure is (``credit``)."""

    if _blank(value):
        return None
    if isinstance(value, bool):
        raise RecordInvalid("value_invalid")
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or (value < 0 and not credit):
            raise RecordInvalid("value_invalid")
        return value
    text = str(value).strip()
    minus = credit and text.startswith("-")
    text = text[1:] if minus else text
    if not PLAIN_NUMBER.match(text):
        raise RecordInvalid("value_invalid")
    number = float(text.replace(",", "")) if "." in text else int(text.replace(",", ""))
    return -number if minus else number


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


def _pair(raw: Any, credit: bool = False) -> dict[str, Any]:
    raw = raw or {}
    return {"number": _checked_number(raw.get("number"), credit), "unit": _text(raw.get("unit"), 40),
            "number_location": _place(raw.get("number_location")), "unit_location": _place(raw.get("unit_location"))}


def figures_of(record: dict[str, Any]) -> dict[str, Any]:
    """The record's numbers by the value they belong to: ``quantity``, ``quantity_second``, each other value's type."""

    pairs = [(name, record.get(name)) for name in ("quantity", "quantity_second")]
    pairs += [(str(one.get("type")), one) for one in record.get("other_values") or [] if isinstance(one, dict)]
    return {name: pair.get("number") for name, pair in pairs if isinstance(pair, dict)}


def credits_of(*records: dict[str, Any]) -> set[str]:
    """The values these versions of the record hold as a negative number (a credit)."""

    return {name for record in records for name, number in figures_of(record).items()
            if isinstance(number, (int, float)) and number < 0}


def checked(raw: dict[str, Any], canonical_type_id: str, kept: set[str] | None = None,
            credits: set[str] | None = None) -> dict[str, Any]:
    """The record the reviewer sent, trimmed and validated, with an id on every other value and reference pair that has
    none. Empty fields are kept (the reviewer may be half way through): Accept is what needs them filled. Only the other
    values the document's category offers are accepted, and those the stored version already holds (``kept``). ``credits``:
    the values that may be negative (``credits_of``). Raises ``RecordInvalid`` (``value_invalid``, ``duplicate_value``,
    ``too_many_values``, ``id_repeated``)."""

    allowed = {*allowed_other_types(TYPES[canonical_type_id]["category"]), *(kept or set())}
    credits = credits or set()

    others_in = raw.get("other_values") or []
    reference_in = raw.get("reference") or []
    # the pairs the read filled are not the reviewer's to answer for: a fuel log can print a vehicle on every line
    typed = [one for one in reference_in if not str(one.get("id") or "").startswith("ref-")]
    if len(others_in) > MAX_OTHER_VALUES or len(typed) > MAX_REFERENCE:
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
        pair = _pair(one, kind_of in credits) if kind_of in HAS_UNIT else {
            "number": None, "unit": None, "number_location": None, "unit_location": None}
        if kind_of == MODEL_YEAR:
            year = _text(one.get("value"))
            if year is not None and not YEAR.match(year):
                raise RecordInvalid("value_invalid")
        others.append({
            "id": identity(one.get("id"), "v"), "type": kind_of,
            "label": NAMED_LABELS.get(kind_of) or _text(one.get("label")),
            **pair,
            "value": _text(one.get("value")) if kind_of in VALUE_ONLY else None,
            "location": _place(one.get("location")) if kind_of in VALUE_ONLY else None,
        })
    second = raw.get("quantity_second")
    level2 = TYPES[canonical_type_id]["level2"]
    return {
        "fuel": _text(raw.get("fuel")) if level2 else None,
        "date_kind": kind,
        "period_start": _checked_date(raw.get("period_start")) if kind == PERIOD else None,
        "period_end": _checked_date(raw.get("period_end")) if kind == PERIOD else None,
        "date": _checked_date(raw.get("date")) if kind == DATE else None,
        "fuel_location": _place(raw.get("fuel_location")) if level2 else None,
        "period_location": _place(raw.get("period_location")) if kind == PERIOD else None,
        "date_location": _place(raw.get("date_location")) if kind == DATE else None,
        "quantity": _pair(raw.get("quantity"), "quantity" in credits),
        "quantity_second": None if second is None else _pair(second, "quantity_second" in credits),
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
    if not TYPES[canonical_type_id]["level2"]:  # PRO-124: Scope 2 has no such field
        draft = {**draft, "fuel": None, "fuel_location": None}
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


UNREADABLE_UNIT = "The calculation can't read this unit. Correct the unit first."  # said of a unit that is there


def unreadable_unit(canonical_type_id: str, unit: Any) -> bool:
    """Whether a quantity in this unit would count nothing: the calculation reads no unit in it, or for electricity
    neither kWh nor MWh. No unit at all is not this: that is an empty field."""

    if canonical_type_id not in TYPES or _blank(unit):
        return False
    found = fuel_units.unit_named(str(unit))
    return found not in ("kWh", "MWh") if canonical_type_id == ELECTRICITY else found is None


def unreadable_value(canonical_type_id: str, field_name: str, value: Any, unit: Any) -> bool:
    """``unreadable_unit`` of one value: a quantity's own unit, or the unit field's value."""

    if field_name == "activity_unit":
        return unreadable_unit(canonical_type_id, value)
    return field_name in ("activity_quantity", ALTERNATE_FIELD) and unreadable_unit(canonical_type_id, unit)


_QUANTITY_FIELDS = ("activity_quantity", ALTERNATE_FIELD)
_MASS_FIELDS = ("refrigerant_added", "refrigerant_recovered", "equipment_capacity")  # read with ``mass_unit``
_MASS_WORD = re.compile(r"lbs?|pounds?|oz|ounces?|kgs?|kilograms?|g|grams?", re.IGNORECASE)


def partly_read_unit(canonical_type_id: str, field_name: str, unit: Any, fuel: str | None = None) -> bool:
    """Whether the unit of this field would be read with wording dropped that can change the figure
    (``fuel_units.leaves_words_out``). For a unit a person gives: what is stored or read keeps the reading it has."""

    if _blank(unit):
        return False
    text = " ".join(str(unit).split())
    fuel = {ELECTRICITY: "electricity", THERMAL: "steam"}.get(canonical_type_id, fuel)
    if field_name in _QUANTITY_FIELDS or field_name == "activity_unit":
        return fuel_units.leaves_words_out(text, thermal=canonical_type_id == THERMAL, fuel=fuel)
    if field_name in (HEAT_CONTENT, "hhv_value"):
        return fuel_units.heat_leaves_words_out(text, fuel=fuel)
    if field_name in _MASS_FIELDS:
        plain = " ".join(w for w in text.split() if w.strip("(),.").lower() not in fuel_units.HARMLESS_WORDS)
        return mass_unit(text) is not None and _MASS_WORD.fullmatch(plain.strip("(). ")) is None
    return False


def fuel_of(items: Iterable[dict[str, Any]], record_index: Any) -> str | None:
    """The fuel the read names for the record at ``record_index``, or None."""

    return next((str(i["normalized_value"]) for i in items if i.get("field_name") == "fuel_type"
                 and i.get("record_index") == record_index and not _blank(i.get("normalized_value"))), None)


def refused_units(record: dict[str, Any], canonical_type_id: str) -> list[str]:
    """The parts of a record Accept refuses for their unit (``partly_read_unit``), named as ``missing_fields`` names
    them."""

    fuel = None if _blank(record.get("fuel")) else str(record["fuel"])
    out = [f"{name}.unit" for name in ("quantity", "quantity_second") if record[name] is not None
           and partly_read_unit(canonical_type_id, "activity_quantity", record[name]["unit"], fuel)]
    return out + [f"other_values.{one['id']}.unit" for one in record["other_values"]
                  if partly_read_unit(canonical_type_id, one["type"], one.get("unit"), fuel)]


def missing_fields(record: dict[str, Any], canonical_type_id: str) -> list[str]:
    """What Accept needs and the record lacks (a quantity's unit the calculation can't read is lacking too)
    (sheet rows 18-22 and the mockup): the Level 2 (Scope 1), the period's two
    dates or the date, the quantity's number and unit (not where a mobile record holds a distance instead), the second
    quantity's number and unit when it is shown, and each other value's label and value (number and unit when it has a
    unit). Reference information and the description are not required."""

    out: list[str] = []
    if TYPES[canonical_type_id]["level2"] and record["fuel"] is None:
        out.append("fuel")
    if record["date_kind"] == PERIOD:
        out += [f for f in ("period_start", "period_end") if record[f] is None]
    elif record["date"] is None:
        out.append("date")
    distance = any(o["type"] == DISTANCE and o["number"] is not None and o["unit"] is not None
                   for o in record["other_values"])
    for name in ("quantity", "quantity_second"):
        pair = record[name]
        if pair is None or (name == "quantity" and distance and pair["number"] is None):
            continue
        out += [f"{name}.{part}" for part in ("number", "unit")
                if pair[part] is None or (part == "unit" and unreadable_unit(canonical_type_id, pair[part]))]
    for one in record["other_values"]:
        if one["label"] is None:
            out.append(f"other_values.{one['id']}.label")
        if one["type"] in VALUE_ONLY:
            if one["value"] is None:
                out.append(f"other_values.{one['id']}.value")
        else:
            out += [f"other_values.{one['id']}.{part}" for part in ("number", "unit") if one[part] is None]
    return out


def decision_values(canonical_type_id: str, record: dict[str, Any], fuel: Any = None,
                    one_date: bool = False) -> list[tuple[str, Any, str | None, dict[str, Any] | None]]:
    """(field name, value, unit, place) for each value of the record the read has a field for: what Accept decides on.
    ``place`` is the highlight location the record holds for that value (the decision's ``reviewed_location``), or None:
    a pair's number is on its own field, the unit of the activity quantity on ``activity_unit``. Other values and pairs
    the reviewer made have no field (but see below), and the description has none: they are kept with the record. ``fuel``: the value of
    the read's fuel field (the fuel of the record's Level 2, or for electricity the energy type as it stands). A Reference
    line the reviewer added under a known label is a value of that field where the read's own line holds none."""

    config = TYPES[canonical_type_id]
    out: list[tuple[str, Any, str | None, dict[str, Any] | None]] = []
    if fuel is not None:
        out.append((config["fuel"], fuel, None, to_place(record.get("fuel_location"))))
    if record["date_kind"] == PERIOD:
        for name, key in zip(config["dates"], ("period_start", "period_end")):
            if record[key] is not None:
                out.append((name, record[key], None, to_place(record.get("period_location"))))
    elif record["date"] is not None:
        # a read that gave one printed date as both ends of a period keeps both: the calculation reads them
        names = [config["date"]] if config["date"] else list(config["dates"] if one_date else config["dates"][:1])
        out += [(str(name), record["date"], None, to_place(record.get("date_location"))) for name in names]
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
    filled: set[str] = set()
    for pair in record["reference"]:
        name = str(pair["id"]).removeprefix("ref-") if str(pair["id"]).startswith("ref-") else ""
        if name in named and pair["value"] is not None:
            filled.add(name)
            out.append((name, pair["value"], None, to_place(pair.get("location"))))
    out += [(name, pair["value"], None, to_place(pair.get("location")))
            for name, pair in _typed_reference(canonical_type_id, record) if name not in filled]
    return out


def _typed_lines(canonical_type_id: str, record: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The Reference lines the reviewer added under the label of a field the document type reads, by field name. A line
    the read filled (``ref-``) is not one of these."""

    fields = {" ".join(label.casefold().split()): name for name, label in _reference_of(canonical_type_id)}
    found: dict[str, list[dict[str, Any]]] = {}
    for pair in record["reference"]:
        name = fields.get(" ".join(str(pair.get("label") or "").casefold().split()))
        if name and pair["value"] is not None and not str(pair["id"]).startswith("ref-"):
            if name != "facility_name" or _norm_text(pair["value"]):  # a blank or "-" line names no facility
                found.setdefault(name, []).append(pair)
    return found


def _agree(name: str, pairs: list[dict[str, Any]]) -> bool:
    same = _norm_text if name == "facility_name" else lambda value: " ".join(str(value).casefold().split())
    return len({same(p["value"]) for p in pairs}) == 1


def _typed_reference(canonical_type_id: str, record: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """(field name, pair) for each field the reviewer typed a Reference line for ("Facility or site name"): its value is
    that field's. Two such lines that disagree give the field neither: which one is meant is never guessed."""

    return [(name, pairs[0]) for name, pairs in _typed_lines(canonical_type_id, record).items() if _agree(name, pairs)]


def typed_names(canonical_type_id: str, record: dict[str, Any], name: str) -> list[str]:
    """What the typed lines say ``name`` is (the facility's name or its address), for a record that holds it only by them
    (the read's own line, where it still holds a value, is the one that counts)."""

    if any(pair["id"] == f"ref-{name}" and pair["value"] is not None for pair in record["reference"]):
        return []
    return [str(p["value"]) for p in _typed_lines(canonical_type_id, record).get(name) or []]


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


def usage_fields(canonical_type_id: str) -> set[str]:
    """The fields of a total that come only from the records added up in it: a record whose quantity was rejected gives
    it no second quantity, dates or other value (its fuel and Reference information are still the document's)."""

    config = TYPES[canonical_type_id]
    return record_fields(canonical_type_id) - {config["fuel"], "activity_quantity", *(n for n, _ in _reference_of(canonical_type_id))}


def standing_fuel(canonical_type_id: str, items: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> Any:
    """The read's fuel (electricity: energy type) as it stands, None when there is none or the records disagree."""

    found = _merged(canonical_type_id, items, decisions)[0].get(TYPES[canonical_type_id]["fuel"])
    return None if found is None or _blank(found[0]) else found[0]


def overlay(canonical_type_id: str, draft: dict[str, Any], items: list[dict[str, Any]], decisions: list[dict[str, Any]],
            fields: set[str], level2: str | None = None, one_date: bool = False) -> tuple[dict[str, Any], list[str]]:
    """The draft with the value of each field in ``fields`` (decided one by one since the draft was saved) taken from the
    decisions as they stand, and the names of the record's values that changed: ``fuel``, ``period_start``,
    ``period_end``, ``date``, ``quantity.number``, ``quantity.unit``, ``quantity_second``, ``other-heat_content``,
    ``ref-<field>``. Only the exact value of each field is replaced: every other value of the draft is kept."""

    config = TYPES[canonical_type_id]
    stand, places, _further, several = _merged(canonical_type_id, items, decisions)
    current = derived(canonical_type_id, items, decisions, level2)
    # a value decided one by one takes the place of that decision, not the draft's (``places``)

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
            if config["level2"]:
                out["fuel"] = current["fuel"]
                out["fuel_location"] = place(name)
                changed.append("fuel")
        # PRO-176: ``one_date``, the draft was made on a read of one printed date. Its Date box holds both ends of the
        # period, so a change to either is shown as the values now are, never dropped or written over the other.
        elif (several or (one_date and kind == DATE)) and (name in config["dates"] or name == config["date"]):
            for key in ("date_kind", "period_start", "period_end", "date", "period_location", "date_location"):
                if out.get(key) != current[key] and key in ("period_start", "period_end", "date"):
                    changed.append(key)
                out[key] = current[key]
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
        elif several and name in ("activity_quantity", "activity_unit"):  # the figure as it adds up now, its unit with it
            changed += [f"quantity.{part}" for part in ("number", "unit")
                        if out["quantity"][part] != current["quantity"][part] and f"quantity.{part}" not in changed]
            out["quantity"] = {**current["quantity"]}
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
            def of_field(pair: dict[str, Any]) -> bool:
                return pair["id"] == pair_id or (several and str(pair["id"]).startswith(f"{pair_id}-r"))

            out["reference"] = [p for p in out["reference"] if not of_field(p)] + \
                [p for p in current["reference"] if of_field(p)]
            changed.append(pair_id)
    return out, changed


FIGURES = ("quantity", "quantity_second", "date_kind", "period_start", "period_end", "date", "period_location",
           "date_location")


def same_day_both_ways(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether one record holds a day as a Date and the other the same day as a Period that starts and ends on it:
    the same value (PRO-176: a saved or accepted record of before keeps its meaning)."""

    def days(record: dict[str, Any]) -> tuple[Any, Any]:
        if record.get("date_kind") == DATE:
            return record.get("date"), record.get("date")
        return record.get("period_start"), record.get("period_end")

    first, last = days(a)
    return a.get("date_kind") != b.get("date_kind") and first is not None and first == last and days(b) == (first, last)


def differences(before: dict[str, Any], now: dict[str, Any]) -> list[str]:
    """The names (as ``overlay`` gives them) of the values two versions of the record differ in, places left out."""

    keys = ("fuel",) if same_day_both_ways(before, now) else ("fuel", "period_start", "period_end", "date")
    names = [k for k in keys if before.get(k) != now.get(k)]
    names += [f"quantity.{part}" for part in ("number", "unit") if before["quantity"][part] != now["quantity"][part]]

    def pair(record: dict[str, Any]) -> tuple[Any, Any] | None:
        second = record.get("quantity_second")
        return (second["number"], second["unit"]) if second else None

    def listed(record: dict[str, Any], key: str) -> dict[str, tuple[Any, ...]]:
        return {str(o["id"]): (o.get("number"), o.get("unit"), o.get("value")) for o in record.get(key) or []}

    if pair(before) != pair(now):
        names.append("quantity_second")
    for key in ("other_values", "reference"):
        old, new = listed(before, key), listed(now, key)
        names += [i for i in dict.fromkeys([*old, *new]) if old.get(i) != new.get(i)]
    return names


def refreshed(before: dict[str, Any], now: dict[str, Any]) -> dict[str, Any]:
    """``before``, made of other records of the document, with every value the read gives taken from ``now`` (the figures,
    the dates, the other values and Reference pairs that have a read field) and the fuel: one the reviewer typed was for
    those records. What only the reviewer wrote is kept: the description, carbon content, the generic values and their own
    Reference pairs."""

    return {
        **before, **{k: now[k] for k in (*FIGURES, "fuel", "fuel_location")},
        "other_values": [o for o in now["other_values"] if o["type"] in FIELD_OF_OTHER]
        + [o for o in before.get("other_values") or [] if o["type"] not in FIELD_OF_OTHER],
        "reference": [*now["reference"], *(p for p in before.get("reference") or []
                                           if not str(p["id"]).startswith("ref-"))],
    }
