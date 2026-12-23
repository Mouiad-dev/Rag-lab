import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import i18n from "../i18n/index.ts";
import { DailyCostChart, type ChartDay } from "./DailyCostChart.tsx";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

const DAYS: ChartDay[] = [
  { day: "2026-12-10", costUsd: "0.004000", questions: 3, unknownCost: 0 },
  { day: "2026-12-11", costUsd: "0", questions: 2, unknownCost: 0 },
  { day: "2026-12-12", costUsd: "0.0021", questions: 5, unknownCost: 1 },
];

test("one bar per non-zero day, none for a zero day", () => {
  render(<DailyCostChart days={DAYS} />);
  expect(screen.getAllByTestId("bar")).toHaveLength(2);
  expect(screen.getAllByTestId("day-slot")).toHaveLength(3);
});

test("default tip is the last day, with the unknown count", () => {
  render(<DailyCostChart days={DAYS} />);
  const tip = screen.getByText(/Dec 12:/);
  expect(tip).toHaveTextContent(
    "Dec 12: Known cost: $0.0021 \u00b7 Questions: 5 \u00b7 Unknown cost: 1",
  );
  expect(tip).toHaveAttribute("aria-live", "polite");
  expect(screen.getAllByTestId("unknown-mark")).toHaveLength(1);
});

test("arrow keys and Home move the tip", () => {
  render(<DailyCostChart days={DAYS} />);
  const box = screen.getByTestId("daily-cost-chart");
  fireEvent.keyDown(box, { key: "ArrowLeft" });
  expect(screen.getByText(/Dec 11:/)).toHaveTextContent("Dec 11: $0 \u00b7 Questions: 2");
  fireEvent.keyDown(box, { key: "Home" });
  expect(screen.getByText(/Dec 10:/)).toHaveTextContent("$0.004");
  fireEvent.keyDown(box, { key: "End" });
  expect(screen.getByText(/Dec 12:/)).toBeInTheDocument();
});

test("mouse enter updates the tip", () => {
  render(<DailyCostChart days={DAYS} />);
  fireEvent.mouseEnter(screen.getAllByTestId("bar")[0] as Element);
  expect(screen.getByText(/Dec 10:/)).toBeInTheDocument();
});

test("table view lists every day with its cost string", () => {
  render(<DailyCostChart days={DAYS} />);
  fireEvent.click(screen.getByRole("button", { name: "Show as table" }));
  const table = screen.getByRole("table", { name: "Real cost per day" });
  expect(within(table).getAllByRole("row")).toHaveLength(4);
  expect(within(table).getByText("$0.004")).toBeInTheDocument();
  expect(within(table).getByText("$0.0021")).toBeInTheDocument();
  expect(screen.queryByTestId("bar")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Show as chart" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});

test("all-zero series shows $0 and no bars", () => {
  render(
    <DailyCostChart
      days={[
        { day: "2026-12-10", costUsd: "0", questions: 1, unknownCost: 0 },
        { day: "2026-12-11", costUsd: "0.000000", questions: 0, unknownCost: 0 },
      ]}
    />,
  );
  expect(screen.queryAllByTestId("bar")).toHaveLength(0);
  expect(screen.getByText("$0")).toBeInTheDocument();
});

test("renders Arabic labels and keeps the chart box ltr", async () => {
  await i18n.changeLanguage("ar");
  render(<DailyCostChart days={DAYS} today="2026-12-12" />);
  expect(
    screen.getByRole("heading", {
      name: "\u0627\u0644\u062a\u0643\u0644\u0641\u0629 \u0627\u0644\u0641\u0639\u0644\u064a\u0629 \u0644\u0643\u0644 \u064a\u0648\u0645",
    }),
  ).toBeInTheDocument();
  expect(screen.getByTestId("daily-cost-chart")).toHaveAttribute("dir", "ltr");
  expect(screen.getByText("\u0627\u0644\u064a\u0648\u0645")).toBeInTheDocument();
});

test("a day with unknown cost says the cost is the known part only", () => {
  render(<DailyCostChart days={DAYS} />);
  expect(screen.getByText(/Dec 12:/)).toHaveTextContent("Known cost: $0.0021");
  fireEvent.keyDown(screen.getByTestId("daily-cost-chart"), { key: "Home" });
  expect(screen.getByText(/Dec 10:/)).not.toHaveTextContent("Known cost");
});

test("an active day without a bar gets a faint slot background", () => {
  render(<DailyCostChart days={DAYS} />);
  expect(screen.queryByTestId("active-mark")).not.toBeInTheDocument();
  fireEvent.keyDown(screen.getByTestId("daily-cost-chart"), { key: "ArrowLeft" });
  expect(screen.getAllByTestId("active-mark")).toHaveLength(1);
  fireEvent.keyDown(screen.getByTestId("daily-cost-chart"), { key: "Home" });
  expect(screen.queryByTestId("active-mark")).not.toBeInTheDocument();
});

test("the last day is labelled Today only when it is today in UTC", () => {
  const { unmount } = render(<DailyCostChart days={DAYS} today="2026-12-12" />);
  expect(screen.getByText("Today")).toBeInTheDocument();
  unmount();
  render(<DailyCostChart days={DAYS} today="2026-12-15" />);
  expect(screen.queryByText("Today")).not.toBeInTheDocument();
  expect(screen.getAllByText("Dec 12").length).toBeGreaterThan(0);
});
