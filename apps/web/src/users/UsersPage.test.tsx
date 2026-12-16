import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import UsersPage from "./UsersPage.tsx";

const USERS = "/api/v1/admin/users";
const ME = "/api/v1/auth/me";
const OTHER_PROJECT = "11111111-2222-4333-8444-555555555555";
// Built at runtime: no password-shaped literal in the source.
const TEMP = ["Tmp", "Pass", "Phrase", "42"].join("-");
const TYPED = "typed by the admin 7";

interface Call {
  method: string;
  path: string;
  body: string;
}

type Handler = (call: Call) => Response | undefined;

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function err(code: string, status: number, detail?: unknown) {
  return json(
    {
      error: {
        code,
        message: "m",
        request_id: "r",
        retryable: false,
        ...(detail ? { detail } : {}),
      },
    },
    status,
  );
}

function user(over: Record<string, unknown> = {}) {
  return {
    id: "u1",
    username: "ana",
    display_name: "Ana Ali",
    role: "member",
    project_ids: [PROJECT_ID],
    disabled: false,
    must_change_password: false,
    created_at: "2026-01-01T00:00:00Z",
    created_by: "root",
    password_changed_at: "2026-01-01T00:00:00Z",
    last_login_at: null,
    ...over,
  };
}

const ME_BODY = {
  actor_id: "root",
  mode: "token",
  project_ids: [PROJECT_ID, OTHER_PROJECT],
  roles: ["admin"],
  tenant_id: "t",
  display_name: null,
  must_change_password: false,
};

function setup(handler: Handler) {
  const calls: Call[] = [];
  const stub: typeof globalThis.fetch = async (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    const call: Call = {
      method: req.method,
      path: url.pathname,
      body: req.method === "POST" ? await req.text() : "",
    };
    calls.push(call);
    if (call.path === ME) return json(ME_BODY);
    return handler(call) ?? err("unhandled", 500);
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <UsersPage client={client} />
    </QueryClientProvider>,
  );
  return { calls, queryClient };
}

const writeText = vi.fn<(text: string) => Promise<void>>(() => Promise.resolve());

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
  writeText.mockClear();
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
});

afterEach(() => {
  vi.restoreAllMocks();
});

const posts = (calls: Call[]) => calls.filter((c) => c.method === "POST" && c.path === USERS);

async function openAdd() {
  const button = await screen.findByRole("button", { name: en["users.add"] });
  await waitFor(() => {
    expect(button).toBeEnabled();
  });
  fireEvent.click(button);
  return screen.findByRole("dialog");
}

function fillBasics() {
  fireEvent.change(screen.getByLabelText(en["users.add.username"]), { target: { value: "bob" } });
  fireEvent.change(screen.getByLabelText(en["users.add.display"]), { target: { value: "Bob B" } });
}

const submit = () => {
  fireEvent.click(screen.getByRole("button", { name: en["users.add.submit"] }));
};

test("English: title, headers, role, projects, status pills, never", async () => {
  setup(() =>
    json([
      user({ role: "admin", project_ids: [PROJECT_ID, OTHER_PROJECT] }),
      user({ id: "u2", username: "sam", display_name: "Sam", must_change_password: true }),
      user({ id: "u3", username: "kim", display_name: "Kim", disabled: true }),
      user({
        id: "u4",
        username: "lee",
        display_name: "Lee",
        last_login_at: "2026-03-04T10:30:00Z",
      }),
    ]),
  );
  expect(await screen.findByRole("heading", { name: "Users" })).toBeInTheDocument();
  expect(screen.getByText("People who can sign in.")).toBeInTheDocument();
  await screen.findByRole("table");
  for (const k of ["name", "role", "projects", "status", "last"] as const) {
    expect(screen.getByRole("columnheader", { name: en[`users.col.${k}`] })).toBeInTheDocument();
  }
  expect(await screen.findByText("Ana Ali")).toBeInTheDocument();
  expect(screen.getByText("ana")).toHaveAttribute("dir", "ltr");
  expect(screen.getByText("Admin")).toBeInTheDocument();
  expect(screen.getAllByText("Member")).toHaveLength(3);
  expect(screen.getByText("2 projects")).toBeInTheDocument();
  expect(screen.getAllByText("1 project")).toHaveLength(3);
  expect(screen.getByText("Must change password")).toBeInTheDocument();
  expect(screen.getByText("Disabled")).toBeInTheDocument();
  expect(screen.getAllByText("Active")).toHaveLength(2);
  expect(screen.getAllByText("Never")).toHaveLength(3);
  expect(document.documentElement.dir).toBe("ltr");
});

