/**
 * "Accept all N" in the demo, answered as staging answers it (supporting-documents.md): the preview counts the values
 * the POST would accept and says why it leaves the others; the POST takes exactly `expected_count` or refuses with
 * `count_changed`. The app records the accepts on its values (as it does for a single Accept), so the next preview
 * reads them as decided.
 */
import { ApiError } from "../../../lib/api";
import { candidateIdOf, type AcceptAllPreview, type AcceptAllResult, type AcceptAllSkip } from "../api/acceptAll";
import type { ReviewValue } from "../types/review";
import { demoReviewView } from "./state";
import type { DemoRoute } from "./types";

function reasonOf(v: ReviewValue): AcceptAllSkip["reason"] | null {
  if (v.reviewState === "requested") return "awaiting_evidence";
  if (v.reviewState !== "to_review") return "already_decided";
  if (v.missing) return "empty";
  if (v.ai?.suggested) return "ai_reading";
  if (v.ai?.conflict || v.ai?.disagrees || v.warnings?.length) return "flagged";
  return null;
}

function preview(documentId: string): AcceptAllPreview {
  const all = (demoReviewView() ?? []).filter((v) => v.documentId === documentId);
  if (!all.length) throw new ApiError(404, "Document not found.", { detail: "Document not found." }, null);
  const values = all.filter((v) => !v.withdrawn);
  if (!values.length) throw new ApiError(409, "document_set_aside", { detail: "document_set_aside" }, null);
  const fields: string[] = [];
  const skipped: AcceptAllSkip[] = [];
  for (const v of values) {
    const reason = reasonOf(v);
    if (reason) skipped.push({ field: candidateIdOf(v), reason });
    else fields.push(candidateIdOf(v));
  }
  return { would_accept: fields.length, fields, skipped, document_id: documentId };
}

export const acceptAllRoutes: DemoRoute[] = [
  {
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/documents\/(?<doc>[^/]+)\/accept-all\/preview$/,
    handle: ({ params }) => preview(params.doc),
  },
  {
    method: "POST",
    path: /^\/engagements\/(?<id>[^/]+)\/documents\/(?<doc>[^/]+)\/accept-all$/,
    handle: ({ params, body }): AcceptAllResult => {
      const now = preview(params.doc);
      const expected = (body as { expected_count?: number } | null)?.expected_count;
      if (expected !== undefined && expected !== now.would_accept) {
        throw new ApiError(409, "count_changed", { detail: "count_changed", current_count: now.would_accept }, null);
      }
      return { accepted: now.would_accept, accepted_fields: now.fields, skipped: now.skipped, document_id: params.doc };
    },
  },
];
