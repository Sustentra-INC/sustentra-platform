"use client";

import { type KeyboardEvent, type ReactNode, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { portalRoot } from "./portalRoot";

import { IconMore } from "./icons";

export interface ActionMenuEntry {
  label: string;
  action: () => void;
  disabled?: boolean;
  /** Why the entry can't be used now. It stays in the menu (reachable by keyboard), reads as unavailable and does nothing
   *  when chosen. The sentence shows as its tooltip and as visible text in the menu, which the entry is described by;
   *  choosing it keeps the menu open, so it never closes without saying why. */
  unavailable?: string;
  danger?: boolean;
  /** Optional 16px icon shown to the left of the label. */
  icon?: ReactNode;
  /** Show a separator line before this item. */
  separator?: boolean;
}

/**
 * A row's "⋯" menu. It floats above the page (portaled into the app), so no card or
 * scrolling table can cut it off; near the bottom of the window it opens upwards.
 */
export function ActionMenu({
  label,
  entries,
  isOpen,
  onOpenChange,
  panelClassName,
}: {
  /** The trigger's accessible name, e.g. "Actions for kent_gas_sep_2025.pdf". */
  label: string;
  entries: ActionMenuEntry[];
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  /** An extra class on the floating panel, for one screen's own menu styling. */
  panelClassName?: string;
}) {
  const hintId = useId();
  // The open menu's id: the trigger points at it (aria-controls), so a dialog opened from an entry can find its way back.
  const menuId = `${hintId}-menu`;
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  // Where the floating menu opens: under the button, or above it near the bottom of the window.
  const [place, setPlace] = useState<{ top: number; left: number; up: boolean } | null>(null);

  useLayoutEffect(() => {
    if (!isOpen || !triggerRef.current) {
      setPlace(null);
      return;
    }
    const measure = () => {
      const box = triggerRef.current?.getBoundingClientRect();
      if (!box) return;
      const height = menuRef.current?.offsetHeight ?? 320;
      const width = menuRef.current?.offsetWidth ?? 250;
      const up = box.bottom + height + 8 > window.innerHeight && box.top - height - 8 > 0;
      // Too tall for either side: as low as it fits, so its last entry stays inside the window.
      const top = up ? box.top - height - 4 : Math.max(8, Math.min(box.bottom + 4, window.innerHeight - height - 8));
      setPlace({ top, left: Math.max(8, box.right - width), up });
    };
    measure();
    const frame = window.requestAnimationFrame(measure); // again once the menu has its size
    window.addEventListener("scroll", measure, true);
    window.addEventListener("resize", measure);
    return () => {
      window.cancelAnimationFrame(frame);
      window.removeEventListener("scroll", measure, true);
      window.removeEventListener("resize", measure);
    };
  }, [isOpen]);

  // Close on outside click
  useEffect(() => {
    if (!isOpen) return;
    function onDown(e: PointerEvent) {
      const t = e.target as Node;
      if (menuRef.current?.contains(t) || triggerRef.current?.contains(t)) return;
      onOpenChange(false);
    }
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [isOpen, onOpenChange]);

  // Keyboard: opening focuses the first item; arrows, Home and End move; Escape closes and returns to the button; Tab closes.
  useEffect(() => {
    if (isOpen && place) menuRef.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus();
  }, [isOpen, place === null]); // eslint-disable-line react-hooks/exhaustive-deps

  function onMenuKey(e: KeyboardEvent<HTMLDivElement>) {
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? []);
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    const go = (i: number) => {
      e.preventDefault();
      items[(i + items.length) % items.length]?.focus();
    };
    if (e.key === "ArrowDown") go(at + 1);
    else if (e.key === "ArrowUp") go(at - 1);
    else if (e.key === "Home") go(0);
    else if (e.key === "End") go(items.length - 1);
    else if (e.key === "Escape" || e.key === "Tab") {
      if (e.key === "Escape") e.preventDefault();
      onOpenChange(false);
      triggerRef.current?.focus();
    }
  }

  return (
    <div className="s1-menu">
      <button
        ref={triggerRef}
        className="s1-button s1-button--icon"
        type="button"
        aria-haspopup="menu"
        aria-expanded={isOpen}
        aria-controls={isOpen && place ? menuId : undefined}
        aria-label={label}
        onClick={() => onOpenChange(!isOpen)}
      >
        <IconMore size={18} aria-hidden />
      </button>
      {isOpen && place
        ? createPortal(
            <div
              className={`s1-menu__panel s1-menu__panel--float${panelClassName ? ` ${panelClassName}` : ""}`}
              role="menu"
              id={menuId}
              ref={menuRef}
              onKeyDown={onMenuKey}
              style={{ top: place.top, left: place.left, transformOrigin: place.up ? "bottom right" : "top right" }}
            >
              {entries.map((entry, index) => (
                <MenuEntry
                  key={entry.label}
                  entry={entry}
                  describedBy={entry.unavailable ? `${hintId}-${index}` : undefined}
                  onActivate={() => {
                    if (entry.unavailable) return; // stays open: the reason is on show under the entries
                    entry.action();
                    onOpenChange(false);
                  }}
                />
              ))}
              {entries.map((entry, index) =>
                entry.unavailable ? (
                  <p key={`hint-${entry.label}`} id={`${hintId}-${index}`} className="s1-menu__empty">
                    {entry.label}: {entry.unavailable}
                  </p>
                ) : null
              )}
            </div>,
            portalRoot()
          )
        : null}
    </div>
  );
}

function MenuEntry({
  entry,
  describedBy,
  onActivate,
}: {
  entry: ActionMenuEntry;
  describedBy?: string;
  onActivate: () => void;
}) {
  return (
    <>
      {entry.separator ? <hr className="s1-menu__sep" aria-hidden /> : null}
      <button
        className={`s1-menu__item${entry.danger ? " s1-menu__item--danger" : ""}${entry.unavailable ? " is-unavailable" : ""}`}
        type="button"
        role="menuitem"
        disabled={entry.disabled}
        aria-disabled={entry.unavailable ? true : undefined}
        title={entry.unavailable}
        aria-describedby={describedBy}
        onClick={onActivate}
      >
        {entry.icon ? <span className="s1-menu__item-icon" aria-hidden>{entry.icon}</span> : null}
        {entry.label}
      </button>
    </>
  );
}
