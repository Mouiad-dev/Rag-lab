import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import type { ApiClient } from "../api/client.ts";
import { subscribeEvents } from "../api/sse.ts";
import {
  KNOWN_ERRORS,
  initialRun,
  isTerminalType,
  parseRunEvent,
  runReducer,
  type RunAction,
  type RunEvent,
  type RunView,
} from "../assistant/runState.ts";
import { flowReducer, initialFlow, type FlowView } from "./flowState.ts";

const API_BASE: string = import.meta.env.VITE_API_BASE_URL ?? "";

/** The event stream of one run; stored events are sent again from the start. */
export function runEventsUrl(projectId: string, runId: string): string {
  return (
    `${API_BASE}/api/v1/projects/${encodeURIComponent(projectId)}` +
    `/runs/${encodeURIComponent(runId)}/events`
  );
}

export type RunBody =
  | { contract_version: "1.1"; k: number; question: string; technique_id: "R01" }
  | {
      contract_version: "1.1";
      k: number;
      question: string;
      technique_id: "R02";
      index_version_id: string;
    };

export interface StreamState {
  run: RunView;
  flow: FlowView;
}

export const initialStream: StreamState = { run: initialRun, flow: initialFlow };

/** Both reducers see every event; the flow reducer drops repeated sequence numbers itself. */
export function streamReducer(state: StreamState, action: RunAction): StreamState {
  const run = runReducer(state.run, action);
  let flow = state.flow;
  if (
    action.kind === "reset" ||
    action.kind === "starting" ||
    action.kind === "attached" ||
    action.kind === "start_failed"
  ) {
    flow = flowReducer(flow, { kind: "reset" });
  } else if (action.kind === "event") {
    flow = flowReducer(flow, { kind: "event", event: action.event });
  } else if (action.kind === "cancelled_locally" && run !== state.run) {
    // The stream is closed on a local cancel, so close the flow here (no server event).
    flow = flowReducer(flow, {
      kind: "event",
      event: {
        at: new Date().toISOString(),
        contract_version: "1.2",
        run_id: action.runId,
        seq: flow.lastSeq + 1,
        type: "run_cancelled",
        data: {},
      } as RunEvent,
    });
  }
  return run === state.run && flow === state.flow ? state : { run, flow };
}

/** Cost codes the start request can return (P11.4); Ask shows their plain messages. */
const START_ERRORS = ["monthly_cap_reached", "cost_unbounded"] as const;

function errorCode(error: unknown, status: number): string {
  if (typeof error === "object" && error !== null && "error" in error) {
    const inner = (error as { error: unknown }).error;
    if (typeof inner === "object" && inner !== null && "code" in inner) {
      const code = (inner as { code: unknown }).code;
      if (
        typeof code === "string" &&
        ((KNOWN_ERRORS as readonly string[]).includes(code) ||
          (START_ERRORS as readonly string[]).includes(code))
      )
        return code;
    }
  }
  return status === 404 ? "not_found" : "generic";
}

interface StoredRun {
  run_id: string;
  lastSeq: number | null;
  question?: string;
  technique_id?: string;
}

function storageKey(projectId: string): string {
  return `rf.ask.${projectId}`;
}

function readStored(projectId: string): StoredRun | null {
  try {
    const raw = window.sessionStorage.getItem(storageKey(projectId));
    if (raw === null) return null;
    const value: unknown = JSON.parse(raw);
    if (typeof value !== "object" || value === null) return null;
    const rec = value as { run_id?: unknown; lastSeq?: unknown };
    if (typeof rec.run_id !== "string" || rec.run_id === "") return null;
    const seq = rec.lastSeq;
    if (seq !== null && !(typeof seq === "number" && Number.isSafeInteger(seq) && seq >= 0)) {
      return null;
    }
    const extra = value as { question?: unknown; technique_id?: unknown };
    return {
      run_id: rec.run_id,
      lastSeq: seq,
      ...(typeof extra.question === "string" ? { question: extra.question } : {}),
      ...(typeof extra.technique_id === "string" ? { technique_id: extra.technique_id } : {}),
    };
  } catch {
    return null;
  }
}

function writeStored(projectId: string, value: StoredRun): void {
  try {
    window.sessionStorage.setItem(storageKey(projectId), JSON.stringify(value));
  } catch {
    // Storage unavailable: the run still works, it just cannot resume after a reload.
  }
}

function clearStored(projectId: string): void {
  try {
    window.sessionStorage.removeItem(storageKey(projectId));
  } catch {
    // ignore
  }
}

export interface RunStream {
  run: RunView;
  flow: FlowView;
  /** The question and technique id sent with the current run ("" when unknown). */
  asked: string;
  techniqueId: string;
  busy: boolean;
  cancelling: boolean;
  cancelFailed: boolean;
  start: (body: RunBody) => Promise<void>;
  cancel: () => Promise<void>;
  reconnect: () => void;
}

