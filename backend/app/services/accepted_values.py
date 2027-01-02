"""PRO-105: the line's Accepted values table, one row per accepted record, sorted by Period / Date.

Claire's "Data Point Review" sheet, rows 8-15 (the Accepted Values structure) and F2:H10 (the rules). A record is the
one record of a document (PRO-101, ``services/document_record``): it is accepted while its Accept holds
(``document_total.counted``). Values not yet accepted do not show. Each value comes from the record as the reviewer
accepted it, the sign-off gives who and when, and the document is the source.

Pure: it reads the loaded documents, nothing else.
"""

from __future__ import annotations

from typing import Any

from backend.app.services import document_record as rec
from backend.app.services.bill_alternate import ALTERNATE_FIELD
from backend.app.services.calc_trace.panel_shape import period_text
from backend.app.services.document_total import Accept
from backend.app.services.engagement_setup import initials_of_signer
from backend.app.services.printed_values import same
from backend.app.services.reviewed_evidence import ReviewedRecord

COLUMNS = ("period_date", "activity_quantity", "other_values", "description", "source", "accepted_by")


def _pair(pair: dict[str, Any] | None) -> dict[str, Any] | None:
    if not pair or (pair.get("number") is None and not pair.get("unit")):
        return None
    return {"number": pair.get("number"), "unit": pair.get("unit")}


def _printed(pair: dict[str, Any] | None, record: ReviewedRecord | None) -> dict[str, Any]:
    """``{"printed": {number, unit}}`` of a stored figure its document prints in another unit (PRO-161), else ``{}``."""

    if pair is None or record is None:
        return {}
    for of in [record, *(record.parts or [])]:
        for name in ("activity_quantity", ALTERNATE_FIELD, "heat_content"):
            read = of.fields.get(name)
            if read is not None and (p := read.printed) is not None and p.unit == pair["unit"] and same(p.value, pair["number"]):
                return {"printed": {"number": p.number, "unit": p.printed_unit or None}}
    return {}


def _held(location: dict[str, Any] | None, document_id: str, file_name: str | None) -> dict[str, Any] | None:
    """The highlight location the record holds for a value (PRO-102), shown as a value's ``source`` is."""

    place = rec.to_place(location)
    if place is None:
        return None
    box = place.get("bounding_box")
    return {"document_id": document_id, "file_name": file_name, "candidate_id": None, "page": place.get("page_number"),
            "sheet": place.get("sheet_name") or None, "cell": place.get("cell_or_range") or None,
            "line": place.get("line"), "highlight": box if isinstance(box, dict) else None}


def _with_source(pair: dict[str, Any] | None, field_name: str | None, place_of: Any, held: dict[str, Any] | None,
                 unit_held: dict[str, Any] | None, unit_field: str | None = None) -> dict[str, Any] | None:
    """The value with where it was read (``place_of(field name)``: the document, page, sheet and cell, and the highlight;
    else ``held``, the location the record holds for it); ``source`` is None when neither exists. A pair's unit has its
    own ``unit_source``, as ``source`` is: where the unit's field was read or reviewed (``unit_field``, the quantity's
    ``activity_unit``), else the location the record holds for the unit (PRO-102)."""

    if pair is None:
        return None
    return {**pair, "source": (place_of(field_name) if field_name else None) or held, "unit_source": (place_of(unit_field) if unit_field else None) or unit_held}


def row_of(document_id: str, file_name: str | None, source: Any, accept: Accept,
           place_of: Any = lambda _field: None, settings: dict[str, Any] | None = None, record: ReviewedRecord | None = None) -> dict[str, Any]:
    draft = accept.record
    if draft["date_kind"] == rec.DATE:
        period = period_text(draft.get("date"), draft.get("date"))
    else:
        period = period_text(draft.get("period_start"), draft.get("period_end"))
    def held(location: dict[str, Any] | None) -> dict[str, Any] | None:
        return _held(location, document_id, file_name)

    def quantity(name: str, field_name: str) -> dict[str, Any] | None:
        pair = draft.get(name) or {}
        shown = _pair(draft.get(name))
        return _with_source(None if shown is None else {**shown, **_printed(shown, record)}, field_name, place_of, held(pair.get("number_location")),
                            held(pair.get("unit_location")), "activity_unit" if name == "quantity" else None)

    quantities = [p for p in (quantity("quantity", "activity_quantity"), quantity("quantity_second", ALTERNATE_FIELD))
                  if p is not None and p["number"] is not None]  # a rejected quantity leaves only its unit
    others = []
    for o in draft.get("other_values") or []:
        others.append({
            "label": o.get("label"), "number": o.get("number"), "unit": o.get("unit"), "value": o.get("value"),
            **_printed({"number": o.get("number"), "unit": o.get("unit")}, record),
            "source": (place_of(rec.FIELD_OF_OTHER[o["type"]]) if o.get("type") in rec.FIELD_OF_OTHER else None)
            or held(o.get("location") if o.get("type") in rec.VALUE_ONLY else o.get("number_location")),
            "unit_source": held(o.get("unit_location"))})
    return {
        "period_date": period,
        "activity_quantity": quantities,
        "other_values": others,
        "description": draft.get("description") or None,
        "source": {"document_id": document_id, "file_name": file_name, **source},
        "accepted_by": {"name": accept.by, "initials": initials_of_signer(settings, accept.by, accept.initials), "at": accept.at},
    }


def sort_key(row: dict[str, Any]) -> tuple[str, str, str]:
    """By Period / Date (its start, earliest first, a record with no date last), then by file name."""

    text = row["period_date"]
    if text is None:
        return ("9999", "", str(row["source"]["file_name"] or ""))
    month, day, year = text.split(" ")[0].split("/")
    return (year, f"{month}{day}", str(row["source"]["file_name"] or ""))


def columns_of(rows: list[dict[str, Any]]) -> list[str]:
    """The columns the accepted values trigger: Other values and Description only when a record has one (sheet D12,
    D13); the others always."""

    out = []
    for column in COLUMNS:
        if column in ("other_values", "description") and not any(row[column] for row in rows):
            continue
        out.append(column)
    return out


def accepted_values(on_line: list[tuple[Any, list[ReviewedRecord]]], source_of: Any, place_of: Any = None,
                    settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """``on_line``: (document, the records of it on the line). One row for each Accept that holds on a record of the line:
    a document's accepted total, or its record's own values. A document whose accepted record is on another line has no
    row here: each line shows only its own values (sheet, Supporting Documents). ``source_of(record)``: where the
    record's activity quantity was read (page, sheet and cell). ``place_of(record, field name)``: where one value of the
    record was read, with its document and highlight, or None."""

    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, Any]] = set()
    for doc, records in on_line:
        for accept in doc.accepts:
            mine = next((r for r in records if (r.record_index, r.holds_total) == (accept.record_index, accept.total)), None)
            if mine is None or (doc.document_id, accept.record_index) in seen:
                continue
            if not accept.total and (counting := mine.fields.get("activity_quantity")) is not None \
                    and counting.status == "rejected":
                continue  # the quantity that counts was turned down: the line counts nothing of this record
            seen.add((doc.document_id, accept.record_index))
            rows.append(row_of(doc.document_id, doc.document.get("file_name"), source_of(mine), accept,
                               (lambda name, rec_=mine, d=doc: place_of(d, rec_, name)) if place_of else (lambda _n: None), settings, mine))
    rows.sort(key=sort_key)
    return {"columns": columns_of(rows), "rows": rows}
