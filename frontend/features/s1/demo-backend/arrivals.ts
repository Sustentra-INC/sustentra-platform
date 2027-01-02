/**
 * The "arrived from requests" banner in the demo, answered as staging answers it (requests.md: arrivals,
 * arrivals-dismiss): documents saved or replaced from requests that this user has not opened, newest first, after
 * `since` and after this user's dismissal. A dismissal hides the banner only, not the red dots.
 */
import type { Arrival, ArrivalsResponse } from "../api/arrivals";
import type { TreeDocRow } from "../api/evidenceTree";
import { demoError } from "./errors";
import { buildTree } from "./evidenceTree";
import { demoArrivalsDismissedAt, demoArrivalsOpened, addDemoArrivalOpened, demoFromRequests, setDemoArrivalsDismissedAt } from "./state";
import type { DemoRoute } from "./types";

const READING = new Set(["queued", "processing", "pending", "in_progress"]);

function rowsOfTree(): Map<string, TreeDocRow> {
  const tree = buildTree(null);
  const out = new Map<string, TreeDocRow>();
  const add = (rows: TreeDocRow[] | undefined) => rows?.forEach((r) => out.set(r.document_id, r));
  add(tree.blocks.summary);
  add(tree.blocks.unassigned);
  add(tree.blocks.supporting.unassigned);
  for (const s of tree.blocks.supporting.scopes)
    for (const c of s.categories) {
      for (const l2 of c.level2s) for (const n of l2.lines) add(n.documents);
      add(c.general?.documents);
    }
  return out;
}

export function demoArrivals(since: string | null): ArrivalsResponse {
  const rows = rowsOfTree();
  const dismissed = demoArrivalsDismissedAt();
  const arrivals: Arrival[] = [];
  for (const [documentId, from] of demoFromRequests()) {
    const row = rows.get(documentId);
    if (!row || demoArrivalsOpened().includes(documentId)) continue;
    const reading = READING.has(row.processing_status);
    const waiting = reading ? null : (row.valuesToAccept ?? 0);
    if (waiting === 0 && !from.listedUntilOpened) continue;
    if (since && from.at <= since) continue;
    if (dismissed && from.at <= dismissed) continue;
    arrivals.push({
      document_id: documentId,
      file_name: from.fileName,
      action: from.action,
      // The contract gives no shape for it beyond null; the screens read the replaced file from the tree instead.
      replaced_document: null,
      folder_path: from.folderPath,
      by: from.by,
      by_user_id: from.byUserId,
      at: from.at,
      values_to_accept: waiting,
      reading,
      ask_id: from.askId,
      reply_id: from.replyId,
      file_id: from.fileId,
    });
  }
  arrivals.sort((a, b) => b.at.localeCompare(a.at));
  return { arrivals, count: arrivals.length, dismissed_at: dismissed, opened_document_ids: demoArrivalsOpened() };
}

export const arrivalRoutes: DemoRoute[] = [
  {
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/evidence\/arrivals$/,
    handle: ({ query }) => {
      const since = query.get("since");
      if (since !== null && (since.length > 64 || Number.isNaN(Date.parse(since)))) demoError(422, "invalid_since");
      return demoArrivals(since);
    },
  },
  {
    method: "POST",
    path: /^\/engagements\/(?<id>[^/]+)\/evidence\/arrivals\/(?<document>[^/]+)\/opened$/,
    handle: ({ params }) => {
      if (!demoFromRequests().has(params.document)) demoError(404, "document_not_found");
      addDemoArrivalOpened(params.document);
      return { document_id: params.document };
    },
  },
  {
    method: "POST",
    path: /^\/engagements\/(?<id>[^/]+)\/evidence\/arrivals\/dismiss$/,
    handle: () => {
      const at = new Date().toISOString();
      setDemoArrivalsDismissedAt(at);
      return { dismissed_at: at };
    },
  },
];
