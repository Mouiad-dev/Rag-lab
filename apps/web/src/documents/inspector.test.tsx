import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import en from "../i18n/locales/en.json";

const DOC = "11111111-1111-4111-8111-111111111111";
const VER = "22222222-2222-4222-8222-222222222222";
const VIEW = "55555555-5555-4555-8555-555555555555";

const ar = (...cps: number[]) => String.fromCodePoint(...cps);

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

const summary = {
  id: VIEW,
  document_id: DOC,
  document_version_id: VER,
  extractor: "plain_text",
  extractor_version: "1",
  profile_id: "p",
  block_count: 2,
  char_count: 20,
  canonical_sha256: "y",
  unicode_version: "16",
  warnings: [],
  page_count: null,
  created_at: "2026-01-01T00:00:00Z",
};

// Block 1: emoji (1 code point, 2 UTF-16 units) before the span "world". Block 2: Arabic.
const BLOCK1 = "\u{1F600} hello world";
const BLOCK2 =
  ar(0x0645, 0x0631, 0x062d, 0x0628, 0x0627) +
  " " +
  ar(0x0628, 0x0627, 0x0644, 0x0639, 0x0627, 0x0644, 0x0645);
const CANON = `${BLOCK1}\n${BLOCK2}`;
const len1 = Array.from(BLOCK1).length;
const len2 = Array.from(BLOCK2).length;
const detail = {
  ...summary,
  canonical_text: CANON,
  blocks: [block("b1", 0, 0, len1), block("b2", 1, len1 + 1, len1 + 1 + len2)],
};

function block(id: string, ordinal: number, start: number, end: number) {
  return {
    block_id: id,
    ordinal,
    kind: "paragraph",
    start,
    end,
    heading_level: null,
    page_index: null,
    section_path: [],
  };
}

function anchor(start: number, end: number, blockId = "b1", viewId = VIEW) {
  return {
    anchor_id: "a1",
    block_id: blockId,
    precision: "exact_text",
    text_range: { start, end },
    source: {
      document_id: DOC,
      document_version_id: VER,
      extraction_view_id: viewId,
      provider_namespace: "ragf",
    },
  };
}

type Handler = (req: Request) => Response;

function setup(handler: Handler) {
  const calls: Request[] = [];
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    calls.push(req.clone());
    const path = new URL(req.url).pathname;
    if (path === "/health") return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    if (path.endsWith("/versions")) return Promise.resolve(json(versionBody));
    if (path.endsWith(`/versions/${VER}/views`)) return Promise.resolve(json([summary]));
    if (path.includes("/catalogue/")) return Promise.resolve(json({ entries: [] }));
    return Promise.resolve(handler(req));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: [`/documents/${DOC}/versions/${VER}`] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} pollMs={10} />
    </QueryClientProvider>,
  );
  return { calls };
}

async function openInspector() {
  fireEvent.click(await screen.findByRole("button", { name: en["inspector.select"] }));
}

function paste(value: unknown) {
  fireEvent.change(screen.getByLabelText(en["inspector.anchor.label"]), {
    target: { value: typeof value === "string" ? value : JSON.stringify(value) },
  });
  fireEvent.click(screen.getByRole("button", { name: en["inspector.anchor.submit"] }));
}

const viewHandler: Handler = (req) => {
  const path = new URL(req.url).pathname;
  if (path.endsWith(`/views/${VIEW}`)) return json(detail);
  return json({ results: [] });
};

test("blocks render as text with dir=auto", async () => {
  setup(viewHandler);
  await openInspector();
  const first = await screen.findByText(BLOCK1);
  expect(first).toHaveAttribute("dir", "auto");
  expect(screen.getByText(BLOCK2)).toHaveAttribute("dir", "auto");
});

