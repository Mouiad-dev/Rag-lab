import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

const IV_READY = "11111111-1111-4111-8111-111111111111";
const IV_BUILDING = "22222222-2222-4222-8222-222222222222";
const PID = "33333333-3333-4333-8333-333333333333";
const NEW = "44444444-4444-4444-8444-444444444444";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const versions = [
  {
    id: IV_READY,
    chunker_id: "C01",
    chunker_version: "1",
    embedding_model: "embed-x",
    chunk_count: 42,
    state: "ready",
  },
  {
    id: IV_BUILDING,
    chunker_id: "C02",
    chunker_version: "1",
    embedding_model: "embed-y",
    chunk_count: 3,
    state: "building",
  },
];

const spec = {
  schema_version: 1,
  index_version_id: IV_READY,
  retriever: { technique_id: "R04", config: {} },
  selectors: [],
  reranker: null,
};

function view(over: Record<string, unknown> = {}) {
  return {
    id: PID,
    name: "saved one",
    description: "",
    revision: 3,
    spec,
    spec_sha256: "abc",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
    created_by: "alice",
    updated_by: "bob",
    ...over,
  };
}

interface Call {
  method: string;
  path: string;
  body: unknown;
}

interface Opts {
  versions?: unknown[];
  list?: unknown[];
  validate?: Response | (() => Response);
  save?: () => Response;
  del?: () => Response;
  detail?: string;
}

async function setup(entry: string, opts: Opts = {}) {
  const calls: Call[] = [];
  const stub: typeof globalThis.fetch = async (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const path = new URL(req.url).pathname;
    const method = req.method;
    if (path === "/health") return json({ status: "ok", version: "1.0.0" });
    const text = method === "GET" || method === "DELETE" ? "" : await req.text();
    calls.push({ method, path, body: text === "" ? null : (JSON.parse(text) as unknown) });
    if (path.endsWith("/index-versions")) return json(opts.versions ?? versions);
    if (path.endsWith("/pipelines:validate")) {
      const v = opts.validate ?? json({ valid: true, issues: [] });
      return typeof v === "function" ? v() : v;
    }
    if (opts.detail && path.endsWith(`/pipelines/${opts.detail}`)) {
      if (method === "GET")
        return json(view({ id: opts.detail, revision: 9, name: "latest name" }));
      if (method === "PUT") return opts.save?.() ?? json(view({ id: opts.detail, revision: 8 }));
      if (method === "DELETE") return new Response(null, { status: 204 });
    }
    if (path.endsWith(`/pipelines/${PID}`)) {
      if (method === "GET") return json(view());
      if (method === "PUT") return opts.save?.() ?? json(view({ revision: 4 }));
      if (method === "DELETE") return opts.del?.() ?? new Response(null, { status: 204 });
    }
    if (path.endsWith("/pipelines")) {
      if (method === "POST") return opts.save?.() ?? json(view({ id: PID }), 201);
      return json(opts.list ?? []);
    }
    return json({}, 404);
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: [entry] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} />
    </QueryClientProvider>,
  );
  await screen.findByRole("heading", { name: en["pipelines.title"] });
  return { calls, history };
}

const writes = (calls: Call[]) =>
  calls.filter((c) => c.method !== "GET" || c.path.endsWith("pipelines:validate"));

async function pickIndex() {
  await screen.findByRole("option", { name: /C01 1 \| embed-x/ });
  fireEvent.change(screen.getByLabelText(en["pipelines.index.label"]), {
    target: { value: IV_READY },
  });
}

