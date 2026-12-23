import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "../../App.tsx";
import { createApiClient } from "../../api/client.ts";
import { subscribeEvents, type SubscribeOptions } from "../../api/sse.ts";
import { PROJECT_ID } from "../../config.ts";
import { useLongWait } from "../../ask/useLongWait.ts";
import i18n from "../../i18n/index.ts";
import ar from "../../i18n/locales/ar.json";
import en from "../../i18n/locales/en.json";
import { FLOW_STEPS } from "../steps.ts";
import type { PipelineStatus } from "./live/steps.ts";

vi.mock("../../ask/useLongWait.ts", () => ({ useLongWait: vi.fn(() => false) }));
vi.mock("../../api/sse.ts", async (original) => ({
  ...(await original<typeof import("../../api/sse.ts")>()),
  subscribeEvents: vi.fn(),
}));

const AT = "2026-01-01T00:00:00Z";

/** Stored events, sent when the page subscribes; `opts` is kept to send more later. */
let sse: SubscribeOptions | null = null;
let seq = 0;
const send = (type: string, data: object = {}) => {
  seq += 1;
  const event = { type, seq, at: AT, run_id: "r1", contract_version: "1.2", data };
  sse?.onEvent({ id: String(seq), type: "message", data: JSON.stringify(event) });
};
const stage = (name: string, phase: string, over: object = {}) => {
  send("stage", { name, phase, ...over });
};
const RUN = {
  run_id: "r1",
  created_at: AT,
  actor: "a",
  question: "How often?",
  status: "answered",
  technique_id: "R02",
  estimated_max_usd: "0",
  cost_usd: "0",
  model_profile_id: null,
  local: true,
};
const withLastRun: Answer = (r) =>
  new URL(r.url).pathname.endsWith("/usage/runs")
    ? json({ items: [RUN], next_before: null, next_before_id: null })
    : undefined;

type Key = keyof typeof en;
const title = (id: string, dict: Record<string, string> = en) =>
  dict[`flow.step.${id}.title`] ?? "";

const STATUS: PipelineStatus = {
  contract_version: "1.0",
  at: AT,
  files: { count: 2, versions: 3, last_added_at: AT },
  reading: { files_read: 2, files_waiting: 0, pages: null, chars: 5400, blocks: 30 },
  index: {
    ready: {
      id: "i1",
      chunk_count: 41,
      files: 2,
      embedding_model: "embed-q",
      embedding_dim: 8,
      chunker_id: "C05",
      ready_at: AT,
      build_ms: 900,
    },
    building: null,
    files_not_indexed: 0,
  },
  jobs: [],
};

beforeEach(async () => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  sse = null;
  seq = 0;
  vi.mocked(subscribeEvents).mockReset().mockResolvedValue(undefined);
  vi.mocked(useLongWait).mockReset().mockReturnValue(false);
  await i18n.changeLanguage("en");
  // Numbers and turns are shown at once instead of animated.
  const real = window.matchMedia.bind(window);
  vi.spyOn(window, "matchMedia").mockImplementation((query) => ({
    ...real(query),
    matches: query.includes("reduced-motion"),
  }));
});
afterEach(() => {
  vi.restoreAllMocks();
});

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

type Answer = (request: Request) => Response | undefined;

function setup(answer: Answer = () => undefined, status: PipelineStatus | null = STATUS) {
  const calls: string[] = [];
  const fetchFn = async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(input, init);
    const path = new URL(request.url).pathname.replace(/^\/api\/v1\/projects\/[^/]+/, "");
    calls.push(`${request.method} ${path}`);
    const special = answer(request);
    if (special) return special;
    if (path === "/health") return json({ status: "ok", version: "0" });
    if (path === "/pipeline-status") return status === null ? json({}, 500) : json(status);
    if (path === "/api/v1/auth/me") return json({ mode: "dev", project_ids: [PROJECT_ID] });
    if (path === "/documents") return json({ items: [], offset: 0, limit: 100 });
    if (path === "/usage/runs") {
      return json({ items: [], next_before: null, next_before_id: null });
    }
    return json([]);
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: fetchFn });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={createMemoryHistory({ initialEntries: ["/flow"] })} />
    </QueryClientProvider>,
  );
  return calls;
}

