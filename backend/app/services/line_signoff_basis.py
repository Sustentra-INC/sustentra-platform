"""What ONE calculation line's sign-off depends on (``signoff_service``): the line's own records, values, documents,
decisions, working and company column, and everything that cannot be tied to particular lines.

Two halves, and the rule between them is "when unsure, stale":

* of the line: the records filed on it as Supporting documents files them (every value and the decisions on it, the
  facility each is placed at), its documents' saved decisions, the reviewers' decisions on the line, its entry in the
  facility list and the reviewer's line list, and what the recalculation worked it from (rows, conversion, factors,
  GWP, share), and what its company column shows, whichever workbook it is from;
* of every line: anything else that counts for a verification sign-off. A setting not named in ``_OF_A_LINE``, a
  Methodology decision other than a scope's factor source, a company value stored for the whole engagement, a decision
  on a document the tree does not know, the reporting period and the calculation rules.

Totals are not part of it: the signature keeps the line's figure and ``signoff_service`` compares that itself.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser
from backend.app.services import evidence_cache
from backend.app.services.methodology_review import META_KEY

# Settings that reach a line only through what is worked out for it below, so a change to them is not everyone's:
# the facility list and its accepted shares (the facility entries of the line, each record's placement, the share in
# its working), the reviewer's own lines (the line's entry), how lines are planned and named (which records a line holds).
_OF_A_LINE = frozenset({"facilities", "facilityShares", "evidenceLines", "evidenceLevel2Names", "calculationLines"})
# in settings["recalculation"]: keyed by line key
_BY_LINE = ("reported_lines", "reported_activity", "company_units")
# in a document's saved decision: read off the records themselves, so they are left out for a document that sits in
# several places (a move or an Accept of one of its records is not the others' change)
_READ_OFF_RECORDS = ("placements", "folderId")

_METHODOLOGY = text(
    """
    SELECT item_key, md5(jsonb_build_object('d', payload->'decision', 'v', payload->'value_history',
             'h', payload->'history', 'u', payload->'user_added', 'r', payload->'removed')::text) AS digest
      FROM workpaper_items
     WHERE engagement_id = :eid AND kind = 'methodology' AND item_key <> :meta
       AND (jsonb_typeof(payload->'decision') = 'object'
            OR jsonb_array_length(CASE WHEN jsonb_typeof(payload->'history') = 'array'
                                       THEN payload->'history' ELSE '[]'::jsonb END) > 0
            OR jsonb_array_length(CASE WHEN jsonb_typeof(payload->'value_history') = 'array'
                                       THEN payload->'value_history' ELSE '[]'::jsonb END) > 0
            OR payload->>'user_added' = 'true' OR payload->>'removed' = 'true')
     ORDER BY item_key
    """
)
# add-only rows. A locate run's suggestions are not a decision (BE-11c).
_LINE_DECISIONS = text(
    """
    SELECT item_key, payload ->> 'line_key' AS line_key FROM workpaper_items
     WHERE engagement_id = :eid AND kind = 'calc_line'
       AND NOT (coalesce(payload ->> 'target', '') = 'company' AND coalesce(payload ->> 'target_id', '') = 'located')
     ORDER BY item_key
    """
)
_DOCUMENT_ITEMS = text(
    "SELECT item_key, payload - 'claim' AS payload FROM workpaper_items "
    "WHERE engagement_id = :eid AND kind = 'document' ORDER BY item_key"
)
_VALUE_DECISIONS = text(
    "SELECT document_id, count(*) || ':' || max(seq) AS stamp FROM s1_review_decisions "
    "WHERE document_id IN (SELECT document_id FROM s1_documents WHERE engagement_id = CAST(:eid AS text)) "
    "GROUP BY document_id ORDER BY document_id"
)


def _stable(value: Any) -> Any:
    """Numbers to nine significant digits, so a float's error is never a change."""

    if isinstance(value, float):
        return float(f"{value:.9g}")
    if isinstance(value, Mapping):
        return {str(k): _stable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_stable(v) for v in value]
    return value


def _sorted(items: list[Any]) -> list[Any]:
    return sorted(items, key=lambda item: json.dumps(item, sort_keys=True, default=str))


def _values(record: Any) -> list[Any]:
    """Every value of a record with what was decided on it, and those of the records an accepted total counts."""

    found = [[name, v.candidate_id, v.status, v.value, v.extracted, v.unit, v.read_unit, v.outside_record,
              v.taken_out, v.decision_id, len(v.history or [])]
             for name, item in record.fields.items() for v in item.each()]
    return [_sorted(found), record.holds_total, _sorted([_values(part) for part in record.parts])]


