import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { emitAuthEvent } from "../api/authEvents.ts";
import { createApiClient } from "../api/client.ts";
import {
  createSession,
  type ChangePasswordResult,
  type Session,
  type SessionLocks,
} from "../api/session.ts";
import { clearToken, setSessionToken } from "../api/token.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import ChangePasswordDialog from "./ChangePasswordDialog.tsx";

// Built at runtime so no token-shaped literal sits in the source.
const jwt = (tag: string) => [tag, "payload", "sig"].join(".");
const CURRENT = "old pass phrase 1";
const NEW = "brand new pass phrase 2";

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

function err(code: string, status: number) {
  return json({ error: { code, message: "m", request_id: "r", retryable: false } }, status);
}

function fakeSession(result: ChangePasswordResult = { ok: true }) {
  const changePassword = vi.fn<Session["changePassword"]>(() => Promise.resolve(result));
  const session: Session = {
    login: () => Promise.resolve({ ok: false, reason: "unknown" }),
    changePassword,
    refresh: () => Promise.resolve(false),
    logout: () => Promise.resolve(),
    dispose: () => undefined,
  };
  return { session, changePassword };
}

function renderDialog(
  props: { forced?: boolean; result?: ChangePasswordResult; onClose?: () => void } = {},
) {
  const { session, changePassword } = fakeSession(props.result);
  const onClose = props.onClose ?? vi.fn();
  const onSignOut = vi.fn();
  const queryClient = new QueryClient();
  render(
    <QueryClientProvider client={queryClient}>
      <ChangePasswordDialog
        open
        forced={props.forced ?? false}
        onClose={onClose}
        onSignOut={onSignOut}
        session={session}
      />
    </QueryClientProvider>,
  );
  return { changePassword, onClose, onSignOut };
}

function type(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label, { selector: "input" }), { target: { value } });
}

function fillAll(current = CURRENT, next = NEW, again = NEW) {
  type(en["pw.current"], current);
  type(en["pw.new"], next);
  type(en["pw.again"], again);
}

const submitButton = () => screen.getByRole("button", { name: en["pw.submit"] });

test("renders in English with three password fields", () => {
  renderDialog();
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: en["pw.title"] })).toBeInTheDocument();
  for (const key of ["pw.current", "pw.new", "pw.again"] as const) {
    const input = screen.getByLabelText(en[key], { selector: "input" });
    expect(input).toHaveAttribute("type", "password");
  }
  expect(screen.getByLabelText(en["pw.current"])).toHaveAttribute(
    "autocomplete",
    "current-password",
  );
  expect(screen.getByLabelText(en["pw.new"])).toHaveAttribute("autocomplete", "new-password");
  expect(screen.getByText("At least 12 characters. Do not use your username.")).toBeInTheDocument();
});

test("renders in Arabic right to left", async () => {
  await i18n.changeLanguage("ar");
  renderDialog();
  expect(
    screen.getByRole("heading", {
      name: "\u062a\u063a\u064a\u064a\u0631 \u0643\u0644\u0645\u0629 \u0627\u0644\u0645\u0631\u0648\u0631",
    }),
  ).toBeInTheDocument();
  expect(
    screen.getByLabelText(
      "\u0643\u0644\u0645\u0629 \u0627\u0644\u0645\u0631\u0648\u0631 \u0627\u0644\u062d\u0627\u0644\u064a\u0629",
    ),
  ).toBeInTheDocument();
  expect(
    screen.getByLabelText(
      "\u0643\u0644\u0645\u0629 \u0627\u0644\u0645\u0631\u0648\u0631 \u0627\u0644\u062c\u062f\u064a\u062f\u0629",
    ),
  ).toBeInTheDocument();
  expect(screen.getByLabelText(ar["pw.again"])).toBeInTheDocument();
  expect(document.documentElement.dir).toBe("rtl");
});

test("Show and Hide flip all three fields together", () => {
  renderDialog();
  fireEvent.click(screen.getByRole("button", { name: en["pw.show_aria"] }));
  for (const key of ["pw.current", "pw.new", "pw.again"] as const) {
    expect(screen.getByLabelText(en[key], { selector: "input" })).toHaveAttribute("type", "text");
  }
  fireEvent.click(screen.getByRole("button", { name: en["pw.hide_aria"] }));
  expect(screen.getByLabelText(en["pw.new"], { selector: "input" })).toHaveAttribute(
    "type",
    "password",
  );
});

test("empty fields and mismatched new passwords send nothing", () => {
  const { changePassword } = renderDialog();
  fireEvent.click(submitButton());
  expect(screen.getByRole("alert")).toHaveTextContent(en["pw.empty"]);
  fillAll(CURRENT, NEW, `${NEW} x`);
  fireEvent.click(submitButton());
  expect(screen.getByRole("alert")).toHaveTextContent("The two new passwords are not the same.");
  expect(changePassword).not.toHaveBeenCalled();
});

