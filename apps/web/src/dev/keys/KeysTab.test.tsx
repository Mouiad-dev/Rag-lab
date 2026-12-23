import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createApiClient } from "../../api/client.ts";
import { PageHeadingLevelContext } from "../../components/PageHeadingLevel.tsx";
import i18n from "../../i18n/index.ts";
import ar from "../../i18n/locales/ar.json";
import en from "../../i18n/locales/en.json";
import KeysTab from "./KeysTab.tsx";

const CREDS = "/api/v1/admin/credentials";
const CRED1 = `${CREDS}/c1`;
const TEST_MOON = "/api/v1/admin/provider-endpoints/moonshot/test";
const TEST_ANTH = "/api/v1/admin/provider-endpoints/anthropic/test";
const ME = "/api/v1/auth/me";
// Built at runtime: no key-shaped literal in the source.
const KEY = ["typed", "by", "the", "admin", "9876"].join("-");
const NEW_KEY = ["another", "typed", "value", "5432"].join("-");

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

function err(code: string, status: number) {
  return json({ error: { code, message: "m", request_id: "r", retryable: false } }, status);
}

function cred(over: Record<string, unknown> = {}) {
  return {
    id: "c1",
    endpoint_id: "anthropic",
    name: "Anthropic account",
    has_key: true,
    last4: "1234",
    last_test_status: "ok",
    last_tested_at: "2026-01-01T00:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
    created_by: "root",
    updated_at: "2026-01-01T00:00:00Z",
    updated_by: "root",
    ...over,
  };
}

function endpoint(over: Record<string, unknown>) {
  return {
    endpoint_id: "x",
    adapter: "openai_compat",
    credential: null,
    key_source: "missing",
    local: false,
    needs_key: true,
    origin: null,
    ...over,
  };
}

function view(over: { credential?: unknown; storeEnabled?: boolean } = {}) {
  return {
    store_enabled: over.storeEnabled ?? true,
    endpoints: [
      endpoint({
        endpoint_id: "ollama",
        adapter: "ollama",
        key_source: "not_required",
        local: true,
        needs_key: false,
      }),
      endpoint({
        endpoint_id: "anthropic",
        adapter: "anthropic",
        key_source: "store",
        credential: over.credential === undefined ? cred() : over.credential,
      }),
      endpoint({ endpoint_id: "moonshot", adapter: "openai_compat", key_source: "env" }),
      endpoint({ endpoint_id: "openrouter", adapter: "openai_compat", key_source: "missing" }),
    ],
  };
}

const okTest = (status = "ok") =>
  json({ key_source: "body", status, tested_at: "2026-01-02T00:00:00Z" });

function setup(handler: Handler, roles: string[] = ["admin"]) {
  const calls: Call[] = [];
  const stub: typeof globalThis.fetch = async (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    const call: Call = {
      method: req.method,
      path: url.pathname,
      body: req.method === "GET" ? "" : await req.text(),
    };
    calls.push(call);
    if (call.path === ME) {
      return json({
        actor_id: "root",
        mode: "token",
        project_ids: ["p"],
        roles,
        tenant_id: "t",
        display_name: null,
        must_change_password: false,
      });
    }
    return handler(call) ?? err("unhandled", 500);
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <KeysTab client={client} />
    </QueryClientProvider>,
  );
  return { calls };
}

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
});

async function openMenu(name: string) {
  const button = await screen.findByRole("button", {
    name: i18n.t("keys.menu.label", { name }),
  });
  fireEvent.keyDown(button, { key: "Enter" });
  await screen.findByRole("menu");
}

const pick = (name: string) => {
  fireEvent.click(screen.getByRole("menuitem", { name }));
};

async function openAddForm() {
  const add = await screen.findByRole("button", { name: en["keys.add"] });
  await waitFor(() => {
    expect(add).toBeEnabled();
  });
  fireEvent.click(add);
  await screen.findByRole("dialog");
  fireEvent.click(screen.getByRole("button", { name: /moonshot/ }));
  return screen.findByLabelText(en["keys.form.key"]);
}

