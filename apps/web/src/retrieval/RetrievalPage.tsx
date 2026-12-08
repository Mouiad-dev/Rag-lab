import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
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

type RunResult = { kind: "issues"; issues: PipelineIssue[] } | { kind: "ok"; preview: Preview };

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
      return { kind: "ok", preview: result.data };
    },
    onMutate: () => {
      setErrorKey(null);
      setIssues([]);
      setPreview(null);
    },
    onSuccess: (result) => {
      if (result.kind === "issues") setIssues(result.issues);
      else setPreview(result.preview);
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

  return (
    <section>
      <h1>{t("retrieval.title")}</h1>
      <p>{t("retrieval.intro")}</p>
      <label>
        {t("retrieval.pipeline.label")}
        <select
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
        <p role="alert">{t("retrieval.pipeline.error")}</p>
      )}
      {pipelineId !== undefined && detail.isPending && <p>{t("retrieval.pipeline.loading")}</p>}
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
      <p>
        <label>
          {t("retrieval.query.label")}
          <textarea
            value={query}
            dir="auto"
            onChange={(event) => {
              setQuery(event.target.value);
            }}
          />
        </label>
      </p>
      <p>{t("retrieval.query.count", { count: length, max: MAX_QUERY_CODE_POINTS })}</p>
      {tooLong && (
        <p role="alert">{t("retrieval.query.tooLong", { max: MAX_QUERY_CODE_POINTS })}</p>
      )}
      {invalidJson && <p role="alert">{t("retrieval.blocked")}</p>}
      <p>
        <button
          type="button"
          disabled={!canRun}
          onClick={() => {
            run.mutate({ spec, query });
          }}
        >
          {run.isPending ? t("retrieval.running") : t("retrieval.run")}
        </button>
      </p>
      {issues.length > 0 && (
        <div role="alert">
          <p>{t("retrieval.issues.title")}</p>
          <ul>
            {issues.map((issue, i) => (
              <li key={`${issue.code}-${String(i)}`}>
                {t("retrieval.issues.item", { stage: issue.stage, message: issueMessage(issue) })}
              </li>
            ))}
          </ul>
        </div>
      )}
      {errorKey !== null && <p role="alert">{t(`retrieval.err.${errorKey}`)}</p>}
      {preview !== null && (
        <div>
          <h3>{t("retrieval.results.title")}</h3>
          {preview.hits.length === 0 ? (
            <p role="status">{t("retrieval.results.empty")}</p>
          ) : (
            <HitList hits={preview.hits} />
          )}
          <h4>{t("retrieval.stages.title")}</h4>
          <table>
            <caption>{t("retrieval.stages.title")}</caption>
            <thead>
              <tr>
                <th scope="col">{t("retrieval.stages.technique")}</th>
                <th scope="col">{t("retrieval.stages.version")}</th>
                <th scope="col">{t("retrieval.stages.fidelity")}</th>
                <th scope="col">{t("retrieval.stages.in")}</th>
                <th scope="col">{t("retrieval.stages.out")}</th>
                <th scope="col">{t("retrieval.stages.dropped")}</th>
              </tr>
            </thead>
            <tbody>
              {preview.stages.map((s, i) => (
                <tr key={`${s.technique_id}-${String(i)}`}>
                  <td>{s.technique_id}</td>
                  <td>{s.technique_version}</td>
                  <td>{s.fidelity}</td>
                  <td>{s.hits_in}</td>
                  <td>{s.hits_out}</td>
                  <td>{s.dropped}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h4>{t("retrieval.pins.title")}</h4>
          <ul>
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
          <h4>{t("retrieval.usage.title")}</h4>
          <ul>
            <li>{t("retrieval.usage.embedding", { count: preview.usage.embedding_calls })}</li>
            <li>{t("retrieval.usage.rerank", { count: preview.usage.rerank_calls })}</li>
          </ul>
        </div>
      )}
    </section>
  );
}
