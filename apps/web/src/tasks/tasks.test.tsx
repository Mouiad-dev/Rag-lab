import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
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

afterEach(() => {
  vi.useRealTimers();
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

const SHA = "a".repeat(64);

function job(id: string, status: string, created: string, extra: Record<string, unknown> = {}) {
  return {
    job_id: id,
    job_type: "extract",
    status,
    attempt: 1,
    error_code: null,
    created_at: created,
    updated_at: created,
    ...extra,
  };
}

function approval(id: string, status: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    tool: "web.fetch",
    source_id: "src-1",
    run_id: null,
    args_json: '{"url":"https://example.test"}',
    args_sha256: SHA,
    call_actor: "dev",
    status,
    requested_at: "2026-01-01T00:00:00Z",
    expires_at: "2099-01-01T00:00:00Z",
    decided_at: null,
    decided_by: null,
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
      <App client={client} history={createMemoryHistory({ initialEntries: ["/tasks-legacy"] })} />
    </QueryClientProvider>,
  );
  return calls;
}

const JOBS = "/api/v1/projects/2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f/jobs";
const APPROVALS = "/api/v1/projects/2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f/approvals";

function listHandler(
  jobs: () => unknown[],
  approvals: (status: string | null) => unknown[] = () => [],
): Handler {
  return (req, call) => {
    if (req.method === "GET" && call.path === JOBS) return json(jobs());
    if (req.method === "GET" && call.path === APPROVALS) {
      return json(approvals(new URL(req.url).searchParams.get("status")));
    }
    return undefined;
  };
}

test("jobs are listed in the returned (newest first) order and polling stops when none is active", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let status = "running";
  const calls = setup(
    listHandler(() => [
      job("j2", status, "2026-02-02T00:00:00Z"),
      job("j1", "succeeded", "2026-02-01T00:00:00Z", { error_code: "weird_code" }),
    ]),
  );
  const table = await screen.findByRole("table", { name: en["tasks.jobs.title"] });
  const rows = within(table).getAllByRole("row");
  expect(rows).toHaveLength(3);
  expect(rows[1]).toHaveTextContent(en["tasks.jobs.status.running"]);
  expect(rows[2]).toHaveTextContent("weird_code");
  expect(calls.find((c) => c.path === JOBS)?.search).toContain("limit=50");
  const count = () => calls.filter((c) => c.path === JOBS).length;
  const before = count();
  await act(() => vi.advanceTimersByTimeAsync(2100));
  expect(count()).toBeGreaterThan(before);
  status = "succeeded";
  await act(() => vi.advanceTimersByTimeAsync(2100));
  await waitFor(() => {
    expect(screen.queryByRole("button", { name: en["tasks.jobs.cancel"] })).toBeNull();
  });
  const settled = count();
  await act(() => vi.advanceTimersByTimeAsync(7000));
  expect(count()).toBe(settled);
  expect(screen.getByText(en["tasks.jobs.longnote"])).toBeInTheDocument();
});

test("load more pages with before and before_id", async () => {
  const page = Array.from({ length: 50 }, (_, i) =>
    job(
      `id-${String(i)}`,
      "succeeded",
      `2026-03-01T00:00:${String(59 - (i % 60)).padStart(2, "0")}Z`,
    ),
  );
  const calls = setup((req, call) => {
    if (call.path === JOBS) {
      return new URL(req.url).searchParams.has("before") ? json([]) : json(page);
    }
    if (call.path === APPROVALS) return json([]);
    return undefined;
  });
  fireEvent.click(await screen.findByRole("button", { name: en["tasks.jobs.more"] }));
  await waitFor(() => {
    expect(calls.some((c) => c.search.includes("before_id=id-49"))).toBe(true);
  });
  const paged = calls.find((c) => c.search.includes("before_id="));
  expect(paged?.search).toContain("before=2026-03-01");
});

