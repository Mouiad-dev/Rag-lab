import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

const BASE = `/api/v1/projects/${PROJECT_ID}`;
const DOT = "\u00b7";
const QUESTION = "What is the refund window?";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

interface StepOver {
  step: string;
  model_profile_id?: string | null;
  local?: boolean | null;
  input_tokens?: number;
  output_tokens?: number;
  estimated_max_usd?: string | null;
  cost_usd?: string | null;
}

const step = (o: StepOver) => ({
  cached_tokens: 0,
  cost_usd: "0",
  estimated_max_usd: "0",
  input_tokens: 0,
  local: true,
  model_profile_id: null,
  output_tokens: 0,
  provider: null,
  ...o,
});

const LOCAL_STEPS = [
  step({ step: "understanding", model_profile_id: "local-embed", input_tokens: 10 }),
  step({ step: "retrieving" }),
  step({ step: "picking" }),
  step({
    step: "generating",
    model_profile_id: "local-chat",
    input_tokens: 100,
    output_tokens: 40,
  }),
  step({ step: "checking_citations" }),
];

const run = (over: Record<string, unknown> = {}, steps: unknown[] = LOCAL_STEPS) => ({
  actor: "dev",
  cost_usd: "0",
  created_at: "2026-03-05T10:30:00Z",
  estimated_max_usd: "0",
  local: true,
  model_profile_id: "local-chat",
  question: QUESTION,
  run_id: "run-latest",
  saved_percent: null,
  status: "answered",
  steps,
  technique_id: "R02",
  ...over,
});

interface Data {
  runs?: unknown[];
  detail?: Record<string, unknown>;
  localEmbed?: boolean;
  seen?: string[];
  /** Mutable: these paths answer 500 while they are in the set. */
  failing?: Set<string>;
  /** These paths never answer. */
  hanging?: Set<string>;
}

function setup(path: string, data: Data = {}) {
  const { runs = [{ run_id: "run-latest" }], detail = run(), localEmbed = true, seen = [] } = data;
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const p = new URL(req.url).pathname;
    seen.push(p);
    if (data.hanging?.has(p) === true) return new Promise(() => undefined);
    if (data.failing?.has(p) === true) return Promise.resolve(json({ detail: "x" }, 500));
    if (p === "/health") return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    if (p === "/api/v1/auth/me")
      return Promise.resolve(json({ mode: "dev", project_ids: [PROJECT_ID] }));
    if (p === `${BASE}/usage/runs`)
      return Promise.resolve(json({ items: runs, next_before: null, next_before_id: null }));
    if (p.startsWith(`${BASE}/usage/runs/`)) {
      const id = p.slice(`${BASE}/usage/runs/`.length);
      if (id === "missing") return Promise.resolve(json({ detail: "no" }, 404));
      return Promise.resolve(json({ ...detail, run_id: id }));
    }
    if (p === `${BASE}/index-versions`)
      return Promise.resolve(
        json([
          {
            id: "v1",
            state: "ready",
            chunk_count: 41,
            chunker_id: "c",
            chunker_version: "1",
            created_at: "2026-01-01T00:00:00Z",
            embedding_dim: 8,
            embedding_key: "k",
            embedding_model: "embed-q",
            embedding_provider: "prov",
            extraction_view_count: 7,
            ready_at: "2026-01-01T00:00:00Z",
          },
        ]),
      );
    if (p === `${BASE}/settings/providers`)
      return Promise.resolve(
        json({
          api_models: [
            {
              capabilities: {},
              id: "prov/embed-q",
              key_status: "not_required",
              kind: "embedding",
              local: localEmbed,
              model: "embed-q",
              origin: null,
              provider: "prov",
              used_by: [],
            },
          ],
          key_status_scope: "api_process",
          providers_file: {
            endpoints: [],
            note: "",
            profiles: [],
            stages: {},
            status: "unset",
            used_by: [],
          },
        }),
      );
    return Promise.resolve(json({}));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} />
    </QueryClientProvider>,
  );
}

const heading = (name = QUESTION) =>
  screen.findByRole("heading", { level: 1, name }, { timeout: 5000 });
const text = (key: string) => (en as Record<string, string>)[key] ?? "";
const arText = (key: string) => (ar as Record<string, string>)[key] ?? "";

test("an all-local run shows Free everywhere and 0 of 5 paid", async () => {
  setup("/cost");
  const h1 = await heading();
  // dir sits on the text, so an English question stays on the start side in Arabic.
  expect(h1).not.toHaveAttribute("dir");
  expect(within(h1).getByText(QUESTION)).toHaveAttribute("dir", "auto");
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  const rows = within(screen.getByRole("table")).getAllByRole("row");
  // header + 5 steps + total
  expect(rows).toHaveLength(7);
  for (const r of rows.slice(1)) {
    const cells = within(r).getAllByRole("cell");
    expect(cells[cells.length - 1]).toHaveTextContent(text("ask.flow.free"));
  }
  expect(screen.getByText("0 of 5")).toBeInTheDocument();
  expect(screen.getByText(text("cost.page.allLocal"))).toBeInTheDocument();
  expect(screen.getByText(text("cost.page.tokensLocal"))).toBeInTheDocument();
  expect(await screen.findByText(text("cost.page.prepFree"))).toBeInTheDocument();
  expect(
    screen.getByText(`Files: 7 ${DOT} Pieces: 41 ${DOT} Made with embed-q`),
  ).toBeInTheDocument();
  expect(screen.getByText("Search your files")).toBeInTheDocument();
  expect(screen.getByText("R02")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: text("ask.cost.history") })).toHaveAttribute(
    "href",
    "/history",
  );
});

