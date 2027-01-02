"""BE-3: reviewer sign-off on a page, a verification block or a calculation line (migration 0033), and on a
calculation line's supporting documents (``evidence_line``, PRO-77; migration 0063). That is its own target: the
Accept on the calculation panel signs ``calc_line``, and that must not read as the evidence having been reviewed.

A ``summary_document`` (PRO-62; migration 0064) is one document of "Summary documents and workbook", by document id.
Its two roles: ``preparer`` is its Accept (the preparer checked the document), ``reviewer`` the sign-off, allowed only
while the Accept holds. It accepts no value, decides nothing and is in no total. An Accept holds while the document
reads the same as when it was accepted; a sign-off also goes stale when that Accept is undone or given again. Both are
kept by document id: they survive moves between folders, a move out of the block and back, and a withdraw and restore.
A replacement is another document and starts with neither.

Add-only: signing and cancelling each INSERT an event into ``engagement_signoffs``. Anyone with write access may
sign (no role is assigned; the same person may be preparer and reviewer). Several reviewers may sign one target
(PRO-79): each person once, each cancelling only their own, each signature stale or not on its own basis; the
state's ``signatures`` lists those standing, in signing order, and its other fields are the latest of them
(``standing``). Nothing is locked or versioned: the workpaper carries the standing sign-offs.

Stale: a sign-off is ``stale`` when anything it depends on changed after it was signed. It is never removed.
At sign time the service stores a ``basis``: a fingerprint per part (see ``_BASIS`` and ``compute_basis``), read
under the engagement lock in the same transaction. ``stale`` is "a part the target depends on differs now"; the
reason names the parts. The methodology page depends on the methodology decisions only; the verification page
and its blocks depend on the value review decisions, calc-line decisions, methodology decisions (the GWP choice lives
there), ``settings.recalculation`` and the document items (placements, set-aside).
A calculation line depends on what that line uses, and on whatever cannot be tied to particular lines
(``line_signoff_basis``; its basis says ``"scope": "line"``). A line signed before that has no such basis and is read
as the blocks are.
A calculation line also keeps the total it was signed on (open flag 356): a deploy can move a figure with no input
changing, and the signature then reads changed as well. One signed before totals were kept is read by its parts only.
Where that total cannot be checked now (the recalculation fails, or shows no figures at all) the signature reads
changed: it is never called current unchecked. A line cannot be signed while the recalculation fails or shows no
figures; cancelling does not run it.
An ``evidence_line`` depends on its own line's values only (which values its documents give it, and what was decided
on each), and is signed only once the line has values and none are left to review.
Comments and request items do not count. Blocks are engagement-wide: which inputs feed one block is not cheap to
resolve.

Every refusal is a ``SignoffError`` with the HTTP status and a ``detail`` code. Audit events carry the target and
role, never the note.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser
from backend.app.services import engagement_service, evidence_cache, findings_page, line_signoff_basis
from backend.app.services.audit_log import write_audit_event
from backend.app.services.engagement_setup import materiality_pct, team_initials_for
from backend.app.services.methodology_review import META_KEY
from backend.app.services.request_service import actor_of

logger = logging.getLogger(__name__)

# a signed calculation line's total, kept in its basis (open flag 356)
FIGURE = "figure"
# a signed figure has moved when the screen shows another one (``_as_shown``) or it moved by this many tonnes
FIGURE_STEP_T = 0.01
# a calculation line's own basis (``line_signoff_basis``): how its stored basis is marked, and where it sits in what
# a line's signature is compared with
LINE_SCOPE = "line"

EVIDENCE_LINE = "evidence_line"
SUMMARY_DOCUMENT = "summary_document"
TARGET_TYPES = ("page", "verification_block", "calc_line", EVIDENCE_LINE, SUMMARY_DOCUMENT)
ACCEPT_ROLE = "preparer"
FINDINGS_PAGE = "findings_and_conclusions"  # PRO-198: it has an Accept (role ``preparer``) and a Review
PAGE_KEYS = ("methodology_review", "verification", FINDINGS_PAGE)
DEFAULT_ROLE = "reviewer"
ACTIONS = ("sign", "cancel")
MAX_NOTE = 500
MAX_RAW_NOTE = 8 * 1024
TARGET_KEY = re.compile(r"[A-Za-z0-9_:.\-]{1,200}")
MAX_HISTORY = 5000
_COLUMNS = "id, target_type, target_key, action, role, seq_no, user_id, name, initials, note, at"


class SignoffError(Exception):
    def __init__(self, status: int, code: str, extra: Mapping[str, Any] | None = None) -> None:
        super().__init__(code)
        self.status, self.code, self.extra = status, code, dict(extra or {})


def _encodable(value: str) -> bool:
    """False for text with a lone surrogate: it passes the JSON parser but cannot be stored."""

    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def check_target_type(value: Any) -> str:
    if not isinstance(value, str) or value not in TARGET_TYPES:
        raise SignoffError(422, "invalid_target_type")
    return value


def check_key_shape(value: Any) -> str:
    if not isinstance(value, str) or not TARGET_KEY.fullmatch(value) or not _encodable(value):
        raise SignoffError(422, "invalid_target_key")
    return value


def check_target(target_type: Any, target_key: Any) -> tuple[str, str]:
    kind = check_target_type(target_type)
    key = check_key_shape(target_key)
    if kind == "page" and key not in PAGE_KEYS:
        raise SignoffError(422, "invalid_target_key")
    return kind, key


def clean_note(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or "\x00" in value or len(value) > MAX_RAW_NOTE or not _encodable(value):
        raise SignoffError(422, "invalid_note")
    note = value.strip()
    if len(note) > MAX_NOTE:
        raise SignoffError(422, "invalid_note")
    return note or None


def check_action(value: Any) -> str:
    if not isinstance(value, str) or value not in ACTIONS:
        raise SignoffError(422, "invalid_action")
    return value


def signer_of(engagement: Mapping[str, Any], user: CurrentUser) -> tuple[str, str]:
    """(name, initials) of the signer: the team entry by email, else by name, else derived. Initials can be ""
    (a name with no letter): the row keeps "" and the UI shows the name."""

    name = actor_of(user).name
    settings = engagement.get("settings")
    initials = team_initials_for(settings if isinstance(settings, dict) else None, email=user.email,
                                 name=(user.full_name or "").strip() or name)
    return name, initials


# --- the basis (what a sign-off depends on) ---------------------------------------------

# part -> what changed, as the UI names it
PART_NAMES = {
    "methodology": "methodology",
    "values": "values",
    "lines": "calculation lines",
    "settings": "engagement settings",
    "documents": "documents",
    "rules": "calculation rules",
    "reading": "the document",
    "accept": "its Accept",
    "findings": "findings",
    "conclusions": "findings and conclusions",
}

# The version of the rules the numbers are worked by. Bump it in any change that moves a total without moving an
# input (a methodology decision), so sign-offs made under the old rules read "changed since signing". A sign-off
# stored before this part existed has no "rules" and counts as the first version ("").
# "heat-content-after-sf6": PRO-132, a heat content (HHV) entered on a line counts for the fuel it was entered for only, and
# a change saved for one part of a line no longer counts for another that comes later. Values saved before keep their
# figures. It comes after "sf6-after-carried-share".
# "sf6-after-carried-share": PRO-133, "Sulfur hexafluoride" and "SF₆" count under every GWP set, "Nitrous oxide" under
# AR4 and AR6, and methane named as a refrigerant counts. It comes after "carried-share".
# "carried-share": PRO-4, two facilities of one name no longer take a carried share by name, and one with another bracket
# in its name keeps it. It comes after "facility-list-after-blends", which may be deployed before it.
# "facility-list-after-blends": PRO-121, a facility's own grid region wins over an older choice, two facilities with one
# name are worked apart, and what was entered for a facility stays with it. It comes after "blends-after-pro-112":
# PRO-117, a missing factor leaves the figure and its totals empty; PRO-112, a stationary line whose accepted records net
# to 0 or less counts in no total, and a line takes its own GWP, share and conversion; PRO-126, PRO-127, blends count in
# the accepted GWP set and Scope 1 has one total; and PRO-124, a document's figures count as one total. No side's own
# version, so sign-offs made between them read as changed as well. Before all of these, 2026-12-24-full-quantity: every
# record counts in full, whatever the reporting period.
# "lines-company-wide": PRO-97, a company-wide vehicle line takes CH4 and N2O from each record's own data. It comes
# after "heat-content-after-sf6".
# "egrid-and-green-e": PRO-151, PRO-154, eGRID2023 and the 2025 Green-e residual mix have factors, so electricity on
# either is worked where it was empty before. It comes after "lines-company-wide".
# "several-sources": one accepted row naming several sources accepts each of them, so figures can move. It comes after
# "egrid-and-green-e".
# "plain-residual-mix": Green-e is read only from the residual mix's own name. It comes after "egrid-and-green-e".
# "zero-site": a site or fuel that nets to exactly 0 counts 0 and no longer takes the figure from the rest of its line.
# "several-sources-and-zero-site" (29 Dec): the two together, on top of "plain-residual-mix", so later than all of them.
# "taken-out-places": PRO-157, a facility, address, account or meter line the reviewer deleted from an accepted record
# places it no longer, and disagreeing typed facility lines place it nowhere. It comes after
# "several-sources-and-zero-site".
# "line-source-gwp-and-printed": PRO-162, a stationary line moved earlier to a source Methodology no longer accepts was
# empty and is worked on it again when it is one of the panel's three; with PRO-161, the values as printed. It comes
# after "several-sources-and-zero-site".
# "decided-figures" (30 Dec): an accepted summary-document figure wins over a value or unit saved in the removed
# "Recalculation inputs" box, and no GWP horizon is assumed, so a set accepted without one calculates nothing. It comes
# after "line-source-gwp-and-printed".
# "older-accepts" (1 Jan): an older accept counts under the facility or address the reviewer typed, a save no longer drops
# a fuel that joined the line, an edit leaves no old figure counting, and an edited bill of a 0 kWh site asks for its
# region, so figures can move with no new save. It comes after "decided-figures".
CALCULATION_RULES_VERSION = "2027-01-01-older-accepts"
# the parts each target depends on. The verification page and its blocks are engagement-wide: which values and
# documents feed one block is not cheap to resolve, so any of them makes all of them stale. A calculation line has the
# same part names, each taken of that line alone (``line_signoff_basis``).
METHODOLOGY_PARTS = ("methodology",)
VERIFICATION_PARTS = ("values", "lines", "methodology", "settings", "documents", "rules")
# Findings and conclusions (PRO-198) draws on all of that, and on the findings and typed fields it shows.
FINDINGS_PARTS = (*VERIFICATION_PARTS, "findings", "conclusions")

# Fail safe: the WHOLE settings object counts (the recalculation reads facilities, materialityThreshold,
# outOfScopeDataPoints, recalculation, evidenceLines, evidenceLevel2Names and may read more tomorrow), except
# these keys, which cannot change any number: contacts, team, request categories, the Block 1 reference folders
# (evidenceFolders only places summary documents) and the Setup text that only the workpaper export prints.
SETTINGS_NOT_COUNTED = frozenset({
    "clientContacts", "clientContact", "engagementTeam", "requestCategories", "evidenceFolders",
    "materialityThresholdPct",  # derived echo of materialityThreshold
    "regulation", "regulationJurisdiction", "conclusionType", "assuranceLevel", "assuranceStandard",
    "boundaryApproach", "scopeBoundaryStatement", "methodology", "verifierEmail", "dataScope",
    "calculationLines",  # only its levels count (``compute_basis``): what was read or dismissed moves no number
    "retiredLineKeys",
    "linesBefore0062",  # which lines an engagement already had: the migration that writes it moves no figure
})

# One query. Comments and request items are NOT part of it. A methodology row counts only once a reviewer
# touched it (a decision, an action history, added or removed): a read writing a suggestion does not move it.
_BASIS = text(
    """
    SELECT
      (SELECT count(*) || ':' || md5(coalesce(string_agg(
                item_key || ':' || md5(jsonb_build_object('d', payload->'decision', 'v', payload->'value_history',
                       'h', payload->'history', 'u', payload->'user_added', 'r', payload->'removed')::text),
                '|' ORDER BY item_key), ''))
         FROM workpaper_items
        WHERE engagement_id = :eid AND kind = 'methodology' AND item_key <> :meta
          AND (jsonb_typeof(payload->'decision') = 'object'
               OR jsonb_array_length(CASE WHEN jsonb_typeof(payload->'history') = 'array'
                                          THEN payload->'history' ELSE '[]'::jsonb END) > 0
               OR jsonb_array_length(CASE WHEN jsonb_typeof(payload->'value_history') = 'array'
                                          THEN payload->'value_history' ELSE '[]'::jsonb END) > 0
               OR payload->>'user_added' = 'true' OR payload->>'removed' = 'true')) AS methodology,
      (SELECT count(*) || ':' || coalesce(max(seq), 0) FROM s1_review_decisions
        WHERE document_id IN (SELECT document_id FROM s1_documents WHERE engagement_id = CAST(:eid AS text))
      ) AS "values",
      (SELECT count(*) || ':' || md5(coalesce(string_agg(item_key, '|' ORDER BY item_key), ''))
         FROM workpaper_items WHERE engagement_id = :eid AND kind = 'calc_line'
          -- BE-11c: a locate run's suggestions are not a decision; a company value decided still counts
          AND NOT (coalesce(payload ->> 'target', '') = 'company' AND coalesce(payload ->> 'target_id', '') = 'located')) AS lines,
      (SELECT count(*) || ':' || md5(coalesce(string_agg(
                item_key || ':' || md5((payload - 'claim')::text), '|' ORDER BY item_key), ''))
         FROM workpaper_items WHERE engagement_id = :eid AND kind = 'document') AS documents
    """
)


def _counted_settings(engagement: Mapping[str, Any]) -> dict[str, Any]:
    settings = engagement.get("settings")
    return {k: v for k, v in settings.items() if k not in SETTINGS_NOT_COUNTED} if isinstance(settings, dict) else {}


async def compute_basis(db: AsyncSession, engagement: Mapping[str, Any]) -> dict[str, str]:
    """The fingerprint of everything a verification sign-off depends on, per part. Call it on the engagement row
    read under the lock (its settings) in the same transaction as the sign-off write."""

    row = (await db.execute(_BASIS, {"eid": engagement["id"], "meta": META_KEY})).mappings().one()
    settings = engagement.get("settings")
    counted = _counted_settings(engagement)
    plan = settings.get("calculationLines") if isinstance(settings, dict) else None
    if isinstance(plan, dict) and plan.get("levels"):
        counted["calculationLines"] = {"levels": plan["levels"]}
    lines = row["lines"]
    methods = await _moving_methods(db, engagement)
    if methods:  # the workbook has a line on another equation than Eq. 1: a figure rests on it, so a sign-off does too
        lines = f"{lines}:{evidence_cache.digest(methods)}"
    return {"methodology": row["methodology"], "values": row["values"], "lines": lines,
            "documents": row["documents"], "settings": evidence_cache.digest(counted),
            "rules": CALCULATION_RULES_VERSION}


async def _moving_methods(db: AsyncSession, engagement: Mapping[str, Any]) -> dict[str, Any]:
    """The company's methods that move a line's default (``company_column.method``), as the recalculation has them."""

    from backend.app.api.company_column import set_aside  # lazy: the api package imports services
    from backend.app.services import calc_line_review  # lazy: it reads the same table
    from backend.app.services.company_column import method

    stored = await calc_line_review.current(db, engagement["id"], company=True)
    if not stored:
        return {}
    found = method.moving(await method.methods_of(
        db, engagement["id"], stored, None, await set_aside(db, dict(engagement))))
    return {key: [dict(m.equations), m.heat.value if m.heat else None, m.heat.unit if m.heat else None]
            for key, m in sorted(found.items())}


async def _line_run(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser) -> dict[str, Any]:
    from backend.app.api import recalculation  # lazy: the api package imports services

    return await recalculation.run_recalculation(db, dict(engagement), user)


def line_figures(run: Mapping[str, Any]) -> dict[str, str] | None:
    """Every calculation line's total as Results answers it, by line key ("" where it shows none). None where the run
    as a whole shows no figures (no reporting period, no GWP set)."""

    if run.get("period_blocked") or run.get("gwp_blocked"):
        return None
    out: dict[str, str] = {}
    for line in run.get("calculation_lines") or []:
        total = (line.get("results") or {}).get("total_co2e_t")
        out[str(line["key"])] = "" if total is None else repr(float(total))
    return out


async def _line_inputs(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser,
                       run: Mapping[str, Any] | None) -> line_signoff_basis.LineInputs:
    return await line_signoff_basis.read(
        db, engagement, user, run=run, methods=await _moving_methods(db, engagement),
        settings=_counted_settings(engagement), rules=CALCULATION_RULES_VERSION)


def _for_line(basis: Mapping[str, Any], inputs: line_signoff_basis.LineInputs | None,
              figures: Mapping[str, str] | None, key: str) -> dict[str, Any]:
    """What one line's signature is compared with: the engagement's basis (a signature from before lines had their
    own), the line's own under ``LINE_SCOPE``, and the line's total (a line no longer in the run has none)."""

    out: dict[str, Any] = dict(basis)
    if inputs is not None:
        try:
            out[LINE_SCOPE] = inputs.of(key)
        except Exception:  # this line only: without its inputs it reads changed, and it alone cannot be signed
            logger.exception("signed line not compared with its inputs (line %s)", key)
    if figures is not None:
        out[FIGURE] = figures.get(key, "")
    return out


def _stored_form(now: Mapping[str, Any]) -> dict[str, Any]:
    """The basis a line's signature keeps."""

    return {"scope": LINE_SCOPE, **now[LINE_SCOPE], **({FIGURE: now[FIGURE]} if FIGURE in now else {})}