def _company(states: Mapping[str, dict[str, Any]], key: str) -> list[Any]:
    """What the company column of a stationary line shows, after the rules for withdrawn, replaced and duplicate
    files: each value, its unit, the document it is from and how it stands. Of the engagement-wide values the panel
    draws the GWPs only. An empty value is left out, so a workbook that says nothing of the line changes nothing."""

    from backend.app.api import company_column as company_api  # lazy: the api package imports services
    from backend.app.services.company_column import panel
    from backend.app.services.company_column import values as cv

    out: list[Any] = []
    for value in company_api.line_column(states, key):
        if value["level"] != cv.LINE and not value["id"].startswith("gwp."):
            continue
        said = panel.stated(value)
        # a rejected value shows as rejected, and a share that cannot be read keeps the panel's total empty
        if said is None and value["status"] != "rejected" and not (value["id"] == "share" and value.get("ambiguous")):
            continue
        source = (said or {}).get("source") or {}
        out.append([value["id"], value["status"], (said or {}).get("value"), (said or {}).get("unit"),
                    source.get("document_id"), source.get("set_aside"), value.get("period")])
    return out


def _working(line: Mapping[str, Any]) -> dict[str, Any]:
    """What a line is worked from, totals left out."""

    step1, step2, company = line.get("step1") or {}, line.get("step2") or {}, line.get("company") or {}
    rows = [[r.get(k) for k in ("document_id", "candidate_id", "period_start", "period_end", "quantity", "unit",
                                "share_in_period", "counted_quantity", "operator", "date_missing", "outside_period")]
            for r in step1.get("rows") or []]
    return {"rows": _sorted(rows), "total": step1.get("total"),
            "conversion": [step2.get("from_unit"), step2.get("to_unit"), step2.get("factor")],
            "method": line.get("method"), "excluded": line.get("excluded_from_boundary"),
            "unmapped": line.get("share_unmapped"), "failed": line.get("failed_runs"),
            "smb": line.get("smb"), "steam": line.get("steam"),
            "reported": line.get("reported_total_co2e_t"), "company_activity": company.get("activity")}


def _factors(line: Mapping[str, Any]) -> dict[str, Any]:
    """The factor source, factors, GWP and share that apply to a line."""

    gases = [[r.get("gas"), r.get("ef"), r.get("unit_conversion"), r.get("gwp"), r.get("biogenic")]
             for r in (line.get("step3") or {}).get("gases") or []]
    return {"gases": _sorted(gases), "source": (line.get("ef_source") or {}).get("id"),
            "gwp_set": (line.get("gwp_set") or {}).get("id"), "share": line.get("consolidated_share_pct")}