test("Arabic: right to left, Arabic title, headers and pills", async () => {
  await i18n.changeLanguage("ar");
  setup(() => json([user({ role: "admin" })]));
  expect(await screen.findByRole("heading", { name: "المستخدمون" })).toBeInTheDocument();
  expect(document.documentElement.dir).toBe("rtl");
  expect(screen.getByRole("button", { name: "إضافة مستخدم" })).toBeInTheDocument();
  await screen.findByRole("table");
  for (const k of ["name", "role", "projects", "status", "last"] as const) {
    expect(screen.getByRole("columnheader", { name: ar[`users.col.${k}`] })).toBeInTheDocument();
  }
  expect(await screen.findByText("مسؤول")).toBeInTheDocument();
  expect(screen.getByText("نشط")).toBeInTheDocument();
  expect(screen.getByText("مشروع واحد")).toBeInTheDocument();
  expect(screen.getByText("أبدًا")).toBeInTheDocument();
});

test("empty state offers the Add pill", async () => {
  setup(() => json([]));
  expect(await screen.findByText(en["users.empty"])).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: en["users.add"] })).toHaveLength(2);
});

test("loading shows a busy status", async () => {
  setup(() => new Promise<Response>(() => undefined) as unknown as Response);
  expect(await screen.findByRole("status")).toHaveAttribute("aria-busy", "true");
});

test("a server error shows the error state", async () => {
  setup(() => err("boom", 500));
  expect(await screen.findByText(en["state.error"])).toBeInTheDocument();
  expect(screen.getByText("Error code: boom")).toBeInTheDocument();
});

test("403 admin_required shows the non-admin card and no Add button", async () => {
  setup(() => err("admin_required", 403));
  expect(await screen.findByText("Only admins can see this page.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: en["users.add"] })).not.toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

test("add without a password: no password in the body, shown once, gone after Done and not cached", async () => {
  let created = false;
  const { calls, queryClient } = setup((call) => {
    if (call.method === "POST" && call.path === USERS) {
      created = true;
      return json({ user: user({ id: "u9", username: "bob" }), temporary_password: TEMP }, 201);
    }
    if (call.path === USERS)
      return json(
        created ? [user(), user({ id: "u9", username: "bob", display_name: "Bob B" })] : [user()],
      );
    return undefined;
  });
  const dialog = await openAdd();
  expect(within(dialog).getByLabelText(PROJECT_ID)).toBeChecked();
  expect(within(dialog).getByLabelText(OTHER_PROJECT)).not.toBeChecked();
  expect(screen.getByLabelText(en["users.add.pw_make"])).toBeChecked();
  fillBasics();
  submit();
  expect(await screen.findByRole("heading", { name: "Temporary password" })).toBeInTheDocument();
  const sent = JSON.parse(posts(calls)[0]?.body ?? "{}") as Record<string, unknown>;
  expect(sent).toEqual({
    username: "bob",
    display_name: "Bob B",
    role: "member",
    project_ids: [PROJECT_ID],
  });
  expect("password" in sent).toBe(false);
  const box = screen.getByText(TEMP);
  expect(box).toHaveAttribute("dir", "ltr");
  expect(screen.getByText(/You will not see it again/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: en["pw.close"] })).not.toBeInTheDocument();
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  fireEvent.pointerDown(document.body);
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  expect(screen.getByText(TEMP)).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Copy" }));
  await waitFor(() => {
    expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();
  });
  expect(writeText).toHaveBeenCalledWith(TEMP);

  fireEvent.click(screen.getByRole("button", { name: "Done" }));
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  expect(document.body.textContent).not.toContain(TEMP);
  expect(window.location.href).not.toContain(TEMP);
  const cached = JSON.stringify([...queryClient.getQueryCache().getAll()].map((q) => q.state.data));
  expect(cached).not.toContain(TEMP);
  expect(
    JSON.stringify(
      queryClient
        .getMutationCache()
        .getAll()
        .map((m) => m.state),
    ),
  ).not.toContain(TEMP);
  expect(queryClient.getMutationCache().getAll()).toHaveLength(0);
  await waitFor(() => {
    expect(screen.getByText("bob")).toBeInTheDocument();
  });
});

test("add with a typed password: body has it, nothing is shown after", async () => {
  const { calls } = setup((call) => {
    if (call.method === "POST" && call.path === USERS) {
      return json({ user: user({ id: "u9", username: "bob" }), temporary_password: null }, 201);
    }
    if (call.path === USERS) return json([user()]);
    return undefined;
  });
  await openAdd();
  fillBasics();
  fireEvent.click(screen.getByLabelText(en["users.add.pw_type"]));
  fireEvent.change(screen.getByLabelText(en["users.add.pw_field"]), { target: { value: TYPED } });
  submit();
  expect(await screen.findByRole("heading", { name: "Temporary password" })).toBeInTheDocument();
  expect(JSON.parse(posts(calls)[0]?.body ?? "{}")).toMatchObject({ password: TYPED });
  expect(screen.getByText("They must change it at first sign-in.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Copy" })).not.toBeInTheDocument();
  expect(document.body.textContent).not.toContain(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Done" }));
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  expect(document.body.textContent).not.toContain(TYPED);
});

test("409 username_taken shows its line and keeps the dialog", async () => {
  setup((call) => {
    if (call.method === "POST") return err("username_taken", 409);
    return json([user()]);
  });
  await openAdd();
  fillBasics();
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent("This username is taken.");
  expect(screen.getByRole("dialog")).toBeInTheDocument();
});

test("409 admin_users_dev_mode says users cannot be added in dev mode", async () => {
  setup((call) => {
    if (call.method === "POST") return err("admin_users_dev_mode", 409);
    return json([user()]);
  });
  await openAdd();
  fillBasics();
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent("Users cannot be added in dev mode.");
});

test("422 password_policy shows the reason and clears the typed password", async () => {
  setup((call) => {
    if (call.method === "POST") {
      return err("password_policy", 422, { reason: "too_short" });
    }
    return json([user()]);
  });
  await openAdd();
  fillBasics();
  fireEvent.click(screen.getByLabelText(en["users.add.pw_type"]));
  fireEvent.change(screen.getByLabelText(en["users.add.pw_field"]), { target: { value: "short" } });
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["pw.policy.too_short"]);
  expect(screen.getByLabelText(en["users.add.pw_field"])).toHaveValue("");
});

test("bad input sends nothing", async () => {
  const { calls } = setup(() => json([user()]));
  await openAdd();
  fireEvent.change(screen.getByLabelText(en["users.add.username"]), { target: { value: "a b" } });
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["users.add.err.username"]);
  expect(posts(calls)).toHaveLength(0);
});

test("display name over 80 characters sends nothing; username must start with a letter or digit", async () => {
  const { calls } = setup(() => json([user()]));
  await openAdd();
  expect(screen.getByLabelText(en["users.add.display"])).toHaveAttribute("maxlength", "80");
  expect(screen.getByLabelText(en["users.add.username"])).toHaveAttribute("maxlength", "64");
  fireEvent.change(screen.getByLabelText(en["users.add.username"]), { target: { value: "bob" } });
  fireEvent.change(screen.getByLabelText(en["users.add.display"]), {
    target: { value: "x".repeat(81) },
  });
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["users.add.err.display"]);
  fireEvent.change(screen.getByLabelText(en["users.add.display"]), { target: { value: "ok" } });
  fireEvent.change(screen.getByLabelText(en["users.add.username"]), { target: { value: ".bob" } });
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["users.add.err.username"]);
  expect(posts(calls)).toHaveLength(0);
});

