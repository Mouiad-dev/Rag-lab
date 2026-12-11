import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { AlertCircleIcon } from "lucide-react";
import { Alert, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { labelClass, selectClass, textareaClass } from "@/components/fields";
import type { ApiClient } from "../api/client.ts";
import { subscribeEvents } from "../api/sse.ts";
import { PROJECT_ID } from "../config.ts";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector, type InspectorFacts } from "../inspector/InspectorContext.tsx";
import AnswerView from "./AnswerView.tsx";
import {
  KNOWN_ERRORS,
  initialRun,
  isTerminalType,
  parseRunEvent,
  runReducer,
  type RunView,
} from "./runState.ts";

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

/** Milliseconds between two server timestamps; NaN when either is missing, unparsable or negative. */
function elapsedMs(from: string | null, to: string | null): number {
  if (from === null || to === null) return Number.NaN;
  const ms = Date.parse(to) - Date.parse(from);
  return Number.isFinite(ms) && ms >= 0 ? ms : Number.NaN;
}

/** Only the final RunResponse and the server event times; nothing is estimated here. */
export function assistantFacts(run: RunView, noRunNote: string): InspectorFacts {
  const response = run.response;
  if (response === null) return run.phase === "idle" ? { note: noRunNote } : {};
  const pins = response.pins;
  const usage = response.usage;
  const settings: Record<string, unknown> = {};
  for (const [key, value] of Object.entries({
    index_version_id: pins.index_version_id,
    embedding_key: pins.embedding_key,
    k: pins.k,
    min_score: pins.min_score,
    prompt_template: pins.prompt_template,
    prompt_sha256: pins.prompt_sha256,
    settings_sha256: pins.settings_sha256,
  })) {
    if (value !== undefined && value !== null) settings[key] = value;
  }
  const hasChat = typeof pins.chat_model === "string" && pins.chat_model !== "";
  return {
    techniques:
      typeof pins.technique_id === "string"
        ? [
            {
              id: pins.technique_id,
              ...(typeof pins.technique_version === "string"
                ? { version: pins.technique_version }
                : {}),
            },
          ]
        : [],
    settings,
    modelUse: hasChat
      ? [
          {
            role: "chat",
            model: pins.chat_model,
            ...(typeof pins.chat_provider === "string" ? { provider: pins.chat_provider } : {}),
            ...(typeof pins.chat_profile_id === "string"
              ? { profileId: pins.chat_profile_id }
              : {}),
          },
        ]
      : "unknown",
    usage: {
      modelCalls: usage.model_calls,
      inputTokens: usage.input_tokens,
      outputTokens: usage.output_tokens,
      costUsd: usage.estimated_cost_usd,
    },
    latency: {
      ms: elapsedMs(run.startedAt, run.endedAt),
      source: "event_timestamps",
      ttftMs: elapsedMs(run.startedAt, run.firstDeltaAt),
    },
    raw: response,
  };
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

  usePublishInspector("generate", assistantFacts(run, t("assistant.inspector.none")));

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
    <StepPage topic="generate" title={t("assistant.title")}>
      <div className="flex flex-col gap-4">
        <Card>
          <CardHeader>
            <CardTitle>
              <h2 className="text-lg font-semibold">{t("assistant.composer.title")}</h2>
            </CardTitle>
            <p className="text-sm text-muted-foreground">{t("assistant.intro")}</p>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <label className={labelClass}>
              {t("assistant.index.label")}
              <select
                className={selectClass}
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
            {versions.isError && (
              <Alert variant="destructive">
                <AlertCircleIcon aria-hidden="true" />
                <AlertTitle>{t("assistant.index.error")}</AlertTitle>
              </Alert>
            )}
            <label className={labelClass}>
              {t("assistant.question.label")}
              <textarea
                className={textareaClass}
                dir="auto"
                rows={4}
                value={question}
                disabled={busy}
                onChange={(event) => {
                  setQuestion(event.target.value);
                }}
                onKeyDown={(event) => {
                  if (event.key !== "Enter" || event.shiftKey) return;
                  // Enter confirms an IME candidate; it must not send.
                  if (event.nativeEvent.isComposing) return;
                  event.preventDefault();
                  if (canAsk) void ask();
                }}
              />
            </label>
            <p className="text-xs text-muted-foreground">{t("assistant.composer.hint")}</p>
            <p className="text-xs text-muted-foreground">
              {t("assistant.question.count", { count: length, max: MAX_QUESTION_CODE_POINTS })}
            </p>
            {tooLong && (
              <Alert variant="destructive">
                <AlertCircleIcon aria-hidden="true" />
                <AlertTitle>
                  {t("assistant.question.tooLong", { max: MAX_QUESTION_CODE_POINTS })}
                </AlertTitle>
              </Alert>
            )}
            <div className="flex flex-wrap items-center gap-2 border-t pt-3">
              <Button
                type="button"
                disabled={!canAsk}
                onClick={() => {
                  void ask();
                }}
              >
                {run.phase === "starting" ? t("assistant.starting") : t("assistant.ask")}
              </Button>
              {run.phase === "running" && (
                <Button
                  type="button"
                  variant="outline"
                  disabled={cancelling}
                  onClick={() => {
                    void cancel();
                  }}
                >
                  {t("assistant.cancel")}
                </Button>
              )}
            </div>
            {cancelFailed && (
              <Alert variant="destructive">
                <AlertCircleIcon aria-hidden="true" />
                <AlertTitle>{t("assistant.cancel.error")}</AlertTitle>
              </Alert>
            )}
          </CardContent>
        </Card>
        <AnswerView
          run={run}
          onReconnect={() => {
            if (run.runId !== null) attach(run.runId, seqRef.current);
          }}
        />
      </div>
    </StepPage>
  );
}