const scene = async (dict: Record<string, string> = en) =>
  within(await screen.findByRole("region", { name: dict["flow.3d.title"] }));
type Scene = Awaited<ReturnType<typeof scene>>;
const label = (s: Scene, id: string, dict: Record<string, string> = en) =>
  within(s.getByRole("group", { name: dict["flow.page.steps"] })).getByRole("button", {
    name: new RegExp(title(id, dict)),
  });
const number = (el: HTMLElement) => within(el).queryByTestId("p3-number")?.textContent ?? null;
const heading = (s: Scene) =>
  s
    .getAllByRole("heading", { level: 3 })
    .map((h) => h.textContent)
    .join("|");

test("shows all 12 steps with the numbers the API reports, and nothing for the rest", async () => {
  setup();
  const s = await scene();
  const steps = within(s.getByRole("group", { name: en["flow.page.steps"] }));
  expect(steps.getAllByRole("button")).toHaveLength(FLOW_STEPS.length);
  await waitFor(() => {
    expect(number(label(s, "upload"))).toBe("2");
  });
  expect(number(label(s, "normalize"))).toBe("5.4K");
  expect(number(label(s, "index"))).toBe("41");
  for (const id of ["retrieve", "rerank", "pack", "generate", "validate", "evaluate"]) {
    expect(number(label(s, id))).toBeNull();
  }
  expect(document.querySelector(".p3-packet")).toBeNull(); // nothing runs, nothing moves
});

test("without the live numbers it says so and shows none", async () => {
  setup(undefined, null);
  const s = await scene();
  expect(await s.findByText(en["flow.live.problem.status"])).toBeInTheDocument();
  expect(s.queryAllByTestId("p3-number")).toEqual([]);
  expect(label(s, "upload")).toHaveAttribute("data-phase", "unknown");
});

test("a build shows saved of planned, moves, and is followed until the user picks a step", async () => {
  setup(undefined, {
    ...STATUS,
    index: {
      ...STATUS.index,
      building: { id: "i2", chunks_saved: 12, chunks_planned: 48, files: 3, started_at: AT },
    },
  });
  const s = await scene();
  await waitFor(() => {
    expect(number(label(s, "index"))).toBe("12/48");
  });
  expect(label(s, "index")).toHaveAttribute("data-phase", "running");
  expect(document.querySelectorAll(".p3-packet")).toHaveLength(1);
  expect(heading(s)).toBe(title("index"));
  fireEvent.click(label(s, "chunk"));
  expect(heading(s)).toBe(title("chunk"));
});

test("a click on a model shows its step and facts; previous and next walk around", async () => {
  setup();
  const s = await scene();
  const model = document.querySelector('polygon[data-step="index"]');
  if (!model) throw new Error("no model");
  fireEvent.click(model);
  expect(heading(s)).toBe(title("index"));
  expect(await s.findByText("embed-q")).toBeInTheDocument();
  expect(s.getByText("900 ms")).toBeInTheDocument();
  expect(s.getByRole("link")).toHaveAttribute("href", "/dev/pipelines");
  fireEvent.click(label(s, "upload"));
  fireEvent.click(s.getByRole("button", { name: en["flow.3d.prev"] }));
  expect(heading(s)).toBe(title("evaluate"));
  expect(s.getByText(en["flow.live.note.noTests"])).toBeInTheDocument();
});

test("new files can be made searchable; a member is told to ask an admin", async () => {
  const calls = setup(
    (r) =>
      r.method === "POST" && r.url.endsWith("/index-versions")
        ? json({ error: { code: "forbidden", message: "" } }, 403)
        : undefined,
    { ...STATUS, index: { ...STATUS.index, files_not_indexed: 2 } },
  );
  const s = await scene();
  fireEvent.click(await s.findByRole("button", { name: en["flow.live.indexNow"] }));
  expect(await s.findByText(en["flow.live.problem.admin"])).toBeInTheDocument();
  expect(calls.filter((c) => c === "POST /index-versions")).toHaveLength(1);
});

