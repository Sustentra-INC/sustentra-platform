import type { EvidenceTree } from "../api/evidenceTree";
import type { Ask } from "../types/requests";
import { awaitsReview, isClosed, type RequestThread } from "./threads";

/**
 * Requests' sub-tabs and the shapes the screen draws. The tree itself (every node, key, placement, status and count)
 * is the server's: GET /engagements/{id}/requests/tree (api/requestTree.ts). The demo backend answers the same route.
 */

export type RequestTab = "documents" | "methodology" | "verification";

export const REQUEST_TABS: { tab: RequestTab; label: string }[] = [
  { tab: "documents", label: "Supporting documents" },
  { tab: "methodology", label: "Methodology review" },
  { tab: "verification", label: "Verification" },
];

export type GroupKind = "block" | "unassigned" | "heading" | "category" | "fuel" | "general" | "section" | "box" | "line" | "user";

export interface GroupNode {
  key: string;
  tab: RequestTab;
  label: string;
  kind: GroupKind;
  parent: string | null;
  children: GroupNode[];
  /** The server's counts for this node and everything under it (absent on a node the page built itself). */
  openCount?: number;
  closedCount?: number;
  statusCounts?: Record<"all" | "draft" | "awaiting_client" | "awaiting_review" | "closed", number> | null;
  /** A category not in scope for this engagement: no counts, not a place to move to or raise a request in. */
  locked?: boolean;
  /** A user category's level (1 or 2): one at level 2 holds no further categories. */
  depth?: number;
}

export interface RequestSources {
  /** The Supporting documents tree (GET /engagements/{id}/evidence-tree), for Save to and Replace on a reply's file. */
  tree?: EvidenceTree | null;
}

export type AskStatus = "not_yet_sent" | "awaiting_client" | "awaiting_review" | "closed";

export const STATUS_LABEL: Record<AskStatus, string> = {
  not_yet_sent: "Not yet sent",
  awaiting_client: "Awaiting client",
  awaiting_review: "Awaiting your review",
  closed: "Closed",
};

/** Today's states on Requests' words, with the thread (W-05): the client writing last makes it
 *  "Awaiting your review"; a reopened request waits on the client again. Withdrawn requests are
 *  not listed (null). */
export function askStatus(ask: Ask, thread?: RequestThread): AskStatus | null {
  if (ask.state === "withdrawn") return null;
  if (ask.state === "not_yet_sent") return "not_yet_sent";
  if (isClosed(ask, thread)) return "closed";
  return awaitsReview(thread) ? "awaiting_review" : "awaiting_client";
}

export const isOpenStatus = (s: AskStatus | null) => s === "not_yet_sent" || s === "awaiting_client" || s === "awaiting_review";

/** A folder's path for menus, e.g. "Scope 1 › Stationary combustion › Natural gas". */
export function groupPath(key: string, index: Map<string, GroupNode>): string {
  const parts: string[] = [];
  let cur = index.get(key) ?? null;
  while (cur) {
    parts.unshift(cur.label);
    cur = cur.parent ? index.get(cur.parent) ?? null : null;
  }
  return parts.join(" › ");
}

/** Every folder a request can sit in, per sub-tab, in screen order. */
export function folderChoices(roots: Record<RequestTab, GroupNode[]>, index: Map<string, GroupNode>, tab?: RequestTab): { value: string; label: string; tab: RequestTab }[] {
  const out: { value: string; label: string; tab: RequestTab }[] = [];
  const walk = (n: GroupNode) => {
    // A heading groups others; a category not in scope takes no requests.
    if (n.kind !== "heading" && !n.locked) out.push({ value: n.key, label: groupPath(n.key, index), tab: n.tab });
    n.children.forEach(walk);
  };
  for (const t of REQUEST_TABS) if (!tab || t.tab === tab) roots[t.tab].forEach(walk);
  return out;
}

/** Folders a category can be placed under: the ones that group requests, not General or Unassigned. */
export const canHoldCategories = (n: GroupNode) => n.kind !== "heading" && n.kind !== "general" && n.kind !== "unassigned";

/** A sub-tab's Uncategorised node, by the key the tree gives it. */
export function rootKey(roots: Record<RequestTab, GroupNode[]>, tab: RequestTab): string {
  return roots[tab].find((n) => n.kind === "unassigned")?.key ?? roots[tab][0]?.key ?? "";
}
