"use client";

import { InfoTip } from "./InfoTip";
import type { ReactNode } from "react";

import type { GasResultRow, ResultBoxKey, ResultBoxTotal, ResultLine } from "../types/verificationResults";
import type { VerificationStore } from "../verification/verificationStore";
import { SignOffControl } from "./SignOff";
import { VerificationWorkspace } from "./VerificationWorkspace";

/**
 * Verification results (screen 6): the live results' boxes, cards and calculation panels (VerificationWorkspace).
 */

export function VerificationResults({
  store,
  inputs,
  lines,
  boxTotals,
  gasRows,
  basis,
  onOpenDocument,
  liveMateriality,
  panels,
  lineDetail,
  rowExtras,
}: {
  /** A compact input line under a row's name, by row id. */
  rowExtras?: Record<string, ReactNode>;
  store: VerificationStore;
  /** Shown above the results table, e.g. the recalculation inputs. */
  inputs?: ReactNode;
  /** The client's inventory lines, by facility: Results shows reported vs recomputed in three panes. */
  lines: ResultLine[];
  /** Live results: each box's own totals (see VerificationWorkspace). */
  boxTotals?: Partial<Record<ResultBoxKey, ResultBoxTotal>>;
  /** Live results: the per-gas data points. */
  gasRows?: GasResultRow[];
  /** Live results: what the numbers rest on (documents, GWP basis, materiality), behind the ⓘ. */
  basis?: string;
  /** Live results: open a reviewed record's document from the Source pane. */
  onOpenDocument?: (documentId: string) => void;
  /** Live results: the materiality tolerance as a fraction (0.05), for the % material colours. */
  liveMateriality?: number;
  /** Live results: the per-line calculation panels, under the boxes. */
  panels?: ReactNode;
  /** Live results: what a row's drawer shows in place of its facility table, or null to keep the table. */
  lineDetail?: (line: ResultLine) => ReactNode | null;
}) {
  return (
    <section className="s1-content s1-vr">
      <header className="s1-ws-header">
        <div className="s1-ws-header__id">
          <h1>Verification</h1>
          <InfoTip label="Verification">
            What the client reported against what the evidence recomputes, down to the input that explains each difference.
            {basis ? ` ${basis}` : null}
          </InfoTip>
        </div>
        <SignOffControl target={{ type: "page", key: "verification" }} name="Verification" />
      </header>

      {inputs}
      <VerificationWorkspace
        lines={lines}
        store={store}
        boxTotals={boxTotals}
        gasRows={gasRows}
        onOpenDocument={onOpenDocument}
        materiality={liveMateriality}
        detail={lineDetail}
        rowExtras={rowExtras}
      />
      {panels}

    </section>
  );
}
