import { useRouter } from "@tanstack/react-router";
import type { MouseEvent, ReactNode } from "react";
import { useTranslation } from "react-i18next";
import InspectorDrawer from "../inspector/InspectorDrawer.tsx";
import { useUiPrefs } from "../prefs/UiPrefs.tsx";
import { PageTitle } from "../components/PageHeadingLevel.tsx";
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
  const router = useRouter();
  const go = (e: MouseEvent<HTMLAnchorElement>, to: (typeof FLOW_STEPS)[number]["route"]) => {
    // Let the browser handle new-tab/window clicks; plain left clicks navigate in the app.
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)
      return;
    e.preventDefault();
    void router.navigate({ to });
  };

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
            <PageTitle className="text-xl font-semibold">{heading}</PageTitle>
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
                      {/* A plain anchor, not <Link>: Link forces aria-current="page" on every
                          active link, and steps 1-4 share one route, so it marked several
                          links current and dropped aria-current="step" (found by e2e). */}
                      <a
                        href={router.buildLocation({ to: s.route }).href}
                        onClick={(e) => go(e, s.route)}
                        aria-current={current ? "step" : undefined}
                        title={t(`flow.step.${s.id}.title`)}
                        className="inline-flex min-h-6 min-w-6 items-center justify-center gap-1 rounded-md border px-1.5 py-0.5 text-xs outline-none focus-visible:ring-3 focus-visible:ring-ring/50 aria-[current=step]:bg-primary aria-[current=step]:text-primary-foreground"
                      >
                        <span>{i + 1}</span>
                        <span className={current ? "" : "sr-only xl:not-sr-only"}>
                          {t(`flow.step.${s.id}.title`)}
                        </span>
                      </a>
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
