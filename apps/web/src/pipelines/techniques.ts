import type { components } from "../api/schema";

export type RetrievalPipelineSpec = components["schemas"]["RetrievalPipelineSpec"];
export type StageRef = components["schemas"]["StageRef"];
export type PipelineIssue = components["schemas"]["PipelineIssueView"];
export type JsonConfig = NonNullable<StageRef["config"]>;

export interface Technique {
  id: string;
  name: string;
}

// R04 is PostgreSQL full-text search; it is never labelled BM25.
export const RETRIEVERS: readonly Technique[] = [
  { id: "R02", name: "Dense" },
  { id: "R03", name: "BM25 (in-process Okapi)" },
  { id: "R04", name: "PostgreSQL FTS" },
  { id: "R06", name: "Hybrid" },
];

export const SELECTORS: readonly Technique[] = [
  { id: "R09", name: "MMR" },
  { id: "R10", name: "Evidence dedup" },
];

export const RERANKERS: readonly Technique[] = [{ id: "R19", name: "Cross-encoder (local)" }];

export const DEFAULT_CONFIG = "{}";
export const MAX_SELECTORS = 2;

export function emptySpec(): RetrievalPipelineSpec {
  return {
    schema_version: 1,
    index_version_id: "",
    retriever: { technique_id: "R02", config: {} },
    selectors: [],
    reranker: null,
  };
}
