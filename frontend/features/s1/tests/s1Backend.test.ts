/* @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../../lib/api";
import { rememberRealm } from "../../auth/lastRealm";
import { mapBackendDocumentToEvidenceItem, inlineDocumentUrl } from "../adapters/evidenceAdapter";
import { encodeReviewCandidateToken } from "../adapters/fieldAdapter";
import {
  downloadUrl,
  getSignedInUser,
  isSessionEnded,
  listWorkspaceEvidence,
  processDocument,
  signInAgainPath,
  submitFieldReview,
  uploadDocument,
  uploadDocumentWithProgress,
  PROVIDER_ADMIN_READ_ONLY,
  setViewerRole,
  userFacingApiError,
} from "../api/s1Backend";
import { MAX_UPLOAD_BYTES } from "../constants/uploads";
import type { ExtractedField } from "../types";

const fetchMock = vi.fn();

const candidate = {
  candidate_id: "candidate::EV-1::DOC-1::fuel_quantity",
  evidence_id: "EV-1",
  document_id: "DOC-1",
  field_name: "fuel_quantity",
  display_label: "Fuel quantity",
  normalized_value: 12,
  unit: "gal",
};

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const DOCUMENT = {
  document_id: "DOC-1",
  evidence_id: "EV-1",
  file_name: "bill.pdf",
  mime_type: "application/pdf",
  uploaded_by: "member@acme.test",
  uploaded_at: "2026-01-01T00:00:00Z",
  processing_status: "completed",
};

function routeFetch(input: RequestInfo | URL): Promise<Response> {
  const url = String(input);
  if (url.endsWith("/engagements/ENG-1/documents")) return Promise.resolve(json(200, { items: [DOCUMENT] }));
  if (url.endsWith("/documents/review-state")) {
    return Promise.resolve(
      json(200, { engagement_id: "ENG-1", items: [{ document_id: "DOC-1", evidence_id: "EV-1", latest_run: null, extraction_result: null, reviews: [] }] })
    );
  }
  return Promise.resolve(json(200, { ...DOCUMENT, email: "member@acme.test", role: "org_member" }));
}

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation(routeFetch);
  vi.stubGlobal("fetch", fetchMock);
  window.localStorage.clear();
  document.cookie = "sustentra_realm=; Path=/; Max-Age=0";
});
afterEach(() => vi.unstubAllGlobals());

function calls(): Array<{ url: string; init: RequestInit }> {
  return fetchMock.mock.calls.map(([url, init]) => ({ url: String(url), init: init as RequestInit }));
}

describe("S1 data seam on cookie auth (FE-007)", () => {
  it("sends every request same-origin to /api/v1 with the session cookie", async () => {
    await getSignedInUser();
    await listWorkspaceEvidence("ENG-1");
    await uploadDocument("ENG-1", new File(["pdf"], "bill.pdf", { type: "application/pdf" }));
    await processDocument("DOC-1");
    await submitFieldReview({
      field: { reviewToken: encodeReviewCandidateToken(candidate) } as unknown as ExtractedField,
      decision: "edited",
      reviewedValue: "12",
    });

    const sent = calls();
    expect(sent.length).toBeGreaterThanOrEqual(6);
    for (const { url, init } of sent) {
      expect(url.startsWith("/api/v1/")).toBe(true);
      expect(init.credentials).toBe("same-origin");
      expect(new Headers(init.headers).has("Authorization")).toBe(false);
    }
    expect(sent.map((c) => c.url)).toEqual(
      expect.arrayContaining([
        "/api/v1/auth/me",
        "/api/v1/engagements/ENG-1/documents",
        "/api/v1/engagements/ENG-1/documents/review-state",
        "/api/v1/engagements/ENG-1/documents/upload",
        "/api/v1/documents/DOC-1/pipeline/process",
        "/api/v1/evidence/EV-1/fields/fuel_quantity/review",
      ])
    );
  });

  it("lets the API record the uploader and reviewer from the session", async () => {
    await uploadDocument("ENG-1", new File(["pdf"], "bill.pdf"));
    const upload = calls().find((c) => c.url.endsWith("/upload"))!;
    expect((upload.init.body as FormData).has("uploaded_by")).toBe(false);

    await submitFieldReview({
      field: { reviewToken: encodeReviewCandidateToken(candidate) } as unknown as ExtractedField,
      decision: "accepted",
    });
    const review = calls().find((c) => c.url.endsWith("/review"))!;
    expect(review.init.method).toBe("PUT");
    expect(JSON.parse(String(review.init.body))).not.toHaveProperty("reviewer_id");
  });

  it("sends a rejection as rejected with its reason and no value", async () => {
    await submitFieldReview({
      field: { reviewToken: encodeReviewCandidateToken(candidate) } as unknown as ExtractedField,
      decision: "rejected",
      reviewedValue: "99",
      reviewerNote: "Wrong meter",
    });
    const review = calls().find((c) => c.url.endsWith("/review"))!;
    const body = JSON.parse(String(review.init.body));
    expect(body.decision).toBe("rejected");
    expect(body.reviewer_note).toBe("Wrong meter");
    expect(body).not.toHaveProperty("reviewed_value");
    expect(body).not.toHaveProperty("reviewer_id");
  });

  it("carries the read's own time onto each extracted field", async () => {
    fetchMock.mockImplementation((input: RequestInfo | URL) =>
      String(input).endsWith("/documents/review-state")
        ? Promise.resolve(
            json(200, {
              engagement_id: "ENG-1",
              items: [{
                document_id: "DOC-1", evidence_id: "EV-1", latest_run: null, reviews: [],
                extraction_result: {
                  evidence_id: "EV-1", document_id: "DOC-1", canonical_type_id: "CT-S1-FUELQTY", candidate_count: 1,
                  created_at: "2026-11-15T09:30:00+00:00",
                  items: [{ candidate_id: "C1", evidence_id: "EV-1", document_id: "DOC-1", field_name: "activity_quantity",
                    display_label: "Activity quantity", normalized_value: 120, unit: "therms" }],
                },
              }],
            })
          )
        : routeFetch(input)
    );
    const workspace = await listWorkspaceEvidence("ENG-1");
    expect(workspace.fields.map((f) => f.readAt)).toEqual(["2026-11-15T09:30:00+00:00"]);
  });

  it("treats a 404 on optional per-document data as missing, not an error", async () => {
    const workspace = await listWorkspaceEvidence("ENG-1");
    expect(workspace.evidence).toHaveLength(1);
    expect(workspace.fields).toEqual([]);
  });

  it.each([36, 300])("loads %i documents in two requests, not three per document", async (count) => {
    const docs = Array.from({ length: count }, (_, n) => ({ ...DOCUMENT, document_id: `DOC-${n}`, evidence_id: `EV-${n}` }));
    fetchMock.mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/engagements/ENG-1/documents")) return Promise.resolve(json(200, { items: docs }));
      if (url.endsWith("/documents/review-state")) {
        return Promise.resolve(
          json(200, {
            engagement_id: "ENG-1",
            items: docs.map((d) => ({ document_id: d.document_id, evidence_id: d.evidence_id, latest_run: null, extraction_result: null, reviews: [] })),
          })
        );
      }
      return Promise.resolve(json(404, { detail: "Not Found" }));
    });
    const workspace = await listWorkspaceEvidence("ENG-1");
    expect(workspace.evidence).toHaveLength(count);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("shares identical reads that are on their way, and never one that started before a write", async () => {
    const pending: Array<(r: Response) => void> = [];
    fetchMock.mockImplementation(() => new Promise<Response>((resolve) => pending.push(resolve)));
    const { api } = await import("../../../lib/api");
    const first = api<{ n: number }>("/orgs/o/notifications/unread-count", { share: true });
    const second = api<{ n: number }>("/orgs/o/notifications/unread-count", { share: true });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    // an unmarked read is its own request
    void api("/orgs/o/notifications/unread-count");
    expect(fetchMock).toHaveBeenCalledTimes(2);
    pending.forEach((resolve) => resolve(json(200, { n: 1 })));
    const [a, b] = await Promise.all([first, second]);
    expect(a).toEqual({ n: 1 });
    expect(a).not.toBe(b);
    // after the answer, a new read goes out again
    fetchMock.mockImplementation(() => Promise.resolve(json(200, { n: 2 })));
    expect(await api("/orgs/o/notifications/unread-count", { share: true })).toEqual({ n: 2 });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    // a write drops what is in flight: the read after it is its own request
    fetchMock.mockImplementation(() => new Promise<Response>(() => {}));
    void api("/x", { share: true });
    void api("/y", { method: "POST", body: {} });
    void api("/x", { share: true });
    expect(fetchMock).toHaveBeenCalledTimes(6);
  });

  it("never joins a shared read that started more than a second ago, and starts clean after a reset", async () => {
    vi.useFakeTimers();
    try {
      const { api, resetSharedReads } = await import("../../../lib/api");
      fetchMock.mockImplementation(() => new Promise<Response>(() => {})); // never answers
      void api("/stuck", { share: true });
      void api("/stuck", { share: true });
      expect(fetchMock).toHaveBeenCalledTimes(1);
      vi.advanceTimersByTime(1100);
      void api("/stuck", { share: true });
      expect(fetchMock).toHaveBeenCalledTimes(2);
      resetSharedReads();
      void api("/stuck", { share: true });
      expect(fetchMock).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not hide a failing review-state as nothing read", async () => {
    fetchMock.mockImplementation((input: RequestInfo | URL) =>
      String(input).endsWith("/documents/review-state") ? Promise.resolve(json(404, { detail: "Not Found" })) : routeFetch(input)
    );
    await expect(listWorkspaceEvidence("ENG-1")).rejects.toBeInstanceOf(ApiError);
  });

  it("surfaces a 401 as an ended session", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(json(401, { detail: "Not authenticated" })));
    const error = await listWorkspaceEvidence("ENG-1").catch((e: unknown) => e);
    expect(isSessionEnded(error)).toBe(true);
    expect(isSessionEnded(new ApiError(403, "Forbidden", null, null))).toBe(false);
    expect(isSessionEnded(new Error("network"))).toBe(false);
  });

  it("builds same-origin download and preview URLs", () => {
    expect(downloadUrl("DOC 1")).toBe("/api/v1/documents/DOC%201/download");
    expect(inlineDocumentUrl("DOC-1")).toBe("/api/v1/documents/DOC-1/preview");
    expect(mapBackendDocumentToEvidenceItem(DOCUMENT).downloadUrl).toBe("/api/v1/documents/DOC-1/download");
  });
});

describe("signInAgainPath", () => {
  it("is unknown until the user has signed in on this browser", () => {
    expect(signInAgainPath("/")).toBeNull();
  });

  it("sends org users to their org's login and back", () => {
    rememberRealm({ kind: "org", slug: "acme-foods" });
    expect(signInAgainPath("/?view=evidence")).toBe("/org/acme-foods/login?next=%2F%3Fview%3Devidence");
  });

  it("sends provider admins to the provider login", () => {
    rememberRealm({ kind: "provider" });
    expect(signInAgainPath()).toBe("/provider-admin/login?next=%2F");
  });
});

describe("a provider admin's 403 (report 6 Dec, section 6)", () => {
  afterEach(() => setViewerRole(null));
  const forbidden = () => new ApiError(403, "Forbidden", { detail: "Forbidden" }, null);

  it("says provider admins can view but not change, instead of Forbidden", () => {
    setViewerRole("provider_admin");
    expect(userFacingApiError(forbidden())).toBe("Provider admins can view but not change client engagements");
    expect(PROVIDER_ADMIN_READ_ONLY).toBe("Provider admins can view but not change client engagements");
  });

  it("leaves everyone else's 403, and a provider admin's other errors, as the server sent them", () => {
    setViewerRole("org_member");
    expect(userFacingApiError(forbidden())).toBe("Forbidden");
    setViewerRole(null);
    expect(userFacingApiError(forbidden())).toBe("Forbidden");
    setViewerRole("provider_admin");
    expect(userFacingApiError(new ApiError(403, "Your role can't do this.", null, null))).toBe("Your role can't do this.");
    expect(userFacingApiError(new ApiError(409, "Engagement is archived.", null, null))).toBe("Engagement is archived.");
  });
});

describe("upload size limit (INFRA-007)", () => {
  it("refuses a file over the limit without sending it", async () => {
    const big = new File(["x"], "big.pdf", { type: "application/pdf" });
    Object.defineProperty(big, "size", { value: MAX_UPLOAD_BYTES + 1 });
    const error = await uploadDocument("ENG-1", big).catch((e: unknown) => e);
    expect(userFacingApiError(error)).toBe("This file is larger than the 25 MB upload limit.");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("uploads a file at the limit", async () => {
    const file = new File(["x"], "ok.pdf", { type: "application/pdf" });
    Object.defineProperty(file, "size", { value: MAX_UPLOAD_BYTES });
    await uploadDocument("ENG-1", file);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("shows the same message for a 413 from the API or the proxy", () => {
    const fromApi = new ApiError(413, "File is too large. The maximum upload size is 25 MB.", null, null);
    const fromProxy = new ApiError(413, "Request failed (413)", null, null);
    expect(userFacingApiError(fromApi)).toBe("This file is larger than the 25 MB upload limit.");
    expect(userFacingApiError(fromProxy)).toBe("This file is larger than the 25 MB upload limit.");
    expect(userFacingApiError(new ApiError(400, "Bad file", null, null))).toBe("Bad file");
  });
});

describe("files no parser can read", () => {
  const UNREADABLE =
    "qa_archive.zip can't be read here. Upload a PDF, Word (.doc or .docx), Excel (.xls or .xlsx), CSV or text file, " +
    "an email (.eml or .msg), or a scan or photo (PNG, JPG, TIFF or HEIC).";

  it("refuses them without sending anything", async () => {
    const zip = new File(["PK"], "qa_archive.zip", { type: "application/zip" });
    const error = await uploadDocument("ENG-1", zip).catch((e: unknown) => e);
    expect(userFacingApiError(error)).toBe(UNREADABLE);
    expect(fetchMock).not.toHaveBeenCalled();

    const open = vi.spyOn(XMLHttpRequest.prototype, "open");
    const progress = await uploadDocumentWithProgress("ENG-1", zip, vi.fn()).catch((e: unknown) => e);
    expect(userFacingApiError(progress)).toBe(UNREADABLE);
    expect(open).not.toHaveBeenCalled();
    open.mockRestore();
  });

  it("shows the API's 415 in its own words", () => {
    expect(userFacingApiError(new ApiError(415, UNREADABLE, { detail: UNREADABLE }, null))).toBe(UNREADABLE);
  });
});

describe("halted documents (unreadable / unsupported)", () => {
  const failed = { ...DOCUMENT, processing_status: "failed" };

  it("shows the pipeline's halt reason on the evidence row", () => {
    const run = { status: "failed", errors: ["Parser stage returned failed status."],
      halt_reason: { code: "unreadable_document", message: "Unreadable document: ..." } };
    const item = mapBackendDocumentToEvidenceItem(failed, run);
    expect(item.processingState).toBe("blocked");
    expect(item.haltReason).toBe("File could not be read.");
  });

  it("says when a file is password-protected, and what to ask for", () => {
    const run = { status: "failed", errors: ["Parser stage returned failed status."],
      halt_reason: { code: "password_protected", message: "This file is password-protected, ..." } };
    const item = mapBackendDocumentToEvidenceItem(failed, run);
    expect(item.processingState).toBe("blocked");
    expect(item.haltReason).toBe("Password-protected: ask the client for a copy without a password.");
  });

  it("maps a document whose type was not recognised to choosing its type", () => {
    const run = { status: "partial", candidate_count: 0, target_count: 0,
      halt_reason: { code: "unsupported_document", message: "Unsupported document type: ..." } };
    expect(mapBackendDocumentToEvidenceItem(DOCUMENT, run).haltReason).toBe(
      "We couldn't tell what kind of document this is. Choose its type in Supporting documents."
    );
  });

  it("falls back to the error text when there is no structured halt", () => {
    expect(mapBackendDocumentToEvidenceItem(failed, { status: "failed", errors: ["boom"] }).haltReason).toBe(
      "Processing failed. Retry available."
    );
  });

  it("turns the API's 422 halt message into the short reason", () => {
    expect(userFacingApiError(new ApiError(422, "Unreadable document: no text could be extracted ...", null, null)))
      .toBe("File could not be read.");
    expect(userFacingApiError(new ApiError(422, "Unsupported document type: it does not match ...", null, null)))
      .toBe("We couldn't tell what kind of document this is. Choose its type in Supporting documents.");
  });
});