test("a paid generating row shows up-to, the real cost and the saved percent", async () => {
  const steps = [
    step({ step: "understanding", model_profile_id: "local-embed", input_tokens: 10 }),
    step({
      step: "generating",
      model_profile_id: "big-chat",
      local: false,
      input_tokens: 1200,
      output_tokens: 300,
      estimated_max_usd: "0.04",
      cost_usd: "0.01",
    }),
  ];
  setup("/cost", {
    detail: run({ estimated_max_usd: "0.04", cost_usd: "0.01", saved_percent: 75 }, steps),
  });
  await heading();
  expect(screen.getAllByText("up to $0.04").length).toBeGreaterThanOrEqual(2);
  expect(screen.getAllByText("$0.01").length).toBeGreaterThanOrEqual(2);
  expect(screen.getByText("75% less than the most")).toBeInTheDocument();
  expect(screen.getByText("1 of 2")).toBeInTheDocument();
  expect(screen.getByText(`1,200 in ${DOT} 300 out`)).toBeInTheDocument();
  expect(screen.getByText(text("cost.page.tokensOnline"))).toBeInTheDocument();
  const total = within(screen.getByRole("table")).getAllByRole("row").at(-1);
  if (!total) throw new Error("no total");
  expect(total).toHaveTextContent("1,210");
  expect(total).toHaveTextContent("300");
});

test("a real cost above the estimate shows a negative saved percent honestly", async () => {
  setup("/cost", {
    detail: run({ estimated_max_usd: "0.01", cost_usd: "0.02", saved_percent: -100 }),
  });
  await heading();
  expect(screen.getByText("100% more than the most")).toBeInTheDocument();
  expect(screen.queryByText(/less than the most/)).toBeNull();
});

test("an unknown cost stays unknown in the card, the row and the total", async () => {
  const steps = [
    step({
      step: "generating",
      model_profile_id: "mystery",
      local: false,
      input_tokens: 5,
      output_tokens: 6,
      estimated_max_usd: null,
      cost_usd: null,
    }),
  ];
  setup("/cost", { detail: run({ estimated_max_usd: null, cost_usd: null }, steps) });
  await heading();
  const rows = within(screen.getByRole("table")).getAllByRole("row");
  expect(within(rows[1] as HTMLElement).getAllByText("unknown")).toHaveLength(2);
  expect(within(rows[2] as HTMLElement).getAllByText("unknown")).toHaveLength(2);
  expect(screen.getAllByText("unknown").length).toBeGreaterThanOrEqual(6);
  expect(screen.getByText(text("cost.page.noPrice"))).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent("$0");
});

test("?run= loads that run and does not ask for the latest list", async () => {
  const seen: string[] = [];
  setup("/cost?run=abc-123", { seen });
  await heading();
  expect(seen).toContain(`${BASE}/usage/runs/abc-123`);
  expect(seen).not.toContain(`${BASE}/usage/runs`);
});

test("the loading state has the page title as h1", async () => {
  setup("/cost", { hanging: new Set([`${BASE}/usage/runs`]) });
  expect(await heading(text("cost.page.title"))).toBeInTheDocument();
  expect(screen.getByText(text("state.loading"))).toBeInTheDocument();
});

test.each([
  ["the latest list", "/cost", `${BASE}/usage/runs`],
  ["the run", "/cost?run=abc-123", `${BASE}/usage/runs/abc-123`],
])("an error on %s shows the title and Try again loads the run", async (_name, path, failed) => {
  const failing = new Set([failed]);
  setup(path, { failing });
  const alert = await screen.findByRole("alert", undefined, { timeout: 5000 });
  expect(alert).toHaveTextContent(text("flow.how.error"));
  expect(await heading(text("cost.page.title"))).toBeInTheDocument();
  failing.clear();
  fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
  expect(await heading()).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
});

test("no runs shows the empty card with a link home", async () => {
  setup("/cost", { runs: [] });
  expect(
    await screen.findByText(new RegExp(text("cost.page.empty")), undefined, { timeout: 5000 }),
  ).toBeInTheDocument();
  expect(screen.getByRole("link", { name: text("cost.page.askLink") })).toHaveAttribute(
    "href",
    "/",
  );
  expect(await heading(text("cost.page.title"))).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
});

test("an unknown run id shows the not-found text", async () => {
  setup("/cost?run=missing");
  expect(
    await screen.findByText(text("cost.page.notFound"), undefined, { timeout: 5000 }),
  ).toBeInTheDocument();
  expect(await heading(text("cost.page.title"))).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
});

test("an online embedding model says the cost is not recorded", async () => {
  setup("/cost", { localEmbed: false });
  await heading();
  expect(await screen.findByText(text("cost.page.prepUnrecorded"))).toBeInTheDocument();
});

test("renders in Arabic with rtl", async () => {
  await i18n.changeLanguage("ar");
  setup("/cost");
  await heading();
  expect(document.documentElement.dir).toBe("rtl");
  expect(screen.getByText(arText("cost.page.title"), { selector: "p" })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: arText("cost.page.colStep") })).toBeVisible();
  expect(/[\u0600-\u06ff]/.test(document.body.textContent)).toBe(true);
});
