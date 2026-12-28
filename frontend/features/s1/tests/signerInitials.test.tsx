// PRO-76: value cards name a person by Setup's initials, never by email.
import { describe, expect, it } from "vitest";

import { signerInitials } from "../document-panel/stamp";

const team = [
  { name: "Tara Hill", login: "tara@acme.test", initials: "TXH" },
  { name: "Sam Park", login: "sp", email: "sam@acme.test" },
  { name: "Ted Hall", login: "ted@acme.test", initials: "TXH" },
];

describe("signerInitials", () => {
  it("takes the server's, else Setup's, else works them from the name; never the email", () => {
    expect(signerInitials("tara@acme.test", "TH", team)).toBe("TH");
    expect(signerInitials("tara@acme.test", undefined, team)).toBe("TXH");
    expect(signerInitials("sam@acme.test", undefined, team)).toBe("SP"); // no initials set
    expect(signerInitials("gone.person@acme.test", undefined, team)).toBe("GP"); // removed member
    expect(signerInitials("ted@acme.test", undefined, team)).toBe("TXH"); // two members, same initials
    expect(signerInitials("Reviewer", undefined, team)).toBe("Reviewer");
  });

  it("matches the server for an email, and shows an id as a reviewer", () => {
    expect(signerInitials("mary.ann.2+work@acme.test", undefined, [])).toBe("MW"); // derive_initials on the same parts
    expect(signerInitials("admin@acme.test", undefined, team)).toBe("A");
    expect(signerInitials("fa3c1b2a-1d2e-4f50-9a61-0b1c2d3e4f50", undefined, team)).toBe("a reviewer");
  });
});
