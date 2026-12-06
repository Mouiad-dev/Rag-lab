import { useQuery } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";
import type { ApiClient } from "../api/client.ts";
import { getToken, subscribe } from "../api/token.ts";

/** Who the API says the caller is. The key holds only whether a token exists, never the token. */
export function useMe(client: ApiClient) {
  const hasToken = useSyncExternalStore(subscribe, () => getToken() !== null);
  return useQuery({
    queryKey: ["auth-me", hasToken],
    retry: false,
    staleTime: 30_000,
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/auth/me");
      if (error !== undefined || data === undefined) throw new Error("auth check failed");
      return data;
    },
  });
}
