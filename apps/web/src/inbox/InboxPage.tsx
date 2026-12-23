import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { AlertCircleIcon } from "lucide-react";
import { Alert, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, LoadingState } from "@/components/states";
import type { ApiClient } from "../api/client.ts";
import { PageTitle } from "../components/PageHeadingLevel.tsx";
import { useMe } from "../components/useMe.ts";
import ConfirmDialog from "../users/ConfirmDialog.tsx";
import {
  ACTIVE_JOB_STATUSES,
  APPROVAL_STATUSES,
  ApiFailure,
  KNOWN_DECISION_ERRORS,
  useApprovalPolicy,
  useApprovals,
  useCancelJob,
  useDecideApproval,
  useJobs,
  useSetApprovalPolicy,
  type Approval,
  type ApprovalStatus,
} from "./inboxApi.ts";

const DOT = "\u00b7";

type Section = "approvals" | "tasks";

const JOB_TITLES: Record<string, string> = {
  "extraction.run": "inbox.tasks.type.extraction",
  "index.build": "inbox.tasks.type.index",
  "experiment.run": "inbox.tasks.type.experiment",
  "scout.run": "inbox.tasks.type.scout",
};
const KNOWN_JOB_STATUSES = new Set([
  "queued",
  "running",
  "retry_wait",
  "succeeded",
  "failed",
  "cancelled",
]);
const KNOWN_JOB_ERRORS = new Set(["unsupported_extractor"]);

const PILL = "inline-block rounded-full px-2.5 py-0.5 text-xs font-bold whitespace-nowrap";
const PILL_ON = "bg-primary text-primary-foreground";
const PILL_OFF = "bg-muted text-foreground hover:bg-muted/70";

interface Pending {
  row: Approval;
  decision: "approve" | "reject";
}

function PolicyCard({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const policy = useApprovalPolicy(client);
  const save = useSetApprovalPolicy(client);
  const [confirming, setConfirming] = useState(false);
  const [failed, setFailed] = useState(false);
  const switchRef = useRef<HTMLInputElement>(null);
  if (!policy.isSuccess) {
    return policy.isError ? (
      <Alert variant="destructive">
        <AlertCircleIcon aria-hidden="true" />
        <AlertTitle>{t("tasks.policy.load_failed")}</AlertTitle>
      </Alert>
    ) : null;
  }
  const allowed = policy.data.allow_self_approval;
  return (
    <Card role="group" aria-label={t("tasks.policy.title")} className="gap-2 px-4">
      <p className="font-bold">{t("tasks.policy.title")}</p>
      <label className="flex items-center gap-2">
        <input
          ref={switchRef}
          type="checkbox"
          role="switch"
          checked={allowed}
          disabled={save.isPending}
          className="relative h-5 w-9 shrink-0 cursor-pointer appearance-none rounded-full border border-field-border bg-input transition-colors outline-none before:absolute before:start-0.5 before:top-0.5 before:size-3.5 before:rounded-full before:bg-background before:transition-transform checked:border-primary checked:bg-primary checked:before:translate-x-4 focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 rtl:checked:before:-translate-x-4"
          onChange={() => {
            setConfirming(true);
          }}
        />
        <span>{t("tasks.policy.switch")}</span>
      </label>
      <p className="text-sm text-muted-foreground">
        {allowed ? t("tasks.policy.allowed") : t("tasks.policy.refused")}
      </p>
      {failed && (
        <Alert variant="destructive">
          <AlertCircleIcon aria-hidden="true" />
          <AlertTitle>{t("tasks.policy.save_failed")}</AlertTitle>
        </Alert>
      )}
      {confirming && (
        <ConfirmDialog
          title={t("tasks.policy.title")}
          body={allowed ? t("tasks.policy.confirm_disable") : t("tasks.policy.confirm_enable")}
          confirmLabel={t("tasks.policy.confirm_yes")}
          onClose={() => {
            setConfirming(false);
          }}
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            switchRef.current?.focus();
          }}
          onConfirm={() => {
            save.mutate(!allowed, {
              onSuccess: () => {
                setFailed(false);
              },
              onError: () => {
                setFailed(true);
              },
            });
            setConfirming(false);
          }}
        />
      )}
    </Card>
  );
}

