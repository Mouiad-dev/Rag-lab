import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRouter,
} from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeAll, beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import { layoutNodes } from "./FlowCanvas.tsx";
import { stepStatus, type FlowCounts } from "./useFlowCounts.ts";
import StepCard from "./StepCard.tsx";
import { FLOW_STEPS } from "./steps.ts";

const BASE = `/api/v1/projects/${PROJECT_ID}`;

beforeAll(async () => {
  // The page is lazy-loaded; warm the module so cold transforms do not eat the find timeouts.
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
  display_name: `d${String(n)}.txt`,
  latest_version_number: 1,
});

function handler(failing: string[] = []) {
  return (req: Request): Response => {
    const path = new URL(req.url).pathname;
    if (path === "/health") return json({ status: "ok", version: "1.0.0" });
    if (path === "/api/v1/auth/me") return json({ mode: "dev", project_ids: [PROJECT_ID] });
    const hit = failing.find((f) => path === `${BASE}/${f}`);
    if (hit) return json({ detail: "no" }, 500);
    if (path === `${BASE}/documents`)
      return json({ items: [doc(1), doc(2), doc(3)], limit: 100, offset: 0 });
    if (path === `${BASE}/index-versions`) return json([]);
    if (path === `${BASE}/pipelines`) return json([]);
    if (path === `${BASE}/experiments`)
      return json({ items: [], next_before: null, next_before_id: null });
    if (path === `${BASE}/jobs`) return json([]);
    if (path === `${BASE}/approvals`) return json([]);
    if (path.includes("/catalogue/")) return json({ entries: [] });
    return json({});
  };
}

function setup(path: string, failing: string[] = []) {
  const h = handler(failing);
  const stub: typeof globalThis.fetch = (input, init) =>
    Promise.resolve(h(input instanceof Request ? input : new Request(input, init)));
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} />
    </QueryClientProvider>,
  );
  return { history };
}

async function stepList() {
  const heading = await screen.findByRole("heading", { name: en["flow.page.steps"] });
  const section = heading.closest("section");
  if (!section) throw new Error("no steps section");
  return within(section).getByRole("list");
}

test("/ lands on /flow with the page heading", async () => {
  const { history } = setup("/");
  // The first test pays the lazy route load; under heavy machine load 1 s is not enough.
  expect(
    await screen.findByRole("heading", { name: "Pipeline flow" }, { timeout: 5000 }),
  ).toBeInTheDocument();
  expect(history.location.pathname).toBe("/flow");
});

test("the ordered list shows the 12 steps in order", async () => {
  setup("/flow");
  const list = await stepList();
  const items = within(list).getAllByRole("listitem");
  expect(items).toHaveLength(12);
  FLOW_STEPS.forEach((step, i) => {
    const title = en[`flow.step.${step.id}.title` as keyof typeof en];
    expect(items[i]).toHaveTextContent(title);
    expect(items[i]).toHaveTextContent(String(i + 1));
  });
});

test("mocked counts appear next to their steps", async () => {
  setup("/flow");
  const list = await stepList();
  const items = within(list).getAllByRole("listitem");
  await waitFor(() => {
    expect(items[0]).toHaveTextContent("3 documents");
  });
  expect(items[5]).toHaveTextContent("0 index versions");
  expect(items[11]).toHaveTextContent("0 experiments");
});

test("a failing endpoint shows not available, not 0", async () => {
  setup("/flow", ["documents"]);
  const list = await stepList();
  const first = within(list).getAllByRole("listitem")[0];
  await waitFor(() => {
    expect(first).toHaveTextContent("Documents: not available");
  });
  expect(first).not.toHaveTextContent("0 documents");
  expect(first).not.toHaveTextContent("ready");
});

test("the list link opens the step screen", async () => {
  const { history } = setup("/flow");
  const list = await stepList();
  fireEvent.click(within(list).getByRole("link", { name: "Chunk" }));
  await waitFor(() => {
    expect(history.location.pathname).toBe("/chunking");
  });
});

test("the node Open screen link navigates and selecting a node updates the inspector", async () => {
  const { history } = setup("/flow");
  await stepList();
  const canvas = await screen.findByRole("region", { name: en["flow.page.canvas"] });
  expect(document.querySelector('[data-topic="upload"]')).not.toBeNull();
  // xyflow keeps nodes visibility:hidden until it has measured them, which jsdom cannot do.
  const chunkNode = canvas.querySelector('[data-step="chunk"]');
  if (!(chunkNode instanceof HTMLElement)) throw new Error("chunk node missing");
  fireEvent.click(within(chunkNode).getByRole("button", { hidden: true }));
  await waitFor(() => {
    expect(document.querySelector('[data-topic="chunk"]')).not.toBeNull();
  });
  expect(document.querySelector('[data-topic="upload"]')).toBeNull();
  fireEvent.click(within(chunkNode).getByRole("link", { hidden: true }));
  await waitFor(() => {
    expect(history.location.pathname).toBe("/chunking");
  });
});

test("StepCard selects on click and keeps a labelled Open screen link", async () => {
  const onSelect = vi.fn();
  const step = FLOW_STEPS[4];
  if (!step) throw new Error("step");
  const rootRoute = createRootRoute({
    component: () => (
      <StepCard
        step={step}
        n={5}
        selected={false}
        status="no_data"
        lines={["2 things"]}
        onSelect={onSelect}
      />
    ),
  });
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ["/"] }),
  });
  render(<RouterProvider router={router} />);
  fireEvent.click(await screen.findByRole("button", { name: /Chunk/ }));
  expect(onSelect).toHaveBeenCalledWith("chunk");
  expect(screen.getByRole("link", { name: /Chunk/ })).toHaveAttribute("href", "/chunking");
  expect(screen.getByText("2 things")).toBeInTheDocument();
});

test("Arabic translations and rtl", async () => {
  setup("/flow");
  await stepList();
  fireEvent.click(await screen.findByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByRole("heading", { name: ar["flow.page.title"] })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: ar["flow.page.steps"] })).toBeInTheDocument();
  expect(screen.getByRole("region", { name: ar["flow.page.canvas"] })).toBeInTheDocument();
  expect(screen.getAllByRole("link", { name: ar["nav.overview"] }).length).toBeGreaterThan(0);
});

test("RTL layout mirrors x positions within the same width", () => {
  const ltr = layoutNodes(false);
  const rtl = layoutNodes(true);
  const x = (list: typeof ltr, id: string) => list.find((n) => n.id === id)?.position.x;
  expect(x(ltr, "upload")).toBe(0);
  expect(x(rtl, "upload")).toBe(x(ltr, "index"));
  expect(x(rtl, "index")).toBe(x(ltr, "upload"));
  expect(x(rtl, "retrieve")).toBe(x(ltr, "index"));
  ltr.forEach((n, i) => {
    expect(rtl[i]?.position.y).toBe(n.position.y);
  });
});

test("status is based on the step's own primary count only", () => {
  const ok = (n: number) => ({ state: "ok" as const, n, more: false });
  const counts: FlowCounts = {
    documents: ok(5),
    index: ok(2),
    pipelines: ok(3),
    experiments: ok(0),
    jobs: ok(4),
    approvals: ok(1),
  };
  expect(stepStatus("evaluate", counts)).toBe("no_data");
  expect(stepStatus("generate", counts)).toBe("untracked");
  expect(stepStatus("index", { ...counts, index: ok(0), pipelines: ok(3) })).toBe("no_data");
  expect(stepStatus("upload", counts)).toBe("ready");
  expect(stepStatus("evaluate", { ...counts, experiments: ok(1) })).toBe("ready");
});
