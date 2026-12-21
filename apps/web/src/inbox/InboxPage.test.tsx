import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import InboxPage from "./InboxPage.tsx";

const PID = "2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f";
const BASE = `/api/v1/projects/${PID}`;
const APPROVALS = `${BASE}/approvals`;
const POLICY = `${BASE}/approval-policy`;
const ME = "/api/v1/auth/me";
const SHA = "b".repeat(64);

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

function approval(id: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    tool: "web.fetch",
    source_id: "src-1",
    run_id: null,
    args_json: '{"url":"https://example.test"}',
    args_sha256: SHA,
    call_actor: "alice",
    status: "pending",
    self_decided: false,
    requested_at: "2026-01-01T00:00:00Z",
    expires_at: "2099-01-01T00:00:00Z",
    decided_at: null,
    decided_by: null,
    ...extra,
  };
}

function meBody(actor: string, roles: string[]) {
  return {
    actor_id: actor,
    mode: "session",
    project_ids: [PID],
    roles,
    tenant_id: "t",
    display_name: null,
    must_change_password: false,
  };
}

interface Call {
  method: string;
  path: string;
  search: string;
  body: string;
}

interface Opts {
  actor?: string;
  roles?: string[];
  rows?: () => unknown[] | Response;
  allowSelf?: boolean;
  decision?: () => Response;
}

function setup(opts: Opts = {}) {
  const calls: Call[] = [];
  const stub: typeof globalThis.fetch = async (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    const call: Call = {
      method: req.method,
      path: url.pathname,
      search: url.search,
      body: req.method === "GET" ? "" : await req.text(),
    };
    calls.push(call);
    if (call.path === ME) return json(meBody(opts.actor ?? "bob", opts.roles ?? ["member"]));
    if (call.path === POLICY) {
      if (req.method === "PUT") return json(JSON.parse(call.body));
      return json({ allow_self_approval: opts.allowSelf === true });
    }
    if (call.path === APPROVALS) {
      const rows = opts.rows ? opts.rows() : [approval("ap1")];
      return rows instanceof Response ? rows : json(rows);
    }
    if (call.path.endsWith("/decision")) {
      return opts.decision ? opts.decision() : json(approval("ap1", { status: "approved" }));
    }
    return errorBody("unhandled", 500);
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <InboxPage client={client} />
    </QueryClientProvider>,
  );
  return calls;
}

test("approvals render as cards with title, requester, time and status", async () => {
  setup();
  expect(await screen.findByRole("heading", { level: 1, name: "Inbox" })).toBeInTheDocument();
  expect(screen.getByText(en["inbox.sub"])).toBeInTheDocument();
  const list = await screen.findByRole("list", { name: en["inbox.approvals"] });
  expect(within(list).getByText("Use web.fetch")).toBeInTheDocument();
  expect(within(list).getByText("Asked by alice")).toBeInTheDocument();
  expect(within(list).getByText(/ends /)).toBeInTheDocument();
  expect(within(list).getByText(en["inbox.status.pending"])).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Approvals \(1\)/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: en["inbox.tab.tasks"] }));
  expect(screen.getByText(en["inbox.tasksSoon"])).toBeInTheDocument();
});

test("Approve needs confirm and sends the listed args hash", async () => {
  const calls = setup();
  fireEvent.click(await screen.findByRole("button", { name: en["inbox.approve"] }));
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  const dialog = await screen.findByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: en["inbox.approve"] }));
  await waitFor(() => {
    expect(calls.some((c) => c.method === "POST")).toBe(true);
  });
  const post = calls.find((c) => c.method === "POST");
  expect(post?.path).toBe(`${APPROVALS}/ap1/decision`);
  expect(JSON.parse(post?.body ?? "{}")).toEqual({ decision: "approve", args_sha256: SHA });
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

test("Reject sends reject with the same hash", async () => {
  const calls = setup();
  fireEvent.click(await screen.findByRole("button", { name: en["inbox.reject"] }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: en["inbox.reject"] }));
  await waitFor(() => {
    expect(calls.some((c) => c.method === "POST")).toBe(true);
  });
  const post = calls.find((c) => c.method === "POST");
  expect(JSON.parse(post?.body ?? "{}")).toEqual({ decision: "reject", args_sha256: SHA });
});

test("a self request disables the actions with a plain reason", async () => {
  setup({ actor: "alice" });
  expect(await screen.findByText(en["inbox.selfHint"])).toBeInTheDocument();
  expect(screen.getByRole("button", { name: en["inbox.approve"] })).toBeDisabled();
  expect(screen.getByRole("button", { name: en["inbox.reject"] })).toBeDisabled();
});

