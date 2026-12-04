import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, within } from "@testing-library/react";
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

const caps = { local: true, streaming: null, vision: false, context_window: 8192 };

function body(status = "loaded", extra: Record<string, unknown> = {}) {
  return {
    api_models: [
      {
        id: "chat-local",
        kind: "chat",
        provider: "ollama",
        model: "llama-x",
        local: true,
        capabilities: caps,
        origin: "http://localhost:11434",
        key_status: "not_required",
        used_by: [],
        ...extra,
      },
    ],
    key_status_scope: "api_process",
    providers_file: {
      status,
      note: "",
      used_by: [],
      profiles: [{ id: "p1", kind: "chat", provider: "cloud", model: "big-1", capabilities: caps }],
      stages: { answer: "p1" },
      endpoints: [
        {
          id: "ep-a",
          adapter: "openai_compat",
          local: false,
          origin: "https://example.test",
          api_key_env: "EP_A_KEY",
          key_status: "present",
          ...extra,
        },
        {
          id: "ep-b",
          adapter: "openai_compat",
          local: false,
          origin: null,
          api_key_env: "EP_B_KEY",
          key_status: "missing",
        },
        {
          id: "ep-c",
          adapter: "ollama",
          local: true,
          origin: null,
          api_key_env: null,
          key_status: "not_required",
        },
      ],
    },
  };
}

function setup(handler: () => Response) {
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    if (new URL(req.url).pathname === "/health") {
      return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    }
    return Promise.resolve(handler());
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: ["/settings"] })} />
    </QueryClientProvider>,
  );
}

test("renders models and endpoints with all three key statuses", async () => {
  setup(() => json(body()));
  const models = await screen.findByRole("table", { name: en["settings.models.caption"] });
  expect(within(models).getByText("chat-local")).toBeInTheDocument();
  expect(within(models).getByText("llama-x")).toBeInTheDocument();
  const endpoints = screen.getByRole("table", { name: en["settings.endpoints.caption"] });
  expect(within(endpoints).getByText("EP_A_KEY")).toBeInTheDocument();
  expect(within(endpoints).getByText(en["settings.key.present"])).toBeInTheDocument();
  expect(within(endpoints).getByText(en["settings.key.missing"])).toBeInTheDocument();
  expect(within(endpoints).getByText(en["settings.key.not_required"])).toBeInTheDocument();
  expect(screen.getByText("answer")).toBeInTheDocument();
  expect(
    screen.getAllByText(new RegExp(`streaming: ${en["settings.cap.undeclared"]}`)),
  ).not.toHaveLength(0);
});

test("unknown extra fields such as api_key are never rendered", async () => {
  setup(() => json(body("loaded", { api_key: "sk-SENTINEL" })));
  await screen.findByRole("table", { name: en["settings.models.caption"] });
  expect(document.body.textContent).not.toContain("sk-SENTINEL");
});

test("the page has no inputs or textareas", async () => {
  setup(() => json(body()));
  await screen.findByRole("table", { name: en["settings.models.caption"] });
  expect(document.querySelectorAll("input, textarea, select")).toHaveLength(0);
});

test("invalid and unset statuses show localized text", async () => {
  const first = setup(() => json(body("invalid")));
  expect(
    await screen.findByText(en["settings.file.status.invalid"], { exact: false }),
  ).toBeInTheDocument();
  first.unmount();
  setup(() => json(body("unset")));
  expect(
    await screen.findByText(en["settings.file.status.unset"], { exact: false }),
  ).toBeInTheDocument();
});

test("shows the API-process scope note and the server-environment note", async () => {
  setup(() => json(body()));
  expect(await screen.findByText(en["settings.scope.api_process"])).toBeInTheDocument();
  expect(screen.getByText(en["settings.keys.note"])).toBeInTheDocument();
});

test("an API error shows the error state, not an empty table", async () => {
  setup(() => json({ detail: "secret stack trace" }, 500));
  expect(await screen.findByText(en["error.load"])).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
  expect(screen.queryByText(/secret stack trace/)).not.toBeInTheDocument();
});

test("Arabic flips dir and shows Arabic labels", async () => {
  setup(() => json(body()));
  await screen.findByRole("table", { name: en["settings.models.caption"] });
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByRole("heading", { name: ar["settings.title"] })).toBeInTheDocument();
  expect(screen.getByText(ar["settings.scope.api_process"])).toBeInTheDocument();
  expect(screen.getByText(ar["settings.key.missing"])).toBeInTheDocument();
});