test("cancel needs confirmation, then posts once and shows cancelled", async () => {
  let cancelled = false;
  const calls = setup((req, call) => {
    if (call.method === "POST" && call.path === `${JOBS}/j1/cancel`) {
      cancelled = true;
      return json(job("j1", "cancelled", "2026-02-01T00:00:00Z"));
    }
    return listHandler(() => [
      job("j1", cancelled ? "cancelled" : "queued", "2026-02-01T00:00:00Z"),
    ])(req, call);
  });
  fireEvent.click(await screen.findByRole("button", { name: en["tasks.jobs.cancel"] }));
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  const dialog = screen.getByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: en["tasks.jobs.cancel.yes"] }));
  await waitFor(() => {
    expect(screen.getByText(en["tasks.jobs.status.cancelled"])).toBeInTheDocument();
  });
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("a running job shows cancel requested after the POST", async () => {
  setup((req, call) => {
    if (call.method === "POST") return json(job("j1", "running", "2026-02-01T00:00:00Z"));
    return listHandler(() => [job("j1", "running", "2026-02-01T00:00:00Z")])(req, call);
  });
  fireEvent.click(await screen.findByRole("button", { name: en["tasks.jobs.cancel"] }));
  fireEvent.click(screen.getByRole("button", { name: en["tasks.jobs.cancel.yes"] }));
  expect(
    await screen.findByText(new RegExp(en["tasks.jobs.cancel.requested"])),
  ).toBeInTheDocument();
});

test("approve sends the exact args_sha256; a 409 args_changed shows its message and refetches", async () => {
  const calls = setup((req, call) => {
    if (call.method === "POST") return errorBody("approval_args_changed", 409);
    return listHandler(
      () => [],
      (status) => (status === "pending" ? [approval("ap1", "pending")] : []),
    )(req, call);
  });
  const btn = await screen.findByRole("button", { name: en["tasks.approvals.approve"] });
  const listsBefore = calls.filter((c) => c.path === APPROVALS).length;
  fireEvent.click(btn);
  expect(await screen.findByText(en["tasks.approvals.error.approval_args_changed"])).toBeVisible();
  const post = calls.find((c) => c.method === "POST");
  expect(post?.path).toBe(`${APPROVALS}/ap1/decision`);
  expect(JSON.parse(post?.body ?? "{}")).toEqual({ decision: "approve", args_sha256: SHA });
  await waitFor(() => {
    expect(calls.filter((c) => c.path === APPROVALS).length).toBeGreaterThan(listsBefore);
  });
  expect(screen.getByText(SHA.slice(0, 12))).toBeInTheDocument();
});

test("untrusted args_json renders as text and creates no element", async () => {
  const evil = "<img src=x onerror=alert(1)>";
  setup(
    listHandler(
      () => [],
      () => [approval("ap1", "pending", { args_json: evil })],
    ),
  );
  const pre = await screen.findByText(evil);
  expect(pre.tagName).toBe("PRE");
  expect(pre).toHaveAttribute("dir", "ltr");
  expect(document.querySelector("img")).toBeNull();
});

test("the expired tab has no approve or reject buttons", async () => {
  const calls = setup(
    listHandler(
      () => [],
      (status) => (status === "expired" ? [approval("ap9", "expired")] : []),
    ),
  );
  fireEvent.mouseDown(await screen.findByRole("tab", { name: en["tasks.approvals.tab.expired"] }));
  await screen.findByText("web.fetch");
  expect(screen.queryByRole("button", { name: en["tasks.approvals.approve"] })).toBeNull();
  expect(screen.queryByRole("button", { name: en["tasks.approvals.reject"] })).toBeNull();
  expect(calls.some((c) => c.path === APPROVALS && c.search.includes("status=expired"))).toBe(true);
});

test("empty states and the honest approver note", async () => {
  setup(listHandler(() => []));
  expect(await screen.findByText(en["tasks.jobs.empty"])).toBeInTheDocument();
  expect(await screen.findByText(en["tasks.approvals.empty"])).toBeInTheDocument();
  expect(screen.getByText(en["tasks.approvals.note"])).toBeInTheDocument();
  expect(en["tasks.approvals.note"]).toContain("cannot approve their own request");
  expect(ar["tasks.approvals.note"]).toMatch(/[\u0600-\u06ff]/);
});

test("503 engine_unavailable shows job engine unavailable", async () => {
  setup((_req, call) => {
    if (call.path === JOBS) return errorBody("engine_unavailable", 503);
    if (call.path === APPROVALS) return json([]);
    return undefined;
  });
  expect(await screen.findByText(en["tasks.jobs.engine_unavailable"])).toBeInTheDocument();
});

