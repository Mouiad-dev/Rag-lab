import { useState, type ReactNode } from "react";
import { useInfiniteQuery, useQuery, type InfiniteData } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import "./experiments.css";

// Wide tables scroll inside this box so the page itself never scrolls sideways.
// Focusable so keyboard users can scroll it.
function ScrollBox({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="table-scroll" role="region" aria-label={label} tabIndex={0}>
      {children}
    </div>
  );
}

type Summary = components["schemas"]["ExperimentSummaryView"];
type ListView = components["schemas"]["ExperimentListView"];

const PAGE_SIZE = 50;
const KNOWN_ERRORS = new Set(["storage_unavailable", "experiment_record_corrupt"]);
const RESULT_KEYS = [
  "format",
  "format_version",
  "run_id",
  "config",
  "leakage",
  "usage",
  "index_build_usage",
  "cases",
  "summaries",
];
const RECORD_COMMAND =
  "uv run python -m rag_foundry_worker.experiment_cli record --file <results.json>";

interface Cursor {
  before: string;
  beforeId: string;
}

class ApiFailure extends Error {
  readonly code: string;
  constructor(code: string) {
    super(code);
    this.code = code;
  }
}

function failure(error: unknown, status: number): ApiFailure {
  const code = (error as { error?: { code?: unknown } } | undefined)?.error?.code;
  return new ApiFailure(typeof code === "string" ? code : `http_${String(status)}`);
}

type Obj = Record<string, unknown>;

