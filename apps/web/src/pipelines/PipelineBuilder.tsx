import { useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { labelClass, selectClass, textareaClass } from "@/components/fields";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import { useUiPrefs } from "../prefs/UiPrefs.tsx";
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

/** Index versions of the project. One query key, shared by the builder and the page inspector. */
export function useIndexVersions(client: ApiClient) {
  return useQuery({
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
}

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  const { mode } = useUiPrefs();
  return (
    <section className="flex flex-col gap-2 border-t pt-4 first:border-t-0 first:pt-0">
      <div className="flex flex-col gap-0.5">
        <h3 className="text-base font-semibold">{title}</h3>
        {mode === "beginner" && hint !== undefined && (
          <p className="max-w-prose text-sm text-muted-foreground">{hint}</p>
        )}
      </div>
      {children}
    </section>
  );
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

  const versions = useIndexVersions(client);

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
      return (
        <Alert
          variant="destructive"
          id={`${id}-issue-${String(i)}`}
          key={`${issue.code}-${String(i)}`}
        >
          <AlertDescription>
            <p>{message}</p>
            {issue.fields.length > 0 && (
              <p className="font-mono text-xs">
                {t("pipelines.issue.fields", { fields: issue.fields.join(", ") })}
              </p>
            )}
          </AlertDescription>
        </Alert>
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
        <label className={labelClass}>
          {t("pipelines.config.label")}
          <textarea
            className={`${textareaClass} font-mono`}
            value={row.text}
            aria-invalid={bad}
            {...(describedIds ? { "aria-describedby": describedIds } : {})}
            id={`${id}-config`}
            spellCheck={false}
            dir="ltr"
            onChange={(event) => {
              onText(event.target.value);
            }}
          />
        </label>
        {bad && (
          <Alert variant="destructive" id={`${id}-invalid`}>
            <AlertDescription>{t("pipelines.config.invalid")}</AlertDescription>
          </Alert>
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
      <label className={labelClass}>
        {label}
        <select
          className={selectClass}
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
  const rowClass = "grid gap-3 rounded-lg border p-3 md:grid-cols-2";

  return (
    <div className="flex flex-col gap-4">
      <Section title={t("pipelines.index.legend")} hint={t("pipelines.index.hint")}>
        <label className={labelClass}>
          {t("pipelines.index.label")}
          <select
            className={selectClass}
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
        {versions.isError && (
          <Alert variant="destructive">
            <AlertDescription>{t("pipelines.index.error")}</AlertDescription>
          </Alert>
        )}
        {versions.isSuccess && list.length === 0 && (
          <Alert role="status">
            <AlertDescription>
              <p>{t("pipelines.index.empty")}</p>
              <code className="font-mono text-xs">rag-foundry-index build</code>
            </AlertDescription>
          </Alert>
        )}
      </Section>

      <Section title={t("pipelines.retriever.title")} hint={t("pipelines.retriever.hint")}>
        <div
          className={rowClass}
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
          <div className="flex flex-col gap-2 md:col-span-2">
            {renderIssues("retriever", "stage-retriever")}
          </div>
        </div>
      </Section>

      <Section title={t("pipelines.selector.title")} hint={t("pipelines.selector.hint")}>
        {draft.selectors.map((row, i) => {
          const stage = `selectors[${String(i)}]`;
          const id = `stage-selector-${String(i)}`;
          const ref = describedBy(stage, id);
          return (
            <div
              className={rowClass}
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
              <div className="flex flex-col gap-2 md:col-span-2">
                {renderIssues(stage, id)}
                <div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      commit({
                        ...draft,
                        selectors: draft.selectors.filter((r) => r.key !== row.key),
                      });
                    }}
                  >
                    {t("pipelines.selector.remove", { n: i + 1 })}
                  </Button>
                </div>
              </div>
            </div>
          );
        })}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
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
          </Button>
          {draft.selectors.length >= MAX_SELECTORS && (
            <span className="text-sm text-muted-foreground">{t("pipelines.selector.max")}</span>
          )}
        </div>
      </Section>

      <Section title={t("pipelines.reranker.title")} hint={t("pipelines.reranker.hint")}>
        <div
          className={rowClass}
          role="group"
          aria-label={t("pipelines.reranker.label")}
          {...(rerankerRef ? { "aria-describedby": rerankerRef } : {})}
        >
          <label className={labelClass}>
            {t("pipelines.reranker.label")}
            <select
              className={selectClass}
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
          <div className="flex flex-col gap-2 md:col-span-2">
            {renderIssues("reranker", "stage-reranker")}
          </div>
        </div>
      </Section>
    </div>
  );
}
