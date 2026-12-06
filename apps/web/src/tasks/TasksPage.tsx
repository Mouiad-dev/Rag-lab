import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { useMe } from "../components/useMe.ts";
import { PROJECT_ID } from "../config.ts";

type Job = components["schemas"]["JobListView"];
type Approval = components["schemas"]["ApprovalView"];
type ApprovalStatus = Approval["status"];

const ACTIVE = new Set(["queued", "running", "retry_wait"]);
const KNOWN_JOB_ERRORS = new Set(["unsupported_extractor"]);
const KNOWN_DECISION_ERRORS = new Set([
  "approval_expired",
  "approval_args_changed",
  "approval_not_pending",
  "approval_self_decision",
]);
const TABS: readonly ApprovalStatus[] = ["pending", "approved", "rejected", "expired"];
const PAGE_SIZE = 50;

interface Cursor {
  before: string;
  beforeId: string;
}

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

function countdown(expiresAt: string, now: number): string | null {
  const left = Math.floor((new Date(expiresAt).getTime() - now) / 1000);
  if (Number.isNaN(left) || left <= 0) return null;
  const h = Math.floor(left / 3600);
  const m = Math.floor((left % 3600) / 60);
  const s = left % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(h)}:${pad(m)}:${pad(s)}`;
}

function ConfirmDialog({
  title,
  confirmLabel,
  cancelLabel,
  onConfirm,
  onClose,
}: {
  title: string;
  confirmLabel: string;
  cancelLabel: string;
  onConfirm: () => void;
  onClose: () => void;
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
      <button type="button" ref={backRef} onClick={onClose}>
        {cancelLabel}
      </button>{" "}
      <button type="button" onClick={onConfirm}>
        {confirmLabel}
      </button>
    </div>
  );
}

function JobsSection({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [requested, setRequested] = useState<ReadonlySet<string>>(new Set());
  const [cancelError, setCancelError] = useState<string | null>(null);

  const jobs = useInfiniteQuery<
    Job[],
    Error,
    InfiniteData<Job[], Cursor | null>,
    string[],
    Cursor | null
  >({
    queryKey: ["tasks-jobs", PROJECT_ID],
    initialPageParam: null,
    queryFn: async ({ pageParam }) => {
      const query: { limit: number; before?: string; before_id?: string } = { limit: PAGE_SIZE };
      if (pageParam) {
        query.before = pageParam.before;
        query.before_id = pageParam.beforeId;
      }
      const { data, error, response } = await client.GET("/api/v1/projects/{project_id}/jobs", {
        params: { path: { project_id: PROJECT_ID }, query },
      });
      if (error || !data) throw failure(error, response.status);
      return data;
    },
    getNextPageParam: (last) => {
      const tail = last[last.length - 1];
      return last.length < PAGE_SIZE || !tail
        ? undefined
        : { before: tail.created_at, beforeId: tail.job_id };
    },
    refetchInterval: (query) => {
      const pages = query.state.data?.pages ?? [];
      return pages.some((p) => p.some((j) => ACTIVE.has(j.status))) ? 2000 : false;
    },
  });

  const cancel = useMutation({
    mutationFn: async (jobId: string) => {
      const { data, error, response } = await client.POST(
        "/api/v1/projects/{project_id}/jobs/{job_id}/cancel",
        { params: { path: { project_id: PROJECT_ID, job_id: jobId } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
    onSuccess: (job) => {
      setCancelError(null);
      if (ACTIVE.has(job.status)) {
        setRequested((prev) => new Set(prev).add(job.job_id));
      }
      void queryClient.invalidateQueries({ queryKey: ["tasks-jobs", PROJECT_ID] });
    },
    onError: () => {
      setCancelError(t("tasks.jobs.cancel.failed"));
    },
  });

  const all = jobs.data?.pages.flat() ?? [];
  const errorText = (code: string | null) => {
    if (code === null) return "";
    return KNOWN_JOB_ERRORS.has(code) ? t(`tasks.jobs.error.${code}`) : code;
  };
  const loadError =
    jobs.error instanceof ApiFailure && jobs.error.code === "engine_unavailable"
      ? t("tasks.jobs.engine_unavailable")
      : t("error.load");

  return (
    <section aria-labelledby="tasks-jobs-h">
      <h3 id="tasks-jobs-h">{t("tasks.jobs.title")}</h3>
      <p>{t("tasks.jobs.longnote")}</p>
      {jobs.isError && <p role="alert">{loadError}</p>}
      {cancelError !== null && <p role="alert">{cancelError}</p>}
      {jobs.isSuccess && all.length === 0 && <p>{t("tasks.jobs.empty")}</p>}
      {all.length > 0 && (
        <table aria-label={t("tasks.jobs.title")}>
          <thead>
            <tr>
              <th scope="col">{t("tasks.jobs.type")}</th>
              <th scope="col">{t("tasks.jobs.status")}</th>
              <th scope="col">{t("tasks.jobs.attempt")}</th>
              <th scope="col">{t("tasks.jobs.error")}</th>
              <th scope="col">{t("tasks.jobs.created")}</th>
              <th scope="col">{t("tasks.jobs.updated")}</th>
              <th scope="col">{t("tasks.jobs.actions")}</th>
            </tr>
          </thead>
          <tbody>
            {all.map((j) => (
              <tr key={j.job_id}>
                <td dir="auto">{j.job_type}</td>
                <td>
                  {t(`tasks.jobs.status.${j.status}`)}
                  {requested.has(j.job_id) && j.status === "running" && (
                    <> ({t("tasks.jobs.cancel.requested")})</>
                  )}
                </td>
                <td>{j.attempt}</td>
                <td>{errorText(j.error_code)}</td>
                <td>{fmt(j.created_at)}</td>
                <td>{fmt(j.updated_at)}</td>
                <td>
                  {ACTIVE.has(j.status) && !requested.has(j.job_id) && (
                    <button
                      type="button"
                      onClick={() => {
                        setConfirmId(j.job_id);
                      }}
                    >
                      {t("tasks.jobs.cancel")}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {jobs.hasNextPage && (
        <button
          type="button"
          disabled={jobs.isFetchingNextPage}
          onClick={() => void jobs.fetchNextPage()}
        >
          {t("tasks.jobs.more")}
        </button>
      )}
      {confirmId !== null && (
        <ConfirmDialog
          title={t("tasks.jobs.cancel.confirm")}
          confirmLabel={t("tasks.jobs.cancel.yes")}
          cancelLabel={t("tasks.jobs.cancel.no")}
          onClose={() => {
            setConfirmId(null);
          }}
          onConfirm={() => {
            cancel.mutate(confirmId);
            setConfirmId(null);
          }}
        />
      )}
    </section>
  );
}

function PolicyToggle({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const [failed, setFailed] = useState(false);
  const policy = useQuery({
    queryKey: ["tasks-approval-policy", PROJECT_ID],
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/approval-policy",
        { params: { path: { project_id: PROJECT_ID } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
  });
  const save = useMutation({
    mutationFn: async (allow: boolean) => {
      const { data, error, response } = await client.PUT(
        "/api/v1/projects/{project_id}/approval-policy",
        {
          params: { path: { project_id: PROJECT_ID } },
          body: { allow_self_approval: allow },
        },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
    onSuccess: () => {
      setFailed(false);
    },
    onError: () => {
      setFailed(true);
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["tasks-approval-policy", PROJECT_ID] });
    },
  });
  if (!policy.isSuccess) {
    return policy.isError ? <p role="alert">{t("tasks.policy.load_failed")}</p> : null;
  }
  const allowed = policy.data.allow_self_approval;
  return (
    <div role="group" aria-label={t("tasks.policy.title")}>
      <p>{allowed ? t("tasks.policy.allowed") : t("tasks.policy.refused")}</p>
      {failed && <p role="alert">{t("tasks.policy.save_failed")}</p>}
      <button
        type="button"
        disabled={save.isPending}
        onClick={() => {
          setConfirming(true);
        }}
      >
        {allowed ? t("tasks.policy.disable") : t("tasks.policy.enable")}
      </button>
      {confirming && (
        <ConfirmDialog
          title={allowed ? t("tasks.policy.confirm_disable") : t("tasks.policy.confirm_enable")}
          confirmLabel={t("tasks.policy.confirm_yes")}
          cancelLabel={t("tasks.policy.confirm_no")}
          onClose={() => {
            setConfirming(false);
          }}
          onConfirm={() => {
            save.mutate(!allowed);
            setConfirming(false);
          }}
        />
      )}
    </div>
  );
}

function ApprovalsSection({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const me = useMe(client);
  const isAdmin = me.data?.roles.includes("admin") === true;
  const [tab, setTab] = useState<ApprovalStatus>("pending");
  const [message, setMessage] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      clearInterval(id);
    };
  }, []);

  const list = useQuery({
    queryKey: ["tasks-approvals", PROJECT_ID, tab],
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/approvals",
        { params: { path: { project_id: PROJECT_ID }, query: { status: tab } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
    // Background tabs are not polled (refetchIntervalInBackground defaults to false).
    refetchInterval: tab === "pending" ? 5000 : false,
  });

  const decide = useMutation({
    mutationFn: async (v: { id: string; decision: "approve" | "reject"; sha: string }) => {
      const { data, error, response } = await client.POST(
        "/api/v1/projects/{project_id}/approvals/{approval_id}/decision",
        {
          params: { path: { project_id: PROJECT_ID, approval_id: v.id } },
          body: { decision: v.decision, args_sha256: v.sha },
        },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
    onSuccess: () => {
      setMessage(null);
    },
    onError: (err) => {
      const code = err instanceof ApiFailure ? err.code : "";
      setMessage(
        KNOWN_DECISION_ERRORS.has(code)
          ? t(`tasks.approvals.error.${code}`)
          : t("tasks.approvals.error.generic"),
      );
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["tasks-approvals", PROJECT_ID] });
    },
  });

  const items = list.data ?? [];
  return (
    <section aria-labelledby="tasks-approvals-h">
      <h3 id="tasks-approvals-h">{t("tasks.approvals.title")}</h3>
      <p>{t("tasks.approvals.note")}</p>
      {isAdmin && <PolicyToggle client={client} />}
      <div role="group" aria-label={t("tasks.approvals.tabs")}>
        {TABS.map((s) => (
          <button
            key={s}
            type="button"
            aria-pressed={tab === s}
            onClick={() => {
              setTab(s);
              setMessage(null);
            }}
          >
            {t(`tasks.approvals.tab.${s}`)}
          </button>
        ))}
      </div>
      {message !== null && <p role="alert">{message}</p>}
      {list.isError && <p role="alert">{t("error.load")}</p>}
      {list.isSuccess && items.length === 0 && <p>{t("tasks.approvals.empty")}</p>}
      <ul aria-label={t("tasks.approvals.title")}>
        {items.map((a) => {
          const left = countdown(a.expires_at, now);
          return (
            <li key={a.id}>
              <dl>
                <dt>{t("tasks.approvals.tool")}</dt>
                <dd dir="auto">{a.tool}</dd>
                <dt>{t("tasks.approvals.source")}</dt>
                <dd dir="auto">{a.source_id}</dd>
                <dt>{t("tasks.approvals.run")}</dt>
                <dd dir="auto">{a.run_id ?? t("tasks.approvals.run.none")}</dd>
                <dt>{t("tasks.approvals.status")}</dt>
                <dd>
                  {t(`tasks.approvals.tab.${a.status}`)}
                  {a.self_decided && (
                    <>
                      {" "}
                      <strong className="self-decided-badge">
                        [{t("tasks.approvals.self_decided")}]
                      </strong>
                    </>
                  )}
                </dd>
                <dt>{t("tasks.approvals.expires")}</dt>
                <dd>
                  {fmt(a.expires_at)}
                  {a.status === "pending" && left !== null && <> ({left})</>}
                </dd>
                <dt>{t("tasks.approvals.hash")}</dt>
                <dd>
                  <code>{a.args_sha256.slice(0, 12)}</code>
                </dd>
                <dt>{t("tasks.approvals.args")}</dt>
                <dd>
                  <pre dir="ltr">{a.args_json}</pre>
                </dd>
              </dl>
              {a.status === "pending" && (
                <p>
                  <button
                    type="button"
                    disabled={decide.isPending}
                    onClick={() => {
                      decide.mutate({ id: a.id, decision: "approve", sha: a.args_sha256 });
                    }}
                  >
                    {t("tasks.approvals.approve")}
                  </button>{" "}
                  <button
                    type="button"
                    disabled={decide.isPending}
                    onClick={() => {
                      decide.mutate({ id: a.id, decision: "reject", sha: a.args_sha256 });
                    }}
                  >
                    {t("tasks.approvals.reject")}
                  </button>
                </p>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export default function TasksPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  return (
    <section>
      <h2>{t("tasks.title")}</h2>
      <JobsSection client={client} />
      <ApprovalsSection client={client} />
    </section>
  );
}