test("rows show name, adapter, key source, last4 and a status word; list has no key text", async () => {
  setup((c) => (c.method === "GET" && c.path === CREDS ? json(view()) : undefined));
  expect(await screen.findByText("Anthropic account")).toBeInTheDocument();
  expect(screen.getByText("ollama - No key needed")).toBeInTheDocument();
  expect(screen.getByText("anthropic - Saved here - ends in 1234")).toBeInTheDocument();
  expect(screen.getByText("openai_compat - From server settings")).toBeInTheDocument();
  expect(screen.getByText("openai_compat - Missing")).toBeInTheDocument();
  expect(screen.getByText("Connected")).toBeInTheDocument();
  expect(screen.getAllByText("Not tested")).toHaveLength(3);
  expect(screen.getByRole("heading", { name: en["keys.title"], level: 1 })).toBeInTheDocument();
});

test("status words for each test result", async () => {
  const base = view();
  const withStatus = (s: string | null) => ({
    ...base,
    endpoints: [
      endpoint({
        endpoint_id: "anthropic",
        adapter: "anthropic",
        key_source: "store",
        credential: cred({ last_test_status: s }),
      }),
    ],
  });
  for (const [status, word] of [
    ["auth_failed", "Key wrong"],
    ["unreachable", "Can't reach"],
    ["failed", "Failed"],
    [null, "Not tested"],
  ] as const) {
    const { unmount } = renderWith(withStatus(status));
    expect(await screen.findByText(word)).toBeInTheDocument();
    unmount();
  }
});

function renderWith(body: unknown) {
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const path = new URL(req.url).pathname;
    if (path === ME) {
      return Promise.resolve(
        json({
          actor_id: "root",
          mode: "token",
          project_ids: ["p"],
          roles: ["admin"],
          tenant_id: "t",
          display_name: null,
          must_change_password: false,
        }),
      );
    }
    return Promise.resolve(json(body));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <KeysTab client={client} />
    </QueryClientProvider>,
  );
}

test("heading is h2 inside the For dev page", async () => {
  const stub: typeof globalThis.fetch = () => Promise.resolve(json(view()));
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PageHeadingLevelContext.Provider value={2}>
        <KeysTab client={client} />
      </PageHeadingLevelContext.Provider>
    </QueryClientProvider>,
  );
  expect(await screen.findByRole("heading", { name: en["keys.title"], level: 2 })).toBeVisible();
});

test("store off disables Add and shows the hint", async () => {
  setup((c) => (c.path === CREDS ? json(view({ storeEnabled: false })) : undefined));
  expect(await screen.findByText(en["keys.store_off"])).toBeInTheDocument();
  expect(screen.getByRole("button", { name: en["keys.add"] })).toBeDisabled();
});

test("add: only keyless endpoints, no Base URL, test then save sends the key once, DOM is clean", async () => {
  let saved = false;
  const { calls } = setup((c) => {
    if (c.method === "GET" && c.path === CREDS) return json(view());
    if (c.method === "POST" && c.path === TEST_MOON) return okTest();
    if (c.method === "POST" && c.path === CREDS) {
      saved = true;
      return json(cred({ id: "c2", endpoint_id: "moonshot", name: "Moon" }), 201);
    }
    return undefined;
  });
  await screen.findByText("Anthropic account");
  const add = screen.getByRole("button", { name: en["keys.add"] });
  await waitFor(() => {
    expect(add).toBeEnabled();
  });
  fireEvent.click(add);
  const dialog = await screen.findByRole("dialog");
  expect(screen.getByText(en["keys.add.more"])).toBeInTheDocument();
  // Only endpoints that need a key and have none saved.
  expect(screen.queryByRole("button", { name: /ollama/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /anthropic/ })).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(en["keys.add.which"]), { target: { value: "router" } });
  expect(screen.queryByRole("button", { name: /moonshot/ })).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(en["keys.add.which"]), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: /moonshot/ }));
  const keyInput = await screen.findByLabelText(en["keys.form.key"]);
  expect(keyInput).toHaveAttribute("type", "password");
  expect(keyInput).toHaveAttribute("autocomplete", "off");
  expect(screen.queryByLabelText(/base url/i)).not.toBeInTheDocument();
  expect(dialog.querySelectorAll("input")).toHaveLength(2);
  fireEvent.change(screen.getByLabelText(en["keys.form.name"]), { target: { value: "Moon" } });
  fireEvent.change(keyInput, { target: { value: KEY } });
  fireEvent.click(screen.getByRole("button", { name: en["keys.form.test"] }));
  expect(await screen.findByText(en["keys.test.success"])).toBeInTheDocument();
  expect(calls.filter((c) => c.path === TEST_MOON)[0]?.body).toContain(KEY);
  fireEvent.click(screen.getByRole("button", { name: en["keys.form.save"] }));
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  const posts = calls.filter((c) => c.method === "POST" && c.path === CREDS);
  expect(posts).toHaveLength(1);
  expect(JSON.parse(posts[0]?.body ?? "{}")).toEqual({
    endpoint_id: "moonshot",
    name: "Moon",
    api_key: KEY,
  });
  expect(saved).toBe(true);
  expect(screen.queryByDisplayValue(KEY)).not.toBeInTheDocument();
  expect(document.body.innerHTML).not.toContain(KEY);
  expect(window.localStorage.length).toBe(0);
  expect(window.sessionStorage.length).toBe(0);
  expect(calls.some((c) => c.path.includes(KEY) || c.body === KEY)).toBe(false);
});

