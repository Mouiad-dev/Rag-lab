import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test } from "vitest";
import App from "./App.tsx";
import { createApiClient } from "./api/client.ts";
import { emitAuthEvent } from "./api/authEvents.ts";
import { createSession, type Session } from "./api/session.ts";
import { clearToken, getToken, setSessionToken, setToken } from "./api/token.ts";
import { PROJECT_ID } from "./config.ts";
import i18n from "./i18n/index.ts";
import ar from "./i18n/locales/ar.json";
import en from "./i18n/locales/en.json";

// Built at runtime so no token-shaped literal sits in the source.
const fakeToken = () => `ragf_${"e".repeat(8)}_${"F".repeat(43)}`;
// JWT-shaped session token, also built at runtime.
const jwt = (tag: string) => [tag, "payload", "sig"].join(".");

const sessions: Session[] = [];

beforeEach(async () => {
  window.localStorage.clear();
  clearToken();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

afterEach(() => {
  for (const s of sessions.splice(0)) s.dispose();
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
  csrf: string | null;
}

type Handler = (req: Request, call: Call) => Response | undefined;

const ME = "/api/v1/auth/me";
const REFRESH = "/api/v1/auth/refresh";
const LOGOUT = "/api/v1/auth/logout";
const APPROVALS = `/api/v1/projects/${PROJECT_ID}/approvals`;
const POLICY = `/api/v1/projects/${PROJECT_ID}/approval-policy`;
const JOBS = `/api/v1/projects/${PROJECT_ID}/jobs`;

function me(mode: "dev" | "token", roles: string[], projects: string[] = [PROJECT_ID]) {
  return json({ actor_id: "a", mode, project_ids: projects, roles, tenant_id: "t" });
}

const refreshBody = (tag: string) => json({ access_token: jwt(tag), expires_in: 900 });

function setup(handler: Handler, path = "/tasks-legacy") {
  const calls: Call[] = [];
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    if (url.pathname === "/health") return Promise.resolve(json({ status: "ok", version: "1" }));
    const call: Call = {
      method: req.method,
      path: url.pathname,
      auth: req.headers.get("Authorization"),
      csrf: req.headers.get("X-RAG-Foundry-CSRF"),
    };
    calls.push(call);
    if (url.pathname === JOBS) return Promise.resolve(json([]));
    const answer = handler(req, call);
    if (answer !== undefined) return Promise.resolve(answer);
    if (url.pathname === REFRESH) return Promise.resolve(err("refresh_invalid", 401));
    if (url.pathname === LOGOUT) return Promise.resolve(json({ ok: true }));
    return Promise.resolve(err("unhandled", 500));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const session = createSession({
    baseUrl: "http://localhost",
    fetch: stub,
    setTimer: () => () => undefined,
  });
  sessions.push(session);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} session={session} history={history} />
    </QueryClientProvider>,
  );
  return Object.assign(calls, { history, queryClient });
}

async function openSignOut() {
  fireEvent.keyDown(screen.getByRole("button", { name: new RegExp(`^${en["shell.account"]}`) }), {
    key: "Enter",
  });
  return screen.findByRole("menuitem", { name: en["auth.signout"] });
}

const loginHeading = () => screen.findByRole("heading", { name: en["login.title"] });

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

test("no token and a failed refresh: a 401 ends on /login with the path as redirect", async () => {
  const calls = setup((_req, call) => {
    if (call.path === ME) return me("token", ["member"]);
    if (call.path === APPROVALS) return err("auth_required", 401);
    return undefined;
  });
  await loginHeading();
  expect(calls.history.location.pathname).toBe("/login");
  const params = new URLSearchParams(calls.history.location.search);
  expect(params.get("redirect")).toBe("/tasks-legacy");
  expect(params.get("reason")).toBeNull();
  expect(calls.history.location.href).not.toContain("http");
  expect(calls.queryClient.getQueryCache().getAll()).toHaveLength(0);
});

test("a session that cannot refresh ends on /login with reason expired", async () => {
  setSessionToken(jwt("old"), 900);
  const calls = setup((_req, call) => (call.path === ME ? err("auth_invalid", 401) : undefined));
  await loginHeading();
  const params = new URLSearchParams(calls.history.location.search);
  expect(params.get("reason")).toBe("expired");
  expect(params.get("redirect")).toBe("/tasks-legacy");
  expect(await screen.findByText(en["login.expired"])).toBeInTheDocument();
});

test("a session token with a 401 auth_invalid refreshes once and refetches", async () => {
  const fresh = jwt("new");
  setSessionToken(jwt("old"), 900);
  const calls = setup((_req, call) => {
    if (call.path === REFRESH) return refreshBody("new");
    if (call.path === ME) {
      return call.auth === `Bearer ${fresh}` ? me("token", ["member"]) : err("auth_invalid", 401);
    }
    return undefined;
  });
  await waitFor(() => {
    expect(calls.some((c) => c.path === ME && c.auth === `Bearer ${fresh}`)).toBe(true);
  });
  expect(calls.filter((c) => c.path === REFRESH)).toHaveLength(1);
  expect(calls.history.location.pathname).toBe("/tasks-legacy");
  expect(getToken()).toBe(fresh);
  expect(document.body.textContent).not.toContain(fresh);
});

test("three parallel 401s cause one refresh", async () => {
  const stale = jwt("old");
  setSessionToken(stale, 900);
  const calls = setup((_req, call) => {
    if (call.path === REFRESH) return refreshBody("new");
    if (call.path === ME) return me("token", ["member"]);
    return undefined;
  });
  await screen.findByRole("heading", { name: en["tasks.title"] });
  act(() => {
    for (let i = 0; i < 3; i++) {
      emitAuthEvent({ type: "auth-required", invalid: true, sentToken: stale });
    }
  });
  await waitFor(() => {
    expect(getToken()).toBe(jwt("new"));
  });
  await new Promise((r) => setTimeout(r, 50));
  expect(calls.filter((c) => c.path === REFRESH)).toHaveLength(1);
  expect(calls.history.location.pathname).toBe("/tasks-legacy");
});

test("a rejected API token goes to /login with the token message and is dropped", async () => {
  const token = fakeToken();
  setToken(token);
  const calls = setup((_req, call) => (call.path === ME ? err("auth_invalid", 401) : undefined));
  await loginHeading();
  expect(await screen.findByText(en["auth.signin.invalid"])).toBeInTheDocument();
  expect(new URLSearchParams(calls.history.location.search).get("reason")).toBe("token_invalid");
  expect(calls.history.location.href).not.toContain(token);
  expect(calls.filter((c) => c.path === REFRESH)).toHaveLength(0);
  expect(getToken()).toBeNull();
  expect(document.body.textContent).not.toContain(token);
});

test("startup refresh with a stored cookie makes /me carry the new bearer", async () => {
  const fresh = jwt("new");
  const visited: string[] = [];
  const calls = setup((_req, call) => {
    if (call.path === REFRESH) return refreshBody("new");
    if (call.path === ME) {
      return call.auth === `Bearer ${fresh}` ? me("token", ["member"]) : err("auth_required", 401);
    }
    if (call.path === APPROVALS) return json([]);
    return undefined;
  });
  calls.history.subscribe(({ location }) => visited.push(location.pathname));
  await screen.findByRole("heading", { name: en["tasks.title"] });
  await waitFor(() => {
    expect(calls.some((c) => c.path === ME && c.auth === `Bearer ${fresh}`)).toBe(true);
  });
  expect(calls.history.location.pathname).toBe("/tasks-legacy");
  expect(calls.filter((c) => c.path === REFRESH && c.method === "POST")).toHaveLength(1);
  expect(visited).not.toContain("/login");
});

test("a failed startup refresh changes nothing (dev mode keeps working)", async () => {
  const calls = setup((_req, call) => (call.path === ME ? me("dev", ["admin"]) : undefined));
  await screen.findByText(en["auth.dev_banner"]);
  expect(calls.some((c) => c.path === REFRESH)).toBe(true);
  expect(calls.history.location.pathname).toBe("/tasks-legacy");
});

test("sign out posts logout with the CSRF header and lands on /login", async () => {
  setToken(fakeToken());
  const calls = setup((_req, call) => (call.path === ME ? me("token", ["member"]) : undefined));
  await screen.findByRole("heading", { name: en["tasks.title"] });
  fireEvent.click(await openSignOut());
  await loginHeading();
  const logout = calls.filter((c) => c.path === LOGOUT);
  expect(logout).toHaveLength(1);
  expect(logout[0]?.method).toBe("POST");
  expect(logout[0]?.csrf).toBe("1");
  expect(getToken()).toBeNull();
  expect(calls.history.location.pathname).toBe("/login");
});

test("sign out is not ignored while a 401 is being handled", async () => {
  const stale = jwt("old");
  setSessionToken(stale, 900);
  let release: () => void = () => undefined;
  const gate = new Promise<void>((r) => {
    release = r;
  });
  const calls = setup((_req, call) => (call.path === ME ? me("token", ["member"]) : undefined));
  await screen.findByRole("heading", { name: en["tasks.title"] });
  const signOut = await openSignOut();
  act(() => {
    emitAuthEvent({ type: "auth-required", invalid: true, sentToken: stale });
  });
  fireEvent.click(signOut);
  release();
  await gate;
  await loginHeading();
  expect(calls.filter((c) => c.path === LOGOUT)).toHaveLength(1);
  expect(getToken()).toBeNull();
});

test("a signed-out event from another tab lands on /login", async () => {
  setSessionToken(jwt("old"), 900);
  setup((_req, call) => (call.path === ME ? me("token", ["member"]) : undefined));
  await screen.findByRole("heading", { name: en["tasks.title"] });
  act(() => {
    clearToken();
    emitAuthEvent({ type: "signed-out" });
  });
  await loginHeading();
});

test("auth_not_configured shows a message and does not go to /login", async () => {
  setup((_req, call) => (call.path === ME ? err("auth_not_configured", 401) : undefined));
  expect(await screen.findByText(en["auth.not_configured"])).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: en["login.title"] })).toBeNull();
});

