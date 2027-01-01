"use client";

import { useEffect, useMemo, useRef, useState, type RefObject } from "react";

import type { SendMessage } from "../api/requests";
import { NOT_SAVED_TITLE } from "../requests/maybePromise";
import type { EngagementConfig } from "../types";
import type { Ask } from "../types/requests";
import { assembleMessage, buildLines } from "./sendMessage";
import { T } from "./text";

/** Today's send window: the message for the chosen drafts, to the Setup client contacts ticked in "To". With more than
 *  one draft, each can be left out; they go as one numbered request. */
export function SendPanel({
  engagement,
  drafts,
  problem,
  pending,
  kept,
  onKeep,
  onClose,
  onSend,
  onCopied,
  opener,
}: {
  /** What opened the window: the keyboard goes back there. */
  opener: RefObject<HTMLElement | null>;
  engagement: EngagementConfig;
  drafts: Ask[];
  problem: string | null;
  pending: boolean;
  /** The subject and message as typed before: kept by the page, so closing the window loses nothing. */
  kept?: { subject?: string; body?: string };
  onKeep: (next: { subject?: string; body?: string }) => void;
  onClose: () => void;
  onSend: (askIds: string[], lineNumbers: Record<string, number>, message?: SendMessage) => void;
  onCopied: () => void;
}) {
  const year = engagement.reportingPeriod.start.slice(0, 4);
  const emissions = year ? `${year} emissions` : "emissions";
  const contactFirst = (engagement.clientContact?.name ?? "there").split(" ")[0];
  const verifierName =
    (engagement.engagementTeam ?? []).find((m) => m.login === engagement.signedInLogin)?.name ?? engagement.signedInName ?? "the verification team";

  const [left, setLeft] = useState<string[]>([]);
  const asks = drafts.filter((a) => !left.includes(a.id));
  const built = useMemo(() => buildLines(asks), [asks]);
  const assembled = assembleMessage(
    `Hi ${contactFirst},\n\nThanks for the materials so far. To finish verifying ${engagement.clientName}'s ${emissions}, could you help with the items below?`,
    `Send these whenever you can, and tell me if anything's unclear.\n\nBest,\n${verifierName}`,
    built
  );
  const subject = kept?.subject ?? `${engagement.clientName}: ${emissions} verification`;
  // Null until the person edits it: the message then follows the drafts ticked.
  const edited = kept?.body ?? null;
  const body = edited ?? assembled;
  // Only a contact the server knows (it has an id) can be written to.
  const contacts = (engagement.clientContacts ?? []).filter((c) => c.id);
  const [chosen, setChosen] = useState<string[]>(() => (contacts[0]?.id ? [contacts[0].id] : []));
  // Mailed by hand: recording that must not email the client a second time.
  const [mailed, setMailed] = useState(false);
  const recordOnly = contacts.length === 0 || chosen.length === 0 || mailed;
  const recipient = contacts.length
    ? contacts.filter((c) => chosen.includes(c.id!)).map((c) => c.email).join(",")
    : (engagement.clientContact?.email ?? "");
  const orderedIds = built.flatMap((l) => l.askIds);
  const lineNumbers: Record<string, number> = {};
  built.forEach((line, i) => line.askIds.forEach((id) => (lineNumbers[id] = i + 1)));
  // A typed message is not thrown away by a stray click: only Cancel closes then.
  const untouched = edited === null;
  // The keyboard stays in the window while it is open, and goes back to what opened it.
  const box = useRef<HTMLElement>(null);
  useEffect(() => {
    const from = opener.current;
    if (!box.current?.contains(document.activeElement)) box.current?.focus();
    const hold = (e: KeyboardEvent) => {
      if (e.key !== "Tab" || !box.current) return;
      const all = [...box.current.querySelectorAll<HTMLElement>("input, textarea, a[href], button:not([disabled])")];
      const at = all.indexOf(document.activeElement as HTMLElement);
      const next = e.shiftKey ? (at <= 0 ? all.length - 1 : at - 1) : at < 0 || at === all.length - 1 ? 0 : at + 1;
      e.preventDefault();
      all[next]?.focus();
    };
    window.addEventListener("keydown", hold);
    return () => {
      window.removeEventListener("keydown", hold);
      if (from?.isConnected) from.focus();
    };
  }, [opener]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && untouched && !pending) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [untouched, pending, onClose]);

  return (
    <div className="s1-modal-scrim" role="presentation" onClick={() => untouched && !pending && onClose()}>
      <aside ref={box} tabIndex={-1} className="s1-req-panel" role="dialog" aria-modal="true" aria-label={T.sendPanel.label} onClick={(e) => e.stopPropagation()}>
        <div className="s1-req-panel__head">
          <strong>{T.sendPanel.heading(asks.length, engagement.clientContact?.name ?? T.sendPanel.theClient)}</strong>
        </div>
        {drafts.length > 1 ? (
          <div className="s1-setup-field">
            {drafts.map((a) => (
              <label key={a.id} className="s1-req-panel__to">
                <input
                  className="s1-checkbox"
                  type="checkbox"
                  checked={!left.includes(a.id)}
                  onChange={() => setLeft((cur) => (cur.includes(a.id) ? cur.filter((x) => x !== a.id) : [...cur, a.id]))}
                />
                <span>{a.source.itemLabel}</span>
              </label>
            ))}
          </div>
        ) : null}
        {contacts.length ? (
          <div className="s1-setup-field" role="group" aria-label={T.sendPanel.to}>
            <span>{T.sendPanel.to}</span>
            {contacts.map((c) => (
              <label key={c.id} className="s1-req-panel__to">
                <input
                  className="s1-checkbox"
                  type="checkbox"
                  autoFocus={c === contacts[0]}
                  checked={chosen.includes(c.id!)}
                  onChange={() => setChosen((cur) => (cur.includes(c.id!) ? cur.filter((x) => x !== c.id) : [...cur, c.id!]))}
                />
                <span>{c.name}</span>
                <span className="s1-muted">{c.email}</span>
              </label>
            ))}
          </div>
        ) : (
          <label className="s1-setup-field">
            <span>{T.sendPanel.to}</span>
            <input className="s1-input" value={recipient} readOnly />
          </label>
        )}
        <label className="s1-setup-field">
          <span>{T.sendPanel.subject}</span>
          <input className="s1-input" value={subject} onChange={(e) => onKeep({ subject: e.target.value })} />
        </label>
        <label className="s1-setup-field">
          <span>{T.sendPanel.message}</span>
          <textarea className="s1-textarea s1-num" rows={12} value={body} onChange={(e) => onKeep({ body: e.target.value })} />
        </label>
        {problem ? (
          <div className="s1-system-banner" role="alert">
            <strong>{NOT_SAVED_TITLE}</strong>
            <span>{problem}</span>
          </div>
        ) : null}
        <div className="s1-modal__actions">
          <button className="s1-button" type="button" disabled={pending} onClick={onClose}>
            {T.cancel}
          </button>
          <button className="s1-button" type="button" onClick={() => void navigator.clipboard?.writeText(body).then(onCopied, () => undefined)}>
            {T.sendPanel.copy}
          </button>
          <a
            className="s1-button"
            onClick={() => setMailed(true)}
            href={`mailto:${encodeURIComponent(recipient)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`}
          >
            {T.sendPanel.openInMail}
          </a>
          <button
            className="s1-button s1-button--pri"
            type="button"
            disabled={pending || asks.length === 0}
            onClick={() =>
              onSend(orderedIds, lineNumbers, contacts.length && !recordOnly ? { subject, body, recipients: chosen.map((contactId) => ({ contactId })) } : undefined)
            }
          >
            {pending ? T.sending : recordOnly ? T.sendPanel.record : T.send}
          </button>
        </div>
      </aside>
    </div>
  );
}
