import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import { createApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";
import ControlsPage from "./ControlsPage.tsx";

type Item = components["schemas"]["ControlItemView"];

const BASE = `http://localhost/api/v1/projects/${PROJECT_ID}/controls`;

function base(over: Partial<Item> & Pick<Item, "id" | "group" | "kind">): Item {
  return {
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
  };
}

const sw = (id: string, group: string, over: Partial<Item> = {}) =>
  base({ id, group, kind: "switch", value: false, default: false, ...over });
const ch = (id: string, group: string, choices: string[], over: Partial<Item> = {}) =>
  base({ id, group, kind: "choice", choices, ...over });

function makeItems(): Item[] {
  return [
    sw("paid_models", "money"),
    base({
      id: "max_cost_per_question_usd",
      group: "money",
      kind: "money",
      value: "0.5",
      max_usd: "10",
    }),
    base({
      id: "max_cost_per_month_usd",
      group: "money",
      kind: "money",
      value: "20",
      max_usd: "1000",
      project_only: true,
      can_change: false,
    }),
    sw("send_file_text_online", "privacy", { locked: true }),
    sw("web_fallback", "privacy", { applies: "tests_only" }),
    sw("keep_file_text_in_logs", "privacy", { project_only: true, can_change: false }),
    sw("always_cite", "answers", { value: true, applies: "tests_only" }),
    sw("allow_dont_know", "answers", { value: true, applies: "tests_only" }),
    ch("creativity", "answers", ["exact", "a_little", "more"], { runtime_value: "0.3" }),
    ch("sources_to_read", "answers", ["3", "5", "8"], { value: "5" }),
    ch("search_by", "search", ["meaning", "words", "both"], {
      value: "meaning",
      applies: "tests_only",
    }),
    sw("check_again", "search", { applies: "tests_only" }),
    ch("look_again", "search", ["0", "1", "2"], { value: "0", applies: "tests_only" }),
    ch("max_wait", "speed", ["30", "60", "120"], { value: "60" }),
    sw("reuse_answers", "speed", { applies: "tests_only" }),
    ch("piece_size", "files", ["200", "400", "800"], {
      value: "400",
      applies: "next_index",
      project_only: true,
      can_change: false,
    }),
    ch("piece_overlap", "files", ["0", "60", "120"], {
      value: "0",
      applies: "next_index",
      project_only: true,
      can_change: false,
    }),
  ];
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

interface Mock {
  puts: { id: string; body: Record<string, unknown> }[];
  deletes: { id: string; target: string | null }[];
  rebuilds: string[];
  estimateCalls: number;
  render: () => void;
}

function setup(
  opts: {
    putError?: { status: number; code: string };
    rebuildError?: number;
    getError?: number;
    admin?: boolean;
    projectPiece?: boolean;
    userOverride?: boolean;
    projectChoice?: boolean;
    lockedSwitch?: boolean;
    estimateValues?: (string | null)[];
    blockedReason?: string | null;
    reindexNeeded?: boolean;
    noReadyIndex?: boolean;
  } = {},
): Mock {
  const items = makeItems();
  if (opts.projectPiece) {
    const item = items.find((entry) => entry.id === "piece_size")!;
    item.project_value = "400";
  }
  if (opts.projectChoice) {
    const item = items.find((entry) => entry.id === "sources_to_read")!;
    item.value = "8";
    item.user_value = "8";
    item.project_value = "5";
    item.source = "user";
  }
  if (opts.lockedSwitch) items[0]!.locked = true;
  if (opts.userOverride) {
    const item = items[0]!;
    item.user_value = true;
    item.value = true;
    item.source = "user";
  }
  const puts: Mock["puts"] = [];
  const deletes: Mock["deletes"] = [];
  const rebuilds: string[] = [];
  let estimateCalls = 0;
  const fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = req.url;
    if (req.method === "GET" && url.includes("/controls/estimate")) {
      const index = estimateCalls++;
      const values = opts.estimateValues ?? ["0"];
      return json({
        contract_version: "1.0",
        data_location: "this_computer",
        estimate: {
          blocked_by_cap: opts.blockedReason !== undefined && opts.blockedReason !== null,
          blocked_reason: opts.blockedReason ?? null,
          total_max_usd: values[Math.min(index, values.length - 1)] ?? null,
        },
      });
    }
    if (req.method === "GET" && url.includes("/index-versions")) {
      return json(
        opts.noReadyIndex ? [] : [{ id: "idx-1", state: "ready", contract_version: "1.0" }],
      );
    }
    if (req.method === "POST" && url.includes(":rebuild")) {
      rebuilds.push(url.split("/").at(-1)?.split(":")[0] ?? "");
      if (opts.rebuildError)
        return json({ error: { code: "boom", message: "x" } }, opts.rebuildError);
      return json({});
    }
    if (req.method === "GET" && url === BASE) {
      if (opts.getError) return json({ error: { code: "boom", message: "x" } }, opts.getError);
      return json({ can_admin: opts.admin ?? false, contract_version: "1.0", items });
    }
    if (req.method === "PUT" && url.startsWith(`${BASE}/`)) {
      const id = url.slice(BASE.length + 1).split("?")[0] ?? "";
      const body = (await req.json()) as Record<string, unknown>;
      puts.push({ id, body });
      if (opts.putError) {
        return json(
          { error: { code: opts.putError.code, message: "server text" } },
          opts.putError.status,
        );
      }
      const item = items.find((i) => i.id === id);
      if (item) {
        if (body.value !== undefined) {
          item.value = body.value as Item["value"];
          if (body.target === "me") {
            item.user_value = item.value;
            item.source = "user";
          } else {
            item.project_value = item.value;
            item.source = "project";
          }
        }
        if (body.locked !== undefined) item.locked = body.locked as boolean;
      }
      return json({
        can_admin: opts.admin ?? false,
        contract_version: "1.0",
        items,
        reindex_needed: opts.reindexNeeded ?? false,
      });
    }
    if (req.method === "DELETE" && url.startsWith(`${BASE}/`)) {
      const id = url.slice(BASE.length + 1).split("?")[0] ?? "";
      deletes.push({ id, target: new URL(url).searchParams.get("target") });
      const item = items.find((i) => i.id === id);
      if (item) {
        item.user_value = null;
        item.value = item.project_value ?? item.default;
        item.source = item.project_value === null ? "default" : "project";
      }
      return json({ can_admin: opts.admin ?? false, contract_version: "1.0", items });
    }
    return json({ error: { code: "not_found", message: "x" } }, 404);
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch });
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return {
    puts,
    deletes,
    rebuilds,
    get estimateCalls() {
      return estimateCalls;
    },
    render: () =>
      render(
        <QueryClientProvider client={queryClient}>
          <ControlsPage client={client} />
        </QueryClientProvider>,
      ),
  };
}

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

