"""The Evidence tree and a calculation line's schedule, built from the same reads the
recalculation uses (documents, extraction results, review decisions: injected seams).

All rules live in ``calculation_lines`` (pure); this module gathers the inputs and shapes
the two responses. It writes nothing; its one log line is a progress store that could not be read.
"""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from backend.app.domain import fuel_units
from backend.app.reference.emission_factor_loader import EmissionFactorReference, default_emission_factor_reference
from backend.app.services import accepted_values, ai_facility, ai_value_check
from backend.app.services import calculation_lines as cl
from backend.app.services import document_record as rec
from backend.app.services import document_total as dt
from backend.app.services import printed_values
from backend.app.services import line_plan
from backend.app.services import category_lock, data_quality_checks, evidence_cache, partly_read, request_origin
from backend.app.services.document_reads import DocumentReads, gc_paused
from backend.app.services.ai_read_progress import summary as ai_read_summary
from backend.app.services.halt_text import NOT_HALTED, document_halt, earlier_values, with_read_outcome
from backend.app.services.engagement_setup import team_initials_for
from backend.app.services.engagement_recalculation_service import (
    EngagementRecalculationService,
    company_dimension,
    parse_inputs,
    record_key_of,
    setup_facilities,
)
from backend.app.services.reviewed_evidence import (
    AI_SUGGESTED,
    REVIEWED,
    THERMAL,
    VALUE_CHANGED,
    ReviewedRecord,
    _norm_text as norm_text,
    reviews_for_latest_type,
    set_aside_reason,
    supersede_edges,
    superseded_ids,
    to_date,
    to_number,
)

logger = logging.getLogger("sustentra.evidence_tree")

IDENTIFIERS = (("Facility", "facility_name"), ("Service address", "service_address"),
               ("Account number", "account_number"), ("Meter number", "meter_number"),
               ("Statement date", "statement_date"))
# Facility and the statement date apply to every line (every bill carries a date); the address, account and
# meter number are printed on utility bills, so they apply only to lines fed by one: metered natural gas,
# electricity, steam, heat and cooling.
UTILITY_ONLY = {"service_address", "account_number", "meter_number"}
# The schedule's optional columns, in order: (key, label, extracted field name). A column shows
# only when a row on the line has a value. No extractor produces these fields yet (a column
# appears as soon as one does).
EXTRA_COLUMNS = (("heat_content", "Heat content (HHV)", "heat_content"),
                 ("carbon_content", "Carbon content", "carbon_content"),
                 ("vehicle_type", "Vehicle type", "vehicle_type"),
                 ("model_year", "Model year", "model_year"),
                 ("on_or_non_road", "On-road or non-road", "on_or_non_road"),
                 ("distance", "Distance", "distance"))
THERMAL_LEVEL2 = tuple(level2 for level2, _ in cl.THERMAL_LEVEL2.values())
ACTIVITY_NOTES = {
    "stationary": "fuel quantity combusted", "biogenic": "fuel quantity combusted",
    "mobile": "fuel use quantity",
    "contractual": "certificates retired (MWh)",
}  # fugitive and process lines have no note
# Plain labels for the fields a record can still be waiting on (the recalculation's awaiting_review).
FIELD_LABELS = {"fuel_type": "Fuel type", "activity_quantity": "Activity quantity", "energy_type": "Energy type",
                "refrigerant_type": "Refrigerant type", "refrigerant_added": "Refrigerant added",
                "equipment_capacity": "Equipment capacity", "refrigerant_recovered": "Refrigerant recovered",
                "service_type": "Service type", "technician": "Technician",
                "alternate_quantity": "Second quantity on the bill", "quantity_basis": "Quantity that counts",
                "service_period_start": "Service period start", "service_period_end": "Service period end"}
# A review decision -> the history action the page words ("edited" is "corrected", or "added" when the
# extractor found nothing and the reviewer keyed the value).
ACTIONS = {"accepted": "accepted", "edited": "corrected", "rejected": "rejected",
           "needs_more_evidence": "asked_for_more_evidence"}
HISTORY_CAP = 200
HISTORY_FIELD_LABELS = {**{name: label for label, name in IDENTIFIERS}, **{name: label for _, label, name in EXTRA_COLUMNS},
                        **FIELD_LABELS}


@dataclass
class DocState:
    document: dict[str, Any]
    document_id: str
    canonical_type_id: str | None
    extracted_at: str | None
    records: list[ReviewedRecord]
    slots: list[cl.Slot] = field(default_factory=list)
    facility_ids: list[str | None] = field(default_factory=list)  # the Setup facility of each record
    # why a record's account or meter number could not place it ("Account 4417-2290-31 is listed on two facilities")
    facility_notes: list[str | None] = field(default_factory=list)
    facility_address_differs: list[tuple[str, str] | None] = field(default_factory=list)
    # how each record's Setup facility was found, and for an ambiguous number the facilities it points at
    facility_basis: list[dict[str, Any] | None] = field(default_factory=list)
    facility_candidates: list[list[dict[str, str]]] = field(default_factory=list)
    default_slots: list[cl.Slot] = field(default_factory=list)  # where it is filed before the reviewer's moves
    # records shown beside the document's others (``_shown_slots``): never used to save a move or to count
    follows: set[int] = field(default_factory=set)
    # Claude's suggested facility for a bill that names none (a suggestion, not a placement: services/ai_facility.py)
    facility_suggestion: dict[str, Any] | None = None
    # the document's latest pipeline run says its read stopped with nothing to review (``halted``, ``halt_code``,
    # ``halt_reason``: services/halt_text.document_halt)
    # the Accepts that hold, each on its record (``document_total.counted``)
    accepts: list[dt.Accept] = field(default_factory=list)
    halt: dict[str, Any] = field(
        default_factory=lambda: {**NOT_HALTED, "read_outcome": None, "values_from_earlier_read": False,
                                 "partly_read": False, "partly_read_reason": [], "partly_read_resolved": None})


@dataclass
class Loaded:
    docs: list[DocState]
    set_aside: list[dict[str, Any]]
    system: list[cl.CalculationLine]
    lines: list[cl.CalculationLine]
    facilities: list[dict[str, Any]]
    period: tuple[date | None, date | None]
    vehicle_groups: list[dict[str, Any]] = field(default_factory=list)
    company: str | None = None  # the engagement's own company: "Company - Site" names are matched by their site
    # Documents set aside (withdrawn, duplicate, replaced): not on any line, but a move saved for one is
    # still kept (``default_slots`` only), so a document that comes back is filed as its owner left it.
    aside: list[DocState] = field(default_factory=list)


