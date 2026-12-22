import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { costLabel, formatCost } from "../cost/money.ts";
import { currentStop, displayStatus, type FlowView, type StopStatus } from "./flowState.ts";
import { STOP_ORDER, type StopId } from "./stops.ts";

export type LiveFlowPlacement = "top" | "bottom" | "side";

export interface LiveFlowProps {
  flow: FlowView;
  placement?: LiveFlowPlacement;
  costs?: ReactNode;
  /** Small grey tech words per stop, for example a technique id. */
  hints?: Partial<Record<StopId, string>>;
}

const DOT = " \u00b7 ";
const CHECK = "\u2713";

interface StopInfo {
  id: StopId;
  index: number;
  name: string;
  status: StopStatus;
  statusWord: string;
  line: string | null;
  hints: string[];
  cost: string | null;
  time: string | null;
  meta: string;
}

function useStopInfo(flow: FlowView): (id: StopId) => StopInfo {
  const { t, i18n } = useTranslation();
  const nf = new Intl.NumberFormat(i18n.resolvedLanguage);
  const sf = new Intl.NumberFormat(i18n.resolvedLanguage, {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
  const num = (n: number) => nf.format(n);

  return (id) => {
    const stop = flow.stops[id];
    const status = displayStatus(flow, id);
    const name = t(`ask.stop.${id}`);

    let line: string | null = null;
    if (status === "waiting") line = t("ask.flow.line.waiting");
    else if (status === "running") line = t("ask.flow.line.running");
    else if (status === "skipped") line = t("ask.flow.line.skipped");
    else if (status === "failed") {
      line = t(stop.failure === "cancelled" ? "ask.flow.line.cancelled" : "ask.flow.line.failed");
    } else if (id === "understand" || id === "answer") {
      line = t(`ask.flow.line.${id}`);
    } else if (id === "search") {
      if (stop.itemsFound !== undefined && stop.files !== undefined) {
        line = t("ask.flow.line.search", { found: num(stop.itemsFound), files: num(stop.files) });
      }
    } else if (id === "pick") {
      if (stop.itemsKept !== undefined && stop.itemsFound !== undefined) {
        line = t("ask.flow.line.pick", { kept: num(stop.itemsKept), found: num(stop.itemsFound) });
      }
    } else if (stop.itemsFound !== undefined) {
      line = t("ask.flow.line.check", { n: num(stop.itemsFound) });
    }

    const hints: string[] = [];
    const cost = stop.costUsd === undefined ? null : formatCost(costLabel(stop.costUsd), t);
    const time =
      stop.elapsedMs === undefined
        ? null
        : t("ask.flow.seconds", { s: sf.format(stop.elapsedMs / 1000) });
    if (stop.profileId !== undefined) hints.push(stop.profileId);
    if (stop.inputTokens !== undefined && stop.outputTokens !== undefined) {
      hints.push(
        t("ask.flow.tokens", { inCount: num(stop.inputTokens), outCount: num(stop.outputTokens) }),
      );
    }

    return {
      id,
      index: STOP_ORDER.indexOf(id),
      name,
      status,
      statusWord: t(`ask.flow.${status}`),
      line,
      hints,
      cost,
      time,
      meta: [cost, time].filter((x): x is string => x !== null).join(DOT),
    };
  };
}

function lastDoneIndex(flow: FlowView): number {
  let last = -1;
  STOP_ORDER.forEach((id, i) => {
    if (displayStatus(flow, id) === "done") last = i;
  });
  return last;
}

function Dot({ status, index, small }: { status: StopStatus; index: number; small?: boolean }) {
  const mark =
    status === "done"
      ? CHECK
      : status === "failed"
        ? "!"
        : status === "skipped"
          ? "-"
          : String(index + 1);
  return (
    <span
      aria-hidden="true"
      data-status={status}
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-full font-extrabold",
        small ? "size-6 text-xs" : "size-[34px] text-sm",
        status === "done" && "bg-primary text-primary-foreground",
        status === "running" &&
          "border-[3px] border-warning-foreground bg-warning text-warning-foreground motion-safe:animate-pulse",
        status === "waiting" && "border-2 border-input bg-card text-muted-foreground",
        status === "failed" && "bg-danger text-danger-foreground",
        status === "skipped" && "border-2 border-dashed border-input bg-card text-muted-foreground",
      )}
    >
      {mark}
    </span>
  );
}

