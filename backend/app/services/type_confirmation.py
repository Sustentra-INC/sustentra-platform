"""The hold on a document's values while its type is in dispute (DB-5).

With the AI double-check on (``S1_AI_ROUTING_SHADOW``), when Sustentra's AI reads another type than the rules did, every
value of that read carries the flag ``type_unconfirmed``. It is not informational, so "accept all" leaves those values for
a person, who confirms the type (``POST .../documents/{id}/type-confirmation``). The type itself is never changed here.

The flag is written add-only, when the values are read. It is lifted when they are served: a value of a result whose
(document, canonical type) has a confirmation is shown without it, so stored results never change and a re-read as the
same type stays confirmed. A confirmation that cannot be looked up leaves the flag on (the safe side).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("sustentra.type_confirmation")

TYPE_UNCONFIRMED = "type_unconfirmed"


def hold_values(extraction_result: dict[str, Any]) -> dict[str, Any]:
    """The result with ``type_unconfirmed`` on every item (the same result when it has none). Never changes the input."""

    items = extraction_result.get("items")
    if not isinstance(items, list) or not items:
        return extraction_result
    held: list[Any] = []
    for item in items:
        if not isinstance(item, dict):
            held.append(item)
            continue
        flags = item.get("validation_flags")
        flags = list(flags) if isinstance(flags, (list, tuple)) else []
        if TYPE_UNCONFIRMED not in flags:
            flags.append(TYPE_UNCONFIRMED)
        held.append({**item, "validation_flags": flags})
    return {**extraction_result, "items": held}


def _has_hold(record: dict[str, Any]) -> bool:
    return any(isinstance(i, dict) and isinstance(i.get("validation_flags"), (list, tuple))
               and TYPE_UNCONFIRMED in i["validation_flags"] for i in record.get("items") or [])


def lift_confirmed(records: list[dict[str, Any]], store: Any | None) -> list[dict[str, Any]]:
    """``records`` (extraction results) with ``type_unconfirmed`` removed from the items of every result whose document
    and type a person has confirmed. A result with no hold, or with no organization, is returned as it is."""

    if store is None or not any(_has_hold(r) for r in records):
        return records
    by_org: dict[str, set[str]] = {}
    for record in records:
        if _has_hold(record) and record.get("org_id") and record.get("document_id"):
            by_org.setdefault(str(record["org_id"]), set()).add(str(record["document_id"]))
    confirmed: dict[str, set[tuple[str, str]]] = {}
    for org_id, document_ids in by_org.items():
        try:
            confirmed[org_id] = store.confirmed_pairs(org_id, sorted(document_ids))
        except Exception as exc:  # the hold stays on: a lookup that failed never lifts it
            logger.warning("type_confirmations_unavailable", extra={"error_type": type(exc).__name__})
    out: list[dict[str, Any]] = []
    for record in records:
        pair = (str(record.get("document_id")), str(record.get("canonical_type_id")))
        if _has_hold(record) and pair in confirmed.get(str(record.get("org_id")), set()):
            items = []
            for item in record.get("items") or []:
                if isinstance(item, dict) and isinstance(item.get("validation_flags"), (list, tuple)):
                    item = {**item, "validation_flags": [f for f in item["validation_flags"] if f != TYPE_UNCONFIRMED]}
                items.append(item)
            record = {**record, "items": items}
        out.append(record)
    return out
