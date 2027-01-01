"use client";

import { useEffect, useState } from "react";

import { ActionMenu, type ActionMenuEntry } from "../components/ActionMenu";
import { IconActivity, IconTrash } from "../components/icons";
import { NoteButton } from "../components/Notes";
import type { ThreadResponse } from "../api/requestThreads";
import type { FileAction, RequestThread, ThreadFile } from "../requests/threads";
import type { EngagementConfig } from "../types";
import type { Ask } from "../types/requests";
import { readablePeriod } from "../utils/formatPeriod";
import type { FiledAnswer } from "../api/requestThreads";
import type { ConcludeBody, ListItem, ReminderDays } from "./api";
import { ClosedRecord } from "./ClosedRecord";
import { ConclusionCard, resultOf } from "./ConclusionCard";
import { Conversation, messagesOf } from "./Conversation";
import { useReplyFiles } from "./FileActions";
import { messageTime, shortDay } from "./format";
import { MessageBox } from "./MessageBox";
import { StatusMark } from "./marks";
import type { Draft } from "./pageState";
import { Stranded } from "./Stranded";
import { T } from "./text";
import type { Drafts } from "./useDrafts";

export interface CardProps {
  engagement: EngagementConfig;
  item: ListItem;
  /** The stored request: who raised it and its history. */
  ask: Ask | undefined;
  draft: Draft;
  thread: ThreadResponse | undefined;
  threadProblem: string | null;
  onRetryThread: () => void;
  /** What the page keeps about this request's files (where each was saved). */
  kept: RequestThread | undefined;
  myUserId?: string | null;
  me: string;
  /** "From": opens what the request was raised on; null when there is nothing to open. */
  onOpenFrom: (() => void) | null;
  onDraft: (patch: Draft) => void;
  onReminder: (days: ReminderDays) => void;
  onSaveText: () => void;
  onSend: () => void;
  onReply: () => void;
  onConclude: (answers: ConcludeBody) => void;
  onWithdraw: (reason: string) => void;
  onReopen: () => void;
  onDeleteReply: (replyId: string) => Promise<void>;
  onRecordFile: (fileId: string, action: FileAction, answer: { fileName: string; documentId: string }) => void;
  onFiled: (file: ThreadFile, answer: FiledAnswer, line: string) => void | Promise<void>;
  onFileProblem: (text: string) => void;
  drafts: Drafts;
  onImprove: (text: string) => void;
}

