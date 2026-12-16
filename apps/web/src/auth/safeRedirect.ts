const REDIRECT_RE = /^\/[A-Za-z0-9\-._~/?=&%:#]*$/;
// Control, zero-width and bidi formatting characters, also when percent-encoded.
const HIDDEN_RE = new RegExp(
  "[" +
    "\\u0000-\\u001f\\u007f-\\u009f" +
    "\\u200b-\\u200f\\u2028-\\u202e\\u2060-\\u2069\\ufeff" +
    "]",
);

/** A post-login target is only ever a same-origin path; anything else becomes undefined. */
export function safeRedirect(v: unknown): string | undefined {
  if (typeof v !== "string" || v.length > 512) return undefined;
  if (!v.startsWith("/") || v.startsWith("//") || v.startsWith("/\\")) return undefined;
  if (v === "/login" || v.startsWith("/login?") || v.startsWith("/login#")) return undefined;
  if (v.startsWith("/login/")) return undefined;
  if (!REDIRECT_RE.test(v)) return undefined;
  try {
    if (HIDDEN_RE.test(decodeURIComponent(v))) return undefined;
  } catch {
    return undefined;
  }
  return v;
}
