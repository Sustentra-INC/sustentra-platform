"""BE-7: where a request reply's file goes in Supporting documents, and what arrived from requests.

Pure functions, no database and no I/O; ``api/request_file_placement.py`` loads, locks, saves and audits.

A **folder** is a place a document can be filed on the Evidence page. Its ``key`` is the Evidence page's own id for the
place: a calculation line's key, a category's General (``<category>:general``), Block 1 (``block:summary``), or a Block 1
folder (``folder:<id>``). Its ``path`` is the labels the page shows, "Scope 1 › Stationary combustion › Natural gas ›
Kent Cannery". Unassigned places are not folders to save into.

A document is filed by its decision (``workpaper_items`` kind ``document``): ``placements`` ``[{"from": "*", "to": key}]``
(``*`` is every place the document is in, so it is filed there however its read turns out), ``folderId`` for a Block 1
folder, ``origin`` (``services/request_origin``) and, for a replace, ``relationships`` ``[{"kind": "supersedes",
"otherDocumentId": old}]``: the reviewers' own way to mark a document superseded, which the recalculation reads
(``reviewed_evidence.set_aside_reason``).

The suggestion has two parts. The structural one comes from where the request sits (its category node) and from the
document it was raised on. The read one comes from one cheap read of the file (``request_file_read``), turned into the
line the file belongs on by the rules the Evidence page uses for every record (``calculation_lines.place_record``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from backend.app.services import calculation_lines as cl
from backend.app.services import line_plan
from backend.app.services import request_origin as ro
from backend.app.services import request_tree_service as rts
from backend.app.services.evidence_tree_service import DocState, Loaded
from backend.app.services.reviewed_evidence import AI_SUGGESTED, _norm_text, group_reviewed_records

SUPPORTING = "supporting"
REFERENCE = "reference"  # Block 1: the client's own summary documents, reference only
SCOPE_LABEL = dict(cl.SCOPES)
BLOCK_LABEL = rts.BLOCK_LABEL
UNASSIGNED_LABELS = {cl.BLOCK_UNASSIGNED: "Unassigned documents", cl.SUPPORTING_UNASSIGNED: "Unassigned supporting evidence"}
FOLDER_PREFIX = "folder:"
MAX_DOCUMENTS = 50
READING_STATES = frozenset({"not_started", "queued", "in_progress"})  # the document has no read to show yet
STRUCTURAL_REASON = "Based on where the request sits"
AI = "Sustentra's AI"


class PlacementError(Exception):
    """A refused placement: the HTTP status and the ``detail`` code."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


@dataclass(frozen=True)
class Folder:
    key: str
    path: tuple[str, ...]
    target: str  # where the document is filed (a Block 1 folder files it in Block 1)
    folder_id: str | None = None  # the Block 1 folder
    kind: str = SUPPORTING

    def public(self) -> dict[str, Any]:
        return {"key": self.key, "path": list(self.path)}


# --- the folders ---------------------------------------------------------------------------------
def anchor_label(line: cl.CalculationLine, facility_names: Mapping[str, str]) -> str:
    if line.facility_id and line.facility_id in facility_names:
        return facility_names[line.facility_id]
    prefix = f"{line.level2_label}, "
    return line.label[len(prefix):] if line.label.startswith(prefix) else line.label


def folders_of(loaded: Loaded, settings: Mapping[str, Any] | None) -> list[Folder]:
    """Every place a file can be saved to, in the Evidence page's order: each category's lines then its General, then
    Block 1 and its folders."""

    facility_names = {cl.facility_anchor_id(f): str(f.get("name")) for f in loaded.facilities}
    out: list[Folder] = []
    for category, label, scope in cl.CATEGORIES:
        head = (SCOPE_LABEL[scope], label)
        for line in loaded.lines:
            if line.category == category:
                # a company-wide (contractual instrument) line has no Level 3 on the page: its path ends at the type
                flat = line.anchor_kind == "company" and line.category == "contractual"
                third = () if flat else (anchor_label(line, facility_names),)
                out.append(Folder(line.key, (*head, line.level2_label, *third), line.key))
        general = cl.general_target(category)
        out.append(Folder(general, (*head, cl.GENERAL_LABEL), general))
    out.append(Folder(cl.BLOCK_SUMMARY, (BLOCK_LABEL,), cl.BLOCK_SUMMARY, kind=REFERENCE))
    for folder in cl.stored_folders(dict(settings) if settings else None):
        out.append(Folder(f"{FOLDER_PREFIX}{folder['id']}", (BLOCK_LABEL, str(folder["name"])), cl.BLOCK_SUMMARY,
                          folder_id=str(folder["id"]), kind=REFERENCE))
    return out


