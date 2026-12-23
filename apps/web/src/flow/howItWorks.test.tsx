import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import { beforeAll, beforeEach, expect, test } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

const BASE = `/api/v1/projects/${PROJECT_ID}`;

beforeAll(async () => {
  await import("./FlowPage.tsx");
}, 60_000);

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

const doc = (n: number) => ({
  document_id: `00000000-0000-4000-8000-00000000000${String(n)}`,
  display_name: `file-${String(n)}.txt`,
  latest_version_number: 1,
  created_at: "2026-01-01T00:00:00Z",
});

const version = (over: Record<string, unknown> = {}) => ({
  id: "00000000-0000-4000-8000-0000000000aa",
  state: "ready",
  chunk_count: 41,
  chunker_id: "chunker-xyz",
  chunker_version: "1",
  created_at: "2026-01-01T00:00:00Z",
  embedding_dim: 8,
  embedding_key: "k",
  embedding_model: "embed-model-q",
  embedding_provider: "prov-a",
  extraction_view_count: 7,
  ready_at: "2026-01-01T00:00:00Z",
  ...over,
});

const apiModel = (provider: string, model: string, local: boolean) => ({
  capabilities: {},
  id: `${provider}/${model}`,
  key_status: "not_required",
  kind: "chat",
  local,
  model,
  origin: null,
  provider,
  used_by: [],
});

interface Data {
  docs?: number;
  versions?: unknown[];
  models?: unknown[];
  failing?: string[];
}

