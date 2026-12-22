import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test } from "vitest";
import i18n from "../i18n/index.ts";
import type { RunEvent } from "../assistant/runState.ts";
import { flowReducer, initialFlow, type FlowView } from "./flowState.ts";
import { LiveFlow } from "./LiveFlow.tsx";

let seq = 0;
function stage(name: string, phase: string | undefined, extra: object = {}): RunEvent {
  seq += 1;
  const data = phase === undefined ? { name, ...extra } : { name, phase, ...extra };
  return {
    at: "2026-01-01T00:00:00Z",
    contract_version: "1.2",
    run_id: "run-1",
    seq,
    type: "stage",
    data,
  } as RunEvent;
}
function build(events: RunEvent[]): FlowView {
  let state = initialFlow;
  for (const event of events) state = flowReducer(state, { kind: "event", event });
  return state;
}
function sample(): FlowView {
  seq = 0;
  return build([
    stage("understanding", "started"),
    stage("understanding", "finished", { elapsed_ms: 400, cost_usd: "0" }),
    stage("retrieving", "started"),
    stage("retrieving", "finished", {
      elapsed_ms: 1200,
      items_found: 17,
      files: 3,
      cost_usd: "0.000000",
    }),
    stage("picking", "started"),
  ]);
}

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(async () => {
  await i18n.changeLanguage("en");
});

test("shows the five stops in order", () => {
  render(<LiveFlow flow={sample()} />);
  const items = within(screen.getByRole("list")).getAllByRole("listitem");
  expect(items).toHaveLength(5);
  const names = ["Understand", "Search", "Pick", "Answer", "Check"];
  items.forEach((li, i) => expect(li.textContent).toContain(names[i]));
});

test("each status is written as a word", () => {
  seq = 0;
  const flow = build([
    stage("understanding", "started"),
    stage("understanding", "finished"),
    stage("retrieving", "started"),
    stage("retrieving", "failed"),
  ]);
  const ended = flowReducer(flow, {
    kind: "event",
    event: {
      at: "2026-01-01T00:00:00Z",
      contract_version: "1.2",
      run_id: "run-1",
      seq: 99,
      type: "run_failed",
      data: {},
    } as unknown as RunEvent,
  });
  render(<LiveFlow flow={ended} />);
  expect(screen.getByText("Done")).toBeTruthy();
  expect(screen.getByText("Failed")).toBeTruthy();
  expect(screen.getAllByText("Not used")).toHaveLength(3);

  const running = sample();
  render(<LiveFlow flow={running} placement="side" />);
  expect(screen.getAllByText("Running now\u2026").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Waiting").length).toBeGreaterThan(0);
});

test("clicking Search shows found, files, time and Free", () => {
  render(<LiveFlow flow={sample()} />);
  fireEvent.click(screen.getByRole("button", { name: "See what Search did" }));
  const box = document.querySelector("[aria-live='polite']") as HTMLElement;
  expect(box.textContent).toContain("Pieces found: 17");
  expect(box.textContent).toContain("Files: 3");
  expect(box.textContent).toContain("1.2 s");
  expect(box.textContent).toContain("Free");
});

test("unknown cost says unknown and a value is a trimmed string", () => {
  seq = 0;
  const unknown = build([
    stage("understanding", "started"),
    stage("understanding", "finished", { cost_usd: null, elapsed_ms: 100 }),
  ]);
  const { unmount } = render(<LiveFlow flow={unknown} />);
  fireEvent.click(screen.getByRole("button", { name: "See what Understand did" }));
  expect((document.querySelector("[aria-live='polite']") as HTMLElement).textContent).toContain(
    "unknown",
  );
  unmount();

  seq = 0;
  const value = build([
    stage("generating", "started"),
    stage("generating", "finished", { cost_usd: "0.001200", elapsed_ms: 100 }),
  ]);
  render(<LiveFlow flow={value} />);
  fireEvent.click(screen.getByRole("button", { name: "See what Answer did" }));
  const text = (document.querySelector("[aria-live='polite']") as HTMLElement).textContent;
  expect(text).toContain("$0.0012");
  expect(text).not.toContain("$0.001200");
});

test("a missing metric shows nothing, never 0", () => {
  seq = 0;
  const flow = build([stage("retrieving", "started"), stage("retrieving", "finished")]);
  render(<LiveFlow flow={flow} />);
  fireEvent.click(screen.getByRole("button", { name: "See what Search did" }));
  const text = (document.querySelector("[aria-live='polite']") as HTMLElement).textContent ?? "";
  expect(text).not.toContain("Pieces found");
  expect(text).not.toContain(" s");
  expect(text).not.toContain("0");
});

test("running dot pulses only with motion-safe", () => {
  const { container } = render(<LiveFlow flow={sample()} />);
  const dot = container.querySelector("[data-status='running']") as HTMLElement;
  expect(dot.className).toContain("motion-safe:animate-pulse");
  for (const el of Array.from(container.querySelectorAll("*"))) {
    for (const cls of Array.from(el.classList)) expect(cls.startsWith("animate-")).toBe(false);
  }
});

test("aria-pressed moves with the click", () => {
  render(<LiveFlow flow={sample()} />);
  const search = screen.getByRole("button", { name: "See what Search did" });
  const pick = screen.getByRole("button", { name: "See what Pick did" });
  expect(search.getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(search);
  expect(search.getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(pick);
  expect(search.getAttribute("aria-pressed")).toBe("false");
  expect(pick.getAttribute("aria-pressed")).toBe("true");
});

test("bottom toggle opens five detail cards", () => {
  render(<LiveFlow flow={sample()} placement="bottom" />);
  const toggle = screen.getByRole("button", { name: "Show details" });
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryAllByTestId("flow-card")).toHaveLength(0);
  fireEvent.click(toggle);
  expect(screen.getByRole("button", { name: "Hide details" }).getAttribute("aria-expanded")).toBe(
    "true",
  );
  expect(screen.getAllByTestId("flow-card")).toHaveLength(5);
});

test("side renders a vertical list and the costs slot", () => {
  render(<LiveFlow flow={sample()} placement="side" costs={<span>cost slot</span>} />);
  const list = screen.getByRole("list");
  expect(list.tagName).toBe("OL");
  expect(list.className).toContain("flex-col");
  expect(screen.getByText("cost slot")).toBeTruthy();
});

test("in Arabic a stop cost is isolated so the sign stays left of the number", async () => {
  await i18n.changeLanguage("ar");
  seq = 0;
  const flow = build([
    stage("generating", "started"),
    stage("generating", "finished", { cost_usd: "0.001200", elapsed_ms: 100 }),
  ]);
  render(<LiveFlow flow={flow} />);
  const name = i18n.t("ask.flow.see", { name: i18n.t("ask.stop.answer") });
  fireEvent.click(screen.getByRole("button", { name }));
  expect(document.querySelector("[aria-live='polite']")?.textContent).toContain(
    "\u2066$0.0012\u2069",
  );
});

test("Arabic is right to left with Arabic names and no mojibake", async () => {
  await i18n.changeLanguage("ar");
  const { container } = render(<LiveFlow flow={sample()} />);
  expect(document.documentElement.dir).toBe("rtl");
  const items = within(screen.getByRole("list")).getAllByRole("listitem");
  for (const li of items) {
    expect(li.textContent ?? "").toMatch(/[\u0600-\u06ff]/);
  }
  expect(container.textContent ?? "").not.toMatch(/[\u00c3\u00d8\u00d9][\u0080-\u00bf]/);
});
