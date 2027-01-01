import { api } from "../../../../lib/api";
import { bounded } from "../api";

/** The Inquiry routes (inquiry.md). `due` is a plain calendar date: it is shown and sent as written, in no time zone. */

export interface ReceivedFile {
  documentId: string;
  fileName: string;
  arrivedAt: string;
  start: string | null;
  end: string | null;
  noDates: boolean;
}

export interface Line {
  id: string;
  state: "draft" | "sent";
  status: "draft" | "sent" | "pending" | "done";
  source: { suggested: boolean; addedBy: string | null };
  document: string;
  category: string;
  facility: string;
  period: string;
  to: { id: string; name: string; title?: string | null; initials: string } | null;
  due: string | null;
  message: string;
  draftMessage: string;
  sentAt: string | null;
  emailResult: string | null;
  completed: { by: string | null; at: string } | null;
  requestId: string | null;
  version: number;
  received: ReceivedFile[];
  coversPeriod: boolean;
  missing: string | null;
  missingByFacility: { facility: string; missing: string }[];
  noDates: boolean;
}

export interface InquiryData {
  notDone: number;
  build: { documents: number; contacts: number; lines: Line[] };
  track: { groups: { sentOn: string; lines: Line[] }[]; toCome: number; inRequests: number; toCheck: number };
}

export type Change = Partial<{
  document: string;
  category: string;
  facility: string;
  period: string;
  contactId: string | null;
  due: string | null;
  message: string;
  version: number;
}>;

export interface SendAnswer {
  line: Line;
  email: { sent: boolean; result: string; note: string | null };
}

const base = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/inquiry`;
const one = (engagementId: string, lineId: string) => `${base(engagementId)}/lines/${encodeURIComponent(lineId)}`;

export const getInquiry = (e: string) => bounded((signal) => api<InquiryData>(base(e), { signal }));

/** The same page, after gaps that are due have become draft requests (and covered ones were taken back). */
export const syncInquiry = (e: string) =>
  bounded((signal) => api<InquiryData & { draftsMade: number; draftsRemoved: number }>(`${base(e)}/sync`, { method: "POST", signal }));

export const suggest = (e: string) =>
  bounded((signal) => api<InquiryData & { added: number }>(`${base(e)}/suggest`, { method: "POST", signal }));

export const addLine = (e: string) =>
  bounded((signal) => api<{ line: Line }>(`${base(e)}/lines`, { method: "POST", body: {}, signal }));

export const editLine = (e: string, id: string, body: Change) =>
  bounded((signal) => api<{ line: Line }>(one(e, id), { method: "PATCH", body, signal }));

export const removeLine = (e: string, id: string) => bounded((signal) => api(one(e, id), { method: "DELETE", signal }));

export const sendLine = (e: string, id: string, version: number) =>
  bounded((signal) => api<SendAnswer>(`${one(e, id)}/send`, { method: "POST", body: { version }, signal }));

export const markLine = (e: string, id: string, action: "complete" | "uncomplete") =>
  bounded((signal) => api<{ line: Line }>(`${one(e, id)}/${action}`, { method: "POST", signal }));
