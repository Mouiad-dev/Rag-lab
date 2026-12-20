import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import SpanColumns, { type StrategyResult } from "./SpanColumns.tsx";
import { cpSlice } from "../text/codepoints.ts";
import { CHUNKING_STRATEGIES } from "./strategies.ts";

const DOC = "11111111-1111-4111-8111-111111111111";
const VER = "22222222-2222-4222-8222-222222222222";
const VIEW = "55555555-5555-4555-8555-555555555555";
const BASE = `/api/v1/projects/${PROJECT_ID}`;

// Emoji (2 UTF-16 units, 1 code point) before the spans, then Arabic.
const EMOJI = "\u{1F600}";
const ARABIC = String.fromCodePoint(0x645, 0x631, 0x62d, 0x628, 0x627);
const TEXT = `${EMOJI} hello ${ARABIC} world`;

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

function chunk(start: number, end: number, extra: Record<string, unknown> = {}) {
  return {
    start,
    end,
    token_count: end - start,
    heading_path: null,
    parent_id: null,
    ...extra,
  };
}

function result(overrides: Partial<StrategyResult>): StrategyResult {
  return {
    label: "s",
    technique_id: "C01",
    status: "ok",
    chunks: [],
    parents: [],
    overlap_chars: 0,
    ...overrides,
  };
}

const viewSummary = {
  id: VIEW,
  document_id: DOC,
  document_version_id: VER,
  extractor: "plain_text",
  extractor_version: "1",
  profile_id: "p",
  block_count: 1,
  char_count: 19,
  canonical_sha256: "y",
  unicode_version: "16",
  warnings: [],
  page_count: null,
  created_at: "2026-01-01T00:00:00Z",
};

function setup(path: string, strategies: unknown[] = [], noDocuments = false) {
  const calls: Request[] = [];
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    calls.push(req.clone());
    const url = new URL(req.url);
    const p = url.pathname;
    if (p === "/health") return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    if (p.endsWith("chunking:preview")) return Promise.resolve(json({ strategies }));
    if (p === `${BASE}/views/${VIEW}`) {
      return Promise.resolve(json({ ...viewSummary, blocks: [], canonical_text: TEXT }));
    }
    if (p === `${BASE}/versions/${VER}/views`) return Promise.resolve(json([viewSummary]));
    if (p === `${BASE}/documents/${DOC}/versions`) {
      return Promise.resolve(
        json([
          {
            version_id: VER,
            document_id: DOC,
            version_number: 1,
            original_filename: "alpha.txt",
            media_type: "text/plain",
            sha256: "x",
            size_bytes: 3,
            text_encoding: "utf-8",
            deduplicated: false,
            created_at: "2026-01-01T00:00:00Z",
          },
        ]),
      );
    }
    if (p === `${BASE}/documents`) {
      return Promise.resolve(
        json({
          items: noDocuments
            ? []
            : [
                {
                  document_id: DOC,
                  display_name: "alpha.txt",
                  latest_version_number: 1,
                  created_at: "2026-01-01T00:00:00Z",
                },
              ],
          limit: 100,
          offset: 0,
        }),
      );
    }
    return Promise.resolve(json({ detail: "nope" }, 404));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} />
    </QueryClientProvider>,
  );
  return { calls };
}

const previews = (calls: Request[]) => calls.filter((c) => c.url.endsWith("chunking:preview"));

async function compareReady() {
  const button = await screen.findByRole("button", { name: en["chunking.compare"] });
  await waitFor(() => {
    expect(button).toBeEnabled();
  });
  return button;
}

test("two stubbed strategies render two columns with correct counts", async () => {
  const { calls } = setup(`/chunking?viewId=${VIEW}`, [
    result({ label: "alpha", chunks: [chunk(2, 7), chunk(8, 13)] }),
    result({
      label: "beta",
      technique_id: "C05",
      chunks: [chunk(0, 5), chunk(5, 10), chunk(10, 19)],
    }),
  ]);
  fireEvent.click(await compareReady());
  const colA = await screen.findByRole("region", { name: "alpha" });
  const colB = screen.getByRole("region", { name: "beta" });
  expect(colA).toHaveTextContent("2 chunks");
  expect(colB).toHaveTextContent("3 chunks");
  expect(colB).toHaveTextContent("lab-regex-v1 estimate");
  expect(previews(calls)).toHaveLength(1);
  const body = (await previews(calls)[0]?.json()) as { view_id: string; strategies: unknown[] };
  expect(body.view_id).toBe(VIEW);
  expect(body.strategies).toHaveLength(2);
});

