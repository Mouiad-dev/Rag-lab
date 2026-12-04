import { describe, expect, it } from "vitest";

import { createApiClient } from "./client";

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
