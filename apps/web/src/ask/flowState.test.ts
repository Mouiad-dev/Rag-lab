import { expect, test } from "vitest";
import {
  afterCost,
  currentStop,
  displayStatus,
  flowReducer,
  initialFlow,
  type FlowView,
} from "./flowState.ts";
import { isZeroUsd, trimUsd } from "./flowState.ts";
import { STAGE_TO_STOP, STOP_ORDER } from "./stops.ts";
import type { RunEvent } from "../assistant/runState.ts";

let seq = 0;
let version = "1.2";
function ev(type: string, data: unknown, s?: number): RunEvent {
  seq += 1;
  return {
    at: "2026-01-01T00:00:00Z",
    contract_version: version,
    run_id: "run-1",
    seq: s ?? seq,
    type,
    data,
  } as RunEvent;
}
function stage(name: string, phase?: string, extra: object = {}, s?: number): RunEvent {
  return ev("stage", phase === undefined ? { name, ...extra } : { name, phase, ...extra }, s);
}
function completed(cost: string | null, s?: number): RunEvent {
  return ev("run_completed", { response: { usage: { estimated_cost_usd: cost } } }, s);
}
function run(events: RunEvent[], from: FlowView = initialFlow): FlowView {
  let state = from;
  for (const event of events) state = flowReducer(state, { kind: "event", event });
  return state;
}
function statuses(f: FlowView): string[] {
  return STOP_ORDER.map((id) => f.stops[id].status);
}

test("every stage name maps to a stop and every stop has a stage", () => {
  expect(Object.keys(STAGE_TO_STOP)).toHaveLength(5);
  expect(new Set(Object.values(STAGE_TO_STOP))).toEqual(new Set(STOP_ORDER));
});

test("a v1.2 happy path ends with all stops done and keeps metrics", () => {
  seq = 0;
  const f = run([
    stage("understanding", "started"),
    stage("understanding", "finished", { elapsed_ms: 11, cost_usd: "0" }),
    stage("retrieving", "started"),
    stage("retrieving", "finished", { items_found: 7, items_kept: 3, files: 2 }),
    stage("picking", "started"),
    stage("picking", "finished"),
    stage("generating", "started"),
    stage("generating", "finished", { input_tokens: 90, output_tokens: 12, model_profile_id: "p" }),
    stage("checking_citations", "started"),
    stage("checking_citations", "finished"),
    completed("0.002100"),
  ]);
  expect(statuses(f)).toEqual(["done", "done", "done", "done", "done"]);
  expect(f.stops.search.itemsFound).toBe(7);
  expect(f.stops.search.itemsKept).toBe(3);
  expect(f.stops.answer.profileId).toBe("p");
  expect(f.stops.understand.costUsd).toBe("0");
  expect(f.ended).toBe("completed");
});

test("search shows waiting while understanding runs inside it", () => {
  seq = 0;
  const f = run([stage("retrieving", "started"), stage("understanding", "started")]);
  expect(f.stops.search.status).toBe("running");
  expect(displayStatus(f, "search")).toBe("waiting");
  expect(currentStop(f)).toBe("understand");
  const g = run([stage("understanding", "finished")], f);
  expect(displayStatus(g, "search")).toBe("running");
  expect(currentStop(g)).toBe("search");
});

test("a failed stage records failure and metrics", () => {
  seq = 0;
  const f = run([
    stage("generating", "started"),
    stage("generating", "failed", { cost_usd: null }),
  ]);
  expect(f.stops.answer.status).toBe("failed");
  expect(f.stops.answer.failure).toBe("error");
  expect(f.stops.answer.costUsd).toBeNull();
});

test("run_failed while running fails the running stop and skips the untouched ones", () => {
  seq = 0;
  const f = run([
    stage("retrieving", "started"),
    stage("retrieving", "finished"),
    stage("generating", "started"),
    ev("run_failed", { code: "x", retryable: false }),
  ]);
  expect(statuses(f)).toEqual(["skipped", "done", "skipped", "failed", "skipped"]);
  expect(f.stops.answer.failure).toBe("error");
  expect(f.ended).toBe("failed");
});

test("run_cancelled marks the running stop cancelled", () => {
  seq = 0;
  const f = run([stage("retrieving", "started"), ev("run_cancelled", {})]);
  expect(f.stops.search.status).toBe("failed");
  expect(f.stops.search.failure).toBe("cancelled");
  expect(f.stops.pick.status).toBe("skipped");
  expect(f.ended).toBe("cancelled");
});