test("exact anchor marks exactly the span after an emoji", async () => {
  const { calls } = setup((req) => {
    if (req.method === "POST") {
      return json({
        results: [{ anchor_id: "a1", status: "exact", exact: "world", block_id: "b1" }],
      });
    }
    return viewHandler(req);
  });
  await openInspector();
  await screen.findByText(BLOCK1);
  // "\u{1F600} hello world": code points 8..13 are "world".
  paste({ anchors: [anchor(8, 13)] });
  const mark = await screen.findByText("world", { selector: "mark" });
  expect(mark.textContent).toBe("world");
  expect(document.querySelectorAll("mark")).toHaveLength(1);
  expect(mark.parentElement?.textContent).toBe(BLOCK1);
  expect(calls.some((c) => c.method === "POST")).toBe(true);
});

test("exact anchor marks an Arabic span", async () => {
  setup((req) => {
    if (req.method === "POST") {
      return json({
        results: [
          {
            anchor_id: "a1",
            status: "exact",
            exact: ar(0x0628, 0x0627, 0x0644, 0x0639, 0x0627, 0x0644, 0x0645),
            block_id: "b2",
          },
        ],
      });
    }
    return viewHandler(req);
  });
  await openInspector();
  await screen.findByText(BLOCK2);
  paste(anchor(6, 13, "b2"));
  const mark = await screen.findByText(ar(0x0628, 0x0627, 0x0644, 0x0639, 0x0627, 0x0644, 0x0645), {
    selector: "mark",
  });
  expect(mark).toBeInTheDocument();
});

test("mismatch shows the reason and no mark", async () => {
  setup((req) => {
    if (req.method === "POST") {
      return json({
        results: [{ anchor_id: "a1", status: "mismatch", reason: "quote_mismatch" }],
      });
    }
    return viewHandler(req);
  });
  await openInspector();
  await screen.findByText(BLOCK1);
  paste({ anchors: [anchor(8, 13)] });
  expect(await screen.findByText(/The quoted text does not match/)).toBeInTheDocument();
  expect(document.querySelectorAll("mark")).toHaveLength(0);
});

test("invalid anchor JSON sends no request", async () => {
  const { calls } = setup(viewHandler);
  await openInspector();
  await screen.findByText(BLOCK1);
  paste("{not json");
  expect(await screen.findByText(en["inspector.anchor.invalid"])).toBeInTheDocument();
  paste({ anchors: [] });
  paste({ anchors: [{ anchor_id: "a1" }] });
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
});

test("view_too_large shows its message", async () => {
  setup((req) => {
    if (new URL(req.url).pathname.endsWith(`/views/${VIEW}`)) {
      return json(
        { error: { code: "view_too_large", message: "m", request_id: "r", retryable: false } },
        413,
      );
    }
    return json({ results: [] });
  });
  await openInspector();
  expect(await screen.findByText(en["inspector.too_large"])).toBeInTheDocument();
});

const OTHER_VIEW = "66666666-6666-4666-8666-666666666666";

test("exact result for another view gets no mark", async () => {
  const { calls } = setup((req) => {
    if (req.method === "POST") {
      return json({
        results: [{ anchor_id: "a1", status: "exact", exact: "world", block_id: "b1" }],
      });
    }
    return viewHandler(req);
  });
  await openInspector();
  await screen.findByText(BLOCK1);
  paste({ anchors: [anchor(8, 13, "b1", OTHER_VIEW)] });
  expect(await screen.findByText(en["inspector.status.exact"])).toBeInTheDocument();
  expect(calls.some((c) => c.method === "POST")).toBe(true);
  expect(document.querySelectorAll("mark")).toHaveLength(0);
});

