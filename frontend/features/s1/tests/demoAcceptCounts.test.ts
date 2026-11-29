import { afterEach, describe, expect, it } from "vitest";

// The demo backend registers its routes from its index; load it before one of its modules.
import "../demo-backend";
import { buildTree } from "../demo-backend/evidenceTree";
import { setDemoValues } from "../demo-backend/state";
import { manufacturerValues } from "../fixtures/extraction/manufacturerValues";
import type { EvidenceTree, TreeDocRow } from "../api/evidenceTree";

afterEach(() => setDemoValues(null));

function rowOf(tree: EvidenceTree, fileName: string): TreeDocRow | undefined {
  const lines = tree.blocks.supporting.scopes.flatMap((s) => s.categories.flatMap((c) => [...c.level2s.flatMap((l) => l.lines.flatMap((n) => n.documents)), ...(c.general?.documents ?? [])]));
  return [...tree.blocks.summary, ...lines, ...tree.blocks.supporting.unassigned].find((d) => d.file_name === fileName);
}

describe("the demo Supporting documents tree follows the app's accepts (W-13)", () => {
  it("counts accepted values from the app's values for every document; the fixtures are the start", () => {
    const file = "cascade_emission_factors_2025.pdf";
    const before = rowOf(buildTree(null), file)!;
    expect(before.accepted).toBe(0);

    setDemoValues(manufacturerValues);
    expect(rowOf(buildTree(null), file)!.accepted).toBe(0);

    setDemoValues(manufacturerValues.map((v) => (v.filename === file ? { ...v, reviewState: "accepted" as const } : v)));
    const after = rowOf(buildTree(null), file)!;
    expect(after.accepted).toBe(after.values);
    expect(after.values).toBe(before.values);
  });
});

describe("demo data", () => {
  it("flags kent_gas_sep_2025's service period end date as not found on the document", () => {
    const end = manufacturerValues.find((v) => v.filename === "kent_gas_sep_2025.pdf" && v.whatItIs === "Service period end date")!;
    expect(end.missing).toBe(true);
  });
});
