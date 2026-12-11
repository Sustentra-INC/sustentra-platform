import { describe, expect, it } from "vitest";
import { warningFlags, warningWords } from "../utils/valueWarnings";

describe("plain words for validation flags", () => {
  it("sign_ambiguous is a warning that holds the value back, in the given words", () => {
    expect(warningFlags(["sign_ambiguous"])).toEqual(["sign_ambiguous"]);
    expect(warningWords(["sign_ambiguous"])).toEqual([
      "The sign of this figure is unclear on the document. Check whether it is usage or a credit.",
    ]);
  });
});
