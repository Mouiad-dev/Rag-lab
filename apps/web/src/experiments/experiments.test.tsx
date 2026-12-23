import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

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

function errorBody(code: string, status: number) {
  return json({ error: { code, message: "m", request_id: "r", retryable: false } }, status);
}

const BASE = "/api/v1/projects/2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f/experiments";

function summary(id: string, recorded: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    run_id: `run-${id}`,
    recorded_at: recorded,
    recorded_by: "dev",
    dataset_id: "ds",
    dataset_version: "3",
    code_version: "abc123",
    results_sha256: "b".repeat(64),
    splits: ["dev"],
    techniques: [{ label: "bm25-a", technique_id: "T-01" }],
    ...extra,
  };
}

function results(extra: Record<string, unknown> = {}) {
  return {
    format: "rag-foundry.eval-run-results",
    format_version: "1",
    run_id: "run-e1",
    config: {
      dataset_sha256: "c".repeat(64),
      index_fingerprint: "fp-1",
      ks: [1, 3],
      coverage_threshold: 0.5,
      allow_held_out: false,
      techniques: [
        { label: "bm25-a", technique_id: "T-01", plugin_version: "1.2.3", config: { k: 5 } },
      ],
    },
    leakage: { overlaps: 0 },
    usage: { "bm25-a": { retrieve: { calls: 2 } } },
    index_build_usage: null,
    cases: [
      {
        case_id: "case-1",
        label: "bm25-a",
        status: "error",
        error: "RuntimeError:boom",
        hits: [],
        metrics: { first_relevant_rank: null, returned_hits: 0 },
      },
    ],
    summaries: {
      "bm25-a": [
        {
          split: "dev",
          group: "all",
          n_cases: 4,
          n_answerable: 3,
          n_unanswerable: 1,
          n_errors: 1,
          hit_rate: { "1": 0.333333, "3": 0.5 },
          recall: null,
          ndcg: { "1": 0.25, "3": 0.5 },
          mrr: null,
        },
      ],
    },
    ...extra,
  };
}

function detail(extra: Record<string, unknown> = {}, res: unknown = results()) {
  return { ...summary("e1", "2026-02-02T00:00:00Z", extra), results: res };
}

interface Call {
  path: string;
  search: string;
}

function setup(handler: (call: Call) => Response | undefined) {
  const calls: Call[] = [];
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    if (url.pathname === "/health")
      return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    const call = { path: url.pathname, search: url.search };
    calls.push(call);
    return Promise.resolve(handler(call) ?? errorBody("unhandled", 500));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: ["/experiments"] })} />
    </QueryClientProvider>,
  );
  return calls;
}

async function until(cond: () => boolean) {
  await waitFor(() => {
    expect(cond()).toBe(true);
  });
}

function emptyList() {
  return json({ items: [], next_before: null, next_before_id: null });
}

test("empty list shows the empty state and the record command, no table", async () => {
  setup((c) => (c.path === BASE ? emptyList() : undefined));
  expect(await screen.findByText(en["experiments.empty"])).toBeInTheDocument();
  expect(
    screen.getByText(
      "uv run python -m rag_foundry_worker.experiment_cli record --file <results.json>",
    ),
  ).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
});

test("runs are listed newest first and load more uses before and before_id; empty last page ends", async () => {
  const calls = setup((c) => {
    if (c.path !== BASE) return undefined;
    if (c.search.includes("before_id=")) return emptyList();
    return json({
      items: [summary("e2", "2026-02-02T00:00:00Z"), summary("e1", "2026-02-01T00:00:00Z")],
      next_before: "2026-02-01T00:00:00Z",
      next_before_id: "e1",
    });
  });
  const table = await screen.findByRole("table", { name: en["experiments.list"] });
  const rows = within(table).getAllByRole("row");
  expect(rows).toHaveLength(3);
  expect(rows[1]).toHaveTextContent("run-e2");
  expect(rows[2]).toHaveTextContent("run-e1");
  expect(rows[1]).toHaveTextContent("ds@3");
  expect(rows[1]).toHaveTextContent("bm25-a (T-01)");
  fireEvent.click(screen.getByRole("button", { name: en["experiments.more"] }));
  await screen.findByRole("table");
  await until(() => calls.some((c) => c.search.includes("before_id=e1")));
  const more = calls.find((c) => c.search.includes("before_id="));
  expect(more?.search).toContain("before=2026-02-01T00%3A00%3A00Z");
  expect(more?.search).toContain("before_id=e1");
  await until(() => screen.queryByRole("button", { name: en["experiments.more"] }) === null);
  expect(within(table).getAllByRole("row")).toHaveLength(3);
});

function listWith(item: Record<string, unknown>) {
  return json({ items: [item], next_before: null, next_before_id: null });
}

test("detail shows stored values unchanged and null as n/a", async () => {
  setup((c) => {
    if (c.path === BASE) return listWith(summary("e1", "2026-02-02T00:00:00Z"));
    if (c.path === `${BASE}/e1`) return json(detail());
    return undefined;
  });
  fireEvent.click(await screen.findByRole("button", { name: en["experiments.view"] }));
  const table = await screen.findByRole("table", {
    name: `${en["experiments.summaries"]}: bm25-a`,
  });
  const cells = within(table).getAllByRole("cell");
  const text = cells.map((c) => c.textContent);
  expect(text).toContain("0.333333");
  expect(text).toContain("0.5");
  // recall is null for both ks and mrr is null: three n/a cells
  expect(text.filter((x) => x === "n/a")).toHaveLength(3);
  expect(within(table).getByRole("columnheader", { name: "HitRate@3" })).toBeInTheDocument();
  expect(screen.getByText(en["experiments.summaries.note"])).toBeInTheDocument();
  expect(screen.getByText("fp-1")).toBeInTheDocument();
  expect(screen.getByText("1.2.3")).toBeInTheDocument();
  expect(screen.getByText("RuntimeError:boom")).toBeInTheDocument();
  // The inspector also says "not recorded", so look inside the usage card only.
  const usageCard = screen
    .getByRole("heading", { name: en["experiments.usage"] })
    .closest<HTMLElement>("[data-slot=card]");
  expect(usageCard).not.toBeNull();
  expect(
    within(usageCard as HTMLElement).getByText(en["experiments.not_recorded"]),
  ).toBeInTheDocument();
});