test("adding a file sends it, reads it, then indexes it", async () => {
  let added = false;
  let indexed = false;
  const calls = setup((r) => {
    if (r.method === "POST" && r.url.endsWith("/documents")) {
      added = true;
      return json({ document_id: "d", version_id: "v", deduplicated: false }, 201);
    }
    if (r.method === "POST" && r.url.endsWith("/extractions")) {
      return json({ job_id: "j", status: "queued" }, 202);
    }
    if (r.method === "POST" && r.url.endsWith("/index-versions")) {
      indexed = true;
      return json({ job_id: "k", status: "queued" }, 202);
    }
    if (r.url.endsWith("/pipeline-status")) {
      return json({
        ...STATUS,
        files: { ...STATUS.files, count: added ? 3 : 2 },
        index: { ...STATUS.index, files_not_indexed: added && !indexed ? 1 : 0 },
      });
    }
    return undefined;
  });
  const s = await scene();
  const input = document.querySelector('input[type="file"]');
  if (!input) throw new Error("no file input");
  fireEvent.change(input, { target: { files: [new File(["x"], "a.txt")] } });
  await waitFor(() => {
    expect(calls).toContain("POST /index-versions");
  });
  const posts = calls.filter((c) => c.startsWith("POST /") && !c.includes("auth"));
  expect(posts).toEqual([
    "POST /documents",
    "POST /documents/d/versions/v/extractions",
    "POST /index-versions",
  ]);
  await waitFor(() => {
    expect(number(label(s, "upload"))).toBe("3");
  });
});

test("when the live numbers stop coming, nothing keeps moving", async () => {
  let down = false;
  const building = { id: "i2", chunks_saved: 12, chunks_planned: 48, files: 3, started_at: AT };
  setup((r) =>
    r.url.endsWith("/pipeline-status")
      ? down
        ? json({}, 500)
        : json({ ...STATUS, index: { ...STATUS.index, building } })
      : undefined,
  );
  const s = await scene();
  await waitFor(() => {
    expect(document.querySelector(".p3-packet")).not.toBeNull();
  });
  down = true;
  expect(
    await s.findByText(en["flow.live.problem.status"], {}, { timeout: 3000 }),
  ).toBeInTheDocument();
  expect(document.querySelector(".p3-packet")).toBeNull();
  expect(label(s, "index")).toHaveAttribute("data-phase", "unknown");
});

test("a file whose own reading job failed says so and is not indexed", async () => {
  const calls = setup((r) => {
    if (r.method === "POST" && r.url.endsWith("/documents")) {
      return json({ document_id: "d", version_id: "v", deduplicated: false }, 201);
    }
    if (r.method === "POST" && r.url.endsWith("/extractions")) {
      return json({ job_id: "mine", status: "queued" }, 202);
    }
    if (r.url.endsWith("/pipeline-status")) {
      const job = { job_type: "extraction.run", attempt: 1, error_code: null, created_at: AT };
      return json({
        ...STATUS,
        jobs: [
          { ...job, job_id: "other", status: "succeeded", updated_at: AT },
          { ...job, job_id: "mine", status: "failed", updated_at: AT },
        ],
      });
    }
    return undefined;
  });
  const s = await scene();
  const input = document.querySelector('input[type="file"]');
  if (!input) throw new Error("no file input");
  fireEvent.change(input, { target: { files: [new File(["x"], "a.txt")] } });
  expect(await s.findByText(en["flow.live.problem.read"])).toBeInTheDocument();
  expect(calls).not.toContain("POST /index-versions");
});

