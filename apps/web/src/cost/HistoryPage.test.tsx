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

const month = (over: Record<string, unknown> = {}) => ({
  cap_percent: null,
  cap_spent_usd: "1.5",
  cost_usd: "1.5",
  monthly_cap_usd: null,
  questions: 9,
  unknown_cost: 0,
  ...over,
});

const summary = (over: Record<string, unknown> = {}) => ({
  contract_version: "1.0",
  daily: [
    { day: "2026-12-14", cost_usd: "0.25", questions: 2, unknown_cost: 0 },
    { day: "2026-12-15", cost_usd: "0", questions: 1, unknown_cost: 0 },
  ],
  days: 30,
  estimate_vs_real_percent: 12.5,
  month: month(),
  per_question_usd: "0.0375",
  today: { cost_usd: "0.0123", questions: 4, unknown_cost: 2 },
  who: "mine",
  ...over,
});

const item = (id: string, over: Record<string, unknown> = {}) => ({
  actor: "alice",
  cost_usd: "0.01",
  created_at: "2020-03-05T10:30:00Z",
  estimated_max_usd: "0.04",
  local: false,
  model_profile_id: "big-chat",
  question: `Question ${id}`,
  run_id: id,
  status: "answered",
  technique_id: "R02",
  ...over,
});

interface Data {
  roles?: string[];
  summary?: (q: URLSearchParams) => unknown;
  pages?: Record<string, unknown>;
  fail?: boolean;
  seen?: string[];
}

function setup(data: Data = {}) {
  const { roles = ["member"], seen = [] } = data;
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    const p = url.pathname;
    if (p === "/health") return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    if (p === "/api/v1/auth/me")
      return Promise.resolve(
        json({
          actor_id: "a",
          display_name: null,
          mode: "dev",
          must_change_password: false,
          project_ids: [PROJECT_ID],
          roles,
          tenant_id: "t",
        }),
      );
    if (p === `${BASE}/usage/summary`) {
      seen.push(`summary?${url.searchParams.toString()}`);
      if (data.fail === true) return Promise.resolve(json({ detail: "x" }, 500));
      return Promise.resolve(json((data.summary ?? (() => summary()))(url.searchParams)));
    }
    if (p === `${BASE}/usage/runs`) {
      seen.push(`runs?${url.searchParams.toString()}`);
      if (data.fail === true) return Promise.resolve(json({ detail: "x" }, 500));
      const key = url.searchParams.get("before_id") ?? "first";
      const pages = data.pages ?? {
        first: { items: [item("r1")], next_before: null, next_before_id: null },
      };
      return Promise.resolve(
        json(pages[key] ?? { items: [], next_before: null, next_before_id: null }),
      );
    }
    return Promise.resolve(json({}));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: ["/history"] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} />
    </QueryClientProvider>,
  );
  return seen;
}

const heading = () =>
  screen.findByRole("heading", { level: 1, name: en["history.title"] }, { timeout: 5000 });

