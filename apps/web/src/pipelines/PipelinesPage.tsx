import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { AlertCircleIcon, CheckCircle2Icon } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, LoadingState } from "@/components/states";
import { inputClass, labelClass } from "@/components/fields";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector, type InspectorFacts } from "../inspector/InspectorContext.tsx";
import PipelineBuilder, { useIndexVersions } from "./PipelineBuilder.tsx";
import { emptySpec, type PipelineIssue, type RetrievalPipelineSpec } from "./techniques.ts";

type PipelineView = components["schemas"]["PipelineView"];
type IndexVersionView = components["schemas"]["IndexVersionView"];

const KNOWN_ERRORS = ["name_taken", "revision_conflict", "pipeline_too_large", "validation_error"];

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
  return status === 422 ? "validation_error" : "generic";
}

type Status = { kind: "valid" } | { kind: "saved" } | null;

// Only what the current spec and the index-versions response state. Validate and save make no
// model calls, so no usage is published.
function pipelineFacts(
  spec: RetrievalPipelineSpec,
  chosen: IndexVersionView | undefined,
): InspectorFacts {
  const stages = [spec.retriever, ...spec.selectors, ...(spec.reranker ? [spec.reranker] : [])];
  const modelUse: { role: string; model?: string; provider?: string }[] = [];
  if (chosen) {
    modelUse.push({
      role: "embedding",
      model: chosen.embedding_model,
      provider: chosen.embedding_provider,
    });
  }
  if (spec.reranker) modelUse.push({ role: "rerank" });
  return {
    techniques: stages.map((s) => ({ id: s.technique_id })),
    techniquesSource: "config",
    settings: chosen
      ? {
          index_version_id: chosen.id,
          embedding_key: chosen.embedding_key,
          chunker_id: chosen.chunker_id,
          chunker_version: chosen.chunker_version,
        }
      : {},
    ...(modelUse.length > 0 ? { modelUse } : {}),
    raw: spec,
  };
}

