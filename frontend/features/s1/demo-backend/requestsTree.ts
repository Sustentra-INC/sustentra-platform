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

const BOX_SCOPE: Record<string, string> = { scope1: "s1", scope2_location: "s2", scope2_market: "s2", biogenic: "biogenic" };
const UNASSIGNED = { block: "block:unassigned", supporting: "supporting:unassigned" } as const;
/** The Methodology review page's sections and boxes (services/methodology_review.py, BOXES). */
const METHODOLOGY_SECTIONS: { key: string; label: string; boxes: [string, string][] }[] = [
  {
    key: "methodology:section:inventory",
    label: "Inventory Boundary",
    boxes: [
      ["boundary", "Organizational boundary"], ["gases", "Gases covered"], ["scope1", "Scope 1 emission categories"],
      ["scope2_location", "Scope 2 location-based"], ["scope2_market", "Scope 2 market-based"],
      ["biogenic", "Biogenic emissions"], ["exclusions", "Exclusions"],
    ],
  },
  {
    key: "methodology:section:methods",
    label: "Methods",
    boxes: [
      ["factors_scope1", "Scope 1 emission factors source"], ["factors_scope2", "Scope 2 emission factors source"],
      ["gwp", "GWP source"], ["calculation", "Calculation methodology"],
    ],
  },
];
/** Keys from before the sub-tabs mirrored their tabs, and where they show now. */
const ALIASES: Record<string, string> = {
  "root:documents": UNASSIGNED.supporting,
  "methodology:scope2": "methodology:section:inventory",
  "methodology:factors": "methodology:section:methods",
};

interface Built {
  trees: Record<RequestTab, { nodes: TreeNode[]; uncategorised: TreeNode }>;
  index: Map<string, { node: TreeNode; tab: RequestTab }>;
}

function skeleton(tree: EvidenceTree): Built {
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
      const checked = node(`verification:${c.category}`, c.label, "system", lock);
      for (const l2 of c.level2s) checked.children.push(node(`verification:${c.category}:${l2.level2}`, l2.label));
      v.children.push(checked);
    }
    documents.push(s);
    verification.push(v);
  }
  documents.push(node(UNASSIGNED.supporting, "Unassigned supporting evidence"), node(UNASSIGNED.block, "Unassigned documents"));
  const methodology = [
    ...METHODOLOGY_SECTIONS.map((s) => node(s.key, s.label, "system", { children: s.boxes.map(([box, label]) => node(`methodology:${box}`, label)) })),
    node("methodology:base_year", "Base year and recalculation"),
  ];
  const trees: Built["trees"] = {
    documents: { nodes: documents, uncategorised: node("root:documents", "") },
    methodology: { nodes: methodology, uncategorised: node("root:methodology", "") },
    verification: { nodes: verification, uncategorised: node("root:verification", "") },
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
      const parent = c.parentKey ? index.get(ALIASES[c.parentKey] ?? c.parentKey) : null;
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
  tree.blocks.unassigned.forEach((d) => put(d, UNASSIGNED.block));
  [...tree.blocks.supporting.unassigned, ...tree.set_aside].forEach((d) => put(d, UNASSIGNED.supporting));
  return homes;
}

/** A request's default node: its document's place, its Methodology row's box, its data point's scope, else Unassigned
 *  supporting evidence. */
function defaultNode(ask: Ask, built: Built, tree: EvidenceTree, homes: Map<string, { key: string }>, groupOf: Map<string, string>): string {
  const setAside = new Set(tree.set_aside.map((d) => d.document_id));
  const own = ask.source.documentId;
  const answer = threads[ask.id]?.answer?.documentId;
  // A request whose document was replaced follows the document that took its place.
  if (own && setAside.has(own) && answer && homes.has(answer)) return homes.get(answer)!.key;
  if (own) return homes.get(own)?.key ?? UNASSIGNED.supporting;
  if (ask.source.origin === "methodology_row" && ask.source.fieldKey) {
    const field = ask.source.fieldKey;
    const named = `methodology:${field.startsWith("box:") ? field.slice(4) : groupOf.get(field) ?? ""}`;
    const key = ALIASES[named] ?? named;
    return built.index.has(key) ? key : "root:methodology";
  }
  if (ask.source.origin === "data_point") {
    const text = `${ask.source.fieldKey ?? ""} ${ask.source.itemLabel}`.toLowerCase();
    const box = RESULT_BOXES.find((b) => text.includes(b.key));
    const key = box ? `verification:scope:${BOX_SCOPE[box.key]}` : "root:verification";
    return built.index.has(key) ? key : "root:verification";
  }
  return UNASSIGNED.supporting;
}

/**
 * Who moved the request last and when it last became Sent, from its history and replies in time order (the server's
 * request_service._walk): what was written while it was closed or withdrawn does not count.
 */
