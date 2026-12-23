import type { components } from "../src/api/schema";
import { PROJECT_ID, type Stub } from "./stubs.ts";

// Fuller answers for the axe scan, so it checks table rows, switches, charts and status pills
// instead of empty states. Made-up values, typed against the API schema.

type Schemas = components["schemas"];
const PROJECT = "/api/v1/projects/[^/]+";

const user = (
  n: number,
  username: string,
  over: Partial<Schemas["UserView"]> = {},
): Schemas["UserView"] => ({
  created_at: "2026-11-01T10:00:00Z",
  created_by: "e2e-admin",
  disabled: false,
  display_name: username,
  id: `00000000-0000-4000-8000-0000000002a${String(n)}`,
  last_login_at: "2026-11-02T10:00:00Z",
  must_change_password: false,
  password_changed_at: "2026-11-01T10:00:00Z",
  project_ids: [PROJECT_ID],
  role: "member",
  username,
  ...over,
});

const USERS: Schemas["UserView"][] = [
  user(1, "e2e-admin", { role: "admin" }),
  user(2, "e2e-member"),
  user(3, "e2e-new", { must_change_password: true, last_login_at: null }),
  user(4, "e2e-off", { disabled: true }),
];

const control = (
  over: Pick<Schemas["ControlItemView"], "id" | "group" | "kind"> &
    Partial<Schemas["ControlItemView"]>,
): Schemas["ControlItemView"] => ({
  applies: "ask",
  can_change: true,
  choices: [],
  default: null,
  locked: false,
  max_usd: null,
  project_only: false,
  project_value: null,
  runtime_value: null,
  source: "default",
  user_value: null,
  value: null,
  ...over,
});

const CONTROLS: Schemas["ControlsView"] = {
  can_admin: true,
  contract_version: "1.0",
  items: [
    control({ id: "paid_models", group: "money", kind: "switch", default: false, value: false }),
    control({
      id: "max_cost_per_question_usd",
      group: "money",
      kind: "money",
      default: "0",
      value: "0.05",
      user_value: "0.05",
      source: "user",
      max_usd: "10",
    }),
    control({
      id: "send_file_text_online",
      group: "privacy",
      kind: "switch",
      default: false,
      value: false,
      project_value: false,
      source: "project",
      locked: true,
    }),
    control({
      id: "always_cite",
      group: "answers",
      kind: "switch",
      default: true,
      value: true,
      applies: "tests_only",
    }),
    control({
      id: "sources_to_read",
      group: "answers",
      kind: "choice",
      choices: ["3", "5", "8"],
      value: "5",
      user_value: "5",
      source: "user",
    }),
    control({
      id: "max_wait",
      group: "speed",
      kind: "choice",
      choices: ["30", "60", "120"],
      source: "unset",
      runtime_value: "60",
    }),
    control({
      id: "piece_size",
      group: "files",
      kind: "choice",
      choices: ["200", "400", "800"],
      applies: "next_index",
      project_only: true,
      project_value: "400",
      source: "project",
      value: "400",
    }),
  ],
};

const INDEX_VERSIONS: Schemas["IndexVersionView"][] = [
  {
    chunk_count: 24,
    chunker_id: "recursive",
    chunker_version: "1",
    created_at: "2026-11-01T10:00:00Z",
    embedding_dim: 1024,
    embedding_key: "ollama/bge-m3/1024",
    embedding_model: "bge-m3",
    embedding_provider: "ollama",
    extraction_view_count: 2,
    id: "00000000-0000-4000-8000-0000000003a1",
    ready_at: "2026-11-01T10:05:00Z",
    state: "ready",
  },
];

const score = (id: string, hit: number): Schemas["TechniqueScoreView"] => ({
  hit_rate_at_5: hit,
  label: id,
  mrr: hit,
  n_answerable: 8,
  n_cases: 10,
  n_errors: 0,
  ndcg_at_5: hit,
  recall_at_5: hit,
  technique_id: id,
});

