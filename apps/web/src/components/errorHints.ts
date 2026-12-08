// Maps an HTTP status (or "network") to an i18n hint key for ErrorState.
export type ErrorKind = number | "network";

const HINT_KEYS: Record<string, string> = {
  network: "errorHint.network",
  "401": "errorHint.401",
  "403": "errorHint.403",
  "404": "errorHint.404",
  "409": "errorHint.409",
  "422": "errorHint.422",
  "429": "errorHint.429",
  "503": "errorHint.503",
};

export function errorHintKey(kind: ErrorKind | null | undefined): string | null {
  if (kind === null || kind === undefined) return null;
  return HINT_KEYS[String(kind)] ?? null;
}
