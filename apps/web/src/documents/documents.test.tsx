import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import en from "../i18n/locales/en.json";

const DOC = "11111111-1111-4111-8111-111111111111";
const VER = "22222222-2222-4222-8222-222222222222";
const JOB = "33333333-3333-4333-8333-333333333333";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

type Handler = (req: Request) => Response | Promise<Response>;

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function setup(path: string, handler: Handler) {
  const calls: Request[] = [];
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    calls.push(req.clone());
    const url = new URL(req.url);
    if (url.pathname === "/health") {
      return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    }
    if (url.pathname.includes("/catalogue/")) return Promise.resolve(json({ entries: [] }));
    return Promise.resolve(handler(req));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} pollMs={10} />
    </QueryClientProvider>,
  );
  return { calls, history };
}

const versionBody = [
  {
    version_id: VER,
    document_id: DOC,
    version_number: 1,
    original_filename: "alpha.txt",
    media_type: "text/plain",
    sha256: "x",
    size_bytes: 3,
    text_encoding: "utf-8",
    deduplicated: false,
    created_at: "2026-01-01T00:00:00Z",
  },
];

const viewBody = {
  id: "55555555-5555-4555-8555-555555555555",
  document_id: DOC,
  document_version_id: VER,
  extractor: "plain_text",
  extractor_version: "1",
  profile_id: "p",
  block_count: 3,
  char_count: 42,
  canonical_sha256: "y",
  unicode_version: "16",
  warnings: [],
  page_count: null,
  created_at: "2026-01-01T00:00:00Z",
};

function job(status: string, error_code: string | null = null) {
  return {
    job_id: JOB,
    status,
    error_code,
    attempt: 1,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

test("polling stops after succeeded and views appear", async () => {
  let jobGets = 0;
  let extracted = false;
  const { calls } = setup(`/documents/${DOC}/versions/${VER}`, (req) => {
    const path = new URL(req.url).pathname;
    if (path.endsWith("/extractions")) {
      extracted = true;
      return json({ job_id: JOB, status: "queued" }, 202);
    }
    if (path.endsWith(`/jobs/${JOB}`)) {
      jobGets += 1;
      return json(job(jobGets < 3 ? "running" : "succeeded"));
    }
    if (path.endsWith("/views")) {
      return json(extracted && jobGets >= 3 ? [viewBody] : []);
    }
    return json(versionBody);
  });
  fireEvent.click(await screen.findByRole("button", { name: "Extract" }));
  expect(await screen.findByText(/plain_text 1: 3 blocks, 42 characters/)).toBeInTheDocument();
  const settled = calls.filter((c) => c.url.includes("/jobs/")).length;
  await new Promise((r) => setTimeout(r, 80));
  expect(calls.filter((c) => c.url.includes("/jobs/")).length).toBe(settled);
  expect(settled).toBe(3);
});

test("failed unsupported_extractor shows its own message", async () => {
  setup(`/documents/${DOC}/versions/${VER}`, (req) => {
    const path = new URL(req.url).pathname;
    if (path.endsWith("/extractions")) return json({ job_id: JOB, status: "queued" }, 202);
    if (path.endsWith(`/jobs/${JOB}`)) return json(job("failed", "unsupported_extractor"));
    if (path.endsWith("/views")) return json([]);
    return json(versionBody);
  });
  fireEvent.click(await screen.findByRole("button", { name: "Extract" }));
  expect(await screen.findByText(en["job.error.unsupported_extractor"])).toBeInTheDocument();
});
