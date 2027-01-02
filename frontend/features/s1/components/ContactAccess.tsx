"use client";

import { useState } from "react";

import { ApiError } from "../../../lib/api";
import { inviteContact, removeContactAccess, resendContactInvite } from "../api/clientContacts";
import { getEngagement } from "../api/engagements";
import type { ClientContact, ContactPortal } from "../types/engagement";
import { ConfirmDialog } from "./ConfirmDialog";
import { ACCESS_TEXT } from "./contactAccessText";

const email = (value: string | undefined) => (value ?? "").trim().toLowerCase();

type Props = { engagementId: string; contact: ClientContact & { id: string } };

/** One saved client contact's portal access. What an action said belongs to that contact only. */
export function ContactAccess(props: Props) {
  return <Access key={`${props.engagementId}:${props.contact.id}`} {...props} />;
}

/** The invite goes to the saved email, so that is checked before sending. */
function Access({ engagementId, contact }: Props) {
  // What an action here answered, until the contact comes back from the server again.
  const [mine, setMine] = useState<{ base: ClientContact["portal"]; email: string; portal: ContactPortal } | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);

  const current = mine && mine.base === contact.portal && mine.email === email(contact.email) ? mine.portal : contact.portal;
  const status = current?.status ?? "none";
  const name = contact.name.trim() || contact.email;
  const keep = (portal: ContactPortal) => setMine({ base: contact.portal, email: email(contact.email), portal });

  async function act(run: () => Promise<void>) {
    if (busy) return; // the buttons are off while one action runs
    setBusy(true);
    setNote(null);
    setProblem(null);
    try {
      await run();
    } catch (error) {
      const detail = error instanceof ApiError ? error.detail : "";
      // A code we know, else the server's own sentence (the invite limits), else the plain failure.
      setProblem(ACCESS_TEXT.codes[detail] ?? (detail.includes(" ") ? detail : ACCESS_TEXT.failed));
    } finally {
      setBusy(false);
    }
  }

  const send = (call: typeof inviteContact) =>
    act(async () => {
      const row = await getEngagement(engagementId);
      const saved = (row.settings?.clientContacts as ClientContact[] | undefined)?.find((c) => c.id === contact.id);
      if (!saved || email(saved.email) !== email(contact.email)) {
        setProblem(ACCESS_TEXT.notSaved);
        return;
      }
      const before = saved.portal?.status;
      const answer = await call(engagementId, contact.id);
      keep(answer.portal);
      const unchanged = call === inviteContact && (before === "invited" || before === "active");
      setNote(unchanged ? ACCESS_TEXT.already : ACCESS_TEXT.sent(saved.email));
    });

  const action = (label: string, onClick: () => void) => (
    <button
      type="button"
      className="s1-button s1-button--compact"
      aria-label={ACCESS_TEXT.forName(label, name)}
      title={contact.email}
      disabled={busy}
      onClick={onClick}
    >
      {label}
    </button>
  );

  return (
    <div className="s1-people__access">
      <span className="s1-muted">{ACCESS_TEXT.state[status]}</span>
      {status === "none" || status === "revoked" ? action(ACCESS_TEXT.give, () => void send(inviteContact)) : null}
      {status === "invited" ? action(ACCESS_TEXT.resend, () => void send(resendContactInvite)) : null}
      {status === "invited" || status === "active" ? action(ACCESS_TEXT.remove, () => setConfirming(true)) : null}
      {note ? (
        <span className="s1-muted" role="status">
          {note}
        </span>
      ) : null}
      {problem ? (
        <span className="s1-field-error" role="alert">
          {problem}
        </span>
      ) : null}
      {confirming ? (
        <ConfirmDialog
          title={ACCESS_TEXT.confirmTitle}
          message={ACCESS_TEXT.confirmMessage(name)}
          confirmLabel={ACCESS_TEXT.remove}
          onCancel={() => setConfirming(false)}
          onConfirm={() => {
            setConfirming(false);
            void act(async () => {
              await removeContactAccess(engagementId, contact.id);
              keep({ ...(current as ContactPortal), status: "revoked" });
            });
          }}
        />
      ) : null}
    </div>
  );
}
