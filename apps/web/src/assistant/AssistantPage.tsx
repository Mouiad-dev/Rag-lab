import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import { subscribeEvents } from "../api/sse.ts";
import { PROJECT_ID } from "../config.ts";
import AnswerView from "./AnswerView.tsx";
import { KNOWN_ERRORS, initialRun, isTerminalType, parseRunEvent, runReducer } from "./runState.ts";

export const MAX_QUESTION_CODE_POINTS = 2000;

const API_BASE: string = import.meta.env.VITE_API_BASE_URL ?? "";

function errorCode(error: unknown, status: number): string {
  if (typeof error === "object" && error !== null && "error" in error) {
    const inner = (error as { error: unknown }).error;
    if (typeof inner === "object" && inner !== null && "code" in inner) {
      const code = (inner as { code: unknown }).code;
      if (typeof code === "string" && (KNOWN_ERRORS as readonly string[]).includes(code))
        return code;
    }
  }
  return status === 404 ? "not_found" : "generic";
}

interface StoredRun {
  run_id: string;
  lastSeq: number | null;
}

function storageKey(projectId: string): string {
  return `rf.assistant.${projectId}`;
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
    return { run_id: rec.run_id, lastSeq: seq };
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

export default function AssistantPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const projectId = PROJECT_ID;
  const [run, dispatch] = useReducer(runReducer, initialRun);
  const [question, setQuestion] = useState("");
  const [choice, setChoice] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [cancelFailed, setCancelFailed] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const seqRef = useRef<number | null>(null);

  const versions = useQuery({
    queryKey: ["index-versions", projectId],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/index-versions", {
        params: { path: { project_id: projectId }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) throw new Error("index_versions_request_failed");
      return data;
    },
  });
  const ready = (versions.data ?? []).filter((v) => v.state === "ready");
  const selected = choice ?? ready[0]?.id ?? "";

  const attach = useCallback(
    (runId: string, lastSeq: number | null) => {
      controller.current?.abort();
      seqRef.current = lastSeq;
      const ctl = new AbortController();
      controller.current = ctl;
      const current = () => controller.current === ctl;
      const url =
        `${API_BASE}/api/v1/projects/${encodeURIComponent(projectId)}` +
        `/runs/${encodeURIComponent(runId)}/events`;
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
            writeStored(projectId, { run_id: runId, lastSeq: Number(frame.id) });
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
    [projectId],
  );

  // Resume the stored run of this project after a reload; never another project's run.
  useEffect(() => {
    const stored = readStored(projectId);
    if (stored !== null) {
      dispatch({ kind: "attached", runId: stored.run_id });
      attach(stored.run_id, stored.lastSeq);
    }
    return () => {
      controller.current?.abort();
      controller.current = null;
    };
  }, [projectId, attach]);

  const length = Array.from(question).length;
  const tooLong = length > MAX_QUESTION_CODE_POINTS;
  const busy = run.phase === "starting" || (run.phase === "running" && run.conn !== "failed");
  const canAsk = !busy && !versions.isPending && question.trim() !== "" && !tooLong;

  async function ask() {
    if (!canAsk) return;
    controller.current?.abort();
    controller.current = null;
    clearStored(projectId);
    setCancelFailed(false);
    dispatch({ kind: "starting" });
    const body =
      selected === ""
        ? { contract_version: "1.1", k: 5, question, technique_id: "R01" }
        : {
            contract_version: "1.1",
            k: 5,
            question,
            technique_id: "R02",
            index_version_id: selected,
          };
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
    writeStored(projectId, { run_id: started.runId, lastSeq: null });
    dispatch({ kind: "attached", runId: started.runId });
    attach(started.runId, null);
  }

  async function cancel() {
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
  }

  return (
    <section>
      <h2>{t("assistant.title")}</h2>
      <p>{t("assistant.intro")}</p>
      <label>
        {t("assistant.index.label")}
        <select
          value={selected}
          disabled={busy}
          onChange={(event) => {
            setChoice(event.target.value);
          }}
        >
          <option value="">{t("assistant.index.none")}</option>
          {ready.map((v) => (
            <option key={v.id} value={v.id}>
              {t("assistant.index.option", {
                chunker: v.chunker_id,
                model: v.embedding_model,
                count: v.chunk_count,
              })}
            </option>
          ))}
        </select>
      </label>
      {versions.isError && <p role="alert">{t("assistant.index.error")}</p>}
      <p>
        <label>
          {t("assistant.question.label")}
          <textarea
            dir="auto"
            rows={4}
            value={question}
            disabled={busy}
            onChange={(event) => {
              setQuestion(event.target.value);
            }}
          />
        </label>
      </p>
      <p>{t("assistant.question.count", { count: length, max: MAX_QUESTION_CODE_POINTS })}</p>
      {tooLong && (
        <p role="alert">{t("assistant.question.tooLong", { max: MAX_QUESTION_CODE_POINTS })}</p>
      )}
      <p>
        <button
          type="button"
          disabled={!canAsk}
          onClick={() => {
            void ask();
          }}
        >
          {run.phase === "starting" ? t("assistant.starting") : t("assistant.ask")}
        </button>{" "}
        {run.phase === "running" && (
          <button
            type="button"
            disabled={cancelling}
            onClick={() => {
              void cancel();
            }}
          >
            {t("assistant.cancel")}
          </button>
        )}{" "}
        {run.phase === "running" && run.conn === "failed" && run.runId !== null && (
          <button
            type="button"
            onClick={() => {
              if (run.runId !== null) attach(run.runId, seqRef.current);
            }}
          >
            {t("assistant.reconnect")}
          </button>
        )}
      </p>
      {cancelFailed && <p role="alert">{t("assistant.cancel.error")}</p>}
      <AnswerView run={run} />
    </section>
  );
}
