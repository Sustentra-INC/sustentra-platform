"use client";

import { useCallback, useMemo, useState } from "react";

import { ContainerStateSurface } from "../components/ContainerStateSurface";
import type { ReviewValue } from "../types/review";
import { DocumentSource, type SourceFile } from "./DocumentSource";
import { fieldOfValue, markDrawer, totalPlaces, type RecordMark } from "./highlights";
import { RecordNotes, type NoteSources } from "./notes";
import { RecordCard } from "./RecordCard";
import { SelectionToolbar } from "./SelectionToolbar";
import { applySelection, type DocumentSelection, type SelectionTarget } from "./selection";
import type { DocumentRecordState } from "./useDocumentRecord";

const NO_MARKS: RecordMark[] = [];

/** A document with its record: the file on the left, the Record and Reference information boxes on the right. */
export function RecordReview({
  file,
  state,
  readings,
  valueId,
  readOnly,
  notes,
  onAddToRequest,
}: {
  file: SourceFile;
  state: DocumentRecordState;
  /** The values read from the document, for the highlights the read made. */
  readings: ReviewValue[];
  /** Opened at this value (a link from a table): its field is circled. */
  valueId?: string;
  readOnly?: boolean;
  notes?: NoteSources;
  onAddToRequest?: () => void;
}) {
  const { form, answer, change } = state;
  const [asked, setAsked] = useState<{ field: string } | null>(null);
  const [focus, setFocus] = useState<{ field: string } | null>(null);
  const [selection, setSelection] = useState<DocumentSelection | null>(null);
  const [opened, setOpened] = useState(false);
  const selected = asked?.field ?? null;

  // The value a link asked for, once the record is here.
  if (!opened && form && answer) {
    setOpened(true);
    const field = fieldOfValue(valueId, form, answer.fields, readings);
    if (field) setAsked({ field });
  }

  const [draw] = useState(markDrawer);
  const totals = useMemo(() => totalPlaces(answer?.printed_totals, file.format), [answer?.printed_totals, file.format]);
  const marks = useMemo(() => (form && answer ? draw(form, answer.fields, readings, Boolean(state.accepted), totals) : NO_MARKS), [draw, form, answer, readings, state.accepted, totals]);
  // In a workbook or CSV a quantity's box asks again each time it is focused or clicked, so its cell comes back after
  // scrolling away. Elsewhere that would turn a page back or re-centre text that is already in sight.
  const again = file.format === "xlsx" || file.format === "csv";
  const select = useCallback((field: string) => setAsked((cur) => (cur?.field === field && !(again && field.startsWith("quantity")) ? cur : { field })), [again]);
  const pick = useCallback((field: string) => {
    setAsked({ field });
    setFocus({ field });
  }, []);
  const clear = useCallback(() => {
    setSelection(null);
    window.getSelection()?.removeAllRanges();
  }, []);

  function fill(target: SelectionTarget) {
    if (!selection || !form) return;
    const done = applySelection(form, target, selection);
    change(() => done.form);
    clear();
    pick(done.field);
  }

  if (!form || !answer) {
    return (
      <div className="s1-dp-body">
        <div className="s1-dp-source">
          <DocumentSource file={file} marks={[]} selected={null} goTo={null} onPick={() => undefined} />
        </div>
        <aside className="s1-dp-card" aria-label="Record review">
          {state.status === "failed" ? (
            <p className="s1-field-error" role="alert">
              Couldn&apos;t open the record. {state.message}{" "}
              <button className="s1-linklike" type="button" onClick={state.reload}>
                Try again
              </button>
            </p>
          ) : (
            <ContainerStateSurface state="loading" label="Loading document" />
          )}
        </aside>
      </div>
    );
  }
  return (
    <div className="s1-dp-body">
      <div className="s1-dp-source">
        <DocumentSource file={file} marks={marks} selected={selected} goTo={asked} onPick={pick} selecting={Boolean(selection)} onSelect={readOnly ? undefined : setSelection} />
      </div>
      <RecordNotes
        form={form}
        fields={answer.fields}
        readings={readings}
        accepted={Boolean(state.accepted)}
        typeItem={notes?.typeItem}
        check={notes?.check}
        onChooseQuantity={
          notes?.onChooseQuantity && !readOnly
            ? async (value, basis, isOpen) => {
                await notes.onChooseQuantity!(value, basis, isOpen);
                state.reload();
              }
            : undefined
        }
      >
        <RecordCard state={state} selected={selected} onSelect={select} onAddToRequest={onAddToRequest} readOnly={readOnly} focus={focus} />
      </RecordNotes>
      {selection && !readOnly ? <SelectionToolbar selection={selection} form={form} fields={answer.fields} onPick={fill} onClose={clear} /> : null}
    </div>
  );
}
