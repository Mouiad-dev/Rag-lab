import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { apiClient, type ApiClient } from "../api/client.ts";

export interface InspectorModelUse {
  profileId?: string;
  provider?: string;
  model?: string;
  role: string;
}

export interface InspectorFacts {
  techniques?: { id: string; version?: string; fidelity?: string }[];
  /** Where `techniques` come from: a finished run (default) or the current unsaved/saved config. */
  techniquesSource?: "run" | "selected_run" | "config";
  settings?: Record<string, unknown>;
  modelUse?: "none" | "unknown" | InspectorModelUse[];
  usage?: {
    modelCalls?: number;
    inputTokens?: number;
    outputTokens?: number;
    embeddingCalls?: number;
    rerankCalls?: number;
    costUsd?: string | null;
  };
  latency?: { ms: number; source: "browser_round_trip" | "event_timestamps"; ttftMs?: number };
  raw?: unknown;
  /** A plain statement shown above the run numbers, e.g. before any run exists. */
  note?: string;
}

interface Published {
  topicId: string;
  facts: InspectorFacts;
}

interface InspectorValue {
  client: ApiClient;
  published: Published | null;
  publish: (value: Published | null) => void;
}

const InspectorContext = createContext<InspectorValue | null>(null);

export function InspectorProvider({
  client = apiClient,
  children,
}: {
  client?: ApiClient;
  children: ReactNode;
}) {
  const [published, setPublished] = useState<Published | null>(null);
  const publish = useCallback((value: Published | null) => {
    setPublished(value);
  }, []);
  const value = useMemo(() => ({ client, published, publish }), [client, published, publish]);
  return <InspectorContext.Provider value={value}>{children}</InspectorContext.Provider>;
}

export function useInspector(): InspectorValue | null {
  return useContext(InspectorContext);
}

/** Pages call this with the facts their API data supports. Cleared on unmount. */
export function usePublishInspector(topicId: string, facts: InspectorFacts): void {
  const ctx = useInspector();
  const publish = ctx?.publish;
  // Depend on content, not identity, so callers need not memoize.
  const key = JSON.stringify(facts);
  useEffect(() => {
    publish?.({ topicId, facts: JSON.parse(key) as InspectorFacts });
  }, [publish, topicId, key]);
  useEffect(
    () => () => {
      publish?.(null);
    },
    [publish],
  );
}
