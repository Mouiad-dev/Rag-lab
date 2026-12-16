// Incremental text/event-stream client built on fetch (no EventSource, no new package).
// Framing follows WHATWG server-sent events; resume uses Last-Event-ID (ADR-0029 D3).

import { reportAuthResponse } from "./authEvents.ts";
import { getToken } from "./token.ts";

export interface SseFrame {
  /** The `id` field of this frame only (not carried over from earlier frames). */
  id?: string;
  /** Value of the `event` field; "message" when absent. */
  type: string;
  /** `data` lines joined by "\n". */
  data: string;
  /** Value of the `retry` field (ms), when present and numeric. */
  retry?: number;
}

export interface SseParser {
  push(chunk: string): void;
  end(): void;
}

export function createSseParser(
  onFrame: (frame: SseFrame) => void,
  onRetry?: (ms: number) => void,
): SseParser {
  let buffer = "";
  let started = false;
  let skipLf = false;
  let id: string | undefined;
  let type = "";
  let data: string[] = [];
  let hasData = false;
  let retry: number | undefined;

  const reset = () => {
    id = undefined;
    type = "";
    data = [];
    hasData = false;
    retry = undefined;
  };

  const dispatch = () => {
    if (hasData) {
      const frame: SseFrame = { type: type === "" ? "message" : type, data: data.join("\n") };
      if (id !== undefined) frame.id = id;
      if (retry !== undefined) frame.retry = retry;
      onFrame(frame);
    }
    reset();
  };

  const handleLine = (line: string) => {
    if (line === "") {
      dispatch();
      return;
    }
    if (line.startsWith(":")) return;
    const colon = line.indexOf(":");
    let field = line;
    let value = "";
    if (colon >= 0) {
      field = line.slice(0, colon);
      value = line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
    }
    if (field === "data") {
      data.push(value);
      hasData = true;
    } else if (field === "event") {
      type = value;
    } else if (field === "id") {
      if (!value.includes("\u0000")) id = value;
    } else if (field === "retry") {
      if (/^[0-9]+$/.test(value)) {
        retry = Number(value);
        onRetry?.(retry);
      }
    }
  };

  return {
    push(chunk: string) {
      if (chunk === "") return;
      if (!started) {
        started = true;
        if (chunk.startsWith("\ufeff")) chunk = chunk.slice(1);
      }
      buffer += chunk;
      let start = 0;
      for (let i = 0; i < buffer.length; i++) {
        const ch = buffer[i];
        if (skipLf) {
          skipLf = false;
          if (ch === "\n" && i === start) {
            start = i + 1;
            continue;
          }
        }
        if (ch === "\n" || ch === "\r") {
          handleLine(buffer.slice(start, i));
          start = i + 1;
          if (ch === "\r") {
            if (start < buffer.length) {
              if (buffer[start] === "\n") {
                start += 1;
                i += 1;
              }
            } else {
              skipLf = true;
            }
          }
        }
      }
      buffer = buffer.slice(start);
    },
    end() {
      // An incomplete trailing event is discarded, as in WHATWG.
      buffer = "";
      skipLf = false;
      reset();
    },
  };
}

export type SseStatus = "connecting" | "open" | "reconnecting" | "closed" | "failed";

export interface SubscribeOptions {
  url: string;
  fetchImpl?: typeof fetch;
  lastEventId?: string;
  signal: AbortSignal;
  isTerminal: (type: string) => boolean;
  onEvent: (frame: SseFrame) => void;
  onStatus: (status: SseStatus) => void;
}

export const BACKOFF_MS = [1000, 2000, 4000, 8000, 15000] as const;
export const MAX_TRIES = 8;

const NUMERIC = /^[0-9]+$/;

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) {
      resolve();
      return;
    }
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", done);
  });
}

/** Resolves when the subscription ends (terminal event, abort, or failure). */
export async function subscribeEvents(opts: SubscribeOptions): Promise<void> {
  const { url, signal, isTerminal, onEvent, onStatus } = opts;
  const fetchImpl = opts.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));
  let lastId = opts.lastEventId;
  let lastSeq = lastId !== undefined && NUMERIC.test(lastId) ? Number(lastId) : -1;
  let failures = 0;
  let terminal = false;
  let consumerFailed = false;

  onStatus("connecting");
  while (!signal.aborted) {
    let sawFrame = false;
    try {
      const headers: Record<string, string> = { Accept: "text/event-stream" };
      if (lastId !== undefined) headers["Last-Event-ID"] = lastId;
      const token = getToken();
      if (token !== null) headers["Authorization"] = `Bearer ${token}`;
      const response = await fetchImpl(url, { headers, signal });
      if (response.status >= 400 && response.status < 500) {
        // 401/403/429 raise auth events (read from a clone) and never reconnect.
        await reportAuthResponse(response, token);
        response.body?.cancel().catch(() => undefined);
        onStatus("failed");
        return;
      }
      if (!response.ok || response.body === null) {
        response.body?.cancel().catch(() => undefined);
        throw new Error(`SSE request failed with status ${response.status}`);
      }
      onStatus("open");
      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      const parser = createSseParser((frame) => {
        if (terminal || consumerFailed) return;
        if (frame.id !== undefined && NUMERIC.test(frame.id)) {
          const seq = Number(frame.id);
          if (seq <= lastSeq) return;
          lastSeq = seq;
          lastId = frame.id;
        }
        sawFrame = true;
        try {
          onEvent(frame);
          if (isTerminal(frame.type)) terminal = true;
        } catch {
          // Consumer bug: end the subscription; never log event data.
          consumerFailed = true;
        }
      });
      const onAbort = () => {
        reader.cancel().catch(() => undefined);
      };
      signal.addEventListener("abort", onAbort);
      let normalEnd = false;
      try {
        while (!terminal && !consumerFailed) {
          const { done, value } = await reader.read();
          if (done) {
            normalEnd = true;
            break;
          }
          parser.push(decoder.decode(value, { stream: true }));
        }
        if (!terminal && !consumerFailed) parser.push(decoder.decode());
        parser.end();
      } finally {
        signal.removeEventListener("abort", onAbort);
        if (!normalEnd) reader.cancel().catch(() => undefined);
      }
    } catch {
      // Network or stream error: fall through to the reconnect path.
    }
    if (consumerFailed) {
      onStatus("failed");
      return;
    }
    if (terminal || signal.aborted) break;
    // A clean end without a terminal event (e.g. server dropped a slow
    // subscriber) is a reconnect with Last-Event-ID, not a failure.
    if (sawFrame) failures = 0;
    if (failures >= MAX_TRIES) {
      onStatus("failed");
      return;
    }
    const delay = BACKOFF_MS[Math.min(failures, BACKOFF_MS.length - 1)] ?? 15000;
    failures += 1;
    onStatus("reconnecting");
    await sleep(delay, signal);
  }
  onStatus("closed");
}
