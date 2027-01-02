import type { ComponentProps } from "react";

import { VerificationPage } from "../components/VerificationPage";
import type { ResultBoxKey, ResultBoxTotal, ResultLine } from "../types/verificationResults";
import type { VerificationStore } from "../verification/verificationStore";

type PageProps = ComponentProps<typeof VerificationPage>;

/** The page with no Supporting documents tree or calculation lines: for tests of the Scope 2, Biogenic and gas boxes. */
export function PageHarness({
  lines,
  store,
  boxTotals,
  gasRows,
  materiality = 0.05,
  focusBox,
  onOpenDocument,
}: {
  lines: ResultLine[];
  store: VerificationStore;
  boxTotals?: Partial<Record<ResultBoxKey, ResultBoxTotal>>;
  gasRows?: PageProps["gasRows"];
  materiality?: number;
  focusBox?: ResultBoxKey;
  onOpenDocument?: (documentId: string) => void;
}) {
  return (
    <VerificationPage engagementId="E" lines={lines} store={store} boxTotals={boxTotals} gasRows={gasRows} tree={null} calcLines={[]} tolerancePct={materiality * 100} focusBox={focusBox} onOpenDocument={onOpenDocument} />
  );
}
