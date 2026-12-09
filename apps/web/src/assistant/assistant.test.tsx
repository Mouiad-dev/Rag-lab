import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

const cfg = vi.hoisted(() => ({ id: "33333333-3333-4333-8333-333333333333" }));
vi.mock("../config.ts", () => ({
  get PROJECT_ID() {
    return cfg.id;
  },
}));

const PROJECT_A = "33333333-3333-4333-8333-333333333333";
const PROJECT_B = "44444444-4444-4444-8444-444444444444";
const IV = "11111111-1111-4111-8111-111111111111";
const IV_PENDING = "11111111-1111-4111-8111-222222222222";
const DOC = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DV = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const VIEW = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const RUN = "run-1";
const IMG = "<img src=x onerror=alert(1)>";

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

function anchor(over: { exact?: string; block?: string } = {}) {
  return {
    anchor_id: "anc-1",
    block_id: over.block ?? "blk-7",
    contract_version: "1.1",
    exact: over.exact ?? "Paris is the capital of France.",
    precision: "exact_text",
    regions: [],
    text_range: { start: 5, end: 36 },
    source: {
      document_id: DOC,
      document_version_id: DV,
      extraction_view_id: VIEW,
    },
  };
}

function ev(seq: number, type: string, data: unknown) {
  return { at: "2026-01-01T00:00:00Z", contract_version: "1.1", run_id: RUN, seq, type, data };
}

function frame(seq: number, type: string, data: unknown): string {
  return `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify(ev(seq, type, data))}\n\n`;
}

function response(over: Record<string, unknown> = {}) {
  return {
    contract_version: "1.1",
    run_id: RUN,
    status: "answered",
    answer: "Paris is the capital [S1].",
    citations: [{ marker: "S1", anchors: [anchor()] }],
    evidence: [{ marker: "S1", rank: 1, score: 0.87654, used: true, anchors: [anchor()] }],
    pins: {},
    usage: {},
    warnings: [],
    ...over,
  };
}

const evidenceFrame = (seq: number) =>
  frame(seq, "evidence", {
    evidence: { marker: "S1", rank: 1, score: 0.87654, used: true, anchors: [anchor()] },
  });

interface Live {
  response: Response;
  push: (text: string) => void;
  close: () => void;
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
    close: () => {
      controller.close();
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

const versions = [
  {
    id: IV,
    chunker_id: "C01",
    chunker_version: "1",
    embedding_model: "embed-x",
    embedding_provider: "ollama",
    embedding_key: "k",
    embedding_dim: 4,
    extraction_view_count: 1,
    chunk_count: 42,
    state: "ready",
    ready_at: "2026-01-01T00:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
  },
  { ...versions0(), id: IV_PENDING, state: "building", ready_at: null },
];

function versions0() {
  return {
    chunker_id: "C02",
    chunker_version: "1",
    embedding_model: "embed-y",
    embedding_provider: "ollama",
    embedding_key: "k2",
    embedding_dim: 4,
    extraction_view_count: 1,
    chunk_count: 7,
    created_at: "2026-01-01T00:00:00Z",
  };
}

interface Rest {
  starts: unknown[];
  cancels: string[];
  startReply: () => Response | Promise<Response>;
  cancelReply: () => Response | Promise<Response>;
}

function setup(opts: Partial<Pick<Rest, "startReply" | "cancelReply">> = {}) {
  const rest: Rest = {
    starts: [],
    cancels: [],
    startReply: opts.startReply ?? (() => json({ run_id: RUN }, 202)),
    cancelReply: opts.cancelReply ?? (() => json({ run_id: RUN, status: "run_cancelled" })),
  };
  const stub: typeof globalThis.fetch = async (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const path = new URL(req.url).pathname;
    if (path.endsWith("/health")) return json({ status: "ok", version: "1.0.0" });
    if (path.endsWith("/index-versions")) return json(versions);
    if (path.endsWith("/runs:stream")) {
      rest.starts.push(await req.json());
      return rest.startReply();
    }
    if (path.endsWith("/cancel")) {
      rest.cancels.push(path);
      return rest.cancelReply();
    }
    return json({ error: { code: "not_found" } }, 404);
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: ["/assistant"] });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} />
    </QueryClientProvider>,
  );
  return { rest, history, ...view };
}

