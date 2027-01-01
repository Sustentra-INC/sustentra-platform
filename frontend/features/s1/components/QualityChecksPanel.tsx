"use client";

import { useState } from "react";

import type { QualityCheck, QualityResolution, RecordQualityFlag } from "../api/recalculation";
import { userFacingApiError } from "../api/s1Backend";
import { formatSavedAt } from "../utils/formatSavedAt";
import { Dialog } from "./Dialog";
import { FindingLine, FoldedList } from "./FindingLine";
import { StateIndicator } from "./StateIndicator";

/**
 * Data quality checks on the evidence (missing months, duplicates, overlapping and
 * cross-year bills): what a reviewer should look at before relying on the numbers. Each is
 * a signal, never a conclusion, and none of them changes a number.
 */
const SEVERITY: Record<QualityCheck["severity"], { label: string; className: string }> = {
  warning: { label: "Look at", className: "s1-qc__sev--warning" },
  review: { label: "Confirm", className: "s1-qc__sev--review" },
  info: { label: "Note", className: "s1-qc__sev--info" },
};

/** The two ways a reviewer closes a possible duplicate or overlap, as the contract names them (verification.md). */
const RESOLUTION_NAME: Record<Exclude<QualityResolution, "reopen">, string> = {
  not_duplicate: "Not a duplicate",
  separate_meters: "Separate meters",
};

/** The label of a resolution by kind of source; the value sent stays `separate_meters`. */
function resolutionName(resolution: Exclude<QualityResolution, "reopen">, category: string | undefined): string {
  if (resolution !== "separate_meters") return RESOLUTION_NAME[resolution];
  if (category === "mobile_combustion") return "Separate fill-ups";
  if (category === "fugitive_refrigerants") return "Separate service entries";
  return RESOLUTION_NAME[resolution];
}

export function QualityChecksPanel({
  checks,
  initiallyOpen,
  onResolve,
  onOpenDocument,
}: {
  checks: QualityCheck[];
  /** Open at first; by default, when there is something to look at. The header always counts them. */
  initiallyOpen?: boolean;
  /** Resolve a possible duplicate or overlap, or reopen it. Without it the findings are listed only. */
  onResolve?: (findingId: string, resolution: QualityResolution, reason?: string) => Promise<unknown>;
  /** Opens a document a finding names. */
  onOpenDocument?: (documentId: string) => void;
}) {
  const toLookAt = checks.filter((c) => c.severity !== "info").length;
  const [open, setOpen] = useState(initiallyOpen ?? toLookAt > 0);
  // The finding and resolution waiting for a reason, the finding whose save is on its way, and the last refusal.
  const [asking, setAsking] = useState<{ id: string; resolution: Exclude<QualityResolution, "reopen"> } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<{ id: string; text: string } | null>(null);
  const send = (id: string, resolution: QualityResolution, reason?: string) => {
    if (!onResolve || busy) return;
    setBusy(id);
    setProblem(null);
    onResolve(id, resolution, reason)
      .then(
        () => setAsking(null),
        (error: unknown) => {
          setAsking(null);
          setProblem({ id, text: userFacingApiError(error) });
        }
      )
      .finally(() => setBusy(null));
  };
  return (
    <section className="s1-rc s1-qc" aria-label="Data quality checks">
      <button className="s1-rc__head" type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="s1-rc__title">Data quality checks</span>
        <span className="s1-muted">
          {checks.length === 0
            ? "Nothing found: no missing months, duplicates or overlapping bills."
            : `${toLookAt} to look at${checks.length > toLookAt ? `, ${checks.length - toLookAt} noted` : ""}`}
        </span>
        <span className="s1-rc__meta s1-muted">{open ? "Hide" : "Show"}</span>
      </button>
      {open && checks.length > 0 ? (
        <div className="s1-qc__list">
          <FoldedList
            items={checks}
            className="s1-fl-list"
            render={(c, i) => (
              <li key={`${c.check}:${c.trigger}:${i}`} className="s1-qc__item">
                <span className={`s1-qc__sev ${SEVERITY[c.severity].className}`}>{SEVERITY[c.severity].label}</span>
                <div>
                  <FindingLine
                    title={c.title}
                    summary={c.summary}
                    message={c.message}
                    documents={c.document_refs}
                    onOpenDocument={onOpenDocument}
                    action={
                      onResolve && c.id && (c.check === "Q-003" || c.check === "Q-004") ? (
                        <ResolveActions c={c} busy={busy} setAsking={setAsking} send={send} />
                      ) : undefined
                    }
                  />
                  {problem && problem.id === c.id ? (
                    <span className="s1-vw-red" role="alert">
                      {problem.text}
                    </span>
                  ) : null}
                </div>
              </li>
            )}
          />
        </div>
      ) : null}
      {asking ? (
        <ResolveDialog
          title={resolutionName(asking.resolution, checks.find((c) => c.id === asking.id)?.category)}
          pending={busy === asking.id}
          onCancel={() => setAsking(null)}
          onSave={(reason) => send(asking.id, asking.resolution, reason)}
        />
      ) : null}
    </section>
  );
}

