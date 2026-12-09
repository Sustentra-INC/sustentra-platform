/**
 * The Requests tree in the demo, answered as staging answers it (requests.md, "The Requests tree and categories"):
 * three sub-tabs of nodes with the server's keys (`root:<tab>`, `block:summary`, `scope:s1`, `<category>`,
 * `<category>:<fuel id>`, `<category>:general`, `methodology:<group>`, `verification:scope:<scope>`,
 * `verification:<category>`, `cat-<12 hex>`), each request on one node with its status and counts, user categories and
 * moves with the same codes. The requests and their threads are the app's (handed over while it renders); the
 * categories and moves are kept here, and the app saves them with the rest of the demo.
 */
import { ApiError } from "../../../lib/api";
import type { DeletedCategory, RequestCategory, RequestTreeResponse, ServerStatus, StatusCounts, TreeNode, TreeRequest } from "../api/requestTree";
import type { EvidenceTree, TreeDocRow } from "../api/evidenceTree";
import { REQUEST_TABS, type RequestTab } from "../requests/requestTree";
import type { RequestThreads } from "../requests/threads";
import type { Ask } from "../types/requests";
import { RESULT_BOXES } from "../utils/verificationTable";
import { buildTree } from "./evidenceTree";
import { demoMethodologyGroups } from "./methodology";
import { repliesOf } from "./requestThreads";
import type { DemoRoute } from "./types";

export interface DemoRequestLayout {
  categories: RequestCategory[];
  /** Request id to the node it was moved to. */
  moves: Record<string, string>;
}

let asks: Ask[] = [];
let threads: RequestThreads = {};
let layout: DemoRequestLayout = { categories: [], moves: {} };

/** The app's requests and threads, as they are now (set while it renders). */
export function setDemoRequests(next: Ask[], nextThreads: RequestThreads): void {
  asks = next;
  threads = nextThreads;
}

/** The app's requests, as the demo's thread routes read them. */
export function demoAsks(): Ask[] {
  return asks;
}

/** The demo's user categories and moves; a saved one is read back on start (one from before S-05 is dropped). */
export function setDemoRequestLayout(saved: unknown): void {
  const s = saved as Partial<DemoRequestLayout> | null | undefined;
  const ok = Array.isArray(s?.categories) && s!.categories.every((c) => typeof c?.key === "string" && /^cat-[0-9a-f]{12}$/.test(c.key));
  layout = ok ? { categories: s!.categories!, moves: { ...(s!.moves ?? {}) } } : { categories: [], moves: {} };
}

export function demoRequestLayout(): DemoRequestLayout {
  return layout;
}

const refuse = (status: number, code: string): never => {
  throw new ApiError(status, code, { detail: code }, null);
};

const node = (key: string, label: string, kind: TreeNode["kind"] = "system", extra: Partial<TreeNode> = {}): TreeNode => ({
  key, label, kind, children: [], requests: [], openCount: 0, closedCount: 0, ...extra,
});

const ROOT_LABEL = "Uncategorised";
const BOX_SCOPE: Record<string, string> = { scope1: "s1", scope2_location: "s2", scope2_market: "s2", biogenic: "biogenic" };

interface Built {
  trees: Record<RequestTab, { nodes: TreeNode[]; uncategorised: TreeNode }>;
  index: Map<string, { node: TreeNode; tab: RequestTab }>;
}

