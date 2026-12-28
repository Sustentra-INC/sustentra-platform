import { describe, expect, it } from "vitest";

import { facilityListRev } from "../api/engagements";
import type { EngagementConfig } from "../types";
import { followInputs } from "../utils/facilityInputs";

/** PRO-121: the inputs saved per facility, when the server's answer brings a colleague's changes. */

const page = (steam: Record<string, number>) => ({ recalculation: { steam_heat_content: steam, reported: { fugitive_total: 1 } } }) as unknown as EngagementConfig;
const server = (steam: Record<string, number>) => ({ recalculation: { steam_heat_content: steam } });
const steam = (config: EngagementConfig) => config.recalculation?.steam_heat_content;

describe("followInputs", () => {
  it("keeps what was entered here and takes a colleague's value for the others", () => {
    const next = followInputs(page({ kent: 1200, reno: 1000 }), server({ kent: 1170, reno: 1000 }), server({ kent: 1170, reno: 1050, troy: 900 }));
    expect(steam(next)).toEqual({ kent: 1200, reno: 1050, troy: 900 });
    expect(next.recalculation?.reported).toEqual({ fugitive_total: 1 });
  });

  it("follows a value moved from a name to an id, and one removed on either side", () => {
    expect(steam(followInputs(page({ Kent: 1100 }), server({ Kent: 1100 }), server({ "facility-kent": 1100 })))).toEqual({ "facility-kent": 1100 });
    expect(steam(followInputs(page({}), server({ kent: 1 }), server({ kent: 1 })))).toEqual({});
  });

  it("is the same page when nothing changed", () => {
    const config = page({ kent: 1200 });
    expect(followInputs(config, server({ kent: 1170 }), server({ kent: 1170 }))).toBe(config);
  });
});

it("the list's version stays the same when only an input changed", () => {
  expect(facilityListRev({ facilities_rev: "abc.1.2" })).toBe(facilityListRev({ facilities_rev: "abc.3" }));
  expect(facilityListRev({ facilities_rev: "abd.1.2" })).not.toBe(facilityListRev({ facilities_rev: "abc.1.2" }));
  expect(facilityListRev(undefined)).toBeUndefined();
});