function Editor({
  client,
  initial,
  notice,
  onOpen,
  onCreated,
  onReload,
}: {
  client: ApiClient;
  initial: PipelineView | null;
  notice: boolean;
  onCreated: (view: PipelineView) => void;
  onOpen: (id: string | undefined) => void;
  onReload: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [current, setCurrent] = useState<PipelineView | null>(initial);
  const [name, setName] = useState(initial?.name ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [spec, setSpec] = useState<RetrievalPipelineSpec>(initial?.spec ?? emptySpec());
  const [invalidJson, setInvalidJson] = useState(false);
  const [issues, setIssues] = useState<PipelineIssue[]>([]);
  const [status, setStatus] = useState<Status>(notice ? { kind: "saved" } : null);
  const [errorKey, setErrorKey] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);

  function clearResult() {
    setStatus(null);
    setErrorKey(null);
    setIssues([]);
  }

  const validate = useMutation({
    mutationFn: async (body: RetrievalPipelineSpec) => {
      const { data, error, response } = await client.POST(
        "/api/v1/projects/{project_id}/pipelines:validate",
        { params: { path: { project_id: PROJECT_ID } }, body },
      );
      if (error || !data) throw new ApiFailure(errorCode(error, response.status));
      return data;
    },
    onSuccess: (data) => {
      setErrorKey(null);
      setIssues(data.issues);
      setStatus(data.valid ? { kind: "valid" } : null);
    },
    onError: (err) => {
      setStatus(null);
      setErrorKey(err instanceof ApiFailure ? err.code : "generic");
    },
  });

  const save = useMutation({
    mutationFn: async (body: {
      name: string;
      description: string;
      spec: RetrievalPipelineSpec;
    }) => {
      if (current) {
        const { data, error, response } = await client.PUT(
          "/api/v1/projects/{project_id}/pipelines/{pipeline_id}",
          {
            params: { path: { project_id: PROJECT_ID, pipeline_id: current.id } },
            body: { ...body, expected_revision: current.revision },
          },
        );
        if (error || !data) throw new ApiFailure(errorCode(error, response.status));
        return data;
      }
      const { data, error, response } = await client.POST(
        "/api/v1/projects/{project_id}/pipelines",
        { params: { path: { project_id: PROJECT_ID } }, body },
      );
      if (error || !data) throw new ApiFailure(errorCode(error, response.status));
      return data;
    },
    onSuccess: (data) => {
      const created = current === null;
      setCurrent(data);
      setErrorKey(null);
      setStatus({ kind: "saved" });
      void queryClient.invalidateQueries({ queryKey: ["pipelines", PROJECT_ID] });
      if (created) onCreated(data);
    },
    onError: (err) => {
      setStatus(null);
      setErrorKey(err instanceof ApiFailure ? err.code : "generic");
    },
  });

  const remove = useMutation({
    mutationFn: async (id: string) => {
      const { error, response } = await client.DELETE(
        "/api/v1/projects/{project_id}/pipelines/{pipeline_id}",
        { params: { path: { project_id: PROJECT_ID, pipeline_id: id } } },
      );
      if (error || !response.ok) throw new ApiFailure(errorCode(error, response.status));
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["pipelines", PROJECT_ID] });
      onOpen(undefined);
    },
    onError: (err) => {
      setConfirming(false);
      setErrorKey(err instanceof ApiFailure ? err.code : "generic");
    },
  });

  const busy = validate.isPending || save.isPending || remove.isPending;
  const incomplete = spec.index_version_id === "";
  const canSend = !invalidJson && !incomplete && !busy;

  const versions = useIndexVersions(client);
  const chosen = versions.data?.find((v) => v.id === spec.index_version_id);
  usePublishInspector("index", pipelineFacts(spec, chosen));

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2 className="text-lg font-semibold">
            {current ? t("pipelines.editing", { name: current.name }) : t("pipelines.new")}
          </h2>
        </CardTitle>
        {current && (
          <p className="text-sm text-muted-foreground">
            {t("pipelines.meta", {
              revision: current.revision,
              created: current.created_by,
              updated: current.updated_by,
            })}
          </p>
        )}
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="grid gap-3 md:grid-cols-2">
          <label className={labelClass}>
            {t("pipelines.field.name")}
            <input
              className={inputClass}
              type="text"
              value={name}
              onChange={(event) => {
                setName(event.target.value);
                clearResult();
              }}
            />
          </label>
          <label className={labelClass}>
            {t("pipelines.field.description")}
            <input
              className={inputClass}
              type="text"
              value={description}
              onChange={(event) => {
                setDescription(event.target.value);
                clearResult();
              }}
            />
          </label>
        </div>
        <PipelineBuilder
          client={client}
          value={spec}
          onChange={(next) => {
            setSpec(next);
            clearResult();
          }}
          onInvalidChange={setInvalidJson}
          issues={issues}
        />
        {invalidJson && (
          <Alert variant="destructive">
            <AlertDescription>{t("pipelines.blocked")}</AlertDescription>
          </Alert>
        )}
        <div className="flex flex-wrap items-center gap-2 border-t pt-4">
          <Button
            type="button"
            variant="outline"
            disabled={!canSend}
            onClick={() => {
              validate.mutate(spec);
            }}
          >
            {validate.isPending ? t("pipelines.validating") : t("pipelines.validate")}
          </Button>
          <Button
            type="button"
            disabled={!canSend || name.trim() === ""}
            onClick={() => {
              save.mutate({ name: name.trim(), description, spec });
            }}
          >
            {save.isPending ? t("pipelines.saving") : t("pipelines.save")}
          </Button>
          {current && !confirming && (
            <Button
              type="button"
              variant="destructive"
              disabled={busy}
              className="ms-auto"
              onClick={() => {
                setConfirming(true);
              }}
            >
              {t("pipelines.delete")}
            </Button>
          )}
        </div>
        {incomplete && !invalidJson && (
          <p className="text-sm text-muted-foreground">{t("pipelines.needIndex")}</p>
        )}
        {current && confirming && (
          <Alert variant="destructive">
            <AlertCircleIcon aria-hidden="true" />
            <AlertTitle>{t("pipelines.delete.warn", { name: current.name })}</AlertTitle>
            <AlertDescription>
              <div className="mt-2 flex flex-wrap gap-2">
                <Button
                  type="button"
                  variant="destructive"
                  disabled={busy}
                  onClick={() => {
                    remove.mutate(current.id);
                  }}
                >
                  {t("pipelines.delete.confirm")}
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => {
                    setConfirming(false);
                  }}
                >
                  {t("pipelines.delete.cancel")}
                </Button>
              </div>
            </AlertDescription>
          </Alert>
        )}
        {status !== null && (
          <Alert role="status">
            <CheckCircle2Icon
              aria-hidden="true"
              className="text-emerald-600 dark:text-emerald-400"
            />
            <AlertTitle>
              {status.kind === "valid" ? t("pipelines.valid") : t("pipelines.saved")}
            </AlertTitle>
            {status.kind === "valid" && (
              <AlertDescription>{t("pipelines.valid.next")}</AlertDescription>
            )}
          </Alert>
        )}
        {issues.length > 0 && status === null && (
          <Alert variant="destructive">
            <AlertCircleIcon aria-hidden="true" />
            <AlertTitle>{t("pipelines.issues.title", { count: issues.length })}</AlertTitle>
            <AlertDescription>{t("pipelines.issues.next")}</AlertDescription>
          </Alert>
        )}
        {errorKey !== null && (
          <Alert variant="destructive">
            <AlertCircleIcon aria-hidden="true" />
            <AlertTitle>{t(`pipelines.err.${errorKey}`)}</AlertTitle>
            <AlertDescription>
              <p>{t(`pipelines.err.${errorKey}.next`)}</p>
              {errorKey === "revision_conflict" && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="mt-2"
                  onClick={onReload}
                >
                  {t("pipelines.reload")}
                </Button>
              )}
            </AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}