test("Arabic flips dir and the dialog handles Tab and Escape", async () => {
  setup(listHandler(() => [job("j1", "queued", "2026-02-01T00:00:00Z")]));
  fireEvent.click(await screen.findByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByRole("heading", { name: ar["tasks.title"] })).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: ar["tasks.jobs.cancel"] }));
  const dialog = screen.getByRole("dialog");
  const keep = within(dialog).getByRole("button", { name: ar["tasks.jobs.cancel.no"] });
  const yes = within(dialog).getByRole("button", { name: ar["tasks.jobs.cancel.yes"] });
  expect(keep).toHaveFocus();
  yes.focus();
  fireEvent.keyDown(yes, { key: "Tab" });
  expect(keep).toHaveFocus();
  fireEvent.keyDown(keep, { key: "Tab", shiftKey: true });
  expect(yes).toHaveFocus();
  fireEvent.keyDown(yes, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("job polling continues after one failed refetch while jobs are active", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let n = 0;
  const calls = setup((req, call) => {
    if (call.method === "GET" && call.path === JOBS) {
      n += 1;
      if (n === 2) return errorBody("storage_unavailable", 500);
      return json([job("j1", n === 1 ? "running" : "succeeded", "2026-02-01T00:00:00Z")]);
    }
    return listHandler(() => [])(req, call);
  });
  await screen.findByText(en["tasks.jobs.status.running"]);
  await act(() => vi.advanceTimersByTimeAsync(2100));
  await waitFor(() => {
    expect(n).toBeGreaterThanOrEqual(2);
  });
  await act(() => vi.advanceTimersByTimeAsync(2100));
  expect(await screen.findByText(en["tasks.jobs.status.succeeded"])).toBeInTheDocument();
  expect(calls.filter((c) => c.path === JOBS).length).toBeGreaterThanOrEqual(3);
});

test("the dialog keeps focus inside on a backdrop press, makes the page inert and closes on Escape", async () => {
  setup(listHandler(() => [job("j1", "queued", "2026-02-01T00:00:00Z")]));
  const opener = await screen.findByRole("button", { name: en["tasks.jobs.cancel"] });
  const heading = screen.getByRole("heading", { name: en["tasks.title"] });
  const root = heading.closest("div.grid")?.parentElement ?? null;
  expect(root).not.toBeNull();
  expect(root).not.toHaveAttribute("inert");
  opener.focus();
  fireEvent.click(opener);
  const dialog = screen.getByRole("dialog");
  const keep = within(dialog).getByRole("button", { name: en["tasks.jobs.cancel.no"] });
  expect(keep).toHaveFocus();
  expect(root).toHaveAttribute("inert");
  expect(root?.contains(dialog)).toBe(false);

  // A press on the backdrop is cancelled, so the browser cannot move focus out of the dialog.
  const notCancelled = fireEvent.mouseDown(screen.getByTestId("dialog-backdrop"));
  expect(notCancelled).toBe(false);
  expect(keep).toHaveFocus();

  fireEvent.keyDown(keep, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(root).not.toHaveAttribute("inert");
  expect(opener).toHaveFocus();
});

test("approvals show the self-decided and expired badges and the inspector names no model", async () => {
  setup(
    listHandler(
      () => [],
      (status) =>
        status === "pending"
          ? [approval("ap1", "pending", { self_decided: true })]
          : status === "expired"
            ? [approval("ap2", "expired")]
            : [],
    ),
  );
  expect(await screen.findByText(`[${en["tasks.approvals.self_decided"]}]`)).toBeInTheDocument();
  fireEvent.mouseDown(screen.getByRole("tab", { name: en["tasks.approvals.tab.expired"] }));
  const list = await screen.findByRole("list", { name: en["tasks.approvals.title"] });
  await within(list).findByText(en["tasks.approvals.tab.expired"]);
  const aside = screen.getByRole("complementary", { name: en["inspector.drawer.title"] });
  expect(aside).toHaveTextContent(en["inspector.model.none"]);
});
