import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { AlertCircleIcon, CheckCircle2Icon, InfoIcon } from "lucide-react";
import { toast } from "sonner";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { EmptyState, LoadingState } from "@/components/states";
import { labelClass, textareaClass } from "@/components/fields";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { useMe } from "../components/useMe.ts";
import { PROJECT_ID } from "../config.ts";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector, type InspectorFacts } from "../inspector/InspectorContext.tsx";

type Proposal = components["schemas"]["Proposal"];
type Decision = components["schemas"]["DecisionView"];
type Status = Proposal["status"];
type Action = "accept" | "defer" | "reject";

const TABS: readonly Status[] = ["proposed", "deferred", "accepted", "rejected"];
const KNOWN_ERRORS = new Set([
  "proposal_already_decided",
  "proposal_decision_conflict",
  "storage_unavailable",
]);
const MAX_REASON = 1000;
const RUN_LIMIT = 20;

class ApiFailure extends Error {
  readonly code: string;
  constructor(code: string) {
    super(code);
    this.code = code;
  }
}

/** The API error envelope is {error: {code}}; anything else becomes a generic code. */
function failure(error: unknown, status: number): ApiFailure {
  const code = (error as { error?: { code?: unknown } } | undefined)?.error?.code;
  return new ApiFailure(typeof code === "string" ? code : `http_${String(status)}`);
}

function fmt(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

/** Only absolute http(s) URLs become links; everything else stays plain text. */
function safeHref(url: string): string | null {
  try {
    const u = new URL(url);
    return u.protocol === "http:" || u.protocol === "https:" ? u.href : null;
  } catch {
    return null;
  }
}

function loadMessage(error: unknown, t: (key: string) => string): string {
  return error instanceof ApiFailure && error.code === "storage_unavailable"
    ? t("scout.error.storage_unavailable")
    : t("error.load");
}

function ErrorAlert({ children }: { children: ReactNode }) {
  return (
    <Alert variant="destructive">
      <AlertCircleIcon aria-hidden="true" />
      <AlertTitle>{children}</AlertTitle>
    </Alert>
  );
}

/** The page content that goes inert while a decision dialog is open. */
const BehindContext = createContext<RefObject<HTMLElement | null> | null>(null);

function DecisionDialog({
  title,
  confirmLabel,
  cancelLabel,
  onConfirm,
  onClose,
  children,
}: {
  title: string;
  confirmLabel: string;
  cancelLabel: string;
  onConfirm: () => void;
  onClose: () => void;
  children?: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const backRef = useRef<HTMLButtonElement>(null);
  const behind = useContext(BehindContext);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    // The page behind the dialog cannot be reached by keyboard, pointer or screen reader.
    const page = behind?.current ?? null;
    page?.setAttribute("inert", "");
    backRef.current?.focus();
    return () => {
      page?.removeAttribute("inert");
      previous?.focus();
    };
  }, [behind]);
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      onClose();
      return;
    }
    if (e.key !== "Tab") return;
    const items = Array.from(ref.current?.querySelectorAll<HTMLElement>("button") ?? []);
    const first = items[0];
    const last = items[items.length - 1];
    if (!first || !last) return;
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      {/* Pressing outside must not move focus out of the dialog. */}
      <div
        data-testid="dialog-backdrop"
        aria-hidden="true"
        className="absolute inset-0 bg-black/50"
        onMouseDown={(e) => {
          e.preventDefault();
        }}
      />
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="relative flex w-full max-w-sm flex-col gap-4 rounded-xl bg-popover p-4 text-sm text-popover-foreground shadow-lg ring-1 ring-foreground/10"
        onKeyDown={onKeyDown}
      >
        <p className="font-medium">{title}</p>
        {children}
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" variant="outline" ref={backRef} onClick={onClose}>
            {cancelLabel}
          </Button>
          <Button type="button" onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

