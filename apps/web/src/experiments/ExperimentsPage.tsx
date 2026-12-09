import { useState, type ReactNode } from "react";
import {
  useInfiniteQuery,
  useQuery,
  type InfiniteData,
  type UseQueryResult,
} from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { AlertCircleIcon, InfoIcon, TriangleAlertIcon } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, LoadingState } from "@/components/states";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector, type InspectorFacts } from "../inspector/InspectorContext.tsx";
import { useUiPrefs } from "../prefs/UiPrefs.tsx";

// Wide tables scroll inside this box so the page itself never scrolls sideways.
// Focusable so keyboard users can scroll it.
function ScrollBox({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="overflow-x-auto" role="region" aria-label={label} tabIndex={0}>
      {children}
    </div>
  );
}

const TH = "px-2 py-1.5 text-start font-medium";
const TD = "px-2 py-1.5";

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

type Detail = components["schemas"]["ExperimentDetailView"];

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
  return (
    <pre
      dir="ltr"
      className="max-h-64 overflow-auto rounded-md bg-muted p-2 text-xs break-all whitespace-pre-wrap"
    >
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

function Num({ children }: { children: string }) {
  return (
    <td dir="ltr" className={TD}>
      {children}
    </td>
  );
}

function CopyButton({ value, what }: { value: string; what: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <Button
      type="button"
      variant="outline"
      size="xs"
      aria-label={copied ? undefined : t("experiments.copy_what", { what })}
      onClick={() => {
        void navigator.clipboard
          .writeText(value)
          .then(() => {
            setCopied(true);
          })
          .catch(() => {
            setCopied(false);
          });
      }}
    >
      {copied ? t("experiments.copied") : t("experiments.copy")}
    </Button>
  );
}

function useExperiment(client: ApiClient, id: string | null) {
  return useQuery({
    queryKey: ["experiment", PROJECT_ID, id],
    enabled: id !== null,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/experiments/{experiment_id}",
        { params: { path: { project_id: PROJECT_ID, experiment_id: id ?? "" } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
  });
}

function CardHead({ id, title, hint }: { id: string; title: string; hint?: string }) {
  return (
    <CardHeader>
      <CardTitle>
        <h2 id={id} className="text-lg font-semibold">
          {title}
        </h2>
      </CardTitle>
      {hint !== undefined && <p className="text-sm text-muted-foreground">{hint}</p>}
    </CardHeader>
  );
}

function DetailView({ q }: { q: UseQueryResult<Detail> }) {
  const { t } = useTranslation();
  if (q.isError) {
    const code = q.error instanceof ApiFailure ? q.error.code : "";
    return (
      <Card>
        <CardHead id="experiments-detail-h" title={t("experiments.detail")} />
        <CardContent className="flex flex-col gap-2">
          {code === "experiment_record_corrupt" && (
            <div>
              <Badge variant="destructive">
                <TriangleAlertIcon aria-hidden="true" />
                {t("experiments.badge.corrupt")}
              </Badge>
            </div>
          )}
          <Alert variant="destructive">
            <AlertCircleIcon aria-hidden="true" />
            <AlertTitle>
              {KNOWN_ERRORS.has(code) ? t(`experiments.error.${code}`) : t("error.load")}
            </AlertTitle>
          </Alert>
        </CardContent>
      </Card>
    );
  }
  if (!q.data) {
    return q.isFetching ? <LoadingState label={t("experiments.loading")} /> : null;
  }
  const na = t("experiments.na");
  const parsed = parseResults(q.data.results);
  return (
    <section aria-labelledby="experiments-detail-h" className="flex flex-col gap-4">
      <Card>
        <CardHead id="experiments-detail-h" title={t("experiments.detail")} />
        <CardContent className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <code dir="ltr" className="break-all">
              {q.data.run_id}
            </code>
            <CopyButton value={q.data.run_id} what={t("experiments.col.run_id")} />
            {parsed === null && (
              <Badge variant="outline">
                <TriangleAlertIcon aria-hidden="true" />
                {t("experiments.badge.unsupported")}
              </Badge>
            )}
          </div>
          {parsed === null && (
            <>
              <Alert variant="destructive">
                <AlertCircleIcon aria-hidden="true" />
                <AlertTitle>{t("experiments.unsupported")}</AlertTitle>
              </Alert>
              <pre
                dir="ltr"
                className="max-h-96 overflow-auto rounded-md bg-muted p-2 text-xs break-all whitespace-pre-wrap"
              >
                {JSON.stringify(q.data.results, null, 2)}
              </pre>
            </>
          )}
        </CardContent>
      </Card>
      {parsed !== null && <Results parsed={parsed} na={na} />}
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
  const sha = str(config.dataset_sha256);
  const fingerprint = str(config.index_fingerprint);
  return (
    <>
      <Card>
        <CardHead
          id="experiments-config-h"
          title={t("experiments.config")}
          hint={t("experiments.config.ids_hint")}
        />
        <CardContent className="flex flex-col gap-3">
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-2">
            <dt className="text-muted-foreground">{t("experiments.config.sha")}</dt>
            <dd className="flex flex-wrap items-center gap-2">
              <code dir="ltr" className="break-all">
                {sha}
              </code>
              <CopyButton value={sha} what={t("experiments.config.sha")} />
            </dd>
            <dt className="text-muted-foreground">{t("experiments.config.fingerprint")}</dt>
            <dd className="flex flex-wrap items-center gap-2">
              <code dir="ltr" className="break-all">
                {fingerprint}
              </code>
              <CopyButton value={fingerprint} what={t("experiments.config.fingerprint")} />
            </dd>
            <dt className="text-muted-foreground">{t("experiments.config.ks")}</dt>
            <dd dir="ltr">{ks.join(", ")}</dd>
            <dt className="text-muted-foreground">{t("experiments.config.coverage")}</dt>
            <dd dir="ltr">{num(config.coverage_threshold, na)}</dd>
            <dt className="text-muted-foreground">{t("experiments.config.heldout")}</dt>
            <dd>{config.allow_held_out === true ? t("experiments.yes") : t("experiments.no")}</dd>
          </dl>
          <h3 className="font-medium">{t("experiments.config.techniques")}</h3>
          <ul className="flex flex-col gap-2">
            {parsed.techniques.map((tech, i) => (
              <li key={`${str(tech.label)}-${String(i)}`} className="rounded-lg border p-2">
                <p>
                  <span dir="auto" className="font-medium">
                    {str(tech.label)}
                  </span>{" "}
                  (<span dir="auto">{str(tech.technique_id)}</span>){" "}
                  {t("experiments.config.plugin")} <span dir="ltr">{str(tech.plugin_version)}</span>
                </p>
                <Pre value={tech.config} />
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>

      <Card>
        <CardHead
          id="experiments-summaries-h"
          title={t("experiments.summaries")}
          hint={t("experiments.summaries.note")}
        />
        <CardContent className="flex flex-col gap-4">
          {labels.map((label) => {
            const rows = (parsed.summaries[label] as Obj[] | undefined) ?? [];
            return (
              <ScrollBox key={label} label={`${t("experiments.summaries")}: ${label}`}>
                <table
                  aria-label={`${t("experiments.summaries")}: ${label}`}
                  className="w-full text-sm"
                >
                  <caption dir="auto" className="py-1 text-start font-medium">
                    {label}
                  </caption>
                  <thead>
                    <tr className="border-b text-muted-foreground">
                      <th scope="col" className={TH}>
                        {t("experiments.col.split")}
                      </th>
                      <th scope="col" className={TH}>
                        {t("experiments.col.group")}
                      </th>
                      <th scope="col" className={TH}>
                        {t("experiments.col.n_cases")}
                      </th>
                      <th scope="col" className={TH}>
                        {t("experiments.col.n_answerable")}
                      </th>
                      <th scope="col" className={TH}>
                        {t("experiments.col.n_unanswerable")}
                      </th>
                      <th scope="col" className={TH}>
                        {t("experiments.col.n_errors")}
                      </th>
                      {metricCols.map(({ m, k }) => (
                        <th key={`${m}${String(k)}`} scope="col" dir="ltr" className={TH}>
                          {metricName[m]}@{k}
                        </th>
                      ))}
                      <th scope="col" dir="ltr" className={TH}>
                        MRR
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r, i) => (
                      <tr
                        key={`${str(r.split)}-${str(r.group)}-${String(i)}`}
                        className="border-b last:border-b-0"
                      >
                        <td dir="auto" className={TD}>
                          {str(r.split)}
                        </td>
                        <td dir="auto" className={TD}>
                          {str(r.group)}
                        </td>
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
        </CardContent>
      </Card>

      <Card>
        <CardHead id="experiments-cases-h" title={t("experiments.cases")} />
        <CardContent className="flex flex-col gap-2">
          {labels.map((label) => {
            const rows = parsed.cases.filter((c) => c.label === label);
            return (
              <details key={label} className="rounded-lg border p-2">
                <summary dir="auto" className="cursor-pointer font-medium">
                  {label} ({rows.length})
                </summary>
                <div className="mt-2">
                  <ScrollBox label={`${t("experiments.cases")}: ${label}`}>
                    <table
                      aria-label={`${t("experiments.cases")}: ${label}`}
                      className="w-full text-sm"
                    >
                      <thead>
                        <tr className="border-b text-muted-foreground">
                          <th scope="col" className={TH}>
                            {t("experiments.col.case_id")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("experiments.col.status")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("experiments.col.error")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("experiments.col.first_rank")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("experiments.col.returned_hits")}
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((c, i) => {
                          const m = isObj(c.metrics) ? c.metrics : {};
                          return (
                            <tr
                              key={`${str(c.case_id)}-${String(i)}`}
                              className="border-b last:border-b-0"
                            >
                              <td dir="auto" className={TD}>
                                {str(c.case_id)}
                              </td>
                              <td dir="auto" className={TD}>
                                {str(c.status)}
                              </td>
                              <td dir="auto" className={TD}>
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
                </div>
              </details>
            );
          })}
        </CardContent>
      </Card>

      <Card>
        <CardHead id="experiments-leakage-h" title={t("experiments.leakage")} />
        <CardContent>
          <Pre value={parsed.leakage} />
        </CardContent>
      </Card>

      <Card>
        <CardHead id="experiments-usage-h" title={t("experiments.usage")} />
        <CardContent className="flex flex-col gap-3">
          {Object.entries(parsed.usage).map(([label, stages]) => (
            <div key={label} className="flex flex-col gap-1">
              <h3 dir="auto" className="font-medium">
                {label}
              </h3>
              <Pre value={stages} />
            </div>
          ))}
          <h3 className="font-medium">{t("experiments.index_build_usage")}</h3>
          {parsed.indexBuildUsage === null || parsed.indexBuildUsage === undefined ? (
            <p>{t("experiments.not_recorded")}</p>
          ) : (
            <Pre value={parsed.indexBuildUsage} />
          )}
        </CardContent>
      </Card>
    </>
  );
}

export default function ExperimentsPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const { mode } = useUiPrefs();
  const [selected, setSelected] = useState<string | null>(null);
  const detail = useExperiment(client, selected);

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

  // Only fields the stored record contains. Totals for tokens and cost are not stored, so they
  // stay absent and the inspector shows "not recorded".
  const run = detail.data;
  const parsedRun = run ? parseResults(run.results) : null;
  const facts: InspectorFacts = run
    ? {
        techniques: [...new Set(run.techniques.map((x) => x.technique_id))].map((id) => ({ id })),
        techniquesSource: "selected_run",
        modelUse: "unknown",
        settings: {
          dataset: `${run.dataset_id}@${run.dataset_version}`,
          code_version: run.code_version,
          results_sha256: run.results_sha256,
        },
        note: t("experiments.inspector.note"),
        ...(parsedRun === null
          ? {}
          : { raw: { usage: parsedRun.usage, index_build_usage: parsedRun.indexBuildUsage } }),
      }
    : { modelUse: "unknown", note: t("experiments.inspector.none") };
  usePublishInspector("evaluate", facts);

  return (
    <StepPage topic="evaluate" title={t("experiments.title")}>
      <div className="flex flex-col gap-4">
        {mode === "beginner" && (
          <Alert role="status">
            <InfoIcon aria-hidden="true" />
            <AlertDescription>{t("experiments.hint")}</AlertDescription>
          </Alert>
        )}
        <section aria-labelledby="experiments-runs-h">
          <Card>
            <CardHead
              id="experiments-runs-h"
              title={t("experiments.runs.title")}
              hint={t("experiments.runs.hint")}
            />
            <CardContent className="flex flex-col gap-3">
              {list.isPending && <LoadingState label={t("experiments.loading")} />}
              {list.isError && (
                <Alert variant="destructive">
                  <AlertCircleIcon aria-hidden="true" />
                  <AlertTitle>
                    {KNOWN_ERRORS.has(code) ? t(`experiments.error.${code}`) : t("error.load")}
                  </AlertTitle>
                </Alert>
              )}
              {list.isSuccess && items.length === 0 && (
                <EmptyState
                  title={t("experiments.empty")}
                  text={t("experiments.empty.why")}
                  action={
                    <pre
                      dir="ltr"
                      className="rounded-md bg-muted p-2 text-start text-xs break-all whitespace-pre-wrap"
                    >
                      <code>{RECORD_COMMAND}</code>
                    </pre>
                  }
                />
              )}
              {items.length > 0 && (
                <ScrollBox label={t("experiments.list")}>
                  <table aria-label={t("experiments.list")} className="w-full text-sm">
                    <thead>
                      <tr className="border-b text-muted-foreground">
                        {(
                          [
                            "recorded_at",
                            "run_id",
                            "dataset",
                            "techniques",
                            "splits",
                            "code_version",
                            "recorded_by",
                            "actions",
                          ] as const
                        ).map((col) => (
                          <th key={col} scope="col" className={TH}>
                            {t(`experiments.col.${col}`)}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((r) => (
                        <tr key={r.id} className="border-b align-top last:border-b-0">
                          <td className={TD}>{fmt(r.recorded_at)}</td>
                          <td className={TD}>
                            <div className="flex flex-wrap items-center gap-2">
                              <code dir="ltr" className="break-all">
                                {r.run_id}
                              </code>
                              <CopyButton value={r.run_id} what={r.run_id} />
                            </div>
                          </td>
                          <td dir="ltr" className={TD}>
                            {r.dataset_id}@{r.dataset_version}
                          </td>
                          <td className={TD}>
                            {r.techniques.map((tech, i) => (
                              <div key={`${tech.label}-${String(i)}`} dir="auto">
                                {tech.label} ({tech.technique_id})
                              </div>
                            ))}
                          </td>
                          <td dir="auto" className={TD}>
                            {r.splits.join(", ")}
                          </td>
                          <td className={TD}>
                            <span dir="ltr">{r.code_version}</span>
                            {r.code_version.endsWith("-dirty") && (
                              <div className="mt-1 flex flex-col gap-1">
                                <Badge variant="outline">
                                  <TriangleAlertIcon aria-hidden="true" />
                                  {t("experiments.dirty.badge")}
                                </Badge>
                                <p role="note" className="text-xs text-muted-foreground">
                                  {t("experiments.dirty")}
                                </p>
                              </div>
                            )}
                          </td>
                          <td dir="auto" className={TD}>
                            {r.recorded_by}
                          </td>
                          <td className={TD}>
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              aria-pressed={selected === r.id}
                              onClick={() => {
                                setSelected(r.id);
                              }}
                            >
                              {t("experiments.view")}
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </ScrollBox>
              )}
              {list.hasNextPage && (
                <div>
                  <Button
                    type="button"
                    variant="outline"
                    disabled={list.isFetchingNextPage}
                    onClick={() => void list.fetchNextPage()}
                  >
                    {t("experiments.more")}
                  </Button>
                </div>
              )}
            </CardContent>
          </Card>
        </section>
        {selected !== null && <DetailView q={detail} />}
      </div>
    </StepPage>
  );
}