test("invalid precision, missing text_range and bad version send no request", async () => {
  const { calls } = setup(viewHandler);
  await openInspector();
  await screen.findByText(BLOCK1);
  paste({ anchors: [{ ...anchor(8, 13), precision: "bogus" }] });
  expect(await screen.findByText(en["inspector.anchor.invalid"])).toBeInTheDocument();
  const noRange: Record<string, unknown> = { ...anchor(8, 13) };
  delete noRange.text_range;
  paste({ anchors: [noRange] });
  paste({ contract_version: "2.0", anchors: [anchor(8, 13)] });
  paste({ anchors: [{ ...anchor(8, 13), contract_version: "x" }] });
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
});

test("a 422 response shows the invalid anchor message", async () => {
  setup((req) => {
    if (req.method === "POST") {
      return json(
        { error: { code: "validation_error", message: "m", request_id: "r", retryable: false } },
        422,
      );
    }
    return viewHandler(req);
  });
  await openInspector();
  await screen.findByText(BLOCK1);
  paste({ anchors: [anchor(8, 13)] });
  expect(await screen.findByText(en["inspector.anchor.invalid"])).toBeInTheDocument();
  expect(screen.queryByText(en["inspector.anchor.failed"])).not.toBeInTheDocument();
});

test("with several exact results the highlighted row is marked", async () => {
  setup((req) => {
    if (req.method === "POST") {
      return json({
        results: [
          { anchor_id: "a1", status: "exact", exact: "x", block_id: "b1" },
          { anchor_id: "a2", status: "exact", exact: "world", block_id: "b1" },
        ],
      });
    }
    return viewHandler(req);
  });
  await openInspector();
  await screen.findByText(BLOCK1);
  paste({ anchors: [anchor(8, 9, "b1", OTHER_VIEW), anchor(8, 13)] });
  const rows = await screen.findAllByText(new RegExp(en["inspector.status.exact"]));
  expect(rows).toHaveLength(2);
  expect(rows[0]?.textContent).not.toContain(en["inspector.highlighted"]);
  expect(rows[1]?.textContent).toContain(en["inspector.highlighted"]);
  expect((await screen.findByText("world", { selector: "mark" })).textContent).toBe("world");
});

// Deep link (P9.4-08a): ?view=&block=&start=&end= opens the inspector on that span.
function setupAt(search: string, handler: Handler = viewHandler) {
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const path = new URL(req.url).pathname;
    if (path === "/health") return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    if (path.endsWith("/versions")) return Promise.resolve(json(versionBody));
    if (path.endsWith(`/versions/${VER}/views`)) return Promise.resolve(json([summary]));
    if (path.includes("/catalogue/")) return Promise.resolve(json({ entries: [] }));
    return Promise.resolve(handler(req));
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({
    initialEntries: [`/documents/${DOC}/versions/${VER}${search}`],
  });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} pollMs={10} />
    </QueryClientProvider>,
  );
  return history;
}

// Block 1 is short (3 code points); block 2 has an emoji inside the 2..6 range.
const SHORT1 = "\u{1F600}xy";
const LONG2 = "ab\u{1F600}cdef";
const TWO = `${SHORT1}\n${LONG2}`;
const twoBody = {
  ...summary,
  canonical_text: TWO,
  blocks: [block("b1", 0, 0, 3), block("b2", 1, 4, 4 + Array.from(LONG2).length)],
};
const twoHandler: Handler = (req) =>
  new URL(req.url).pathname.endsWith(`/views/${VIEW}`) ? json(twoBody) : json({ results: [] });

test("deep link highlights exactly the block 2 text by code points", async () => {
  setupAt(`?view=${VIEW}&block=b2&start=2&end=6`, twoHandler);
  await screen.findByText(SHORT1);
  const mark = await waitFor(() => {
    const m = document.querySelector("mark");
    expect(m).not.toBeNull();
    return m as HTMLElement;
  });
  expect(mark.textContent).toBe(Array.from(LONG2).slice(2, 6).join(""));
  expect(mark.textContent).toContain("\u{1F600}");
  expect(mark.parentElement?.textContent).toBe(LONG2);
  expect(document.querySelectorAll("mark")).toHaveLength(1);
  expect(screen.getByText(SHORT1).querySelector("mark")).toBeNull();
});

