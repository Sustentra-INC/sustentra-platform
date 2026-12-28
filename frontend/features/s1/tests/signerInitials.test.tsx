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
});