/** The open request: its fields, conversation, message box, and the conclusion card or closed record. */
export function RequestCard(props: CardProps) {
  const { engagement, item, ask, draft, thread, kept, myUserId, onDraft } = props;
  const { engagementId } = engagement;
  const [menu, setMenu] = useState(false);
  const [history, setHistory] = useState(false);
  const reason = draft.reason ?? "";
  const messages = messagesOf(engagement, item, ask, thread, myUserId);
  const files = useReplyFiles({
    engagementId,
    askId: item.id,
    files: messages.flatMap((m) => m.files),
    thread: kept,
    onRecord: props.onRecordFile,
    onFiled: props.onFiled,
    onProblem: props.onFileProblem,
    onReread: props.onRetryThread,
    me: props.me,
  });
  const title = item.title ?? "";
  // Typed, and shown by no box now: the request was sent, closed or withdrawn since.
  const inNoBox = item.status === "draft" ? [] : [draft.need?.trim() !== item.text?.trim() ? draft.need : undefined];
  if (!["draft", "sent", "pending"].includes(item.status)) inNoBox.push(draft.text, ...(draft.files ?? []).map((f) => f.name));
  const stranded = inNoBox.filter((w): w is string => Boolean(w?.trim()));
  // What today's screen says of a request, here on the card (the sheet keeps the list to number, type and category).
  const replies = (thread?.replies ?? []).filter((r) => !r.opening && !r.deleted);
  const fileCount = replies.reduce((n, r) => n + r.files.length, 0);
  const actor = replies.at(-1)?.authorName ?? ask?.history.at(-1)?.actorName ?? ask?.raisedByName;
  const fresh = item.hasNewClientFile ? T.newReplyWithFile : item.status === "pending" && item.lastReplyKind === "client" ? T.newReply : null;
  const open = item.status === "draft" || item.status === "sent" || item.status === "pending";
  const sent = item.status === "sent" || item.status === "pending";
  const waiting = sent && item.lastReplyKind !== "client";
  const mode = item.status === "draft" ? "draft" : item.lastReplyKind === "client" ? "reply" : "chase";

  // Grey drafts: the chaser once a follow-up is due, the reason once a result is picked. Only into an empty box.
  const { available, want, grey } = props.drafts;
  const chaseKey = `${item.id}:chaser:${item.lastActivityAt}`;
  const reasonKey = `${item.id}:reason:${item.lastActivityAt}`;
  const wantsChaser = available && waiting && mode === "chase" && item.followUpDue && !draft.text;
  const wantsReason = available && sent && Boolean(resultOf(draft)) && !draft.why;
  useEffect(() => {
    if (wantsChaser) want(item.id, "chaser", chaseKey);
    if (wantsReason) want(item.id, "reason", reasonKey);
  }, [wantsChaser, wantsReason, chaseKey, reasonKey, item.id, want]);

  const entries: ActionMenuEntry[] = [
    ...(open ? [{ label: T.withdraw, action: () => onDraft({ reason }), icon: <IconTrash size={16} />, danger: true }] : []),
    { label: history ? T.hideHistory : T.history, action: () => setHistory((v) => !v), icon: <IconActivity size={16} /> },
  ];

  return (
    <div className="s1-rq-stack">
      <section className="s1-rq-card" aria-label={T.requestLabel(title)}>
        <div className="s1-rq-card-head">
          <strong>{T.request(item.number)}</strong>
          <StatusMark status={item.status} />
          <span>{T.statusLine(T.status[item.status])}</span>
          {fresh ? (
            <span className="s1-reqtree-new">
              <span className="s1-cr-checkfilter__dot s1-cr-checkfilter__dot--progress" aria-hidden />
              {fresh}
            </span>
          ) : null}
          <span className="s1-rq-spacer" />
          <NoteButton target={{ type: "request", key: item.id }} name={item.text ?? title} />
          <ActionMenu label={T.actions(title)} entries={entries} isOpen={menu} onOpenChange={setMenu} />
        </div>
        {title ? <h2 className="s1-rq-card-title">{title}</h2> : null}
        {thread && item.status !== "draft" ? (
          <p className="s1-rq-wait">
            {T.activity(replies.length + 1, fileCount, item.lastActivityAt ? messageTime(item.lastActivityAt) : null, actor ?? null)}
          </p>
        ) : null}
        <dl className="s1-rq-facts">
          <div>
            <dt>{T.facility}</dt>
            <dd>{item.facility ?? T.facilityUnknown}</dd>
          </div>
          <div>
            <dt>{T.period}</dt>
            <dd>{item.period ? readablePeriod(item.period) : T.periodUnknown}</dd>
          </div>
          <div>
            <dt>{T.type}</dt>
            <dd>{T.typeName(item.type)}</dd>
          </div>
          <div>
            <dt>{T.from}</dt>
            <dd>
              {props.onOpenFrom ? (
                <button type="button" className="s1-linklike" onClick={props.onOpenFrom}>
                  {T.fromSteps[item.from] ?? item.from}
                </button>
              ) : (
                (T.fromSteps[item.from] ?? item.from)
              )}
            </dd>
          </div>
        </dl>

        {history && ask ? (
          <div className="s1-rq-record">
            <strong>{T.record}</strong>
            {ask.history.map((h, i) => (
              <div key={i}>
                <span className="s1-muted">
                  {h.actorName} · {messageTime(h.at)}
                </span>{" "}
                {h.kind}
                {h.detail ? ` · ${h.detail}` : ""}
              </div>
            ))}
            {ask.linkedFromAskId ? (
              <div className="s1-muted">
                {T.followUp} ({ask.linkedFromAskId})
              </div>
            ) : null}
          </div>
        ) : null}

        {draft.reason !== undefined && open ? (
          <div className="s1-req-box">
            <strong>{T.withdraw}</strong>
            <label className="s1-setup-field">
              <span>{T.withdrawReason}</span>
              <input className="s1-input" autoFocus maxLength={1000} value={reason} onChange={(e) => onDraft({ reason: e.target.value })} />
            </label>
            <div className="s1-modal__actions">
              <button className="s1-button" type="button" disabled={!reason.trim() || Boolean(draft.busy)} onClick={() => props.onWithdraw(reason.trim())}>
                {T.withdraw}
              </button>
              <button className="s1-button" type="button" onClick={() => onDraft({ reason: undefined })}>
                {T.cancel}
              </button>
            </div>
          </div>
        ) : null}

        <Conversation messages={messages} renderFile={files.row} onDeleteReply={props.onDeleteReply} />
        {props.threadProblem ? (
          <div className="s1-system-banner" role="alert">
            <strong>{T.conversationFailed}</strong>
            <span>{props.threadProblem}</span>
            <button className="s1-button s1-button--compact" type="button" onClick={props.onRetryThread}>
              {T.tryAgain}
            </button>
          </div>
        ) : !thread ? (
          <p className="s1-rq-wait" role="status">
            {T.conversationLoading}
          </p>
        ) : null}

        {item.status === "draft" ? <p className="s1-rq-wait">{T.notSent}</p> : null}
        {waiting ? (
          <p className="s1-rq-wait">
            {item.followUpDue ? (
              T.followUpDue
            ) : item.followUpOn ? (
              <>
                {T.noReplyReminder(shortDay(item.followUpOn))}
                <button type="button" className="s1-linklike" disabled={Boolean(draft.busy)} onClick={() => props.onReminder(null)}>
                  {T.turnOff}
                </button>
              </>
            ) : (
              <>
                {T.noReply}
                <button type="button" className="s1-linklike" disabled={Boolean(draft.busy)} onClick={() => props.onReminder(3)}>
                  {T.remindMe}
                </button>
              </>
            )}
          </p>
        ) : null}

        {draft.notice ? (
          <p className={`s1-rq-wait s1-rq-due`} role="status">
            {draft.notice}
          </p>
        ) : null}
        <Stranded
          words={stranded}
          onDrop={() => onDraft(open ? { need: undefined } : { need: undefined, text: "", files: [], key: null, problem: null })}
        />

        {open ? (
          <MessageBox
            askId={item.id}
            mode={mode}
            savedText={item.text ?? ""}
            draft={draft}
            reminderDays={item.status === "draft" ? (draft.reminder === undefined ? 3 : draft.reminder) : item.reminderDays}
            onDraft={onDraft}
            onReminder={props.onReminder}
            onSave={props.onSaveText}
            onSend={item.status === "draft" ? props.onSend : props.onReply}
            onImprove={available ? props.onImprove : undefined}
            suggestion={wantsChaser ? grey(chaseKey) : undefined}
          />
        ) : null}
      </section>

      {sent ? <ConclusionCard askId={item.id} draft={draft} onDraft={onDraft} onClose={props.onConclude} suggestion={wantsReason ? grey(reasonKey) : undefined} /> : null}
      {open ? null : <ClosedRecord item={item} draft={draft} onReopen={props.onReopen} />}
      {files.overlays}
    </div>
  );
}