function skeleton(tree: EvidenceTree, groups: { group: string; label: string }[]): Built {
  const documents: TreeNode[] = [node("block:summary", "Summary documents and workbook")];
  const verification: TreeNode[] = [];
  for (const scope of tree.blocks.supporting.scopes) {
    const s = node(`scope:${scope.scope}`, scope.label);
    const v = node(`verification:scope:${scope.scope}`, scope.label);
    for (const c of scope.categories) {
      const lock = c.locked ? { locked: true } : {};
      const cat = node(c.category, c.label, "system", lock);
      for (const l2 of c.level2s) cat.children.push(node(`${c.category}:${l2.level2}`, l2.label));
      if (c.general) cat.children.push(node(c.general.key, c.general.label, "general"));
      s.children.push(cat);
      v.children.push(node(`verification:${c.category}`, c.label, "system", lock));
    }
    documents.push(s);
    verification.push(v);
  }
  const methodology = groups.map((g) => node(`methodology:${g.group}`, g.label));
  const trees: Built["trees"] = {
    documents: { nodes: documents, uncategorised: node("root:documents", ROOT_LABEL) },
    methodology: { nodes: methodology, uncategorised: node("root:methodology", ROOT_LABEL) },
    verification: { nodes: verification, uncategorised: node("root:verification", ROOT_LABEL) },
  };
  const index = new Map<string, { node: TreeNode; tab: RequestTab }>();
  const walk = (n: TreeNode, tab: RequestTab) => {
    index.set(n.key, { node: n, tab });
    n.children.forEach((c) => walk(c, tab));
  };
  for (const t of REQUEST_TABS) {
    trees[t.tab].nodes.forEach((n) => walk(n, t.tab));
    walk(trees[t.tab].uncategorised, t.tab);
  }
  // User categories: under their parent (after its own folders), else at the top of their sub-tab.
  const pending = [...layout.categories];
  for (let placed = true; pending.length && placed; ) {
    placed = false;
    for (let i = 0; i < pending.length; i += 1) {
      const c = pending[i];
      const parent = c.parentKey ? index.get(c.parentKey) : null;
      if (c.parentKey && !parent) continue;
      const n = node(c.key, c.label, "user", { depth: c.depth });
      (parent ? parent.node.children : trees[c.tab].nodes).push(n);
      index.set(n.key, { node: n, tab: c.tab });
      pending.splice(i, 1);
      i -= 1;
      placed = true;
    }
  }
  return { trees, index };
}

/** Where each document sits, as the documents tab's node key, and its file name. */
function documentHomes(tree: EvidenceTree): Map<string, { key: string; fileName: string }> {
  const homes = new Map<string, { key: string; fileName: string }>();
  const put = (row: TreeDocRow | { document_id: string; file_name: string }, key: string) => {
    if (!homes.has(row.document_id)) homes.set(row.document_id, { key, fileName: row.file_name });
  };
  tree.blocks.summary.forEach((d) => put(d, "block:summary"));
  for (const scope of tree.blocks.supporting.scopes)
    for (const c of scope.categories) {
      for (const l2 of c.level2s) for (const line of l2.lines) line.documents.forEach((d) => put(d, `${c.category}:${l2.level2}`));
      c.general?.documents.forEach((d) => put(d, c.general!.key));
    }
  [...tree.blocks.unassigned, ...tree.blocks.supporting.unassigned, ...tree.set_aside].forEach((d) => put(d, "root:documents"));
  return homes;
}

/** A request's default node: its document's place, its Methodology row's group, its data point's scope, else root. */
function defaultNode(ask: Ask, built: Built, tree: EvidenceTree, homes: Map<string, { key: string }>, groupOf: Map<string, string>): string {
  const setAside = new Set(tree.set_aside.map((d) => d.document_id));
  const own = ask.source.documentId;
  const answer = threads[ask.id]?.answer?.documentId;
  // A request whose document was replaced follows the document that took its place.
  if (own && setAside.has(own) && answer && homes.has(answer)) return homes.get(answer)!.key;
  if (own) return homes.get(own)?.key ?? "root:documents";
  if (ask.source.origin === "methodology_row" && ask.source.fieldKey) {
    // A request on a whole box is filed on the box's group; the two Scope 2 boxes share one node.
    const boxId = ask.source.fieldKey.startsWith("box:") ? ask.source.fieldKey.slice(4).replace(/^scope2_.*/, "scope2") : null;
    const key = `methodology:${boxId ?? groupOf.get(ask.source.fieldKey) ?? ""}`;
    return built.index.has(key) ? key : "root:methodology";
  }
  if (ask.source.origin === "data_point") {
    const text = `${ask.source.fieldKey ?? ""} ${ask.source.itemLabel}`.toLowerCase();
    const box = RESULT_BOXES.find((b) => text.includes(b.key));
    const key = box ? `verification:scope:${BOX_SCOPE[box.key]}` : "root:verification";
    return built.index.has(key) ? key : "root:verification";
  }
  return "root:documents";
}