function Bar({ on }: { on: boolean }) {
  return <span aria-hidden="true" className={cn("h-1 flex-1", on ? "bg-primary" : "bg-border")} />;
}

function Hints({ hints, className }: { hints: string[]; className?: string }) {
  return (
    <>
      {hints.map((h, i) => (
        <span
          key={`hint-${i}`}
          dir="ltr"
          className={cn("text-xs text-muted-foreground", className)}
        >
          {h}
        </span>
      ))}
    </>
  );
}

function TopFlow({ flow, costs, hints }: LiveFlowProps) {
  const { t } = useTranslation();
  const info = useStopInfo(flow);
  const [selected, setSelected] = useState<StopId | null>(null);
  const done = lastDoneIndex(flow);
  const fallback: StopId = STOP_ORDER[done] ?? "understand";
  const shownId: StopId = selected ?? currentStop(flow) ?? fallback;
  const shown = info(shownId);
  const extra = hints?.[shownId];

  return (
    <section
      aria-label={t("ask.flow.label")}
      className="sticky top-0 z-10 flex flex-col gap-3 rounded-card border bg-card px-5 pt-4 pb-3.5"
    >
      <div className="flex flex-wrap items-center gap-5">
        <div className="-my-1 min-w-0 flex-1 basis-full overflow-x-auto py-1 lg:basis-0">
          <ol className="grid grid-cols-5 sm:min-w-[520px]">
            {STOP_ORDER.map((id, i) => {
              const s = info(id);
              return (
                <li key={id} className="relative flex flex-col gap-2">
                  <div className="flex items-center">
                    {i > 0 ? <Bar on={i <= done} /> : <span className="flex-1" />}
                    <button
                      type="button"
                      aria-label={t("ask.flow.see", { name: s.name })}
                      aria-pressed={selected === id}
                      onClick={() => setSelected(id)}
                      className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-full outline-none focus-visible:ring-3 focus-visible:ring-ring/50 aria-pressed:ring-2 aria-pressed:ring-ring"
                    >
                      <Dot status={s.status} index={i} />
                    </button>
                    {i < STOP_ORDER.length - 1 ? (
                      <Bar on={i + 1 <= done} />
                    ) : (
                      <span className="flex-1" />
                    )}
                  </div>
                  {/* No room for five labels on a phone: the line below names the current stop. */}
                  <div className="px-1.5 text-center max-sm:sr-only">
                    <div className="text-sm font-extrabold">{s.name}</div>
                    <div className="text-xs leading-snug text-muted-foreground">{s.statusWord}</div>
                  </div>
                </li>
              );
            })}
          </ol>
        </div>
        {costs ? <div className="flex flex-wrap gap-2">{costs}</div> : null}
      </div>
      <div
        aria-live="polite"
        className="flex flex-wrap items-baseline gap-x-4 gap-y-1 rounded-xl bg-background px-3.5 py-2.5 text-sm"
      >
        <strong>{`${shown.index + 1}. ${shown.name}`}</strong>
        <Hints hints={[...(extra ? [extra] : []), ...shown.hints]} />
        {shown.line ? <span>{shown.line}</span> : null}
        {shown.meta ? <span className="text-muted-foreground">{shown.meta}</span> : null}
      </div>
    </section>
  );
}