test("a policy that allows self approval keeps the actions enabled", async () => {
  const calls = setup({ actor: "alice", allowSelf: true });
  const approve = await screen.findByRole("button", { name: en["inbox.approve"] });
  await waitFor(() => {
    expect(calls.some((c) => c.path === POLICY)).toBe(true);
  });
  await waitFor(() => {
    expect(approve).toBeEnabled();
  });
  expect(screen.queryByText(en["inbox.selfHint"])).toBeNull();
});

test.each([
  ["approval_self_decision", 403],
  ["approval_args_changed", 409],
  ["approval_expired", 409],
  ["something_else", 500],
] as const)("error %s shows plain words", async (code, status) => {
  const calls = setup({ decision: () => errorBody(code, status) });
  fireEvent.click(await screen.findByRole("button", { name: en["inbox.approve"] }));
  const dialog = await screen.findByRole("dialog");
  const before = calls.filter((c) => c.path === APPROVALS).length;
  fireEvent.click(within(dialog).getByRole("button", { name: en["inbox.approve"] }));
  const key = `inbox.error.${code}` as keyof typeof en;
  const words = key in en ? en[key] : en["inbox.error.generic"];
  expect(await screen.findByText(words)).toBeInTheDocument();
  await waitFor(() => {
    expect(calls.filter((c) => c.path === APPROVALS).length).toBeGreaterThan(before);
  });
});

test("arguments are shown as text and an HTML string creates no element", async () => {
  const evil = "<img src=x onerror=alert(1)>";
  setup({ rows: () => [approval("ap1", { args_json: evil })] });
  fireEvent.click(await screen.findByRole("button", { name: en["inbox.approve"] }));
  const dialog = await screen.findByRole("dialog");
  const pre = within(dialog).getByText(evil);
  expect(pre.tagName).toBe("PRE");
  expect(pre).toHaveAttribute("dir", "ltr");
  expect(document.querySelector("img")).toBeNull();
});

test("Escape closes the dialog and returns focus to the button", async () => {
  setup();
  const opener = await screen.findByRole("button", { name: en["inbox.approve"] });
  opener.focus();
  fireEvent.click(opener);
  const dialog = await screen.findByRole("dialog");
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  await waitFor(() => {
    expect(opener).toHaveFocus();
  });
});

test("an admin sees the policy toggle and can change it; a member does not", async () => {
  const calls = setup({ roles: ["admin"] });
  const toggle = await screen.findByRole("switch");
  expect(toggle).not.toBeChecked();
  fireEvent.click(toggle);
  const dialog = await screen.findByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: en["tasks.policy.confirm_yes"] }));
  await waitFor(() => {
    expect(calls.some((c) => c.method === "PUT")).toBe(true);
  });
  expect(JSON.parse(calls.find((c) => c.method === "PUT")?.body ?? "{}")).toEqual({
    allow_self_approval: true,
  });
});

test("a member has no policy toggle", async () => {
  const calls = setup({ roles: ["member"] });
  await screen.findByRole("list", { name: en["inbox.approvals"] });
  await waitFor(() => {
    expect(calls.some((c) => c.path === ME)).toBe(true);
  });
  expect(screen.queryByRole("switch")).toBeNull();
});

test("empty state", async () => {
  setup({ rows: () => [] });
  expect(await screen.findByText(en["inbox.empty"])).toBeInTheDocument();
});

test("loading state shows while the list is pending", () => {
  setup();
  expect(screen.getByRole("status")).toBeInTheDocument();
});

test("error state offers a retry", async () => {
  let fail = true;
  const calls = setup({ rows: () => (fail ? errorBody("storage_unavailable", 500) : []) });
  expect(await screen.findByText(en["error.load"])).toBeInTheDocument();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: en["inbox.retry"] }));
  expect(await screen.findByText(en["inbox.empty"])).toBeInTheDocument();
  expect(calls.filter((c) => c.path === APPROVALS).length).toBeGreaterThan(1);
});

test("status filters ask the server for that status", async () => {
  const calls = setup({ rows: () => [] });
  await screen.findByText(en["inbox.empty"]);
  fireEvent.click(screen.getByRole("button", { name: en["inbox.status.expired"] }));
  await waitFor(() => {
    expect(calls.some((c) => c.path === APPROVALS && c.search.includes("status=expired"))).toBe(
      true,
    );
  });
});

test("Arabic render", async () => {
  await i18n.changeLanguage("ar");
  setup();
  expect(await screen.findByRole("heading", { name: ar["inbox.title"] })).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: ar["inbox.approve"] })).toBeInTheDocument();
});