type SseCall = { url: string; lastEventId: string | null };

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

async function ask(question = "What is the capital of France?") {
  await screen.findByRole("option", { name: /C01 \| embed-x \| 42 chunks/ });
  fireEvent.change(screen.getByLabelText(en["assistant.question.label"]), {
    target: { value: question },
  });
  fireEvent.click(screen.getByRole("button", { name: en["assistant.ask"] }));
}

test("lists ready index versions only and posts R02 with the chosen version", async () => {
  stubSse(() => liveStream().response);
  const { rest } = setup();
  await ask();
  expect(screen.queryByRole("option", { name: /embed-y/ })).not.toBeInTheDocument();
  await waitFor(() => {
    expect(rest.starts).toHaveLength(1);
  });
  expect(rest.starts[0]).toMatchObject({ technique_id: "R02", index_version_id: IV });
});

test("no retrieval posts R01 without an index version", async () => {
  stubSse(() => liveStream().response);
  const { rest } = setup();
  await screen.findByRole("option", { name: /C01 \| embed-x/ });
  fireEvent.change(screen.getByLabelText(en["assistant.index.label"]), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText(en["assistant.question.label"]), {
    target: { value: "hello" },
  });
  fireEvent.click(screen.getByRole("button", { name: en["assistant.ask"] }));
  await waitFor(() => {
    expect(rest.starts).toHaveLength(1);
  });
  expect(rest.starts[0]).toMatchObject({ technique_id: "R01", question: "hello" });
  expect(rest.starts[0]).not.toHaveProperty("index_version_id");
});

test("a dropped stream reconnects with Last-Event-ID and the answer appears once", async () => {
  const calls = stubSse((_call, n) =>
    n === 1
      ? fixedStream(frame(1, "run_started", {}) + evidenceFrame(2))
      : fixedStream(
          evidenceFrame(2) +
            frame(3, "answer_delta", { text: "Paris is" }) +
            frame(4, "run_completed", { response: response() }),
        ),
  );
  setup();
  await ask();
  await waitFor(
    () => {
      expect(screen.getByTestId("answer")).toBeInTheDocument();
    },
    { timeout: 5000 },
  );
  expect(calls).toHaveLength(2);
  expect(calls[0]?.lastEventId).toBeNull();
  expect(calls[1]?.lastEventId).toBe("2");
  expect(calls[1]?.url).toContain(`/runs/${RUN}/events`);
  expect(screen.getAllByTestId("answer")).toHaveLength(1);
  expect(
    (screen.getByTestId("answer").textContent ?? "").split("Paris is the capital [S1]."),
  ).toHaveLength(2);
  expect(screen.getAllByTestId("evidence-item")).toHaveLength(1);
  expect(screen.queryByTestId("draft")).not.toBeInTheDocument();
  expect(window.sessionStorage.getItem(`rf.assistant.${PROJECT_A}`)).toBeNull();
}, 10000);

test("clicking [S1] opens the source with view, block, start and end", async () => {
  stubSse(() => fixedStream(frame(1, "run_completed", { response: response() })));
  const { history } = setup();
  await ask();
  const link = await screen.findByRole("link", { name: "[S1]" });
  fireEvent.click(link);
  await waitFor(() => {
    expect(history.location.pathname).toBe(`/documents/${DOC}/versions/${DV}`);
  });
  const params = new URLSearchParams(history.location.search);
  expect(params.get("block")).toBe("blk-7");
  expect(params.get("view")).toBe(VIEW);
  expect(params.get("start")).toBe("5");
  expect(params.get("end")).toBe("36");
});

