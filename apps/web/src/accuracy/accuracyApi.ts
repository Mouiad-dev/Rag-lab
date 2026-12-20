import { useQuery } from "@tanstack/react-query";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";

export type AccuracyOverview = components["schemas"]["AccuracyOverviewView"];

export async function getAccuracy(client: ApiClient, projectId: string): Promise<AccuracyOverview> {
  const { data, error } = await client.GET("/api/v1/projects/{project_id}/accuracy", {
    params: { path: { project_id: projectId } },
  });
  if (error || !data) throw new Error("accuracy_request_failed");
  return data;
}

export function useAccuracy(client: ApiClient, projectId: string) {
  return useQuery({
    queryKey: ["accuracy", projectId],
    queryFn: () => getAccuracy(client, projectId),
  });
}

export type TestSet = components["schemas"]["TestSetView"];
export type TestEstimate = components["schemas"]["TestRunEstimateView"];
export type TestJob = components["schemas"]["JobAccepted"];
export type TestJobStatus = components["schemas"]["JobStatusResponse"];

export class AccuracyApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(code);
  }
}

function apiError(error: unknown, status: number) {
  const code = (error as { error?: { code?: unknown } } | undefined)?.error?.code;
  return new AccuracyApiError(status, typeof code === "string" ? code : "unknown");
}

export function useTestSets(client: ApiClient, projectId: string) {
  return useQuery({
    queryKey: ["accuracy-test-sets", projectId],
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/accuracy/test-sets",
        { params: { path: { project_id: projectId } } },
      );
      if (error || !data) throw apiError(error, response.status);
      return Array.isArray(data) ? data : [];
    },
  });
}

export async function estimateTest(
  client: ApiClient,
  projectId: string,
  args: { dataset_id: string; index_version_id: string },
): Promise<TestEstimate> {
  const { data, error, response } = await client.POST(
    "/api/v1/projects/{project_id}/accuracy/tests:estimate",
    { params: { path: { project_id: projectId } }, body: args },
  );
  if (error || !data) throw apiError(error, response.status);
  return data;
}

export async function startTest(
  client: ApiClient,
  projectId: string,
  args: { dataset_id: string; index_version_id: string; confirmed_total_max_usd: string | null },
): Promise<TestJob> {
  const { data, error, response } = await client.POST(
    "/api/v1/projects/{project_id}/accuracy/tests",
    { params: { path: { project_id: projectId } }, body: args },
  );
  if (error || !data) throw apiError(error, response.status);
  return data;
}

export function useJobStatus(client: ApiClient, projectId: string, jobId: string | null) {
  return useQuery({
    queryKey: ["accuracy-test-job", projectId, jobId],
    enabled: jobId !== null,
    queryFn: async (): Promise<TestJobStatus> => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/jobs/{job_id}",
        { params: { path: { project_id: projectId, job_id: jobId! } } },
      );
      if (error || !data) throw apiError(error, response.status);
      return data;
    },
    refetchInterval: (query) => {
      if (query.state.status === "error") return false;
      const status = query.state.data?.status;
      return status === "succeeded" || status === "failed" || status === "cancelled" ? false : 3000;
    },
  });
}
