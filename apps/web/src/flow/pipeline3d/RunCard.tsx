import { useTranslation } from "react-i18next";
import { ABSTENTION_REASONS } from "../../assistant/runState.ts";
import { STOP_ORDER } from "../../ask/stops.ts";
import { formatMs } from "./live/format.ts";
import type { Pipeline } from "./live/usePipeline.ts";

/** The question that is shown: what was asked, the answer, and where the time went. */
export default function RunCard({ pipeline }: { pipeline: Pipeline }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.resolvedLanguage;
  const { shown, replay, asker } = pipeline;
  const { run, flow } = shown;
  if (run.phase === "idle") return null;
  const question = replay?.question ?? asker.stream.asked;
  const reason = run.response?.abstention_reason;
  const answer = run.response?.answer ?? run.draft;
  const times = STOP_ORDER.flatMap((id) => {
    const ms = flow.stops[id].elapsedMs;
    return ms === undefined ? [] : [{ id, ms }];
  });
  const total = times.reduce((sum, x) => sum + x.ms, 0);
  const when =
    replay === null
      ? null
      : new Intl.DateTimeFormat(lang, { dateStyle: "medium", timeStyle: "short" }).format(
          new Date(replay.at),
        );

  return (
    <section
      aria-label={t("flow.live.run")}
      data-testid="p3-run"
      className="flex flex-col gap-3 border-t px-5 py-5 sm:px-6"
    >
      {replay !== null ? (
        <p className="w-fit rounded-full bg-secondary px-3 py-1 text-sm font-semibold">
          {t(replay.speed > 1 ? "flow.live.replayFast" : "flow.live.replayNote", {
            when,
            speed: replay.speed,
          })}
        </p>
      ) : null}
      {question !== "" ? (
        <p className="text-lg font-extrabold">
          <bdi>{question}</bdi>
        </p>
      ) : null}
      {run.phase === "failed" ? (
        <p className="font-semibold text-destructive">{t("flow.live.failed")}</p>
      ) : run.phase === "cancelled" ? (
        <p>{t("ask.stopped")}</p>
      ) : run.response?.status === "abstained" ? (
        <p>
          {t("assistant.abstained")}{" "}
          {reason && (ABSTENTION_REASONS as readonly string[]).includes(reason)
            ? t(`assistant.abstain.${reason}`)
            : t("assistant.abstain.generic")}
        </p>
      ) : answer !== "" ? (
        <>
          {run.response?.status === "ungrounded" ? (
            <p className="font-semibold">{t("assistant.ungrounded")}</p>
          ) : null}
          <p
            dir="auto"
            data-testid="p3-answer"
            className={run.response ? "whitespace-pre-wrap" : "text-muted-foreground italic"}
          >
            {answer}
          </p>
          {run.response === null ? (
            <p className="text-sm text-muted-foreground">{t("ask.draft.checking")}</p>
          ) : null}
        </>
      ) : null}
      {times.length > 0 ? (
        <div>
          <h3 className="text-sm font-bold">
            {t("flow.live.times", { total: formatMs(total, lang) })}
          </h3>
          <ol className="p3 mt-2 flex flex-col gap-1.5">
            {times.map(({ id, ms }) => (
              <li
                key={id}
                className="grid grid-cols-[6.5rem_minmax(0,1fr)_4.5rem] items-center gap-3 text-sm"
              >
                <span>{t(`ask.stop.${id}`)}</span>
                <span className="h-2.5 rounded-full bg-secondary">
                  <span
                    aria-hidden="true"
                    className="block h-full min-w-1 rounded-full"
                    style={{
                      width: `${(total > 0 ? (100 * ms) / total : 0).toFixed(1)}%`,
                      background: "var(--p3-ask)",
                    }}
                  />
                </span>
                <span className="text-end font-semibold tabular-nums">{formatMs(ms, lang)}</span>
              </li>
            ))}
          </ol>
        </div>
      ) : null}
    </section>
  );
}
