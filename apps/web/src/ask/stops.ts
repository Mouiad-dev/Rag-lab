import type { components } from "../api/schema";

export type StageName = components["schemas"]["StageData"]["name"];

export const STOP_ORDER = ["understand", "search", "pick", "answer", "check"] as const;
export type StopId = (typeof STOP_ORDER)[number];

/** The only table that maps internal stage names to the five user stops. */
export const STAGE_TO_STOP: Record<StageName, StopId> = {
  understanding: "understand",
  retrieving: "search",
  picking: "pick",
  generating: "answer",
  checking_citations: "check",
};
