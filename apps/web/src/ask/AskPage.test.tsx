import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import { useLongWait } from "./useLongWait.ts";

vi.mock("./useLongWait.ts", () => ({ useLongWait: vi.fn(() => false) }));

const cfg = vi.hoisted(() => ({ id: "33333333-3333-4333-8333-333333333333" }));
vi.mock("../config.ts", () => ({
  get PROJECT_ID() {
    return cfg.id;
  },
}));

const PROJECT_A = "33333333-3333-4333-8333-333333333333";
const PROJECT_B = "44444444-4444-4444-8444-444444444444";
const IV = "11111111-1111-4111-8111-111111111111";
const DOC = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DV = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const VIEW = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const RUN = "run-9";
const ARABIC = new RegExp(`[${String.fromCharCode(0x600)}-${String.fromCharCode(0x6ff)}]`);

const enc = new TextEncoder();

beforeEach(async () => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  cfg.id = PROJECT_A;
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function anchor() {
  return {
    anchor_id: "anc-1",
    block_id: "blk-7",
    contract_version: "1.1",
    exact: "Paris is the capital of France.",
    precision: "exact_text",
    regions: [],
    text_range: { start: 0, end: 5 },
    source: { document_id: DOC, document_version_id: DV, extraction_view_id: VIEW },
  };
}

function frame(seq: number, type: string, data: unknown): string {
  const event = {
    at: "2026-01-01T00:00:00Z",
    contract_version: "1.2",
    run_id: RUN,
    seq,
    type,
    data,
  };
  return `id: ${String(seq)}\nevent: ${type}\ndata: ${JSON.stringify(event)}\n\n`;
}

function response(cost: string | null) {
  return {
    contract_version: "1.2",
    run_id: RUN,
    status: "answered",
    answer: "Paris is the capital [S1] and big [S2].",
    citations: [{ marker: "S1", anchors: [anchor()] }],
    evidence: [],
    pins: {},
    usage: { estimated_cost_usd: cost },
    warnings: [],
  };
}

const stage = (seq: number, name: string, phase: "started" | "finished", extra = {}) =>
  frame(seq, "stage", { name, phase, ...extra });

interface Live {
  response: Response;
  push: (text: string) => void;
}

function liveStream(): Live {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c;
    },
  });
  return {
    response: new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } }),
    push: (text) => {
      act(() => {
        controller.enqueue(enc.encode(text));
      });
    },
  };
}

function fixedStream(text: string): Response {
  return new Response(
    new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(enc.encode(text));
        c.close();
      },
    }),
    { status: 200, headers: { "content-type": "text/event-stream" } },
  );
}

function readyVersion(state = "ready") {
  return {
    id: IV,
    chunker_id: "C01",
    chunker_version: "1",
    embedding_model: "embed-x",
    embedding_provider: "ollama",
    embedding_key: "k",
    embedding_dim: 4,
    extraction_view_count: 1,
    chunk_count: 42,
    state,
    ready_at: "2026-01-01T00:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
  };
}

function estimateBody(total: string | null, blocked = false) {
  return {
    blocked_by_cap: blocked,
    contract_version: "1.0",
    monthly_cap_usd: null,
    paid_steps: 0,
    steps: [],
    total_max_usd: total,
  };
}

function summaryBody(today: string, month: string, unknown = { today: 0, month: 0 }) {
  return {
    contract_version: "1.0",
    daily: [],
    days: 7,
    month: {
      cap_spent_usd: month,
      cost_usd: month,
      monthly_cap_usd: null,
      questions: 2,
      unknown_cost: unknown.month,
    },
    per_question_usd: null,
    today: { cost_usd: today, questions: 1, unknown_cost: unknown.today },
    who: "mine",
  };
}

