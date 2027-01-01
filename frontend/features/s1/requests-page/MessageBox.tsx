"use client";

import { useRef, useState } from "react";

import { Dropdown } from "../components/Dropdown";
import { IconClose, IconCloudUpload, IconSend } from "../components/icons";
import { attachProblem, fileMeta } from "../requests/threads";
import type { ReminderDays } from "./api";
import { fileExt } from "./FileActions";
import type { Draft } from "./pageState";
import { T } from "./text";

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
  onImprove,
  suggestion,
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
  /** "Improve draft"; absent while Sustentra's AI is not there to ask. */
  onImprove?: (text: string) => void;
  /** The chaser as grey text; Tab turns it into typed text. Never shown over typed words. */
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
  const hintId = `hint-${askId}`;
  const grey = !text && !busy ? suggestion : undefined;
  return (
    <div className="s1-rq-box">
      <label className="s1-rq-box">
        <span className="s1-field-label">{label}</span>
        <textarea
          className="s1-textarea"
          rows={4}
          maxLength={isDraft ? 2000 : 10000}
          value={text}
          readOnly={busy}
          placeholder={grey}
          aria-describedby={grey ? hintId : undefined}
          onChange={(e) => {
            const cleared = e.target.value ? {} : { ai: undefined };
            onDraft(isDraft ? { need: e.target.value === savedText ? undefined : e.target.value, problem: null, ...cleared } : { text: e.target.value, key: null, problem: null, notice: null, ...cleared });
          }}
          onKeyDown={(e) => {
            // Tab turns the grey text into typed text; the next Tab moves on as usual.
            if (e.key !== "Tab" || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || !grey) return;
            e.preventDefault();
            onDraft({ text: grey, key: null, problem: null, ai: "drafted" });
          }}
        />
      </label>
      {grey ? (
        <span id={hintId} className="s1-sr-only">
          {T.inquiry.tabHint}
        </span>
      ) : null}
      {draft.ai && text ? <p className="s1-rq-wait">{draft.ai === "drafted" ? T.aiDrafted : T.aiImproved}</p> : null}
      {isDraft ? null : <Attach files={files} disabled={busy} onChange={(next) => onDraft({ files: next, key: null, problem: null })} />}
      {draft.problem ? (
        <p className="s1-field-error" role="alert">
          {draft.problem}
        </p>
      ) : null}
      <div className="s1-rq-box-bar">
        {onImprove ? (
          <button
            className="s1-button"
            type="button"
            disabled={busy || Boolean(draft.improving) || !text.trim() || text.length > 4000}
            onClick={() => onImprove(text)}
          >
            {T.improve}
          </button>
        ) : null}
        <div className="s1-rq-box-end">
          <span id={labelId} className="s1-field-label">
            {T.reminder}
          </span>
          <div className="s1-rq-reminder-pick">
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