test("chunk text equals cpSlice of the code-point offsets (emoji and Arabic)", () => {
  // Code points: emoji=0, hello=2..7, Arabic=8..13, world=14..19.
  const chunks = [chunk(2, 7), chunk(8, 13), chunk(14, 19)];
  const { container } = render(
    <SpanColumns text={TEXT} results={[result({ label: "cp", chunks })]} />,
  );
  const textOf = (n: number) =>
    Array.from(container.querySelectorAll(`[data-chunks~="${String(n)}"]`))
      .map((el) => el.textContent)
      .join("");
  expect(textOf(1)).toBe("hello");
  expect(textOf(2)).toBe(ARABIC);
  expect(textOf(3)).toBe("world");
  chunks.forEach((c, i) => {
    expect(textOf(i + 1)).toBe(cpSlice(TEXT, c.start, c.end));
  });
  // UTF-16 slicing would be off by one because of the emoji.
  expect(TEXT.slice(2, 7)).not.toBe("hello");
});

test("requires_models shows its message and no spans", async () => {
  setup(`/chunking?viewId=${VIEW}`, [
    result({ label: "needs", technique_id: "C15", status: "requires_models" }),
    result({ label: "fine", chunks: [chunk(0, 5)] }),
  ]);
  fireEvent.click(await compareReady());
  const col = await screen.findByRole("region", { name: "needs" });
  expect(within(col).getByText(en["chunking.status.requires_models"])).toBeInTheDocument();
  expect(col.querySelectorAll("[data-chunks]")).toHaveLength(0);
  expect(within(col).queryByRole("alert")).not.toBeInTheDocument();
});

test("not_applicable and too_many_chunks show localized messages", async () => {
  setup(`/chunking?viewId=${VIEW}`, [
    result({ label: "na", technique_id: "C10", status: "not_applicable" }),
    result({ label: "many", status: "too_many_chunks" }),
  ]);
  fireEvent.click(await compareReady());
  expect(await screen.findByText(en["chunking.status.not_applicable"])).toBeInTheDocument();
  expect(screen.getByText(en["chunking.status.too_many_chunks"])).toBeInTheDocument();
});

test("invalid JSON config blocks the request", async () => {
  const { calls } = setup(`/chunking?viewId=${VIEW}`, []);
  const button = await compareReady();
  const [first] = screen.getAllByLabelText(en["chunking.row.config"]);
  fireEvent.change(first as HTMLElement, { target: { value: "{not json" } });
  fireEvent.click(button);
  expect(await screen.findByRole("alert")).toHaveTextContent("strategy 1");
  expect(previews(calls)).toHaveLength(0);
});

test("overlapping chunks get the overlap style", () => {
  const { container } = render(
    <SpanColumns
      text={TEXT}
      results={[result({ chunks: [chunk(0, 8), chunk(2, 13)], overlap_chars: 6 })]}
    />,
  );
  const overlap = container.querySelector('[data-overlap="true"]');
  expect(overlap).not.toBeNull();
  expect(overlap).toHaveClass("span-overlap");
  expect(overlap).toHaveAttribute("data-chunks", "1 2");
  expect(overlap?.textContent).toBe(cpSlice(TEXT, 2, 8));
  expect(screen.getByText(/Overlap: 6 characters/)).toBeInTheDocument();
});

test("a fifth strategy cannot be added", async () => {
  setup(`/chunking`);
  const add = await screen.findByRole("button", { name: en["chunking.add"] });
  fireEvent.click(add);
  fireEvent.click(add);
  expect(screen.getAllByLabelText(en["chunking.row.config"])).toHaveLength(4);
  expect(add).toBeDisabled();
  expect(screen.getByText(en["chunking.max"])).toBeInTheDocument();
});

test("Arabic flips dir on the chunking page", async () => {
  await i18n.changeLanguage("ar");
  setup(`/chunking`);
  expect(await screen.findByRole("heading", { name: ar["chunking.title"] })).toBeInTheDocument();
  expect(document.documentElement.dir).toBe("rtl");
});

// The catalogue is read as raw text so the test needs no Node typings.
const catalogueRaw = import.meta.glob("../../../../config/techniques.json", {
  query: "?raw",
  import: "default",
  eager: true,
});

