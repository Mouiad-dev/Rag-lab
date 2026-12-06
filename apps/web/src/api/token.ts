// API token holder (ADR-0030 D6). The token lives in module memory and is mirrored to
// sessionStorage only (never localStorage or cookies). It is never logged or put in a URL.

const STORAGE_KEY = "ragf.apiToken";
const FORMAT = /^ragf_[a-z2-7]{8}_[A-Za-z0-9_-]{43}$/;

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

function notify(): void {
  for (const listener of Array.from(listeners)) listener();
}

export function getToken(): string | null {
  return current;
}

/** Returns false (and stores nothing) when the value does not look like an API token. */
export function setToken(value: string): boolean {
  if (!FORMAT.test(value)) return false;
  current = value;
  try {
    window.sessionStorage.setItem(STORAGE_KEY, value);
  } catch {
    // Storage unavailable: the in-memory copy still works for this page load.
  }
  notify();
  return true;
}

export function clearToken(): void {
  current = null;
  try {
    window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // Nothing to clear.
  }
  notify();
}

export function subscribe(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
