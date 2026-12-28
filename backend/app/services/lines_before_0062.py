"""PRO-97: the Level 2s of an engagement that existed before the Company-wide default and hold reviewer work.

Migration 0062 works them out once and stores them in ``engagements.lines_before_0062``: a column of its own, so code
from before it neither refuses nor drops the list when it saves settings. ``engagement_service`` reads it into the
loaded engagement's ``settings["linesBefore0062"]`` (never stored there, never in a response). A Level 2 named there
keeps the lines it had (one per Setup facility, or its vehicle groups), so no key, figure, count or sign-off moves and no saved
work is left behind; a plan entry made later (the lines suggested again, when the user asks) takes over like any other.
Every other Level 2 has its Company-wide line.

Reviewer work is anything a person saved against a line (a company figure, a factor-source pick, a line decision, a
sign-off, examination, note, finding, request or task, a note on one of its calculation boxes, a line they made or
deleted) or on a document (a placement or
facility they chose, a value they accepted or edited). Pure: no I/O.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any
from urllib.parse import unquote

from backend.app.reference.emission_factor_loader import EmissionFactorReference
from backend.app.services import calculation_lines as cl
from backend.app.services import document_record as rec
from backend.app.services import document_total as dt
from backend.app.services.comment_service import box_prefix
from backend.app.services.engagement_recalculation_service import parse_inputs, setup_facilities
from backend.app.services.line_plan import LinePlan, read_plan
from backend.app.services.reviewed_evidence import (
    ReviewedRecord,
    group_reviewed_records,
    reviews_for_latest_type,
    without_retracted,
)

SETTINGS_KEY = "linesBefore0062"  # on a loaded engagement only
ALL = "*"  # every Level 2 is kept: the migration could not read the engagement
_KEY = re.compile(r"(?<![a-z0-9-])(?:s1|s2|biogenic):(stationary|mobile|fugitive|process|purchased_energy|biogenic)"
                  r":([a-z0-9-]+):[a-z0-9]")
_DOCUMENT_CHOICES = ("placements", "placedOn", "facilityId")
_BOX = re.compile(r"\b([0-9a-f]{40}):")  # a ``calc_box`` note's target: its line key's hash, then the box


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
                   ref: EmissionFactorReference, company: str | None = None, *, with_lines: bool = False) -> list[str]:
    """The Level 2s (``<category>:<level2>``) to keep. ``work``: every saved item that may name a line (its key and
    payload, any shape). ``documents``: each as (document, extraction results oldest first, review decisions oldest
    first, its saved decision). ``with_lines``: also ``line:<key>`` for each vehicle line of a kept Level 2 as it was,
    so a line made later is told apart (``vehicle_data.before_0062``)."""

    kept: set[str] = set()
    named = [work, {k: v for k, v in settings.items() if k not in ("calculationLines", SETTINGS_KEY)}]
    text = json.dumps(named, default=str)
    for category, level2 in _KEY.findall(text):
        kept.add(cl.level2_id(category, level2))
    boxes = set(_BOX.findall(text))  # a box note names its line by a hash, so the old line keys are needed
    inputs = parse_inputs(dict(settings))
    facilities = setup_facilities(dict(settings))
    every: list[ReviewedRecord] = []

    def place(record: ReviewedRecord, decisions: dict[str, dict[str, Any]], plan: LinePlan | None) -> cl.RecordPlacement:
        return cl.place_record(record, ref=ref, facilities=facilities, decisions=decisions,
                               vehicle_groups=inputs.vehicle_groups, fuel_choices=inputs.fuel_choices,
                               company=company, plan=plan)

    saved: dict[str, dict[str, Any]] = {}
    for document, results, reviews, item in documents:
        by_person = chosen_by_a_person(item, reviews)
        if not results or not (by_person or boxes or with_lines):
            continue
        document_id = str(document.get("document_id"))
        saved[document_id] = dict(item or {})
        latest = results[-1]
        canonical = str(latest.get("canonical_type_id") or "")
        items = latest.get("items") or []
        standing = reviews_for_latest_type(results, reviews)
        # the read's records, and those that count (an accepted total, whose fuel the reviewer may have typed)
        records = [*group_reviewed_records(dict(document), canonical, items, standing),
                   *dt.counted(dict(document), canonical, items, standing,
                               dt.Placing(lambda: ref, facilities, {document_id: saved[document_id]},
                                          inputs.vehicle_groups, inputs.fuel_choices, company),
                               state=(item or {}).get(rec.KEY)).records]
        every.extend(records)
        if by_person:
            for record in records:
                found = place(record, saved, None)
                if found.category and found.level2:
                    kept.add(cl.level2_id(found.category, found.level2))
    if boxes:  # the lines as they were before the split, and as they are now
        for plan in (LinePlan(kept=frozenset({ALL})), read_plan(dict(settings))):
            placed = [place(record, saved, plan) for record in every]
            lines = [*cl.default_lines(placed, facilities, inputs.vehicle_groups, plan),
                     *cl.user_lines(dict(settings))]
            kept.update(cl.level2_id(ln.category, ln.level2) for ln in lines if box_prefix(ln.key) in boxes)
    if with_lines and kept:
        plan = replace(read_plan(dict(settings)), kept=frozenset(kept))
        placed = [place(record, saved, plan) for record in every]
        kept |= {f"line:{ln.key}" for ln in [*cl.default_lines(placed, facilities, inputs.vehicle_groups, plan),
                                             *cl.user_lines(dict(settings))]
                 if ln.family == "mobile" and cl.level2_id(ln.category, ln.level2) in kept}
    return sorted(kept)


def task_links(links: Iterable[str | None]) -> list[str]:
    """Tasks' links, decoded: a link to a line holds its key URL-encoded."""

    return [unquote(link) for link in links if link]
