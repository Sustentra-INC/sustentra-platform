import { afterEach, beforeEach } from "vitest";

import { resetSharedReads } from "../lib/api";

// A read left in flight by one test (a mock that never answers) must not be joined by the next.
beforeEach(resetSharedReads);
afterEach(resetSharedReads);
