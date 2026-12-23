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

const answers = (over: Record<string, unknown> = {}) => ({
  answer_model: "gemma4:e4b",
  judge_model: "gemma4:e4b",
  n_answered: 4,
  n_citations: 4,
  n_errors: 0,
  n_judged: 4,
  n_not_run: 0,
  n_questions: 5,
  n_unanswerable: 1,
  n_unanswerable_total: 1,
  n_too_long: 0,
  n_withheld: 0,
  technique_id: "R02",
  ...over,
});

const record = (over: Record<string, unknown> = {}) => ({
  answers: null,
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
  contract_version: "1.3",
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

type Call = { method: string; path: string; body: unknown };
type Responder = (body: Record<string, unknown>) => Response | Promise<Response>;

function setup(
  data: {
    body?: unknown;
    fail?: boolean;
    pending?: boolean;
    roles?: string[];
    testSets?: unknown;
    indexVersions?: unknown;
    estimate?: Responder;
    start?: Responder;
    job?: () => Response;
  } = {},
) {
  const calls: Call[] = [];
  const stub: typeof globalThis.fetch = async (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    const body = req.method === "POST" ? ((await req.json()) as Record<string, unknown>) : {};
    if (url.pathname.startsWith(BASE)) calls.push({ method: req.method, path: url.pathname, body });
    if (url.pathname === "/health") return json({ status: "ok", version: "1.0.0" });
    if (url.pathname === "/api/v1/auth/me")
      return json({
        actor_id: "a",
        display_name: null,
        mode: "dev",
        must_change_password: false,
        project_ids: [PROJECT_ID],
        roles: data.roles ?? ["member"],
        tenant_id: "t",
      });
    if (url.pathname === `${BASE}/accuracy`) {
      if (data.pending) return new Promise<Response>(() => undefined);
      return data.fail ? json({ detail: "failed" }, 500) : json(data.body ?? overview());
    }
    if (url.pathname === `${BASE}/index-versions`) return json(data.indexVersions ?? []);
    if (url.pathname === `${BASE}/accuracy/test-sets`) return json(data.testSets ?? []);
    if (url.pathname === `${BASE}/accuracy/tests:estimate`)
      return data.estimate ? data.estimate(body) : json(estimateOf(body.dataset_id as string));
    if (url.pathname === `${BASE}/accuracy/tests`)
      return data.start ? data.start(body) : json({ job_id: "job-1", status: "queued" }, 202);
    if (url.pathname.startsWith(`${BASE}/jobs/`))
      return data.job ? data.job() : json(jobOf("job-1", "running"));
    return json({});
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: ["/accuracy"] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} />
    </QueryClientProvider>,
  );
  return calls;
}

const estimateOf = (dataset_id: string, over: Record<string, unknown> = {}) => ({
  blocked_reason: null,
  contract_version: "1.3",
  dataset_id,
  dataset_version: "v1",
  embedding_profile_id: "local",
  index_version_id: "index-v1",
  local: true,
  monthly_cap_usd: null,
  n_questions: 5,
  technique_id: "R02",
  total_max_usd: "0",
  ...over,
});

const jobOf = (job_id: string, status: string, error_code: string | null = null) => ({
  attempt: 1,
  created_at: "2026-12-20T08:30:00Z",
  error_code,
  job_id,
  status,
  updated_at: "2026-12-20T08:30:00Z",
});

const SETS = [
  {
    dataset_id: "d1",
    dataset_version: "v1",
    description: "Handbook",
    languages: ["en"],
    n_questions: 5,
  },
  {
    dataset_id: "d2",
    dataset_version: "v1",
    description: "Policies",
    languages: ["en"],
    n_questions: 8,
  },
];
const READY = [{ id: "index-v1", state: "ready" }];
const adminOpts = { roles: ["admin"], indexVersions: READY, testSets: SETS };

async function openDialog() {
  await ready();
  const button = await screen.findByRole("button", { name: en["accuracy.run.button"] });
  await waitFor(() => expect(button).toBeEnabled());
  button.focus();
  fireEvent.click(button);
  await screen.findByRole("dialog");
  return button;
}

async function pick(name: string) {
  fireEvent.click(await screen.findByRole("radio", { name: new RegExp(name) }));
}

const startButton = () => screen.getByRole("button", { name: en["accuracy.run.start"] });
const ofPath = (calls: Call[], suffix: string, method = "POST") =>
  calls.filter((c) => c.method === method && c.path === `${BASE}${suffix}`);

test("member cannot see Run a test and makes no estimate request", async () => {
  const calls = setup();
  await ready();
  expect(screen.queryByRole("button", { name: en["accuracy.run.button"] })).not.toBeInTheDocument();
  expect(screen.getByText(en["accuracy.run.adminOnly"])).toBeInTheDocument();
  expect(ofPath(calls, "/accuracy/tests:estimate")).toHaveLength(0);
});

test("admin sees a disabled Run a test button when no index is ready", async () => {
  setup({ roles: ["admin"] });
  await ready();
  expect(await screen.findByRole("button", { name: en["accuracy.run.button"] })).toBeDisabled();
});

test("no test sets shows the message and a footer Close button", async () => {
  setup({ roles: ["admin"], indexVersions: READY });
  await openDialog();
  expect(await screen.findByText(en["accuracy.run.empty"])).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: en["accuracy.run.start"] })).not.toBeInTheDocument();
  const dialog = screen.getByRole("dialog");
  const footer = within(dialog)
    .getAllByRole("button", { name: en["accuracy.run.close"] })
    .find((node) => node.getAttribute("data-slot") !== "dialog-close");
  expect(footer).toBeDefined();
  fireEvent.click(footer!);
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

