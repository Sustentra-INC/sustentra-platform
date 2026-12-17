"use client";

import { useState } from "react";

import { ApiError } from "../../../../lib/api";
import { decideCompanyValue, locateCompanyWorkbook, type CompanyValue, type CompanyValueDecisionBody } from "../../api/calcTrace";
import { userFacingApiError } from "../../api/s1Backend";
import { useTraceActions } from "./TraceActions";

// PLACEHOLDER — Debo replaces with Claire's design. It only wires POST .../company-workbook/locate and
// POST .../company-workbook/values/{value_id}: plain fields and buttons, no design decisions here.

const STATUS_WORD: Record<CompanyValue["status"], string> = {
  not_searched: "Not searched",
  not_found: "Not found in the workbook",
  suggested: "Suggested",
  accepted: "Accepted",
  edited: "Edited",
  rejected: "Rejected",
};

export const COMPANY_SOURCE_TEXT = { workbook: "From the workbook", typed: "Typed in Setup" } as const;

/** The server's own sentence, for a failed company-workbook request. A 403 (read-only) is left to the panel. */
function sentence(error: unknown): string {
  return error instanceof ApiError || error instanceof Error ? userFacingApiError(error) : "The request failed.";
}

/** Runs one company-workbook request through the panel's decision runner (one at a time, trace refreshed after). */
function useCompanyRequest() {
  const actions = useTraceActions();
  const [error, setError] = useState<string | null>(null);
  async function run(request: () => Promise<unknown>): Promise<boolean> {
    if (!actions) return false;
    setError(null);
    let ok = false;
    await actions.act(async () => {
      try {
        await request();
        ok = true;
      } catch (e) {
        if (e instanceof ApiError && e.status === 403) throw e; // read-only: the panel hides its actions
        setError(sentence(e));
      }
    });
    return ok;
  }
  return { actions, error, run };
}

/** Step 1's "+": reads the company's workbook (by its document id) and fills in every company value as a suggestion. */
export function useLocateWorkbook() {
  const { actions, error, run } = useCompanyRequest();
  const [documentId, setDocumentId] = useState("");
  return {
    canAct: Boolean(actions),
    busy: actions?.busy ?? false,
    error,
    documentId,
    setDocumentId,
    locate: () => (actions && documentId.trim() ? run(() => locateCompanyWorkbook(actions.engagementId, documentId.trim())) : Promise.resolve(false)),
  };
}

/** The workbook document id field, shown in the Step 1 header for a reviewer who can act. */
export function WorkbookField({ locator }: { locator: ReturnType<typeof useLocateWorkbook> }) {
  if (!locator.canAct) return null;
  return (
    <span>
      <input aria-label="Company workbook document id" placeholder="Workbook document id" value={locator.documentId} onChange={(e) => locator.setDocumentId(e.target.value)} />
    </span>
  );
}

const shown = (value: number | string | null | undefined, unit: string | null | undefined) => (value === null || value === undefined ? "" : `${value}${unit ? ` ${unit}` : ""}`);

/** A company value's status, and the moves from it: Accept a suggestion, Edit, Reject (with a reason), Revert. */
export function CompanyValueControls({ value }: { value: CompanyValue }) {
  const { actions, error, run } = useCompanyRequest();
  const [mode, setMode] = useState<"edit" | "reject" | null>(null);
  const [text, setText] = useState("");
  const [unit, setUnit] = useState("");
  const [reason, setReason] = useState("");

  const decided = value.status === "accepted" || value.status === "edited" || value.status === "rejected";
  const suggested = value.status === "suggested" && value.suggestion ? shown(value.suggestion.value, value.suggestion.unit) : "";
  const busy = actions?.busy ?? false;
  const lineKey = actions?.lineKey;

  const send = async (body: Omit<CompanyValueDecisionBody, "line_key">) => {
    if (!actions) return;
    const ok = await run(() => decideCompanyValue(actions.engagementId, value.id, { line_key: lineKey, ...body }));
    if (ok) setMode(null);
  };

  const status = (
    <span>
      {STATUS_WORD[value.status] ?? value.status}
      {suggested ? `: ${suggested}` : ""}
      {value.entered_by_reviewer ? " (typed by a reviewer)" : ""}
    </span>
  );
  if (!actions || value.status === "not_searched") return <span>{status}</span>;

  const startEdit = () => {
    const current = value.status === "suggested" ? value.suggestion : value;
    setText(current?.value === null || current?.value === undefined ? "" : String(current.value));
    setUnit(current?.unit ?? "");
    setReason("");
    setMode("edit");
  };
  const number = Number(text.replace(/,/g, ""));
  const editReady = text.trim() !== "" && Number.isFinite(number);

  return (
    <span aria-label={`Company value ${value.label}`} role="group">
      {status}{" "}
      {value.status === "suggested" ? (
        <button className="s1-button s1-button--compact" type="button" disabled={busy} onClick={() => void send({ action: "accept" })}>
          Accept
        </button>
      ) : null}
      <button className="s1-button s1-button--compact" type="button" disabled={busy} onClick={startEdit}>
        Edit
      </button>
      {value.status === "suggested" || value.status === "accepted" || value.status === "edited" ? (
        <button className="s1-button s1-button--compact" type="button" disabled={busy} onClick={() => { setReason(""); setMode("reject"); }}>
          Reject
        </button>
      ) : null}
      {decided ? (
        <button className="s1-button s1-button--compact" type="button" disabled={busy} onClick={() => void send({ action: "revert" })}>
          Revert
        </button>
      ) : null}
      {mode === "edit" ? (
        <span>
          <input aria-label={`Value: ${value.label}`} value={text} onChange={(e) => setText(e.target.value)} />
          <input aria-label={`Unit: ${value.label}`} value={unit} onChange={(e) => setUnit(e.target.value)} />
          <button className="s1-button s1-button--compact s1-button--pri" type="button" disabled={busy || !editReady} onClick={() => void send({ action: "edit", value: number, ...(unit.trim() ? { unit: unit.trim() } : {}) })}>
            Save
          </button>
          <button className="s1-button s1-button--compact" type="button" onClick={() => setMode(null)}>
            Cancel
          </button>
        </span>
      ) : null}
      {mode === "reject" ? (
        <span>
          <input aria-label={`Reason: ${value.label}`} value={reason} onChange={(e) => setReason(e.target.value)} />
          <button className="s1-button s1-button--compact s1-button--pri" type="button" disabled={busy || !reason.trim()} onClick={() => void send({ action: "reject", reason: reason.trim() })}>
            Reject value
          </button>
          <button className="s1-button s1-button--compact" type="button" onClick={() => setMode(null)}>
            Cancel
          </button>
        </span>
      ) : null}
      {error ? <span role="alert"> {error}</span> : null}
    </span>
  );
}