/**
 * The open possible duplicates and overlaps of one category row, one compact line each, with the same resolve actions
 * as the full list. A resolved one leaves the line (the full list, behind the flag, still shows how it was closed).
 */
/** The duplicate and overlap findings still open on a row: the ones QualityFlagLines lists. */
export function openFlagChecks(checks: QualityCheck[]): QualityCheck[] {
  return checks.filter((c) => c.id && c.open !== false && !c.resolved && (c.check === "Q-003" || c.check === "Q-004"));
}

export function QualityFlagLines({
  checks,
  onResolve,
  onOpenDocument,
}: {
  checks: QualityCheck[];
  onResolve?: (findingId: string, resolution: QualityResolution, reason?: string) => Promise<unknown>;
  onOpenDocument?: (documentId: string) => void;
}) {
  const [asking, setAsking] = useState<{ id: string; resolution: Exclude<QualityResolution, "reopen"> } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<{ id: string; text: string } | null>(null);
  const open = openFlagChecks(checks);
  if (!open.length) return null;
  const send = (id: string, resolution: QualityResolution, reason?: string) => {
    if (!onResolve || busy) return;
    setBusy(id);
    setProblem(null);
    onResolve(id, resolution, reason)
      .then(
        () => setAsking(null),
        (error: unknown) => {
          setAsking(null);
          setProblem({ id, text: userFacingApiError(error) });
        }
      )
      .finally(() => setBusy(null));
  };
  return (
    <span className="s1-qc-row" onClick={(e) => e.stopPropagation()}>
      {open.map((c) => (
        <span key={c.id}>
          <FindingLine
            title={c.title}
            summary={c.summary}
            message={c.message}
            documents={c.document_refs}
            onOpenDocument={onOpenDocument}
            action={onResolve ? <ResolveActions c={c} busy={busy} setAsking={setAsking} send={send} /> : undefined}
          />
          {problem && problem.id === c.id ? (
            <span className="s1-vw-red" role="alert">
              {problem.text}
            </span>
          ) : null}
        </span>
      ))}
      {asking ? (
        <ResolveDialog
          title={resolutionName(asking.resolution, open.find((c) => c.id === asking.id)?.category)}
          pending={busy === asking.id}
          onCancel={() => setAsking(null)}
          onSave={(reason) => send(asking.id, asking.resolution, reason)}
        />
      ) : null}
    </span>
  );
}

/** The buttons that close a possible duplicate or overlap, or the line that says how it was closed. */
function ResolveActions({
  c,
  busy,
  setAsking,
  send,
}: {
  c: QualityCheck;
  busy: string | null;
  setAsking: (v: { id: string; resolution: Exclude<QualityResolution, "reopen"> }) => void;
  send: (id: string, resolution: QualityResolution, reason?: string) => void;
}) {
  if (c.resolved) {
    return (
      <>
        <span className="s1-muted s1-fl__resolved" title={c.resolved.reason}>
          {resolutionName(c.resolved.resolution, c.category)} · {c.resolved.by} · {formatSavedAt(c.resolved.at)} · {c.resolved.reason}
        </span>
        <button className="s1-button s1-button--compact" type="button" disabled={busy === c.id} onClick={() => send(c.id!, "reopen")}>
          Reopen
        </button>
      </>
    );
  }
  return (
    <>
      {(Object.keys(RESOLUTION_NAME) as (keyof typeof RESOLUTION_NAME)[]).map((resolution) => (
        <button key={resolution} className="s1-button s1-button--compact" type="button" disabled={busy === c.id} onClick={() => setAsking({ id: c.id!, resolution })}>
          {resolutionName(resolution, c.category)}
        </button>
      ))}
    </>
  );
}