function setup(
  opts: {
    versions?: unknown[];
    cancelReply?: () => Response;
    estimate?: () => Response;
    startReply?: () => Response;
    summary?: () => Response;
    controls?: unknown;
    controlsError?: boolean;
  } = {},
) {
  const starts: unknown[] = [];
  const cancels: string[] = [];
  const stub: typeof globalThis.fetch = async (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const path = new URL(req.url).pathname;
    if (path.endsWith("/health")) return json({ status: "ok", version: "1.0.0" });
    if (path.endsWith("/controls")) {
      if (opts.controlsError) return json({ error: { code: "controls_failed" } }, 500);
      return json(opts.controls ?? { can_admin: false, contract_version: "1.0", items: [] });
    }
    if (path.endsWith("/index-versions")) return json(opts.versions ?? [readyVersion()]);
    if (path.endsWith("/runs:estimate"))
      return (opts.estimate ?? (() => json(estimateBody("0"))))();
    if (path.endsWith("/usage/summary")) {
      return (opts.summary ?? (() => json(summaryBody("0.5000", "3.2500"))))();
    }
    if (path.endsWith("/runs:stream")) {
      starts.push(await req.json());
      return (opts.startReply ?? (() => json({ run_id: RUN }, 202)))();
    }
    if (path.endsWith("/cancel")) {
      cancels.push(path);
      return (opts.cancelReply ?? (() => json({ run_id: RUN, status: "run_cancelled" })))();
    }
    return json({ error: { code: "not_found" } }, 404);
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: ["/"] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} />
    </QueryClientProvider>,
  );
  return { starts, cancels };
}

interface SseCall {
  url: string;
  lastEventId: string | null;
}

function stubSse(handler: (call: SseCall, n: number) => Response) {
  const calls: SseCall[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      const headers = (init?.headers ?? {}) as Record<string, string>;
      const call = { url, lastEventId: headers["Last-Event-ID"] ?? null };
      calls.push(call);
      return Promise.resolve(handler(call, calls.length));
    }),
  );
  return calls;
}

async function waitReady() {
  const input = await screen.findByLabelText(en["ask.question.label"]);
  await waitFor(() => {
    expect(screen.getByRole("button", { name: en["ask.ask"] })).toBeInTheDocument();
  });
  return input;
}

async function ask(question = "What is the capital of France?") {
  const input = await waitReady();
  fireEvent.change(input, { target: { value: question } });
  await waitFor(() => {
    expect(screen.getByRole("button", { name: en["ask.ask"] })).toBeEnabled();
  });
  fireEvent.click(screen.getByRole("button", { name: en["ask.ask"] }));
}

function stopTexts(): string[] {
  const flow = screen.getByLabelText(en["ask.flow.label"]);
  return within(flow)
    .getAllByRole("listitem")
    .map((li) => li.textContent ?? "");
}

const after = () => screen.getByTestId("after-value").textContent;

test("stops go waiting, running, done and After shows counting then Free", async () => {
  const live = liveStream();
  stubSse(() => live.response);
  const { starts } = setup();
  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(en["ask.title"]);
  await ask();
  await screen.findByTestId("after-card");
  expect(starts[0]).toMatchObject({
    technique_id: "R02",
    index_version_id: IV,
    k: 5,
    question: "What is the capital of France?",
  });
  const asked = screen.getByRole("heading", { level: 1 });
  expect(asked).toHaveTextContent("What is the capital");
  expect(asked).not.toHaveAttribute("dir");
  expect(asked.querySelector("bdi")).toHaveTextContent("What is the capital");
  expect(stopTexts().every((s) => s.includes(en["ask.flow.waiting"]))).toBe(true);
  expect(after()).toBe(en["ask.flow.counting"]);
  live.push(frame(1, "run_started", {}) + stage(2, "understanding", "started"));
  await waitFor(() => {
    expect(stopTexts()[0]).toContain(en["ask.flow.running"]);
  });
  expect(screen.getByText(/Working on it\.\.\. now: Understand/)).toBeInTheDocument();
  live.push(
    stage(3, "understanding", "finished", { cost_usd: "0" }) + stage(4, "retrieving", "started"),
  );
  await waitFor(() => {
    expect(stopTexts()[0]).toContain(en["ask.flow.done"]);
  });
  expect(stopTexts()[1]).toContain(en["ask.flow.running"]);
  expect(after()).toBe(en["ask.flow.counting"]);
  live.push(
    frame(5, "answer_delta", { text: "Draft <b>x</b>" }) +
      frame(6, "run_completed", { response: response("0") }),
  );
  await waitFor(() => {
    expect(after()).toBe(en["ask.flow.free"]);
  });
  // Understand and Search ran; the stops that never started are closed as not used.
  expect(stopTexts()[0]).toContain(en["ask.flow.done"]);
  expect(stopTexts()[1]).toContain(en["ask.flow.done"]);
  expect(stopTexts()[4]).toContain(en["ask.flow.skipped"]);
  // Marker S1 is cited (chip), S2 is not (plain text).
  expect(screen.getByTestId("answer-text")).toHaveTextContent("and big [S2].");
  expect(screen.getAllByRole("button", { name: "Show source 1" })[0]?.textContent).toBe("1");
  expect(screen.getByRole("button", { name: en["ask.askAgain"] })).toBeInTheDocument();
  expect(window.sessionStorage.getItem(`rf.ask.${PROJECT_A}`)).toBeNull();
});

