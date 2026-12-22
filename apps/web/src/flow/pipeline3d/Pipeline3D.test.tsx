import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "../../App.tsx";
import { createApiClient } from "../../api/client.ts";
import i18n from "../../i18n/index.ts";
import ar from "../../i18n/locales/ar.json";
import en from "../../i18n/locales/en.json";
import { FLOW_STEPS } from "../steps.ts";

type Key = keyof typeof en;
const title = (id: string, dict: Record<string, string> = en) =>
  dict[`flow.step.${id}.title`] ?? "";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
});

afterEach(() => {
  vi.restoreAllMocks();
});

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

function setup({ failing = false } = {}) {
  const fetchFn = (input: RequestInfo | URL) => {
    const url = input instanceof Request ? input.url : String(input);
    const path = new URL(url, "http://localhost").pathname;
    if (path === "/health") return Promise.resolve(json({ status: "ok", version: "0" }));
    if (path.endsWith("/documents")) {
      if (failing) return Promise.resolve(json({}, 500));
      return Promise.resolve(json({ items: [{}, {}], offset: 0, limit: 100 }));
    }
    return Promise.resolve(json([], 200));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: fetchFn });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: ["/flow"] })} />
    </QueryClientProvider>,
  );
}

const scene = async (dict: Record<string, string> = en) =>
  within(await screen.findByRole("region", { name: dict["flow.3d.title"] }));

test("shows all 12 steps as buttons, in order, with the first one selected", async () => {
  setup();
  const s = await scene();
  const steps = within(s.getByRole("group", { name: en["flow.page.steps"] }));
  expect(steps.getAllByRole("button").map((b) => b.textContent)).toEqual(
    FLOW_STEPS.map((step, i) => `${String(i + 1)}${title(step.id)}`),
  );
  expect(steps.getByRole("button", { pressed: true })).toHaveTextContent(title("upload"));
  expect(await s.findByText("2 documents")).toBeInTheDocument();
});

test("a click on a step or its model shows that step and links to its screen", async () => {
  setup();
  const s = await scene();
  fireEvent.click(s.getByRole("button", { name: /Chunk$/ }));
  expect(s.getByRole("heading", { level: 3 })).toHaveTextContent(title("chunk"));
  expect(s.getByRole("link")).toHaveAttribute("href", "/dev/chunking");

  const model = document.querySelector('polygon[data-step="generate"]');
  if (!model) throw new Error("no model");
  fireEvent.click(model);
  expect(s.getByRole("heading", { level: 3 })).toHaveTextContent(title("generate"));
});

test("previous and next walk through the steps and wrap around", async () => {
  setup();
  const s = await scene();
  fireEvent.click(s.getByRole("button", { name: en["flow.3d.prev"] }));
  expect(s.getByRole("heading", { level: 3 })).toHaveTextContent(title("evaluate"));
  fireEvent.click(s.getByRole("button", { name: en["flow.3d.next"] }));
  expect(s.getByRole("heading", { level: 3 })).toHaveTextContent(title("upload"));
});

test("turning redraws the scene, reset brings the start view back, motion can be paused", async () => {
  // With reduced motion the scene turns in one step.
  const real = window.matchMedia.bind(window);
  vi.spyOn(window, "matchMedia").mockImplementation((query) => ({
    ...real(query),
    matches: query.includes("reduced-motion"),
  }));
  setup();
  const s = await scene();
  const shape = () => document.querySelector('polygon[data-step="index"]')?.getAttribute("points");
  const start = shape();
  fireEvent.click(s.getByRole("button", { name: en["flow.3d.turnLeft"] }));
  expect(shape()).not.toBe(start);
  fireEvent.click(s.getByRole("button", { name: en["flow.3d.reset"] }));
  expect(shape()).toBe(start);
  fireEvent.click(s.getByRole("button", { name: en["flow.3d.pause"] }));
  expect(document.querySelector(".p3-paused")).not.toBeNull();
  expect(s.getByRole("button", { name: en["flow.3d.play"] })).toBeInTheDocument();
});

test("a drag turns the scene, picks nothing, and ends when the button is up", async () => {
  setup();
  const s = await scene();
  const area = s.getByRole("group", { name: en["flow.page.steps"] });
  area.setPointerCapture = vi.fn();
  const shape = () => document.querySelector('polygon[data-step="index"]')?.getAttribute("points");
  const at = (x: number, over: object = {}) => ({
    pointerId: 1,
    isPrimary: true,
    button: 0,
    buttons: 1,
    clientX: x,
    clientY: 50,
    ...over,
  });
  const model = document.querySelector('polygon[data-step="chunk"]');
  if (!model) throw new Error("no model");
  const start = shape();
  fireEvent.pointerDown(model, at(100));
  fireEvent.pointerMove(area, at(180, { pointerId: 2, isPrimary: false }));
  expect(shape()).toBe(start); // a second finger does not turn it
  fireEvent.pointerMove(area, at(180));
  const turned = shape();
  expect(turned).not.toBe(start);
  fireEvent.pointerUp(area, at(180, { buttons: 0 }));
  fireEvent.click(model);
  expect(s.getByRole("heading", { level: 3 })).toHaveTextContent(title("upload"));

  // Released outside before the drag began: coming back must not turn the scene.
  fireEvent.pointerDown(model, at(100));
  fireEvent.pointerMove(area, at(200, { buttons: 0 }));
  fireEvent.pointerMove(area, at(260, { buttons: 0 }));
  expect(shape()).toBe(turned);
});

test("a failed count is not available, never zero, and the scene still shows", async () => {
  setup({ failing: true });
  const s = await scene();
  expect(await s.findByText("Documents: not available")).toBeInTheDocument();
});

test("Arabic uses the Arabic names and runs from right to left", async () => {
  await i18n.changeLanguage("ar");
  setup();
  const s = await scene(ar);
  const at = (id: string) => {
    const li = s.getByRole("button", { name: new RegExp(`${title(id, ar)}$`) }).closest("li");
    return Number(/translate\((-?[\d.]+)px/.exec(li?.style.transform ?? "")?.[1]);
  };
  expect(at("upload")).toBeGreaterThan(at("index"));
});

test("every text of the scene exists in both languages", () => {
  const keys = (Object.keys(en) as Key[]).filter((k) => k.startsWith("flow.3d."));
  expect(keys.length).toBeGreaterThan(10);
  for (const k of keys) expect(ar[k]).toMatch(/[\u0600-\u06ff]/);
});