test("a run without understanding and picking skips those stops", () => {
  seq = 0;
  const f = run([
    stage("retrieving", "started"),
    stage("retrieving", "finished"),
    stage("generating", "started"),
    stage("generating", "finished"),
    stage("checking_citations", "started"),
    stage("checking_citations", "finished"),
    completed("0"),
  ]);
  expect(statuses(f)).toEqual(["skipped", "done", "skipped", "done", "done"]);
});

test("a legacy v1.1 sequence ends its three stops done and skips the rest", () => {
  seq = 0;
  version = "1.1";
  try {
    const f = run([stage("retrieving"), stage("generating")]);
    expect(f.stops.search.status).toBe("done");
    expect(f.stops.answer.status).toBe("running");
    expect(f.stops.answer.legacy).toBe(true);
    const g = run([stage("checking_citations"), completed(null)], f);
    expect(statuses(g)).toEqual(["skipped", "done", "skipped", "done", "done"]);
    expect(g.stops.check.legacy).toBe(true);
  } finally {
    version = "1.2";
  }
});

test("a legacy event after finished does not reopen the stop", () => {
  seq = 0;
  const f = run([stage("retrieving", "started"), stage("retrieving", "finished")]);
  const g = run([stage("retrieving")], f);
  expect(g.stops.search.status).toBe("done");
  expect(g.stops.search.legacy).toBe(false);
});

test("unknown stage names are ignored", () => {
  seq = 0;
  const f = run([stage("mystery", "started")]);
  expect(statuses(f)).toEqual(Array(5).fill("waiting"));
});

test("duplicate and older seq are ignored, and so is everything after the end", () => {
  seq = 0;
  const f = run([stage("retrieving", "started", {}, 5), stage("retrieving", "finished", {}, 5)]);
  expect(f.stops.search.status).toBe("running");
  const g = run([stage("retrieving", "finished", {}, 4)], f);
  expect(g.stops.search.status).toBe("running");
  const h = run([completed("0", 6), stage("generating", "started", {}, 7)], g);
  expect(h.stops.answer.status).toBe("skipped");
  expect(h.lastSeq).toBe(6);
});

test("afterCost: counting, free, unknown and a trimmed value", () => {
  seq = 0;
  const open = run([stage("retrieving", "started")]);
  expect(afterCost(open)).toEqual({ kind: "counting" });
  expect(afterCost(run([completed("0")]))).toEqual({ kind: "free" });
  seq = 0;
  expect(afterCost(run([completed("0.000")]))).toEqual({ kind: "free" });
  seq = 0;
  expect(afterCost(run([completed(null)]))).toEqual({ kind: "unknown" });
  seq = 0;
  expect(afterCost(run([completed("0.002100")]))).toEqual({ kind: "value", usd: "0.0021" });
});

test("a failed or cancelled run with no reported stop cost is unknown, never free", () => {
  seq = 0;
  const failed = run([
    stage("retrieving", "started"),
    ev("run_failed", { code: "x", retryable: false }),
  ]);
  expect(afterCost(failed)).toEqual({ kind: "unknown" });
  seq = 0;
  expect(afterCost(run([ev("run_cancelled", {})]))).toEqual({ kind: "unknown" });
});

test("a failed run is free only when every reported stop cost is zero", () => {
  seq = 0;
  const free = run([
    stage("retrieving", "finished", { cost_usd: "0.0000" }),
    ev("run_failed", { code: "x", retryable: false }),
  ]);
  expect(afterCost(free)).toEqual({ kind: "free" });
  seq = 0;
  const unknown = run([
    stage("retrieving", "finished", { cost_usd: "0" }),
    stage("generating", "failed", { cost_usd: null }),
    ev("run_failed", { code: "x", retryable: false }),
  ]);
  expect(afterCost(unknown)).toEqual({ kind: "unknown" });
});

test("a stop that ran without a reported cost makes a cancelled run unknown", () => {
  seq = 0;
  const f = run([
    stage("retrieving", "started"),
    stage("retrieving", "finished", { cost_usd: "0" }),
    stage("generating", "started"),
    ev("run_cancelled", {}),
  ]);
  expect(afterCost(f)).toEqual({ kind: "unknown" });
});

test("trimUsd drops trailing fractional zeros and a trailing dot", () => {
  const table: [string, string][] = [
    ["0.", "0"],
    ["10", "10"],
    ["100", "100"],
    ["1.50", "1.5"],
    ["0.000", "0"],
    ["0.002100", "0.0021"],
  ];
  for (const [input, expected] of table) expect(trimUsd(input)).toBe(expected);
});

test("isZeroUsd accepts only plain zero forms", () => {
  for (const s of ["0", "0.0", "0.000"]) expect(isZeroUsd(s)).toBe(true);
  for (const s of ["00", "0.", "0.1"]) expect(isZeroUsd(s)).toBe(false);
});