test("Ask uses the sources_to_read control as k", async () => {
  stubSse(() => liveStream().response);
  const { starts } = setup({
    controls: {
      can_admin: false,
      contract_version: "1.0",
      items: [{ id: "sources_to_read", value: "8" }],
    },
  });
  await ask();
  await waitFor(() => expect(starts).toHaveLength(1));
  expect(starts[0]).toMatchObject({ k: 8 });
});

test("Ask uses ASK_K when the controls query fails", async () => {
  stubSse(() => liveStream().response);
  const { starts } = setup({ controlsError: true });
  await ask();
  await waitFor(() => expect(starts).toHaveLength(1));
  expect(starts[0]).toMatchObject({ k: 5 });
});

test.each(["0", "2.5"])("Ask uses ASK_K when sources_to_read is %s", async (value) => {
  stubSse(() => liveStream().response);
  const { starts } = setup({
    controls: {
      can_admin: false,
      contract_version: "1.0",
      items: [{ id: "sources_to_read", value }],
    },
  });
  await ask();
  await waitFor(() => expect(starts).toHaveLength(1));
  expect(starts[0]).toMatchObject({ k: 5 });
});

test.each([
  [null, "unknown"],
  ["0.00310", "$0.0031"],
] as const)("After for cost %s shows %s", async (cost, shown) => {
  stubSse(() => fixedStream(frame(1, "run_completed", { response: response(cost) })));
  setup();
  await ask();
  await waitFor(() => {
    expect(after()).toBe(shown);
  });
});

test("After keeps the dollar sign left of the amount in Arabic", async () => {
  stubSse(() => fixedStream(frame(1, "run_completed", { response: response("0.00310") })));
  setup();
  await ask();
  await waitFor(() => {
    expect(after()).toBe("$0.0031");
  });
  await act(async () => {
    await i18n.changeLanguage("ar");
  });
  expect(after()).toBe("\u2066$0.0031\u2069");
});

test("run_failed marks the running stop failed and shows the error", async () => {
  stubSse(() =>
    fixedStream(
      frame(1, "run_started", {}) +
        stage(2, "understanding", "started") +
        frame(3, "run_failed", { code: "provider_unavailable" }),
    ),
  );
  setup();
  await ask();
  expect(await screen.findByText(en["assistant.error.provider_unavailable"])).toBeInTheDocument();
  expect(stopTexts()[0]).toContain(en["ask.flow.failed"]);
  expect(after()).toBe(en["ask.flow.unknown"]);
});

test("a chip opens the source drawer; Esc closes it and focus returns to the chip", async () => {
  stubSse(() => fixedStream(frame(1, "run_completed", { response: response("0") })));
  setup();
  await ask();
  const chip = (await screen.findAllByRole("button", { name: "Show source 1" }))[0];
  expect(chip).toBeDefined();
  chip?.focus();
  fireEvent.click(chip as HTMLElement);
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("Source 1 of 1");
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  await waitFor(() => {
    expect(chip).toHaveFocus();
  });
});

