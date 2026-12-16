import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import i18n from "../i18n/index.ts";

export type ControlsView = components["schemas"]["ControlsView"];
export type ControlItem = components["schemas"]["ControlItemView"];
export type ControlsWriteResult = components["schemas"]["ControlsWriteResult"];
export type ControlValue = boolean | string | null;
export type ControlTarget = "me" | "project";

export interface ControlWriteArgs {
  id: string;
  target: ControlTarget;
  value?: ControlValue;
  locked?: boolean | null;
}

/** Same pattern as the server (packages/domain controls MONEY_PATTERN). */
export const MONEY_RE = /^(0|[1-9][0-9]{0,3})(\.[0-9]{1,6})?$/;

export class ControlsApiError extends Error {
  readonly code: string;
  readonly status: number | "network";
  constructor(code: string, status: number | "network") {
    super(code);
    this.code = code;
    this.status = status;
  }
}

function toApiError(error: unknown, status: number | undefined): ControlsApiError {
  const code = (error as { error?: { code?: unknown } } | null | undefined)?.error?.code;
  return new ControlsApiError(typeof code === "string" ? code : "request_failed", status ?? 0);
}

export const controlsKey = (projectId: string) => ["controls", projectId] as const;
export const controlsEstimateKey = (projectId: string, indexVersionId?: string) =>
  ["controls-estimate", projectId, indexVersionId ?? null] as const;

export async function getNextEstimate(
  client: ApiClient,
  projectId: string,
  indexVersionId?: string,
) {
  const { data, error, response } = await client.GET(
    "/api/v1/projects/{project_id}/controls/estimate",
    {
      params: {
        path: { project_id: projectId },
        ...(indexVersionId ? { query: { index_version_id: indexVersionId } } : {}),
      },
    },
  );
  if (error !== undefined || data === undefined) throw toApiError(error, response.status);
  return data;
}

export function useNextEstimate(
  client: ApiClient,
  projectId: string,
  indexVersionId?: string,
  enabled = true,
) {
  return useQuery({
    queryKey: controlsEstimateKey(projectId, indexVersionId),
    queryFn: () => getNextEstimate(client, projectId, indexVersionId),
    enabled,
  });
}

export async function rebuildIndex(client: ApiClient, projectId: string, indexVersionId: string) {
  const { data, error, response } = await client.POST(
    "/api/v1/projects/{project_id}/index-versions/{index_version_id}:rebuild",
    { params: { path: { project_id: projectId, index_version_id: indexVersionId } } },
  );
  if (error !== undefined || data === undefined) throw toApiError(error, response.status);
  return data;
}

export async function getControls(client: ApiClient, projectId: string): Promise<ControlsView> {
  const { data, error, response } = await client.GET("/api/v1/projects/{project_id}/controls", {
    params: { path: { project_id: projectId } },
  });
  if (error !== undefined || data === undefined) throw toApiError(error, response.status);
  return data;
}

export async function putControl(
  client: ApiClient,
  projectId: string,
  id: string,
  body: { target: ControlTarget; value?: ControlValue; locked?: boolean | null },
): Promise<ControlsWriteResult> {
  const { data, error, response } = await client.PUT(
    "/api/v1/projects/{project_id}/controls/{control_id}",
    { params: { path: { project_id: projectId, control_id: id } }, body },
  );
  if (error !== undefined || data === undefined) throw toApiError(error, response.status);
  return data;
}

export async function deleteControl(
  client: ApiClient,
  projectId: string,
  id: string,
  target: ControlTarget,
): Promise<ControlsView> {
  const { data, error, response } = await client.DELETE(
    "/api/v1/projects/{project_id}/controls/{control_id}",
    { params: { path: { project_id: projectId, control_id: id }, query: { target } } },
  );
  if (error !== undefined || data === undefined) throw toApiError(error, response.status);
  return data;
}

export function useControls(
  client: ApiClient,
  projectId: string,
  options?: { retry?: boolean | number },
) {
  return useQuery({
    queryKey: controlsKey(projectId),
    queryFn: () => getControls(client, projectId),
    ...(options?.retry !== undefined ? { retry: options.retry } : {}),
  });
}

/** Stable code to the localized line shown under the row and in the toast. */
export function controlErrorMessage(error: unknown): string {
  const code = error instanceof ControlsApiError ? error.code : "";
  const key = `controls.error.${code}`;
  return i18n.exists(key) ? i18n.t(key) : i18n.t("controls.error.generic");
}

function applyLocal(view: ControlsView, args: ControlWriteArgs): ControlsView {
  return {
    ...view,
    items: view.items.map((item) => {
      if (item.id !== args.id) return item;
      const next: ControlItem = { ...item };
      if (args.value !== undefined) {
        if (args.target === "me") {
          next.user_value = args.value;
          next.source = "user";
        } else {
          next.project_value = args.value;
          if (next.source !== "user") next.source = "project";
        }
        if (args.target === "me" || next.source !== "user") next.value = args.value;
      }
      if (args.locked !== undefined && args.locked !== null) next.locked = args.locked;
      return next;
    }),
  };
}

export function useSetControl(client: ApiClient, projectId: string) {
  const queryClient = useQueryClient();
  const key = controlsKey(projectId);
  return useMutation<
    ControlsWriteResult,
    ControlsApiError,
    ControlWriteArgs,
    { prev?: ControlsView }
  >({
    mutationFn: (args) =>
      putControl(client, projectId, args.id, {
        target: args.target,
        ...(args.value !== undefined ? { value: args.value } : {}),
        ...(args.locked !== undefined ? { locked: args.locked } : {}),
      }),
    onMutate: async (args) => {
      await queryClient.cancelQueries({ queryKey: key });
      const prev = queryClient.getQueryData<ControlsView>(key);
      if (prev) queryClient.setQueryData<ControlsView>(key, applyLocal(prev, args));
      return prev ? { prev } : {};
    },
    onError: (error, _args, context) => {
      if (context?.prev) queryClient.setQueryData(key, context.prev);
      toast.error(controlErrorMessage(error));
    },
    onSuccess: (result) => {
      queryClient.setQueryData<ControlsView>(key, {
        can_admin: result.can_admin,
        contract_version: result.contract_version,
        items: result.items,
      });
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: key });
      void queryClient.invalidateQueries({ queryKey: ["controls-estimate", projectId] });
    },
  });
}

export function useDeleteControl(client: ApiClient, projectId: string) {
  const queryClient = useQueryClient();
  const key = controlsKey(projectId);
  return useMutation<ControlsView, ControlsApiError, { id: string; target: ControlTarget }>({
    mutationFn: ({ id, target }) => deleteControl(client, projectId, id, target),
    onSuccess: (view) => queryClient.setQueryData<ControlsView>(key, view),
    onError: (error) => toast.error(controlErrorMessage(error)),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: key });
      void queryClient.invalidateQueries({ queryKey: controlsEstimateKey(projectId) });
    },
  });
}
