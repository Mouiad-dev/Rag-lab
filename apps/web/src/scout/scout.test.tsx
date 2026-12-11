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

const BASE = "/api/v1/projects/2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f/scout";

function proposal(id: string, status: string, extra: Record<string, unknown> = {}) {
  return {
    proposal_id: id,
    finding_id: "f-1",
    status,
    keys: [],
    scope: { tenant_id: "t", project_id: "p" },
    claims: [{ text: "Claim one", source_url: "https://example.test/a" }],
    draft: {
      id: "T-99",
      name: `Technique ${id}`,
      category: "Retrieval",
      family: "Hybrid",
      phase: 7,
      mechanism: "Does a thing",
      acceptance: "Passes a test",
      catalog_status: "proposed",
    },
    ...extra,
  };
}

function decision(id: string, kind: string, extra: Record<string, unknown> = {}) {
  return {
    proposal_id: id,
    decision: kind,
    actor: "local-dev",
    decided_at: "2026-02-01T00:00:00Z",
    reason: null,
    ...extra,
  };
}

function report(runId: string, extra: Record<string, unknown> = {}) {
  return {
    run_id: runId,
    started_at: "2026-02-01T00:00:00Z",
    finished_at: "2026-02-01T00:01:00Z",
    stop_reason: "completed",
    dry_run: true,
    counts: { findings: 3, proposals: 2 },
    usage: { input_tokens: 10, output_tokens: 5, usd: "0.01" },
    findings: [],
    proposals: [],
    scope: { tenant_id: "t", project_id: "p" },
    ...extra,
  };
}

interface Call {
  method: string;
  path: string;
  search: string;
  body: string;
}

type Handler = (req: Request, call: Call) => Response | undefined;

function setup(handler: Handler) {
  const calls: Call[] = [];
  const stub: typeof globalThis.fetch = async (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    if (url.pathname === "/health") return json({ status: "ok", version: "1.0.0" });
    const call: Call = {
      method: req.method,
      path: url.pathname,
      search: url.search,
      body: req.method === "POST" ? await req.clone().text() : "",
    };
    calls.push(call);
    return handler(req, call) ?? json({ error: { code: "unhandled", message: "x" } }, 500);
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: ["/scout"] })} />
    </QueryClientProvider>,
  );
  return calls;
}

/** A tiny in-memory Scout server; `status` is what the list returns per proposal. */
function server(initial: Record<string, string>, overrides: Handler = () => undefined): Handler {
  const state = { ...initial };
  return (req, call) => {
    const o = overrides(req, call);
    if (o) return o;
    if (req.method === "GET" && call.path === `${BASE}/proposals`) {
      const want = new URL(req.url).searchParams.get("status");
      return json(
        Object.entries(state)
          .filter(([, s]) => want === null || s === want)
          .map(([id, s]) => proposal(id, s)),
      );
    }
    if (call.path === `${BASE}/runs`) return json([]);
    const m = /^.*\/proposals\/([^/]+)\/decision$/.exec(call.path);
    if (m?.[1] !== undefined) {
      const id = m[1];
      if (req.method === "POST") {
        const body = JSON.parse(call.body) as { decision: string };
        state[id] = { accept: "accepted", defer: "deferred", reject: "rejected" }[
          body.decision
        ] as string;
        return json(proposal(id, state[id] ?? "proposed"));
      }
      const s = state[id];
      if (s === undefined || s === "proposed") return errorBody("proposal_not_decided", 404);
      return json(decision(id, s));
    }
    return undefined;
  };
}

test("accept needs confirmation, posts only the decision, then shows status and recorded reviewer", async () => {
  const calls = setup(server({ p1: "proposed" }));
  fireEvent.click(await screen.findByRole("button", { name: en["scout.action.accept"] }));
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  const dialog = screen.getByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: en["scout.dialog.yes.accept"] }));
  expect(await screen.findByText(/status is now Accepted/)).toBeInTheDocument();
  expect(await screen.findByText(/Decided by local-dev/)).toBeInTheDocument();
  const posts = calls.filter((c) => c.method === "POST");
  expect(posts).toHaveLength(1);
  expect(JSON.parse(posts[0]?.body ?? "{}")).toEqual({ decision: "accept" });
  expect(screen.getByText(en["scout.banner"])).toBeInTheDocument();
  expect(screen.getByText(en["scout.reviewerNote"])).toBeInTheDocument();
});

