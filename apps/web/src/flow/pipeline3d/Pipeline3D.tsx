import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../../api/client.ts";
import { FLOW_STEPS } from "../steps.ts";
import { runningStep } from "./live/steps.ts";
import { usePipeline } from "./live/usePipeline.ts";
import PipelineActions from "./PipelineActions.tsx";
import RunCard from "./RunCard.tsx";
import Scene3D from "./Scene3D.tsx";
import StepPanel from "./StepPanel.tsx";

const ORDER = FLOW_STEPS.map((s) => s.id);

/** The whole pipeline in 3D, driven by what the system really does. */
export default function Pipeline3D({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const titleId = useId();
  const pipeline = usePipeline(client);
  const [selected, setSelected] = useState(ORDER[0] ?? "upload");
  // The scene follows the work until the user picks a step themself.
  const [following, setFollowing] = useState(true);
  const running = runningStep(pipeline.steps, ORDER);
  const [lastRunning, setLastRunning] = useState<string | null>(null);
  if (running !== lastRunning) {
    setLastRunning(running);
    if (following && running !== null) setSelected(running);
  }
  const pick = (id: string) => {
    setFollowing(false);
    setSelected(id);
  };
  // One short line for screen readers: where the work is, or how the question ended.
  const { run } = pipeline.shown;
  const now =
    running !== null
      ? t("flow.live.now", { step: t(`flow.step.${running}.title`) })
      : run.phase === "completed"
        ? t("flow.live.ended")
        : "";
  const lanes = [
    { lane: "files", text: t("flow.how.line1") },
    { lane: "ask", text: t("flow.how.line2") },
    { lane: "learn", text: t("flow.3d.learn") },
  ] as const;

  return (
    <section
      aria-labelledby={titleId}
      className="overflow-hidden rounded-[20px] bg-card text-card-foreground"
    >
      <p role="status" className="sr-only">
        {now}
      </p>
      <Scene3D
        heading={
          <div>
            <h2 id={titleId} className="text-xl font-extrabold">
              {t("flow.3d.title")}
            </h2>
            <p className="text-sm text-muted-foreground">{t("flow.3d.hint")}</p>
          </div>
        }
        actions={
          <PipelineActions
            pipeline={pipeline}
            onStart={() => {
              setFollowing(true);
            }}
          />
        }
        steps={pipeline.steps}
        data={pipeline.sceneData}
        selected={selected}
        onSelect={pick}
      />
      <ul className="p3 flex flex-wrap gap-x-5 gap-y-1 px-5 pb-4 text-sm font-semibold sm:px-6">
        {lanes.map(({ lane, text }) => (
          <li key={lane} className="flex items-center gap-2">
            <span
              aria-hidden="true"
              className="size-3 rounded-[4px]"
              style={{ background: `var(--p3-${lane})` }}
            />
            {text}
          </li>
        ))}
        <li className="flex items-center gap-2 text-muted-foreground">
          <span
            aria-hidden="true"
            className="size-3 rounded-[4px]"
            style={{ background: "var(--p3-ink)" }}
          />
          {t("flow.live.grey")}
        </li>
      </ul>
      <RunCard pipeline={pipeline} />
      <StepPanel id={selected} pipeline={pipeline} onSelect={pick} />
    </section>
  );
}