test("the draft is marked unverified and replaced by the checked answer", async () => {
  const live = liveStream();
  stubSse(() => live.response);
  setup();
  await ask();
  await screen.findByRole("button", { name: en["assistant.cancel"] });
  live.push(
    frame(1, "run_started", {}) +
      frame(2, "stage", { name: "generating" }) +
      frame(3, "answer_delta", { text: "Draft words" }),
  );
  const draft = await screen.findByTestId("draft");
  expect(draft).toHaveTextContent("Draft words");
  expect(draft).toHaveTextContent(en["assistant.draft.checking"]);
  expect(draft.querySelector("[dir='auto']")).not.toBeNull();
  expect(screen.getByText(en["assistant.stage.generating"])).toBeInTheDocument();
  live.push(
    frame(4, "stage", { name: "checking_citations" }) +
      frame(5, "run_completed", { response: response({ answer: "Checked [S1]." }) }),
  );
  const answer = await screen.findByTestId("answer");
  expect(answer).toHaveTextContent("Checked [S1].");
  expect(screen.queryByTestId("draft")).not.toBeInTheDocument();
  expect(screen.queryByText(/Draft words/)).not.toBeInTheDocument();
});

test("an abstention removes the draft and shows the reason", async () => {
  const live = liveStream();
  stubSse(() => live.response);
  setup();
  await ask();
  await screen.findByRole("button", { name: en["assistant.cancel"] });
  live.push(frame(1, "answer_delta", { text: "Unsafe draft" }));
  await screen.findByTestId("draft");
  live.push(
    frame(2, "run_completed", {
      response: response({
        status: "abstained",
        answer: null,
        citations: [],
        abstention_reason: "no_evidence",
      }),
    }),
  );
  await screen.findByText(new RegExp(en["assistant.abstain.no_evidence"]));
  expect(screen.queryByTestId("draft")).not.toBeInTheDocument();
  expect(screen.queryByText(/Unsafe draft/)).not.toBeInTheDocument();
});

test("untrusted text renders as text and an uncited marker stays plain", async () => {
  const text = `${IMG} see [S1] and [S2]`;
  stubSse(() =>
    fixedStream(
      frame(1, "run_completed", {
        response: response({
          answer: text,
          citations: [{ marker: "S1", anchors: [anchor({ exact: `quote ${IMG}` })] }],
          evidence: [
            { marker: "S1", rank: 1, score: 0.5, used: true, anchors: [anchor({ exact: IMG })] },
          ],
        }),
      }),
    ),
  );
  const { container } = setup();
  await ask();
  const answer = await screen.findByTestId("answer");
  expect(container.querySelector("img")).toBeNull();
  expect(answer).toHaveTextContent(IMG);
  expect(within(answer).getByRole("link", { name: "[S1]" })).toBeInTheDocument();
  expect(within(answer).queryByRole("link", { name: "[S2]" })).not.toBeInTheDocument();
  expect(answer.textContent).toContain("[S2]");
  const item = screen.getByTestId("evidence-item");
  expect(item).toHaveTextContent(IMG);
  expect(item).toHaveTextContent("Rank 1 | Score 0.5000 | used");
  // Only the cited marker and its chip are links inside the answer; [S2] and the evidence stay text.
  expect(within(answer).getAllByRole("link")).toHaveLength(2);
  expect(within(item).queryByRole("link")).not.toBeInTheDocument();
});

test("Cancel calls the route once and shows cancelled", async () => {
  const live = liveStream();
  stubSse(() => live.response);
  const { rest } = setup();
  await ask();
  const cancel = await screen.findByRole("button", { name: en["assistant.cancel"] });
  live.push(frame(1, "run_started", {}));
  fireEvent.click(cancel);
  await screen.findByText(en["assistant.cancelled"]);
  expect(rest.cancels).toHaveLength(1);
  expect(rest.cancels[0]).toContain(`/runs/${RUN}/cancel`);
  expect(screen.queryByRole("button", { name: en["assistant.cancel"] })).not.toBeInTheDocument();
  expect(window.sessionStorage.getItem(`rf.assistant.${PROJECT_A}`)).toBeNull();
});