function walkMoves(ask: Ask, replies: { at: string; client: boolean }[]): { client: boolean; since: string | null } {
  const steps = [
    ...replies.map((r) => ({ at: r.at, step: 0, kind: r.client ? "client" : "team" })),
    ...ask.history.map((h) => ({ at: h.at, step: 1, kind: h.kind as string })),
  ].sort((a, b) => a.at.localeCompare(b.at) || a.step - b.step);
  let mover: "client" | "team" | null = null;
  let since: string | null = null;
  let closed = false;
  for (const { at, step, kind } of steps) {
    if (step) {
      if (kind === "resolved" || kind === "withdrawn") closed = true;
      else if (kind === "reopened") {
        closed = false;
        if (mover === "team") since = at;
      } else if (kind === "sent") {
        closed = false;
        if (mover !== "team") since = at;
        mover = "team";
      }
    } else if (!closed) {
      if (kind === "team" && mover === "client") since = at;
      mover = kind === "client" ? "client" : "team";
    }
  }
  return { client: mover === "client", since: mover === "team" ? since : null };
}

/** A request as the tree lists it, with the status and dates worked out as the server does. */
function summary(ask: Ask, key: string, fileName: string | null): TreeRequest {
  // The opening message (DA-2) is not a reply: not counted, and it never changes the status.
  const all = repliesOf(ask.id).filter((r) => !r.opening);
  const live = all.filter((r) => !r.deleted && r.authorKind !== "system");
  const last = live[live.length - 1];
  const moves = walkMoves(ask, live.map((r) => ({ at: r.createdAt, client: r.authorKind === "client" || Boolean(r.clientResponse) })));
  const status: ServerStatus =
    ask.state === "withdrawn" ? "withdrawn" : ask.state === "resolved" ? "closed" : ask.state === "not_yet_sent" ? "draft" : moves.client ? "awaiting_review" : "awaiting_client";
  const latest = (kind: string) => ask.history.filter((h) => h.kind === kind).at(-1)?.at ?? null;
  const times = [ask.raisedAt, ...ask.history.map((h) => h.at), ...all.map((r) => r.createdAt)];
  return {
    id: ask.id, title: ask.source.itemLabel, text: ask.whatIsNeeded, type: ask.type, state: ask.state,
    raisedBy: ask.raisedByName, raisedAt: ask.raisedAt, fileName, requestNumber: ask.requestNumber, category: key,
    status, replyCount: live.length,
    sentTo: ask.state === "not_yet_sent" ? [] : (ask.sentTo ?? []).map((c) => c.name),
    sentOn: ask.history.find((h) => h.kind === "sent")?.at ?? null,
    pendingSince: status === "awaiting_client" ? moves.since : null,
    closedOn: status === "closed" ? ask.resolution?.at ?? latest("resolved") : null,
    withdrawnOn: status === "withdrawn" ? latest("withdrawn") : null,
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

const emptyCounts = (): StatusCounts => ({ all: 0, draft: 0, awaiting_client: 0, awaiting_review: 0, closed: 0, withdrawn: 0 });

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
  n.closedCount = c.closed + c.withdrawn;
  n.openCount = c.all - n.closedCount;
  return c;
}

function build(engagementId: string): { built: Built; responses: Record<RequestTab, RequestTreeResponse> } {
  const tree = buildTree(null);
  const { groupOf } = demoMethodologyGroups(engagementId);
  const built = skeleton(tree);
  const homes = documentHomes(tree);
  for (const ask of [...asks].sort((a, b) => a.raisedAt.localeCompare(b.raisedAt))) {
    const chosen = [layout.moves[ask.id], (ask as Ask & { category?: string | null }).category]
      .map((k) => (k ? ALIASES[k] ?? k : k))
      .find((k) => k && built.index.has(k));
    const key = chosen ?? defaultNode(ask, built, tree, homes, groupOf);
    const place = built.index.get(ALIASES[key] ?? key) ?? built.index.get(UNASSIGNED.supporting)!;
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
    const ended = total.closed + total.withdrawn;
    tabTotals[t.tab] = { openCount: total.all - ended, closedCount: ended, statusCounts: total };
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
      const movedTo = ALIASES[`root:${found!.tab}`] ?? `root:${found!.tab}`;
      const moved = [...gone].flatMap((k) => built.index.get(k)?.node.requests.map((r) => r.id) ?? []);
      const moves = { ...layout.moves };
      for (const id of moved) moves[id] = movedTo;
      layout = { categories: layout.categories.filter((c) => !gone.has(c.key)), moves };
      const n = moved.length;
      return {
        deleted: [...gone], movedRequests: n, movedTo,
        message: n ? `${n} ${n === 1 ? "request was" : "requests were"} moved to ${found!.tab === "documents" ? "Unassigned supporting evidence" : REQUEST_TABS.find((t) => t.tab === found!.tab)!.label}.` : "No requests were moved.",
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