def block_of(key: Any) -> list[str]:
    """The block a folder key sits in, where the page's block says more than "Supporting documents"; else nothing."""

    if not isinstance(key, str):
        return []
    if key == cl.BLOCK_SUMMARY or key.startswith(FOLDER_PREFIX):
        return [BLOCK_LABEL]
    return [UNASSIGNED_LABELS[key]] if key in UNASSIGNED_LABELS else []


def folder_or_refuse(folders: Sequence[Folder], key: Any) -> Folder:
    """The folder with this key (422 ``invalid_folder`` for anything else: unknown, stale, not a text)."""

    if isinstance(key, str) and len(key) <= 200:
        found = next((f for f in folders if f.key == key), None)
        if found is not None:
            return found
    raise PlacementError(422, "invalid_folder")


def path_of(slots: Iterable[cl.Slot], folders: Sequence[Folder], decision: Mapping[str, Any] | None = None) -> list[str]:
    """The labels of where a document is filed now (its first place), [] when it is nowhere."""

    ids = {f.folder_id for f in folders if f.folder_id}
    for slot in slots:
        if slot.target == cl.BLOCK_SUMMARY:
            folder_id = cl.document_folder(dict(decision) if decision else None, {i for i in ids if i})
            found = next((f for f in folders if f.folder_id == folder_id and folder_id), None)
            return list(found.path) if found else [BLOCK_LABEL]
        found = next((f for f in folders if f.key == slot.target), None)
        if found is not None:
            return list(found.path)
        if slot.target in UNASSIGNED_LABELS:
            return [UNASSIGNED_LABELS[slot.target]]
    return []


def join_path(path: Sequence[str]) -> str:
    return " › ".join(path)


# --- where the request sits -----------------------------------------------------------------------
def request_node(ask: Mapping[str, Any], loaded: Loaded, settings: Mapping[str, Any] | None) -> str | None:
    """The documents-tab node the request is filed under: its category (a user category resolves to the system node it
    hangs on), else the default its source document gives. None when it sits on no documents node (the Methodology tab,
    "Uncategorised")."""

    user = {e["key"]: e for e in rts.stored_categories(settings)}
    key = rts.key_of(ask)
    seen = 0
    while key in user and seen < 5:
        if user[key]["tab"] != "documents":
            return None
        key, seen = user[key].get("parent"), seen + 1
    if key is None or key in user or rts.tab_of_key(key, {}) != "documents":
        context = rts.DocumentContext(loaded.lines, {d.document_id: d for d in loaded.docs})
        key = rts.default_key(ask, context)
        if rts.tab_of_key(key, {}) != "documents":
            return None
    # The Unassigned folders are where a request goes when nothing places it: they suggest no folder for its files.
    return key if key and not key.startswith("root:") and key not in rts.UNASSIGNED_NODES else None


def node_label(node: str | None, loaded: Loaded) -> str | None:
    if node is None:
        return None
    if node == rts.BLOCK_KEY:
        return BLOCK_LABEL
    if node.startswith("scope:"):
        return SCOPE_LABEL.get(node.partition(":")[2])
    if node in cl.CATEGORY_LABEL:
        return cl.CATEGORY_LABEL[node]
    if node in cl.GENERAL_TARGETS:
        return f"{cl.CATEGORY_LABEL[node.removesuffix(cl.GENERAL_SUFFIX)]} › {cl.GENERAL_LABEL}"
    category, _, level2 = node.partition(":")
    line = next((ln for ln in loaded.lines if ln.category == category and ln.level2 == level2), None)
    return line.level2_label if line else None


