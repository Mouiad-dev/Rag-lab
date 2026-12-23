// Auth signals raised by the API client and the SSE client (ADR-0030 D4).
// Only 401 auth_required / auth_invalid / auth_not_configured, 429 auth_rate_limited and
// 403 password_change_required are translated; every other error is left to the caller.

export type AuthEvent =
  | { type: "auth-required"; invalid: boolean; sentToken: string | null }
  | { type: "auth-not-configured" }
  | { type: "auth-rate-limited"; retryAfterSeconds: number | null }
  | { type: "password-change-required" }
  | { type: "signed-out" };

type Listener = (event: AuthEvent) => void;

const listeners = new Set<Listener>();

export function onAuthEvent(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function emitAuthEvent(event: AuthEvent): void {
  for (const listener of Array.from(listeners)) listener(event);
}

async function errorCode(response: Response): Promise<string | null> {
  try {
    // A clone, so the caller can still read the original body.
    const body = (await response.clone().json()) as { error?: { code?: unknown } } | null;
    const code = body?.error?.code;
    return typeof code === "string" ? code : null;
  } catch {
    return null;
  }
}

/** Token carried by a Bearer Authorization header value, or null. */
export function bearerToken(header: string | null): string | null {
  return header !== null && header.startsWith("Bearer ") ? header.slice(7) : null;
}

/** Inspects a 401/403/429 response (via a clone) and emits the matching event. Never throws. */
/** `sentToken` is the token the failed request carried (null when it carried none). */
export async function reportAuthResponse(
  response: Response,
  sentToken: string | null,
): Promise<void> {
  if (response.status !== 401 && response.status !== 429 && response.status !== 403) return;
  const code = await errorCode(response);
  if (response.status === 403) {
    if (code === "password_change_required") emitAuthEvent({ type: "password-change-required" });
    return;
  }
  if (response.status === 401) {
    if (code === "auth_required")
      emitAuthEvent({ type: "auth-required", invalid: false, sentToken });
    else if (code === "auth_invalid")
      emitAuthEvent({ type: "auth-required", invalid: true, sentToken });
    else if (code === "auth_not_configured") emitAuthEvent({ type: "auth-not-configured" });
    return;
  }
  if (code === "auth_rate_limited") {
    const raw = response.headers.get("Retry-After");
    const seconds = raw !== null && /^[0-9]+$/.test(raw.trim()) ? Number(raw.trim()) : null;
    emitAuthEvent({ type: "auth-rate-limited", retryAfterSeconds: seconds });
  }
}
