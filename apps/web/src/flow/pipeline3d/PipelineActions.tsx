import { FilePlus2Icon, HistoryIcon } from "lucide-react";
import { useId, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { MAX_QUESTION_CODE_POINTS } from "../../assistant/AssistantPage.tsx";
import { KNOWN_ERRORS } from "../../assistant/runState.ts";
import { useLongWait } from "../../ask/useLongWait.ts";
import { uploadErrorKey } from "../../files/uploadError.ts";
import { INDEX, activeJob } from "./live/steps.ts";
import type { Pipeline } from "./live/usePipeline.ts";

/** Start real work from here: ask a question, add a file, index new files, replay a question. */
export default function PipelineActions({
  pipeline: p,
  onStart,
}: {
  pipeline: Pipeline;
  /** Real work or a replay begins, so the scene should follow it. */
  onStart: () => void;
}) {
  const { t } = useTranslation();
  const [question, setQuestion] = useState("");
  const [fileKey, setFileKey] = useState(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const fieldId = useId();
  const { asker, status } = p;
  const { stream } = asker;
  const missing = status?.index.files_not_indexed ?? 0;
  const indexing = activeJob(status, INDEX) !== undefined || status?.index.building != null;

  function onAsk(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!asker.canAsk(question)) return;
    onStart();
    void asker.ask(question);
  }
  function onFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    setFileKey((k) => k + 1); // the same file can be chosen again
    if (!file) return;
    onStart();
    void p.addFile(file);
  }

  // A replay has nothing to do with how the last live question ended.
  const failCode = p.replay === null && stream.run.phase === "failed" ? stream.run.failCode : null;
  const slow = useLongWait(
    stream.busy
      ? `${stream.run.runId ?? ""}:${String(stream.flow.lastSeq)}:${stream.run.conn ?? ""}`
      : null,
  );
  const conn = stream.run.phase === "running" ? stream.run.conn : null;
  const problem = asker.tooLong(question)
    ? t("assistant.question.tooLong", { max: MAX_QUESTION_CODE_POINTS })
    : stream.cancelFailed
      ? t("assistant.cancel.error")
      : asker.capBlocked
        ? t("ask.cost.capReached")
        : failCode !== null
          ? failCode === "monthly_cap_reached"
            ? t("ask.cost.capReached")
            : failCode === "cost_unbounded"
              ? t("ask.cost.unbounded")
              : t(
                  `assistant.error.${(KNOWN_ERRORS as readonly string[]).includes(failCode) ? failCode : "generic"}`,
                )
          : p.problem !== null
            ? p.problem === "upload"
              ? t(uploadErrorKey(p.uploadError))
              : t(`flow.live.problem.${p.problem}`)
            : p.replayFailed
              ? t("flow.live.problem.replay")
              : p.statusFailed
                ? t("flow.live.problem.status")
                : null;

  return (
    <div className="flex flex-col gap-3 px-5 pt-4 sm:px-6">
      <div className="flex flex-wrap items-center gap-2.5">
        <form
          onSubmit={onAsk}
          className="flex min-w-0 flex-1 basis-80 items-center gap-2 rounded-full bg-background p-1.5 ps-5"
        >
          <label htmlFor={fieldId} className="sr-only">
            {t("ask.question.label")}
          </label>
          <input
            id={fieldId}
            type="text"
            dir="auto"
            autoComplete="off"
            placeholder={t("flow.live.askHint")}
            className="h-10 min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground"
            value={question}
            aria-invalid={asker.tooLong(question)}
            onChange={(e) => {
              setQuestion(e.target.value);
            }}
          />
          {stream.busy ? (
            <Button
              type="button"
              variant="outline"
              className="h-10 rounded-full px-5"
              disabled={stream.cancelling || stream.run.phase === "starting"}
              onClick={() => {
                void stream.cancel();
              }}
            >
              {t("ask.stopButton")}
            </Button>
          ) : (
            <Button
              type="submit"
              variant="pill"
              className="h-10 px-5"
              disabled={!asker.canAsk(question)}
            >
              {t("ask.ask")}
            </Button>
          )}
        </form>
        <input
          key={fileKey}
          ref={fileInput}
          type="file"
          className="sr-only"
          tabIndex={-1}
          aria-label={t("flow.live.addFile")}
          onChange={onFile}
        />
        <Button
          type="button"
          variant="outline"
          className="h-11 rounded-full px-4"
          disabled={p.adding}
          onClick={() => fileInput.current?.click()}
        >
          <FilePlus2Icon aria-hidden="true" />
          {t(p.adding ? "flow.live.adding" : "flow.live.addFile")}
        </Button>
        {p.lastRun !== null && !stream.busy && stream.run.phase !== "running" ? (
          <Button
            type="button"
            variant="outline"
            className="h-11 rounded-full px-4"
            disabled={p.replayLoading}
            onClick={() => {
              onStart();
              void p.playLast();
            }}
          >
            <HistoryIcon aria-hidden="true" />
            {t(p.replayLoading ? "flow.live.replayLoading" : "flow.live.replay")}
          </Button>
        ) : null}
      </div>
      {missing > 0 && !p.adding && !indexing ? (
        <div className="flex flex-wrap items-center gap-3 rounded-xl bg-warning px-3.5 py-2.5 text-sm font-semibold text-warning-foreground">
          <span>{t("flow.live.notIndexed", { n: missing })}</span>
          <Button
            type="button"
            variant="pill"
            className="h-9 px-4"
            onClick={() => {
              onStart();
              void p.indexFiles();
            }}
          >
            {t("flow.live.indexNow")}
          </Button>
        </div>
      ) : null}
      {conn === "reconnecting" ? (
        <p role="status" className="text-sm text-muted-foreground">
          {t("assistant.conn.reconnecting")}
        </p>
      ) : conn === "failed" ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm">
          <p className="font-semibold text-destructive">{t("assistant.conn.failed")}</p>
          <Button
            type="button"
            variant="outline"
            className="h-9 rounded-full px-4"
            onClick={stream.reconnect}
          >
            {t("assistant.reconnect")}
          </Button>
        </div>
      ) : null}
      {slow && conn !== "failed" && conn !== "reconnecting" ? (
        <p role="status" className="text-sm font-semibold">
          {t("ask.slow")}
        </p>
      ) : null}
      {problem !== null ? (
        <p role="alert" className="text-sm font-semibold text-destructive">
          {problem}
        </p>
      ) : null}
      {asker.noFiles && !p.adding ? (
        <p className="text-sm text-muted-foreground">{t("ask.noFiles")}</p>
      ) : null}
    </div>
  );
}
