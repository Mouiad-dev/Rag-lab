import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import type { ApiClient } from "../api/client.ts";
import { STAGE_TO_STOP, STOP_ORDER, type StopId } from "../ask/stops.ts";
import { LoadingState } from "../components/states.tsx";
import { PROJECT_ID } from "../config.ts";
import { ErrorLine } from "./ErrorLine.tsx";
import { costLabel, formatCost } from "./money.ts";
import { useUsageRuns, type UsageRunDetail } from "./costApi.ts";

// Design note: the page shows only what the usage API returned. No mockup numbers are
// kept here, and there is no "with an online model it would be" line, because that
// would be a guess. Money stays a decimal string; nothing is added on the client.

const MIDDLE_DOT = "\u00b7";

type Step = UsageRunDetail["steps"][number];

interface Row {
  key: string;
  stop: StopId | "other";
  step: Step;
}

function buildRows(steps: Step[]): Row[] {
  const rows: Row[] = [];
  const order: (StopId | "other")[] = [...STOP_ORDER, "other"];
  for (const stop of order) {
    steps.forEach((step, i) => {
      const own = step.step === "other" ? "other" : STAGE_TO_STOP[step.step];
      if (own === stop) rows.push({ key: `${stop}-${String(i)}`, stop, step });
    });
  }
  return rows;
}

function Card({
  label,
  value,
  sub,
  highlight,
}: {
  label: string;
  value: string;
  sub: string;
  highlight?: boolean;
}) {
  return (
    <div
      className={cn(
        "rounded-card bg-card px-[18px] py-3.5",
        highlight === true && "ring-2 ring-inset ring-primary/40",
      )}
    >
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className={cn("text-2xl font-extrabold", highlight === true && "text-primary")}>
        {value}
      </div>
      <div className="min-h-4 text-xs text-muted-foreground">{sub}</div>
    </div>
  );
}

function Box({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2 rounded-[18px] bg-card px-[22px] py-[18px]">
      <h2 className="text-base font-extrabold">{title}</h2>
      {children}
    </section>
  );
}