function setup(path: string, data: Data = {}) {
  const { docs = 2, versions = [version()], models, failing = [] } = data;
  const apiModels = models ?? [apiModel("prov-a", "embed-model-q", true)];
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const p = new URL(req.url).pathname;
    if (p === "/health") return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    if (p === "/api/v1/auth/me")
      return Promise.resolve(json({ mode: "dev", project_ids: [PROJECT_ID] }));
    if (failing.some((f) => p === `${BASE}/${f}`))
      return Promise.resolve(json({ detail: "no" }, 500));
    if (p === `${BASE}/documents`)
      return Promise.resolve(
        json({ items: Array.from({ length: docs }, (_, i) => doc(i + 1)), limit: 100, offset: 0 }),
      );
    if (p === `${BASE}/index-versions`) return Promise.resolve(json(versions));
    if (p === `${BASE}/settings/providers`)
      return Promise.resolve(
        json({
          api_models: apiModels,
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
    // The 3D scene above the lines has its own tests; here the project is empty.
    if (p === `${BASE}/usage/runs`)
      return Promise.resolve(json({ items: [], next_before: null, next_before_id: null }));
    if (p === `${BASE}/pipeline-status`)
      return Promise.resolve(
        json({
          contract_version: "1.0",
          at: "2026-01-01T00:00:00Z",
          files: { count: 0, versions: 0, last_added_at: null },
          reading: { files_read: 0, files_waiting: 0, pages: null, chars: 0, blocks: 0 },
          index: { ready: null, building: null, files_not_indexed: 0 },
          jobs: [],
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

async function page() {
  return screen.findByRole("heading", { name: en["flow.how.title"] }, { timeout: 5000 });
}

test("both lines and all stop names show, with real index data in the hints", async () => {
  setup("/flow");
  await page();
  expect(await screen.findByRole("heading", { name: en["flow.how.line1"] })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: en["flow.how.line2"] })).toBeInTheDocument();
  for (const k of ["flow.how.line1", "flow.how.line2"] as const) {
    const region = screen.getByRole("region", { name: en[k] });
    expect(region).toHaveAttribute("tabindex", "0");
    expect(within(region).getByRole("list")).toBeInTheDocument();
  }
  const lists = screen.getAllByRole("list");
  const line1 = lists.find((l) => within(l).queryByText(en["flow.how.split"]));
  const line2 = lists.find((l) => within(l).queryByText(en["ask.stop.understand"]));
  if (!line1 || !line2) throw new Error("lines missing");
  for (const k of ["read", "split", "embed", "save"] as const) {
    expect(within(line1).getByText(en[`flow.how.${k}`])).toBeInTheDocument();
  }
  for (const k of ["understand", "search", "pick", "answer", "check"] as const) {
    expect(within(line2).getByText(en[`ask.stop.${k}`])).toBeInTheDocument();
  }
  expect(within(line1).getByText("7 file versions read")).toBeInTheDocument();
  expect(within(line1).getByText("41 pieces")).toBeInTheDocument();
  expect(within(line1).getByText("chunker-xyz")).toBeInTheDocument();
  expect(within(line1).getByText("embed-model-q")).toBeInTheDocument();
  expect(within(line2).getByText("embed-model-q")).toBeInTheDocument();
  expect(within(line2).getByText("R02")).toBeInTheDocument();
  expect(within(line2).getByText("Keeps the best 5")).toBeInTheDocument();
});

test("all local shows Free (all local) and no cost link", async () => {
  setup("/flow");
  await page();
  await waitFor(() => {
    expect(screen.getAllByText(en["flow.how.free"])).toHaveLength(2);
  });
  expect(screen.queryByRole("link", { name: en["flow.how.seeCost"] })).toBeNull();
});

test("one remote model shows the online label and the cost link", async () => {
  setup("/flow", {
    models: [apiModel("prov-a", "embed-model-q", true), apiModel("prov-b", "chat-big", false)],
  });
  await page();
  expect(await screen.findByText(new RegExp(en["flow.how.online"]))).toBeInTheDocument();
  expect(screen.getByRole("link", { name: en["flow.how.seeCost"] })).toHaveAttribute(
    "href",
    "/cost",
  );
  expect(screen.getAllByText(en["flow.how.free"])).toHaveLength(1);
});

test("an embedding model with no matching local entry says cost not known", async () => {
  setup("/flow", { models: [apiModel("prov-z", "other", true)] });
  await page();
  expect(await screen.findByText(en["flow.how.costUnknown"])).toBeInTheDocument();
});

test("no documents shows the empty card with a link to files", async () => {
  setup("/flow", { docs: 0, versions: [] });
  await page();
  expect(await screen.findByText(new RegExp(en["flow.how.noFiles"]))).toBeInTheDocument();
  expect(screen.getByRole("link", { name: en["ask.noFiles.link"] })).toHaveAttribute(
    "href",
    "/files",
  );
  expect(screen.queryByRole("heading", { name: en["flow.how.line2"] })).toBeNull();
});

test("documents but no ready index: line 1 says not ready, line 2 still shows", async () => {
  setup("/flow", { versions: [version({ state: "building" })] });
  await page();
  expect(await screen.findByText(en["flow.how.notReady"])).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: en["flow.how.line2"] })).toBeInTheDocument();
  expect(screen.getByText(en["ask.stop.check"])).toBeInTheDocument();
  expect(screen.queryByText(/This is what really ran for/)).toBeNull();
});

test.each(["documents", "settings/providers"])(
  "a failed %s request shows one error line",
  async (failing) => {
    setup("/flow", { failing: [failing] });
    await page();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(en["flow.how.error"]);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.queryByRole("heading", { name: en["flow.how.line2"] })).toBeNull();
  },
);

test("a request error shows one error line and no zeros", async () => {
  setup("/flow", { failing: ["index-versions"] });
  await page();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(en["flow.how.error"]);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(document.body).not.toHaveTextContent("0 pieces");
  expect(document.body).not.toHaveTextContent("0 file versions");
  expect(screen.queryByRole("heading", { name: en["flow.how.line1"] })).toBeNull();
});

test("footer lists up to three names, then and N more", async () => {
  setup("/flow", { docs: 2 });
  await page();
  expect(
    await screen.findByText(/This is what really ran for file-1\.txt, file-2\.txt\./),
  ).toBeInTheDocument();
  const footer = (await screen.findByText(/This is what really ran for/)).closest("p");
  if (!footer) throw new Error("footer missing");
  expect(within(footer).getByRole("link", { name: en["nav.dev"] })).toHaveAttribute("href", "/dev");
});

test("footer shows and 2 more beyond three files", async () => {
  setup("/flow", { docs: 5 });
  await page();
  expect(
    await screen.findByText(/ran for file-1\.txt, file-2\.txt, file-3\.txt and 2 more\./),
  ).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent("file-4.txt");
});

test("renders in Arabic with rtl", async () => {
  await i18n.changeLanguage("ar");
  setup("/flow");
  expect(
    await screen.findByRole("heading", { name: ar["flow.how.title"] }, { timeout: 5000 }),
  ).toBeInTheDocument();
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByRole("heading", { name: ar["flow.how.line1"] })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: ar["flow.how.line2"] })).toBeInTheDocument();
  expect(screen.getByText(ar["flow.how.split"])).toBeInTheDocument();
  expect(/[\u0600-\u06ff]/.test(document.body.textContent)).toBe(true);
});

test("/dev/overview still renders the old flow page", async () => {
  setup("/dev/overview");
  expect(
    await screen.findByRole("heading", { name: en["flow.page.steps"] }, { timeout: 5000 }),
  ).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: en["flow.how.title"] })).toBeNull();
});