/**
 * A request as the tree lists it, from its replies (as the server works it out): closed when resolved or withdrawn,
 * draft when not yet sent, else awaiting your review when the latest reply (not deleted, not a system line) is the
 * client's and was written after the latest reopen (a reply the team already resolved does not count again).
 * Replies never change the request's own state.
 */
function summary(ask: Ask, key: string, fileName: string | null): TreeRequest {
  // The opening message (DA-2) is not a reply: not counted, and it never changes the status.
  const all = repliesOf(ask.id).filter((r) => !r.opening);
  const live = all.filter((r) => !r.deleted && r.authorKind !== "system");
  const last = live[live.length - 1];
  const reopenedAt = ask.history.filter((h) => h.kind === "reopened").reduce((a, h) => (h.at > a ? h.at : a), "");
  const clientWroteLast = last?.authorKind === "client" && last.createdAt > reopenedAt;
  const status: ServerStatus =
    ask.state === "withdrawn" || ask.state === "resolved" ? "closed" : ask.state === "not_yet_sent" ? "draft" : clientWroteLast ? "awaiting_review" : "awaiting_client";
  const times = [ask.raisedAt, ...ask.history.map((h) => h.at), ...all.map((r) => r.createdAt)];
  return {
    id: ask.id, title: ask.source.itemLabel, text: ask.whatIsNeeded, type: ask.type, state: ask.state,
    raisedBy: ask.raisedByName, raisedAt: ask.raisedAt, fileName, requestNumber: ask.requestNumber, category: key,
    status, replyCount: live.length,
    fileCount: live.reduce((n, r) => n + r.files.length, 0),
    lastActivityAt: times.reduce((a, b) => (b > a ? b : a), ""),
    lastReplyKind: last ? (last.authorKind === "client" ? "client" : "team") : null,
    hasNewClientFile: last?.authorKind === "client" && last.files.length > 0,
    origin: ask.source.origin, documentId: ask.source.documentId ?? null,
  };
}

/** A request's node on the documents tab, as its labels from the top down, and whether it is a General folder: what
 *  Save to's suggestion starts from. Empty when the request sits on another tab or at the root. */
export function demoRequestNodePath(engagementId: string, askId: string): { path: string[]; general: boolean } {
  const { built } = build(engagementId);
  const walk = (nodes: TreeNode[], above: string[]): { path: string[]; general: boolean } | null => {
    for (const n of nodes) {
      const here = [...above, n.label];
      if (n.requests.some((r) => r.id === askId)) return { path: here, general: n.kind === "general" };
      const found = walk(n.children, here);
      if (found) return found;
    }
    return null;
  };
  return walk(built.trees.documents.nodes, []) ?? { path: [], general: false };
}

/** One request as the thread route answers it (its node, status and counts). */
export function demoTreeRequest(engagementId: string, askId: string): TreeRequest | null {
  const { built } = build(engagementId);
  for (const { node } of built.index.values()) {
    const found = node.requests.find((r) => r.id === askId);
    if (found) return found;
  }
  return null;
}

const emptyCounts = (): StatusCounts => ({ all: 0, draft: 0, awaiting_client: 0, awaiting_review: 0, closed: 0 });

