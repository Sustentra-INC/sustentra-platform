"use client";

import { useState } from "react";

import { Dialog } from "../s1/components/Dialog";
import { fileMeta } from "../s1/requests/threads";
import { Badge } from "./Badge";
import { fetchFile, pagePath, previewPath, type PortalFile, type PortalReply, type PortalThread } from "./api";
import { messageTime } from "./format";
import { PORTAL_TEXT } from "./text";
import styles from "./portal.module.css";

interface Message {
  id: string;
  kind: PortalReply["kind"];
  name: string | null;
  at: string | null;
  text: string;
  files: { reply: string; file: PortalFile }[];
}

const filesOf = (reply: PortalReply) => reply.files.map((file) => ({ reply: reply.id, file }));

/** The request as the first message, then the replies. Files added with the request arrive as an empty team reply
 *  from before it was sent: they belong to the first message. */
export function messagesOf(thread: PortalThread, auditor: string): Message[] {
  const { request } = thread;
  const [first, ...rest] = thread.replies;
  const opening =
    first && first.kind === "team" && !first.body && request.sentAt && first.createdAt <= request.sentAt ? first : null;
  const original: Message = {
    id: request.id,
    kind: "team",
    name: opening?.authorName ?? auditor,
    at: request.sentAt ?? request.createdAt,
    text: request.text ?? "",
    files: opening ? filesOf(opening) : [],
  };
  return [
    original,
    ...(opening ? rest : thread.replies).map((r) => ({
      id: r.id,
      kind: r.kind,
      name: r.authorName,
      at: r.createdAt,
      text: r.body ?? "",
      files: filesOf(r),
    })),
  ];
}

export function Conversation({
  engagementId,
  askId,
  thread,
  auditor,
  onRefused,
}: {
  engagementId: string;
  askId: string;
  thread: PortalThread;
  auditor: string;
  /** A file was refused: access may have been removed. */
  onRefused: (error: unknown) => void;
}) {
  const [preview, setPreview] = useState<{ reply: string; file: PortalFile } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function download(reply: string, file: PortalFile) {
    setProblem(null);
    try {
      const url = URL.createObjectURL(await fetchFile(engagementId, askId, reply, file.id));
      const link = document.createElement("a");
      link.href = url;
      link.download = file.name;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setProblem(PORTAL_TEXT.fileGone);
      onRefused(error);
    }
  }

  return (
    <>
      <ol className="s1-reqthread__messages">
        {messagesOf(thread, auditor).map((message) =>
          message.kind === "system" ? (
            <li key={message.id} className="s1-reqthread__system">
              <span className="s1-muted">
                {message.text} · {messageTime(message.at)}
              </span>
            </li>
          ) : (
            <li key={message.id} className="s1-reqthread__msg">
              <Badge kind={message.kind} name={message.name} />
              <div className="s1-reqthread__body">
                <div className="s1-reqthread__who">
                  <strong className={styles.wrap}>{message.name}</strong>
                  <span className="s1-muted">{messageTime(message.at)}</span>
                </div>
                {/* Text only: what either side typed is never markup. */}
                {message.text ? <p className="s1-reqthread__text">{message.text}</p> : null}
                {message.files.map(({ reply, file }) => (
                  <div key={file.id} className="s1-reqthread__file">
                    <span className="s1-reqthread__file-name">
                      <strong>{file.name}</strong>
                      <span className="s1-muted">{fileMeta(file)}</span>
                    </span>
                    <span className="s1-reqthread__file-actions">
                      {canPreview(file) ? (
                        <button
                          type="button"
                          className="s1-button s1-button--compact"
                          aria-label={`${PORTAL_TEXT.preview} ${file.name}`}
                          onClick={() => setPreview({ reply, file })}
                        >
                          {PORTAL_TEXT.preview}
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="s1-button s1-button--compact"
                        aria-label={`${PORTAL_TEXT.download} ${file.name}`}
                        onClick={() => void download(reply, file)}
                      >
                        {PORTAL_TEXT.download}
                      </button>
                    </span>
                  </div>
                ))}
              </div>
            </li>
          )
        )}
      </ol>
      {problem ? (
        <p className={`s1-field-error ${styles.pad}`} role="alert">
          {problem}
        </p>
      ) : null}
      {preview ? (
        <Dialog title={preview.file.name} size="md" onClose={() => setPreview(null)} closeOnScrim>
          <Preview engagementId={engagementId} askId={askId} reply={preview.reply} file={preview.file} />
        </Dialog>
      ) : null}
    </>
  );
}

const isImage = (file: PortalFile) => file.type === "image/png" || file.type === "image/jpeg";
const canPreview = (file: PortalFile) => isImage(file) || (file.type === "application/pdf" && Boolean(file.pageCount));

/** Pictures only: an image itself, or a PDF's pages as the server draws them. */
function Preview({ engagementId, askId, reply, file }: { engagementId: string; askId: string; reply: string; file: PortalFile }) {
  const sources = isImage(file)
    ? [previewPath(engagementId, askId, reply, file.id)]
    : Array.from({ length: file.pageCount ?? 0 }, (_, i) => pagePath(engagementId, askId, reply, file.id, i + 1));
  return (
    <div className={styles.preview} tabIndex={0}>
      {sources.map((src, i) => (
        <PreviewPage key={src} src={src} alt={`${file.name} ${i + 1}`} />
      ))}
    </div>
  );
}

/** One page: loaded when scrolled to (it keeps a page's height until then), and it fails on its own. */
function PreviewPage({ src, alt }: { src: string; alt: string }) {
  const [state, setState] = useState<"loading" | "shown" | "failed">("loading");
  if (state === "failed")
    return (
      <p className="s1-field-error" role="alert">
        {PORTAL_TEXT.fileGone}
      </p>
    );
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      className={state === "loading" ? styles.pageWaiting : undefined}
      src={src}
      alt={alt}
      loading="lazy"
      onLoad={() => setState("shown")}
      onError={() => setState("failed")}
    />
  );
}