test("picking a set requests an estimate and shows Free, up to and unknown", async () => {
  const totals: Record<string, string | null> = { d1: "0", d2: "0.05" };
  let unknown = false;
  const calls = setup({
    ...adminOpts,
    estimate: (b) =>
      json(
        estimateOf(b.dataset_id as string, {
          total_max_usd: unknown ? null : totals[b.dataset_id as string],
        }),
      ),
  });
  await openDialog();
  await pick("Handbook");
  expect(await screen.findByText(/Cost: Free/)).toBeInTheDocument();
  expect(
    within(screen.getByRole("dialog")).getByText(/Search type: Meaning .* Runs on this computer/),
  ).toBeInTheDocument();
  expect(ofPath(calls, "/accuracy/tests:estimate")[0]?.body).toEqual({
    dataset_id: "d1",
    index_version_id: "index-v1",
  });
  await pick("Policies");
  expect(await screen.findByText(/Cost: up to \$0\.05/)).toBeInTheDocument();
  unknown = true;
  await pick("Handbook");
  expect(await screen.findByText(/Cost: unknown/)).toBeInTheDocument();
});

test("a blocked reason shows its text and disables Start", async () => {
  setup({
    ...adminOpts,
    estimate: (b) =>
      json(estimateOf(b.dataset_id as string, { blocked_reason: "test_runs_local_only" })),
  });
  await openDialog();
  await pick("Handbook");
  expect(
    await screen.findByText(en["accuracy.run.blocked.test_runs_local_only"]),
  ).toBeInTheDocument();
  expect(startButton()).toBeDisabled();
});