test.each([
  ["too_many_runs", 429],
  ["provider_unavailable", 503],
  ["streamed_runs_single_process", 503],
] as const)("start error %s is localized", async (code, status) => {
  stubSse(() => liveStream().response);
  const { rest } = setup({ startReply: () => json({ error: { code } }, status) });
  await ask();
  const key = `assistant.error.${code}` as keyof typeof en;
  expect(await screen.findByText(en[key])).toBeInTheDocument();
  expect(rest.starts).toHaveLength(1);
});

test("a run_failed event with run_timeout is localized", async () => {
  stubSse(() => fixedStream(frame(1, "run_failed", { code: "run_timeout", retryable: false })));
  setup();
  await ask();
  expect(await screen.findByText(en["assistant.error.run_timeout"])).toBeInTheDocument();
});

test("the stored run of one project is not resumed in another", async () => {
  window.sessionStorage.setItem(
    `rf.assistant.${PROJECT_A}`,
    JSON.stringify({ run_id: "run-of-a", lastSeq: 3 }),
  );
  cfg.id = PROJECT_B;
  const calls = stubSse(() => liveStream().response);
  const first = setup();
  await screen.findByRole("option", { name: /C01 \| embed-x/ });
  expect(calls).toHaveLength(0);
  first.unmount();

  cfg.id = PROJECT_A;
  setup();
  await waitFor(() => {
    expect(calls).toHaveLength(1);
  });
  expect(calls[0]?.url).toContain(`/projects/${PROJECT_A}/runs/run-of-a/events`);
  expect(calls[0]?.lastEventId).toBe("3");
});

test("a reload resumes the stored run and shows the final answer", async () => {
  window.sessionStorage.setItem(
    `rf.assistant.${PROJECT_A}`,
    JSON.stringify({ run_id: RUN, lastSeq: 2 }),
  );
  const calls = stubSse(() => fixedStream(frame(5, "run_completed", { response: response() })));
  setup();
  await screen.findByTestId("answer");
  expect(calls[0]?.lastEventId).toBe("2");
  expect(screen.queryByTestId("draft")).not.toBeInTheDocument();
});

test("approval_required shows waiting with a link to /tasks", async () => {
  const live = liveStream();
  stubSse(() => live.response);
  const { history } = setup();
  await ask();
  await screen.findByRole("button", { name: en["assistant.cancel"] });
  live.push(
    frame(1, "approval_required", {
      approval_id: "ap-1",
      source_id: "src",
      status: "pending",
      tool: "web.fetch",
    }),
  );
  await screen.findByText(new RegExp(en["assistant.approval.waiting"]));
  fireEvent.click(screen.getByRole("link", { name: en["assistant.approval.link"] }));
  await waitFor(() => {
    expect(history.location.pathname).toBe("/tasks");
  });
});

test("an ungrounded answer is labelled", async () => {
  stubSse(() =>
    fixedStream(frame(1, "run_completed", { response: response({ status: "ungrounded" }) })),
  );
  setup();
  await ask();
  expect(await screen.findByText(en["assistant.ungrounded"])).toBeInTheDocument();
});

test("Arabic flips dir and the question length is enforced in code points", async () => {
  stubSse(() => liveStream().response);
  setup();
  await screen.findByRole("option", { name: /C01 \| embed-x/ });
  const askButton = screen.getByRole("button", { name: en["assistant.ask"] });
  const box = screen.getByLabelText(en["assistant.question.label"]);
  expect(askButton).toBeDisabled();
  fireEvent.change(box, { target: { value: "   " } });
  expect(askButton).toBeDisabled();
  fireEvent.change(box, { target: { value: "a".repeat(2001) } });
  expect(askButton).toBeDisabled();
  expect(screen.getByRole("alert")).toHaveTextContent("2000");
  fireEvent.change(box, { target: { value: "\u{1F600}".repeat(2000) } });
  expect(askButton).toBeEnabled();
  fireEvent.change(box, { target: { value: "\u{1F600}".repeat(2001) } });
  expect(askButton).toBeDisabled();
  expect(box).toHaveAttribute("dir", "auto");

  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findByRole("heading", { name: ar["assistant.title"] })).toBeInTheDocument();
});