export function useRunStream(
  client: ApiClient,
  projectId: string,
  /** Also gets every action, in order (the 3D view paces them). Must be stable. */
  onAction?: (action: RunAction) => void,
): RunStream {
  const [state, apply] = useReducer(streamReducer, initialStream);
  const dispatch = useCallback(
    (action: RunAction) => {
      apply(action);
      onAction?.(action);
    },
    [onAction],
  );
  const [cancelling, setCancelling] = useState(false);
  const [cancelFailed, setCancelFailed] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const seqRef = useRef<number | null>(null);
  const metaRef = useRef<{ question: string; technique_id: string }>({
    question: "",
    technique_id: "",
  });
  const [meta, setMeta] = useState({ question: "", technique_id: "" });
  const { run, flow } = state;

  const attach = useCallback(
    (runId: string, lastSeq: number | null) => {
      controller.current?.abort();
      seqRef.current = lastSeq;
      const ctl = new AbortController();
      controller.current = ctl;
      const current = () => controller.current === ctl;
      const url = runEventsUrl(projectId, runId);
      void subscribeEvents({
        url,
        ...(lastSeq !== null ? { lastEventId: String(lastSeq) } : {}),
        signal: ctl.signal,
        isTerminal: isTerminalType,
        onEvent: (frame) => {
          if (!current()) return;
          const event = parseRunEvent(frame.data);
          if (event === null) return;
          if (isTerminalType(event.type)) {
            clearStored(projectId);
          } else if (frame.id !== undefined && /^[0-9]+$/.test(frame.id)) {
            seqRef.current = Number(frame.id);
            writeStored(projectId, {
              run_id: runId,
              lastSeq: Number(frame.id),
              ...metaRef.current,
            });
          }
          dispatch({ kind: "event", event });
        },
        onStatus: (status) => {
          if (!current()) return;
          if (status === "failed") clearStored(projectId);
          dispatch({ kind: "conn", status });
        },
      });
    },
    [projectId, dispatch],
  );

  // Resume this project's stored run after a reload: full replay (no Last-Event-ID) so the
  // flow rebuilds. Never another project's run.
  useEffect(() => {
    dispatch({ kind: "reset" });
    metaRef.current = { question: "", technique_id: "" };
    setMeta(metaRef.current);
    const stored = readStored(projectId);
    if (stored !== null) {
      metaRef.current = {
        question: stored.question ?? "",
        technique_id: stored.technique_id ?? "",
      };
      setMeta(metaRef.current);
      dispatch({ kind: "attached", runId: stored.run_id });
      attach(stored.run_id, null);
    }
    return () => {
      controller.current?.abort();
      controller.current = null;
    };
  }, [projectId, attach, dispatch]);

  const busy = run.phase === "starting" || (run.phase === "running" && run.conn !== "failed");

  const start = useCallback(
    async (body: RunBody) => {
      controller.current?.abort();
      controller.current = null;
      clearStored(projectId);
      setCancelFailed(false);
      metaRef.current = { question: body.question, technique_id: body.technique_id };
      setMeta(metaRef.current);
      dispatch({ kind: "starting" });
      let started: { runId: string } | { code: string };
      try {
        const { data, error, response } = await client.POST(
          "/api/v1/projects/{project_id}/runs:stream",
          { params: { path: { project_id: projectId } }, body },
        );
        started =
          data !== undefined && !error
            ? { runId: data.run_id }
            : { code: errorCode(error, response.status) };
      } catch {
        started = { code: "generic" };
      }
      if ("code" in started) {
        dispatch({ kind: "start_failed", code: started.code });
        return;
      }
      seqRef.current = null;
      writeStored(projectId, { run_id: started.runId, lastSeq: null, ...metaRef.current });
      dispatch({ kind: "attached", runId: started.runId });
      attach(started.runId, null);
    },
    [client, projectId, attach, dispatch],
  );

  const cancel = useCallback(async () => {
    const runId = run.runId;
    const ctl = controller.current;
    if (runId === null || cancelling) return;
    setCancelling(true);
    setCancelFailed(false);
    try {
      const { data, error } = await client.POST(
        "/api/v1/projects/{project_id}/runs/{run_id}/cancel",
        { params: { path: { project_id: projectId, run_id: runId } } },
      );
      if (controller.current !== ctl) return;
      if (error || !data) {
        setCancelFailed(true);
      } else if (data.status === "run_cancelled") {
        ctl?.abort();
        controller.current = null;
        clearStored(projectId);
        dispatch({ kind: "cancelled_locally", runId });
      }
      // Otherwise the run already ended; its terminal event arrives on the stream.
    } catch {
      if (controller.current === ctl) setCancelFailed(true);
    } finally {
      setCancelling(false);
    }
  }, [client, projectId, run.runId, cancelling, dispatch]);

  const reconnect = useCallback(() => {
    if (run.runId !== null) attach(run.runId, seqRef.current);
  }, [run.runId, attach]);

  return {
    run,
    flow,
    asked: meta.question,
    techniqueId: meta.technique_id,
    busy,
    cancelling,
    cancelFailed,
    start,
    cancel,
    reconnect,
  };
}
