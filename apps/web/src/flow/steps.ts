// The 12 numbered flow steps and the unnumbered extra topics. Technique IDs come from
// config/pipeline_stages.json (primary techniques first, then "also"); nothing is typed by hand.
const stagesRaw = import.meta.glob("../../../../config/pipeline_stages.json", {
  query: "?raw",
  import: "default",
  eager: true,
});

interface StageFile {
  stages: { id: string; title?: string; goal?: string; techniques?: string[]; also?: string[] }[];
}

const stageFile = JSON.parse(Object.values(stagesRaw)[0] as string) as StageFile;

export type FlowGroup = "ingest" | "chunk" | "index" | "retrieve" | "generate" | "evaluate";

export interface FlowStep {
  id: string;
  route: string;
  group: FlowGroup;
  stageIds: string[];
  techniqueIds: string[];
}

function techniquesFor(stageIds: string[]): string[] {
  const primary: string[] = [];
  const also: string[] = [];
  for (const stageId of stageIds) {
    const stage = stageFile.stages.find((s) => s.id === stageId);
    primary.push(...(stage?.techniques ?? []));
    also.push(...(stage?.also ?? []));
  }
  return [...new Set([...primary, ...also])];
}

function step(id: string, route: string, group: FlowGroup, stageIds: string[]): FlowStep {
  return { id, route, group, stageIds, techniqueIds: techniquesFor(stageIds) };
}

export const FLOW_STEPS: readonly FlowStep[] = [
  step("upload", "/dev/files", "ingest", ["S1"]),
  step("extract", "/dev/files", "ingest", ["S2"]),
  step("normalize", "/dev/files", "ingest", ["S3"]),
  step("anchors", "/dev/files", "ingest", ["S3"]),
  step("chunk", "/dev/chunking", "chunk", ["S4"]),
  step("index", "/dev/pipelines", "index", ["S5", "S6"]),
  step("retrieve", "/dev/retrieval", "retrieve", ["Q1", "Q2", "Q3", "Q4"]),
  step("rerank", "/dev/retrieval", "retrieve", ["Q5"]),
  step("pack", "/dev/assistant", "generate", ["Q6"]),
  step("generate", "/dev/assistant", "generate", ["Q7"]),
  step("validate", "/dev/assistant", "generate", ["Q8"]),
  step("evaluate", "/dev/experiments", "evaluate", ["L1"]),
];

export const EXTRA_TOPICS = ["settings", "tasks", "catalogue", "scout"] as const;
export type ExtraTopic = (typeof EXTRA_TOPICS)[number];

export type TopicId = string;

export function findStep(topic: string): { step: FlowStep; index: number } | null {
  const index = FLOW_STEPS.findIndex((s) => s.id === topic);
  const found = FLOW_STEPS[index];
  return found ? { step: found, index } : null;
}
