/** Reads the API error envelope {error: {code, detail: {reason}}} without trusting its shape. */
export interface ApiProblem {
  status: number | "network";
  code: string | null;
  reason: string | null;
}

export function readProblem(error: unknown, status: number): ApiProblem {
  const body = error as { error?: { code?: unknown; detail?: { reason?: unknown } } } | undefined;
  const code = body?.error?.code;
  const reason = body?.error?.detail?.reason;
  return {
    status,
    code: typeof code === "string" ? code : null,
    reason: typeof reason === "string" ? reason : null,
  };
}
