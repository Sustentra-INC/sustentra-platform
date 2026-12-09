/**
 * The plain workspace reads in the demo, answered as staging answers them: the documents list
 * (supporting-documents.md), each document's latest processing run, and the workpaper items
 * (workpaper-and-output.md). Built from what the app holds; the dashboard draws from these as it does live.
 */
import type { BackendDocumentLike } from "../adapters/evidenceAdapter";
import type { ProcessingRunView } from "../api/processingRuns";
import type { DocumentDecision, EvidenceItem } from "../types/evidence";
import type { Examination, Finding } from "../types/verification";
import { demoError } from "./errors";
import type { DemoRoute } from "./types";

export interface DemoWorkspace {
  evidence: EvidenceItem[];
  findings: Finding[];
  examinations: Record<string, Examination>;
  documents: Record<string, DocumentDecision>;
}

let workspace: DemoWorkspace = { evidence: [], findings: [], examinations: {}, documents: {} };

export function setDemoWorkspace(next: DemoWorkspace): void {
  workspace = next;
}

/** The server's status for a document, from how the demo holds it. */
const STATUS: Record<string, string> = { extracted: "completed", blocked: "failed", not_ingested: "not_started" };

const KINDS = ["ask", "finding", "examination", "document", "methodology"];

export const workspaceReadRoutes: DemoRoute[] = [
  {
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/documents$/,
    handle: (): { items: BackendDocumentLike[] } => ({
      items: workspace.evidence.map((d) => ({
        document_id: d.documentId,
        file_name: d.filename,
        uploaded_by: d.uploadedBy.name,
        uploaded_at: d.uploadedAt,
        processing_status: STATUS[d.processingState] ?? "in_progress",
      })),
    }),
  },
  {
    // The batch of the per-document reads: the demo has no run, read or decision per document (each of those routes
    // answers 404 here), so no document has an entry.
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/documents\/review-state$/,
    handle: ({ params }): { engagement_id: string; items: [] } => ({ engagement_id: params.id, items: [] }),
  },
  {
    // The demo reads a document at once: no run is ever in flight, and a blocked document's last run failed.
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/processing-runs$/,
    handle: ({ params }): { items: ProcessingRunView[] } => ({
      items: workspace.evidence
        .filter((d) => d.processingState === "blocked")
        .map((d) => ({
          run_id: `run-${d.documentId}`, document_id: d.documentId, engagement_id: params.id, evidence_id: null,
          status: "failed", started_at: d.uploadedAt, completed_at: d.uploadedAt, error: "The document could not be read.",
        }) as ProcessingRunView),
    }),
  },
  {
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/workpaper-items$/,
    handle: ({ params, query }) => {
      const kind = query.get("kind");
      if (kind !== null && !KINDS.includes(kind)) demoError(422, "kind must be one of ask, finding, examination, document, methodology");
      const at = "2026-01-20T10:00:00Z";
      const item = (k: string, key: string, payload: object) => ({ engagement_id: params.id, kind: k, item_key: key, payload, created_at: at, updated_at: at });
      const items = [
        ...workspace.findings.map((f) => item("finding", f.id, f)),
        ...Object.entries(workspace.examinations).map(([dataPointId, e]) => item("examination", dataPointId, { ...e, dataPointId })),
        ...Object.entries(workspace.documents).map(([id, d]) => item("document", id, d)),
      ];
      return { items: kind ? items.filter((i) => i.kind === kind) : items };
    },
  },
];
