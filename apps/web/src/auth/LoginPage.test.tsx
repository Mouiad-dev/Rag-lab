import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import type { LoginResult, Session } from "../api/session.ts";
import { clearToken, setToken } from "../api/token.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import { safeRedirect } from "./safeRedirect.ts";

beforeEach(async () => {
  clearToken();
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

function fakeSession(result: LoginResult) {
  const login = vi.fn<Session["login"]>(() => Promise.resolve(result));
  const session: Session = {
    login,
    changePassword: () => Promise.resolve({ ok: false, reason: "unknown" }),
    refresh: () => Promise.resolve(false),
    logout: () => Promise.resolve(),
    dispose: () => undefined,
  };
  return { session, login };
}

function renderLogin(result: LoginResult, path = "/login") {
  const { session, login } = fakeSession(result);
  const client = createApiClient({
    baseUrl: "http://localhost",
    fetch: () => Promise.reject(new TypeError("offline")),
  });
  const history = createMemoryHistory({ initialEntries: [path] });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} session={session} />
    </QueryClientProvider>,
  );
  return { history, login };
}

const OK: LoginResult = { ok: true, mustChangePassword: false };

async function fill(password = "secret-pass") {
  fireEvent.change(await screen.findByLabelText(en["login.username"]), {
    target: { value: "moom" },
  });
  fireEvent.change(screen.getByLabelText(en["login.password"]), { target: { value: password } });
}

function submit() {
  fireEvent.click(screen.getByRole("button", { name: en["login.submit"] }));
}

test("renders in English outside the shell", async () => {
  renderLogin(OK);
  expect(await screen.findByRole("heading", { name: en["login.title"] })).toBeInTheDocument();
  expect(screen.getByLabelText(en["login.username"])).toBeInTheDocument();
  expect(screen.getByLabelText(en["login.password"])).toBeInTheDocument();
  expect(screen.getByLabelText(en["login.stay"])).not.toBeChecked();
  expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
});

test("renders in Arabic right to left", async () => {
  await i18n.changeLanguage("ar");
  renderLogin(OK);
  expect(
    await screen.findByRole("heading", {
      name: "\u062a\u0633\u062c\u064a\u0644 \u0627\u0644\u062f\u062e\u0648\u0644",
    }),
  ).toBeInTheDocument();
  expect(screen.getByLabelText(ar["login.username"])).toBeInTheDocument();
  expect(screen.getByLabelText(ar["login.password"])).toBeInTheDocument();
  expect(document.documentElement.dir).toBe("rtl");
});

test("Show and Hide flip the input type and the button label", async () => {
  renderLogin(OK);
  const input = await screen.findByLabelText(en["login.password"]);
  expect(input).toHaveAttribute("type", "password");
  fireEvent.click(screen.getByRole("button", { name: en["login.show_aria"] }));
  expect(input).toHaveAttribute("type", "text");
  const hide = screen.getByRole("button", { name: en["login.hide_aria"] });
  expect(hide).toHaveTextContent(en["login.hide"]);
  fireEvent.click(hide);
  expect(input).toHaveAttribute("type", "password");
});

test("ok with a redirect goes to that path and the password is gone", async () => {
  const { history, login } = renderLogin(OK, "/login?redirect=/files");
  await fill();
  submit();
  await waitFor(() => {
    expect(history.location.pathname).toBe("/files");
  });
  expect(login).toHaveBeenCalledWith({
    username: "moom",
    password: "secret-pass",
    staySignedIn: false,
  });
  expect(screen.queryByDisplayValue("secret-pass")).not.toBeInTheDocument();
  expect(history.location.search).not.toContain("secret");
});

test.each(["//evil.example", "/login", "https://evil.example/x"])(
  "unsafe redirect %s goes to the app root",
  async (bad) => {
    const { history } = renderLogin(OK, `/login?redirect=${encodeURIComponent(bad)}`);
    await fill();
    submit();
    await waitFor(() => {
      expect(history.location.pathname).toBe("/");
    });
  },
);

