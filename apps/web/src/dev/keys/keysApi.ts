import { useQuery } from "@tanstack/react-query";
import type { ApiClient } from "../../api/client.ts";
import type { components } from "../../api/schema";
import { readProblem, type ApiProblem } from "../../users/apiError.ts";

export type KeysView = components["schemas"]["ProviderKeysView"];
export type EndpointView = components["schemas"]["ProviderEndpointView"];
export type CredentialView = components["schemas"]["CredentialView"];
export type ConnectionTest = components["schemas"]["ConnectionTestView"];

/** The list holds only masked data (last4, status). It never holds a key. */
export const KEYS_QUERY_KEY = ["admin-credentials"] as const;

export type Outcome<T> = { ok: true; value: T } | { ok: false; problem: ApiProblem };

const NETWORK: ApiProblem = { status: "network", code: null, reason: null };

class KeysFailure extends Error {
  readonly problem: ApiProblem;
  constructor(problem: ApiProblem) {
    super(problem.code ?? `http_${String(problem.status)}`);
    this.problem = problem;
  }
}

export function failureProblem(error: unknown): ApiProblem | null {
  return error instanceof KeysFailure ? error.problem : null;
}

export function useKeys(client: ApiClient, enabled: boolean) {
  return useQuery({
    queryKey: KEYS_QUERY_KEY,
    enabled,
    retry: false,
    queryFn: async (): Promise<KeysView> => {
      try {
        const { data, error, response } = await client.GET("/api/v1/admin/credentials");
        if (data === undefined) throw new KeysFailure(readProblem(error, response.status));
        return data;
      } catch (e) {
        if (e instanceof KeysFailure) throw e;
        throw new KeysFailure(NETWORK);
      }
    },
  });
}

/**
 * Write calls. These are plain async functions, not react-query mutations, so a typed key is
 * never kept in a mutation cache: it lives only in the argument of one request.
 */
export function keysApi(client: ApiClient) {
  return {
    async create(
      endpointId: string,
      name: string,
      apiKey: string,
    ): Promise<Outcome<CredentialView>> {
      try {
        const { data, error, response } = await client.POST("/api/v1/admin/credentials", {
          body: { endpoint_id: endpointId, name, api_key: apiKey },
        });
        if (data === undefined) return { ok: false, problem: readProblem(error, response.status) };
        return { ok: true, value: data };
      } catch {
        return { ok: false, problem: NETWORK };
      }
    },
    async patch(
      id: string,
      body: { name: string } | { api_key: string },
    ): Promise<Outcome<CredentialView>> {
      try {
        const { data, error, response } = await client.PATCH(
          "/api/v1/admin/credentials/{credential_id}",
          { params: { path: { credential_id: id } }, body },
        );
        if (data === undefined) return { ok: false, problem: readProblem(error, response.status) };
        return { ok: true, value: data };
      } catch {
        return { ok: false, problem: NETWORK };
      }
    },
    async remove(id: string): Promise<Outcome<null>> {
      try {
        const { error, response } = await client.DELETE(
          "/api/v1/admin/credentials/{credential_id}",
          { params: { path: { credential_id: id } } },
        );
        if (!response.ok) return { ok: false, problem: readProblem(error, response.status) };
        return { ok: true, value: null };
      } catch {
        return { ok: false, problem: NETWORK };
      }
    },
    /** Without a key the server tests the saved key, then the server setting. */
    async test(endpointId: string, apiKey: string | null): Promise<Outcome<ConnectionTest>> {
      try {
        const { data, error, response } = await client.POST(
          "/api/v1/admin/provider-endpoints/{endpoint_id}/test",
          {
            params: { path: { endpoint_id: endpointId } },
            ...(apiKey === null ? {} : { body: { api_key: apiKey } }),
          },
        );
        if (data === undefined) return { ok: false, problem: readProblem(error, response.status) };
        return { ok: true, value: data };
      } catch {
        return { ok: false, problem: NETWORK };
      }
    },
  };
}
