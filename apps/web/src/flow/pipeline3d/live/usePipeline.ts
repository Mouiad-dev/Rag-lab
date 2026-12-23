import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { useAccuracy } from "../../../accuracy/accuracyApi.ts";
import type { ApiClient } from "../../../api/client.ts";
import { subscribeEvents } from "../../../api/sse.ts";
import { useAskRun } from "../../../ask/useAskRun.ts";
import { initialStream, runEventsUrl, streamReducer } from "../../../ask/useRunStream.ts";
import {
  isTerminalType,
  parseRunEvent,
  type RunAction,
  type RunEvent,
} from "../../../assistant/runState.ts";
import { PROJECT_ID } from "../../../config.ts";
import { useUsageRuns } from "../../../cost/costApi.ts";
import { enqueueRead, uploadFile } from "../../../files/filesApi.ts";
import type { SceneData } from "../scene.ts";
import { planReplay, RunPacer } from "./pacer.ts";
import { ACTIVE, isWorking, liveSteps, scoredTests } from "./steps.ts";

const FAST_MS = 700; // while something runs
const SLOW_MS = 5000; // otherwise: another tab or person may start something

const MAX_LOST = 10; // failed status requests in a row before a file is given up

export type FileProblem = "upload" | "read" | "admin" | "index" | "lost";
export interface Replay {
  question: string;
  at: string;
  /** 1 = real speed. */
  speed: number;
}

class HttpError extends Error {
  constructor(readonly status: number) {
    super("request_failed");
  }
}

