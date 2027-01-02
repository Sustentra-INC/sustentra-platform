import { api } from "../../../lib/api";

/**
 * The "arrived from requests" banner on Supporting documents (requests.md: arrivals, arrivals-dismiss). The server
 * lists documents saved or replaced from requests that still have values to accept, after this user's dismissal.
 */

export interface Arrival {
  document_id: string;
  file_name: string;
  action: "saved" | "replaced";
  /** The contract shows it only as null; the replaced file's name is read from the tree's superseded row instead. */
  replaced_document: unknown;
  folder_path: string[];
  by: string;
  by_user_id: string;
  at: string;
  /** Null while the document is still being read. */
  values_to_accept: number | null;
  reading: boolean;
  ask_id: string;
  reply_id: string;
  file_id: string;
}

export interface ArrivalsResponse {
  /** Newest first. */
  arrivals: Arrival[];
  count: number;
  dismissed_at: string | null;
  /** Documents from requests this user has opened: they have left the banner and lost their red dot. */
  opened_document_ids?: string[];
}

const base = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/evidence/arrivals`;

/** `since` is optional (the server already leaves out what this user dismissed): not sent. */
export function getArrivals(engagementId: string): Promise<ArrivalsResponse> {
  return api<ArrivalsResponse>(base(engagementId));
}

/** This user opened a document that came from a request. Idempotent. */
export function openArrival(engagementId: string, documentId: string): Promise<{ document_id: string }> {
  return api<{ document_id: string }>(`${base(engagementId)}/${encodeURIComponent(documentId)}/opened`, { method: "POST" });
}

/** Hides the banner for this user (not the red dots). Idempotent. */
export function dismissArrivals(engagementId: string): Promise<{ dismissed_at: string }> {
  return api<{ dismissed_at: string }>(`${base(engagementId)}/dismiss`, { method: "POST" });
}
