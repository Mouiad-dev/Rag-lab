// Username/password session (ADR-0033 D5-D8). The access JWT lives in memory only (token.ts).
// The refresh cookie is HttpOnly and never visible here. Refresh is single-flight per
// instance and serialized across tabs with a Web Lock, because two tabs sending the same
// refresh cookie would count as reuse and revoke the family. Nothing secret is logged,
// thrown or sent over the broadcast channel.

import { emitAuthEvent } from "./authEvents.ts";
import type { components } from "./schema";
import {
  clearToken,
  getExpiresAt,
  getToken,
  getTokenKind,
  setSessionToken,
  subscribe,
} from "./token.ts";

type LoginView = components["schemas"]["LoginView"];

const CSRF_HEADER = "X-RAG-Foundry-CSRF";
const LOCK_NAME = "ragf-auth-refresh";
const CHANNEL_NAME = "ragf-auth";
const REFRESH_MARGIN_SECONDS = 60;
const MIN_DELAY_SECONDS = 5;
const RETRY_DELAY_SECONDS = 30;

export interface SessionLocks {
  request<T>(name: string, options: { mode: "exclusive" }, callback: () => Promise<T>): Promise<T>;
}

export interface SessionChannel {
  postMessage(message: unknown): void;
  onmessage: ((event: { data: unknown }) => void) | null;
  close(): void;
}

export interface SessionOptions {
  baseUrl?: string;
  fetch?: typeof globalThis.fetch;
  locks?: SessionLocks;
  channel?: SessionChannel;
  now?: () => number;
  /** Returns a cancel function. */
  setTimer?: (callback: () => void, delayMs: number) => () => void;
}

export type LoginResult =
  | { ok: true; mustChangePassword: boolean }
  | {
      ok: false;
      reason: "wrong" | "rate_limited" | "not_configured" | "dev_mode" | "network" | "unknown";
      retryAfterSeconds?: number | null;
    };

export interface LoginInput {
  username: string;
  password: string;
  staySignedIn: boolean;
}

export interface ChangePasswordInput {
  currentPassword: string;
  newPassword: string;
}

export type ChangePasswordResult =
  | {
      ok: true;
      /** True when the password changed but the follow-up refresh failed: sign in again. */
      signedOut?: true;
    }
  | {
      ok: false;
      reason:
        "wrong" | "policy" | "rate_limited" | "session_only" | "signed_out" | "network" | "unknown";
      /** Policy code for reason "policy" (for example too_short). */
      detail?: string | null;
      retryAfterSeconds?: number | null;
    };

export interface Session {
  login(input: LoginInput): Promise<LoginResult>;
  changePassword(input: ChangePasswordInput): Promise<ChangePasswordResult>;
  refresh(): Promise<boolean>;
  logout(): Promise<void>;
  dispose(): void;
}

function defaultSetTimer(callback: () => void, delayMs: number): () => void {
  const id = setTimeout(callback, delayMs);
  return () => clearTimeout(id);
}

async function errorCode(response: Response): Promise<string | null> {
  try {
    const body = (await response.json()) as { error?: { code?: unknown } } | null;
    const code = body?.error?.code;
    return typeof code === "string" ? code : null;
  } catch {
    return null;
  }
}

async function policyReason(response: Response): Promise<string | null> {
  try {
    const body = (await response.json()) as { error?: { detail?: { reason?: unknown } } } | null;
    const reason = body?.error?.detail?.reason;
    return typeof reason === "string" ? reason : null;
  } catch {
    return null;
  }
}

function retryAfter(response: Response): number | null {
  const raw = response.headers.get("Retry-After");
  return raw !== null && /^[0-9]+$/.test(raw.trim()) ? Number(raw.trim()) : null;
}

function messageType(data: unknown): "signed-in" | "signed-out" | null {
  if (typeof data !== "object" || data === null || Array.isArray(data)) return null;
  const keys = Object.keys(data);
  if (keys.length !== 1 || keys[0] !== "type") return null;
  const type = (data as { type: unknown }).type;
  return type === "signed-in" || type === "signed-out" ? type : null;
}