function click(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

test("issues render next to their stages", async () => {
  const issues = [
    { code: "incompatible_embedding", stage: "retriever", technique_id: "R02", fields: [] },
    { code: "reranker_unavailable", stage: "reranker", technique_id: "R19", fields: [] },
  ];
  await setup("/pipelines", { validate: json({ valid: false, issues }) });
  await pickIndex();
  fireEvent.change(screen.getByLabelText(en["pipelines.reranker.label"], { selector: "select" }), {
    target: { value: "R19" },
  });
  click(en["pipelines.validate"]);
  const retriever = await screen.findByRole("group", { name: en["pipelines.retriever.label"] });
  const reranker = screen.getByRole("group", { name: en["pipelines.reranker.label"] });
  const first = await within(retriever).findByRole("alert");
  expect(first).toHaveTextContent(en["pipelines.issue.incompatible_embedding"]);
  expect(retriever).toHaveAttribute("aria-describedby", first.id);
  const second = within(reranker).getByRole("alert");
  expect(second).toHaveTextContent(/install the reranker extra and set a local model folder/);
  expect(reranker).toHaveAttribute("aria-describedby", second.id);
  expect(within(retriever).queryByText(/reranker extra/)).not.toBeInTheDocument();
});

test("a valid pipeline shows valid", async () => {
  await setup("/pipelines");
  await pickIndex();
  click(en["pipelines.validate"]);
  expect(await screen.findByText(en["pipelines.valid"])).toBeInTheDocument();
});

test("invalid JSON blocks every request", async () => {
  const { calls } = await setup("/pipelines");
  await pickIndex();
  fireEvent.change(screen.getByLabelText(en["pipelines.field.name"]), { target: { value: "n" } });
  fireEvent.change(screen.getByLabelText(en["pipelines.config.label"]), {
    target: { value: "{oops" },
  });
  expect(screen.getByRole("button", { name: en["pipelines.validate"] })).toBeDisabled();
  expect(screen.getByRole("button", { name: en["pipelines.save"] })).toBeDisabled();
  click(en["pipelines.validate"]);
  click(en["pipelines.save"]);
  expect(screen.getByText(en["pipelines.blocked"])).toBeInTheDocument();
  expect(writes(calls)).toHaveLength(0);
});

test("save new posts once, then saving again puts to the new id with the POST revision", async () => {
  const { calls } = await setup("/pipelines", {
    save: () => json(view({ id: NEW, revision: 7 }), 201),
    detail: NEW,
  });
  await pickIndex();
  fireEvent.change(screen.getByLabelText(en["pipelines.field.name"]), {
    target: { value: "fresh" },
  });
  click(en["pipelines.save"]);
  expect(await screen.findByText(en["pipelines.saved"])).toBeInTheDocument();
  await screen.findByText(/Editing/);
  const posts = calls.filter((c) => c.method === "POST");
  expect(posts).toHaveLength(1);
  expect(posts[0]?.body).toMatchObject({ name: "fresh", spec: { index_version_id: IV_READY } });
  expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
  expect(screen.getByText(en["pipelines.saved"])).toBeInTheDocument();
  click(en["pipelines.save"]);
  await waitFor(() => {
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1);
  });
  const put = calls.find((c) => c.method === "PUT");
  expect(put?.path.endsWith(`/pipelines/${NEW}`)).toBe(true);
  expect(put?.body).toMatchObject({ expected_revision: 7 });
});

test("deleting a just-created pipeline returns to the New editor", async () => {
  const { calls } = await setup("/pipelines", {
    save: () => json(view({ id: NEW, revision: 7 }), 201),
    detail: NEW,
  });
  await pickIndex();
  fireEvent.change(screen.getByLabelText(en["pipelines.field.name"]), {
    target: { value: "fresh" },
  });
  click(en["pipelines.save"]);
  await screen.findByText(/Editing/);
  click(en["pipelines.delete"]);
  click(en["pipelines.delete.confirm"]);
  await waitFor(() => {
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
  });
  expect(calls.find((c) => c.method === "DELETE")?.path.endsWith(`/pipelines/${NEW}`)).toBe(true);
  expect(await screen.findByRole("heading", { name: en["pipelines.new"] })).toBeInTheDocument();
  expect(screen.queryByText(/Editing/)).not.toBeInTheDocument();
});

test("reload after a conflict on a just-created pipeline loads the latest revision", async () => {
  const { calls } = await setup("/pipelines", {
    save: () =>
      calls.some((c) => c.method === "PUT")
        ? json({ error: { code: "revision_conflict", message: "x" } }, 409)
        : json(view({ id: NEW, revision: 7 }), 201),
    detail: NEW,
  });
  await pickIndex();
  fireEvent.change(screen.getByLabelText(en["pipelines.field.name"]), {
    target: { value: "fresh" },
  });
  click(en["pipelines.save"]);
  await screen.findByText(/Editing/);
  click(en["pipelines.save"]);
  await screen.findByText(/changed elsewhere/);
  click(en["pipelines.reload"]);
  expect(await screen.findByText(/Revision 9, created by/)).toBeInTheDocument();
  expect(screen.getByDisplayValue("latest name")).toBeInTheDocument();
});

