import type { BatchDocument, BatchDocumentStatus, BatchView } from "../api/documentBatches";
import { plainBatchHalt, resolveCanonicalTypeDisplayName } from "../adapters/evidenceAdapter";
import type { EvidenceItem } from "../types";

/** Words for each status, and the state colour that goes with the word (never colour alone). */
export const BATCH_STATUS: Record<BatchDocumentStatus, { label: string; role: string }> = {
  queued: { label: "Waiting", role: "active" },
  reading: { label: "Reading", role: "active" },
  done: { label: "Done", role: "resolved" },
  partial: { label: "Partly read", role: "open" },
  failed: { label: "Couldn't read", role: "blocking" },
  not_started: { label: "Not started", role: "open" },
};

/** A document as the app holds it (no batch row): the batch word for how its reading stands. One mapping, so the
 *  upload dialog's file list says what the batch list and the Uploads header say. */
export function batchStatusForItem(item: Pick<EvidenceItem, "processingState">): { label: string; role: string } {
  if (item.processingState === "blocked") return BATCH_STATUS.failed;
  if (item.processingState === "extracted") return BATCH_STATUS.done;
  if (item.processingState === "typed" || item.processingState === "ingested") return BATCH_STATUS.reading;
  return BATCH_STATUS.queued;
}

/** What the row says. A document read in part that gave no values at all was not read. */
export function batchStatusFor(item: Pick<BatchDocument, "status" | "records_found">): { label: string; role: string } {
  if (item.status === "partial" && item.records_found === 0) return { label: "Not read", role: "open" };
  return BATCH_STATUS[item.status];
}

const ORDER: BatchDocumentStatus[] = ["queued", "reading", "done", "partial", "failed", "not_started"];

/** How many rows show each word, in the list's order. One count for the list's total line and the Uploads header, so
 *  both use the same words. "Partly read" counts only documents that gave some values; the rest say "Not read". */
export function batchTotals(batch: Pick<BatchView, "items">): { label: string; role: string; count: number }[] {
  const counts = new Map<string, { role: string; count: number }>();
  for (const item of batch.items) {
    const { label, role } = batchStatusFor(item);
    counts.set(label, { role, count: (counts.get(label)?.count ?? 0) + 1 });
  }
  return [...ORDER.map((status) => BATCH_STATUS[status].label), "Not read"].flatMap((label) => {
    const found = counts.get(label);
    return found ? [{ label, ...found }] : [];
  });
}

/** The words a finished document can show (what the Uploads header counts). */
export const FINISHED_LABELS = [BATCH_STATUS.done.label, BATCH_STATUS.partial.label, "Not read", BATCH_STATUS.failed.label];

/** What a large PDF's reading has got through; nothing for a document read whole. */
function progressText(item: BatchDocument): string | null {
  const chunks = item.chunks;
  if (!chunks || item.status === "queued") return null;
  return `${chunks.completed} of ${chunks.total} parts read${chunks.failed ? `, ${chunks.failed} failed` : ""}`;
}

/** Fraction complete (0–100) for a file being read in chunks; null otherwise. */
function chunkPct(item: BatchDocument): number | null {
  if (item.status !== "reading" || !item.chunks || item.chunks.total === 0) return null;
  return Math.round((item.chunks.completed / item.chunks.total) * 100);
}

/** Normalise a filename extension to a chip key. */
function batchFileExt(name: string): string {
  const parts = name.split(".");
  if (parts.length < 2) return "file";
  const ext = parts.pop()!.toLowerCase();
  if (ext === "jpeg") return "jpg";
  if (ext === "doc") return "docx";
  if (ext === "xls") return "xlsx";
  return ext;
}

/**
 * Card rows for a batch of uploads: one row per file showing its reading status, recognised
 * type, and an inline progress bar while it is being read. The API supplies every sentence.
 */
export function BatchProgress({
  batch,
  onOpenDocument,
  items = [],
}: {
  batch: BatchView;
  onOpenDocument: (documentId: string) => void;
  /** The engagement's documents: their halt reason is mapped from the pipeline's code, so it is preferred. */
  items?: EvidenceItem[];
}) {
  const halts = new Map(items.map((i) => [i.documentId, i.haltReason]));
  const totals = batchTotals(batch);
  return (
    <div className="s1-batch" aria-live="polite" role="table">
      <div role="row" className="s1-sr-only">
        <span role="columnheader">File</span>
        <span role="columnheader">Status</span>
        <span role="columnheader">Type</span>
        <span role="columnheader">Records</span>
      </div>
      {batch.items.map((item) => {
        const status = batchStatusFor(item);
        const type = item.canonical_type_id
          ? resolveCanonicalTypeDisplayName({ canonical_type_id: item.canonical_type_id })
          : null;
        const progress = progressText(item);
        const pct = chunkPct(item);
        const ext = batchFileExt(item.file_name);
        const canOpen = item.status !== "queued" && item.status !== "reading";
        const note = halts.get(item.document_id) || plainBatchHalt(item.halt_reason, item.halt_code);
        const isFinished = item.status === "done" || item.status === "partial" || item.status === "failed";
        const recordsDisplay = isFinished ? String(item.records_found) : "–";

        return (
          <div key={item.document_id} className="s1-batch__row" role="row">
            <span aria-hidden="true" className={`s1-batch__tag s1-batch__tag--${ext}`}>
              {ext.toUpperCase()}
            </span>
            <span className="s1-batch__info">
              {canOpen ? (
                <button
                  className="s1-linklike s1-batch__name"
                  type="button"
                  title={item.file_name}
                  onClick={() => onOpenDocument(item.document_id)}
                >
                  {item.file_name}
                </button>
              ) : (
                // One line, cut with an ellipsis; the full name is the tooltip (no break points, so it never wraps).
                <span className="s1-batch__name" title={item.file_name}>
                  {item.file_name}
                </span>
              )}
              {type || progress ? (
                <span className="s1-batch__sub">
                  {type ? <span>{type}</span> : null}
                  {type && progress ? " · " : null}
                  {progress ? <span>{progress}</span> : null}
                </span>
              ) : null}
              {note ? (
                <span className={`s1-batch__halt s1-batch__halt--${item.status === "failed" ? "blocking" : "open"}`}>
                  {note}
                </span>
              ) : null}
              {/* Under the name, not beside it: the name keeps the flexible column while the file is read. */}
              {item.status === "reading" ? (
                <span className="s1-batch__mini" aria-hidden="true">
                  <span className="s1-batch__mini-fill" style={{ width: `${pct ?? 0}%` }} />
                </span>
              ) : null}
            </span>
            <span className="s1-batch__records" aria-label={`${recordsDisplay} records`}>
              {recordsDisplay}
            </span>
            <span className={`s1-state s1-state--${status.role}`}>{status.label}</span>
          </div>
        );
      })}
      {totals.length > 0 ? (
        <div>
          {totals.map((t) => `${t.count} ${t.label.toLowerCase()}`).join(" · ")}
        </div>
      ) : null}
    </div>
  );
}
