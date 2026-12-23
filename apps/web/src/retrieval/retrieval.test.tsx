import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

const IV = "11111111-1111-4111-8111-111111111111";
const DOC = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DV = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const PID = "33333333-3333-4333-8333-333333333333";
const PID2 = "44444444-4444-4444-8444-444444444444";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const versions = [
  {
    id: IV,
    chunker_id: "C01",
    chunker_version: "1",
    embedding_model: "embed-x",
    chunk_count: 42,
    state: "ready",
  },
];

const spec = {
  schema_version: 1,
  index_version_id: IV,
  retriever: { technique_id: "R04", config: {} },
  selectors: [],
  reranker: null,
};

const saved = {
  id: PID,
  name: "saved one",
  description: "",
  revision: 1,
  spec,
  spec_sha256: "abc",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
  created_by: "alice",
  updated_by: "bob",
};

function anchor(exact: string) {
  return {
    anchor_id: "anc-1",
    block_id: "blk-1",
    contract_version: "1.1",
    exact,
    precision: "exact_text",
    regions: [],
    section_path: [],
    source: {
      document_id: DOC,
      document_version_id: DV,
      extraction_view_id: "view-1",
      provider_namespace: "local",
    },
    text_range: { start: 3, end: 9 },
    warnings: [],
  };
}

function hit(rank: number, over: Record<string, unknown> = {}) {
  return {
    rank,
    score: 0.5 / rank,
    chunk_id: `chunk-${String(rank)}`,
    extraction_view_id: "view-1",
    start: 0,
    end: 10,
    text: `hit text ${String(rank)}`,
    anchors: [anchor("exact words")],
    score_components: [{ name: "fts_rank", value: 0.25 }],
    ...over,
  };
}

function previewBody(over: Record<string, unknown> = {}) {
  return {
    hits: [hit(1), hit(2)],
    stages: [
      {
        technique_id: "R04",
        technique_version: "1",
        fidelity: "native",
        hits_in: 0,
        hits_out: 2,
        dropped: 0,
      },
    ],
    pins: {
      index_version_id: IV,
      embedding_key: "abcdefghijklmnopqrstuvwxyz",
      chunker_id: "C01",
      chunker_version: "1",
      reranker_model: null,
    },
    usage: { embedding_calls: 1, input_tokens: 4, rerank_calls: 0 },
    ...over,
  };
}

interface Opts {
  validate?: unknown;
  preview?: () => Response;
  second?: boolean;
  noPipelines?: boolean;
}

async function setup(entry: string, opts: Opts = {}) {
  const calls: string[] = [];
  const stub: typeof globalThis.fetch = async (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const path = new URL(req.url).pathname;
    if (path === "/health") return json({ status: "ok", version: "1.0.0" });
    if (path.endsWith("/index-versions")) return json(versions);
    if (path.endsWith("/pipelines:validate")) {
      calls.push("validate");
      return json(opts.validate ?? { valid: true, issues: [] });
    }
    if (path.endsWith("/retrieval:preview")) {
      calls.push("preview");
      return opts.preview?.() ?? json(previewBody());
    }
    if (path.endsWith(`/pipelines/${PID}`)) return json(saved);
    // The second pipeline's details never arrive, so it stays loading.
    if (path.endsWith(`/pipelines/${PID2}`)) return new Promise<Response>(() => undefined);
    if (path.endsWith("/pipelines")) {
      if (opts.noPipelines) return json([]);
      return json(opts.second ? [saved, { ...saved, id: PID2, name: "second one" }] : [saved]);
    }
    return json({}, 404);
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: [entry] })} />
    </QueryClientProvider>,
  );
  await screen.findByRole("heading", { name: en["retrieval.title"] });
  return { calls };
}

async function ready() {
  await screen.findByRole("option", { name: /C01 1 \| embed-x/ });
  await waitFor(() => {
    expect(screen.getByLabelText(en["pipelines.index.label"])).toHaveValue(IV);
  });
}

function typeQuery(text: string) {
  fireEvent.change(screen.getByLabelText(en["retrieval.query.label"]), {
    target: { value: text },
  });
}

async function runWith(query = "hello") {
  await ready();
  typeQuery(query);
  fireEvent.click(screen.getByRole("button", { name: en["retrieval.run"] }));
}

test("validate issues are shown and preview is never called", async () => {
  const { calls } = await setup(`/retrieval?pipelineId=${PID}`, {
    validate: {
      valid: false,
      issues: [{ code: "index_not_ready", stage: "index", fields: [], message: "x" }],
    },
  });
  await runWith();
  expect(await screen.findByText(en["retrieval.issues.title"])).toBeInTheDocument();
  expect(screen.getByText(/index: The chosen index version is not ready\./)).toBeInTheDocument();
  expect(calls).toEqual(["validate"]);
});

