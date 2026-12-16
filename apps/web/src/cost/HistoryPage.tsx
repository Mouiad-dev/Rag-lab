import { Link } from "@tanstack/react-router";
import { AlertCircleIcon } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import type { ApiClient } from "../api/client.ts";
import { useMe } from "../components/useMe.ts";
import { PROJECT_ID } from "../config.ts";
import { useUsageRuns, useUsageSummary, type UsageSummary, type Who } from "./costApi.ts";
import { DailyCostChart } from "./DailyCostChart.tsx";
import { costLabel, formatCost, formatSpent } from "./money.ts";

// Design note: every number comes from the usage endpoints. Money stays a decimal string.
// The progress width is the server's integer percent; nothing is divided on the client.
// Question previews are untrusted text and are rendered as plain text only.

const MIDDLE_DOT = "\u00b7";
const MAX_WIDTH = "max-w-[1120px]";

function Pills<T extends string | number>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (v: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex rounded-full bg-card p-1">
      {options.map((o) => (
        <button
          key={String(o.value)}
          type="button"
          aria-pressed={o.value === value}
          onClick={() => {
            onChange(o.value);
          }}
          className="min-h-9 rounded-full px-4 text-sm font-semibold outline-none focus-visible:ring-3 focus-visible:ring-ring/50 aria-pressed:bg-primary aria-pressed:text-primary-foreground"
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Card({
  label,
  value,
  extra,
  sub,
  children,
}: {
  label: string;
  value: string;
  extra?: string;
  sub: string;
  children?: ReactNode;
}) {
  return (
    <div className="rounded-card bg-card px-[18px] py-3.5">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="text-2xl font-extrabold">
        {value}
        {extra !== undefined ? (
          <span className="ms-1.5 text-sm font-normal text-muted-foreground">{extra}</span>
        ) : null}
      </div>
      {children}
      <div className="min-h-4 text-xs text-muted-foreground">{sub}</div>
    </div>
  );
}

export default function HistoryPage({ client }: { client: ApiClient }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.resolvedLanguage;
  const pf = new Intl.NumberFormat(lang, { maximumFractionDigits: 1 });
  const [days, setDays] = useState<7 | 30>(30);
  const [whoChoice, setWho] = useState<Who>("mine");
  const me = useMe(client);
  const isAdmin = me.data?.roles?.includes("admin") === true;
  const who: Who = isAdmin ? whoChoice : "mine";

  const summary = useUsageSummary(client, PROJECT_ID, { days, who });
  const runs = useUsageRuns(client, PROJECT_ID, { who });

  const sep = t("cost.chart.sep");
  const unknownSuffix = (n: number) => (n > 0 ? `${sep}${t("cost.chart.unknown", { u: n })}` : "");

  const retry = () => {
    void summary.refetch();
    void runs.refetch();
  };

  function renderCards(s: UsageSummary) {
    const { month, today } = s;
    const cap = month.monthly_cap_usd;
    const pct = month.cap_percent;
    const over = cap !== null && pct !== null && pct !== undefined && pct >= 100;
    const monthSub =
      (cap !== null ? t("history.wholeProject") : t("history.noCap")) +
      unknownSuffix(month.unknown_cost);
    const per = s.per_question_usd;
    const ratio = s.estimate_vs_real_percent;
    return (
      <div className="grid grid-cols-2 gap-3.5 md:grid-cols-4">
        <Card
          label={t("history.month")}
          value={formatSpent(cap !== null ? month.cap_spent_usd : month.cost_usd)}
          extra={cap !== null ? t("history.ofCap", { cap: formatSpent(cap) }) : undefined}
          sub={monthSub}
        >
          {cap !== null && pct !== null && pct !== undefined ? (
            <div className="my-1.5">
              <div
                role="progressbar"
                aria-label={t("history.month")}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.min(pct, 100)}
                className={cn("h-2 overflow-hidden rounded-full", over ? "bg-danger" : "bg-muted")}
              >
                <div
                  data-testid="cap-fill"
                  className={cn("h-full rounded-full", over ? "bg-destructive" : "bg-chart-1")}
                  style={{ width: `${String(Math.min(pct, 100))}%` }}
                />
              </div>
              {over ? (
                <p className="mt-1 text-xs font-bold text-danger-foreground">
                  {t("history.limitReached")}
                </p>
              ) : null}
            </div>
          ) : null}
        </Card>
        <Card
          label={t("cost.chart.today")}
          value={formatSpent(today.cost_usd)}
          sub={`${t("cost.chart.questions", { n: today.questions })}${unknownSuffix(today.unknown_cost)}`}
        />
        <Card
          label={t("history.perQuestion")}
          value={per !== null ? formatSpent(per) : t("history.noQuestions")}
          sub={t("history.average")}
        />
        <Card
          label={t("history.estVsReal")}
          value={
            ratio !== null && ratio !== undefined ? `${pf.format(ratio)}%` : t("history.notEnough")
          }
          sub={t("history.ratioSub")}
        />
      </div>
    );
  }

  function renderRuns() {
    if (runs.isError) return <ErrorLine text={t("flow.how.error")} onRetry={retry} />;
    if (runs.isPending) return <Skeleton className="h-24 w-full" />;
    const items = runs.data.pages.flatMap((p) => p.items);
    if (items.length === 0) {
      return <p className="px-[18px] pb-4 text-sm">{t("history.noQuestions")}</p>;
    }
    const th = "px-3.5 py-2.5 text-start text-xs font-bold text-muted-foreground";
    const td = "px-3.5 py-2.5 align-top";
    const num = "px-3.5 py-2.5 text-end align-top tabular-nums";
    const now = new Date();
    const timeOf = (iso: string) => {
      const d = new Date(iso);
      const sameDay = d.toDateString() === now.toDateString();
      return new Intl.DateTimeFormat(
        lang,
        sameDay ? { timeStyle: "short" } : { dateStyle: "medium", timeStyle: "short" },
      ).format(d);
    };
    return (
      <>
        <table className="w-full min-w-[760px] border-collapse text-sm">
          <caption className="sr-only">{t("history.recent")}</caption>
          <thead>
            <tr>
              <th scope="col" className={th}>
                {t("history.colTime")}
              </th>
              <th scope="col" className={th}>
                {t("history.colQuestion")}
              </th>
              {who === "all" ? (
                <th scope="col" className={th}>
                  {t("history.colPerson")}
                </th>
              ) : null}
              <th scope="col" className={cn(th, "text-end")}>
                {t("cost.page.colBefore")}
              </th>
              <th scope="col" className={cn(th, "text-end")}>
                {t("cost.page.colAfter")}
              </th>
              <th scope="col" className={th}>
                {t("history.colModel")}
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map((r) => (
              <tr key={r.run_id} className="border-t border-border">
                <td className={cn(td, "whitespace-nowrap")}>{timeOf(r.created_at)}</td>
                <th scope="row" dir="auto" className={cn(td, "text-start font-normal")}>
                  <Link
                    to="/cost"
                    search={{ run: r.run_id }}
                    className="text-primary underline underline-offset-4"
                  >
                    {r.question}
                  </Link>
                </th>
                {who === "all" ? <td className={td}>{r.actor}</td> : null}
                <td className={num}>
                  {formatCost(costLabel(r.estimated_max_usd), t, { upTo: true })}
                </td>
                <td className={num}>{formatCost(costLabel(r.cost_usd), t)}</td>
                <td className={td}>
                  {r.model_profile_id !== null ? (
                    <span dir="ltr">
                      {r.local === true
                        ? t("cost.page.modelLocal", { model: r.model_profile_id })
                        : r.model_profile_id}
                    </span>
                  ) : (
                    MIDDLE_DOT
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {runs.hasNextPage ? (
          <div className="px-[18px] py-3">
            <button
              type="button"
              disabled={runs.isFetchingNextPage}
              onClick={() => {
                void runs.fetchNextPage();
              }}
              className="min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-primary-foreground outline-none hover:bg-primary-hover focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50"
            >
              {t("history.showMore")}
            </button>
          </div>
        ) : null}
      </>
    );
  }

  let top;
  if (summary.isError) {
    top = <ErrorLine text={t("flow.how.error")} onRetry={retry} />;
  } else if (summary.isPending) {
    top = (
      <div
        role="status"
        aria-busy="true"
        className="grid grid-cols-2 gap-3.5 md:grid-cols-4"
        data-testid="history-loading"
      >
        <span className="sr-only">{t("state.loading")}</span>
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-28 w-full rounded-card" />
        ))}
      </div>
    );
  } else {
    top = (
      <>
        {renderCards(summary.data)}
        <DailyCostChart
          days={summary.data.daily.map((d) => ({
            day: d.day,
            costUsd: d.cost_usd,
            questions: d.questions,
            unknownCost: d.unknown_cost,
          }))}
        />
      </>
    );
  }

  return (
    <div className={cn("mx-auto flex w-full flex-col gap-[18px]", MAX_WIDTH)}>
      <div className="flex flex-col gap-1">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-[28px] font-extrabold">{t("history.title")}</h1>
          <div className="flex flex-wrap items-center gap-2">
            <Pills
              label={t("history.range")}
              value={days}
              options={[
                { value: 7, label: t("history.days7") },
                { value: 30, label: t("history.days30") },
              ]}
              onChange={setDays}
            />
            {isAdmin ? (
              <Pills
                label={t("history.whose")}
                value={who}
                options={[
                  { value: "mine", label: t("history.onlyMe") },
                  { value: "all", label: t("history.everyone") },
                ]}
                onChange={setWho}
              />
            ) : null}
          </div>
        </div>
        <p className="text-xs text-muted-foreground">{t("history.utc")}</p>
      </div>
      {top}
      <section className="overflow-x-auto rounded-[18px] bg-card">
        <h2 className="px-[18px] pt-4 pb-2 text-base font-extrabold">{t("history.recent")}</h2>
        {renderRuns()}
      </section>
    </div>
  );
}

function ErrorLine({ text, onRetry }: { text: string; onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 px-[18px] py-3 text-destructive">
      <AlertCircleIcon aria-hidden="true" className="size-4 shrink-0" />
      <p>{text}</p>
      <button
        type="button"
        onClick={onRetry}
        className="min-h-11 rounded-full bg-muted px-4 text-sm font-semibold text-foreground outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        {t("history.retry")}
      </button>
    </div>
  );
}
