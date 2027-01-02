import { useState } from "react";

import { CalculationDrawer, type FindingTarget } from "../components/VerificationWorkspace";
import type { ResultLine } from "../types/verificationResults";
import type { VerificationStore } from "../verification/verificationStore";

/** The calculation drawer on its own, opened from one button per row, for tests of what is inside it. */
export function PanelHarness({
  lines,
  store,
  onOpenDocument,
  onRegisterFinding,
}: {
  lines: ResultLine[];
  store: VerificationStore;
  onOpenDocument?: (documentId: string) => void;
  onRegisterFinding?: (target: FindingTarget) => void;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const line = lines.find((l) => l.id === open);
  return (
    <div className="s1-vw">
      {lines.map((l) => (
        <button key={l.id} type="button" onClick={() => setOpen(l.id)}>
          {l.activity}
        </button>
      ))}
      {line ? (
        <CalculationDrawer
          drawerKey={line.id}
          line={line}
          store={store}
          onClose={() => setOpen(null)}
          onOpenDocument={onOpenDocument}
          onRegisterFinding={onRegisterFinding}
          head={null}
          returnTo={() => null}
        />
      ) : null}
    </div>
  );
}
