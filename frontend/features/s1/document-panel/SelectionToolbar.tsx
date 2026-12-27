"use client";

import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { portalRoot } from "../components/portalRoot";
import { HAS_UNIT, partLabel, type RecordForm } from "./recordForm";
import type { RecordFields } from "./recordClient";
import { addable, type DocumentSelection, type SelectionTarget } from "./selection";

interface Item {
  key: string;
  label: string;
  /** A pair fills its number and its unit separately. */
  pair: boolean;
  target: SelectionTarget;
}

/** What the toolbar offers for the record as it is (sheet, rows 33 to 39). */
export function toolbarItems(form: RecordForm, fields: RecordFields): { replace: Item[]; add: Item[]; references: Item[] } {
  const replace = (field: string, pair: boolean): Item => ({ key: field, label: partLabel(field, form, fields), pair, target: { do: "replace", field } });
  return {
    replace: [
      ...(fields.level2 ? [replace("fuel", false)] : []),
      replace("period", false),
      replace("quantity", true),
      ...(form.second ? [replace("quantity_second", true)] : []),
      ...form.others.map((o) => replace(`other:${o.id}`, HAS_UNIT.has(o.type))),
    ],
    add: addable(fields.add_a_value, form).map((o) => ({ key: `add:${o.type}`, label: o.label, pair: o.has_unit, target: { do: "add", type: o.type } })),
    references: form.references.filter((r) => r.label.trim()).map((r) => replace(`ref:${r.id}`, false)),
  };
}

/**
 * The toolbar over selected text: Record and Reference information, each opening a menu of what the selection can fill.
 * It opens on hover, click or the keyboard (arrow keys move, Right opens a pair's Number and Unit, Escape goes back).
 */