test("add: a wrong key shows a plain message per result and per error code", async () => {
  let answer = () => okTest("auth_failed");
  setup((c) => {
    if (c.path === CREDS) return json(view());
    if (c.path === TEST_MOON) return answer();
    return undefined;
  });
  const keyInput = await openAddForm();
  fireEvent.change(keyInput, { target: { value: KEY } });
  fireEvent.click(screen.getByRole("button", { name: en["keys.form.test"] }));
  expect(await screen.findByText(en["keys.test.auth_failed"])).toBeInTheDocument();
  expect(screen.queryByText(en["keys.test.success"])).not.toBeInTheDocument();
  answer = () => err("key_store_disabled", 503);
  fireEvent.click(screen.getByRole("button", { name: en["keys.form.test"] }));
  expect(await screen.findByText(en["keys.err.store_off"])).toBeInTheDocument();
  expect(document.body.textContent).not.toContain(KEY);
});

test("rename sends PATCH with the name only", async () => {
  const { calls } = setup((c) => {
    if (c.path === CREDS) return json(view());
    if (c.method === "PATCH" && c.path === CRED1) return json(cred({ name: "Work key" }));
    return undefined;
  });
  await openMenu("Anthropic account");
  pick(en["keys.menu.rename"]);
  const input = await screen.findByLabelText(en["keys.form.name"]);
  fireEvent.change(input, { target: { value: "Work key" } });
  fireEvent.click(screen.getByRole("button", { name: en["keys.form.save"] }));
  await waitFor(() => {
    expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(1);
  });
  expect(JSON.parse(calls.find((c) => c.method === "PATCH")?.body ?? "{}")).toEqual({
    name: "Work key",
  });
});

test("replace key sends PATCH with the key, then the row shows Not tested", async () => {
  let replaced = false;
  const { calls } = setup((c) => {
    if (c.method === "GET" && c.path === CREDS) {
      return json(view({ credential: cred(replaced ? { last_test_status: null } : {}) }));
    }
    if (c.method === "PATCH" && c.path === CRED1) {
      replaced = true;
      return json(cred({ last_test_status: null }));
    }
    return undefined;
  });
  expect(await screen.findByText("Connected")).toBeInTheDocument();
  await openMenu("Anthropic account");
  pick(en["keys.menu.replace"]);
  const input = await screen.findByLabelText(en["keys.form.key"]);
  expect(input).toHaveAttribute("type", "password");
  fireEvent.change(input, { target: { value: NEW_KEY } });
  fireEvent.click(screen.getByRole("button", { name: en["keys.form.save"] }));
  await waitFor(() => {
    expect(screen.queryByText("Connected")).not.toBeInTheDocument();
  });
  expect(JSON.parse(calls.find((c) => c.method === "PATCH")?.body ?? "{}")).toEqual({
    api_key: NEW_KEY,
  });
  expect(document.body.innerHTML).not.toContain(NEW_KEY);
  expect(screen.getAllByText("Not tested")).toHaveLength(4);
});

test("row Test calls the test route without a key and shows the result", async () => {
  const { calls } = setup((c) => {
    if (c.path === CREDS) return json(view({ credential: cred({ last_test_status: null }) }));
    if (c.path === TEST_ANTH) return okTest("unreachable");
    return undefined;
  });
  await openMenu("Anthropic account");
  pick(en["keys.menu.test"]);
  expect(await screen.findByText("Can't reach")).toBeInTheDocument();
  expect(calls.find((c) => c.path === TEST_ANTH)?.body).toBe("");
});

