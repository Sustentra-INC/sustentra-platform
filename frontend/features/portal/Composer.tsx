"use client";

import { useId, useRef, useState, type FormEvent } from "react";

import { fileMeta } from "../s1/requests/threads";
import { UPLOAD_ACCEPT } from "../s1/constants/uploads";
import { newId, postReply } from "./api";
import { fileProblem, problemText, replyFilesProblem } from "./files";
import { PORTAL_TEXT } from "./text";
import styles from "./portal.module.css";

/** The reply box. One submit has one key: pressing Send again after a failure sends the same reply, never a second. */
export function Composer({
  engagementId,
  askId,
  onSent,
  onRefused,
}: {
  engagementId: string;
  askId: string;
  onSent: () => void;
  onRefused: (error: unknown) => void;
}) {
  const id = useId();
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [problems, setProblems] = useState<string[]>([]);
  const [sending, setSending] = useState(false);
  const key = useRef<string | null>(null);
  const busy = useRef(false);
  const picker = useRef<HTMLInputElement>(null);

  // A changed reply is a new submit.
  const changed = () => {
    key.current = null;
    setProblems([]);
  };

  function add(picked: File[]) {
    changed();
    const refused = picked.map(fileProblem).filter((p): p is string => p !== null);
    setFiles((now) => [...now, ...picked.filter((f) => !fileProblem(f))]);
    setProblems(refused);
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    if (busy.current) return;
    const stop = !text.trim() && files.length === 0 ? PORTAL_TEXT.emptyReply : replyFilesProblem(files);
    if (stop) return setProblems([stop]);
    busy.current = true;
    setSending(true);
    setProblems([]);
    key.current ??= newId();
    try {
      await postReply(engagementId, askId, text, files, key.current);
      key.current = null;
      setText("");
      setFiles([]);
      onSent();
    } catch (error) {
      setProblems([problemText(error)]);
      onRefused(error);
    } finally {
      busy.current = false;
      setSending(false);
    }
  }

  return (
    <form className="s1-reqthread__composer" onSubmit={send}>
      <label className="s1-field-label" htmlFor={id}>
        {PORTAL_TEXT.replyLabel}
      </label>
      <textarea
        id={id}
        className="s1-textarea"
        rows={3}
        maxLength={10000}
        value={text}
        readOnly={sending}
        onChange={(e) => {
          changed();
          setText(e.target.value);
        }}
      />
      {files.length ? (
        <ul className="s1-reqthread__pending">
          {files.map((file, i) => (
            <li key={`${file.name}-${i}`} className="s1-reqthread__file">
              <span className="s1-reqthread__file-name">
                <strong>{file.name}</strong>
                <span className="s1-muted">{fileMeta(file)}</span>
              </span>
              <button
                type="button"
                className="s1-button s1-button--compact"
                aria-label={PORTAL_TEXT.removeFile(file.name)}
                disabled={sending}
                onClick={() => {
                  changed();
                  setFiles(files.filter((_, j) => j !== i));
                }}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {problems.map((problem) => (
        <p key={problem} className={`s1-field-error ${styles.wrap}`} role="alert">
          {problem}
        </p>
      ))}
      <div className="s1-reqthread__bar">
        <input
          ref={picker}
          type="file"
          multiple
          hidden
          accept={UPLOAD_ACCEPT}
          data-testid="reply-files"
          onChange={(e) => {
            add(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
        <button type="button" className="s1-button" disabled={sending} onClick={() => picker.current?.click()}>
          {PORTAL_TEXT.attach}
        </button>
        <button type="submit" className="s1-button s1-button--pri" disabled={sending}>
          {sending ? PORTAL_TEXT.sending : PORTAL_TEXT.send}
        </button>
      </div>
    </form>
  );
}
