import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { render, screen, waitFor } from "@testing-library/react";
import { beforeAll, beforeEach, expect, test } from "vitest";
import App from "./App.tsx";
import { createApiClient } from "./api/client.ts";
import { PROJECT_ID } from "./config.ts";
import i18n from "./i18n/index.ts";
import en from "./i18n/locales/en.json";

const BASE = `/api/v1/projects/${PROJECT_ID}`;

beforeAll(async () => {
  await import("./flow/FlowPage.tsx");
}, 60_000);

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

function handle(req: Request): Response {
  const path = new URL(req.url).pathname;
  if (path === "/health") return json({ status: "ok", version: "1.0.0" });
  if (path === "/api/v1/auth/me")
    return json({ mode: "dev", project_ids: [PROJECT_ID], roles: [] });
  if (path === `${BASE}/documents`) return json({ items: [], limit: 100, offset: 0 });
  if (path === `${BASE}/experiments`)
    return json({ items: [], next_before: null, next_before_id: null });
  if (path.includes("/catalogue/")) {
    return json({
      schema_version: 2,
      total: 0,
      entries: [],
      counts_by_status: {},
      counts_by_catalog_status: {},
      allowed_plugin_kinds: {},
    });
  }
  if (path.endsWith("/jobs") || path.endsWith("/approvals")) return json([]);
  if (path === `${BASE}/index-versions` || path === `${BASE}/pipelines`) return json([]);
  return json({});
}

function setup(path: string) {
  const stub: typeof globalThis.fetch = (input, init) =>
    Promise.resolve(handle(input instanceof Request ? input : new Request(input, init)));
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} pollMs={50} />
    </QueryClientProvider>,
  );
  return history;
}

test.each([
  ["/settings", "/dev/models"],
  ["/assistant", "/dev/assistant"],
  ["/pipelines", "/dev/pipelines"],
  ["/retrieval", "/dev/retrieval"],
  ["/chunking", "/dev/chunking"],
  ["/catalogue", "/dev/catalogue"],
  ["/scout", "/dev/scout"],
  ["/experiments", "/dev/experiments"],
  ["/documents", "/files"],
  ["/tasks", "/inbox"],
])("%s redirects to %s", async (from, to) => {
  const history = setup(from);
  await waitFor(() => {
    expect(history.location.pathname).toBe(to);
  });
  expect(await screen.findByRole("navigation", { name: "Pages" })).toBeInTheDocument();
});

test.each([
  ["/pipelines?pipelineId=p1", "/dev/pipelines", "?pipelineId=p1"],
  ["/retrieval?pipelineId=p1", "/dev/retrieval", "?pipelineId=p1"],
  ["/catalogue?id=R02", "/dev/catalogue", "?id=R02"],
  [
    "/chunking?documentId=d&versionId=v&viewId=x",
    "/dev/chunking",
    "?documentId=d&versionId=v&viewId=x",
  ],
  [
    "/documents/d/versions/v?view=x&block=b&start=1&end=4",
    "/files/d/versions/v",
    "?view=x&block=b&start=1&end=4",
  ],
])("%s keeps its search on the new path", async (from, path, search) => {
  const history = setup(from);
  await waitFor(() => {
    expect(history.location.pathname).toBe(path);
  });
  expect(history.location.search).toBe(search);
});

test("an invalid search value is dropped, not passed on", async () => {
  const history = setup("/catalogue?id=bad%20id!");
  await waitFor(() => {
    expect(history.location.pathname).toBe("/dev/catalogue");
  });
  expect(history.location.search).toBe("");
  const other = setup("/documents/d/versions/v?view=x&block=b%20c&start=1&end=4");
  await waitFor(() => {
    expect(other.location.pathname).toBe("/files/d/versions/v");
  });
  expect(other.location.search).toBe("?view=x");
});

test("the new version route renders VersionPage", async () => {
  const history = setup("/files/d/versions/v?view=x");
  expect(await screen.findByRole("link", { name: en["version.back"] })).toHaveAttribute(
    "href",
    "/files",
  );
  expect(history.location.pathname).toBe("/files/d/versions/v");
});

test("a redirect replaces the old entry instead of pushing", async () => {
  const history = setup("/documents");
  await waitFor(() => {
    expect(history.location.pathname).toBe("/files");
  });
  expect(history.length).toBe(1);
  expect(history.location.state.__TSR_index).toBe(0);
});
