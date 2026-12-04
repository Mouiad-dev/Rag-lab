import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import {
  DEFAULT_CONFIG,
  MAX_SELECTORS,
  RERANKERS,
  RETRIEVERS,
  SELECTORS,
  type JsonConfig,
  type PipelineIssue,
  type RetrievalPipelineSpec,
  type StageRef,
  type Technique,
} from "./techniques.ts";

interface Row {
  key: number;
  techniqueId: string;
  text: string;
  config: JsonConfig;
}

function parseConfig(text: string): JsonConfig | null {
  try {
    const value: unknown = JSON.parse(text);
    if (typeof value === "object" && value !== null && !Array.isArray(value)) {
      return value as JsonConfig;
    }
    return null;
  } catch {
    return null;
  }
}

function toRow(key: number, ref: StageRef): Row {
  const config = ref.config ?? {};
  return { key, techniqueId: ref.technique_id, text: JSON.stringify(config), config };
}

function newRow(key: number, techniqueId: string): Row {
  return { key, techniqueId, text: DEFAULT_CONFIG, config: {} };
}

interface Draft {
  retriever: Row;
  selectors: Row[];
  reranker: Row | null;
}

function toRef(row: Row): StageRef {
  return { technique_id: row.techniqueId, config: row.config };
}

function buildSpec(indexVersionId: string, draft: Draft): RetrievalPipelineSpec {
  return {
    schema_version: 1,
    index_version_id: indexVersionId,
    retriever: toRef(draft.retriever),
    selectors: draft.selectors.map(toRef),
    reranker: draft.reranker ? toRef(draft.reranker) : null,
  };
}

function isBad(row: Row | null): boolean {
  return row !== null && parseConfig(row.text) === null;
}

function anyBad(draft: Draft): boolean {
  return isBad(draft.retriever) || draft.selectors.some(isBad) || isBad(draft.reranker);
}

export interface PipelineBuilderProps {
  client: ApiClient;
  value: RetrievalPipelineSpec;
  onChange: (spec: RetrievalPipelineSpec) => void;
  /** Called with true while any stage config text is not a JSON object. */
  onInvalidChange?: (invalid: boolean) => void;
  issues: readonly PipelineIssue[];
}

/**
 * Uncontrolled for config text (so half-typed JSON survives): remount with a new `key` to load a
 * different spec. `onChange` always carries the last valid config of each stage.
 */