function storeRun(lastSeq: number | null = 5) {
  window.sessionStorage.setItem(
    `rf.assistant.${PROJECT_A}`,
    JSON.stringify({ run_id: RUN, lastSeq }),
  );
}

const notFoundStream = () => new Response("", { status: 404 });

test("after a failed stream Cancel is still shown and calls the cancel route", async () => {
  storeRun();
  stubSse(() => notFoundStream());
  const { rest } = setup();
  await screen.findByText(en["assistant.conn.failed"]);
  fireEvent.click(screen.getByRole("button", { name: en["assistant.cancel"] }));
  await screen.findByText(en["assistant.cancelled"]);
  expect(rest.cancels).toHaveLength(1);
});

test("Reconnect re-subscribes with the last seen seq", async () => {
  storeRun(5);
  const calls = stubSse((_call, n) =>
    n === 1 ? notFoundStream() : fixedStream(frame(6, "run_completed", { response: response() })),
  );
  setup();
  await screen.findByText(en["assistant.conn.failed"]);
  fireEvent.click(screen.getByRole("button", { name: en["assistant.reconnect"] }));
  await screen.findByTestId("answer");
  expect(calls).toHaveLength(2);
  expect(calls[1]?.lastEventId).toBe("5");
  expect(screen.queryByRole("button", { name: en["assistant.reconnect"] })).not.toBeInTheDocument();
});

test("a late cancel reply of an old run does not touch a newer run", async () => {
  const lives = [liveStream(), liveStream()];
  stubSse((_call, n) => (lives[n - 1] ?? liveStream()).response);
  let release: (r: Response) => void = () => undefined;
  const pending = new Promise<Response>((resolve) => {
    release = resolve;
  });
  let started = 0;
  const { rest } = setup({
    startReply: () => json({ run_id: `run-${++started}` }, 202),
    cancelReply: () => pending,
  });
  await ask();
  const cancel = await screen.findByRole("button", { name: en["assistant.cancel"] });
  fireEvent.click(cancel);
  await waitFor(() => {
    expect(rest.cancels).toHaveLength(1);
  });
  lives[0]?.push(frame(1, "run_completed", { response: response() }));
  await screen.findByTestId("answer");
  fireEvent.change(screen.getByLabelText(en["assistant.question.label"]), {
    target: { value: "second" },
  });
  fireEvent.click(screen.getByRole("button", { name: en["assistant.ask"] }));
  await waitFor(() => {
    expect(rest.starts).toHaveLength(2);
  });
  await screen.findByRole("button", { name: en["assistant.cancel"] });
  await act(async () => {
    release(json({ run_id: "run-1", status: "run_cancelled" }));
    await pending;
  });
  expect(screen.queryByText(en["assistant.cancelled"])).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: en["assistant.cancel"] })).toBeInTheDocument();
  lives[1]?.push(frame(1, "answer_delta", { text: "still alive" }));
  expect(await screen.findByTestId("draft")).toHaveTextContent("still alive");
});

test("stream_incomplete as a run_failed code shows its message", async () => {
  stubSse(() =>
    fixedStream(frame(1, "run_failed", { code: "stream_incomplete", retryable: true })),
  );
  setup();
  await ask();
  expect(await screen.findByText(en["assistant.error.stream_incomplete"])).toBeInTheDocument();
});

test("an unknown run_failed code falls back to the generic message", async () => {
  stubSse(() => fixedStream(frame(1, "run_failed", { code: "constructor", retryable: false })));
  setup();
  await ask();
  expect(await screen.findByText(en["assistant.error.generic"])).toBeInTheDocument();
});

