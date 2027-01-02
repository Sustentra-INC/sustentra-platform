"use client";

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { portalRoot } from "./portalRoot";

/**
 * A popover anchored to the button that opened it (W-07's Save to / Replace, W-09's notes): it
 * stays on screen, Escape or a click outside closes it, and focus returns to the button.
 */
export function AnchoredPopover({
  anchor,
  label,
  onClose,
  className,
  focusSelector = '[aria-checked="true"], input, button',
  children,
}: {
  anchor: HTMLElement;
  label: string;
  onClose: () => void;
  /** Added to the dropdown panel's class: the popover's own width and layout. */
  className: string;
  /** What takes focus when it opens: the first match. */
  focusSelector?: string;
  children: ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<{ top: number; left: number } | null>(null);
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });
  useLayoutEffect(() => {
    const measure = () => {
      const a = anchor.getBoundingClientRect();
      const width = box.current?.offsetWidth ?? 0;
      const height = box.current?.offsetHeight ?? 0;
      const left = Math.max(8, Math.min(a.right - width, window.innerWidth - width - 8));
      // Under the button; above it when there is no room; else as low as still fits on screen.
      const below = a.bottom + 4;
      const above = a.top - height - 4;
      const top = below + height <= window.innerHeight ? below : above > 0 ? above : Math.max(8, window.innerHeight - height - 8);
      setPlace({ top, left });
    };
    measure();
    // A popover whose content grows (a note added) is placed again.
    const grow = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    if (box.current) grow?.observe(box.current);
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      grow?.disconnect();
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [anchor]);
  useEffect(() => {
    box.current?.querySelector<HTMLElement>(focusSelector)?.focus();
    const onDown = (e: PointerEvent) => {
      // A menu a field inside the popover opened (a Dropdown's list) is drawn outside it: choosing there keeps the popover open.
      if ((e.target as Element).closest?.('[role="listbox"]')) return;
      // The page itself stands in when there is no button: every press outside the window closes it then.
      const onAnchor = anchor !== document.body && anchor.contains(e.target as Node);
      if (!box.current?.contains(e.target as Node) && !onAnchor) close.current();
    };
    document.addEventListener("pointerdown", onDown);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      if (anchor.isConnected) anchor.focus();
    };
    // Focus moves in once, when it opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [anchor]);
  return createPortal(
    <div
      ref={box}
      className={`s1-dd__panel ${className}`}
      role="dialog"
      aria-label={label}
      style={{ top: place?.top ?? -9999, left: place?.left ?? -9999 }}
      onKeyDown={(e) => {
        // A dropdown inside that takes Escape to close its own menu marks it: the popover stays.
        if (e.key === "Escape" && !e.defaultPrevented) {
          e.stopPropagation();
          close.current();
        }
      }}
    >
      {children}
    </div>,
    portalRoot()
  );
}