test("safeRedirect table", () => {
  const cases: [unknown, string | undefined][] = [
    ["/files", "/files"],
    ["/documents/a/versions/b?view=x&block=y", "/documents/a/versions/b?view=x&block=y"],
    ["//evil.example", undefined],
    ["/\\evil.example", undefined],
    ["/login", undefined],
    ["https://evil.example", undefined],
    ["javascript:alert(1)", undefined],
    ["files", undefined],
    ["/a b", undefined],
    ["/a<b", undefined],
    ["/" + "a".repeat(512), undefined],
    ["/" + "a".repeat(511), "/" + "a".repeat(511)],
    ["/	/evil", undefined],
    ["/caf\u00e9", undefined],
    ["/%E2%80%AEx", undefined],
    ["/login?redirect=/x", undefined],
    ["/login/", undefined],
    ["/login#a", undefined],
    // Accepted on purpose: the target only goes to history.replace, which treats it as one
    // same-origin path segment, so it cannot leave the origin.
    ["/%2F%2Fevil", "/%2F%2Fevil"],
    [42, undefined],
    [undefined, undefined],
  ];
  for (const [input, expected] of cases) expect(safeRedirect(input)).toBe(expected);
});

test("an existing token on mount goes straight to the safe redirect target", async () => {
  expect(setToken(`ragf_${"e".repeat(8)}_${"F".repeat(43)}`)).toBe(true);
  const { history, login } = renderLogin(OK, "/login?redirect=/files");
  await waitFor(() => {
    expect(history.location.pathname).toBe("/files");
  });
  expect(login).not.toHaveBeenCalled();
});

test("username field is focused on load; failures move focus", async () => {
  const { session, login } = fakeSession({ ok: false, reason: "wrong" });
  void login;
  const client = createApiClient({
    baseUrl: "http://localhost",
    fetch: () => Promise.reject(new TypeError("offline")),
  });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <App
        client={client}
        session={session}
        history={createMemoryHistory({ initialEntries: ["/login"] })}
      />
    </QueryClientProvider>,
  );
  const user = await screen.findByLabelText(en["login.username"]);
  const pass = screen.getByLabelText(en["login.password"]);
  expect(user).toHaveFocus();
  submit();
  await screen.findByRole("alert");
  expect(user).toHaveFocus();
  fireEvent.change(user, { target: { value: "moom" } });
  pass.focus();
  submit();
  await waitFor(() => {
    expect(pass).toHaveFocus();
  });
  fireEvent.change(pass, { target: { value: "x" } });
  user.blur();
  submit();
  await waitFor(() => {
    expect(screen.getByRole("alert")).toHaveTextContent(en["login.wrong"]);
  });
  expect(user).toHaveFocus();
});

test("wrong credentials", async () => {
  renderLogin({ ok: false, reason: "wrong" });
  await fill();
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["login.wrong"]);
});

test("rate limited shows the seconds", async () => {
  renderLogin({ ok: false, reason: "rate_limited", retryAfterSeconds: 7 });
  await fill();
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    en["auth.rate_limited_seconds"].replace("{{seconds}}", "7"),
  );
});

test("not configured opens the API token fallback", async () => {
  renderLogin({ ok: false, reason: "not_configured" });
  await fill();
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["login.not_configured"]);
  expect(await screen.findByLabelText(en["auth.signin.label"])).toBeVisible();
});

test("dev mode shows the message and a link to the app", async () => {
  renderLogin({ ok: false, reason: "dev_mode" });
  await fill();
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["login.dev_mode"]);
  expect(screen.getByRole("link", { name: en["login.open_app"] })).toHaveAttribute("href", "/");
});

test("network failure message", async () => {
  renderLogin({ ok: false, reason: "network" });
  await fill();
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["login.network"]);
});

test("reason=expired shows the sign in again notice", async () => {
  renderLogin(OK, "/login?reason=expired");
  expect(await screen.findByRole("alert")).toHaveTextContent(en["login.expired"]);
});

test("empty fields make no request", async () => {
  const { login } = renderLogin(OK);
  await screen.findByLabelText(en["login.username"]);
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["login.empty"]);
  fireEvent.change(screen.getByLabelText(en["login.username"]), { target: { value: "moom" } });
  submit();
  expect(login).not.toHaveBeenCalled();
});

test("a bad API token format is refused", async () => {
  renderLogin(OK);
  fireEvent.click(await screen.findByRole("button", { name: en["login.token_toggle"] }));
  fireEvent.change(await screen.findByLabelText(en["auth.signin.label"]), {
    target: { value: "nope" },
  });
  fireEvent.click(screen.getByRole("button", { name: en["login.token_submit"] }));
  expect(await screen.findByRole("alert")).toHaveTextContent(en["auth.signin.format"]);
});
