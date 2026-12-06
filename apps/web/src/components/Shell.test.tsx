import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";

import { beforeEach, expect, test } from "vitest";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import App from "../App.tsx";
import { createMemoryHistory } from "@tanstack/react-router";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

function renderShell(stub: typeof globalThis.fetch, path = "/documents") {
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: [path] })} />
    </QueryClientProvider>,
  );
}

const emptyCatalogue = {
  schema_version: 2,
  total: 0,
  entries: [],
  counts_by_status: {},
  counts_by_catalog_status: {},
  allowed_plugin_kinds: {},
};

const okFetch: typeof globalThis.fetch = (input, init) => {
  const req = input instanceof Request ? input : new Request(input, init);
  const body = req.url.includes("/catalogue/")
    ? emptyCatalogue
    : { status: "ok", version: "1.2.3" };
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
  );
};

test("planned sections are links, with no disabled nav items", async () => {
  renderShell(okFetch);
  const nav = await screen.findByRole("navigation", { name: "Sections" });
  expect(nav.querySelectorAll('[aria-disabled="true"]')).toHaveLength(0);
  expect(within(nav).queryAllByRole("button")).toHaveLength(0);
  expect(within(nav).getByRole("link", { name: "Experiments" })).toHaveAttribute(
    "href",
    "/experiments",
  );
  expect(within(nav).getByRole("link", { name: "Catalogue" })).toHaveAttribute(
    "href",
    "/catalogue",
  );
  expect(within(nav).getByRole("link", { name: "Scout" })).toHaveAttribute("href", "/scout");
  await screen.findByText("API ok v1.2.3");
});

test.each([
  ["/experiments", "experiments.title"],
  ["/catalogue", "catalogue.title"],
  ["/scout", "scout.title"],
])("%s renders its stub heading in English and Arabic", async (path, key) => {
  renderShell(okFetch, path);
  expect(
    await screen.findByRole("heading", { level: 1, name: en[key as keyof typeof en] }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(
    await screen.findByRole("heading", { level: 1, name: ar[key as keyof typeof ar] }),
  ).toBeInTheDocument();
});

test("shows the API version when /health is ok", async () => {
  renderShell(okFetch);
  expect(await screen.findByText("API ok v1.2.3")).toBeInTheDocument();
});

test("shows unreachable when fetch rejects", async () => {
  renderShell(() => Promise.reject(new TypeError("network down")));
  expect(await screen.findByText("API unreachable")).toBeInTheDocument();
  expect(screen.queryByText(/network down/)).not.toBeInTheDocument();
});

test("language switch sets rtl and Arabic nav labels", async () => {
  renderShell(okFetch);
  fireEvent.click(await screen.findByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findAllByText(ar["nav.documents"])).not.toHaveLength(0);
  await screen.findByText(/v1\.2\.3/);
});

test("shows unreachable on a 500 response", async () => {
  renderShell(() =>
    Promise.resolve(
      new Response(JSON.stringify({ detail: "boom" }), {
        status: 500,
        headers: { "content-type": "application/json" },
      }),
    ),
  );
  expect(await screen.findByText("API unreachable")).toBeInTheDocument();
  expect(screen.queryByText(/boom/)).not.toBeInTheDocument();
});
