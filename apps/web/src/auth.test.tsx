import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test } from "vitest";
import App from "./App.tsx";
import { createApiClient } from "./api/client.ts";
import { emitAuthEvent } from "./api/authEvents.ts";
import { clearToken, getToken, setToken } from "./api/token.ts";
import { PROJECT_ID } from "./config.ts";
import i18n from "./i18n/index.ts";
import ar from "./i18n/locales/ar.json";
import en from "./i18n/locales/en.json";

// Built at runtime so no token-shaped literal sits in the source.
const fakeToken = () => `ragf_${"e".repeat(8)}_${"F".repeat(43)}`;

beforeEach(async () => {
  window.localStorage.clear();
  clearToken();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

afterEach(() => {
  clearToken();
});

function json(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

function err(code: string, status: number, headers: Record<string, string> = {}) {
  return json(
    { error: { code, message: "m", request_id: "r", retryable: false } },
    status,
    headers,
  );
}

interface Call {
  method: string;
  path: string;
  auth: string | null;
}

type Handler = (req: Request, call: Call) => Response | undefined;

const ME = "/api/v1/auth/me";
const APPROVALS = `/api/v1/projects/${PROJECT_ID}/approvals`;
const POLICY = `/api/v1/projects/${PROJECT_ID}/approval-policy`;
const JOBS = `/api/v1/projects/${PROJECT_ID}/jobs`;

function me(mode: "dev" | "token", roles: string[], projects: string[] = [PROJECT_ID]) {
  return json({ actor_id: "a", mode, project_ids: projects, roles, tenant_id: "t" });
}

function setup(handler: Handler, path = "/tasks") {
  const calls: Call[] = [];
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    if (url.pathname === "/health") return Promise.resolve(json({ status: "ok", version: "1" }));
    const call: Call = {
      method: req.method,
      path: url.pathname,
      auth: req.headers.get("Authorization"),
    };
    calls.push(call);
    if (url.pathname === JOBS) return Promise.resolve(json([]));
    return Promise.resolve(handler(req, call) ?? err("unhandled", 500));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: [path] })} />
    </QueryClientProvider>,
  );
  return calls;
}

const pendingApproval = (extra: Record<string, unknown> = {}) => ({
  id: "ap1",
  tool: "web.fetch",
  source_id: "s",
  run_id: null,
  status: "pending",
  expires_at: "2099-01-01T00:00:00Z",
  args_sha256: "a".repeat(64),
  args_json: "{}",
  requested_at: "2026-01-01T00:00:00Z",
  decided_at: null,
  decided_by: null,
  self_decided: false,
  ...extra,
});

test("auth_required opens the sign-in dialog; Escape closes it", async () => {
  setup((_req, call) => (call.path === ME ? err("auth_required", 401) : undefined));
  const dialog = await screen.findByRole("dialog", { name: en["auth.signin.title"] });
  const input = within(dialog).getByLabelText(en["auth.signin.label"]);
  expect(input).toHaveAttribute("type", "password");
  expect(input).toHaveAttribute("autocomplete", "off");
  expect(screen.getByTestId("auth-backdrop")).toBeInTheDocument();
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

test("auth_not_configured shows a message and does not open sign-in", async () => {
  setup((_req, call) => (call.path === ME ? err("auth_not_configured", 401) : undefined));
  expect(await screen.findByText(en["auth.not_configured"])).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("a 429 shows the wait message with the Retry-After seconds", async () => {
  setup((_req, call) =>
    call.path === ME ? err("auth_rate_limited", 429, { "Retry-After": "30" }) : undefined,
  );
  expect(
    await screen.findByText(en["auth.rate_limited_seconds"].replace("{{seconds}}", "30")),
  ).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("signing in sends the header, and the token never appears in rendered text", async () => {
  const token = fakeToken();
  const calls = setup((_req, call) => {
    if (call.path === ME) {
      return call.auth === null ? err("auth_required", 401) : me("token", ["member"]);
    }
    return undefined;
  });
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText(en["auth.signin.label"]), {
    target: { value: "bad" },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: en["auth.signin.submit"] }));
  expect(await screen.findByText(en["auth.signin.format"])).toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText(en["auth.signin.label"]), {
    target: { value: token },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: en["auth.signin.submit"] }));
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  await waitFor(() => {
    expect(calls.some((c) => c.auth === `Bearer ${token}`)).toBe(true);
  });
  expect(document.body.textContent).not.toContain(token);
  expect(screen.getByRole("button", { name: en["auth.signout"] })).toBeInTheDocument();
});

test("a token for another project shows the error and keeps the pages away", async () => {
  const calls = setup((_req, call) =>
    call.path === ME ? me("token", ["admin"], ["00000000-0000-4000-8000-000000000000"]) : undefined,
  );
  expect(await screen.findByText(en["auth.project_mismatch"])).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: en["tasks.title"] })).toBeNull();
  await new Promise((r) => setTimeout(r, 100));
  expect(calls.filter((c) => c.path === POLICY)).toHaveLength(0);
});

