import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import { CatalogueView } from "./CataloguePage.tsx";

type Data = components["schemas"]["CatalogueView"];
type Entry = components["schemas"]["CatalogueEntryView"];

// The catalogue is read as raw text so the test needs no Node typings.
const catalogueRaw = import.meta.glob("../../../../config/techniques.json", {
  query: "?raw",
  import: "default",
  eager: true,
});

function realEntries(): Entry[] {
  const raw = Object.values(catalogueRaw)[0] as string;
  return (JSON.parse(raw) as { techniques: Entry[] }).techniques;
}

function viewOf(entries: Entry[]): Data {
  const count = (key: "status" | "catalog_status") => {
    const out: Record<string, number> = {};
    for (const e of entries) out[e[key]] = (out[e[key]] ?? 0) + 1;
    return out;
  };
  return {
    schema_version: 2,
    total: entries.length,
    entries,
    counts_by_status: count("status"),
    counts_by_catalog_status: count("catalog_status"),
    allowed_plugin_kinds: {},
  };
}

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

function setup(handler: () => Promise<Response> | Response, path = "/catalogue") {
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
      <App client={client} history={createMemoryHistory({ initialEntries: [path] })} />
    </QueryClientProvider>,
  );
}

function bodyRows() {
  const table = screen.getByRole("table");
  return within(table).getAllByRole("row").slice(1);
}

test("table has one row per real catalogue entry and shows every id", () => {
  const entries = realEntries();
  expect(entries.length).toBeGreaterThanOrEqual(72);
  render(<CatalogueView data={viewOf(entries)} />);
  expect(bodyRows()).toHaveLength(entries.length);
  const table = screen.getByRole("table");
  for (const e of entries) {
    expect(within(table).getByRole("button", { name: e.id })).toBeInTheDocument();
  }
  expect(screen.getByText(`Showing ${entries.length} of ${entries.length}`)).toBeInTheDocument();
  expect(screen.getByText(en["catalogue.honesty"])).toBeInTheDocument();
});

test("filters by status, search and impossible combinations", () => {
  const entries = realEntries();
  const planned = entries.filter((e) => e.status === "planned");
  render(<CatalogueView data={viewOf(entries)} />);
  fireEvent.change(screen.getByLabelText(new RegExp(en["catalogue.filter.status"])), {
    target: { value: "planned" },
  });
  expect(bodyRows()).toHaveLength(planned.length);
  for (const row of bodyRows()) {
    expect(within(row).getAllByText("planned").length).toBeGreaterThan(0);
  }
  fireEvent.click(screen.getByRole("button", { name: en["catalogue.filter.clear"] }));
  expect(bodyRows()).toHaveLength(entries.length);
  fireEvent.change(screen.getByLabelText(en["catalogue.filter.text"]), {
    target: { value: "R19" },
  });
  expect(bodyRows()).toHaveLength(entries.filter((e) => e.id.includes("R19")).length);
  expect(bodyRows()).toHaveLength(1);
  fireEvent.change(screen.getByLabelText(new RegExp(en["catalogue.filter.status"])), {
    target: { value: "planned" },
  });
  fireEvent.change(screen.getByLabelText(en["catalogue.filter.text"]), {
    target: { value: "R19" },
  });
  expect(screen.getByText(en["catalogue.empty"])).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

test("detail panel opens with Enter and shows the mechanism", () => {
  const entries = realEntries();
  render(<CatalogueView data={viewOf(entries)} />);
  const first = entries[0] as Entry;
  const button = screen.getByRole("button", { name: first.id });
  button.focus();
  fireEvent.click(button);
  const panel = screen.getByRole("region", { name: en["catalogue.detail.title"] });
  expect(within(panel).getByText(first.mechanism)).toBeInTheDocument();
  expect(within(panel).getByRole("heading")).toHaveFocus();
});

test("unsafe source and hostile name render as text only", () => {
  const base = realEntries()[0] as Entry;
  const hostile: Entry = {
    ...base,
    id: "X99",
    name: "<img src=x onerror=alert(1)>",
    primary_source: "javascript:alert(1)",
  };
  const safe: Entry = { ...base, id: "X98", primary_source: "https://example.test/paper" };
  const { container } = render(<CatalogueView data={viewOf([hostile, safe])} />);
  expect(container.querySelector("img")).toBeNull();
  expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "X99" }));
  const panel = screen.getByRole("region", { name: en["catalogue.detail.title"] });
  expect(within(panel).getByText("javascript:alert(1)")).toBeInTheDocument();
  expect(within(panel).queryByRole("link")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "X98" }));
  const link = within(screen.getByRole("region", { name: en["catalogue.detail.title"] })).getByRole(
    "link",
  );
  expect(link).toHaveAttribute("href", "https://example.test/paper");
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
});