test("deep link past the block length shows out of bounds and no mark", async () => {
  setupAt(`?view=${VIEW}&block=b1&start=2&end=6`, twoHandler);
  expect(await screen.findByText(en["inspector.reason.range_out_of_bounds"])).toBeInTheDocument();
  expect(document.querySelectorAll("mark")).toHaveLength(0);
});

test("a second deep link in the same version beats a manual highlight", async () => {
  const history = setupAt(`?view=${VIEW}&block=b2&start=2&end=6`, (req) => {
    if (req.method === "POST") {
      return json({
        results: [{ anchor_id: "a1", status: "exact", exact: "xy", block_id: "b1" }],
      });
    }
    return twoHandler(req);
  });
  await waitFor(() => {
    expect(document.querySelector("mark")?.textContent).toBe(
      Array.from(LONG2).slice(2, 6).join(""),
    );
  });
  paste({ anchors: [anchor(1, 3)] });
  await waitFor(() => {
    expect(document.querySelector("mark")?.textContent).toBe("xy");
  });
  await history.push(`/documents/${DOC}/versions/${VER}?view=${VIEW}&block=b2&start=0&end=2`);
  await waitFor(() => {
    expect(document.querySelectorAll("mark")).toHaveLength(1);
    expect(document.querySelector("mark")?.textContent).toBe("ab");
  });
});

test("a deep link to another view in the same version switches the inspector", async () => {
  const history = setupAt(`?view=${VIEW}&block=b1`, (req) =>
    new URL(req.url).pathname.endsWith(`/views/${OTHER_VIEW}`)
      ? json({ error: { code: "not_found", message: "m", request_id: "r", retryable: false } }, 404)
      : twoHandler(req),
  );
  expect(await screen.findByText(SHORT1)).toHaveAttribute("data-outlined", "true");
  await history.push(`/documents/${DOC}/versions/${VER}?view=${OTHER_VIEW}&block=b1`);
  await waitFor(() => {
    expect(screen.getByText(en["error.load"])).toBeInTheDocument();
  });
});

test("deep link to an unknown block shows out of bounds", async () => {
  setupAt(`?view=${VIEW}&block=nope&start=0&end=1`);
  expect(await screen.findByText(en["inspector.reason.range_out_of_bounds"])).toBeInTheDocument();
  expect(document.querySelectorAll("mark")).toHaveLength(0);
});

test("deep link with start equal to end outlines the block without a mark", async () => {
  setupAt(`?view=${VIEW}&block=b2&start=3&end=3`);
  const p = await screen.findByText(BLOCK2);
  expect(p).toHaveAttribute("data-outlined", "true");
  expect(document.querySelectorAll("mark")).toHaveLength(0);
});

test("deep link with only a block outlines the block", async () => {
  setupAt(`?view=${VIEW}&block=b1`);
  expect(await screen.findByText(BLOCK1)).toHaveAttribute("data-outlined", "true");
  expect(document.querySelectorAll("mark")).toHaveLength(0);
});

test("bad view, bad block or start greater than end are ignored and the page renders", async () => {
  setupAt("?view=bad%20view&block=b%2F1&start=5&end=2");
  expect(await screen.findByText(en["views.title"])).toBeInTheDocument();
  expect(screen.queryByText(en["inspector.title"])).not.toBeInTheDocument();
  expect(screen.queryByText(en["inspector.reason.range_out_of_bounds"])).not.toBeInTheDocument();
});

test("start greater than end drops the range but keeps the block outline", async () => {
  setupAt(`?view=${VIEW}&block=b1&start=5&end=2`);
  expect(await screen.findByText(BLOCK1)).toHaveAttribute("data-outlined", "true");
  expect(document.querySelectorAll("mark")).toHaveLength(0);
});

