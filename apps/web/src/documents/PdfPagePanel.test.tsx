import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import PdfPagePanel from "./PdfPagePanel.tsx";

type Result = components["schemas"]["AnchorRegionResult"];

const VIEW = "55555555-5555-4555-8555-555555555555";
const BASE = "http://localhost";

const create = vi.fn(() => "blob:test-1");
const revoke = vi.fn();

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  create.mockClear();
  revoke.mockClear();
  URL.createObjectURL = create;
  URL.revokeObjectURL = revoke;
});
afterEach(cleanup);

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function result(over: Partial<Result>): Result {
  return {
    anchor_id: "a1",
    page_index: 0,
    precision: "exact_region",
    resolution_status: "exact",
    regions: [{ page_index: 0, x0: 0.1, y0: 0.2, x1: 0.4, y1: 0.25 }],
    ...over,
  };
}

const pageList = {
  page_count: 1,
  pages: [{ page_index: 0, width_px: 100, height_px: 140, has_geometry: true }],
};

function setup(res: Result, handler?: (req: Request) => Response | undefined) {
  const urls: string[] = [];
  const methods: string[] = [];
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    urls.push(req.url);
    methods.push(`${req.method} ${new URL(req.url).pathname}`);
    const custom = handler?.(req);
    if (custom) return Promise.resolve(custom);
    const path = new URL(req.url).pathname;
    if (path.endsWith("/image")) {
      return Promise.resolve(
        new Response(new Blob(["png"], { type: "image/png" }), {
          status: 200,
          headers: { "content-type": "image/png" },
        }),
      );
    }
    return Promise.resolve(json(pageList));
  };
  const client = createApiClient({ baseUrl: BASE, fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <PdfPagePanel client={client} viewId={VIEW} result={res} pollMs={5} />
    </QueryClientProvider>,
  );
  return { urls, methods, ...view };
}

test("no page set shows the prepare button and it sends a POST", async () => {
  let built = false;
  const { methods } = setup(result({}), (req) => {
    const path = new URL(req.url).pathname;
    if (req.method === "POST") {
      built = true;
      return json({ job_id: "j1", status: "queued" }, 202);
    }
    if (path.endsWith("/jobs/j1")) {
      return json({ job_id: "j1", status: "failed", error_code: "render_failed", attempt: 1 });
    }
    if (!built) {
      return json(
        { error: { code: "no_page_set", message: "m", request_id: "r", retryable: false } },
        404,
      );
    }
    return undefined;
  });
  expect(await screen.findByText(en["pdf.not_prepared"])).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: en["pdf.prepare"] }));
  await waitFor(() => {
    expect(methods.some((m) => m.startsWith("POST ") && m.endsWith("/pages"))).toBe(true);
  });
  expect(await screen.findByText(/render_failed/)).toBeInTheDocument();
});

test("an exact region box has the expected percent style", async () => {
  setup(result({}));
  const box = await screen.findByTestId("pdf-region");
  expect(box.style.left).toBe("10%");
  expect(box.style.top).toBe("20%");
  expect(box.style.width).toBe("30%");
  expect(box.style.height).toBe("5%");
  expect(screen.getByText(en["pdf.precision.exact_region"])).toBeInTheDocument();
  expect(screen.getByRole("img")).toHaveAttribute("src", "blob:test-1");
});

test("approximate shows its reason and label", async () => {
  setup(result({ precision: "approximate_region", reason: "partial_boxes" }));
  expect(await screen.findByText(en["pdf.reason.partial_boxes"])).toBeInTheDocument();
  expect(screen.getByText(en["pdf.precision.approximate_region"])).toBeInTheDocument();
  expect(await screen.findAllByTestId("pdf-region")).toHaveLength(1);
});

test("page_only shows the page and no boxes", async () => {
  setup(
    result({ precision: "page_only", reason: "no_geometry", page_index: 2, regions: [] }),
    (req) =>
      new URL(req.url).pathname.endsWith("/pages")
        ? json({
            page_count: 3,
            pages: [{ page_index: 2, width_px: 100, height_px: 140, has_geometry: false }],
          })
        : undefined,
  );
  expect(await screen.findByText("Page only: page 3, no region")).toBeInTheDocument();
  await screen.findByRole("img");
  expect(screen.queryAllByTestId("pdf-region")).toHaveLength(0);
});

test("unavailable draws no boxes even if regions are present", async () => {
  setup(result({ precision: "unavailable", reason: "not_pdf" }));
  expect(await screen.findByText(en["pdf.precision.unavailable"])).toBeInTheDocument();
  expect(screen.queryAllByTestId("pdf-region")).toHaveLength(0);
  expect(screen.queryByRole("img")).toBeNull();
});

test("the Arabic UI keeps the figure ltr and positions boxes with left", async () => {
  await i18n.changeLanguage("ar");
  setup(result({}));
  const box = await screen.findByTestId("pdf-region");
  const figure = screen.getByTestId("pdf-page-figure");
  expect(figure).toHaveAttribute("dir", "ltr");
  expect(box.style.left).toBe("10%");
  expect(box.style.right).toBe("");
  expect(screen.getByText(ar["pdf.precision.exact_region"])).toBeInTheDocument();
  expect(screen.getByRole("img")).toHaveAttribute(
    "alt",
    ar["pdf.image.alt"].replace("{{page}}", "1"),
  );
});

test("the blob URL is revoked on unmount", async () => {
  const { unmount } = setup(result({}));
  await screen.findByRole("img");
  expect(revoke).not.toHaveBeenCalled();
  unmount();
  expect(revoke).toHaveBeenCalledWith("blob:test-1");
});

test("every fetch goes to the API base", async () => {
  const { urls } = setup(result({}));
  await screen.findByRole("img");
  expect(urls.length).toBeGreaterThanOrEqual(2);
  for (const u of urls) expect(new URL(u).origin).toBe(BASE);
});

test("a build POST error shows its code and starts no polling", async () => {
  const { methods } = setup(result({}), (req) => {
    if (req.method === "POST") {
      return json(
        { error: { code: "unsupported_media", message: "m", request_id: "r", retryable: false } },
        422,
      );
    }
    if (new URL(req.url).pathname.endsWith("/pages")) {
      return json(
        { error: { code: "no_page_set", message: "m", request_id: "r", retryable: false } },
        404,
      );
    }
    return undefined;
  });
  await screen.findByText(en["pdf.not_prepared"]);
  fireEvent.click(screen.getByRole("button", { name: en["pdf.prepare"] }));
  expect(await screen.findByText(/unsupported_media/)).toBeInTheDocument();
  await new Promise((r) => setTimeout(r, 40));
  expect(methods.some((m) => m.includes("/jobs/"))).toBe(false);
});

test("a succeeded job refreshes the page list and the image appears", async () => {
  let built = false;
  setup(result({}), (req) => {
    const path = new URL(req.url).pathname;
    if (req.method === "POST") {
      built = true;
      return json({ job_id: "j1", status: "queued" }, 202);
    }
    if (path.endsWith("/jobs/j1")) {
      return json({ job_id: "j1", status: "succeeded", error_code: null, attempt: 1 });
    }
    if (path.endsWith("/pages") && !built) {
      return json(
        { error: { code: "no_page_set", message: "m", request_id: "r", retryable: false } },
        404,
      );
    }
    return undefined;
  });
  fireEvent.click(await screen.findByRole("button", { name: en["pdf.prepare"] }));
  expect(await screen.findByRole("img")).toHaveAttribute("src", "blob:test-1");
});