test("ok: sends the values, clears the fields, closes", async () => {
  const onClose = vi.fn();
  const { changePassword } = renderDialog({ onClose });
  fillAll();
  fireEvent.click(submitButton());
  await waitFor(() => {
    expect(onClose).toHaveBeenCalledTimes(1);
  });
  expect(changePassword).toHaveBeenCalledTimes(1);
  expect(changePassword).toHaveBeenCalledWith({ currentPassword: CURRENT, newPassword: NEW });
  expect(screen.getByLabelText(en["pw.current"], { selector: "input" })).toHaveValue("");
  expect(screen.getByLabelText(en["pw.new"], { selector: "input" })).toHaveValue("");
  expect(screen.getByLabelText(en["pw.again"], { selector: "input" })).toHaveValue("");
});

const FAILURES: [string, ChangePasswordResult, string][] = [
  ["wrong", { ok: false, reason: "wrong" }, "Your current password is wrong."],
  ["too_short", { ok: false, reason: "policy", detail: "too_short" }, en["pw.policy.too_short"]],
  ["too_long", { ok: false, reason: "policy", detail: "too_long" }, en["pw.policy.too_long"]],
  [
    "contains_username",
    { ok: false, reason: "policy", detail: "contains_username" },
    en["pw.policy.contains_username"],
  ],
  ["too_common", { ok: false, reason: "policy", detail: "too_common" }, en["pw.policy.too_common"]],
  ["one_char", { ok: false, reason: "policy", detail: "one_char" }, en["pw.policy.one_char"]],
  [
    "same_as_old",
    { ok: false, reason: "policy", detail: "same_as_old" },
    en["pw.policy.same_as_old"],
  ],
  ["unknown policy", { ok: false, reason: "policy", detail: "x" }, en["pw.policy.other"]],
  [
    "rate limited",
    { ok: false, reason: "rate_limited", retryAfterSeconds: 42 },
    "Too many tries. Wait 42 seconds and try again.",
  ],
  [
    "session only",
    { ok: false, reason: "session_only" },
    "This sign-in has no password to change.",
  ],
];

test.each(FAILURES)("%s shows its text and never the typed passwords", async (_n, result, text) => {
  renderDialog({ result });
  fillAll();
  fireEvent.click(submitButton());
  expect(await screen.findByRole("alert")).toHaveTextContent(text);
  expect(document.body.textContent).not.toContain(CURRENT);
  expect(document.body.textContent).not.toContain(NEW);
  expect(window.location.href).not.toContain(NEW);
});

test("forced: Esc and an outside click keep it open, no close button, Sign out works", async () => {
  const { onClose, onSignOut } = renderDialog({ forced: true });
  expect(screen.getByRole("heading", { name: "Choose a new password" })).toBeInTheDocument();
  expect(
    screen.getByText("Your admin gave you a temporary password. Choose your own to go on."),
  ).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: en["pw.close"] })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: en["pw.cancel"] })).not.toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, 20));
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  fireEvent.keyDown(document, { key: "Escape" });
  fireEvent.pointerDown(document.body);
  fireEvent.mouseDown(document.body);
  fireEvent.click(document.body);
  await act(async () => {
    await Promise.resolve();
  });
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: en["pw.signout"] }));
  expect(onSignOut).toHaveBeenCalledTimes(1);
});

test("not forced: Esc closes", () => {
  const { onClose } = renderDialog();
  expect(screen.getByRole("button", { name: en["pw.close"] })).toBeInTheDocument();
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  expect(onClose).toHaveBeenCalledTimes(1);
});

// Through the App with the real session module.

const ME = "/api/v1/auth/me";
const REFRESH = "/api/v1/auth/refresh";
const PASSWORD = "/api/v1/auth/password";
const APPROVALS = `/api/v1/projects/${PROJECT_ID}/approvals`;

interface Call {
  method: string;
  path: string;
  auth: string | null;
  csrf: string | null;
  body: string;
}

type Handler = (call: Call) => Response | undefined;

function meBody(mode: string, mustChange: boolean) {
  return {
    actor_id: "ana",
    mode,
    project_ids: [PROJECT_ID],
    roles: ["member"],
    tenant_id: "t",
    display_name: null,
    must_change_password: mustChange,
  };
}

