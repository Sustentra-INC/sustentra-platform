import type { EmailResult } from "../api/requests";

/** What a send did, for the line that says so. `requestNumber` is the whole answer on the demo, which emails nobody. */
export interface SendOutcome {
  requestNumber: number;
  emailsQueued?: number;
  emailResults?: EmailResult[];
  /** The server's sentence about contacts nobody could reach, shown as sent. */
  warning?: string | null;
}

const NOT_EMAILED: Record<string, string> = {
  no_recipients: "no recipient",
  no_address: "no email address",
  no_portal_access: "no portal access",
};

/** The names the emails went to, each once. Only a recipient whose email was queued counts. */
function emailedNames(results: EmailResult[]): string[] {
  const names: string[] = [];
  for (const result of results) {
    if (!result.queued) continue;
    for (const r of result.recipients) if (r.status === "queued" && !names.includes(r.name)) names.push(r.name);
  }
  return names;
}

/** "Emailed" only for what the server queued; anything else is "Recorded" (R-5). */
export function sendLine(outcome: number | SendOutcome): string {
  const { requestNumber, emailsQueued = 0, emailResults = [] } = typeof outcome === "number" ? { requestNumber: outcome } : outcome;
  const names = emailedNames(emailResults);
  if (emailsQueued <= 0 || names.length === 0) return `Recorded as request ${requestNumber}`;
  const missed = emailResults.filter((r) => !r.queued);
  const reasons = Array.from(new Set(missed.map((r) => NOT_EMAILED[r.reason ?? ""] ?? r.reason ?? "")));
  const tail = reasons.length ? `. Not emailed: ${reasons.filter(Boolean).join(", ")}` : "";
  return `Request ${requestNumber} emailed to ${names.join(", ")}${tail}`;
}

export function sendWarning(outcome: number | SendOutcome): string | null {
  return typeof outcome === "number" ? null : outcome.warning?.trim() || null;
}