test("a refused file says why", async () => {
  setup((r) =>
    r.method === "POST" && r.url.endsWith("/documents")
      ? json({ error: { code: "unsupported_media_type", message: "" } }, 415)
      : undefined,
  );
  const s = await scene();
  const input = document.querySelector('input[type="file"]');
  if (!input) throw new Error("no file input");
  fireEvent.change(input, { target: { files: [new File(["x"], "a.docx")] } });
  expect(await s.findByText(en["files.upload.err.type"])).toBeInTheDocument();
});

test("a silent question is explained; a replay is not awaited", async () => {
  vi.mocked(useLongWait).mockImplementation((news) => news !== null);
  vi.mocked(subscribeEvents).mockImplementation((opts) => {
    sse = opts;
    stage("retrieving", "started");
    if (opts.url.includes("/r1/")) send("run_cancelled");
    return new Promise((resolve) => {
      if (opts.url.includes("/r1/")) resolve();
    });
  });
  setup((r) => {
    if (r.url.endsWith("/runs:estimate")) return json({ error: { code: "x", message: "" } }, 500);
    if (r.url.endsWith("/runs:stream")) return json({ run_id: "live" }, 202);
    if (r.url.endsWith("/controls"))
      return json({ can_admin: false, contract_version: "1.0", items: [] });
    return withLastRun(r);
  });
  const s = await scene();
  fireEvent.click(await s.findByRole("button", { name: en["flow.live.replay"] }));
  expect(await s.findByText(/^Replay of your question/)).toBeInTheDocument();
  expect(s.queryByText(en["ask.slow"])).toBeNull();
  fireEvent.change(s.getByLabelText(en["ask.question.label"]), { target: { value: "Hi?" } });
  fireEvent.click(s.getByRole("button", { name: en["ask.ask"] }));
  expect(await s.findByText(en["ask.slow"])).toBeInTheDocument();
});

test("a known file whose old reading failed long ago is reported, not skipped", async () => {
  const calls = setup((r) => {
    if (r.method === "POST" && r.url.endsWith("/documents")) {
      return json({ document_id: "d", version_id: "v", deduplicated: true });
    }
    if (r.method === "POST" && r.url.endsWith("/extractions")) {
      return json({ job_id: "old", status: "failed" }, 202);
    }
    return undefined;
  });
  const s = await scene();
  const input = document.querySelector('input[type="file"]');
  if (!input) throw new Error("no file input");
  fireEvent.change(input, { target: { files: [new File(["x"], "a.txt")] } });
  expect(await s.findByText(en["flow.live.problem.read"])).toBeInTheDocument();
  expect(calls).not.toContain("POST /index-versions");
});

test("a replay shows the stored numbers, the answer and that it is a replay", async () => {
  vi.mocked(subscribeEvents).mockImplementation((opts) => {
    sse = opts;
    stage("retrieving", "started");
    stage("understanding", "started");
    stage("understanding", "finished", { elapsed_ms: 30 });
    stage("retrieving", "finished", { elapsed_ms: 12, items_found: 5, files: 2 });
    stage("picking", "started");
    stage("picking", "finished", { elapsed_ms: 3, items_found: 5, items_kept: 4 });
    stage("generating", "started");
    stage("generating", "finished", { elapsed_ms: 900, input_tokens: 70, output_tokens: 9 });
    stage("checking_citations", "started");
    stage("checking_citations", "finished", { elapsed_ms: 2, items_found: 1 });
    send("run_completed", {
      response: {
        run_id: "r1",
        status: "answered",
        answer: "Every 17 minutes. [S1]",
        citations: [],
        evidence: [{ marker: "S1", rank: 1, score: 0.8, used: true, anchors: [] }],
        usage: { estimated_cost_usd: "0" },
      },
    });
    return Promise.resolve();
  });
  setup(withLastRun);
  const s = await scene();
  fireEvent.click(await s.findByRole("button", { name: en["flow.live.replay"] }));
  expect(await s.findByText(/^Replay of your question/)).toBeInTheDocument();
  expect(await s.findByText("Every 17 minutes. [S1]", {}, { timeout: 4000 })).toBeInTheDocument();
  expect(number(label(s, "retrieve"))).toBe("5");
  expect(number(label(s, "pack"))).toBe("4/5");
  expect(number(label(s, "generate"))).toBe("9");
  expect(label(s, "rerank")).toHaveAttribute("data-phase", "unused");
  expect(s.getByText("900 ms")).toBeInTheDocument();
  expect(document.querySelector(".p3-packet")).toBeNull();
}, 10_000);

