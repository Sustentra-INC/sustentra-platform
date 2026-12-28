"use client";

import { useRef, useState } from "react";

import type { PeopleAdded, RequestPeople } from "../api/requests";
import type { ClientContact, EngagementConfig } from "../types";
import type { Ask } from "../types/requests";
import { ConfirmDialog } from "./ConfirmDialog";
import { Dialog } from "./Dialog";

/**
 * On an existing request (Sky, 28 Nov): who is on it, and a follow-up to its client contacts. Both can
 * email a real client, so nothing is emailed without a confirmation that names them, and nothing goes by itself.
 */

export interface RequestPeopleActions {
  /** POST .../follow-up with the contacts confirmed. `notified`: how many were emailed (those with portal access). */
  followUp: (askId: string, contacts: string[]) => Promise<{ notified: number }>;
  /** POST .../people: adds to who is on the request. */
  addPeople: (askId: string, people: RequestPeople) => Promise<Pick<PeopleAdded, "contacts_added" | "contacts_emailed">>;
  /** The request as the server holds it now. */
  refresh: (askId: string) => Promise<Ask>;
}

const PORTAL_ONLY = "Only contacts with portal access are emailed.";

const named = (contacts: ClientContact[]) => contacts.map((c) => `${c.name} (${c.email})`).join(", ");

