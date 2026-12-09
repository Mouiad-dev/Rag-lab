import { expect, test } from "vitest";
import { initialRun, runReducer, type RunEvent, type RunView } from "./runState.ts";

function event(type: string, data: unknown, at: string): RunEvent {
  return {
    at,
    contract_version: "1.1",
    run_id: "run-1",
    seq: 1,
    type,
    data,
  } as RunEvent;
}

function apply(state: RunView, e: RunEvent): RunView {
  return runReducer(state, { kind: "event", event: e });
}

const completed = {
  response: {
    contract_version: "1.1",
    run_id: "run-1",
    status: "answered",
    answer: "A",
    citations: [],
    evidence: [],
    pins: {},
    usage: {},
    warnings: [],
  },
};

test("the reducer keeps the server times of the start, the first delta and the end", () => {
  let state = runReducer(initialRun, { kind: "attached", runId: "run-1" });
  expect(state.startedAt).toBeNull();
  state = apply(state, event("run_started", {}, "2026-01-01T00:00:00Z"));
  state = apply(state, event("answer_delta", { text: "a" }, "2026-01-01T00:00:01Z"));
  state = apply(state, event("answer_delta", { text: "b" }, "2026-01-01T00:00:02Z"));
  expect(state.startedAt).toBe("2026-01-01T00:00:00Z");
  expect(state.firstDeltaAt).toBe("2026-01-01T00:00:01Z");
  expect(state.endedAt).toBeNull();
  state = apply(state, event("run_completed", completed, "2026-01-01T00:00:03Z"));
  expect(state.endedAt).toBe("2026-01-01T00:00:03Z");
  expect(state.draft).toBe("");
});

test("failed and cancelled events also record the end time, and a new run clears the times", () => {
  const started = apply(
    runReducer(initialRun, { kind: "attached", runId: "run-1" }),
    event("run_started", {}, "2026-01-01T00:00:00Z"),
  );
  const failed = apply(
    started,
    event("run_failed", { code: "x", retryable: false }, "2026-01-01T00:00:05Z"),
  );
  expect(failed.endedAt).toBe("2026-01-01T00:00:05Z");
  const cancelled = apply(started, event("run_cancelled", {}, "2026-01-01T00:00:06Z"));
  expect(cancelled.endedAt).toBe("2026-01-01T00:00:06Z");
  const next = runReducer(failed, { kind: "starting" });
  expect(next.startedAt).toBeNull();
  expect(next.firstDeltaAt).toBeNull();
  expect(next.endedAt).toBeNull();
});