test("back then forward to a just-created pipeline loads it fresh, not the stale seed", async () => {
  const { calls, history } = await setup("/pipelines", {
    save: () => json(view({ id: NEW, revision: 7 }), 201),
    detail: NEW,
  });
  await pickIndex();
  fireEvent.change(screen.getByLabelText(en["pipelines.field.name"]), {
    target: { value: "fresh" },
  });
  click(en["pipelines.save"]);
  await screen.findByText(/Editing/);
  const detailGets = () =>
    calls.filter((c) => c.method === "GET" && c.path.endsWith(`/pipelines/${NEW}`));
  expect(detailGets()).toHaveLength(0);
  act(() => history.back());
  expect(await screen.findByRole("heading", { name: en["pipelines.new"] })).toBeInTheDocument();
  act(() => history.forward());
  expect(await screen.findByText(/Revision 9, created by/)).toBeInTheDocument();
  expect(detailGets()).toHaveLength(1);
  expect(screen.queryByText(en["pipelines.saved"])).not.toBeInTheDocument();
});

test("opened pipeline saves with PUT and expected_revision", async () => {
  const { calls } = await setup(`/pipelines?pipelineId=${PID}`);
  await screen.findByText(/created by alice, updated by bob/);
  click(en["pipelines.save"]);
  expect(await screen.findByText(en["pipelines.saved"])).toBeInTheDocument();
  const puts = calls.filter((c) => c.method === "PUT");
  expect(puts).toHaveLength(1);
  expect(puts[0]?.body).toMatchObject({ expected_revision: 3, name: "saved one" });
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
});

test("409 revision_conflict shows the reload message", async () => {
  await setup(`/pipelines?pipelineId=${PID}`, {
    save: () => json({ error: { code: "revision_conflict", message: "x" } }, 409),
  });
  await screen.findByText(/created by alice/);
  click(en["pipelines.save"]);
  expect(await screen.findByText(/changed elsewhere/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: en["pipelines.reload"] })).toBeInTheDocument();
});

test("409 revision_conflict also tells the next step", async () => {
  await setup(`/pipelines?pipelineId=${PID}`, {
    save: () => json({ error: { code: "revision_conflict", message: "x" } }, 409),
  });
  await screen.findByText(/created by alice/);
  click(en["pipelines.save"]);
  expect(await screen.findByText(en["pipelines.err.revision_conflict.next"])).toBeInTheDocument();
  expect(en["pipelines.err.revision_conflict.next"]).toMatch(/Reload to get the latest revision/);
});

test("the inspector lists the chosen retriever and reranker IDs and the index version fields", async () => {
  await setup("/pipelines");
  await pickIndex();
  fireEvent.change(screen.getByLabelText(en["pipelines.retriever.label"], { selector: "select" }), {
    target: { value: "R04" },
  });
  fireEvent.change(screen.getByLabelText(en["pipelines.reranker.label"], { selector: "select" }), {
    target: { value: "R19" },
  });
  const aside = screen.getByRole("complementary", { name: en["inspector.drawer.title"] });
  await waitFor(() => {
    expect(within(aside).getByRole("link", { name: /R04/ })).toBeInTheDocument();
  });
  expect(within(aside).getByRole("link", { name: /R19/ })).toBeInTheDocument();
  expect(within(aside).queryByRole("link", { name: /R02/ })).not.toBeInTheDocument();
  // The draft has not run: the inspector must not call these "used in the last run".
  expect(aside).toHaveTextContent(en["inspector.techniques.config"]);
  expect(aside).not.toHaveTextContent(en["inspector.techniques.used"]);
  expect(aside).toHaveTextContent(/embedding/);
  expect(aside).toHaveTextContent(/rerank/);
});

test("expert mode shows the raw spec JSON as text and beginner mode hides it", async () => {
  await setup(`/pipelines?pipelineId=${PID}`);
  await screen.findByText(/created by alice/);
  expect(
    screen.getByRole("complementary", { name: en["inspector.drawer.title"] }),
  ).not.toHaveTextContent(/"schema_version"/);
  cleanup();
  window.localStorage.setItem("ragf.mode", "expert");
  await setup(`/pipelines?pipelineId=${PID}`);
  await screen.findByText(/created by alice/);
  const aside = screen.getByRole("complementary", { name: en["inspector.drawer.title"] });
  await waitFor(() => {
    expect(aside).toHaveTextContent(/"technique_id": "R04"/);
  });
  expect(aside.querySelector("pre")?.textContent).toContain(`"index_version_id": "${IV_READY}"`);
});

