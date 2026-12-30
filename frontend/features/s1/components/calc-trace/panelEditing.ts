"use client";

import { createContext } from "react";

import type { TraceSource } from "../../types/verificationResults";

/**
 * How the values of a panel are changed (Claire, 28 Dec; stationary combustion only).
 * "menu": Edit, Reject and Revert in the "⋯" menu, as on every other panel. "records": the same without Reject
 * (stationary Step 1). "click": from Step 2 on, the value itself opens its field; the menu keeps what is left, Accept
 * suggestion and Revert.
 */
export const EditModeContext = createContext<"menu" | "records" | "click">("menu");

/** Shows a value's source in the page's Source box; null empties it. No provider: the source opens beside its value. */
export const SourceBoxContext = createContext<((source: TraceSource | null) => void) | null>(null);

/** The value drawn inside is the button that opens its own field. */
export interface ValueEdit {
  label: string;
  editing: boolean;
  open: () => void;
  /** Takes the button itself, so the keyboard goes back to it when the field closes. */
  attach: (button: HTMLButtonElement | null) => void;
}
export const ValueEditContext = createContext<ValueEdit | null>(null);
