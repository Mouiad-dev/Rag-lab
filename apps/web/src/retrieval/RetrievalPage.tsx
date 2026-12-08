import { useState } from "react";
import { Link } from "@tanstack/react-router";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { AlertCircleIcon } from "lucide-react";
import { EmptyState } from "@/components/states";
import { labelClass, selectClass, textareaClass } from "@/components/fields";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector, type InspectorFacts } from "../inspector/InspectorContext.tsx";
import PipelineBuilder from "../pipelines/PipelineBuilder.tsx";
import {
  emptySpec,
  type PipelineIssue,
  type RetrievalPipelineSpec,
} from "../pipelines/techniques.ts";
import HitList from "./HitList.tsx";
import "../pipelines/pipelines.css";

type Preview = components["schemas"]["RetrievalPreviewResponse"];

export const MAX_QUERY_CODE_POINTS = 2000;

const KNOWN_ERRORS = [
  "pipeline_invalid",
  "provider_unavailable",
  "reranker_unavailable",
  "too_many_runs",
  "run_timeout",
  "non_local_model",
  "not_found",
];

class ApiFailure extends Error {
  constructor(readonly code: string) {
    super(code);
  }
}

function errorCode(error: unknown, status: number): string {
  if (typeof error === "object" && error !== null && "error" in error) {
    const inner = (error as { error: unknown }).error;
    if (typeof inner === "object" && inner !== null && "code" in inner) {
      const code = (inner as { code: unknown }).code;
      if (typeof code === "string" && KNOWN_ERRORS.includes(code)) return code;
    }
  }
  return status === 404 ? "not_found" : "generic";
}

type RunResult =
  { kind: "issues"; issues: PipelineIssue[] } | { kind: "ok"; preview: Preview; ms: number };

// Only what the preview response states. There is no cost in the response, so none is shown.
function retrievalFacts(preview: Preview, ms: number): InspectorFacts {
  const { pins, usage } = preview;
  const settings: Record<string, unknown> = {
    index_version_id: pins.index_version_id,
    embedding_key: pins.embedding_key,
    chunker_id: pins.chunker_id,
    chunker_version: pins.chunker_version,
  };
  if (pins.reranker_model != null) settings.reranker_model = pins.reranker_model;
  const modelUse: { role: string; model: string }[] = [];
  if (usage.embedding_calls > 0) modelUse.push({ role: "embedding", model: pins.embedding_key });
  if (usage.rerank_calls > 0 && pins.reranker_model != null) {
    modelUse.push({ role: "rerank", model: pins.reranker_model });
  }
  return {
    techniques: preview.stages.map((s) => ({
      id: s.technique_id,
      version: s.technique_version,
      fidelity: s.fidelity,
    })),
    settings,
    ...(modelUse.length > 0 ? { modelUse } : {}),
    usage: {
      embeddingCalls: usage.embedding_calls,
      rerankCalls: usage.rerank_calls,
      inputTokens: usage.input_tokens,
    },
    latency: { ms, source: "browser_round_trip" },
    raw: preview,
  };
}

function shortKey(key: string): string {
  return key.slice(0, 12);
}

