import { beforeEach, expect, test } from "vitest";
import i18n from "../i18n/index.ts";
import { costLabel, formatCost, formatSpent } from "./money.ts";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

test.each(["0", "0.000", "0.0"])("%s is free", (v) => {
  expect(costLabel(v)).toEqual({ kind: "free" });
});

test("null and undefined are unknown", () => {
  expect(costLabel(null)).toEqual({ kind: "unknown" });
  expect(costLabel(undefined)).toEqual({ kind: "unknown" });
});

test("a value drops trailing zeros without float maths", () => {
  expect(costLabel("0.00310")).toEqual({ kind: "value", usd: "0.0031" });
  expect(costLabel("12.50000000000000001")).toEqual({ kind: "value", usd: "12.50000000000000001" });
});

test("formatCost words", () => {
  const t = i18n.t.bind(i18n);
  expect(formatCost({ kind: "free" }, t)).toBe("Free");
  expect(formatCost({ kind: "unknown" }, t, { upTo: true })).toBe("unknown");
  expect(formatCost(costLabel("0.00310"), t)).toBe("$0.0031");
  expect(formatCost(costLabel("0.00310"), t, { upTo: true })).toBe("up to $0.0031");
});

test("in Arabic the amount is isolated left-to-right", async () => {
  await i18n.changeLanguage("ar");
  const t = i18n.t.bind(i18n);
  expect(formatSpent("1.2500")).toBe("\u2066$1.25\u2069");
  expect(formatCost(costLabel("0.0031"), t)).toBe("\u2066$0.0031\u2069");
  expect(formatCost(costLabel("0.0031"), t, { upTo: true })).toBe(
    t("ask.cost.upTo", { usd: "\u2066$0.0031\u2069" }),
  );
  expect(formatCost({ kind: "free" }, t)).toBe(t("ask.flow.free"));
});

test("formatSpent shows zero as $0", () => {
  expect(formatSpent("0.000000")).toBe("$0");
  expect(formatSpent("1.2500")).toBe("$1.25");
});