def targets_under(node: str | None, loaded: Loaded) -> set[str]:
    """The places (folder targets) that sit under a documents node."""

    if node is None:
        return set()
    if node == rts.BLOCK_KEY:
        return {cl.BLOCK_SUMMARY}
    if node.startswith("scope:"):
        scope = node.partition(":")[2]
        return {*(ln.key for ln in loaded.lines if cl.CATEGORY_SCOPE[ln.category] == scope),
                *(cl.general_target(c) for c, _, owner in cl.CATEGORIES if owner == scope)}
    if node in cl.CATEGORY_LABEL:
        return {*(ln.key for ln in loaded.lines if ln.category == node), cl.general_target(node)}
    if node in cl.GENERAL_TARGETS:
        return {node}
    category, _, level2 = node.partition(":")
    return {ln.key for ln in loaded.lines if ln.category == category and ln.level2 == level2}


def structural_folder(node: str | None, loaded: Loaded, folders: Sequence[Folder]) -> Folder | None:
    """The folder the request's own place points at: Block 1, a General, the one line of a fuel, else the General of the
    category. None when the request sits on no documents node."""

    if node is None:
        return None
    by_key = {f.key: f for f in folders}
    if node == rts.BLOCK_KEY:
        return by_key[cl.BLOCK_SUMMARY]
    if node in cl.GENERAL_TARGETS:
        return by_key[node]
    category = node.partition(":")[0]
    if node.startswith("scope:") or category not in cl.CATEGORY_LABEL:
        return None
    lines = [ln for ln in loaded.lines if ln.category == category and (node == category or ln.level2 == node.partition(":")[2])]
    if node != category and len(lines) == 1:
        return by_key[lines[0].key]
    return by_key[cl.general_target(category)]


def request_kind(node: str | None) -> str | None:
    """Reference (Block 1) or supporting, from where the request sits; None when it is not on a documents node."""

    if node is None:
        return None
    return REFERENCE if node == rts.BLOCK_KEY else SUPPORTING


# --- what the file reads as ----------------------------------------------------------------------
@dataclass(frozen=True)
class ReadFacts:
    type_id: str | None
    type_label: str | None
    facility_anchor: str | None  # a Setup facility's anchor id
    facility_name: str | None
    period_start: date | None
    period_end: date | None
    line_key: str | None  # the line the file's first record belongs on by default
    ai_used: bool

    @property
    def kind(self) -> str | None:
        if self.type_id in cl.SUMMARY_TYPES:
            return REFERENCE
        return SUPPORTING if self.type_id else None


def _month_year(day: date) -> str:
    return day.strftime("%b %Y")


def period_label(start: date | None, end: date | None) -> str | None:
    if start is None and end is None:
        return None
    first, last = start or end, end or start
    assert first is not None and last is not None
    if (first.year, first.month) == (last.year, last.month):
        return _month_year(first)
    return f"{_month_year(first)} – {_month_year(last)}"


