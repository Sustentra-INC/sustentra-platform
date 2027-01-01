"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "../../../../lib/api";

import { requestActionMessage, tooManyEmails } from "../../api/requests";
import type { InquiryState, LineEdits, UpdatePage } from "../pageState";
import { T } from "../text";
import { tracked } from "../../document-panel/afterLeaving";
import * as server from "./api";
import type { Change, InquiryData, Line } from "./api";

type Busy = "send" | "remove" | "mark";

const codeOf = (error: unknown) => (error instanceof ApiError ? (error.body as { detail?: unknown } | null)?.detail : undefined);

/** A refusal in words a person reads: never the server's bare code. */
export function inquiryMessage(error: unknown): string {
  const code = codeOf(error);
  if (typeof code === "string") {
    if (code === "line_changed") return T.inquiry.changedByOther;
    if (code === "too_many_emails") return tooManyEmails((error as ApiError).retryAfter);
    const known = code.endsWith("_too_long") ? "too_long" : code;
    if (Object.hasOwn(T.inquiry.refusals, known)) return T.inquiry.refusals[known];
    // Any other code: the general sentence for its status.
    const e = error as ApiError;
    return requestActionMessage(new ApiError(e.status, "", {}, e.retryAfter), "edit");
  }
  return requestActionMessage(error, "edit");
}

export const savedValue = (line: Line, key: keyof LineEdits) => (key === "contactId" ? (line.to?.id ?? null) : line[key]);

const flatten = (data: InquiryData) => [...data.build.lines, ...data.track.groups.flatMap((g) => g.lines)];

/** Saves on their way, by line: kept outside the component, so leaving the page does not start a second one. */
const saving = new Map<string, Promise<boolean>>();

/**
 * The Inquiry list: its reads and every change. What is typed lives in the page's state and is saved when a field is
 * left; it stays there until the server has it, so a refusal, a lost connection or another screen loses nothing.
 */
