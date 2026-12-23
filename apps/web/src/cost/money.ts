import type { TFunction } from "i18next";
import { isZeroUsd, trimUsd } from "../ask/flowState.ts";
import i18n from "../i18n/index.ts";

export type CostLabel = { kind: "free" } | { kind: "unknown" } | { kind: "value"; usd: string };

type Translate = TFunction;

const LRI = "\u2066";
const PDI = "\u2069";

/** In a right-to-left UI the amount is isolated, so the $ stays on the left of the number. */
function dollars(usd: string): string {
  const value = `$${usd}`;
  return i18n.dir() === "rtl" ? `${LRI}${value}${PDI}` : value;
}

/** Decimal string in, label out. String work only; money never goes through Number(). */
export function costLabel(usd: string | null | undefined): CostLabel {
  if (usd === null || usd === undefined) return { kind: "unknown" };
  if (isZeroUsd(usd)) return { kind: "free" };
  return { kind: "value", usd: trimUsd(usd) };
}

export function formatCost(label: CostLabel, t: Translate, opts: { upTo?: boolean } = {}): string {
  if (label.kind === "free") return t("ask.flow.free");
  if (label.kind === "unknown") return t("ask.flow.unknown");
  const value = dollars(label.usd);
  return opts.upTo === true ? t("ask.cost.upTo", { usd: value }) : value;
}

/** A spent amount: zero shows as $0 (not "Free"); never a guess for a missing value. */
export function formatSpent(usd: string): string {
  return dollars(trimUsd(usd));
}