test("strategy list is exactly the implemented chunking entries and has no C11", () => {
  const raw = Object.values(catalogueRaw)[0] as string;
  const catalogue = JSON.parse(raw) as {
    techniques: { id: string; category: string; status: string }[];
  };
  const expected = catalogue.techniques
    .filter((tech) => tech.category === "chunking" && tech.status === "implemented")
    .map((tech) => tech.id)
    .sort();
  const actual = CHUNKING_STRATEGIES.map((s) => s.id).sort();
  expect(actual).toEqual(expected);
  expect(actual).not.toContain("C11");
});

test("/chunking?viewId= preselects document, version and view", async () => {
  setup(`/chunking?viewId=${VIEW}`);
  await waitFor(() => {
    expect(screen.getByLabelText(en["chunking.pick.view"])).toHaveValue(VIEW);
  });
  expect(screen.getByLabelText(en["chunking.pick.document"])).toHaveValue(DOC);
  expect(screen.getByLabelText(en["chunking.pick.version"])).toHaveValue(VER);
});

async function inspectorPanel() {
  return within(await screen.findByRole("complementary", { name: en["inspector.drawer.title"] }));
}

test("inspector lists the chosen strategy IDs and says no model for listed ones", async () => {
  setup(`/chunking?viewId=${VIEW}`, [
    result({ label: "C01", chunks: [chunk(0, 5)] }),
    result({ label: "C05", technique_id: "C05", chunks: [chunk(0, 5)] }),
  ]);
  fireEvent.click(await compareReady());
  await screen.findByRole("region", { name: "C01" });
  const panel = await inspectorPanel();
  expect(await panel.findByRole("link", { name: /^C01/ })).toBeInTheDocument();
  expect(panel.getByRole("link", { name: /^C05/ })).toBeInTheDocument();
  expect(panel.getByText(en["inspector.model.none"])).toBeInTheDocument();
});

test("a model-based strategy shows unknown model use, never none", async () => {
  setup(`/chunking?viewId=${VIEW}`, [
    result({ label: "fine", chunks: [chunk(0, 5)] }),
    result({ label: "needs", technique_id: "C15", status: "requires_models" }),
  ]);
  const button = await compareReady();
  const strategySelects = screen.getAllByLabelText(en["chunking.row.strategy"]);
  fireEvent.change(strategySelects[1] as HTMLElement, { target: { value: "C15" } });
  fireEvent.click(button);
  await screen.findByRole("region", { name: "needs" });
  const panel = await inspectorPanel();
  expect(await panel.findByText(en["inspector.model.unknown_all"])).toBeInTheDocument();
  expect(panel.queryByText(en["inspector.model.none"])).not.toBeInTheDocument();
});

test("inspector labels latency as measured in the browser", async () => {
  setup(`/chunking?viewId=${VIEW}`, [result({ label: "a", chunks: [chunk(0, 5)] })]);
  fireEvent.click(await compareReady());
  await screen.findByRole("region", { name: "a" });
  const panel = await inspectorPanel();
  expect(await panel.findByText(/ms \(measured in the browser\)/)).toBeInTheDocument();
});

test("no documents shows an empty state that links to /files", async () => {
  setup("/chunking", [], true);
  const link = await screen.findByRole("link", { name: en["chunking.empty.action"] });
  expect(link).toHaveAttribute("href", "/files");
  expect(screen.queryByRole("button", { name: en["chunking.compare"] })).not.toBeInTheDocument();
});

test("status notices are Alerts with a next step", async () => {
  setup(`/chunking?viewId=${VIEW}`, [
    result({ label: "na", technique_id: "C10", status: "not_applicable" }),
  ]);
  fireEvent.click(await compareReady());
  const col = await screen.findByRole("region", { name: "na" });
  expect(within(col).getByRole("status")).toBeInTheDocument();
  expect(col).toHaveTextContent(/Pick another/);
});

test("Arabic chunking page translates the header and the step text and flips to rtl", async () => {
  await i18n.changeLanguage("ar");
  setup("/chunking");
  expect(
    await screen.findByRole("heading", { level: 2, name: ar["chunking.title"] }),
  ).toBeInTheDocument();
  expect((await screen.findAllByText(ar["flow.step.chunk.what"])).length).toBeGreaterThan(0);
  expect(document.documentElement.dir).toBe("rtl");
  // The For dev title is the only h1; the page title is an h2.
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
});
