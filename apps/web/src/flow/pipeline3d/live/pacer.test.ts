import { expect, test } from "vitest";
import type { RunAction, RunEvent } from "../../../assistant/runState.ts";
import { MAX_REPLAY_MS, MIN_STAGE_MS, planReplay, RunPacer } from "./pacer.ts";

let seq = 0;
const stage = (name: string, phase: string): RunAction => ({
  kind: "event",
  event: { type: "stage", seq: ++seq, at: "", run_id: "r", data: { name, phase } } as RunEvent,
});
const label = (a: RunAction) =>
  a.kind === "event" && a.event.type === "stage"
    ? `${a.event.data.name}:${String(a.event.data.phase)}`
    : a.kind;

function setup() {
  let now = 0;
  let timers: { id: number; at: number; fn: () => void }[] = [];
  let ids = 0;
  const seen: string[] = [];
  const pacer = new RunPacer((a) => seen.push(`${String(now)} ${label(a)}`), {
    now: () => now,
    later: (fn, ms) => {
      timers.push({ id: ++ids, at: now + ms, fn });
      return ids;
    },
    cancel: (id) => {
      timers = timers.filter((t) => t.id !== id);
    },
  });
  const advance = (ms: number) => {
    const end = now + ms;
    for (;;) {
      const next = timers.sort((a, b) => a.at - b.at)[0];
      if (!next || next.at > end) break;
      timers = timers.filter((t) => t !== next);
      now = next.at;
      next.fn();
    }
    now = end;
  };
  return { pacer, seen, advance };
}

test("a very short stage stays visible, and the order is kept", () => {
  const { pacer, seen, advance } = setup();
  pacer.push(stage("retrieving", "started"));
  pacer.push(stage("retrieving", "finished"));
  pacer.push(stage("picking", "started"));
  expect(seen).toEqual(["0 retrieving:started"]);
  advance(MIN_STAGE_MS);
  expect(seen).toEqual([
    "0 retrieving:started",
    `${String(MIN_STAGE_MS)} retrieving:finished`,
    `${String(MIN_STAGE_MS)} picking:started`,
  ]);
});

test("a stage that really took longer is not delayed", () => {
  const { pacer, seen, advance } = setup();
  pacer.push(stage("generating", "started"));
  advance(5000);
  pacer.push(stage("generating", "finished"));
  expect(seen.at(-1)).toBe("5000 generating:finished");
});

test("Stop is shown after what already happened, so finished steps stay finished", () => {
  const { pacer, seen, advance } = setup();
  pacer.push(stage("retrieving", "started"));
  pacer.push(stage("retrieving", "finished"));
  pacer.push({ kind: "cancelled_locally", runId: "r" });
  advance(1000);
  expect(seen.map((x) => x.split(" ")[1])).toEqual([
    "retrieving:started",
    "retrieving:finished",
    "cancelled_locally",
  ]);
});

test("a new question drops what is left of the old one", () => {
  const { pacer, seen, advance } = setup();
  pacer.push(stage("retrieving", "started"));
  pacer.push(stage("retrieving", "finished"));
  pacer.push({ kind: "starting" });
  advance(10_000);
  expect(seen).toEqual(["0 retrieving:started", "0 starting"]);
});

test("a replay keeps the real gaps and speeds up long runs evenly", () => {
  const at = (ms: number) => ({ at: new Date(1_000_000 + ms).toISOString() }) as RunEvent;
  expect(planReplay([at(0), at(120), at(2000)])).toEqual({ offsets: [0, 120, 2000], speed: 1 });
  const long = planReplay([at(0), at(30_000), at(60_000)]);
  expect(long.speed).toBe(5);
  expect(long.offsets).toEqual([0, 6000, 12_000]);
  expect(Math.max(...long.offsets)).toBeLessThanOrEqual(MAX_REPLAY_MS);
  expect(planReplay([])).toEqual({ offsets: [], speed: 1 });
});