def read_facts(read: Mapping[str, Any] | None, *, loaded: Loaded, reference: Any, settings: Mapping[str, Any] | None,
               company: str | None, file_name: str, ai_allowed: bool) -> ReadFacts | None:
    """The cached read of a file as facts about it, placed by the rules the Evidence page uses. ``ai_allowed`` False
    (the switch is off or the cap reached) drops everything Sustentra's AI contributed to the read."""

    if not isinstance(read, Mapping):
        return None
    from backend.app.services.engagement_recalculation_service import parse_inputs

    type_id = str(read.get("type_id") or "") or None
    items = [dict(i) for i in read.get("items") or [] if isinstance(i, dict)]
    if not ai_allowed:
        items = [i for i in items if AI_SUGGESTED not in (i.get("validation_flags") or [])]
    inputs = parse_inputs(dict(settings or {}))
    records = group_reviewed_records({"document_id": "request-file", "file_name": file_name}, type_id or "", items, [],
                                     with_history=False) if type_id else []
    # The file is for one facility only when every row that names a place is placed on that same facility (a row with
    # no place, or a total row, says nothing): a file of several sites is never suggested onto its first row's facility.
    named = [r for r in records if _names_a_place(r)]
    every = [cl.place_record(r, ref=reference, facilities=loaded.facilities, decisions={},
                             vehicle_groups=inputs.vehicle_groups, fuel_choices=inputs.fuel_choices,
                             company=company, plan=line_plan.read_plan(settings)) for r in (named or records)]
    anchors = {cl.facility_anchor_id(p.facility) if p.facility else None for p in every}
    placed = every[0] if every and len(anchors) == 1 else None
    facility = placed.facility if placed is not None else None
    anchor = cl.facility_anchor_id(facility) if facility else None
    name = str(facility.get("name")) if facility else None
    suggested = read.get("facility_suggestion") if ai_allowed else None
    names_a_place = bool(named)
    if facility is None and isinstance(suggested, dict) and not names_a_place:
        # Sustentra's AI named a facility the file does not: only for a file none of whose rows names a place
        found = next((f for f in loaded.facilities if str(f.get("facilityId")) == str(suggested.get("facility_id"))), None)
        if found is not None:
            anchor, name = cl.facility_anchor_id(found), str(found.get("name"))
    if name is None and records:
        printed = {" ".join(str(p).split()) for r in records if (p := r.best("facility_name"))}
        name = printed.pop() if len(printed) == 1 else None
    periods = [cl.record_period(r) for r in records]
    starts, ends = [p[0] for p in periods if p[0]], [p[1] for p in periods if p[1]]
    keys = {p.line_key for p in every}  # one line for every row (a company-wide one holds several facilities')
    line_key = next(iter(keys)) if len(keys) == 1 else None
    if line_key is None and anchor and placed is not None and placed.category and placed.level2 and placed.anchor_kind:
        # the facility's line of that fuel as it is listed (a planned one may carry the facility's earlier name)
        line_key = next((ln.key for ln in loaded.lines if ln.anchor_kind == placed.anchor_kind == "facility"
                         and ln.facility_id == anchor and (ln.category, ln.level2) == (placed.category, placed.level2)),
                        None) or cl.line_key(cl.CATEGORY_SCOPE[placed.category], placed.category, placed.level2,
                                             placed.anchor_kind, anchor)
    ai_used = bool(read.get("ai_used")) and ai_allowed
    return ReadFacts(type_id, cl.type_name(type_id), anchor, name, min(starts) if starts else None,
                     max(ends) if ends else None, line_key, ai_used)


def _article(text_: str) -> str:
    return "an" if text_[:1].lower() in "aeiou" else "a"


def _read_sentence(facts: ReadFacts) -> str | None:
    if not facts.type_label:
        return None
    label = facts.type_label[:1].lower() + facts.type_label[1:]
    subject = f"{AI} read the file as" if facts.ai_used else "The file reads as"
    where = f" for {facts.facility_name}" if facts.facility_name else ""
    when = period_label(facts.period_start, facts.period_end)
    return f"{subject} {_article(label)} {label}{where}{', service period ' + when if when else ''}."


_TOTAL_LABELS = frozenset({"total", "totals", "grand total", "subtotal", "sub total", "sum", "all sites", "all facilities"})


def _names_a_place(record: Any) -> bool:
    """Whether a record's own row names a place (a facility name or a service address). A total row's label
    ("Total", "Grand total") is no place."""

    name, address = _norm_text(record.for_placement("facility_name")), _norm_text(record.for_placement("service_address"))
    return bool(address or (name and name not in _TOTAL_LABELS))


# --- the suggestions ------------------------------------------------------------------------------
def suggest_folder(node: str | None, loaded: Loaded, folders: Sequence[Folder],
                   facts: ReadFacts | None) -> dict[str, Any] | None:
    by_key = {f.key: f for f in folders}
    label = node_label(node, loaded)
    sentence = _read_sentence(facts) if facts else None
    if facts is not None and facts.type_id in cl.SUMMARY_TYPES:
        pick: Folder | None = by_key[cl.BLOCK_SUMMARY]
    elif facts is not None and facts.line_key in by_key:
        pick = by_key[facts.line_key]
    else:
        pick = None
    if pick is not None and sentence:
        lead = f"The request sits under {label}. " if label else ""
        return {**pick.public(), "reason": lead + sentence}
    structural = structural_folder(node, loaded, folders)
    if structural is None:
        return None
    return {**structural.public(), "reason": STRUCTURAL_REASON}


