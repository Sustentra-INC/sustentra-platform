"use client";

import { Component, useState, type ReactNode } from "react";

import { WorkbookReaderProvider } from "./CompanyWorkbook";
import { EditModeContext } from "./panelEditing";
import { TraceActionsProvider, useTraceDecisions } from "./TraceActions";
import { StationaryTrace, type StationaryExtras } from "./StationaryTrace";
import { TracePanel, type ReportedFigures } from "./TracePanel";
import { useLineTrace } from "./useLineTrace";

const ERROR_TEXT = "The step-by-step trace could not be loaded. The line's summary figures are shown instead.";

/** A trace that cannot be drawn falls back to the summary panel; it never takes the page down. */
class Boundary extends Component<{ fallback: ReactNode; children: ReactNode; resetKey: unknown }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidUpdate(prev: { resetKey: unknown }) {
    // A newly fetched trace gets its own chance to draw.
    if (this.state.failed && prev.resetKey !== this.props.resetKey) this.setState({ failed: false });
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

/**
 * Draws a line's trace when the backend has one. While it loads, and when there is none, the `fallback`
 * (the summary panel); when the fetch fails, an error here plus the `fallback`.
 */
export function TraceSection({
  engagementId,
  lineKey,
  version,
  revision = 0,
  fallback,
  onOpenDocument,
  onDecided,
  canDecide = true,
  stationary,
  reported,
}: {
  /** Any other line: what its row reports, for the panel's last line. */
  reported?: ReportedFigures;
  /** A stationary line is drawn in Claire's layout; `name` is what its sign-off and notes name. */
  stationary?: StationaryExtras;
  /** False for a read-only role (provider_admin): no action is drawn; the 403 handling stays as a fallback. */
  canDecide?: boolean;
  engagementId?: string;
  lineKey: string;
  /** Changes when the line's figures change, so the trace is fetched again. */
  version: string;
  /** Goes up when a record behind the line may have changed with the same figures (its date, say): fetched again too. */
  revision?: number;
  fallback: ReactNode;
  onOpenDocument?: (documentId: string, valueId?: string) => void;
  /** Called after a decision is saved (or refused as out of date): the caller fetches the recalculation again. */
  onDecided?: () => void;
}) {
  // A decision refetches this trace here and, through `onDecided`, the recalculation the totals come from.
  const [reload, setReload] = useState(0);
  const { actions, notice, clearNotice } = useTraceDecisions(engagementId ?? "", lineKey, () => {
    setReload((n) => n + 1);
    onDecided?.();
  });
  const state = useLineTrace(engagementId, lineKey, version, reload + revision);
  const mayAct = Boolean(engagementId) && actions.canAct && canDecide;
  // Stationary: Read workbook stays on the panel whatever shows, the working or the line's summary (PRO-162).
  const drawn = (content: ReactNode) =>
    stationary ? (
      <TraceActionsProvider value={{ ...actions, canAct: mayAct }}>
        <WorkbookReaderProvider>
          <EditModeContext.Provider value="records">
            {noticeLine}
            {content}
          </EditModeContext.Provider>
        </WorkbookReaderProvider>
      </TraceActionsProvider>
    ) : (
      <>{content}</>
    );
  const noticeLine = notice ? (
    <p className={notice.kind === "conflict" ? "s1-cp-note" : "s1-cp-error"} role={notice.kind === "conflict" ? "status" : "alert"}>
      {notice.text}{" "}
      <button type="button" className="s1-linklike" onClick={clearNotice}>
        Dismiss
      </button>
    </p>
  ) : null;
  const failed = (
    <>
      <p className="s1-cp-error" role="alert">
        {stationary ? "The step-by-step calculation could not be loaded. The line's summary figures are shown instead." : ERROR_TEXT}
      </p>
      {fallback}
    </>
  );
  // While the trace loads, the summary panel shows, so the numbers are never missing.
  if (state.status === "error") return drawn(failed);
  if (state.status === "ready")
    return drawn(
      <Boundary key={version} resetKey={state.trace} fallback={failed}>
        {stationary ? null : noticeLine}
        <TraceActionsProvider value={{ ...actions, canAct: mayAct }}>
          {stationary ? (
            <StationaryTrace key={lineKey} trace={state.trace} decisions={state.decisions} lineKey={lineKey} extras={stationary} onOpenDocument={onOpenDocument} engagementId={engagementId} />
          ) : (
            <TracePanel trace={state.trace} decisions={state.decisions} reported={reported} onOpenDocument={onOpenDocument} />
          )}
          {/* A line held for its source choice has no working of its own: its summary figures stay under the choice. */}
          {!stationary && !state.trace.steps?.length && state.trace.choices?.some((c) => c.id === "ef_source") ? fallback : null}
        </TraceActionsProvider>
      </Boundary>
    );
  return drawn(fallback);
}
