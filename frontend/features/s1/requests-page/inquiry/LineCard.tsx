"use client";

import { useState } from "react";

import { Dropdown } from "../../components/Dropdown";
import { IconChevronDown, IconSend } from "../../components/icons";
import { NOT_SAVED_TITLE } from "../../requests/maybePromise";
import type { EngagementConfig } from "../../types";
import { formatPeriod } from "../../utils/formatPeriod";
import { initials } from "../../utils/personAvatar";
import { dayOf, shortDay } from "../format";
import { StatusMark } from "../marks";
import type { LineEdits } from "../pageState";
import { T } from "../text";
import type { Line } from "./api";
import type { Inquiry } from "./useInquiry";
import styles from "../requests.module.css";

export interface LineCardProps {
  line: Line;
  engagement: EngagementConfig;
  edits: LineEdits;
  problem: string | null;
  inquiry: Inquiry;
  /** The request drafted for this line's gap, when the list has it. */
  request: { number: number | null; open: () => void } | null;
  onSent: () => void;
  onOpenDocument?: (documentId: string) => void;
  onOpenSupporting?: () => void;
}

/** A team member's initials, with the full name on hover and for screen readers when the team list has it. */
function Initials({ value, engagement }: { value: string; engagement: EngagementConfig }) {
  const name = (engagement.engagementTeam ?? []).find((m) => (m.initials || initials(m.name)) === value)?.name;
  return name ? (
    <abbr className={styles.initials} title={name} aria-label={name}>
      {value}
    </abbr>
  ) : (
    <span>{value}</span>
  );
}

