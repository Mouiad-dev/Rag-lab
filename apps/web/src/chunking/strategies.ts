// Chunking strategies offered by the playground: exactly the catalogue entries in
// config/techniques.json with category "chunking" and status "implemented". C11 is still
// planned, so it is absent. A test compares this list with the catalogue.
export interface ChunkingStrategy {
  id: string;
  name: string;
  defaultConfig: Record<string, unknown>;
}

export const CHUNKING_STRATEGIES: readonly ChunkingStrategy[] = [
  { id: "C01", name: "Fixed characters", defaultConfig: { chunk_size: 800 } },
  { id: "C02", name: "Fixed words", defaultConfig: { words_per_chunk: 150 } },
  {
    id: "C03",
    name: "Fixed tokens",
    defaultConfig: { tokens_per_chunk: 256, tokenizer: "lab-regex-v1" },
  },
  { id: "C04", name: "Overlap and sliding windows", defaultConfig: {} },
  {
    id: "C05",
    name: "Recursive splitting",
    defaultConfig: { chunk_size: 800, chunk_overlap: 100 },
  },
  { id: "C06", name: "Sentence boundaries", defaultConfig: {} },
  { id: "C07", name: "Paragraph packing", defaultConfig: {} },
  { id: "C08", name: "Markdown sections", defaultConfig: {} },
  { id: "C09", name: "HTML structure", defaultConfig: {} },
  { id: "C10", name: "JSON structure", defaultConfig: {} },
  { id: "C12", name: "Table-aware segments", defaultConfig: {} },
  { id: "C13", name: "Code separators", defaultConfig: {} },
  { id: "C14", name: "AST-aware code", defaultConfig: {} },
  { id: "C15", name: "Embedding-semantic boundaries", defaultConfig: {} },
  { id: "C16", name: "LLM-selected boundaries", defaultConfig: {} },
  { id: "C17", name: "Propositions", defaultConfig: {} },
  { id: "C18", name: "Hierarchical parent-child", defaultConfig: {} },
  { id: "C19", name: "Adaptive segmentation", defaultConfig: {} },
  { id: "C21", name: "Multilingual boundary handling", defaultConfig: {} },
];

export function strategyById(id: string): ChunkingStrategy | undefined {
  return CHUNKING_STRATEGIES.find((s) => s.id === id);
}
