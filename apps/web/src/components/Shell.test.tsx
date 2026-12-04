import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";

import { beforeEach, expect, test } from "vitest";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import Shell from "./Shell.tsx";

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
      <Shell client={client} />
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

test("all ten nav items are disabled placeholders", async () => {
  renderShell(okFetch);
  const nav = screen.getByRole("navigation", { name: "Sections" });
  const items = within(nav).getAllByRole("button");
  expect(items).toHaveLength(10);
  for (const item of items) {
    expect(item).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(item);
  }
  expect(items[0]).toHaveTextContent(/^Documents ?planned \(P9\.2\)$/);
  expect(items[9]).toHaveTextContent(/^Scout ?planned \(P9\.5\)$/);
  expect(document.querySelectorAll("[aria-current]")).toHaveLength(0);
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
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByText(ar["nav.documents"])).toBeInTheDocument();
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
