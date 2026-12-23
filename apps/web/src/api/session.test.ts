import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { onAuthEvent, type AuthEvent } from "./authEvents";
import {
  createSession,
  type Session,
  type SessionChannel,
  type SessionLocks,
  type SessionOptions,
} from "./session";
import { clearToken, getToken, getTokenKind, setSessionToken, setToken } from "./token";

const BASE = "http://localhost";
// Built at runtime so no token-shaped literal sits in the source.
const jwt = (tag: string) => `${tag}.payload.signature`;
const apiToken = () => `ragf_${"a".repeat(8)}_${"B".repeat(43)}`;
const PASSWORD = "correct horse battery staple";

interface Call {
  url: string;
  init: RequestInit;
}

function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function loginBody(token = jwt("login"), expiresIn = 900, mustChange = false) {
  return {
    access_token: token,
    token_type: "bearer",
    expires_in: expiresIn,
    must_change_password: mustChange,
  };
}

async function yieldMicrotasks(times = 5): Promise<void> {
  for (let i = 0; i < times; i += 1) await Promise.resolve();
}

/** Fake fetch: records calls, answers with `respond`, and tracks overlapping requests. */
function fakeFetch(respond: (call: Call) => Response | Promise<Response>) {
  const calls: Call[] = [];
  const state = { active: 0, maxActive: 0 };
  const fn = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = { url: String(input), init: init ?? {} };
    calls.push(call);
    state.active += 1;
    state.maxActive = Math.max(state.maxActive, state.active);
    try {
      await yieldMicrotasks();
      return await respond(call);
    } finally {
      state.active -= 1;
    }
  }) as typeof fetch;
  return { fn, calls, state };
}

/** Fake Web Locks: one exclusive queue; counts overlapping holders. */
function fakeLocks() {
  let tail: Promise<unknown> = Promise.resolve();
  const state = { active: 0, maxActive: 0, names: [] as string[] };
  const locks: SessionLocks = {
    request(name, _options, callback) {
      state.names.push(name);
      const run = tail.then(async () => {
        state.active += 1;
        state.maxActive = Math.max(state.maxActive, state.active);
        try {
          return await callback();
        } finally {
          state.active -= 1;
        }
      });
      tail = run.catch(() => undefined);
      return run;
    },
  };
  return { locks, state };
}

class FakeChannel implements SessionChannel {
  onmessage: ((event: { data: unknown }) => void) | null = null;
  peer: FakeChannel | null = null;
  readonly sent: unknown[] = [];
  postMessage(message: unknown): void {
    this.sent.push(message);
    this.peer?.onmessage?.({ data: message });
  }
  close(): void {
    this.onmessage = null;
  }
}

function channelPair(): [FakeChannel, FakeChannel] {
  const a = new FakeChannel();
  const b = new FakeChannel();
  a.peer = b;
  b.peer = a;
  return [a, b];
}