test("POST 403 admin_required shows the not-admin line", async () => {
  setup((call) => (call.method === "POST" ? err("admin_required", 403) : json([user()])));
  await openAdd();
  fillBasics();
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["users.not_admin"]);
});

test("contains_username policy uses the users line", async () => {
  setup((call) =>
    call.method === "POST"
      ? err("password_policy", 422, { reason: "contains_username" })
      : json([user()]),
  );
  await openAdd();
  fillBasics();
  fireEvent.click(screen.getByLabelText(en["users.add.pw_type"]));
  fireEvent.change(screen.getByLabelText(en["users.add.pw_field"]), { target: { value: "bob1" } });
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent("The password contains the username.");
});

test("clipboard failure tells the admin to copy by hand", async () => {
  writeText.mockImplementation(() => Promise.reject(new Error("denied")));
  setup((call) =>
    call.method === "POST"
      ? json({ user: user({ id: "u9", username: "bob" }), temporary_password: TEMP }, 201)
      : json([user()]),
  );
  await openAdd();
  fillBasics();
  submit();
  fireEvent.click(await screen.findByRole("button", { name: "Copy" }));
  expect(await screen.findByText("Select and copy it by hand.")).toBeInTheDocument();
  expect(screen.getByText(TEMP)).toBeInTheDocument();
});

test("Arabic plurals use the right form for 2 and 11", async () => {
  await i18n.changeLanguage("ar");
  setup(() =>
    json([
      user({ project_ids: ["a", "b"] }),
      user({
        id: "u2",
        username: "x",
        project_ids: Array.from({ length: 11 }, (_, i) => `p${String(i)}`),
      }),
    ]),
  );
  expect(await screen.findByText("مشروعان")).toBeInTheDocument();
  expect(screen.getByText("11 مشروعًا")).toBeInTheDocument();
});

test("a failing /auth/me explains why Add is off", async () => {
  const stub: typeof globalThis.fetch = (input, init) => {
    const url = new URL((input instanceof Request ? input : new Request(input, init)).url);
    return Promise.resolve(url.pathname === ME ? err("boom", 500) : json([user()]));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <UsersPage client={client} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(en["users.me_failed"])).toBeInTheDocument();
  expect(screen.getByRole("button", { name: en["users.add"] })).toBeDisabled();
});
