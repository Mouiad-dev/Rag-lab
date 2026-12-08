import { Link } from "@tanstack/react-router";
import "@xyflow/react/dist/style.css";
import { useCallback, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import InspectorDrawer from "../inspector/InspectorDrawer.tsx";
import { usePublishInspector } from "../inspector/InspectorContext.tsx";
import { useUiPrefs } from "../prefs/UiPrefs.tsx";
import FlowCanvas from "./FlowCanvas.tsx";
import { FLOW_STEPS } from "./steps.ts";
import { countLines, stepStatus, useFlowCounts } from "./useFlowCounts.ts";

export default function FlowPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const { mode } = useUiPrefs();
  const counts = useFlowCounts(client);
  const [selected, setSelected] = useState<string>(FLOW_STEPS[0]?.id ?? "upload");
  const onSelect = useCallback((id: string) => {
    setSelected(id);
  }, []);
  usePublishInspector(selected, {});

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_auto]">
      <div className="flex min-w-0 flex-col gap-3">
        <header className="flex flex-col gap-2">
          <h1 className="text-xl font-semibold">{t("flow.page.title")}</h1>
          <p className="text-sm text-muted-foreground">{t("flow.page.intro")}</p>
          {mode === "beginner" && (
            <p className="text-sm">
              <Link to="/documents" className="font-medium underline underline-offset-4">
                {t("flow.page.start_here")}
              </Link>
            </p>
          )}
        </header>
        <a
          href="#flow-steps-heading"
          className="sr-only focus:not-sr-only focus:w-fit focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
        >
          {t("flow.page.skip")}
        </a>
        <FlowCanvas counts={counts} selectedId={selected} onSelect={onSelect} />
        <section aria-labelledby="flow-steps-heading" className="flex flex-col gap-2">
          <h2 id="flow-steps-heading" tabIndex={-1} className="text-base font-semibold">
            {t("flow.page.steps")}
          </h2>
          <ol className="flex flex-col gap-1.5">
            {FLOW_STEPS.map((step, i) => {
              const lines = countLines(step.id, counts, t);
              return (
                <li key={step.id} className="flex flex-wrap items-baseline gap-x-2 text-sm">
                  <span className="font-mono text-xs text-muted-foreground">{i + 1}</span>
                  <Link
                    to={step.route}
                    className="font-medium underline underline-offset-4 outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                  >
                    {t(`flow.step.${step.id}.title`)}
                  </Link>
                  <span className="text-muted-foreground">{t(`flow.step.${step.id}.what`)}</span>
                  <span className="text-xs">
                    {lines.length > 0
                      ? lines.join(", ")
                      : t(`flow.page.status.${stepStatus(step.id, counts)}`)}
                  </span>
                </li>
              );
            })}
          </ol>
        </section>
      </div>
      <InspectorDrawer topic={selected} />
    </div>
  );
}
