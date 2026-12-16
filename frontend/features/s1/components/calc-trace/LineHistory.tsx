"use client";

import { useEffect, useState } from "react";

import { getLineHistory, type LineHistoryEntry } from "../../api/calcTrace";

// PLACEHOLDER — Debo replaces with Claire's design. It only wires GET .../calculation-lines/{line_key}/history:
// a plain list of who did what and when, newest first. No design decisions here.

type State = { status: "loading" } | { status: "error" } | { status: "ready"; entries: LineHistoryEntry[] };

const shown = (value: number | string | null, unit: string | null) => (value === null || value === undefined ? "none" : `${value}${unit ? ` ${unit}` : ""}`);

/** `version` changes when a decision is saved (the trace is fetched again), so an open list stays current. */
export function LineHistory({ engagementId, lineKey, version }: { engagementId: string; lineKey: string; version: unknown }) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<State>({ status: "loading" });

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    getLineHistory(engagementId, lineKey)
      .then((res) => {
        if (!cancelled) setState({ status: "ready", entries: Array.isArray(res?.history) ? res.history : [] });
      })
      .catch(() => {
        if (!cancelled) setState({ status: "error" });
      });
    return () => {
      cancelled = true;
    };
  }, [open, engagementId, lineKey, version]);

  return (
    <div className="s1-sp-history">
      <button className="s1-button" type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        History
      </button>
      {open ? (
        state.status === "loading" ? (
          <p role="status">Loading history…</p>
        ) : state.status === "error" ? (
          <p role="alert">The history could not be loaded.</p>
        ) : state.entries.length === 0 ? (
          <p>No decisions have been made on this line yet.</p>
        ) : (
          <ul aria-label="History">
            {state.entries.map((e) => (
              <li key={`${e.target}|${e.id}|${e.side ?? ""}|${e.seq}`}>
                {e.at} · {e.by} · {e.action} · {e.id}
                {e.side ? ` (${e.side})` : ""}: {shown(e.old_value, e.old_unit)} → {shown(e.new_value, e.new_unit)}
                {e.reason ? ` · ${e.reason}` : ""}
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  );
}
