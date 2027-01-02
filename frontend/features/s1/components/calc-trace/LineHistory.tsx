"use client";

import { useEffect, useState } from "react";

import { getLineHistory, type LineHistoryEntry, type LineTrace } from "../../api/calcTrace";
import { formatSavedAt } from "../../utils/formatSavedAt";
import { asShown, plainNumber, prettyUnit } from "./format";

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

/** A choice the line no longer has is called by what its id decides. */
const CHOICE_KIND: Record<string, string> = {
  method: "Calculation method",
  equation: "Equation",
  ef_source: "Emission factor source",
  gwp_set: "GWP set",
  hhv_source: "Heat content source",
  unit_conversion: "Unit conversion",
};
const tagOf = (id: string) => /#[^/]*/.exec(id)?.[0] ?? "";
const words = (slug: string) => slug.split("-").map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(" ");

/** About the whole line, not one of its parts (``is_parts_own`` in the backend's calc_trace/parts.py). */
const isWhole = (id: string) => ["share", "grid_region", "ef_source", "gwp_set"].includes(id.split("/")[0]) || (id.startsWith("gwp.") && !id.includes("#"));

/**
 * " (ccf)" where the line has several parts: what the part's Step 1 and Step 2 headings add, else the unit (and the fuel,
 * where the parts differ in fuel) its boxes are named with. "" on a line of one part.
 */
function partOf(id: string, trace: LineTrace): string {
  if (isWhole(id)) return "";
  const tags = [...new Set([...Object.keys(trace.inputs ?? {}), ...(trace.choices ?? []).map((c) => c.id)].map(tagOf).filter(Boolean))];
  const tag = tagOf(id);
  const blocks = (trace.steps ?? []).flatMap((s) => s.blocks ?? []);
  const headed = (t: string) =>
    [trace.inputs?.[`activity.total${t}`]?.label, blocks.find((b) => b.id === `activity${t}`)?.label, blocks.find((b) => b.id === `conversion${t}`)?.label]
      .map((label) => /\(([^()]*)\)$/.exec(label ?? "")?.[1])
      .find(Boolean);
  if (!tag) {
    // The first part of a line of several is the one whose names carry no tag.
    const first = headed("");
    return tags.length && first ? ` (${first})` : "";
  }
  const [fuel, unit] = [tag.slice(1, tag.lastIndexOf(".")), tag.slice(tag.lastIndexOf(".") + 1)];
  const fuels = new Set([...tags, tag].map((t) => t.slice(1, t.lastIndexOf("."))));
  return ` (${headed(tag) ?? (fuels.size > 1 ? `${words(fuel)}, ${unit}` : unit)})`;
}

/** What the panel calls what was decided. */
function nameOf(e: LineHistoryEntry, trace: LineTrace): string {
  const company = e.target === "company" || e.side === "company" ? " (company)" : "";
  if (e.target === "choice") {
    const label = trace.choices?.find((c) => c.id === e.id)?.label ?? CHOICE_KIND[e.id.split(/[#:]/)[0]] ?? "Calculation choice";
    return `${label}${partOf(e.id, trace)}`;
  }
  if (e.target === "company") return `${trace.company_values?.find((v) => v.id === e.id)?.label ?? "Company figure"}${company}`;
  const [head, ...rest] = e.id.split("/");
  const rowId = rest.join("/");
  const base = head.split("#")[0];
  const inputs = Object.values(trace.inputs ?? {});
  const holder = rowId ? inputs.find((i) => i.id.split("#")[0] === base && i.rows?.some((r) => r.id === rowId)) : undefined;
  const row = holder?.rows?.find((r) => r.id === rowId);
  const found = (holder ?? trace.inputs?.[head] ?? trace.inputs?.[base])?.label ?? KIND[base] ?? KIND[base.split(".")[0]] ?? "Input";
  const part = partOf(holder?.id ?? head, trace);
  // "Activity data (ccf)" already says its part.
  const label = found.endsWith(part) ? found : `${found}${part}`;
  if (e.side === "operator") return row ? `Operator of ${[row.period, row.label].filter(Boolean).join(" · ")}${part}` : `Operator of ${label}`;
  return row ? `${label} · ${row.label}` : `${label}${company}`;
}

/** A value as the panel prints it: a chosen option by its name, a GWP with no unit. */
function shown(e: LineHistoryEntry, value: number | string | null, unit: string | null, trace: LineTrace): string {
  if (value === null || value === undefined) return "none";
  if (value === "follow_scope") return "Methodology review"; // the line follows what is accepted there
  if (e.target === "choice") return trace.choices?.find((c) => c.id === e.id)?.options.find((o) => o.id === value)?.label ?? String(value);
  const [number, own] = e.side === "company" || e.target === "company" ? [value, unit] : asShown(trace, e.id, value, unit);
  const figure = typeof number === "number" ? plainNumber(Number(number.toPrecision(12))) : number; // 1.05, not 1.0499999999999998
  return `${figure}${own && !e.id.startsWith("gwp.") ? ` ${prettyUnit(own)}` : ""}`;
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
