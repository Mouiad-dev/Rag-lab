import { Link } from "@tanstack/react-router";
import { ArrowLeftIcon, ArrowRightIcon } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { costLabel, formatCost } from "../../cost/money.ts";
import { FLOW_STEPS } from "../steps.ts";
import { formatMs, formatStep } from "./live/format.ts";
import { scoredTests } from "./live/steps.ts";
import type { Pipeline } from "./live/usePipeline.ts";

type Fact = [label: string, value: ReactNode];

/** The real facts of one step. A fact the system did not report is left out, never guessed. */
function useFacts(id: string, p: Pipeline): Fact[] {
  const { t, i18n } = useTranslation();
  const lang = i18n.resolvedLanguage;
  const nf = new Intl.NumberFormat(lang);
  const df = new Intl.DateTimeFormat(lang, { dateStyle: "medium", timeStyle: "short" });
  const { status, shown, accuracy } = p;
  const { stops } = shown.flow;
  const facts: Fact[] = [];
  const add = (key: string, value: ReactNode) => {
    facts.push([t(`flow.live.fact.${key}`), value]);
  };
  const num = (key: string, n: number | null | undefined) => {
    if (n != null) add(key, nf.format(n));
  };
  const time = (key: string, ms: number | null | undefined) => {
    if (ms != null) add(key, formatMs(ms, lang));
  };
  const code = (key: string, text: string | null | undefined) => {
    if (text != null) add(key, <bdi dir="ltr">{text}</bdi>);
  };
  const usage = (stop: (typeof stops)["answer"]) => {
    code("model", stop.profileId);
    num("tokensIn", stop.inputTokens);
    num("tokensOut", stop.outputTokens);
    if (stop.costUsd !== undefined) add("cost", formatCost(costLabel(stop.costUsd), t));
  };

  switch (id) {
    case "upload":
      num("files", status?.files.count);
      num("versions", status?.files.versions);
      if (status?.files.last_added_at) {
        add("lastAdded", df.format(new Date(status.files.last_added_at)));
      }
      break;
    case "extract":
      num("filesRead", status?.reading.files_read);
      num("filesWaiting", status?.reading.files_waiting);
      num("pages", status?.reading.pages);
      break;
    case "normalize":
      num("chars", status?.reading.chars);
      break;
    case "anchors":
      num("blocks", status?.reading.blocks);
      break;
    case "chunk":
      num("pieces", p.steps.chunk?.value);
      code("method", status?.index.ready?.chunker_id);
      break;
    case "index": {
      const { building, ready, files_not_indexed: missing } = status?.index ?? {};
      if (building) {
        num("saved", building.chunks_saved);
        num("planned", building.chunks_planned);
      }
      if (ready) {
        num("ready", ready.chunk_count);
        num("filesIn", ready.files);
        code("model", ready.embedding_model);
        num("dim", ready.embedding_dim);
        time("buildTime", ready.build_ms);
      }
      num("notIndexed", missing);
      break;
    }
    case "retrieve":
      num("found", stops.search.itemsFound);
      num("inFiles", stops.search.files);
      time("understandTime", stops.understand.elapsedMs);
      time("searchTime", stops.search.elapsedMs);
      break;
    case "pack":
      num("kept", stops.pick.itemsKept);
      num("found", stops.pick.itemsFound);
      time("time", stops.pick.elapsedMs);
      break;
    case "generate":
      if (p.steps.generate?.phase === "running") num("written", p.sceneData.written || null);
      usage(stops.answer);
      time("time", stops.answer.elapsedMs);
      break;
    case "validate":
      num("cited", stops.check.itemsFound);
      time("time", stops.check.elapsedMs);
      break;
    case "evaluate": {
      const step = p.steps.evaluate;
      const rate = step ? formatStep(step, lang, false) : null;
      const test = scoredTests(accuracy).at(-1);
      if (rate !== null && test) {
        add("hitRate", rate);
        add("testedAt", df.format(new Date(test.recorded_at)));
        // Only name the test set of the test this rate came from.
        if (accuracy?.latest?.experiment_id === test.experiment_id) {
          code("testSet", accuracy.latest.dataset_id);
        }
      }
      break;
    }
  }
  return facts;
}