test("reject cannot be submitted without a reason and sends the reason when given", async () => {
  const calls = setup(server({ p1: "proposed" }));
  fireEvent.click(await screen.findByRole("button", { name: en["scout.action.reject"] }));
  const submit = screen.getByRole("button", { name: en["scout.reject.submit"] });
  expect(submit).toBeDisabled();
  const box = screen.getByRole("textbox");
  fireEvent.change(box, { target: { value: "   " } });
  expect(submit).toBeDisabled();
  fireEvent.change(box, { target: { value: "x".repeat(1001) } });
  expect(submit).toBeDisabled();
  expect(screen.getByText("1001 / 1000 characters")).toBeInTheDocument();
  fireEvent.change(box, { target: { value: "Not relevant" } });
  expect(submit).toBeEnabled();
  fireEvent.click(submit);
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: en["scout.dialog.yes.reject"] }),
  );
  await waitFor(() => {
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
  });
  const post = calls.find((c) => c.method === "POST");
  expect(JSON.parse(post?.body ?? "{}")).toEqual({ decision: "reject", reason: "Not relevant" });
});

test("a 409 shows its message and refetches the list", async () => {
  const calls = setup(
    server({ p1: "proposed" }, (req) =>
      req.method === "POST" ? errorBody("proposal_already_decided", 409) : undefined,
    ),
  );
  fireEvent.click(await screen.findByRole("button", { name: en["scout.action.defer"] }));
  const lists = () => calls.filter((c) => c.path === `${BASE}/proposals`).length;
  const before = lists();
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: en["scout.dialog.yes.defer"] }),
  );
  expect(await screen.findByText(en["scout.error.proposal_already_decided"])).toBeInTheDocument();
  await waitFor(() => {
    expect(lists()).toBeGreaterThan(before);
  });
});

test("untrusted claim, run markdown and javascript: URLs render as plain text", async () => {
  const evil = "<img src=x onerror=alert(1)>";
  const md = "<script>alert(1)</script>\n# Heading";
  setup((_req, call) => {
    if (call.path === `${BASE}/proposals`) {
      return json([
        proposal("p1", "proposed", {
          claims: [
            { text: evil, source_url: "javascript:alert(1)" },
            { text: "ok", source_url: "https://example.test/ok" },
          ],
        }),
      ]);
    }
    if (call.path === `${BASE}/runs`) return json([report("r1")]);
    if (call.path === `${BASE}/runs/r1`) return json({ markdown: md, report: report("r1") });
    return undefined;
  });
  expect(await screen.findByText(evil)).toBeInTheDocument();
  expect(document.querySelector("img")).toBeNull();
  expect(screen.queryByRole("link", { name: "javascript:alert(1)" })).toBeNull();
  const link = screen.getByRole("link", { name: "https://example.test/ok" });
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
  fireEvent.click(await screen.findByRole("button", { name: en["scout.run.open"] }));
  const pre = await screen.findByLabelText(en["scout.run.report"]);
  expect(pre.tagName).toBe("PRE");
  expect(pre.textContent).toBe(md);
  expect(document.querySelector("script")).toBeNull();
  expect(document.querySelector("h1, h2")?.textContent).not.toBe("Heading");
});

test("accepted cards show the catalogue patch and a recorded decision; no accept button", async () => {
  const patch = [{ op: "add", path: "/techniques/-", value: { id: "T-99" } }];
  const calls = setup(
    server({ p1: "accepted" }, (_req, call) => {
      if (call.path === `${BASE}/proposals/p1/catalogue-patch`) return json(patch);
      return undefined;
    }),
  );
  fireEvent.mouseDown(await screen.findByRole("tab", { name: en["scout.tab.accepted"] }));
  expect(await screen.findByText(/Decided by local-dev/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: en["scout.action.accept"] })).toBeNull();
  expect(screen.queryByRole("button", { name: en["scout.action.reject"] })).toBeNull();
  expect(calls.some((c) => c.path.endsWith("/catalogue-patch"))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: en["scout.patch.show"] }));
  const pre = await screen.findByLabelText(en["scout.patch.label"]);
  expect(pre).toHaveAttribute("dir", "ltr");
  expect(pre.textContent).toBe(JSON.stringify(patch, null, 2));
  expect(screen.getByText(en["scout.patch.note"])).toBeInTheDocument();
  expect(screen.getByRole("button", { name: en["scout.patch.copy"] })).toBeInTheDocument();
});