export function RequestPeopleBar({ ask, engagement, actions }: { ask: Ask; engagement: EngagementConfig; actions: RequestPeopleActions }) {
  const contacts = (engagement.clientContacts ?? []).filter((c) => c.id);
  const team = (engagement.engagementTeam ?? []).filter((m) => m.userId);
  const onRequest = contacts.filter((c) => ask.client_contacts?.includes(c.id!));

  const [picking, setPicking] = useState<{ assignees: string[]; contacts: string[] } | null>(null);
  /** What waits for a confirmation that names who is emailed. */
  const [confirm, setConfirm] = useState<
    { kind: "follow"; contacts: ClientContact[]; ids: string[] } | { kind: "people"; people: RequestPeople; message: string } | null
  >(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; problem: boolean } | null>(null);
  // Set at once, so a second click before the screen redraws does nothing.
  const inFlight = useRef(false);

  if (ask.state !== "requested" && ask.state !== "not_yet_sent") return null;

  const run = (call: () => Promise<string | null>) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setSaid(null);
    call()
      .then((text) => setSaid(text ? { text, problem: false } : null))
      .catch((error: unknown) => setSaid({ text: error instanceof Error ? error.message : "That didn't go through.", problem: true }))
      .finally(() => {
        inFlight.current = false;
        setBusy(false);
      });
  };

  // Each window opens on the request as it is now: a colleague may have changed it.
  const openPeople = () =>
    run(async () => {
      await actions.refresh(ask.id);
      setPicking({ assignees: [], contacts: [] });
      return null;
    });

  const openFollowUp = () =>
    run(async () => {
      const now = await actions.refresh(ask.id);
      const ids = now.client_contacts ?? [];
      if (now.state !== "requested" || !ids.length) return "This request has changed, so there is no follow-up to send.";
      setConfirm({ kind: "follow", ids, contacts: contacts.filter((c) => ids.includes(c.id!)) });
      return null;
    });

  const followUp = (ids: string[], asked: ClientContact[]) =>
    run(async () => {
      const { notified } = await actions.followUp(ask.id, ids);
      if (notified >= ids.length) return `Follow-up sent to ${named(asked)}.`;
      return notified === 0
        ? "Nobody was emailed: no client contact on this request has portal access. The follow-up is in the thread."
        : `Emailed ${notified} of ${ids.length} contacts: the others have no portal access.`;
    });

  const save = (people: RequestPeople) =>
    run(async () => {
      const { contacts_added: added, contacts_emailed: emailed } = await actions.addPeople(ask.id, people);
      setPicking(null);
      if (!added || ask.state !== "requested" || emailed >= added) return null;
      return emailed === 0
        ? "Added. No client contact was emailed: none of those added has portal access."
        : `Added. Emailed ${emailed} of ${added} client contacts: the others have no portal access.`;
    });

  const submit = () => {
    if (!picking) return;
    const added = contacts.filter((c) => picking.contacts.includes(c.id!) && !onRequest.includes(c));
    const colleagues = team.filter((m) => picking.assignees.includes(m.userId!) && !ask.assignees?.includes(m.userId!));
    const emailsClients = ask.state === "requested" && added.length > 0;
    const people: RequestPeople = {
      ...(colleagues.length ? { assignees: colleagues.map((m) => m.userId!) } : {}),
      ...(added.length ? { client_contacts: added.map((c) => c.id!) } : {}),
      ...(emailsClients ? { confirmed_contacts: added.map((c) => c.id!) } : {}),
    };
    const message = [
      colleagues.length ? `This emails the team members you add, except yourself: ${colleagues.map((m) => m.name).join(", ")}.` : "",
      emailsClients ? `This adds ${named(added)} to this request and emails them. ${PORTAL_ONLY}` : "",
    ]
      .filter(Boolean)
      .join(" ");
    if (message) setConfirm({ kind: "people", people, message });
    else save(people);
  };

  const group = (label: string, key: "assignees" | "contacts", rows: { id: string; name: string; email?: string }[], held: string[]) =>
    rows.length ? (
      <div className="s1-setup-field" role="group" aria-label={label}>
        <span>{label}</span>
        {rows.map((row) => (
          <label key={row.id} className="s1-req-panel__to">
            <input
              className="s1-checkbox"
              type="checkbox"
              checked={held.includes(row.id) || Boolean(picking?.[key].includes(row.id))}
              disabled={held.includes(row.id) || busy}
              onChange={() =>
                setPicking((cur) => cur && { ...cur, [key]: cur[key].includes(row.id) ? cur[key].filter((x) => x !== row.id) : [...cur[key], row.id] })
              }
            />
            <span>{row.name}</span>
            {row.email ? <span className="s1-muted">{row.email}</span> : null}
          </label>
        ))}
      </div>
    ) : null;

  return (
    <div
      // Escape closes the open window, not the request's thread behind it.
      onKeyDown={(e) => {
        if (e.key !== "Escape" || (!picking && !confirm)) return;
        e.stopPropagation();
        if (confirm) setConfirm(null);
        else if (!busy) setPicking(null);
      }}
    >
      <div className="s1-reqthread__bar">
        <div className="s1-reqthread__bar-left">
          {contacts.length || team.length ? (
            <button className="s1-button" type="button" disabled={busy} onClick={openPeople}>
              Add people
            </button>
          ) : null}
          {ask.state === "requested" && onRequest.length ? (
            <button className="s1-button" type="button" disabled={busy} onClick={openFollowUp}>
              Follow up
            </button>
          ) : null}
        </div>
      </div>
      {said && !picking ? (
        <p className={said.problem ? "s1-field-error" : "s1-muted"} role={said.problem ? "alert" : "status"}>
          {said.text}
        </p>
      ) : null}
      {picking ? (
        <Dialog title="Add people" onClose={() => setPicking(null)} closeDisabled={busy || Boolean(confirm)}>
          {group("Team", "assignees", team.map((m) => ({ id: m.userId!, name: m.name })), ask.assignees ?? [])}
          {group("Client contacts", "contacts", contacts.map((c) => ({ id: c.id!, name: c.name, email: c.email })), onRequest.map((c) => c.id!))}
          {said?.problem ? (
            <p className="s1-field-error" role="alert">
              {said.text}
            </p>
          ) : null}
          <div className="s1-modal__actions">
            <button className="s1-button" type="button" disabled={busy} onClick={() => setPicking(null)}>
              Cancel
            </button>
            <button className="s1-button s1-button--pri" type="button" disabled={busy || (!picking.assignees.length && !picking.contacts.length)} onClick={submit}>
              Save
            </button>
          </div>
        </Dialog>
      ) : null}
      {confirm ? (
        <ConfirmDialog
          title={confirm.kind === "follow" ? "Send a follow-up?" : "Add to this request?"}
          message={
            confirm.kind === "follow" ? `This emails a follow-up to ${named(confirm.contacts)}. ${PORTAL_ONLY}` : confirm.message
          }
          confirmLabel={confirm.kind === "follow" ? "Send follow-up" : "Add and email"}
          onCancel={() => setConfirm(null)}
          onConfirm={() => {
            setConfirm(null);
            if (confirm.kind === "follow") followUp(confirm.ids, confirm.contacts);
            else save(confirm.people);
          }}
        />
      ) : null}
    </div>
  );
}
