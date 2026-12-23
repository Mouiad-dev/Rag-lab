import { useState, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import { formatSpent } from "./money.ts";

// Design note: time runs left to right in both languages, so the chart box is always
// dir="ltr" (ArrowLeft = the day before, ArrowRight = the day after, also in Arabic).
// Bar heights come from Number(costUsd) for drawing only. Every shown amount comes from
// the decimal string. A day with unknown cost keeps a bar from its known cost only and
// gets a dashed outline so it never looks like an exact value.

export interface ChartDay {
  day: string;
  costUsd: string;
  questions: number;
  unknownCost: number;
}

const HEIGHT = 150;
const SLOT = 20;
const GAP = 2;

function amount(usd: string): number {
  const n = Number(usd);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

function utcToday(): string {
  return new Date().toISOString().slice(0, 10);
}

/** `today` (UTC, YYYY-MM-DD) decides whether the last day is labelled "Today". */
export function DailyCostChart({ days, today }: { days: ChartDay[]; today?: string }) {
  const { t, i18n } = useTranslation();
  const [asTable, setAsTable] = useState(false);
  const [picked, setPicked] = useState<number | null>(null);
  const last = days.length - 1;
  const active = picked !== null && picked <= last ? picked : last;

  const fmt = new Intl.DateTimeFormat(i18n.resolvedLanguage, {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });
  const dateOf = (d: string) => fmt.format(new Date(`${d}T00:00:00Z`));

  const max = days.reduce((m, d) => Math.max(m, amount(d.costUsd)), 0);
  const maxDay = days.find((d) => amount(d.costUsd) === max);
  const topLabel = max > 0 && maxDay !== undefined ? formatSpent(maxDay.costUsd) : null;

  const current = days[active];
  let tip = "";
  if (current !== undefined) {
    const sep = t("cost.chart.sep");
    const cost =
      current.unknownCost > 0
        ? t("cost.chart.knownCost", { cost: formatSpent(current.costUsd) })
        : formatSpent(current.costUsd);
    tip = `${dateOf(current.day)}: ${cost}${sep}${t("cost.chart.questions", { n: current.questions })}`;
    if (current.unknownCost > 0) {
      tip += `${sep}${t("cost.chart.unknown", { u: current.unknownCost })}`;
    }
  }

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    let next: number;
    if (e.key === "ArrowLeft") next = Math.max(0, active - 1);
    else if (e.key === "ArrowRight") next = Math.min(last, active + 1);
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = last;
    else return;
    e.preventDefault();
    setPicked(next);
  }

  const first = days[0];
  const title = t("cost.chart.title");

  return (
    <section className="rounded-card bg-card px-[18px] py-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-base font-extrabold">{title}</h3>
        <p aria-live="polite" className="text-sm text-muted-foreground">
          {tip}
        </p>
      </div>
      <button
        type="button"
        aria-pressed={asTable}
        onClick={() => {
          setAsTable((v) => !v);
        }}
        className="mt-3 inline-flex min-h-11 items-center rounded-full bg-muted px-4 text-sm font-semibold outline-none focus-visible:ring-3 focus-visible:ring-ring/50 aria-pressed:bg-primary aria-pressed:text-primary-foreground"
      >
        {asTable ? t("cost.chart.showChart") : t("cost.chart.showTable")}
      </button>

      {asTable ? (
        <table className="mt-3 w-full text-sm">
          <caption className="sr-only">{title}</caption>
          <thead>
            <tr className="text-start text-xs text-muted-foreground">
              <th scope="col" className="py-1.5 text-start font-semibold">
                {t("cost.chart.colDay")}
              </th>
              <th scope="col" className="py-1.5 text-start font-semibold">
                {t("cost.chart.colCost")}
              </th>
              <th scope="col" className="py-1.5 text-start font-semibold">
                {t("cost.chart.colQuestions")}
              </th>
              <th scope="col" className="py-1.5 text-start font-semibold">
                {t("cost.chart.colUnknown")}
              </th>
            </tr>
          </thead>
          <tbody>
            {days.map((d) => (
              <tr key={d.day} className="border-t border-border">
                <th scope="row" className="py-1.5 text-start font-normal">
                  {dateOf(d.day)}
                </th>
                <td className="py-1.5">{formatSpent(d.costUsd)}</td>
                <td className="py-1.5">{d.questions}</td>
                <td className="py-1.5">{d.unknownCost}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="mt-3">
          {first !== undefined && current !== undefined ? (
            <p className="sr-only">
              {t("cost.chart.summary", {
                first: dateOf(first.day),
                last: dateOf(days[last]?.day ?? first.day),
                n: days.length,
              })}
            </p>
          ) : null}
          <div
            dir="ltr"
            tabIndex={0}
            role="group"
            aria-label={t("cost.chart.aria")}
            data-testid="daily-cost-chart"
            onKeyDown={onKeyDown}
            className="flex gap-2 rounded-md outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            <div
              className="flex shrink-0 flex-col justify-between text-xs text-muted-foreground"
              style={{ height: HEIGHT }}
            >
              <span>{topLabel ?? ""}</span>
              <span>{formatSpent("0")}</span>
            </div>
            <div className="min-w-0 flex-1">
              <svg
                aria-hidden="true"
                width="100%"
                height={HEIGHT}
                viewBox={`0 0 ${String(Math.max(days.length, 1) * SLOT)} ${String(HEIGHT)}`}
                preserveAspectRatio="none"
                className="block"
              >
                <line
                  x1="0"
                  x2={days.length * SLOT}
                  y1="0.5"
                  y2="0.5"
                  className="stroke-border"
                  vectorEffect="non-scaling-stroke"
                />
                <line
                  x1="0"
                  x2={days.length * SLOT}
                  y1={HEIGHT - 0.5}
                  y2={HEIGHT - 0.5}
                  className="stroke-border"
                  vectorEffect="non-scaling-stroke"
                />
                {days.map((d, i) => {
                  const a = amount(d.costUsd);
                  const h = a > 0 && max > 0 ? Math.max(2, (a / max) * HEIGHT) : 0;
                  const x = i * SLOT + GAP / 2;
                  const w = SLOT - GAP;
                  const r = Math.min(4, w / 2, h);
                  return (
                    <g
                      key={d.day}
                      data-testid="day-slot"
                      onMouseEnter={() => {
                        setPicked(i);
                      }}
                    >
                      <rect x={i * SLOT} y={0} width={SLOT} height={HEIGHT} fill="transparent" />
                      {i === active && h === 0 ? (
                        <rect
                          data-testid="active-mark"
                          x={i * SLOT}
                          y={0}
                          width={SLOT}
                          height={HEIGHT}
                          className="fill-muted"
                          opacity={0.6}
                        />
                      ) : null}
                      {d.unknownCost > 0 ? (
                        <rect
                          data-testid="unknown-mark"
                          x={x}
                          y={1}
                          width={w}
                          height={HEIGHT - 2}
                          fill="none"
                          strokeDasharray="3 3"
                          className="stroke-muted-foreground"
                          vectorEffect="non-scaling-stroke"
                        />
                      ) : null}
                      {h > 0 ? (
                        <path
                          data-testid="bar"
                          d={`M${String(x)} ${String(HEIGHT)}V${String(HEIGHT - h + r)}Q${String(x)} ${String(HEIGHT - h)} ${String(x + r)} ${String(HEIGHT - h)}H${String(x + w - r)}Q${String(x + w)} ${String(HEIGHT - h)} ${String(x + w)} ${String(HEIGHT - h + r)}V${String(HEIGHT)}Z`}
                          className={cn(i === active ? "fill-primary-hover" : "fill-chart-1")}
                        />
                      ) : null}
                    </g>
                  );
                })}
              </svg>
              <div className="mt-1 flex justify-between text-xs text-muted-foreground">
                <span>{first !== undefined ? dateOf(first.day) : ""}</span>
                <span>
                  {days[last]?.day === (today ?? utcToday())
                    ? t("cost.chart.today")
                    : dateOf(days[last]?.day ?? "1970-01-01")}
                </span>
              </div>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
