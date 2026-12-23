import type { RunAction, RunEvent } from "../../../assistant/runState.ts";

/** A stage stays visible at least this long. Shown times are always the measured ones. */
export const MIN_STAGE_MS = 400;
/** A replay longer than this is played faster, and says so. */
export const MAX_REPLAY_MS = 12_000;

/** Actions that begin something new; what is left of the old question no longer matters. */
const STARTS = new Set<RunAction["kind"]>(["reset", "starting", "attached", "start_failed"]);

interface Clock {
  now: () => number;
  later: (fn: () => void, ms: number) => number;
  cancel: (id: number) => void;
}

const browserClock: Clock = {
  now: () => performance.now(),
  later: (fn, ms) => window.setTimeout(fn, ms),
  cancel: (id) => {
    window.clearTimeout(id);
  },
};

/**
 * Hands run actions on in order. Real stages can last a few milliseconds, so the end of a stage
 * waits until its start has been visible for a moment. Nothing is dropped, invented or reordered.
 */
export class RunPacer {
  private queue: { action: RunAction; notBefore: number }[] = [];
  private startedAt = new Map<string, number>();
  private timer: number | null = null;

  constructor(
    private readonly apply: (action: RunAction) => void,
    private readonly clock: Clock = browserClock,
  ) {}

  push(action: RunAction, notBefore = 0): void {
    if (STARTS.has(action.kind)) this.clear();
    this.queue.push({ action, notBefore });
    if (this.timer === null) this.drain();
  }

  clear(): void {
    this.queue = [];
    this.startedAt.clear();
    if (this.timer !== null) this.clock.cancel(this.timer);
    this.timer = null;
  }

  private readyAt({ action, notBefore }: { action: RunAction; notBefore: number }): number {
    if (action.kind !== "event" || action.event.type !== "stage") return notBefore;
    const { name, phase } = action.event.data;
    if (phase !== "finished" && phase !== "failed") return notBefore;
    return Math.max(notBefore, (this.startedAt.get(name) ?? -Infinity) + MIN_STAGE_MS);
  }

  private drain(): void {
    this.timer = null;
    for (let next = this.queue[0]; next !== undefined; next = this.queue[0]) {
      const wait = this.readyAt(next) - this.clock.now();
      if (wait > 0) {
        this.timer = this.clock.later(() => {
          this.drain();
        }, wait);
        return;
      }
      this.queue.shift();
      const { action } = next;
      if (
        action.kind === "event" &&
        action.event.type === "stage" &&
        action.event.data.phase === "started"
      ) {
        this.startedAt.set(action.event.data.name, this.clock.now());
      }
      this.apply(action);
    }
  }
}

export interface ReplayPlan {
  /** Milliseconds after the start at which each event is shown. */
  offsets: number[];
  /** 1 = as it happened; 4 = four times faster. */
  speed: number;
}

/** When to show each stored event: the real gaps, sped up evenly when the run was long. */
export function planReplay(events: readonly RunEvent[]): ReplayPlan {
  const first = Date.parse(events[0]?.at ?? "");
  const real = events.map((e) => Math.max(0, Date.parse(e.at) - first) || 0);
  const total = Math.max(0, ...real);
  const speed = total > MAX_REPLAY_MS ? Math.ceil(total / MAX_REPLAY_MS) : 1;
  return { offsets: real.map((ms) => ms / speed), speed };
}