function DecisionRecord({ decision }: { decision: Decision }) {
  const { t } = useTranslation();
  return (
    <p>
      {t("scout.decidedBy", { actor: decision.actor, at: fmt(decision.decided_at) })}
      {decision.reason !== null && (
        <>
          {" "}
          {t("scout.reason")}: <span dir="auto">{decision.reason}</span>
        </>
      )}
    </p>
  );
}

function PatchView({ client, proposalId }: { client: ApiClient; proposalId: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [copyFailed, setCopyFailed] = useState(false);
  const patch = useQuery({
    queryKey: ["scout-patch", PROJECT_ID, proposalId],
    enabled: open,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/scout/proposals/{proposal_id}/catalogue-patch",
        { params: { path: { project_id: PROJECT_ID, proposal_id: proposalId } } },
      );
      if (error || !data) throw failure(error, response.status);
      return JSON.stringify(data, null, 2);
    },
  });
  const text = patch.data;
  return (
    <div className="flex flex-col gap-2">
      <div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            setOpen(true);
          }}
        >
          {t("scout.patch.show")}
        </Button>
      </div>
      {patch.isError && <ErrorAlert>{t("scout.error.patch")}</ErrorAlert>}
      {text !== undefined && (
        <>
          <p className="text-sm text-muted-foreground">{t("scout.patch.note")}</p>
          <pre
            dir="ltr"
            aria-label={t("scout.patch.label")}
            className="max-h-64 overflow-auto rounded-md bg-muted p-2 text-xs break-all whitespace-pre-wrap"
          >
            {text}
          </pre>
          <div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                setCopyFailed(false);
                navigator.clipboard.writeText(text).then(
                  () => {
                    setCopied(true);
                    toast.success(t("scout.patch.toast"));
                  },
                  () => {
                    setCopyFailed(true);
                  },
                );
              }}
            >
              {copied ? t("scout.patch.copied") : t("scout.patch.copy")}
            </Button>
          </div>
          {copyFailed && <ErrorAlert>{t("scout.patch.copyFailed")}</ErrorAlert>}
        </>
      )}
    </div>
  );
}

