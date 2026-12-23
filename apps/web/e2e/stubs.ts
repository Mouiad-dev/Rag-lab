import { readFileSync } from "node:fs";
import type { Page, Route } from "@playwright/test";
import type { components } from "../src/api/schema";

// Every /api/** and /health request is answered here with JSON shaped like apps/api/openapi.json,
// so no API server or database is needed. Requests to any other host are aborted.

const APP_ORIGIN = "http://127.0.0.1:5174";
const PROJECT = "/api/v1/projects/[^/]+";

type Schemas = components["schemas"];
type Body = unknown;
/** A GET path pattern and its JSON answer. */
export type Stub = [RegExp, Body];

// The default project id baked into the dev build (src/config.ts); VITE_PROJECT_ID overrides it.
const configSource = readFileSync(new URL("../src/config.ts", import.meta.url), "utf8");
export const PROJECT_ID: string =
  process.env.VITE_PROJECT_ID ?? /"([0-9a-f-]{36})"/.exec(configSource)?.[1] ?? "";

const DOCS = [1, 2, 3].map((n) => ({
  document_id: `00000000-0000-4000-8000-00000000000${String(n)}`,
  display_name: `sample-${String(n)}.txt`,
  created_at: "2026-11-01T10:00:00Z",
  latest_version_number: 1,
}));

/** A fake signed-in admin. Shell shows a project mismatch alert unless the project id is listed. */
const ME: Schemas["MeView"] = {
  actor_id: "e2e-admin",
  display_name: null,
  mode: "session",
  must_change_password: false,
  project_ids: [PROJECT_ID],
  roles: ["admin"],
  tenant_id: "local",
};

/**
 * The refresh answer. The value is not a real token. It only has the three-part shape that
 * src/api/token.ts accepts, so the Shell treats the visitor as signed in.
 */
const REFRESH: Schemas["LoginView"] = {
  access_token: "e2e.not-a-token.stub",
  expires_in: 900,
  must_change_password: false,
  token_type: "bearer",
};

// No accuracy test has run yet, so every number is "Not recorded".
const ACCURACY: Schemas["AccuracyOverviewView"] = {
  contract_version: "1.3",
  latest: {
    abstention_correctness: null,
    answers: null,
    citation_accuracy: null,
    dataset_id: "e2e-set",
    dataset_version: "1",
    end_to_end_ms: null,
    experiment_id: "e2e-exp",
    faithfulness: null,
    recorded_at: "2026-11-02T10:00:00Z",
    recorded_by: "e2e-admin",
    review: [],
    split: "dev",
    techniques: [],
    ttft_ms: null,
  },
  trend: [],
  unreadable: 0,
};

// The key is shown only as its last four characters; the API never returns a full key.
export const KEY_LAST4 = "abcd";
const KEYS: Schemas["ProviderKeysView"] = {
  store_enabled: true,
  endpoints: [
    {
      adapter: "openai_compatible",
      endpoint_id: "e2e-endpoint",
      key_source: "store",
      local: false,
      needs_key: true,
      origin: null,
      credential: {
        created_at: "2026-11-01T10:00:00Z",
        created_by: "e2e-admin",
        endpoint_id: "e2e-endpoint",
        has_key: true,
        id: "00000000-0000-4000-8000-0000000000c1",
        last4: KEY_LAST4,
        last_test_status: null,
        last_tested_at: null,
        name: "E2E key",
        updated_at: "2026-11-01T10:00:00Z",
        updated_by: "e2e-admin",
      },
    },
  ],
};

export const FILE_NAMES = ["handbook.pdf", "notes.txt"] as const;
const FILES: Schemas["FilesPageView"] = {
  limit: 20,
  offset: 0,
  items: FILE_NAMES.map((name, i) => ({
    added_at: "2026-11-01T10:00:00Z",
    document_id: `00000000-0000-4000-8000-0000000000f${String(i)}`,
    latest_version_id: `00000000-0000-4000-8000-0000000000e${String(i)}`,
    media_type: i === 0 ? "application/pdf" : "text/plain",
    name,
    page_count: i === 0 ? 12 : null,
    status: "ready",
    updated_at: "2026-11-01T10:00:00Z",
    version_count: 1,
  })),
};

export const APPROVAL_TOOL = "web.search";
const APPROVALS: Schemas["ApprovalView"][] = [
  {
    args_json: '{"query":"e2e"}',
    args_sha256: "a".repeat(64),
    call_actor: "e2e-agent",
    decided_at: null,
    decided_by: null,
    expires_at: "2099-01-01T00:00:00Z",
    id: "00000000-0000-4000-8000-0000000000a1",
    requested_at: "2026-11-01T10:00:00Z",
    run_id: null,
    self_decided: false,
    source_id: "e2e-source",
    status: "pending",
    tool: APPROVAL_TOOL,
  },
];

const JOBS: Schemas["JobListView"][] = [
  {
    attempt: 1,
    created_at: "2026-11-01T10:00:00Z",
    error_code: null,
    job_id: "00000000-0000-4000-8000-0000000000b1",
    job_type: "index.build",
    status: "running",
    updated_at: "2026-11-01T10:00:05Z",
  },
];

// One finished local question, so the Cost and History pages show data instead of empty states.
const RUN_ITEM: Schemas["UsageRunItem"] = {
  actor: "e2e-admin",
  cost_usd: "0",
  created_at: "2026-11-02T10:00:00Z",
  estimated_max_usd: "0",
  local: true,
  model_profile_id: "e2e-local-model",
  question: "What is in the handbook?",
  run_id: "00000000-0000-4000-8000-0000000000d1",
  status: "answered",
  technique_id: "R02",
};

