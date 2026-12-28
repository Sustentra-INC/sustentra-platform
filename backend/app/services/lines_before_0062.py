"""PRO-97: the Level 2s of an engagement that existed before the Company-wide default and hold reviewer work.

Migration 0062 works them out once and stores them as ``settings["linesBefore0062"]``. A Level 2 named there keeps the
lines it had (one per Setup facility, or its vehicle groups), so no key, figure, count or sign-off moves and no saved
work is left behind; a plan entry made later (the lines suggested again, when the user asks) takes over like any other.
Every other Level 2 has its Company-wide line.

Reviewer work is anything a person saved against a line (a company figure, a factor-source pick, a line decision, a
sign-off, examination, note, finding or request, a line they made or deleted) or on a document (a placement or
facility they chose, a value they accepted or edited). Pure: no I/O.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from backend.app.reference.emission_factor_loader import EmissionFactorReference
from backend.app.services import calculation_lines as cl
from backend.app.services.engagement_recalculation_service import parse_inputs, setup_facilities
from backend.app.services.reviewed_evidence import (
    group_reviewed_records,
    reviews_for_latest_type,
    without_retracted,
)

SETTINGS_KEY = "linesBefore0062"
_KEY = re.compile(r"(?<![a-z0-9-])(?:s1|s2|biogenic):(stationary|mobile|fugitive|process|purchased_energy|biogenic)"
                  r":([a-z0-9-]+):[a-z0-9]")
_DOCUMENT_CHOICES = ("placements", "placedOn", "facilityId")


def chosen_by_a_person(document_item: Mapping[str, Any] | None, reviews: Iterable[Mapping[str, Any]]) -> bool:
    """Whether a document holds reviewer work: ``document_item`` is its saved decision, ``reviews`` its values'."""

    return any((document_item or {}).get(name) for name in _DOCUMENT_CHOICES) \
        or any(r.get("decision") in ("accepted", "edited") for r in without_retracted([dict(r) for r in reviews]))


def counts_as_work(kind: str, payload: Mapping[str, Any]) -> bool:
    """Whether a saved workpaper item can be reviewer work: a calculation-line stream holding only a suggestion is not,
    since nobody decided anything on it."""

    record = payload.get("record") or {}
    return kind != "calc_line" or bool(record.get("decision") or record.get("history"))


def levels_of_work(settings: Mapping[str, Any], work: Iterable[Any],
                   documents: Iterable[tuple[Mapping[str, Any], list[dict[str, Any]], list[dict[str, Any]],
                                             Mapping[str, Any] | None]],
                   ref: EmissionFactorReference, company: str | None = None) -> list[str]:
    """The Level 2s (``<category>:<level2>``) to keep. ``work``: every saved item that may name a line (its key and
    payload, any shape). ``documents``: each as (document, extraction results oldest first, review decisions oldest
    first, its saved decision)."""

    kept: set[str] = set()
    named = [work, {k: v for k, v in settings.items() if k not in ("calculationLines", SETTINGS_KEY)}]
    for category, level2 in _KEY.findall(json.dumps(named, default=str)):
        kept.add(cl.level2_id(category, level2))
    inputs = parse_inputs(dict(settings))
    facilities = setup_facilities(dict(settings))
    for document, results, reviews, item in documents:
        if not results or not chosen_by_a_person(item, reviews):
            continue
        document_id = str(document.get("document_id"))
        latest = results[-1]
        records = group_reviewed_records(dict(document), str(latest.get("canonical_type_id") or ""),
                                         latest.get("items") or [], reviews_for_latest_type(results, reviews))
        for record in records:
            place = cl.place_record(record, ref=ref, facilities=facilities, decisions={document_id: dict(item or {})},
                                    vehicle_groups=inputs.vehicle_groups, fuel_choices=inputs.fuel_choices,
                                    company=company)
            if place.category and place.level2:
                kept.add(cl.level2_id(place.category, place.level2))
    return sorted(kept)
