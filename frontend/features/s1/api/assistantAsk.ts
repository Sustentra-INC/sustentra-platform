import { api, ApiError } from "../../../lib/api";
import type { RequestType } from "../types/requests";

/**
 * Ask Sustentra (B-8): `POST /engagements/{id}/assistant/ask`. The server answers from the engagement's own data and
 * cites every source. It only reads: a draft request is for the person to edit and send with the usual create.
 * assistant.md. The route is live for the real engagement only; the demo's assistant stays on its own fixture route.
 */

export type AskStatus = "answered" | "no_data" | "unverified" | "general";

export interface Citation {
  ref: string;
  kind: "document" | "line" | "request" | "calculation" | "methodology" | "engagement" | "category";
  label: string;
  document_id?: string;
  page?: number;
  sheet?: string;
  cell?: string;
  line_key?: string;
  request_id?: string;
}

export interface DraftRequest {
  title: string;
  body: string;
  type: RequestType;
  /** A Requests-tree node key of this engagement, or null. */
  category: string | null;
  recipients: { id: string; name: string; email: string }[];
  /** The Setup client contact ids. */
  client_contacts: string[];
}

export interface AskAnswer {
  status: AskStatus;
  answer: string;
  citations: Citation[];
  draft_request: DraftRequest | null;
  tools_used: string[];
}

export interface AskTurn {
  role: "user" | "assistant";
  text: string;
}

/** The last turns the panel shows, within the server's limits (12 turns, 4,000 characters each). */
export function historyOf(turns: AskTurn[]): AskTurn[] {
  return turns
    .filter((t) => t.text.trim())
    .slice(-12)
    .map((t) => ({ role: t.role, text: t.text.slice(0, 4000) }));
}

export function askSustentra(
  engagementId: string,
  question: string,
  history: AskTurn[],
  signal?: AbortSignal
): Promise<AskAnswer> {
  const turns = historyOf(history);
  return api<AskAnswer>(`/engagements/${encodeURIComponent(engagementId)}/assistant/ask`, {
    method: "POST",
    body: { question, ...(turns.length ? { history: turns } : {}) },
    signal,
  });
}

const GENERIC = "Sustentra's AI couldn't answer just now. Try again.";
/** A model or vendor is never named in the UI. */
const VENDOR = /claude|anthropic|openai|gpt|bedrock|gemini|llm/i;

/** The sentence for a refusal: the server's own `detail` (ai_off, ai_limit_reached, ask_busy, ask_rate_limited, ask_timeout ...). */
export function askErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "Sustentra's AI couldn't be reached. Check your connection and try again.";
  const sentence = error.detail && !/^Request failed \(\d+\)$/.test(error.detail) ? error.detail : null;
  if (sentence && /\s/.test(sentence) && !VENDOR.test(sentence)) return sentence;
  return GENERIC;
}
