import { expect, test } from "vitest";
import type { RunEvent } from "../../../assistant/runState.ts";
import { initialStream, streamReducer, type StreamState } from "../../../ask/useRunStream.ts";
import {
  EXTRACTION,
  INDEX,
  isWorking,
  liveSteps,
  runningStep,
  type LiveInput,
  type PipelineStatus,
} from "./steps.ts";

const AT = "2026-01-01T00:00:00Z";
type Over = { [K in keyof PipelineStatus]?: Partial<PipelineStatus[K]> };

const job = (job_type: string, status: "queued" | "running" | "succeeded" | "failed") => ({
  job_id: `${job_type}-${status}`,
  job_type,
  status,
  attempt: 1,
  error_code: null,
  created_at: AT,
  updated_at: AT,
});
const READY = {
  id: "i1",
  chunk_count: 41,
  files: 2,
  embedding_model: "m",
  embedding_dim: 8,
  chunker_id: "C05",
  ready_at: AT,
  build_ms: 900,
};
const status = (over: Over = {}): PipelineStatus => ({
  contract_version: "1.0",
  at: AT,
  files: { count: 2, versions: 3, last_added_at: AT, ...over.files },
  reading: { files_read: 2, files_waiting: 0, pages: 12, chars: 5400, blocks: 30, ...over.reading },
  index: { ready: READY, building: null, files_not_indexed: 0, ...over.index },
  jobs: (over.jobs as PipelineStatus["jobs"] | undefined) ?? [],
});

let seq = 0;
function play(...events: [type: string, data?: object][]): StreamState {
  seq = 0;
  let s = streamReducer(initialStream, { kind: "attached", runId: "r" });
  for (const [type, data = {}] of events) {
    const event = { type, seq: ++seq, at: AT, run_id: "r", data } as unknown as RunEvent;
    s = streamReducer(s, { kind: "event", event });
  }
  return s;
}
const started = (name: string): [string, object] => ["stage", { name, phase: "started" }];
const finished = (name: string, over: object = {}): [string, object] => [
  "stage",
  { name, phase: "finished", ...over },
];

const steps = (over: Partial<LiveInput> = {}) =>
  liveSteps({
    status: status(),
    uploading: false,
    stream: initialStream,
    accuracy: undefined,
    ...over,
  });
const phases = (s: ReturnType<typeof steps>) =>
  Object.fromEntries(Object.entries(s).map(([id, x]) => [id, x.phase]));

test("nothing is known before the system answers", () => {
  const s = steps({ status: undefined });
  for (const id of ["upload", "extract", "normalize", "anchors", "chunk", "index", "evaluate"]) {
    expect(s[id]).toMatchObject({ phase: "unknown", value: null });
  }
  expect(s.retrieve?.phase).toBe("empty");
});

test("at rest each step shows what the project has now", () => {
  const s = steps();
  expect(Object.fromEntries(Object.entries(s).map(([id, x]) => [id, x.value]))).toMatchObject({
    upload: 2,
    extract: 2,
    normalize: 5400,
    anchors: 30,
    chunk: 41,
    index: 41,
    retrieve: null,
  });
  expect(runningStep(s, Object.keys(s))).toBeNull();
});

test("Extract counts files, not only the pages of PDFs", () => {
  const mixed = status({ reading: { files_read: 5, pages: 2 } });
  expect(steps({ status: mixed }).extract?.value).toBe(5);
});

test("reading runs three steps together; a queued job waits", () => {
  const s = steps({ status: status({ jobs: [job(EXTRACTION, "running")] }) });
  expect([s.extract?.phase, s.normalize?.phase, s.anchors?.phase]).toEqual(
    Array(3).fill("running"),
  );
  const q = steps({ status: status({ jobs: [job(EXTRACTION, "queued")] }) });
  expect(q.extract?.phase).toBe("waiting");
});

test("building an index shows saved of planned, and no total when it is unknown", () => {
  const building = { id: "i2", chunks_saved: 12, chunks_planned: 48, files: 3, started_at: AT };
  const s = steps({ status: status({ index: { building }, jobs: [job(INDEX, "running")] }) });
  expect(s.chunk).toMatchObject({ phase: "done", value: 48 });
  expect(s.index).toMatchObject({ phase: "running", value: 12, total: 48 });
  const old = steps({
    status: status({ index: { building: { ...building, chunks_planned: null } } }),
  });
  expect(old.index).toMatchObject({ phase: "running", value: 12, total: null });
  expect(old.chunk?.value).toBeNull();
});

test("a failed index job is shown until a new one starts", () => {
  const failed = [job(INDEX, "failed")];
  expect(steps({ status: status({ jobs: failed }) }).index?.phase).toBe("failed");
  const retried = [job(INDEX, "queued"), ...failed];
  expect(steps({ status: status({ jobs: retried }) }).index?.phase).toBe("waiting");
  const fixed = [job(INDEX, "succeeded"), ...failed];
  expect(steps({ status: status({ jobs: fixed }) }).index?.phase).toBe("idle");
});

