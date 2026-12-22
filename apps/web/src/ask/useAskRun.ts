import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { ApiClient } from "../api/client.ts";
import { MAX_QUESTION_CODE_POINTS } from "../assistant/AssistantPage.tsx";
import { useControls } from "../controls/controlsApi.ts";
import { estimateRun } from "../cost/costApi.ts";
import { costLabel, type CostLabel } from "../cost/money.ts";
import { useRunStream, type RunBody, type RunStream } from "./useRunStream.ts";

export const ASK_K = 5;

export interface AskRun {
  stream: RunStream;
  /** True when the versions loaded and none is ready, so files cannot be used. */
  noFiles: boolean;
  versionsFailed: boolean;
  /** The most the question can cost, from the estimate; null before the first question. */
  beforeLabel: CostLabel | null;
  /** The monthly limit stopped the question before it started. */
  capBlocked: boolean;
  tooLong: (question: string) => boolean;
  canAsk: (question: string) => boolean;
  /** Estimate, check the limit, then start the run. */
  ask: (question: string) => Promise<void>;
}

/** One way to ask a question, shared by the Ask page and the 3D pipeline. */
export function useAskRun(
  client: ApiClient,
  projectId: string,
  onAction?: Parameters<typeof useRunStream>[2],
): AskRun {
  const stream = useRunStream(client, projectId, onAction);
  const controls = useControls(client, projectId, { retry: 1 });
  const [beforeLabel, setBeforeLabel] = useState<CostLabel | null>(null);
  const [capBlocked, setCapBlocked] = useState(false);
  const [estimating, setEstimating] = useState(false);

  const versions = useQuery({
    queryKey: ["index-versions", projectId],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/index-versions", {
        params: { path: { project_id: projectId }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) throw new Error("index_versions_request_failed");
      return data;
    },
  });
  const firstReady = (versions.data ?? []).find((v) => v.state === "ready");

  const tooLong = (question: string) => Array.from(question).length > MAX_QUESTION_CODE_POINTS;
  const canAsk = (question: string) =>
    !stream.busy &&
    !estimating &&
    !versions.isPending &&
    !controls.isPending &&
    question.trim() !== "" &&
    !tooLong(question);
  const sourcesToRead = controls.data?.items?.find((item) => item.id === "sources_to_read")?.value;
  const parsedK = typeof sourcesToRead === "string" ? Number(sourcesToRead) : sourcesToRead;
  const k =
    typeof parsedK === "number" && Number.isInteger(parsedK) && parsedK > 0 ? parsedK : ASK_K;

  async function ask(question: string) {
    if (!canAsk(question)) return;
    const body: RunBody =
      firstReady === undefined
        ? { contract_version: "1.1", k, question, technique_id: "R01" }
        : {
            contract_version: "1.1",
            k,
            question,
            technique_id: "R02",
            index_version_id: firstReady.id,
          };
    setCapBlocked(false);
    setEstimating(true);
    let label: CostLabel = { kind: "unknown" };
    try {
      const estimate = await estimateRun(client, projectId, body);
      if (estimate.blocked_by_cap) {
        setBeforeLabel(null);
        setCapBlocked(true);
        return;
      }
      label = costLabel(estimate.total_max_usd);
    } catch {
      // The estimate is advice only; the server checks the cap again when the run starts.
    } finally {
      setEstimating(false);
    }
    setBeforeLabel(label);
    await stream.start(body);
  }

  return {
    stream,
    noFiles: versions.isSuccess && firstReady === undefined,
    versionsFailed: versions.isError,
    beforeLabel,
    capBlocked,
    tooLong,
    canAsk,
    ask,
  };
}
