/* PRO-181: the order of the list a document was opened from, for the panel's previous and next document. */
import type { EvidenceTree, TreeDocRow } from "../api/evidenceTree";

export interface ListedDocument {
  documentId: string;
  /** The calculation line its row sits on: it opens for that line. */
  lineKey?: string;
}

/** The Supporting evidence tree's document rows, top to bottom as its tab draws them, closed rows included. */
export function treeOrder(tree: EvidenceTree, tab: "summary" | "supporting", only: ReadonlySet<string> | null): ListedDocument[] {
  const lines = new Set(tree.lines.map((l) => l.key));
  const out: ListedDocument[] = [];
  const add = (documentId: string, from?: string) =>
    out.push({ documentId, ...(from !== undefined && lines.has(from) ? { lineKey: from } : {}) });
  const list = (docs: TreeDocRow[], section: string | undefined, superseded: TreeDocRow[] = []) => {
    for (const doc of docs) {
      if (only && !only.has(doc.document_id)) continue;
      add(doc.document_id, doc.placement_from ?? section);
      for (const old of superseded) if (old.supersededBy?.document_id === doc.document_id) add(old.document_id);
    }
  };
  const { blocks } = tree;
  if (only || tab === "summary") {
    const folders = [...(blocks.summary_folders ?? [])].sort((a, b) => a.name.localeCompare(b.name));
    list(blocks.summary.filter((d) => !d.folder_id), undefined, blocks.summary_superseded);
    for (const folder of folders) list(blocks.summary.filter((d) => d.folder_id === folder.folder_id), undefined, blocks.summary_superseded);
  }
  if (only || tab === "supporting") {
    for (const scope of blocks.supporting.scopes) {
      for (const category of scope.categories) {
        for (const level2 of category.level2s) {
          // A company-wide contractual line has no row of its own: its documents come first (as drawn).
          const flat = level2.lines.filter((n) => category.category === "contractual" && n.line.anchor_kind === "company");
          for (const node of [...flat, ...level2.lines.filter((n) => !flat.includes(n))]) list(node.documents, node.line.key, node.supersededDocuments);
        }
        if (category.general) list(category.general.documents, category.general.key, category.general.supersededDocuments);
      }
    }
    list(blocks.supporting.unassigned, undefined, blocks.supporting.unassigned_superseded);
    const uploads = blocks.supporting.client_uploads;
    if (uploads) list(uploads.documents, uploads.key, uploads.supersededDocuments);
  }
  list(blocks.unassigned, undefined, blocks.unassigned_superseded);
  if (!only) for (const d of tree.set_aside) add(d.document_id);
  return out;
}

/** The nearest other document before (-1) or after (1) the open one; null at an end, undefined when it is not listed. */
export function neighbourOf(list: ListedDocument[], documentId: string, lineKey: string | undefined, step: -1 | 1): ListedDocument | null | undefined {
  let at = list.findIndex((d) => d.documentId === documentId && d.lineKey === lineKey);
  if (at < 0) at = list.findIndex((d) => d.documentId === documentId);
  if (at < 0) return undefined;
  for (let i = at + step; i >= 0 && i < list.length; i += step) if (list[i].documentId !== documentId) return list[i];
  return null;
}