test("30 days is the default and 7 days refetches with days=7", async () => {
  const seen = setup();
  await heading();
  await waitFor(() => {
    expect(seen).toContain("summary?days=30&who=mine");
  });
  const group = screen.getByRole("group", { name: "Time range" });
  expect(within(group).getByRole("button", { name: "30 days" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  fireEvent.click(within(group).getByRole("button", { name: "7 days" }));
  await waitFor(() => {
    expect(seen).toContain("summary?days=7&who=mine");
  });
  expect(screen.getByText("Days are in UTC.")).toBeInTheDocument();
});

test("a cap shows spent, the cap text and a progress bar", async () => {
  setup({
    summary: () =>
      summary({ month: month({ monthly_cap_usd: "10", cap_spent_usd: "4.2", cap_percent: 42 }) }),
  });
  await heading();
  const bar = await screen.findByRole("progressbar");
  expect(bar).toHaveAttribute("aria-valuenow", "42");
  expect(bar).toHaveAttribute("aria-valuemin", "0");
  expect(bar).toHaveAttribute("aria-valuemax", "100");
  expect(screen.getByTestId("cap-fill")).toHaveStyle({ width: "42%" });
  expect(screen.getByText("$4.2")).toBeInTheDocument();
  expect(screen.getByText("of $10 cap")).toBeInTheDocument();
  expect(screen.getByText("for the whole project")).toBeInTheDocument();
  expect(screen.queryByText("Limit reached")).not.toBeInTheDocument();
});

test("a percent over 100 fills to 100 and says Limit reached", async () => {
  setup({
    summary: () =>
      summary({ month: month({ monthly_cap_usd: "10", cap_spent_usd: "12", cap_percent: 120 }) }),
  });
  await heading();
  const bar = await screen.findByRole("progressbar");
  expect(bar).toHaveAttribute("aria-valuenow", "100");
  expect(screen.getByTestId("cap-fill")).toHaveStyle({ width: "100%" });
  expect(screen.getByText("Limit reached")).toBeInTheDocument();
});

test("no cap shows the month cost and no progress bar", async () => {
  setup();
  await heading();
  expect(await screen.findByText("No monthly limit set")).toBeInTheDocument();
  expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  expect(screen.getByText("$1.5")).toBeInTheDocument();
});

test("today shows questions and the unknown count; cards show server values", async () => {
  setup();
  await heading();
  expect(await screen.findByText("$0.0123")).toBeInTheDocument();
  expect(screen.getByText("Questions: 4 \u00b7 Unknown cost: 2")).toBeInTheDocument();
  expect(screen.getByText("$0.0375")).toBeInTheDocument();
  expect(screen.getByText("12.5%")).toBeInTheDocument();
});

test("null per-question and ratio show their texts", async () => {
  setup({
    summary: () => summary({ per_question_usd: null, estimate_vs_real_percent: null }),
    pages: { first: { items: [], next_before: null, next_before_id: null } },
  });
  await heading();
  expect(await screen.findByText("Not enough data")).toBeInTheDocument();
  // per-question card and the empty table both say "No questions yet."
  expect(screen.getAllByText("No questions yet")).toHaveLength(2);
});

test("a member sees no Everyone toggle", async () => {
  setup({ roles: ["member"] });
  await heading();
  await screen.findByText("$0.0123");
  expect(screen.queryByRole("group", { name: "Whose questions" })).not.toBeInTheDocument();
  expect(screen.queryByRole("columnheader", { name: "Person" })).not.toBeInTheDocument();
});

test("an admin can switch to Everyone: who=all and a Person column", async () => {
  const seen = setup({ roles: ["admin"] });
  await heading();
  const group = await screen.findByRole("group", { name: "Whose questions" });
  expect(screen.queryByRole("columnheader", { name: "Person" })).not.toBeInTheDocument();
  fireEvent.click(within(group).getByRole("button", { name: "Everyone" }));
  await waitFor(() => {
    expect(seen).toContain("summary?days=30&who=all");
  });
  expect(seen.some((s) => s.startsWith("runs?") && s.includes("who=all"))).toBe(true);
  expect(await screen.findByRole("columnheader", { name: "Person" })).toBeInTheDocument();
  expect(screen.getByText("alice")).toBeInTheDocument();
});

test("Show more appends page 2 and disappears without a cursor", async () => {
  setup({
    pages: {
      first: { items: [item("r1")], next_before: "2020-03-05T10:30:00Z", next_before_id: "r1" },
      r1: { items: [item("r2")], next_before: null, next_before_id: null },
    },
  });
  await heading();
  const more = await screen.findByRole("button", { name: "Show more" });
  expect(screen.getByText("Question r1")).toBeInTheDocument();
  fireEvent.click(more);
  expect(await screen.findByText("Question r2")).toBeInTheDocument();
  expect(screen.getByText("Question r1")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
});

test("a question links to the cost page and renders as plain text", async () => {
  setup({
    pages: {
      first: {
        items: [item("r1", { question: "<b>bold</b> why?", model_profile_id: null })],
        next_before: null,
        next_before_id: null,
      },
    },
  });
  await heading();
  const link = await screen.findByRole("link", { name: "<b>bold</b> why?" });
  expect(link).toHaveAttribute("href", "/cost?run=r1");
  expect(link.querySelector("b")).toBeNull();
  // dir sits on the text, so the cell keeps the side of its column header in Arabic.
  expect(link.querySelector("bdi")).toHaveAttribute("dir", "auto");
  expect(link.closest("th")).not.toHaveAttribute("dir");
});

test("an error shows the error state with retry and never $0", async () => {
  setup({ fail: true });
  expect((await screen.findAllByRole("alert")).length).toBeGreaterThan(0);
  expect(screen.getAllByRole("button", { name: "Try again" }).length).toBeGreaterThan(0);
  expect(screen.queryByText(/\$0/)).not.toBeInTheDocument();
});

test("renders in Arabic with rtl", async () => {
  await i18n.changeLanguage("ar");
  setup();
  expect(
    await screen.findByRole("heading", { level: 1, name: ar["history.title"] }, { timeout: 5000 }),
  ).toBeInTheDocument();
  expect(document.documentElement).toHaveAttribute("dir", "rtl");
  expect(screen.getByRole("group", { name: ar["history.range"] })).toBeInTheDocument();
  expect(await screen.findByText(ar["history.utc"])).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 2, name: ar["history.recent"] })).toBeInTheDocument();
});