export function createSession(options: SessionOptions = {}): Session {
  const baseUrl = options.baseUrl ?? "";
  const doFetch = options.fetch ?? globalThis.fetch.bind(globalThis);
  const now = options.now ?? Date.now;
  const setTimer = options.setTimer ?? defaultSetTimer;
  const locks = options.locks;
  const channel = options.channel;

  let cancelTimer: (() => void) | null = null;
  let inflight: Promise<boolean> | null = null;
  let retryUsed = false;

  function post(path: string, body?: unknown): Promise<Response> {
    const headers: Record<string, string> = { [CSRF_HEADER]: "1" };
    const init: RequestInit = {
      method: "POST",
      headers,
      credentials: "same-origin",
      cache: "no-store",
    };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    return doFetch(`${baseUrl}/api/v1/auth/${path}`, init);
  }

  function stopTimer(): void {
    if (cancelTimer !== null) {
      cancelTimer();
      cancelTimer = null;
    }
  }

  function scheduleRefresh(expiresIn: number): void {
    stopTimer();
    const seconds = Math.max(MIN_DELAY_SECONDS, expiresIn - REFRESH_MARGIN_SECONDS);
    cancelTimer = setTimer(() => {
      cancelTimer = null;
      void refresh();
    }, seconds * 1000);
  }

  /** Stores a LoginView body as the session token. False when the body is not acceptable. */
  function accept(body: unknown): boolean {
    if (typeof body !== "object" || body === null) return false;
    const view = body as Partial<LoginView>;
    if (typeof view.access_token !== "string" || !Number.isInteger(view.expires_in)) return false;
    const expiresIn = view.expires_in as number;
    if (!setSessionToken(view.access_token, expiresIn, now())) return false;
    retryUsed = false;
    scheduleRefresh(expiresIn);
    return true;
  }

  /** Runs inside the refresh lock so another tab's refresh cannot overwrite the new cookie. */
  async function login(input: LoginInput): Promise<LoginResult> {
    if (!locks) return doLogin(input);
    try {
      return await locks.request(LOCK_NAME, { mode: "exclusive" }, () => doLogin(input));
    } catch {
      return { ok: false, reason: "unknown" };
    }
  }

  async function doLogin(input: LoginInput): Promise<LoginResult> {
    let response: Response;
    try {
      response = await post("login", {
        username: input.username,
        password: input.password,
        stay_signed_in: input.staySignedIn,
      });
    } catch {
      return { ok: false, reason: "network" };
    }
    if (response.status === 200) {
      let body: unknown;
      try {
        body = await response.json();
      } catch {
        return { ok: false, reason: "unknown" };
      }
      if (!accept(body)) return { ok: false, reason: "unknown" };
      const mustChange = (body as Partial<LoginView>).must_change_password === true;
      channel?.postMessage({ type: "signed-in" });
      return { ok: true, mustChangePassword: mustChange };
    }
    if (response.status === 401 && (await errorCode(response)) === "login_failed") {
      return { ok: false, reason: "wrong" };
    }
    if (response.status === 429) {
      return { ok: false, reason: "rate_limited", retryAfterSeconds: retryAfter(response) };
    }
    if (response.status === 503) return { ok: false, reason: "not_configured" };
    if (response.status === 409) return { ok: false, reason: "dev_mode" };
    return { ok: false, reason: "unknown" };
  }

  async function doRefresh(): Promise<boolean> {
    let response: Response;
    try {
      response = await post("refresh");
    } catch {
      scheduleRetry();
      return false;
    }
    if (response.status === 401) {
      if (getTokenKind() === "session") clearToken();
      return false;
    }
    if (response.status !== 200) {
      if (response.status >= 500) scheduleRetry();
      return false;
    }
    try {
      return accept(await response.json());
    } catch {
      return false;
    }
  }

  /** One retry after a transient failure, only while the session token is still valid. */
  function scheduleRetry(): void {
    const expiresAt = getExpiresAt();
    if (retryUsed || getTokenKind() !== "session" || expiresAt === null) return;
    if (expiresAt <= now()) return;
    retryUsed = true;
    stopTimer();
    cancelTimer = setTimer(() => {
      cancelTimer = null;
      void refresh();
    }, RETRY_DELAY_SECONDS * 1000);
  }

  function refresh(): Promise<boolean> {
    if (inflight !== null) return inflight;
    const run = locks ? locks.request(LOCK_NAME, { mode: "exclusive" }, doRefresh) : doRefresh();
    const shared = run
      .catch(() => false)
      .finally(() => {
        inflight = null;
      });
    inflight = shared;
    return shared;
  }

  /**
   * The old access token is invalid after a 204 (ADR-0033 D4), so a refresh follows. If that
   * refresh fails the password still changed: return ok with signedOut and raise the normal
   * auth-required event so the app follows the sign-in-again path. A 401 that is not
   * password_wrong (expired access token) refreshes and retries the POST once.
   */
  async function changePassword(
    input: ChangePasswordInput,
    retry = true,
  ): Promise<ChangePasswordResult> {
    const token = getToken();
    const headers: Record<string, string> = {
      [CSRF_HEADER]: "1",
      "Content-Type": "application/json",
    };
    if (token !== null) headers["Authorization"] = `Bearer ${token}`;
    let response: Response;
    try {
      response = await doFetch(`${baseUrl}/api/v1/auth/password`, {
        method: "POST",
        headers,
        credentials: "same-origin",
        cache: "no-store",
        body: JSON.stringify({
          current_password: input.currentPassword,
          new_password: input.newPassword,
        }),
      });
    } catch {
      return { ok: false, reason: "network" };
    }
    if (response.status === 204) {
      if (await refresh()) return { ok: true };
      emitAuthEvent({ type: "auth-required", invalid: false, sentToken: token });
      return { ok: true, signedOut: true };
    }
    if (response.status === 401) {
      if ((await errorCode(response)) === "password_wrong") return { ok: false, reason: "wrong" };
      if (retry && (await refresh())) return changePassword(input, false);
      emitAuthEvent({ type: "auth-required", invalid: true, sentToken: token });
      return { ok: false, reason: "signed_out" };
    }
    if (response.status === 422 && (await errorCode(response.clone())) === "password_policy") {
      return { ok: false, reason: "policy", detail: await policyReason(response) };
    }
    if (response.status === 429) {
      return { ok: false, reason: "rate_limited", retryAfterSeconds: retryAfter(response) };
    }
    if (response.status === 409) return { ok: false, reason: "session_only" };
    return { ok: false, reason: "unknown" };
  }

  async function logout(): Promise<void> {
    stopTimer();
    try {
      await post("logout");
    } catch {
      // Ignored: the local sign-out below still happens.
    }
    clearToken();
    channel?.postMessage({ type: "signed-out" });
  }

  const unsubscribe = subscribe(() => {
    // Never let a later refresh overwrite an API token (or run with no token).
    if (getTokenKind() !== "session") stopTimer();
  });

  const onVisibility = (): void => {
    if (typeof document === "undefined" || document.visibilityState !== "visible") return;
    const expiresAt = getExpiresAt();
    if (getTokenKind() !== "session" || expiresAt === null) return;
    if (expiresAt - now() < REFRESH_MARGIN_SECONDS * 1000) void refresh();
  };
  if (typeof document !== "undefined") document.addEventListener("visibilitychange", onVisibility);

  if (channel) {
    channel.onmessage = (event) => {
      const type = messageType(event.data);
      if (type === "signed-out") {
        stopTimer();
        // Only a cleared session token counts; an API token in this tab is not a session.
        if (getTokenKind() === "session") {
          clearToken();
          emitAuthEvent({ type: "signed-out" });
        }
      } else if (type === "signed-in") {
        if (getToken() === null) void refresh();
      }
    };
  }

  function dispose(): void {
    stopTimer();
    unsubscribe();
    if (typeof document !== "undefined") {
      document.removeEventListener("visibilitychange", onVisibility);
    }
    if (channel) {
      channel.onmessage = null;
      channel.close();
    }
  }

  return { login, changePassword: (input) => changePassword(input), refresh, logout, dispose };
}

export const session = createSession({
  baseUrl: import.meta.env.VITE_API_BASE_URL ?? "",
  fetch: globalThis.fetch.bind(globalThis),
  ...(typeof navigator !== "undefined" && "locks" in navigator
    ? { locks: navigator.locks as unknown as SessionLocks }
    : {}),
  ...(typeof BroadcastChannel !== "undefined"
    ? { channel: new BroadcastChannel(CHANNEL_NAME) as unknown as SessionChannel }
    : {}),
});