class LineInputs:
    """One engagement's inputs, read once for every line asked about."""

    def __init__(self) -> None:
        self.settings: dict[str, Any] = {}
        self.period: list[str] = []
        self.rules = ""
        self.documents: list[Any] = []  # DocState
        self.run: list[Mapping[str, Any]] | None = None  # the calculation lines; None: the recalculation failed
        self.methods: dict[str, Any] = {}
        self.methodology = ""
        self.company: dict[str, dict[str, Any]] = {}  # what the company columns are built from
        self.line_decisions: dict[str, list[str]] = {}
        self.everyones_decisions: list[str] = []
        self.document_items: dict[str, dict[str, Any]] = {}
        self.value_stamps: dict[str, str] = {}
        self.untied_values: list[Any] = []
        self.untied_documents: list[Any] = []

    def of(self, key: str) -> dict[str, str]:
        """The parts of one line's sign-off basis as they are now (``signoff_service._stale``)."""

        values: list[Any] = []
        documents: list[Any] = []
        facility_ids: set[str] = set()
        for doc in self.documents:
            mine = [slot for slot in doc.slots if slot.target == key]
            if not mine:
                continue
            alone = {slot.target for slot in doc.slots} == {key}  # the whole document is this line's
            item = self.document_items.get(doc.document_id) or {}
            if not alone:
                from backend.app.services import document_record as rec

                item = {k: v for k, v in item.items() if k not in (*_READ_OFF_RECORDS, rec.KEY)}
            documents.append([doc.document_id, doc.canonical_type_id, evidence_cache.digest(item)])
            if alone:
                values.append([doc.document_id, "decided", self.value_stamps.get(doc.document_id)])
            for slot in mine:
                for index in slot.records:
                    record, facility = doc.records[index], doc.facility_ids[index]
                    values.append([doc.document_id, record.record_index, _values(record)])
                    documents.append([doc.document_id, record.record_index, facility])
                    if facility:
                        facility_ids.add(facility)
        run = [line for line in self.run or [] if line.get("key") == key]
        facility_ids |= {str(line["facility_id"]) for line in run if line.get("facility_id")}
        method = self.methods.get(key)
        out = {
            "values": evidence_cache.digest([_sorted(values), self.untied_values]),
            "documents": evidence_cache.digest([_sorted(documents), self.untied_documents]),
            "lines": evidence_cache.digest([self.line_decisions.get(key, []), self.everyones_decisions, method]),
            "methodology": self.methodology,
            "settings": evidence_cache.digest([self.settings_for(key, facility_ids), self.period]),
            "rules": self.rules,
        }
        if self.run is not None:
            out["working"] = evidence_cache.digest(_sorted([_stable(_working(line)) for line in run]))
            out["factors"] = evidence_cache.digest(_sorted([_stable(_factors(line)) for line in run]))
            stationary = any(line.get("counts_toward") == "stationary" for line in run)  # no other panel has one
            out["company"] = evidence_cache.digest(_stable(_company(self.company, key) if stationary else []))
        return out

    def settings_for(self, key: str, facility_ids: set[str]) -> list[Any]:
        from backend.app.services import calculation_lines as cl

        own = [line for line in self.settings.get("evidenceLines") or []
               if isinstance(line, Mapping) and str(line.get("key")) == key]
        facility_ids = facility_ids | {str(line.get("facilityId")) for line in own if line.get("facilityId")}
        facilities = [f for f in self.settings.get("facilities") or [] if isinstance(f, dict)
                      and {cl.facility_anchor_id(f), cl.planned_facility_anchor(f)} & facility_ids]
        recalculation = self.settings.get("recalculation")
        recalculation = recalculation if isinstance(recalculation, Mapping) else {}
        by_line = [(recalculation.get(name) or {}).get(key) for name in _BY_LINE]
        everyones = {k: v for k, v in self.settings.items() if k not in _OF_A_LINE}
        rest = {k: v for k, v in recalculation.items() if k not in _BY_LINE}
        everyones.pop("recalculation", None)
        if rest:  # an empty one says the same as none
            everyones["recalculation"] = rest
        return [everyones, own, _sorted(facilities), by_line]


async def read(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, *,
               run: Mapping[str, Any] | None, methods: Mapping[str, Any], settings: Mapping[str, Any],
               rules: str) -> LineInputs:
    """Everything ``LineInputs.of`` needs. ``run``: the recalculation (None where it failed); ``methods``: the
    company's methods by line key; ``settings``: the settings that count for a sign-off."""

    from backend.app.api import company_column, evidence_tree  # lazy: the api package imports services
    from backend.app.services import ef_source
    from backend.app.services.company_column import values as company_values

    service = evidence_tree._service()
    stamp = await service.cache_stamp(db, dict(engagement), fresh=True)
    loaded, _ = await evidence_tree.loaded_for(db, dict(engagement), user, service, stamp)
    params = {"eid": engagement["id"]}
    out = LineInputs()
    out.settings, out.rules, out.methods = dict(settings), rules, dict(methods)
    out.period = [str(engagement.get("reporting_period_start")), str(engagement.get("reporting_period_end"))]
    out.documents = loaded.docs
    out.run = None if run is None else list(run.get("calculation_lines") or [])
    out.company = await company_column.current_states(db, dict(engagement))

    scope_sources = tuple(f"{prefix}:" for prefix in ef_source.ROW_PREFIX.values())
    rows = (await db.execute(_METHODOLOGY, {**params, "meta": META_KEY})).all()
    # a scope's factor source shows in the working of the lines it applies to
    out.methodology = evidence_cache.digest([[r.item_key, r.digest] for r in rows
                                             if not r.item_key.startswith(scope_sources)])
    for row in (await db.execute(_LINE_DECISIONS, params)).all():
        if row.line_key is None or row.line_key == company_values.ENGAGEMENT_KEY:
            out.everyones_decisions.append(row.item_key)
        else:
            out.line_decisions.setdefault(row.line_key, []).append(row.item_key)

    # a document no line can be found for: one the tree does not know. One it knows and files on no line feeds none,
    # except the company workbook, which is compared through each line's company column.
    known = {doc.document_id for doc in (*loaded.docs, *loaded.aside)}
    out.document_items = {r.item_key: r.payload for r in (await db.execute(_DOCUMENT_ITEMS, params)).all()}
    out.untied_documents = [[k, evidence_cache.digest(v)] for k, v in out.document_items.items() if k not in known]
    out.value_stamps = {r.document_id: r.stamp for r in (await db.execute(_VALUE_DECISIONS, {"eid": str(engagement["id"])})).all()}
    out.untied_values = [[k, v] for k, v in out.value_stamps.items() if k not in known]
    return out
