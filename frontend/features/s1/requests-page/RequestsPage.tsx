"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "../../../lib/api";

import type { DraftRequest } from "../api/assistantAsk";
import { getRequestTree, requestTreeMessage, requestTreeView } from "../api/requestTree";
import { requestActionMessage } from "../api/requests";
import { deleteReply, getThread, newIdempotencyKey, postReply, type ThreadResponse } from "../api/requestThreads";
import { tracked } from "../document-panel/afterLeaving";
import type { ReplyFileFiled } from "../components/EvidenceRequests";
import { CountBadge } from "../components/CountBadge";
import { Dropdown } from "../components/Dropdown";
import { IconPlus, IconSearch, IconSend } from "../components/icons";
import { useToast } from "../components/Toast";
import type { BackendRequestsStore } from "../requests/backendRequestsStore";
import { NOT_SAVED_TITLE, problemText } from "../requests/maybePromise";
import { sendLine, sendWarning } from "../requests/sendOutcome";
import { EMPTY_THREAD, type RequestThreads } from "../requests/threads";
import type { EngagementConfig } from "../types";
import { REQUEST_TYPES, type Ask } from "../types/requests";
import * as server from "./api";
import { Elsewhere } from "./Elsewhere";
import type { ConcludeBody, ListItem, ListTab, ReminderDays, RequestList as ListData } from "./api";
import { useInquiry } from "./inquiry/useInquiry";
import { InquirySlot } from "./InquirySlot";
import { NewRequestDialog } from "./NewRequestDialog";
import { patchDraft, withRequestOpen, type Draft, type PageState, type UpdatePage } from "./pageState";
import { RequestCard } from "./RequestCard";
import { RequestList } from "./RequestList";
import { said } from "./said";
import { SendPanel } from "./SendPanel";
import { T } from "./text";
import { useDrafts } from "./useDrafts";

const TABS: ListTab[] = ["review", "awaiting", "closed"];
const LISTS = ["inquiry", "requests"] as const;

export interface RequestsPageProps {
  engagement: EngagementConfig;
  /** The requests as the app holds them: the list is read again whenever they change. */
  asks: Ask[];
  store: Pick<BackendRequestsStore, "saveAsk" | "editAsk" | "withdrawAsk" | "reopenAsk">;
  /** Reads the app's requests again after a change made here. */
  onChanged: () => void;
  page: PageState;
  update: UpdatePage;
  myUserId?: string | null;
  /** False for a read-only member or an archived engagement: they only read. */
  canEdit?: boolean;
  threads: RequestThreads;
  onThreadsChange: (next: RequestThreads) => void;
  onReplyFileFiled?: (filed: ReplyFileFiled) => void | Promise<void>;
  requestDraft?: DraftRequest | null;
  onRequestDraftOpened?: () => void;
  /** Opens what a request was raised on ("From"), or null when there is nothing to open. */
  openFrom: (item: ListItem) => (() => void) | null;
  /** Opens a received document, and Supporting documents, from an Inquiry line. */
  onOpenDocument?: (documentId: string) => void;
  onOpenSupporting?: () => void;
  /** The Review tab's count, each time the list is read: the sidebar badge says the same. */
  onReviewCount?: (count: number) => void;
}

const refusal = (error: unknown) => (error instanceof ApiError ? (error.body as { detail?: unknown } | null)?.detail : undefined);

function chaseMessage(error: unknown): string {
  if (error instanceof ApiError && refusal(error) === "follow_up_too_soon") return T.followUpTooSoon(Math.max(1, Math.ceil((error.retryAfter ?? 3600) / 60)));
  return refusal(error) === "request_not_open" ? NOT_SAVED_TITLE : said(error);
}

/** No answer, or one from something in between: the server may have stored it all the same. */
const maybeStored = (error: unknown) => !(error instanceof ApiError) || error.status === 0 || error.status === 408 || error.status >= 502;