test("a 429 shows the wait message with the Retry-After seconds", async () => {
  setup((_req, call) =>
    call.path === ME ? err("auth_rate_limited", 429, { "Retry-After": "30" }) : undefined,
  );
  expect(
    await screen.findByText(en["auth.rate_limited_seconds"].replace("{{seconds}}", "30")),
  ).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: en["login.title"] })).toBeNull();
});

test("the API token never appears in rendered text", async () => {
  const token = fakeToken();
  setToken(token);
  const calls = setup((_req, call) => (call.path === ME ? me("token", ["member"]) : undefined));
  await screen.findByRole("heading", { name: en["tasks.title"] });
  expect(calls.some((c) => c.auth === `Bearer ${token}`)).toBe(true);
  expect(document.body.textContent).not.toContain(token);
  expect(await openSignOut()).toBeInTheDocument();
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
  fireEvent.click(await screen.findByRole("switch", { name: en["tasks.policy.switch"] }));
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

test("the Arabic login page after a redirect renders real Arabic in RTL", async () => {
  await i18n.changeLanguage("ar");
  setup((_req, call) => (call.path === ME ? err("auth_required", 401) : undefined));
  await screen.findByRole("heading", { name: ar["login.title"] });
  const inBlock = Array.from(ar["login.title"]).every((c) => {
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
  fireEvent.click(await openSignOut());
  await loginHeading();
  expect(screen.queryByText("web.fetch")).toBeNull();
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
  expect(screen.queryByRole("heading", { name: en["login.title"] })).toBeNull();
  act(() => {
    emitAuthEvent({ type: "auth-required", invalid: true, sentToken: token });
  });
  await loginHeading();
  expect(getToken()).toBeNull();
});