def document_summary(doc: DocState, loaded: Loaded, folders: Sequence[Folder],
                     decision: Mapping[str, Any] | None) -> dict[str, Any]:
    periods = [cl.record_period(r) for r in doc.records]
    starts, ends = [p[0] for p in periods if p[0]], [p[1] for p in periods if p[1]]
    # the document's facility only when every record is on the same one: never the first record's for them all
    anchors = {a for a, r in zip(doc.facility_ids, doc.records) if _names_a_place(r)} or set(doc.facility_ids)
    anchor = next(iter(anchors)) if len(anchors) == 1 else None
    names = {cl.facility_anchor_id(f): str(f.get("name")) for f in loaded.facilities}
    printed = {" ".join(str(p).split()) for r in doc.records if (p := r.best("facility_name"))}
    facility = names.get(anchor) if anchor else (printed.pop() if len(printed) == 1 else None)
    path = path_of(doc.slots, folders, decision)
    reference = cl.in_summary_block(doc.slots)
    start, end = (min(starts) if starts else None), (max(ends) if ends else None)
    return {"document_id": doc.document_id, "file_name": doc.document.get("file_name"), "facility": facility,
            "period": period_label(start, end), "period_start": start.isoformat() if start else None,
            "period_end": end.isoformat() if end else None, "folder": path,
            "accepted_values": 0 if reference else cl.tally(doc.records)["accepted"],
            "kind": REFERENCE if reference else SUPPORTING, "_anchor": anchor}


def _overlaps(doc: Mapping[str, Any], facts: ReadFacts) -> bool:
    if facts.period_start is None and facts.period_end is None:
        return False
    first = date.fromisoformat(doc["period_start"]) if doc["period_start"] else None
    last = date.fromisoformat(doc["period_end"]) if doc["period_end"] else None
    if first is None and last is None:
        return False
    start, end = facts.period_start or facts.period_end, facts.period_end or facts.period_start
    first, last = first or last, last or first
    assert start and end and first and last
    return first <= end and start <= last


def rank_documents(loaded: Loaded, folders: Sequence[Folder], decisions: Mapping[str, Mapping[str, Any]], *,
                   source_document_id: str | None, node: str | None, facts: ReadFacts | None,
                   file_kind: str | None) -> list[tuple[int, dict[str, Any], dict[str, bool]]]:
    """Every document the file could replace, closest first: ``(score, summary, why)``. A document of the other kind
    (Block 1 for a supporting file and the reverse) is left out, since a replace would be refused."""

    under = targets_under(node, loaded)
    ranked: list[tuple[int, dict[str, Any], dict[str, bool]]] = []
    for doc in loaded.docs:
        summary = document_summary(doc, loaded, folders, decisions.get(doc.document_id))
        if file_kind is not None and summary["kind"] != file_kind:
            continue
        why = {
            "source": doc.document_id == source_document_id,
            "place": any(s.target in under for s in doc.slots),
            "facility": bool(facts and facts.facility_anchor and facts.facility_anchor in doc.facility_ids),
            "period": bool(facts and _overlaps(summary, facts)),
        }
        score = 100 * why["source"] + 40 * why["place"] + 30 * why["facility"] + 20 * why["period"]
        ranked.append((score, summary, why))
    ranked.sort(key=lambda r: (-r[0], str(r[1]["file_name"] or ""), str(r[1]["document_id"])))
    return ranked


