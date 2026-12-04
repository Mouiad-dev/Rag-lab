// The API reports offsets as Unicode code points. JS strings are indexed by UTF-16 code
// units, so an emoji (one code point, two units) shifts every later offset if used directly.

/** Table where entry i is the UTF-16 index at which code point i starts (last entry = length). */
export function makeCpIndex(text: string): Uint32Array {
  const units: number[] = [];
  let unit = 0;
  for (const ch of text) {
    units.push(unit);
    unit += ch.length;
  }
  units.push(unit);
  return Uint32Array.from(units);
}

/** UTF-16 index of the code point offset `cp` (clamped to the string length). */
export function cpToUtf16(text: string, cp: number, index?: Uint32Array): number {
  const table = index ?? makeCpIndex(text);
  const last = table.length - 1;
  return table[Math.min(Math.max(cp, 0), last)] ?? 0;
}

/** Slice text by code-point offsets [start, end). Pass a precomputed index for repeated calls. */
export function cpSlice(text: string, start: number, end: number, index?: Uint32Array): string {
  const table = index ?? makeCpIndex(text);
  const last = table.length - 1;
  const from = Math.min(Math.max(start, 0), last);
  const to = Math.min(Math.max(end, from), last);
  return text.slice(table[from], table[to]);
}
