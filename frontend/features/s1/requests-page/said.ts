import { ApiError } from "../../../lib/api";

import { requestActionMessage, SESSION_ENDED, tooManyEmails } from "../api/requests";
import { threadMessage } from "../api/requestThreads";

/** A failure in words a person reads: never a bare code, "Failed to fetch" or "Not authenticated". */
export function said(error: unknown): string {
  if (!(error instanceof ApiError)) return requestActionMessage(error, "edit");
  if (error.status === 401) return SESSION_ENDED;
  if ((error.body as { detail?: unknown } | null)?.detail === "too_many_emails") return tooManyEmails(error.retryAfter);
  return threadMessage(error);
}
