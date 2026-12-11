import type { SseStatus } from "../api/sse.ts";
import type { components } from "../api/schema";

export type RunEvent = components["schemas"]["RunEvent"];
export type RunResponse = components["schemas"]["RunResponse"];
export type Evidence = components["schemas"]["Evidence"];
export type ApprovalData = components["schemas"]["ApprovalData"];

export type Phase = "idle" | "starting" | "running" | "completed" | "failed" | "cancelled";

export interface RunView {
  runId: string | null;
  phase: Phase;
  stages: string[];
  evidence: Evidence[];
  /** Unverified streamed text; never persisted by the server. */
  draft: string;
  response: RunResponse | null;
  failCode: string | null;
  approval: ApprovalData | null;
  conn: SseStatus | null;
  /** Server `at` of `run_started`, the first `answer_delta` and the terminal event. */
  startedAt: string | null;
  firstDeltaAt: string | null;
  endedAt: string | null;
}

export const KNOWN_ERRORS = [
  "too_many_runs",
  "provider_unavailable",
  "run_timeout",
  "streamed_runs_single_process",
  "stream_incomplete",
  "non_local_model",
  "not_found",
] as const;

export const ABSTENTION_REASONS = [
  "no_evidence",
  "low_score",
  "model_declined",
  "truncated_output",
  "uncited_answer",
  "invalid_citation",
  "citation_unresolved",
] as const;

export const initialRun: RunView = {
  runId: null,
  phase: "idle",
  stages: [],
  evidence: [],
  draft: "",
  response: null,
  failCode: null,
  approval: null,
  conn: null,
  startedAt: null,
  firstDeltaAt: null,
  endedAt: null,
};

export type RunAction =
  | { kind: "reset" }
  | { kind: "starting" }
  | { kind: "attached"; runId: string }
  | { kind: "start_failed"; code: string }
  | { kind: "event"; event: RunEvent }
  | { kind: "conn"; status: SseStatus }
  | { kind: "cancelled_locally"; runId: string };

const EVENT_TYPES = new Set([
  "run_started",
  "stage",
  "evidence",
  "answer_delta",
  "approval_required",
  "run_completed",
  "run_failed",
  "run_cancelled",
]);

/** Parses one SSE data payload; returns null for anything that is not a known event shape. */
export function parseRunEvent(data: string): RunEvent | null {
  try {
    const value: unknown = JSON.parse(data);
    if (typeof value !== "object" || value === null) return null;
    const rec = value as { type?: unknown; data?: unknown };
    if (typeof rec.type !== "string" || !EVENT_TYPES.has(rec.type)) return null;
    if (typeof rec.data !== "object" || rec.data === null) return null;
    return value as RunEvent;
  } catch {
    return null;
  }
}

export function isTerminalType(type: string): boolean {
  return type === "run_completed" || type === "run_failed" || type === "run_cancelled";
}

function isTerminalPhase(phase: Phase): boolean {
  return phase === "completed" || phase === "failed" || phase === "cancelled";
}

export function runReducer(state: RunView, action: RunAction): RunView {
  switch (action.kind) {
    case "reset":
      return initialRun;
    case "starting":
      return { ...initialRun, phase: "starting" };
    case "attached":
      return { ...initialRun, runId: action.runId, phase: "running" };
    case "start_failed":
      return { ...initialRun, phase: "failed", failCode: action.code };
    case "conn":
      return { ...state, conn: action.status };
    case "cancelled_locally":
      if (state.runId !== action.runId || isTerminalPhase(state.phase)) return state;
      return { ...state, phase: "cancelled", draft: "" };
    case "event": {
      if (isTerminalPhase(state.phase)) return state;
      const event = action.event;
      switch (event.type) {
        case "run_started":
          return { ...state, phase: "running", startedAt: event.at };
        case "stage": {
          const name = event.data.name;
          if (state.stages.includes(name)) return state;
          return { ...state, stages: [...state.stages, name] };
        }
        case "evidence": {
          const item = event.data.evidence;
          const rest = state.evidence.filter((e) => e.marker !== item.marker);
          return { ...state, evidence: [...rest, item].sort((a, b) => a.rank - b.rank) };
        }
        case "answer_delta":
          return {
            ...state,
            draft: state.draft + event.data.text,
            firstDeltaAt: state.firstDeltaAt ?? event.at,
          };
        case "approval_required":
          return { ...state, approval: event.data };
        case "run_completed": {
          const response = event.data.response;
          return {
            ...state,
            phase: "completed",
            endedAt: event.at,
            draft: "",
            response,
            evidence: response.evidence.length > 0 ? response.evidence : state.evidence,
          };
        }
        case "run_failed":
          return {
            ...state,
            phase: "failed",
            draft: "",
            failCode: event.data.code,
            endedAt: event.at,
          };
        case "run_cancelled":
          return { ...state, phase: "cancelled", draft: "", endedAt: event.at };
      }
    }
  }
}
