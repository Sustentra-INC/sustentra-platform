"use client";

import { createContext, useContext, useEffect, useRef } from "react";

import { ApiError } from "../../../../lib/api";
import { NUMBER_FIELDS, type FieldId } from "../../api/findingsPage";
import { signoffCode } from "../../api/signoffs";
import { userFacingApiError } from "../../api/s1Backend";
import { formatSavedAt } from "../../utils/formatSavedAt";
import { save, settleConflict, type, useField } from "./drafts";

/** How long after the last keystroke a field saves by itself. */
export const SAVE_AFTER_MS = 1500;

export interface FieldsContextValue {
  /** The drafts' scope: person and engagement. */
  scope: string;
  engagementId: string;
  readOnly: boolean;
  /** The saved values are not known (still reading, or the read failed): no field takes typing over what it cannot see. */
  unread: boolean;
  onRefused: (error: unknown) => void;
  onSaved: () => void;
}

export const FieldsContext = createContext<FieldsContextValue | null>(null);

function reason(error: unknown): string {
  const code = signoffCode(error);
  if (code === "value_too_long") return "At most 20,000 characters.";
  if (code === "invalid_number") return "Enter a number.";
  if (code === "engagement_archived") return "This engagement is archived.";
  if (error instanceof ApiError && code === "invalid_value") return "The text has a character that can’t be saved.";
  return userFacingApiError(error);
}

/** One field a person fills: it saves itself shortly after typing stops and on leaving it. */
export function FieldInput({ field, label, showLabel = true }: { field: FieldId; label: string; showLabel?: boolean }) {
  const ctx = useContext(FieldsContext) as FieldsContextValue;
  const { saved, draft } = useField(ctx.scope, field);
  const number = (NUMBER_FIELDS as readonly string[]).includes(field);
  const timer = useRef<number | null>(null);
  const latest = useRef(ctx);
  useEffect(() => {
    latest.current = ctx;
  });

  const send = () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    const now = latest.current;
    if (!now.readOnly) void save(now.scope, now.engagementId, field, now.onRefused, now.onSaved);
  };
  // Leaving the page with a field still waiting for its pause: it is sent now.
  useEffect(
    () => () => {
      if (timer.current === null) return;
      window.clearTimeout(timer.current);
      const now = latest.current;
      void save(now.scope, now.engagementId, field, now.onRefused, now.onSaved);
    },
    [field]
  );

  const change = (value: string) => {
    type(ctx.scope, field, value);
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(send, SAVE_AFTER_MS);
  };
  const id = `s1-fc-${field}`;
  const failed = Boolean(draft?.theirs || draft?.problem);
  const problemId = `${id}-problem`;
  const props = {
    id,
    dir: "auto" as const,
    "aria-invalid": failed || undefined,
    "aria-describedby": failed ? problemId : undefined,
    value: draft?.value ?? saved?.value ?? "",
    readOnly: ctx.readOnly || ctx.unread,
    "aria-label": showLabel ? undefined : label,
    onChange: (event: { target: { value: string } }) => change(event.target.value),
    onBlur: () => {
      if (draft) send();
    },
  };

  return (
    <div className="s1-fc-field">
      {showLabel ? (
        <label className="s1-field-label" htmlFor={id}>
          {label}
        </label>
      ) : null}
      {number ? <input {...props} className="s1-input s1-fc-number" type="text" inputMode="decimal" /> : <textarea {...props} className="s1-textarea" rows={3} />}
      {draft?.theirs ? (
        <div className="s1-fc-conflict" role="alert">
          <span id={problemId} className="s1-fc-problem">
            {/* With nothing typed there is nothing of theirs to save or keep: only the other person's text to take. */}
            {draft.untyped ? "" : "Not saved. "}Changed by {draft.theirs.updated_by}
            {draft.theirs.updated_at ? ` · ${formatSavedAt(draft.theirs.updated_at)}` : ""}
          </span>
          <blockquote className="s1-fc-theirs" dir="auto">{draft.theirs.value}</blockquote>
          <span className="s1-fc-actions">
            {draft.untyped ? null : (
              <button
                type="button"
                className="s1-button s1-button--compact"
                disabled={ctx.readOnly}
                onClick={() => {
                  settleConflict(ctx.scope, field, "mine");
                  send();
                }}
              >
                Keep mine
              </button>
            )}
            <button type="button" className="s1-button s1-button--compact" onClick={() => settleConflict(ctx.scope, field, "theirs")}>
              Use theirs
            </button>
          </span>
        </div>
      ) : draft?.problem ? (
        <span id={problemId} className="s1-fc-problem" role="alert">
          Not saved: {reason(draft.problem)}{" "}
          <button className="s1-linklike" type="button" onClick={send}>
            Retry
          </button>
        </span>
      ) : draft?.saving ? (
        <span className="s1-fc-saved" role="status">
          Saving…
        </span>
      ) : !draft && saved?.updated_by && saved.updated_at ? (
        <span className="s1-fc-saved">
          Saved by {saved.updated_by} · {formatSavedAt(saved.updated_at)}
        </span>
      ) : null}
    </div>
  );
}
