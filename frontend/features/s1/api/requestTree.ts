import { api, ApiError } from "../../../lib/api";
import type { AskStatus, GroupKind, GroupNode, RequestTab } from "../requests/requestTree";

/**
 * The Requests tree, user categories and moves (requests.md, "The Requests tree and categories"). The server keeps
 * every node, key, placement and count: the screen draws them and never builds a key. Live and demo answer the same
 * routes with the same shapes.
 */

export type ServerStatus = "draft" | "awaiting_client" | "awaiting_review" | "closed" | "withdrawn";
export type StatusCounts = Record<"all" | ServerStatus, number>;

/** One request as the tree lists it. */
export interface TreeRequest {
  id: string;
  title: string;
  text: string;
  type: string;
  state: string;
  raisedBy: string;
  raisedAt: string;
  /** The document the request was raised on (documents tab), or null. */
  fileName: string | null;
  requestNumber: number | null;
  category: string;
  status: ServerStatus;
  /** The client contacts it was last sent to, by name; empty for a draft or where the record doesn't say. */
  sentTo?: string[];
  /** The Dates column (server ISO times), each null where it doesn't apply or the record doesn't hold it. */
  sentOn?: string | null;
  pendingSince?: string | null;
  closedOn?: string | null;
  withdrawnOn?: string | null;
  replyCount: number;
  fileCount: number;
  lastActivityAt?: string | null;
  lastReplyKind?: "team" | "client" | null;
  hasNewClientFile: boolean;
  origin?: string;
  documentId?: string | null;
}

export interface TreeNode {
  key: string;
  label: string;
  kind: "system" | "user" | "general";
  /** User categories: 1 or 2. */
  depth?: number;
  children: TreeNode[];
  requests: TreeRequest[];
  openCount: number;
  closedCount: number;
  statusCounts?: StatusCounts;
  /** A category not in scope for this engagement (locked-categories.md). */
  locked?: boolean;
}

export interface RequestTreeResponse {
  tab: RequestTab;
  nodes: TreeNode[];
  uncategorised: TreeNode;
  openCount: number;
  closedCount: number;
  statusCounts?: StatusCounts;
  tabCounts?: Partial<Record<RequestTab, { openCount: number; closedCount: number; statusCounts: StatusCounts }>>;
}

export interface RequestCategory {
  key: string;
  tab: RequestTab;
  parentKey: string | null;
  label: string;
  kind: "user";
  depth: number;
}

export interface DeletedCategory {
  deleted: string[];
  movedRequests: number;
  movedTo: string;
  message: string;
}

