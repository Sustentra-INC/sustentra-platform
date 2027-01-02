"use client";

import { useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { portalRoot } from "../portalRoot";

import type { TraceSourceRef } from "../../api/calcTrace";
import { EditModeContext, SourceBoxContext, ValueEditContext } from "./panelEditing";

/**
 * A dotted-underlined value that opens its source beside it (the same look and behaviour as the panel's
 * SourceNote). The trigger is a button, so Tab reaches it and Enter or Space opens it; Escape, a click
 * elsewhere or a scroll closes it. A source the trace does not carry says "Not available".
 *
 * On the stationary panel the page's Source box shows it instead. A value that can be changed by clicking it
 * (`ValueEditContext`) opens its field with the same click; where the box is not on screen beside that field, the pop-up
 * stands by the field until it closes, and never takes the keyboard from it.
 */

const GAP = 4;
/** Where the pop-up goes, in page px: under the field, over the value where there is no room, always inside the window. */
export function besideField(field: DOMRect, value: DOMRect, pop: { width: number; height: number }, view: { width: number; height: number }): { top: number; left: number } {
  const under = field.bottom + GAP;
  const over = value.top - GAP - pop.height;
  const top = under + pop.height <= view.height ? under : over >= 0 ? over : Math.max(0, view.height - pop.height);
  return { top, left: Math.max(GAP, Math.min(field.left, view.width - pop.width - GAP)) };
}

const REFERENCE_KIND = (citation: string): string => {
  if (/^GWP \(Global/i.test(citation)) return "GWP (Global-Warming-Potential) Values (August 2024)";
  if (/\bHub\b/i.test(citation)) return "2025 GHG Emission Factors Hub";
  if (/egrid/i.test(citation)) return "eGRID2023";
  if (/ipcc|\bAR[4-6]\b/i.test(citation)) return "IPCC assessment report";
  return "Reference entry";
};

/** A value accepted from a workbook that no longer counts says so beside it. */

function openable(source: TraceSourceRef | undefined): source is TraceSourceRef & { document_id: string } {
  return Boolean(source && (source.kind === "document" || source.kind === "workbook_cell") && source.document_id);
}

export function SourceBody({ source, side }: { source: TraceSourceRef | undefined; side: "company" | "recomputed" }) {
  if (!source) {
    return (
      <>
        <p className="s1-cp-pop__kind">{side === "company" ? "Company-reported" : "Recomputed"}</p>
        <p className="s1-muted">Source: Not available</p>
      </>
    );
  }
  switch (source.kind) {
    case "document":
      return (
        <>
          <p className="s1-cp-pop__kind">Document</p>
          <p>{source.file_name ?? source.document_id ?? "Not available"}</p>
          <p className="s1-muted">Page: {source.page ?? "Not available"}</p>
          {source.quote ? <p className="s1-muted">“{source.quote}”</p> : null}
        </>
      );
    case "workbook_cell":
      return (
        <>
          <p className="s1-cp-pop__kind">Company-prepared workbook · cell {source.cell ?? "Not available"}</p>
          <p>{source.file_name ?? "Not available"}</p>
          {source.sheet ? <p className="s1-muted">Sheet: {source.sheet}</p> : null}
          {source.quote ? <p className="s1-muted">“{source.quote}”</p> : null}
        </>
      );
    case "reference": {
      const citation = source.citation ?? source.dataset ?? "";
      return (
        <>
          <p className="s1-cp-pop__kind">{REFERENCE_KIND(citation)}</p>
          <p>Citation: {citation || "Not available"}</p>
        </>
      );
    }
    case "methodology":
      return (
        <>
          <p className="s1-cp-pop__kind">Methodology review</p>
          <p>{source.label ?? source.field ?? "Not available"}</p>
        </>
      );
    case "entered":
      return (
        <>
          <p className="s1-cp-pop__kind">Entered input</p>
          <p>Entered by {source.by ?? "Not available"}</p>
          {source.reason ? <p className="s1-muted">{source.reason}</p> : null}
        </>
      );
    case "derived":
      return (
        <>
          <p className="s1-cp-pop__kind">Derived</p>
          <p className="s1-muted">{source.from?.length ? `From ${source.from.length} value${source.from.length === 1 ? "" : "s"} on the line.` : "Calculated from other values."}</p>
        </>
      );
    default:
      return <p className="s1-muted">Source: Not available</p>;
  }
}

export function TraceSourceNote({
  label,
  source,
  side = "recomputed",
  onOpenDocument,
}: {
  label: string;
  source?: TraceSourceRef;
  /** Which row the value sits on; it names a source the trace does not carry. */
  side?: "company" | "recomputed";
  /** "Open in Supporting documents →" is shown for a document or workbook source when this is given. */
  onOpenDocument?: (documentId: string, valueId?: string) => void;
}) {
  const [at, setAt] = useState<{ top: number; left: number } | null>(null);
  const showInBox = useContext(SourceBoxContext);
  const stationary = useContext(EditModeContext) !== "menu";
  const edit = useContext(ValueEditContext);
  const button = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!at) return;
    const close = () => setAt(null);
    const onDown = (e: PointerEvent) => {
      const target = e.target as Node;
      if (!button.current?.contains(target) && !pop.current?.contains(target)) close();
    };
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape") return;
      close();
      button.current?.focus();
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("scroll", close, true);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", close, true);
    };
  }, [at]);

  const boxed = stationary && showInBox !== null;
  const [besideEdit, setBesideEdit] = useState(false);
  const editing = Boolean(edit?.editing) && besideEdit;
  const form = edit?.form;
  const isOpen = Boolean(edit?.editing);
  // The whole field is brought on screen (the focus only brings its first box), before the pop-up is placed by it.
  useEffect(() => {
    if (isOpen) form?.current?.scrollIntoView?.({ block: "nearest" });
  }, [isOpen, form]);
  // The pop-up follows its field: the panel scrolls under it, and what is typed stays. Not a layout effect: the field comes
  // after its value on the page, so its ref is not set yet when those run.
  useEffect(() => {
    if (!editing) return;
    const place = () => {
      const [field, box] = [form?.current, pop.current];
      if (!field || !box) return;
      const value = field.parentElement ?? field;
      const at = besideField(field.getBoundingClientRect(), value.getBoundingClientRect(), box.getBoundingClientRect(), { width: window.innerWidth, height: window.innerHeight });
      box.style.top = `${at.top + window.scrollY}px`;
      box.style.left = `${at.left + window.scrollX}px`;
    };
    place();
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
    const grown = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(place);
    if (form?.current) grown?.observe(form.current);
    return () => {
      window.removeEventListener("scroll", place, true);
      window.removeEventListener("resize", place);
      grown?.disconnect();
    };
  }, [editing, form]);

  function toggle() {
    const onScreen = boxed && showInBox({ kind: "trace", source, side, open: onOpenDocument && openable(source) ? () => onOpenDocument(source.document_id, source.candidate_id) : undefined, quiet: Boolean(edit) });
    if (edit) {
      setBesideEdit(!onScreen);
      return edit.open();
    }
    if (boxed) return;
    if (at) return setAt(null);
    const rect = button.current?.getBoundingClientRect();
    setAt({ top: rect ? rect.bottom + window.scrollY : 0, left: rect ? rect.left + window.scrollX : 0 });
  }

  return (
    <>
      <button ref={edit ? edit.attach : button} className="s1-cp-src" type="button" aria-expanded={edit ? edit.editing : boxed ? undefined : Boolean(at)} onClick={toggle}>
        {label}
      </button>
      {at || editing
        ? createPortal(
            <div
              ref={pop}
              className="s1-cp-pop"
              role={editing ? "note" : "dialog"}
              aria-label={`Source of ${label}`}
              style={at ? { top: at.top, left: at.left } : undefined}
              onMouseDown={editing ? (e) => e.preventDefault() : undefined}
            >
              <SourceBody source={source} side={side} />
              {onOpenDocument && openable(source) ? (
                <button
                  className="s1-linklike s1-cp-pop__open"
                  type="button"
                  onClick={() => {
                    setAt(null);
                    if (!editing) button.current?.focus(); // where the keyboard goes back to when the document closes
                    onOpenDocument(source.document_id, source.candidate_id);
                  }}
                >
                  Open in Supporting documents →
                </button>
              ) : null}
            </div>,
            portalRoot(),
          )
        : null}
    </>
  );
}

/** A value the line does not have yet, where it can be typed: the dash is the button that opens its field. */
export function EmptyValue({ children }: { children: ReactNode }) {
  const edit = useContext(ValueEditContext);
  const showInBox = useContext(SourceBoxContext);
  if (!edit) return <>{children}</>;
  const { attach, label, editing, open } = edit;
  return (
    <button ref={attach} className="s1-cp-src" type="button" aria-label={label} aria-expanded={editing} onClick={() => {
      showInBox?.(null); // it has no source: the one of the value looked at before is not its own
      open();
    }}>
      {children}
    </button>
  );
}