test("a reload resumes without Last-Event-ID and rebuilds all stops", async () => {
  window.sessionStorage.setItem(
    `rf.ask.${PROJECT_A}`,
    JSON.stringify({ run_id: RUN, lastSeq: 4, question: "Stored question?", technique_id: "R01" }),
  );
  const calls = stubSse(() =>
    fixedStream(
      frame(1, "run_started", {}) +
        stage(2, "understanding", "started") +
        stage(3, "understanding", "finished") +
        stage(4, "retrieving", "started") +
        stage(5, "retrieving", "finished") +
        stage(6, "picking", "started") +
        stage(7, "picking", "finished") +
        stage(8, "generating", "started") +
        stage(9, "generating", "finished") +
        stage(10, "checking_citations", "started") +
        stage(11, "checking_citations", "finished") +
        frame(12, "run_completed", { response: response("0") }),
    ),
  );
  setup();
  await waitFor(() => {
    expect(after()).toBe(en["ask.flow.free"]);
  });
  expect(calls[0]?.lastEventId).toBeNull();
  expect(calls[0]?.url).toContain(`/projects/${PROJECT_A}/runs/${RUN}/events`);
  expect(stopTexts()).toHaveLength(5);
  expect(stopTexts().every((s) => s.includes(en["ask.flow.done"]))).toBe(true);
  // The question and the technique sent with the run come back from storage.
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Stored question?");
  expect(screen.queryByText(en["ask.title"])).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "See what Search did" }));
  expect(within(screen.getByLabelText(en["ask.flow.label"])).getByText("R01")).toBeInTheDocument();
});

test("never resumes another project's run", async () => {
  cfg.id = PROJECT_B;
  window.sessionStorage.setItem(`rf.ask.${PROJECT_A}`, JSON.stringify({ run_id: RUN, lastSeq: 1 }));
  const calls = stubSse(() => fixedStream(""));
  setup();
  await screen.findByLabelText(en["ask.question.label"]);
  expect(calls.filter((c) => c.url.includes("/events"))).toHaveLength(0);
});

test("no ready index sends R01 and shows the hint with a files link", async () => {
  stubSse(() => liveStream().response);
  const { starts } = setup({ versions: [readyVersion("building")] });
  expect(await screen.findByText(en["ask.noFiles"], { exact: false })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: en["ask.noFiles.link"] })).toHaveAttribute(
    "href",
    "/files",
  );
  const input = screen.getByLabelText(en["ask.question.label"]);
  fireEvent.change(input, { target: { value: "hello" } });
  fireEvent.click(screen.getByRole("button", { name: en["ask.ask"] }));
  await waitFor(() => {
    expect(starts).toHaveLength(1);
  });
  expect(starts[0]).toMatchObject({ technique_id: "R01", question: "hello" });
  expect(starts[0]).not.toHaveProperty("index_version_id");
});

