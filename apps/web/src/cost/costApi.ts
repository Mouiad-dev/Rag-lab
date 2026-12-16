import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";

export type RunEstimate = components["schemas"]["RunEstimateView"];
export type UsageSummary = components["schemas"]["UsageSummaryView"];
export type UsageRunList = components["schemas"]["UsageRunList"];
export type UsageRunDetail = components["schemas"]["UsageRunDetail"];
export type RunRequest = components["schemas"]["RunRequest"];
export type Who = "mine" | "all";

export async function estimateRun(
  client: ApiClient,
  projectId: string,
  body: RunRequest,
): Promise<RunEstimate> {
  const { data, error } = await client.POST("/api/v1/projects/{project_id}/runs:estimate", {
    params: { path: { project_id: projectId } },
    body,
  });
  if (error || !data) throw new Error("estimate_request_failed");
  return data;
}

export async function getUsageSummary(
  client: ApiClient,
  projectId: string,
  params: { days: 7 | 30; who: Who },
): Promise<UsageSummary> {
  const { data, error } = await client.GET("/api/v1/projects/{project_id}/usage/summary", {
    params: { path: { project_id: projectId }, query: params },
  });
  if (error || !data) throw new Error("usage_summary_request_failed");
  return data;
}

export interface UsageRunsParams {
  who: Who;
  limit?: number;
  before?: string | null;
  beforeId?: string | null;
}

export async function listUsageRuns(
  client: ApiClient,
  projectId: string,
  params: UsageRunsParams,
): Promise<UsageRunList> {
  const query: { who: Who; limit?: number; before?: string; before_id?: string } = {
    who: params.who,
  };
  if (params.limit !== undefined) query.limit = params.limit;
  if (params.before) query.before = params.before;
  if (params.beforeId) query.before_id = params.beforeId;
  const { data, error } = await client.GET("/api/v1/projects/{project_id}/usage/runs", {
    params: { path: { project_id: projectId }, query },
  });
  if (error || !data) throw new Error("usage_runs_request_failed");
  return data;
}

export async function getUsageRun(
  client: ApiClient,
  projectId: string,
  runId: string,
): Promise<UsageRunDetail> {
  const { data, error } = await client.GET("/api/v1/projects/{project_id}/usage/runs/{run_id}", {
    params: { path: { project_id: projectId, run_id: runId } },
  });
  if (error || !data) throw new Error("usage_run_request_failed");
  return data;
}

export function useUsageSummary(
  client: ApiClient,
  projectId: string,
  params: { days: 7 | 30; who: Who },
  options: { enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: ["usage-summary", projectId, params.who, params.days],
    queryFn: () => getUsageSummary(client, projectId, params),
    enabled: options.enabled ?? true,
  });
}

export function useUsageRuns(
  client: ApiClient,
  projectId: string,
  params: { who: Who; limit?: number },
  options: { enabled?: boolean } = {},
) {
  return useInfiniteQuery({
    enabled: options.enabled ?? true,
    queryKey: ["usage-runs", projectId, params.who, params.limit ?? null],
    initialPageParam: null as { before: string; beforeId: string } | null,
    queryFn: ({ pageParam }) =>
      listUsageRuns(client, projectId, {
        who: params.who,
        ...(params.limit !== undefined ? { limit: params.limit } : {}),
        before: pageParam?.before ?? null,
        beforeId: pageParam?.beforeId ?? null,
      }),
    getNextPageParam: (last) =>
      last.next_before !== null && last.next_before_id !== null
        ? { before: last.next_before, beforeId: last.next_before_id }
        : undefined,
  });
}

export function useUsageRun(client: ApiClient, projectId: string, runId: string | null) {
  return useQuery({
    queryKey: ["usage-run", projectId, runId],
    queryFn: () => getUsageRun(client, projectId, runId ?? ""),
    enabled: runId !== null && runId !== "",
  });
}
