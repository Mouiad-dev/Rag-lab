import { LockIcon } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { cn } from "@/lib/utils";
import { MONEY_RE, type ControlItem, type ControlValue } from "./controlsApi.ts";

// Design note: choices and limits come from the API. Money stays a decimal string and is only
// compared as text. A control that only matters in tests or at the next index run says so.

/** Compare two non-negative decimal strings without floats. */
export function decimalGreater(a: string, b: string): boolean {
  const [ai = "0", af = ""] = a.split(".");
  const [bi = "0", bf = ""] = b.split(".");
  const ni = ai.replace(/^0+(?=\d)/, "");
  const nj = bi.replace(/^0+(?=\d)/, "");
  if (ni.length !== nj.length) return ni.length > nj.length;
  if (ni !== nj) return ni > nj;
  const len = Math.max(af.length, bf.length);
  return af.padEnd(len, "0") > bf.padEnd(len, "0");
}

function choiceLabel(t: TFunction, id: string, choice: string): string {
  switch (id) {
    case "sources_to_read":
      return choice;
    case "max_wait":
      return choice === "120"
        ? t("controls.choice.max_wait.120")
        : t("controls.seconds", { n: choice });
    case "piece_size":
      return `${t(`controls.choice.piece_size.${choice}`, { defaultValue: "" })} ${t("controls.chars", { n: choice })}`.trim();
    case "piece_overlap":
      return choice === "0"
        ? t("controls.choice.piece_overlap.0")
        : t("controls.chars", { n: choice });
    default:
      return t(`controls.choice.${id}.${choice}`, { defaultValue: choice });
  }
}

const SWITCH_TRACK =
  "relative inline-block h-6 w-11 shrink-0 rounded-full bg-border outline-none transition-colors focus-visible:ring-3 focus-visible:ring-ring/50 aria-checked:bg-primary disabled:opacity-50";

export interface ControlRowProps {
  item: ControlItem;
  error: string | null;
  onSet: (value: ControlValue) => void;
  projectMode?: boolean;
  onLock?: (locked: boolean) => void;
  onUseProject?: () => void;
}

export default function ControlRow({
  item,
  error,
  onSet,
  projectMode = false,
  onLock,
  onUseProject,
}: ControlRowProps) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<string | null>(null);
  const [badMoney, setBadMoney] = useState(false);
  const label = t(`controls.item.${item.id}.label`);
  const effect = t(`controls.item.${item.id}.effect`);
  const adminOnly = item.project_only && !item.can_change && !item.locked;
  const disabled = projectMode ? false : item.locked || !item.can_change;
  const value = projectMode ? (item.project_value ?? item.default) : item.value;
  const unsetChoice =
    item.kind === "choice" &&
    value === null &&
    item.runtime_value !== null &&
    item.runtime_value !== undefined;

  function saveMoney() {
    if (draft === null) return;
    const text = draft.trim();
    if (text === value) {
      setDraft(null);
      setBadMoney(false);
      return;
    }
    if (!MONEY_RE.test(text) || (item.max_usd != null && decimalGreater(text, item.max_usd))) {
      setBadMoney(true);
      return;
    }
    setBadMoney(false);
    setDraft(null);
    onSet(text);
  }

  const shown = draft ?? (typeof value === "string" ? value : "");
  const message = badMoney ? t("controls.error.invalid_control_value") : error;
  const hints: string[] = [];
  if (item.applies === "tests_only") hints.push(t("controls.hint.tests_only"));
  if (item.applies === "next_index") hints.push(t("controls.hint.next_index"));
  if (unsetChoice) hints.push(t("controls.hint.now", { value: item.runtime_value }));
  if (adminOnly) hints.push(t("controls.hint.admin_only"));

  return (
    <div
      data-testid={`control-row-${item.id}`}
      className="flex flex-wrap items-center justify-between gap-3 border-t border-border py-2.5 first:border-t-0"
    >
      <div className="min-w-0 grow basis-36 text-start">
        <div className="text-sm font-bold">{label}</div>
        <div className="text-xs text-muted-foreground">{effect}</div>
        {item.locked ? (
          <div className="mt-0.5 flex items-center gap-1 text-xs font-semibold">
            <LockIcon aria-hidden="true" className="size-3" />
            <span>{t("controls.hint.locked")}</span>
          </div>
        ) : null}
        {hints.map((h) => (
          <div key={h} className="mt-0.5 text-xs text-muted-foreground/80">
            {h}
          </div>
        ))}
        <div className="flex flex-wrap gap-x-3">
          {projectMode && onLock ? (
            <button
              type="button"
              aria-pressed={item.locked}
              aria-label={t("controls.lock")}
              onClick={() => onLock(!item.locked)}
              className="mt-1 text-xs font-semibold text-primary underline underline-offset-2"
            >
              {t(item.locked ? "controls.unlock" : "controls.lock")}
            </button>
          ) : null}
          {item.user_value !== null && !item.locked && onUseProject ? (
            <button
              type="button"
              onClick={onUseProject}
              className="mt-1 text-xs font-semibold text-primary underline underline-offset-2"
            >
              {t("controls.use_project")}
            </button>
          ) : null}
        </div>
      </div>
      {item.kind === "switch" ? (
        <button
          type="button"
          role="switch"
          aria-checked={value === true}
          aria-label={label}
          disabled={disabled}
          onClick={() => onSet(value !== true)}
          className={SWITCH_TRACK}
        >
          <span
            aria-hidden="true"
            className={cn(
              "absolute top-0.5 size-5 rounded-full bg-white shadow transition-all",
              value === true ? "start-[22px]" : "start-0.5",
            )}
          />
        </button>
      ) : null}
      {item.kind === "choice" ? (
        <div role="group" aria-label={label} className="flex gap-1 rounded-full bg-muted p-[3px]">
          {item.choices.map((c) => (
            <button
              key={c}
              type="button"
              aria-pressed={value === c}
              disabled={disabled}
              onClick={() => value !== c && onSet(c)}
              className="min-h-8 rounded-full px-3 text-sm font-semibold outline-none focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50 aria-pressed:bg-primary aria-pressed:text-primary-foreground"
            >
              {choiceLabel(t, item.id, c)}
            </button>
          ))}
        </div>
      ) : null}
      {item.kind === "money" ? (
        <div dir="ltr" className="flex items-center gap-1 text-sm">
          <span aria-hidden="true">$</span>
          <input
            type="text"
            inputMode="decimal"
            dir="ltr"
            aria-label={label}
            aria-invalid={message !== null}
            disabled={disabled}
            value={shown}
            onChange={(e) => {
              setDraft(e.target.value);
              setBadMoney(false);
            }}
            onBlur={saveMoney}
            onKeyDown={(e) => {
              if (e.key === "Enter") saveMoney();
            }}
            className="h-8 w-24 rounded-lg border border-border bg-background px-2 text-end outline-none focus-visible:ring-3 focus-visible:ring-ring/50 aria-invalid:border-destructive disabled:opacity-50"
          />
        </div>
      ) : null}
      {message !== null ? (
        <p role="alert" className="basis-full text-xs font-semibold text-danger-foreground">
          {message}
        </p>
      ) : null}
    </div>
  );
}
