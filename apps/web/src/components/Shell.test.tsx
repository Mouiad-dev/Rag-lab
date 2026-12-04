import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";

import { beforeEach, expect, test } from "vitest";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import App from "../App.tsx";
import { createMemoryHistory } from "@tanstack/react-router";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

function renderShell(stub: typeof globalThis.fetch) {
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: ["/documents"] })} />
    </QueryClientProvider>,
  );
}

const okFetch: typeof globalThis.fetch = () =>
  Promise.resolve(
    new Response(JSON.stringify({ status: "ok", version: "1.2.3" }), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
  );

test("three nav items are disabled placeholders", async () => {
  renderShell(okFetch);
  const nav = await screen.findByRole("navigation", { name: "Sections" });
  const items = within(nav).getAllByRole("button");
  expect(items).toHaveLength(3);
  for (const item of items) {
    expect(item).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(item);
  }
  expect(items[0]).toHaveTextContent(/^Experiments ?planned \(P9\.5\)$/);
  expect(items[2]).toHaveTextContent(/^Scout ?planned \(P9\.5\)$/);
  await screen.findByText("API ok v1.2.3");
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