test("rejected cards offer no actions and a 404 decision shows no record line", async () => {
  setup(
    server({ p1: "rejected" }, (req, call) =>
      call.path === `${BASE}/proposals/p1/decision` && req.method === "GET"
        ? errorBody("proposal_not_decided", 404)
        : undefined,
    ),
  );
  fireEvent.mouseDown(await screen.findByRole("tab", { name: en["scout.tab.rejected"] }));
  expect(await screen.findByText("Technique p1")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: en["scout.action.accept"] })).toBeNull();
  expect(screen.queryByRole("button", { name: en["scout.action.reject"] })).toBeNull();
  expect(screen.queryByText(/Decided by/)).toBeNull();
});

test("deferred cards can still be accepted or rejected but not deferred again", async () => {
  setup(server({ p1: "deferred" }));
  fireEvent.mouseDown(await screen.findByRole("tab", { name: en["scout.tab.deferred"] }));
  expect(await screen.findByRole("button", { name: en["scout.action.accept"] })).toBeEnabled();
  expect(screen.getByRole("button", { name: en["scout.action.reject"] })).toBeEnabled();
  expect(screen.queryByRole("button", { name: en["scout.action.defer"] })).toBeNull();
});

test("empty states for no proposals and no runs", async () => {
  setup(server({}));
  expect(await screen.findByText(en["scout.proposals.empty"])).toBeInTheDocument();
  expect(await screen.findByText(en["scout.runs.empty"])).toBeInTheDocument();
});

test("a 503 storage_unavailable shows its message", async () => {
  setup((_req, call) =>
    call.path.startsWith(BASE) ? errorBody("storage_unavailable", 503) : undefined,
  );
  const alerts = await screen.findAllByText(en["scout.error.storage_unavailable"]);
  expect(alerts.length).toBeGreaterThanOrEqual(1);
});

test("runs list shows the run summary", async () => {
  const calls = setup((_req, call) => {
    if (call.path === `${BASE}/proposals`) return json([]);
    if (call.path === `${BASE}/runs`) return json([report("r1")]);
    return undefined;
  });
  expect(await screen.findByText("completed")).toBeInTheDocument();
  expect(screen.getByText("findings: 3, proposals: 2")).toBeInTheDocument();
  expect(screen.getByText("10 input tokens, 5 output tokens, 0.01 USD")).toBeInTheDocument();
  expect(calls.find((c) => c.path === `${BASE}/runs`)?.search).toContain("limit=20");
});

test("Arabic flips dir and the dialog handles Tab and Escape", async () => {
  setup(server({ p1: "proposed" }));
  fireEvent.click(await screen.findByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByRole("heading", { name: ar["scout.title"] })).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: ar["scout.action.accept"] }));
  const dialog = screen.getByRole("dialog");
  const no = within(dialog).getByRole("button", { name: ar["scout.dialog.no"] });
  const yes = within(dialog).getByRole("button", { name: ar["scout.dialog.yes.accept"] });
  expect(no).toHaveFocus();
  yes.focus();
  fireEvent.keyDown(yes, { key: "Tab" });
  expect(no).toHaveFocus();
  fireEvent.keyDown(no, { key: "Tab", shiftKey: true });
  expect(yes).toHaveFocus();
  fireEvent.keyDown(yes, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("a proposal_decision_conflict 409 shows its own message", async () => {
  setup(
    server({ p1: "proposed" }, (req) =>
      req.method === "POST" ? errorBody("proposal_decision_conflict", 409) : undefined,
    ),
  );
  fireEvent.click(await screen.findByRole("button", { name: en["scout.action.accept"] }));
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: en["scout.dialog.yes.accept"] }),
  );
  expect(await screen.findByText(en["scout.error.proposal_decision_conflict"])).toBeInTheDocument();
});

test("a failing decision lookup shows a load error instead of hiding the record", async () => {
  setup(
    server({ p1: "accepted" }, (req, call) =>
      call.path === `${BASE}/proposals/p1/decision` && req.method === "GET"
        ? errorBody("storage_unavailable", 503)
        : undefined,
    ),
  );
  fireEvent.mouseDown(await screen.findByRole("tab", { name: en["scout.tab.accepted"] }));
  expect(await screen.findByText("Technique p1")).toBeInTheDocument();
  expect(await screen.findByText(en["error.load"])).toBeInTheDocument();
});