test("renders 6 groups and 17 controls in English", async () => {
  setup().render();
  expect(
    await screen.findByRole("heading", { level: 1, name: en["controls.title"] }),
  ).toBeVisible();
  expect(await screen.findAllByRole("heading", { level: 2 })).toHaveLength(6);
  expect(screen.getAllByRole("switch")).toHaveLength(8);
  expect(screen.getAllByRole("group").filter((g) => g.tagName === "DIV")).toHaveLength(6 + 7);
  expect(screen.getAllByRole("textbox")).toHaveLength(2);
  expect(screen.getByText(en["controls.item.web_fallback.label"])).toBeVisible();
  expect(screen.getByText(en["controls.footer"])).toBeVisible();
});

test("renders in Arabic with rtl direction", async () => {
  await i18n.changeLanguage("ar");
  setup({ admin: true }).render();
  expect(
    await screen.findByRole("heading", { level: 1, name: ar["controls.title"] }),
  ).toBeVisible();
  expect(document.documentElement.dir).toBe("rtl");
  expect(await screen.findAllByRole("heading", { level: 2 })).toHaveLength(6);
  expect(screen.getAllByRole("heading", { level: 2 })[0]?.textContent).toMatch(
    /\p{Script=Arabic}/u,
  );
  expect(screen.getByText(ar["controls.item.paid_models.label"])).toBeVisible();
  expect(
    await screen.findByText(ar["controls.nextQuestion"].replace("{{cost}}", ar["ask.flow.free"])),
  ).toBeVisible();
  const radios = screen.getByRole("radiogroup", { name: ar["controls.change_for"] });
  fireEvent.click(within(radios).getByRole("radio", { name: ar["controls.everyone"] }));
  const group = screen.getByRole("group", { name: ar["controls.item.piece_size.label"] });
  fireEvent.click(within(group).getByRole("button", { name: /\u0643\u0628\u064a\u0631/ }));
  expect(await screen.findByRole("dialog")).toHaveTextContent(ar["controls.reindex.title"]);
});

