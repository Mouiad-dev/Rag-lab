import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

const BASE = `/api/v1/projects/${PROJECT_ID}`;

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

const technique = (id: string, label: string, over: Record<string, unknown> = {}) => ({
  technique_id: id,
  label,
  hit_rate_at_5: 0.8,
  recall_at_5: 0.7,
  ndcg_at_5: 0.876,
  mrr: 0.654,
  n_answerable: 4,
  n_cases: 5,
  n_errors: 0,
  ...over,
});

const review = (case_id: string, verdict: string, over: Record<string, unknown> = {}) => ({
  case_id,
  verdict,
  first_relevant_rank: verdict === "found_late" ? 3 : null,
  technique_label: "Meaning",
  ...over,
});

const record = (over: Record<string, unknown> = {}) => ({
  abstention_correctness: 0.8,
  citation_accuracy: 0.9,
  dataset_id: "staff-handbook",
  dataset_version: "v1",
  end_to_end_ms: null,
  experiment_id: "test-latest",
  faithfulness: 0.85,
  recorded_at: "2026-12-20T08:30:00Z",
  recorded_by: "tester",
  review: [
    review("case-a", "not_found"),
    review("case-b", "error"),
    review("case-c", "found_late"),
  ],
  split: "validation",
  techniques: [
    technique("R02", "Meaning"),
    technique("R03", "Words", {
      hit_rate_at_5: 0.4,
      recall_at_5: 0.3,
      ndcg_at_5: 0.456,
      mrr: 0.321,
      n_cases: 7,
    }),
  ],
  ttft_ms: null,
  ...over,
});

const overview = (over: Record<string, unknown> = {}) => ({
  contract_version: "1.2",
  latest: record(),
  trend: [
    {
      experiment_id: "old",
      hit_rate_at_5: 0.6,
      recorded_at: "2026-12-18T08:30:00Z",
      technique_label: "Meaning",
    },
    {
      experiment_id: "new",
      hit_rate_at_5: 0.8,
      recorded_at: "2026-12-20T08:30:00Z",
      technique_label: "Meaning",
    },
  ],
  unreadable: 0,
  ...over,
});

async function ready() {
  await screen.findByRole("heading", { level: 2, name: i18n.t("accuracy.search.title") });
}

function setup(data: { body?: unknown; fail?: boolean; pending?: boolean } = {}) {
  const seen: string[] = [];
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    if (url.pathname === "/health")
      return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    if (url.pathname === "/api/v1/auth/me")
      return Promise.resolve(
        json({
          actor_id: "a",
          display_name: null,
          mode: "dev",
          must_change_password: false,
          project_ids: [PROJECT_ID],
          roles: ["member"],
          tenant_id: "t",
        }),
      );
    if (url.pathname === `${BASE}/accuracy`) {
      seen.push(url.pathname);
      if (data.pending) return new Promise<Response>(() => undefined);
      return Promise.resolve(
        data.fail ? json({ detail: "failed" }, 500) : json(data.body ?? overview()),
      );
    }
    return Promise.resolve(json({}));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: ["/accuracy"] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} />
    </QueryClientProvider>,
  );
  return seen;
}

test("renders record metrics and null answer metrics as Not recorded", async () => {
  setup({
    body: overview({
      latest: record({ faithfulness: null, citation_accuracy: null, abstention_correctness: null }),
    }),
  });
  await ready();
  expect(screen.getAllByText(en["accuracy.notRecorded"])).toHaveLength(3);
  expect(screen.getAllByText(en["accuracy.searchOnly"])).toHaveLength(3);
  expect(screen.getByText(/staff-handbook, 5 questions/)).toBeInTheDocument();
  expect(screen.getByText(/Speed: not recorded/)).toBeInTheDocument();
  expect(screen.getByText("80%")).toBeInTheDocument();
});

test("null @5 metrics remain recorded as null while MRR is shown", async () => {
  setup({
    body: overview({
      latest: record({
        techniques: [
          technique("R02", "Meaning", {
            hit_rate_at_5: null,
            recall_at_5: null,
            ndcg_at_5: null,
            mrr: 0.42,
          }),
        ],
      }),
    }),
  });
  await ready();
  expect(screen.getAllByText(en["accuracy.notRecorded"])).toHaveLength(3);
  expect(screen.getByText("0.42")).toBeInTheDocument();
});