def replace_reason(summary: Mapping[str, Any], why: Mapping[str, bool], facts: ReadFacts | None) -> str:
    name = summary["file_name"]
    same = ("facility and service period" if why["facility"] and why["period"]
            else "facility" if why["facility"] else "service period" if why["period"] else None)
    if why["source"]:
        base = f"This request was raised on {name}"
        return f"{base}, and both files cover the same {same}." if same else f"{base}."
    ai = bool(facts and facts.ai_used)
    return (f"{AI} read this file as covering the same {same} as {name}." if ai
            else f"This file reads as covering the same {same} as {name}.")


def suggestions(*, loaded: Loaded, settings: Mapping[str, Any] | None, decisions: Mapping[str, Mapping[str, Any]],
                ask: Mapping[str, Any], facts: ReadFacts | None) -> dict[str, Any]:
    """The answer to the placement-suggestions read."""

    folders = folders_of(loaded, settings)
    node = request_node(ask, loaded, settings)
    source = rts.source_of(ask).get("documentId")
    file_kind = (facts.kind if facts else None) or request_kind(node)
    ranked = rank_documents(loaded, folders, decisions, source_document_id=str(source) if source else None, node=node,
                            facts=facts, file_kind=file_kind)
    replace: dict[str, Any] | None = None
    if ranked:
        score, best, why = ranked[0]
        if why["source"] or (why["facility"] and (why["period"] or why["place"])):
            replace = {"document_id": best["document_id"], "file_name": best["file_name"], "facility": best["facility"],
                       "period": best["period"], "accepted_values": best["accepted_values"],
                       "reason": replace_reason(best, why, facts)}
    documents = [{k: v for k, v in s.items() if k not in ("_anchor", "kind", "accepted_values")}
                 for _, s, _ in ranked[:MAX_DOCUMENTS]]
    return {"folder": suggest_folder(node, loaded, folders, facts), "folders": [f.public() for f in folders],
            "replace": replace, "documents": documents, "ai_used": bool(facts and facts.ai_used)}


# --- what a save or a replace writes --------------------------------------------------------------
def origin_record(action: str, *, ask_id: str, reply_id: str, file_id: str, user_id: str, user_name: str, at: str,
                  folder_key: str, folder_name: str | None = None, replaced_document_id: str | None = None,
                  old_accepted_values_set_aside: int | None = None, folder_path: Sequence[str] = (),
                  replaced_name: str | None = None) -> dict[str, Any]:
    return {"kind": ro.ORIGIN_KIND, "action": action, "ask_id": ask_id, "reply_id": reply_id, "file_id": file_id,
            ro.LISTED_UNTIL_OPENED: True,
            "saved_by": user_id, "saved_by_name": user_name, "saved_at": at, "folder_key": folder_key,
            **({"folder_name": folder_name} if folder_name else {}),
            **({"folder_path": list(folder_path)} if folder_path else {}),
            **({"replaced_name": replaced_name} if replaced_name else {}),
            **({"replaced_document_id": replaced_document_id} if replaced_document_id else {}),
            **({"old_accepted_values_set_aside": old_accepted_values_set_aside}
               if old_accepted_values_set_aside is not None else {})}


def person_placed(old: DocState, decision: Mapping[str, Any] | None) -> dict[str, Any]:
    """B-11: the notes (``placedOn``: who, when) of the places a PERSON put the document in: a move recorded by the move
    route, or a pick recorded by a request file save. A document the system placed gives ``{}``."""

    notes = (decision or {}).get("placedOn")
    if not isinstance(notes, Mapping) or not (decision or {}).get("placements"):
        return {}
    system = {s.target for s in old.default_slots}
    return {t: dict(n) for t, n in notes.items()
            if isinstance(n, Mapping) and any(s.target == t for s in old.slots) and (t not in system or n.get("picked"))}


