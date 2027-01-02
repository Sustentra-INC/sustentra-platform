"use client";

import { useCallback, useState } from "react";

import type { Ask, AskOrigin, ClientRequest, RequestType } from "../types/requests";

/**
 * The single write path for asks and requests. Fixture-only today; when a
 * backend exists, only the bodies here change. Evidence Workspace, Extraction
 * Review and (next) Evidence Requests all route writes through this store, so
 * the swap is one place.
 */

export interface AskDraft {
  origin?: AskOrigin;
  documentId?: string | null;
  fieldKey?: string | null;
  itemLabel: string;
  facilityName: string | null;
  period: string | null;
  arrival?: string | null;
  sourcePage?: number | null;
  /** `calculation_line` only. */
  lineKey?: string | null;
  type: RequestType;
  whatIsNeeded: string;
  raisedByName: string;
  raisedByLogin: string;
  /** When this ask is a follow-up to a resolved one. */
  linkedFromAskId?: string | null;
  /** The Requests-tree node to file it under (a key from the tree). */
  category?: string | null;
  /** Setup client contact ids the request is for (from Ask Sustentra's draft); they are told when it is sent. */
  clientContacts?: string[];
  /** The demo only: the id its create route answered with (a New request with files). Never sent: the create body
   *  takes the id it is given. */
  id?: string;
}

/** A New request's attachment (DA-2): its files, and the Idempotency-Key of this submit (the same on a retry of it). */
export interface AttachedFiles {
  files: File[];
  idempotencyKey: string;
}

/** The request as created on the server, without its opening message (the thread lists that). */
export function withoutOpening(created: Ask & { openingReply?: unknown }): Ask {
  const { openingReply: _opening, ...ask } = created;
  void _opening;
  return ask;
}

export interface RequestsStore {
  asks: Ask[];
  requests: ClientRequest[];
  /** THE persist function. Creates a not-yet-sent ask. */
  saveAsk: (draft: AskDraft) => Ask;
  /** Edit the "what is needed" text while an ask is still not-yet-sent. */
  editAsk: (askId: string, whatIsNeeded: string) => void;
  /** Bundle checked asks into one request and mark them sent. `lineNumbers`
   *  lets collapsed asks (that one document satisfies) share a line number. */
  sendAsks: (askIds: string[], lineNumbers?: Record<string, number>, message?: unknown, options?: { sentToNames?: Ask["sentTo"] }) => ClientRequest;
  resolveAsk: (askId: string, resolution?: { link?: string | null; note?: string | null }) => void;
  /** Back to requested, its resolution cleared; the earlier resolved event stays (requests.md). `answered`: the
   *  request as the demo backend's reopen route returned it, kept as is. */
  reopenAsk: (askId: string, answered?: Ask) => void;
  withdrawAsk: (askId: string, reason: string) => void;
  /** Replace every ask with ones loaded from the backend (an engagement was opened). */
  replaceAsks: (asks: Ask[]) => void;
}

export function requestsFrom(asks: Ask[]): ClientRequest[] {
  const numbers = Array.from(
    new Set(asks.filter((a) => a.requestNumber != null).map((a) => a.requestNumber as number))
  ).sort((a, b) => a - b);
  return numbers.map((rn) => ({
    requestNumber: rn,
    sentAt: asks.find((a) => a.requestNumber === rn)?.raisedAt ?? new Date().toISOString(),
    askIds: asks.filter((a) => a.requestNumber === rn).map((a) => a.id),
  }));
}

let counter = 0;
const newId = () => `ASK-${Date.now().toString(36)}-${(counter += 1)}`;

