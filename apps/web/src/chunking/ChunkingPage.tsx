import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import SpanColumns from "./SpanColumns.tsx";
import { CHUNKING_STRATEGIES, strategyById } from "./strategies.ts";
import "./chunking.css";

const MIN_STRATEGIES = 2;
const MAX_STRATEGIES = 4;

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
    mutationFn: async (payload: {
      viewId: string;
      strategies: { label: string; technique_id: string; config: Record<string, unknown> }[];
    }) => {
      const { data, error } = await client.POST("/api/v1/projects/{project_id}/chunking:preview", {
        params: { path: { project_id: PROJECT_ID } },
        body: { view_id: payload.viewId, strategies: payload.strategies },
      });
      if (error || !data) {
        // Only the status class is surfaced; raw server text is never shown.
        throw new Error("preview_failed");
      }
      return { viewId: payload.viewId, response: data };
    },
  });

  function updateRow(key: number, patch: Partial<Row>) {
    setRows((current) => current.map((r) => (r.key === key ? { ...r, ...patch } : r)));
    setBadRows((current) => current.filter((k) => k !== key));
  }

  function onCompare() {
    const strategies: { label: string; technique_id: string; config: Record<string, unknown> }[] =
      [];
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

  return (
    <section>
      <h1>{t("chunking.title")}</h1>
      <p>{t("chunking.intro")}</p>
      <form
        className="chunk-form"
        onSubmit={(event) => {
          event.preventDefault();
          onCompare();
        }}
      >
        <fieldset>
          <legend>{t("chunking.view.group")}</legend>
          <label>
            {t("chunking.pick.document")}
            <select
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
          </label>{" "}
          <label>
            {t("chunking.pick.version")}
            <select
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
          </label>{" "}
          <label>
            {t("chunking.pick.view")}
            <select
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
        </fieldset>
        {(documents.isError || versions.isError || views.isError || detail.isError) && (
          <p role="alert">{t("error.load")}</p>
        )}
        <h3>{t("chunking.strategies.title")}</h3>
        {rows.map((row, i) => {
          const bad = badRows.includes(row.key);
          return (
            <div className="chunk-row" key={row.key} role="group" aria-label={`${String(i + 1)}`}>
              <label>
                {t("chunking.row.label")}
                <input
                  type="text"
                  value={row.label}
                  onChange={(event) => {
                    updateRow(row.key, { label: event.target.value });
                  }}
                />
              </label>
              <label>
                {t("chunking.row.strategy")}
                <select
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
              <label>
                {t("chunking.row.config")}
                <textarea
                  value={row.configText}
                  aria-invalid={bad}
                  onChange={(event) => {
                    updateRow(row.key, { configText: event.target.value });
                  }}
                />
              </label>
              <div>
                <button
                  type="button"
                  disabled={rows.length <= MIN_STRATEGIES}
                  onClick={() => {
                    setRows(rows.filter((r) => r.key !== row.key));
                  }}
                >
                  {t("chunking.row.remove", { n: i + 1 })}
                </button>
                {bad && <p role="alert">{t("chunking.error.config", { n: i + 1 })}</p>}
              </div>
            </div>
          );
        })}
        <p>
          <button
            type="button"
            disabled={rows.length >= MAX_STRATEGIES}
            onClick={() => {
              setRows([...rows, makeRow(nextKey, "C01")]);
              setNextKey(nextKey + 1);
            }}
          >
            {t("chunking.add")}
          </button>{" "}
          {rows.length >= MAX_STRATEGIES && <span>{t("chunking.max")}</span>}
        </p>
        <button type="submit" disabled={viewId === "" || compare.isPending}>
          {compare.isPending ? t("chunking.comparing") : t("chunking.compare")}
        </button>
      </form>
      {compare.isError && <p role="alert">{t("chunking.error.preview")}</p>}
      {results && text !== undefined && <SpanColumns text={text} results={results} />}
    </section>
  );
}