test("a member never sees admin target or lock controls", async () => {
  setup().render();
  await screen.findAllByRole("heading", { level: 2 });
  expect(screen.queryByRole("radiogroup", { name: en["controls.change_for"] })).toBeNull();
  expect(screen.queryByRole("button", { name: en["controls.lock"] })).toBeNull();
});

test("an admin can edit project values and lock a row", async () => {
  const mock = setup({ admin: true });
  mock.render();
  const radios = await screen.findByRole("radiogroup", { name: en["controls.change_for"] });
  fireEvent.click(within(radios).getByRole("radio", { name: en["controls.everyone"] }));
  const group = screen.getByRole("group", { name: en["controls.item.sources_to_read.label"] });
  fireEvent.click(within(group).getByRole("button", { name: "8" }));
  await waitFor(() => expect(mock.puts).toHaveLength(1));
  expect(mock.puts[0]).toEqual({ id: "sources_to_read", body: { target: "project", value: "8" } });
  expect(screen.getByText(en["controls.footer_everyone"])).toBeVisible();

  const row = screen.getByTestId("control-row-paid_models");
  const lock = within(row).getByRole("button", { name: en["controls.lock"] });
  fireEvent.click(lock);
  await waitFor(() => expect(mock.puts).toHaveLength(2));
  expect(mock.puts[1]).toEqual({ id: "paid_models", body: { target: "project", locked: true } });
  expect(within(row).getByRole("button", { name: en["controls.lock"] })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(within(row).getByText(en["controls.hint.locked"])).toBeVisible();
});

test("Everyone mode shows the project choice even when the admin has an override", async () => {
  setup({ admin: true, projectChoice: true }).render();
  const radios = await screen.findByRole("radiogroup", { name: en["controls.change_for"] });
  fireEvent.click(within(radios).getByRole("radio", { name: en["controls.everyone"] }));
  const group = screen.getByRole("group", { name: en["controls.item.sources_to_read.label"] });
  expect(within(group).getByRole("button", { name: "5" })).toHaveAttribute("aria-pressed", "true");
  expect(within(group).getByRole("button", { name: "8" })).toHaveAttribute("aria-pressed", "false");
});

test("a locked control remains editable in Everyone mode and writes to the project", async () => {
  const mock = setup({ admin: true, lockedSwitch: true });
  mock.render();
  const radios = await screen.findByRole("radiogroup", { name: en["controls.change_for"] });
  fireEvent.click(within(radios).getByRole("radio", { name: en["controls.everyone"] }));
  const control = screen.getByRole("switch", { name: en["controls.item.paid_models.label"] });
  expect(control).toBeEnabled();
  fireEvent.click(control);
  await waitFor(() => expect(mock.puts).toHaveLength(1));
  expect(mock.puts[0]).toEqual({
    id: "paid_models",
    body: { target: "project", value: true },
  });
});

test("the target radio group moves focus and selection with arrow keys", async () => {
  setup({ admin: true }).render();
  const radios = await screen.findByRole("radiogroup", { name: en["controls.change_for"] });
  const me = within(radios).getByRole("radio", { name: en["controls.me"] });
  const everyone = within(radios).getByRole("radio", { name: en["controls.everyone"] });
  expect(me).toHaveAttribute("tabindex", "0");
  expect(everyone).toHaveAttribute("tabindex", "-1");
  me.focus();
  fireEvent.keyDown(me, { key: "ArrowRight" });
  expect(everyone).toHaveFocus();
  expect(everyone).toHaveAttribute("aria-checked", "true");
  expect(everyone).toHaveAttribute("tabindex", "0");
  fireEvent.keyDown(everyone, { key: "ArrowUp" });
  expect(me).toHaveFocus();
  expect(me).toHaveAttribute("aria-checked", "true");
});

test("Use project value deletes the personal override", async () => {
  const mock = setup({ userOverride: true });
  mock.render();
  const useProject = await screen.findByRole("button", { name: en["controls.use_project"] });
  fireEvent.click(useProject);
  await waitFor(() => expect(mock.deletes).toEqual([{ id: "paid_models", target: "me" }]));
});

test("the admin target selector renders in Arabic", async () => {
  await i18n.changeLanguage("ar");
  setup({ admin: true }).render();
  const radios = await screen.findByRole("radiogroup", { name: ar["controls.change_for"] });
  expect(within(radios).getByRole("radio", { name: ar["controls.me"] })).toBeVisible();
  expect(within(radios).getByRole("radio", { name: ar["controls.everyone"] })).toBeVisible();
});

test("clicking a switch sends PUT for me and shows it on", async () => {
  const mock = setup();
  mock.render();
  const sw0 = await screen.findByRole("switch", { name: en["controls.item.paid_models.label"] });
  expect(sw0).toHaveAttribute("aria-checked", "false");
  fireEvent.click(sw0);
  await waitFor(() => expect(sw0).toHaveAttribute("aria-checked", "true"));
  await waitFor(() => expect(mock.puts).toHaveLength(1));
  expect(mock.puts[0]).toEqual({ id: "paid_models", body: { target: "me", value: true } });
  await waitFor(() =>
    expect(
      screen.getByRole("switch", { name: en["controls.item.paid_models.label"] }),
    ).toHaveAttribute("aria-checked", "true"),
  );
});

test("a 403 control_locked rolls back and shows the message", async () => {
  setup({ putError: { status: 403, code: "control_locked" } }).render();
  const sw0 = await screen.findByRole("switch", { name: en["controls.item.web_fallback.label"] });
  fireEvent.click(sw0);
  expect(await screen.findByRole("alert")).toHaveTextContent(en["controls.error.control_locked"]);
  await waitFor(() =>
    expect(
      screen.getByRole("switch", { name: en["controls.item.web_fallback.label"] }),
    ).toHaveAttribute("aria-checked", "false"),
  );
});

test("a locked row is disabled and says why", async () => {
  setup().render();
  const locked = await screen.findByRole("switch", {
    name: en["controls.item.send_file_text_online.label"],
  });
  expect(locked).toBeDisabled();
  expect(screen.getAllByText(en["controls.hint.locked"])).toHaveLength(1);
});

test("project-only controls are read-only for a member", async () => {
  setup().render();
  const logs = await screen.findByRole("switch", {
    name: en["controls.item.keep_file_text_in_logs.label"],
  });
  expect(logs).toBeDisabled();
  expect(screen.getAllByText(en["controls.hint.admin_only"]).length).toBeGreaterThan(0);
  expect(
    screen.getByRole("textbox", { name: en["controls.item.max_cost_per_month_usd.label"] }),
  ).toBeDisabled();
});

test("tests_only, next_index and unset tuning hints are shown", async () => {
  setup().render();
  await screen.findAllByRole("heading", { level: 2 });
  expect(screen.getAllByText(en["controls.hint.tests_only"]).length).toBeGreaterThan(0);
  expect(screen.getAllByText(en["controls.hint.next_index"])).toHaveLength(2);
  expect(screen.getByText("Now: 0.3 (set in For dev)")).toBeVisible();
  const creative = screen.getByRole("group", { name: en["controls.item.creativity.label"] });
  within(creative)
    .getAllByRole("button")
    .forEach((b) => expect(b).toHaveAttribute("aria-pressed", "false"));
});

test("a choice pill sends its value", async () => {
  const mock = setup();
  mock.render();
  const group = await screen.findByRole("group", {
    name: en["controls.item.sources_to_read.label"],
  });
  fireEvent.click(within(group).getByRole("button", { name: "8" }));
  await waitFor(() => expect(mock.puts).toHaveLength(1));
  expect(mock.puts[0]).toEqual({ id: "sources_to_read", body: { target: "me", value: "8" } });
  expect(within(group).getByRole("button", { name: "8" })).toHaveAttribute("aria-pressed", "true");
});

test("shows a free estimate and local data location", async () => {
  setup().render();
  expect(
    await screen.findByText(en["controls.nextQuestion"].replace("{{cost}}", en["ask.flow.free"])),
  ).toBeVisible();
  expect(screen.getByText(en["controls.dataStaysLocal"])).toBeVisible();
});

test("updates the estimate after a saved control change", async () => {
  const mock = setup({ estimateValues: ["0", "2.50"] });
  mock.render();
  const toggle = await screen.findByRole("switch", { name: en["controls.item.paid_models.label"] });
  await screen.findByText(en["controls.dataStaysLocal"]);
  fireEvent.click(toggle);
  await waitFor(() => expect(mock.puts).toHaveLength(1));
  expect(
    await screen.findByText(
      en["controls.nextQuestion"].replace(
        "{{cost}}",
        en["ask.cost.upTo"].replace("{{usd}}", "$2.5"),
      ),
    ),
  ).toBeVisible();
  expect(mock.estimateCalls).toBeGreaterThan(1);
});

test("shows unknown when the estimate has no cost", async () => {
  setup({ estimateValues: [null] }).render();
  expect(
    await screen.findByText(
      en["controls.nextQuestion"].replace("{{cost}}", en["ask.flow.unknown"]),
    ),
  ).toBeVisible();
});

test("shows estimate block reasons under the pill", async () => {
  setup({ blockedReason: "monthly_cap_reached" }).render();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    en["controls.blocked.monthly_cap_reached"],
  );
});