test("delete needs a confirm", async () => {
  const { calls } = setup((c) => {
    if (c.path === CREDS) return json(view());
    if (c.method === "DELETE" && c.path === CRED1) return new Response(null, { status: 204 });
    return undefined;
  });
  await openMenu("Anthropic account");
  pick(en["keys.menu.delete"]);
  await screen.findByRole("dialog");
  expect(calls.some((c) => c.method === "DELETE")).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: en["keys.delete.confirm"] }));
  await waitFor(() => {
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
  });
});

test("non-admin sees a note and makes no keys request", async () => {
  const { calls } = setup(() => json(view()), ["member"]);
  expect(await screen.findByText(en["keys.not_admin"])).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: en["keys.title"] })).toBeInTheDocument();
  await new Promise((r) => setTimeout(r, 30));
  expect(calls.filter((c) => c.path !== ME)).toHaveLength(0);
  expect(screen.queryByRole("button", { name: en["keys.add"] })).not.toBeInTheDocument();
});

test("Arabic: right to left and Arabic title", async () => {
  await i18n.changeLanguage("ar");
  setup((c) => (c.path === CREDS ? json(view()) : undefined));
  expect(await screen.findByRole("heading", { name: ar["keys.title"] })).toBeInTheDocument();
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByText(ar["keys.status.ok"])).toBeInTheDocument();
});

test("row Test with no key found says so and keeps Not tested", async () => {
  setup((c) => {
    if (c.path === CREDS) return json(view({ credential: cred({ last_test_status: null }) }));
    if (c.path === TEST_ANTH) {
      return json({ key_source: "none", status: "failed", tested_at: "2026-01-02T00:00:00Z" });
    }
    return undefined;
  });
  await openMenu("Anthropic account");
  pick(en["keys.menu.test"]);
  expect(await screen.findByText(en["keys.test.via_none"])).toBeInTheDocument();
  expect(screen.queryByText("Failed")).not.toBeInTheDocument();
});

test("row Test says which key was tested", async () => {
  setup((c) => {
    if (c.path === CREDS) return json(view());
    if (c.path === TEST_ANTH) return json({ key_source: "env", status: "ok", tested_at: "t" });
    return undefined;
  });
  await openMenu("Anthropic account");
  pick(en["keys.menu.test"]);
  expect(await screen.findByText(en["keys.test.via_env"])).toBeInTheDocument();
});

test("after Replace key the pill follows the returned credential even if the list is stale", async () => {
  setup((c) => {
    if (c.method === "GET" && c.path === CREDS) return json(view());
    if (c.method === "PATCH" && c.path === CRED1) return json(cred({ last_test_status: null }));
    return undefined;
  });
  expect(await screen.findByText("Connected")).toBeInTheDocument();
  await openMenu("Anthropic account");
  pick(en["keys.menu.replace"]);
  fireEvent.change(await screen.findByLabelText(en["keys.form.key"]), {
    target: { value: NEW_KEY },
  });
  fireEvent.click(screen.getByRole("button", { name: en["keys.form.save"] }));
  await waitFor(() => {
    expect(screen.queryByText("Connected")).not.toBeInTheDocument();
  });
  expect(screen.getAllByText("Not tested")).toHaveLength(4);
});

test("a tested result does not outlive a delete", async () => {
  let deleted = false;
  setup((c) => {
    if (c.method === "GET" && c.path === CREDS) {
      return json(
        deleted
          ? view({ credential: null })
          : view({ credential: cred({ last_test_status: null }) }),
      );
    }
    if (c.path === TEST_ANTH) return okTest();
    if (c.method === "DELETE" && c.path === CRED1) {
      deleted = true;
      return new Response(null, { status: 204 });
    }
    return undefined;
  });
  await openMenu("Anthropic account");
  pick(en["keys.menu.test"]);
  expect(await screen.findByText("Connected")).toBeInTheDocument();
  await openMenu("Anthropic account");
  pick(en["keys.menu.delete"]);
  fireEvent.click(await screen.findByRole("button", { name: en["keys.delete.confirm"] }));
  await waitFor(() => {
    expect(screen.queryByText("Connected")).not.toBeInTheDocument();
  });
});
