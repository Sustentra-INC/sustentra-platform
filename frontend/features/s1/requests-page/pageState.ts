"use client";

import { useCallback, useEffect, useState } from "react";

import type { ListTab, Outcome, ReminderDays } from "./api";

/**
 * What the person is in the middle of, per request: typed text, picked files, the conclusion's answers, a send on its
 * way and why it failed. The app holds it, so nothing is lost by opening another request or another screen, and nothing
 * typed for one request can show on another.
 */
export interface Draft {
  /** "What is needed" as edited and not yet saved. Absent: the saved text. */
  need?: string;
  text?: string;
  files?: File[];
  /** One Idempotency-Key per reply submit, kept for a retry of the same text and files. */
  key?: string | null;
  reminder?: ReminderDays;
  outcome?: Outcome;
  corrected?: boolean;
  material?: boolean;
  why?: string;
  busy?: "reply" | "save" | "close" | "reminder" | "withdraw" | "reopen" | null;
  problem?: string | null;
  /** Why closing (or reopening) did not go through. */
  closeProblem?: string | null;
}

/** An Inquiry line's fields as typed and not yet saved. */
export interface LineEdits {
  document?: string;
  category?: string;
  facility?: string;
  period?: string;
  contactId?: string | null;
  due?: string | null;
  message?: string;
}

export interface InquiryState {
  step: "build" | "track";
  selected: string | null;
  edits: Record<string, LineEdits>;
  /** Why the last change to a line did not go through. */
  problems: Record<string, string | null>;
  /** What the last Send said about its email, when none left. */
  notice: string | null;
}

export type ListName = "inquiry" | "requests";

export interface PageState {
  /** Which of the two lists is open (the sheet: the page opens on Inquiry). */
  list: ListName;
  inquiry: InquiryState;
  tab: ListTab;
  selected: string | null;
  drafts: Record<string, Draft>;
}

export const EMPTY_PAGE: PageState = {
  list: "inquiry",
  inquiry: { step: "build", selected: null, edits: {}, problems: {}, notice: null },
  tab: "review",
  selected: null,
  drafts: {},
};

export type UpdatePage = (change: (page: PageState) => PageState) => void;

export function patchDraft(update: UpdatePage, askId: string, patch: Draft) {
  update((page) => ({ ...page, drafts: { ...page.drafts, [askId]: { ...page.drafts[askId], ...patch } } }));
}

const unsent = (d: Draft) => d.need !== undefined || Boolean(d.text?.trim() || d.files?.length || d.why?.trim());

/** The page's state for each engagement. Leaving the site with something typed and not sent asks first. */
export function useRequestsPageState(engagementId: string): [PageState, UpdatePage] {
  const [all, setAll] = useState<Record<string, PageState>>({});
  // The updater keeps the engagement it was made for: an answer that comes back later lands there.
  const update = useCallback<UpdatePage>(
    (change) => setAll((cur) => ({ ...cur, [engagementId]: change(cur[engagementId] ?? EMPTY_PAGE) })),
    [engagementId]
  );
  const dirty = Object.values(all).some(
    (p) => Object.values(p.drafts).some(unsent) || Object.values(p.inquiry.edits).some((e) => Object.keys(e).length > 0)
  );
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  return [all[engagementId] ?? EMPTY_PAGE, update];
}
