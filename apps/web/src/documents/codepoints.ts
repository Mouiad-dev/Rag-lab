// API offsets are Unicode code points; JavaScript string indexes are UTF-16 code units.

/** UTF-16 index of the code point offset `cp` (clamped to the string length). */
export function cpToUtf16(text: string, cp: number): number {
  let units = 0;
  let seen = 0;
  for (const ch of text) {
    if (seen >= cp) {
      break;
    }
    units += ch.length;
    seen += 1;
  }
  return units;
}

/** Slice by code point offsets [start, end). */
export function cpSlice(text: string, start: number, end: number): string {
  return text.slice(cpToUtf16(text, start), cpToUtf16(text, end));
}