test("a citation with no anchors stays plain text", async () => {
  stubSse(() =>
    fixedStream(
      frame(1, "run_completed", {
        response: response({ citations: [{ marker: "S1", anchors: [] }] }),
      }),
    ),
  );
  setup();
  await ask();
  const answer = await screen.findByTestId("answer");
  expect(within(answer).queryByRole("link")).not.toBeInTheDocument();
  expect(answer.textContent).toContain("[S1]");
});

test("the stored run holds only run_id and lastSeq", async () => {
  const live = liveStream();
  stubSse(() => live.response);
  setup();
  await ask();
  await screen.findByRole("button", { name: en["assistant.cancel"] });
  live.push(frame(4, "stage", { name: "retrieving" }));
  await screen.findByText(en["assistant.stage.retrieving"]);
  const stored = JSON.parse(window.sessionStorage.getItem(`rf.assistant.${PROJECT_A}`) ?? "{}");
  expect(Object.keys(stored).sort()).toEqual(["lastSeq", "run_id"]);
  expect(stored).toEqual({ run_id: RUN, lastSeq: 4 });
});

function frameAt(seq: number, type: string, data: unknown, at: string): string {
  return `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify({ ...ev(seq, type, data), at })}\n\n`;
}

function inspectorValue(label: string): string {
  const aside = screen.getByRole("complementary", { name: en["inspector.drawer.title"] });
  return within(aside).getByText(label).nextElementSibling?.textContent ?? "";
}

const USAGE = {
  model_calls: 2,
  input_tokens: 120,
  output_tokens: 45,
  estimated_cost_usd: "0.001230",
};

test("the inspector says there is no run yet before the first run", async () => {
  stubSse(() => liveStream().response);
  setup();
  const aside = await screen.findByRole("complementary", { name: en["inspector.drawer.title"] });
  expect(aside).toHaveTextContent(en["assistant.inspector.none"]);
});

test("the inspector shows usage, the cost string verbatim, total time and first-word time", async () => {
  stubSse(() =>
    fixedStream(
      frameAt(1, "run_started", {}, "2026-01-01T00:00:00Z") +
        frameAt(2, "answer_delta", { text: "Par" }, "2026-01-01T00:00:01.500Z") +
        frameAt(
          3,
          "run_completed",
          {
            response: response({
              usage: USAGE,
              pins: { chat_model: "chat-x", chat_provider: "ollama", technique_id: "R02" },
            }),
          },
          "2026-01-01T00:00:04Z",
        ),
    ),
  );
  setup();
  await ask();
  await screen.findByTestId("answer");
  await waitFor(() => {
    expect(inspectorValue(en["inspector.usage.cost"])).toContain("0.001230");
  });
  expect(inspectorValue(en["inspector.usage.calls"])).toBe("2");
  const latency = inspectorValue(en["inspector.usage.latency"]);
  expect(latency).toContain("4,000 ms");
  expect(latency).toContain("first token 1,500 ms");
  expect(latency).toContain(en["inspector.latency_source.event_timestamps"]);
  const aside = screen.getByRole("complementary", { name: en["inspector.drawer.title"] });
  expect(aside).toHaveTextContent("chat-x");
});

test("a missing start time is shown as not recorded", async () => {
  // No run_started event: the start is unknown, so neither value can be computed.
  stubSse(() =>
    fixedStream(
      frameAt(1, "answer_delta", { text: "x" }, "2026-01-01T00:00:01Z") +
        frameAt(
          2,
          "run_completed",
          { response: response({ usage: USAGE }) },
          "2026-01-01T00:00:04Z",
        ),
    ),
  );
  setup();
  await ask();
  await screen.findByTestId("answer");
  await waitFor(() => {
    expect(inspectorValue(en["inspector.usage.latency"])).toBe(
      `${en["inspector.not_recorded"]}; ${en["inspector.ttft_missing"]}`,
    );
  });
});