test("stored events without an end are not played", async () => {
  vi.mocked(subscribeEvents).mockImplementation((opts) => {
    sse = opts;
    stage("retrieving", "started");
    return Promise.resolve();
  });
  setup(withLastRun);
  const s = await scene();
  fireEvent.click(await s.findByRole("button", { name: en["flow.live.replay"] }));
  expect(await s.findByText(en["flow.live.problem.replay"])).toBeInTheDocument();
  expect(label(s, "retrieve")).toHaveAttribute("data-phase", "empty");
});

test("turning redraws the scene, reset brings the start view back, motion can be paused", async () => {
  setup();
  const s = await scene();
  await waitFor(() => {
    expect(number(label(s, "index"))).toBe("41");
  });
  const shape = () => document.querySelector('polygon[data-step="index"]')?.getAttribute("points");
  const start = shape();
  fireEvent.click(s.getByRole("button", { name: en["flow.3d.turnLeft"] }));
  expect(shape()).not.toBe(start);
  fireEvent.click(s.getByRole("button", { name: en["flow.3d.reset"] }));
  expect(shape()).toBe(start);
  fireEvent.click(s.getByRole("button", { name: en["flow.3d.pause"] }));
  expect(document.querySelector(".p3-paused")).not.toBeNull();
  expect(s.getByRole("button", { name: en["flow.3d.play"] })).toBeInTheDocument();
});

test("a drag turns the scene, picks nothing, and ends when the button is up", async () => {
  setup();
  const s = await scene();
  await waitFor(() => {
    expect(number(label(s, "index"))).toBe("41");
  });
  const area = s.getByRole("group", { name: en["flow.page.steps"] });
  area.setPointerCapture = vi.fn();
  const shape = () => document.querySelector('polygon[data-step="index"]')?.getAttribute("points");
  const at = (x: number, over: object = {}) => ({
    pointerId: 1,
    isPrimary: true,
    button: 0,
    buttons: 1,
    clientX: x,
    clientY: 50,
    ...over,
  });
  const model = document.querySelector('polygon[data-step="chunk"]');
  if (!model) throw new Error("no model");
  const start = shape();
  fireEvent.pointerDown(model, at(100));
  fireEvent.pointerMove(area, at(180, { pointerId: 2, isPrimary: false }));
  expect(shape()).toBe(start); // a second finger does not turn it
  fireEvent.pointerMove(area, at(180));
  const turned = shape();
  expect(turned).not.toBe(start);
  fireEvent.pointerUp(area, at(180, { buttons: 0 }));
  fireEvent.click(model);
  expect(heading(s)).toBe(title("upload"));

  // Released outside before the drag began: coming back must not turn the scene.
  fireEvent.pointerDown(model, at(100));
  fireEvent.pointerMove(area, at(200, { buttons: 0 }));
  fireEvent.pointerMove(area, at(260, { buttons: 0 }));
  expect(shape()).toBe(turned);
});

test("Arabic uses the Arabic names and runs from right to left", async () => {
  await i18n.changeLanguage("ar");
  setup();
  const s = await scene(ar);
  const at = (id: string) =>
    Number(
      /translate\((-?[\d.]+)px/.exec(label(s, id, ar).closest("li")?.style.transform ?? "")?.[1],
    );
  expect(at("upload")).toBeGreaterThan(at("index"));
});

test("every text of the scene exists in both languages", () => {
  const keys = (Object.keys(en) as Key[]).filter((k) => /^flow\.(3d|live)\./.test(k));
  expect(keys.length).toBeGreaterThan(60);
  for (const k of keys) expect(ar[k]).toMatch(/[\u0600-\u06ff]/);
});