def _as_shown(total: float) -> str:
    """The total as the screens write it, each with its own rounding of a half. Below 1 t: four significant digits, as
    the browser's number format has it (the shortest decimal that reads back, a half going up). Else a line's panel,
    two decimals by ``toFixed`` (the binary value itself, a half going up), and the list of lines, one decimal by the
    browser's number format."""

    shortest = Decimal(repr(total))
    if abs(total) < 1:
        return str(shortest.quantize(Decimal(1).scaleb(shortest.adjusted() - 3), ROUND_HALF_UP))
    return (f"{Decimal(total).quantize(Decimal('0.01'), ROUND_HALF_UP)} "
            f"{shortest.quantize(Decimal('0.1'), ROUND_HALF_UP)}")


def _figure_moved(signed: str, now: str) -> bool:
    """The line no longer shows the total it was signed on: the screen shows another figure, or it moved by 0.01 t or
    more. Never by float noise alone: two totals a float's error apart are one, on whichever side of a rounding step
    they fall. That error grows with the total, but stays far below 0.01 t."""

    if not signed or not now:
        return signed != now
    then, today = float(signed), float(now)
    noise = max(1e-9, 1e-12 * max(abs(then), abs(today)))
    moved = abs(today - then)
    return moved > noise and (moved >= FIGURE_STEP_T - noise or _as_shown(then) != _as_shown(today))


