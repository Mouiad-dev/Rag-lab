import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

beforeEach(async () => {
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

function makeFetch(me: unknown = { mode: "auth", project_ids: [] }): typeof globalThis.fetch {
  return (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    if (req.url.includes("/auth/me")) return json(me);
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

function renderApp(path = "/documents", me?: unknown) {
  const client = createApiClient({ baseUrl: "http://localhost", fetch: makeFetch(me) });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: [path] })} />
    </QueryClientProvider>,
  );
}

const LINKS = [
  "Overview",
  "Documents",
  "Chunking",
  "Pipelines and indexes",
  "Retrieval",
  "Assistant",
  "Experiments",
  "Tasks",
  "Catalogue",
  "Scout",
  "Settings",
];

test("sidebar has headed groups and all 11 links", async () => {
  renderApp();
  const nav = await screen.findByRole("navigation", { name: en["nav.label"] });
  expect(within(nav).getAllByRole("heading", { level: 2 })).toHaveLength(9);
  expect(within(nav).getAllByRole("list")).toHaveLength(9);
  for (const name of LINKS) {
    expect(within(nav).getByRole("link", { name })).toBeInTheDocument();
  }
  expect(within(nav).getAllByRole("link")).toHaveLength(11);
});

test("pipeline groups show their step range, Learn shows none", async () => {
  renderApp();
  const nav = await screen.findByRole("navigation", { name: en["nav.label"] });
  const heading = (name: string) =>
    within(nav)
      .getAllByRole("heading", { level: 2 })
      .find((h) => h.textContent.startsWith(name));
  expect(heading("Ingest")).toHaveTextContent("1-4");
  expect(heading("Generate")).toHaveTextContent("9-11");
  expect(heading("Learn")?.textContent).toBe("Learn");
});

test("the active link has aria-current", async () => {
  renderApp("/catalogue");
  const nav = await screen.findByRole("navigation", { name: en["nav.label"] });
  await waitFor(() => {
    expect(within(nav).getByRole("link", { name: "Catalogue" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });
  expect(within(nav).getByRole("link", { name: "Scout" })).not.toHaveAttribute("aria-current");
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

test("mode toggle keeps its name, flips aria-pressed and persists", async () => {
  renderApp();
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

test("Arabic sets rtl and translates group names", async () => {
  renderApp();
  fireEvent.click(await screen.findByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  const nav = await screen.findByRole("navigation", { name: ar["nav.label"] });
  expect(within(nav).getByRole("heading", { name: new RegExp(ar["nav.group.ingest"]) })).toBe(
    within(nav).getAllByRole("heading", { level: 2 })[0],
  );
  expect(within(nav).getByRole("link", { name: ar["nav.pipelines"] })).toBeInTheDocument();
});

test("skip link moves focus to main", async () => {
  renderApp();
  const skip = await screen.findByRole("link", { name: "Skip to content" });
  fireEvent.click(skip);
  expect(screen.getByRole("main")).toHaveFocus();
});

test("menu button opens the nav sheet and Escape closes it", async () => {
  renderApp();
  const menu = await screen.findByRole("button", { name: "Menu" });
  expect(menu).toHaveAttribute("aria-expanded", "false");
  menu.focus();
  fireEvent.click(menu);
  const dialog = await screen.findByRole("dialog");
  expect(menu).toHaveAttribute("aria-expanded", "true");
  expect(within(dialog).getByRole("navigation", { name: en["nav.label"] })).toBeInTheDocument();
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

test("dev-mode badge is shown when me.mode is dev", async () => {
  renderApp("/documents", { mode: "dev", project_ids: [] });
  expect(await screen.findByText("Dev mode")).toBeInTheDocument();
  expect(await screen.findByText(en["auth.dev_banner"])).toBeInTheDocument();
});

test("signed-out badge is shown without a token", async () => {
  renderApp();
  expect(await screen.findByText("Signed out")).toBeInTheDocument();
});