describe("session", () => {
  const sessions: Session[] = [];
  const events: AuthEvent[] = [];
  let stopEvents: () => void;

  function make(options: SessionOptions): Session {
    const created = createSession({ baseUrl: BASE, ...options });
    sessions.push(created);
    return created;
  }

  beforeEach(() => {
    vi.useFakeTimers();
    clearToken();
    window.sessionStorage.clear();
    events.length = 0;
    stopEvents = onAuthEvent((event) => events.push(event));
  });

  afterEach(() => {
    for (const created of sessions.splice(0)) created.dispose();
    stopEvents();
    clearToken();
    vi.useRealTimers();
  });

  describe("login", () => {
    it("posts the request, keeps the token in memory only and tells other tabs", async () => {
      const { fn, calls } = fakeFetch(() => jsonResponse(200, loginBody(jwt("abc"), 900, true)));
      const [mine, other] = channelPair();
      const s = make({ fetch: fn, channel: mine });
      const result = await s.login({ username: "ana", password: PASSWORD, staySignedIn: true });

      expect(result).toEqual({ ok: true, mustChangePassword: true });
      expect(calls).toHaveLength(1);
      const call = calls[0] as Call;
      expect(call.url).toBe(`${BASE}/api/v1/auth/login`);
      expect(call.init.method).toBe("POST");
      expect(call.init.credentials).toBe("same-origin");
      expect(call.init.cache).toBe("no-store");
      const headers = call.init.headers as Record<string, string>;
      expect(headers["X-RAG-Foundry-CSRF"]).toBe("1");
      expect(JSON.parse(call.init.body as string)).toEqual({
        username: "ana",
        password: PASSWORD,
        stay_signed_in: true,
      });
      expect(getToken()).toBe(jwt("abc"));
      expect(getTokenKind()).toBe("session");
      expect(window.sessionStorage.length).toBe(0);
      expect(window.localStorage.length).toBe(0);
      expect(mine.sent).toEqual([{ type: "signed-in" }]);
      expect(JSON.stringify(mine.sent)).not.toContain(PASSWORD);
      expect(JSON.stringify(mine.sent)).not.toContain(jwt("abc"));
      expect(other.sent).toEqual([]);
    });

    it("drops a stored API token when a session starts", async () => {
      setToken(apiToken());
      expect(window.sessionStorage.length).toBe(1);
      const { fn } = fakeFetch(() => jsonResponse(200, loginBody()));
      await make({ fetch: fn }).login({ username: "ana", password: PASSWORD, staySignedIn: false });
      expect(window.sessionStorage.length).toBe(0);
      expect(getTokenKind()).toBe("session");
    });

    it.each([
      [401, { error: { code: "login_failed" } }, {}, { ok: false, reason: "wrong" }],
      [
        429,
        { error: { code: "auth_rate_limited" } },
        { "Retry-After": "7" },
        { ok: false, reason: "rate_limited", retryAfterSeconds: 7 },
      ],
      [
        503,
        { error: { code: "login_not_configured" } },
        {},
        { ok: false, reason: "not_configured" },
      ],
      [409, { error: { code: "login_dev_mode" } }, {}, { ok: false, reason: "dev_mode" }],
      [500, { error: { code: "boom" } }, {}, { ok: false, reason: "unknown" }],
    ])("maps status %i to a reason", async (status, body, headers, expected) => {
      const { fn } = fakeFetch(() => jsonResponse(status, body, headers));
      const result = await make({ fetch: fn }).login({
        username: "ana",
        password: PASSWORD,
        staySignedIn: false,
      });
      expect(result).toEqual(expected);
      expect(getToken()).toBeNull();
    });

    it("maps a network failure without leaking the password", async () => {
      const fn = (async () => {
        throw new TypeError("network down");
      }) as typeof fetch;
      const result = await make({ fetch: fn }).login({
        username: "ana",
        password: PASSWORD,
        staySignedIn: false,
      });
      expect(result).toEqual({ ok: false, reason: "network" });
      expect(JSON.stringify(result)).not.toContain(PASSWORD);
    });

    it("rejects a 200 whose token is not acceptable", async () => {
      const { fn } = fakeFetch(() => jsonResponse(200, loginBody("not a jwt")));
      const result = await make({ fetch: fn }).login({
        username: "ana",
        password: PASSWORD,
        staySignedIn: false,
      });
      expect(result).toEqual({ ok: false, reason: "unknown" });
      expect(getToken()).toBeNull();
    });
  });

  describe("refresh", () => {
    it("shares one request between concurrent calls in one instance", async () => {
      const { fn, calls } = fakeFetch(() => jsonResponse(200, loginBody(jwt("new"))));
      const { locks } = fakeLocks();
      const s = make({ fetch: fn, locks });
      const [first, second] = await Promise.all([s.refresh(), s.refresh()]);
      expect(first).toBe(true);
      expect(second).toBe(true);
      expect(calls).toHaveLength(1);
      expect((calls[0] as Call).url).toBe(`${BASE}/api/v1/auth/refresh`);
      expect(
        ((calls[0] as Call).init.headers as Record<string, string>)["X-RAG-Foundry-CSRF"],
      ).toBe("1");
      expect(getToken()).toBe(jwt("new"));
      // A later call starts a new request.
      await s.refresh();
      expect(calls).toHaveLength(2);
    });

    it("serializes refreshes from two instances through one lock", async () => {
      const { fn, calls, state } = fakeFetch(() => jsonResponse(200, loginBody(jwt("new"))));
      const { locks, state: lockState } = fakeLocks();
      const a = make({ fetch: fn, locks });
      const b = make({ fetch: fn, locks });
      await Promise.all([a.refresh(), b.refresh()]);
      expect(calls).toHaveLength(2);
      expect(state.maxActive).toBe(1);
      expect(lockState.maxActive).toBe(1);
      expect(lockState.names).toEqual(["ragf-auth-refresh", "ragf-auth-refresh"]);
    });

    it("login waits for a refresh in flight in another tab (same lock)", async () => {
      const { fn, calls, state } = fakeFetch((call) =>
        call.url.endsWith("/login")
          ? jsonResponse(200, loginBody(jwt("fresh")))
          : jsonResponse(200, loginBody(jwt("stale"))),
      );
      const { locks, state: lockState } = fakeLocks();
      const a = make({ fetch: fn, locks });
      const b = make({ fetch: fn, locks });
      const refreshing = a.refresh();
      const loggingIn = b.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      await Promise.all([refreshing, loggingIn]);
      expect(calls.map((c) => c.url.split("/").pop())).toEqual(["refresh", "login"]);
      expect(state.maxActive).toBe(1);
      expect(lockState.names).toEqual(["ragf-auth-refresh", "ragf-auth-refresh"]);
      expect(getToken()).toBe(jwt("fresh"));
    });

    it("refreshes without any lock when none is supplied", async () => {
      const { fn, calls } = fakeFetch(() => jsonResponse(200, loginBody(jwt("new"))));
      expect(await make({ fetch: fn }).refresh()).toBe(true);
      expect(calls).toHaveLength(1);
      expect(getToken()).toBe(jwt("new"));
    });

    it.each([
      ["a non-JWT token", { ...loginBody(), access_token: "nope" }],
      ["a fractional expires_in", { ...loginBody(), expires_in: 1.5 }],
      ["a missing expires_in", { access_token: jwt("x") }],
      ["an out-of-range expires_in", { ...loginBody(), expires_in: 90000 }],
    ])("returns false and stores nothing for %s", async (_name, body) => {
      const { fn } = fakeFetch(() => jsonResponse(200, body));
      expect(await make({ fetch: fn }).refresh()).toBe(false);
      expect(getToken()).toBeNull();
    });

    it("returns false on a network error or other status", async () => {
      const failing = (async () => {
        throw new TypeError("offline");
      }) as typeof fetch;
      expect(await make({ fetch: failing }).refresh()).toBe(false);
      const { fn } = fakeFetch(() => jsonResponse(500, {}));
      expect(await make({ fetch: fn }).refresh()).toBe(false);
    });

    it("clears a session token on 401", async () => {
      const { fn: loginFetch } = fakeFetch(() => jsonResponse(200, loginBody()));
      const s = make({ fetch: loginFetch });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      expect(getTokenKind()).toBe("session");
      const { fn } = fakeFetch(() => jsonResponse(401, { error: { code: "refresh_invalid" } }));
      expect(await make({ fetch: fn }).refresh()).toBe(false);
      expect(getToken()).toBeNull();
    });

    it("keeps an API token on 401", async () => {
      const token = apiToken();
      setToken(token);
      const { fn } = fakeFetch(() => jsonResponse(401, { error: { code: "refresh_invalid" } }));
      expect(await make({ fetch: fn }).refresh()).toBe(false);
      expect(getToken()).toBe(token);
      expect(getTokenKind()).toBe("api");
    });
  });

  describe("timer", () => {
    it("refreshes at expires_in minus 60 seconds", async () => {
      const { fn, calls } = fakeFetch((call) =>
        call.url.endsWith("/login")
          ? jsonResponse(200, loginBody(jwt("one"), 900))
          : jsonResponse(200, loginBody(jwt("two"), 900)),
      );
      const s = make({ fetch: fn });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      expect(calls).toHaveLength(1);

      await vi.advanceTimersByTimeAsync(839_000);
      expect(calls).toHaveLength(1);
      await vi.advanceTimersByTimeAsync(1_000);
      expect(calls).toHaveLength(2);
      expect((calls[1] as Call).url).toBe(`${BASE}/api/v1/auth/refresh`);
      expect(getToken()).toBe(jwt("two"));
    });

    it("cancels the timer on logout", async () => {
      const { fn, calls } = fakeFetch(() => jsonResponse(200, loginBody()));
      const s = make({ fetch: fn });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      await s.logout();
      const before = calls.length;
      await vi.advanceTimersByTimeAsync(900_000);
      expect(calls).toHaveLength(before);
    });

    it("refreshes when the tab becomes visible with less than 60 seconds left", async () => {
      const { fn, calls } = fakeFetch(() => jsonResponse(200, loginBody(jwt("one"), 900)));
      const s = make({ fetch: fn });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
      expect(calls).toHaveLength(1);

      vi.setSystemTime(Date.now() + 850_000);
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
      expect(calls).toHaveLength(2);
      expect((calls[1] as Call).url).toBe(`${BASE}/api/v1/auth/refresh`);
    });

    it("stops the timer when an API token replaces the session", async () => {
      const { fn, calls } = fakeFetch(() => jsonResponse(200, loginBody()));
      const s = make({ fetch: fn });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      const token = apiToken();
      setToken(token);
      await vi.advanceTimersByTimeAsync(900_000);
      expect(calls).toHaveLength(1);
      expect(getToken()).toBe(token);
    });

    it("retries once after 30 seconds when a refresh fails transiently", async () => {
      const { fn, calls } = fakeFetch((call) =>
        call.url.endsWith("/login")
          ? jsonResponse(200, loginBody(jwt("one"), 900))
          : jsonResponse(503, {}),
      );
      const s = make({ fetch: fn });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      await vi.advanceTimersByTimeAsync(840_000);
      expect(calls).toHaveLength(2);
      await vi.advanceTimersByTimeAsync(29_000);
      expect(calls).toHaveLength(2);
      await vi.advanceTimersByTimeAsync(1_000);
      expect(calls).toHaveLength(3);
      // Only one retry.
      await vi.advanceTimersByTimeAsync(300_000);
      expect(calls).toHaveLength(3);
    });

    it("does not retry after a 401", async () => {
      const { fn, calls } = fakeFetch((call) =>
        call.url.endsWith("/login")
          ? jsonResponse(200, loginBody(jwt("one"), 900))
          : jsonResponse(401, { error: { code: "refresh_invalid" } }),
      );
      const s = make({ fetch: fn });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      await vi.advanceTimersByTimeAsync(840_000);
      await vi.advanceTimersByTimeAsync(120_000);
      expect(calls).toHaveLength(2);
      expect(getToken()).toBeNull();
    });
  });

  describe("logout and channel", () => {
    it("logout posts, clears the token and tells other tabs", async () => {
      const { fn, calls } = fakeFetch((call) =>
        call.url.endsWith("/logout")
          ? new Response(null, { status: 204 })
          : jsonResponse(200, loginBody()),
      );
      const [mine] = channelPair();
      const s = make({ fetch: fn, channel: mine });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      await s.logout();
      expect((calls[1] as Call).url).toBe(`${BASE}/api/v1/auth/logout`);
      expect(
        ((calls[1] as Call).init.headers as Record<string, string>)["X-RAG-Foundry-CSRF"],
      ).toBe("1");
      expect(getToken()).toBeNull();
      expect(mine.sent).toEqual([{ type: "signed-in" }, { type: "signed-out" }]);
    });

    it("logout still clears the token when the request fails", async () => {
      const { fn: loginFetch } = fakeFetch(() => jsonResponse(200, loginBody()));
      const [mine] = channelPair();
      const s = make({ fetch: loginFetch, channel: mine });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      const failing = (async () => {
        throw new TypeError("offline");
      }) as typeof fetch;
      const [second] = channelPair();
      const s2 = make({ fetch: failing, channel: second });
      await s2.logout();
      expect(getToken()).toBeNull();
      expect(second.sent).toEqual([{ type: "signed-out" }]);
    });

    it("a received signed-out clears a session token and emits the event", async () => {
      const { fn } = fakeFetch(() => jsonResponse(200, loginBody()));
      const [mine, other] = channelPair();
      const s = make({ fetch: fn, channel: mine });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      other.postMessage({ type: "signed-out" });
      expect(getToken()).toBeNull();
      expect(events).toEqual([{ type: "signed-out" }]);
    });

    it("a received signed-out leaves an API token alone", async () => {
      const token = apiToken();
      setToken(token);
      const { fn } = fakeFetch(() => jsonResponse(200, loginBody()));
      const [mine, other] = channelPair();
      make({ fetch: fn, channel: mine });
      other.postMessage({ type: "signed-out" });
      expect(getToken()).toBe(token);
      expect(events).toEqual([]);
    });

    it("builds the default session when BroadcastChannel is missing", async () => {
      vi.stubGlobal("BroadcastChannel", undefined);
      vi.resetModules();
      try {
        const fresh = await import("./session");
        expect(typeof fresh.session.login).toBe("function");
        fresh.session.dispose();
      } finally {
        vi.unstubAllGlobals();
      }
    });

    it("ignores malformed messages", async () => {
      const { fn, calls } = fakeFetch(() => jsonResponse(200, loginBody()));
      const [mine, other] = channelPair();
      const s = make({ fetch: fn, channel: mine });
      await s.login({ username: "ana", password: PASSWORD, staySignedIn: false });
      const callsBefore = calls.length;
      for (const bad of [
        "signed-out",
        null,
        [],
        { type: "other" },
        { type: "signed-out", token: "x" },
        { kind: "signed-out" },
      ]) {
        other.postMessage(bad);
      }
      await vi.advanceTimersByTimeAsync(0);
      expect(getToken()).toBe(jwt("login"));
      expect(events).toEqual([]);
      expect(calls).toHaveLength(callsBefore);
    });

    it("a received signed-in with no token triggers a refresh", async () => {
      const { fn, calls } = fakeFetch(() => jsonResponse(200, loginBody(jwt("peer"))));
      const [mine, other] = channelPair();
      make({ fetch: fn, channel: mine });
      other.postMessage({ type: "signed-in" });
      await vi.advanceTimersByTimeAsync(0);
      expect(calls).toHaveLength(1);
      expect((calls[0] as Call).url).toBe(`${BASE}/api/v1/auth/refresh`);
      expect(getToken()).toBe(jwt("peer"));
    });

    it("a received signed-in with a token does not refresh", async () => {
      setToken(apiToken());
      const { fn, calls } = fakeFetch(() => jsonResponse(200, loginBody()));
      const [mine, other] = channelPair();
      make({ fetch: fn, channel: mine });
      other.postMessage({ type: "signed-in" });
      await vi.advanceTimersByTimeAsync(0);
      expect(calls).toHaveLength(0);
    });
  });
});