test("highlighted markup renders as text, not as an element", async () => {
  const evil = "<img src=x onerror=alert(1)>";
  const text = `ab${evil}cd`;
  const body = {
    ...summary,
    canonical_text: text,
    blocks: [block("b1", 0, 0, Array.from(text).length)],
  };
  setupAt(`?view=${VIEW}&block=b1&start=2&end=${String(2 + evil.length)}`, (req) =>
    new URL(req.url).pathname.endsWith(`/views/${VIEW}`) ? json(body) : json({ results: [] }),
  );
  const mark = await waitFor(() => {
    const m = document.querySelector("mark");
    expect(m).not.toBeNull();
    return m as HTMLElement;
  });
  expect(mark.textContent).toBe(evil);
  expect(document.querySelector("img")).toBeNull();
});

test("a pdf view asks for regions on an exact anchor and shows the page panel", async () => {
  URL.createObjectURL = vi.fn(() => "blob:x");
  URL.revokeObjectURL = vi.fn();
  const pdfDetail = { ...detail, extractor: "pdf-pypdfium2" };
  const { calls } = setup((req) => {
    const path = new URL(req.url).pathname;
    if (path.endsWith(`/views/${VIEW}`)) return json(pdfDetail);
    if (path.endsWith("/anchors:regions")) {
      return json({
        contract_version: "1.0",
        results: [
          {
            anchor_id: "a1",
            page_index: 0,
            precision: "exact_region",
            resolution_status: "exact",
            regions: [{ page_index: 0, x0: 0.1, y0: 0.1, x1: 0.2, y1: 0.2 }],
          },
        ],
      });
    }
    if (path.endsWith("/pages")) {
      return json({
        page_count: 1,
        pages: [{ page_index: 0, width_px: 10, height_px: 10, has_geometry: true }],
      });
    }
    if (path.endsWith("/image")) {
      return new Response(new Blob(["p"], { type: "image/png" }), {
        headers: { "content-type": "image/png" },
      });
    }
    return json({
      results: [{ anchor_id: "a1", status: "exact", exact: "world", block_id: "b1" }],
    });
  });
  await openInspector();
  await screen.findByText(BLOCK1);
  paste({ anchors: [anchor(8, 13)] });
  expect(await screen.findByTestId("pdf-region")).toBeInTheDocument();
  expect(calls.some((c) => new URL(c.url).pathname.endsWith("/anchors:regions"))).toBe(true);
});

test("a text view never asks for regions", async () => {
  const { calls } = setup((req) =>
    req.method === "POST"
      ? json({ results: [{ anchor_id: "a1", status: "exact", exact: "world", block_id: "b1" }] })
      : viewHandler(req),
  );
  await openInspector();
  await screen.findByText(BLOCK1);
  paste({ anchors: [anchor(8, 13)] });
  await screen.findByText("world", { selector: "mark" });
  expect(calls.some((c) => new URL(c.url).pathname.endsWith("/anchors:regions"))).toBe(false);
});

test("a failed regions call shows a code-only alert", async () => {
  setup((req) => {
    const path = new URL(req.url).pathname;
    if (path.endsWith(`/views/${VIEW}`)) return json({ ...detail, extractor: "pdf-pypdfium2" });
    if (path.endsWith("/anchors:regions")) {
      return json(
        {
          error: {
            code: "internal",
            message: "secret server text",
            request_id: "r",
            retryable: false,
          },
        },
        500,
      );
    }
    return json({
      results: [{ anchor_id: "a1", status: "exact", exact: "world", block_id: "b1" }],
    });
  });
  await openInspector();
  await screen.findByText(BLOCK1);
  paste({ anchors: [anchor(8, 13)] });
  expect(await screen.findByText(en["pdf.regions_failed"])).toHaveAttribute("role", "alert");
  expect(screen.queryByText(/secret server text/)).toBeNull();
  expect(screen.queryByTestId("pdf-region")).toBeNull();
});
