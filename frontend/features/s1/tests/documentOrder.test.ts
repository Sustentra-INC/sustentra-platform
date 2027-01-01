/* PRO-181: the list the panel's previous and next document step through. */
import { describe, expect, it } from "vitest";

import type { EvidenceTree, TreeDocRow } from "../api/evidenceTree";
import { neighbourOf, treeOrder } from "../document-panel/order";

const doc = (id: string, over: Partial<TreeDocRow> = {}) => ({ document_id: id, ...over }) as TreeDocRow;
const line = (key: string, documents: TreeDocRow[]) => ({ line: { key, anchor_kind: "facility" }, documents });
const TREE = {
  lines: [{ key: "l1" }, { key: "l2" }],
  blocks: {
    summary_folders: [{ folder_id: "f", name: "Workbooks" }],
    summary: [doc("in-folder", { folder_id: "f" }), doc("loose")],
    supporting: { scopes: [{ categories: [{ category: "stationary", level2s: [{ lines: [line("l1", [doc("jan"), doc("feb")]), line("l2", [doc("jan")])] }] }] }], unassigned: [doc("mar")] },
    unassigned: [doc("unknown")],
  },
  set_aside: [{ document_id: "old" }],
} as unknown as EvidenceTree;

describe("the order of the list a document was opened from", () => {
  it("is each tab's rows, top to bottom, and only those a count's filter keeps", () => {
    expect(treeOrder(TREE, "summary", null).map((d) => d.documentId)).toEqual(["loose", "in-folder", "unknown", "old"]);
    expect(treeOrder(TREE, "supporting", null).map((d) => d.documentId)).toEqual(["jan", "feb", "jan", "mar", "unknown", "old"]);
    expect(treeOrder(TREE, "supporting", new Set(["feb", "mar"])).map((d) => d.documentId)).toEqual(["feb", "mar"]);
  });

  it("steps from the row opened, and stops at the ends", () => {
    const list = treeOrder(TREE, "supporting", null);
    expect(neighbourOf(list, "jan", "l1", -1)).toBeNull();
    expect(neighbourOf(list, "jan", "l1", 1)).toEqual({ documentId: "feb", lineKey: "l1" });
    // The same document on a second line: its own place.
    expect(neighbourOf(list, "jan", "l2", 1)).toEqual({ documentId: "mar" });
    expect(neighbourOf(list, "old", undefined, 1)).toBeNull();
    expect(neighbourOf(list, "elsewhere", undefined, 1)).toBeUndefined();
  });
});
