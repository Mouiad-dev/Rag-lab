import { expect, test } from "vitest";

import { cpSlice, cpToUtf16, makeCpIndex } from "./codepoints.ts";

const ar = (...points: number[]) => String.fromCodePoint(...points);

test("cpSlice uses code points for emoji and Arabic", () => {
  const text = "\u{1F600}" + ar(0x0645, 0x0631, 0x062d, 0x0628, 0x0627);
  expect(cpSlice(text, 1, 3)).toBe(ar(0x0645, 0x0631));
  expect(cpSlice(text, 0, 1)).toBe("\u{1F600}");
  expect(cpSlice(text, 3, 999)).toBe(ar(0x062d, 0x0628, 0x0627));
  expect(cpSlice(text, 1, 3, makeCpIndex(text))).toBe(ar(0x0645, 0x0631));
});

test("cpToUtf16 maps code points to UTF-16 indexes and clamps", () => {
  const text = "\u{1F600}ab";
  expect(cpToUtf16(text, 0)).toBe(0);
  expect(cpToUtf16(text, 1)).toBe(2);
  expect(cpToUtf16(text, 999)).toBe(4);
  expect(cpToUtf16(text, -5)).toBe(0);
});
