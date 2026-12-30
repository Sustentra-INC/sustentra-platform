"use client";

import { useEffect, useState } from "react";

import { ApiError } from "../../../../lib/api";
import { decideCompanyValue, getCompanyWorkbook, listWorkbookDocuments, locateCompanyWorkbook, type CompanyValue, type CompanyValueDecisionBody, type CompanyWorkbookLocated } from "../../api/calcTrace";
import { userFacingApiError } from "../../api/s1Backend";
import { CATEGORY_LOCK_ERRORS } from "../../utils/lockedCategories";
import { Dropdown } from "../Dropdown";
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

/** The server's own sentence, for a failed company-workbook request. */
function sentence(error: unknown): string {
  return error instanceof Error ? userFacingApiError(error) : "The request failed.";
}

/** A 403 (read-only) and a coded 409 (a locked category, a changed value) are the panel's to say, as for every other decision. */
function panelHandles(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  if (error.status === 403) return true;
  if (error.status !== 409) return false;
  const body = error.body as { code?: unknown } | null;
  return typeof body?.code === "string" || Object.values(CATEGORY_LOCK_ERRORS).includes(userFacingApiError(error));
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
        if (panelHandles(e)) throw e;
        setError(sentence(e));
      }
    });
    return ok;
  }
  return { actions, error, run };
}

type Workbook = { document_id: string; file_name: string; excluded?: boolean };

/**
 * What Read workbook starts on: the engagement's inventory workbook, never another spreadsheet (a refrigerant log). Of
 * several, the one read last; "" when there is none, or no telling which.
 */
export function startWorkbook(list: Workbook[], inventory: string[], last: string | null): string {
  const own = list.filter((d) => inventory.includes(d.document_id) && !d.excluded).map((d) => d.document_id);
  return last && own.includes(last) ? last : own.length === 1 ? own[0] : "";
}

/** The one plain line that says what Read workbook found, with a warning when the read was weaker than usual. */
export function locateSummary(result: CompanyWorkbookLocated): string {
  const count = (pick: (p: { found?: string[]; not_found?: string[]; ambiguous?: string[] }) => string[] | undefined) =>
    [...result.lines, result.engagement].reduce((n, p) => n + (pick(p)?.length ?? 0), 0);
  const parts = [`Found ${count((p) => p.found)} values`, `${count((p) => p.not_found)} not found`, `${count((p) => p.ambiguous)} ambiguous`];
  const warnings = [
    result.ai === "failed" ? "Sustentra's AI could not read this workbook, so only the rules were used." : "",
    result.ai === "limit_reached" ? "Sustentra's AI reached its limit, so some values may be missing." : "",
    result.read_in_part ? "Only part of the workbook was read." : "",
  ].filter(Boolean);
  return `${parts.join(", ")}.${warnings.length ? ` Warning: ${warnings.join(" ")}` : ""}`;
}

