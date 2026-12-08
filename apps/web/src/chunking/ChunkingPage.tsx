import { useState } from "react";
import { Link } from "@tanstack/react-router";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorState } from "@/components/states";
import type { ErrorKind } from "@/components/errorHints";
import { inputClass, labelClass, selectClass, textareaClass } from "@/components/fields";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector, type InspectorFacts } from "../inspector/InspectorContext.tsx";
import SpanColumns from "./SpanColumns.tsx";
import { CHUNKING_STRATEGIES, strategyById } from "./strategies.ts";

const MIN_STRATEGIES = 2;
const MAX_STRATEGIES = 4;

// Strategies known to run without any model. Everything else (model-based C15, C16, C17, C19,
// or an ID not listed here) is reported as "unknown" in the inspector, never as "none".
const NO_MODEL_STRATEGIES: ReadonlySet<string> = new Set([
  "C01",
  "C02",
  "C03",
  "C04",
  "C05",
  "C06",
  "C07",
  "C08",
  "C09",
  "C10",
  "C12",
  "C13",
  "C14",
]);

interface SentStrategy {
  label: string;
  technique_id: string;
  config: Record<string, unknown>;
}

class PreviewError extends Error {
  kind: ErrorKind | null;
  constructor(kind: ErrorKind | null) {
    super("preview_failed");
    this.kind = kind;
  }
}

function chunkingFacts(
  sent: readonly SentStrategy[],
  response: unknown,
  ms: number,
): InspectorFacts {
  const ids = [...new Set(sent.map((s) => s.technique_id))];
  const settings: Record<string, unknown> = {};
  for (const s of sent) {
    let key = s.label;
    for (let n = 2; key in settings; n += 1) key = `${s.label} (${String(n)})`;
    settings[key] = s.config;
  }
  return {
    techniques: ids.map((id) => ({ id })),
    settings,
    modelUse: sent.every((s) => NO_MODEL_STRATEGIES.has(s.technique_id)) ? "none" : "unknown",
    latency: { ms, source: "browser_round_trip" },
    raw: response,
  };
}

interface Row {
  key: number;
  label: string;
  techniqueId: string;
  configText: string;
}

interface Initial {
  documentId?: string | undefined;
  versionId?: string | undefined;
  viewId?: string | undefined;
}

function makeRow(key: number, techniqueId: string): Row {
  const strategy = strategyById(techniqueId);
  return {
    key,
    label: techniqueId,
    techniqueId,
    configText: JSON.stringify(strategy?.defaultConfig ?? {}),
  };
}

function parseConfig(text: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(text);
    if (typeof value === "object" && value !== null && !Array.isArray(value)) {
      return value as Record<string, unknown>;
    }
    return null;
  } catch {
    return null;
  }
}

