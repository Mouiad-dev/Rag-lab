import { afterEach, describe, expect, it } from "vitest";

import { onAuthEvent, type AuthEvent } from "./authEvents";
import { createApiClient } from "./client";
import { clearToken, getToken, setToken } from "./token";

describe("createApiClient", () => {
  it("returns the stubbed /health body", async () => {
    const stub = (async () =>
      new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })) as typeof fetch;
    const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
    const { data } = await client.GET("/health");
    expect(data?.["status"]).toBe("ok");
    const value: string | undefined = data?.["status"];
    expect(value).toBe("ok");
  });

  it("rejects unknown paths at type level", () => {
    const client = createApiClient({ baseUrl: "http://localhost" });
    // Type check only: the call is never run, so no request is sent.
    const unknownPath = () =>
      // @ts-expect-error unknown path is not in the OpenAPI schema
      client.GET("/no-such-path");
    expect(typeof unknownPath).toBe("function");
  });
});

describe("auth middleware", () => {
  // Built at runtime so no token-shaped literal sits in the source.
  const fakeToken = () => `ragf_${"a".repeat(8)}_${"B".repeat(43)}`;

  async function seen(token: string | null): Promise<string | null> {
    let header: string | null = "unset";
    const stub = (async (input: Request) => {
      header = input.headers.get("Authorization");
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    }) as unknown as typeof fetch;
    if (token !== null) setToken(token);
    else clearToken();
    const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
    await client.GET("/health");
    clearToken();
    return header;
  }

  afterEach(() => {
    clearToken();
  });

  it("sends the bearer header only when a token exists", async () => {
    const token = fakeToken();
    expect(await seen(token)).toBe(`Bearer ${token}`);
    expect(await seen(null)).toBeNull();
  });

  it("rejects malformed tokens and never touches localStorage", () => {
    expect(setToken("nope")).toBe(false);
    expect(getToken()).toBeNull();
    expect(setToken(fakeToken())).toBe(true);
    expect(window.sessionStorage.getItem("ragf.apiToken")).toBe(fakeToken());
    expect(window.localStorage.length).toBe(0);
    clearToken();
    expect(window.sessionStorage.getItem("ragf.apiToken")).toBeNull();
  });

  it("emits auth events from a clone and leaves the body readable", async () => {
    const events: AuthEvent[] = [];
    const off = onAuthEvent((e) => events.push(e));
    const body = { error: { code: "auth_required", message: "m" } };
    const stub = (async () =>
      new Response(JSON.stringify(body), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      })) as unknown as typeof fetch;
    const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
    const result = await client.GET("/health");
    expect(result.response.status).toBe(401);
    expect(result.error).toEqual(body);
    expect(events).toEqual([{ type: "auth-required", invalid: false, sentToken: null }]);
    off();
  });

  it("maps auth_not_configured and auth_rate_limited, but ignores other 429 codes", async () => {
    const events: AuthEvent[] = [];
    const off = onAuthEvent((e) => events.push(e));
    const make = (status: number, code: string, headers: Record<string, string> = {}) =>
      createApiClient({
        baseUrl: "http://localhost",
        fetch: (async () =>
          new Response(JSON.stringify({ error: { code } }), {
            status,
            headers: { "Content-Type": "application/json", ...headers },
          })) as unknown as typeof fetch,
      });
    await make(401, "auth_not_configured").GET("/health");
    await make(429, "auth_rate_limited", { "Retry-After": "42" }).GET("/health");
    await make(429, "too_many_runs").GET("/health");
    await make(401, "auth_invalid").GET("/health");
    expect(events).toEqual([
      { type: "auth-not-configured" },
      { type: "auth-rate-limited", retryAfterSeconds: 42 },
      { type: "auth-required", invalid: true, sentToken: null },
    ]);
    off();
  });
});

describe("auth event carries the sent token", () => {
  it("reports the token of the failed request", async () => {
    const token = `ragf_${"a".repeat(8)}_${"B".repeat(43)}`;
    const events: AuthEvent[] = [];
    const off = onAuthEvent((e) => events.push(e));
    setToken(token);
    const client = createApiClient({
      baseUrl: "http://localhost",
      fetch: (async () =>
        new Response(JSON.stringify({ error: { code: "auth_invalid" } }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        })) as unknown as typeof fetch,
    });
    await client.GET("/health");
    clearToken();
    off();
    expect(events).toEqual([{ type: "auth-required", invalid: true, sentToken: token }]);
  });
});

describe("password change gate", () => {
  it("emits password-change-required only for 403 password_change_required", async () => {
    const events: AuthEvent[] = [];
    const off = onAuthEvent((e) => events.push(e));
    const make = (status: number, code: string) =>
      createApiClient({
        baseUrl: "http://localhost",
        fetch: (async () =>
          new Response(JSON.stringify({ error: { code } }), {
            status,
            headers: { "Content-Type": "application/json" },
          })) as unknown as typeof fetch,
      });
    await make(403, "forbidden").GET("/health");
    await make(403, "password_change_required").GET("/health");
    off();
    expect(events).toEqual([{ type: "password-change-required" }]);
  });
});
