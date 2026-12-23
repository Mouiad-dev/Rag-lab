import createClient, { type Middleware } from "openapi-fetch";

import { bearerToken, reportAuthResponse } from "./authEvents.ts";
import type { paths } from "./schema";
import { getToken } from "./token.ts";

export interface ApiClientOptions {
  baseUrl?: string;
  fetch?: typeof globalThis.fetch;
}

// openapi-fetch 0.17.0 middleware (https://openapi-ts.dev/openapi-fetch/middleware-auth):
// onRequest({ request }) may mutate request.headers and return the Request;
// onResponse({ response }) may return undefined to keep the original response.
const authMiddleware: Middleware = {
  onRequest({ request }) {
    const token = getToken();
    if (token === null) return undefined;
    request.headers.set("Authorization", `Bearer ${token}`);
    return request;
  },
  async onResponse({ request, response }) {
    if (response.status === 401 || response.status === 429 || response.status === 403) {
      await reportAuthResponse(response, bearerToken(request.headers.get("Authorization")));
    }
    return undefined;
  },
};

export function createApiClient({ baseUrl = "", fetch }: ApiClientOptions = {}) {
  const client = createClient<paths>(fetch ? { baseUrl, fetch } : { baseUrl });
  client.use(authMiddleware);
  return client;
}

export type ApiClient = ReturnType<typeof createApiClient>;

export const apiClient = createApiClient({
  baseUrl: import.meta.env.VITE_API_BASE_URL ?? "",
});
