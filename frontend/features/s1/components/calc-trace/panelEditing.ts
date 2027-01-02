"use client";

import { createContext, type RefObject } from "react";

import type { TraceSource } from "../../types/verificationResults";

/**
 * How the values of a panel are changed (Claire, 28 Dec; stationary combustion only).
 * "menu": Edit, Reject and Revert in the "⋯" menu, as on every other panel. "records": the same without Reject
 * (stationary Step 1). "click": from Step 2 on, the value itself opens its field; the menu keeps what is left, Accept
 * suggestion and Revert.
 */
export const EditModeContext = createContext<"menu" | "records" | "click">("menu");

/**
 * Shows a value's source in the page's Source box; null empties it. No provider: the source opens beside its value.
 * True: the box is on screen now, so a source it shows can be read beside the field it belongs to.
 */
export const SourceBoxContext = createContext<((source: TraceSource | null) => boolean) | null>(null);

/** The value drawn inside is the button that opens its own field. */
export interface ValueEdit {
  label: string;
  editing: boolean;
  open: () => void;
  /** Takes the button itself, so the keyboard goes back to it when the field closes. */
  attach: (button: HTMLButtonElement | null) => void;
  /** The open field, for what is shown beside it. */
  form: RefObject<HTMLFormElement | null>;
}
export const ValueEditContext = createContext<ValueEdit | null>(null);