export default function CostPage({
  client,
  runId,
}: {
  client: ApiClient;
  runId: string | undefined;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.resolvedLanguage;
  const nf = new Intl.NumberFormat(lang);
  const pf = new Intl.NumberFormat(lang, { maximumFractionDigits: 1 });

  const latest = useUsageRuns(
    client,
    PROJECT_ID,
    { who: "mine", limit: 1 },
    { enabled: runId === undefined },
  );
  const latestId = latest.data?.pages[0]?.items[0]?.run_id;
  const id = runId ?? latestId ?? null;

  const run = useQuery({
    queryKey: ["cost-page-run", PROJECT_ID, id],
    enabled: id !== null,
    queryFn: async (): Promise<UsageRunDetail | null> => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/usage/runs/{run_id}",
        { params: { path: { project_id: PROJECT_ID, run_id: id ?? "" } } },
      );
      if (response.status === 404) return null;
      if (error || !data) throw new Error("usage_run_request_failed");
      return data;
    },
  });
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
  const settings = useQuery({
    queryKey: ["how-it-works", "providers", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/settings/providers", {
        params: { path: { project_id: PROJECT_ID } },
      });
      if (error || !data) throw new Error("settings_request_failed");
      return data;
    },
  });

  const retry = () => {
    if (latest.isError) void latest.refetch();
    if (run.isError) void run.refetch();
  };

  // A loaded run uses its question as the h1; every other state uses the page title.
  let title: ReactNode = <h1 className="text-[28px] font-extrabold">{t("cost.page.title")}</h1>;
  let body;
  if ((runId === undefined && latest.isError) || run.isError) {
    body = (
      <div className="rounded-card bg-card">
        <ErrorLine text={t("flow.how.error")} onRetry={retry} />
      </div>
    );
  } else if (runId === undefined && latest.isPending) {
    body = <LoadingState />;
  } else if (runId === undefined && latestId === undefined) {
    body = (
      <div className="rounded-card bg-card px-[18px] py-3.5">
        <p>
          {t("cost.page.empty")}{" "}
          <Link to="/" className="text-primary underline underline-offset-4">
            {t("cost.page.askLink")}
          </Link>
        </p>
      </div>
    );
  } else if (run.isPending) {
    body = <LoadingState />;
  } else if (run.data === null) {
    body = (
      <div className="rounded-card bg-card px-[18px] py-3.5">
        <p>{t("cost.page.notFound")}</p>
      </div>
    );
  } else {
    title = null;
    body = renderRun(run.data);
  }

  function renderRun(r: UsageRunDetail) {
    const rows = buildRows(r.steps);
    const paidRows = rows.filter((x) => x.step.local === false);
    const tokenRows = paidRows.length > 0 ? paidRows : rows;
    const sum = (list: Row[], k: "input_tokens" | "output_tokens") =>
      list.reduce((a, x) => a + x.step[k], 0);
    const real = costLabel(r.cost_usd);
    const saved = r.saved_percent;
    let realSub = "";
    if (saved !== null && saved !== undefined) {
      realSub =
        saved >= 0
          ? t("cost.page.saved", { n: pf.format(saved) })
          : t("cost.page.overspent", { n: pf.format(-saved) });
    } else if (real.kind === "free") {
      realSub = t("cost.page.allLocal");
    } else if (real.kind === "unknown") {
      realSub = t("cost.page.noPrice");
    }
    const time = new Intl.DateTimeFormat(lang, { dateStyle: "medium", timeStyle: "short" }).format(
      new Date(r.created_at),
    );

    const stopName = (stop: StopId | "other") =>
      stop === "other" ? t("cost.page.other") : t(`ask.stop.${stop}`);

    const modelCell = (row: Row) => {
      const { step, stop } = row;
      if (step.model_profile_id !== null) {
        return (
          <span dir="ltr" className="font-bold text-primary">
            {step.local === true
              ? t("cost.page.modelLocal", { model: step.model_profile_id })
              : step.model_profile_id}
          </span>
        );
      }
      if (stop === "search") {
        return (
          <span>
            {t("cost.page.searchFiles")}{" "}
            <span dir="ltr" className="text-muted-foreground">
              {r.technique_id}
            </span>
          </span>
        );
      }
      if (stop === "pick") return <span>{t("cost.page.keepBest")}</span>;
      if (stop === "check") return <span>{t("cost.page.sourcesRequired")}</span>;
      return <span>{MIDDLE_DOT}</span>;
    };

    const th = "px-3.5 py-2.5 text-start text-xs font-bold text-muted-foreground";
    const td = "px-3.5 py-2.5 align-top";
    const num = "px-3.5 py-2.5 text-end align-top tabular-nums";

    return (
      <>
        <div className="flex flex-col gap-1.5">
          <p className="text-sm text-muted-foreground">{t("cost.page.title")}</p>
          <h1 className="text-[28px] font-extrabold">
            <bdi dir="auto">{r.question}</bdi>
          </h1>
          <p className="text-sm text-muted-foreground">{t("cost.page.askedAt", { time })}</p>
        </div>
        <div className="grid grid-cols-2 gap-3.5 md:grid-cols-4">
          <Card
            label={t("cost.page.before")}
            value={formatCost(costLabel(r.estimated_max_usd), t, { upTo: true })}
            sub={t("cost.page.beforeSub")}
          />
          <Card label={t("cost.page.real")} value={formatCost(real, t)} sub={realSub} highlight />
          <Card
            label={t("cost.page.tokens")}
            value={t("cost.page.tokensLine", {
              in: nf.format(sum(tokenRows, "input_tokens")),
              out: nf.format(sum(tokenRows, "output_tokens")),
            })}
            sub={t(paidRows.length > 0 ? "cost.page.tokensOnline" : "cost.page.tokensLocal")}
          />
          <Card
            label={t("cost.page.paid")}
            value={t("cost.page.paidLine", {
              paid: nf.format(paidRows.length),
              total: nf.format(rows.length),
            })}
            sub={rows.every((x) => x.step.local !== null) ? t("cost.page.paidSub") : ""}
          />
        </div>
        {/* Focusable so keyboard users can scroll it on narrow screens. */}
        <div
          role="region"
          aria-label={t("cost.page.title")}
          tabIndex={0}
          className="overflow-x-auto rounded-[18px] bg-card outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          <table className="w-full min-w-[760px] border-collapse text-sm">
            <caption className="sr-only">{t("cost.page.title")}</caption>
            <thead>
              <tr>
                <th scope="col" className={th}>
                  {t("cost.page.colStep")}
                </th>
                <th scope="col" className={th}>
                  {t("cost.page.colModel")}
                </th>
                <th scope="col" className={cn(th, "text-end")}>
                  {t("cost.page.colIn")}
                </th>
                <th scope="col" className={cn(th, "text-end")}>
                  {t("cost.page.colOut")}
                </th>
                <th scope="col" className={cn(th, "text-end")}>
                  {t("cost.page.colBefore")}
                </th>
                <th scope="col" className={cn(th, "text-end")}>
                  {t("cost.page.colAfter")}
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const hasModel = row.step.model_profile_id !== null;
                return (
                  <tr key={row.key} className="border-t border-border">
                    <th scope="row" className={cn(td, "text-start font-bold")}>
                      {stopName(row.stop)}
                    </th>
                    <td className={td}>{modelCell(row)}</td>
                    <td className={num}>
                      {hasModel ? nf.format(row.step.input_tokens) : MIDDLE_DOT}
                    </td>
                    <td className={num}>
                      {hasModel ? nf.format(row.step.output_tokens) : MIDDLE_DOT}
                    </td>
                    <td className={num}>
                      {formatCost(costLabel(row.step.estimated_max_usd), t, { upTo: true })}
                    </td>
                    <td className={num}>{formatCost(costLabel(row.step.cost_usd), t)}</td>
                  </tr>
                );
              })}
            </tbody>
            <tfoot>
              <tr className="border-t-2 border-border font-extrabold">
                <th scope="row" className={cn(td, "text-start")}>
                  {t("cost.page.total")}
                </th>
                <td className={td} />
                <td className={num}>{nf.format(sum(rows, "input_tokens"))}</td>
                <td className={num}>{nf.format(sum(rows, "output_tokens"))}</td>
                <td className={num}>
                  {formatCost(costLabel(r.estimated_max_usd), t, { upTo: true })}
                </td>
                <td className={num}>{formatCost(real, t)}</td>
              </tr>
            </tfoot>
          </table>
        </div>
        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2">
          <Box title={t("cost.page.howCount")}>
            <p className="text-sm leading-relaxed text-muted-foreground">
              {t("cost.page.howCountText")}
            </p>
          </Box>
          <Box title={t("cost.page.prep")}>{renderPrep()}</Box>
        </div>
      </>
    );
  }

  function renderPrep() {
    if (versions.isError || settings.isError) {
      return <p className="text-sm text-destructive">{t("flow.how.error")}</p>;
    }
    if (versions.isPending || settings.isPending) return <LoadingState />;
    const ready = versions.data.find((v) => v.state === "ready");
    if (ready === undefined) return <p className="text-sm">{t("flow.how.notReady")}</p>;
    const embedLocal =
      settings.data.api_models.find(
        (m) => m.provider === ready.embedding_provider && m.model === ready.embedding_model,
      )?.local === true;
    return (
      <>
        <p dir="auto" className="text-sm">
          {t("cost.page.prepLine", {
            files: nf.format(ready.extraction_view_count),
            pieces: nf.format(ready.chunk_count),
            model: ready.embedding_model,
          })}
        </p>
        <p className="text-sm font-bold">
          {t(embedLocal ? "cost.page.prepFree" : "cost.page.prepUnrecorded")}
        </p>
        <Link to="/history" className="text-sm text-primary underline underline-offset-4">
          {t("ask.cost.history")}
        </Link>
      </>
    );
  }

  return (
    <div className="flex w-full flex-col gap-[18px]">
      {title}
      {body}
    </div>
  );
}
