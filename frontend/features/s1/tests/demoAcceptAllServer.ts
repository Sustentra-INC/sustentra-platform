// The demo backend registers its routes from its index; load it before one of its modules.
import { demoApi } from "../demo-backend";
import { setDemoReviewView } from "../demo-backend/state";
import type { AcceptAllPreview, AcceptAllResult } from "../api/acceptAll";
import type { ReviewValue } from "../types/review";

/** Accept all answered by the demo backend's routes (as staging answers them), over the values a test holds. */
export function demoAcceptAllServer(read: () => ReviewValue[]) {
  const path = (documentId: string) => `/engagements/ENG-1/documents/${encodeURIComponent(documentId)}/accept-all`;
  const posts: number[] = [];
  return {
    posts,
    api: {
      preview: (documentId: string) => {
        setDemoReviewView(read());
        return demoApi<AcceptAllPreview>(`${path(documentId)}/preview`);
      },
      accept: (documentId: string, expectedCount: number) => {
        posts.push(expectedCount);
        setDemoReviewView(read());
        return demoApi<AcceptAllResult>(path(documentId), { method: "POST", body: { expected_count: expectedCount } });
      },
    },
  };
}
