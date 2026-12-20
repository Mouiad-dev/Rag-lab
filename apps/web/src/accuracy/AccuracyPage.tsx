import { AlertCircleIcon } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import { useAccuracy, type AccuracyOverview } from "./accuracyApi.ts";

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

function techniqueName(id: string, label: string, t: (key: string) => string) {
  const key: Record<string, string> = { R02: "meaning", R03: "words", R06: "both" };
  return key[id] ? t(`accuracy.technique.${key[id]}`) : label || id;
}

function AccuracyContent({ data }: { data: AccuracyOverview }) {
  const { t, i18n } = useTranslation();
  const [selectedId, setSelectedId] = useState<string | null>(null);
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
        dataset: latest.dataset_id,
        n: selected?.n_cases ?? 0,
        sep: SEP,
        speed: t("accuracy.speedUnknown"),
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
  const lines = coords.flatMap((point, index) =>
    point.y === null
      ? []
      : [
          <circle
            key={`dot-${index}`}
            cx={point.x}
            cy={point.y}
            r="2.6"
            className="fill-chart-1"
          />,
        ],
  );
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
                  ? t("accuracy.searchOnly")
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
                  ? t("accuracy.searchOnly")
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
                  ? t("accuracy.searchOnly")
                  : t("accuracy.answers.abstention.sub")
              }
              detail={t("accuracy.answers.abstention.detail")}
            />
          </div>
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
          ) : usablePoints.length < 2 ? (
            <p className="mt-5 text-sm text-muted-foreground">{t("accuracy.trend.hint")}</p>
          ) : (
            <div className="relative mt-3 h-28" dir="ltr">
              <svg
                aria-hidden="true"
                className="absolute inset-0 size-full overflow-visible"
                viewBox="0 0 100 100"
                preserveAspectRatio="none"
              >
                <line x1="0" x2="100" y1="96" y2="96" className="stroke-border" />
                {segments}
                {lines}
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
      <section className="overflow-x-auto rounded-card bg-card">
        <h2 className="px-[18px] pt-3 text-base font-extrabold">
          {t("accuracy.review.title", { n: review.length })}
        </h2>
        {review.length === 0 ? (
          <p className="px-[18px] py-3 text-sm">{t("accuracy.review.empty")}</p>
        ) : (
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
                  <th scope="row" dir="ltr" className="px-3.5 py-2.5 text-start font-semibold">
                    {row.case_id}
                  </th>
                  <td className="px-3.5 py-2.5">
                    <span
                      className={cn(
                        "rounded-full px-2.5 py-1 text-xs font-bold",
                        row.verdict === "found_late"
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
        )}
      </section>
      <p className="text-xs text-muted-foreground">{t("accuracy.judgeNote")}</p>
    </>
  );
}

export default function AccuracyPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const accuracy = useAccuracy(client, PROJECT_ID);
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
        <div aria-hidden="true" />
      </div>
      {body}
    </div>
  );
}