export function useRequestsStore(initial: Ask[] = []): RequestsStore {
  const [asks, setAsks] = useState<Ask[]>(initial);
  // Reconstruct any requests the seeded asks already belong to, so the next
  // "mark as sent" continues the numbering instead of colliding with them.
  const [requests, setRequests] = useState<ClientRequest[]>(() => requestsFrom(initial));

  const replaceAsks = useCallback((next: Ask[]) => {
    setAsks(next);
    setRequests(requestsFrom(next));
  }, []);

  const saveAsk = useCallback((draft: AskDraft): Ask => {
    const now = new Date().toISOString();
    const ask: Ask = {
      id: draft.id ?? newId(),
      type: draft.type,
      whatIsNeeded: draft.whatIsNeeded,
      source: {
        origin: draft.origin ?? "workspace_document",
        documentId: draft.documentId ?? null,
        fieldKey: draft.fieldKey ?? null,
        itemLabel: draft.itemLabel,
        facilityName: draft.facilityName,
        period: draft.period,
        sourcePage: draft.sourcePage ?? null,
        arrival: draft.arrival ?? null,
        ...(draft.lineKey ? { lineKey: draft.lineKey } : {}),
      },
      raisedByName: draft.raisedByName,
      raisedByLogin: draft.raisedByLogin,
      raisedAt: now,
      state: "not_yet_sent",
      requestNumber: null,
      lineNumber: null,
      linkedFromAskId: draft.linkedFromAskId ?? null,
      ...(draft.category ? { category: draft.category } : {}),
      resolution: null,
      withdrawReason: null,
      history: [
        { kind: "raised", actorName: draft.raisedByName, actorLogin: draft.raisedByLogin, at: now },
      ],
    };
    setAsks((cur) => [...cur, ask]);
    return ask;
  }, []);

  const editAsk = useCallback((askId: string, whatIsNeeded: string) => {
    setAsks((cur) =>
      cur.map((a) =>
        a.id === askId && a.state === "not_yet_sent" ? { ...a, whatIsNeeded } : a
      )
    );
  }, []);

  const sendAsks = useCallback((askIds: string[], lineNumbers?: Record<string, number>, _message?: unknown, options?: { sentToNames?: Ask["sentTo"] }): ClientRequest => {
    const now = new Date().toISOString();
    let requestNumber = 0;
    setRequests((cur) => {
      requestNumber = cur.length + 1;
      return [...cur, { requestNumber, sentAt: now, askIds }];
    });
    setAsks((cur) =>
      cur.map((a) =>
        askIds.includes(a.id)
          ? {
              ...a,
              state: "requested",
              ...(options?.sentToNames?.length ? { sentTo: options.sentToNames } : {}),
              requestNumber: a.requestNumber ?? (requestNumber || cur.length),
              lineNumber: lineNumbers?.[a.id] ?? askIds.indexOf(a.id) + 1,
              history: [
                ...a.history,
                { kind: "sent", actorName: a.raisedByName, actorLogin: a.raisedByLogin, at: now, detail: `request ${requestNumber}` },
              ],
            }
          : a
      )
    );
    return { requestNumber, sentAt: now, askIds };
  }, []);

  const resolveAsk = useCallback((askId: string, resolution?: { link?: string | null; note?: string | null }) => {
    const now = new Date().toISOString();
    setAsks((cur) =>
      cur.map((a) =>
        a.id === askId
          ? {
              ...a,
              state: "resolved",
              resolution: { at: now, by: a.raisedByName, link: resolution?.link ?? null, note: resolution?.note ?? null },
              history: [...a.history, { kind: "resolved", actorName: a.raisedByName, actorLogin: a.raisedByLogin, at: now }],
            }
          : a
      )
    );
  }, []);

  const reopenAsk = useCallback((askId: string, answered?: Ask) => {
    const now = new Date().toISOString();
    setAsks((cur) =>
      cur.map((a) =>
        a.id === askId
          ? answered ?? {
              ...a,
              state: a.history.some((h) => h.kind === "sent") ? "requested" : "not_yet_sent",
              resolution: null,
              history: [...a.history, { kind: "reopened", actorName: a.raisedByName, actorLogin: a.raisedByLogin, at: now }],
            }
          : a
      )
    );
  }, []);

  const withdrawAsk = useCallback((askId: string, reason: string) => {
    const now = new Date().toISOString();
    setAsks((cur) =>
      cur.map((a) =>
        a.id === askId
          ? {
              ...a,
              state: "withdrawn",
              withdrawReason: reason,
              history: [...a.history, { kind: "withdrawn", actorName: a.raisedByName, actorLogin: a.raisedByLogin, at: now, detail: reason }],
            }
          : a
      )
    );
  }, []);

  return { asks, requests, saveAsk, editAsk, sendAsks, resolveAsk, reopenAsk, withdrawAsk, replaceAsks };
}