async def evidence_lines(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser) -> dict[str, dict[str, Any]]:
    """Every calculation line's supporting documents as the Evidence tree files them, by line key: how many values
    they give the line, how many are left to review, and a fingerprint of those values and the decisions on them."""

    from backend.app.api import evidence_tree  # lazy: the api package imports services
    from backend.app.services import calculation_lines as cl

    service = evidence_tree._service()
    stamp = await service.cache_stamp(db, dict(engagement), fresh=True)
    loaded, _ = await evidence_tree.loaded_for(db, dict(engagement), user, service, stamp)
    records: dict[str, list[tuple[str, Any]]] = {line.key: [] for line in loaded.lines}
    for doc in loaded.docs:
        for slot in doc.slots:
            if slot.target in records:
                records[slot.target] += [(doc.document_id, doc.records[i]) for i in slot.records]
    out: dict[str, dict[str, Any]] = {}
    for key, found in records.items():
        tally = cl.tally([record for _, record in found])
        values = sorted(
            json.dumps([document_id, name, v.status, v.value if v.status != "unreviewed" else v.extracted, v.unit],
                       default=str)
            for document_id, record in found
            for name, item in record.fields.items()
            for v in item.each()
            if v.counts_as_value)
        waiting = tally["to_review"] + cl.needs_evidence(record for _, record in found)
        out[key] = {"values": tally["values"], "to_review": waiting,
                    "basis": {"values": evidence_cache.digest(values)}}
    return out


async def summary_documents(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser) -> dict[str, dict[str, Any]]:
    """The documents of "Summary documents and workbook" this user sees, by id: the file name, a fingerprint of what
    the document's own reading gave (its type and the values as read, whatever was decided on them since), and one of
    what a reviewer has since changed (``edits``, PRO-163)."""

    from backend.app.api import evidence_tree  # lazy: the api package imports services
    from backend.app.services import calculation_lines as cl

    service = evidence_tree._service()
    stamp = await service.cache_stamp(db, dict(engagement), fresh=True)
    loaded, _ = await evidence_tree.loaded_for(db, dict(engagement), user, service, stamp)
    facts, facts_as_read = await _edited_facts(db, engagement["id"])
    out: dict[str, dict[str, Any]] = {}
    for doc in loaded.docs:
        if any(slot.target == cl.BLOCK_SUMMARY for slot in doc.slots):
            read = sorted(json.dumps([record.record_index, name, v.extracted], default=str)
                          for record in doc.records for name, item in record.fields.items() for v in item.each())
            values, values_as_read = _edited_values(doc)
            cited = facts.get(doc.document_id, [])
            out[doc.document_id] = {"file_name": doc.document.get("file_name"),
                                    "reading": evidence_cache.digest([doc.canonical_type_id, read]),
                                    "edits": evidence_cache.digest([e for e, _ in values + cited]),
                                    # when the latest of those standing edits was made
                                    "edited_at": max((at for _, at in values + cited if at), default=None),
                                    "as_read": values_as_read + facts_as_read.get(doc.document_id, [])}
    return out


