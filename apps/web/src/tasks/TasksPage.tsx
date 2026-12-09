import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { AlertCircleIcon } from "lucide-react";
import { Alert, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { EmptyState, LoadingState } from "@/components/states";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { useMe } from "../components/useMe.ts";
import { PROJECT_ID } from "../config.ts";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector } from "../inspector/InspectorContext.tsx";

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

/** The page content that goes inert while a confirm dialog is open. */
const BehindContext = createContext<RefObject<HTMLElement | null> | null>(null);

const JOB_BADGE: Record<string, "default" | "secondary" | "destructive" | "outline"> = {
  queued: "secondary",
  running: "secondary",
  retry_wait: "secondary",
  succeeded: "default",
  failed: "destructive",
  cancelled: "outline",
};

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
      <Card>
        <CardHeader>
          <CardTitle>
            <h2 id="tasks-jobs-h" className="text-lg font-semibold">
              {t("tasks.jobs.title")}
            </h2>
          </CardTitle>
          <p className="text-sm text-muted-foreground">{t("tasks.jobs.longnote")}</p>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {jobs.isPending && <LoadingState />}
          {jobs.isError && (
            <Alert variant="destructive">
              <AlertCircleIcon aria-hidden="true" />
              <AlertTitle>{loadError}</AlertTitle>
            </Alert>
          )}
          {cancelError !== null && (
            <Alert variant="destructive">
              <AlertCircleIcon aria-hidden="true" />
              <AlertTitle>{cancelError}</AlertTitle>
            </Alert>
          )}
          {jobs.isSuccess && all.length === 0 && <EmptyState title={t("tasks.jobs.empty")} />}
          {all.length > 0 && (
            <div className="overflow-x-auto">
              <table aria-label={t("tasks.jobs.title")} className="w-full text-sm">
                <thead>
                  <tr className="border-b text-muted-foreground">
                    {(
                      [
                        "type",
                        "status",
                        "attempt",
                        "error",
                        "created",
                        "updated",
                        "actions",
                      ] as const
                    ).map((col) => (
                      <th key={col} scope="col" className="px-2 py-1.5 text-start font-medium">
                        {t(`tasks.jobs.${col}`)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {all.map((j) => (
                    <tr key={j.job_id} className="border-b last:border-b-0">
                      <td dir="auto" className="px-2 py-1.5">
                        {j.job_type}
                      </td>
                      <td className="px-2 py-1.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge variant={JOB_BADGE[j.status] ?? "secondary"}>
                            {t(`tasks.jobs.status.${j.status}`)}
                          </Badge>
                          {requested.has(j.job_id) && j.status === "running" && (
                            <span className="text-xs text-muted-foreground">
                              {t("tasks.jobs.cancel.requested")}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-2 py-1.5">{j.attempt}</td>
                      <td className="px-2 py-1.5">{errorText(j.error_code)}</td>
                      <td className="px-2 py-1.5">{fmt(j.created_at)}</td>
                      <td className="px-2 py-1.5">{fmt(j.updated_at)}</td>
                      <td className="px-2 py-1.5">
                        {ACTIVE.has(j.status) && !requested.has(j.job_id) && (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={() => {
                              setConfirmId(j.job_id);
                            }}
                          >
                            {t("tasks.jobs.cancel")}
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {jobs.hasNextPage && (
            <div>
              <Button
                type="button"
                variant="outline"
                disabled={jobs.isFetchingNextPage}
                onClick={() => void jobs.fetchNextPage()}
              >
                {t("tasks.jobs.more")}
              </Button>
            </div>
          )}
        </CardContent>
      </Card>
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
    return policy.isError ? (
      <Alert variant="destructive">
        <AlertCircleIcon aria-hidden="true" />
        <AlertTitle>{t("tasks.policy.load_failed")}</AlertTitle>
      </Alert>
    ) : null;
  }
  const allowed = policy.data.allow_self_approval;
  return (
    <div
      role="group"
      aria-label={t("tasks.policy.title")}
      className="flex flex-col gap-2 rounded-lg border p-3"
    >
      <p className="font-medium">{t("tasks.policy.title")}</p>
      <label className="flex items-center gap-2">
        <input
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
  const [changedIds, setChangedIds] = useState<ReadonlySet<string>>(new Set());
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
    onError: (err, vars) => {
      const code = err instanceof ApiFailure ? err.code : "";
      if (code === "approval_args_changed") {
        setChangedIds((prev) => new Set(prev).add(vars.id));
      }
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
      <Card>
        <CardHeader>
          <CardTitle>
            <h2 id="tasks-approvals-h" className="text-lg font-semibold">
              {t("tasks.approvals.title")}
            </h2>
          </CardTitle>
          <p className="text-sm text-muted-foreground">{t("tasks.approvals.note")}</p>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {isAdmin && <PolicyToggle client={client} />}
          <Tabs
            value={tab}
            onValueChange={(value) => {
              setTab(value as ApprovalStatus);
              setMessage(null);
            }}
          >
            <TabsList aria-label={t("tasks.approvals.tabs")}>
              {TABS.map((s) => (
                <TabsTrigger key={s} value={s}>
                  {t(`tasks.approvals.tab.${s}`)}
                </TabsTrigger>
              ))}
            </TabsList>
            <TabsContent value={tab} className="flex flex-col gap-3 pt-2">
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
                </Alert>
              )}
              {list.isSuccess && items.length === 0 && (
                <EmptyState title={t("tasks.approvals.empty")} />
              )}
              <ul aria-label={t("tasks.approvals.title")} className="flex flex-col gap-3">
                {items.map((a) => {
                  const left = countdown(a.expires_at, now);
                  return (
                    <li key={a.id} className="rounded-lg border p-3">
                      <div className="mb-2 flex flex-wrap items-center gap-1.5">
                        <Badge variant={a.status === "expired" ? "destructive" : "secondary"}>
                          {t(`tasks.approvals.tab.${a.status}`)}
                        </Badge>
                        {a.self_decided && (
                          <Badge variant="destructive">[{t("tasks.approvals.self_decided")}]</Badge>
                        )}
                        {changedIds.has(a.id) && (
                          <Badge variant="destructive">{t("tasks.approvals.args_changed")}</Badge>
                        )}
                      </div>
                      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                        <dt className="text-muted-foreground">{t("tasks.approvals.tool")}</dt>
                        <dd dir="auto" className="font-medium">
                          {a.tool}
                        </dd>
                        <dt className="text-muted-foreground">{t("tasks.approvals.source")}</dt>
                        <dd dir="auto">{a.source_id}</dd>
                        <dt className="text-muted-foreground">{t("tasks.approvals.run")}</dt>
                        <dd dir="auto">{a.run_id ?? t("tasks.approvals.run.none")}</dd>
                        <dt className="text-muted-foreground">{t("tasks.approvals.expires")}</dt>
                        <dd>
                          {fmt(a.expires_at)}
                          {a.status === "pending" && left !== null && <> ({left})</>}
                        </dd>
                        <dt className="text-muted-foreground">{t("tasks.approvals.hash")}</dt>
                        <dd>
                          <code>{a.args_sha256.slice(0, 12)}</code>
                        </dd>
                        <dt className="text-muted-foreground">{t("tasks.approvals.args")}</dt>
                        <dd className="min-w-0">
                          <pre
                            dir="ltr"
                            className="max-h-40 overflow-auto rounded-md bg-muted p-2 text-xs break-all whitespace-pre-wrap"
                          >
                            {a.args_json}
                          </pre>
                        </dd>
                      </dl>
                      {a.status === "pending" && (
                        <div className="mt-3 flex flex-wrap gap-2">
                          <Button
                            type="button"
                            disabled={decide.isPending}
                            onClick={() => {
                              decide.mutate({ id: a.id, decision: "approve", sha: a.args_sha256 });
                            }}
                          >
                            {t("tasks.approvals.approve")}
                          </Button>
                          <Button
                            type="button"
                            variant="outline"
                            disabled={decide.isPending}
                            onClick={() => {
                              decide.mutate({ id: a.id, decision: "reject", sha: a.args_sha256 });
                            }}
                          >
                            {t("tasks.approvals.reject")}
                          </Button>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </TabsContent>
          </Tabs>
        </CardContent>
      </Card>
    </section>
  );
}

export default function TasksPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const behind = useRef<HTMLDivElement>(null);
  usePublishInspector("tasks", {
    modelUse: "none",
    settings: { approval_binds: t("tasks.inspector.binds") },
  });
  return (
    <div ref={behind}>
      <BehindContext.Provider value={behind}>
        <StepPage topic="tasks" title={t("tasks.title")}>
          <div className="flex flex-col gap-4">
            <JobsSection client={client} />
            <ApprovalsSection client={client} />
          </div>
        </StepPage>
      </BehindContext.Provider>
    </div>
  );
}
