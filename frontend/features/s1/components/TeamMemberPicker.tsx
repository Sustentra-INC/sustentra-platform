"use client";

import { useId, useState } from "react";

import { isEmail } from "../../admin/emails";
import type { OrgMember } from "../../admin/orgApi";
import type { TeamMember } from "../types";
import { Dropdown, type DropdownOption } from "./Dropdown";

/** The company's people, for picking the engagement team (GET /orgs/{org_id}/members). */
export interface TeamDirectory {
  orgName: string;
  members: OrgMember[];
  /** Why the directory couldn't be read, or null. Setup then adds members by typing, as before. */
  error?: string | null;
  /** Asks the server again with `q` (name or email). */
  search?: (query: string) => void;
  /** Reads the list again: an account may have been renamed since. */
  reload?: () => void;
  /** Only org admins can invite. Others are told to ask one. */
  canInvite: boolean;
  /** Sends the invitation email (the same one as Org admin › People). Rejects with a readable message. */
  invite: (email: string) => Promise<void>;
}

const INVITE = "invite:";

/** A directory entry as a new team row: the name and email from the directory; the server derives the initials. An
 *  invited person has no active account yet, so no `userId` (the API takes only an active user's). */
export function memberFromDirectory(member: OrgMember): TeamMember {
  return {
    name: member.name || member.email,
    login: member.email,
    email: member.email,
    ...(member.status === "active" ? { userId: member.id } : {}),
  };
}

/** "Add member": the shared Dropdown, searching the company's people. An address that is not a member yet offers
 *  "Invite <email> to <Company>": it sends the invitation and adds them to the team, marked Invited until they
 *  accept. Nobody is created silently. */
export function TeamMemberPicker({
  directory,
  taken,
  onPick,
}: {
  directory: TeamDirectory;
  /** Logins already on the team. */
  taken: string[];
  onPick: (member: TeamMember) => void;
}) {
  const labelId = useId();
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const q = query.trim().toLowerCase();
  const onTeam = new Set(taken.map((t) => t.toLowerCase()));
  const people = directory.members.filter((m) => !onTeam.has(m.email.toLowerCase()));
  const isMember = directory.members.some((m) => m.email.toLowerCase() === q);
  const offerInvite = isEmail(q) && !isMember && !onTeam.has(q);
  const company = directory.orgName || "your company";

  const options: DropdownOption[] = [
    ...people.map((m) => ({ value: m.id, label: m.name || m.email, description: `${m.email}${m.status === "invited" ? " · invited" : ""}` })),
    ...(offerInvite && directory.canInvite ? [{ value: `${INVITE}${q}`, label: `Invite ${q} to ${company}` }] : []),
  ];

  async function invite(email: string) {
    setBusy(true);
    setError(null);
    try {
      await directory.invite(email);
      onPick({ name: email, login: email, email });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not send the invitation.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="s1-team-picker">
      <span id={labelId} className="s1-sr-only">Add a team member</span>
      <Dropdown
        value=""
        options={options}
        placeholder={`Add member from ${company}`}
        labelId={labelId}
        searchable
        disabled={busy}
        onSearch={(text) => {
          setQuery(text);
          directory.search?.(text);
        }}
        onChange={(value) => {
          setError(null);
          if (value.startsWith(INVITE)) {
            void invite(value.slice(INVITE.length));
            return;
          }
          const member = directory.members.find((m) => m.id === value);
          if (member) onPick(memberFromDirectory(member));
        }}
      />
      {offerInvite && !directory.canInvite ? (
        <p className="s1-muted">{q} is not in {company} yet. Ask an org admin to add them.</p>
      ) : null}
      {error ? <p role="alert" className="s1-muted">{error}</p> : null}
    </div>
  );
}
