"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { draftText, draftsAvailable, type DraftKind } from "./api";

/**
 * Sustentra's AI drafts for the open request (requests.md, "Drafts by Sustentra's AI"). Nothing here saves or sends:
 * a draft is shown as grey text, or, for "Improve draft", put in place of the words it was asked about.
 */
export interface Drafts {
  /** The buttons and grey drafts are drawn only when the server says so, and only for someone who can edit. */
  available: boolean;
  /** The grey draft for this key, once it has arrived. A failed or refused one shows nothing. */
  grey: (key: string) => string | undefined;
  /** Asks for a grey draft, once per key. */
  want: (askId: string, kind: "chaser" | "reason", key: string) => void;
  improve: (askId: string, text: string) => Promise<string>;
}

export function useDrafts(engagementId: string, canEdit: boolean): Drafts {
  const [on, setOn] = useState<string | null>(null);
  const [texts, setTexts] = useState<Record<string, string>>({});
  const asked = useRef(new Set<string>());
  const queue = useRef<Promise<unknown>>(Promise.resolve());

  useEffect(() => {
    if (!canEdit) return;
    let live = true;
    draftsAvailable(engagementId).then(
      (answer) => live && setOn(answer?.available === true ? engagementId : null),
      () => undefined // no answer: no button
    );
    return () => {
      live = false;
    };
  }, [engagementId, canEdit]);

  // One call at a time: the server takes one draft per person.
  const call = useCallback(
    (askId: string, kind: DraftKind, text?: string) => {
      const next = queue.current.then(() => draftText(engagementId, askId, kind, text));
      queue.current = next.catch(() => undefined);
      return next.then((answer) => answer.text);
    },
    [engagementId]
  );

  const grey = useCallback((key: string) => texts[`${engagementId}:${key}`], [texts, engagementId]);
  const want = useCallback(
    (askId: string, kind: "chaser" | "reason", key: string) => {
      const full = `${engagementId}:${key}`;
      if (asked.current.has(full)) return;
      asked.current.add(full);
      call(askId, kind).then(
        (text) => setTexts((cur) => ({ ...cur, [full]: text })),
        () => undefined
      );
    },
    [call, engagementId]
  );
  const improve = useCallback((askId: string, text: string) => call(askId, "improve", text), [call]);

  return { available: canEdit && on === engagementId, grey, want, improve };
}