function ProposalCard({
  client,
  proposal,
  busy,
  onDecide,
}: {
  client: ApiClient;
  proposal: Proposal;
  busy: boolean;
  onDecide: (proposal: Proposal, action: Action, reason: string | null) => void;
}) {
  const { t } = useTranslation();
  const [pending, setPending] = useState<Action | null>(null);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const d = proposal.draft;
  const decided = proposal.status !== "proposed";
  const record = useQuery({
    queryKey: ["scout-decision", PROJECT_ID, proposal.proposal_id, proposal.status],
    enabled: decided,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/scout/proposals/{proposal_id}/decision",
        { params: { path: { project_id: PROJECT_ID, proposal_id: proposal.proposal_id } } },
      );
      if (response.status === 404) return null;
      if (error || !data) throw failure(error, response.status);
      return data;
    },
  });
  const canAct = proposal.status === "proposed" || proposal.status === "deferred";
  const trimmed = reason.trim();
  const reasonOk = trimmed.length >= 1 && reason.length <= MAX_REASON;
  const actions = (["accept", "defer", "reject"] as const).filter(
    (a) => !(proposal.status === "deferred" && a === "defer"),
  );
  const fields: [string, string, boolean][] = [
    ["category", d.category, true],
    ["family", d.family, true],
    ["phase", String(d.phase), false],
    ["mechanism", d.mechanism, true],
    ["acceptance", d.acceptance, true],
  ];

  return (
    <li>
      <Card>
        <CardHeader>
          <CardTitle>
            <h3 dir="auto" className="text-base font-semibold">
              {d.name}
            </h3>
          </CardTitle>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant={proposal.status === "proposed" ? "secondary" : "outline"}>
              {t(`scout.tab.${proposal.status}`)}
            </Badge>
          </div>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <dl className="grid grid-cols-1 gap-x-3 gap-y-1 sm:grid-cols-[auto_minmax(0,1fr)]">
            {fields.map(([key, value, auto]) => (
              <div key={key} className="contents">
                <dt className="text-muted-foreground">{t(`scout.field.${key}`)}</dt>
                <dd dir={auto ? "auto" : undefined}>{value}</dd>
              </div>
            ))}
            <dt className="text-muted-foreground">{t("scout.field.id")}</dt>
            <dd>
              <code className="break-all">{proposal.proposal_id}</code>
            </dd>
          </dl>
          <h4 className="font-medium">{t("scout.claims")}</h4>
          <ul className="flex list-disc flex-col gap-1 ps-5">
            {proposal.claims.map((c, i) => {
              const href = safeHref(c.source_url);
              return (
                <li key={`${c.source_url}-${String(i)}`} className="[overflow-wrap:anywhere]">
                  <span dir="auto">{c.text}</span>{" "}
                  {href !== null ? (
                    <a
                      href={href}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="underline underline-offset-4"
                    >
                      {c.source_url}
                    </a>
                  ) : (
                    <span dir="ltr">{c.source_url}</span>
                  )}
                </li>
              );
            })}
          </ul>
          {decided && record.data && <DecisionRecord decision={record.data} />}
          {decided && record.isError && <ErrorAlert>{t("error.load")}</ErrorAlert>}
          {proposal.status === "accepted" && (
            <PatchView client={client} proposalId={proposal.proposal_id} />
          )}
          {canAct && !rejecting && (
            <div className="flex flex-wrap gap-2">
              {actions.map((a) => (
                <Button
                  key={a}
                  type="button"
                  variant={a === "accept" ? "default" : "outline"}
                  disabled={busy}
                  onClick={() => {
                    if (a === "reject") setRejecting(true);
                    else setPending(a);
                  }}
                >
                  {t(`scout.action.${a}`)}
                </Button>
              ))}
            </div>
          )}
          {canAct && rejecting && (
            <div className="flex flex-col gap-2">
              <label className={labelClass}>
                {t("scout.reject.reason")}
                <textarea
                  dir="auto"
                  className={textareaClass}
                  value={reason}
                  onChange={(e) => {
                    setReason(e.target.value);
                  }}
                />
              </label>
              <p className="text-sm text-muted-foreground">
                {t("scout.reject.count", { n: reason.length, max: MAX_REASON })}
              </p>
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  disabled={!reasonOk || busy}
                  onClick={() => {
                    setPending("reject");
                  }}
                >
                  {t("scout.reject.submit")}
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => {
                    setRejecting(false);
                    setReason("");
                  }}
                >
                  {t("scout.dialog.no")}
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>
      {pending !== null && (
        <DecisionDialog
          title={t(`scout.dialog.${pending}`, { name: d.name })}
          confirmLabel={t(`scout.dialog.yes.${pending}`)}
          cancelLabel={t("scout.dialog.no")}
          onClose={() => {
            setPending(null);
          }}
          onConfirm={() => {
            const action = pending;
            setPending(null);
            setRejecting(false);
            setReason("");
            onDecide(proposal, action, action === "reject" ? trimmed : null);
          }}
        >
          {pending === "reject" && (
            <p dir="auto" className="rounded-md bg-muted p-2">
              {trimmed}
            </p>
          )}
        </DecisionDialog>
      )}
    </li>
  );
}

