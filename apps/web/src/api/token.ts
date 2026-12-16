// Token holder (ADR-0030 D6, ADR-0033). An API token (ragf_) lives in module memory and is
// mirrored to sessionStorage only (never localStorage or cookies). A session JWT lives in
// memory only and is never written to any storage. Neither is logged or put in a URL.

const STORAGE_KEY = "ragf.apiToken";
const FORMAT = /^ragf_[a-z2-7]{8}_[A-Za-z0-9_-]{43}$/;
const JWT_FORMAT = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;
const JWT_MAX_LENGTH = 4096;
const MAX_EXPIRES_IN = 86400;

export type TokenKind = "api" | "session";

type Listener = () => void;

const listeners = new Set<Listener>();

function readStored(): string | null {
  try {
    const value = window.sessionStorage.getItem(STORAGE_KEY);
    return value !== null && FORMAT.test(value) ? value : null;
  } catch {
    return null;
  }
}

let current: string | null = readStored();
let kind: TokenKind | null = current === null ? null : "api";
let expiresAt: number | null = null;

function notify(): void {
  for (const listener of Array.from(listeners)) listener();
}

function removeStored(): void {
  try {
    window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // Nothing to remove.
  }
}

export function getToken(): string | null {
  return current;
}

export function getTokenKind(): TokenKind | null {
  return current === null ? null : kind;
}

/** Expiry (epoch ms) of a session token; null for API tokens or no token. */
export function getExpiresAt(): number | null {
  return current !== null && kind === "session" ? expiresAt : null;
}

/** Returns false (and stores nothing) when the value does not look like an API token. */
export function setToken(value: string): boolean {
  if (!FORMAT.test(value)) return false;
  current = value;
  kind = "api";
  expiresAt = null;
  try {
    window.sessionStorage.setItem(STORAGE_KEY, value);
  } catch {
    // Storage unavailable: the in-memory copy still works for this page load.
  }
  notify();
  return true;
}

/**
 * Keeps a session JWT in memory only and drops any stored API token. Returns false (and
 * changes nothing) when the value is not JWT-shaped or `expiresInSeconds` is not an
 * integer from 1 to 86400.
 */
export function setSessionToken(
  jwt: string,
  expiresInSeconds: number,
  now: number = Date.now(),
): boolean {
  if (typeof jwt !== "string" || jwt.length > JWT_MAX_LENGTH || !JWT_FORMAT.test(jwt)) {
    return false;
  }
  if (
    !Number.isInteger(expiresInSeconds) ||
    expiresInSeconds < 1 ||
    expiresInSeconds > MAX_EXPIRES_IN
  ) {
    return false;
  }
  current = jwt;
  kind = "session";
  expiresAt = now + expiresInSeconds * 1000;
  removeStored();
  notify();
  return true;
}

export function clearToken(): void {
  current = null;
  kind = null;
  expiresAt = null;
  removeStored();
  notify();
}

export function subscribe(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
