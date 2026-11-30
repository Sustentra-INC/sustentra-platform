import type { EvidenceTree, TreeDocRow } from "../api/evidenceTree";
import type { Ask } from "../types/requests";
import { awaitsReview, isClosed, type RequestThread } from "./threads";
import { RESULT_BOXES } from "../utils/verificationTable";

/**
 * Where each request sits on Requests (W-04). Requests are grouped the way their screens are:
 *  - Supporting documents: Summary documents and workbook, Unassigned, then Scope > emission
 *    category > fuel, from the same evidence tree the Supporting documents screen shows. Every
 *    emission category also has a General folder (no specific fuel or gas).
 *  - Methodology review: its sections, as the methodology API lists them.
 *  - Verification: its result boxes > emission category > calculation line, each category with
 *    its General folder.
 * A request's home is worked out from its document or data point each time, so it follows its
 * document when that gets a line. A move or a user category (the layout) overrides it.
 *
 * TODO(backend): the API does not store user categories or moves yet (see W-12). Live mode keeps
 * the layout in the page's state only; the demo saves it with the rest of the demo state.
 */

export type RequestTab = "documents" | "methodology" | "verification";

export const REQUEST_TABS: { tab: RequestTab; label: string }[] = [
  { tab: "documents", label: "Supporting documents" },
  { tab: "methodology", label: "Methodology review" },
  { tab: "verification", label: "Verification" },
];

export interface UserCategory {
  id: string;
  tab: RequestTab;
  /** The folder it sits in, or null for the top of its sub-tab. */
  parent: string | null;
  name: string;
}

export interface RequestLayout {
  categories: UserCategory[];
  /** Request id to the folder it was moved to. */
  moves: Record<string, string>;
}

export const EMPTY_LAYOUT: RequestLayout = { categories: [], moves: {} };

/**
 * heading: a label row with no requests of its own (SCOPE 1). The others are folders.
 * category: an emission category, which owns a General folder.
 */
export type GroupKind = "block" | "unassigned" | "heading" | "category" | "fuel" | "general" | "section" | "box" | "line" | "user";

export interface GroupNode {
  key: string;
  tab: RequestTab;
  label: string;
  kind: GroupKind;
  parent: string | null;
  children: GroupNode[];
}