test("switching pipeline blocks Run until the new spec loads", async () => {
  const { calls } = await setup(`/retrieval?pipelineId=${PID}`, { second: true });
  await ready();
  typeQuery("hello");
  const runButton = screen.getByRole("button", { name: en["retrieval.run"] });
  expect(runButton).toBeEnabled();
  await screen.findByRole("option", { name: "second one" });
  fireEvent.change(screen.getByLabelText(en["retrieval.pipeline.label"]), {
    target: { value: PID2 },
  });
  await waitFor(() => {
    expect(screen.getByRole("button", { name: en["retrieval.run"] })).toBeDisabled();
  });
  fireEvent.click(screen.getByRole("button", { name: en["retrieval.run"] }));
  expect(calls).toEqual([]);
});

test("valid pipeline calls validate then preview once each", async () => {
  const { calls } = await setup(`/retrieval?pipelineId=${PID}`);
  await runWith();
  await screen.findByText(en["retrieval.hits.title"]);
  expect(calls).toEqual(["validate", "preview"]);
});

test("hits render in rank order with components and an Arabic emoji anchor", async () => {
  const exact = "\u0645\u0631\u062d\u0628\u0627 \ud83d\ude00 world";
  await setup(`/retrieval?pipelineId=${PID}`, {
    preview: () =>
      json(
        previewBody({
          hits: [
            hit(1, {
              anchors: [anchor(exact)],
              score_components: [
                { name: "rrf", value: 0.0328, source: "R04", source_rank: 2, term: "alpha" },
              ],
            }),
            hit(2),
          ],
        }),
      ),
  });
  await runWith();
  await screen.findByText(en["retrieval.hits.title"]);
  const items = screen.getAllByRole("listitem").filter((li) => li.classList.contains("hit"));
  expect(items).toHaveLength(2);
  expect(within(items[0] as HTMLElement).getByText("Rank 1")).toBeInTheDocument();
  expect(within(items[1] as HTMLElement).getByText("Rank 2")).toBeInTheDocument();
  expect(screen.getByText("Score 0.5000")).toBeInTheDocument();
  expect(
    screen.getByText(/rrf: 0\.0328 \(source R04, source rank 2, term alpha\)/),
  ).toBeInTheDocument();
  expect(screen.getByText(exact)).toBeInTheDocument();
  expect(screen.getAllByText("Text range 3 to 9")).toHaveLength(2);
});

test("hit text is rendered as literal text", async () => {
  const evil = "<img src=x onerror=alert(1)><script>alert(2)</script>";
  await setup(`/retrieval?pipelineId=${PID}`, {
    preview: () => json(previewBody({ hits: [hit(1, { text: evil })] })),
  });
  await runWith();
  expect(await screen.findByText(evil)).toBeInTheDocument();
  expect(document.querySelector("img")).toBeNull();
  expect(document.querySelector("script")).toBeNull();
});

test("anchor link points to the document version route", async () => {
  await setup(`/retrieval?pipelineId=${PID}`);
  await runWith();
  const links = await screen.findAllByRole("link", { name: en["retrieval.hit.open"] });
  expect(links[0]).toHaveAttribute("href", `/files/${DOC}/versions/${DV}`);
});

test.each([
  ["provider_unavailable", "retrieval.err.provider_unavailable"],
  ["reranker_unavailable", "retrieval.err.reranker_unavailable"],
  ["pipeline_invalid", "retrieval.err.pipeline_invalid"],
] as const)("%s shows its localized message", async (code, key) => {
  await setup(`/retrieval?pipelineId=${PID}`, {
    preview: () => json({ error: { code, message: "raw secret text" } }, 422),
  });
  await runWith();
  expect(await screen.findByText(en[key])).toBeInTheDocument();
  expect(screen.queryByText(/raw secret text/)).not.toBeInTheDocument();
});

test("R19 stage row and rerank_score component render", async () => {
  await setup(`/retrieval?pipelineId=${PID}`, {
    preview: () =>
      json(
        previewBody({
          hits: [hit(1, { score_components: [{ name: "rerank_score", value: 0.91 }] })],
          stages: [
            {
              technique_id: "R04",
              technique_version: "1",
              fidelity: "native",
              hits_in: 0,
              hits_out: 5,
              dropped: 0,
            },
            {
              technique_id: "R19",
              technique_version: "2",
              fidelity: "native",
              hits_in: 5,
              hits_out: 1,
              dropped: 4,
            },
          ],
          usage: { embedding_calls: 0, input_tokens: 0, rerank_calls: 1 },
        }),
      ),
  });
  await runWith();
  expect(await screen.findByRole("cell", { name: "R19" })).toBeInTheDocument();
  expect(screen.getByText(/rerank_score: 0\.9100/)).toBeInTheDocument();
  expect(screen.getByText("Rerank calls: 1")).toBeInTheDocument();
});