test("503 shows the unavailable message", async () => {
  setup(() =>
    json({ error: { code: "technique_registry_unavailable", message: "x", details: {} } }, 503),
  );
  expect(await screen.findByText(en["catalogue.unavailable"])).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

test("other errors show the code", async () => {
  setup(() => json({ error: { code: "boom_code", message: "x", details: {} } }, 500));
  expect(await screen.findByText(/boom_code/)).toBeInTheDocument();
});

test("loading state shows while the request is pending", async () => {
  setup(() => new Promise<Response>(() => {}));
  expect(await screen.findByText(en["catalogue.loading"])).toBeInTheDocument();
});

test("loaded page shows counts from the server", async () => {
  const entries = realEntries();
  setup(() => json(viewOf(entries)));
  expect(await screen.findByRole("table")).toBeInTheDocument();
  expect(screen.getByText(`Total entries: ${entries.length}`)).toBeInTheDocument();
});

test("Arabic flips dir and translates headers", async () => {
  setup(() => json(viewOf(realEntries())));
  await screen.findByRole("table");
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(
    await screen.findByRole("columnheader", { name: ar["catalogue.col.status"] }),
  ).toBeInTheDocument();
  expect(screen.getByText(ar["catalogue.honesty"])).toBeInTheDocument();
});

test("/catalogue?id=R19 opens the R19 detail and moves focus to its heading", async () => {
  const entries = realEntries();
  const r19 = entries.find((e) => e.id === "R19") as Entry;
  setup(() => json(viewOf(entries)), "/catalogue?id=R19");
  const panel = await screen.findByRole("region", { name: en["catalogue.detail.title"] });
  const heading = within(panel).getByRole("heading");
  expect(heading).toHaveTextContent("R19");
  expect(heading).toHaveTextContent(r19.name);
  await waitFor(() => {
    expect(heading).toHaveFocus();
  });
  expect(within(panel).getByText(r19.mechanism)).toBeInTheDocument();
  // All rows stay in the table.
  expect(bodyRows()).toHaveLength(entries.length);
  const aside = screen.getByRole("complementary", { name: en["inspector.drawer.title"] });
  expect(within(aside).getByRole("link", { name: /R19/ })).toHaveAttribute(
    "href",
    "/dev/catalogue?id=R19",
  );
});

test("an unknown id shows a not-found note, not an error page", async () => {
  const entries = realEntries();
  setup(() => json(viewOf(entries)), "/catalogue?id=ZZ99");
  expect(
    await screen.findByText(
      '"ZZ99" is not found in the catalogue. Choose an entry from the table.',
    ),
  ).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: en["catalogue.detail.title"] })).toBeNull();
  expect(screen.queryByText(/could not be loaded/)).toBeNull();
  expect(bodyRows()).toHaveLength(entries.length);
});

test("Arabic flips dir on the selected-entry view", async () => {
  setup(() => json(viewOf(realEntries())), "/catalogue?id=R19");
  await screen.findByRole("region", { name: en["catalogue.detail.title"] });
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(
    await screen.findByRole("region", { name: ar["catalogue.detail.title"] }),
  ).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: ar["catalogue.title"] })).toBeInTheDocument();
});