const ACCURACY: Schemas["AccuracyOverviewView"] = {
  contract_version: "1.3",
  latest: {
    abstention_correctness: 0.5,
    answers: {
      technique_id: "R02",
      answer_model: "gemma4:e4b",
      judge_model: "gemma4:e4b",
      n_answered: 8,
      n_citations: 10,
      n_errors: 1,
      n_judged: 8,
      n_not_run: 0,
      n_too_long: 0,
      n_withheld: 1,
      n_questions: 10,
      n_unanswerable: 2,
      n_unanswerable_total: 2,
    },
    citation_accuracy: 0.9,
    dataset_id: "e2e-set",
    dataset_version: "1",
    end_to_end_ms: 2400,
    experiment_id: "e2e-exp-2",
    faithfulness: 0.75,
    recorded_at: "2026-11-02T10:00:00Z",
    recorded_by: "e2e-admin",
    review: [
      {
        case_id: "case-1",
        first_relevant_rank: null,
        technique_label: "R01",
        verdict: "not_found",
      },
      { case_id: "case-2", first_relevant_rank: 4, technique_label: "R02", verdict: "found_late" },
      { case_id: "case-3", first_relevant_rank: null, technique_label: "R01", verdict: "error" },
      {
        case_id: "case-4",
        first_relevant_rank: null,
        technique_label: "R01",
        verdict: "should_decline",
      },
      { case_id: "case-5", first_relevant_rank: null, technique_label: "R01", verdict: "declined" },
    ],
    split: "dev",
    techniques: [score("R01", 0.6), score("R02", 0.8)],
    ttft_ms: 600,
  },
  trend: [
    {
      experiment_id: "e2e-exp-1",
      hit_rate_at_5: 0.7,
      recorded_at: "2026-11-01T10:00:00Z",
      technique_label: "R02",
    },
    {
      experiment_id: "e2e-exp-2",
      hit_rate_at_5: 0.8,
      recorded_at: "2026-11-02T10:00:00Z",
      technique_label: "R02",
    },
  ],
  unreadable: 0,
};

const TEST_SETS: Schemas["TestSetView"][] = [
  {
    dataset_id: "e2e-set",
    dataset_version: "1",
    description: "Sample questions",
    languages: ["en", "ar"],
    n_questions: 10,
  },
];

const USAGE: Schemas["UsageSummaryView"] = {
  contract_version: "1.0",
  daily: [
    { day: "2026-11-01", cost_usd: "0.02", questions: 2, unknown_cost: 0 },
    { day: "2026-11-02", cost_usd: "0.05", questions: 3, unknown_cost: 1 },
  ],
  days: 7,
  estimate_vs_real_percent: 80,
  month: {
    cap_percent: 85,
    cap_spent_usd: "0.85",
    cost_usd: "0.85",
    monthly_cap_usd: "1",
    questions: 5,
    unknown_cost: 1,
  },
  per_question_usd: "0.014",
  today: { cost_usd: "0.05", questions: 3, unknown_cost: 1 },
  who: "mine",
};

// A long name and an unknown page count: together they once made the whole page scroll sideways.
const FILES: Schemas["FilesPageView"] = {
  limit: 20,
  offset: 0,
  items: [
    { name: "handbook.pdf", page_count: 12, media_type: "application/pdf" },
    {
      name: "Quarterly_financial_report_for_the_whole_company_2026_final_version.txt",
      page_count: null,
      media_type: "text/plain",
    },
  ].map((file, i) => ({
    ...file,
    added_at: "2026-11-01T10:00:00Z",
    document_id: `00000000-0000-4000-8000-0000000004f${String(i)}`,
    latest_version_id: `00000000-0000-4000-8000-0000000004e${String(i)}`,
    status: "ready",
    updated_at: "2026-11-01T10:00:00Z",
    version_count: 1,
  })),
};

export const A11Y_STUBS: Stub[] = [
  [new RegExp(`^${PROJECT}/files$`), FILES],
  [/^\/api\/v1\/admin\/users$/, USERS],
  [new RegExp(`^${PROJECT}/controls$`), CONTROLS],
  [new RegExp(`^${PROJECT}/index-versions$`), INDEX_VERSIONS],
  [new RegExp(`^${PROJECT}/accuracy$`), ACCURACY],
  [new RegExp(`^${PROJECT}/accuracy/test-sets$`), TEST_SETS],
  [new RegExp(`^${PROJECT}/usage/summary$`), USAGE],
];