/** Today as a plain date where the person is: due dates are plain dates too, so nothing is shifted. */
const today = () => {
  const now = new Date();
  return [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
};

/** The open line on the right: editable in Build (row 12), read only but for Due in Track (rows 13 and 14). */
export function LineCard(props: LineCardProps) {
  const { line, engagement, edits, problem, inquiry } = props;
  const busy = inquiry.busy[line.id];
  const draft = line.state === "draft";
  const value = (key: "document" | "category" | "facility" | "period" | "message") => edits[key] ?? line[key];
  const due = edits.due !== undefined ? (edits.due ?? "") : (line.due ?? "");
  const leave = () => void inquiry.flush(line.id);
  const alert = problem ? (
    <p className="s1-field-error" role="alert">
      {problem}
    </p>
  ) : null;

  const text = (key: "document" | "category" | "facility" | "period", label: string, max: number, placeholder?: string) => (
    <label className="s1-setup-field">
      <span>{label}</span>
      <input
        className="s1-input"
        maxLength={max}
        placeholder={placeholder}
        autoFocus={key === "document" && !line.document && line.source.addedBy !== null}
        readOnly={Boolean(busy)}
        value={value(key)}
        onChange={(e) => inquiry.edit(line.id, { [key]: e.target.value })}
        onBlur={leave}
      />
    </label>
  );
  const dueField = (
    <label className="s1-setup-field">
      <span>{T.inquiry.due}</span>
      <input
        className="s1-input"
        type="date"
        readOnly={Boolean(busy)}
        value={due}
        onChange={(e) => inquiry.edit(line.id, { due: e.target.value || null })}
        onBlur={leave}
      />
    </label>
  );

  const head = (
    <div className={styles.cardHead}>
      <StatusMark status={line.status} />
      {draft ? (
        <span className="s1-muted">
          {line.source.suggested ? (
            T.inquiry.suggestedBy
          ) : (
            <>
              {T.inquiry.addedBy} <Initials value={line.source.addedBy ?? ""} engagement={engagement} />
            </>
          )}
        </span>
      ) : null}
    </div>
  );

  if (draft) {
    const contacts = (engagement.clientContacts ?? []).filter((c) => c.id);
    const options = contacts.map((c) => ({ value: c.id!, label: [c.name, c.title].filter(Boolean).join(" · ") }));
    if (line.to && !contacts.some((c) => c.id === line.to!.id)) options.push({ value: line.to.id, label: line.to.name });
    const contactId = edits.contactId !== undefined ? edits.contactId : (line.to?.id ?? null);
    const contact = contacts.find((c) => c.id === contactId)?.name ?? (line.to?.id === contactId ? line.to?.name : undefined);
    const message = value("message");
    const toId = `to-${line.id}`;
    const hintId = `hint-${line.id}`;
    return (
      <section className={styles.card} aria-label={T.inquiry.lineLabel(line.document || T.inquiry.unnamed)}>
        {head}
        {text("document", T.inquiry.columns.document, 200)}
        {text("category", T.inquiry.columns.category, 120)}
        {text("facility", T.inquiry.columns.facility, 120)}
        {text("period", T.inquiry.period, 80, T.inquiry.periodExample)}
        <div className="s1-setup-field">
          <span id={toId}>{T.inquiry.columns.to}</span>
          <Dropdown
            value={contactId ?? ""}
            labelId={toId}
            placeholder={T.inquiry.noContact}
            disabled={Boolean(busy)}
            options={options}
            onChange={(v) => {
              inquiry.edit(line.id, { contactId: v });
              leave();
            }}
          />
        </div>
        {dueField}
        <label className="s1-setup-field">
          <span>{T.inquiry.ask(contact ?? null)}</span>
          <textarea
            className="s1-textarea"
            rows={4}
            maxLength={4000}
            readOnly={Boolean(busy)}
            placeholder={line.draftMessage}
            aria-describedby={!message && line.draftMessage ? hintId : undefined}
            value={message}
            onChange={(e) => inquiry.edit(line.id, { message: e.target.value })}
            onKeyDown={(e) => {
              // Tab turns the grey text into typed text; the next Tab moves on as usual.
              if (e.key !== "Tab" || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || message || !line.draftMessage) return;
              e.preventDefault();
              inquiry.edit(line.id, { message: line.draftMessage });
            }}
            onBlur={leave}
          />
        </label>
        <span id={hintId} className="s1-sr-only">
          {T.inquiry.tabHint}
        </span>
        {alert}
        <div className={styles.boxBar}>
          <button className="s1-button" type="button" disabled={Boolean(busy)} onClick={() => void inquiry.remove(line.id)}>
            {T.inquiry.remove}
          </button>
          <button
            className="s1-button s1-button--pri"
            type="button"
            disabled={Boolean(busy) || !value("document").trim() || !message.trim()}
            onClick={() => void inquiry.send(line.id).then((went) => went && props.onSent())}
          >
            <IconSend size={14} aria-hidden /> {busy === "send" ? T.inquiry.sending : T.inquiry.send}
          </button>
        </div>
      </section>
    );
  }
  return <TrackCard {...props} head={head} alert={alert} dueField={dueField} />;
}

function TrackCard({
  line,
  engagement,
  edits,
  inquiry,
  request,
  onOpenDocument,
  onOpenSupporting,
  head,
  alert,
  dueField,
}: LineCardProps & { head: React.ReactNode; alert: React.ReactNode; dueField: React.ReactNode }) {
  const [unfolded, setUnfolded] = useState(false);
  const busy = Boolean(inquiry.busy[line.id]);
  const done = line.status === "done";
  const arrived = line.received.length > 0;
  const beforeDue = !line.due || today() < line.due;
  // Typed before someone else sent it: kept on screen until the person lets it go.
  const unsaved = Object.entries(edits).filter(([key, v]) => key !== "due" && v !== null && v !== "");

  let notes: { text: string; tone?: string }[];
  if (line.completed) notes = [];
  else if (line.coversPeriod) notes = [{ text: T.inquiry.covers(line.period), tone: styles.good }];
  else if (!arrived) notes = [{ text: T.inquiry.nothingYet }];
  else if (line.missingByFacility.length)
    notes = line.missingByFacility.map((m) => ({ text: T.inquiry.missingAt(m.facility, m.missing), tone: styles.due }));
  else if (line.missing) notes = [{ text: T.inquiry.missing(line.missing), tone: styles.due }];
  else if (line.noDates) notes = [{ text: T.inquiry.noDates, tone: styles.due }];
  else if (done) notes = [];
  else if (line.facility.trim().toLowerCase() === "company-wide") notes = [{ text: T.inquiry.sendersComplete }];
  else notes = [{ text: T.inquiry.receivedNotDone }];

  const fact = (label: string, value: React.ReactNode) => (
    <div>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );

  return (
    <section className={styles.card} aria-label={T.inquiry.lineLabel(line.document)}>
      {head}
      <h2 className={styles.cardTitle}>{line.document}</h2>
      <dl className={styles.facts}>
        {fact(T.inquiry.columns.category, line.category)}
        {fact(T.inquiry.columns.facility, line.facility)}
        {fact(T.inquiry.period, line.period)}
        {fact(T.inquiry.columns.to, line.to?.name)}
        {fact(T.inquiry.sentOn, line.sentAt ? dayOf(line.sentAt) : "")}
      </dl>
      {line.emailResult === "not_sent" ? <p className={styles.wait}>{T.inquiry.noEmail}</p> : null}
      {line.emailResult === "failed" ? <p className={`${styles.wait} ${styles.due}`}>{T.inquiry.emailFailed}</p> : null}
      {beforeDue && !done ? dueField : null}

      <div className={styles.receivedHead}>
        <button
          type="button"
          className={styles.disclose}
          aria-expanded={unfolded && arrived}
          disabled={!arrived}
          onClick={() => setUnfolded((v) => !v)}
        >
          {T.inquiry.received}
          {arrived ? <IconChevronDown size={14} aria-hidden className={unfolded ? styles.turned : undefined} /> : null}
        </button>
        {unfolded && arrived && onOpenSupporting ? (
          <button type="button" className="s1-linklike" onClick={onOpenSupporting}>
            {T.inquiry.supporting}
          </button>
        ) : null}
      </div>
      {unfolded && arrived ? (
        <ul className={styles.received}>
          {line.received.map((file) => (
            <li key={file.documentId}>
              <span className="s1-muted">{dayOf(file.arrivedAt)}</span>
              {onOpenDocument ? (
                <button type="button" className={`s1-linklike ${styles.fileName}`} onClick={() => onOpenDocument(file.documentId)}>
                  {file.fileName}
                </button>
              ) : (
                <span className={styles.fileName}>{file.fileName}</span>
              )}
              {file.noDates ? (
                <span className={styles.due}>{T.inquiry.noDates}</span>
              ) : (
                <span>{formatPeriod(file.start, file.end)}</span>
              )}
            </li>
          ))}
        </ul>
      ) : null}
      <div className={styles.wait}>
        <span className={styles.notes}>
          {notes.map((n) => (
            <span key={n.text} className={n.tone}>
              {n.text}
            </span>
          ))}
          {line.completed ? (
            <span>
              {T.inquiry.markedBy} <Initials value={line.completed.by ?? ""} engagement={engagement} />.
            </span>
          ) : null}
        </span>
        {line.completed ? (
          <button type="button" className="s1-linklike" disabled={busy} onClick={() => void inquiry.mark(line.id, "uncomplete")}>
            {T.inquiry.unmark}
          </button>
        ) : arrived && !done ? (
          <button type="button" className="s1-linklike" disabled={busy} onClick={() => void inquiry.mark(line.id, "complete")}>
            {T.inquiry.markComplete}
          </button>
        ) : null}
      </div>

      {unsaved.length ? (
        <div className="s1-system-banner" role="alert">
          <strong>{NOT_SAVED_TITLE}</strong>
          <span className={styles.typed}>
            {T.inquiry.typed} {unsaved.map(([, v]) => v).join(" · ")}
          </span>
          <button className="s1-button s1-button--compact" type="button" onClick={() => inquiry.forget(line.id)}>
            {T.cancel}
          </button>
        </div>
      ) : null}
      {alert}

      {request || (!done && line.due && beforeDue) ? (
        <div className={`${styles.wait} ${styles.handover}`}>
          {done ? null : request && line.missing && line.due && !beforeDue ? (
            <span>{T.inquiry.drafted(line.missing, shortDay(line.due))}</span>
          ) : line.due && beforeDue ? (
            <span>{T.inquiry.willDraft(shortDay(line.due))}</span>
          ) : null}
          {request ? (
            <button type="button" className="s1-button s1-button--compact" onClick={request.open}>
              {T.request(request.number)}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