function count(n: TreeNode): StatusCounts {
  const c = emptyCounts();
  for (const r of n.requests) {
    c.all += 1;
    c[r.status] += 1;
  }
  for (const child of n.children) {
    const k = count(child);
    for (const s of Object.keys(c) as (keyof StatusCounts)[]) c[s] += k[s];
  }
  n.statusCounts = c;
  n.closedCount = c.closed;
  n.openCount = c.all - c.closed;
  return c;
}

function build(engagementId: string): { built: Built; responses: Record<RequestTab, RequestTreeResponse> } {
  const tree = buildTree(null);
  const { groups, groupOf } = demoMethodologyGroups(engagementId);
  const built = skeleton(tree, groups);
  const homes = documentHomes(tree);
  for (const ask of [...asks].sort((a, b) => a.raisedAt.localeCompare(b.raisedAt))) {
    const chosen = [layout.moves[ask.id], (ask as Ask & { category?: string | null }).category].find((k) => k && built.index.has(k));
    const key = chosen ?? defaultNode(ask, built, tree, homes, groupOf);
    const place = built.index.get(key) ?? built.index.get("root:documents")!;
    const fileName = place.tab === "documents" && ask.source.documentId ? homes.get(ask.source.documentId)?.fileName ?? null : null;
    place.node.requests.push(summary(ask, place.node.key, fileName));
  }
  const tabTotals = {} as Record<RequestTab, { openCount: number; closedCount: number; statusCounts: StatusCounts }>;
  for (const t of REQUEST_TABS) {
    const { nodes, uncategorised } = built.trees[t.tab];
    const total = emptyCounts();
    for (const n of [...nodes, uncategorised]) {
      const c = count(n);
      for (const s of Object.keys(total) as (keyof StatusCounts)[]) total[s] += c[s];
    }
    tabTotals[t.tab] = { openCount: total.all - total.closed, closedCount: total.closed, statusCounts: total };
  }
  const responses = Object.fromEntries(
    REQUEST_TABS.map((t) => [
      t.tab,
      { tab: t.tab, ...built.trees[t.tab], ...tabTotals[t.tab], tabCounts: tabTotals } satisfies RequestTreeResponse,
    ])
  ) as Record<RequestTab, RequestTreeResponse>;
  return { built, responses };
}

/** One sub-tab's tree, as the route answers it (synchronous: the demo's screens draw it at once). */
export function demoRequestTree(engagementId: string, tab: RequestTab): RequestTreeResponse {
  return build(engagementId).responses[tab];
}

const TABS = new Set<string>(REQUEST_TABS.map((t) => t.tab));
const hex12 = () => Array.from({ length: 12 }, () => Math.floor(Math.random() * 16).toString(16)).join("");
const LABEL_MAX = 80;

function cleanLabel(raw: unknown): string {
  const label = typeof raw === "string" ? raw.trim() : "";
  if (!label) refuse(422, "label_required");
  if (Array.from(label).some((ch) => ch.charCodeAt(0) < 32 || ch.charCodeAt(0) === 127)) refuse(422, "label_invalid");
  if (Array.from(label).length > LABEL_MAX) refuse(422, "label_too_long");
  return label;
}

/** Another category with this label beside it (same parent, same sub-tab). */
const taken = (tab: string, parentKey: string | null, label: string, except?: string) =>
  layout.categories.some((c) => c.key !== except && c.tab === tab && c.parentKey === parentKey && c.label.toLowerCase() === label.toLowerCase());