/** The reason a resolution needs (the server refuses one without it). */
function ResolveDialog({ title, pending, onCancel, onSave }: { title: string; pending: boolean; onCancel: () => void; onSave: (reason: string) => void }) {
  const [reason, setReason] = useState("");
  return (
    <Dialog title={title} onClose={onCancel} closeDisabled={pending}>
      <form
        className="s1-req-add__form"
        onSubmit={(e) => {
          e.preventDefault();
          if (reason.trim() && !pending) onSave(reason.trim());
        }}
      >
        <label className="s1-modal__field">
          <span>Reason</span>
          <input className="s1-input" value={reason} maxLength={2000} autoFocus onChange={(e) => setReason(e.target.value)} />
        </label>
        <div className="s1-modal__actions">
          <button className="s1-button" type="button" disabled={pending} onClick={onCancel}>
            Cancel
          </button>
          <button className="s1-button s1-button--pri" type="submit" disabled={!reason.trim() || pending}>
            {title}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/** A short line per document for the Evidence screen's Issue column. */
export function qualityIssueLines(
  checks: QualityCheck[] | undefined,
  documentId: string,
  fileName: (id: string) => string
): string[] {
  const lines: string[] = [];
  for (const c of checks ?? []) {
    if (!c.documents.includes(documentId)) continue;
    const others = c.documents.filter((d) => d !== documentId).map(fileName);
    if (c.check === "Q-003") lines.push(others.length ? `Possible duplicate of ${others.join(", ")}` : "Possible duplicate");
    else if (c.check === "Q-004")
      lines.push(
        others.length
          ? `Overlaps ${others.join(", ")} (${String(c.detail.overlap_days)} days)`
          : `Records overlap (${String(c.detail.overlap_days)} days)`
      );
    // Q-005 also reports records wholly outside the period: the row's own outside-period marker says that.
    else if (c.check === "Q-005" && !c.trigger.startsWith("outside_")) lines.push("Crosses the reporting period");
  }
  return Array.from(new Set(lines));
}

/** The red dot for a record with no accepted service period (the server's `date_missing`). */
export function DateMissingDot({ missing }: { missing: boolean | undefined }) {
  if (!missing) return null;
  return <StateIndicator dimension="readiness" value="blocking" label="No service period: check the bill's dates" />;
}

/** A record's own duplicate and overlap flags: the short label and the other record's document; the server's sentence behind Details. */
export function RecordQualityFlags({ flags, onOpenDocument }: { flags: RecordQualityFlag[] | undefined; onOpenDocument?: (documentId: string) => void }) {
  const open = (flags ?? []).filter((f) => f.open !== false);
  if (!open.length) return null;
  return (
    <>
      {open.map((f) => (
        <RecordFlag key={`${f.finding_id}:${f.other_record_key ?? ""}`} flag={f} onOpenDocument={onOpenDocument} />
      ))}
    </>
  );
}

function RecordFlag({ flag: f, onOpenDocument }: { flag: RecordQualityFlag; onOpenDocument?: (documentId: string) => void }) {
  const [shown, setShown] = useState(false);
  const link =
    onOpenDocument && f.other_document_id && f.other_label ? (
      <button className="s1-linklike" type="button" title={f.other_label} onClick={() => onOpenDocument(f.other_document_id!)}>
        {f.other_label}
      </button>
    ) : null;
  return (
    <span className="s1-sch-row__flag s1-qc__recordflag">
      {f.title ? f.title : f.reason}
      {link ? <> {link}</> : null}
      {f.title ? (
        <>
          {" "}
          <button className="s1-linklike s1-linklike--quiet" type="button" aria-label={`Details: ${f.title}`} aria-expanded={shown} onClick={() => setShown((v) => !v)}>
            Details
          </button>
          {shown ? <span className="s1-fl__message"> {f.reason}</span> : null}
        </>
      ) : null}
    </span>
  );
}
