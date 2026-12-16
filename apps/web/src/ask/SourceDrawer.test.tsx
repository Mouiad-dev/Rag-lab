import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useRef, useState } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import { createApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import SourceDrawer from "./SourceDrawer.tsx";

type Citation = components["schemas"]["Citation"];

const BASE = `/api/v1/projects/${PROJECT_ID}`;
const DOC = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
const DV = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";
const VIEW = "ffffffff-ffff-4fff-8fff-ffffffffffff";
const IMG = "<img src=x onerror=alert(1)>";

// An Arabic word and an emoji sit before the range: the emoji is one code point, two UTF-16 units.
const WORD = "\u0645\u0631\u062d\u0628\u0627";
const EMOJI = "\u{1F600}";
const HEAD = "Intro";
const BODY = `${WORD} ${EMOJI} the cat sat; the cat ran.`;
const RANGE = { start: 21, end: 28 }; // the second "the cat", counted in code points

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

function viewBody(body: string) {
  return {
    id: VIEW,
    document_id: DOC,
    document_version_id: DV,
    canonical_text: HEAD + body,
    blocks: [
      {
        block_id: "blk-h",
        ordinal: 0,
        kind: "heading",
        start: 0,
        end: HEAD.length,
        page_index: 0,
        heading_level: 1,
        section_path: [HEAD],
      },
      {
        block_id: "blk-b",
        ordinal: 1,
        kind: "paragraph",
        start: HEAD.length,
        end: HEAD.length + Array.from(body).length,
        page_index: 0,
        section_path: ["Top", HEAD],
        heading_level: null,
      },
    ],
  };
}

function makeAnchor(over: Record<string, unknown> = {}) {
  return {
    anchor_id: "anc-x",
    block_id: "blk-b",
    contract_version: "1.1",
    exact: "the cat",
    precision: "exact_text",
    regions: [],
    section_path: [HEAD],
    page_index: 2,
    text_range: RANGE,
    source: { document_id: DOC, document_version_id: DV, extraction_view_id: VIEW },
    ...over,
  };
}

function cite(over: Record<string, unknown> = {}): Citation {
  return { marker: "S1", anchors: [makeAnchor(over)] } as unknown as Citation;
}

function handler(opts: { body?: string; viewStatus?: number } = {}) {
  return (req: Request): Response => {
    const path = new URL(req.url).pathname;
    if (path === `${BASE}/views/${VIEW}`) {
      if (opts.viewStatus) return json({ detail: "too large" }, opts.viewStatus);
      return json(viewBody(opts.body ?? BODY));
    }
    if (path === `${BASE}/documents/${DOC}/versions`) {
      return json([{ version_id: DV, original_filename: "notes.txt", version_number: 1 }]);
    }
    return json({}, 404);
  };
}

function Host({
  citation,
  fetchImpl,
  onClose,
}: {
  citation: Citation;
  fetchImpl: (req: Request) => Response;
  onClose: () => void;
}) {
  const [open, setOpen] = useState<Citation | null>(null);
  const chip = useRef<HTMLButtonElement | null>(null);
  const [client] = useState(() =>
    createApiClient({
      baseUrl: "http://localhost",
      fetch: (req) => Promise.resolve(fetchImpl(req as Request)),
    }),
  );
  return (
    <>
      <button
        ref={chip}
        type="button"
        onClick={() => {
          setOpen(citation);
        }}
      >
        chip
      </button>
      <SourceDrawer
        client={client}
        citation={open}
        number={1}
        total={3}
        returnFocus={chip}
        onClose={() => {
          setOpen(null);
          onClose();
        }}
      />
    </>
  );
}

async function setup(
  citation: Citation,
  fetchImpl: (req: Request) => Response = handler(),
  onClose: () => void = () => undefined,
) {
  const root = createRootRoute({
    component: () => <Host citation={citation} fetchImpl={fetchImpl} onClose={onClose} />,
  });
  const file = createRoute({
    getParentRoute: () => root,
    path: "/documents/$documentId/versions/$versionId",
    component: () => null,
  });
  const router = createRouter({
    routeTree: root.addChildren([file]),
    history: createMemoryHistory({ initialEntries: ["/"] }),
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  const chip = await screen.findByRole("button", { name: "chip" });
  fireEvent.click(chip);
  return chip;
}

test("opens with file name, page, count and the heading", async () => {
  await setup(cite());
  expect(await screen.findByText("notes.txt \u00b7 page 3")).toBeInTheDocument();
  expect(screen.getByText("Source 1 of 3")).toBeInTheDocument();
  expect(await screen.findByText(HEAD, { selector: "p" })).toBeInTheDocument();
});

test("page_label wins over page_index", async () => {
  await setup(cite({ page_label: "iv" }));
  expect(await screen.findByText("notes.txt \u00b7 page iv")).toBeInTheDocument();
});

test("the mark is the code-point slice, and only the anchored repeat is marked", async () => {
  await setup(cite());
  const mark = await waitFor(() => {
    const m = document.querySelector("mark");
    if (!m) throw new Error("no mark yet");
    return m;
  });
  const chars = Array.from(BODY);
  expect(mark.textContent).toBe(chars.slice(RANGE.start, RANGE.end).join(""));
  expect(mark.textContent).toBe("the cat");
  expect(document.querySelectorAll("mark")).toHaveLength(1);
  // The first "the cat" is part of the text before the mark, not marked.
  const before = mark.previousSibling?.textContent ?? "";
  expect(before).toBe(`${WORD} ${EMOJI} the cat sat; `);
  expect(mark.nextSibling?.textContent).toBe(" ran.");
});

test("source text with markup renders as text and creates no element", async () => {
  const body = `${IMG} hello`;
  const start = Array.from(`${IMG} `).length;
  await setup(cite({ text_range: { start, end: start + 5 }, exact: "hello" }), handler({ body }));
  const mark = await waitFor(() => {
    const m = document.querySelector("mark");
    if (!m) throw new Error("no mark yet");
    return m;
  });
  expect(mark.textContent).toBe("hello");
  expect(screen.getByText(IMG, { exact: false })).toBeInTheDocument();
  expect(document.querySelector("img")).toBeNull();
});

test("Esc closes the drawer and focus returns to the chip", async () => {
  const onClose = vi.fn();
  const chip = await setup(cite(), handler(), onClose);
  const dialog = await screen.findByRole("dialog");
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => {
    expect(onClose).toHaveBeenCalledTimes(1);
  });
  await waitFor(() => {
    expect(chip).toHaveFocus();
  });
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("the close button closes it and focus returns to the chip", async () => {
  const onClose = vi.fn();
  const chip = await setup(cite(), handler(), onClose);
  fireEvent.click(await screen.findByRole("button", { name: "Close source" }));
  await waitFor(() => {
    expect(onClose).toHaveBeenCalledTimes(1);
  });
  await waitFor(() => {
    expect(chip).toHaveFocus();
  });
});

test("a view that is too large shows the exact words, all marked, with a note", async () => {
  await setup(cite(), handler({ viewStatus: 413 }));
  expect(await screen.findByText("We could not load the full page.")).toBeInTheDocument();
  const marks = document.querySelectorAll("mark");
  expect(marks).toHaveLength(1);
  expect(marks[0]?.textContent).toBe("the cat");
});

test("an out-of-bounds range marks nothing and says so", async () => {
  await setup(cite({ text_range: { start: 5, end: 9999 } }));
  expect(await screen.findByText("We could not mark the exact words.")).toBeInTheDocument();
  expect(document.querySelector("mark")).toBeNull();
});

test("Open file links to the file view with view, block, start and end", async () => {
  await setup(cite());
  const link = await screen.findByRole("link", { name: "Open file" });
  const href = link.getAttribute("href") ?? "";
  expect(href.startsWith(`/documents/${DOC}/versions/${DV}`)).toBe(true);
  const q = new URL(href, "http://x").searchParams;
  expect(q.get("view")).toBe(VIEW);
  expect(q.get("block")).toBe("blk-b");
  expect(q.get("start")).toBe("21");
  expect(q.get("end")).toBe("28");
});

test("renders Arabic labels", async () => {
  await i18n.changeLanguage("ar");
  await setup(cite());
  expect(await screen.findByRole("button", { name: ar["ask.source.close"] })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: ar["ask.source.open_file"] })).toBeInTheDocument();
  const count = ar["ask.source.count"].replace("{{n}}", "1").replace("{{total}}", "3");
  expect(screen.getByText(count)).toBeInTheDocument();
});

test("an anchor with no exact text and no loaded view renders nothing but the note", async () => {
  await setup(cite({ exact: null }), handler({ viewStatus: 413 }));
  expect(await screen.findByText("We could not load the full page.")).toBeInTheDocument();
  expect(screen.getByText("We could not mark the exact words.")).toBeInTheDocument();
  expect(document.querySelector("mark")).toBeNull();
});

test("a missing block with no exact text renders nothing but the note", async () => {
  await setup(cite({ block_id: "blk-none", exact: null }));
  expect(await screen.findByText("We could not mark the exact words.")).toBeInTheDocument();
  expect(document.querySelector("mark")).toBeNull();
});

test("a block with a negative start is unmarkable", async () => {
  const fetchImpl = (req: Request): Response => {
    const res = handler()(req);
    if (new URL(req.url).pathname !== `${BASE}/views/${VIEW}`) return res;
    const v = viewBody(BODY);
    v.blocks[1] = { ...v.blocks[1], start: -3 } as (typeof v.blocks)[number];
    return json(v);
  };
  await setup(cite(), fetchImpl);
  expect(await screen.findByText("We could not mark the exact words.")).toBeInTheDocument();
  expect(document.querySelector("mark")).toBeNull();
});