export function usePipeline(client: ApiClient) {
  const queryClient = useQueryClient();
  const [shown, show] = useReducer(streamReducer, initialStream);
  const [pacer] = useState(() => new RunPacer(show));
  const [replay, setReplay] = useState<Replay | null>(null);
  const [replayFailed, setReplayFailed] = useState(false);
  const [replayLoading, setReplayLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [adding, setAdding] = useState(false);
  const [problem, setProblem] = useState<FileProblem | null>(null);
  const [uploadError, setUploadError] = useState<unknown>(null);
  const alive = useRef(true);
  const replayCtl = useRef<AbortController | null>(null);

  const onAction = useCallback(
    (action: RunAction) => {
      // A real run always takes the stage from a replay.
      if (action.kind === "starting" || action.kind === "attached") {
        replayCtl.current?.abort();
        setReplay(null);
        setReplayFailed(false);
      }
      pacer.push(action);
    },
    [pacer],
  );
  const asker = useAskRun(client, PROJECT_ID, onAction);
  const accuracy = useAccuracy(client, PROJECT_ID);
  const lastRuns = useUsageRuns(client, PROJECT_ID, { who: "mine", limit: 1 });
  const lastRun = lastRuns.data?.pages[0]?.items[0] ?? null;

  const status = useQuery({
    queryKey: ["pipeline-status", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/pipeline-status", {
        params: { path: { project_id: PROJECT_ID } },
      });
      if (error || !data) throw new Error("pipeline_status_failed");
      return data;
    },
    refetchInterval: (query) => (isWorking(query.state.data) ? FAST_MS : SLOW_MS),
  });
  const refetchStatus = status.refetch;

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      replayCtl.current?.abort();
      pacer.clear();
    };
  }, [pacer]);

  // A new index: the next question must use it.
  const readyId = status.data?.index.ready?.id;
  useEffect(() => {
    if (readyId !== undefined) {
      void queryClient.invalidateQueries({ queryKey: ["index-versions", PROJECT_ID] });
    }
  }, [queryClient, readyId]);
  // A finished question is the new "last question".
  const ended = asker.stream.flow.ended;
  const refetchLast = lastRuns.refetch;
  useEffect(() => {
    if (ended !== null) void refetchLast();
  }, [ended, refetchLast]);

  /** Index everything that was read. Admins only; the server decides. */
  const indexFiles = useCallback(async () => {
    setProblem(null);
    try {
      const { data, response } = await client.POST("/api/v1/projects/{project_id}/index-versions", {
        params: { path: { project_id: PROJECT_ID } },
      });
      if (!data) throw new HttpError(response.status);
    } catch (e) {
      setProblem(e instanceof HttpError && e.status === 403 ? "admin" : "index");
    }
    await refetchStatus();
  }, [client, refetchStatus]);

  /** Send a file, read it, then index it: the whole back row, for real. */
  const addFile = useCallback(
    async (file: File) => {
      setProblem(null);
      setAdding(true);
      try {
        setUploading(true);
        const added = await uploadFile(client, file).catch((e: unknown) => {
          setUploadError(e);
          return null;
        });
        setUploading(false);
        if (added === null) {
          setProblem("upload");
          return;
        }
        let jobId: string;
        try {
          // Also for a file the project already has: it may never have been read.
          const read = await enqueueRead(client, added.document_id, added.version_id);
          if (read.failed) {
            // An older attempt for the same file; it may be too old for the status list.
            setProblem("read");
            return;
          }
          jobId = read.jobId;
        } catch {
          setProblem("read");
          return;
        }
        // Wait for this file's own job; the numbers on screen come from the same requests.
        for (let lost = 0; lost < MAX_LOST;) {
          const { data, isError } = await refetchStatus();
          if (!alive.current) return;
          if (isError || !data) {
            lost += 1;
          } else if (data.jobs === null) {
            break; // this server cannot say what its jobs do
          } else {
            lost = 0;
            // A job that is no longer listed ended some time ago.
            const job = data.jobs.find((j) => j.job_id === jobId);
            if (job?.status === "failed" || job?.status === "cancelled") {
              setProblem("read");
              return;
            }
            if (job === undefined || !ACTIVE.has(job.status)) {
              if (data.index.files_not_indexed > 0) await indexFiles();
              return;
            }
          }
          await new Promise((resolve) => setTimeout(resolve, FAST_MS));
        }
        setProblem("lost");
      } finally {
        setUploading(false);
        setAdding(false);
        void queryClient.invalidateQueries({ queryKey: ["files", PROJECT_ID] });
      }
    },
    [client, indexFiles, queryClient, refetchStatus],
  );

  /** Play the stored events of the last question again, with their real gaps. */
  const playLast = useCallback(async () => {
    if (lastRun === null) return;
    replayCtl.current?.abort();
    const ctl = new AbortController();
    replayCtl.current = ctl;
    setReplayFailed(false);
    setReplayLoading(true);
    const events: RunEvent[] = [];
    await subscribeEvents({
      url: runEventsUrl(PROJECT_ID, lastRun.run_id),
      signal: ctl.signal,
      isTerminal: isTerminalType,
      onEvent: (frame) => {
        const event = parseRunEvent(frame.data);
        if (event !== null) events.push(event);
      },
      onStatus: () => {
        // Only the collected events matter here.
      },
    });
    setReplayLoading(false);
    if (ctl.signal.aborted) return;
    // Without its last event the replay would never end.
    if (!isTerminalType(events.at(-1)?.type ?? "")) {
      setReplayFailed(true);
      return;
    }
    const plan = planReplay(events);
    const start = performance.now();
    setReplay({ question: lastRun.question, at: lastRun.created_at, speed: plan.speed });
    pacer.push({ kind: "attached", runId: lastRun.run_id });
    events.forEach((event, i) => {
      pacer.push({ kind: "event", event }, start + (plan.offsets[i] ?? 0));
    });
  }, [lastRun, pacer]);

  // After a failed request the old answer is no longer live.
  const data = status.isError ? undefined : status.data;
  const { run, flow } = shown;
  const building = data?.index.building;
  const ready = data?.index.ready;
  const sceneData: SceneData = {
    files: data?.files.count ?? 0,
    read: data?.reading.files_read ?? 0,
    blocks: data?.reading.blocks ?? 0,
    pieces: building
      ? (building.chunks_planned ?? building.chunks_saved)
      : (ready?.chunk_count ?? 0),
    indexed: building
      ? building.chunks_planned
        ? building.chunks_saved / building.chunks_planned
        : 0
      : ready
        ? 1
        : 0,
    hits: run.evidence.map((e) => ({ score: e.score, used: e.used })),
    found: flow.stops.search.itemsFound ?? 0,
    kept: flow.stops.pick.itemsKept ?? 0,
    written: Array.from(run.response?.answer ?? run.draft).length,
    cited: flow.stops.check.itemsFound ?? 0,
    checked: run.phase === "completed" && run.response?.status === "answered",
    hitRates: scoredTests(accuracy.data).map((x) => x.rate),
  };

  return {
    steps: liveSteps({ status: data, uploading, stream: shown, accuracy: accuracy.data }),
    sceneData,
    status: data,
    statusFailed: status.isError,
    shown,
    accuracy: accuracy.data,
    asker,
    lastRun,
    replay,
    replayFailed,
    replayLoading,
    playLast,
    adding,
    problem,
    uploadError,
    addFile,
    indexFiles,
  };
}

export type Pipeline = ReturnType<typeof usePipeline>;