test("Enter sends, but not while an IME is composing; an over-long question cannot send", async () => {
  stubSse(() => liveStream().response);
  const { starts } = setup();
  const input = await waitReady();
  fireEvent.change(input, { target: { value: "hi" } });
  await waitFor(() => {
    expect(screen.getByRole("button", { name: en["ask.ask"] })).toBeEnabled();
  });
  fireEvent.keyDown(input, { key: "Enter", isComposing: true });
  expect(starts).toHaveLength(0);
  fireEvent.change(input, { target: { value: "x".repeat(2001) } });
  expect(screen.getByRole("button", { name: en["ask.ask"] })).toBeDisabled();
  expect(screen.getByRole("alert")).toHaveTextContent("2000");
  fireEvent.change(input, { target: { value: "hi" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => {
    expect(starts).toHaveLength(1);
  });
});

test("the h1 renders in English and in Arabic with rtl", async () => {
  setup();
  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(
    "Ask about your files",
  );
  await act(async () => {
    await i18n.changeLanguage("ar");
  });
  const h1 = await screen.findByRole("heading", { level: 1 });
  expect(h1.textContent).toMatch(ARABIC);
  expect(document.documentElement.dir).toBe("rtl");
});

test("the streaming draft is plain text, never markup", async () => {
  const live = liveStream();
  stubSse(() => live.response);
  setup();
  await ask();
  live.push(
    frame(1, "run_started", {}) +
      stage(2, "generating", "started") +
      frame(3, "answer_delta", { text: "<b>x</b>" }),
  );
  const draft = await screen.findByTestId("draft");
  expect(draft).toHaveTextContent("<b>x</b>");
  expect(draft.querySelector("b")).toBeNull();
  expect(draft.querySelector("[dir='auto']")).not.toBeNull();
  expect(draft).toHaveTextContent(en["ask.draft.checking"]);
  // Only the status line is a live region, not the streaming draft.
  expect(draft.closest("[aria-live]")).toBeNull();
});

test("an empty question cannot be sent", async () => {
  stubSse(() => liveStream().response);
  const { starts } = setup();
  const input = await waitReady();
  expect(screen.getByRole("button", { name: en["ask.ask"] })).toBeDisabled();
  fireEvent.change(input, { target: { value: "   " } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(screen.getByRole("button", { name: en["ask.ask"] })).toBeDisabled();
  expect(starts).toHaveLength(0);
});

test("a dropped stream reconnects with the last seq as Last-Event-ID", async () => {
  const calls = stubSse((_call, n) =>
    n === 1
      ? fixedStream(frame(1, "run_started", {}) + stage(2, "understanding", "started"))
      : fixedStream(frame(3, "run_completed", { response: response("0") })),
  );
  setup();
  await ask();
  await waitFor(
    () => {
      expect(after()).toBe(en["ask.flow.free"]);
    },
    { timeout: 5000 },
  );
  expect(calls).toHaveLength(2);
  expect(calls[0]?.lastEventId).toBeNull();
  expect(calls[1]?.lastEventId).toBe("2");
}, 10000);

test("a long silence is explained, and the note goes away with the next event", async () => {
  vi.mocked(useLongWait).mockReturnValue(true);
  const live = liveStream();
  stubSse(() => live.response);
  setup();
  await ask();
  live.push(frame(1, "run_started", {}) + stage(2, "understanding", "started"));
  expect(await screen.findByText(en["ask.slow"])).toBeInTheDocument();
  // It is asked with a value that changes with every event of this run.
  await waitFor(() => {
    expect(vi.mocked(useLongWait)).toHaveBeenCalledWith(expect.stringContaining(`${RUN}:2:`));
  });
  vi.mocked(useLongWait).mockReturnValue(false);
  live.push(stage(3, "understanding", "finished"));
  await waitFor(() => {
    expect(screen.queryByText(en["ask.slow"])).toBeNull();
  });
});

test("Stop cancels the run, marks the running stop, and clears storage", async () => {
  const live = liveStream();
  stubSse(() => live.response);
  const { cancels } = setup();
  await ask();
  live.push(frame(1, "run_started", {}) + stage(2, "understanding", "started"));
  await waitFor(() => {
    expect(stopTexts()[0]).toContain(en["ask.flow.running"]);
  });
  expect(window.sessionStorage.getItem(`rf.ask.${PROJECT_A}`)).not.toBeNull();
  fireEvent.click(screen.getByRole("button", { name: en["ask.stopButton"] }));
  expect(await screen.findByText(en["ask.stopped"])).toBeInTheDocument();
  expect(cancels).toHaveLength(1);
  expect(cancels[0]).toContain(`/projects/${PROJECT_A}/runs/${RUN}/cancel`);
  expect(stopTexts()[0]).toContain(en["ask.flow.failed"]);
  expect(after()).not.toBe(en["ask.flow.counting"]);
  expect(after()).toBe(en["ask.flow.unknown"]);
  expect(window.sessionStorage.getItem(`rf.ask.${PROJECT_A}`)).toBeNull();
});

test("a failed cancel shows the cancel error and the run keeps going", async () => {
  const live = liveStream();
  stubSse(() => live.response);
  setup({ cancelReply: () => json({ error: { code: "generic" } }, 500) });
  await ask();
  live.push(frame(1, "run_started", {}) + stage(2, "understanding", "started"));
  await waitFor(() => {
    expect(stopTexts()[0]).toContain(en["ask.flow.running"]);
  });
  fireEvent.click(screen.getByRole("button", { name: en["ask.stopButton"] }));
  expect(await screen.findByText(en["assistant.cancel.error"])).toBeInTheDocument();
  expect(screen.queryByText(en["ask.stopped"])).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: en["ask.stopButton"] })).toBeInTheDocument();
});

const before = () => screen.getByTestId("before-value").textContent;

test.each([
  ["0", "Free"],
  [null, "unknown"],
  ["0.01230", "up to $0.0123"],
] as const)("Before for estimate %s shows %s before the first event", async (total, shown) => {
  const live = liveStream();
  stubSse(() => live.response);
  setup({ estimate: () => json(estimateBody(total)) });
  await ask();
  await screen.findByTestId("before-card");
  expect(before()).toBe(shown);
  expect(screen.getByTestId("after-value")).toHaveTextContent(en["ask.flow.counting"]);
});

test("blocked_by_cap sends no run request and shows the cap message", async () => {
  stubSse(() => liveStream().response);
  const { starts } = setup({ estimate: () => json(estimateBody("1", true)) });
  await ask();
  const msg = await screen.findByTestId("cap-message");
  expect(msg).toHaveTextContent(en["ask.cost.capReached"]);
  expect(within(msg).getByRole("link", { name: en["ask.cost.history"] })).toBeInTheDocument();
  expect(starts).toHaveLength(0);
  expect(screen.queryByTestId("before-card")).not.toBeInTheDocument();
});

test("a failed estimate shows unknown and the run still starts", async () => {
  stubSse(() => liveStream().response);
  const { starts } = setup({ estimate: () => json({ error: { code: "x" } }, 500) });
  await ask();
  await screen.findByTestId("before-card");
  expect(before()).toBe(en["ask.flow.unknown"]);
  await waitFor(() => {
    expect(starts).toHaveLength(1);
  });
});

test.each([
  ["monthly_cap_reached", "ask.cost.capReached"],
  ["cost_unbounded", "ask.cost.unbounded"],
] as const)("a run start 409 %s shows its plain message", async (code, key) => {
  stubSse(() => liveStream().response);
  setup({ startReply: () => json({ error: { code, message: "x" } }, 409) });
  await ask();
  expect(await screen.findByText(en[key])).toBeInTheDocument();
  expect(screen.queryByText(en["assistant.error.generic"])).not.toBeInTheDocument();
});

test("today and month line shows after completion and links to the run", async () => {
  stubSse(() => fixedStream(frame(1, "run_completed", { response: response("0") })));
  setup();
  await ask();
  const line = await screen.findByTestId("cost-line");
  expect(line).toHaveTextContent("Today: $0.5 \u00b7 This month: $3.25");
  expect(within(line).getByRole("link", { name: en["ask.cost.details"] })).toBeInTheDocument();
});

test("month shows unknown when a run this month has no known cost", async () => {
  stubSse(() => fixedStream(frame(1, "run_completed", { response: response("0") })));
  setup({ summary: () => json(summaryBody("0.5", "3.25", { today: 0, month: 1 })) });
  await ask();
  const line = await screen.findByTestId("cost-line");
  expect(line).toHaveTextContent(`Today: $0.5 \u00b7 This month: ${en["ask.flow.unknown"]}`);
  expect(line).not.toHaveTextContent("$3.25");
});

test("the cost line is hidden when the summary fails", async () => {
  stubSse(() => fixedStream(frame(1, "run_completed", { response: response("0") })));
  setup({ summary: () => json({ error: { code: "x" } }, 500) });
  await ask();
  await waitFor(() => {
    expect(after()).toBe(en["ask.flow.free"]);
  });
  expect(screen.queryByTestId("cost-line")).not.toBeInTheDocument();
});

test("Before card and cap message render in Arabic RTL", async () => {
  await i18n.changeLanguage("ar");
  const live = liveStream();
  stubSse(() => live.response);
  setup({ estimate: () => json(estimateBody("0.5")) });
  const input = await screen.findByLabelText(ar["ask.question.label"]);
  fireEvent.change(input, { target: { value: "x" } });
  const button = await screen.findByRole("button", { name: ar["ask.ask"] });
  await waitFor(() => {
    expect(button).toBeEnabled();
  });
  fireEvent.click(button);
  await screen.findByTestId("before-card");
  expect(screen.getByTestId("before-card").textContent).toMatch(ARABIC);
  expect(document.documentElement.getAttribute("dir")).toBe("rtl");
});

test("the cap message renders in Arabic", async () => {
  await i18n.changeLanguage("ar");
  stubSse(() => liveStream().response);
  setup({ estimate: () => json(estimateBody("1", true)) });
  const input = await screen.findByLabelText(ar["ask.question.label"]);
  fireEvent.change(input, { target: { value: "x" } });
  const button = await screen.findByRole("button", { name: ar["ask.ask"] });
  await waitFor(() => {
    expect(button).toBeEnabled();
  });
  fireEvent.click(button);
  expect((await screen.findByTestId("cap-message")).textContent).toMatch(ARABIC);
});
