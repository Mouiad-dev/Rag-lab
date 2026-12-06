import { afterEach, describe, expect, it, vi } from "vitest";

import { onAuthEvent, type AuthEvent } from "./authEvents";
import { createSseParser, subscribeEvents, type SseFrame, type SseStatus } from "./sse";
import { clearToken, setToken } from "./token";

const enc = new TextEncoder();

function parseAll(chunks: string[]): SseFrame[] {
  const frames: SseFrame[] = [];
  const p = createSseParser((f) => frames.push(f));
  for (const c of chunks) p.push(c);
  p.end();
  return frames;
}

function streamOf(chunks: (string | Error)[]): Response {
  let i = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      const next = chunks[i++];
      if (next === undefined) controller.close();
      else if (next instanceof Error) controller.error(next);
      else controller.enqueue(enc.encode(next));
    },
  });
  return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

function fakeFetch(responses: Response[], calls: Headers[]): typeof fetch {
  return (async (_url: unknown, init?: RequestInit) => {
    calls.push(new Headers(init?.headers));
    return responses.shift() as Response;
  }) as typeof fetch;
}

afterEach(() => {
  vi.useRealTimers();
});

describe("createSseParser", () => {
  it("parses a frame split at every byte boundary, including inside an Arabic code point", () => {
    const text = "id: 1\nevent: token\ndata: \u0645\u0631\u062d\u0628\u0627\n\n";
    const bytes = enc.encode(text);
    for (let cut = 1; cut < bytes.length; cut++) {
      const dec = new TextDecoder();
      const frames: SseFrame[] = [];
      const p = createSseParser((f) => frames.push(f));
      p.push(dec.decode(bytes.slice(0, cut), { stream: true }));
      p.push(dec.decode(bytes.slice(cut), { stream: true }));
      expect(frames).toEqual([{ id: "1", type: "token", data: "\u0645\u0631\u062d\u0628\u0627" }]);
    }
  });

  it("joins multi-line data with newline and defaults the type", () => {
    expect(parseAll(["data: a\ndata: b\ndata\n\n"])).toEqual([{ type: "message", data: "a\nb\n" }]);
  });

  it("handles CR, LF and CRLF line ends, even when CRLF is split", () => {
    const expected = [{ id: "2", type: "x", data: "v" }];
    expect(parseAll(["id: 2\r\nevent: x\r\ndata: v\r\n\r\n"])).toEqual(expected);
    expect(parseAll(["id: 2\revent: x\rdata: v\r\r"])).toEqual(expected);
    expect(parseAll(["id: 2\r", "\nevent: x\r", "\ndata: v\r", "\n\r", "\n"])).toEqual(expected);
  });

  it("ignores comments, strips one BOM, and drops frames without data", () => {
    expect(parseAll(["\ufeff: hi\nevent: ping\n\n:c\ndata: ok\n\n"])).toEqual([
      { type: "message", data: "ok" },
    ]);
  });

  it("parses retry and ignores non-numeric retry", () => {
    const retries: number[] = [];
    const frames: SseFrame[] = [];
    const p = createSseParser(
      (f) => frames.push(f),
      (ms) => retries.push(ms),
    );
    p.push("retry: 2500\ndata: x\n\nretry: abc\ndata: y\n\n");
    expect(retries).toEqual([2500]);
    expect(frames[0]?.retry).toBe(2500);
    expect(frames[1]?.retry).toBeUndefined();
  });
});