function formatUpdated(value: string, locale: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(date);
}

export default function PipelinesPage({
  client,
  pipelineId,
  onOpen,
}: {
  client: ApiClient;
  pipelineId?: string | undefined;
  onOpen: (id: string | undefined) => void;
}) {
  const { t, i18n } = useTranslation();
  const locale = i18n.resolvedLanguage ?? "en";
  const [nonce, setNonce] = useState(0);
  // A pipeline just created here: shown at once and carries the "saved" notice across the URL change.
  const [created, setCreated] = useState<PipelineView | null>(null);
  // Drop the seed as soon as the URL leaves its id (browser back/forward included), so a later
  // return to that id loads the latest revision instead of the stale seeded one. Only a move
  // away from the seed's id clears it: the render before the URL first reaches the new id keeps it.
  const [lastPipelineId, setLastPipelineId] = useState(pipelineId);
  if (lastPipelineId !== pipelineId) {
    setLastPipelineId(pipelineId);
    if (created !== null && lastPipelineId === created.id) {
      setCreated(null);
    }
  }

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
    queryKey: ["pipeline", PROJECT_ID, pipelineId, nonce],
    enabled: pipelineId !== undefined && created?.id !== pipelineId,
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

  const [openId, setOpenId] = useState("");

  function onCreatedView(view: PipelineView) {
    setCreated(view);
    onOpen(view.id);
  }

  function open(id: string | undefined) {
    setCreated(null);
    onOpen(id);
  }

  function reload() {
    setCreated(null);
    setNonce(nonce + 1);
  }

  function startNew() {
    setNonce(nonce + 1);
    open(undefined);
  }

  let editor;
  if (pipelineId === undefined) {
    editor = (
      <Editor
        key={`new-${String(nonce)}`}
        client={client}
        initial={null}
        notice={false}
        onOpen={open}
        onCreated={onCreatedView}
        onReload={reload}
      />
    );
  } else if (created !== null && created.id === pipelineId) {
    editor = (
      <Editor
        key={`${created.id}-${String(nonce)}`}
        client={client}
        initial={created}
        notice
        onOpen={open}
        onCreated={onCreatedView}
        onReload={reload}
      />
    );
  } else if (detail.isError) {
    editor = (
      <Alert variant="destructive">
        <AlertCircleIcon aria-hidden="true" />
        <AlertTitle>{t("pipelines.error.load_one")}</AlertTitle>
        <AlertDescription>{t("pipelines.error.load_one.next")}</AlertDescription>
      </Alert>
    );
  } else if (detail.data) {
    editor = (
      <Editor
        key={`${detail.data.id}-${String(nonce)}`}
        client={client}
        initial={detail.data}
        notice={false}
        onOpen={open}
        onCreated={onCreatedView}
        onReload={reload}
      />
    );
  } else {
    editor = <LoadingState label={t("pipelines.loading")} />;
  }

  return (
    <StepPage topic="index" title={t("pipelines.title")}>
      <div className="flex flex-col gap-4">
        <Card>
          <CardHeader>
            <CardTitle>
              <h2 className="text-lg font-semibold">{t("pipelines.list.title")}</h2>
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            {list.isPending && <LoadingState />}
            {list.isError && (
              <Alert variant="destructive">
                <AlertCircleIcon aria-hidden="true" />
                <AlertTitle>{t("pipelines.error.load")}</AlertTitle>
                <AlertDescription>{t("pipelines.error.load.next")}</AlertDescription>
              </Alert>
            )}
            {list.isSuccess && list.data.length === 0 && (
              <EmptyState title={t("pipelines.list.empty")} text={t("pipelines.list.empty.text")} />
            )}
            {list.isSuccess && list.data.length > 0 && (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <caption className="sr-only">{t("pipelines.list.title")}</caption>
                  <thead>
                    <tr className="border-b text-start text-muted-foreground">
                      <th scope="col" className="px-2 py-1.5 text-start font-medium">
                        {t("pipelines.col.name")}
                      </th>
                      <th scope="col" className="px-2 py-1.5 text-start font-medium">
                        {t("pipelines.col.revision")}
                      </th>
                      <th scope="col" className="px-2 py-1.5 text-start font-medium">
                        {t("pipelines.col.updated")}
                      </th>
                      <th scope="col" className="px-2 py-1.5">
                        <span className="sr-only">{t("pipelines.col.open")}</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.data.map((p) => (
                      <tr key={p.id} className="border-b last:border-b-0">
                        <td className="px-2 py-1.5 font-medium">{p.name}</td>
                        <td className="px-2 py-1.5">{p.revision}</td>
                        <td className="px-2 py-1.5">{formatUpdated(p.updated_at, locale)}</td>
                        <td className="px-2 py-1.5 text-end">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            aria-label={t("pipelines.open", { name: p.name })}
                            onClick={() => {
                              open(p.id);
                            }}
                          >
                            {t("pipelines.col.open")}
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="flex flex-wrap items-end gap-3 border-t pt-4">
              <Button type="button" onClick={startNew}>
                {t("pipelines.new")}
              </Button>
              <div className="flex flex-wrap items-end gap-2 md:ms-auto">
                <label className={`${labelClass} w-64`}>
                  {t("pipelines.openById")}
                  <input
                    className={inputClass}
                    type="text"
                    value={openId}
                    onChange={(event) => {
                      setOpenId(event.target.value);
                    }}
                  />
                </label>
                <Button
                  type="button"
                  variant="outline"
                  disabled={openId.trim() === ""}
                  onClick={() => {
                    open(openId.trim());
                  }}
                >
                  {t("pipelines.openById.go")}
                </Button>
              </div>
            </div>
          </CardContent>
        </Card>
        {editor}
      </div>
    </StepPage>
  );
}