def _iso(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _duplicate_of(decision: dict[str, Any] | None) -> dict[str, Any] | None:
    """The document a decision's duplicate relationship names, and whether the system found it an exact copy (B6): an
    exact one wins over a reviewer's own mark. None when the decision has no duplicate relationship."""

    rels = (decision or {}).get("relationships")
    found = [r for r in (rels if isinstance(rels, list) else [])
             if isinstance(r, dict) and r.get("kind") == "duplicate" and r.get("otherDocumentId")]
    if not found:
        return None
    pick = next((r for r in found if r.get("exact")), found[0])
    return {"document_id": str(pick["otherDocumentId"]), "exact": bool(pick.get("exact"))}


def superseded_by(decisions: dict[str, dict[str, Any]]) -> dict[str, str]:
    """document id -> the document that replaces it (the first, in a stable order), whichever side the reviewer
    wrote it from (``reviewed_evidence.supersede_edges``)."""

    return supersede_edges(decisions)


class EvidenceTreeService:
    def __init__(self, upload_service: Any, pipeline_service: Any, review_service: Any,
                 reference: EmissionFactorReference | None = None) -> None:
        self._upload = upload_service
        self._pipeline = pipeline_service
        self._reviews = review_service
        self._reference = reference

    @property
    def reference(self) -> EmissionFactorReference:
        if self._reference is None:
            self._reference = default_emission_factor_reference()
        return self._reference

    async def cache_stamp(self, db: Any, engagement: dict[str, Any], *, fresh: bool = False) -> str | None:
        """The digest the Evidence cache keeps this engagement's results under (None: do not cache)."""

        return await evidence_cache.stamp(db, engagement, self._upload, self._pipeline, self._reviews, fresh=fresh)

    def document_targets(self, engagement: dict[str, Any], document: dict[str, Any], results: list[dict[str, Any]],
                         reviews: list[dict[str, Any]], decision: dict[str, Any] | None) -> list[str]:
        """The places ONE document is filed in (its default places with the reviewer's saved moves applied), read from
        that document alone, not the whole tree. A move onto a line this document alone cannot vouch for is kept as
        it is (never sent to Unassigned), so a lock errs towards refusing."""

        return [slot.target for slot in self._filed_alone(engagement, document, results, reviews, decision)[1]]

    def summary_block_records(self, engagement: dict[str, Any], document: dict[str, Any], results: list[dict[str, Any]],
                              reviews: list[dict[str, Any]], decision: dict[str, Any] | None) -> list[ReviewedRecord]:
        """The records of ONE document that would sit in Block 1 with these decisions, filed as ``document_targets``
        files it: a value about to be saved is asked about before it is."""

        records, slots = self._filed_alone(engagement, document, results, reviews, decision)
        return cl.reference_records(slots, records)

    def counted_on_their_lines(self, engagement: dict[str, Any], document: dict[str, Any],
                               results: list[dict[str, Any]], reviews: list[dict[str, Any]],
                               decision: dict[str, Any] | None) -> list[ReviewedRecord]:
        """ONE document's counted records with the quantity that counts as the recalculation has it (E7): each in the
        unit its line's company counts in, unless a person chose."""

        records, slots = self._filed_alone(engagement, document, results, reviews, decision)
        inputs = parse_inputs(engagement.get("settings") or {})
        for slot in slots:
            dimension = company_dimension(inputs, slot.target)
            if dimension is not None:
                for index in slot.records:
                    records[index].count_dimension(dimension)
        return records

    def _filed_alone(self, engagement: dict[str, Any], document: dict[str, Any], results: list[dict[str, Any]],
                     reviews: list[dict[str, Any]],
                     decision: dict[str, Any] | None) -> tuple[list[ReviewedRecord], list[cl.Slot]]:
        settings = engagement.get("settings") or {}
        inputs = parse_inputs(settings)
        facilities = setup_facilities(settings)
        decisions = {str(document.get("document_id")): decision or {}}
        latest = results[-1] if results else {}
        canonical = str(latest.get("canonical_type_id") or "") or None
        records = dt.counted(document, canonical or "", latest.get("items") or [], reviews_for_latest_type(results, reviews),
                             dt.Placing.of(engagement, decisions, lambda: self.reference)).records
        placements = [cl.place_record(r, ref=self.reference, facilities=facilities, decisions=decisions,
                                      vehicle_groups=inputs.vehicle_groups, fuel_choices=inputs.fuel_choices,
                                      company=engagement.get("client_name"),
                                      plan=line_plan.read_plan(settings)) for r in records]
        not_evidence = False
        if not canonical:  # an untyped document the pipeline recognised as not evidence is filed as supporting evidence
            try:
                reader = getattr(self._pipeline, "latest_run_for_document", None)
                not_evidence = bool(reader is not None and document_halt(
                    reader(document), document.get("processing_status")).get("not_evidence"))
            except Exception:
                not_evidence = False
        default = cl.document_slots(canonical, placements, category_lock.locked_set(settings), not_evidence)
        moves = (decision or {}).get("placements")
        moves = moves if isinstance(moves, list) else []
        known = {s.target for s in default} | {
            str(m[k]) for m in moves if isinstance(m, dict) for k in ("from", "to") if isinstance(m.get(k), str)}
        return records, cl.apply_placements(default, moves, known)

    # ------------------------------------------------------------------------------------
    def load(self, engagement: dict[str, Any], can_see: Callable[[dict], bool],
             decisions: dict[str, dict[str, Any]] | None = None) -> Loaded:
        """Every visible document with its records, its default and moved placements, and the
        engagement's lines (system and reviewer-made)."""

        with gc_paused():
            return self._load(engagement, can_see, decisions)

    def _load(self, engagement: dict[str, Any], can_see: Callable[[dict], bool],
              decisions: dict[str, dict[str, Any]] | None) -> Loaded:
        decisions = decisions or {}
        settings = engagement.get("settings") or {}
        facilities = setup_facilities(settings)
        inputs = parse_inputs(settings)
        engagement_id = str(engagement.get("id") or engagement.get("engagement_id"))
        placing = dt.Placing.of(engagement, decisions, lambda: self.reference)
        docs: list[DocState] = []
        set_aside: list[dict[str, Any]] = []
        aside: list[DocState] = []
        superseded = superseded_ids(decisions)
        runs = self._latest_runs(engagement_id)
        # one bulk read of every document's results and decisions: the queries do not grow with the documents
        reads = DocumentReads(self._upload, self._pipeline, self._reviews, engagement_id, can_see)
        reading = self._reading_documents(reads.documents())  # the listing is cached: no second query
        for read in reads:
            document, results = read.document, read.results
            document_id = str(document.get("document_id"))
            reason = set_aside_reason(decisions, document_id, superseded)
            latest = results[-1] if results else {}
            canonical = str(latest.get("canonical_type_id") or "") or None
            reviews = reviews_for_latest_type(results, read.reviews)
            found = dt.counted(document, canonical or "", latest.get("items") or [], reviews, placing, with_history=True,
                               state=(decisions.get(document_id) or {}).get(rec.KEY))
            state = DocState(document, document_id, canonical, _iso(latest.get("created_at")), found.records,
                             accepts=found.accepts,
                             facility_suggestion=latest.get("facility_suggestion") or None,
                             halt=self._halt(runs.get(document_id), document, latest, reading.get(document_id),
                                             decisions.get(document_id)))
            if reason is not None:
                entry = {"document_id": document_id, "file_name": document.get("file_name"), "reason": reason}
                duplicate_of = _duplicate_of(decisions.get(document_id))
                if reason == "duplicate" and duplicate_of is not None:
                    entry["duplicate_of"] = duplicate_of  # the original's id; its name is filled in below
                set_aside.append(entry)
                aside.append(state)
                continue
            docs.append(state)
        names = {d.document_id: d.document.get("file_name") for d in [*docs, *aside]}
        replaced_by = superseded_by(decisions)
        for entry in set_aside:
            if "duplicate_of" in entry:  # which file a duplicate repeats, and whether it is byte for byte (B6)
                original = entry["duplicate_of"]
                original_name = names.get(original["document_id"])
                entry["duplicate_of"] = {"document_id": original["document_id"], "file_name": original_name,
                                         "exact": original["exact"]}
                if original["exact"]:
                    entry["reason_text"] = f"Exact copy of {original_name or 'another file'}"
        for entry in set_aside:  # which document took a superseded one's place, so the page can say so
            new_id = replaced_by.get(entry["document_id"])
            if entry["reason"] == "superseded" and new_id is not None:
                entry["superseded_by"] = {"document_id": new_id, "file_name": names.get(new_id)}
        plan = line_plan.read_plan(settings)
        placements = {
            id(record): cl.place_record(record, ref=self.reference, facilities=facilities, decisions=decisions,
                                        vehicle_groups=inputs.vehicle_groups, fuel_choices=inputs.fuel_choices,
                                        company=engagement.get("client_name"), plan=plan)
            for doc in docs for record in doc.records
        }
        system = cl.default_lines(placements.values(), facilities, inputs.vehicle_groups, plan)
        lines = cl.merge_lines(system, cl.user_lines(settings), cl.stored_level2_names(settings))
        known = {line.key for line in lines}
        locked = category_lock.locked_set(settings)
        not_evidence = frozenset(d.document_id for d in docs if d.halt.get("not_evidence") and not d.canonical_type_id)
        filed = cl.file_documents(
            [(doc.document_id, doc.canonical_type_id, [placements[id(r)] for r in doc.records]) for doc in docs],
            decisions, known, locked, not_evidence)
        for doc in aside:  # never feeds the system lines: only where its records would go by default
            doc.default_slots = cl.document_slots(doc.canonical_type_id, [
                cl.place_record(r, ref=self.reference, facilities=facilities, decisions=decisions,
                                vehicle_groups=inputs.vehicle_groups, fuel_choices=inputs.fuel_choices, plan=plan)
                for r in doc.records], locked)
        for doc in docs:
            doc.slots = filed[doc.document_id]
            doc.follows = self._suggested_on_the_others_line(
                doc.records, [placements[id(r)] for r in doc.records], facilities, decisions, inputs,
                engagement.get("client_name"), plan)
            doc.default_slots = cl.document_slots(doc.canonical_type_id, [placements[id(r)] for r in doc.records], locked,
                                                  doc.document_id in not_evidence)
            doc.facility_ids = [cl.facility_anchor_id(f) if (f := placements[id(r)].facility) else None
                                for r in doc.records]
            decided = [placements[id(r)].facility_placement for r in doc.records]
            doc.facility_notes = [None if placements[id(r)].facility or f is None else f.note
                                  for r, f in zip(doc.records, decided)]
            doc.facility_address_differs = [f.address_differs if f is not None and placements[id(r)].facility else None
                                            for r, f in zip(doc.records, decided)]
            doc.facility_basis = [
                {"by": f.by, "reason": f.reason, "confirmed": f.by == "reviewer"}
                if f is not None and placements[id(r)].facility and f.by and f.reason else None
                for r, f in zip(doc.records, decided)]
            doc.facility_candidates = [  # only a facility the reviewer can be sent back as a facilityId
                [{"facility_id": str(c["facilityId"]), "facility_name": " ".join(str(c.get("name") or "").split())}
                 for c in f.candidates if c.get("facilityId")]
                if f is not None and (f.ambiguous or f.conflict or f.candidates) and not placements[id(r)].facility else []
                for r, f in zip(doc.records, decided)]
        period = (to_date(engagement.get("reporting_period_start")), to_date(engagement.get("reporting_period_end")))
        return Loaded(docs, set_aside, system, lines, facilities, period, inputs.vehicle_groups,
                      company=engagement.get("client_name"), aside=aside)

    def _suggested_on_the_others_line(self, records: list[Any], placements: list[cl.RecordPlacement],
                                      facilities: list[dict[str, Any]], decisions: dict[str, dict[str, Any]],
                                      inputs: Any, company: str | None, plan: line_plan.LinePlan | None) -> set[int]:
        """The records with no line only because their fuel is read by Sustentra's AI and not yet accepted, where the
        suggested fuel is on the one line all the document's placed records are on (flag 373). For display alone: where
        a record is filed, moved and counted does not change."""

        lines = {p.line_key for p in placements if p.level2}
        if len(lines) != 1 or None in lines:
            return set()
        follows: set[int] = set()
        for position, (record, placed) in enumerate(zip(records, placements)):
            suggested = record.fields.get("fuel_type")
            if placed.level2 or suggested is None or suggested.ai_value is None:
                continue
            read = replace(record, fields={**record.fields, "fuel_type": replace(suggested, extracted=suggested.ai_value)})
            found = cl.place_record(read, ref=self.reference, facilities=facilities, decisions=decisions,
                                    vehicle_groups=inputs.vehicle_groups, fuel_choices=inputs.fuel_choices,
                                    company=company, plan=plan)
            if found.line_key in lines:
                follows.add(position)
        return follows

    @staticmethod
    def _shown_slots(doc: DocState, lines: dict[str, cl.CalculationLine],
                     decision: dict[str, Any] | None) -> list[cl.Slot]:
        """``doc.slots`` as the tree shows them: a ``follows`` record still in General is shown on the line the
        document's placed records are now (a line, or where a person moved them). Not when a person's move put anything of
        it in General, and never in Block 1."""

        if not doc.follows:
            return doc.slots
        general = {cl.general_target(c) for c, _, _ in cl.CATEGORIES}
        moves = (decision or {}).get("placements")
        if any(isinstance(m, dict) and m.get("to") in general for m in (moves if isinstance(moves, list) else [])):
            return doc.slots
        placed = {i for s in doc.default_slots if s.target not in general | cl.FIXED_TARGETS for i in s.records}
        holding = [s for s in doc.slots if s.records & placed]
        if len(holding) != 1 or holding[0].target not in {*lines, *cl.FIXED_TARGETS} - {cl.BLOCK_SUMMARY}:
            return doc.slots
        shown: list[cl.Slot] = []
        gained: set[int] = set()
        for slot in doc.slots:
            if slot.target in general:
                gained |= slot.records & doc.follows
                if not slot.records - doc.follows:
                    continue
                slot = cl.Slot(slot.target, slot.records - doc.follows, list(slot.flags), set(slot.aliases))
            shown.append(slot)
        return [cl.Slot(s.target, s.records | gained, list(s.flags), set(s.aliases))
                if s.target == holding[0].target else s for s in shown]

    @staticmethod
    def _halt(run: dict[str, Any] | None, document: dict[str, Any], latest: dict[str, Any],
              ai_read: dict[str, Any] | None = None, decision: dict[str, Any] | None = None) -> dict[str, Any]:
        """The row's halt fields. A halted read newer than the values the row still shows (a re-read that stopped
        leaves no new values) says ``values_from_earlier_read``. Also ``partly_read`` (C-1: the latest read stopped in
        the document), ``partly_read_reason`` and ``partly_read_resolved`` (a person's "reviewed as is" for that read)."""

        halt = with_read_outcome(document_halt(run, document.get("processing_status")), document.get("processing_status"),
                                 None, ai_read)
        newer = (isinstance(run, dict) and latest.get("pipeline_run_id") and run.get("pipeline_run_id")
                 and run["pipeline_run_id"] != latest["pipeline_run_id"])
        partly = partly_read.fields_of(run, decision, document)
        if halt["halted"] and newer and (latest.get("items") or []):
            return {**earlier_values(halt), **partly}
        return {**halt, "values_from_earlier_read": False, **partly}

    def _reading_documents(self, documents: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """The AI read progress of each document whose latest run is queued again between reader passes (so
        ``read_outcome`` says ``reading``), by document id. Never raises: a seam without a progress store, or one that
        cannot be read, leaves every row as it was."""

        store = getattr(self._pipeline, "progress_store", None)
        if store is None:
            return {}
        try:
            ids = [str(d.get("document_id")) for d in documents
                   if d.get("processing_status") == "queued" and d.get("document_id")]
            if not ids:
                return {}
            grouped = store.summaries_by_documents(ids)
            return {i: view for i, states in grouped.items() if (view := ai_read_summary(states)) is not None}
        except Exception as exc:
            logger.warning("ai_read_progress_unavailable", extra={"error_type": type(exc).__name__})
            return {}

    def _latest_runs(self, engagement_id: str) -> dict[str, dict[str, Any]]:
        """Each document's latest pipeline run (one read). A seam without it, or one that cannot be read, leaves every
        document unmarked: the tree never fails for it."""

        reader = getattr(self._pipeline, "latest_runs_by_document", None)
        if reader is None:
            return {}
        try:
            return reader(engagement_id)
        except Exception:
            return {}

    def system_line_keys(self, engagement: dict[str, Any], can_see: Callable[[dict], bool],
                         decisions: dict[str, dict[str, Any]] | None = None) -> set[str]:
        return {line.key for line in self.load(engagement, can_see, decisions).system}

    # ------------------------------------------------------------------------------------
    def tree(self, engagement: dict[str, Any], can_see: Callable[[dict], bool],
             decisions: dict[str, dict[str, Any]] | None = None, facility_id: str | None = None,
             creator_names: dict[str, str] | None = None, loaded: Loaded | None = None) -> dict[str, Any]:
        """The tree. With ``facility_id`` every level shows only placements at that Setup facility
        (rows whose ``facility_id`` and lines whose ``facility_id`` match) and every count is
        recomputed for that view. ``creator_names`` maps a user id to the name shown on a reviewer's line
        ("created_by_name"; absent when the user is unknown). ``loaded``: the result of ``load`` for these same
        inputs, when the caller kept it (it is only read here)."""

        def line_dict(line: cl.CalculationLine) -> dict[str, Any]:
            out = line.to_dict()
            read_as = cl.line_type_id(line)  # a document of another type moved here is read again as this
            out["read_as_id"], out["read_as"] = read_as, cl.type_name(read_as)
            out["locked"] = line.category in locked  # BE-14
            if line.created_by_user:
                out["created_by_name"] = (creator_names or {}).get(str(line.created_by)) if line.created_by else None
            return out

        locked = category_lock.locked_set(engagement.get("settings"))
        loaded = loaded or self.load(engagement, can_see, decisions)
        by_key = {line.key: line for line in loaded.lines}
        made_by: dict[tuple[str, str], list[cl.CalculationLine]] = {}  # every line of a Level 2, shown or not
        for ln in loaded.lines:
            made_by.setdefault((ln.category, ln.level2), []).append(ln)
        facility_names = {cl.facility_anchor_id(f): str(f.get("name")) for f in loaded.facilities}
        setup_names = {str(f.get("facilityId")): str(f.get("name")) for f in loaded.facilities}
        rows: dict[str, list[tuple[dict[str, Any], DocState, cl.Slot]]] = {}
        for doc in loaded.docs:
            for slot in self._shown_slots(doc, by_key, (decisions or {}).get(doc.document_id)):
                line = by_key.get(slot.target)
                if facility_id is not None and (line is None or line.facility_id is None):
                    # a place that is not a facility's line: in one facility's view, only the records on that facility
                    own = {i for i in slot.records if doc.facility_ids[i] == facility_id}
                    if own and own != slot.records:
                        slot = cl.Slot(slot.target, own, list(slot.flags), set(slot.aliases))
                row = self._row(doc, slot, by_key, facility_names, setup_names, decisions)
                if facility_id is None or row["facility_id"] == facility_id:
                    rows.setdefault(slot.target, []).append((row, doc, slot))

        # In one facility's view: its own lines, and a line of several facilities that holds its documents.
        shown_lines = [ln for ln in loaded.lines if facility_id is None or ln.facility_id == facility_id
                       or (cl.spans_facilities(ln) and ln.key in rows)]

        def documents(target: str) -> list[dict[str, Any]]:
            return sorted((r for r, _, _ in rows.get(target, [])),
                          key=lambda r: (r["period_start"] or "9999", str(r["file_name"] or "")))

        by_id = {d.document_id: d for d in loaded.docs}

        def counts_of(targets: list[str]) -> dict[str, Any]:
            """Documents distinct; values once per (document, record), however many places show them."""

            seen: set[tuple[str, int]] = set()
            ids: set[str] = set()
            for target in targets:
                for _, doc, slot in rows.get(target, []):
                    ids.add(doc.document_id)
                    if target != cl.BLOCK_SUMMARY:  # Block 1 is reference only: its documents carry no values
                        seen |= {(doc.document_id, i) for i in slot.records}
            total = {"values": 0, "accepted": 0, "to_review": 0, "issues": 0}
            for document_id, index in seen:
                for name, number in cl.tally([by_id[document_id].records[index]]).items():
                    total[name] += number
            return cl.with_percentage({"documents": len(ids), **total})

        from_requests = set(request_origin.origins(decisions or {}))

        def pending_of(targets: list[str]) -> int:
            """The red dot: values not yet decided on documents that came from requests, once per (document, record)
            however many places show them, rolled up like ``counts_of``. Block 1 carries no values."""

            seen: set[tuple[str, int]] = set()
            for target in targets:
                if target != cl.BLOCK_SUMMARY:
                    for _, doc, slot in rows.get(target, []):
                        if doc.document_id in from_requests:
                            seen |= {(doc.document_id, i) for i in slot.records}
            return sum(cl.tally([by_id[d].records[i]])["to_review"] for d, i in seen)

        def needing_evidence(target: str) -> int:
            seen = {(doc.document_id, i) for _, doc, slot in rows.get(target, []) for i in slot.records}
            return cl.needs_evidence(by_id[d].records[i] for d, i in seen)

        superseded_rows = self._superseded_rows(loaded, decisions or {}, facility_names, facility_id)

        scopes = []
        for scope, scope_label in cl.SCOPES:
            categories = []
            for category, label, owner in cl.CATEGORIES:
                if owner != scope:
                    continue
                in_category = [ln for ln in shown_lines if ln.category == category]
                level2s: dict[str, dict[str, Any]] = {}
                for line in in_category:
                    level2 = level2s.setdefault(line.level2, {"level2": line.level2, "label": line.level2_label,
                                                              "lines": []})
                    level2["lines"].append({"line": line_dict(line), "counts": counts_of([line.key]),
                                            "needsEvidence": needing_evidence(line.key),
                                            "pendingFromRequests": pending_of([line.key]),
                                            "documents": documents(line.key),
                                            "supersededDocuments": superseded_rows.get(line.key, [])})
                for level2 in level2s.values():
                    level2["counts"] = counts_of([entry["line"]["key"] for entry in level2["lines"]])
                    level2["pendingFromRequests"] = pending_of([entry["line"]["key"] for entry in level2["lines"]])
                    # Whose it is: every line of it a reviewer's, so the reviewer may delete it. The first one made names it.
                    every = made_by[(category, level2["level2"])]
                    level2["created_by_user"] = all(ln.created_by_user for ln in every)
                    if level2["created_by_user"]:
                        first = min(every, key=lambda ln: (ln.created_at or "", ln.key))
                        level2["created_by"], level2["created_at"] = first.created_by, first.created_at
                        level2["created_by_name"] = (
                            (creator_names or {}).get(str(first.created_by)) if first.created_by else None)
                general_key = cl.general_target(category)
                categories.append({
                    "category": category, "label": label, "locked": category in locked,
                    "counts": counts_of([*(ln.key for ln in in_category), general_key]),
                    "pendingFromRequests": pending_of([*(ln.key for ln in in_category), general_key]),
                    "level2s": [{k: level2[k] for k in ("level2", "label", "counts", "pendingFromRequests", "lines",
                                                        "created_by_user", "created_by", "created_at",
                                                        "created_by_name") if k in level2}
                                for level2 in level2s.values()],
                    # The General folder: always there, last, and not a calculation line (its documents feed no
                    # calculation until they are moved onto a line). Its values are reviewed like any other.
                    "general": {"key": general_key, "label": cl.GENERAL_LABEL, "kind": "general",
                                "feedsCalculation": False, "counts": counts_of([general_key]),
                                "pendingFromRequests": pending_of([general_key]),
                                "documents": documents(general_key),
                                "supersededDocuments": superseded_rows.get(general_key, [])}})
            in_scope = [ln.key for ln in shown_lines if cl.CATEGORY_SCOPE[ln.category] == scope]
            in_scope += [cl.general_target(c) for c, _, owner in cl.CATEGORIES if owner == scope]
            scopes.append({"scope": scope, "label": scope_label, "categories": categories,
                           "counts": counts_of(in_scope), "pendingFromRequests": pending_of(in_scope)})
        folders = cl.stored_folders(engagement.get("settings"))
        folder_ids = {f["id"] for f in folders}
        summary = documents(cl.BLOCK_SUMMARY)
        for row in summary:  # one level: a row is in a folder or at the top of Block 1
            row["folder_id"] = cl.document_folder((decisions or {}).get(row["document_id"]), folder_ids)
        def pending_at(anchor: str) -> int:
            """The red dot of a Setup facility: the same count over every place its values sit."""

            seen: set[tuple[str, int]] = set()
            for target, found in rows.items():
                if target != cl.BLOCK_SUMMARY:
                    for row, doc, slot in found:
                        if doc.document_id not in from_requests:
                            continue
                        if row["facility_id"] == anchor:
                            seen |= {(doc.document_id, i) for i in slot.records}
                        elif row["facility_id"] is None:  # records on different facilities: each counts at its own
                            seen |= {(doc.document_id, i) for i in slot.records if doc.facility_ids[i] == anchor}
            return sum(cl.tally([by_id[d].records[i]])["to_review"] for d, i in seen)

        summary_superseded = superseded_rows.get(cl.BLOCK_SUMMARY, [])
        for doc in loaded.docs:  # a split document: which of its records are the Block 1 ones (the screen hides those)
            if cl.in_summary_block(doc.slots) and not cl.wholly_in_summary_block(doc.slots):
                for row in summary:
                    if row["document_id"] == doc.document_id:
                        row["summary_record_indexes"] = [p.record_index for r in cl.reference_records(doc.slots, doc.records)
                                                         for p in r.parts or [r]]
        for row in summary_superseded:
            row["folder_id"] = cl.document_folder((decisions or {}).get(row["document_id"]), folder_ids)
        supporting_targets = [*(ln.key for ln in shown_lines), *cl.GENERAL_TARGETS, cl.SUPPORTING_UNASSIGNED,
                              cl.CLIENT_UPLOADS]
        # PRO-125: THE engagement's value counts (Dashboard, Requests, Findings): every place a value is reviewed, each
        # (document, record) once. A locked category's lines and General add nothing. A record in
        # Block 1 adds nothing (reference only); a split document's records elsewhere count.
        reviewable = counts_of([cl.BLOCK_UNASSIGNED, cl.SUPPORTING_UNASSIGNED, cl.CLIENT_UPLOADS,
                                *(ln.key for ln in shown_lines if ln.category not in locked),
                                *(cl.general_target(c) for c, _, _ in cl.CATEGORIES if c not in locked)])
        return {
            "value_totals": {"accepted": reviewable["accepted"], "to_review": reviewable["to_review"]},
            "blocks": {
                "summary": summary, "summary_counts": counts_of([cl.BLOCK_SUMMARY]),
                "summary_pendingFromRequests": 0,  # reference only: no values to accept
                "summary_superseded": summary_superseded,
                "summary_folders": [{"folder_id": f["id"], "name": f["name"],
                                     "documents": sum(1 for r in summary if r["folder_id"] == f["id"])}
                                    for f in folders],
                "unassigned": documents(cl.BLOCK_UNASSIGNED), "unassigned_counts": counts_of([cl.BLOCK_UNASSIGNED]),
                "unassigned_pendingFromRequests": pending_of([cl.BLOCK_UNASSIGNED]),
                "unassigned_superseded": superseded_rows.get(cl.BLOCK_UNASSIGNED, []),
                "supporting": {"scopes": scopes, "unassigned": documents(cl.SUPPORTING_UNASSIGNED),
                               "unassigned_counts": counts_of([cl.SUPPORTING_UNASSIGNED]),
                               "unassigned_pendingFromRequests": pending_of([cl.SUPPORTING_UNASSIGNED]),
                               "unassigned_superseded": superseded_rows.get(cl.SUPPORTING_UNASSIGNED, []),
                               # BE-8: "Uploaded by client": a fixed folder like General; what the client uploads
                               # through the portal is filed here and feeds no calculation until it is moved.
                               "client_uploads": {"key": cl.CLIENT_UPLOADS, "label": cl.CLIENT_UPLOADS_LABEL,
                                                  "kind": "client_uploads", "feedsCalculation": False,
                                                  "counts": counts_of([cl.CLIENT_UPLOADS]),
                                                  "pendingFromRequests": pending_of([cl.CLIENT_UPLOADS]),
                                                  "documents": documents(cl.CLIENT_UPLOADS),
                                                  "supersededDocuments": superseded_rows.get(cl.CLIENT_UPLOADS, [])},
                               "pendingFromRequests": pending_of(supporting_targets)},
            },
            "facilities": [{"facility_id": cl.facility_anchor_id(f), "name": f.get("name"),
                            "address": f.get("address"),
                            "pendingFromRequests": pending_at(cl.facility_anchor_id(f))}
                           for f in loaded.facilities],
            "lines": [line_dict(line) for line in shown_lines],
            # the ids a client uses to create a mobile line (anchor_kind "vehicle_group"), built here
            "vehicle_groups": [{"anchor_id": anchor_id, "label": cl.vehicle_group_label(group),
                                "fuel": group.get("fuel")}
                               for anchor_id, group in cl.vehicle_group_anchors(loaded.vehicle_groups)],
            "anchors_for_contractual": cl.COMPANY_ANCHOR,  # contractual lines: anchor_kind "company"
            "set_aside": loaded.set_aside,
        }

    @staticmethod
    def _suggestion(doc: DocState, setup_names: dict[str, str],
                    decisions: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        """Claude's facility suggestion for this document, while it awaits a decision: the bill is unplaced, the
        reviewer has not chosen a facility for it, and the suggested facility is still in Setup."""

        found = doc.facility_suggestion
        decided = (decisions.get(doc.document_id) or {}).get("facilityId")
        # a decision whose facility has left Setup places nothing: the suggestion shows again
        if not isinstance(found, dict) or (decided and str(decided) in setup_names):
            return None
        if any(norm_text(r.for_placement("facility_name")) or norm_text(r.for_placement("service_address"))
               for r in doc.records):
            return None  # the bill names a place (Setup does not have it): that is the reviewer's choice, not Claude's
        facility_id = str(found.get("facility_id") or "")
        name = setup_names.get(facility_id)
        quote = str(found.get("quote") or "").strip()
        if not name or not quote:
            return None
        page = found.get("page_number")
        where = "the file name" if found.get("source") == "file_name" else (f"page {page}" if page else "the text")
        return {"facility_id": facility_id, "facility_name": name, "quote": quote, "where": where,
                "label": "Suggested by Sustentra's AI",
                "explanation": ai_facility.explanation(found, name, str(doc.document.get("file_name") or ""),
                                                       doc.document_id)}

    def _row(self, doc: DocState, slot: cl.Slot, lines: dict[str, cl.CalculationLine],
             facility_names: dict[str, str], setup_names: dict[str, str] | None = None,
             decisions: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
        records = [doc.records[i] for i in sorted(slot.records)]
        periods = [cl.record_period(r) for r in records]
        starts = [p[0] for p in periods if p[0]]
        ends = [p[1] for p in periods if p[1]]
        line = lines.get(slot.target)
        facility_id = line.facility_id if line else None
        several: list[str] = []
        if facility_id is None:  # blocks, General and unassigned: the one Setup facility every shown record is on, if any
            facility_id, several = self._one_facility(doc, slot)
        facility_name = facility_names.get(facility_id) if facility_id else None
        facility_note = next((doc.facility_notes[i] for i in sorted(slot.records) if doc.facility_notes[i]), None)
        if facility_id is not None:  # a placed row: the records placed on its facility whose address differs
            facility_note = self._address_note([doc.facility_address_differs[i] for i in sorted(slot.records)
                                                if doc.facility_ids[i] == facility_id])
        if several:  # the records are on different facilities: the row is on none of them, never on the first one's
            facility_name = ", ".join(facility_names.get(f) or f for f in several)
            facility_note = facility_note or (
                f"The rows of this document are on different facilities ({facility_name}). Each row is placed by its own "
                "facility name.")
        elif facility_id is None and records:
            printed: dict[str, str] = {}  # the facility names the unplaced records print, first spelling of each
            for r in records:
                shown = " ".join(str(r.best("facility_name") or "").split())
                if shown:
                    printed.setdefault(norm_text(shown), shown)
            facility_name = ", ".join(printed.values()) or None  # never the first record's name for them all
            if len(printed) > 1 and not facility_note:
                facility_note = (f"The rows of this document name different facilities ({facility_name}), and no listed "
                                 "facility clearly matches them. Choose the facility.")
        counts = (cl.tally([]) if slot.target == cl.BLOCK_SUMMARY  # reference only: no values to accept
                  else cl.tally(records))
        families = {cl.record_family(r.canonical_type_id) for r in records}
        return {
            "document_id": doc.document_id, "file_name": doc.document.get("file_name"),
            "uploaded_by_client": bool(doc.document.get("uploaded_by_client")),  # BE-8: came through the portal
            "period_start": min(starts).isoformat() if starts else None,
            "period_end": max(ends).isoformat() if ends else None,
            "facility_id": facility_id, "facility_name": facility_name,
            "facility_note": facility_note,
            # a placed row: how the facility was found ("Account number matches Tacoma Plant"; `confirmed` is true only
            # for the reviewer's own choice, so the rest are suggestions to confirm). An unplaced row whose number
            # points at several facilities lists them for the reviewer to choose from.
            "facility_basis": self._basis(doc, slot, facility_id, facility_name),
            "facility_candidates": (list({c["facility_id"]: c for i in sorted(slot.records)
                                          for c in doc.facility_candidates[i]}.values())
                                    if facility_id is None else []),
            "facility_suggestion": (self._suggestion(doc, setup_names or {}, decisions or {})
                                    if facility_id is None and not facility_note else None),
            "processing_status": doc.document.get("processing_status"),
            **doc.halt,
            "detected_type": cl.type_name(doc.canonical_type_id),
            "also_in": [s.target for s in doc.slots if s.target != slot.target and s.target in lines],
            "values": counts["values"], "accepted": counts["accepted"], "flags": list(slot.flags),
            # the calculation these values feed (None when mixed, or when none reads them): a move
            # onto a line of another family would leave them not placed
            "value_family": families.pop() if len(families) == 1 else None,
            # what the UI sends as a move's "from" to move this row
            "placement_from": slot.target,
            # a re-read this document's move asked for that has not finished (or failed): its values do not count
            "reread": self._reread_of(doc, decisions),
            # values here still waiting for a decision, and where the document came from when it was saved or
            # replaced from a request reply's file (null otherwise): "New from request · Saved by Claire Q. · ..."
            "valuesToAccept": counts["to_review"],
            "fromRequest": self._from_request(doc.document_id, decisions),
            # The agreement check (ai_value_check), present only while it is on: the rule values still waiting for a
            # decision by state, and how many of them Sustentra's AI read differently.
            **(ai_value_check.row_counts([] if slot.target == cl.BLOCK_SUMMARY else records)
               if ai_value_check.enabled() else {}),
        }

    @staticmethod
    def _address_note(found: list[tuple[str, str] | None]) -> str | None:
        """What a reviewer is told when bills on a placed row were placed by a number but print another address.
        It describes those bills, not the row's basis (another record may have placed the row by name)."""

        hits = [h for h in found if h]
        if not hits:
            return None
        kinds = list(dict.fromkeys(kind for kind, _ in hits))
        by = " and ".join(kinds) + (" number" if len(kinds) == 1 else " numbers")
        places = list(dict.fromkeys(place for _, place in hits))  # distinct, in the order of the records
        if len(places) == 1 and len(hits) == 1:
            return (f"A bill on this row was placed by {by}; its printed address ({places[0]}) differs from this "
                    "facility's address.")
        many = len(places) > 1
        return (f"Bills on this row were placed by {by}; their printed {'addresses' if many else 'address'} "
                f"({'; '.join(places)}) {'differ' if many else 'differs'} from this facility's address.")

    @staticmethod
    def _one_facility(doc: DocState, slot: cl.Slot) -> tuple[str | None, list[str]]:
        """The Setup facility of a place that is not a facility's line (a block, a General, unassigned): the one facility
        every record shown there is on, else None. A record on no facility makes it None too: the row is never labelled
        with a facility one of its records is not on. Also the facilities, in order, when the records are on two or more."""

        found = [doc.facility_ids[i] for i in sorted(slot.records)]
        distinct = list(dict.fromkeys(f for f in found if f))
        if len(distinct) > 1:
            return None, distinct
        if len(distinct) == 1 and all(found):
            return distinct[0], []
        return None, []

    @staticmethod
    def _basis(doc: DocState, slot: cl.Slot, facility_id: str | None, facility_name: str | None) -> dict[str, Any] | None:
        """How the row's facility was found. Only a record placed on the very facility the row is on carries its
        basis; a document the reviewer moved by hand to another one is the reviewer's own choice."""

        if facility_id is None:
            return None
        for i in sorted(slot.records):
            if doc.facility_ids[i] == facility_id and doc.facility_basis[i]:
                return doc.facility_basis[i]
        return {"by": "reviewer", "reason": f"Moved by the reviewer to {facility_name or 'another facility'}",
                "confirmed": True}

    @staticmethod
    def _from_request(document_id: str, decisions: dict[str, dict[str, Any]] | None) -> dict[str, Any] | None:
        found = request_origin.origin_of((decisions or {}).get(document_id))
        if found is None:
            return None
        return {"by": found.get("saved_by_name"), "at": found["saved_at"], "action": found["action"],
                "askId": found["ask_id"], "replyId": found["reply_id"], "fileId": found["file_id"],
                "replacedDocumentId": found.get("replaced_document_id")}

    def _superseded_rows(self, loaded: Loaded, decisions: dict[str, dict[str, Any]],
                         facility_names: dict[str, str], facility_id: str | None) -> dict[str, list[dict[str, Any]]]:
        """The documents a newer one supersedes, kept on record where they sat: ``target -> rows``. They are on no
        line and count in nothing (``set_aside``); the page shows them struck through, "Superseded · kept on record".
        A row is shaped like a document row, with ``superseded`` true and ``supersededBy``."""

        replaced_by = superseded_by(decisions)
        reasons = {e["document_id"]: e["reason"] for e in loaded.set_aside}
        names = {d.document_id: d.document.get("file_name") for d in [*loaded.docs, *loaded.aside]}
        known = {line.key for line in loaded.lines}
        lines = {line.key: line for line in loaded.lines}
        out: dict[str, list[dict[str, Any]]] = {}
        for doc in loaded.aside:
            new_id = replaced_by.get(doc.document_id)
            if new_id is None or reasons.get(doc.document_id) != "superseded":
                continue
            chain = (decisions.get(doc.document_id) or {}).get("placements")
            slots = cl.merge_slots([cl.resolve_target(s, known)
                                    for s in cl.apply_placements(doc.default_slots, chain, known)])
            for slot in slots:
                records = [doc.records[i] for i in sorted(slot.records) if i < len(doc.records)]
                periods = [cl.record_period(r) for r in records]
                starts, ends = [p[0] for p in periods if p[0]], [p[1] for p in periods if p[1]]
                line = lines.get(slot.target)
                anchor = line.facility_id if line else None
                if facility_id is not None and anchor != facility_id:
                    continue
                printed: dict[str, str] = {}  # every facility name the records print, never the first one's for them all
                for r in records:
                    if shown := " ".join(str(r.best("facility_name") or "").split()):
                        printed.setdefault(norm_text(shown), shown)
                name = ", ".join(printed.values()) or None
                counts = cl.tally([]) if slot.target == cl.BLOCK_SUMMARY else cl.tally(records)
                out.setdefault(slot.target, []).append({
                    "document_id": doc.document_id, "file_name": doc.document.get("file_name"),
                    "period_start": min(starts).isoformat() if starts else None,
                    "period_end": max(ends).isoformat() if ends else None,
                    "facility_id": anchor,
                    "facility_name": facility_names.get(anchor) if anchor else name,
                    "processing_status": doc.document.get("processing_status"),
                    **doc.halt,
                    "detected_type": cl.type_name(doc.canonical_type_id),
                    "values": counts["values"], "accepted": counts["accepted"],
                    "placement_from": slot.target,
                    "superseded": True,
                    "supersededBy": {"document_id": new_id, "file_name": names.get(new_id)},
                    "fromRequest": self._from_request(doc.document_id, decisions),
                })
        for found in out.values():
            found.sort(key=lambda r: (r["period_start"] or "9999", str(r["file_name"] or "")))
        return out

    @staticmethod
    def _reread_of(doc: DocState, decisions: dict[str, dict[str, Any]] | None) -> dict[str, Any] | None:
        pending = cl.reread_pending((decisions or {}).get(doc.document_id), doc.canonical_type_id)
        if pending is None:
            return None
        error = pending.get("error")
        return {"canonical_type_id": pending["canonical_type_id"], "type_name": pending.get("type_name"),
                "status": "failed" if error else "pending", "error": error or None}

    # ------------------------------------------------------------------------------------
    @staticmethod
    def _fuel_source(note: dict[str, Any] | None) -> dict[str, Any]:
        """B-11: where a record's fuel type came from, when it is not the record's own decided value: ``from the line``
        (the line's single fuel, source line key, who placed it and when) or the document's own value that names another fuel than the line's
        (flag ``fuel_type_differs_from_line``). Nothing for any other record."""

        if note is None:
            return {}
        out: dict[str, Any] = {"fuel_type_source": {
            "source": note["source"], "label": "From the line" if note["source"] == "line" else None,
            "line_key": note["line_key"], "fuel": note["line_fuel"] if note["source"] == "line" else note["own_value"],
            "placed_by": note.get("placed_by"), "placed_at": note.get("placed_at")}}
        if note["differs"]:
            out["fuel_type_flags"] = ["fuel_type_differs_from_line"]
        return out

    def schedule(self, engagement: dict[str, Any], can_see: Callable[[dict], bool], key: str,
                 decisions: dict[str, dict[str, Any]] | None = None,
                 name_of: Callable[[str], str] = lambda login: login,
                 line_decisions: list[dict[str, Any]] | None = None, loaded: Loaded | None = None,
                 recalculation: dict[str, Any] | None = None, exact_months: bool = False) -> dict[str, Any] | None:
        """The line's schedule, or None when the engagement has no such line. ``line_decisions``: the reviewer's
        decisions on the calculation lines, so its recalculation is the very one Results runs. ``loaded`` and
        ``recalculation``: the results of ``load`` and of that recalculation for these same inputs, when the caller
        kept them (they are only read here); otherwise both are worked out."""

        logins: dict[str, str] = {}  # the sign-in behind each name shown, to find its initials in Setup

        def shown_name(login: str) -> str:
            name = name_of(login)
            logins[name] = login
            return name

        def initials_of(name: str) -> str:
            return team_initials_for(engagement.get("settings"), logins.get(name), name)

        loaded = loaded or self.load(engagement, can_see, decisions)
        line = next((ln for ln in loaded.lines if ln.key == key), None)
        if line is None and key in cl.GENERAL_TARGETS:
            line = self._general_line(key)  # the tree's General folder: a place for documents, not a calculation line
        if line is None:
            return None
        # The recalculation decides what counts: a record it lists as awaiting review does not, and
        # the line is calculated only when the recalculation has it.
        if recalculation is None:
            recalculation = EngagementRecalculationService(
                self._upload, self._pipeline, self._reviews, self._reference).recalculate(
                    engagement, can_see, decisions, line_decisions=line_decisions)
        waiting_by_record = {(str(a["document_id"]), str(a["record"])): list(a["fields"])
                             for a in recalculation["awaiting_review"]}
        fuel_notes = {(str(n["document_id"]), str(n["record"])): n for n in recalculation.get("fuel_type_notes") or []}
        calculated = key in {str(ln["key"]) for ln in recalculation["calculation_lines"]}
        on_line = [(doc, [doc.records[i] for i in sorted(slot.records)])
                   for doc in loaded.docs for slot in doc.slots if slot.target == key
                   and cl.reread_pending((decisions or {}).get(doc.document_id), doc.canonical_type_id) is None]
        values: list[dict[str, Any]] = []
        rows: list[dict[str, Any]] = []
        covered: list[cl.Covered] = []
        history: list[dict[str, Any]] = []
        for doc, records in on_line:
            for record in records:
                name = cl.quantity_field(record)
                item = record.fields.get(name) if name else None
                start, end = cl.record_period(record)
                # (nothing of an accepted total waits; a record with no number that does is labelled as the total is)
                open_fields = [] if record.holds_total else [
                    f for f in waiting_by_record.get((doc.document_id, record.label), []) if f != name]

                def label_of(f: str) -> str:
                    return FIELD_LABELS.get(f, f.replace("_", " ").capitalize())

                rejected = [label_of(f) for f in open_fields if f in record.fields and record.fields[f].status == "rejected"]
                waiting = [label_of(f) for f in open_fields if label_of(f) not in rejected]
                fuel_note = self._fuel_source(fuel_notes.get((doc.document_id, record.label)))
                if item is None:
                    rows.append(self._row_of(doc, record, None, None, None, (start, end), shown_name, [], [], line))
                    rows[-1].update(fuel_note)
                    continue
                thermal = record.canonical_type_id == THERMAL
                unit_text = item.unit or record.best("activity_unit")
                unit = (fuel_units.canonical_unit(str(unit_text), thermal) or str(unit_text)) if unit_text else None
                shown = item.value if item.status in REVIEWED else item.extracted
                reviewed = item.status in REVIEWED
                waiting, rejected = (waiting, rejected) if reviewed else ([], [])
                held = bool(waiting or rejected)  # the recalculation does not count this record yet
                rows.append(self._row_of(doc, record, item, shown, unit, (start, end), shown_name, waiting, rejected, line))
                rows[-1].update(fuel_note)
                if record.parts and name == "activity_quantity":
                    covered += cl.covered_by(record, to_number(shown), unit, tuple(waiting), reviewed and not held)
                else:
                    counted_start, counted_end = cl.counting_period(record)
                    covered.append(cl.Covered(counted_start, counted_end, to_number(shown), unit, reviewed and not held,
                                              doc.document_id, tuple(waiting)))
                who = shown_name(item.reviewer) if item.reviewer else None
                page = (item.source_reference or {}).get("page_number")
                decision = item.status if item.status != "unreviewed" else "not_reviewed"
                if held:
                    decision = "awaiting_other_fields"
                values.append({
                    "service_period_start": _iso(start), "service_period_end": _iso(end),
                    "quantity": shown, "unit": unit, "document_id": doc.document_id,
                    "file_name": doc.document.get("file_name"), "page": page, "candidate_id": item.candidate_id,
                    "decided_by": who, "decided_at": _iso(item.reviewed_at), "decision": decision,
                    "waiting_on": waiting, "rejected_fields": rejected,
                    **self._ai_read(item),
                    "_record_key": record_key_of(record),
                    "date_missing": record.date_missing,  # BE-15d: a red dot, not a warning
                    **fuel_note,
                })
                history.extend(self._decision_entries(doc, record, shown_name))
        # BE-15c: a record that may be counted twice (a possible duplicate, or overlapping days) says so, with the
        # other record and why; the flag stays until the pair is resolved. Present only on a flagged record.
        flags = data_quality_checks.flags_by_record(recalculation.get("quality_checks") or [])
        parts_of = {record_key_of(r): [record_key_of(p) for p in r.parts] for _, records in on_line for r in records if r.parts}
        for entry in values:  # a value has no key of its own: only a flagged one is given its record's
            key = entry.pop("_record_key")
            if found := data_quality_checks.flags_of(flags, parts_of.get(key, [key])):
                entry["record_key"], entry["quality"] = key, found
        for entry in rows:
            key = entry["record_key"]
            if found := data_quality_checks.flags_of(flags, parts_of.get(key, [key])):
                entry["quality"] = found
        export_unit: str | None = None
        if exact_months:  # the workpaper's months: in the line's own unit, not whichever bill loaded first
            own = next((ln for ln in recalculation["calculation_lines"] if str(ln.get("key")) == line.key), None)
            total = ((own or {}).get("step1") or {}).get("total") or {}
            export_unit = cl.main_unit(covered, str(total["unit"]) if total.get("unit") else None)
        values.sort(key=lambda v: (v["service_period_start"] or "9999", str(v["file_name"] or "")))
        rows.sort(key=lambda r: (r["date"]["start"] or "9999", str(r["file_name"] or ""), r["record_key"]))
        extracted = [d.extracted_at for d, _ in on_line if d.extracted_at]
        history = self._group_bulk_accepts(history)
        if values:
            history.append({"action": "extracted", "actor_name": "System", "at": max(extracted) if extracted else None,
                            "field": None, "value": None, "unit": None, "file_name": None, "page": None,
                            "count": len(values), "documents": len(on_line)})
        # Newest first; an entry without a time goes last.
        history.sort(key=lambda h: h["at"] or "", reverse=True)
        history.sort(key=lambda h: h["at"] is None)
        history_total = len(history)
        history = history[:HISTORY_CAP]
        for entry in history:
            if entry["actor_name"] and entry["action"] != "extracted":
                entry["actor_initials"] = initials_of(entry["actor_name"])
        for entry in rows:
            if entry["saved_by"]:
                entry["saved_by"]["initials"] = initials_of(entry["saved_by"]["name"])
        return {
            "line": {**line.to_dict(), "kind": "general", "feedsCalculation": False}
            if key in cl.GENERAL_TARGETS else line.to_dict(),
            "calculated": calculated,
            # why nothing is calculated when Methodology review chose a GWP set the data cannot calculate
            "calculation_blocked": recalculation.get("gwp_blocked") or recalculation.get("period_blocked"),
            "reporting_period": {"start": _iso(loaded.period[0]), "end": _iso(loaded.period[1])},
            "coverage": cl.month_coverage(loaded.period, covered, exact=exact_months, unit=export_unit),
            **({"coverage_totals": cl.coverage_totals(loaded.period, covered, unit=export_unit)}
               if exact_months else {}),
            "identifiers": self._identifiers(line, on_line),
            "identifier_groups": self._identifier_groups(line, on_line, loaded.facilities, decisions or {},
                                                              loaded.company),
            "values": values,
            "accepted_values": accepted_values.accepted_values(on_line, self._quantity_source,
                                                                self._value_place, engagement.get("settings")),
            "rows": rows,
            "columns": self._columns(rows),
            "activity_quantity_note": self._activity_note(line),
            "history": history,
            "history_total": history_total,
        }

    @staticmethod
    def _general_line(key: str) -> cl.CalculationLine:
        """The pseudo-line a category's General folder is read through: same shape as a line, never calculated."""

        category = key[: -len(cl.GENERAL_SUFFIX)]
        return cl.CalculationLine(
            key=key, scope=cl.CATEGORY_SCOPE[category], category=category, level2="general",
            level2_label=cl.GENERAL_LABEL, anchor_kind="company", anchor_id=cl.COMPANY_ANCHOR,
            label=cl.GENERAL_LABEL, facility_id=None, created_by_user=False)

    @staticmethod
    def _row_of(doc: DocState, record: ReviewedRecord, item: Any, shown: Any, unit: str | None,
                period: tuple[date | None, date | None], name_of: Callable[[str], str],
                waiting: list[str], rejected: list[str], line: cl.CalculationLine) -> dict[str, Any]:
        """One record of the line as a schedule row: every extracted value, accepted or not.
        ``waiting`` / ``rejected``: labels of the record's other required fields the recalculation still
        awaits, or that the reviewer rejected (only for a reviewed quantity); such a row does not count."""

        start, end = period
        reviewed = item is not None and item.status in REVIEWED
        accepted = reviewed and not (waiting or rejected)
        cells: dict[str, dict[str, Any]] = {}
        for key, _, field_name in EXTRA_COLUMNS:
            extra = record.fields.get(field_name)
            value = (extra.value if extra.status in REVIEWED else extra.extracted) if extra is not None else None
            if extra is not None and value not in (None, ""):
                cells[key] = {"value": value, "unit": extra.unit, **EvidenceTreeService._source(extra),
                              **EvidenceTreeService._ai_read(extra, with_read=False)}
        index = record.record_index
        return {
            "record_key": record_key_of(record), "record_index": index,
            "accepted": accepted,
            # BE-15d: no accepted service period. A red dot, never a warning; it holds nothing back from counting
            # (TODO(BE-11k): the calculation-line records carry the same name).
            "date_missing": record.date_missing,
            "decision": ("awaiting_other_fields" if waiting or rejected else
                         "not_reviewed" if item is None or item.status == "unreviewed" else item.status),
            "waiting_on": waiting, "rejected_fields": rejected,
            # A decision made before the document was re-read no longer applies (the row is unreviewed),
            # or an edit/reject carried over although the extracted value changed.
            # The keys are present only when true, so a document nobody re-read answers exactly as before.
            **({"reread_changed": True} if item is not None and item.reread_changed else {}),
            **({"value_changed_since_review": True} if item is not None and VALUE_CHANGED in item.flags else {}),
            "date": {"start": _iso(start), "end": _iso(end),
                     "label": EvidenceTreeService._date_label(line, record.canonical_type_id, start, end)},
            "activity_quantity": {"value": shown, "unit": unit,
                                  **(EvidenceTreeService._source(item) if item is not None else {}),
                                  **(EvidenceTreeService._ai_read(item) if item is not None else {})},
            "cells": cells,
            "saved_by": ({"name": name_of(item.reviewer), "at": _iso(item.reviewed_at)}
                         if reviewed and item.reviewer else None),
            "document_id": doc.document_id, "file_name": doc.document.get("file_name"),
            "page": (item.source_reference or {}).get("page_number") if item is not None else None,
            "candidate_id": item.candidate_id if item is not None else None,
        }

    @staticmethod
    def _quantity_source(record: ReviewedRecord) -> dict[str, Any]:
        """Where a record's activity quantity was read, for the Accepted values table's Source column."""

        item = record.fields.get("activity_quantity")
        return EvidenceTreeService._source(item) if item is not None else {}

    @staticmethod
    def _value_place(doc: DocState, record: ReviewedRecord, field_name: str) -> dict[str, Any] | None:
        """Where one value of a record was read, for the Accepted values table: its document, the page (or sheet and
        cell) and the highlight (the box on the page; the place the reviewer gave when they saved the value, else where
        the read found it). None when the record has no such value."""

        item = record.fields.get(field_name)
        if item is None or item.candidate_id is None:
            return None
        ref = item.reviewed_location or item.source_reference or {}
        page = ref.get("page_number")
        box = ref.get("bounding_box")
        line = ref.get("line")
        return {"document_id": doc.document_id, "file_name": doc.document.get("file_name"),
                "candidate_id": item.candidate_id, "page": page if isinstance(page, int) and page > 0 else None,
                "sheet": ref.get("sheet_name") or None, "cell": ref.get("cell_or_range") or None,
                "line": line if isinstance(line, int) and line > 0 else None,
                "highlight": box if isinstance(box, dict) else None}

    @staticmethod
    def _ai_read(item: Any, with_read: bool = True) -> dict[str, Any]:
        """The agreement check on one value (``ai_value_check``), present only while the check is on and the value
        has a state: ``ai_check`` and, on a disagreement, what Sustentra's AI read (``ai_read``, with where)."""

        if not ai_value_check.enabled():
            return {}
        state = item.ai_check or ai_value_check.NOT_CHECKED
        out: dict[str, Any] = {"ai_check": state}
        alternative = item.ai_alternative
        if with_read and state == ai_value_check.DISAGREE and alternative:
            ref = alternative.get("source_reference") or {}
            page = ref.get("page_number")
            out["ai_read"] = {"value": alternative.get("value"), "unit": alternative.get("unit"),
                              "page": page if isinstance(page, int) and page > 0 else None,
                              "sheet": ref.get("sheet_name") or None, "cell": ref.get("cell_or_range") or None}
        return out

    @staticmethod
    def _columns(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        columns = [{"key": "date", "label": "Date", "unit_in_cells": True},
                   {"key": "activity_quantity", "label": "Activity quantity", "unit_in_cells": True}]
        columns.extend({"key": key, "label": label, "unit_in_cells": True}
                       for key, label, _ in EXTRA_COLUMNS if any(key in row["cells"] for row in rows))
        return columns

    @staticmethod
    def _source(item: Any) -> dict[str, Any]:
        """Where one value was read, so the page can open the document at it: the candidate, and the
        page (a PDF or image) or the sheet and cell (a workbook or CSV). Missing parts are None."""

        ref = item.source_reference or {}
        page = ref.get("page_number")
        return {"candidate_id": item.candidate_id, "page": page if isinstance(page, int) and page > 0 else None,
                "sheet": ref.get("sheet_name") or None, "cell": ref.get("cell_or_range") or None}

    @staticmethod
    def _text(value: Any) -> str | None:
        if value is None or value == "":
            return None
        return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)

    @classmethod
    def _decision_entries(cls, doc: DocState, record: ReviewedRecord,
                          name_of: Callable[[str], str]) -> list[dict[str, Any]]:
        """Every decision on every field of one record, as history entries (who, when, what, where)."""

        out: list[dict[str, Any]] = []
        for field_name, item in record.fields.items():
            past = item.history or ([{"decision": item.status, "reviewer_id": item.reviewer,
                                      "reviewed_at": item.reviewed_at, "reviewed_value": item.value,
                                      "reviewed_unit": item.unit}] if item.status in ACTIONS else [])
            page = (item.source_reference or {}).get("page_number")
            for entry in past:
                decision = str(entry.get("decision"))
                action = ACTIONS.get(decision)
                if action is None:
                    continue
                snapshot = entry.get("candidate_snapshot") or {}
                found = snapshot.get("normalized_value") if snapshot else item.extracted
                if decision in REVIEWED:
                    value, unit = entry.get("reviewed_value"), entry.get("reviewed_unit") or item.unit
                    if decision == "edited" and snapshot and found in (None, "") \
                            and AI_SUGGESTED not in (snapshot.get("validation_flags") or []):
                        action = "added"  # the extractor found nothing; the reviewer keyed the value
                else:
                    value, unit = found, snapshot.get("unit") or item.unit
                login = entry.get("reviewer_id")
                if item.printed is not None and (said := printed_values.shown_as([item.printed], value, unit)) is not None:
                    value, unit = said.number, said.printed_unit or None  # as the record shows it (PRO-161)
                out.append({
                    **({"superseded_by_reread": True} if entry.get("superseded_by_reread") else {}),
                    "action": action, "actor_name": name_of(str(login)) if login else None,
                    "at": _iso(entry.get("reviewed_at")),
                    "field": HISTORY_FIELD_LABELS.get(field_name, field_name.replace("_", " ").capitalize()),
                    "value": cls._text(value), "unit": unit, "file_name": doc.document.get("file_name"), "page": page,
                    "count": 1, "_field_key": (doc.document_id, record.label, field_name), "_login": login})
        return out

    @staticmethod
    def _group_bulk_accepts(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Accepts by one person within one minute, on different values, become one entry:
        "K. Lee accepted 9 values". The same value accepted twice is never folded together."""

        groups: dict[tuple[Any, str], list[dict[str, Any]]] = {}
        for entry in entries:
            if entry["action"] == "accepted" and entry["at"] and entry["_login"] \
                    and not entry.get("superseded_by_reread"):
                groups.setdefault((entry["_login"], entry["at"][:16]), []).append(entry)
        folded: set[int] = set()
        out: list[dict[str, Any]] = []
        for members in groups.values():
            keys = [m["_field_key"] for m in members]
            if len(members) > 1 and len(set(keys)) == len(keys):
                folded.update(id(m) for m in members)
                latest = max(members, key=lambda m: m["at"])
                out.append({**latest, "field": None, "value": None, "unit": None, "file_name": None, "page": None,
                            "count": len(members)})
        out.extend(e for e in entries if id(e) not in folded)
        for entry in out:
            entry.pop("_field_key", None)
            entry.pop("_login", None)
        return out

    @staticmethod
    def _date_label(line: cl.CalculationLine, canonical_type_id: str | None, start: date | None,
                    end: date | None) -> str:
        """What the row's date is called: a bill's service period, a statement's period, a service visit's
        date, or the single date of a fuel purchase or delivery."""

        spans = start is not None and end is not None and start != end
        label = cl.date_label(canonical_type_id)
        if canonical_type_id == cl.MOBILE:
            return "Statement period" if spans else "Transaction date"
        if label == "Service period" and not spans and line.category == "stationary" and line.level2 != "natural-gas":
            return "Delivery date"
        return label

    @staticmethod
    def _activity_note(line: cl.CalculationLine) -> str | None:
        if line.category == "purchased_energy":
            what: str | None = ("energy quantity purchased" if line.level2 in THERMAL_LEVEL2
                                else "electricity quantity purchased / consumed")
        else:
            what = ACTIVITY_NOTES.get(line.category)
        return f"Activity quantity: {what}" if what else None

    @staticmethod
    def _is_utility_line(line: cl.CalculationLine) -> bool:
        return line.category == "purchased_energy" or (line.category == "stationary" and line.level2 == "natural-gas")

    @classmethod
    def _identifier_defs(cls, line: cl.CalculationLine) -> list[tuple[str, str]]:
        utility = cls._is_utility_line(line)
        return [(label, name) for label, name in IDENTIFIERS if utility or name not in UTILITY_ONLY]

    @staticmethod
    def _spelling(raw: Any) -> tuple[str, str]:
        """(display, comparison key) of an identifier: whitespace collapsed; the key is NFKC, case-folded and whitespace-collapsed."""

        text = " ".join(str(raw).split()) if raw not in (None, "") else ""
        return text, " ".join(unicodedata.normalize("NFKC", text).casefold().split())

    @classmethod
    def _identifier_groups(cls, line: cl.CalculationLine, on_line: list[tuple[DocState, list[ReviewedRecord]]],
                           facilities: list[dict[str, Any]],
                           decisions: dict[str, dict[str, Any]], company: str | None = None) -> list[dict[str, Any]]:
        """Each identifier that applies to the line, with its documents grouped by value, and the documents without it."""

        out: list[dict[str, Any]] = []
        for label, field_name in cls._identifier_defs(line):
            is_facility = field_name == "facility_name"
            groups: dict[str, dict[str, dict[str, Any]]] = {}
            shown: dict[str, str] = {}  # comparison key -> the first spelling seen
            for doc, records in on_line:
                for record in records:
                    how: str | None = None
                    if is_facility:
                        found = cl.facility_match(facilities, decisions, doc.document_id, record, company)
                        reads = [(str(found[0].get("name")), False)] if found else []
                        how = found[1] if found else None
                    else:
                        reads = record.identifiers(field_name)
                    for raw, by_claude in reads:
                        text, norm = cls._spelling(raw)
                        if not text:
                            continue
                        shown.setdefault(norm, text)
                        entry = groups.setdefault(norm, {}).setdefault(
                            doc.document_id, {"document_id": doc.document_id, "file_name": doc.document.get("file_name")})
                        if is_facility:
                            entry["matched_by"] = how
                        else:
                            # A document counts once; a value a rule also read is not marked as Claude's.
                            entry["read_by_claude"] = by_claude and entry.get("read_by_claude", True)
            with_value = {d for docs in groups.values() for d in docs}
            item: dict[str, Any] = {
                "label": label,
                "values": [{"value": shown[norm], "documents": sorted(docs.values(), key=lambda d: str(d["file_name"]))}
                           for norm, docs in sorted(groups.items())],
                "not_found": [{"document_id": d.document_id, "file_name": d.document.get("file_name")}
                              for d, _ in on_line if d.document_id not in with_value],
                "documents_with": len(with_value), "documents_total": len(on_line),
            }
            if is_facility:
                item["matched_by"] = sorted({str(d["matched_by"]) for g in groups.values() for d in g.values()})
            out.append(item)
        return out

    @classmethod
    def _identifiers(cls, line: cl.CalculationLine,
                     on_line: list[tuple[DocState, list[ReviewedRecord]]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for label, field_name in cls._identifier_defs(line):
            found: dict[str, set[str]] = {}
            shown: dict[str, str] = {}
            for doc, records in on_line:
                for record in records:
                    for raw, _ in record.identifiers(field_name):
                        text, norm = cls._spelling(raw)
                        if text:
                            shown.setdefault(norm, text)
                            found.setdefault(norm, set()).add(doc.document_id)
            out.extend({"label": label, "value": shown[norm], "documents_with": len(ids), "documents_total": len(on_line)}
                       for norm, ids in sorted(found.items()))
        return out