export default function StepPanel({
  id,
  pipeline,
  onSelect,
}: {
  id: string;
  pipeline: Pipeline;
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const facts = useFacts(id, pipeline);
  const total = FLOW_STEPS.length;
  const index = Math.max(
    0,
    FLOW_STEPS.findIndex((s) => s.id === id),
  );
  const step = FLOW_STEPS[index];
  if (!step) return null;
  const go = (by: number) => {
    const next = FLOW_STEPS[(index + by + total) % total];
    if (next) onSelect(next.id);
  };
  const phase = pipeline.steps[id]?.phase ?? "unknown";
  const title = t(`flow.step.${id}.title`);
  const note =
    id === "rerank"
      ? t("flow.live.note.rerank")
      : id === "extract" || id === "normalize" || id === "anchors"
        ? t("flow.live.note.together")
        : id === "evaluate" && phase === "empty"
          ? t("flow.live.note.noTests")
          : null;
  return (
    <div className="grid gap-x-10 gap-y-5 border-t px-5 py-5 sm:px-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="min-w-0">
        <p className="flex flex-wrap items-center gap-2 text-sm font-semibold text-muted-foreground">
          {t("flow.step_of", { n: index + 1, total })}
          <span
            data-testid="p3-phase"
            className={
              phase === "failed"
                ? "rounded-full bg-danger px-2.5 py-0.5 text-danger-foreground"
                : phase === "running"
                  ? "rounded-full bg-warning px-2.5 py-0.5 text-warning-foreground"
                  : phase === "done"
                    ? "rounded-full bg-success-soft px-2.5 py-0.5 text-success-soft-foreground"
                    : "rounded-full bg-secondary px-2.5 py-0.5 text-secondary-foreground"
            }
          >
            {t(`flow.live.phase.${phase}`)}
          </span>
        </p>
        <h3 className="mt-1 text-xl font-extrabold">{title}</h3>
        <p className="mt-1 max-w-[70ch]">{t(`flow.step.${id}.what`)}</p>
        {note !== null ? <p className="mt-2 text-sm text-muted-foreground">{note}</p> : null}
      </div>
      <div className="flex min-w-0 flex-col justify-between gap-5">
        {facts.length > 0 ? (
          <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3">
            {facts.map(([label, value]) => (
              <div key={label}>
                <dt className="text-xs text-muted-foreground">{label}</dt>
                <dd className="m-0 text-lg leading-tight font-extrabold break-words">{value}</dd>
              </div>
            ))}
          </dl>
        ) : (
          <p className="text-sm text-muted-foreground">
            {t(
              phase === "unknown"
                ? "flow.live.unknown"
                : phase === "running" || phase === "waiting"
                  ? "flow.live.soon"
                  : phase === "unused"
                    ? "flow.live.unused"
                    : phase === "unreached" || phase === "stopped"
                      ? "flow.live.unreached"
                      : "flow.live.nothing",
            )}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            className="h-10 rounded-full px-4"
            onClick={() => {
              go(-1);
            }}
          >
            <ArrowLeftIcon aria-hidden="true" className="rtl:-scale-x-100" />
            {t("flow.3d.prev")}
          </Button>
          <Button
            type="button"
            variant="outline"
            className="h-10 rounded-full px-4"
            onClick={() => {
              go(1);
            }}
          >
            {t("flow.3d.next")}
            <ArrowRightIcon aria-hidden="true" className="rtl:-scale-x-100" />
          </Button>
          <Button asChild variant="outline" className="h-10 rounded-full px-4">
            <Link to={step.route} aria-label={t("flow.page.open_named", { title })}>
              {t("flow.page.open")}
            </Link>
          </Button>
        </div>
      </div>
    </div>
  );
}
