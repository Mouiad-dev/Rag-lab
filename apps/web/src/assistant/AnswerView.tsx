import type { ReactNode } from "react";
import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { AlertCircleIcon, ChevronDownIcon, InfoIcon, WifiOffIcon } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { sourceLink } from "../documents/sourceLink.ts";
import {
  ABSTENTION_REASONS,
  KNOWN_ERRORS,
  type Evidence,
  type RunResponse,
  type RunView,
} from "./runState.ts";

const MARKER_GROUP = /\[(S[1-9][0-9]?(?:\s*,\s*S[1-9][0-9]?)*)\]/g;

/** Splits answer text into text nodes and links for markers listed in `citations` only. */
export function renderAnswer(response: RunResponse): ReactNode[] {
  const answer = response.answer ?? "";
  const cited = new Map(response.citations.map((c) => [c.marker, c]));
  const out: ReactNode[] = [];
  let last = 0;
  let key = 0;
  for (const match of answer.matchAll(MARKER_GROUP)) {
    const index = match.index;
    if (index > last) out.push(answer.slice(last, index));
    const markers = (match[1] ?? "").split(",").map((m) => m.trim());
    markers.forEach((marker, i) => {
      if (i > 0) out.push(" ");
      const anchor = cited.get(marker)?.anchors[0];
      if (anchor === undefined) {
        out.push(`[${marker}]`);
        return;
      }
      const target = sourceLink(anchor);
      out.push(
        <Link
          key={key++}
          to={target.to}
          params={target.params}
          search={target.search}
          className="font-medium text-primary underline underline-offset-4"
        >
          {`[${marker}]`}
        </Link>,
      );
    });
    last = index + match[0].length;
  }
  if (last < answer.length) out.push(answer.slice(last));
  return out;
}

const STAGE_NAMES = new Set([
  "understanding",
  "retrieving",
  "picking",
  "generating",
  "checking_citations",
]);

function EvidencePanel({ evidence }: { evidence: Evidence[] }) {
  const { t } = useTranslation();
  if (evidence.length === 0) return null;
  return (
    <Collapsible defaultOpen className="rounded-lg border">
      <CollapsibleTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="group/evidence w-full justify-between"
        >
          <span>{t("assistant.evidence.toggle", { count: evidence.length })}</span>
          <ChevronDownIcon
            aria-hidden="true"
            className="group-data-[state=open]/evidence:rotate-180"
          />
        </Button>
      </CollapsibleTrigger>
      <CollapsibleContent>
        <section aria-label={t("assistant.evidence.title")} className="px-3 pb-3">
          <ol className="flex flex-col gap-2">
            {evidence.map((e) => (
              <li
                key={e.marker}
                data-testid="evidence-item"
                className="flex flex-col gap-1 rounded-md bg-muted/50 p-2 text-sm"
              >
                <p className="text-xs text-muted-foreground">
                  {t("assistant.evidence.rank", { rank: e.rank })} |{" "}
                  {t("assistant.evidence.score", { score: e.score.toFixed(4) })} |{" "}
                  {e.used ? t("assistant.evidence.used") : t("assistant.evidence.unused")}
                </p>
                {e.anchors.map((a) =>
                  a.exact ? (
                    <p key={a.anchor_id} dir="auto" className="break-words">
                      <q>{a.exact}</q>
                    </p>
                  ) : null,
                )}
              </li>
            ))}
          </ol>
        </section>
      </CollapsibleContent>
    </Collapsible>
  );
}

function CitationChips({ response }: { response: RunResponse }) {
  const { t } = useTranslation();
  if (response.citations.length === 0) return null;
  return (
    <ul aria-label={t("assistant.citations.title")} className="flex flex-wrap gap-2">
      {response.citations.map((c) => {
        const anchor = c.anchors[0];
        if (anchor === undefined) {
          return (
            <li key={c.marker}>
              <Badge variant="outline">{c.marker}</Badge>
            </li>
          );
        }
        const target = sourceLink(anchor);
        return (
          <li key={c.marker}>
            <Badge asChild variant="secondary">
              <Link
                to={target.to}
                params={target.params}
                search={target.search}
                aria-label={t("assistant.citations.open", { marker: c.marker })}
              >
                {c.marker}
              </Link>
            </Badge>
          </li>
        );
      })}
    </ul>
  );
}