test("wide tables scroll inside a focusable region, not the page", async () => {
  setup((c) => {
    if (c.path === BASE) return listWith(summary("e1", "2026-02-02T00:00:00Z"));
    if (c.path === `${BASE}/e1`) return json(detail());
    return undefined;
  });
  const list = await screen.findByRole("table", { name: en["experiments.list"] });
  const listBox = screen.getByRole("region", { name: en["experiments.list"] });
  expect(listBox).toHaveClass("overflow-x-auto");
  expect(listBox).toHaveAttribute("tabindex", "0");
  expect(listBox).toContainElement(list);
  fireEvent.click(screen.getByRole("button", { name: en["experiments.view"] }));
  const name = `${en["experiments.summaries"]}: bm25-a`;
  const summaryTable = await screen.findByRole("table", { name });
  expect(screen.getByRole("region", { name })).toContainElement(summaryTable);
});

test("a -dirty code version shows the warning", async () => {
  setup((c) =>
    c.path === BASE
      ? listWith(summary("e1", "2026-02-02T00:00:00Z", { code_version: "abc-dirty" }))
      : undefined,
  );
  expect(await screen.findByText(en["experiments.dirty"])).toBeInTheDocument();
});

test("unsupported format_version shows the fallback and raw JSON; labels render as text", async () => {
  const evil = "<img src=x onerror=alert(1)>";
  setup((c) => {
    if (c.path === BASE) {
      return listWith(
        summary("e1", "2026-02-02T00:00:00Z", {
          techniques: [{ label: evil, technique_id: "T-01" }],
        }),
      );
    }
    if (c.path === `${BASE}/e1`) return json(detail({}, results({ format_version: "2" })));
    return undefined;
  });
  expect(await screen.findByText(`${evil} (T-01)`)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: en["experiments.view"] }));
  expect(await screen.findByText(en["experiments.unsupported"])).toBeInTheDocument();
  expect(document.querySelector("img")).toBeNull();
  expect(document.querySelector("pre")?.textContent).toContain('"format_version": "2"');
});

test("Arabic flips dir and numeric cells stay ltr", async () => {
  setup((c) => {
    if (c.path === BASE) return listWith(summary("e1", "2026-02-02T00:00:00Z"));
    if (c.path === `${BASE}/e1`) return json(detail());
    return undefined;
  });
  fireEvent.click(await screen.findByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  fireEvent.click(await screen.findByRole("button", { name: ar["experiments.view"] }));
  const table = await screen.findByRole("table", {
    name: `${ar["experiments.summaries"]}: bm25-a`,
  });
  const cell = within(table).getByText("0.333333");
  expect(cell).toHaveAttribute("dir", "ltr");
  expect(within(table).getAllByText(ar["experiments.na"]).length).toBeGreaterThan(0);
});

test("storage_unavailable and experiment_record_corrupt are localized", async () => {
  setup((c) => {
    if (c.path === BASE) return listWith(summary("e1", "2026-02-02T00:00:00Z"));
    if (c.path === `${BASE}/e1`) return errorBody("experiment_record_corrupt", 500);
    return undefined;
  });
  fireEvent.click(await screen.findByRole("button", { name: en["experiments.view"] }));
  expect(
    await screen.findByText(en["experiments.error.experiment_record_corrupt"]),
  ).toBeInTheDocument();
});

test("list storage_unavailable is localized", async () => {
  setup((c) => (c.path === BASE ? errorBody("storage_unavailable", 503) : undefined));
  expect(await screen.findByText(en["experiments.error.storage_unavailable"])).toBeInTheDocument();
});

test("the inspector shows usage as not recorded because the stored run has no totals", async () => {
  setup((c) => {
    if (c.path === BASE) return listWith(summary("e1", "2026-02-02T00:00:00Z"));
    if (c.path === `${BASE}/e1`) return json(detail());
    return undefined;
  });
  const aside = await screen.findByRole("complementary", { name: en["inspector.drawer.title"] });
  expect(aside).toHaveTextContent(en["experiments.inspector.none"]);
  fireEvent.click(await screen.findByRole("button", { name: en["experiments.view"] }));
  await screen.findByRole("table", { name: `${en["experiments.summaries"]}: bm25-a` });
  await within(aside).findByText(en["experiments.inspector.note"]);
  const tokens = within(aside).getByText(en["inspector.usage.tokens"]).nextElementSibling;
  expect(tokens?.textContent).toBe(en["inspector.not_recorded"]);
  const cost = within(aside).getByText(en["inspector.usage.cost"]).nextElementSibling;
  expect(cost?.textContent).toBe(en["inspector.not_recorded"]);
  // The run's technique is shown as a selection from the run, with a catalogue link.
  expect(within(aside).getByRole("link", { name: /T-01/ })).toHaveAttribute(
    "href",
    "/dev/catalogue?id=T-01",
  );
});