function ProposalsSection({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<Status>("proposed");
  const [message, setMessage] = useState<string | null>(null);
  const [result, setResult] = useState<{ proposal: Proposal; decision: Decision | null } | null>(
    null,
  );

  const list = useQuery({
    queryKey: ["scout-proposals", PROJECT_ID, tab],
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/scout/proposals",
        { params: { path: { project_id: PROJECT_ID }, query: { status: tab } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
  });

  const decide = useMutation({
    mutationFn: async (v: { proposal: Proposal; action: Action; reason: string | null }) => {
      const body: { decision: Action; reason?: string } = { decision: v.action };
      if (v.reason !== null) body.reason = v.reason;
      const { data, error, response } = await client.POST(
        "/api/v1/projects/{project_id}/scout/proposals/{proposal_id}/decision",
        {
          params: { path: { project_id: PROJECT_ID, proposal_id: v.proposal.proposal_id } },
          body,
        },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
    onSuccess: async (proposal) => {
      setMessage(null);
      const record = await client.GET(
        "/api/v1/projects/{project_id}/scout/proposals/{proposal_id}/decision",
        { params: { path: { project_id: PROJECT_ID, proposal_id: proposal.proposal_id } } },
      );
      setResult({ proposal, decision: record.data ?? null });
    },
    onError: (err) => {
      const code = err instanceof ApiFailure ? err.code : "";
      setResult(null);
      setMessage(KNOWN_ERRORS.has(code) ? t(`scout.error.${code}`) : t("scout.error.generic"));
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["scout-proposals", PROJECT_ID] });
      void queryClient.invalidateQueries({ queryKey: ["scout-decision", PROJECT_ID] });
    },
  });

  const items = Array.isArray(list.data) ? list.data : [];
  return (
    <section aria-labelledby="scout-proposals-h">
      <Card>
        <CardHeader>
          <CardTitle>
            <h2 id="scout-proposals-h" className="text-lg font-semibold">
              {t("scout.proposals.title")}
            </h2>
          </CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <Tabs
            value={tab}
            onValueChange={(value) => {
              setTab(value as Status);
              setMessage(null);
              setResult(null);
            }}
          >
            <TabsList aria-label={t("scout.tabs")}>
              {TABS.map((s) => (
                <TabsTrigger key={s} value={s}>
                  {t(`scout.tab.${s}`)}
                </TabsTrigger>
              ))}
            </TabsList>
            <TabsContent value={tab} className="flex flex-col gap-3 pt-2">
              {message !== null && <ErrorAlert>{message}</ErrorAlert>}
              {result !== null && (
                <Alert role="status">
                  <CheckCircle2Icon aria-hidden="true" />
                  <AlertDescription>
                    <p>
                      <span dir="auto">{result.proposal.draft.name}</span>:{" "}
                      {t("scout.result.status", {
                        status: t(`scout.tab.${result.proposal.status}`),
                      })}
                    </p>
                    {result.decision && <DecisionRecord decision={result.decision} />}
                  </AlertDescription>
                </Alert>
              )}
              {list.isPending && <LoadingState />}
              {list.isError && <ErrorAlert>{loadMessage(list.error, t)}</ErrorAlert>}
              {list.isSuccess && items.length === 0 && (
                <EmptyState
                  title={t("scout.proposals.empty")}
                  text={t("scout.proposals.empty_hint")}
                />
              )}
              <ul aria-label={t("scout.proposals.title")} className="flex flex-col gap-3">
                {items.map((p) => (
                  <ProposalCard
                    key={p.proposal_id}
                    client={client}
                    proposal={p}
                    busy={decide.isPending}
                    onDecide={(proposal, action, reason) => {
                      decide.mutate({ proposal, action, reason });
                    }}
                  />
                ))}
              </ul>
            </TabsContent>
          </Tabs>
        </CardContent>
      </Card>
    </section>
  );
}

function RunsSection({
  client,
  selected,
  onSelect,
}: {
  client: ApiClient;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const runs = useRuns(client);
  const detail = useQuery({
    queryKey: ["scout-run", PROJECT_ID, selected],
    enabled: selected !== null,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/scout/runs/{run_id}",
        { params: { path: { project_id: PROJECT_ID, run_id: selected ?? "" } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
  });
  const items = Array.isArray(runs.data) ? runs.data : [];
  return (
    <section aria-labelledby="scout-runs-h">
      <Card>
        <CardHeader>
          <CardTitle>
            <h2 id="scout-runs-h" className="text-lg font-semibold">
              {t("scout.runs.title")}
            </h2>
          </CardTitle>
          <p className="text-sm text-muted-foreground">{t("scout.runs.hint")}</p>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {runs.isPending && <LoadingState />}
          {runs.isError && <ErrorAlert>{loadMessage(runs.error, t)}</ErrorAlert>}
          {runs.isSuccess && items.length === 0 && (
            <EmptyState title={t("scout.runs.empty")} text={t("scout.runs.empty_hint")} />
          )}
          <ul aria-label={t("scout.runs.title")} className="flex flex-col gap-3">
            {items.map((r) => (
              <li key={r.run_id} className="rounded-lg border p-3">
                <dl className="grid grid-cols-1 gap-x-3 gap-y-1 sm:grid-cols-[auto_minmax(0,1fr)]">
                  <dt className="text-muted-foreground">{t("scout.run.started")}</dt>
                  <dd>{fmt(r.started_at)}</dd>
                  <dt className="text-muted-foreground">{t("scout.run.stop")}</dt>
                  <dd dir="auto">{r.stop_reason}</dd>
                  <dt className="text-muted-foreground">{t("scout.run.dry")}</dt>
                  <dd>{r.dry_run ? t("scout.yes") : t("scout.no")}</dd>
                  <dt className="text-muted-foreground">{t("scout.run.counts")}</dt>
                  <dd dir="ltr">
                    {Object.entries(r.counts)
                      .map(([k, v]) => `${k}: ${String(v)}`)
                      .join(", ")}
                  </dd>
                  <dt className="text-muted-foreground">{t("scout.run.usage")}</dt>
                  <dd>
                    {t("scout.run.usageValue", {
                      input: r.usage.input_tokens,
                      output: r.usage.output_tokens,
                      usd: r.usage.usd,
                    })}
                  </dd>
                </dl>
                <div className="mt-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    aria-pressed={selected === r.run_id}
                    onClick={() => {
                      onSelect(r.run_id);
                    }}
                  >
                    {t("scout.run.open")}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
          {selected !== null && detail.isError && <ErrorAlert>{t("error.load")}</ErrorAlert>}
          {detail.data !== undefined && (
            <div className="flex flex-col gap-1">
              <h3 className="font-medium">{t("scout.run.report")}</h3>
              <pre
                dir="auto"
                aria-label={t("scout.run.report")}
                className="max-h-96 overflow-auto rounded-md bg-muted p-2 text-xs break-words whitespace-pre-wrap"
              >
                {detail.data.markdown}
              </pre>
            </div>
          )}
        </CardContent>
      </Card>
    </section>
  );
}

function useRuns(client: ApiClient) {
  return useQuery({
    queryKey: ["scout-runs", PROJECT_ID],
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/scout/runs",
        { params: { path: { project_id: PROJECT_ID }, query: { limit: RUN_LIMIT } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
  });
}

export default function ScoutPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const behind = useRef<HTMLDivElement>(null);
  const me = useMe(client);
  const runs = useRuns(client);
  const [selectedRun, setSelectedRun] = useState<string | null>(null);
  const run = Array.isArray(runs.data)
    ? runs.data.find((r) => r.run_id === selectedRun)
    : undefined;

  // Usage comes from the selected run's ScoutUsage, exactly as the API sent it.
  const facts: InspectorFacts = run
    ? {
        modelUse: "unknown",
        usage: {
          inputTokens: run.usage.input_tokens,
          outputTokens: run.usage.output_tokens,
          costUsd: run.usage.usd,
        },
        note: t("scout.inspector.run"),
        raw: run.usage,
      }
    : { modelUse: "unknown", note: t("scout.inspector.none") };
  usePublishInspector("scout", facts);

  return (
    <div ref={behind}>
      <BehindContext.Provider value={behind}>
        <StepPage topic="scout" title={t("scout.title")}>
          <div className="flex flex-col gap-4">
            <Alert role="status">
              <InfoIcon aria-hidden="true" />
              <AlertDescription>
                <p>{t("scout.banner")}</p>
                <p>{t("scout.reviewerNote")}</p>
                {me.data?.mode === "dev" && <p>{t("scout.reviewerNote.dev")}</p>}
              </AlertDescription>
            </Alert>
            <ProposalsSection client={client} />
            <RunsSection client={client} selected={selectedRun} onSelect={setSelectedRun} />
          </div>
        </StepPage>
      </BehindContext.Provider>
    </div>
  );
}