export default function PipelineBuilder({
  client,
  value,
  onChange,
  onInvalidChange,
  issues,
}: PipelineBuilderProps) {
  const { t, i18n } = useTranslation();
  const nextKey = useRef(100);
  const [draft, setDraft] = useState<Draft>(() => ({
    retriever: toRow(0, value.retriever),
    selectors: value.selectors.map((ref, i) => toRow(i + 1, ref)),
    reranker: value.reranker ? toRow(50, value.reranker) : null,
  }));

  const versions = useQuery({
    queryKey: ["index-versions", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/index-versions", {
        params: { path: { project_id: PROJECT_ID }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) {
        throw new Error("index_versions_request_failed");
      }
      return data;
    },
  });

  function commit(next: Draft, indexVersionId: string = value.index_version_id) {
    setDraft(next);
    onChange(buildSpec(indexVersionId, next));
    onInvalidChange?.(anyBad(next));
  }

  function updateSelector(key: number, patch: Partial<Row>) {
    commit({
      ...draft,
      selectors: draft.selectors.map((r) => (r.key === key ? { ...r, ...patch } : r)),
    });
  }

  function patchText(row: Row, text: string): Row {
    const config = parseConfig(text);
    return { ...row, text, config: config ?? row.config };
  }

  function issuesFor(stage: string): PipelineIssue[] {
    return issues.filter((issue) => issue.stage === stage);
  }

  function renderIssues(stage: string, id: string) {
    return issuesFor(stage).map((issue, i) => {
      const known = i18n.exists(`pipelines.issue.${issue.code}`);
      const message = known
        ? t(`pipelines.issue.${issue.code}`)
        : t("pipelines.issue.unknown", { code: issue.code });
      const fields =
        issue.fields.length > 0
          ? ` ${t("pipelines.issue.fields", { fields: issue.fields.join(", ") })}`
          : "";
      return (
        <p role="alert" id={`${id}-issue-${String(i)}`} key={`${issue.code}-${String(i)}`}>
          {message}
          {fields}
        </p>
      );
    });
  }

  function describedBy(stage: string, id: string): string | undefined {
    const count = issuesFor(stage).length;
    if (count === 0) return undefined;
    return Array.from({ length: count }, (_, i) => `${id}-issue-${String(i)}`).join(" ");
  }

  function configArea(row: Row, onText: (text: string) => void, id: string, ref?: string) {
    const bad = isBad(row);
    const describedIds = [ref, bad ? `${id}-invalid` : undefined].filter(Boolean).join(" ");
    return (
      <>
        <label>
          {t("pipelines.config.label")}
          <textarea
            value={row.text}
            aria-invalid={bad}
            {...(describedIds ? { "aria-describedby": describedIds } : {})}
            id={`${id}-config`}
            onChange={(event) => {
              onText(event.target.value);
            }}
          />
        </label>
        {bad && (
          <p role="alert" id={`${id}-invalid`}>
            {t("pipelines.config.invalid")}
          </p>
        )}
      </>
    );
  }

  function techniqueSelect(
    row: Row,
    options: readonly Technique[],
    label: string,
    onPick: (id: string) => void,
  ) {
    return (
      <label>
        {label}
        <select
          value={row.techniqueId}
          onChange={(event) => {
            onPick(event.target.value);
          }}
        >
          {options.map((o) => (
            <option key={o.id} value={o.id}>
              {`${o.id} ${o.name}`}
            </option>
          ))}
        </select>
      </label>
    );
  }

  const list = versions.data ?? [];
  const retrieverRef = describedBy("retriever", "stage-retriever");
  const rerankerRef = describedBy("reranker", "stage-reranker");

  return (
    <div className="pipeline-builder">
      <fieldset>
        <legend>{t("pipelines.index.legend")}</legend>
        <label>
          {t("pipelines.index.label")}
          <select
            value={value.index_version_id}
            onChange={(event) => {
              commit(draft, event.target.value);
            }}
          >
            <option value="">{t("pipelines.index.none")}</option>
            {list.map((v) => (
              <option key={v.id} value={v.id} disabled={v.state !== "ready"}>
                {t("pipelines.index.option", {
                  chunker: v.chunker_id,
                  version: v.chunker_version,
                  model: v.embedding_model,
                  count: v.chunk_count,
                  state: v.state,
                })}
              </option>
            ))}
          </select>
        </label>
        {versions.isError && <p role="alert">{t("pipelines.error.load")}</p>}
        {versions.isSuccess && list.length === 0 && (
          <p>
            {t("pipelines.index.empty")} <code>rag-foundry-index build</code>
          </p>
        )}
      </fieldset>

      <div
        className="pipeline-row"
        role="group"
        aria-label={t("pipelines.retriever.label")}
        {...(retrieverRef ? { "aria-describedby": retrieverRef } : {})}
      >
        {techniqueSelect(draft.retriever, RETRIEVERS, t("pipelines.retriever.label"), (id) => {
          commit({ ...draft, retriever: newRow(draft.retriever.key, id) });
        })}
        {configArea(
          draft.retriever,
          (text) => {
            commit({ ...draft, retriever: patchText(draft.retriever, text) });
          },
          "stage-retriever",
          retrieverRef,
        )}
        {renderIssues("retriever", "stage-retriever")}
      </div>

      {draft.selectors.map((row, i) => {
        const stage = `selectors[${String(i)}]`;
        const id = `stage-selector-${String(i)}`;
        const ref = describedBy(stage, id);
        return (
          <div
            className="pipeline-row"
            key={row.key}
            role="group"
            aria-label={t("pipelines.selector.row", { n: i + 1 })}
            {...(ref ? { "aria-describedby": ref } : {})}
          >
            {techniqueSelect(
              row,
              SELECTORS,
              t("pipelines.selector.label", { n: i + 1 }),
              (pick) => {
                updateSelector(row.key, newRow(row.key, pick));
              },
            )}
            {configArea(
              row,
              (text) => {
                updateSelector(row.key, patchText(row, text));
              },
              id,
              ref,
            )}
            <button
              type="button"
              onClick={() => {
                commit({ ...draft, selectors: draft.selectors.filter((r) => r.key !== row.key) });
              }}
            >
              {t("pipelines.selector.remove", { n: i + 1 })}
            </button>
            {renderIssues(stage, id)}
          </div>
        );
      })}
      <p>
        <button
          type="button"
          disabled={draft.selectors.length >= MAX_SELECTORS}
          onClick={() => {
            const key = nextKey.current;
            nextKey.current += 1;
            commit({
              ...draft,
              selectors: [...draft.selectors, newRow(key, SELECTORS[0]?.id ?? "R09")],
            });
          }}
        >
          {t("pipelines.selector.add")}
        </button>{" "}
        {draft.selectors.length >= MAX_SELECTORS && <span>{t("pipelines.selector.max")}</span>}
      </p>

      <div
        className="pipeline-row"
        role="group"
        aria-label={t("pipelines.reranker.label")}
        {...(rerankerRef ? { "aria-describedby": rerankerRef } : {})}
      >
        <label>
          {t("pipelines.reranker.label")}
          <select
            value={draft.reranker?.techniqueId ?? ""}
            onChange={(event) => {
              const id = event.target.value;
              commit({
                ...draft,
                reranker: id === "" ? null : newRow(draft.reranker?.key ?? 50, id),
              });
            }}
          >
            <option value="">{t("pipelines.reranker.none")}</option>
            {RERANKERS.map((o) => (
              <option key={o.id} value={o.id}>
                {`${o.id} ${o.name}`}
              </option>
            ))}
          </select>
        </label>
        {draft.reranker &&
          configArea(
            draft.reranker,
            (text) => {
              if (draft.reranker) commit({ ...draft, reranker: patchText(draft.reranker, text) });
            },
            "stage-reranker",
            rerankerRef,
          )}
        {renderIssues("reranker", "stage-reranker")}
      </div>
    </div>
  );
}
