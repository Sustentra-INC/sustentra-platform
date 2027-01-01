"use client";

import { useEffect, useState } from "react";

import { listAuditLog, type AuditEvent } from "./orgApi";
import { Dropdown } from "../s1/components/Dropdown";
import styles from "./admin.module.css";
import { SHOW_NEW_REQUESTS } from "../s1/constants/features";

/** Event names as the backend writes them (audit_logs.event_type). */
const EVENT_LABELS: Record<string, string> = {
  user_invited: "User invited",
  user_invite_resent: "Invite resent",
  invite_accepted: "Invite accepted",
  user_role_changed: "Role changed",
  user_suspended: "User suspended",
  user_reactivated: "User reactivated",
  user_deleted: "User deleted",
  login_success: "Signed in",
  login_fail: "Sign-in failed",
  // A sign-in wait began (auth.md, login and verify). It replaced account_locked, which stays for older rows.
  login_throttled: "Sign-in paused",
  account_locked: "Account locked",
  logout: "Signed out",
  password_reset: "Password reset",
  engagement_created: "Engagement created",
  task_created: "Task assigned",
  task_completed: "Task completed",
  task_cancelled: "Task cancelled",
  review_value_accepted: "Accepted a value",
  review_value_edited: "Corrected a value",
  review_value_rejected: "Rejected a value",
  review_value_more_evidence_requested: "Asked for more evidence",
  workpaper_exported: "Downloaded the workpaper",
  workpaper_copy_downloaded: "Downloaded a saved workpaper",
  org_created: "Organization created",
  org_updated: "Organization updated",
  org_suspended: "Organization suspended",
  org_activated: "Organization reactivated",
  engagement_updated: "Setup changed",
  engagement_archived: "Engagement archived",
  engagement_member_added: "Member added",
  engagement_member_removed: "Member removed",
  document_uploaded: "Document uploaded",
  document_downloaded: "Document downloaded",
  document_read_requested: "Document read",
  document_type_confirmed: "Document type confirmed",
  document_exact_copy_set_aside: "Document set aside as an exact copy",
  document_partial_accepted: "Partly read document accepted as is",
  document_record_accepted: "Document record accepted",
  document_record_accept_undone: "Document record Accept undone",
  review_value_added: "Value added by a reviewer",
  review_value_removed: "Added value removed",
  review_values_bulk_accepted: "Values accepted in bulk",
  review_values_counted_in_total: "Values counted in the document's total",
  methodology_decision: "Methodology decision",
  methodology_box_accepted: "Methodology box accepted",
  methodology_box_accept_undone: "Methodology box Accept undone",
  methodology_prefill: "Methodology suggestions",
  methodology_prefill_reused: "Methodology suggestions reused",
  line_suggestion: "Calculation line suggestions",
  calc_line_decision: "Calculation line decision",
  company_workbook_located: "Company workbook read",
  company_value_decision: "Company value decision",
  consolidation_mapping_decision: "Consolidation mapping",
  facility_shares_accepted: "Facility shares accepted",
  quality_finding_resolved: "Possible duplicate resolved",
  comment_added: "Comment added",
  comment_edited: "Comment edited",
  comment_deleted: "Comment deleted",
  signoff_signed: "Signed off",
  signoff_cancelled: "Sign-off cancelled",
  request_created: "Request created",
  request_edited: "Request edited",
  request_sent: "Request sent",
  request_message_sent: "Request email sent",
  request_message_failed: "Request email not delivered",
  request_resolved: "Request closed",
  request_reopened: "Request reopened",
  request_withdrawn: "Request withdrawn",
  request_moved: "Request moved",
  request_reply_added: "Reply added",
  request_reply_deleted: "Reply deleted",
  request_file_downloaded: "Request file downloaded",
  client_invited: "Client invited",
  client_access_revoked: "Client access removed",
  client_reply_added: "Client replied",
  client_upload: "Client uploaded files",
  request_people_changed: "Request people changed",
  request_follow_up: "Follow-up sent",
  client_done: "Client marked uploads as done",
  inquiry_list_suggested: "List suggested",
  inquiry_document_added: "Inquiry: document added",
  inquiry_document_edited: "Inquiry: document edited",
  inquiry_document_removed: "Inquiry: document removed",
  inquiry_document_sent: "Inquiry: document sent",
  inquiry_document_completed: "Inquiry: marked complete",
  inquiry_document_unmarked: "Inquiry: unmarked",
  inquiry_draft_request_made: "Inquiry: draft request made for a gap",
  request_message_drafted: "Message drafted",
  request_conclusion_drafted: "Conclusion drafted",
  request_category_created: "Category created",
  request_category_renamed: "Category renamed",
  request_category_deleted: "Category deleted",
  request_file_saved: "File saved to Supporting documents",
  request_file_replaced: "Document replaced",
  evidence_arrivals_dismissed: "New arrivals dismissed",
  workpaper_item_saved: "Saved",
  document_decision_saved: "Document decision",
  evidence_line_created: "Calculation line added",
  evidence_line_renamed: "Calculation line renamed",
  evidence_line_deleted: "Calculation line deleted",
  evidence_level2_renamed: "Fuel renamed",
  evidence_level2_deleted: "Fuel deleted",
  evidence_document_moved: "Document moved",
  evidence_document_facility_set: "Facility chosen",
  evidence_folder_created: "Folder created",
  evidence_folder_renamed: "Folder renamed",
  evidence_folder_deleted: "Folder deleted",
  evidence_document_folder_set: "Document filed",
  examination_note_moved: "Moved an examination note to Notes",
  login_password_ok: "Password accepted",
  otp_fail: "Sign-in code failed",
  otp_resend_expired: "Sign-in code not resent: expired",
  otp_resent: "Sign-in code resent",
  password_reset_requested: "Password reset requested",
  org_settings_updated: "Organization settings changed",
  users_bulk_invited: "Users invited in bulk",
  provider_admin_created: "Provider admin created",
  assistant_question: "Asked Sustentra's AI",
  ai_read_restarted: "AI read restarted",
  ai_read_resumed_completed: "AI read resumed and finished",
};

