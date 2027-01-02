"""PRO-199: the words of one Activity log row: the action (one verb first, then the count or the item) and the one line
of detail under it. The actor is not in the words: the page shows it as a badge.

As in ``activity_log``, only whitelisted metadata keys are read; names are resolved when the log is read. ``changes``
(old and new value of an edit) comes from ``activity_changes``, never from the audit log.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from backend.app.services import activity_log as log
from backend.app.services import methodology_review as methodology_rules
from backend.app.services import request_conclusion

SEP = " · "
_NAMES_SHOWN = 3


def plural(n: int, noun: str) -> str:
    return f"{n:,} {noun}" + ("" if n == 1 else "s")


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def join(*parts: Any) -> str:
    return SEP.join(str(p) for p in parts if p)


def _listed(names: Sequence[str]) -> str:
    unique = list(dict.fromkeys(n for n in names if n))
    shown = ", ".join(unique[:_NAMES_SHOWN])
    return shown + (f" and {len(unique) - _NAMES_SHOWN:,} more" if len(unique) > _NAMES_SHOWN else "")


class Words:
    """``ctx``: the drawer's names for these rows; ``numbers``: request id -> the number it was sent under."""

    def __init__(self, ctx: log.Context, numbers: Mapping[str, int], changes: Mapping[Any, str]) -> None:
        self.ctx, self.numbers, self.changes = ctx, numbers, changes

    def _document(self, meta: Mapping[str, Any], key: str = "document_id") -> str | None:
        return log._document(self.ctx, {"document_id": meta.get(key)}) if meta.get(key) is not None else None

    def _request(self, meta: Mapping[str, Any]) -> str:
        """"request 7", or "a request" when it was never sent and no number is recorded."""

        number = _int(meta.get("request_number")) or self.numbers.get(str(meta.get("ask_id")))
        return f"request {number}" if number else "a request"

    def _title(self, ask_id: Any) -> str | None:
        if ask_id is None:
            return None
        return self.ctx.requests.get(str(ask_id)) or log.DELETED

    def row(self, row: Mapping[str, Any], *, export: bool = False) -> tuple[str, str]:
        """(action, detail) of one row. ``members`` are the events it stands for; the export passes each event alone."""

        event, meta = str(row["event_type"]), row["metadata"]
        members: list[Mapping[str, Any]] = row.get("members") or [row]
        n = len(members)
        automatic = row["actor_user_id"] is None or bool(meta.get("automatic"))
        document = self._document(meta)
        ask = self._request(meta)
        title = self._title(meta.get("ask_id"))
        field = log.humanize(meta.get("field_name")) or "a value"
        change = self.changes.get(row["id"])
        name = lambda key: log._text(meta.get(key)) or "(unnamed)"  # noqa: E731
        renamed = lambda: join(f"{name('old_label')} → {name('new_label')}")  # noqa: E731
        files = lambda: plural(_int(meta.get("file_count")) or 0, "file") if _int(meta.get("file_count")) else None  # noqa: E731

        # a value an Accept wrote: its actor accepted it. Who edited or typed it is another event, or not known.
        if export and row.get("part_of") in ("document_record_accepted", "review_values_bulk_accepted") \
                and event in ("review_value_accepted", "review_value_edited", "review_value_added"):
            corrected = event == "review_value_edited" or (event == "review_value_added" and str(meta.get("phase")) == "1")
            return "Accepted 1 value", join(document, field, change, "1 after an edit" if corrected else None)

        match event:
            case "engagement_created":
                return "Created the engagement", self.ctx.engagement_name
            case "engagement_updated":
                union = sorted({k for m in members for k in log._changed_names(m["metadata"])})
                facilities = not log._FACILITY_KEYS.isdisjoint(union)
                keys = log._keys({"changedKeys": union}, without=log._FACILITY_KEYS) if union else ""
                count = f" ({n} saves)" if n > 1 else ""
                if facilities and not keys:
                    return f"Changed {log._THE_FACILITIES}{count}", ""
                return f"Changed Setup{count}", join(keys, log._THE_FACILITIES if facilities else None)
            case "engagement_archived":
                return "Archived the engagement", ""
            case "engagement_member_added":
                if meta.get("reason") == "creator":
                    return "Added to the engagement as its creator", ""
                return "Added a member", self.ctx.users.get(str(meta.get("user_id"))) or log.DELETED
            case "engagement_member_removed":
                return "Removed a member", self.ctx.users.get(str(meta.get("user_id"))) or log.DELETED
            case "document_uploaded":
                return f"Uploaded {plural(n, 'document')}", _listed([self._document(m["metadata"]) or "" for m in members])
            case "document_downloaded":
                return "Downloaded 1 document", document or ""
            case "document_read_requested":
                return "Asked for 1 document to be read", document or ""
            case "document_type_confirmed":
                return "Confirmed the type of 1 document", document or ""
            case "document_exact_copy_set_aside":
                original = self._document(meta, "original_document_id")
                return "Set aside an exact copy", join(document, f"copy of {original}" if original else None)
            case "document_partial_accepted":
                return "Accepted 1 document as read", join(document, f"{log.AI} read it only in part")
            case "document_record_accepted":
                values = [m for m in members if m["event_type"] in (
                    "review_value_accepted", "review_value_edited", "review_value_added")]
                if export or not values:
                    return "Accepted the record", document or ""
                edited = sum(m["event_type"] == "review_value_edited" or (
                    m["event_type"] == "review_value_added" and str(m["metadata"].get("phase")) == "1") for m in values)
                counted = sum(_int(m["metadata"].get("count")) or 0 for m in members
                              if m["event_type"] == "review_values_counted_in_total")
                return f"Accepted {plural(len(values), 'value')}", join(
                    document, f"{edited:,} after an edit" if edited else None,
                    f"{plural(counted, 'record')} counted in the document's total" if counted else None)
            case log.VALUES_EDITED:
                names = [log.humanize(k) for k in meta.get("field_names") or [] if isinstance(k, str)]
                if len(names) == 1:
                    return f"Edited {names[0]}", document or ""
                what = plural(len(names), "value") if names else "values"
                return f"Edited {what}", join(document, _listed(names))
            case "document_record_accept_undone":
                return "Undid the Accept of the record", document or ""
            case "review_values_bulk_accepted":
                return f"Accepted {plural(_int(meta.get('count')) or 0, 'value')}", document or ""
            case "review_value_accepted":
                return f"Accepted {plural(n, 'value')}", join(
                    document, _listed([log.humanize(m["metadata"].get("field_name")) for m in members]))
            case "review_value_edited":
                return self._edited(field, n, members, document, change)
            case "review_value_added":
                if str(meta.get("phase")) == "1":  # a correction typed over a value that was read
                    return self._edited(field, n, members, document, change)
                return f"Typed {plural(n, 'value')}", join(
                    document, _listed([log.humanize(m["metadata"].get("field_name")) for m in members]))
            case "review_value_rejected":
                what = f"{n:,} values" if n > 1 else field
                return f"Set aside {what}", join(
                    document, _listed([log.humanize(m["metadata"].get("field_name")) for m in members]) if n > 1 else None)
            case "review_value_removed":
                return f"Removed {plural(n, 'added value')}", join(
                    document, _listed([log.humanize(m["metadata"].get("field_name")) for m in members]))
            case "review_value_more_evidence_requested":
                what = f"{n:,} values" if n > 1 else field
                return f"Asked for more evidence for {what}", document or ""
            case "review_values_counted_in_total":
                return f"Counted {plural(_int(meta.get('count')) or 0, 'record')} in the document's total", document or ""
            case "methodology_decision":
                label = log._field(meta)
                action = str(meta.get("action"))
                if action == "accept":
                    return "Accepted 1 answer", label
                if action == "reject":
                    return f"Set aside {label}", ""
                if action == "edit":
                    return f"Edited {label}", change or ""
                return f"{log.sentence_case(log._VERBS.get(action, 'changed'))} {label}", ""
            case "methodology_box_accepted" | "methodology_box_accept_undone":
                box = (methodology_rules.BOX_LABELS.get(str(meta.get("box")))
                       or log._legacy_box_label(meta.get("box"))
                       or log.sentence_case(log.humanize(meta.get("box"))) or "a section")
                count = plural(_int(meta.get("count")) or 0, "answer")
                if event == "methodology_box_accepted":
                    return f"Accepted {count}", box
                return f"Undid the Accept of {count}", box
            case "methodology_prefill":
                if meta.get("outcome") not in (None, "ok"):
                    if not automatic:
                        return f"Asked {log.AI} to suggest methodology answers", "Could not finish its methodology suggestions"
                    return "Could not finish its methodology suggestions", ""
                made = _int(meta.get("suggested"))
                read = _int(meta.get("documents"))
                detail = join("Methodology answers", plural(read, "document") if read else None)
                if not automatic:
                    return f"Asked {log.AI} to suggest methodology answers", join(
                        plural(made, "suggestion") if made is not None else None)
                return f"Suggested {plural(made, 'answer')}" if made is not None else "Suggested answers", detail
            case "methodology_prefill_reused":
                return "Reused earlier methodology suggestions", ""
            case "consolidation_mapping_decision":
                return "Mapped a facility to a consolidation entity", ""
            case "facility_shares_accepted":
                return "Accepted the facility shares", ""
            case "line_suggestion":
                read = _int(meta.get("documents"))
                detail = plural(read, "document") if read else ""
                if meta.get("outcome") == "dismissed":
                    return "Dismissed calculation line suggestions", detail
                made = _int(meta.get("levels"))
                if not automatic:  # a person asked: they did not suggest anything
                    asked = f"Asked {log.AI} to suggest calculation lines"
                    if meta.get("outcome") not in (None, "ok"):
                        return asked, join("Could not finish calculation line suggestions", detail)
                    return asked, join(plural(made, "calculation line") if made is not None else None, detail)
                if meta.get("outcome") not in (None, "ok"):
                    return "Could not finish calculation line suggestions", detail
                return f"Suggested {plural(made, 'calculation line')}" if made is not None else \
                    "Suggested calculation lines", detail
            case "calc_line_decision" | "company_value_decision":
                line = log._line(self.ctx, meta.get("line_key")) if meta.get("line_key") else self.ctx.engagement_name
                kind = "answer" if meta.get("target") == "choice" else "value"
                item = log.humanize(str(meta.get("id") or "").split(".")[0]) if event == "calc_line_decision" \
                    else "a company value"
                action = str(meta.get("action"))
                if action == "accept":
                    return f"Accepted 1 {kind}", join(line, item)
                if action == "edit":
                    return f"Edited {item or 'a value'}", join(line, change)
                if action == "choose":
                    return f"Chose an option for {item or 'a line'}", join(line, log._picked(meta))
                if action == "reject":
                    return f"Set aside {item or 'a value'}", line
                return f"{log.sentence_case(log._VERBS.get(action, 'changed'))} {item or 'a value'}", line
            case "company_workbook_located":
                if automatic:
                    written = _int(meta.get("written"))
                    return f"Read {plural(written, 'value')}" if written is not None else "Read values", document or ""
                return f"Asked {log.AI} to find the company's values", document or ""
            case "quality_finding_resolved":
                return {"not_duplicate": "Marked a possible duplicate as not a duplicate",
                        "separate_meters": "Marked a possible duplicate as separate meters",
                        "reopen": "Reopened a possible duplicate"}.get(str(meta.get("resolution")),
                                                                       "Resolved a possible duplicate"), ""
            case "comment_added" | "comment_edited" | "comment_deleted":
                verb = {"comment_added": "Added", "comment_edited": "Edited", "comment_deleted": "Deleted"}[event]
                return f"{verb} a comment", log.sentence_case(log._comment_target(self.ctx, meta))
            case "signoff_signed" | "signoff_cancelled":
                target = log._comment_target(self.ctx, meta)
                role = str(meta.get("role") or "")
                as_role = f"As {log.humanize(role)}" if role else None
                if log._is_accept(meta):
                    return ("Accepted 1 document" if event == "signoff_signed" else "Undid the Accept of 1 document"), \
                        target
                if event == "signoff_signed":
                    return f"Signed off {target}", join(as_role)
                return f"Cancelled the sign-off of {target}", join(as_role)
            case "request_created":
                return "Created 1 request", join(title)
            case "request_edited":
                return f"Edited {ask}", join(title)
            case "request_sent":
                ids = meta.get("ask_ids") if isinstance(meta.get("ask_ids"), list) else []
                titles = _listed([self._title(i) or "" for i in ids])
                sent = _int(meta.get("count")) or len(ids)
                return f"Sent {ask}", join(titles, plural(sent, "request") if sent > 1 else None)
            case "request_message_sent" | "request_message_failed":
                ids = meta.get("ask_ids") if isinstance(meta.get("ask_ids"), list) else []
                detail = join(_listed([self._title(i) or "" for i in ids]),
                              plural(n, "client contact") if n > 1 else None)
                if event == "request_message_sent":
                    return f"Emailed {ask}", detail
                return f"Could not email {ask}", detail
            case "request_resolved":
                result = request_conclusion.RESULTS.get(str(meta.get("result")))
                return f"Closed {ask}" + (f": {result.label}" if result else ""), join(title)
            case "request_reopened":
                return f"Reopened {ask}", join(title)
            case "request_withdrawn":
                return f"Withdrew {ask}", join(title)
            case "request_moved":
                return f"Moved {ask} to another category", join(title)
            case "request_reply_added" | "client_reply_added":
                return f"Replied to {ask}", join(title, files())
            case "request_reply_deleted":
                return f"Deleted a reply on {ask}", join(title)
            case "request_file_downloaded":
                return f"Downloaded a file from {ask}", join(title)
            case "client_invited":
                return "Gave a client contact access to the client portal", ""
            case "client_access_revoked":
                why = {"contact_removed": "The contact was removed from Setup",
                       "contact_email_changed": "The contact's email changed"}.get(str(meta.get("reason")), "")
                return "Removed a client contact's access to the client portal", why
            case "client_upload":
                ids = meta.get("document_ids") if isinstance(meta.get("document_ids"), list) else []
                return f"Uploaded {plural(_int(meta.get('file_count')) or len(ids), 'document')}", _listed(
                    [log._document(self.ctx, {"document_id": i}) for i in ids])
            case "client_done":
                return "Marked uploads as done", ""
            case "request_people_changed":
                return f"Changed who {ask} is assigned to or tagged to", join(title)
            case "request_follow_up":
                return f"Followed up on {ask}", join(title)
            case "request_category_created":
                return "Created a request category", name("label")
            case "request_category_renamed":
                return "Renamed a request category", renamed()
            case "request_category_deleted":
                moved = _int(meta.get("moved_requests"))
                return "Deleted a request category", join(
                    name("label"), f"{plural(moved, 'request')} moved" if moved else None)
            case "request_file_saved":
                return f"Saved a file from {ask} to Supporting documents", join(document)
            case "request_file_replaced":
                old = self._document(meta, "replaced_document_id")
                return "Replaced 1 document", join(f"{old} → {document}" if old else document, title)
            case "workpaper_item_saved":
                kind = meta.get("kind")
                if kind == "ask":
                    return "Saved " + ask, join(self._title(meta.get("item_key")))
                if kind == "document":
                    return "Saved changes to 1 document", self._document(meta, "item_key") or ""
                return f"Saved {log.humanize(kind) or 'workpaper'} changes", ""
            case "document_decision_saved":
                what = {"withdraw": "Withdrew 1 document", "restore": "Restored 1 document",
                        "duplicate": "Marked 1 document as a duplicate",
                        "supersede": "Marked 1 document as replacing another document",
                        "superseded": "Marked 1 document as replaced by another document",
                        "unmark": "Removed the duplicate/replacing mark from 1 document",
                        "note": "Changed the note on 1 document",
                        "relationship": "Changed how 1 document relates to other documents",
                        }.get(str(meta.get("decision")), "Saved changes to 1 document")
                key = "document_id" if meta.get("document_id") is not None else "item_key"
                return what, self._document(meta, key) or ""
            case "evidence_line_created":
                return "Added a calculation line", name("label")
            case "evidence_line_renamed":
                return "Renamed a calculation line", renamed()
            case "evidence_line_deleted":
                return "Deleted a calculation line", name("label")
            case "evidence_level2_renamed":
                return "Renamed a fuel", renamed()
            case "evidence_level2_deleted":
                return "Deleted a fuel", name("label")
            case "evidence_document_moved":
                return "Moved 1 document", join(document, f"{name('from_label')} → {name('to_label')}")
            case "evidence_document_facility_set":
                return "Chose the facility of 1 document", join(document, name("facility_name"))
            case "evidence_folder_created":
                return "Created a folder", name("folder_name")
            case "evidence_folder_renamed":
                return "Renamed a folder", renamed()
            case "evidence_folder_deleted":
                return "Deleted a folder", name("folder_name")
            case "evidence_document_folder_set":
                return "Filed 1 document", join(document, name("to_label"))
            case "evidence_arrivals_dismissed":
                return "Dismissed the new-arrival notices", ""
            case "workpaper_exported":
                return "Downloaded the workpaper", ""
            case "workpaper_copy_downloaded":
                return "Downloaded a saved copy of the workpaper", ""
            case "task_created":
                return "Created a task", ""
            case "task_completed":
                return "Completed a task", ""
            case "task_cancelled":
                return "Cancelled a task", ""
            case "examination_note_moved":
                return "Moved 1 examination note to Notes", ""
        return log.label_for(event), ""  # an event this version has no words for: never an error

    def _edited(self, field: str, n: int, members: Sequence[Mapping[str, Any]], document: str | None,
                change: str | None) -> tuple[str, str]:
        if n == 1:
            return f"Edited {field}", join(document, change)
        parts = [join(log.humanize(m["metadata"].get("field_name")), self.changes.get(m["id"]))
                 for m in members[:_NAMES_SHOWN]]
        more = f" and {n - _NAMES_SHOWN:,} more" if n > _NAMES_SHOWN else ""
        return f"Edited {n:,} values", join(document, "; ".join(parts) + more)