test("isWorking: active jobs or a build; not finished ones, not unknown jobs", () => {
  expect(isWorking(undefined)).toBe(false);
  expect(isWorking({ ...status(), jobs: null })).toBe(false);
  expect(isWorking(status({ jobs: [job(EXTRACTION, "succeeded")] }))).toBe(false);
  expect(isWorking(status({ jobs: [job(EXTRACTION, "queued")] }))).toBe(true);
});

test("a question lights the steps one after the other, with the reported numbers", () => {
  const searching = play(["run_started"], started("retrieving"), started("understanding"));
  expect(phases(steps({ stream: searching }))).toMatchObject({
    retrieve: "running",
    rerank: "waiting",
    pack: "waiting",
    generate: "waiting",
  });

  const writing = play(
    started("retrieving"),
    finished("understanding", { elapsed_ms: 30 }),
    finished("retrieving", { elapsed_ms: 12, items_found: 5, files: 2 }),
    started("picking"),
    finished("picking", { elapsed_ms: 3, items_found: 5, items_kept: 4 }),
    started("generating"),
    ["answer_delta", { text: "Every 17" }],
  );
  const s = steps({ stream: writing });
  expect(s.retrieve).toMatchObject({ phase: "done", value: 5, ms: 42 });
  expect(s.rerank).toMatchObject({ phase: "unused", value: null });
  expect(s.pack).toMatchObject({ phase: "done", value: 4, total: 5 });
  expect(s.generate).toMatchObject({ phase: "running", value: 8 });
  expect(runningStep(s, ["retrieve", "pack", "generate", "validate"])).toBe("generate");
});

test("a question that stops early: later steps were not used", () => {
  const s = steps({
    stream: play(
      started("retrieving"),
      finished("retrieving", { items_found: 0 }),
      started("picking"),
      finished("picking", { items_found: 0, items_kept: 0 }),
      [
        "run_completed",
        { response: { status: "abstained", evidence: [], usage: { estimated_cost_usd: "0" } } },
      ],
    ),
  });
  expect(s.pack).toMatchObject({ phase: "done", value: 0 });
  expect([s.generate?.phase, s.validate?.phase]).toEqual(["unused", "unused"]);
});

test("a failed question marks the step where it stopped", () => {
  const s = steps({
    stream: play(started("retrieving"), finished("retrieving"), started("generating"), [
      "run_failed",
      { code: "provider_unavailable", retryable: true },
    ]),
  });
  expect(s.generate?.phase).toBe("failed");
  expect(s.validate?.phase).toBe("unreached");
});

test("a stopped question is not a failed one", () => {
  const s = steps({
    stream: play(
      started("retrieving"),
      finished("retrieving", { items_found: 5 }),
      started("picking"),
      ["run_cancelled"],
    ),
  });
  expect(phases(s)).toMatchObject({
    retrieve: "done",
    rerank: "unused",
    pack: "stopped",
    generate: "unreached",
    validate: "unreached",
  });
});

test("when the search itself fails, nothing after it was reached", () => {
  const s = steps({
    stream: play(
      started("retrieving"),
      ["stage", { name: "retrieving", phase: "failed" }],
      ["run_failed", { code: "provider_unavailable", retryable: true }],
    ),
  });
  expect(phases(s)).toMatchObject({ retrieve: "failed", rerank: "unreached", pack: "unreached" });
});

test("a question that was refused before it started shows no work", () => {
  const refused = streamReducer(initialStream, { kind: "start_failed", code: "too_many_runs" });
  expect(phases(steps({ stream: refused }))).toMatchObject({ retrieve: "empty", pack: "empty" });
});

test("without the connection nothing looks as if it runs", () => {
  const running = play(
    started("retrieving"),
    finished("retrieving", { items_found: 5 }),
    started("generating"),
  );
  const lost = steps({ stream: streamReducer(running, { kind: "conn", status: "failed" }) });
  expect(phases(lost)).toMatchObject({
    retrieve: "done",
    generate: "unknown",
    validate: "unknown",
  });
  expect(runningStep(lost, Object.keys(lost))).toBeNull();
});

test("Generate says what its number counts", () => {
  const writing = play(started("generating"), ["answer_delta", { text: "abc" }]);
  expect(steps({ stream: writing }).generate).toMatchObject({ value: 3, unit: "chars" });
  const done = play(started("generating"), finished("generating", { output_tokens: 9 }));
  expect(steps({ stream: done }).generate).toMatchObject({ value: 9, unit: "tokens" });
});

test("Evaluate shows the last test's hit rate, or nothing without a test", () => {
  const overview = (rates: (number | null)[]) =>
    ({
      contract_version: "1.2",
      latest: null,
      unreadable: 0,
      trend: rates.map((r, i) => ({
        experiment_id: String(i),
        recorded_at: AT,
        technique_label: "R02",
        hit_rate_at_5: r,
      })),
    }) as LiveInput["accuracy"];
  expect(steps({ accuracy: overview([0.5, 0.8, null]) }).evaluate).toMatchObject({
    phase: "idle",
    value: 0.8,
    share: true,
  });
  expect(steps({ accuracy: overview([]) }).evaluate).toMatchObject({ phase: "empty", value: null });
});
