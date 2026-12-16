import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import { clearToken, setToken } from "../api/token.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

beforeEach(async () => {
  clearToken();
  window.localStorage.clear();
  document.documentElement.classList.remove("dark");
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

function json(body: unknown) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
  );
}

const MEMBER = { actor_id: "alice", mode: "token", project_ids: [PROJECT_ID], roles: ["member"] };
const ADMIN = { actor_id: "root", mode: "token", project_ids: [PROJECT_ID], roles: ["admin"] };

function makeFetch(
  me: unknown = { mode: "auth", project_ids: [PROJECT_ID] },
): typeof globalThis.fetch {
  return (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    if (req.url.includes("/auth/me")) return json(me);
    if (req.url.includes("/index-versions")) return json([]);
    if (req.url.includes("/catalogue/")) {
      return json({
        schema_version: 2,
        total: 0,
        entries: [],
        counts_by_status: {},
        counts_by_catalog_status: {},
        allowed_plugin_kinds: {},
      });
    }
    return json({ status: "ok", version: "1.2.3" });
  };
}

function renderApp(path = "/", me?: unknown) {
  const client = createApiClient({ baseUrl: "http://localhost", fetch: makeFetch(me) });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: [path] })} />
    </QueryClientProvider>,
  );
}

const PILLS: [string, string][] = [
  ["/", "Ask"],
  ["/files", "Files"],
  ["/cost", "Cost"],
  ["/history", "History"],
  ["/accuracy", "Accuracy"],
  ["/controls", "Controls"],
];

const OLD_ROUTES: [string, string][] = [
  ["/dev/overview", "Overview"],
  ["/documents", "Documents"],
  ["/chunking", "Chunking"],
  ["/pipelines", "Pipelines and indexes"],
  ["/retrieval", "Retrieval"],
  ["/assistant", "Assistant"],
  ["/experiments", "Experiments"],
  ["/tasks", "Tasks"],
  ["/catalogue", "Catalogue"],
  ["/scout", "Scout"],
  ["/settings", "Settings"],
];

test("the Pages nav has the 6 Calm links, For dev links to /dev, no sidebar", async () => {
  renderApp("/files");
  const nav = await screen.findByRole("navigation", { name: "Pages" });
  const links = within(nav).getAllByRole("link");
  expect(links).toHaveLength(6);
  PILLS.forEach(([href, name], i) => {
    expect(links[i]).toHaveAccessibleName(name);
    expect(links[i]).toHaveAttribute("href", href);
  });
  expect(screen.getByRole("link", { name: "For dev" })).toHaveAttribute("href", "/dev");
  expect(screen.queryByRole("navigation", { name: en["nav.label"] })).toBeNull();
  expect(screen.queryByRole("button", { name: "Menu" })).toBeNull();
});

test("the active pill has aria-current and the others do not", async () => {
  renderApp("/cost");
  const nav = await screen.findByRole("navigation", { name: "Pages" });
  await waitFor(() => {
    expect(within(nav).getByRole("link", { name: "Cost" })).toHaveAttribute("aria-current", "page");
  });
  expect(within(nav).getByRole("link", { name: "Ask" })).not.toHaveAttribute("aria-current");
  const current = within(nav)
    .getAllByRole("link")
    .filter((l) => l.hasAttribute("aria-current"));
  expect(current).toHaveLength(1);
});

test("Ask is active on /", async () => {
  renderApp("/");
  const nav = await screen.findByRole("navigation", { name: "Pages" });
  await waitFor(() => {
    expect(within(nav).getByRole("link", { name: "Ask" })).toHaveAttribute("aria-current", "page");
  });
});

test.each([
  ["/files", "nav.files"],
  ["/cost", "nav.cost"],
  ["/history", "nav.history"],
  ["/accuracy", "nav.accuracy"],
  ["/controls", "nav.controls"],
  ["/inbox", "nav.inbox"],
  ["/dev", "nav.dev"],
] as const)("%s renders its h1 in English and Arabic (rtl)", async (path, key) => {
  renderApp(path);
  expect(await screen.findByRole("heading", { level: 1, name: en[key] })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByRole("heading", { level: 1, name: ar[key] })).toBeInTheDocument();
});

test("a stub shows the plain line and the lab link", async () => {
  renderApp("/files");
  expect(await screen.findByText(en["stub.soon"])).toBeInTheDocument();
  expect(screen.getByRole("link", { name: en["stub.lab"] })).toHaveAttribute("href", "/documents");
});

test("/dev links reach all 11 old routes", async () => {
  renderApp("/dev");
  await screen.findByRole("heading", { level: 1, name: "For dev" });
  const main = screen.getByRole("main");
  for (const [href, name] of OLD_ROUTES) {
    expect(within(main).getByRole("link", { name })).toHaveAttribute("href", href);
  }
  expect(within(main).getAllByRole("link")).toHaveLength(11);
});

