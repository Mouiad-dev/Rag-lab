import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";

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
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    backRef.current?.focus();
    return () => {
      previous?.focus();
    };
  }, []);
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
  return (
    <div
      ref={ref}
      role="dialog"
      aria-modal="true"
      aria-label={title}
      className="tasks-dialog"
      onKeyDown={onKeyDown}
    >
      <p>{title}</p>
      {children}
      <button type="button" ref={backRef} onClick={onClose}>
        {cancelLabel}
      </button>{" "}
      <button type="button" onClick={onConfirm}>
        {confirmLabel}
      </button>
    </div>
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
    <div>
      <button
        type="button"
        onClick={() => {
          setOpen(true);
        }}
      >
        {t("scout.patch.show")}
      </button>
      {patch.isError && <p role="alert">{t("scout.error.patch")}</p>}
      {text !== undefined && (
        <>
          <p>{t("scout.patch.note")}</p>
          <pre dir="ltr" aria-label={t("scout.patch.label")}>
            {text}
          </pre>
          <button
            type="button"
            onClick={() => {
              setCopyFailed(false);
              navigator.clipboard.writeText(text).then(
                () => {
                  setCopied(true);
                },
                () => {
                  setCopyFailed(true);
                },
              );
            }}
          >
            {copied ? t("scout.patch.copied") : t("scout.patch.copy")}
          </button>
          {copyFailed && <p role="alert">{t("scout.patch.copyFailed")}</p>}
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

  return (
    <li>
      <h4 dir="auto">{d.name}</h4>
      <dl>
        <dt>{t("scout.field.status")}</dt>
        <dd>{t(`scout.tab.${proposal.status}`)}</dd>
        <dt>{t("scout.field.category")}</dt>
        <dd dir="auto">{d.category}</dd>
        <dt>{t("scout.field.family")}</dt>
        <dd dir="auto">{d.family}</dd>
        <dt>{t("scout.field.phase")}</dt>
        <dd>{d.phase}</dd>
        <dt>{t("scout.field.mechanism")}</dt>
        <dd dir="auto">{d.mechanism}</dd>
        <dt>{t("scout.field.acceptance")}</dt>
        <dd dir="auto">{d.acceptance}</dd>
        <dt>{t("scout.field.id")}</dt>
        <dd>
          <code>{proposal.proposal_id}</code>
        </dd>
      </dl>
      <h5>{t("scout.claims")}</h5>
      <ul>
        {proposal.claims.map((c, i) => {
          const href = safeHref(c.source_url);
          return (
            <li key={`${c.source_url}-${String(i)}`}>
              <span dir="auto">{c.text}</span>{" "}
              {href !== null ? (
                <a href={href} target="_blank" rel="noopener noreferrer">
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
      {decided && record.isError && <p role="alert">{t("error.load")}</p>}
      {proposal.status === "accepted" && (
        <PatchView client={client} proposalId={proposal.proposal_id} />
      )}
      {canAct && !rejecting && (
        <p>
          {actions.map((a) => (
            <button
              key={a}
              type="button"
              disabled={busy}
              onClick={() => {
                if (a === "reject") setRejecting(true);
                else setPending(a);
              }}
            >
              {t(`scout.action.${a}`)}
            </button>
          ))}
        </p>
      )}
      {canAct && rejecting && (
        <div>
          <label>
            {t("scout.reject.reason")}
            <textarea
              dir="auto"
              value={reason}
              onChange={(e) => {
                setReason(e.target.value);
              }}
            />
          </label>
          <p>{t("scout.reject.count", { n: reason.length, max: MAX_REASON })}</p>
          <button
            type="button"
            disabled={!reasonOk || busy}
            onClick={() => {
              setPending("reject");
            }}
          >
            {t("scout.reject.submit")}
          </button>{" "}
          <button
            type="button"
            onClick={() => {
              setRejecting(false);
              setReason("");
            }}
          >
            {t("scout.dialog.no")}
          </button>
        </div>
      )}
      {pending !== null && (
        <DecisionDialog
          title={t(`scout.dialog.${pending}`, { name: d.name })}
          confirmLabel={t("scout.dialog.yes")}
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
          {pending === "reject" && <p dir="auto">{trimmed}</p>}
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
      <h3 id="scout-proposals-h">{t("scout.proposals.title")}</h3>
      <div role="group" aria-label={t("scout.tabs")}>
        {TABS.map((s) => (
          <button
            key={s}
            type="button"
            aria-pressed={tab === s}
            onClick={() => {
              setTab(s);
              setMessage(null);
              setResult(null);
            }}
          >
            {t(`scout.tab.${s}`)}
          </button>
        ))}
      </div>
      {message !== null && <p role="alert">{message}</p>}
      {result !== null && (
        <div role="status">
          <p>
            <span dir="auto">{result.proposal.draft.name}</span>:{" "}
            {t("scout.result.status", { status: t(`scout.tab.${result.proposal.status}`) })}
          </p>
          {result.decision && <DecisionRecord decision={result.decision} />}
        </div>
      )}
      {list.isError && <p role="alert">{loadMessage(list.error, t)}</p>}
      {list.isSuccess && items.length === 0 && <p>{t("scout.proposals.empty")}</p>}
      <ul aria-label={t("scout.proposals.title")}>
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
    </section>
  );
}

function RunsSection({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<string | null>(null);
  const runs = useQuery({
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
      <h3 id="scout-runs-h">{t("scout.runs.title")}</h3>
      {runs.isError && <p role="alert">{loadMessage(runs.error, t)}</p>}
      {runs.isSuccess && items.length === 0 && <p>{t("scout.runs.empty")}</p>}
      <ul aria-label={t("scout.runs.title")}>
        {items.map((r) => (
          <li key={r.run_id}>
            <dl>
              <dt>{t("scout.run.started")}</dt>
              <dd>{fmt(r.started_at)}</dd>
              <dt>{t("scout.run.stop")}</dt>
              <dd dir="auto">{r.stop_reason}</dd>
              <dt>{t("scout.run.dry")}</dt>
              <dd>{r.dry_run ? t("scout.yes") : t("scout.no")}</dd>
              <dt>{t("scout.run.counts")}</dt>
              <dd dir="ltr">
                {Object.entries(r.counts)
                  .map(([k, v]) => `${k}: ${String(v)}`)
                  .join(", ")}
              </dd>
              <dt>{t("scout.run.usage")}</dt>
              <dd>
                {t("scout.run.usageValue", {
                  input: r.usage.input_tokens,
                  output: r.usage.output_tokens,
                  usd: r.usage.usd,
                })}
              </dd>
            </dl>
            <button
              type="button"
              aria-pressed={selected === r.run_id}
              onClick={() => {
                setSelected(r.run_id);
              }}
            >
              {t("scout.run.open")}
            </button>
          </li>
        ))}
      </ul>
      {selected !== null && detail.isError && <p role="alert">{t("error.load")}</p>}
      {detail.data !== undefined && (
        <div>
          <h4>{t("scout.run.report")}</h4>
          <pre dir="auto" aria-label={t("scout.run.report")}>
            {detail.data.markdown}
          </pre>
        </div>
      )}
    </section>
  );
}

export default function ScoutPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  return (
    <section>
      <h1>{t("scout.title")}</h1>
      <p>{t("scout.banner")}</p>
      <p>{t("scout.reviewerNote")}</p>
      <ProposalsSection client={client} />
      <RunsSection client={client} />
    </section>
  );
}