test("409 name_taken and 422 pipeline_too_large show their own messages", async () => {
  let code = "name_taken";
  let status = 409;
  await setup(`/pipelines?pipelineId=${PID}`, {
    save: () => json({ error: { code, message: "x" } }, status),
  });
  await screen.findByText(/created by alice/);
  click(en["pipelines.save"]);
  expect(await screen.findByText(en["pipelines.err.name_taken"])).toBeInTheDocument();
  code = "pipeline_too_large";
  status = 422;
  click(en["pipelines.save"]);
  expect(await screen.findByText(en["pipelines.err.pipeline_too_large"])).toBeInTheDocument();
  code = "validation_error";
  click(en["pipelines.save"]);
  expect(await screen.findByText(en["pipelines.err.validation_error"])).toBeInTheDocument();
});

test("?pipelineId= loads that pipeline into the builder", async () => {
  await setup(`/pipelines?pipelineId=${PID}`);
  expect(await screen.findByDisplayValue("saved one")).toBeInTheDocument();
  await screen.findByRole("option", { name: /C01 1 \| embed-x/ });
  expect(screen.getByLabelText(en["pipelines.index.label"])).toHaveValue(IV_READY);
  expect(
    screen.getByLabelText(en["pipelines.retriever.label"], { selector: "select" }),
  ).toHaveValue("R04");
});

test("delete needs a confirm step, then calls DELETE once", async () => {
  const { calls } = await setup(`/pipelines?pipelineId=${PID}`);
  await screen.findByText(/created by alice/);
  click(en["pipelines.delete"]);
  expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);
  click(en["pipelines.delete.confirm"]);
  await waitFor(() => {
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
  });
});

test("a third selector cannot be added and non-ready index versions are disabled", async () => {
  await setup("/pipelines");
  const building = await screen.findByRole("option", { name: /C02 1 \| embed-y.*building/ });
  expect(building).toBeDisabled();
  expect(screen.getByRole("option", { name: /C01 1 \| embed-x.*ready/ })).toBeEnabled();
  const add = screen.getByRole("button", { name: en["pipelines.selector.add"] });
  fireEvent.click(add);
  fireEvent.click(add);
  expect(add).toBeDisabled();
  expect(screen.getAllByRole("group", { name: /^Selector \d$/ })).toHaveLength(2);
  expect(screen.getByText(en["pipelines.selector.max"])).toBeInTheDocument();
});

test("R04 is labelled FTS, never BM25", async () => {
  await setup("/pipelines");
  const option = screen.getByRole("option", { name: /^R04/ });
  expect(option.textContent).toContain("FTS");
  expect(option.textContent).not.toContain("BM25");
  expect(screen.getByRole("option", { name: /^R03/ }).textContent).toContain("BM25");
});

test("an unknown issue code shows a generic message and the code", async () => {
  const issues = [{ code: "brand_new_code", stage: "retriever", technique_id: "R02", fields: [] }];
  await setup("/pipelines", { validate: json({ valid: false, issues }) });
  await pickIndex();
  click(en["pipelines.validate"]);
  expect(
    await screen.findByText(/Unknown validation issue \(brand_new_code\)/),
  ).toBeInTheDocument();
});

test("pipelines never touch browser storage", async () => {
  const setItem = vi.spyOn(Storage.prototype, "setItem");
  await setup("/pipelines");
  await pickIndex();
  fireEvent.change(screen.getByLabelText(en["pipelines.field.name"]), { target: { value: "p" } });
  click(en["pipelines.save"]);
  await screen.findByText(en["pipelines.saved"]);
  const pipelineWrites = setItem.mock.calls.filter(([key, value]) =>
    /pipeline|spec|retriever/i.test(`${key} ${value}`),
  );
  expect(pipelineWrites).toHaveLength(0);
});

test("empty index list shows the CLI hint and the saved list shows rows", async () => {
  await setup("/pipelines", { versions: [], list: [view()] });
  expect(await screen.findByText("rag-foundry-index build")).toBeInTheDocument();
  expect(await screen.findByText("saved one")).toBeInTheDocument();
});

test("Arabic flips dir and translates the page", async () => {
  await setup("/pipelines");
  fireEvent.click(await screen.findByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByRole("heading", { name: ar["pipelines.title"] })).toBeInTheDocument();
});
