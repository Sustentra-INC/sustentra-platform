"use client";

import { useId, useRef, type FormEvent } from "react";

import { fileMeta } from "../s1/requests/threads";
import { UPLOAD_ACCEPT } from "../s1/constants/uploads";
import type { Draft, PortalStore } from "./store";
import { PORTAL_TEXT } from "./text";
import styles from "./portal.module.css";

/** The reply box. What is in it, and the send itself, live in the store, so leaving the request loses nothing. */
export function Composer({
  store,
  draft,
  about,
  onRefused,
}: {
  store: PortalStore;
  draft: Draft;
  about: { engagementName: string; title: string };
  onRefused: (error: unknown) => void;
}) {
  const id = useId();
  const picker = useRef<HTMLInputElement>(null);
  const { engagementId, askId, text, files, problems, sending } = draft;

  function send(event: FormEvent) {
    event.preventDefault();
    void store.send(engagementId, askId, about, onRefused);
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
        onChange={(e) => store.type(engagementId, askId, e.target.value, about)}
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
                onClick={() => store.detach(engagementId, askId, i)}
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
            store.attach(engagementId, askId, Array.from(e.target.files ?? []), about);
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
