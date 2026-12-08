import type { TFunction } from "i18next";

/** Locale number formatting. Missing values read "not recorded". */
export function formatCount(
  value: number | undefined | null,
  locale: string,
  t: TFunction,
): string {
  if (value === undefined || value === null || !Number.isFinite(value)) {
    return t("inspector.not_recorded");
  }
  return new Intl.NumberFormat(locale).format(value);
}

/** The cost string comes from the API and is shown verbatim: no arithmetic, no rounding. */
export function formatCost(cost: string | null | undefined, t: TFunction): string {
  if (cost === undefined || cost === null) return t("inspector.not_recorded");
  return t("inspector.cost_value", { cost });
}

export function formatLatency(
  latency:
    { ms: number; source: "browser_round_trip" | "event_timestamps"; ttftMs?: number } | undefined,
  locale: string,
  t: TFunction,
): string {
  if (latency === undefined || !Number.isFinite(latency.ms)) return t("inspector.not_recorded");
  const nf = new Intl.NumberFormat(locale);
  const base = t("inspector.latency_value", {
    ms: nf.format(latency.ms),
    source: t(`inspector.latency_source.${latency.source}`),
  });
  if (latency.ttftMs === undefined || !Number.isFinite(latency.ttftMs)) return base;
  return `${base}; ${t("inspector.ttft_value", { ms: nf.format(latency.ttftMs) })}`;
}