function BottomFlow({ flow, costs, hints }: LiveFlowProps) {
  const { t } = useTranslation();
  const info = useStopInfo(flow);
  const [open, setOpen] = useState(false);

  return (
    <section
      aria-label={t("ask.flow.label")}
      className="sticky bottom-0 z-10 flex flex-col gap-3 rounded-t-card bg-dev px-6 pt-3.5 pb-4 text-dev-foreground"
    >
      {open ? (
        <ul className="grid grid-cols-2 gap-2.5 md:grid-cols-5">
          {STOP_ORDER.map((id) => {
            const s = info(id);
            const extra = hints?.[id];
            return (
              <li
                key={id}
                data-testid="flow-card"
                className="flex flex-col gap-0.5 rounded-xl border border-dev-foreground/30 p-3 text-sm"
              >
                <span className="font-extrabold">{s.name}</span>
                <span className="text-xs">{s.statusWord}</span>
                <Hints
                  hints={[...(extra ? [extra] : []), ...s.hints]}
                  className="text-dev-foreground/70"
                />
                {s.line && s.status !== "running" ? <span>{s.line}</span> : null}
                {s.meta ? <span className="text-dev-foreground/80">{s.meta}</span> : null}
              </li>
            );
          })}
        </ul>
      ) : null}
      <div className="flex flex-wrap items-center gap-4">
        <div className="min-w-0 flex-1 overflow-x-auto">
          <ol className="grid min-w-[600px] grid-cols-5 gap-2">
            {STOP_ORDER.map((id, i) => {
              const s = info(id);
              return (
                <li key={id} className="flex items-start gap-2">
                  <Dot status={s.status} index={i} small />
                  <div className="min-w-0">
                    <div className="text-sm font-extrabold">{s.name}</div>
                    <div className="text-xs leading-snug text-dev-foreground/80">
                      {s.statusWord}
                    </div>
                  </div>
                </li>
              );
            })}
          </ol>
        </div>
        {costs ? <div className="flex flex-wrap gap-2">{costs}</div> : null}
        <Button
          type="button"
          variant="ghost"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="h-11 rounded-full border-dev-foreground/40 bg-transparent px-4 text-sm font-bold text-dev-foreground hover:bg-dev-foreground/10 hover:text-dev-foreground aria-expanded:bg-dev-foreground/10 aria-expanded:text-dev-foreground"
        >
          {t(open ? "ask.flow.hideDetails" : "ask.flow.showDetails")}
        </Button>
      </div>
    </section>
  );
}

function SideFlow({ flow, costs, hints }: LiveFlowProps) {
  const { t } = useTranslation();
  const info = useStopInfo(flow);
  const done = lastDoneIndex(flow);

  return (
    <aside
      aria-label={t("ask.flow.label")}
      className="flex flex-col gap-3.5 rounded-card border bg-card p-4.5"
    >
      {costs ? <div className="flex flex-wrap gap-2">{costs}</div> : null}
      <ol className="flex flex-col">
        {STOP_ORDER.map((id, i) => {
          const s = info(id);
          const extra = hints?.[id];
          return (
            <li key={id} className="flex gap-3">
              <div className="flex w-6 flex-col items-center">
                <Dot status={s.status} index={i} small />
                {i < STOP_ORDER.length - 1 ? (
                  <span
                    aria-hidden="true"
                    className={cn(
                      "min-h-3.5 w-0.5 flex-1",
                      i + 1 <= done ? "bg-primary" : "bg-border",
                    )}
                  />
                ) : null}
              </div>
              <div className="min-w-0 flex-1 pb-3">
                <div className="flex justify-between gap-2">
                  <span className="text-[15px] font-extrabold">{s.name}</span>
                  <span className="text-xs whitespace-nowrap text-muted-foreground">{s.meta}</span>
                </div>
                <div className="text-xs text-muted-foreground">{s.statusWord}</div>
                <div className="flex flex-wrap gap-x-3">
                  <Hints hints={[...(extra ? [extra] : []), ...s.hints]} />
                </div>
                {s.line && s.status !== "running" ? (
                  <div className="text-sm leading-snug text-muted-foreground">{s.line}</div>
                ) : null}
              </div>
            </li>
          );
        })}
      </ol>
    </aside>
  );
}

export function LiveFlow({ placement = "top", ...rest }: LiveFlowProps) {
  if (placement === "bottom") return <BottomFlow {...rest} />;
  if (placement === "side") return <SideFlow {...rest} />;
  return <TopFlow {...rest} />;
}