describe("subscribeEvents", () => {
  const isTerminal = (t: string) => t === "done";

  it("resumes with Last-Event-ID, drops replays, and stops on the terminal event", async () => {
    const calls: Headers[] = [];
    const fetchImpl = fakeFetch(
      [
        streamOf(["id: 1\ndata: a\n\nid: 2\ndata: b\n\nid: 3\ndata: c\n\n"]),
        streamOf(["id: 3\ndata: c\n\nid: 4\nevent: done\ndata: z\n\n"]),
      ],
      calls,
    );
    vi.useFakeTimers();
    const got: string[] = [];
    const statuses: SseStatus[] = [];
    const run = subscribeEvents({
      url: "http://x/events",
      fetchImpl,
      signal: new AbortController().signal,
      isTerminal,
      onEvent: (f) => got.push(`${f.id}:${f.type}`),
      onStatus: (s) => statuses.push(s),
    });
    await vi.advanceTimersByTimeAsync(1000);
    await run;
    expect(calls).toHaveLength(2);
    expect(calls[0]?.get("Accept")).toBe("text/event-stream");
    expect(calls[0]?.has("Last-Event-ID")).toBe(false);
    expect(calls[1]?.get("Last-Event-ID")).toBe("3");
    expect(got).toEqual(["1:message", "2:message", "3:message", "4:done"]);
    expect(statuses).toEqual(["connecting", "open", "reconnecting", "open", "closed"]);
    await vi.advanceTimersByTimeAsync(60000);
    expect(calls).toHaveLength(2);
  });

  it("treats a clean close without a terminal event as a reconnect, not a failure", async () => {
    const calls: Headers[] = [];
    const fetchImpl = fakeFetch(
      [streamOf(["id: 5\ndata: a\n\n"]), streamOf(["id: 6\nevent: done\ndata: z\n\n"])],
      calls,
    );
    vi.useFakeTimers();
    const statuses: SseStatus[] = [];
    const run = subscribeEvents({
      url: "http://x/events",
      fetchImpl,
      signal: new AbortController().signal,
      isTerminal,
      onEvent: () => undefined,
      onStatus: (s) => statuses.push(s),
    });
    await vi.advanceTimersByTimeAsync(1000);
    await run;
    expect(calls[1]?.get("Last-Event-ID")).toBe("5");
    expect(statuses).not.toContain("failed");
    expect(statuses.at(-1)).toBe("closed");
  });

  it("reconnects after a stream error and honours the initial lastEventId", async () => {
    const calls: Headers[] = [];
    const fetchImpl = fakeFetch(
      [streamOf(["id: 8\ndata: a\n\n", new Error("boom")]), streamOf(["event: done\ndata: z\n\n"])],
      calls,
    );
    vi.useFakeTimers();
    const got: string[] = [];
    const run = subscribeEvents({
      url: "http://x/events",
      fetchImpl,
      lastEventId: "7",
      signal: new AbortController().signal,
      isTerminal,
      onEvent: (f) => got.push(f.type),
      onStatus: () => undefined,
    });
    await vi.advanceTimersByTimeAsync(1000);
    await run;
    expect(calls[0]?.get("Last-Event-ID")).toBe("7");
    expect(calls[1]?.get("Last-Event-ID")).toBe("8");
    expect(got).toEqual(["message", "done"]);
  });

  it("abort stops reconnects", async () => {
    const fetchImpl = vi.fn(async () => streamOf([]));
    vi.useFakeTimers();
    const ctl = new AbortController();
    const statuses: SseStatus[] = [];
    const run = subscribeEvents({
      url: "http://x/events",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      signal: ctl.signal,
      isTerminal,
      onEvent: () => undefined,
      onStatus: (s) => statuses.push(s),
    });
    await vi.advanceTimersByTimeAsync(10);
    ctl.abort();
    await run;
    await vi.advanceTimersByTimeAsync(60000);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(statuses.at(-1)).toBe("closed");
  });

  it("fails on 404 with a single fetch", async () => {
    const fetchImpl = vi.fn(async () => new Response("no", { status: 404 }));
    const statuses: SseStatus[] = [];
    await subscribeEvents({
      url: "http://x/events",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      signal: new AbortController().signal,
      isTerminal,
      onEvent: () => undefined,
      onStatus: (s) => statuses.push(s),
    });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(statuses).toEqual(["connecting", "failed"]);
  });

  it("backs off 1, 2, 4, 8, 15 s and fails after 8 tries", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("network");
    });
    vi.useFakeTimers();
    const statuses: SseStatus[] = [];
    const run = subscribeEvents({
      url: "http://x/events",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      signal: new AbortController().signal,
      isTerminal,
      onEvent: () => undefined,
      onStatus: (s) => statuses.push(s),
    });
    await vi.advanceTimersByTimeAsync(0);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    const delays = [1000, 2000, 4000, 8000, 15000, 15000, 15000, 15000];
    let count = 1;
    for (const d of delays) {
      await vi.advanceTimersByTimeAsync(d - 1);
      expect(fetchImpl).toHaveBeenCalledTimes(count);
      await vi.advanceTimersByTimeAsync(1);
      count += 1;
      expect(fetchImpl).toHaveBeenCalledTimes(count);
    }
    await run;
    expect(statuses.at(-1)).toBe("failed");
  });
});

