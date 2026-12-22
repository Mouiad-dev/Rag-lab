import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { AlertCircleIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Alert, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { ApiClient } from "../api/client.ts";
import { MAX_QUESTION_CODE_POINTS } from "../assistant/AssistantPage.tsx";
import { ABSTENTION_REASONS, KNOWN_ERRORS, type RunResponse } from "../assistant/runState.ts";
import { PROJECT_ID } from "../config.ts";
import { useControls } from "../controls/controlsApi.ts";
import { estimateRun, useUsageSummary } from "../cost/costApi.ts";
import { costLabel, formatCost, formatSpent, type CostLabel } from "../cost/money.ts";
import { afterCost, currentStop, type FlowView } from "./flowState.ts";
import { LiveFlow } from "./LiveFlow.tsx";
import SourceDrawer from "./SourceDrawer.tsx";
import { useRunStream, type RunBody } from "./useRunStream.ts";

export const FLOW_PLACEMENT: "top" | "bottom" | "side" = "top";
export const ASK_K = 5;

const MARKER_GROUP = /\[(S[1-9][0-9]?(?:\s*,\s*S[1-9][0-9]?)*)\]/g;

const CHIP_CLASS =
  "inline-flex h-[30px] min-w-[30px] items-center justify-center rounded-full bg-primary px-1 text-[13px] font-extrabold text-primary-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring";

type ChipClick = (index: number, button: HTMLButtonElement) => void;

function Chip({ index, onChip, label }: { index: number; onChip: ChipClick; label: string }) {
  return (
    <button
      type="button"
      aria-label={label}
      className={CHIP_CLASS}
      onClick={(event) => {
        onChip(index, event.currentTarget);
      }}
    >
      {index + 1}
    </button>
  );
}

/** Plain text with chips for cited markers only; uncited markers stay as text. */
function answerParts(
  response: RunResponse,
  showLabel: (n: number) => string,
  onChip: ChipClick,
): ReactNode[] {
  const answer = response.answer ?? "";
  const order = new Map(response.citations.map((c, i) => [c.marker, i]));
  const out: ReactNode[] = [];
  let last = 0;
  let key = 0;
  for (const match of answer.matchAll(MARKER_GROUP)) {
    const at = match.index;
    if (at > last) out.push(answer.slice(last, at));
    const markers = (match[1] ?? "").split(",").map((m) => m.trim());
    markers.forEach((marker, i) => {
      if (i > 0) out.push(" ");
      const index = order.get(marker);
      if (index === undefined) {
        out.push(`[${marker}]`);
        return;
      }
      out.push(<Chip key={key++} index={index} label={showLabel(index + 1)} onChip={onChip} />);
    });
    last = at + match[0].length;
  }
  if (last < answer.length) out.push(answer.slice(last));
  return out;
}

function AnswerText({ response, onChip }: { response: RunResponse; onChip: ChipClick }) {
  const { t } = useTranslation();
  return <>{answerParts(response, (n) => t("ask.showSource", { n }), onChip)}</>;
}

function AfterCard({ flow }: { flow: FlowView }) {
  const { t } = useTranslation();
  const cost = afterCost(flow);
  const value = cost.kind === "counting" ? t("ask.flow.counting") : formatCost(cost, t);
  return (
    <div
      data-testid="after-card"
      className="rounded-xl bg-success-soft px-3.5 py-2 ring-2 ring-inset ring-primary/40"
    >
      <div className="text-xs text-muted-foreground">{t("ask.after")}</div>
      <div
        className="text-base font-extrabold text-success-soft-foreground"
        data-testid="after-value"
      >
        {value}
      </div>
    </div>
  );
}

function BeforeCard({ label }: { label: CostLabel }) {
  const { t } = useTranslation();
  return (
    <div data-testid="before-card" className="rounded-xl bg-background px-3.5 py-2">
      <div className="text-xs text-muted-foreground">{t("ask.before")}</div>
      <div className="text-base font-extrabold" data-testid="before-value">
        {formatCost(label, t, { upTo: true })}
      </div>
    </div>
  );
}

export interface AskPageProps {
  client: ApiClient;
  /** Slot before the After card (P11.4). */
  before?: ReactNode;
}

export default function AskPage({ client, before }: AskPageProps) {
  const { t } = useTranslation();
  const projectId = PROJECT_ID;
  const stream = useRunStream(client, projectId);
  const controls = useControls(client, projectId, { retry: 1 });
  const { run, flow, busy, asked, techniqueId } = stream;
  const [question, setQuestion] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const chipRef = useRef<HTMLElement | null>(null);
  const [beforeLabel, setBeforeLabel] = useState<CostLabel | null>(null);
  const [capBlocked, setCapBlocked] = useState(false);
  const [estimating, setEstimating] = useState(false);

  const versions = useQuery({
    queryKey: ["index-versions", projectId],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/index-versions", {
        params: { path: { project_id: projectId }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) throw new Error("index_versions_request_failed");
      return data;
    },
  });
  const firstReady = (versions.data ?? []).find((v) => v.state === "ready");
  const noFiles = versions.isSuccess && firstReady === undefined;

  const length = Array.from(question).length;
  const tooLong = length > MAX_QUESTION_CODE_POINTS;
  const canAsk =
    !busy &&
    !estimating &&
    !versions.isPending &&
    !controls.isPending &&
    question.trim() !== "" &&
    !tooLong;
  const sourcesToRead = controls.data?.items?.find((item) => item.id === "sources_to_read")?.value;
  const parsedK = typeof sourcesToRead === "string" ? Number(sourcesToRead) : sourcesToRead;
  const k =
    typeof parsedK === "number" && Number.isInteger(parsedK) && parsedK > 0 ? parsedK : ASK_K;
  const hasRun = run.phase !== "idle";

  async function ask() {
    if (!canAsk) return;
    const body: RunBody =
      firstReady === undefined
        ? { contract_version: "1.1", k, question, technique_id: "R01" }
        : {
            contract_version: "1.1",
            k,
            question,
            technique_id: "R02",
            index_version_id: firstReady.id,
          };
    setOpen(null);
    setCapBlocked(false);
    setEstimating(true);
    let label: CostLabel = { kind: "unknown" };
    try {
      const estimate = await estimateRun(client, projectId, body);
      if (estimate.blocked_by_cap) {
        setBeforeLabel(null);
        setCapBlocked(true);
        return;
      }
      label = costLabel(estimate.total_max_usd);
    } catch {
      // The estimate is advice only; the server checks the cap again when the run starts.
    } finally {
      setEstimating(false);
    }
    setBeforeLabel(label);
    await stream.start(body);
  }

  const response = run.response;
  const showLabel = (n: number) => t("ask.showSource", { n });
  const onChip = useCallback<ChipClick>((index, button) => {
    chipRef.current = button;
    setOpen(index);
  }, []);
  const errorText = (code: string) =>
    code === "monthly_cap_reached"
      ? t("ask.cost.capReached")
      : code === "cost_unbounded"
        ? t("ask.cost.unbounded")
        : (KNOWN_ERRORS as readonly string[]).includes(code)
          ? t(`assistant.error.${code}`)
          : t("assistant.error.generic");

  const ended = run.phase === "completed" || run.phase === "failed" || run.phase === "cancelled";
  const summary = useUsageSummary(client, projectId, { days: 7, who: "mine" }, { enabled: ended });
  const refetchSummary = summary.refetch;
  useEffect(() => {
    if (ended) void refetchSummary();
  }, [ended, run.runId, refetchSummary]);

  const placement = FLOW_PLACEMENT;
  const stopId = currentStop(flow);

  const heading = (
    <h1
      className={cn(
        "font-extrabold break-words",
        hasRun && asked !== "" ? "text-[28px] leading-tight" : "text-[32px] leading-tight",
      )}
    >
      {hasRun && asked !== "" ? <bdi>{asked}</bdi> : t("ask.title")}
    </h1>
  );

  const composer = (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-2 rounded-full bg-card p-2 ps-5">
        <label htmlFor="ask-question" className="sr-only">
          {t("ask.question.label")}
        </label>
        <input
          id="ask-question"
          type="text"
          dir="auto"
          autoComplete="off"
          className="h-11 min-w-0 flex-1 bg-transparent text-base outline-none"
          value={question}
          aria-invalid={tooLong}
          onChange={(event) => {
            setQuestion(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key !== "Enter") return;
            // Enter confirms an IME candidate; it must not send.
            if (event.nativeEvent.isComposing || event.keyCode === 229) return;
            event.preventDefault();
            void ask();
          }}
        />
        {busy ? (
          <Button
            type="button"
            variant="outline"
            className="h-11 rounded-full px-6"
            disabled={stream.cancelling || run.phase === "starting"}
            onClick={() => {
              void stream.cancel();
            }}
          >
            {t("ask.stopButton")}
          </Button>
        ) : (
          <Button
            type="button"
            className="h-11 rounded-full px-6"
            disabled={!canAsk}
            onClick={() => {
              void ask();
            }}
          >
            {hasRun ? t("ask.askAgain") : t("ask.ask")}
          </Button>
        )}
      </div>
      {capBlocked && (
        <div
          role="alert"
          data-testid="cap-message"
          className="flex flex-col items-start gap-1 rounded-xl bg-warning px-3.5 py-2.5 text-warning-foreground"
        >
          <p>{t("ask.cost.capReached")}</p>
          <Link to="/history" className="underline underline-offset-4">
            {t("ask.cost.history")}
          </Link>
        </div>
      )}
      {tooLong && (
        <p role="alert" className="text-sm text-destructive">
          {t("assistant.question.tooLong", { max: MAX_QUESTION_CODE_POINTS })}
        </p>
      )}
      {noFiles && (
        <p className="text-sm text-muted-foreground">
          {t("ask.noFiles")}{" "}
          <Link to="/files" className="text-primary underline underline-offset-4">
            {t("ask.noFiles.link")}
          </Link>
        </p>
      )}
      {versions.isError && (
        <Alert variant="destructive">
          <AlertCircleIcon aria-hidden="true" />
          <AlertTitle>{t("assistant.index.error")}</AlertTitle>
        </Alert>
      )}
      {stream.cancelFailed && (
        <Alert variant="destructive">
          <AlertCircleIcon aria-hidden="true" />
          <AlertTitle>{t("assistant.cancel.error")}</AlertTitle>
        </Alert>
      )}
    </div>
  );

  let body: ReactNode = null;
  if (run.phase === "starting" || run.phase === "running") {
    body = (
      <>
        <p role="status" aria-live="polite" className="font-semibold">
          {stopId !== null
            ? t("ask.working", { stop: t(`ask.stop.${stopId}`) })
            : t("assistant.starting")}
        </p>
        {run.draft !== "" && (
          <div data-testid="draft" className="mt-3">
            <p dir="auto" className="whitespace-pre-wrap text-muted-foreground italic">
              {run.draft}
            </p>
            <p className="mt-1 text-sm text-muted-foreground">{t("ask.draft.checking")}</p>
          </div>
        )}
        {run.conn === "reconnecting" && (
          <p role="status" className="mt-3 text-sm text-muted-foreground">
            {t("assistant.conn.reconnecting")}
          </p>
        )}
        {run.conn === "failed" && (
          <div className="mt-3 flex flex-col items-start gap-2">
            <p role="alert" className="text-sm text-destructive">
              {t("assistant.conn.failed")}
            </p>
            <Button type="button" variant="outline" size="sm" onClick={stream.reconnect}>
              {t("assistant.reconnect")}
            </Button>
          </div>
        )}
      </>
    );
  } else if (run.phase === "completed" && response !== null) {
    if (response.status === "abstained") {
      const reason = response.abstention_reason;
      body = (
        <p role="status">
          {t("assistant.abstained")}{" "}
          {reason !== null && reason !== undefined && ABSTENTION_REASONS.includes(reason)
            ? t(`assistant.abstain.${reason}`)
            : t("assistant.abstain.generic")}
        </p>
      );
    } else {
      body = (
        <div className="flex flex-col gap-3">
          {response.status === "ungrounded" && (
            <p role="status" className="font-medium">
              {t("assistant.ungrounded")}
            </p>
          )}
          <p
            dir="auto"
            data-testid="answer-text"
            className="text-lg leading-relaxed whitespace-pre-wrap"
          >
            <AnswerText response={response} onChip={onChip} />
          </p>
          {response.citations.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold text-muted-foreground">
                {t("ask.sources")}
              </span>
              {response.citations.map((c, i) => (
                <Chip key={c.marker} index={i} label={showLabel(i + 1)} onChip={onChip} />
              ))}
            </div>
          )}
        </div>
      );
    }
  } else if (run.phase === "failed") {
    body = (
      <div role="alert" className="flex items-start gap-2 text-destructive">
        <AlertCircleIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
        <p>{errorText(run.failCode ?? "generic")}</p>
      </div>
    );
  } else if (run.phase === "cancelled") {
    body = <p role="status">{t("ask.stopped")}</p>;
  }

  const answerCard = hasRun && (
    <div data-testid="answer-card" className="min-h-[110px] rounded-[20px] bg-card p-[22px]">
      {body}
    </div>
  );

  const todayUsd = summary.data?.today.cost_usd;
  const monthUsd = summary.data?.month.cost_usd;
  const showSummary =
    ended &&
    summary.isSuccess &&
    !summary.isFetching &&
    todayUsd !== undefined &&
    monthUsd !== undefined;
  const costLine = showSummary && (
    <p
      data-testid="cost-line"
      className="flex flex-wrap items-center gap-x-3 text-[13px] text-muted-foreground"
    >
      <span>
        {t("ask.cost.line", {
          today:
            (summary.data?.today.unknown_cost ?? 0) > 0
              ? t("ask.flow.unknown")
              : formatSpent(todayUsd),
          month:
            (summary.data?.month.unknown_cost ?? 0) > 0
              ? t("ask.flow.unknown")
              : formatSpent(monthUsd),
        })}
      </span>
      {run.runId !== null && (
        <Link to="/cost" search={{ run: run.runId }} className="underline underline-offset-4">
          {t("ask.cost.details")}
        </Link>
      )}
    </p>
  );

  const flowNode = hasRun && (
    <LiveFlow
      flow={flow}
      placement={placement}
      hints={techniqueId !== "" ? { search: techniqueId } : {}}
      costs={
        <>
          {before ?? (beforeLabel !== null ? <BeforeCard label={beforeLabel} /> : null)}
          <AfterCard flow={flow} />
        </>
      }
    />
  );

  const citation = open !== null ? (response?.citations[open] ?? null) : null;
  const total = response?.citations.length ?? 0;

  return (
    <div
      className={cn(
        "mx-auto flex w-full flex-col gap-5",
        placement === "side"
          ? "max-w-[1200px] lg:grid lg:grid-cols-[minmax(0,1fr)_360px] lg:items-start"
          : "max-w-[820px]",
      )}
    >
      <div className="flex min-w-0 flex-col gap-5">
        {placement === "top" && flowNode}
        {heading}
        {answerCard}
        {costLine}
        {placement === "bottom" && flowNode}
        {composer}
        {!hasRun && (
          <Link
            to="/flow"
            className="self-start text-sm font-semibold text-primary underline underline-offset-4"
          >
            {t("ask.howItWorks")}
          </Link>
        )}
      </div>
      {placement === "side" && flowNode}
      <SourceDrawer
        client={client}
        citation={citation}
        number={open !== null ? open + 1 : 1}
        total={total}
        onClose={() => {
          setOpen(null);
        }}
        returnFocus={chipRef}
      />
    </div>
  );
}