const base = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}`;

export function getRequestTree(engagementId: string, tab: RequestTab): Promise<RequestTreeResponse> {
  return api<RequestTreeResponse>(`${base(engagementId)}/requests/tree?tab=${tab}`);
}

export function createRequestCategory(engagementId: string, tab: RequestTab, parentKey: string | null, label: string): Promise<{ category: RequestCategory }> {
  return api(`${base(engagementId)}/request-categories`, { method: "POST", body: { tab, parentKey, label } });
}

export function renameRequestCategory(engagementId: string, key: string, label: string): Promise<{ category: RequestCategory }> {
  return api(`${base(engagementId)}/request-categories/${encodeURIComponent(key)}`, { method: "PATCH", body: { label } });
}

export function deleteRequestCategory(engagementId: string, key: string): Promise<DeletedCategory> {
  return api(`${base(engagementId)}/request-categories/${encodeURIComponent(key)}`, { method: "DELETE" });
}

export function moveRequest(engagementId: string, askId: string, category: string): Promise<unknown> {
  return api(`${base(engagementId)}/requests/${encodeURIComponent(askId)}/category`, { method: "POST", body: { category } });
}

/** The server's status on the pills Requests shows. */
export const STATUS_FROM_SERVER: Record<ServerStatus, AskStatus> = {
  draft: "not_yet_sent",
  awaiting_client: "awaiting_client",
  awaiting_review: "awaiting_review",
  closed: "closed",
  withdrawn: "withdrawn",
};

/** The pills back to the server's status, for its counts. */
export const SERVER_STATUS: Record<AskStatus, ServerStatus> = {
  not_yet_sent: "draft",
  awaiting_client: "awaiting_client",
  awaiting_review: "awaiting_review",
  closed: "closed",
  withdrawn: "withdrawn",
};

/** What a category or move refusal says, by the contract's code. */
const CODE_TEXT: Record<string, string> = {
  category_exists: "A category with this name is already there.",
  category_too_deep: "Categories go two levels deep at most.",
  too_many_categories: "This engagement has the most categories it can have (50).",
  invalid_parent: "That place can't hold a category.",
  parent_not_found: "That place is no longer on the tree. Reload Requests.",
  parent_tab_mismatch: "A category goes under a folder of the same sub-tab.",
  label_required: "Give the category a name.",
  label_invalid: "The name has characters that can't be saved.",
  label_too_long: "A category name is at most 80 characters.",
  system_category: "Built-in folders follow the other screens and can't be renamed or deleted.",
  category_not_found: "That category was already deleted.",
  invalid_category: "That folder is no longer on the tree. Reload Requests and pick another.",
};

/** A refusal from the tree, category or move routes, as a short sentence; the server's own sentence otherwise. */
export function requestTreeMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = (error.body as { detail?: unknown } | null)?.detail;
    if (typeof detail === "string" && CODE_TEXT[detail]) return CODE_TEXT[detail];
    return error.detail;
  }
  return error instanceof Error ? error.message : "That didn't go through.";
}

export const isCode = (error: unknown, code: string) =>
  error instanceof ApiError && (error.body as { detail?: unknown } | null)?.detail === code;

/* ------------------------------------------------------------------ the view */

/** The three sub-tabs' trees, as the screen draws them. */
export interface RequestTreeView {
  roots: Record<RequestTab, GroupNode[]>;
  index: Map<string, GroupNode>;
  /** Request id to the node it is listed on. */
  placement: Map<string, string>;
  /** Request id to its row's server data. */
  requests: Map<string, TreeRequest & { tab: RequestTab }>;
  /** Per sub-tab: open count and status counts (the strip and the filter chips). */
  tabs: Partial<Record<RequestTab, { openCount: number; closedCount: number; statusCounts: StatusCounts | null }>>;
  /** Which sub-tabs have been read. */
  loaded: Set<RequestTab>;
}

const ZERO: StatusCounts = { all: 0, draft: 0, awaiting_client: 0, awaiting_review: 0, closed: 0, withdrawn: 0 };

/**
 * How a node draws: the tab's top level (no heading), an Unassigned folder, a user category, a General folder, a
 * heading (a top node that only groups others, as Scope 1 does, or a Methodology section), or a folder.
 */
function kindOf(node: TreeNode, top: boolean, root: boolean): GroupKind {
  if (root) return "root";
  if (node.key === "block:unassigned" || node.key === "supporting:unassigned") return "unassigned";
  if (node.key.startsWith("methodology:section:")) return "heading";
  if (node.kind === "user") return "user";
  if (node.kind === "general") return "general";
  if (top && node.children.length && !node.requests.length) return "heading";
  return top ? "category" : node.children.length ? "category" : "fuel";
}

export function requestTreeView(trees: Partial<Record<RequestTab, RequestTreeResponse>>): RequestTreeView {
  const roots: Record<RequestTab, GroupNode[]> = { documents: [], methodology: [], verification: [] };
  const index = new Map<string, GroupNode>();
  const placement = new Map<string, string>();
  const requests = new Map<string, TreeRequest & { tab: RequestTab }>();
  const tabs: RequestTreeView["tabs"] = {};
  const loaded = new Set<RequestTab>();
  for (const [tab, tree] of Object.entries(trees) as [RequestTab, RequestTreeResponse | undefined][]) {
    if (!tree) continue;
    loaded.add(tab);
    // Everything under a category not in scope is out of scope too: no counts, not a place to move to.
    const walk = (n: TreeNode, parent: string | null, top: boolean, isRoot = false, underLocked = false): GroupNode => {
      const locked = underLocked || n.locked === true;
      const g: GroupNode = {
        key: n.key,
        tab,
        label: n.label,
        kind: kindOf(n, top, isRoot),
        parent,
        children: [],
        openCount: n.openCount,
        closedCount: n.closedCount,
        statusCounts: n.statusCounts ?? null,
        ...(locked ? { locked: true } : {}),
        ...(n.depth ? { depth: n.depth } : {}),
      };
      index.set(n.key, g);
      for (const r of n.requests) {
        placement.set(r.id, n.key);
        requests.set(r.id, { ...r, tab });
      }
      g.children = n.children.map((c) => walk(c, n.key, false, false, locked));
      return g;
    };
    // What no folder takes (Methodology and Verification) is listed first, with no heading of its own.
    roots[tab] = [walk(tree.uncategorised, null, true, true), ...tree.nodes.map((n) => walk(n, null, true))];
    tabs[tab] = { openCount: tree.openCount, closedCount: tree.closedCount, statusCounts: tree.statusCounts ?? null };
    // The strip's counts for the sub-tabs not read yet come with any tab's answer.
    for (const [other, counts] of Object.entries(tree.tabCounts ?? {}) as [RequestTab, { openCount: number; closedCount: number; statusCounts: StatusCounts }][]) {
      if (!trees[other]) tabs[other] = { openCount: counts.openCount, closedCount: counts.closedCount, statusCounts: counts.statusCounts };
    }
  }
  return { roots, index, placement, requests, tabs, loaded };
}

/** "Response received", across the three sub-tabs: the sidebar's Requests badge. */
export function awaitingReviewCount(tree: RequestTreeResponse | undefined): number {
  if (!tree) return 0;
  const all = tree.tabCounts ? Object.values(tree.tabCounts) : [{ statusCounts: tree.statusCounts ?? ZERO }];
  return all.reduce((n, t) => n + (t?.statusCounts?.awaiting_review ?? 0), 0);
}
