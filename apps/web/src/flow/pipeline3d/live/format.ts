import type { LiveStep } from "./steps.ts";

/** Short form for the labels in the scene (12K), full form for the panel (12,345). */
export function formatStep(
  { value, total, share }: LiveStep,
  lang: string | undefined,
  short: boolean,
): string | null {
  if (value === null) return null;
  if (share) {
    return new Intl.NumberFormat(lang, { style: "percent", maximumFractionDigits: 0 }).format(
      value,
    );
  }
  const nf = new Intl.NumberFormat(
    lang,
    short ? { notation: "compact", maximumFractionDigits: 1 } : {},
  );
  return total === null ? nf.format(value) : `${nf.format(value)}/${nf.format(total)}`;
}

/** 0.004 s must not read as 0.0 s, so short times are shown in milliseconds. */
export function formatMs(ms: number, lang: string | undefined): string {
  return ms < 1000
    ? new Intl.NumberFormat(lang, { style: "unit", unit: "millisecond" }).format(ms)
    : new Intl.NumberFormat(lang, {
        style: "unit",
        unit: "second",
        maximumFractionDigits: 1,
      }).format(ms / 1000);
}