test("Cancel sends no start request", async () => {
  const calls = setup(adminOpts);
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/Cost: Free/);
  fireEvent.click(screen.getByRole("button", { name: en["accuracy.run.cancel"] }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(ofPath(calls, "/accuracy/tests")).toHaveLength(0);
});

test("Start sends the confirmed value and follows the job", async () => {
  const calls = setup({
    ...adminOpts,
    estimate: (b) => json(estimateOf(b.dataset_id as string, { total_max_usd: "0.05" })),
  });
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/up to \$0\.05/);
  fireEvent.click(startButton());
  expect(await screen.findByText(en["accuracy.run.running"])).toBeInTheDocument();
  expect(ofPath(calls, "/accuracy/tests")).toHaveLength(1);
  expect(ofPath(calls, "/accuracy/tests")[0]?.body).toEqual({
    dataset_id: "d1",
    index_version_id: "index-v1",
    confirmed_total_max_usd: "0.05",
  });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("409 estimate_changed re-estimates, shows the message and does not auto-start", async () => {
  let estimates = 0;
  const calls = setup({
    ...adminOpts,
    estimate: (b) => {
      estimates += 1;
      return json(
        estimateOf(b.dataset_id as string, { total_max_usd: estimates === 1 ? "0.05" : "0.09" }),
      );
    },
    start: () => json({ error: { code: "estimate_changed" } }, 409),
  });
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/up to \$0\.05/);
  fireEvent.click(startButton());
  expect(await screen.findByText(en["accuracy.run.changed"])).toBeInTheDocument();
  expect(await screen.findByText(/up to \$0\.09/)).toBeInTheDocument();
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  expect(ofPath(calls, "/accuracy/tests:estimate")).toHaveLength(2);
  expect(ofPath(calls, "/accuracy/tests")).toHaveLength(1);
  expect(screen.getAllByText(en["accuracy.run.changed"])).toHaveLength(1);
});

test("403 on start shows the admin-only text inside the dialog only", async () => {
  setup({ ...adminOpts, start: () => json({ error: { code: "forbidden" } }, 403) });
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/Cost: Free/);
  fireEvent.click(startButton());
  const dialog = screen.getByRole("dialog");
  expect(await within(dialog).findByText(en["accuracy.run.adminOnly"])).toBeInTheDocument();
  expect(screen.getAllByText(en["accuracy.run.adminOnly"])).toHaveLength(1);
});