export default function RetrievalPage({
  client,
  pipelineId,
  onPick,
}: {
  client: ApiClient;
  pipelineId?: string | undefined;
  onPick: (id: string | undefined) => void;
}) {
  const { t, i18n } = useTranslation();
  const [spec, setSpec] = useState<RetrievalPipelineSpec>(emptySpec());
  const [builderKey, setBuilderKey] = useState(0);
  const [loadedFor, setLoadedFor] = useState<string | undefined>(undefined);
  const [invalidJson, setInvalidJson] = useState(false);
  const [query, setQuery] = useState("");
  const [issues, setIssues] = useState<PipelineIssue[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [elapsedMs, setElapsedMs] = useState(0);
  const [errorKey, setErrorKey] = useState<string | null>(null);

  const list = useQuery({
    queryKey: ["pipelines", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/pipelines", {
        params: { path: { project_id: PROJECT_ID }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) throw new Error("pipelines_request_failed");
      return data;
    },
  });

  const detail = useQuery({
    queryKey: ["pipeline", PROJECT_ID, pipelineId],
    enabled: pipelineId !== undefined,
    gcTime: 0,
    queryFn: async () => {
      const { data, error } = await client.GET(
        "/api/v1/projects/{project_id}/pipelines/{pipeline_id}",
        { params: { path: { project_id: PROJECT_ID, pipeline_id: pipelineId ?? "" } } },
      );
      if (error || !data) throw new Error("pipeline_request_failed");
      return data;
    },
  });

  // Load a saved spec once per selection by remounting the builder with a new key.
  if (pipelineId === undefined && loadedFor !== undefined) {
    setLoadedFor(undefined);
    setSpec(emptySpec());
    setBuilderKey(builderKey + 1);
  } else if (pipelineId !== undefined && detail.data && loadedFor !== pipelineId) {
    setLoadedFor(pipelineId);
    setSpec(detail.data.spec);
    setBuilderKey(builderKey + 1);
  }

  const run = useMutation({
    mutationFn: async (input: {
      spec: RetrievalPipelineSpec;
      query: string;
    }): Promise<RunResult> => {
      const started = performance.now();
      const validated = await client.POST("/api/v1/projects/{project_id}/pipelines:validate", {
        params: { path: { project_id: PROJECT_ID } },
        body: input.spec,
      });
      if (validated.error || !validated.data) {
        throw new ApiFailure(errorCode(validated.error, validated.response.status));
      }
      if (!validated.data.valid || validated.data.issues.length > 0) {
        return { kind: "issues", issues: validated.data.issues };
      }
      const result = await client.POST("/api/v1/projects/{project_id}/retrieval:preview", {
        params: { path: { project_id: PROJECT_ID } },
        body: { pipeline: input.spec, query: input.query },
      });
      if (result.error || !result.data) {
        throw new ApiFailure(errorCode(result.error, result.response.status));
      }
      return { kind: "ok", preview: result.data, ms: Math.round(performance.now() - started) };
    },
    onMutate: () => {
      setErrorKey(null);
      setIssues([]);
      setPreview(null);
    },
    onSuccess: (result) => {
      if (result.kind === "issues") setIssues(result.issues);
      else {
        setElapsedMs(result.ms);
        setPreview(result.preview);
      }
    },
    onError: (err) => {
      setErrorKey(err instanceof ApiFailure ? err.code : "generic");
    },
  });

  const length = Array.from(query).length;
  const tooLong = length > MAX_QUERY_CODE_POINTS;
  const incomplete = spec.index_version_id === "";
  // A newly picked saved pipeline must finish loading before Run, or the previous spec would run.
  const specReady = pipelineId === undefined || loadedFor === pipelineId;
  const canRun =
    !run.isPending && specReady && !invalidJson && !incomplete && query.trim() !== "" && !tooLong;

  function issueMessage(issue: PipelineIssue): string {
    return i18n.exists(`pipelines.issue.${issue.code}`)
      ? t(`pipelines.issue.${issue.code}`)
      : t("pipelines.issue.unknown", { code: issue.code });
  }

  usePublishInspector("retrieve", preview === null ? {} : retrievalFacts(preview, elapsedMs));

  const noPipelines = list.isSuccess && list.data.length === 0;
  const reranked =
    preview !== null &&
    (preview.usage.rerank_calls > 0 ||
      preview.stages.some((s) => s.technique_id === "R19" || s.technique_id === "R20"));

  return (
    <StepPage topic="retrieve" title={t("retrieval.title")}>
      <div className="flex flex-col gap-4">
        <p className="max-w-prose text-sm text-muted-foreground">{t("retrieval.intro")}</p>
        {noPipelines && (
          <EmptyState
            title={t("retrieval.empty.title")}
            text={t("retrieval.empty.text")}
            action={
              <Button asChild>
                <Link to="/pipelines">{t("retrieval.empty.action")}</Link>
              </Button>
            }
          />
        )}
        <Card>
          <CardHeader>
            <CardTitle>{t("retrieval.setup.title")}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <label className={labelClass}>
              {t("retrieval.pipeline.label")}
              <select
                className={`${selectClass} sm:max-w-sm`}
                value={pipelineId ?? ""}
                disabled={run.isPending}
                onChange={(event) => {
                  setIssues([]);
                  setPreview(null);
                  setErrorKey(null);
                  onPick(event.target.value === "" ? undefined : event.target.value);
                }}
              >
                <option value="">{t("retrieval.pipeline.custom")}</option>
                {(list.data ?? []).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            {pipelineId !== undefined && detail.isError && (
              <p role="alert" className="text-sm text-destructive">
                {t("retrieval.pipeline.error")}
              </p>
            )}
            {pipelineId !== undefined && detail.isPending && (
              <p role="status" className="text-sm text-muted-foreground">
                {t("retrieval.pipeline.loading")}
              </p>
            )}
            <PipelineBuilder
              key={builderKey}
              client={client}
              value={spec}
              onChange={(next) => {
                setSpec(next);
                setIssues([]);
              }}
              onInvalidChange={setInvalidJson}
              issues={issues}
            />
            <div className="flex flex-col gap-1">
              <label className={labelClass}>
                {t("retrieval.query.label")}
                <textarea
                  className={textareaClass}
                  value={query}
                  dir="auto"
                  onChange={(event) => {
                    setQuery(event.target.value);
                  }}
                />
              </label>
              <p className="text-xs text-muted-foreground">
                {t("retrieval.query.count", { count: length, max: MAX_QUERY_CODE_POINTS })}
              </p>
              {tooLong && (
                <p role="alert" className="text-sm text-destructive">
                  {t("retrieval.query.tooLong", { max: MAX_QUERY_CODE_POINTS })}
                </p>
              )}
              {invalidJson && (
                <p role="alert" className="text-sm text-destructive">
                  {t("retrieval.blocked")}
                </p>
              )}
            </div>
            <div>
              <Button
                type="button"
                disabled={!canRun}
                aria-busy={run.isPending}
                onClick={() => {
                  run.mutate({ spec, query });
                }}
              >
                {run.isPending ? t("retrieval.running") : t("retrieval.run")}
              </Button>
            </div>
          </CardContent>
        </Card>
        {issues.length > 0 && (
          <Alert variant="destructive">
            <AlertCircleIcon aria-hidden="true" />
            <AlertTitle>{t("retrieval.issues.title")}</AlertTitle>
            <AlertDescription>
              <ul className="list-disc ps-4">
                {issues.map((issue, i) => (
                  <li key={`${issue.code}-${String(i)}`}>
                    {t("retrieval.issues.item", {
                      stage: issue.stage,
                      message: issueMessage(issue),
                    })}
                  </li>
                ))}
              </ul>
            </AlertDescription>
          </Alert>
        )}
        {errorKey !== null && (
          <Alert variant="destructive">
            <AlertCircleIcon aria-hidden="true" />
            <AlertTitle>{t("retrieval.err.title")}</AlertTitle>
            <AlertDescription>{t(`retrieval.err.${errorKey}`)}</AlertDescription>
          </Alert>
        )}
        {preview !== null && (
          <section aria-labelledby="retrieval-results" className="flex flex-col gap-4">
            <h2 id="retrieval-results" className="text-base font-semibold">
              {t("retrieval.results.title")}
            </h2>
            {preview.hits.length === 0 ? (
              <EmptyState
                title={t("retrieval.results.empty")}
                text={t("retrieval.results.empty.text")}
              />
            ) : (
              <HitList hits={preview.hits} />
            )}
            <section aria-labelledby="retrieval-stages" className="flex flex-col gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <h3 id="retrieval-stages" className="text-base font-semibold">
                  {t("retrieval.stages.title")}
                </h3>
                {reranked && <Badge variant="secondary">{t("retrieval.reranked")}</Badge>}
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <caption className="sr-only">{t("retrieval.stages.title")}</caption>
                  <thead>
                    <tr className="border-b text-muted-foreground">
                      <th scope="col" className="py-1.5 pe-3 text-start font-medium">
                        {t("retrieval.stages.technique")}
                      </th>
                      <th scope="col" className="py-1.5 pe-3 text-start font-medium">
                        {t("retrieval.stages.version")}
                      </th>
                      <th scope="col" className="py-1.5 pe-3 text-start font-medium">
                        {t("retrieval.stages.fidelity")}
                      </th>
                      <th scope="col" className="py-1.5 pe-3 text-start font-medium">
                        {t("retrieval.stages.in")}
                      </th>
                      <th scope="col" className="py-1.5 pe-3 text-start font-medium">
                        {t("retrieval.stages.out")}
                      </th>
                      <th scope="col" className="py-1.5 text-start font-medium">
                        {t("retrieval.stages.dropped")}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {preview.stages.map((s, i) => (
                      <tr key={`${s.technique_id}-${String(i)}`} className="border-b">
                        <td className="py-1.5 pe-3">{s.technique_id}</td>
                        <td className="py-1.5 pe-3">{s.technique_version}</td>
                        <td className="py-1.5 pe-3">{s.fidelity}</td>
                        <td className="py-1.5 pe-3">{s.hits_in}</td>
                        <td className="py-1.5 pe-3">{s.hits_out}</td>
                        <td className="py-1.5">{s.dropped}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
            <section
              aria-label={t("retrieval.pins.title")}
              className="flex flex-col gap-1 text-xs text-muted-foreground"
            >
              <ul className="flex flex-wrap gap-x-4 gap-y-0.5">
                <li>{t("retrieval.pins.index", { value: preview.pins.index_version_id })}</li>
                <li>
                  {t("retrieval.pins.embedding", { value: shortKey(preview.pins.embedding_key) })}
                </li>
                <li>
                  {t("retrieval.pins.chunker", {
                    value: `${preview.pins.chunker_id} ${preview.pins.chunker_version}`,
                  })}
                </li>
                <li>
                  {t("retrieval.pins.reranker", {
                    value: preview.pins.reranker_model ?? t("retrieval.pins.none"),
                  })}
                </li>
              </ul>
              <ul className="flex flex-wrap gap-x-4 gap-y-0.5">
                <li>{t("retrieval.usage.embedding", { count: preview.usage.embedding_calls })}</li>
                <li>{t("retrieval.usage.rerank", { count: preview.usage.rerank_calls })}</li>
              </ul>
            </section>
          </section>
        )}
      </div>
    </StepPage>
  );
}