def _when(at: Any) -> datetime | None:
    if isinstance(at, str):
        try:
            at = datetime.fromisoformat(at.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(at, datetime):
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


Events = list[tuple[datetime, bool]]  # one value's or fact's decisions: when, and whether it left it changed


def _edited_values(doc: Any) -> tuple[list[tuple[str, datetime | None]], list[Events]]:
    """The document's values a reviewer rejected or changed (the number or its unit), each with when it was edited or
    rejected if that is the decision standing; and, for the values that stand as read, what was decided on them.
    Accepting a value as read is no edit."""

    def plain(value: Any) -> str:
        try:
            return str(float(str(value).replace(",", "")))
        except ValueError:
            return str(value)

    def unit(value: Any) -> str:
        return str(value or "").strip().casefold()

    def differs(value: Any, its_unit: Any, v: Any) -> bool:
        return ((value is not None and plain(value) != plain(v.extracted))
                or (bool(its_unit) and unit(its_unit) != unit(v.read_unit)))

    standing: list[tuple[str, datetime | None]] = []
    as_read: list[Events] = []
    for record in doc.records:
        for name, item in record.fields.items():
            for v in item.each():
                if v.status in ("edited", "rejected") or (v.status == "accepted"
                                                          and differs(v.value, v.unit, v)):
                    standing.append((json.dumps([record.record_index, name, v.status == "rejected",
                                                 None if v.value is None else plain(v.value), unit(v.unit)]),
                                     _when(v.reviewed_at) if v.status in ("edited", "rejected") else None))
                    continue
                as_read.append([
                    (at, d["decision"] != "accepted" or differs(d.get("reviewed_value"), d.get("reviewed_unit"), v))
                    for d in v.history or []
                    if d.get("decision") in ("accepted", "edited", "rejected") and not d.get("superseded_by_reread")
                    and (at := _when(d.get("reviewed_at")))])
    return sorted(standing, key=lambda found: found[0]), as_read


def _cited(found: Any) -> set[str]:
    """Every document a suggestion quotes."""

    if isinstance(found, Mapping):
        own = {found["document_id"]} if isinstance(found.get("document_id"), str) else set()
        return own.union(*(_cited(v) for v in found.values()))
    return set().union(*(_cited(v) for v in found)) if isinstance(found, list) else set()


async def _edited_facts(db: AsyncSession, engagement_id: uuid.UUID,
                        ) -> tuple[dict[str, list[tuple[str, datetime | None]]], dict[str, list[Events]]]:
    """The Methodology facts a reviewer rejected or changed, under each document they were read from; and, for those
    that stand as read, their edits, rejections and reverts. Accepting an edited value again leaves the entry as it
    was."""

    rows = (await db.execute(
        text("SELECT item_key, payload FROM workpaper_items WHERE engagement_id = :eid AND kind = 'methodology' "
             "ORDER BY item_key"), {"eid": engagement_id})).mappings().all()
    out: dict[str, list[tuple[str, datetime | None]]] = {}
    as_read: dict[str, list[Events]] = {}
    for row in rows:
        payload = row["payload"] if isinstance(row["payload"], Mapping) else json.loads(row["payload"] or "{}")
        decision = payload.get("decision") or {}
        rejected = decision.get("status") == "rejected"
        history = payload.get("history")
        events: Events = [(at, event.get("action") != "revert") for event in history if isinstance(event, Mapping)
                          and event.get("action") in ("edit", "reject", "revert") and (at := _when(event.get("at")))
                          ] if isinstance(history, list) else []
        if not (rejected or decision.get("status") == "edited" or decision.get("edited")):
            for document_id in _cited(payload.get("suggestion")):
                as_read.setdefault(document_id, []).append(events)
            continue
        entry = json.dumps([row["item_key"], rejected, decision.get("value")], sort_keys=True, default=str)
        # The edit or reject itself: ``decision.at`` is stamped again by a later Accept or revert.
        at = max((when for when, changed in events if changed), default=None)
        for document_id in _cited(payload.get("suggestion")):
            out.setdefault(document_id, []).append((entry, at))
    return out, as_read


def _holding(accept: Mapping[str, Any] | None, document: Mapping[str, Any] | None) -> bool:
    """An Accept that stands: not undone, the document reads as it did then, and nothing of it was edited since. For an
    Accept given before edits were recorded with it, that is: no edit still standing was made after it, and nothing
    that stood edited or rejected when it was given has been taken back since."""

    if not (accept and accept["action"] == "signed" and document):
        return False
    basis = accept.get("basis") or {}
    if basis.get("reading") != document["reading"]:
        return False
    if "edits" in basis:
        return bool(basis["edits"] == document["edits"])
    accepted_at, edited_at = _when(accept.get("at")), document.get("edited_at")
    if not accepted_at:
        return True
    if edited_at and edited_at > accepted_at:
        return False
    for events in document["as_read"]:
        then = sorted((event for event in events if event[0] <= accepted_at), key=lambda event: event[0])
        if then and then[-1][1]:
            return False
    return True


def _document_basis(document: Mapping[str, Any] | None, accept: Mapping[str, Any] | None) -> dict[str, str]:
    """What a summary document's sign-off depends on now."""

    return {"reading": document["reading"] if document else "",
            "accept": str(accept["id"]) if accept is not None and _holding(accept, document) else ""}


async def document_accepts(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser) -> dict[str, dict[str, Any]]:
    """The Accepts that stand, by document id: who, and when."""

    events = [e for e in await _latest_events(db, engagement["id"])
              if e["target_type"] == SUMMARY_DOCUMENT and e["role"] == ACCEPT_ROLE and e["action"] == "signed"]
    if not events:
        return {}
    documents = await summary_documents(db, engagement, user)
    return {e["target_key"]: {"by": e["name"], "initials": e["initials"], "at": e["at"]}
            for e in events if _holding(e, documents.get(e["target_key"]))}


def parts_of(target_type: str, target_key: str) -> tuple[str, ...]:
    if target_type == EVIDENCE_LINE:
        return ("values",)
    if target_type == SUMMARY_DOCUMENT:
        return ("reading", "accept")
    if (target_type, target_key) == ("page", FINDINGS_PAGE):
        return FINDINGS_PARTS
    return METHODOLOGY_PARTS if (target_type, target_key) == ("page", "methodology_review") else VERIFICATION_PARTS


# What Engagement setup's settings show on Findings and conclusions when nothing is stored.
SHOWN_DEFAULTS = {"methodology": "GHG Protocol Corporate Standard", "assuranceStandard": "ISO 14064-3",
                  "dataScope": "Scope 1 & 2"}
DEFAULT_MATERIALITY_PCT = 5.0
# What the page draws its figures from in the recalculation's answer.
SHOWN_FIGURES = ("comparisons", "calculation_lines", "calculation_unplaced", "gwp_blocked", "period_blocked",
                 "tolerance_pct")
# The documents as this page shows them: a note is on no figure, and a document saved only to hold one is not a change.
_SHOWN_DOCUMENTS = text(
    """
    SELECT count(*) || ':' || md5(coalesce(string_agg(item_key || ':' || md5(kept::text), '|' ORDER BY item_key), ''))
      FROM (SELECT item_key, payload - 'claim' - 'note' - 'notes' - 'documentId' AS kept
              FROM workpaper_items WHERE engagement_id = :eid AND kind = 'document') AS d
     WHERE kept <> '{}'::jsonb
    """
)


def _words(value: Any) -> str:
    """Text as the page draws it: a run of white space is one."""

    return " ".join(value.split()) if isinstance(value, str) else ""


def shown_overview(engagement: Mapping[str, Any]) -> dict[str, str]:
    """The Engagement overview as Findings and conclusions shows it ("" where it shows a dash)."""

    settings = engagement.get("settings")
    stored = settings if isinstance(settings, dict) else {}

    def setting(key: str) -> str:
        value = stored.get(key)
        return _words(SHOWN_DEFAULTS.get(key, "") if value is None else value)

    return {"company_name": _words(engagement.get("client_name")),
            "engagement_name": _words(engagement.get("name")),
            "period_start": str(engagement.get("reporting_period_start") or "")[:10],
            "period_end": str(engagement.get("reporting_period_end") or "")[:10],
            "regulation": setting("regulation"), "methodology": setting("methodology"),
            "assurance_standard": setting("assuranceStandard"), "data_scope": setting("dataScope"),
            "assurance_level": setting("assuranceLevel")}


def _same_materiality(shown: str, engagement: Mapping[str, Any]) -> bool:
    settings = engagement.get("settings")
    stored = settings if isinstance(settings, dict) else {}
    try:
        seen = float(shown)
    except ValueError:
        return shown == str(stored.get("materialityThreshold", "")).replace("%", "", 1)
    pct = materiality_pct(stored)
    return seen == (DEFAULT_MATERIALITY_PCT if pct is None else pct)


def _shown_finding(data_point: Any, label: Any, sentence: Any, status: Any) -> list[str]:
    """What the page shows of one finding, and the row it puts it on."""

    return [str(data_point or ""), _words(label), _words(sentence), str(status or "")]


async def _stored_findings(db: AsyncSession, engagement_id: uuid.UUID) -> list[list[str]]:
    rows = (await db.execute(
        text("SELECT payload FROM workpaper_items WHERE engagement_id = :eid AND kind = 'finding'"),
        {"eid": engagement_id})).scalars().all()
    payloads = [r if isinstance(r, Mapping) else json.loads(r) for r in rows]
    return sorted(_shown_finding(p.get("dataPointId"), p.get("dataPointLabel"), p.get("sentence"), p.get("status"))
                  for p in payloads)


async def _accepted_lines(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser,
                          the_run: _Run) -> list[str]:
    """The calculation lines whose recalculated figure the page shows: those of the run with an Accept that holds."""

    streams = await _events(db, engagement["id"])
    held = {key: signed[-1] for (kind, key, role), events in streams.items()
            if kind == "calc_line" and role == DEFAULT_ROLE and (signed := standing(events))}
    if not held:
        return []
    now = await compute_basis(db, engagement)
    run, figures, inputs = await _lines_now(db, engagement, user, list(held.values()), the_run, always=True)
    in_run = None if run is None else {str(line["key"]) for line in run.get("calculation_lines") or []}
    return sorted(key for key, event in held.items()
                  if (in_run is None or key in in_run)
                  and not _stale(event, _for_line(now, inputs, figures, key))["stale"])


async def _shown_documents(db: AsyncSession, engagement_id: uuid.UUID) -> str:
    return str((await db.execute(_SHOWN_DOCUMENTS, {"eid": engagement_id})).scalar_one())


async def target_basis(db: AsyncSession, engagement: Mapping[str, Any], target_type: str, target_key: str,
                       user: CurrentUser, the_run: _Run, basis: Mapping[str, str] | None = None) -> dict[str, str]:
    """``compute_basis``, and for Findings and conclusions what that page shows: its setup overview, accepted lines,
    findings and typed fields, and its documents without their notes."""

    found = dict(basis if basis is not None else await compute_basis(db, engagement))
    if (target_type, target_key) != ("page", FINDINGS_PAGE):
        return found
    fields = await findings_page.list_fields(db, engagement["id"])
    found["documents"] = await _shown_documents(db, engagement["id"])
    found["settings"] = evidence_cache.digest([found["settings"], shown_overview(engagement)])
    found["lines"] = f"{found['lines']}:{evidence_cache.digest(await _accepted_lines(db, engagement, user, the_run))}"
    found["findings"] = evidence_cache.digest(await _stored_findings(db, engagement["id"]))
    found["conclusions"] = evidence_cache.digest([[f["field"], f["value"]] for f in fields if f["value"]])
    return found


async def page_token(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser,
                     the_run: _Run | None = None) -> str:
    """One fingerprint of what Findings and conclusions works its figures from, and of the figures themselves. The
    page reads it before its figures and sends it back with Accept and Review."""

    run = await (the_run or _Run(db, engagement, user)).get()
    if run is None:  # nothing is signed on a figure that cannot be checked
        raise SignoffError(503, "figure_unavailable")
    basis = await compute_basis(db, engagement)
    basis["documents"] = await _shown_documents(db, engagement["id"])
    return evidence_cache.digest([basis, {key: run.get(key) for key in SHOWN_FIGURES}])


async def _check_shown(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser,
                       shown: Mapping[str, Any], the_run: _Run) -> None:
    """409 ``page_changed`` when what the signer's page showed is not what would be signed. ``fields`` names the typed
    fields whose version differs."""

    versions = {f["field"]: f["version"] for f in await findings_page.list_fields(db, engagement["id"])}
    changed = [f for f in findings_page.FIELDS if shown["fields"].get(f, 0) != versions.get(f, 0)]
    overview = {key: _words(value) for key, value in shown["overview"].items()}
    materiality = overview.pop("materiality", "")
    findings = sorted(_shown_finding(f["data_point_id"], f["label"], f["sentence"], f["status"])
                      for f in shown["findings"])
    if (changed or overview != shown_overview(engagement) or not _same_materiality(materiality, engagement)
            or findings != await _stored_findings(db, engagement["id"])
            or sorted(set(shown["accepted"])) != await _accepted_lines(db, engagement, user, the_run)
            or shown["basis"] != await page_token(db, engagement, user, the_run)):
        raise SignoffError(409, "page_changed", {"fields": changed})


# --- reads ---------------------------------------------------------------------------

def _event(row: Any) -> dict[str, Any]:
    return {"id": row["id"], "target_type": row["target_type"], "target_key": row["target_key"],
            "action": row["action"], "role": row["role"], "user_id": row["user_id"], "name": row["name"],
            "initials": row["initials"], "note": row["note"], "at": row["at"], "basis": row.get("basis")}


def _person(event: Mapping[str, Any]) -> str:
    """Whose signature an event is. An erased user's id is gone from the row; the name stays."""

    return str(event["user_id"]) if event["user_id"] is not None else f"erased:{event['name']}"


def standing(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The signatures that stand on one target, in signing order, from its events in order. A person cancels their own.
    A calculation line is accepted once: its latest event is the only signature (PRO-79). On the others a cancel by someone with none standing was written when a target had one signature that anyone could cancel
    (before PRO-79): it takes that one back."""

    first = events[0] if events else {}
    one_holder = first.get("target_type") == "calc_line" or (  # and so is the Findings page's Accept (PRO-198)
        (first.get("target_type"), first.get("target_key"), first.get("role")) == ("page", FINDINGS_PAGE, ACCEPT_ROLE))
    if one_holder:
        return events[-1:] if events[-1]["action"] == "signed" else []
    held: dict[str, dict[str, Any]] = {}
    for event in events:
        person = _person(event)
        if event["action"] == "signed":
            held.pop(person, None)
            held[person] = event
        elif held.pop(person, None) is None:
            held.clear()
    return list(held.values())


def _stale(event: Mapping[str, Any], now_basis: Mapping[str, Any]) -> dict[str, Any]:
    """Stale: the basis stored at sign time differs from the current one in a part the target depends on. A sign-off
    with no stored basis (never the case for ones this code wrote) is not stale."""

    changed: list[str] = []
    if event["action"] == "signed" and isinstance(event.get("basis"), dict):
        stored = event["basis"]
        parts = parts_of(event["target_type"], event["target_key"])
        if stored.get("scope") == LINE_SCOPE and LINE_SCOPE not in now_basis:
            changed = ["lines"]  # the line's own inputs could not be read: never current unchecked
        elif stored.get("scope") == LINE_SCOPE:
            now = now_basis[LINE_SCOPE]
            differs = {p for p in parts if stored.get(p) != now.get(p)}
            if stored.get("working") != now.get("working"):  # also where it cannot be worked out now
                differs.add("lines")
            if "factors" in now and stored.get("factors") != now["factors"] and "lines" not in differs:
                differs.add("methodology")
            if "company" in now and stored.get("company") != now["company"]:
                differs.add("values")
            changed = [p for p in parts if p in differs]
        else:
            changed = [p for p in parts
                       if (p in stored or p == "rules") and stored.get(p, "") != now_basis.get(p)]
        if FIGURE in stored and "lines" not in changed \
                and (FIGURE not in now_basis or _figure_moved(stored[FIGURE], now_basis[FIGURE])):
            changed.append("lines")  # the calculation line no longer shows what was signed, or that cannot be checked
    return {"stale": bool(changed), "stale_reason": ", ".join(PART_NAMES[p] for p in changed) or None,
            "stale_parts": changed}


def _state(events: list[dict[str, Any]], now_basis: Mapping[str, Any], user: CurrentUser) -> dict[str, Any]:
    """The target's state from its events of one role, in order."""

    signatures = standing(events)
    latest = signatures[-1] if signatures else events[-1]

    def signer(event: Mapping[str, Any]) -> dict[str, Any]:
        return {"name": event["name"], "initials": event["initials"], "user_id": event["user_id"]}

    return {
        "target_type": latest["target_type"], "target_key": latest["target_key"], "role": latest["role"],
        "signed": bool(signatures),
        "by": signer(latest) if signatures else None,
        "at": latest["at"],
        **_stale(latest, now_basis),
        "signatures": [{**signer(e), "at": e["at"], "mine": _person(e) == str(user.id), **_stale(e, now_basis)}
                       for e in signatures],
    }


async def _events(db: AsyncSession, engagement_id: uuid.UUID, *, target_type: str | None = None,
                  target_key: str | None = None) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    """Every event of the engagement (or of one target), oldest first, by (type, key, role)."""

    where = "engagement_id = :eid"
    params: dict[str, Any] = {"eid": engagement_id}
    if target_type is not None and target_key is not None:
        where += " AND target_type = :tt AND target_key = :tk"
        params |= {"tt": target_type, "tk": target_key}
    rows = (await db.execute(
        text(f"SELECT {_COLUMNS}, basis FROM engagement_signoffs "
             f"WHERE {where} ORDER BY target_type, target_key, role, seq_no"), params)).mappings().all()
    out: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault((row["target_type"], row["target_key"], row["role"]), []).append(_event(dict(row)))
    return out


async def _latest_events(db: AsyncSession, engagement_id: uuid.UUID, *, target_type: str | None = None,
                         target_key: str | None = None) -> list[dict[str, Any]]:
    where = "engagement_id = :eid"
    params: dict[str, Any] = {"eid": engagement_id}
    if target_type is not None and target_key is not None:
        where += " AND target_type = :tt AND target_key = :tk"
        params |= {"tt": target_type, "tk": target_key}
    rows = (await db.execute(
        text(f"SELECT DISTINCT ON (target_type, target_key, role) {_COLUMNS}, basis FROM engagement_signoffs "
             f"WHERE {where} ORDER BY target_type, target_key, role, seq_no DESC"), params)).mappings().all()
    return [_event(dict(r)) for r in rows]


class _Run:
    """One request's recalculation: worked out when first asked for, then the same answer (read-only) for all it is
    compared with. None where it failed: a failed run never takes the list of sign-offs with it, the signatures that
    rest on it then read changed, and Findings and conclusions is not signed."""

    def __init__(self, db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser) -> None:
        self._for = (db, engagement, user)
        self._asked = False
        self._answer: dict[str, Any] | None = None

    async def get(self) -> dict[str, Any] | None:
        if not self._asked:
            self._asked = True
            db, engagement, user = self._for
            try:
                async with db.begin_nested():
                    self._answer = await _line_run(db, engagement, user)
            except Exception:
                logger.exception("signatures not compared with the figures (engagement %s)", engagement["id"])
        return self._answer


async def _lines_now(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, signed: list[dict[str, Any]],
                     the_run: _Run, *, always: bool = False,
                     ) -> tuple[dict[str, Any] | None, dict[str, str] | None, line_signoff_basis.LineInputs | None]:
    """What these calculation lines' signatures are compared with now (``_for_line``): the recalculation, each line's
    total and each line's own inputs, None for what could not be read. The recalculation runs where a signature rests on
    it, or ``always``."""

    bases = [event.get("basis") or {} for event in signed]
    own = any(basis.get("scope") == LINE_SCOPE for basis in bases)
    if not (always or own or any(FIGURE in basis for basis in bases)):
        return None, None, None
    run = await the_run.get()
    inputs: line_signoff_basis.LineInputs | None = None
    if own:
        try:
            async with db.begin_nested():
                inputs = await _line_inputs(db, engagement, user, run)
        except Exception:
            logger.exception("signed lines not compared with their inputs (engagement %s)", engagement["id"])
    return run, None if run is None else line_figures(run), inputs


async def current_states(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser,
                         the_run: _Run | None = None) -> list[dict[str, Any]]:
    the_run = the_run or _Run(db, engagement, user)
    streams = await _events(db, engagement["id"])
    # a document's Accept is not a sign-off
    signoffs = {(kind, key): events for (kind, key, role), events in streams.items() if role == DEFAULT_ROLE}
    if not signoffs:
        return []
    held = {target: standing(events) for target, events in signoffs.items()}
    now_basis = await compute_basis(db, engagement)
    documents = (await summary_documents(db, engagement, user)
                 if any(kind == SUMMARY_DOCUMENT for kind, _ in signoffs) else {})
    accepts = {key: events[-1] for (kind, key, role), events in streams.items()
               if kind == SUMMARY_DOCUMENT and role == ACCEPT_ROLE}
    lines = (await evidence_lines(db, engagement, user)
             if any(kind == EVIDENCE_LINE and held[(kind, key)] for kind, key in signoffs) else {})
    gone = {"values": evidence_cache.digest([])}  # a line no longer on the engagement holds no values
    page_now = (await target_basis(db, engagement, "page", FINDINGS_PAGE, user, the_run, now_basis)
                if ("page", FINDINGS_PAGE) in signoffs else now_basis)
    _, figures, inputs = await _lines_now(
        db, engagement, user, [e for kind, key in signoffs if kind == "calc_line" for e in held[(kind, key)]], the_run)

    def basis_of(kind: str, key: str) -> Mapping[str, Any]:
        if kind == EVIDENCE_LINE:
            return lines.get(key, {}).get("basis", gone)
        if kind == SUMMARY_DOCUMENT:
            return _document_basis(documents.get(key), accepts.get(key))
        if kind == "calc_line":
            return _for_line(now_basis, inputs, figures, key)
        return page_now if (kind, key) == ("page", FINDINGS_PAGE) else now_basis

    # a summary document's state carries its file name, for the workbook's Sign-offs sheet
    return [{**_state(events, basis_of(kind, key), user),
             **({"label": documents.get(key, {}).get("file_name")} if kind == SUMMARY_DOCUMENT else {})}
            for (kind, key), events in signoffs.items()]


TRAIL_PAGES = ("supporting_documents", "methodology_review", "verification", FINDINGS_PAGE)


def _people(signed: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One row per person from their standing signatures on one page: the latest date, outdated when any of them is."""

    found: dict[str, dict[str, Any]] = {}
    for one in sorted(signed, key=lambda s: s["at"]):
        person = _person(one)
        before = found.get(person)
        parts = sorted({*(before["stale_parts"] if before else []), *one["stale_parts"]})
        found[person] = {"name": one["name"], "initials": one["initials"], "user_id": one["user_id"], "at": one["at"],
                         "mine": one["mine"], "stale": bool(parts),
                         "stale_reason": ", ".join(PART_NAMES[p] for p in parts) or None, "stale_parts": parts}
    return sorted(found.values(), key=lambda p: p["at"])


async def review_trail(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser) -> list[dict[str, Any]]:
    """PRO-198: who accepted and who reviewed each workflow page, from the standing sign-offs. Methodology review has
    no Accept among its sign-offs: its ``accepted`` is None, which is not the same as nobody."""

    reviewed: dict[str, list[Mapping[str, Any]]] = {page: [] for page in TRAIL_PAGES}
    accepted: dict[str, list[Mapping[str, Any]] | None] = {page: [] for page in TRAIL_PAGES}
    accepted["methodology_review"] = None

    def add(into: dict[str, Any], page: str, signatures: list[Mapping[str, Any]]) -> None:
        into[page].extend(signatures)

    the_run = _Run(db, engagement, user)
    for state in await current_states(db, engagement, user, the_run):
        kind, key, signatures = state["target_type"], state["target_key"], state["signatures"]
        if kind == "calc_line":  # a calculation line is accepted, not reviewed
            add(accepted, "verification", signatures)
        elif kind == "verification_block" or (kind, key) == ("page", "verification"):
            add(reviewed, "verification", signatures)
        elif kind == "page":
            add(reviewed, key, signatures)
        else:
            add(reviewed, "supporting_documents", signatures)

    latest = [e for e in await _latest_events(db, engagement["id"])
              if e["role"] == ACCEPT_ROLE and e["action"] == "signed"]
    documents = (await summary_documents(db, engagement, user)
                 if any(e["target_type"] == SUMMARY_DOCUMENT for e in latest) else {})
    for event in latest:
        signature = {**event, "mine": _person(event) == str(user.id)}
        if event["target_type"] == SUMMARY_DOCUMENT:
            if _holding(event, documents.get(event["target_key"])):
                add(accepted, "supporting_documents", [{**signature, "stale_parts": []}])
        elif (event["target_type"], event["target_key"]) == ("page", FINDINGS_PAGE):
            now = await target_basis(db, engagement, "page", FINDINGS_PAGE, user, the_run)
            add(accepted, FINDINGS_PAGE, [{**signature, **_stale(event, now)}])

    return [{"page": page, "reviewed": _people(reviewed[page]),
             "accepted": None if accepted[page] is None else _people(accepted[page] or [])}
            for page in TRAIL_PAGES]


async def history(db: AsyncSession, engagement: Mapping[str, Any], *, target_type: str | None,
                  target_key: str | None) -> list[dict[str, Any]]:
    where = "engagement_id = :eid"
    params: dict[str, Any] = {"eid": engagement["id"]}
    if target_type is not None:
        where += " AND target_type = :tt"
        params["tt"] = check_target_type(target_type)
    if target_key is not None:
        where += " AND target_key = :tk"
        params["tk"] = check_key_shape(target_key)
    rows = (await db.execute(
        text(f"SELECT {_COLUMNS} FROM engagement_signoffs WHERE {where} "
             f"ORDER BY at, target_type, target_key, seq_no LIMIT {MAX_HISTORY}"), params)).mappings().all()
    return [_event(dict(r)) for r in rows]


# --- writes --------------------------------------------------------------------------

async def _known_line_keys(engagement: Mapping[str, Any], user: CurrentUser, db: AsyncSession) -> set[str]:
    """The engagement's line keys without an engine run: the lines the system creates (as the evidence tree
    reads them) and the reviewer's own lines in the settings."""

    from backend.app.api import evidence_tree  # lazy: the api package imports services
    from backend.app.api.s1_access import can_see

    decisions = await evidence_tree.document_decisions(db, dict(engagement))
    system = evidence_tree.system_line_keys(dict(engagement), lambda r: can_see(r, user), decisions)
    settings = engagement.get("settings")
    own = settings.get("evidenceLines") if isinstance(settings, dict) else None
    added = {str(ln["key"]) for ln in own or [] if isinstance(ln, dict) and ln.get("key") is not None}
    return set(system) | added


async def apply(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, *, target_type: Any,
                target_key: Any, action: Any, note: Any, meta: Mapping[str, Any],
                role: Any = DEFAULT_ROLE, shown: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Sign or cancel; returns the target's new state. The engagement row lock makes the writers of one
    engagement take turns, so two clicks at once give one event and one 409; the UNIQUE (..., seq_no) index
    backs it up. The basis is read under the lock, in the transaction that writes the sign-off, so whatever
    commits after it shows as a change."""

    kind, key = check_target(target_type, target_key)
    verb = check_action(action)
    text_note = clean_note(note)
    page_accept = role == ACCEPT_ROLE and (kind, key) == ("page", FINDINGS_PAGE)
    if role != DEFAULT_ROLE and not (role == ACCEPT_ROLE and (kind == SUMMARY_DOCUMENT or page_accept)):
        raise SignoffError(422, "invalid_role")
    signs_page = verb == "sign" and (kind, key) == ("page", FINDINGS_PAGE)
    if signs_page and shown is None:
        raise SignoffError(422, "shown_required")
    if signs_page and shown is not None and not set(shown["fields"]) <= set(findings_page.FIELDS):
        raise SignoffError(422, "invalid_shown")

    locked = await engagement_service.lock_engagement(db, str(engagement["id"]))
    if locked is None:  # pragma: no cover
        raise SignoffError(404, "engagement_not_found")
    if locked["status"] != "active":
        raise SignoffError(409, "engagement_archived")
    # A line deleted since is still cancellable: only a sign needs the line to exist.
    if kind == "calc_line" and verb == "sign" and key not in await _known_line_keys(locked, user, db):
        raise SignoffError(404, "line_not_found")
    line: dict[str, Any] | None = None
    if kind == EVIDENCE_LINE and verb == "sign":
        line = (await evidence_lines(db, locked, user)).get(key)
        if line is None:
            raise SignoffError(404, "line_not_found")
    document: dict[str, Any] | None = None
    accept: dict[str, Any] | None = None

    async def read_document() -> None:
        nonlocal document, accept
        document = (await summary_documents(db, locked, user)).get(key)
        latest = await _latest_events(db, locked["id"], target_type=kind, target_key=key)
        accept = next((e for e in latest if e["role"] == ACCEPT_ROLE), None)

    if kind == SUMMARY_DOCUMENT:
        await read_document()
        if document is None and verb == "sign":
            raise SignoffError(404, "document_not_found")
    name, initials = signer_of(locked, user)
    page_seen: dict[str, str] | None = None
    the_run = _Run(db, locked, user)  # of Findings and conclusions; a line's sign-off works out its own

    async def basis_now() -> dict[str, Any]:
        if page_seen is not None:
            return dict(page_seen)
        if kind == SUMMARY_DOCUMENT:
            if role == ACCEPT_ROLE:
                return ({"reading": document["reading"], "edits": document["edits"]} if document
                        else {"reading": "", "edits": ""})
            return _document_basis(document, accept)
        if kind == "calc_line":
            now = await compute_basis(db, locked)
            try:
                async with db.begin_nested():
                    run = await _line_run(db, locked, user)
                    inputs = await _line_inputs(db, locked, user, run)
            except Exception:  # nothing is signed on a figure, or on inputs, that cannot be checked
                logger.exception("line not signed: its figure was not worked out (engagement %s)", locked["id"])
                raise SignoffError(503, "figure_unavailable") from None
            figures = line_figures(run)
            # the run shows no figures, or no GWP set is chosen and this line shows no total: a signature now would
            # hold none to compare later
            if figures is None or ("gwp_set" in run and not run["gwp_set"] and not figures.get(key)):
                raise SignoffError(503, "figure_unavailable")
            compared = _for_line(now, inputs, figures, key)
            if LINE_SCOPE not in compared:
                raise SignoffError(503, "figure_unavailable")
            return compared
        if kind != EVIDENCE_LINE:
            return await target_basis(db, locked, kind, key, user, the_run)
        found = (await evidence_lines(db, locked, user)).get(key)
        return found["basis"] if found else {"values": evidence_cache.digest([])}

    if signs_page and shown is not None:
        # The basis is read first and then checked: a change that lands between the two is refused, never signed.
        page_seen = await basis_now()
        await _check_shown(db, locked, user, shown, the_run)

    async def stream() -> list[dict[str, Any]]:
        found = await _events(db, locked["id"], target_type=kind, target_key=key)
        return found.get((kind, key, role), [])

    def held(events: list[dict[str, Any]]) -> dict[str, Any] | None:
        """The signature this request is about: the person's own; an Accept is the document's or the page's, whoever
        gave it."""

        if page_accept:
            return events[-1] if events and events[-1]["action"] == "signed" else None
        if role == ACCEPT_ROLE:
            # an Accept of an earlier reading has lapsed: the document can be accepted again
            return events[-1] if events and (events[-1]["action"] == "signed") and _holding(events[-1], document) else None
        return next((e for e in standing(events) if _person(e) == str(user.id)), None)

    async def already_signed(events: list[dict[str, Any]]) -> SignoffError:
        return SignoffError(409, "already_signed", {"current": _state(events, await basis_now(), user)})

    before = await stream()
    mine = held(before)
    taken = mine is not None
    anew = False  # "Sign again": the person's stale signature is cancelled and the new one written, both or neither
    if mine is not None and page_accept and verb == "sign":
        taken = not _stale(mine, await basis_now())["stale"]  # a page changed since its Accept can be accepted again
    elif mine is not None and kind != SUMMARY_DOCUMENT and verb == "sign":
        anew = _stale(mine, (await evidence_lines(db, locked, user)).get(key, {}).get("basis", {})
                      if kind == EVIDENCE_LINE else await basis_now())["stale"]
        taken = not anew
    if mine is not None and kind == SUMMARY_DOCUMENT and role == DEFAULT_ROLE and verb == "sign":
        # a person's own review that needs doing again is replaced in one step, never cancelled first
        taken = not _stale(mine, await basis_now())["stale"]
    if kind == "calc_line" and role == DEFAULT_ROLE and verb == "sign" and before and standing(before):
        # one Accept is enough on a line; one that needs review again is replaced by another person's
        holder = standing(before)[0]
        taken = not _stale(holder, await basis_now())["stale"]
    if verb == "sign" and taken:
        raise await already_signed(before)
    if verb == "cancel" and held(before) is None:
        raise SignoffError(409, "not_signed")

    if line is not None and (line["values"] == 0 or line["to_review"] > 0):
        raise SignoffError(409, "line_not_reviewed")
    if verb == "sign" and kind == SUMMARY_DOCUMENT and role == DEFAULT_ROLE and not _holding(accept, document):
        raise SignoffError(409, "document_not_accepted")
    now: dict[str, Any] | None = None  # what the signature written is read against

    async def write(signing: bool) -> dict[str, Any]:
        """One event of the stream and its audit entry."""

        nonlocal now
        now = basis = None
        if signing:
            now = line["basis"] if line is not None else await basis_now()
            basis = _stored_form(now) if kind == "calc_line" else now
        seq_no = (await db.execute(
            text("SELECT coalesce(max(seq_no), 0) + 1 FROM engagement_signoffs WHERE engagement_id = :eid "
                 "AND target_type = :tt AND target_key = :tk AND role = :role"),
            {"eid": locked["id"], "tt": kind, "tk": key, "role": role})).scalar_one()
        row = (await db.execute(
            text("INSERT INTO engagement_signoffs (org_id, engagement_id, target_type, target_key, action, "
                 "role, seq_no, user_id, name, initials, note, basis, at) VALUES (:org, :eid, :tt, :tk, "
                 ":action, :role, :seq, :uid, :name, :initials, :note, CAST(:basis AS jsonb), "
                 f"clock_timestamp()) RETURNING {_COLUMNS}, basis"),
            {"org": locked["org_id"], "eid": locked["id"], "tt": kind, "tk": key,
             "action": "signed" if signing else "cancelled", "role": role, "seq": seq_no,
             "uid": user.id, "name": name, "initials": initials, "note": text_note if signing or not anew else None,
             "basis": json.dumps(basis) if basis is not None else None})).mappings().one()
        event = _event(dict(row))
        await write_audit_event(
            db, "signoff_signed" if signing else "signoff_cancelled",
            org_id=locked["org_id"], actor_user_id=user.id, actor_role=user.role,
            target_type="engagement_signoff", target_id=str(event["id"]),
            request_id=meta.get("request_id"), ip_address=meta.get("ip_address"), user_agent=meta.get("user_agent"),
            metadata={"engagement_id": str(locked["id"]), "target_type": kind, "target_key": key,
                      "role": role})
        return event

    try:
        async with db.begin_nested():
            cancelled = [await write(False)] if anew else []
            event = await write(verb == "sign")
    except IntegrityError:  # another writer got the same seq_no first (the lock should prevent it)
        if verb == "sign":
            events = await stream()
            if held(events) is not None:
                raise await already_signed(events) from None
            raise SignoffError(409, "already_signed") from None
        raise SignoffError(409, "not_signed") from None
    # the others' signatures are read against what the target depends on now. A line's cancel leaves none standing, so
    # it needs no basis and no recalculation.
    if now is None and kind != "calc_line":
        now = await basis_now()
    return _state([*before, *cancelled, event], now or {}, user)