test("shows the paid calls blocked reason using its controls message", async () => {
  setup({ blockedReason: "paid_calls_off" }).render();
  expect(await screen.findByRole("alert")).toHaveTextContent(en["controls.blocked.paid_calls_off"]);
});

test("piece setting changes are confirmed and reindex the ready version", async () => {
  const mock = setup({ admin: true, reindexNeeded: true });
  mock.render();
  fireEvent.click(
    within(await screen.findByRole("radiogroup", { name: en["controls.change_for"] })).getByRole(
      "radio",
      { name: en["controls.everyone"] },
    ),
  );
  const group = await screen.findByRole("group", { name: en["controls.item.piece_size.label"] });
  const control = within(group).getByRole("button", { name: /Big/ });
  control.focus();
  fireEvent.click(control);
  expect(await screen.findByRole("dialog")).toBeVisible();
  expect(mock.puts).toHaveLength(0);
  fireEvent.keyDown(document, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(control).toHaveFocus();
  expect(mock.puts).toHaveLength(0);

  fireEvent.click(control);
  fireEvent.click(await screen.findByRole("button", { name: en["controls.reindex.confirm"] }));
  await waitFor(() => expect(mock.puts).toHaveLength(1));
  await waitFor(() => expect(mock.rebuilds).toEqual(["idx-1"]));
  expect(mock.puts[0]?.id).toBe("piece_size");
  expect(await screen.findByText(en["controls.reindex.started"])).toBeVisible();
});

test("saves piece settings for the next files when no index is ready", async () => {
  const mock = setup({ admin: true, noReadyIndex: true, reindexNeeded: true });
  mock.render();
  fireEvent.click(
    within(await screen.findByRole("radiogroup", { name: en["controls.change_for"] })).getByRole(
      "radio",
      { name: en["controls.everyone"] },
    ),
  );
  const group = await screen.findByRole("group", { name: en["controls.item.piece_size.label"] });
  fireEvent.click(within(group).getByRole("button", { name: /Big/ }));
  fireEvent.click(await screen.findByRole("button", { name: en["controls.reindex.confirm"] }));
  await waitFor(() => expect(mock.puts).toHaveLength(1));
  expect(mock.rebuilds).toHaveLength(0);
  expect(await screen.findByRole("status")).toHaveTextContent(en["controls.reindex.savedForNext"]);
});

test("Cancel keeps the original piece size and sends no PUT", async () => {
  const mock = setup({ admin: true, projectPiece: true });
  mock.render();
  fireEvent.click(
    within(await screen.findByRole("radiogroup", { name: en["controls.change_for"] })).getByRole(
      "radio",
      { name: en["controls.everyone"] },
    ),
  );
  const group = await screen.findByRole("group", { name: en["controls.item.piece_size.label"] });
  const original = within(group).getByRole("button", { name: /Normal/ });
  expect(original).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(within(group).getByRole("button", { name: /Big/ }));
  fireEvent.click(await screen.findByRole("button", { name: en["controls.reindex.cancel"] }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(mock.puts).toHaveLength(0);
  expect(within(group).getByRole("button", { name: /Normal/ })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});

test("reports a rebuild failure after the control was saved", async () => {
  const mock = setup({ admin: true, reindexNeeded: true, rebuildError: 500 });
  mock.render();
  fireEvent.click(
    within(await screen.findByRole("radiogroup", { name: en["controls.change_for"] })).getByRole(
      "radio",
      { name: en["controls.everyone"] },
    ),
  );
  const group = await screen.findByRole("group", { name: en["controls.item.piece_size.label"] });
  fireEvent.click(within(group).getByRole("button", { name: /Big/ }));
  fireEvent.click(await screen.findByRole("button", { name: en["controls.reindex.confirm"] }));
  await waitFor(() => expect(mock.puts).toHaveLength(1));
  await waitFor(() => expect(mock.rebuilds).toEqual(["idx-1"]));
  expect(await screen.findByRole("status")).toHaveTextContent(
    en["controls.reindex.failedAfterSave"],
  );
});

test("overlap validation shows its message and does not rebuild", async () => {
  const mock = setup({ admin: true, putError: { status: 422, code: "overlap_too_large" } });
  mock.render();
  fireEvent.click(
    within(await screen.findByRole("radiogroup", { name: en["controls.change_for"] })).getByRole(
      "radio",
      { name: en["controls.everyone"] },
    ),
  );
  const group = await screen.findByRole("group", { name: en["controls.item.piece_overlap.label"] });
  fireEvent.click(within(group).getByRole("button", { name: /60/ }));
  fireEvent.click(await screen.findByRole("button", { name: en["controls.reindex.confirm"] }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    en["controls.error.overlap_too_large"],
  );
  expect(mock.puts).toHaveLength(1);
  expect(mock.rebuilds).toHaveLength(0);
});

test("bad money input is not sent; a good one is", async () => {
  const mock = setup();
  mock.render();
  const input = await screen.findByRole("textbox", {
    name: en["controls.item.max_cost_per_question_usd.label"],
  });
  fireEvent.change(input, { target: { value: "1e3" } });
  fireEvent.blur(input);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    en["controls.error.invalid_control_value"],
  );
  fireEvent.change(input, { target: { value: "11" } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(mock.puts).toHaveLength(0);
  fireEvent.change(input, { target: { value: "0.25" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(mock.puts).toHaveLength(1));
  expect(mock.puts[0]).toEqual({
    id: "max_cost_per_question_usd",
    body: { target: "me", value: "0.25" },
  });
});

test("controls are native buttons that can take keyboard focus", async () => {
  setup().render();
  const sw0 = await screen.findByRole("switch", { name: en["controls.item.paid_models.label"] });
  expect(sw0.tagName).toBe("BUTTON");
  expect(sw0).not.toBeDisabled();
  expect(sw0).not.toHaveAttribute("tabindex", "-1");
  sw0.focus();
  expect(sw0).toHaveFocus();
  const pill = within(
    screen.getByRole("group", { name: en["controls.item.max_wait.label"] }),
  ).getByRole("button", { name: "30 s" });
  expect(pill).not.toBeDisabled();
  expect(pill).not.toHaveAttribute("tabindex", "-1");
  pill.focus();
  expect(pill).toHaveFocus();
});

test("shows an error state when the list cannot load", async () => {
  setup({ getError: 500 }).render();
  expect(await screen.findByRole("alert")).toBeVisible();
});