export const requestTreeRoutes: DemoRoute[] = [
  {
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/requests\/tree$/,
    handle: ({ params, query }) => {
      const tab = query.get("tab") ?? "documents";
      if (!TABS.has(tab)) refuse(422, "invalid_tab");
      return build(params.id).responses[tab as RequestTab];
    },
  },
  {
    method: "POST",
    path: /^\/engagements\/(?<id>[^/]+)\/request-categories$/,
    handle: ({ params, body }) => {
      const b = (body ?? {}) as { tab?: string; parentKey?: string | null; label?: string };
      if (!b.tab || !TABS.has(b.tab)) refuse(422, "invalid_tab");
      const label = cleanLabel(b.label);
      const parentKey = b.parentKey ?? null;
      let depth = 1;
      if (parentKey) {
        const { built } = build(params.id);
        const parent = built.index.get(parentKey);
        if (!parent) refuse(422, "parent_not_found");
        if (parent!.tab !== b.tab) refuse(422, "parent_tab_mismatch");
        if (parent!.node.kind === "general" || parentKey.startsWith("root:")) refuse(422, "invalid_parent");
        if (parent!.node.kind === "user") {
          if ((parent!.node.depth ?? 1) >= 2) refuse(422, "category_too_deep");
          depth = 2;
        }
      }
      if (layout.categories.length >= 50) refuse(422, "too_many_categories");
      if (taken(b.tab!, parentKey, label)) refuse(409, "category_exists");
      const category: RequestCategory = { key: `cat-${hex12()}`, tab: b.tab as RequestTab, parentKey, label, kind: "user", depth };
      layout = { ...layout, categories: [...layout.categories, category] };
      return { category };
    },
  },
  {
    method: "PATCH",
    path: /^\/engagements\/(?<id>[^/]+)\/request-categories\/(?<key>[^/]+)$/,
    handle: ({ params, body }) => {
      const found = layout.categories.find((c) => c.key === params.key);
      if (!found) refuse(params.key.startsWith("cat-") ? 404 : 409, params.key.startsWith("cat-") ? "category_not_found" : "system_category");
      const label = cleanLabel((body as { label?: string } | null)?.label);
      if (label === found!.label) return { category: found };
      if (taken(found!.tab, found!.parentKey, label, found!.key)) refuse(409, "category_exists");
      const category = { ...found!, label };
      layout = { ...layout, categories: layout.categories.map((c) => (c.key === category.key ? category : c)) };
      return { category };
    },
  },
  {
    method: "DELETE",
    path: /^\/engagements\/(?<id>[^/]+)\/request-categories\/(?<key>[^/]+)$/,
    handle: ({ params }): DeletedCategory => {
      const found = layout.categories.find((c) => c.key === params.key);
      if (!found) refuse(params.key.startsWith("cat-") ? 404 : 409, params.key.startsWith("cat-") ? "category_not_found" : "system_category");
      const gone = new Set([found!.key]);
      for (let grew = true; grew; ) {
        grew = false;
        for (const c of layout.categories) {
          if (!gone.has(c.key) && c.parentKey && gone.has(c.parentKey)) {
            gone.add(c.key);
            grew = true;
          }
        }
      }
      const { built } = build(params.id);
      const movedTo = `root:${found!.tab}`;
      const moved = [...gone].flatMap((k) => built.index.get(k)?.node.requests.map((r) => r.id) ?? []);
      const moves = { ...layout.moves };
      for (const id of moved) moves[id] = movedTo;
      layout = { categories: layout.categories.filter((c) => !gone.has(c.key)), moves };
      const n = moved.length;
      return {
        deleted: [...gone], movedRequests: n, movedTo,
        message: n ? `${n} ${n === 1 ? "request was" : "requests were"} moved to ${ROOT_LABEL}.` : "No requests were moved.",
      };
    },
  },
  {
    method: "POST",
    path: /^\/engagements\/(?<id>[^/]+)\/requests\/(?<ask>[^/]+)\/category$/,
    handle: ({ params, body }) => {
      const category = (body as { category?: unknown } | null)?.category;
      const ask = asks.find((a) => a.id === params.ask);
      if (!ask) throw new ApiError(404, "Request not found.", { detail: "Request not found." }, null);
      const { built } = build(params.id);
      if (typeof category !== "string" || !built.index.has(category)) refuse(422, "invalid_category");
      layout = { ...layout, moves: { ...layout.moves, [ask.id]: category as string } };
      return { ...ask, category };
    },
  },
];
