"use client";

import { Fragment, useState, type ReactNode } from "react";

import { replyFileDownloadPath, type Reply, type ThreadResponse } from "../api/requestThreads";
import type { EngagementConfig } from "../types";
import type { ThreadFile } from "../requests/threads";
import type { Ask } from "../types/requests";
import type { ListItem } from "./api";
import type { ChatFile } from "./FileActions";
import { messageTime } from "./format";
import { Badge } from "./marks";
import { said } from "./said";
import { T } from "./text";

export interface Message {
  id: string;
  kind: Reply["authorKind"];
  name: string;
  /** A team member's title, or a client's company. */
  about?: string;
  at: string;
  text: string;
  files: ChatFile[];
  deleted?: boolean;
  mine?: boolean;
}

/** The request as the first message, then the replies, oldest first. Files added with the request arrive as its
 *  "opening" reply and belong to the first message. A draft's words are in the message box, so its first message
 *  shows only when it came with files. */
export function messagesOf(engagement: EngagementConfig, item: ListItem, ask: Ask | undefined, thread: ThreadResponse | undefined, myUserId?: string | null): Message[] {
  const draft = item.status === "draft";
  const { engagementId } = engagement;
  // As today's screen names a person: the client's company, the team member's title.
  const about = (kind: Reply["authorKind"], name: string) =>
    kind === "client"
      ? (engagement.clientContacts?.find((c) => c.name === name)?.company ?? engagement.clientContact?.company)
      : engagement.engagementTeam?.find((m) => m.name === name)?.title || T.verifier;
  const fileOf =
    (r: Reply, opening: boolean) =>
    (f: Reply["files"][number]): ChatFile => ({
      file: {
        id: f.id,
        name: f.name,
        type: f.type,
        size: f.size,
        url: replyFileDownloadPath(engagementId, item.id, r.id, f.id),
        replyId: r.id,
        pageCount: f.pageCount ?? null,
      } satisfies ThreadFile,
      from: r.authorName ?? "",
      at: messageTime(r.createdAt),
      opening,
    });
  const opening = thread?.replies.find((r) => r.opening && !r.deleted);
  const first: Message = {
    id: `${item.id}-request`,
    kind: "team",
    name: ask?.raisedByName ?? thread?.ask.raisedBy ?? "",
    about: about("team", ask?.raisedByName ?? thread?.ask.raisedBy ?? ""),
    at: item.sentAt ?? ask?.raisedAt ?? thread?.ask.raisedAt ?? "",
    text: draft ? "" : (item.text ?? ""),
    files: opening ? opening.files.map(fileOf(opening, true)) : [],
  };
  const replies = (thread?.replies ?? [])
    .filter((r) => !r.opening)
    .map((r) => ({
      id: r.id,
      kind: r.authorKind,
      name: r.authorName ?? "",
      about: about(r.authorKind, r.authorName ?? ""),
      at: r.createdAt,
      text: r.body ?? "",
      files: r.files.map(fileOf(r, false)),
      deleted: r.deleted,
      mine: Boolean(myUserId && r.authorUserId === myUserId && r.authorKind === "team"),
    }));
  return draft && first.files.length === 0 ? replies : [first, ...replies];
}

export function Conversation({
  messages,
  renderFile,
  onDeleteReply,
}: {
  messages: Message[];
  renderFile: (file: ChatFile) => ReactNode;
  onDeleteReply: (replyId: string) => Promise<void>;
}) {
  if (!messages.length) return null;
  return (
    <ol className="s1-reqthread__messages" aria-label={T.conversation}>
      {messages.map((message) => (
        <MessageRow key={message.id} message={message} renderFile={renderFile} onDelete={message.mine ? () => onDeleteReply(message.id) : undefined} />
      ))}
    </ol>
  );
}

function MessageRow({
  message,
  renderFile,
  onDelete,
}: {
  message: Message;
  renderFile: (file: ChatFile) => ReactNode;
  onDelete?: () => Promise<void>;
}) {
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  if (message.deleted || message.kind === "system") {
    return (
      <li className="s1-reqthread__system">
        <span className="s1-muted">{message.deleted ? T.replyDeleted : `${message.text} · ${messageTime(message.at)}`}</span>
      </li>
    );
  }
  return (
    <li className="s1-reqthread__msg">
      <Badge kind={message.kind} name={message.name} />
      <div className="s1-reqthread__body">
        <div className="s1-reqthread__who">
          <strong>{message.name}</strong>
          {message.kind === "client" ? <span className="s1-chip">{T.client}</span> : null}
          {message.about ? <span className="s1-muted">{message.about}</span> : null}
          <span className="s1-muted">{messageTime(message.at)}</span>
          {onDelete ? (
            confirming ? (
              <span role="group" aria-label={T.deleteReplyAsk}>
                <span className="s1-muted">{T.deleteReplyAsk}</span>
                <button
                  className="s1-button s1-button--compact"
                  type="button"
                  disabled={deleting}
                  onClick={() => {
                    setDeleting(true);
                    setProblem(null);
                    onDelete()
                      .catch((error: unknown) => setProblem(said(error)))
                      .finally(() => {
                        setDeleting(false);
                        setConfirming(false);
                      });
                  }}
                >
                  {T.deleteReply}
                </button>
                <button className="s1-button s1-button--compact" type="button" autoFocus onClick={() => setConfirming(false)}>
                  {T.keep}
                </button>
              </span>
            ) : (
              <button className="s1-linklike" type="button" onClick={() => setConfirming(true)}>
                {T.deleteReply}
              </button>
            )
          ) : null}
        </div>
        {problem ? (
          <p className="s1-field-error" role="alert">
            {problem}
          </p>
        ) : null}
        {/* Text only: what either side typed is never markup. */}
        {message.text ? <p className="s1-reqthread__text">{message.text}</p> : null}
        {message.files.map((file) => (
          <Fragment key={file.file.id}>{renderFile(file)}</Fragment>
        ))}
      </div>
    </li>
  );
}
