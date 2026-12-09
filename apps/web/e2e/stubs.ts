import { readFileSync } from "node:fs";
import type { Page, Route } from "@playwright/test";

// Every /api/** and /health request is answered here with JSON shaped like apps/api/openapi.json,
// so no API server or database is needed. Requests to any other host are aborted.

const APP_ORIGIN = "http://127.0.0.1:5174";
const PROJECT = "/api/v1/projects/[^/]+";

const DOCS = [1, 2, 3].map((n) => ({
  document_id: `00000000-0000-4000-8000-00000000000${String(n)}`,
  display_name: `sample-${String(n)}.txt`,
  created_at: "2026-11-01T10:00:00Z",
  latest_version_number: 1,
}));

type Body = unknown;

/** Exact GET responses by path pattern; first match wins. */
const GET_STUBS: [RegExp, Body][] = [
  [/^\/health$/, { status: "ok", version: "0.0.0-e2e" }],
  [
    /^\/api\/v1\/auth\/me$/,
    {
      actor_id: "local-dev",
      tenant_id: "local",
      mode: "dev",
      roles: ["owner"],
      // Filled with the build's project id per request; Shell shows a mismatch alert otherwise.
      project_ids: [],
    },
  ],
  [new RegExp(`^${PROJECT}/documents$`), { items: DOCS, offset: 0, limit: 100 }],
  [new RegExp(`^${PROJECT}/index-versions$`), []],
  [new RegExp(`^${PROJECT}/pipelines$`), []],
  [new RegExp(`^${PROJECT}/experiments$`), { items: [], next_before: null, next_before_id: null }],
  [new RegExp(`^${PROJECT}/jobs$`), []],
  [new RegExp(`^${PROJECT}/approvals$`), []],
  [new RegExp(`^${PROJECT}/approval-policy$`), { allow_self_approval: true }],
  [
    new RegExp(`^${PROJECT}/settings/providers$`),
    { api_models: [], providers_file: { status: "absent", endpoints: [] } },
  ],
  [
    new RegExp(`^${PROJECT}/catalogue/techniques$`),
    {
      schema_version: 1,
      total: 0,
      counts_by_status: {},
      counts_by_catalog_status: {},
      allowed_plugin_kinds: {},
      entries: [],
    },
  ],
  [new RegExp(`^${PROJECT}/documents/[^/]+/versions$`), []],
  [new RegExp(`^${PROJECT}/scout/(proposals|runs)$`), []],
];

export interface StubLog {
  /** Paths (no query, headers or bodies) that hit the fallback stub. */
  unknown: string[];
  /** Hosts that were blocked. */
  blocked: string[];
}

/** Install the stubs on a page. Returns a log of unexpected traffic for assertions. */
export async function stubBackend(page: Page): Promise<StubLog> {
  const log: StubLog = { unknown: [], blocked: [] };

  await page.route("**/*", async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.origin !== APP_ORIGIN) {
      log.blocked.push(url.host);
      await route.abort("blockedbyclient");
      return;
    }
    const path = url.pathname;
    if (!path.startsWith("/api/") && path !== "/health") {
      await route.continue();
      return;
    }
    const method = route.request().method();
    if (method === "GET") {
      const hit = GET_STUBS.find(([re]) => re.test(path));
      if (hit) {
        let body = hit[1];
        if (path === "/api/v1/auth/me") body = { ...(body as object), project_ids: [PROJECT_ID] };
        await route.fulfill({ status: 200, json: body });
        return;
      }
    }
    // Fallback: a clear, harmless answer. GETs get an empty list; writes are refused.
    log.unknown.push(`${method} ${path}`);
    if (method === "GET") await route.fulfill({ status: 200, json: [] });
    else
      await route.fulfill({
        status: 501,
        json: { error: { code: "e2e_stub", message: "Not stubbed in e2e tests." } },
      });
  });
  return log;
}

// The default project id baked into the dev build (src/config.ts); VITE_PROJECT_ID overrides it.
const configSource = readFileSync(new URL("../src/config.ts", import.meta.url), "utf8");
export const PROJECT_ID: string =
  process.env.VITE_PROJECT_ID ?? /"([0-9a-f-]{36})"/.exec(configSource)?.[1] ?? "";

function loadLocale(lang: "en" | "ar"): Record<string, string> {
  const raw = readFileSync(new URL(`../src/i18n/locales/${lang}.json`, import.meta.url), "utf8");
  return JSON.parse(raw) as Record<string, string>;
}

export const en = loadLocale("en");
export const ar = loadLocale("ar");

/** The 12 flow steps in order, with the route each one opens (mirrors src/flow/steps.ts). */
export const STEPS: { id: string; route: string }[] = [
  { id: "upload", route: "/documents" },
  { id: "extract", route: "/documents" },
  { id: "normalize", route: "/documents" },
  { id: "anchors", route: "/documents" },
  { id: "chunk", route: "/chunking" },
  { id: "index", route: "/pipelines" },
  { id: "retrieve", route: "/retrieval" },
  { id: "rerank", route: "/retrieval" },
  { id: "pack", route: "/assistant" },
  { id: "generate", route: "/assistant" },
  { id: "validate", route: "/assistant" },
  { id: "evaluate", route: "/experiments" },
];

export function stepTitle(id: string, dict: Record<string, string> = en): string {
  const v = dict[`flow.step.${id}.title`];
  if (v === undefined) throw new Error(`missing title for ${id}`);
  return v;
}