function ApprovalsTab({ client }: { client: ApiClient }) {
  const { t, i18n } = useTranslation();
  const me = useMe(client);
  const isAdmin = me.data?.roles.includes("admin") === true;
  const [status, setStatus] = useState<ApprovalStatus>("pending");
  const [message, setMessage] = useState<string | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const list = useApprovals(client, status);
  const policy = useApprovalPolicy(client, me.isSuccess);
  const decide = useDecideApproval(client);
  const allowSelf = policy.data?.allow_self_approval === true;
  const actorId = me.data?.actor_id;
  const fmt = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });
  const when = (iso: string) => {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : fmt.format(d);
  };

  const confirm = () => {
    if (pending === null) return;
    const { row, decision } = pending;
    decide.mutate(
      { id: row.id, decision, sha: row.args_sha256 },
      {
        onSuccess: () => {
          setMessage(null);
        },
        onError: (err) => {
          const code = err instanceof ApiFailure ? err.code : "";
          setMessage(
            KNOWN_DECISION_ERRORS.has(code) ? t(`inbox.error.${code}`) : t("inbox.error.generic"),
          );
        },
        onSettled: () => {
          setPending(null);
        },
      },
    );
  };

  const items = list.data ?? [];
  return (
    <div className="flex flex-col gap-3.5">
      <div role="group" aria-label={t("inbox.filter")} className="flex flex-wrap gap-2">
        {APPROVAL_STATUSES.map((s) => (
          <button
            key={s}
            type="button"
            aria-pressed={status === s}
            className={`${PILL} ${status === s ? PILL_ON : PILL_OFF}`}
            onClick={() => {
              setStatus(s);
              setMessage(null);
            }}
          >
            {t(`inbox.status.${s}`)}
          </button>
        ))}
      </div>
      {message !== null && (
        <Alert variant="destructive">
          <AlertCircleIcon aria-hidden="true" />
          <AlertTitle>{message}</AlertTitle>
        </Alert>
      )}
      {list.isPending && <LoadingState />}
      {list.isError && (
        <Alert variant="destructive">
          <AlertCircleIcon aria-hidden="true" />
          <AlertTitle>{t("error.load")}</AlertTitle>
          <div className="col-start-2 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                void list.refetch();
              }}
            >
              {t("inbox.retry")}
            </Button>
          </div>
        </Alert>
      )}
      {list.isSuccess && items.length === 0 && <EmptyState title={t("inbox.empty")} />}
      {items.length > 0 && (
        <ul aria-label={t("inbox.approvals")} className="m-0 flex list-none flex-col gap-3 p-0">
          {items.map((a) => {
            const isSelf = actorId !== undefined && actorId === a.call_actor;
            const blocked = isSelf && !allowSelf;
            return (
              <li key={a.id}>
                <Card className="gap-2 px-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p dir="auto" className="m-0 font-bold">
                      {t("inbox.use", { tool: a.tool })}
                    </p>
                    <span
                      className={`${PILL} ${a.status === "expired" ? "bg-danger text-danger-foreground" : "bg-muted text-foreground"}`}
                    >
                      {t(`inbox.status.${a.status}`)}
                    </span>
                  </div>
                  <p dir="auto" className="m-0 text-sm text-muted-foreground">
                    {t("inbox.askedBy", { call_actor: a.call_actor })}
                  </p>
                  <p className="m-0 text-sm text-muted-foreground">
                    {when(a.requested_at)} {DOT} {t("inbox.ends", { expires: when(a.expires_at) })}
                  </p>
                  {a.status === "pending" && (
                    <>
                      <div className="flex flex-wrap gap-2">
                        <Button
                          type="button"
                          variant="pill"
                          disabled={blocked}
                          onClick={(e) => {
                            opener.current = e.currentTarget;
                            setPending({ row: a, decision: "approve" });
                          }}
                        >
                          {t("inbox.approve")}
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          disabled={blocked}
                          onClick={(e) => {
                            opener.current = e.currentTarget;
                            setPending({ row: a, decision: "reject" });
                          }}
                        >
                          {t("inbox.reject")}
                        </Button>
                      </div>
                      {blocked && (
                        <p className="m-0 text-sm text-muted-foreground">{t("inbox.selfHint")}</p>
                      )}
                    </>
                  )}
                </Card>
              </li>
            );
          })}
        </ul>
      )}
      {isAdmin && <PolicyCard client={client} />}
      {pending !== null && (
        <ConfirmDialog
          title={t(
            pending.decision === "approve" ? "inbox.confirm.approve" : "inbox.confirm.reject",
          )}
          body={t("inbox.confirm.body", {
            tool: pending.row.tool,
            call_actor: pending.row.call_actor,
          })}
          confirmLabel={t(pending.decision === "approve" ? "inbox.approve" : "inbox.reject")}
          danger={pending.decision === "reject"}
          pending={decide.isPending}
          onConfirm={confirm}
          onClose={() => {
            setPending(null);
          }}
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            opener.current?.focus();
          }}
        >
          <pre
            dir="ltr"
            aria-label={t("inbox.args")}
            className="m-0 max-h-40 overflow-auto rounded-md bg-muted p-2 text-xs break-all whitespace-pre-wrap"
          >
            {pending.row.args_json}
          </pre>
        </ConfirmDialog>
      )}
    </div>
  );
}