export function SelectionToolbar({
  selection,
  form,
  fields,
  onPick,
  onClose,
}: {
  selection: DocumentSelection;
  form: RecordForm;
  fields: RecordFields;
  onPick: (target: SelectionTarget) => void;
  onClose: () => void;
}) {
  const bar = useRef<HTMLDivElement>(null);
  const [menu, setMenu] = useState<"record" | "reference" | null>(null);
  const [pair, setPair] = useState<string | null>(null);
  const [place, setPlace] = useState<{ left: number; top: number } | null>(null);
  const items = toolbarItems(form, fields);

  // Under the selection, kept on the screen, and with it when the document scrolls.
  useLayoutEffect(() => {
    const measure = () => {
      const at = selection.rect();
      if (!at) return;
      const { offsetWidth: width = 0, offsetHeight: height = 0 } = bar.current ?? {};
      const below = at.bottom + 6;
      setPlace({
        left: Math.max(8, Math.min(at.left, window.innerWidth - width - 8)),
        top: below + height <= window.innerHeight ? below : Math.max(8, at.top - height - 6),
      });
    };
    measure();
    window.addEventListener("scroll", measure, true);
    window.addEventListener("resize", measure);
    return () => {
      window.removeEventListener("scroll", measure, true);
      window.removeEventListener("resize", measure);
    };
  }, [selection]);

  useEffect(() => {
    // Tab goes from the document into the toolbar; Escape puts it away before it closes the panel.
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      } else if (e.key === "Tab" && !e.shiftKey && !bar.current?.contains(document.activeElement)) {
        e.preventDefault();
        bar.current?.querySelector<HTMLElement>("[data-top]")?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  const focusFirst = (selector: string) => window.requestAnimationFrame(() => bar.current?.querySelector<HTMLElement>(selector)?.focus());

  function open(which: "record" | "reference", focus = false) {
    setMenu(which);
    setPair(null);
    if (focus) focusFirst(`[data-menu="${which}"] [data-item]`);
  }

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    const here = document.activeElement as HTMLElement | null;
    if (!here || !bar.current?.contains(here)) return;
    const move = (selector: string, by: number) => {
      const all = Array.from(bar.current!.querySelectorAll<HTMLElement>(selector));
      all[(all.indexOf(here) + by + all.length) % all.length]?.focus();
    };
    const top = here.dataset.top as "record" | "reference" | undefined;
    const part = here.dataset.part;
    const arrow = e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0;
    const press = e.key === "Enter" || e.key === " ";
    const toPair = () => {
      bar.current?.querySelector<HTMLElement>(`[data-item="${CSS.escape(pair ?? "")}"]`)?.focus();
      setPair(null);
    };
    if (e.key === "Tab") {
      onClose();
      return;
    }
    if (e.key === "Escape" && !top) {
      // One level back; the listener above closes the toolbar only from its top.
      e.preventDefault();
      e.nativeEvent.stopImmediatePropagation();
      if (part) toPair();
      else {
        bar.current.querySelector<HTMLElement>(`[data-top="${menu}"]`)?.focus();
        setMenu(null);
      }
    } else if (top && (e.key === "ArrowRight" || e.key === "ArrowLeft")) {
      e.preventDefault();
      move("[data-top]", 1);
      setMenu(null);
    } else if (top && (arrow === 1 || press)) {
      e.preventDefault();
      open(top, true);
    } else if (part && arrow) {
      e.preventDefault();
      move("[data-part]", 1);
    } else if (part && e.key === "ArrowLeft") {
      e.preventDefault();
      toPair();
    } else if (!top && !part && arrow) {
      e.preventDefault();
      setPair(null);
      move(`[data-menu="${menu}"] [data-item]`, arrow);
    } else if (!top && !part && here.getAttribute("aria-haspopup") && (press || e.key === "ArrowRight")) {
      e.preventDefault();
      setPair(here.dataset.item ?? null);
      focusFirst("[data-part]");
    }
  }

  const entry = (item: Item): ReactNode => (
    <div key={item.key} className="s1-dp-sel__row" onMouseEnter={() => setPair(item.pair ? item.key : null)}>
      <button
        type="button"
        role="menuitem"
        tabIndex={-1}
        className="s1-dp-sel__item"
        data-item={item.key}
        aria-haspopup={item.pair ? "menu" : undefined}
        aria-expanded={item.pair ? pair === item.key : undefined}
        onClick={() => (item.pair ? setPair(item.key) : onPick(item.target))}
      >
        <span>{item.label}</span>
        {item.pair ? <span aria-hidden>▸</span> : null}
      </button>
      {item.pair && pair === item.key && item.target.do !== "new_reference" ? (
        <div className="s1-dp-sel__sub" role="menu" aria-label={item.label}>
          {(["number", "unit"] as const).map((part) => (
            <button key={part} type="button" role="menuitem" tabIndex={-1} className="s1-dp-sel__item" data-part={part} onClick={() => onPick({ ...item.target, part } as SelectionTarget)}>
              {part === "number" ? "Number" : "Unit"}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
  const group = (label: string, list: ReactNode[]) =>
    list.length ? (
      <div role="group" aria-label={label}>
        <span className="s1-dp-sel__group" aria-hidden>{label}</span>
        {list}
      </div>
    ) : null;
  const top = (which: "record" | "reference", label: string, children: ReactNode) => (
    <div className="s1-dp-sel__top" onMouseEnter={() => open(which)}>
      <button
        type="button"
        role="menuitem"
        className="s1-dp-sel__item"
        data-top={which}
        tabIndex={which === "record" ? 0 : -1}
        aria-haspopup="menu"
        aria-expanded={menu === which}
        onClick={(e) => open(which, e.detail === 0)}
      >
        <span aria-hidden className={`s1-dp-sel__key s1-dp-sel__key--${which}`} />
        <span>{label}</span>
        <span aria-hidden>▸</span>
      </button>
      {menu === which ? (
        <div className="s1-dp-sel__menu" role="menu" aria-label={label} data-menu={which}>
          {children}
        </div>
      ) : null}
    </div>
  );

  return createPortal(
    <div
      ref={bar}
      className="s1-dp-sel"
      role="menubar"
      aria-label="Selected text"
      style={{ left: place?.left ?? -9999, top: place?.top ?? -9999 }}
      onMouseDown={(e) => e.preventDefault() /* the selection stays */}
      onKeyDown={onKeyDown}
    >
      {top("record", "Record", <>{group("Replace", items.replace.map(entry))}{group("Add", items.add.map(entry))}</>)}
      {top(
        "reference",
        "Reference information",
        <>
          {group("Replace", items.references.map(entry))}
          {group("Add", [entry({ key: "new", label: "New pair", pair: false, target: { do: "new_reference" } })])}
        </>
      )}
    </div>,
    portalRoot()
  );
}