export default function AnswerView({
  run,
  onReconnect,
}: {
  run: RunView;
  onReconnect?: (() => void) | undefined;
}) {
  const { t } = useTranslation();
  const errorText = (code: string) =>
    (KNOWN_ERRORS as readonly string[]).includes(code)
      ? t(`assistant.error.${code}`)
      : t("assistant.error.generic");
  const response = run.response;
  const abstained = response !== null && response.status === "abstained";
  const ungrounded = response !== null && response.status === "ungrounded";
  const reason = response?.abstention_reason;
  const statusLabel = abstained
    ? t("assistant.status.abstained")
    : ungrounded
      ? t("assistant.status.ungrounded")
      : t("assistant.status.answered");
  return (
    <div className="flex flex-col gap-3">
      {run.conn === "reconnecting" && (
        <Alert role="status" data-testid="conn-status">
          <WifiOffIcon aria-hidden="true" />
          <AlertTitle>{t("assistant.conn.reconnecting")}</AlertTitle>
        </Alert>
      )}
      {run.conn === "failed" && (
        <Alert variant="destructive" data-testid="conn-status">
          <AlertCircleIcon aria-hidden="true" />
          <AlertTitle>{t("assistant.conn.failed")}</AlertTitle>
          <AlertDescription>
            <p>{t("assistant.conn.failed.next")}</p>
            {run.phase === "running" && run.runId !== null && onReconnect !== undefined && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-2"
                onClick={onReconnect}
              >
                {t("assistant.reconnect")}
              </Button>
            )}
          </AlertDescription>
        </Alert>
      )}
      {run.stages.length > 0 && (
        <ol
          aria-label={t("assistant.stages.title")}
          aria-live="polite"
          className="flex flex-wrap gap-1.5"
        >
          {run.stages.map((s, i) => (
            <li key={s}>
              <Badge
                variant={
                  i === run.stages.length - 1 && run.phase === "running" ? "default" : "secondary"
                }
              >
                {STAGE_NAMES.has(s) ? t(`assistant.stage.${s}`) : s}
              </Badge>
            </li>
          ))}
        </ol>
      )}
      {run.draft !== "" && (
        <Card
          role="region"
          aria-label={t("assistant.draft.label")}
          data-testid="draft"
          className="border border-dashed bg-muted/40 ring-0"
        >
          <CardHeader>
            <CardTitle className="flex flex-wrap items-center gap-2">
              <Badge variant="outline">{t("assistant.draft.badge")}</Badge>
            </CardTitle>
            <p className="text-sm text-muted-foreground">{t("assistant.draft.checking")}</p>
          </CardHeader>
          <CardContent>
            <p dir="auto" className="whitespace-pre-wrap text-muted-foreground italic">
              {run.draft}
            </p>
          </CardContent>
        </Card>
      )}
      {run.approval !== null && run.phase === "running" && (
        <Alert role="status">
          <InfoIcon aria-hidden="true" />
          <AlertTitle>{t("assistant.approval.waiting")}</AlertTitle>
          <AlertDescription>
            <p>{t("assistant.approval.hint")}</p>
            <Link to="/tasks" className="underline underline-offset-4">
              {t("assistant.approval.link")}
            </Link>
          </AlertDescription>
        </Alert>
      )}
      {run.phase === "cancelled" && (
        <Alert role="status">
          <InfoIcon aria-hidden="true" />
          <AlertTitle>{t("assistant.cancelled")}</AlertTitle>
        </Alert>
      )}
      {run.phase === "failed" && (
        <Alert variant="destructive">
          <AlertCircleIcon aria-hidden="true" />
          <AlertTitle>{errorText(run.failCode ?? "generic")}</AlertTitle>
        </Alert>
      )}
      {/* Always mounted, so screen readers announce the result when the run completes. */}
      <p role="status" className="sr-only" data-testid="answer-status-live">
        {run.phase === "completed" && response !== null ? statusLabel : ""}
      </p>
      {run.phase === "completed" && response !== null && (
        <Card
          role="region"
          aria-label={t("assistant.answer.label")}
          data-testid="answer"
          className="border"
        >
          <CardHeader>
            <CardTitle className="flex flex-wrap items-center gap-2">
              <Badge variant={abstained || ungrounded ? "destructive" : "default"}>
                {statusLabel}
              </Badge>
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {abstained ? (
              <p role="status">
                {t("assistant.abstained")}{" "}
                {reason !== null && reason !== undefined && ABSTENTION_REASONS.includes(reason)
                  ? t(`assistant.abstain.${reason}`)
                  : t("assistant.abstain.generic")}
              </p>
            ) : (
              <>
                {ungrounded && (
                  <p role="status" className="font-medium">
                    {t("assistant.ungrounded")}
                  </p>
                )}
                <p dir="auto" className="whitespace-pre-wrap">
                  {renderAnswer(response)}
                </p>
                <CitationChips response={response} />
              </>
            )}
          </CardContent>
        </Card>
      )}
      <EvidencePanel evidence={run.evidence} />
    </div>
  );
}