export interface RequestSources {
  /** The Supporting documents tree (GET /engagements/{id}/evidence-tree). */
  tree?: EvidenceTree | null;
  /** Methodology review's sections, in its order. */
  methodologyGroups?: { group: string; label: string }[] | null;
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

export const UNASSIGNED: Record<RequestTab, string> = {
  documents: "doc:unassigned",
  methodology: "mr:unassigned",
  verification: "ver:unassigned",
};

// Verification boxes and the evidence scopes whose categories they hold.
const BOX_SCOPE: Record<string, string> = { scope1: "s1", scope2_location: "s2", scope2_market: "s2", biogenic: "biogenic" };
/** Contractual instruments only move the market-based total. */
const BOX_SKIPS: Record<string, string[]> = { scope2_location: ["contractual"] };

function node(key: string, tab: RequestTab, label: string, kind: GroupKind, parent: string | null): GroupNode {
  return { key, tab, label, kind, parent, children: [] };
}

/** The three sub-tabs' folders, user categories included, in screen order. */
export function buildGroups(sources: RequestSources, layout: RequestLayout): Record<RequestTab, GroupNode[]> {
  const tree = sources.tree ?? null;

  const documents: GroupNode[] = [node("doc:summary", "documents", "Summary documents and workbook", "block", null), node(UNASSIGNED.documents, "documents", "Unassigned", "unassigned", null)];
  for (const scope of tree?.blocks.supporting.scopes ?? []) {
    const heading = node(`doc:scope:${scope.scope}`, "documents", scope.label, "heading", null);
    for (const category of scope.categories) {
      const cat = node(`doc:cat:${scope.scope}:${category.category}`, "documents", category.label, "category", heading.key);
      for (const l2 of category.level2s) cat.children.push(node(`doc:fuel:${scope.scope}:${category.category}:${l2.level2}`, "documents", l2.label, "fuel", cat.key));
      cat.children.push(node(`doc:general:${scope.scope}:${category.category}`, "documents", "General", "general", cat.key));
      heading.children.push(cat);
    }
    documents.push(heading);
  }

  const methodology: GroupNode[] = [node(UNASSIGNED.methodology, "methodology", "Unassigned", "unassigned", null)];
  for (const g of sources.methodologyGroups ?? []) methodology.push(node(`mr:section:${g.group}`, "methodology", g.label, "section", null));

  const verification: GroupNode[] = [node(UNASSIGNED.verification, "verification", "Unassigned", "unassigned", null)];
  if (tree) {
    for (const box of RESULT_BOXES) {
      const b = node(`ver:box:${box.key}`, "verification", box.title, "box", null);
      const scope = tree.blocks.supporting.scopes.find((s) => s.scope === BOX_SCOPE[box.key]);
      for (const category of scope?.categories ?? []) {
        if (BOX_SKIPS[box.key]?.includes(category.category)) continue;
        const cat = node(`ver:cat:${box.key}:${category.category}`, "verification", category.label, "category", b.key);
        for (const l2 of category.level2s) {
          for (const line of l2.lines) {
            cat.children.push(node(`ver:line:${box.key}:${line.line.key}`, "verification", `${l2.label} · ${line.line.label}`, "line", cat.key));
          }
        }
        cat.children.push(node(`ver:general:${box.key}:${category.category}`, "verification", "General", "general", cat.key));
        b.children.push(cat);
      }
      verification.push(b);
    }
  }

  const roots: Record<RequestTab, GroupNode[]> = { documents, methodology, verification };
  // User categories: under their parent folder (after its own children), else at the end of their sub-tab.
  const index = indexGroups(roots);
  const pending = [...layout.categories];
  let placed = true;
  while (pending.length && placed) {
    placed = false;
    for (let i = 0; i < pending.length; i += 1) {
      const c = pending[i];
      const parent = c.parent ? index.get(c.parent) : null;
      if (c.parent && !parent) continue; // its parent is not placed yet (or is gone)
      const n = node(userKey(c.id), c.tab, c.name, "user", parent ? parent.key : null);
      (parent ? parent.children : roots[c.tab]).push(n);
      index.set(n.key, n);
      pending.splice(i, 1);
      i -= 1;
      placed = true;
    }
  }
  // A category whose parent folder no longer exists goes to the top of its sub-tab.
  for (const c of pending) {
    const n = node(userKey(c.id), c.tab, c.name, "user", null);
    roots[c.tab].push(n);
    index.set(n.key, n);
  }
  return roots;
}

export const userKey = (id: string) => `user:${id}`;

export function indexGroups(roots: Record<RequestTab, GroupNode[]>): Map<string, GroupNode> {
  const index = new Map<string, GroupNode>();
  const walk = (n: GroupNode) => {
    index.set(n.key, n);
    n.children.forEach(walk);
  };
  Object.values(roots).forEach((list) => list.forEach(walk));
  return index;
}

/** Where each document sits on the Supporting documents tree, and its file name. */
export function documentHomes(tree: EvidenceTree | null | undefined): Map<string, { key: string; fileName: string }> {
  const homes = new Map<string, { key: string; fileName: string }>();
  if (!tree) return homes;
  const put = (row: TreeDocRow | { document_id: string; file_name: string }, key: string) => {
    if (!homes.has(row.document_id)) homes.set(row.document_id, { key, fileName: row.file_name });
  };
  tree.blocks.summary.forEach((d) => put(d, "doc:summary"));
  for (const scope of tree.blocks.supporting.scopes) {
    for (const category of scope.categories) {
      for (const l2 of category.level2s) {
        for (const line of l2.lines) line.documents.forEach((d) => put(d, `doc:fuel:${scope.scope}:${category.category}:${l2.level2}`));
      }
      category.general?.documents.forEach((d) => put(d, `doc:general:${scope.scope}:${category.category}`));
    }
  }
  tree.blocks.unassigned.forEach((d) => put(d, UNASSIGNED.documents));
  tree.blocks.supporting.unassigned.forEach((d) => put(d, UNASSIGNED.documents));
  tree.set_aside.forEach((d) => put(d, UNASSIGNED.documents));
  return homes;
}

/** A request's own home: its document's place on Supporting documents, a coverage check's data
 *  point on Verification, else Supporting documents' Unassigned. */
export function autoPlace(ask: Ask, homes: Map<string, { key: string }>, index: Map<string, GroupNode>): string {
  const docId = ask.source.documentId;
  if (docId) return homes.get(docId)?.key ?? UNASSIGNED.documents;
  if (ask.source.origin === "data_point") {
    const text = `${ask.source.fieldKey ?? ""} ${ask.source.itemLabel}`.toLowerCase();
    // A data point key names its box ("scope2_market_total"); Scope 1 and biogenic keys name just the scope.
    const box = RESULT_BOXES.find((b) => text.includes(b.key));
    const key = box ? `ver:box:${box.key}` : UNASSIGNED.verification;
    return index.has(key) ? key : UNASSIGNED.verification;
  }
  return UNASSIGNED.documents;
}

/** Every listed request's folder: its move if that folder still exists, else its own home. */
export function placeAsks(
  asks: Ask[],
  sources: RequestSources,
  layout: RequestLayout,
  index: Map<string, GroupNode>,
  /** Request id to the document that answers it (a reply file saved or replaced, W-07). */
  answers: Record<string, string> = {}
): Map<string, string> {
  const homes = documentHomes(sources.tree);
  const setAside = new Set((sources.tree?.set_aside ?? []).map((d) => d.document_id));
  const placed = new Map<string, string>();
  for (const ask of asks) {
    const moved = layout.moves[ask.id];
    // A request whose document was replaced follows the document that took its place.
    const own = ask.source.documentId;
    const answer = answers[ask.id];
    const replaced = own && setAside.has(own) && answer && homes.has(answer);
    const auto = replaced ? homes.get(answer)!.key : autoPlace(ask, homes, index);
    placed.set(ask.id, moved && index.get(moved)?.kind !== "heading" && index.has(moved) ? moved : index.has(auto) ? auto : UNASSIGNED.documents);
  }
  return placed;
}

/** A request with a document or a data point has a folder of its own to go back to. */
export const hasHome = (ask: Ask) => Boolean(ask.source.documentId) || ask.source.origin === "data_point";

/**
 * Deletes a user category and its sub-categories. Their requests go back to their home folder
 * (the move is cleared, so their document or data point places them again); a request with no
 * home goes to the deleted category's sub-tab Unassigned.
 */
export function deleteUserCategory(layout: RequestLayout, id: string, asks: Ask[]): RequestLayout {
  const gone = new Set<string>([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const c of layout.categories) {
      if (!gone.has(c.id) && c.parent && c.parent.startsWith("user:") && gone.has(c.parent.slice(5))) {
        gone.add(c.id);
        grew = true;
      }
    }
  }
  const tab = layout.categories.find((c) => c.id === id)?.tab ?? "documents";
  const goneKeys = new Set([...gone].map(userKey));
  const byId = new Map(asks.map((a) => [a.id, a]));
  const moves: Record<string, string> = {};
  for (const [askId, key] of Object.entries(layout.moves)) {
    if (!goneKeys.has(key)) moves[askId] = key;
    else {
      const ask = byId.get(askId);
      if (ask && !hasHome(ask)) moves[askId] = UNASSIGNED[tab];
    }
  }
  return { categories: layout.categories.filter((c) => !gone.has(c.id)), moves };
}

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
    if (n.kind !== "heading") out.push({ value: n.key, label: groupPath(n.key, index), tab: n.tab });
    n.children.forEach(walk);
  };
  for (const t of REQUEST_TABS) if (!tab || t.tab === tab) roots[t.tab].forEach(walk);
  return out;
}

/** Folders a category can be placed under: the ones that group requests, not General or Unassigned. */
export const canHoldCategories = (n: GroupNode) => n.kind !== "heading" && n.kind !== "general" && n.kind !== "unassigned";