test("a failed clipboard write shows a copy-failed message", async () => {
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: () => Promise.reject(new Error("denied")) },
  });
  setup(
    server({ p1: "accepted" }, (_req, call) =>
      call.path === `${BASE}/proposals/p1/catalogue-patch` ? json([]) : undefined,
    ),
  );
  fireEvent.mouseDown(await screen.findByRole("tab", { name: en["scout.tab.accepted"] }));
  fireEvent.click(await screen.findByRole("button", { name: en["scout.patch.show"] }));
  fireEvent.click(await screen.findByRole("button", { name: en["scout.patch.copy"] }));
  expect(await screen.findByText(en["scout.patch.copyFailed"])).toBeInTheDocument();
});

function me(mode: string) {
  return json({
    actor_id: "a",
    mode,
    project_ids: ["2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f"],
    roles: [],
    tenant_id: "t",
  });
}

test("signed-in reviewers see the account note only, with no stale phase reference", async () => {
  const calls = setup(
    server({ p1: "proposed" }, (_req, call) =>
      call.path === "/api/v1/auth/me" ? me("token") : undefined,
    ),
  );
  expect(await screen.findByText(en["scout.reviewerNote"])).toBeInTheDocument();
  expect(en["scout.reviewerNote"]).toBe(
    "Your decision is recorded under the account you are signed in with.",
  );
  await waitFor(() => {
    expect(calls.some((c) => c.path === "/api/v1/auth/me")).toBe(true);
  });
  expect(screen.queryByText(en["scout.reviewerNote.dev"])).toBeNull();
  expect(document.body.textContent).not.toMatch(/P10[.]1/);
});

test("dev mode adds the local dev user note", async () => {
  setup(
    server({ p1: "proposed" }, (_req, call) =>
      call.path === "/api/v1/auth/me" ? me("dev") : undefined,
    ),
  );
  expect(await screen.findByText(en["scout.reviewerNote.dev"])).toBeInTheDocument();
  expect(en["scout.reviewerNote.dev"]).toBe(
    "Dev mode: decisions are recorded as the local dev user.",
  );
  expect(screen.getByText(en["scout.reviewerNote"])).toBeInTheDocument();
});

test("the dialog keeps focus inside on a backdrop press, makes the page inert and closes on Escape", async () => {
  setup(server({ p1: "proposed" }));
  const opener = await screen.findByRole("button", { name: en["scout.action.accept"] });
  const heading = screen.getByRole("heading", { name: en["scout.title"] });
  const root = heading.closest("div.grid")?.parentElement ?? null;
  expect(root).not.toBeNull();
  expect(root).not.toHaveAttribute("inert");
  opener.focus();
  fireEvent.click(opener);
  const dialog = screen.getByRole("dialog");
  const keep = within(dialog).getByRole("button", { name: en["scout.dialog.no"] });
  expect(keep).toHaveFocus();
  expect(root).toHaveAttribute("inert");
  expect(root?.contains(dialog)).toBe(false);
  const notCancelled = fireEvent.mouseDown(screen.getByTestId("dialog-backdrop"));
  expect(notCancelled).toBe(false);
  expect(keep).toHaveFocus();
  fireEvent.keyDown(keep, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(root).not.toHaveAttribute("inert");
  expect(opener).toHaveFocus();
});

test("the inspector shows the selected run usage as the API sent it", async () => {
  setup((_req, call) => {
    if (call.path === `${BASE}/proposals`) return json([]);
    if (call.path === `${BASE}/runs`) return json([report("r1")]);
    if (call.path === `${BASE}/runs/r1`) return json({ markdown: "ok", report: report("r1") });
    return undefined;
  });
  const aside = await screen.findByRole("complementary", { name: en["inspector.drawer.title"] });
  expect(aside).toHaveTextContent(en["scout.inspector.none"]);
  fireEvent.click(await screen.findByRole("button", { name: en["scout.run.open"] }));
  await within(aside).findByText(en["scout.inspector.run"]);
  // Verbatim: the USD string as sent and both token counts from report("r1").
  expect(within(aside).getByText(en["inspector.usage.cost"]).nextElementSibling).toHaveTextContent(
    en["inspector.cost_value"].replace("{{cost}}", "0.01"),
  );
  expect(
    within(aside).getByText(en["inspector.usage.tokens"]).nextElementSibling,
  ).toHaveTextContent(
    en["inspector.tokens_value"].replace("{{input}}", "10").replace("{{output}}", "5"),
  );
});