/** Events only the new Requests page makes: not offered to filter by while that page is off. */
const NEW_REQUESTS_EVENT = /^inquiry_(list|document|draft)_|^request_(message|conclusion)_drafted$/;

const eventTypes = () => [
  { value: "", label: "All events" },
  ...Object.entries(EVENT_LABELS)
    .filter(([value]) => SHOW_NEW_REQUESTS || !NEW_REQUESTS_EVENT.test(value))
    .map(([value, label]) => ({ value, label })),
];

/** The event's name; one this list does not know yet shows as words, never as an empty cell. */
export function label(eventType: string): string {
  if (Object.hasOwn(EVENT_LABELS, eventType)) return EVENT_LABELS[eventType];
  const words = eventType.replace(/_+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : "Unknown event";
}

/** A summary document's Accept is stored as the preparer's sign-off (PRO-62): said as the Activity log says it. */
function eventLabel(event: AuditEvent): string {
  const meta = event.metadata;
  if (meta?.target_type === "summary_document" && meta.role === "preparer") {
    if (event.event_type === "signoff_signed") return "Document accepted";
    if (event.event_type === "signoff_cancelled") return "Document Accept undone";
  }
  return label(event.event_type);
}

function when(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

/** Org audit log (FE-005 / COMP-002): paginated event table with a type filter. */
export function AuditLog({ orgId }: { orgId: string }) {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [type, setType] = useState("");
  const [loadedKey, setLoadedKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Refetch whenever the filters change. State is only set once
  // the request settles, so the effect never calls setState synchronously
  // (react-hooks/set-state-in-effect); `loading` is derived from whether the
  // latest request has finished.
  const requestKey = JSON.stringify([orgId, type]);
  const loading = loadedKey !== requestKey;

  useEffect(() => {
    let active = true;
    listAuditLog(orgId, { type })
      .then((res) => {
        if (!active) return;
        setEvents(res.items);
        setNextCursor(res.next_cursor);
        setError(null);
      })
      .catch(() => {
        if (active) setError("Could not load the audit log.");
      })
      .finally(() => {
        if (active) setLoadedKey(requestKey);
      });
    return () => {
      active = false;
    };
    // requestKey captures every input of the request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requestKey]);

  async function loadMore() {
    if (!nextCursor) return;
    setLoadingMore(true);
    try {
      const res = await listAuditLog(orgId, { type, cursor: nextCursor });
      setEvents((prev) => [...prev, ...res.items]);
      setNextCursor(res.next_cursor);
    } catch {
      setError("Could not load more events.");
    } finally {
      setLoadingMore(false);
    }
  }

  return (
    <div className={styles.page}>
      <div className={styles.header}>
        <div>
          <h1 className={styles.title}>Audit log</h1>
        </div>
      </div>

      <div className={styles.toolbar}>
        <Dropdown value={type} onChange={setType} ariaLabel="Filter by event type" options={eventTypes()} />
      </div>

      {error ? (
        <p className={styles.error} role="alert">
          {error}
        </p>
      ) : null}

      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th>When</th>
              <th>Event</th>
              <th>Actor</th>
              <th>Detail</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={4} className={styles.muted}>
                  Loading…
                </td>
              </tr>
            ) : events.length === 0 ? (
              <tr>
                <td colSpan={4} className={styles.muted}>
                  No events yet.
                </td>
              </tr>
            ) : (
              events.map((event) => (
                <tr key={event.id}>
                  <td className={styles.muted}>{when(event.created_at)}</td>
                  <td>{eventLabel(event)}</td>
                  <td>{event.actor ?? "—"}</td>
                  <td className={styles.muted}>{event.target ?? "—"}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {!loading && nextCursor ? (
        <div className={styles.toolbar}>
          <button
            type="button"
            className="s1-button s1-button--pri"
            onClick={() => void loadMore()}
            disabled={loadingMore}
          >
            {loadingMore ? "Loading…" : "Load more"}
          </button>
        </div>
      ) : null}
    </div>
  );
}