test("the dev banner shows in dev mode as a status", async () => {
  setup((_req, call) => (call.path === ME ? me("dev", ["admin"]) : undefined));
  const banner = await screen.findByText(en["auth.dev_banner"]);
  expect(banner).toHaveAttribute("role", "status");
});

test("no dev banner in token mode", async () => {
  setup((_req, call) => (call.path === ME ? me("token", ["member"]) : undefined));
  await screen.findByRole("heading", { name: en["tasks.title"] });
  expect(screen.queryByText(en["auth.dev_banner"])).toBeNull();
});

test("self-decided badge and the self-decision 409 message", async () => {
  setup((req, call) => {
    if (call.path === ME) return me("token", ["member"]);
    if (call.path === APPROVALS && req.method === "GET") {
      return json([pendingApproval({ id: "ap2", self_decided: true }), pendingApproval()]);
    }
    if (req.method === "POST") return err("approval_self_decision", 409);
    return undefined;
  });
  expect(await screen.findByText(`[${en["tasks.approvals.self_decided"]}]`)).toBeInTheDocument();
  const buttons = await screen.findAllByRole("button", { name: en["tasks.approvals.approve"] });
  fireEvent.click(buttons[0] as HTMLElement);
  expect(await screen.findByText(en["tasks.approvals.error.approval_self_decision"])).toBeVisible();
  expect(en["tasks.approvals.error.approval_self_decision"]).toContain(
    "You requested this action; another person must decide it, or a project admin can allow self-approval",
  );
});

test("the policy toggle is shown to admins and asks for confirmation", async () => {
  const puts: string[] = [];
  let allow = false;
  const handler: Handler = (req, call) => {
    if (call.path === ME) return me("token", ["admin"]);
    if (call.path === APPROVALS) return json([]);
    if (call.path === POLICY && req.method === "PUT") {
      allow = true;
      puts.push("put");
      return json({ allow_self_approval: true });
    }
    if (call.path === POLICY) return json({ allow_self_approval: allow });
    return undefined;
  };
  setup(handler);
  fireEvent.click(await screen.findByRole("button", { name: en["tasks.policy.enable"] }));
  expect(puts).toHaveLength(0);
  fireEvent.click(await screen.findByRole("button", { name: en["tasks.policy.confirm_yes"] }));
  await waitFor(() => {
    expect(puts).toHaveLength(1);
  });
  expect(await screen.findByText(en["tasks.policy.allowed"])).toBeInTheDocument();
});

test("members never see the policy toggle or fetch the policy", async () => {
  const calls = setup((_req, call) => {
    if (call.path === ME) return me("token", ["member"]);
    if (call.path === APPROVALS) return json([]);
    return undefined;
  });
  await screen.findByText(en["tasks.approvals.empty"]);
  expect(screen.queryByRole("group", { name: en["tasks.policy.title"] })).toBeNull();
  expect(calls.filter((c) => c.path === POLICY)).toHaveLength(0);
});

test("the Arabic sign-in dialog renders real Arabic in RTL", async () => {
  await i18n.changeLanguage("ar");
  setup((_req, call) => (call.path === ME ? err("auth_required", 401) : undefined));
  await screen.findByRole("dialog", { name: ar["auth.signin.title"] });
  const inBlock = Array.from(ar["auth.signin.title"]).every((c) => {
    const n = c.codePointAt(0) ?? 0;
    return n === 32 || (n >= 0x600 && n <= 0x6ff) || (n >= 65 && n <= 90);
  });
  expect(inBlock).toBe(true);
  expect(document.documentElement.dir).toBe("rtl");
});

test("signing out removes the cached data of the old token", async () => {
  setToken(fakeToken());
  setup((req, call) => {
    if (call.path === ME) return call.auth === null ? err("auth_required", 401) : me("token", []);
    if (call.path === APPROVALS && req.method === "GET") {
      return call.auth === null ? err("auth_required", 401) : json([pendingApproval()]);
    }
    return undefined;
  });
  expect(await screen.findByText("web.fetch")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: en["auth.signout"] }));
  await waitFor(() => {
    expect(screen.queryByText("web.fetch")).toBeNull();
  });
});

test("a late 401 for an older token does not wipe a newer token", async () => {
  const token = fakeToken();
  setToken(token);
  setup((_req, call) => (call.path === ME ? me("token", ["member"]) : undefined));
  await screen.findByRole("heading", { name: en["tasks.title"] });
  act(() => {
    emitAuthEvent({ type: "auth-required", invalid: true, sentToken: null });
    emitAuthEvent({ type: "auth-required", invalid: true, sentToken: "ragf_old" });
  });
  expect(getToken()).toBe(token);
  expect(screen.queryByRole("dialog")).toBeNull();
  act(() => {
    emitAuthEvent({ type: "auth-required", invalid: true, sentToken: token });
  });
  expect(getToken()).toBeNull();
  expect(await screen.findByRole("dialog")).toBeInTheDocument();
});