export function useInquiry(
  engagementId: string,
  state: InquiryState,
  updatePage: UpdatePage,
  readAgainWhen: unknown,
  onChanged: () => void,
  /** True while the list is on screen for a person who can change it: opening it runs the due-date hand-over. */
  handOver = false
) {
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  // The list as last read and why the last read failed. Nothing read is never an empty list.
  const [read, setRead] = useState<{ id: string; data?: InquiryData; lines: Line[]; problem?: string }>({ id: engagementId, lines: [] });
  const linesRef = useRef<Line[]>([]);
  const call = useRef(0);

  const take = useCallback(
    (data: InquiryData) => {
      linesRef.current = flatten(data);
      setRead({ id: engagementId, data, lines: linesRef.current });
    },
    [engagementId]
  );
  const changedRef = useRef(onChanged);
  useEffect(() => {
    changedRef.current = onChanged;
  });
  const handedOver = useRef(false);
  useEffect(() => {
    const mine = ++call.current;
    const opening = handOver && !handedOver.current;
    handedOver.current = handOver;
    // A hand-over that fails is not the person's problem: the list is simply read.
    const read = opening
      ? server.syncInquiry(engagementId).then(
          (data) => {
            if (data.draftsMade || data.draftsRemoved) changedRef.current();
            if (mine !== call.current) reload(); // a read that overtook it may be from before
            return data;
          },
          () => server.getInquiry(engagementId)
        )
      : server.getInquiry(engagementId);
    read.then(
      (data) => mine === call.current && take(data),
      (error: unknown) => mine === call.current && setRead((cur) => ({ ...cur, problem: inquiryMessage(error) }))
    );
  }, [engagementId, version, readAgainWhen, handOver, take, reload]);

  /** One line as a change answered it, shown at once; the list is then read again for its counts. */
  const put = useCallback(
    (line: Line) => {
      const has = linesRef.current.some((l) => l.id === line.id);
      call.current++; // a read still on its way is older than this answer
      linesRef.current = has ? linesRef.current.map((l) => (l.id === line.id ? line : l)) : [...linesRef.current, line];
      setRead((cur) => ({ ...cur, lines: linesRef.current }));
      reload();
    },
    [reload]
  );

  const update = useCallback(
    (change: (cur: InquiryState) => InquiryState) => updatePage((page) => ({ ...page, inquiry: change(page.inquiry) })),
    [updatePage]
  );
  const editsRef = useRef(state.edits);
  useEffect(() => {
    editsRef.current = state.edits;
  }, [state.edits]);

  const problem = useCallback((id: string, why: string | null) => update((s) => ({ ...s, problems: { ...s.problems, [id]: why } })), [update]);

  const edit = useCallback(
    (id: string, next: LineEdits) => {
      editsRef.current = { ...editsRef.current, [id]: { ...editsRef.current[id], ...next } };
      update((s) => ({ ...s, edits: { ...s.edits, [id]: { ...s.edits[id], ...next } }, problems: { ...s.problems, [id]: null } }));
    },
    [update]
  );

  /** Drops the typed values that are `sent` (all of them when not given); anything typed since stays. */
  const forget = useCallback(
    (id: string, sent?: Change) => {
      const drop = (edits: Record<string, LineEdits>) => {
        const left = Object.fromEntries(
          Object.entries(edits[id] ?? {}).filter(([k, v]) => sent !== undefined && !(k in sent && sent[k as keyof LineEdits] === v))
        ) as LineEdits;
        const next = { ...edits };
        if (Object.keys(left).length) next[id] = left;
        else delete next[id];
        return next;
      };
      editsRef.current = drop(editsRef.current);
      update((s) => ({ ...s, edits: drop(s.edits) }));
    },
    [update]
  );

  /** Saves what is typed for a line. False when it could not be saved: the words stay, with the reason. */
  const flush = useCallback(
    async function save(id: string): Promise<boolean> {
      const running = saving.get(id);
      if (running) return (await running) && save(id);
      const line = linesRef.current.find((l) => l.id === id);
      const edits = editsRef.current[id];
      if (!edits) return true;
      if (!line) return false;
      const changed = Object.entries(edits).filter(([k, v]) => v !== savedValue(line, k as keyof LineEdits));
      // A sent line takes only its due date; anything else typed before it was sent stays on screen as not saved.
      const allowed = line.state === "sent" ? changed.filter(([k]) => k === "due") : changed;
      if (!changed.length) {
        forget(id);
        return true;
      }
      if (!allowed.length) return false;
      const body = Object.fromEntries(allowed) as Change;
      const task = tracked(`inquiry:edit:${id}`, server.editLine(engagementId, id, { ...body, version: line.version })).then(
        (answer) => {
          forget(id, body);
          problem(id, null);
          put(answer.line);
          return true;
        },
        (error: unknown) => {
          problem(id, inquiryMessage(error));
          reload();
          return false;
        }
      );
      saving.set(id, task);
      try {
        return await task;
      } finally {
        saving.delete(id);
      }
    },
    [engagementId, forget, problem, put, reload]
  );

  const [busy, setBusy] = useState<Record<string, Busy | undefined>>({});
  const busyRef = useRef(new Set<string>());
  /** One action on one line at a time. */
  async function act(id: string, what: Busy, run: () => Promise<void>): Promise<boolean> {
    if (busyRef.current.has(id)) return false;
    busyRef.current.add(id);
    setBusy((b) => ({ ...b, [id]: what }));
    problem(id, null);
    try {
      await tracked(`inquiry:${what}:${id}`, run());
      return true;
    } catch (error) {
      problem(id, inquiryMessage(error));
      reload();
      return false;
    } finally {
      busyRef.current.delete(id);
      setBusy((b) => ({ ...b, [id]: undefined }));
    }
  }

  /** A person's Send: saves what is on screen first, and sends only the version that shows. True when it went. */
  async function send(id: string): Promise<boolean> {
    let went = false;
    await act(id, "send", async () => {
      if (!(await flush(id))) return;
      const line = linesRef.current.find((l) => l.id === id);
      if (!line) return;
      update((s) => ({ ...s, notice: null }));
      const answer = await server.sendLine(engagementId, id, line.version);
      went = true;
      put(answer.line);
      update((s) => ({ ...s, selected: s.selected === id ? null : s.selected, notice: answer.email.sent ? null : (answer.email.note ?? T.inquiry.noEmail) }));
    });
    return went;
  }

  const remove = (id: string) =>
    act(id, "remove", async () => {
      await saving.get(id);
      await server.removeLine(engagementId, id);
      forget(id);
      call.current++;
      linesRef.current = linesRef.current.filter((l) => l.id !== id);
      setRead((cur) => ({ ...cur, lines: linesRef.current }));
      update((s) => ({ ...s, selected: s.selected === id ? null : s.selected }));
      reload();
    });

  const mark = (id: string, action: "complete" | "uncomplete") =>
    act(id, "mark", async () => {
      const answer = await server.markLine(engagementId, id, action);
      put(answer.line);
      onChanged(); // Mark complete can take back a draft request
    });

  // Adding and suggesting belong to no line: their failure shows above the list.
  const [listBusy, setListBusy] = useState(false);
  const [listProblem, setListProblem] = useState<string | null>(null);
  async function onList(run: () => Promise<void>) {
    if (listBusy) return;
    setListBusy(true);
    setListProblem(null);
    try {
      await run();
    } catch (error) {
      setListProblem(inquiryMessage(error));
      reload();
    } finally {
      setListBusy(false);
    }
  }
  const add = () =>
    onList(async () => {
      const { line } = await server.addLine(engagementId);
      put(line);
      update((s) => ({ ...s, step: "build", selected: line.id }));
    });
  const suggest = (none: () => void) =>
    onList(async () => {
      const answer = await server.suggest(engagementId);
      call.current++; // an older read still on its way must not put the list back
      take(answer);
      if (!answer.added) none();
    });

  const here = read.id === engagementId;
  return {
    data: here ? read.data : undefined,
    lines: here ? read.lines : [],
    loadProblem: here ? read.problem : undefined,
    reload,
    update,
    edit,
    forget,
    flush,
    send,
    remove,
    mark,
    add,
    suggest,
    busy,
    listBusy,
    listProblem,
  };
}

export type Inquiry = ReturnType<typeof useInquiry>;
