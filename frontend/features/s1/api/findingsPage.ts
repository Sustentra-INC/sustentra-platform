import { ApiError, api } from "../../../lib/api";
import type { StalePart } from "./signoffs";

/** Findings and conclusions (PRO-198, findings-page.md): the typed fields and the review trail. */

export const FINDINGS_PAGE_KEY = "findings_and_conclusions";

export type TextFieldId =
  | "materiality_notes"
  | "methodology_summary"
  | "methodology_inventory_boundary"
  | "methodology_method"
  | "methodology_base_year"
  | "verification_observations"
  | "significant_judgment"
  | "limitations"
  | "subsequent_events"
  | "conclusions";
export type NumberFieldId = "corrected_location" | "uncorrected_location" | "corrected_market" | "uncorrected_market";
export type FieldId = TextFieldId | NumberFieldId;

export const NUMBER_FIELDS: readonly NumberFieldId[] = ["corrected_location", "uncorrected_location", "corrected_market", "uncorrected_market"];

export interface FindingsField {
  field: FieldId;
  value: string;
  /** 0 while nobody has saved it. */
  version: number;
  updated_by: string | null;
  updated_at: string | null;
}

export type TrailPageId = "supporting_documents" | "methodology_review" | "verification" | "findings_and_conclusions";

export interface TrailPerson {
  name: string;
  initials: string;
  user_id: string | null;
  at: string;
  mine: boolean;
  stale: boolean;
  stale_reason: string | null;
  stale_parts: StalePart[];
}

export interface TrailPage {
  page: TrailPageId;
  /** null: the page has no Accept among its sign-offs, which is not the same as nobody. */
  accepted: TrailPerson[] | null;
  reviewed: TrailPerson[];
}

const base = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}`;

export function getFindingsFields(engagementId: string): Promise<{ items: FindingsField[] }> {
  return api<{ items: FindingsField[] }>(`${base(engagementId)}/findings-fields`);
}

export function putFindingsField(engagementId: string, field: FieldId, value: string, baseVersion: number): Promise<FindingsField> {
  return api<FindingsField>(`${base(engagementId)}/findings-fields/${field}`, { method: "PUT", body: { value, base_version: baseVersion } });
}

/** The fingerprint of what the figures are worked from: read before them, sent back with Accept and Review. */
export function getReviewBasis(engagementId: string): Promise<{ basis: string }> {
  return api<{ basis: string }>(`${base(engagementId)}/review-basis`);
}

export function getReviewTrail(engagementId: string): Promise<{ items: TrailPage[] }> {
  return api<{ items: TrailPage[] }>(`${base(engagementId)}/review-trail`);
}

/** 409 field_changed: what someone else saved. */
export function changedField(error: unknown): FindingsField | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const body = error.body as { detail?: unknown; current?: unknown } | null;
  return body?.detail === "field_changed" && body.current && typeof body.current === "object" ? (body.current as FindingsField) : null;
}
