import { describe, expect, it } from "vitest";
import { warningFlags, warningWords } from "../utils/valueWarnings";

describe("plain words for validation flags", () => {
  it("sign_ambiguous is a warning that holds the value back, in the given words", () => {
    expect(warningFlags(["sign_ambiguous"])).toEqual(["sign_ambiguous"]);
    expect(warningWords(["sign_ambiguous"])).toEqual(["sign unclear: usage or a credit?"]);
    // it reads as one more phrase in the comma list the dialog builds ("2 with a warning (unit unclear, sign unclear: ...)")
    expect(warningWords(["unit_ambiguous", "sign_ambiguous"]).join(", ")).toBe("unit unclear, sign unclear: usage or a credit?");
  });
});
