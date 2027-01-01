import type { EngagementConfig } from "../types";

export const DATA_SCOPE_OPTIONS = ["Scope 1 & 2"];

/** The data scope as Engagement setup shows it: with none stored, its first choice. The Dashboard shows the same. */
export const shownDataScope = (engagement: EngagementConfig): string => engagement.dataScope ?? DATA_SCOPE_OPTIONS[0];
