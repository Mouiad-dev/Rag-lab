import type { TFunction } from "i18next";
import { useQuery } from "@tanstack/react-query";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";

export type CountKind = "documents" | "index" | "pipelines" | "experiments" | "jobs" | "approvals";

export interface CountValue {
  state: "loading" | "ok" | "unavailable";
  n: number;
  /** True when the endpoint returned a full page, so the real total may be larger ("N+"). */
  more: boolean;
}

export type FlowCounts = Record<CountKind, CountValue>;

const LIMIT = 100;
const ACTIVE_JOB = new Set(["queued", "running", "retry_wait"]);

interface Counted {
  n: number;
  more: boolean;
}

function useCount(kind: CountKind, load: () => Promise<Counted>): CountValue {
  const q = useQuery({
    queryKey: ["flow-count", kind, PROJECT_ID],
    queryFn: load,
    retry: false,
  });
  if (q.isError) return { state: "unavailable", n: 0, more: false };
  if (!q.data) return { state: "loading", n: 0, more: false };
  return { state: "ok", n: q.data.n, more: q.data.more };
}

function ensure<T>(data: T | undefined, error: unknown): T {
  if (error || data === undefined) throw new Error("flow_count_failed");
  return data;
}

export function useFlowCounts(client: ApiClient): FlowCounts {
  const path = { project_id: PROJECT_ID };
  const documents = useCount("documents", async () => {
    const r = await client.GET("/api/v1/projects/{project_id}/documents", {
      params: { path, query: { offset: 0, limit: LIMIT } },
    });
    const data = ensure(r.data, r.error);
    return { n: data.items.length, more: data.items.length >= LIMIT };
  });
  const index = useCount("index", async () => {
    const r = await client.GET("/api/v1/projects/{project_id}/index-versions", {
      params: { path, query: { offset: 0, limit: LIMIT } },
    });
    const data = ensure(r.data, r.error);
    return { n: data.length, more: data.length >= LIMIT };
  });
  const pipelines = useCount("pipelines", async () => {
    const r = await client.GET("/api/v1/projects/{project_id}/pipelines", {
      params: { path, query: { offset: 0, limit: LIMIT } },
    });
    const data = ensure(r.data, r.error);
    return { n: data.length, more: data.length >= LIMIT };
  });
  const experiments = useCount("experiments", async () => {
    const r = await client.GET("/api/v1/projects/{project_id}/experiments", {
      params: { path, query: { limit: LIMIT } },
    });
    const data = ensure(r.data, r.error);
    return { n: data.items.length, more: data.next_before !== null };
  });
  const jobs = useCount("jobs", async () => {
    const r = await client.GET("/api/v1/projects/{project_id}/jobs", {
      params: { path, query: { limit: LIMIT } },
    });
    const data = ensure(r.data, r.error);
    // Only the newest page is read, so with a full page older running jobs may be missed.
    return {
      n: data.filter((j) => ACTIVE_JOB.has(j.status)).length,
      more: data.length >= LIMIT,
    };
  });
  const approvals = useCount("approvals", async () => {
    const r = await client.GET("/api/v1/projects/{project_id}/approvals", {
      params: { path, query: { status: "pending", limit: LIMIT } },
    });
    const data = ensure(r.data, r.error);
    return { n: data.length, more: data.length >= LIMIT };
  });
  return { documents, index, pipelines, experiments, jobs, approvals };
}

/** Counts shown on a step (display lines). Steps not listed have no count in the API. */
export const STEP_COUNTS: Record<string, CountKind[]> = {
  upload: ["documents"],
  index: ["index", "pipelines"],
  generate: ["jobs", "approvals"],
  evaluate: ["experiments"],
};

/** The single count a step's status is based on; other counts are display lines only. */
export const PRIMARY_COUNT: Record<string, CountKind> = {
  upload: "documents",
  index: "index",
  evaluate: "experiments",
};

export type StepStatus = "ready" | "no_data" | "unavailable" | "loading" | "untracked";

/** "ready" only when the primary count is above zero; failed endpoints are "unavailable", never zero. */
export function stepStatus(stepId: string, counts: FlowCounts): StepStatus {
  const kind = PRIMARY_COUNT[stepId];
  if (!kind) return "untracked";
  const v = counts[kind];
  if (v.state === "unavailable") return "unavailable";
  if (v.state === "loading") return "loading";
  return v.n > 0 ? "ready" : "no_data";
}

type Translate = TFunction;

/** Human count lines for one step ("12 documents", "Index versions: not available"). */
export function countLines(stepId: string, counts: FlowCounts, t: Translate): string[] {
  const lines: string[] = [];
  for (const kind of STEP_COUNTS[stepId] ?? []) {
    const v = counts[kind];
    if (v.state === "unavailable") {
      lines.push(t("flow.page.count.unavailable", { what: t(`flow.page.kind.${kind}`) }));
    } else if (v.state === "ok") {
      lines.push(t(`flow.page.count.${kind}`, { n: v.more ? `${String(v.n)}+` : String(v.n) }));
    }
  }
  return lines;
}
