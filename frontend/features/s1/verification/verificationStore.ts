"use client";

import { useCallback, useState } from "react";

import type { Examination, ExaminationState, Finding, NextActionWith } from "../types/verification";

/**
 * Frontend-owned verification dispositions. The backend supplies machine check
 * results only; examination state, next action and findings prose are the
 * verifier's, so they live here — same single-persist pattern as the requests
 * store, ready to move behind a backend in one place.
 */
export interface VerificationStore {
  examinations: Record<string, Examination>;
  findings: Finding[];
  setExaminationState: (dataPointId: string, state: ExaminationState) => void;
  setNextAction: (dataPointId: string, next: NextActionWith) => void;
  registerFinding: (finding: Omit<Finding, "id">) => Finding;
  /** Record examination on a facility row. Who and when are the server's: live, its answer fills them in
   *  (`applyStored`); the demo has no server, so it stamps here. Notes are the comments API's (data_point). */
  recordExamination: (key: string) => void;
  clearExamination: (key: string) => void;
  /** Take the actor and time the server set on a saved finding or examination (R-1). */
  applyStored: (kind: "finding" | "examination", id: string, stored: Record<string, unknown>) => void;
  /** Replace everything with what was loaded from the backend (an engagement was opened). */
  replaceAll: (examinations: Record<string, Examination>, findings: Finding[]) => void;
}

let counter = 0;

export function useVerificationStore(
  initialExaminations: Record<string, Examination> = {},
  initialFindings: Finding[] = [],
  /** Who registers findings in this session (the signed-in person, in backend mode). */
  actorName?: string,
  /** The demo has no server to say who and when, so it stamps here; live never does (R-1). */
  stampHere = false
): VerificationStore {
  const [examinations, setExaminations] = useState<Record<string, Examination>>(initialExaminations);
  const [findings, setFindings] = useState<Finding[]>(initialFindings);

  // A note or notes stored before Notes moved to the comments API are kept as they are: the PUT replaces the whole
  // item, so leaving them out would erase them. Nothing here writes them.
  const patch = (dataPointId: string, next: Partial<Examination>) =>
    setExaminations((cur) => ({
      ...cur,
      [dataPointId]: {
        examinationState: cur[dataPointId]?.examinationState ?? "not_examined",
        nextActionWith: cur[dataPointId]?.nextActionWith ?? "none",
        ...storedNotes(cur[dataPointId]),
        ...next,
      },
    }));

  const setExaminationState = useCallback((dataPointId: string, state: ExaminationState) => {
    patch(dataPointId, { examinationState: state });
  }, []);

  const setNextAction = useCallback((dataPointId: string, next: NextActionWith) => {
    patch(dataPointId, { nextActionWith: next });
  }, []);

  const registerFinding = useCallback((finding: Omit<Finding, "id">): Finding => {
    counter += 1;
    // Unique across reloads: saved findings must never be overwritten by a new one.
    const created: Finding = {
      ...finding,
      id: `FND-${Date.now().toString(36)}-${counter}`,
      ...(stampHere ? { registeredAt: finding.registeredAt ?? new Date().toISOString(), registeredBy: finding.registeredBy ?? actorName } : {}),
    };
    setFindings((cur) => [...cur, created]);
    // Raising a finding is an examination outcome.
    patch(finding.dataPointId, { examinationState: "finding_raised" });
    return created;
  }, [actorName, stampHere]);

  const recordExamination = useCallback((key: string) => {
    patch(key, {
      examinationState: "examined_no_exceptions",
      ...(stampHere ? { examinedBy: actorName, examinedAt: new Date().toISOString() } : {}),
    });
  }, [actorName, stampHere]);

  const clearExamination = useCallback((key: string) => {
    patch(key, { examinationState: "not_examined", examinedBy: undefined, examinedByLogin: undefined, examinedAt: undefined });
  }, []);

  const applyStored = useCallback((kind: "finding" | "examination", id: string, stored: Record<string, unknown>) => {
    const pick = (fields: string[]) => Object.fromEntries(fields.map((f) => [f, stored[f]]));
    if (kind === "finding") {
      const stamps = pick(["registeredBy", "registeredAt", "recordedBy", "recordedAt"]);
      setFindings((cur) => cur.map((f) => (f.id === id ? { ...f, ...stamps } : f)));
      return;
    }
    const stamps = pick(["examinedBy", "examinedByLogin", "examinedAt", "recordedBy", "recordedAt"]);
    // An answer to an earlier save of another state is not what the screen shows now.
    setExaminations((cur) => (cur[id] && cur[id].examinationState === stored.examinationState ? { ...cur, [id]: { ...cur[id], ...stamps } } : cur));
  }, []);

  const replaceAll = useCallback((nextExaminations: Record<string, Examination>, nextFindings: Finding[]) => {
    setExaminations(nextExaminations);
    setFindings(nextFindings);
  }, []);

  return {
    examinations, findings, setExaminationState, setNextAction, registerFinding, recordExamination, clearExamination,
    replaceAll, applyStored,
  };
}

/** The legacy note fields of a stored examination, only those present (so a new item gains no empty keys). */
function storedNotes(stored: Examination | undefined): Pick<Examination, "note" | "notes"> {
  if (!stored) return {};
  return {
    ...(stored.note !== undefined ? { note: stored.note } : {}),
    ...(stored.notes !== undefined ? { notes: stored.notes } : {}),
  };
}
