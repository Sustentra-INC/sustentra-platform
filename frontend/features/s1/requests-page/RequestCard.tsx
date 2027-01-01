"use client";

import { useState } from "react";

import { ActionMenu, type ActionMenuEntry } from "../components/ActionMenu";
import { IconActivity, IconTrash } from "../components/icons";
import { NoteButton } from "../components/Notes";
import type { ThreadResponse } from "../api/requestThreads";
import type { FileAction, RequestThread, ThreadFile } from "../requests/threads";
import type { Ask } from "../types/requests";
import { readablePeriod } from "../utils/formatPeriod";
import type { FiledAnswer } from "../api/requestThreads";
import type { ConcludeBody, ListItem, ReminderDays } from "./api";
import { ClosedRecord } from "./ClosedRecord";
import { ConclusionCard } from "./ConclusionCard";
import { Conversation, messagesOf } from "./Conversation";
import { useReplyFiles } from "./FileActions";
import { shortDay } from "./format";
import { MessageBox } from "./MessageBox";
import { StatusMark } from "./marks";
import type { Draft } from "./pageState";
import { T } from "./text";
import styles from "./requests.module.css";

export interface CardProps {
  engagementId: string;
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
}

/** The open request: its fields, conversation, message box, and the conclusion card or closed record. */
export function RequestCard(props: CardProps) {
  const { engagementId, item, ask, draft, thread, kept, myUserId, onDraft } = props;
  const [menu, setMenu] = useState(false);
  const [history, setHistory] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const [reason, setReason] = useState("");
  const messages = messagesOf(engagementId, item, ask, thread, myUserId);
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
  const open = item.status === "draft" || item.status === "sent" || item.status === "pending";
  const sent = item.status === "sent" || item.status === "pending";
  const waiting = sent && item.lastReplyKind !== "client";
  const mode = item.status === "draft" ? "draft" : item.lastReplyKind === "client" ? "reply" : "chase";

  const entries: ActionMenuEntry[] = [
    ...(open ? [{ label: T.withdraw, action: () => setWithdrawing(true), icon: <IconTrash size={16} />, danger: true }] : []),
    { label: history ? T.hideHistory : T.history, action: () => setHistory((v) => !v), icon: <IconActivity size={16} /> },
  ];

  return (
    <div className={styles.stack}>
      <section className={styles.card} aria-label={T.requestLabel(title)}>
        <div className={styles.cardHead}>
          <strong>{T.request(item.number)}</strong>
          <StatusMark status={item.status} />
          <span className={styles.spacer} />
          <NoteButton target={{ type: "request", key: item.id }} name={item.text ?? title} />
          <ActionMenu label={T.actions(title)} entries={entries} isOpen={menu} onOpenChange={setMenu} />
        </div>
        <h2 className={styles.cardTitle}>{title}</h2>
        <dl className={styles.facts}>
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
          <div className={styles.record}>
            <strong>{T.record}</strong>
            {ask.history.map((h, i) => (
              <div key={i}>
                <span className="s1-muted">
                  {h.actorName} · {shortDay(h.at)}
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

        {withdrawing && open ? (
          <div className="s1-req-box">
            <strong>{T.withdraw}</strong>
            <label className="s1-setup-field">
              <span>{T.withdrawReason}</span>
              <input className="s1-input" autoFocus maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
            </label>
            <div className="s1-modal__actions">
              <button className="s1-button" type="button" disabled={!reason.trim() || Boolean(draft.busy)} onClick={() => props.onWithdraw(reason.trim())}>
                {T.withdraw}
              </button>
              <button className="s1-button" type="button" onClick={() => setWithdrawing(false)}>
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
          <p className={styles.wait} role="status">
            {T.conversationLoading}
          </p>
        ) : null}

        {item.status === "draft" ? <p className={styles.wait}>{T.notSent}</p> : null}
        {waiting ? (
          <p className={styles.wait}>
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
          />
        ) : null}
      </section>

      {sent ? <ConclusionCard askId={item.id} draft={draft} onDraft={onDraft} onClose={props.onConclude} /> : null}
      {open ? null : <ClosedRecord item={item} draft={draft} onReopen={props.onReopen} />}
      {files.overlays}
    </div>
  );
}