function setup(handler: Handler, path = "/inbox") {
  const calls: Call[] = [];
  const stub: typeof globalThis.fetch = async (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    if (url.pathname === "/health") return json({ status: "ok", version: "1" });
    const call: Call = {
      method: req.method,
      path: url.pathname,
      auth: req.headers.get("Authorization"),
      csrf: req.headers.get("X-RAG-Foundry-CSRF"),
      body: req.method === "POST" ? await req.text() : "",
    };
    calls.push(call);
    return handler(call) ?? (call.path === APPROVALS ? json([]) : err("unhandled", 500));
  };
  const locks: SessionLocks = { request: (_n, _o, cb) => cb() };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const session = createSession({
    baseUrl: "http://localhost",
    fetch: stub,
    locks,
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
  return calls;
}

async function openMenu() {
  const trigger = await screen.findByRole("button", {
    name: new RegExp(`^${en["shell.account"]}`),
  });
  fireEvent.keyDown(trigger, { key: "Enter" });
}

test("session me with must_change_password opens the forced dialog; changing it closes it", async () => {
  setSessionToken(jwt("first"), 900);
  let changed = false;
  const calls = setup((call) => {
    if (call.path === ME) return json(meBody("session", !changed));
    if (call.path === PASSWORD) {
      changed = true;
      return new Response(null, { status: 204 });
    }
    if (call.path === REFRESH) {
      return json({ access_token: jwt("second"), expires_in: 900, token_type: "bearer" });
    }
    return undefined;
  });
  expect(await screen.findByRole("heading", { name: "Choose a new password" })).toBeInTheDocument();
  // The page behind waits: every request would be refused and show an error.
  expect(document.querySelector("main h1")).toBeNull();
  expect(document.querySelector('main [role="alert"]')).toBeNull();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.getByRole("dialog")).toBeInTheDocument();

  fillAll();
  fireEvent.click(submitButton());
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  await waitFor(() => {
    expect(document.querySelector("main h1")).not.toBeNull();
  });
  const posts = calls.filter((c) => c.path === PASSWORD);
  expect(posts).toHaveLength(1);
  expect(posts[0]?.method).toBe("POST");
  expect(posts[0]?.csrf).toBe("1");
  expect(posts[0]?.auth).toBe(`Bearer ${jwt("first")}`);
  expect(JSON.parse(posts[0]?.body ?? "{}")).toEqual({
    current_password: CURRENT,
    new_password: NEW,
  });
  expect(calls.filter((c) => c.path === REFRESH)).toHaveLength(1);
  expect(document.body.textContent).not.toContain(NEW);
});

test("a 403 password_change_required opens the forced dialog; a change refetches the page query", async () => {
  setSessionToken(jwt("first"), 900);
  let changed = false;
  const calls = setup((call) => {
    if (call.path === ME) return json(meBody("session", false));
    if (call.path === APPROVALS) return changed ? json([]) : err("password_change_required", 403);
    if (call.path === PASSWORD) {
      changed = true;
      return new Response(null, { status: 204 });
    }
    if (call.path === REFRESH) {
      return json({ access_token: jwt("second"), expires_in: 900, token_type: "bearer" });
    }
    return undefined;
  });
  expect(await screen.findByRole("heading", { name: "Choose a new password" })).toBeInTheDocument();
  const before = calls.filter((c) => c.path === APPROVALS).length;
  fillAll();
  fireEvent.click(submitButton());
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  const after = calls.filter((c) => c.path === APPROVALS);
  expect(after.length).toBeGreaterThan(before);
  expect(after[after.length - 1]?.auth).toBe(`Bearer ${jwt("second")}`);
});

test("forced: Tab and Shift+Tab stay inside the dialog", async () => {
  renderDialog({ forced: true });
  const dialog = screen.getByRole("dialog");
  const submit = submitButton();
  submit.focus();
  fireEvent.keyDown(submit, { key: "Tab" });
  expect(dialog.contains(document.activeElement)).toBe(true);
  expect(document.activeElement).toBe(
    screen.getByLabelText(en["pw.current"], { selector: "input" }),
  );
  fireEvent.keyDown(document.activeElement ?? submit, { key: "Tab", shiftKey: true });
  expect(document.activeElement).toBe(submit);
});

test("a failing field is aria-invalid and described by the alert", async () => {
  renderDialog({ result: { ok: false, reason: "wrong" } });
  fillAll();
  fireEvent.click(submitButton());
  const alert = await screen.findByRole("alert");
  const field = screen.getByLabelText(en["pw.current"], { selector: "input" });
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(field).toHaveAttribute("aria-describedby", alert.id);
});

test("session mode shows Change password in the menu and opens a dismissible dialog", async () => {
  setSessionToken(jwt("first"), 900);
  setup((call) => (call.path === ME ? json(meBody("session", false)) : undefined));
  await openMenu();
  fireEvent.click(await screen.findByRole("menuitem", { name: en["pw.menu"] }));
  expect(await screen.findByRole("heading", { name: en["pw.title"] })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: en["pw.cancel"] }));
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

test.each(["dev", "token", "oidc"])(
  "%s mode is never forced and has no Change password item, even with must-change and a 403 event",
  async (mode) => {
    setSessionToken(jwt("first"), 900);
    setup((call) => (call.path === ME ? json(meBody(mode, true)) : undefined));
    await openMenu();
    expect(await screen.findByRole("menuitem", { name: en["auth.signout"] })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: en["pw.menu"] })).not.toBeInTheDocument();
    act(() => {
      emitAuthEvent({ type: "password-change-required" });
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByText(en["pw.forced_body"])).not.toBeInTheDocument();
  },
);