export default function ChunkingPage({
  client,
  initial = {},
}: {
  client: ApiClient;
  initial?: Initial;
}) {
  const { t } = useTranslation();
  // null = not chosen by the user, so fall back to what the preselected view tells us.
  const [docChoice, setDocChoice] = useState<string | null>(initial.documentId ?? null);
  const [verChoice, setVerChoice] = useState<string | null>(initial.versionId ?? null);
  const [viewId, setViewId] = useState<string>(initial.viewId ?? "");
  const [rows, setRows] = useState<Row[]>([makeRow(1, "C01"), makeRow(2, "C05")]);
  const [nextKey, setNextKey] = useState(3);
  const [badRows, setBadRows] = useState<number[]>([]);

  const detail = useQuery({
    queryKey: ["view", PROJECT_ID, viewId],
    enabled: viewId !== "",
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/views/{view_id}", {
        params: { path: { project_id: PROJECT_ID, view_id: viewId } },
      });
      if (error || !data) {
        throw new Error("view_request_failed");
      }
      return data;
    },
  });

  const documentId = docChoice ?? detail.data?.document_id ?? "";
  const versionId = verChoice ?? detail.data?.document_version_id ?? "";

  const documents = useQuery({
    queryKey: ["documents", PROJECT_ID, "picker"],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/documents", {
        params: { path: { project_id: PROJECT_ID }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) {
        throw new Error("documents_request_failed");
      }
      return data;
    },
  });

  const versions = useQuery({
    queryKey: ["versions", PROJECT_ID, documentId],
    enabled: documentId !== "",
    queryFn: async () => {
      const { data, error } = await client.GET(
        "/api/v1/projects/{project_id}/documents/{document_id}/versions",
        { params: { path: { project_id: PROJECT_ID, document_id: documentId } } },
      );
      if (error || !data) {
        throw new Error("versions_request_failed");
      }
      return data;
    },
  });

  const views = useQuery({
    queryKey: ["views", PROJECT_ID, versionId],
    enabled: versionId !== "",
    queryFn: async () => {
      const { data, error } = await client.GET(
        "/api/v1/projects/{project_id}/versions/{version_id}/views",
        { params: { path: { project_id: PROJECT_ID, version_id: versionId } } },
      );
      if (error || !data) {
        throw new Error("views_request_failed");
      }
      return data;
    },
  });

  const compare = useMutation({
    mutationFn: async (payload: { viewId: string; strategies: SentStrategy[] }) => {
      const started = performance.now();
      let res;
      try {
        res = await client.POST("/api/v1/projects/{project_id}/chunking:preview", {
          params: { path: { project_id: PROJECT_ID } },
          body: { view_id: payload.viewId, strategies: payload.strategies },
        });
      } catch {
        throw new PreviewError("network");
      }
      if (res.error || !res.data) {
        // Only the status class is surfaced; raw server text is never shown.
        throw new PreviewError(res.response.status);
      }
      return {
        viewId: payload.viewId,
        sent: payload.strategies,
        response: res.data,
        ms: Math.round(performance.now() - started),
      };
    },
  });

  function updateRow(key: number, patch: Partial<Row>) {
    setRows((current) => current.map((r) => (r.key === key ? { ...r, ...patch } : r)));
    setBadRows((current) => current.filter((k) => k !== key));
  }

  function onCompare() {
    const strategies: SentStrategy[] = [];
    const invalid: number[] = [];
    for (const row of rows) {
      const config = parseConfig(row.configText);
      if (config === null) {
        invalid.push(row.key);
      } else {
        strategies.push({
          label: row.label.trim() === "" ? row.techniqueId : row.label,
          technique_id: row.techniqueId,
          config,
        });
      }
    }
    setBadRows(invalid);
    if (invalid.length > 0 || viewId === "") {
      return;
    }
    compare.mutate({ viewId, strategies });
  }

  const text = detail.data?.canonical_text;
  const results =
    compare.data && compare.data.viewId === viewId && text !== undefined
      ? compare.data.response.strategies
      : null;

  usePublishInspector(
    "chunk",
    compare.data && compare.data.viewId === viewId
      ? chunkingFacts(compare.data.sent, compare.data.response, compare.data.ms)
      : {},
  );

  const loadFailed = documents.isError || versions.isError || views.isError || detail.isError;
  const noDocuments = documents.isSuccess && documents.data.items.length === 0;
  const previewError = compare.error instanceof PreviewError ? compare.error : null;

  return (
    <StepPage topic="chunk" title={t("chunking.title")}>
      <div className="flex flex-col gap-4">
        <p className="max-w-prose text-sm text-muted-foreground">{t("chunking.intro")}</p>
        {noDocuments ? (
          <EmptyState
            title={t("chunking.empty.title")}
            text={t("chunking.empty.text")}
            action={
              <Button asChild>
                <Link to="/documents">{t("chunking.empty.action")}</Link>
              </Button>
            }
          />
        ) : (
          <form
            className="flex flex-col gap-4"
            onSubmit={(event) => {
              event.preventDefault();
              onCompare();
            }}
          >
            <Card>
              <CardHeader>
                <CardTitle>{t("chunking.view.group")}</CardTitle>
              </CardHeader>
              <CardContent className="grid gap-3 sm:grid-cols-3">
                <label className={labelClass}>
                  {t("chunking.pick.document")}
                  <select
                    className={selectClass}
                    value={documentId}
                    onChange={(event) => {
                      setDocChoice(event.target.value);
                      setVerChoice("");
                      setViewId("");
                      compare.reset();
                    }}
                  >
                    <option value="">{t("chunking.pick.none")}</option>
                    {(documents.data?.items ?? []).map((d) => (
                      <option key={d.document_id} value={d.document_id}>
                        {d.display_name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className={labelClass}>
                  {t("chunking.pick.version")}
                  <select
                    className={selectClass}
                    value={versionId}
                    onChange={(event) => {
                      setVerChoice(event.target.value);
                      setViewId("");
                      compare.reset();
                    }}
                  >
                    <option value="">{t("chunking.pick.none")}</option>
                    {(versions.data ?? []).map((v) => (
                      <option key={v.version_id} value={v.version_id}>
                        {t("version.number", { n: v.version_number })}
                      </option>
                    ))}
                  </select>
                </label>
                <label className={labelClass}>
                  {t("chunking.pick.view")}
                  <select
                    className={selectClass}
                    value={viewId}
                    onChange={(event) => {
                      setViewId(event.target.value);
                      compare.reset();
                    }}
                  >
                    <option value="">{t("chunking.pick.none")}</option>
                    {(views.data ?? []).map((v) => (
                      <option key={v.id} value={v.id}>
                        {t("chunking.pick.viewOption", {
                          extractor: v.extractor,
                          version: v.extractor_version,
                          chars: v.char_count,
                        })}
                      </option>
                    ))}
                  </select>
                </label>
              </CardContent>
            </Card>
            {loadFailed && <ErrorState title={t("error.load")} />}
            <section aria-labelledby="chunk-strategies" className="flex flex-col gap-2">
              <h2 id="chunk-strategies" className="text-base font-semibold">
                {t("chunking.strategies.title")}
              </h2>
              {rows.map((row, i) => {
                const bad = badRows.includes(row.key);
                const errorId = `chunk-config-error-${String(row.key)}`;
                return (
                  <div
                    className="grid gap-2 rounded-lg border p-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end"
                    key={row.key}
                    role="group"
                    aria-label={`${String(i + 1)}`}
                  >
                    <label className={labelClass}>
                      {t("chunking.row.label")}
                      <input
                        type="text"
                        className={inputClass}
                        value={row.label}
                        onChange={(event) => {
                          updateRow(row.key, { label: event.target.value });
                        }}
                      />
                    </label>
                    <label className={labelClass}>
                      {t("chunking.row.strategy")}
                      <select
                        className={selectClass}
                        value={row.techniqueId}
                        onChange={(event) => {
                          const id = event.target.value;
                          updateRow(row.key, {
                            techniqueId: id,
                            label: id,
                            configText: JSON.stringify(strategyById(id)?.defaultConfig ?? {}),
                          });
                        }}
                      >
                        {CHUNKING_STRATEGIES.map((s) => (
                          <option key={s.id} value={s.id}>
                            {`${s.id} ${s.name}`}
                          </option>
                        ))}
                      </select>
                    </label>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={rows.length <= MIN_STRATEGIES}
                      onClick={() => {
                        setRows(rows.filter((r) => r.key !== row.key));
                      }}
                    >
                      {t("chunking.row.remove", { n: i + 1 })}
                    </Button>
                    <div className="flex flex-col gap-1 sm:col-span-3">
                      <label className={labelClass}>
                        {t("chunking.row.config")}
                        <textarea
                          className={`${textareaClass} font-mono`}
                          dir="ltr"
                          value={row.configText}
                          aria-invalid={bad}
                          aria-describedby={bad ? errorId : undefined}
                          onChange={(event) => {
                            updateRow(row.key, { configText: event.target.value });
                          }}
                        />
                      </label>
                      {bad && (
                        <p id={errorId} role="alert" className="text-sm text-destructive">
                          {t("chunking.error.config", { n: i + 1 })}
                        </p>
                      )}
                    </div>
                  </div>
                );
              })}
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  disabled={rows.length >= MAX_STRATEGIES}
                  onClick={() => {
                    setRows([...rows, makeRow(nextKey, "C01")]);
                    setNextKey(nextKey + 1);
                  }}
                >
                  {t("chunking.add")}
                </Button>
                {rows.length >= MAX_STRATEGIES && (
                  <span className="text-sm text-muted-foreground">{t("chunking.max")}</span>
                )}
              </div>
            </section>
            <div className="flex flex-wrap items-center gap-3">
              <Button type="submit" disabled={viewId === "" || compare.isPending}>
                {compare.isPending ? t("chunking.comparing") : t("chunking.compare")}
              </Button>
              {viewId === "" && (
                <span className="text-sm text-muted-foreground">{t("chunking.pickFirst")}</span>
              )}
            </div>
          </form>
        )}
        {compare.isError && (
          <ErrorState title={t("chunking.error.preview")} kind={previewError?.kind ?? null} />
        )}
        {results && text !== undefined && <SpanColumns text={text} results={results} />}
      </div>
    </StepPage>
  );
}
