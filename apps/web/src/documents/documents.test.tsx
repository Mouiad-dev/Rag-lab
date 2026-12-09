import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

const DOC = "11111111-1111-4111-8111-111111111111";
const VER = "22222222-2222-4222-8222-222222222222";
const JOB = "33333333-3333-4333-8333-333333333333";
const BASE = `/api/v1/projects/${PROJECT_ID}`;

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

const docsBody = {
  items: [
    {
      document_id: DOC,
      display_name: "alpha.txt",
      latest_version_number: 2,
      created_at: "2026-01-01T00:00:00Z",
    },
    {
      document_id: "44444444-4444-4444-8444-444444444444",
      display_name: "beta.md",
      latest_version_number: 1,
      created_at: "2026-01-02T00:00:00Z",
    },
  ],
  limit: 20,
  offset: 0,
};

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

test("/ redirects to /flow", async () => {
  const { history } = setup("/", () => json(docsBody));
  // The flow page (React Flow canvas) is lazy-loaded and slow under CPU load: check the
  // redirect first, then allow a longer wait for the heading.
  await waitFor(() => expect(history.location.pathname).toBe("/flow"), { timeout: 10000 });
  expect(
    await screen.findByRole("heading", { name: "Pipeline flow" }, { timeout: 10000 }),
  ).toBeInTheDocument();
}, 25000); // above vitest's 5 s default so the two waits above can run their full time

test("list renders two stubbed documents", async () => {
  setup("/documents", () => json(docsBody));
  expect(await screen.findByRole("link", { name: "alpha.txt" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "beta.md" })).toBeInTheDocument();
});

test("upload posts a file part", async () => {
  // jsdom's FormData is not recognised by Node's Request, so record the body before it is built.
  const RealRequest = globalThis.Request;
  let sent: FormData | undefined;
  class SpyRequest extends RealRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) {
      if (init?.body instanceof FormData) {
        sent = init.body;
      }
      super(input, init);
    }
  }
  vi.stubGlobal("Request", SpyRequest);
  const { calls } = setup("/documents", (req) => {
    if (req.method === "POST") {
      return json({ ...versionBody[0], deduplicated: false }, 201);
    }
    return json(docsBody);
  });
  await screen.findByRole("link", { name: "alpha.txt" });
  const input = screen.getByLabelText("File");
  fireEvent.change(input, {
    target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Upload" }));
  await screen.findByText(en["documents.upload.success"]);
  const post = calls.find((c) => c.method === "POST");
  expect(post?.url).toContain(`${BASE}/documents`);
  const part = sent?.get("file");
  expect(part).toBeInstanceOf(File);
  expect((part as File).name).toBe("note.txt");
  expect([...(sent?.keys() ?? [])]).toEqual(["file"]);
});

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

test("Arabic flips dir on a routed page", async () => {
  setup("/documents", () => json(docsBody));
  await screen.findByRole("link", { name: "alpha.txt" });
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByRole("heading", { name: ar["documents.title"] })).toBeInTheDocument();
});

test("API error shows a translated message, not raw text", async () => {
  setup("/documents", () => json({ detail: "secret stack trace" }, 500));
  expect(await screen.findByText(en["error.load"])).toBeInTheDocument();
  expect(screen.queryByText(/secret stack trace/)).not.toBeInTheDocument();
});

test("every nav section is a link, none disabled", async () => {
  setup("/documents", () => json(docsBody));
  const nav = await screen.findByRole("navigation", { name: "Sections" });
  const links = nav.querySelectorAll("a");
  expect(links).toHaveLength(11);
  expect(links[1]).toHaveAttribute("aria-current", "page");
  expect(nav.querySelectorAll('[aria-disabled="true"]')).toHaveLength(0);
  await waitFor(() => {
    expect(nav.querySelectorAll("a")).toHaveLength(11);
  });
});

test("job polling stops when the job GET fails", async () => {
  const { calls } = setup(`/documents/${DOC}/versions/${VER}`, (req) => {
    const path = new URL(req.url).pathname;
    if (path.endsWith("/extractions")) return json({ job_id: JOB, status: "queued" }, 202);
    if (path.endsWith(`/jobs/${JOB}`)) return json({ detail: "boom" }, 500);
    if (path.endsWith("/views")) return json([]);
    return json(versionBody);
  });
  fireEvent.click(await screen.findByRole("button", { name: "Extract" }));
  expect(await screen.findByText(en["error.load"])).toBeInTheDocument();
  const settled = calls.filter((c) => c.url.includes("/jobs/")).length;
  await new Promise((r) => setTimeout(r, 80));
  expect(calls.filter((c) => c.url.includes("/jobs/")).length).toBe(settled);
});

test("switching version clears the previous job state", async () => {
  const VER2 = "66666666-6666-4666-8666-666666666666";
  const { history } = setup(`/documents/${DOC}/versions/${VER}`, (req) => {
    const path = new URL(req.url).pathname;
    if (path.endsWith("/extractions")) return json({ job_id: JOB, status: "queued" }, 202);
    if (path.endsWith(`/jobs/${JOB}`)) return json(job("running"));
    if (path.endsWith("/views")) return json([]);
    return json([versionBody[0], { ...versionBody[0], version_id: VER2, version_number: 2 }]);
  });
  fireEvent.click(await screen.findByRole("button", { name: "Extract" }));
  expect(await screen.findByText(/Extraction status: running/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Extract" })).toBeDisabled();
  fireEvent.click(screen.getByRole("link", { name: "Version 2" }));
  await waitFor(() => {
    expect(history.location.pathname).toContain(VER2);
  });
  await waitFor(() => {
    expect(screen.queryByText(/Extraction status/)).not.toBeInTheDocument();
  });
  expect(screen.getByRole("button", { name: "Extract" })).toBeEnabled();
});