test("trend hint, focus tip, table toggle, technique pills and review copy work", async () => {
  setup();
  await ready();
  const group = screen.getByRole("group", { name: en["accuracy.search.type"] });
  fireEvent.click(within(group).getByRole("button", { name: en["accuracy.technique.words"] }));
  expect(screen.getByRole("button", { name: en["accuracy.technique.words"] })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(screen.getByText("40%")).toBeInTheDocument();
  expect(screen.getByText("0.32")).toBeInTheDocument();
  fireEvent.click(within(group).getByRole("button", { name: en["accuracy.technique.meaning"] }));
  expect(screen.getByText(en["accuracy.review.verdict.not_found"])).toBeInTheDocument();
  expect(screen.getByText(en["accuracy.review.verdict.error"])).toBeInTheDocument();
  expect(screen.getByText("Found at place 3")).toBeInTheDocument();
  expect(screen.getByText(en["accuracy.review.why.not_found"])).toBeInTheDocument();
  const dot = screen.getByRole("button", { name: /: 60%/ });
  fireEvent.focus(dot);
  expect(screen.getByText(/: 60%/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: en["accuracy.trend.showTable"] }));
  expect(
    await screen.findByRole("columnheader", { name: en["accuracy.trend.date"] }),
  ).toBeInTheDocument();
  expect(screen.getByText(en["accuracy.judgeNote"])).toBeInTheDocument();
});

test("one trend point shows its hint and no data shows an empty state", async () => {
  setup({
    body: overview({
      latest: record({ review: [] }),
      trend: [
        {
          experiment_id: "one",
          hit_rate_at_5: 0.5,
          recorded_at: "2026-12-20T08:30:00Z",
          technique_label: "Meaning",
        },
      ],
    }),
  });
  expect(await screen.findByText(en["accuracy.trend.hint"])).toBeInTheDocument();
  expect(screen.getByText(en["accuracy.review.empty"])).toBeInTheDocument();
  cleanup();
  setup({ body: overview({ latest: null, unreadable: 0 }) });
  expect(await screen.findByText(en["accuracy.empty"])).toBeInTheDocument();
});

test("error state retries, unreadable count is shown, and Arabic renders RTL", async () => {
  setup({ fail: true });
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: en["accuracy.retry"] })).toBeInTheDocument();
  expect(screen.queryByText("0%")).not.toBeInTheDocument();
  cleanup();
  setup({ body: overview({ unreadable: 2 }) });
  expect(
    await screen.findByText(en["accuracy.unreadable"].replace("{{n}}", "2")),
  ).toBeInTheDocument();
  cleanup();
  await i18n.changeLanguage("ar");
  setup();
  await ready();
  await waitFor(() => expect(document.documentElement).toHaveAttribute("dir", "rtl"));
});

test("switching the search type keeps the trend points and shows the trend label", async () => {
  setup({
    body: overview({
      latest: record({
        review: [
          review("case-m", "not_found"),
          review("case-w", "error", { technique_label: "Words" }),
        ],
      }),
    }),
  });
  await ready();
  expect(screen.getByText("Search type: Meaning")).toBeInTheDocument();
  expect(screen.getByText("2 questions to look at".replace("2", "1"))).toBeInTheDocument();
  const group = screen.getByRole("group", { name: en["accuracy.search.type"] });
  fireEvent.click(within(group).getByRole("button", { name: en["accuracy.technique.words"] }));
  expect(screen.getAllByRole("button", { name: /: (60|80)%/ })).toHaveLength(2);
  expect(screen.getByText("Search type: Meaning")).toBeInTheDocument();
  expect(screen.getByText(/last 2 tests/)).toBeInTheDocument();
  expect(screen.getByText("case-w")).toBeInTheDocument();
  expect(screen.queryByText("case-m")).not.toBeInTheDocument();
});

test("null trend points leave gaps and draw no dot", async () => {
  const point = (id: string, day: number, hit: number | null) => ({
    experiment_id: id,
    hit_rate_at_5: hit,
    recorded_at: `2026-12-${day}T08:30:00Z`,
    technique_label: "Meaning",
  });
  setup({
    body: overview({ trend: [point("a", 17, 0.5), point("b", 18, null), point("c", 19, 0.7)] }),
  });
  await ready();
  expect(screen.getAllByRole("button", { name: /: \d+%/ })).toHaveLength(2);
  expect(document.querySelectorAll("svg circle")).toHaveLength(2);
  expect(document.querySelectorAll("svg line.stroke-chart-1")).toHaveLength(0);
});

test("loading shows the header and a skeleton", async () => {
  setup({ pending: true });
  expect(await screen.findByTestId("accuracy-loading")).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1, name: en["accuracy.title"] })).toBeInTheDocument();
});

test("error keeps the header", async () => {
  setup({ fail: true });
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1, name: en["accuracy.title"] })).toBeInTheDocument();
});

test("missing metric uses the muted small style in Arabic", async () => {
  await i18n.changeLanguage("ar");
  setup({
    body: overview({
      latest: record({ faithfulness: null, citation_accuracy: null, abstention_correctness: null }),
    }),
  });
  await ready();
  const missing = screen.getAllByText(ar["accuracy.notRecorded"]);
  expect(missing).toHaveLength(3);
  for (const node of missing) {
    expect(node).toHaveClass("text-base", "text-muted-foreground");
    expect(node).not.toHaveClass("text-2xl");
  }
});
