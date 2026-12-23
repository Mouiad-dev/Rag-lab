import { AlertCircleIcon } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import type { ApiClient } from "../api/client.ts";
import { useMe } from "../components/useMe.ts";
import { costLabel, formatCost } from "../cost/money.ts";
import { PROJECT_ID } from "../config.ts";
import {
  estimateTest,
  startTest,
  useAccuracy,
  useJobStatus,
  useTestSets,
  type AccuracyOverview,
  type TestEstimate,
  type TestSet,
} from "./accuracyApi.ts";

const SEP = "\u00b7";

function MetricCard({
  label,
  value,
  sub,
  detail,
  missing,
}: {
  label: string;
  value: string;
  sub: string;
  detail: string;
  missing: boolean;
}) {
  return (
    <div className="rounded-card bg-card px-4 py-3.5">
      <div className="text-xs font-bold text-muted-foreground">{label}</div>
      <div
        className={cn(
          "mt-0.5 font-extrabold",
          missing ? "text-base text-muted-foreground" : "text-2xl",
        )}
      >
        {value}
      </div>
      <div className="text-xs text-muted-foreground">{sub}</div>
      <div className="mt-1 text-[11px] text-muted-foreground">{detail}</div>
    </div>
  );
}

function ErrorState({ onRetry, text }: { onRetry: () => void; text: string }) {
  const { t } = useTranslation();
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-3 rounded-card bg-card px-[18px] py-4 text-destructive"
    >
      <AlertCircleIcon aria-hidden="true" className="size-4 shrink-0" />
      <p>{text}</p>
      <button
        type="button"
        onClick={onRetry}
        className="min-h-11 rounded-full bg-muted px-4 text-sm font-semibold text-foreground outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        {t("accuracy.retry")}
      </button>
    </div>
  );
}

/** Safe job error codes that have their own sentence; any other code shows the general one. */
const FAILURE_KEYS: Record<string, string> = {
  binding_failed: "accuracy.run.bindingFailed",
  test_set_not_found: "accuracy.run.setNotFound",
  test_set_incomplete: "accuracy.run.setIncomplete",
  test_set_changed: "accuracy.run.setChanged",
  technique_unavailable: "accuracy.run.techniqueUnavailable",
  non_local_model: "accuracy.run.localOnly",
  provider_unavailable: "accuracy.run.providerUnavailable",
  experiment_failed: "accuracy.run.notScored",
};

function techniqueName(id: string, label: string, t: (key: string) => string) {
  const key: Record<string, string> = { R02: "meaning", R03: "words", R06: "both" };
  return key[id] ? t(`accuracy.technique.${key[id]}`) : label || id;
}

/** Findings that are weak rather than wrong; they get the softer colour. */
const MILD = new Set(["found_late", "declined", "withheld"]);

/** Why an answer score is missing; a missing score is never shown as 0. */
function missingReason(
  answers: NonNullable<AccuracyOverview["latest"]>["answers"],
  score: "faithfulness" | "citations" | "abstention",
  t: (key: string) => string,
) {
  if (!answers) return t("accuracy.searchOnly");
  if (answers.n_errors + answers.n_not_run >= answers.n_questions)
    return t("accuracy.answers.noneChecked");
  if (score === "abstention")
    return t(
      answers.n_unanswerable_total > 0
        ? "accuracy.answers.abstention.failed"
        : "accuracy.answers.abstention.none",
    );
  if (answers.n_answered === 0) return t("accuracy.answers.noAnswers");
  if (score === "faithfulness" && answers.n_too_long >= answers.n_answered)
    return t("accuracy.answers.faithfulness.tooLong");
  return t(`accuracy.answers.${score}.none`);
}

