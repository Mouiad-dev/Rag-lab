import { Link } from "@tanstack/react-router";
import {
  Anchor,
  Database,
  Eraser,
  FileSearch,
  FlaskConical,
  MessageSquare,
  Package,
  Scissors,
  Search,
  ShieldCheck,
  ArrowUpDown,
  Upload,
  type LucideIcon,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import type { FlowStep } from "./steps.ts";
import type { StepStatus } from "./useFlowCounts.ts";

export const STEP_ICONS: Record<string, LucideIcon> = {
  upload: Upload,
  extract: FileSearch,
  normalize: Eraser,
  anchors: Anchor,
  chunk: Scissors,
  index: Database,
  retrieve: Search,
  rerank: ArrowUpDown,
  pack: Package,
  generate: MessageSquare,
  validate: ShieldCheck,
  evaluate: FlaskConical,
};

export interface StepCardProps {
  step: FlowStep;
  /** 1-based step number. */
  n: number;
  selected: boolean;
  status: StepStatus;
  lines: string[];
  onSelect: (id: string) => void;
}

/** Visual and keyboard part of a canvas node; kept free of xyflow so it renders anywhere. */
export default function StepCard({ step, n, selected, status, lines, onSelect }: StepCardProps) {
  const { t } = useTranslation();
  const Icon = STEP_ICONS[step.id] ?? Database;
  const title = t(`flow.step.${step.id}.title`);
  return (
    <div
      data-step={step.id}
      className={`flex w-[170px] flex-col gap-1 rounded-lg border bg-card p-2 text-card-foreground shadow-sm ${
        selected ? "border-primary ring-2 ring-primary/40" : ""
      }`}
    >
      <button
        type="button"
        aria-pressed={selected}
        onClick={() => {
          onSelect(step.id);
        }}
        className="flex flex-col items-start gap-1 rounded-md text-start outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        <span className="flex items-center gap-1.5 text-sm font-semibold">
          <Icon aria-hidden="true" className="size-4 shrink-0" />
          <span className="font-mono text-xs text-muted-foreground">{n}</span>
          {title}
        </span>
        {lines.map((line) => (
          <span key={line} className="rounded-sm bg-muted px-1 text-xs">
            {line}
          </span>
        ))}
        <span className="text-xs text-muted-foreground">{t(`flow.page.status.${status}`)}</span>
      </button>
      <Link
        to={step.route}
        aria-label={t("flow.page.open_named", { title })}
        className="text-xs underline underline-offset-4 outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        {t("flow.page.open")}
      </Link>
    </div>
  );
}
