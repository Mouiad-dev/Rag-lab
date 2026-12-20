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
