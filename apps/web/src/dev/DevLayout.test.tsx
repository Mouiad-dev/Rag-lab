import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeAll, beforeEach, expect, test } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

const BASE = `/api/v1/projects/${PROJECT_ID}`;

beforeAll(async () => {
  await import("../flow/FlowPage.tsx");
}, 60_000);

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

function handle(req: Request): Response {
  const path = new URL(req.url).pathname;
  if (path === "/health") return json({ status: "ok", version: "1.0.0" });
  if (path === "/api/v1/auth/me") return json({ mode: "dev", project_ids: [PROJECT_ID] });
  if (path === `${BASE}/documents`) return json({ items: [], limit: 100, offset: 0 });
  if (path === `${BASE}/experiments`)
    return json({ items: [], next_before: null, next_before_id: null });
  if (path.includes("/catalogue/")) return json({ entries: [] });
  if (path === `${BASE}/index-versions` || path === `${BASE}/pipelines`) return json([]);
  return json({});
}

function setup(path: string) {
  const stub: typeof globalThis.fetch = (input, init) =>
    Promise.resolve(handle(input instanceof Request ? input : new Request(input, init)));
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

const TABS: [string, string, string][] = [
  ["keys", "dev.tabs.keys", "dev.tabs.keys"],
  ["models", "dev.tabs.models", "settings.title"],
  ["overview", "dev.tabs.overview", "flow.page.title"],
  ["assistant", "dev.tabs.assistant", "assistant.title"],
  ["pipelines", "dev.tabs.pipelines", "pipelines.title"],
  ["retrieval", "dev.tabs.retrieval", "retrieval.title"],
  ["chunking", "dev.tabs.chunking", "chunking.title"],
  ["catalogue", "dev.tabs.catalogue", "catalogue.title"],
  ["scout", "dev.tabs.scout", "scout.title"],
  ["experiments", "dev.tabs.experiments", "experiments.title"],
];

test("/dev redirects to /dev/keys", async () => {
  const { history } = setup("/dev");
  await waitFor(() => {
    expect(history.location.pathname).toBe("/dev/keys");
  });
  expect(await screen.findByRole("heading", { name: en["dev.tabs.keys"] })).toBeInTheDocument();
});

test.each(TABS)(
  "/dev/%s renders its page heading inside the card and marks its pill",
  async (slug, tabKey, headingKey) => {
    setup(`/dev/${slug}`);
    const heading = await screen.findByRole(
      "heading",
      { name: en[headingKey as keyof typeof en] },
      { timeout: 5000 },
    );
    expect(heading.closest('[data-slot="card"]')).not.toBeNull();
    const nav = screen.getByRole("navigation", { name: en["dev.tabs.label"] });
    const active = within(nav)
      .getAllByRole("link")
      .filter((l) => l.hasAttribute("aria-current"));
    expect(active).toHaveLength(1);
    expect(active[0]).toHaveAccessibleName(en[tabKey as keyof typeof en]);
    expect(active[0]).toHaveAttribute("href", `/dev/${slug}`);
  },
);

test("the page title, project id and mode toggle show above the pills", async () => {
  setup("/dev/keys");
  expect(await screen.findByRole("heading", { level: 1, name: "For dev" })).toBeInTheDocument();
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Expert mode" })).toBeInTheDocument();
  expect(screen.getByText(PROJECT_ID)).toBeInTheDocument();
});

test("/dev/pipelines?pipelineId=p1", async () => {
  const first = setup("/dev/pipelines?pipelineId=p1");
  await screen.findByRole("heading", { name: en["pipelines.title"] });
  expect(first.history.location.pathname).toBe("/dev/pipelines");
  expect(first.history.location.search).toBe("?pipelineId=p1");
});

test("search is kept on /dev/catalogue?id=R02", async () => {
  const { history } = setup("/dev/catalogue?id=R02");
  await screen.findByRole("heading", { name: en["catalogue.title"] });
  expect(history.location.pathname).toBe("/dev/catalogue");
  expect(history.location.search).toBe("?id=R02");
});

test("Arabic render is rtl and shows the Arabic tab names", async () => {
  setup("/dev/keys");
  fireEvent.click(await screen.findByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  const nav = await screen.findByRole("navigation", { name: ar["dev.tabs.label"] });
  expect(within(nav).getByRole("link", { name: ar["dev.tabs.models"] })).toBeInTheDocument();
});