function draftProblem(error: unknown): string {
  if (refusal(error) === "ai_limit_reached") return T.aiLimit;
  if (refusal(error) === "ai_off" || refusal(error) === "ai_not_configured") return T.aiOff;
  return error instanceof ApiError && error.status === 401 ? said(error) : T.aiFailed;
}

const oneLine = (text: string) => text.replace(/\s+/g, " ").trim();

function matches(item: ListItem, query: string, fileNames: string[]): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return [item.title, item.text, String(item.number ?? ""), T.typeName(item.type), item.category?.label, item.facility, item.period, ...fileNames]
    .join("\n")
    .toLowerCase()
    .includes(q);
}

/** Requests (the sheet of 29 Dec): the list in three tabs on the left, the open request on the right. */
export function RequestsPage(props: RequestsPageProps) {
  const { engagement, asks, store, page, update } = props;
  const engagementId = engagement.engagementId;
  const { list: which, tab, selected, drafts } = page;

  const [version, setVersion] = useState(0);
  // The list as last read, and why the last read failed. Nothing read is never an empty list.
  const [read, setRead] = useState<{ id: string; data?: ListData; problem?: string }>({ id: engagementId });
  const listCall = useRef(0);
  useEffect(() => {
    const call = ++listCall.current;
    server.getList(engagementId).then(
      (data) => call === listCall.current && setRead({ id: engagementId, data }),
      (error: unknown) =>
        call === listCall.current &&
        setRead((cur) => ({
          id: engagementId,
          data: cur.id === engagementId ? cur.data : undefined,
          problem: error instanceof ApiError && error.status === 401 ? said(error) : requestTreeMessage(error),
        }))
    );
  }, [engagementId, asks, version]);
  const list = read.id === engagementId ? read.data : undefined;
  const listProblem = read.id === engagementId ? read.problem : undefined;
  const item = list?.items.find((i) => i.id === selected);

  const [threadReads, setThreadReads] = useState<Record<string, { data?: ThreadResponse; problem?: string }>>({});
  const threadCalls = useRef<Record<string, number>>({});
  const readThread = useCallback(
    (askId: string) => {
      const call = (threadCalls.current[askId] = (threadCalls.current[askId] ?? 0) + 1);
      const put = (next: { data?: ThreadResponse; problem?: string }) =>
        call === threadCalls.current[askId] && setThreadReads((cur) => ({ ...cur, [askId]: { data: next.data ?? cur[askId]?.data, problem: next.problem } }));
      getThread(engagementId, askId).then(
        (data) => put({ data }),
        (error: unknown) => put({ problem: said(error) })
      );
    },
    [engagementId]
  );
  const reviewCount = list?.counts.review;
  const { onReviewCount } = props;
  const countRef = useRef(onReviewCount);
  useEffect(() => {
    countRef.current = onReviewCount;
  });
  useEffect(() => {
    if (reviewCount !== undefined) countRef.current?.(reviewCount);
  }, [reviewCount]);

  const openId = item?.id;
  const activity = item?.lastActivityAt;
  useEffect(() => {
    if (openId) readThread(openId);
  }, [openId, activity, version, readThread]);

  const aiDrafts = useDrafts(engagementId, Boolean(props.canEdit));

  const changed = () => {
    setVersion((v) => v + 1);
    props.onChanged();
  };

  const { show: flash, toast } = useToast();
  const [warning, setWarning] = useState<string | null>(null);
  const [fileProblem, setFileProblem] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState("");
  const [search, setSearch] = useState("");
  const [adding, setAdding] = useState<{ draft?: DraftRequest } | null>(null);
  const [panel, setPanel] = useState<{ ids: string[]; pending: boolean; problem: string | null } | null>(null);
  const opener = useRef<HTMLElement | null>(null);

  // Search also finds a request by a file's name, as today: the document it was raised on (the Supporting documents
  // tree has those), and the files of the conversations read.
  const searching = search.trim() !== "";
  const [raisedOn, setRaisedOn] = useState<{ id: string; names: Record<string, string> } | null>(null);
  useEffect(() => {
    if (!searching) return;
    let live = true;
    getRequestTree(engagementId, "documents").then(
      (tree) => {
        if (!live) return;
        const rows = [...requestTreeView({ documents: tree }).requests.values()];
        setRaisedOn({ id: engagementId, names: Object.fromEntries(rows.flatMap((r) => (r.fileName ? [[r.id, r.fileName]] : []))) });
      },
      // The search then goes on without those names.
      () => live && setRaisedOn({ id: engagementId, names: {} })
    );
    return () => {
      live = false;
    };
  }, [searching, engagementId, asks, version]);
  const namesRead = raisedOn?.id === engagementId ? raisedOn.names : null;
  const fileNamesOf = (askId: string) => [
    namesRead?.[askId] ?? "",
    ...(threadReads[askId]?.data?.replies ?? []).flatMap((r) => r.files.map((f) => f.name)),
  ];

  const { requestDraft, onRequestDraftOpened } = props;
  const opened = useRef<DraftRequest | null>(null);
  useEffect(() => {
    if (!requestDraft || opened.current === requestDraft) return;
    opened.current = requestDraft;
    update((p) => ({ ...p, list: "requests" }));
    setAdding({ draft: requestDraft });
    onRequestDraftOpened?.();
  }, [requestDraft, onRequestDraftOpened, update]);

  // The latest threads, for a file that finishes saving after the person moved on.
  const threadsRef = useRef(props.threads);
  useEffect(() => {
    threadsRef.current = props.threads;
  });

  // Read on both lists: the switch shows both counts.
  const inquiry = useInquiry(
    engagementId,
    page.inquiry,
    update,
    `${which}:${asks.length}`,
    changed,
    which === "inquiry" && Boolean(props.canEdit)
  );
  const count = { inquiry: inquiry.data?.notDone, requests: list ? list.counts.review + list.counts.awaiting : undefined };
  const openList = (next: (typeof LISTS)[number]) => update((p) => ({ ...p, list: next }));

  function openRequest(requestId: string) {
    const target = list?.items.find((i) => i.id === requestId);
    return target ? { number: target.number, open: () => update((p) => withRequestOpen(p, target.id, target.tab)) } : null;
  }

  /** "From: Inquiry" opens the line the request was drafted for. */
  function openFrom(target: ListItem) {
    const line = target.from === "inquiry" ? inquiry.lines.find((l) => l.requestId === target.id) : undefined;
    if (!line) return props.openFrom(target);
    return () => update((p) => ({ ...p, list: "inquiry", inquiry: { ...p.inquiry, step: "track", selected: line.id } }));
  }

  const draftOf = (askId: string): Draft => drafts[askId] ?? {};
  const patch = (askId: string, next: Draft) => patchDraft(update, askId, next);

  /** One change on one request: marked busy until the server answers, its failure kept with that request. */
  async function act(askId: string, busy: NonNullable<Draft["busy"]>, field: "problem" | "closeProblem", run: () => Promise<unknown>, done: Draft, message: (error: unknown) => string) {
    if (draftOf(askId).busy) return false;
    patch(askId, { busy, [field]: null, notice: null, tab: list?.items.find((i) => i.id === askId)?.tab });
    try {
      await tracked(`${busy}:${askId}`, run());
    } catch (error) {
      patch(askId, { busy: null, [field]: message(error) });
      changed();
      return false;
    }
    patch(askId, { ...done, busy: null });
    changed();
    return true;
  }

  const textChanged = (askId: string) => {
    const need = draftOf(askId).need;
    return need !== undefined && need.trim() !== asks.find((a) => a.id === askId)?.whatIsNeeded;
  };
  const saveText = (askId: string) =>
    textChanged(askId)
      ? act(askId, "save", "problem", () => store.editAsk(askId, draftOf(askId).need!), { need: undefined, ai: undefined }, problemText)
      : Promise.resolve(true);

  const itemsRef = useRef(list?.items ?? []);
  useEffect(() => {
    itemsRef.current = list?.items ?? [];
  });

  /** "Improve draft": the answer takes the place of the words it was asked about, and only while they are unchanged. */
  function improve(askId: string, sent: string) {
    const isDraft = list?.items.find((i) => i.id === askId)?.status === "draft";
    patch(askId, { improving: true, problem: null });
    const land = (next: (d: Draft) => Draft) =>
      update((p) => ({ ...p, drafts: { ...p.drafts, [askId]: { ...p.drafts[askId], ...next(p.drafts[askId] ?? {}), improving: false } } }));
    aiDrafts.improve(askId, sent).then(
      (text) =>
        land((d) => {
          const item = itemsRef.current.find((i) => i.id === askId);
          // Sent while it was being improved (here, or by someone else): these words are for a request that is gone.
          if (isDraft && (!d.improving || item?.status !== "draft")) return {};
          const saved = item?.text ?? "";
          const now = isDraft ? (d.need ?? saved) : (d.text ?? "");
          if (now !== sent) return {};
          if (isDraft && text.length > 2000) return { problem: T.aiFailed };
          return isDraft ? { need: text, ai: "improved" } : { text, key: null, ai: "improved" };
        }),
      (error: unknown) => land(() => ({ problem: draftProblem(error) }))
    );
  }

  /** Saves any edited text first, so the window writes the words on screen. A person still presses Send there. */
  async function openSend(ids: string[]) {
    opener.current = document.activeElement as HTMLElement | null; // before saving disables it
    for (const id of ids) if (!(await saveText(id))) return;
    setPanel({ ids, pending: false, problem: null });
  }

  const sendKey = panel?.ids.join(",") ?? "";
  const keepSendText = (next: { subject?: string; body?: string }) =>
    update((p) => ({ ...p, sendText: { ...p.sendText, [sendKey]: { ...p.sendText?.[sendKey], ...next } } }));

  const reminderOf = (askId: string): ReminderDays => {
    const days = draftOf(askId).reminder;
    return days === undefined ? 3 : days;
  };

  async function send(ids: string[], lineNumbers: Record<string, number>, message?: Parameters<typeof server.send>[4]) {
    if (!panel || panel.pending) return;
    setPanel({ ...panel, pending: true, problem: null });
    setWarning(null);
    const days = ids.length === 1 ? reminderOf(ids[0]) : 3;
    let sent;
    try {
      sent = await tracked(`send:${ids.join(",")}`, server.send(engagementId, ids, days, lineNumbers, message));
    } catch (error) {
      // No answer can still mean it was sent: the requests are read again, and say.
      setPanel({ ids: panel.ids, pending: false, problem: requestActionMessage(error, "send") });
      changed();
      return;
    }
    setPanel(null);
    update((p) => {
      const sendText = { ...p.sendText };
      delete sendText[sendKey];
      return { ...p, sendText };
    });
    const outcome = { requestNumber: sent.requestNumber, emailsQueued: sent.emails_queued, emailResults: sent.email_results, warning: sent.warning };
    flash(sendLine(outcome));
    setWarning(sendWarning(outcome));
    for (const id of ids) {
      const own = reminderOf(id);
      patch(id, { need: undefined, reminder: undefined, ai: undefined, improving: false });
      if (own !== days) await server.setReminder(engagementId, id, own).catch((error: unknown) => patch(id, { problem: said(error) }));
    }
    changed();
  }

  /** An ordinary message goes by the reply route, as often as needed; the follow-up route only once one is due. */
  function reply(askId: string) {
    const d = draftOf(askId);
    const text = (d.text ?? "").trim();
    const files = d.files ?? [];
    if (!text && !files.length) return;
    const key = d.key ?? newIdempotencyKey();
    patch(askId, { key });
    const post = () => postReply(engagementId, askId, text, files, key);
    // A follow-up takes no files.
    const chaser = Boolean(list?.items.find((i) => i.id === askId)?.followUpDue) && !files.length;
    const done: Draft = { text: "", files: [], key: null, chased: undefined, ai: undefined };
    const earlier = d.chased && d.chased.text === text && !files.length ? d.chased : null;
    const attempt = earlier ?? { text, at: Date.now(), known: (threadReads[askId]?.data?.replies ?? []).map((r) => r.id) };
    // Is it in the conversation already, from a press whose answer never came? (Five minutes for the two clocks.)
    const stored = async () =>
      (await getThread(engagementId, askId)).replies.some(
        (r) =>
          r.authorKind === "team" &&
          !r.deleted &&
          !attempt.known.includes(r.id) &&
          Date.parse(r.createdAt) >= attempt.at - 300_000 &&
          oneLine(r.body ?? "") === oneLine(text)
      );
    const chase = async () => {
      try {
        const answer = (await server.followUp(engagementId, askId, text)) as { notified?: number } | null;
        if (answer?.notified === 0) done.notice = T.inquiry.noEmail;
      } catch (error) {
        if (refusal(error) !== "no_client_contacts") throw error;
        await post();
        done.notice = T.inquiry.noEmail;
      }
    };
    const run = async () => {
      if (earlier && (await stored())) return;
      try {
        await (chaser ? chase() : post());
      } catch (error) {
        if (files.length || !maybeStored(error)) throw error;
        patch(askId, { chased: attempt });
        if (!(await stored().catch(() => false))) throw error;
      }
    };
    void act(askId, "reply", "problem", run, done, chaser ? chaseMessage : said);
  }

  function reminder(target: ListItem, days: ReminderDays) {
    if (target.status === "draft") patch(target.id, { reminder: days });
    else void act(target.id, "reminder", "problem", () => server.setReminder(engagementId, target.id, days), {}, said);
  }

  async function conclude(askId: string, answers: ConcludeBody) {
    const done = { outcome: undefined, corrected: undefined, material: undefined, why: undefined, whyByAi: undefined, problem: null };
    const ok = await act(askId, "close", "closeProblem", () => server.conclude(engagementId, askId, answers), done, (e) => requestActionMessage(e, "resolve"));
    if (ok) flash(T.statusChanged);
  }

  async function withdraw(askId: string, reason: string) {
    // What was typed and not sent stays: the card shows it until the person lets it go.
    const done = { reason: undefined, why: undefined, whyByAi: undefined };
    if (await act(askId, "withdraw", "problem", () => store.withdrawAsk(askId, reason), done, problemText)) flash(T.withdrawn);
  }

  async function reopen(askId: string) {
    const run = () =>
      store.reopenAsk(askId).catch((error: unknown) => {
        // Open already: done.
        if (!/is already open\.$/.test(problemText(error))) throw error;
      });
    if (await act(askId, "reopen", "closeProblem", run, {}, problemText)) flash(T.statusChanged);
  }

  async function add(draft: Parameters<RequestsPageProps["store"]["saveAsk"]>[0], attached?: Parameters<RequestsPageProps["store"]["saveAsk"]>[1]) {
    const saved = await store.saveAsk(draft, attached);
    setAdding(null);
    setSearch("");
    setTypeFilter("");
    update((p) => ({ ...p, tab: "review", selected: saved.id }));
    flash(T.added);
    changed();
  }

  const inTab = list?.items.filter((i) => i.tab === tab) ?? [];
  const shown = inTab.filter((i) => (!typeFilter || i.type === typeFilter) && matches(i, search, fileNamesOf(i.id)));
  const draftAsks = asks.filter((a) => a.state === "not_yet_sent");
  const me = (engagement.engagementTeam ?? []).find((m) => m.login === engagement.signedInLogin)?.name ?? engagement.signedInName ?? "";
  return (
    <section className={`s1-content s1-rq-page`}>
      <header className="s1-rq-head">
        <div className="s1-rq-tools">
          <h1>{T.title}</h1>
          <div
            role="tablist"
            aria-label={T.inquiry.listsLabel}
            className="s1-ws-factabs s1-ws-factabs--seg"
            onKeyDown={(e) => {
              if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
              e.preventDefault();
              const next = which === "inquiry" ? "requests" : "inquiry";
              openList(next);
              (e.currentTarget.querySelector(`[data-list="${next}"]`) as HTMLElement | null)?.focus();
            }}
          >
            {LISTS.map((l) => (
              <button
                key={l}
                type="button"
                role="tab"
                data-list={l}
                aria-selected={l === which}
                tabIndex={l === which ? 0 : -1}
                className={`s1-ws-factab${l === which ? " is-on" : ""}`}
                onClick={() => openList(l)}
              >
                {l === "inquiry" ? T.inquiry.list : T.title}
                {count[l] === undefined ? null : <CountBadge variant={l === which ? "indigo" : "neutral"}>{count[l]}</CountBadge>}
              </button>
            ))}
          </div>
        </div>
        <div className="s1-rq-tools">
          <label className="s1-search">
            <IconSearch size={15} aria-hidden />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={which === "inquiry" ? T.inquiry.search : T.search}
              aria-label={which === "inquiry" ? T.inquiry.search : T.search}
            />
          </label>
          {which === "requests" ? (
            <button className="s1-button s1-button--pri" type="button" onClick={() => setAdding({})}>
              <IconPlus size={15} aria-hidden /> {T.newRequest}
            </button>
          ) : null}
        </div>
      </header>

      {listProblem ? (
        <div className="s1-system-banner" role="alert">
          <strong>{T.loadFailed}</strong>
          <span>{listProblem}</span>
          <button className="s1-button s1-button--compact" type="button" onClick={() => setVersion((v) => v + 1)}>
            {T.tryAgain}
          </button>
        </div>
      ) : null}
      <Elsewhere
        page={{ ...page, drafts: Object.fromEntries(Object.entries(drafts).map(([id, d]) => [id, { ...d, tab: list?.items.find((i) => i.id === id)?.tab ?? d.tab }])) }}
        update={update}
        asks={asks} lines={which === "requests"} openId={which === "requests" ? openId : undefined} />
      {fileProblem ? (
        <div className="s1-system-banner" role="alert">
          <strong>{T.changeNotSaved}</strong>
          <span>{fileProblem}</span>
        </div>
      ) : null}
      {warning ? (
        <div className="s1-system-banner" role="status">
          <span>{warning}</span>
        </div>
      ) : null}

      {which === "inquiry" ? (
        <InquirySlot
          engagement={engagement}
          inquiry={inquiry}
          state={page.inquiry}
          search={search}
          requestOf={openRequest}
          onOpenDocument={props.onOpenDocument}
          onOpenSupporting={props.onOpenSupporting}
        />
      ) : (
        <>
      <div className="s1-rq-bar">
        <div
          role="tablist"
          aria-label={T.tabsLabel}
          className="s1-ws-factabs s1-ws-factabs--page"
          onKeyDown={(e) => {
            const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
            if (!step) return;
            e.preventDefault();
            const next = TABS[(TABS.indexOf(tab) + step + TABS.length) % TABS.length];
            update((p) => ({ ...p, tab: next }));
            (e.currentTarget.querySelector(`[data-tab="${next}"]`) as HTMLElement | null)?.focus();
          }}
        >
          {TABS.map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              data-tab={t}
              aria-selected={t === tab}
              tabIndex={t === tab ? 0 : -1}
              className={`s1-ws-factab${t === tab ? " is-on" : ""}`}
              onClick={() => update((p) => ({ ...p, tab: t }))}
            >
              {T.tabs[t]}
              {list ? <CountBadge variant={t === tab ? "indigo" : "neutral"}>{list.counts[t]}</CountBadge> : null}
            </button>
          ))}
        </div>
        <div className="s1-rq-tools">
          {tab === "review" && draftAsks.length > 1 ? (
            <button className="s1-button" type="button" onClick={() => void openSend(draftAsks.map((a) => a.id))}>
              <IconSend size={14} aria-hidden /> {T.sendPanel.sendNotSent(draftAsks.length)}
            </button>
          ) : null}
          <div className="s1-rq-filter">
            <Dropdown
              value={typeFilter}
              onChange={setTypeFilter}
              ariaLabel={T.typeFilter}
              options={[{ value: "", label: T.everything }, ...REQUEST_TYPES.map((t) => ({ value: t.value, label: t.label }))]}
            />
          </div>
        </div>
      </div>

      <div className="s1-rq-columns">
        <div className="s1-rq-list" role="tabpanel" aria-label={T.tabs[tab]}>
          {!list ? (
            listProblem ? null : (
              <p className="s1-rq-note" role="status">
                {T.loading}
              </p>
            )
          ) : shown.length ? (
            <RequestList items={shown} selected={selected} onSelect={(id) => update((p) => ({ ...p, selected: id }))} />
          ) : searching && !namesRead && inTab.length ? (
            <p className="s1-rq-note" role="status">
              {T.loading}
            </p>
          ) : (
            <p className="s1-rq-note">{inTab.length ? T.noMatch : T.noRequests}</p>
          )}
        </div>
        {item ? (
          <RequestCard
            key={item.id}
            engagement={engagement}
            item={item}
            ask={asks.find((a) => a.id === item.id)}
            draft={draftOf(item.id)}
            thread={threadReads[item.id]?.data}
            threadProblem={threadReads[item.id]?.problem ?? null}
            onRetryThread={() => readThread(item.id)}
            kept={props.threads[item.id]}
            myUserId={props.myUserId}
            me={me}
            onOpenFrom={openFrom(item)}
            onDraft={(next) => patch(item.id, next)}
            onReminder={(days) => reminder(item, days)}
            onSaveText={() => void saveText(item.id)}
            onSend={() => void openSend([item.id])}
            onReply={() => reply(item.id)}
            onConclude={(answers) => void conclude(item.id, answers)}
            onWithdraw={(reason) => void withdraw(item.id, reason)}
            onReopen={() => void reopen(item.id)}
            onDeleteReply={async (replyId) => {
              await deleteReply(engagementId, item.id, replyId);
              changed();
            }}
            onRecordFile={(fileId, action, answer) => {
              const cur = threadsRef.current;
              const kept = cur[item.id] ?? EMPTY_THREAD;
              const next = { ...cur, [item.id]: { ...kept, fileActions: { ...(kept.fileActions ?? {}), [fileId]: action }, answer } };
              threadsRef.current = next;
              props.onThreadsChange(next);
            }}
            onFiled={async (file, answer, line) => {
              setFileProblem(null);
              flash(line);
              await props.onReplyFileFiled?.({ askId: item.id, file, answer });
              changed();
            }}
            onFileProblem={setFileProblem}
            drafts={aiDrafts}
            onImprove={(text) => improve(item.id, text)}
          />
        ) : null}
      </div>
        </>
      )}

      {panel ? (
        <SendPanel
          engagement={engagement}
          drafts={panel.ids.map((id) => draftAsks.find((a) => a.id === id)).filter((a): a is Ask => Boolean(a))}
          problem={panel.problem}
          pending={panel.pending}
          kept={page.sendText?.[sendKey]}
          onKeep={keepSendText}
          onClose={() => setPanel(null)}
          onSend={(ids, lineNumbers, message) => void send(ids, lineNumbers, message)}
          opener={opener}
          onCopied={() => flash(T.copied)}
        />
      ) : null}
      {adding ? <NewRequestDialog draft={adding.draft} engagement={engagement} onCancel={() => setAdding(null)} onAdd={add} /> : null}
      {toast}
    </section>
  );
}
