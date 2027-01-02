/** Give, resend and remove a client contact's portal access (client-portal.md, "Team side"). Invite and resend send email. */
import { api } from "../../../lib/api";
import type { ContactPortal } from "../types/engagement";

const one = (engagementId: string, contactId: string) =>
  `/engagements/${encodeURIComponent(engagementId)}/client-contacts/${encodeURIComponent(contactId)}`;

export const inviteContact = (engagementId: string, contactId: string) =>
  api<{ portal: ContactPortal }>(`${one(engagementId, contactId)}/invite`, { method: "POST" });

export const resendContactInvite = (engagementId: string, contactId: string) =>
  api<{ portal: ContactPortal }>(`${one(engagementId, contactId)}/invite/resend`, { method: "POST" });

export const removeContactAccess = (engagementId: string, contactId: string) =>
  api<void>(`${one(engagementId, contactId)}/access`, { method: "DELETE" });
