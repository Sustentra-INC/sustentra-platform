"use client";

import { useEffect, useState } from "react";

import { getLineHistory, type LineHistoryEntry, type LineTrace } from "../../api/calcTrace";
import { formatSavedAt } from "../../utils/formatSavedAt";
import { prettyUnit } from "./format";

// PLACEHOLDER — Debo replaces with Claire's design. It only wires GET .../calculation-lines/{line_key}/history:
// a plain list of who did what and when, newest first. No design decisions here.

type State = { status: "loading" } | { status: "error" } | { status: "ready"; entries: LineHistoryEntry[] };

const ACTION_WORD: Record<string, string> = { accept: "Accepted", edit: "Edited", reject: "Rejected", revert: "Reverted" };
/** An input the line no longer has is called by its kind; its id is never shown. */
const KIND: Record<string, string> = {
  "activity.total": "Activity data",
  ef: "Emission factor",
  ef2: "Emission factor",
  gwp: "Global warming potential",
  share: "Consolidated share",
  unit_conversion: "Unit conversion",
};

/** What the panel calls what was decided. */
function nameOf(e: LineHistoryEntry, trace: LineTrace): string {
  const company = e.target === "company" || e.side === "company" ? " (company)" : "";
  if (e.target === "choice") return trace.choices?.find((c) => c.id === e.id)?.label ?? "Calculation choice";
  if (e.target === "company") return `${trace.company_values?.find((v) => v.id === e.id)?.label ?? "Company figure"}${company}`;
  const [head, ...rest] = e.id.split("/");
  const rowId = rest.join("/");
  const base = head.split("#")[0];
  const inputs = Object.values(trace.inputs ?? {});
  const holder = rowId ? inputs.find((i) => i.id.split("#")[0] === base && i.rows?.some((r) => r.id === rowId)) : undefined;
  const row = holder?.rows?.find((r) => r.id === rowId);
  const label = (holder ?? trace.inputs?.[head] ?? trace.inputs?.[base])?.label ?? KIND[base] ?? KIND[base.split(".")[0]] ?? "Input";
  if (e.side === "operator") return row ? `Operator of ${[row.period, row.label].filter(Boolean).join(" · ")}` : `Operator of ${label}`;
  return row ? `${label} · ${row.label}` : `${label}${company}`;
}

/** A value as the panel prints it: a chosen option by its name, a GWP with no unit. */
function shown(e: LineHistoryEntry, value: number | string | null, unit: string | null, trace: LineTrace): string {
  if (value === null || value === undefined) return "none";
  if (e.target === "choice") return trace.choices?.find((c) => c.id === e.id)?.options.find((o) => o.id === value)?.label ?? "—";
  return `${value}${unit && !e.id.startsWith("gwp.") ? ` ${prettyUnit(unit)}` : ""}`;
}

/** `version` changes when a decision is saved (the trace is fetched again), so an open list stays current. */
export function LineHistory({ engagementId, lineKey, version, trace }: { engagementId: string; lineKey: string; version: unknown; trace: LineTrace }) {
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
    <div>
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
                {formatSavedAt(e.at)} · {e.by} · {ACTION_WORD[e.action] ?? e.action} · {nameOf(e, trace)}: {shown(e, e.old_value, e.old_unit, trace)} → {shown(e, e.new_value, e.new_unit, trace)}
                {e.reason ? ` · ${e.reason}` : ""}
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  );
}