/** Step 1's workbook picker and "Read workbook": locate is engagement-wide, so it is one action, not one per record. */
export function useWorkbookReader() {
  const { actions, error, run } = useCompanyRequest();
  const engagementId = actions?.engagementId;
  const [workbooks, setWorkbooks] = useState<Workbook[] | null>(null);
  const [documentId, setDocumentId] = useState("");
  const [result, setResult] = useState<CompanyWorkbookLocated | null>(null);
  const [listError, setListError] = useState(false);

  useEffect(() => {
    if (!engagementId) return;
    let cancelled = false;
    (async () => {
      try {
        const list = await listWorkbookDocuments(engagementId);
        const known = await getCompanyWorkbook(engagementId).catch(() => null);
        if (cancelled) return;
        setWorkbooks(list);
        setDocumentId((current) => current || startWorkbook(list, known?.inventory_workbooks ?? [], known?.document_id ?? null));
      } catch {
        if (!cancelled) {
          setListError(true);
          setWorkbooks([]);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [engagementId]);

  return {
    canAct: Boolean(actions),
    busy: actions?.busy ?? false,
    error,
    workbooks,
    listError,
    documentId,
    setDocumentId,
    result,
    read: async () => {
      if (!actions || !documentId) return;
      await run(async () => setResult(await locateCompanyWorkbook(actions.engagementId, documentId)));
    },
  };
}

/** The workbook select, the Read workbook button and what the last read found. Nothing for a role that cannot act. */
export function WorkbookReader({ reader }: { reader: ReturnType<typeof useWorkbookReader> }) {
  if (!reader.canAct) return null;
  const none = reader.workbooks !== null && reader.workbooks.length === 0;
  return (
    <span className="s1-sp-addrow">
      <Dropdown
        ariaLabel="Company workbook"
        value={reader.documentId}
        onChange={reader.setDocumentId}
        disabled={reader.busy || none || reader.workbooks === null}
        placeholder={none ? (reader.listError ? "Workbooks could not be listed" : "No workbook uploaded") : "Choose a workbook"}
        options={(reader.workbooks ?? []).map((d) => ({ value: d.document_id, label: d.file_name }))}
      />
      <button className="s1-button s1-button--compact" type="button" disabled={reader.busy || !reader.documentId} onClick={() => void reader.read()}>
        Read workbook
      </button>
    </span>
  );
}

/** What Read workbook found, or why it failed: one plain line each. */
export function WorkbookReadResult({ reader }: { reader: ReturnType<typeof useWorkbookReader> }) {
  return (
    <>
      {reader.result ? <p role="status">{locateSummary(reader.result)}</p> : null}
      {reader.error ? <p role="alert">{reader.error}</p> : null}
    </>
  );
}

const shown = (value: number | string | null | undefined, unit: string | null | undefined) => (value === null || value === undefined ? "" : `${value}${unit ? ` ${unit}` : ""}`);

/** A company value's status, and the moves from it: Accept a suggestion, Edit, Reject (with a reason), Revert.
 * `inCell`: the cell already shows the suggested number, so the status does not repeat it. `noReject`: without Reject. */
export function CompanyValueControls({ value, inCell = false, noReject = false }: { value: CompanyValue; inCell?: boolean; noReject?: boolean }) {
  const { actions, error, run } = useCompanyRequest();
  const [mode, setMode] = useState<"edit" | "reject" | null>(null);
  const [text, setText] = useState("");
  const [unit, setUnit] = useState("");
  const [reason, setReason] = useState("");

  const decided = value.status === "accepted" || value.status === "edited" || value.status === "rejected";
  const suggested = !inCell && value.status === "suggested" && value.suggestion ? shown(value.suggestion.value, value.suggestion.unit) : "";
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
      {/* Edit is allowed on a value the workbook did not have: the backend asks to "enter the value instead". */}
      <button className="s1-button s1-button--compact" type="button" disabled={busy} onClick={startEdit}>
        Edit
      </button>
      {/* A decided value is taken back with Revert first: the backend refuses Reject on one. */}
      {value.status === "suggested" && !noReject ? (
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
          <input className="s1-input" aria-label={`Value: ${value.label}`} value={text} onChange={(e) => setText(e.target.value)} />
          <input className="s1-input" aria-label={`Unit: ${value.label}`} value={unit} onChange={(e) => setUnit(e.target.value)} />
          <button className="s1-button s1-button--compact s1-button--pri" type="button" disabled={busy || !editReady} onClick={() => void send({ action: "edit", value: number, ...(unit.trim() ? { unit: unit.trim() } : {}) })}>
            Save
          </button>
          <button className="s1-button s1-button--compact" type="button" disabled={busy} onClick={() => setMode(null)}>
            Cancel
          </button>
        </span>
      ) : null}
      {mode === "reject" ? (
        <span>
          <input className="s1-input" aria-label={`Reason: ${value.label}`} value={reason} onChange={(e) => setReason(e.target.value)} />
          <button className="s1-button s1-button--compact s1-button--pri" type="button" disabled={busy || !reason.trim()} onClick={() => void send({ action: "reject", reason: reason.trim() })}>
            Reject value
          </button>
          <button className="s1-button s1-button--compact" type="button" disabled={busy} onClick={() => setMode(null)}>
            Cancel
          </button>
        </span>
      ) : null}
      {error ? <span role="alert"> {error}</span> : null}
    </span>
  );
}
