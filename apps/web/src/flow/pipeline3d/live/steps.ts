import type { components } from "../../../api/schema";
import type { StreamState } from "../../../ask/useRunStream.ts";
import { displayStatus, type StopStatus } from "../../../ask/flowState.ts";
import type { StopId } from "../../../ask/stops.ts";

export type PipelineStatus = components["schemas"]["PipelineStatusView"];
export type Accuracy = components["schemas"]["AccuracyOverviewView"];

/**
 * idle: nothing runs, the number is what the project has now.
 * empty: nothing there yet. unused: the last question did not need this step.
 * stopped: the user stopped the question here. unreached: it ended before this step.
 */
export type LivePhase =
  | "unknown"
  | "empty"
  | "idle"
  | "waiting"
  | "running"
  | "done"
  | "failed"
  | "stopped"
  | "unused"
  | "unreached";

export interface LiveStep {
  phase: LivePhase;
  /** The step's main number; null when the system has not reported one. */
  value: number | null;
  /** Known total while work is under way (progress = value / total). */
  total: number | null;
  /** Measured time of this step in the shown question. */
  ms: number | null;
  /** The value is a share (0..1), shown as a percentage. */
  share?: boolean;
  /** What the value counts, where one step reports two kinds of numbers. */
  unit?: "chars" | "tokens";
}

export type LiveSteps = Record<string, LiveStep>;

export interface LiveInput {
  /** undefined while loading and when the last request failed: old numbers are not live. */
  status: PipelineStatus | undefined;
  /** This browser is sending a file right now. */
  uploading: boolean;
  /** The shown question: live, replayed, or the untouched start state. */
  stream: StreamState;
  accuracy: Accuracy | undefined;
}

export const EXTRACTION = "extraction.run";
export const INDEX = "index.build";
export const ACTIVE = new Set<string>(["queued", "running", "retry_wait"]);

type Job = NonNullable<PipelineStatus["jobs"]>[number];

const step = (phase: LivePhase, over: Partial<LiveStep> = {}): LiveStep => ({
  phase,
  value: null,
  total: null,
  ms: null,
  ...over,
});

/** The newest job of a type; the API lists jobs newest first. */
export function newestJob(status: PipelineStatus | undefined, type: string): Job | undefined {
  return status?.jobs?.find((j) => j.job_type === type);
}

export function activeJob(status: PipelineStatus | undefined, type: string): Job | undefined {
  return status?.jobs?.find((j) => j.job_type === type && ACTIVE.has(j.status));
}

export function isWorking(status: PipelineStatus | undefined): boolean {
  return (
    (status?.jobs?.some((j) => ACTIVE.has(j.status)) ?? false) || status?.index.building != null
  );
}

/** The phase of steps that belong to one job. */
function jobPhase(active: Job | undefined, newest: Job | undefined, value: number | null) {
  if (active) return active.status === "running" ? "running" : "waiting";
  if (newest?.status === "failed") return "failed";
  return value === null || value === 0 ? "empty" : "idle";
}

function fileSteps({ status, uploading }: LiveInput): LiveSteps {
  const ids = ["upload", "extract", "normalize", "anchors", "chunk", "index"];
  if (!status) {
    const s = Object.fromEntries(ids.map((id) => [id, step("unknown")]));
    return uploading ? { ...s, upload: step("running") } : s;
  }
  const { files, reading, index } = status;
  const read = (value: number | null) =>
    step(
      jobPhase(activeJob(status, EXTRACTION), newestJob(status, EXTRACTION), value) as LivePhase,
      { value },
    );
  const job = activeJob(status, INDEX);
  const building = index.building;
  const failed = !job && !building && newestJob(status, INDEX)?.status === "failed";
  const ready = index.ready?.chunk_count ?? null;

  let chunk: LiveStep;
  let saved: LiveStep;
  if (building) {
    chunk = step("done", { value: building.chunks_planned });
    saved = step("running", { value: building.chunks_saved, total: building.chunks_planned });
  } else if (job) {
    chunk = step(job.status === "running" ? "running" : "waiting", { value: null });
    saved = step("waiting");
  } else {
    chunk = step(ready ? "idle" : "empty", { value: ready });
    saved = step(failed ? "failed" : ready ? "idle" : "empty", { value: ready });
  }
  return {
    upload: step(uploading ? "running" : files.count > 0 ? "idle" : "empty", {
      value: files.count,
    }),
    // Pages only exist for paged formats; otherwise the number of files read.
    extract: read(reading.pages ?? reading.files_read),
    normalize: read(reading.chars),
    anchors: read(reading.blocks),
    chunk,
    index: saved,
  };
}

