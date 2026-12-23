import { useEffect, useState } from "react";

/** After this long without any news, say why it can take time. */
export const LONG_WAIT_MS = 15_000;

/**
 * True when `news` has not changed for `LONG_WAIT_MS`. Pass a value that changes with every event
 * of the run, or null when nothing is awaited. It only measures time; it does not guess a cause.
 */
export function useLongWait(news: string | null): boolean {
  const [late, setLate] = useState<string | null>(null);
  useEffect(() => {
    if (news === null) return;
    const id = window.setTimeout(() => {
      setLate(news);
    }, LONG_WAIT_MS);
    return () => {
      window.clearTimeout(id);
    };
  }, [news]);
  return news !== null && late === news;
}