test("a 202 with an existing job id is followed like a new one", async () => {
  const calls = setup({
    ...adminOpts,
    start: () => json({ job_id: "job-old", status: "running" }, 202),
    job: () => json(jobOf("job-old", "running")),
  });
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/Cost: Free/);
  fireEvent.click(startButton());
  expect(await screen.findByText(en["accuracy.run.running"])).toBeInTheDocument();
  await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/jobs/job-old`)).toBe(true));
});

test("a succeeded job refetches /accuracy and says done", async () => {
  const calls = setup({ ...adminOpts, job: () => json(jobOf("job-1", "succeeded")) });
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/Cost: Free/);
  const before = ofPath(calls, "/accuracy", "GET").length;
  fireEvent.click(startButton());
  expect(await screen.findByText(en["accuracy.run.done"])).toBeInTheDocument();
  await waitFor(() => expect(ofPath(calls, "/accuracy", "GET").length).toBeGreaterThan(before));
});

test("a cancelled job says so instead of running for ever", async () => {
  setup({ ...adminOpts, job: () => json(jobOf("job-1", "cancelled")) });
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/Cost: Free/);
  fireEvent.click(startButton());
  expect(await screen.findByText(en["accuracy.run.cancelled"])).toBeInTheDocument();
  expect(screen.queryByText(en["accuracy.run.running"])).toBeNull();
});

test("a failed job shows the message for its code", async () => {
  setup({ ...adminOpts, job: () => json(jobOf("job-1", "failed", "binding_failed")) });
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/Cost: Free/);
  fireEvent.click(startButton());
  expect(await screen.findByText(en["accuracy.run.bindingFailed"])).toBeInTheDocument();
});

test.each([
  ["test_set_incomplete", "accuracy.run.setIncomplete"],
  ["technique_unavailable", "accuracy.run.techniqueUnavailable"],
  ["test_set_changed", "accuracy.run.setChanged"],
  ["test_set_not_found", "accuracy.run.setNotFound"],
  ["provider_unavailable", "accuracy.run.providerUnavailable"],
  ["experiment_failed", "accuracy.run.notScored"],
])("a job that failed with %s shows its own sentence", async (code, key) => {
  setup({ ...adminOpts, job: () => json(jobOf("job-1", "failed", code)) });
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/Cost: Free/);
  fireEvent.click(startButton());
  expect(await screen.findByText(i18n.t(key))).toBeInTheDocument();
  expect(screen.queryByText(en["accuracy.run.failed"])).not.toBeInTheDocument();
});

test("a failed job with an unknown code shows the general sentence", async () => {
  setup({ ...adminOpts, job: () => json(jobOf("job-1", "failed", "job_handler_error")) });
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/Cost: Free/);
  fireEvent.click(startButton());
  expect(await screen.findByText(en["accuracy.run.failed"])).toBeInTheDocument();
});

test("a job status error stops polling and shows the generic failed text", async () => {
  const calls = setup({ ...adminOpts, job: () => json({ detail: "x" }, 500) });
  await openDialog();
  await pick("Handbook");
  await screen.findByText(/Cost: Free/);
  fireEvent.click(startButton());
  expect(await screen.findByText(en["accuracy.run.failed"])).toBeInTheDocument();
  expect(calls.filter((c) => c.path === `${BASE}/jobs/job-1`)).toHaveLength(1);
});

test("a late estimate for an earlier pick is dropped", async () => {
  let releaseFirst: (response: Response) => void = () => undefined;
  setup({
    ...adminOpts,
    estimate: (b) =>
      b.dataset_id === "d1"
        ? new Promise<Response>((resolve) => {
            releaseFirst = resolve;
          })
        : json(estimateOf("d2", { total_max_usd: "0.05" })),
  });
  await openDialog();
  await pick("Handbook");
  await pick("Policies");
  expect(await screen.findByText(/up to \$0\.05/)).toBeInTheDocument();
  releaseFirst(json(estimateOf("d1", { total_max_usd: "0" })));
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(screen.getByText(/up to \$0\.05/)).toBeInTheDocument();
  expect(screen.queryByText(/Cost: Free/)).not.toBeInTheDocument();
});

test("Esc closes the dialog and focus returns to the button", async () => {
  setup(adminOpts);
  const button = await openDialog();
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  await waitFor(() => expect(button).toHaveFocus());
});

test("the run dialog renders in Arabic with dir rtl", async () => {
  await i18n.changeLanguage("ar");
  setup(adminOpts);
  await ready();
  const button = await screen.findByRole("button", { name: ar["accuracy.run.button"] });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText(ar["accuracy.run.title"])).toBeInTheDocument();
  expect(within(dialog).queryByText("Close")).not.toBeInTheDocument();
  expect(dialog.querySelector("[data-slot=dialog-close]")).toHaveTextContent(
    ar["accuracy.run.close"],
  );
  await waitFor(() => expect(document.documentElement).toHaveAttribute("dir", "rtl"));
});

test("renders record metrics and null answer metrics as Not recorded", async () => {
  setup({
    body: overview({
      latest: record({ faithfulness: null, citation_accuracy: null, abstention_correctness: null }),
    }),
  });
  await ready();
  expect(screen.getAllByText(en["accuracy.notRecorded"])).toHaveLength(3);
  expect(screen.getAllByText(en["accuracy.searchOnly"])).toHaveLength(3);
  expect(screen.getByText(/\u2068staff-handbook\u2069, 5 questions/)).toBeInTheDocument();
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
  expect(screen.getAllByRole("button", { name: /: 50%/ })).toHaveLength(1);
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
  expect(screen.getByText(/last tests: 2/)).toBeInTheDocument();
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
  expect(document.querySelectorAll("svg circle")).toHaveLength(0);
  expect(document.querySelectorAll("svg line.stroke-chart-1")).toHaveLength(0);
});

test("a question id keeps its own direction without moving the row header", async () => {
  await i18n.changeLanguage("ar");
  setup();
  await ready();
  const id = screen.getByText("case-a");
  expect(id).toHaveAttribute("dir", "ltr");
  expect(id.closest("th")).not.toHaveAttribute("dir");
});

test("the review table is a labelled region the keyboard can scroll", async () => {
  setup();
  await ready();
  const region = screen.getByRole("region", { name: /questions to look at/ });
  expect(region).toHaveAttribute("tabindex", "0");
  expect(within(region).getByRole("table")).toBeInTheDocument();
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

test("answer scores show their counts, the speed and who checked them", async () => {
  setup({ body: overview({ latest: record({ answers: answers(), end_to_end_ms: 1240 }) }) });
  await ready();
  expect(screen.getByText("85%")).toBeInTheDocument();
  expect(screen.getByText(/Speed: 1\.2 seconds per answer/)).toBeInTheDocument();
  expect(
    screen.getByText(/^Answers: 4 . Checked by a model: 4 .* cannot answer: 1$/),
  ).toBeVisible();
  expect(screen.getByText(/gemma4:e4b.* wrote the answers and also checked/)).toBeInTheDocument();
  expect(screen.queryByText(en["accuracy.judgeNote"])).not.toBeInTheDocument();
});

test("another judge model gets its own note, and unchecked questions are counted", async () => {
  setup({
    body: overview({
      latest: record({ answers: answers({ judge_model: "judge-x", n_errors: 1, n_not_run: 2 }) }),
    }),
  });
  await ready();
  expect(screen.getByText(/judge-x.* checked if the answers are backed/)).toBeInTheDocument();
  expect(screen.getByText(/Not checked: 3/)).toBeInTheDocument();
});

test("each missing answer score says why", async () => {
  setup({
    body: overview({
      latest: record({
        answers: answers({
          n_judged: 0,
          n_citations: 0,
          n_unanswerable: 0,
          n_unanswerable_total: 0,
        }),
        faithfulness: null,
        citation_accuracy: null,
        abstention_correctness: null,
      }),
    }),
  });
  await ready();
  for (const key of ["faithfulness", "citations", "abstention"] as const)
    expect(screen.getByText(en[`accuracy.answers.${key}.none`])).toBeInTheDocument();
  expect(screen.queryByText(en["accuracy.searchOnly"])).not.toBeInTheDocument();
});

test("a missing score tells a failed question and a too long answer from an empty set", async () => {
  setup({
    body: overview({
      latest: record({
        answers: answers({ n_judged: 0, n_too_long: 4, n_unanswerable: 0, n_errors: 1 }),
        faithfulness: null,
        abstention_correctness: null,
      }),
    }),
  });
  await ready();
  expect(screen.getByText(en["accuracy.answers.faithfulness.tooLong"])).toBeInTheDocument();
  expect(screen.getByText(en["accuracy.answers.abstention.failed"])).toBeInTheDocument();
  expect(screen.queryByText(en["accuracy.answers.abstention.none"])).not.toBeInTheDocument();
});

test("answers name their own search type when the test measured another one", async () => {
  setup({
    body: overview({
      latest: record({
        answers: answers({ n_withheld: 2 }),
        techniques: [technique("R03", "R03")],
      }),
    }),
  });
  await ready();
  expect(screen.getByText(/The answers use search type "Meaning"/)).toBeInTheDocument();
  expect(screen.getByText(/Not shown: 2/)).toBeInTheDocument();
});

test("a question with two findings is counted once", async () => {
  setup({
    body: overview({
      latest: record({ review: [review("case-x", "not_found"), review("case-x", "declined")] }),
    }),
  });
  await ready();
  expect(screen.getByText("1 questions to look at")).toBeInTheDocument();
  expect(screen.getAllByText("case-x")).toHaveLength(2);
});

test.each([
  "answer_failed",
  "should_decline",
  "declined",
  "withheld",
  "answer_not_backed",
  "source_wrong",
] as const)("a question with the answer finding %s has a name and a reason", async (verdict) => {
  setup({ body: overview({ latest: record({ review: [review("case-x", verdict)] }) }) });
  await ready();
  expect(screen.getByText(en[`accuracy.review.verdict.${verdict}`])).toBeInTheDocument();
  expect(screen.getByText(en[`accuracy.review.why.${verdict}`])).toBeInTheDocument();
});
