import type { BackendDocumentLike } from "../adapters/evidenceAdapter";
import type { EvidenceTree } from "../api/evidenceTree";

const NONE = { documents: 0, values: 0, accepted: 0, to_review: 0, issues: 0, pct_accepted: 0 };

/** An evidence tree for the app's tests: every document the fake server holds, under Unassigned documents. */
export function treeOfDocuments(documents: BackendDocumentLike[]): EvidenceTree {
  return {
    blocks: {
      summary_counts: NONE,
      unassigned_counts: { ...NONE, documents: documents.length },
      summary: [],
      unassigned: documents.map((d) => ({
        document_id: d.document_id,
        file_name: d.file_name,
        period_start: null,
        period_end: null,
        facility_id: null,
        facility_name: null,
        processing_status: d.processing_status,
        detected_type: null,
        also_in: [],
        value_family: null,
        values: 0,
        accepted: 0,
        flags: [],
      })),
      supporting: { scopes: [], unassigned: [], unassigned_counts: NONE },
    },
    facilities: [],
    vehicle_groups: [],
    lines: [],
    set_aside: [],
  };
}
