import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import InspectorDrawer from "../inspector/InspectorDrawer.tsx";
import { useUiPrefs } from "../prefs/UiPrefs.tsx";
import { FLOW_STEPS, findStep } from "./steps.ts";

export interface StepPageProps {
  /** A flow step id (upload ... evaluate) or an extra topic id (settings, tasks, catalogue, scout). */
  topic: string;
  title?: string;
  actions?: ReactNode;
  children: ReactNode;
}

export default function StepPage({ topic, title, actions, children }: StepPageProps) {
  const { t } = useTranslation();
  const { mode } = useUiPrefs();
  const found = findStep(topic);
  const base = found ? `flow.step.${topic}` : `flow.topic.${topic}`;
  const heading = title ?? t(`${base}.title`);

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_auto]">
      <div className="flex min-w-0 flex-col gap-3">
        <header className="flex flex-col gap-2">
          {found && (
            <p className="text-xs font-medium text-muted-foreground">
              {t("flow.step_of", { n: found.index + 1, total: FLOW_STEPS.length })}
            </p>
          )}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h1 className="text-xl font-semibold">{heading}</h1>
            {actions}
          </div>
          {mode === "beginner" && (
            <p className="text-sm text-muted-foreground">{t(`${base}.what`)}</p>
          )}
          {found && (
            <nav aria-label={t("flow.strip")}>
              <ol className="flex flex-wrap gap-1">
                {FLOW_STEPS.map((s, i) => {
                  const current = s.id === topic;
                  return (
                    <li key={s.id}>
                      <Link
                        to={s.route}
                        aria-current={current ? "step" : undefined}
                        title={t(`flow.step.${s.id}.title`)}
                        className="inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-xs outline-none focus-visible:ring-3 focus-visible:ring-ring/50 aria-[current=step]:bg-primary aria-[current=step]:text-primary-foreground"
                      >
                        <span>{i + 1}</span>
                        <span className={current ? "" : "sr-only xl:not-sr-only"}>
                          {t(`flow.step.${s.id}.title`)}
                        </span>
                      </Link>
                    </li>
                  );
                })}
              </ol>
            </nav>
          )}
        </header>
        <div className="min-w-0">{children}</div>
      </div>
      <InspectorDrawer topic={topic} />
    </div>
  );
}
