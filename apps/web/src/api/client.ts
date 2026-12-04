import createClient from "openapi-fetch";

import type { paths } from "./schema";

export interface ApiClientOptions {
  baseUrl?: string;
  fetch?: typeof globalThis.fetch;
}

export function createApiClient({ baseUrl = "", fetch }: ApiClientOptions = {}) {
  return createClient<paths>(fetch ? { baseUrl, fetch } : { baseUrl });
}

export type ApiClient = ReturnType<typeof createApiClient>;

export const apiClient = createApiClient({
  baseUrl: import.meta.env.VITE_API_BASE_URL ?? "",
});