// Two files that were read and are searchable; nothing is running.
const PIPELINE_STATUS: Schemas["PipelineStatusView"] = {
  contract_version: "1.0",
  at: "2026-11-02T10:00:00Z",
  files: { count: 2, versions: 2, last_added_at: "2026-11-01T10:00:00Z" },
  reading: { files_read: 2, files_waiting: 0, pages: 12, chars: 5400, blocks: 30 },
  index: {
    ready: {
      id: "00000000-0000-4000-8000-0000000003a1",
      chunk_count: 24,
      files: 2,
      embedding_model: "bge-m3",
      embedding_dim: 1024,
      chunker_id: "C05",
      ready_at: "2026-11-01T10:05:00Z",
      build_ms: 4200,
    },
    building: null,
    files_not_indexed: 0,
  },
  jobs: [],
};

/** Exact GET responses by path pattern; first match wins. */
const GET_STUBS: Stub[] = [
  [/^\/health$/, { status: "ok", version: "0.0.0-e2e" }],
  [/^\/api\/v1\/auth\/me$/, ME],
  [new RegExp(`^${PROJECT}/accuracy$`), ACCURACY],
  [/^\/api\/v1\/admin\/credentials$/, KEYS],
  [new RegExp(`^${PROJECT}/files$`), FILES],
  [new RegExp(`^${PROJECT}/documents$`), { items: DOCS, offset: 0, limit: 100 }],
  [new RegExp(`^${PROJECT}/index-versions$`), []],
  [new RegExp(`^${PROJECT}/pipeline-status$`), PIPELINE_STATUS],
  [new RegExp(`^${PROJECT}/pipelines$`), []],
  [new RegExp(`^${PROJECT}/experiments$`), { items: [], next_before: null, next_before_id: null }],
  [new RegExp(`^${PROJECT}/jobs$`), JOBS],
  [new RegExp(`^${PROJECT}/approvals$`), APPROVALS],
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
  [
    new RegExp(`^${PROJECT}/usage/summary$`),
    {
      contract_version: "1.0",
      daily: [],
      days: 7,
      per_question_usd: null,
      who: "mine",
      month: {
        cap_percent: null,
        cap_spent_usd: "0",
        cost_usd: "0",
        monthly_cap_usd: null,
        questions: 1,
        unknown_cost: 0,
      },
      today: { cost_usd: "0", questions: 0, unknown_cost: 0 },
    } satisfies Schemas["UsageSummaryView"],
  ],
  [
    new RegExp(`^${PROJECT}/usage/runs$`),
    {
      items: [RUN_ITEM],
      next_before: null,
      next_before_id: null,
    } satisfies Schemas["UsageRunList"],
  ],
  [
    new RegExp(`^${PROJECT}/usage/runs/[^/]+$`),
    {
      ...RUN_ITEM,
      saved_percent: null,
      steps: [
        {
          cached_tokens: 0,
          cost_usd: "0",
          estimated_max_usd: "0",
          input_tokens: 120,
          local: true,
          model_profile_id: "e2e-local-model",
          output_tokens: 40,
          provider: "ollama",
          step: "generating",
        },
      ],
    } satisfies Schemas["UsageRunDetail"],
  ],
  [
    new RegExp(`^${PROJECT}/controls/estimate$`),
    {
      contract_version: "1.0",
      data_location: "this_computer",
      estimate: {
        blocked_by_cap: false,
        contract_version: "1.1",
        monthly_cap_usd: null,
        paid_steps: 0,
        steps: [],
        total_max_usd: "0",
      },
    } satisfies Schemas["NextQuestionEstimateView"],
  ],
  [
    new RegExp(`^${PROJECT}/controls$`),
    { can_admin: true, contract_version: "1.0", items: [] } satisfies Schemas["ControlsView"],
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

/**
 * Install the stubs on a page. `overrides` win over the defaults. Returns a log of unexpected
 * traffic for assertions.
 */
export async function stubBackend(page: Page, overrides: Stub[] = []): Promise<StubLog> {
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
      const hit = [...overrides, ...GET_STUBS].find(([re]) => re.test(path));
      if (hit) {
        await route.fulfill({ status: 200, json: hit[1] });
        return;
      }
    }
    // The only write the stubs accept: the session refresh Shell sends on start.
    if (method === "POST" && path === "/api/v1/auth/refresh") {
      await route.fulfill({ status: 200, json: REFRESH });
      return;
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

function loadLocale(lang: "en" | "ar"): Record<string, string> {
  const raw = readFileSync(new URL(`../src/i18n/locales/${lang}.json`, import.meta.url), "utf8");
  return JSON.parse(raw) as Record<string, string>;
}

export const en = loadLocale("en");
export const ar = loadLocale("ar");

/** The 12 flow steps in order, with the route each one opens (mirrors src/flow/steps.ts). */
export const STEPS: { id: string; route: string }[] = [
  { id: "upload", route: "/dev/files" },
  { id: "extract", route: "/dev/files" },
  { id: "normalize", route: "/dev/files" },
  { id: "anchors", route: "/dev/files" },
  { id: "chunk", route: "/dev/chunking" },
  { id: "index", route: "/dev/pipelines" },
  { id: "retrieve", route: "/dev/retrieval" },
  { id: "rerank", route: "/dev/retrieval" },
  { id: "pack", route: "/dev/assistant" },
  { id: "generate", route: "/dev/assistant" },
  { id: "validate", route: "/dev/assistant" },
  { id: "evaluate", route: "/dev/experiments" },
];

export function stepTitle(id: string, dict: Record<string, string> = en): string {
  const v = dict[`flow.step.${id}.title`];
  if (v === undefined) throw new Error(`missing title for ${id}`);
  return v;
}
