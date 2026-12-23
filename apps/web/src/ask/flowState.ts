import type { RunEvent } from "../assistant/runState.ts";
import { STAGE_TO_STOP, STOP_ORDER, type StopId } from "./stops.ts";

export type StopStatus = "waiting" | "running" | "done" | "failed" | "skipped";

export interface StopView {
  id: StopId;
  status: StopStatus;
  /** True when the server sent a v1.1 stage event without a phase. */
  legacy: boolean;
  failure?: "error" | "cancelled";
  elapsedMs?: number;
  itemsFound?: number;
  itemsKept?: number;
  files?: number;
  inputTokens?: number;
  outputTokens?: number;
  profileId?: string;
  /** undefined = not reported, null = unknown. */
  costUsd?: string | null;
}

export interface FlowView {
  stops: Record<StopId, StopView>;
  ended: null | "completed" | "failed" | "cancelled";
  lastSeq: number;
  totalCostUsd?: string | null;
}

function freshStops(): Record<StopId, StopView> {
  const stops = {} as Record<StopId, StopView>;
  for (const id of STOP_ORDER) stops[id] = { id, status: "waiting", legacy: false };
  return stops;
}

export const initialFlow: FlowView = { stops: freshStops(), ended: null, lastSeq: 0 };

export type FlowAction = { kind: "reset" } | { kind: "event"; event: RunEvent };

type StageData = Extract<RunEvent, { type: "stage" }>["data"];

function withMetrics(stop: StopView, d: StageData): StopView {
  const next = { ...stop };
  if (d.elapsed_ms != null) next.elapsedMs = d.elapsed_ms;
  if (d.items_found != null) next.itemsFound = d.items_found;
  if (d.items_kept != null) next.itemsKept = d.items_kept;
  if (d.files != null) next.files = d.files;
  if (d.input_tokens != null) next.inputTokens = d.input_tokens;
  if (d.output_tokens != null) next.outputTokens = d.output_tokens;
  if (d.model_profile_id != null) next.profileId = d.model_profile_id;
  if (d.cost_usd !== undefined) next.costUsd = d.cost_usd;
  return next;
}

function closeStops(
  state: FlowView,
  ended: "completed" | "failed" | "cancelled",
  extra: Partial<FlowView>,
): FlowView {
  const stops = { ...state.stops };
  for (const id of STOP_ORDER) {
    const s = stops[id];
    if (s.status === "running") {
      stops[id] =
        ended === "completed"
          ? { ...s, status: "done" }
          : { ...s, status: "failed", failure: ended === "failed" ? "error" : "cancelled" };
    } else if (s.status === "waiting") {
      stops[id] = { ...s, status: "skipped" };
    }
  }
  return { ...state, ...extra, stops, ended };
}

export function flowReducer(state: FlowView, action: FlowAction): FlowView {
  if (action.kind === "reset") return { ...initialFlow, stops: freshStops() };
  const event = action.event;
  if (state.ended !== null || event.seq <= state.lastSeq) return state;
  const seen: FlowView = { ...state, lastSeq: event.seq };
  switch (event.type) {
    case "stage": {
      const d = event.data;
      const id = (STAGE_TO_STOP as Record<string, StopId | undefined>)[d.name];
      if (id === undefined) return seen;
      const stop = seen.stops[id];
      const stops = { ...seen.stops };
      if (d.phase == null) {
        if (stop.status === "done" || stop.status === "failed") return seen;
        const at = STOP_ORDER.indexOf(id);
        for (const other of STOP_ORDER.slice(0, at)) {
          const o = stops[other];
          if (o.status === "running" && o.legacy) stops[other] = { ...o, status: "done" };
        }
        stops[id] = { ...stop, status: "running", legacy: true };
      } else if (d.phase === "started") {
        stops[id] = { ...stop, status: "running" };
      } else if (d.phase === "finished") {
        stops[id] = { ...withMetrics(stop, d), status: "done" };
      } else {
        stops[id] = { ...withMetrics(stop, d), status: "failed", failure: "error" };
      }
      return { ...seen, stops };
    }
    case "run_completed":
      return closeStops(seen, "completed", {
        totalCostUsd: event.data.response.usage.estimated_cost_usd,
      });
    case "run_failed":
      return closeStops(seen, "failed", {});
    case "run_cancelled":
      return closeStops(seen, "cancelled", {});
    default:
      return seen;
  }
}

/** The query embedding runs inside search, so a stop waits while an earlier stop is running. */
export function displayStatus(flow: FlowView, id: StopId): StopStatus {
  const status = flow.stops[id].status;
  if (status !== "running") return status;
  for (const earlier of STOP_ORDER.slice(0, STOP_ORDER.indexOf(id))) {
    if (flow.stops[earlier].status === "running") return "waiting";
  }
  return "running";
}

export function currentStop(flow: FlowView): StopId | null {
  for (const id of STOP_ORDER) if (displayStatus(flow, id) === "running") return id;
  return null;
}

export function isZeroUsd(s: string): boolean {
  return /^0(\.0+)?$/.test(s);
}

export function trimUsd(s: string): string {
  if (!s.includes(".")) return s;
  return s.replace(/0+$/, "").replace(/\.$/, "");
}

export type AfterCost =
  { kind: "counting" } | { kind: "free" } | { kind: "unknown" } | { kind: "value"; usd: string };

export function afterCost(flow: FlowView): AfterCost {
  if (flow.ended === null) return { kind: "counting" };
  if (flow.ended === "completed") {
    const total = flow.totalCostUsd;
    if (total == null) return { kind: "unknown" };
    if (isZeroUsd(total)) return { kind: "free" };
    return { kind: "value", usd: trimUsd(total) };
  }
  let ran = false;
  for (const id of STOP_ORDER) {
    const stop = flow.stops[id];
    if (stop.status !== "done" && stop.status !== "failed") continue;
    ran = true;
    const cost = stop.costUsd;
    if (cost == null || !isZeroUsd(cost)) return { kind: "unknown" };
  }
  return ran ? { kind: "free" } : { kind: "unknown" };
}
