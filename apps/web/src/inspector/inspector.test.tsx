import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from "@tanstack/react-router";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import { createApiClient } from "../api/client.ts";
import StepPage from "../flow/StepPage.tsx";
import { FLOW_STEPS } from "../flow/steps.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import { UiPrefsProvider } from "../prefs/UiPrefs.tsx";
import { INSPECTOR_KEY } from "./InspectorDrawer.tsx";
import {
  InspectorProvider,
  usePublishInspector,
  type InspectorFacts,
} from "./InspectorContext.tsx";

const techniquesRaw = import.meta.glob("../../../../config/techniques.json", {
  query: "?raw",
  import: "default",
  eager: true,
});

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

interface Mocks {
  providers?: number | unknown;
  catalogue?: number | unknown;
}

function reply(spec: number | unknown, fallback: unknown): Response {
  if (typeof spec === "number") {
    return new Response(JSON.stringify({ error: { code: "x" } }), {
      status: spec,
      headers: { "content-type": "application/json" },
    });
  }
  return new Response(JSON.stringify(spec ?? fallback), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

const EMPTY_PROVIDERS = { api_models: [], providers_file: { status: "absent", endpoints: [] } };

function Page({ facts }: { facts: InspectorFacts }) {
  usePublishInspector("rerank", facts);
  return (
    <StepPage topic="rerank">
      <p>content</p>
    </StepPage>
  );
}

function renderPage(facts: InspectorFacts, mocks: Mocks = {}) {
  const client = createApiClient({
    baseUrl: "http://localhost",
    fetch: (input, init) => {
      const req = input instanceof Request ? input : new Request(input, init);
      if (req.url.includes("/settings/providers")) {
        return Promise.resolve(reply(mocks.providers, EMPTY_PROVIDERS));
      }
      if (req.url.includes("/catalogue/techniques")) {
        return Promise.resolve(reply(mocks.catalogue, { entries: [] }));
      }
      return Promise.resolve(reply(404, {}));
    },
  });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const rootRoute = createRootRoute();
  const home = createRoute({
    getParentRoute: () => rootRoute,
    path: "/",
    component: () => <Page facts={facts} />,
  });
  const catalogue = createRoute({
    getParentRoute: () => rootRoute,
    path: "/catalogue",
    component: () => <p>catalogue page</p>,
  });
  const router = createRouter({
    routeTree: rootRoute.addChildren([home, catalogue]),
    history: createMemoryHistory({ initialEntries: ["/"] }),
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <UiPrefsProvider>
        <InspectorProvider client={client}>
          {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
          <RouterProvider router={router as any} />
        </InspectorProvider>
      </UiPrefsProvider>
    </QueryClientProvider>,
  );
}

async function drawer() {
  return within(await screen.findByRole("complementary"));
}

test("every step's techniqueIds exist in config/techniques.json", () => {
  const catalogue = JSON.parse(Object.values(techniquesRaw)[0] as string) as {
    techniques: { id: string }[];
  };
  const ids = new Set(catalogue.techniques.map((x) => x.id));
  expect(FLOW_STEPS).toHaveLength(12);
  for (const step of FLOW_STEPS) {
    for (const id of step.techniqueIds) expect(ids.has(id), `${step.id} ${id}`).toBe(true);
  }
  expect(FLOW_STEPS.find((s) => s.id === "rerank")?.techniqueIds).toEqual(["R19", "R20"]);
});

test("no facts: four values read not recorded", async () => {
  renderPage({});
  const d = await drawer();
  expect(d.getAllByText("not recorded")).toHaveLength(4);
  expect(d.getByText("Model use is unknown for this step.")).toBeInTheDocument();
});

test("cost is shown verbatim from the API string", async () => {
  renderPage({ usage: { costUsd: "0.0012" } });
  const d = await drawer();
  expect(d.getByText("0.0012 USD (estimate)")).toBeInTheDocument();
});

test("null cost reads not recorded", async () => {
  renderPage({ usage: { costUsd: null, modelCalls: 2, inputTokens: 10, outputTokens: 5 } });
  const d = await drawer();
  expect(d.getAllByText("not recorded")).toHaveLength(2);
  expect(d.queryByText(/USD/)).toBeNull();
  expect(d.getByText("in 10, out 5")).toBeInTheDocument();
});

test("latency label names its source", async () => {
  renderPage({ latency: { ms: 1234, source: "browser_round_trip" } });
  const d = await drawer();
  expect(d.getByText("1,234 ms (measured in the browser)")).toBeInTheDocument();
});

const LOCAL_MODEL = {
  id: "ollama-rerank",
  kind: "rerank",
  provider: "ollama",
  model: "bge",
  local: true,
  key_status: "not_required",
  origin: null,
  used_by: [],
  capabilities: {},
};

test("a local model shows the local badge", async () => {
  renderPage(
    { modelUse: [{ profileId: "ollama-rerank", role: "reranker" }] },
    { providers: { ...EMPTY_PROVIDERS, api_models: [LOCAL_MODEL] } },
  );
  const d = await drawer();
  expect(await d.findByText(/Local, no API cost/)).toBeInTheDocument();
  expect(d.getByText(/Key status: not_required/)).toBeInTheDocument();
});

test("a remote model says it may cost money", async () => {
  renderPage(
    { modelUse: [{ model: "bge", role: "reranker" }] },
    { providers: { ...EMPTY_PROVIDERS, api_models: [{ ...LOCAL_MODEL, local: false }] } },
  );
  const d = await drawer();
  expect(await d.findByText(/Remote provider, may cost money/)).toBeInTheDocument();
});

test("same model on two providers: provider decides, never Local", async () => {
  renderPage(
    { modelUse: [{ model: "bge", provider: "remote-co", role: "reranker" }] },
    {
      providers: {
        ...EMPTY_PROVIDERS,
        api_models: [
          LOCAL_MODEL,
          { ...LOCAL_MODEL, id: "remote-rerank", provider: "remote-co", local: false },
        ],
      },
    },
  );
  const d = await drawer();
  expect(await d.findByText(/Remote provider, may cost money/)).toBeInTheDocument();
  expect(d.queryByText(/Local/)).toBeNull();
});

test("an ambiguous model name with no provider reads unknown", async () => {
  renderPage(
    { modelUse: [{ model: "bge", role: "reranker" }] },
    {
      providers: {
        ...EMPTY_PROVIDERS,
        api_models: [LOCAL_MODEL, { ...LOCAL_MODEL, id: "other", provider: "x", local: false }],
      },
    },
  );
  const d = await drawer();
  expect(await d.findByText(/unknown/)).toBeInTheDocument();
  expect(d.queryByText(/Local/)).toBeNull();
});

test("providers 403 reads unknown and never Local", async () => {
  renderPage({ modelUse: [{ profileId: "ollama-rerank", role: "reranker" }] }, { providers: 403 });
  const d = await drawer();
  expect(await d.findByText(/unknown/)).toBeInTheDocument();
  expect(d.queryByText(/Local/)).toBeNull();
});

test("a model with no match reads unknown", async () => {
  renderPage({ modelUse: [{ profileId: "other", role: "reranker" }] });
  const d = await drawer();
  expect(await d.findByText(/unknown/)).toBeInTheDocument();
  expect(d.queryByText(/Local/)).toBeNull();
});

test("modelUse none says the step does not call a model", async () => {
  renderPage({ modelUse: "none" });
  const d = await drawer();
  expect(d.getByText("This step does not call a model.")).toBeInTheDocument();
});

test("catalogue failure shows the ID badge without a name", async () => {
  renderPage({ techniques: [{ id: "R19" }] }, { catalogue: 403 });
  const d = await drawer();
  const link = await d.findByRole("link", { name: "R19" });
  expect(link).toHaveAttribute("href", "/dev/catalogue?id=R19");
});

test("catalogue name is shown when the query succeeds", async () => {
  renderPage(
    { techniques: [{ id: "R19" }] },
    { catalogue: { entries: [{ id: "R19", name: "Cross-encoder rerank" }] } },
  );
  const d = await drawer();
  expect(await d.findByRole("link", { name: /R19.*Cross-encoder rerank/ })).toHaveAttribute(
    "href",
    "/dev/catalogue?id=R19",
  );
});

test("beginner hides raw JSON and expert shows it", async () => {
  const { unmount } = renderPage({ raw: { hello: "world" } });
  let d = await drawer();
  expect(d.queryByText(/"hello"/)).toBeNull();
  unmount();
  window.localStorage.setItem("ragf.mode", "expert");
  renderPage({ raw: { hello: "world" } });
  d = await drawer();
  expect(d.getByText(/"hello": "world"/)).toBeInTheDocument();
  expect(d.getByText(/RunDetail|PreviewStageView/)).toBeInTheDocument();
});

test("raw HTML is rendered as text, not markup", async () => {
  window.localStorage.setItem("ragf.mode", "expert");
  const xss = "<img src=x onerror=alert(1)>";
  const { container } = renderPage({ raw: { note: xss } });
  const d = await drawer();
  const pre = d.getByText(/onerror/);
  expect(pre.tagName).toBe("PRE");
  expect(pre.textContent).toContain(xss);
  expect(container.querySelector("img")).toBeNull();
});

test("toggle sets aria-expanded by keyboard activation and persists", async () => {
  renderPage({});
  const d = await drawer();
  const toggle = d.getByRole("button", { name: "Collapse inspector" });
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  toggle.focus();
  expect(toggle).toHaveFocus();
  fireEvent.click(toggle);
  expect(d.getByRole("button", { name: "Expand inspector" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
  expect(window.localStorage.getItem(INSPECTOR_KEY)).toBe("closed");
  expect(d.queryByText("What it does")).toBeNull();
});

test("Arabic: rtl direction and logical end classes", async () => {
  await i18n.changeLanguage("ar");
  renderPage({});
  const aside = await screen.findByRole("complementary");
  expect(document.documentElement.dir).toBe("rtl");
  expect(aside.className).toContain("lg:border-s");
  expect(aside.className).not.toMatch(/(^|\s)(lg:)?(left|right)-|border-[lr]\b/);
  expect(within(aside).getByRole("heading", { level: 2 }).textContent).toBe(
    ar["inspector.drawer.title"],
  );
});
