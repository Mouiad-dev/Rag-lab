import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { LONG_WAIT_MS, useLongWait } from "./useLongWait.ts";

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});
const pass = (ms: number) => {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
};

test("late only after a long time without news; every event starts the wait again", () => {
  const { result, rerender } = renderHook(({ news }) => useLongWait(news), {
    initialProps: { news: "r:1" as string | null },
  });
  pass(LONG_WAIT_MS - 1);
  expect(result.current).toBe(false);
  rerender({ news: "r:2" });
  pass(LONG_WAIT_MS - 1);
  expect(result.current).toBe(false);
  pass(1);
  expect(result.current).toBe(true);
  rerender({ news: "r:3" });
  expect(result.current).toBe(false);
  rerender({ news: null });
  pass(LONG_WAIT_MS * 2);
  expect(result.current).toBe(false);
});