test("empty hits show no results, not an error", async () => {
  await setup(`/retrieval?pipelineId=${PID}`, {
    preview: () => json(previewBody({ hits: [] })),
  });
  await runWith();
  expect(await screen.findByText(en["retrieval.results.empty"])).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("Arabic flips dir and translates the page", async () => {
  await setup(`/retrieval?pipelineId=${PID}`);
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByRole("heading", { name: ar["retrieval.title"] })).toBeInTheDocument();
});

test("Run is disabled for an empty query and a 2001-code-point query is blocked", async () => {
  const { calls } = await setup(`/retrieval?pipelineId=${PID}`);
  await ready();
  const run = screen.getByRole("button", { name: en["retrieval.run"] });
  expect(run).toBeDisabled();
  typeQuery("\ud83d\ude00".repeat(2000));
  expect(run).toBeEnabled();
  typeQuery("\ud83d\ude00".repeat(2001));
  expect(run).toBeDisabled();
  expect(screen.getByText(/query is too long/)).toBeInTheDocument();
  fireEvent.click(run);
  expect(calls).toEqual([]);
});

test("R04 is labelled PostgreSQL FTS, never BM25", async () => {
  await setup(`/retrieval?pipelineId=${PID}`);
  await ready();
  expect(screen.getByRole("option", { name: "R04 PostgreSQL FTS" })).toBeInTheDocument();
});

async function inspectorPanel() {
  return within(await screen.findByRole("complementary", { name: en["inspector.drawer.title"] }));
}

test("inspector shows embedding calls and input tokens, and cost as not recorded", async () => {
  await setup(`/retrieval?pipelineId=${PID}`);
  await runWith();
  await screen.findByText(en["retrieval.hits.title"]);
  const panel = await inspectorPanel();
  expect(
    (await panel.findByText(en["inspector.usage.embedding_calls"])).nextElementSibling,
  ).toHaveTextContent("1");
  expect(panel.getByText(en["inspector.usage.tokens"]).nextElementSibling).toHaveTextContent(
    "in 4, out not recorded",
  );
  expect(panel.getByText(en["inspector.usage.cost"]).nextElementSibling).toHaveTextContent(
    en["inspector.not_recorded"],
  );
  expect(panel.queryByText(/USD/)).not.toBeInTheDocument();
});

test("inspector labels latency as measured in the browser", async () => {
  await setup(`/retrieval?pipelineId=${PID}`);
  await runWith();
  const panel = await inspectorPanel();
  expect(await panel.findByText(/ms \(measured in the browser\)/)).toBeInTheDocument();
});

test("inspector lists stage techniques with version and fidelity", async () => {
  await setup(`/retrieval?pipelineId=${PID}`);
  await runWith();
  const panel = await inspectorPanel();
  expect(await panel.findByRole("link", { name: /^R04/ })).toBeInTheDocument();
});

test("no saved pipelines shows an empty state that links to /dev/pipelines", async () => {
  await setup("/retrieval", { noPipelines: true });
  const link = await screen.findByRole("link", { name: en["retrieval.empty.action"] });
  expect(link).toHaveAttribute("href", "/dev/pipelines");
});

test("too many runs shows the wait hint", async () => {
  await setup(`/retrieval?pipelineId=${PID}`, {
    preview: () => json({ error: { code: "too_many_runs", message: "raw" } }, 429),
  });
  await runWith();
  expect(await screen.findByText(en["retrieval.err.too_many_runs"])).toBeInTheDocument();
  expect(en["retrieval.err.too_many_runs"]).toMatch(/Wait/);
});

test("the Reranked badge appears only when a reranker ran", async () => {
  await setup(`/retrieval?pipelineId=${PID}`);
  await runWith();
  await screen.findByText(en["retrieval.hits.title"]);
  expect(screen.queryByText(en["retrieval.reranked"])).not.toBeInTheDocument();
});

test("the Reranked badge shows when rerank calls ran", async () => {
  await setup(`/retrieval?pipelineId=${PID}`, {
    preview: () =>
      json(previewBody({ usage: { embedding_calls: 0, input_tokens: 0, rerank_calls: 1 } })),
  });
  await runWith();
  expect(await screen.findByText(en["retrieval.reranked"])).toBeInTheDocument();
});

test("Arabic retrieval page translates the header and keeps one page h1", async () => {
  await setup(`/retrieval?pipelineId=${PID}`);
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  expect(
    await screen.findByRole("heading", { level: 2, name: ar["retrieval.title"] }),
  ).toBeInTheDocument();
  // The For dev title is the only h1; the page title is an h2.
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  expect(document.documentElement.dir).toBe("rtl");
});

test("a pinned reranker model alone does not show the Reranked badge", async () => {
  await setup(`/retrieval?pipelineId=${PID}`, {
    preview: () =>
      json(
        previewBody({
          pins: {
            index_version_id: IV,
            embedding_key: "abcdefghijklmnopqrstuvwxyz",
            chunker_id: "C01",
            chunker_version: "1",
            reranker_model: "bge",
          },
        }),
      ),
  });
  await runWith();
  await screen.findByText(en["retrieval.hits.title"]);
  expect(screen.queryByText(en["retrieval.reranked"])).not.toBeInTheDocument();
});