const PHASE: Record<StopStatus, LivePhase> = {
  waiting: "waiting",
  running: "running",
  done: "done",
  failed: "failed",
  skipped: "unused",
};

const sum = (...ms: (number | undefined)[]): number | null => {
  const known = ms.filter((x) => x !== undefined);
  return known.length === 0 ? null : known.reduce((a, b) => a + b, 0);
};

function questionSteps({ run, flow }: StreamState): LiveSteps {
  // No question, or one that was refused before it started.
  if (run.phase === "idle" || (run.phase === "failed" && flow.ended === null)) {
    return Object.fromEntries(
      ["retrieve", "rerank", "pack", "generate", "validate"].map((id) => [id, step("empty")]),
    );
  }
  const { understand, search, pick, answer, check } = flow.stops;
  // Without the stream nobody knows what runs now, so nothing may look as if it does.
  const lost = run.conn === "failed" && flow.ended === null;
  const phase = (id: StopId): LivePhase => {
    const status = displayStatus(flow, id);
    if (lost && (status === "running" || status === "waiting")) return "unknown";
    if (status === "failed" && flow.stops[id].failure === "cancelled") return "stopped";
    if (status === "skipped" && flow.ended !== "completed") return "unreached";
    return PHASE[status];
  };
  const searching = phase("understand") === "running" || phase("search") === "running";
  const answering = phase("answer");
  const found = phase("search");
  let rerank: LivePhase = found;
  if (searching || run.phase === "starting") rerank = "waiting";
  else if (found === "done") rerank = "unused";
  else if (found === "failed" || found === "stopped") rerank = "unreached";
  return {
    // The question is turned into numbers inside the search, so both belong to this step.
    retrieve: step(searching ? "running" : phase("search"), {
      value: search.itemsFound ?? null,
      ms: sum(understand.elapsedMs, search.elapsedMs),
    }),
    // The Ask run has no rerank stage: say so once the run has passed this point.
    rerank: step(rerank),
    pack: step(phase("pick"), {
      value: pick.itemsKept ?? null,
      total: pick.itemsFound ?? null,
      ms: pick.elapsedMs ?? null,
    }),
    generate: step(answering, {
      // Characters as they arrive, then the model's own token count.
      value:
        answering === "running"
          ? Array.from(run.draft).length || null
          : (answer.outputTokens ?? null),
      unit: answering === "running" ? "chars" : "tokens",
      ms: answer.elapsedMs ?? null,
    }),
    validate: step(phase("check"), {
      value: check.itemsFound ?? null,
      ms: check.elapsedMs ?? null,
    }),
  };
}

/** The tests that have a hit rate, oldest first. */
export function scoredTests(accuracy: Accuracy | undefined) {
  return (accuracy?.trend ?? []).flatMap((p) =>
    p.hit_rate_at_5 == null ? [] : [{ ...p, rate: p.hit_rate_at_5 }],
  );
}

export function liveSteps(input: LiveInput): LiveSteps {
  const rate = scoredTests(input.accuracy).at(-1)?.rate ?? null;
  return {
    ...fileSteps(input),
    ...questionSteps(input.stream),
    evaluate: step(input.accuracy === undefined ? "unknown" : rate === null ? "empty" : "idle", {
      value: rate,
      share: true,
    }),
  };
}

/** The step to follow: the last one that is running, or null when nothing runs. */
export function runningStep(steps: LiveSteps, order: readonly string[]): string | null {
  return [...order].reverse().find((id) => steps[id]?.phase === "running") ?? null;
}
