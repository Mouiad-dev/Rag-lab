import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";

export type Approval = components["schemas"]["ApprovalView"];
export type ApprovalStatus = Approval["status"];

export const APPROVAL_STATUSES: readonly ApprovalStatus[] = [
  "pending",
  "approved",
  "rejected",
  "expired",
];

export const KNOWN_DECISION_ERRORS: ReadonlySet<string> = new Set([
  "approval_expired",
  "approval_args_changed",
  "approval_not_pending",
  "approval_self_decision",
]);

export class ApiFailure extends Error {
  readonly code: string;
  constructor(code: string) {
    super(code);
    this.code = code;
  }
}

/** The API error envelope is {error: {code}}; anything else becomes a generic code. */
export function failure(error: unknown, status: number): ApiFailure {
  const code = (error as { error?: { code?: unknown } } | undefined)?.error?.code;
  return new ApiFailure(typeof code === "string" ? code : `http_${String(status)}`);
}

export const APPROVALS_KEY = "tasks-approvals";
export const POLICY_KEY = "tasks-approval-policy";

export function useApprovals(client: ApiClient, status: ApprovalStatus) {
  return useQuery({
    queryKey: [APPROVALS_KEY, PROJECT_ID, status],
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/approvals",
        { params: { path: { project_id: PROJECT_ID }, query: { status } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
    // Background tabs are not polled (refetchIntervalInBackground defaults to false).
    refetchInterval: status === "pending" ? 5000 : false,
  });
}

export function useDecideApproval(client: ApiClient) {
  const queryClient = useQueryClient();
  return useMutation({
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
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: [APPROVALS_KEY, PROJECT_ID] });
    },
  });
}

export function useApprovalPolicy(client: ApiClient, enabled = true) {
  return useQuery({
    queryKey: [POLICY_KEY, PROJECT_ID],
    enabled,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/approval-policy",
        { params: { path: { project_id: PROJECT_ID } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
  });
}

export function useSetApprovalPolicy(client: ApiClient) {
  const queryClient = useQueryClient();
  return useMutation({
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
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: [POLICY_KEY, PROJECT_ID] });
    },
  });
}

export type Job = components["schemas"]["JobListView"];

export const JOBS_KEY = "tasks-jobs";
export const JOBS_PAGE_SIZE = 50;
export const ACTIVE_JOB_STATUSES: ReadonlySet<string> = new Set([
  "queued",
  "running",
  "retry_wait",
]);

export interface JobCursor {
  before: string;
  beforeId: string;
}

export function useJobs(client: ApiClient) {
  return useInfiniteQuery<
    Job[],
    Error,
    InfiniteData<Job[], JobCursor | null>,
    string[],
    JobCursor | null
  >({
    queryKey: [JOBS_KEY, PROJECT_ID],
    initialPageParam: null,
    queryFn: async ({ pageParam }) => {
      const query: { limit: number; before?: string; before_id?: string } = {
        limit: JOBS_PAGE_SIZE,
      };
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
      return last.length < JOBS_PAGE_SIZE || !tail
        ? undefined
        : { before: tail.created_at, beforeId: tail.job_id };
    },
    refetchInterval: (query) => {
      const pages = query.state.data?.pages ?? [];
      return pages.some((p) => p.some((j) => ACTIVE_JOB_STATUSES.has(j.status))) ? 2000 : false;
    },
  });
}

export function useCancelJob(client: ApiClient) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (jobId: string) => {
      const { data, error, response } = await client.POST(
        "/api/v1/projects/{project_id}/jobs/{job_id}/cancel",
        { params: { path: { project_id: PROJECT_ID, job_id: jobId } } },
      );
      if (error || !data) throw failure(error, response.status);
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: [JOBS_KEY, PROJECT_ID] });
    },
  });
}
