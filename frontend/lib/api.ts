/**
 * MVP API client (FE-001). One same-origin fetch wrapper for the production
 * auth/tenancy app. Requests go to `/api/v1/*`, which `next.config` rewrites to
 * the backend in dev and Caddy routes in prod. Auth rides on the `__Host-session`
 * cookie via `credentials: "same-origin"` — no bearer tokens, no CORS.
 *
 * The S1 workpaper seam (`features/s1/api`) uses it too (FE-007): every S1 route
 * needs the session cookie and is scoped to the caller's org (SEC-001).
 */

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly body: unknown;
  /** Seconds to wait before retrying, from a `Retry-After` header (lockouts). */
  readonly retryAfter: number | null;

  constructor(status: number, detail: string, body: unknown, retryAfter: number | null) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.body = body;
    this.retryAfter = retryAfter;
  }
}

export interface ApiOptions extends Omit<RequestInit, "body"> {
  /** JSON-serializable body, or a FormData for multipart uploads. */
  body?: unknown;
  /** A read several parts of a screen make at once: callers that ask while it is on its way share one request. */
  share?: boolean;
  /** A read a timer makes by itself: the server does not count it as the person being there (idle sign-out). */
  background?: boolean;
}

/** Same-origin URL for an API path, e.g. for a download link or a preview iframe. */
export function apiPath(path: string): string {
  return `/api/v1${path}`;
}

// A read marked `share` that is already on its way is joined by the callers that ask for the same path meanwhile
// (several parts of a screen read the same thing on mount): one request, each caller gets its own copy of the
// answer. Nothing is kept after the answer arrives, a read that started more than JOIN_WINDOW_MS ago is never
// joined (a stuck one never holds up the next), and any write drops the list, so a read made after a write never
// joins an older read.
const JOIN_WINDOW_MS = 1000;
const inFlightReads = new Map<string, { at: number; promise: Promise<unknown> }>();

/** Forget every read in flight: after an upload, and between tests. */
export function resetSharedReads(): void {
  inFlightReads.clear();
}

export function api<T>(path: string, options: ApiOptions = {}): Promise<T> {
  const method = (options.method ?? "GET").toUpperCase();
  if (method !== "GET") {
    inFlightReads.clear();
    const done = send<T>(path, options);
    const forget = () => inFlightReads.clear();
    done.then(forget, forget);
    return done;
  }
  if (!options.share || options.body !== undefined || options.signal || process.env.NEXT_PUBLIC_S1_DATA_MODE === "fixture") {
    return send<T>(path, options);
  }
  const key = `${path}\n${JSON.stringify(options.headers ?? null)}`;
  const joined = inFlightReads.get(key);
  if (joined && Date.now() - joined.at < JOIN_WINDOW_MS) return joined.promise.then((value) => clone(value as T));
  const started = send<T>(path, options);
  inFlightReads.set(key, { at: Date.now(), promise: started });
  const release = () => {
    if (inFlightReads.get(key)?.promise === started) inFlightReads.delete(key);
  };
  started.then(release, release);
  return started.then((value) => clone(value));
}

function clone<T>(value: T): T {
  return value !== null && typeof value === "object" ? structuredClone(value) : value;
}

async function send<T>(path: string, options: ApiOptions): Promise<T> {
  // The demo site (fixture mode) has no backend: an in-browser stand-in answers the same
  // routes with the demo engagement's data, so the demo runs the same screens as staging.
  if (process.env.NEXT_PUBLIC_S1_DATA_MODE === "fixture") {
    const { demoApi } = await import("../features/s1/demo-backend");
    return demoApi<T>(path, options);
  }
  const { body, headers: headersInit, share, background, ...rest } = options;
  void share;
  const headers = new Headers(headersInit);
  headers.set("Accept", "application/json");

  let payload: BodyInit | undefined;
  if (body instanceof FormData) {
    payload = body; // let the browser set the multipart boundary
  } else if (body !== undefined) {
    payload = JSON.stringify(body);
    if (!headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  }

  if (background) headers.set("X-Background-Poll", "1");

  const response = await fetch(apiPath(path), {
    ...rest,
    headers,
    body: payload,
    credentials: "same-origin",
    cache: "no-store",
  });

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    let parsed: unknown;
    try {
      parsed = await response.json();
      if (parsed && typeof parsed === "object" && "detail" in parsed) {
        const d = (parsed as { detail: unknown }).detail;
        if (typeof d === "string") detail = d;
        // A refusal with a code: {"code": "...", "message": "..."}. The sentence shows; the code stays in `body`.
        else if (d && typeof d === "object" && "message" in d && typeof (d as { message: unknown }).message === "string") detail = (d as { message: string }).message;
        // FastAPI 422s: [{loc, msg, type}, ...] -> "body.slug: String should match pattern ..."
        else if (Array.isArray(d)) detail = d.map(validationMessage).join("; ");
      }
    } catch {
      // Non-JSON error body — keep the status-only message.
    }
    const retryHeader = response.headers.get("Retry-After");
    const retryAfter = retryHeader ? Number(retryHeader) : null;
    throw new ApiError(response.status, detail, parsed, Number.isFinite(retryAfter) ? retryAfter : null);
  }

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** Like `api`, but a 404 resolves to `null` (the resource does not exist yet, or
 *  belongs to another org). Every other failure still throws `ApiError`. */
export async function apiMaybe<T>(path: string, options: ApiOptions = {}): Promise<T | null> {
  try {
    return await api<T>(path, options);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

function validationMessage(item: unknown): string {
  if (item && typeof item === "object" && "msg" in item) {
    const { loc, msg } = item as { loc?: unknown; msg: unknown };
    const field = Array.isArray(loc) ? loc.filter((p) => p !== "body").join(".") : "";
    return field ? `${field}: ${String(msg)}` : String(msg);
  }
  return String(item);
}