test("/documents and /catalogue still render inside the Shell", async () => {
  for (const [path, key] of [
    ["/documents", "documents.title"],
    ["/catalogue", "catalogue.title"],
  ] as const) {
    const view = renderApp(path);
    expect(await screen.findByRole("heading", { level: 1, name: en[key] })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Pages" })).toBeInTheDocument();
    view.unmount();
  }
});

test("Arabic top bar shows the Arabic pill names and the Latin brand", async () => {
  renderApp("/");
  fireEvent.click(await screen.findByRole("button", { name: /Switch language/ }));
  const nav = await screen.findByRole("navigation", { name: ar["nav.pages"] });
  expect(within(nav).getByRole("link", { name: ar["nav.ask"] })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: ar["nav.dev"] })).toBeInTheDocument();
  expect(screen.getByText("Rag-lab")).toBeInTheDocument();
});

const fakeToken = () => `ragf_${"e".repeat(8)}_${"F".repeat(43)}`;

test("an admin sees Users and Inbox in the account menu, plus Sign out", async () => {
  setToken(fakeToken());
  renderApp("/", ADMIN);
  const trigger = await screen.findByRole("button", { name: /^Account menu/ });
  await waitFor(() => {
    expect(trigger).toHaveTextContent("root");
  });
  fireEvent.keyDown(trigger, { key: "Enter" });
  expect(await screen.findByRole("menuitem", { name: "Users" })).toHaveAttribute("href", "/users");
  expect(screen.getByRole("menuitem", { name: "Inbox" })).toHaveAttribute("href", "/inbox");
  expect(screen.getByRole("menuitem", { name: "Sign out" })).toBeInTheDocument();
  expect(screen.getByText("Admin")).toBeInTheDocument();
});

test("a member does not see Users or Inbox but can sign out", async () => {
  setToken(fakeToken());
  renderApp("/", MEMBER);
  const trigger = await screen.findByRole("button", { name: /^Account menu/ });
  await waitFor(() => {
    expect(trigger).toHaveTextContent("alice");
  });
  fireEvent.keyDown(trigger, { key: "Enter" });
  expect(await screen.findByRole("menuitem", { name: "Sign out" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Users" })).toBeNull();
  expect(screen.queryByRole("menuitem", { name: "Inbox" })).toBeNull();
});

test("without a token and not in dev mode there is a Sign in pill, no account menu", async () => {
  renderApp("/");
  expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Account menu/ })).toBeNull();
});

test("dev mode shows the Dev mode badge inside the account menu", async () => {
  renderApp("/", { actor_id: "dev", mode: "dev", project_ids: [PROJECT_ID], roles: ["admin"] });
  expect(await screen.findByText(en["auth.dev_banner"])).toBeInTheDocument();
  fireEvent.keyDown(await screen.findByRole("button", { name: /^Account menu/ }), { key: "Enter" });
  expect(await screen.findByText("Dev mode")).toBeInTheDocument();
});

test("theme toggle adds and removes .dark and persists", async () => {
  renderApp();
  const trigger = await screen.findByRole("button", { name: "Theme" });
  fireEvent.keyDown(trigger, { key: "Enter" });
  fireEvent.click(await screen.findByRole("menuitemradio", { name: "Dark" }));
  expect(document.documentElement).toHaveClass("dark");
  expect(window.localStorage.getItem("ragf.theme")).toBe("dark");
  fireEvent.keyDown(screen.getByRole("button", { name: "Theme" }), { key: "Enter" });
  fireEvent.click(await screen.findByRole("menuitemradio", { name: "Light" }));
  expect(document.documentElement).not.toHaveClass("dark");
  expect(window.localStorage.getItem("ragf.theme")).toBe("light");
});

test("mode toggle on /dev keeps its name, flips aria-pressed and persists", async () => {
  renderApp("/dev");
  const button = await screen.findByRole("button", { name: "Expert mode" });
  expect(button).toHaveAttribute("aria-pressed", "false");
  fireEvent.click(button);
  const after = screen.getByRole("button", { name: "Expert mode" });
  expect(after).toHaveAttribute("aria-pressed", "true");
  expect(window.localStorage.getItem("ragf.mode")).toBe("expert");
  fireEvent.click(after);
  expect(screen.getByRole("button", { name: "Expert mode" })).toHaveAttribute(
    "aria-pressed",
    "false",
  );
  expect(window.localStorage.getItem("ragf.mode")).toBe("beginner");
});

test("skip link moves focus to main", async () => {
  renderApp();
  const skip = await screen.findByRole("link", { name: "Skip to content" });
  fireEvent.click(skip);
  expect(screen.getByRole("main")).toHaveFocus();
});