function isObj(v: unknown): v is Obj {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function str(v: unknown): string {
  return typeof v === "string" ? v : JSON.stringify(v);
}

function fmt(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

/** A stored number is shown exactly as stored; null or a missing value is "n/a". */
function num(v: unknown, na: string): string {
  return typeof v === "number" ? String(v) : v === null || v === undefined ? na : str(v);
}

function atK(map: unknown, k: number, na: string): string {
  return isObj(map) ? num(map[String(k)], na) : na;
}

interface ParsedResults {
  config: Obj;
  ks: number[];
  techniques: Obj[];
  leakage: unknown;
  usage: Obj;
  indexBuildUsage: unknown;
  cases: Obj[];
  summaries: Obj;
}

/** Returns null when the stored results are not the known format; never throws. */
function parseResults(raw: unknown): ParsedResults | null {
  if (!isObj(raw)) return null;
  const keys = Object.keys(raw);
  if (keys.length !== RESULT_KEYS.length || !RESULT_KEYS.every((k) => k in raw)) return null;
  if (raw.format !== "rag-foundry.eval-run-results" || raw.format_version !== "1") return null;
  const { config, usage, cases, summaries } = raw;
  if (!isObj(config) || !isObj(usage) || !Array.isArray(cases) || !isObj(summaries)) return null;
  const { ks, techniques } = config;
  if (!Array.isArray(ks) || !ks.every((k): k is number => typeof k === "number")) return null;
  if (!Array.isArray(techniques) || !techniques.every(isObj)) return null;
  if (!cases.every(isObj)) return null;
  for (const rows of Object.values(summaries)) {
    if (!Array.isArray(rows) || !rows.every(isObj)) return null;
  }
  return {
    config,
    ks,
    techniques,
    leakage: raw.leakage,
    usage,
    indexBuildUsage: raw.index_build_usage,
    cases,
    summaries,
  };
}

function Pre({ value }: { value: unknown }) {
  return <pre dir="ltr">{JSON.stringify(value, null, 2)}</pre>;
}

function Num({ children }: { children: string }) {
  return <td dir="ltr">{children}</td>;
}

function Detail({ client, id }: { client: ApiClient; id: string }) {
  const { t } = useTranslation();
  const q = useQuery({
    queryKey: ["experiment", PROJECT_ID, id],
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/experiments/{experiment_id}",
        { params: { path: { project_id: PROJECT_ID, experiment_id: id } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
  });
  if (q.isError) {
    const code = q.error instanceof ApiFailure ? q.error.code : "";
    return (
      <p role="alert">
        {KNOWN_ERRORS.has(code) ? t(`experiments.error.${code}`) : t("error.load")}
      </p>
    );
  }
  if (!q.data) return <p>{t("experiments.loading")}</p>;
  const na = t("experiments.na");
  const parsed = parseResults(q.data.results);
  return (
    <section aria-labelledby="experiments-detail-h">
      <h3 id="experiments-detail-h">{t("experiments.detail")}</h3>
      <p>
        <code dir="ltr">{q.data.run_id}</code>
      </p>
      {parsed === null ? (
        <div>
          <p role="alert">{t("experiments.unsupported")}</p>
          <pre dir="ltr">{JSON.stringify(q.data.results, null, 2)}</pre>
        </div>
      ) : (
        <Results parsed={parsed} na={na} />
      )}
    </section>
  );
}

function Results({ parsed, na }: { parsed: ParsedResults; na: string }) {
  const { t } = useTranslation();
  const { config, ks } = parsed;
  const metricCols = (["hit_rate", "recall", "ndcg"] as const).flatMap((m) =>
    ks.map((k) => ({ m, k })),
  );
  const metricName = { hit_rate: "HitRate", recall: "Recall", ndcg: "nDCG" } as const;
  const labels = Object.keys(parsed.summaries);
  return (
    <>
      <h4>{t("experiments.config")}</h4>
      <dl>
        <dt>{t("experiments.config.sha")}</dt>
        <dd dir="ltr">{str(config.dataset_sha256)}</dd>
        <dt>{t("experiments.config.fingerprint")}</dt>
        <dd dir="ltr">{str(config.index_fingerprint)}</dd>
        <dt>{t("experiments.config.ks")}</dt>
        <dd dir="ltr">{ks.join(", ")}</dd>
        <dt>{t("experiments.config.coverage")}</dt>
        <dd dir="ltr">{num(config.coverage_threshold, na)}</dd>
        <dt>{t("experiments.config.heldout")}</dt>
        <dd>{config.allow_held_out === true ? t("experiments.yes") : t("experiments.no")}</dd>
      </dl>
      <h5>{t("experiments.config.techniques")}</h5>
      <ul>
        {parsed.techniques.map((tech, i) => (
          <li key={`${str(tech.label)}-${String(i)}`}>
            <span dir="auto">{str(tech.label)}</span> (
            <span dir="auto">{str(tech.technique_id)}</span>) {t("experiments.config.plugin")}{" "}
            <span dir="ltr">{str(tech.plugin_version)}</span>
            <pre dir="ltr">{JSON.stringify(tech.config, null, 2)}</pre>
          </li>
        ))}
      </ul>

      <h4>{t("experiments.summaries")}</h4>
      <p>{t("experiments.summaries.note")}</p>
      {labels.map((label) => {
        const rows = (parsed.summaries[label] as Obj[] | undefined) ?? [];
        return (
          <ScrollBox key={label} label={`${t("experiments.summaries")}: ${label}`}>
            <table aria-label={`${t("experiments.summaries")}: ${label}`}>
              <caption dir="auto">{label}</caption>
              <thead>
                <tr>
                  <th scope="col">{t("experiments.col.split")}</th>
                  <th scope="col">{t("experiments.col.group")}</th>
                  <th scope="col">{t("experiments.col.n_cases")}</th>
                  <th scope="col">{t("experiments.col.n_answerable")}</th>
                  <th scope="col">{t("experiments.col.n_unanswerable")}</th>
                  <th scope="col">{t("experiments.col.n_errors")}</th>
                  {metricCols.map(({ m, k }) => (
                    <th key={`${m}${String(k)}`} scope="col" dir="ltr">
                      {metricName[m]}@{k}
                    </th>
                  ))}
                  <th scope="col" dir="ltr">
                    MRR
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={`${str(r.split)}-${str(r.group)}-${String(i)}`}>
                    <td dir="auto">{str(r.split)}</td>
                    <td dir="auto">{str(r.group)}</td>
                    <Num>{num(r.n_cases, na)}</Num>
                    <Num>{num(r.n_answerable, na)}</Num>
                    <Num>{num(r.n_unanswerable, na)}</Num>
                    <Num>{num(r.n_errors, na)}</Num>
                    {metricCols.map(({ m, k }) => (
                      <Num key={`${m}${String(k)}`}>{atK(r[m], k, na)}</Num>
                    ))}
                    <Num>{num(r.mrr, na)}</Num>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollBox>
        );
      })}

      <h4>{t("experiments.cases")}</h4>
      {labels.map((label) => {
        const rows = parsed.cases.filter((c) => c.label === label);
        return (
          <details key={label}>
            <summary dir="auto">
              {label} ({rows.length})
            </summary>
            <ScrollBox label={`${t("experiments.cases")}: ${label}`}>
              <table aria-label={`${t("experiments.cases")}: ${label}`}>
                <thead>
                  <tr>
                    <th scope="col">{t("experiments.col.case_id")}</th>
                    <th scope="col">{t("experiments.col.status")}</th>
                    <th scope="col">{t("experiments.col.error")}</th>
                    <th scope="col">{t("experiments.col.first_rank")}</th>
                    <th scope="col">{t("experiments.col.returned_hits")}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((c, i) => {
                    const m = isObj(c.metrics) ? c.metrics : {};
                    return (
                      <tr key={`${str(c.case_id)}-${String(i)}`}>
                        <td dir="auto">{str(c.case_id)}</td>
                        <td dir="auto">{str(c.status)}</td>
                        <td dir="auto">
                          {c.error === null || c.error === undefined ? "" : str(c.error)}
                        </td>
                        <Num>{num(m.first_relevant_rank, na)}</Num>
                        <Num>{num(m.returned_hits, na)}</Num>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </ScrollBox>
          </details>
        );
      })}

      <h4>{t("experiments.leakage")}</h4>
      <Pre value={parsed.leakage} />
      <h4>{t("experiments.usage")}</h4>
      {Object.entries(parsed.usage).map(([label, stages]) => (
        <div key={label}>
          <h5 dir="auto">{label}</h5>
          <Pre value={stages} />
        </div>
      ))}
      <h5>{t("experiments.index_build_usage")}</h5>
      {parsed.indexBuildUsage === null || parsed.indexBuildUsage === undefined ? (
        <p>{t("experiments.not_recorded")}</p>
      ) : (
        <Pre value={parsed.indexBuildUsage} />
      )}
    </>
  );
}

export default function ExperimentsPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<string | null>(null);
  const [copied, setCopied] = useState<string | null>(null);

  const list = useInfiniteQuery<
    ListView,
    Error,
    InfiniteData<ListView, Cursor | null>,
    string[],
    Cursor | null
  >({
    queryKey: ["experiments", PROJECT_ID],
    initialPageParam: null,
    queryFn: async ({ pageParam }) => {
      const query: { limit: number; before?: string; before_id?: string } = { limit: PAGE_SIZE };
      if (pageParam) {
        query.before = pageParam.before;
        query.before_id = pageParam.beforeId;
      }
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/experiments",
        { params: { path: { project_id: PROJECT_ID }, query } },
      );
      if (error || !data) throw failure(error, response.status);
      if (!Array.isArray(data.items)) throw new ApiFailure("malformed_list");
      return data;
    },
    // A full page always returns a cursor, so the following page may be empty with a null cursor.
    getNextPageParam: (last) =>
      last.next_before !== null && last.next_before_id !== null
        ? { before: last.next_before, beforeId: last.next_before_id }
        : undefined,
  });

  const items: Summary[] = list.data?.pages.flatMap((p) => p.items) ?? [];
  const code = list.error instanceof ApiFailure ? list.error.code : "";
  const copy = (runId: string) => {
    void navigator.clipboard
      .writeText(runId)
      .then(() => {
        setCopied(runId);
      })
      .catch(() => {
        setCopied(null);
      });
  };

  return (
    <section>
      <h1>{t("experiments.title")}</h1>
      {list.isError && (
        <p role="alert">
          {KNOWN_ERRORS.has(code) ? t(`experiments.error.${code}`) : t("error.load")}
        </p>
      )}
      {list.isSuccess && items.length === 0 && (
        <div>
          <p>{t("experiments.empty")}</p>
          <pre dir="ltr">
            <code>{RECORD_COMMAND}</code>
          </pre>
        </div>
      )}
      {items.length > 0 && (
        <ScrollBox label={t("experiments.list")}>
          <table aria-label={t("experiments.list")}>
            <thead>
              <tr>
                <th scope="col">{t("experiments.col.recorded_at")}</th>
                <th scope="col">{t("experiments.col.run_id")}</th>
                <th scope="col">{t("experiments.col.dataset")}</th>
                <th scope="col">{t("experiments.col.techniques")}</th>
                <th scope="col">{t("experiments.col.splits")}</th>
                <th scope="col">{t("experiments.col.code_version")}</th>
                <th scope="col">{t("experiments.col.recorded_by")}</th>
                <th scope="col">{t("experiments.col.actions")}</th>
              </tr>
            </thead>
            <tbody>
              {items.map((r) => (
                <tr key={r.id}>
                  <td>{fmt(r.recorded_at)}</td>
                  <td>
                    <code dir="ltr">{r.run_id}</code>{" "}
                    <button
                      type="button"
                      onClick={() => {
                        copy(r.run_id);
                      }}
                    >
                      {copied === r.run_id ? t("experiments.copied") : t("experiments.copy")}
                    </button>
                  </td>
                  <td dir="ltr">
                    {r.dataset_id}@{r.dataset_version}
                  </td>
                  <td>
                    {r.techniques.map((tech, i) => (
                      <div key={`${tech.label}-${String(i)}`} dir="auto">
                        {tech.label} ({tech.technique_id})
                      </div>
                    ))}
                  </td>
                  <td dir="auto">{r.splits.join(", ")}</td>
                  <td>
                    <span dir="ltr">{r.code_version}</span>
                    {r.code_version.endsWith("-dirty") && (
                      <p role="note">{t("experiments.dirty")}</p>
                    )}
                  </td>
                  <td dir="auto">{r.recorded_by}</td>
                  <td>
                    <button
                      type="button"
                      aria-pressed={selected === r.id}
                      onClick={() => {
                        setSelected(r.id);
                      }}
                    >
                      {t("experiments.view")}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollBox>
      )}
      {list.hasNextPage && (
        <button
          type="button"
          disabled={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {t("experiments.more")}
        </button>
      )}
      {selected !== null && <Detail client={client} id={selected} />}
    </section>
  );
}