describe("subscribeEvents consumer and abort handling", () => {
  it("ends as failed and cancels the body when onEvent throws", async () => {
    const cancel = vi.fn();
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(new TextEncoder().encode("id: 1\ndata: a\n\n"));
      },
      cancel,
    });
    const fetchImpl = vi.fn(async () => new Response(body, { status: 200 }));
    const statuses: SseStatus[] = [];
    await subscribeEvents({
      url: "http://x/events",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      signal: new AbortController().signal,
      isTerminal: () => false,
      onEvent: () => {
        throw new Error("consumer bug");
      },
      onStatus: (s) => statuses.push(s),
    });
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(statuses.at(-1)).toBe("failed");
  });

  it("ignores an id containing NUL", async () => {
    expect(parseAll(["id: 1\u00002\ndata: x\n\n"])).toEqual([{ type: "message", data: "x" }]);
  });

  it("abort during a pending read stops with no further fetch", async () => {
    const cancel = vi.fn();
    const body = new ReadableStream<Uint8Array>({
      pull: () => new Promise<void>(() => undefined),
      cancel,
    });
    const fetchImpl = vi.fn(async () => new Response(body, { status: 200 }));
    const ctl = new AbortController();
    const statuses: SseStatus[] = [];
    const run = subscribeEvents({
      url: "http://x/events",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      signal: ctl.signal,
      isTerminal: () => false,
      onEvent: () => undefined,
      onStatus: (s) => statuses.push(s),
    });
    await new Promise((r) => setTimeout(r, 20));
    ctl.abort();
    await run;
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(cancel).toHaveBeenCalled();
    expect(statuses.at(-1)).toBe("closed");
  });
});

describe("subscribeEvents auth", () => {
  const fakeToken = () => `ragf_${"c".repeat(8)}_${"D".repeat(43)}`;

  afterEach(() => {
    clearToken();
  });

  const run = (fetchImpl: typeof fetch) =>
    subscribeEvents({
      url: "http://x/events",
      fetchImpl,
      signal: new AbortController().signal,
      isTerminal: (t) => t === "done",
      onEvent: () => undefined,
      onStatus: () => undefined,
    });

  it("sends the bearer header only with a token and never puts it in the URL", async () => {
    const urls: string[] = [];
    const calls: Headers[] = [];
    const impl = (async (url: string, init?: RequestInit) => {
      urls.push(url);
      calls.push(new Headers(init?.headers));
      return streamOf(["id: 1\nevent: done\ndata: z\n\n"]);
    }) as unknown as typeof fetch;
    await run(impl);
    setToken(fakeToken());
    await run(impl);
    expect(calls[0]?.has("Authorization")).toBe(false);
    expect(calls[1]?.get("Authorization")).toBe(`Bearer ${fakeToken()}`);
    expect(urls.join(" ")).not.toContain(fakeToken());
  });

  it("stops without reconnecting on 401 and 429 and emits the auth event", async () => {
    const events: AuthEvent[] = [];
    const off = onAuthEvent((e) => events.push(e));
    const calls: Headers[] = [];
    const reply = (status: number, code: string, headers: Record<string, string> = {}) =>
      new Response(JSON.stringify({ error: { code } }), {
        status,
        headers: { "Content-Type": "application/json", ...headers },
      });
    await run(fakeFetch([reply(401, "auth_required")], calls));
    await run(fakeFetch([reply(429, "auth_rate_limited", { "Retry-After": "7" })], calls));
    expect(calls).toHaveLength(2);
    expect(events).toEqual([
      { type: "auth-required", invalid: false, sentToken: null },
      { type: "auth-rate-limited", retryAfterSeconds: 7 },
    ]);
    off();
  });
});