test("a negative delta is shown as not recorded", async () => {
  // The end is before the start: a negative total is not shown.
  stubSse(() =>
    fixedStream(
      frameAt(1, "run_started", {}, "2026-01-01T00:00:10Z") +
        frameAt(
          2,
          "run_completed",
          { response: response({ usage: USAGE }) },
          "2026-01-01T00:00:04Z",
        ),
    ),
  );
  setup();
  await ask();
  await screen.findByTestId("answer");
  await waitFor(() => {
    expect(inspectorValue(en["inspector.usage.calls"])).toBe("2");
  });
  const latency = inspectorValue(en["inspector.usage.latency"]);
  expect(latency).toContain(en["inspector.not_recorded"]);
  expect(latency).not.toMatch(/-\d/);
});

test("a null estimated cost is shown as not recorded", async () => {
  stubSse(() =>
    fixedStream(
      frame(1, "run_completed", {
        response: response({ usage: { ...USAGE, estimated_cost_usd: null } }),
      }),
    ),
  );
  setup();
  await ask();
  await screen.findByTestId("answer");
  await waitFor(() => {
    expect(inspectorValue(en["inspector.usage.calls"])).toBe("2");
  });
  expect(inspectorValue(en["inspector.usage.cost"])).toBe(en["inspector.not_recorded"]);
});

test("Enter sends, but not during IME composition, with Shift, or when asking is not allowed", async () => {
  stubSse(() => liveStream().response);
  const { rest } = setup();
  await screen.findByRole("option", { name: /C01 \| embed-x/ });
  const box = screen.getByLabelText(en["assistant.question.label"]);

  // Empty question: asking is not allowed.
  fireEvent.keyDown(box, { key: "Enter" });
  expect(rest.starts).toHaveLength(0);

  fireEvent.change(box, { target: { value: "What is new?" } });
  fireEvent.keyDown(box, { key: "Enter", isComposing: true });
  fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
  expect(rest.starts).toHaveLength(0);

  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => {
    expect(rest.starts).toHaveLength(1);
  });
  expect(rest.starts[0]).toMatchObject({ question: "What is new?" });
});

test("the draft and the checked answer carry different labels", async () => {
  const live = liveStream();
  stubSse(() => live.response);
  setup();
  await ask();
  await screen.findByRole("button", { name: en["assistant.cancel"] });
  live.push(frame(1, "answer_delta", { text: "Draft words" }));
  const draft = await screen.findByTestId("draft");
  expect(draft).toHaveTextContent(en["assistant.draft.badge"]);
  expect(draft).not.toHaveTextContent(en["assistant.status.answered"]);
  // The always-mounted live region stays empty while the draft streams.
  const liveStatus = screen.getByTestId("answer-status-live");
  expect(liveStatus).toHaveAttribute("role", "status");
  expect(liveStatus).toBeEmptyDOMElement();
  live.push(frame(2, "run_completed", { response: response() }));
  const answer = await screen.findByTestId("answer");
  expect(answer).toHaveTextContent(en["assistant.status.answered"]);
  expect(liveStatus).toHaveTextContent(en["assistant.status.answered"]);
  expect(answer).not.toHaveTextContent(en["assistant.draft.badge"]);
  expect(en["assistant.draft.badge"]).not.toBe(en["assistant.status.answered"]);
});

test("a citation chip links to the source route", async () => {
  stubSse(() => fixedStream(frame(1, "run_completed", { response: response() })));
  const { history } = setup();
  await ask();
  const chip = await screen.findByRole("link", {
    name: en["assistant.citations.open"].replace("{{marker}}", "S1"),
  });
  expect(chip).toHaveTextContent("S1");
  fireEvent.click(chip);
  await waitFor(() => {
    expect(history.location.pathname).toBe(`/documents/${DOC}/versions/${DV}`);
  });
  expect(new URLSearchParams(history.location.search).get("block")).toBe("blk-7");
});
