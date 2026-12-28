"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { Dialog } from "../components/Dialog";
import { TYPE_AGAIN } from "./afterLeaving";

/** What the open document says before it goes away. */
export interface LeaveGuard {
  /** Asked before leaving: false keeps the document open (something typed is not saved, and the reviewer stays). */
  ask: () => Promise<boolean>;
  /** Something typed is not saved yet. */
  unsaved: () => boolean;
}

/** `isOpen`: whether the review is still on the screen, for the answer to something sent from it. */
type TypedChildren = (onTyped: (typed: boolean) => void, isOpen: () => boolean) => ReactNode;

/** Tells the review whether a form holds something typed that is not saved. */
export function useTyped(id: string, typed: boolean, report?: (id: string, typed: boolean) => void) {
  useEffect(() => {
    if (!typed || !report) return;
    report(id, true);
    return () => report(id, false);
  }, [id, typed, report]);
}

/** Asks the reviewer whether to leave with something typed that is not saved. */
export function UnsavedDialog({ why, onAnswer }: { why: string; onAnswer: (leave: boolean) => void }) {
  return (
    <Dialog title="Your changes aren't saved" onClose={() => onAnswer(false)}>
      <p className="s1-modal__note">{why}</p>
      <div className="s1-modal__actions">
        <button className="s1-button" type="button" onClick={() => onAnswer(false)}>
          Go back
        </button>
        <button className="s1-button" type="button" onClick={() => onAnswer(true)}>
          Close without saving
        </button>
      </div>
    </Dialog>
  );
}

/**
 * The review of values one by one, whose forms (a correction, a reason, an added value) save only when the reviewer says
 * so: while one holds something typed, leaving asks first. `onLost`: it went away all the same (Back in the browser).
 */
export function TypedGuard({ onGuard, onLost, children }: {
  onGuard: (guard: LeaveGuard | null) => void;
  onLost?: (message: string) => void;
  children: TypedChildren;
}) {
  const typed = useRef(false);
  const open = useRef(false);
  const lost = useRef(onLost);
  const [leaving, setLeaving] = useState<{ answer: (leave: boolean) => void } | null>(null);
  useEffect(() => {
    lost.current = onLost;
  });
  useEffect(() => {
    onGuard({
      ask: () => (typed.current ? new Promise<boolean>((resolve) => setLeaving({ answer: resolve })) : Promise.resolve(true)),
      unsaved: () => typed.current,
    });
    return () => onGuard(null);
  }, [onGuard]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (typed.current) e.preventDefault();
    };
    open.current = true;
    window.addEventListener("beforeunload", warn);
    return () => {
      open.current = false;
      window.removeEventListener("beforeunload", warn);
      if (typed.current) lost.current?.(TYPE_AGAIN);
    };
  }, []);
  const onTyped = useCallback((now: boolean) => {
    typed.current = now;
  }, []);
  const isOpen = useCallback(() => open.current, []);
  return (
    <>
      <Draw onTyped={onTyped} isOpen={isOpen}>{children}</Draw>
      {leaving ? (
        <UnsavedDialog
          why="Save what you typed, or close without it."
          onAnswer={(leave) => {
            if (leave) typed.current = false;
            leaving.answer(leave);
            setLeaving(null);
          }}
        />
      ) : null}
    </>
  );
}

function Draw({ onTyped, isOpen, children }: { onTyped: (typed: boolean) => void; isOpen: () => boolean; children: TypedChildren }) {
  return children(onTyped, isOpen);
}