function AccuracyContent({ data }: { data: AccuracyOverview }) {
  const { t, i18n } = useTranslation();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const reviewTitleId = useId();
  const [asTable, setAsTable] = useState(false);
  const [activePoint, setActivePoint] = useState<number | null>(null);
  const latest = data.latest;
  const techniques = latest?.techniques ?? [];
  const trend = data.trend ?? [];
  const selected = techniques.find((x) => x.technique_id === selectedId) ?? techniques[0];
  const review =
    latest?.review.filter((x) => selected === undefined || x.technique_label === selected.label) ??
    [];
  const points = trend;
  const trendLabel = trend[trend.length - 1]?.technique_label ?? "";
  const usablePoints = points.filter((x) => x.hit_rate_at_5 !== null);
  const active =
    activePoint !== null && points[activePoint] !== undefined ? activePoint : points.length - 1;
  const formatter = new Intl.DateTimeFormat(i18n.resolvedLanguage, {
    dateStyle: "medium",
    timeStyle: "short",
  });
  const dateOf = (value: string) => formatter.format(new Date(value));
  const pct = (value: number | null) =>
    value === null ? t("accuracy.notRecorded") : `${Math.round(value * 100)}%`;
  const trendTip =
    points[active]?.hit_rate_at_5 === null || points[active] === undefined
      ? ""
      : `${dateOf(points[active].recorded_at)}: ${pct(points[active].hit_rate_at_5)}`;
  const metric = (value: number | null, digits = 0) =>
    value === null
      ? t("accuracy.notRecorded")
      : digits
        ? value.toFixed(digits)
        : `${Math.round(value * 100)}%`;
  const lastLine = latest ? (
    <p className="text-sm text-muted-foreground">
      {t("accuracy.lastTest", {
        when: dateOf(latest.recorded_at),
        // Isolated, so the number after it stays in place in Arabic.
        dataset: `\u2068${latest.dataset_id}\u2069`,
        n: selected?.n_cases ?? 0,
        sep: SEP,
        speed:
          latest.end_to_end_ms === null
            ? t("accuracy.speedUnknown")
            : t("accuracy.speed", { s: (latest.end_to_end_ms / 1000).toFixed(1) }),
      })}
    </p>
  ) : null;

  if (latest == null) {
    return (
      <>
        {data.unreadable > 0 ? (
          <p className="text-xs text-muted-foreground">
            {t("accuracy.unreadable", { n: data.unreadable })}
          </p>
        ) : null}
        {lastLine}
        <section className="rounded-card bg-card px-[18px] py-5 text-sm">
          {t("accuracy.empty")}
        </section>
      </>
    );
  }

  const dates = points.map((point) => new Date(point.recorded_at).getTime());
  const span = Math.max((dates[dates.length - 1] ?? 0) - (dates[0] ?? 0), 1);
  const coords = points.map((point, index) => ({
    x: points.length < 2 ? 50 : (((dates[index] ?? 0) - (dates[0] ?? 0)) / span) * 100,
    y: point.hit_rate_at_5 === null ? null : 96 - point.hit_rate_at_5 * 84,
  }));
  const segments = coords.slice(1).flatMap((point, index) => {
    const before = coords[index];
    return before === undefined || point.y === null || before.y === null
      ? []
      : [
          <line
            key={`line-${index}`}
            x1={before.x}
            y1={before.y}
            x2={point.x}
            y2={point.y}
            className="stroke-chart-1"
            strokeWidth="2"
            vectorEffect="non-scaling-stroke"
          />,
        ];
  });

  const showMetric = (value: number | null, key: string, digits = 0) => (
    <MetricCard
      label={t(`accuracy.search.${key}.title`)}
      value={metric(value, digits)}
      missing={value === null}
      sub={t(`accuracy.search.${key}.sub`)}
      detail={t(`accuracy.search.${key}.detail`)}
    />
  );

  return (
    <>
      {data.unreadable > 0 ? (
        <p className="text-xs text-muted-foreground">
          {t("accuracy.unreadable", { n: data.unreadable })}
        </p>
      ) : null}
      {lastLine}
      <div className="flex flex-wrap gap-3.5">
        <section className="flex min-w-0 flex-[3_1_520px] flex-col gap-2">
          <h2 className="text-base font-extrabold">{t("accuracy.answers.title")}</h2>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <MetricCard
              label={t("accuracy.answers.faithfulness.title")}
              value={pct(latest.faithfulness)}
              missing={latest.faithfulness === null}
              sub={
                latest.faithfulness === null
                  ? missingReason(latest.answers, "faithfulness", t)
                  : t("accuracy.answers.faithfulness.sub")
              }
              detail={t("accuracy.answers.faithfulness.detail")}
            />
            <MetricCard
              label={t("accuracy.answers.citations.title")}
              value={pct(latest.citation_accuracy)}
              missing={latest.citation_accuracy === null}
              sub={
                latest.citation_accuracy === null
                  ? missingReason(latest.answers, "citations", t)
                  : t("accuracy.answers.citations.sub")
              }
              detail={t("accuracy.answers.citations.detail")}
            />
            <MetricCard
              label={t("accuracy.answers.abstention.title")}
              value={pct(latest.abstention_correctness)}
              missing={latest.abstention_correctness === null}
              sub={
                latest.abstention_correctness === null
                  ? missingReason(latest.answers, "abstention", t)
                  : t("accuracy.answers.abstention.sub")
              }
              detail={t("accuracy.answers.abstention.detail")}
            />
          </div>
          {latest.answers ? (
            <p className="text-xs text-muted-foreground">
              {t("accuracy.answers.counts", {
                answered: latest.answers.n_answered,
                judged: latest.answers.n_judged,
                unanswerable: latest.answers.n_unanswerable,
                sep: SEP,
              })}
              {latest.answers.n_errors + latest.answers.n_not_run > 0
                ? ` ${SEP} ${t("accuracy.answers.unchecked", {
                    n: latest.answers.n_errors + latest.answers.n_not_run,
                  })}`
                : null}
              {latest.answers.n_withheld > 0
                ? ` ${SEP} ${t("accuracy.answers.withheld", { n: latest.answers.n_withheld })}`
                : null}
            </p>
          ) : null}
          {latest.answers && selected && selected.technique_id !== latest.answers.technique_id ? (
            <p className="text-xs text-muted-foreground">
              {t("accuracy.answers.searchedBy", {
                type: techniqueName(latest.answers.technique_id, "", t),
              })}
            </p>
          ) : null}
        </section>
        <section
          aria-label={t("accuracy.trend.aria")}
          className="min-w-0 flex-[2_1_360px] rounded-card bg-card px-4 py-3.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-extrabold">
              {t("accuracy.trend.title", { n: points.length })}
            </h2>
            <p aria-live="polite" className="text-sm text-muted-foreground">
              {trendTip}
            </p>
          </div>
          {trendLabel ? (
            <p className="mt-1 text-xs text-muted-foreground">
              {t("accuracy.trend.type", { label: trendLabel })}
            </p>
          ) : null}
          <button
            type="button"
            aria-pressed={asTable}
            onClick={() => setAsTable((value) => !value)}
            className="mt-2 min-h-10 rounded-full bg-muted px-4 text-sm font-semibold outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            {t(asTable ? "accuracy.trend.showChart" : "accuracy.trend.showTable")}
          </button>
          {asTable ? (
            <table className="mt-3 w-full text-sm">
              <caption className="sr-only">
                {t("accuracy.trend.title", { n: points.length })}
              </caption>
              <thead>
                <tr>
                  <th scope="col" className="text-start">
                    {t("accuracy.trend.date")}
                  </th>
                  <th scope="col" className="text-end">
                    {t("accuracy.trend.value")}
                  </th>
                </tr>
              </thead>
              <tbody>
                {points.map((point) => (
                  <tr key={point.experiment_id} className="border-t border-border">
                    <th scope="row" className="py-1 text-start font-normal">
                      {dateOf(point.recorded_at)}
                    </th>
                    <td className="py-1 text-end">{pct(point.hit_rate_at_5)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <>
              {usablePoints.length > 0 ? (
                <div className="relative mt-3 h-28" dir="ltr">
                  <svg
                    aria-hidden="true"
                    className="absolute inset-0 size-full overflow-visible"
                    viewBox="0 0 100 100"
                    preserveAspectRatio="none"
                  >
                    <line x1="0" x2="100" y1="96" y2="96" className="stroke-border" />
                    {segments}
                  </svg>
                  {points.map((point, index) => {
                    const pos = coords[index];
                    return pos === undefined || pos.y === null ? null : (
                      <button
                        key={point.experiment_id}
                        type="button"
                        aria-label={t("accuracy.trend.dot", {
                          date: dateOf(point.recorded_at),
                          value: pct(point.hit_rate_at_5),
                        })}
                        onFocus={() => setActivePoint(index)}
                        onMouseEnter={() => setActivePoint(index)}
                        style={{ left: `${pos.x}%`, top: `${pos.y}%` }}
                        className="absolute size-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-card bg-primary outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                      />
                    );
                  })}
                </div>
              ) : null}
              {usablePoints.length < 2 ? (
                <p className="mt-5 text-sm text-muted-foreground">{t("accuracy.trend.hint")}</p>
              ) : null}
            </>
          )}
        </section>
      </div>
      <section className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-extrabold">{t("accuracy.search.title")}</h2>
          {techniques.length > 1 ? (
            <div
              role="group"
              aria-label={t("accuracy.search.type")}
              className="inline-flex rounded-full bg-card p-1"
            >
              {techniques.map((technique) => (
                <button
                  key={technique.technique_id}
                  type="button"
                  aria-pressed={selected?.technique_id === technique.technique_id}
                  onClick={() => {
                    setSelectedId(technique.technique_id);
                    setActivePoint(null);
                  }}
                  className="min-h-9 rounded-full px-4 text-sm font-semibold outline-none focus-visible:ring-3 focus-visible:ring-ring/50 aria-pressed:bg-primary aria-pressed:text-primary-foreground"
                >
                  {techniqueName(technique.technique_id, technique.label, t)}
                </button>
              ))}
            </div>
          ) : null}
        </div>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
          {showMetric(selected?.hit_rate_at_5 ?? null, "hit")}
          {showMetric(selected?.recall_at_5 ?? null, "recall")}
          {showMetric(selected?.ndcg_at_5 ?? null, "ndcg", 2)}
          {showMetric(selected?.mrr ?? null, "mrr", 2)}
        </div>
      </section>
      <section className="overflow-hidden rounded-card bg-card">
        <h2 id={reviewTitleId} className="px-[18px] pt-3 text-base font-extrabold">
          {t("accuracy.review.title", { n: new Set(review.map((row) => row.case_id)).size })}
        </h2>
        {review.length === 0 ? (
          <p className="px-[18px] py-3 text-sm">{t("accuracy.review.empty")}</p>
        ) : (
          // Focusable so keyboard users can scroll it on narrow screens.
          <div
            role="region"
            aria-labelledby={reviewTitleId}
            tabIndex={0}
            className="overflow-x-auto rounded-b-card outline-none focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset"
          >
            <table className="w-full min-w-[720px] border-collapse text-sm">
              <thead>
                <tr>
                  {["question", "search", "why"].map((key) => (
                    <th
                      key={key}
                      scope="col"
                      className="px-3.5 py-2.5 text-start text-xs font-bold text-muted-foreground"
                    >
                      {t(`accuracy.review.${key}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {review.map((row) => (
                  <tr key={`${row.case_id}-${row.verdict}`} className="border-t border-border">
                    <th scope="row" className="px-3.5 py-2.5 text-start font-semibold">
                      <bdi dir="ltr">{row.case_id}</bdi>
                    </th>
                    <td className="px-3.5 py-2.5">
                      <span
                        className={cn(
                          "rounded-full px-2.5 py-1 text-xs font-bold",
                          MILD.has(row.verdict)
                            ? "bg-warning text-warning-foreground"
                            : "bg-destructive/10 text-destructive",
                        )}
                      >
                        {t(`accuracy.review.verdict.${row.verdict}`, {
                          rank: row.first_relevant_rank,
                        })}
                      </span>
                    </td>
                    <td className="px-3.5 py-2.5">{t(`accuracy.review.why.${row.verdict}`)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <p className="text-xs text-muted-foreground">
        {latest.answers
          ? t(
              latest.answers.judge_model === latest.answers.answer_model
                ? "accuracy.judgeSame"
                : "accuracy.judgeOther",
              { model: `\u2068${latest.answers.judge_model}\u2069` },
            )
          : t("accuracy.judgeNote")}
      </p>
    </>
  );
}

export default function AccuracyPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const accuracy = useAccuracy(client, PROJECT_ID);
  const me = useMe(client);
  const isAdmin = me.data?.roles?.includes("admin") === true;
  const versions = useQuery({
    queryKey: ["index-versions", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/index-versions", {
        params: { path: { project_id: PROJECT_ID }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) throw new Error("index_versions_request_failed");
      return data;
    },
  });
  const readyIndex = versions.data?.find((version) => version.state === "ready");
  const testSets = useTestSets(client, PROJECT_ID);
  const [open, setOpen] = useState(false);
  const [selectedSet, setSelectedSet] = useState<TestSet | null>(null);
  const [estimate, setEstimate] = useState<TestEstimate | null>(null);
  const [estimateError, setEstimateError] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useJobStatus(client, PROJECT_ID, jobId);
  const seenTerminal = useRef<string | null>(null);
  const [starting, setStarting] = useState(false);
  const latestSet = useRef<string | null>(null);
  const runButton = useRef<HTMLButtonElement | null>(null);

  async function requestEstimate(set: TestSet, showChanged = false) {
    if (!readyIndex) return;
    latestSet.current = set.dataset_id;
    setSelectedSet(set);
    setEstimate(null);
    setEstimateError(false);
    setNotice(showChanged ? t("accuracy.run.changed") : null);
    try {
      const reply = await estimateTest(client, PROJECT_ID, {
        dataset_id: set.dataset_id,
        index_version_id: readyIndex.id,
      });
      if (latestSet.current !== set.dataset_id || reply.dataset_id !== set.dataset_id) return;
      setEstimate(reply);
    } catch {
      if (latestSet.current === set.dataset_id) setEstimateError(true);
    }
  }

  async function confirmTest() {
    if (!selectedSet || !readyIndex || !estimate || estimate.blocked_reason) return;
    setStarting(true);
    setNotice(null);
    try {
      const result = await startTest(client, PROJECT_ID, {
        dataset_id: selectedSet.dataset_id,
        index_version_id: readyIndex.id,
        confirmed_total_max_usd: estimate.total_max_usd,
      });
      setOpen(false);
      setJobId(result.job_id);
      seenTerminal.current = null;
      setNotice(t("accuracy.run.running"));
    } catch (error) {
      const err = error as { status?: number; code?: string };
      if (err.status === 409 && err.code === "estimate_changed") {
        await requestEstimate(selectedSet, true);
      } else if (err.status === 403) setNotice(t("accuracy.run.adminOnly"));
      else if (err.status === 503) setNotice(t("accuracy.run.unavailable"));
      else if (err.status === 409) setNotice(t(`accuracy.run.blocked.${err.code}`));
      else setNotice(t("accuracy.run.failed"));
    } finally {
      setStarting(false);
    }
  }

  useEffect(() => {
    const status = job.data?.status;
    if (!jobId || !status || !["succeeded", "failed", "cancelled"].includes(status)) return;
    if (seenTerminal.current === jobId) return;
    seenTerminal.current = jobId;
    if (status === "succeeded") {
      void accuracy.refetch();
    }
  }, [accuracy, job.data, jobId, t]);

  const terminalNotice = job.isError
    ? t("accuracy.run.failed")
    : job.data?.status === "succeeded"
      ? t("accuracy.run.done")
      : job.data?.status === "failed"
        ? t(FAILURE_KEYS[job.data.error_code ?? ""] ?? "accuracy.run.failed")
        : job.data?.status === "cancelled"
          ? t("accuracy.run.cancelled")
          : null;
  const headerNotice = open ? null : (terminalNotice ?? notice);
  const blockedKey = estimate?.blocked_reason;
  const blocked = blockedKey
    ? blockedKey === "paid_calls_off" ||
      blockedKey === "cost_unbounded" ||
      blockedKey === "monthly_cap_reached"
      ? t(`controls.blocked.${blockedKey}`)
      : t(`accuracy.run.blocked.${blockedKey}`)
    : null;
  let body;
  if (accuracy.isError)
    body = (
      <ErrorState
        text={t("accuracy.error")}
        onRetry={() => {
          void accuracy.refetch();
        }}
      />
    );
  else if (accuracy.isPending)
    body = (
      <div
        role="status"
        aria-busy="true"
        className="grid grid-cols-1 gap-3 md:grid-cols-2"
        data-testid="accuracy-loading"
      >
        <span className="sr-only">{t("state.loading")}</span>
        {[0, 1, 2, 3].map((key) => (
          <Skeleton key={key} className="h-28 w-full rounded-card" />
        ))}
      </div>
    );
  else body = <AccuracyContent data={accuracy.data} />;
  return (
    <div className="mx-auto flex w-full max-w-[1180px] flex-col gap-[18px]">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h1 className="text-[28px] font-extrabold">{t("accuracy.title")}</h1>
        <div className="flex flex-col items-end gap-1">
          {isAdmin ? (
            <Button
              type="button"
              ref={runButton}
              variant="pill"
              className="h-10 px-5"
              disabled={!readyIndex}
              title={!readyIndex ? t("accuracy.run.addFiles") : undefined}
              onClick={() => {
                setOpen(true);
                latestSet.current = null;
                setSelectedSet(null);
                setEstimate(null);
                setNotice(null);
              }}
            >
              {t("accuracy.run.button")}
            </Button>
          ) : me.isPending ? null : (
            <p className="text-xs text-muted-foreground">{t("accuracy.run.adminOnly")}</p>
          )}
          {headerNotice ? (
            <p role="status" aria-live="polite" className="text-xs text-muted-foreground">
              {headerNotice}
            </p>
          ) : null}
        </div>
      </div>
      {body}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent
          closeLabel={t("accuracy.run.close")}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            runButton.current?.focus();
          }}
        >
          <DialogTitle>{t("accuracy.run.title")}</DialogTitle>
          <DialogDescription>{t("accuracy.run.description")}</DialogDescription>
          {testSets.isPending ? (
            <p role="status">{t("state.loading")}</p>
          ) : testSets.isError ? (
            <p role="alert">{t("accuracy.run.failed")}</p>
          ) : testSets.data.length === 0 ? (
            <p>{t("accuracy.run.empty")}</p>
          ) : (
            <fieldset className="flex flex-col gap-2">
              <legend className="sr-only">{t("accuracy.run.chooseSet")}</legend>
              {testSets.data.map((set) => (
                <label
                  key={set.dataset_id}
                  className="flex cursor-pointer items-start gap-2 rounded-lg border p-3"
                >
                  <input
                    type="radio"
                    name="test-set"
                    checked={selectedSet?.dataset_id === set.dataset_id}
                    onChange={() => void requestEstimate(set)}
                  />
                  <span>
                    <bdi>{set.description || set.dataset_id}</bdi>{" "}
                    <span className="text-muted-foreground">
                      {t("accuracy.run.questions", { n: set.n_questions })}
                    </span>
                  </span>
                </label>
              ))}
            </fieldset>
          )}
          {selectedSet &&
            (estimateError ? (
              <p role="alert">{t("accuracy.run.estimateFailed")}</p>
            ) : estimate ? (
              <div>
                <p>
                  {t("accuracy.run.cost", {
                    cost: formatCost(costLabel(estimate.total_max_usd), t, { upTo: true }),
                  })}
                </p>
                <p className="text-xs text-muted-foreground">
                  {t("accuracy.run.searchType", {
                    type: techniqueName(estimate.technique_id, "", t),
                    sep: SEP,
                  })}
                </p>
                <p className="text-xs text-muted-foreground">{t("accuracy.run.answersNote")}</p>
                {blocked ? (
                  <p role="alert" className="mt-2 text-warning-foreground">
                    {blocked}
                  </p>
                ) : null}
              </div>
            ) : (
              <p role="status">{t("state.loading")}</p>
            ))}
          {notice ? <p role="status">{notice}</p> : null}
          <DialogFooter>
            {testSets.data?.length === 0 ? (
              <Button type="button" variant="outline" onClick={() => setOpen(false)}>
                {t("accuracy.run.close")}
              </Button>
            ) : testSets.data ? (
              <>
                <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
                  {t("accuracy.run.cancel")}
                </Button>
                <Button
                  type="button"
                  variant="pill"
                  className="h-11 px-5"
                  disabled={!estimate || !!blocked || starting}
                  onClick={() => void confirmTest()}
                >
                  {t("accuracy.run.start")}
                </Button>
              </>
            ) : null}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
