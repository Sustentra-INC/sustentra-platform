"use client";

import { useRef, useState } from "react";

import { Dropdown } from "../components/Dropdown";
import { IconClose, IconCloudUpload, IconSend } from "../components/icons";
import { attachProblem, fileMeta } from "../requests/threads";
import type { ReminderDays } from "./api";
import { fileExt } from "./FileActions";
import type { Draft } from "./pageState";
import { T } from "./text";
import styles from "./requests.module.css";

/** The Attach file control (PDF, Excel, CSV, PNG or JPG, 25 MB at most) over files the caller keeps. */
export function Attach({ files, onChange, disabled }: { files: File[]; onChange: (files: File[]) => void; disabled?: boolean }) {
  const [problem, setProblem] = useState<string | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  return (
    <>
      {files.length ? (
        <ul className="s1-reqthread__pending" aria-label={T.filesToSend}>
          {files.map((f, i) => (
            <li key={`${f.name}-${i}`} className="s1-reqthread__file">
              <span aria-hidden className={`s1-et-doc-tag s1-batch__tag--${fileExt(f.name)}`}>
                {fileExt(f.name).toUpperCase()}
              </span>
              <span className="s1-reqthread__file-name">
                <strong>{f.name}</strong>
                <span className="s1-muted">{fileMeta(f)}</span>
              </span>
              <span className="s1-reqthread__file-actions">
                <button
                  className="s1-button s1-button--icon"
                  type="button"
                  aria-label={T.remove(f.name)}
                  disabled={disabled}
                  onClick={() => onChange(files.filter((_, j) => j !== i))}
                >
                  <IconClose size={14} aria-hidden />
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {problem ? (
        <p className="s1-field-error" role="alert">
          {problem}
        </p>
      ) : null}
      <span>
        <input
          ref={picker}
          className="s1-file-input"
          type="file"
          multiple
          tabIndex={-1}
          aria-hidden="true"
          accept=".pdf,.xlsx,.xls,.csv,.png,.jpg,.jpeg"
          onChange={(e) => {
            const picked = [...(e.target.files ?? [])];
            e.target.value = "";
            setProblem(picked.map(attachProblem).find(Boolean) ?? null);
            onChange([...files, ...picked.filter((f) => !attachProblem(f))]);
          }}
        />
        <button className="s1-button s1-button--soft s1-button--compact" type="button" disabled={disabled} onClick={() => picker.current?.click()}>
          <IconCloudUpload size={15} aria-hidden /> {T.attach}
        </button>
      </span>
    </>
  );
}

/**
 * The box under the conversation. A draft: "What is needed", editable, and Send. With the client: a reply or a chaser,
 * with files. What is typed belongs to this request (pageState), so it is still here after looking at another.
 */
export function MessageBox({
  askId,
  mode,
  savedText,
  draft,
  reminderDays,
  onDraft,
  onReminder,
  onSave,
  onSend,
}: {
  askId: string;
  mode: "draft" | "reply" | "chase";
  /** A draft's stored "What is needed". */
  savedText: string;
  draft: Draft;
  reminderDays: ReminderDays;
  onDraft: (patch: Draft) => void;
  onReminder: (days: ReminderDays) => void;
  /** A draft's "Save" of the edited text. */
  onSave: () => void;
  onSend: () => void;
  /** Piece 9 (Sustentra's AI): "Improve draft" and the chaser as grey text. Nothing is drawn for them yet. */
  onImprove?: (text: string) => Promise<string>;
  suggestion?: string;
}) {
  const isDraft = mode === "draft";
  const label = isDraft ? T.whatIsNeeded : mode === "reply" ? T.replyToClient : T.chaseClient;
  const text = isDraft ? (draft.need ?? savedText) : (draft.text ?? "");
  const files = draft.files ?? [];
  const busy = Boolean(draft.busy);
  const changed = isDraft && draft.need !== undefined && draft.need.trim() !== savedText;
  const empty = !text.trim() && (isDraft || files.length === 0);
  const labelId = `reminder-${askId}`;
  return (
    <div className={styles.box}>
      <label className={styles.box}>
        <span className="s1-field-label">{label}</span>
        <textarea
          className="s1-textarea"
          rows={4}
          maxLength={isDraft ? 2000 : 10000}
          value={text}
          readOnly={busy}
          onChange={(e) => onDraft(isDraft ? { need: e.target.value, problem: null } : { text: e.target.value, key: null, problem: null })}
        />
      </label>
      {isDraft ? null : <Attach files={files} disabled={busy} onChange={(next) => onDraft({ files: next, key: null, problem: null })} />}
      {draft.problem ? (
        <p className="s1-field-error" role="alert">
          {draft.problem}
        </p>
      ) : null}
      <div className={styles.boxBar}>
        <div className={styles.boxEnd}>
          <span id={labelId} className="s1-field-label">
            {T.reminder}
          </span>
          <div className={styles.reminderPick}>
            <Dropdown
              value={reminderDays === null ? "off" : String(reminderDays)}
              onChange={(v) => onReminder(v === "off" ? null : (Number(v) as ReminderDays))}
              options={T.reminders}
              labelId={labelId}
            />
          </div>
          {changed ? (
            <button className="s1-button" type="button" disabled={busy || !text.trim()} onClick={onSave}>
              {T.save}
            </button>
          ) : null}
          <button className="s1-button s1-button--pri" type="button" disabled={busy || empty} onClick={onSend}>
            <IconSend size={14} aria-hidden /> {draft.busy === "reply" ? T.sending : T.send}
          </button>
        </div>
      </div>
    </div>
  );
}