function TasksTab({ client }: { client: ApiClient }) {
  const { t, i18n } = useTranslation();
  const jobs = useJobs(client);
  const cancel = useCancelJob(client);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  // Job id -> the status it had when cancel was asked; "Cancel asked" shows until that changes.
  const [asked, setAsked] = useState<ReadonlyMap<string, string>>(new Map());
  const [cancelError, setCancelError] = useState(false);
  const opener = useRef<HTMLElement | null>(null);
  const fmt = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });
  const when = (iso: string) => {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : fmt.format(d);
  };
  const all = jobs.data?.pages.flat() ?? [];
  const loadError =
    jobs.error instanceof ApiFailure && jobs.error.code === "engine_unavailable"
      ? t("inbox.tasks.engineUnavailable")
      : t("error.load");

  const confirm = () => {
    if (confirmId === null) return;
    const id = confirmId;
    cancel.mutate(id, {
      onSuccess: (job) => {
        setCancelError(false);
        if (ACTIVE_JOB_STATUSES.has(job.status)) {
          setAsked((prev) => new Map(prev).set(job.job_id, job.status));
        }
      },
      onError: () => {
        setCancelError(true);
      },
    });
    setConfirmId(null);
  };

  return (
    <div className="flex flex-col gap-3.5">
      <p className="m-0 text-sm text-muted-foreground">{t("inbox.tasks.note")}</p>
      {cancelError && (
        <Alert variant="destructive">
          <AlertCircleIcon aria-hidden="true" />
          <AlertTitle>{t("inbox.tasks.cancelFailed")}</AlertTitle>
        </Alert>
      )}
      {jobs.isPending && <LoadingState />}
      {jobs.isError && (
        <Alert variant="destructive">
          <AlertCircleIcon aria-hidden="true" />
          <AlertTitle>{loadError}</AlertTitle>
          <div className="col-start-2 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                void jobs.refetch();
              }}
            >
              {t("inbox.retry")}
            </Button>
          </div>
        </Alert>
      )}
      {jobs.isSuccess && all.length === 0 && <EmptyState title={t("inbox.tasks.empty")} />}
      {all.length > 0 && (
        <ul aria-label={t("inbox.tab.tasks")} className="m-0 flex list-none flex-col gap-3 p-0">
          {all.map((j) => {
            const titleKey = JOB_TITLES[j.job_type];
            const isAsked = asked.get(j.job_id) === j.status;
            const failedPill = j.status === "failed";
            return (
              <li key={j.job_id}>
                <Card className="gap-2 px-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p dir="auto" className="m-0 font-bold">
                      {titleKey === undefined ? j.job_type : t(titleKey)}
                    </p>
                    <span
                      className={`${PILL} ${failedPill ? "bg-danger text-danger-foreground" : "bg-muted text-foreground"}`}
                    >
                      {KNOWN_JOB_STATUSES.has(j.status)
                        ? t(`inbox.tasks.status.${j.status}`)
                        : j.status}
                    </span>
                  </div>
                  <p className="m-0 text-sm text-muted-foreground">{t("inbox.tasks.startedBy")}</p>
                  <p className="m-0 text-sm text-muted-foreground">
                    {when(j.created_at)}
                    {j.attempt > 1 && ` ${DOT} ${t("inbox.tasks.attempt", { n: j.attempt })}`}
                  </p>
                  {j.error_code !== null && (
                    <p dir="auto" className="m-0 text-sm text-muted-foreground">
                      {KNOWN_JOB_ERRORS.has(j.error_code)
                        ? t(`inbox.tasks.error.${j.error_code}`)
                        : j.error_code}
                    </p>
                  )}
                  {ACTIVE_JOB_STATUSES.has(j.status) && (
                    <div className="flex flex-wrap items-center gap-2">
                      {isAsked ? (
                        <span className="text-sm text-muted-foreground">
                          {t("inbox.tasks.cancelAsked")}
                        </span>
                      ) : (
                        <Button
                          type="button"
                          variant="outline"
                          onClick={(e) => {
                            opener.current = e.currentTarget;
                            setConfirmId(j.job_id);
                          }}
                        >
                          {t("inbox.tasks.cancel")}
                        </Button>
                      )}
                    </div>
                  )}
                </Card>
              </li>
            );
          })}
        </ul>
      )}
      {jobs.hasNextPage && (
        <div>
          <Button
            type="button"
            variant="outline"
            disabled={jobs.isFetchingNextPage}
            onClick={() => void jobs.fetchNextPage()}
          >
            {t("inbox.tasks.more")}
          </Button>
        </div>
      )}
      {confirmId !== null && (
        <ConfirmDialog
          title={t("inbox.tasks.confirmTitle")}
          body={t("inbox.tasks.confirmBody")}
          confirmLabel={t("inbox.tasks.confirmYes")}
          danger
          onConfirm={confirm}
          onClose={() => {
            setConfirmId(null);
          }}
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            opener.current?.focus();
          }}
        />
      )}
    </div>
  );
}

export default function InboxPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const [section, setSection] = useState<Section>("approvals");
  const count = useApprovals(client, "pending").data?.length ?? 0;
  return (
    <section className="flex flex-col gap-3.5">
      <header className="flex flex-col gap-1">
        <PageTitle className="text-[28px] font-extrabold">{t("inbox.title")}</PageTitle>
        <p className="m-0 text-sm text-muted-foreground">{t("inbox.sub")}</p>
      </header>
      <div role="group" aria-label={t("inbox.sections")} className="flex flex-wrap gap-2">
        {(["approvals", "tasks"] as const).map((s) => (
          <button
            key={s}
            type="button"
            aria-pressed={section === s}
            className={`${PILL} h-9 px-4 text-sm ${section === s ? PILL_ON : PILL_OFF}`}
            onClick={() => {
              setSection(s);
            }}
          >
            {t(`inbox.tab.${s}`)}
            {s === "approvals" && count > 0 ? ` (${String(count)})` : ""}
          </button>
        ))}
      </div>
      {section === "approvals" ? <ApprovalsTab client={client} /> : <TasksTab client={client} />}
    </section>
  );
}