def placement_payload(existing: Mapping[str, Any], document_id: str, folder: Folder, origin: dict[str, Any],
                      supersedes: str | None = None, placed_on: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The new document's decision: filed in ``folder`` (``*`` is every place it is in, whatever its read says), with
    its origin and, for a replace, the ``supersedes`` that sets the old document aside."""

    payload: dict[str, Any] = {k: v for k, v in existing.items() if k not in ("folderId", "placements")}
    payload.update({"documentId": document_id, "placements": [{"from": cl.ALL_PLACES, "to": folder.target}],
                    ro.ORIGIN_KEY: origin})
    if folder.folder_id:
        payload["folderId"] = folder.folder_id
    # B-11: who put the document on this line and when. A save is the person's pick; a replace inherits the old
    # document's note only when a person had placed that one (else the new one is system-placed and sets no fuel)
    payload.pop("placedOn", None)
    if placed_on:
        payload["placedOn"] = dict(placed_on)
    if supersedes:
        relationships = [r for r in payload.get("relationships") or [] if isinstance(r, dict)]
        payload["relationships"] = [*relationships, {"kind": "supersedes", "otherDocumentId": supersedes,
                                                     "origin": ro.RELATIONSHIP_ORIGIN}]
    return payload


def old_folder(old: DocState, folders: Sequence[Folder], decision: Mapping[str, Any] | None) -> Folder | None:
    """The folder the document being replaced sits in now: its largest place that is a folder (a Block 1 document: its
    Block 1 folder). None when it sits only in an Unassigned place (the new document then goes there too)."""

    ids = {f.folder_id for f in folders if f.folder_id}
    for slot in sorted(old.slots, key=lambda s: -len(s.records)):
        if slot.target == cl.BLOCK_SUMMARY:
            folder_id = cl.document_folder(dict(decision) if decision else None, {i for i in ids if i})
            return next((f for f in folders if folder_id and f.folder_id == folder_id), None) or \
                next(f for f in folders if f.key == cl.BLOCK_SUMMARY)
        found = next((f for f in folders if f.key == slot.target), None)
        if found is not None:
            return found
    return None


def system_line(action: str, path: Sequence[str], by: str, replaced_name: str | None = None) -> str:
    if action == ro.REPLACED:
        return f"Replaced {replaced_name or 'a document'} by {by}"
    return f"Saved to {join_path(path)} by {by}"


# --- the arrivals feed ----------------------------------------------------------------------------
def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def arrivals(loaded: Loaded, settings: Mapping[str, Any] | None, decisions: Mapping[str, Mapping[str, Any]], *,
             since: datetime | None, dismissed_at: datetime | None,
             opened: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """Documents saved or replaced from requests that the user has not opened, newest first; one saved without the
    ``listed_until_opened`` mark (before it existed) is listed only while values wait or it is being read. The banner
    hides what the user dismissed (``dismissed_at``) and what is not after ``since``; the red dots do not follow it.
    A document the user has opened (``opened``) is no longer new to them."""

    folders = folders_of(loaded, settings)
    names = {d.document_id: d.document.get("file_name") for d in [*loaded.docs, *loaded.aside]}
    found: list[tuple[datetime, dict[str, Any]]] = []
    for doc in loaded.docs:
        if doc.document_id in opened:
            continue
        origin = ro.origin_of(decisions.get(doc.document_id))
        at = parse_time(origin["saved_at"]) if origin else None
        if origin is None or at is None:
            continue
        # Just saved and not read yet: it is an arrival already (its values are not known), so the banner appears now.
        still_reading = not doc.records and str(doc.document.get("processing_status") or "").lower() in READING_STATES
        waiting = None if still_reading else (0 if cl.in_summary_block(doc.slots) else cl.tally(doc.records)["to_review"])
        if waiting == 0 and not ro.listed_until_opened(origin):
            continue
        if (since and at <= since) or (dismissed_at and at <= dismissed_at):
            continue
        old_id = origin.get("replaced_document_id")
        found.append((at, {
            "document_id": doc.document_id, "file_name": doc.document.get("file_name"), "action": origin["action"],
            "replaced_document": {"document_id": old_id, "file_name": names.get(old_id)} if old_id else None,
            "folder_path": path_of(doc.slots, folders, decisions.get(doc.document_id)),
            "by": origin.get("saved_by_name"), "by_user_id": origin.get("saved_by"), "at": origin["saved_at"],
            "values_to_accept": waiting, "reading": still_reading, "ask_id": origin["ask_id"], "reply_id": origin["reply_id"],
            "file_id": origin["file_id"]}))
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [entry for _, entry in found]