describe("changePassword", () => {
  const NEW_PASSWORD = "another long passphrase";
  let session: Session;

  beforeEach(() => {
    clearToken();
  });

  afterEach(() => {
    session.dispose();
    clearToken();
  });

  function run(respond: (call: Call) => Response) {
    const f = fakeFetch(respond);
    session = createSession({ baseUrl: BASE, fetch: f.fn, setTimer: () => () => undefined });
    setSessionToken(jwt("old"), 900);
    return f;
  }

  it("posts the body with bearer and CSRF, then refreshes once for a new token", async () => {
    // A session token is only accepted via login or refresh; sign in first.
    const f = fakeFetch((call) => {
      if (call.url.endsWith("/login")) return jsonResponse(200, loginBody(jwt("first")));
      if (call.url.endsWith("/auth/password")) return new Response(null, { status: 204 });
      return jsonResponse(200, loginBody(jwt("second")));
    });
    session = createSession({ baseUrl: BASE, fetch: f.fn, setTimer: () => () => undefined });
    await session.login({ username: "ana", password: PASSWORD, staySignedIn: false });
    const result = await session.changePassword({
      currentPassword: PASSWORD,
      newPassword: NEW_PASSWORD,
    });
    expect(result).toEqual({ ok: true });
    const post = f.calls.filter((c) => c.url === `${BASE}/api/v1/auth/password`);
    expect(post).toHaveLength(1);
    const headers = post[0]?.init.headers as Record<string, string>;
    expect(headers["Authorization"]).toBe(`Bearer ${jwt("first")}`);
    expect(headers["X-RAG-Foundry-CSRF"]).toBe("1");
    expect(JSON.parse(String(post[0]?.init.body))).toEqual({
      current_password: PASSWORD,
      new_password: NEW_PASSWORD,
    });
    expect(f.calls.filter((c) => c.url.endsWith("/auth/refresh"))).toHaveLength(1);
    expect(getToken()).toBe(jwt("second"));
  });

  it("maps 401 password_wrong, 422 policy, 429, 409 and others", async () => {
    const answers: Response[] = [
      jsonResponse(401, { error: { code: "password_wrong" } }),
      jsonResponse(422, { error: { code: "password_policy", detail: { reason: "too_short" } } }),
      jsonResponse(429, { error: { code: "auth_rate_limited" } }, { "Retry-After": "30" }),
      jsonResponse(409, { error: { code: "password_change_session_only" } }),
      jsonResponse(500, { error: { code: "boom" } }),
    ];
    const f = run(() => answers.shift() ?? jsonResponse(500, {}));
    const input = { currentPassword: PASSWORD, newPassword: NEW_PASSWORD };
    expect(await session.changePassword(input)).toEqual({ ok: false, reason: "wrong" });
    expect(await session.changePassword(input)).toEqual({
      ok: false,
      reason: "policy",
      detail: "too_short",
    });
    expect(await session.changePassword(input)).toEqual({
      ok: false,
      reason: "rate_limited",
      retryAfterSeconds: 30,
    });
    expect(await session.changePassword(input)).toEqual({ ok: false, reason: "session_only" });
    expect(await session.changePassword(input)).toEqual({ ok: false, reason: "unknown" });
    // No refresh after a failure.
    expect(f.calls.filter((c) => c.url.endsWith("/auth/refresh"))).toHaveLength(0);
  });

  it("a 401 other than password_wrong refreshes and retries the POST once", async () => {
    let posts = 0;
    const f = run((call) => {
      if (call.url.endsWith("/auth/refresh")) return jsonResponse(200, loginBody(jwt("fresh")));
      posts += 1;
      return posts === 1
        ? jsonResponse(401, { error: { code: "auth_invalid" } })
        : new Response(null, { status: 204 });
    });
    const result = await session.changePassword({
      currentPassword: PASSWORD,
      newPassword: NEW_PASSWORD,
    });
    // 1 refresh before the retry, 1 after the 204.
    expect(result).toEqual({ ok: true });
    const urls = f.calls.map((c) => c.url.replace(`${BASE}/api/v1/auth/`, ""));
    expect(urls).toEqual(["password", "refresh", "password", "refresh"]);
    const retry = f.calls[2]?.init.headers as Record<string, string>;
    expect(retry["Authorization"]).toBe(`Bearer ${jwt("fresh")}`);
  });

  it("a 401 whose refresh fails returns signed_out and raises auth-required", async () => {
    const events: AuthEvent[] = [];
    const off = onAuthEvent((e) => events.push(e));
    const f = run((call) =>
      call.url.endsWith("/auth/refresh")
        ? jsonResponse(401, { error: { code: "refresh_invalid" } })
        : jsonResponse(401, { error: { code: "auth_invalid" } }),
    );
    const result = await session.changePassword({
      currentPassword: PASSWORD,
      newPassword: NEW_PASSWORD,
    });
    off();
    expect(result).toEqual({ ok: false, reason: "signed_out" });
    expect(f.calls.filter((c) => c.url.endsWith("/auth/password"))).toHaveLength(1);
    expect(events).toEqual([{ type: "auth-required", invalid: true, sentToken: jwt("old") }]);
  });

  it("a 204 whose refresh fails is ok with signedOut and raises auth-required", async () => {
    const events: AuthEvent[] = [];
    const off = onAuthEvent((e) => events.push(e));
    run((call) =>
      call.url.endsWith("/auth/refresh")
        ? jsonResponse(401, { error: { code: "refresh_invalid" } })
        : new Response(null, { status: 204 }),
    );
    const result = await session.changePassword({
      currentPassword: PASSWORD,
      newPassword: NEW_PASSWORD,
    });
    off();
    expect(result).toEqual({ ok: true, signedOut: true });
    expect(events).toEqual([{ type: "auth-required", invalid: false, sentToken: jwt("old") }]);
  });

  it("reports a network failure without throwing", async () => {
    session = createSession({
      baseUrl: BASE,
      fetch: (() => Promise.reject(new TypeError("offline"))) as typeof fetch,
    });
    expect(
      await session.changePassword({ currentPassword: PASSWORD, newPassword: NEW_PASSWORD }),
    ).toEqual({ ok: false, reason: "network" });
  });
});
