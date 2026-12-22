import type { Box, Vec3 } from "./geometry.ts";

// The scene: two rows of stations on platforms. Files run along the back row, the question comes
// back along the front row, and Evaluate closes the loop to Retrieve.

export type Lane = "files" | "ask" | "learn";
export type Tone = "lane" | "paper" | "ink" | "pad" | "belt" | "floor";

export interface Part extends Box {
  tone: Tone;
  lane: Lane;
  /** Step this part belongs to; belts and platforms have none. */
  step?: string;
}

export interface Belt {
  from: string;
  to: string;
  box: Part;
  packet: Part;
  /** World move of the packet from one end of the belt to the other. */
  move: Vec3;
}

export interface Station {
  id: string;
  lane: Lane;
  x: number;
  y: number;
}

const GAP = 2.6;
const ROW_Y = 2;
const PAD = 1.5;
const PAD_H = 0.12;
const PLATFORM = 0.32;
/** How far the selected station rises above its platform. */
export const LIFT = 0.24;
/** Height of the point a label hangs on, above the pad. */
export const LABEL_Z = 1.75;

const col = (i: number) => (i - 2.5) * GAP;

const LAYOUT: Station[] = [
  { id: "upload", lane: "files", x: col(0), y: -ROW_Y },
  { id: "extract", lane: "files", x: col(1), y: -ROW_Y },
  { id: "normalize", lane: "files", x: col(2), y: -ROW_Y },
  { id: "anchors", lane: "files", x: col(3), y: -ROW_Y },
  { id: "chunk", lane: "files", x: col(4), y: -ROW_Y },
  { id: "index", lane: "files", x: col(5), y: -ROW_Y },
  { id: "retrieve", lane: "ask", x: col(5), y: ROW_Y },
  { id: "rerank", lane: "ask", x: col(4), y: ROW_Y },
  { id: "pack", lane: "ask", x: col(3), y: ROW_Y },
  { id: "generate", lane: "ask", x: col(2), y: ROW_Y },
  { id: "validate", lane: "ask", x: col(1), y: ROW_Y },
  { id: "evaluate", lane: "learn", x: col(0), y: ROW_Y },
];

/** [x, y, z, w, d, h, tone], relative to the middle of the pad's top. */
type Block = readonly [number, number, number, number, number, number, Tone];

const grid = [-0.48, -0.14, 0.2];

const MODELS: Record<string, readonly Block[]> = {
  // A page dropping into a tray.
  upload: [
    [-0.55, -0.4, 0, 1.1, 0.8, 0.2, "lane"],
    [-0.36, -0.06, 0.2, 0.72, 0.12, 0.9, "paper"],
    [-0.22, 0.06, 0.82, 0.44, 0.04, 0.09, "ink"],
    [-0.22, 0.06, 0.62, 0.44, 0.04, 0.09, "ink"],
    [-0.22, 0.06, 0.42, 0.28, 0.04, 0.09, "ink"],
  ],
  // A page under a scanner gate.
  extract: [
    [-0.42, -0.6, 0, 0.84, 1.2, 0.1, "paper"],
    [-0.28, -0.46, 0.1, 0.56, 0.1, 0.04, "ink"],
    [-0.28, 0.2, 0.1, 0.56, 0.1, 0.04, "ink"],
    [-0.28, 0.4, 0.1, 0.36, 0.1, 0.04, "ink"],
    [-0.62, -0.1, 0, 0.14, 0.2, 0.75, "lane"],
    [0.48, -0.1, 0, 0.14, 0.2, 0.75, "lane"],
    [-0.62, -0.1, 0.75, 1.24, 0.2, 0.16, "lane"],
  ],
  // Even, tidy lines.
  normalize: [
    [-0.55, -0.52, 0, 1.1, 0.26, 0.34, "paper"],
    [-0.55, -0.13, 0, 1.1, 0.26, 0.34, "lane"],
    [-0.55, 0.26, 0, 1.1, 0.26, 0.34, "paper"],
  ],
  // Pins in a page.
  anchors: [
    [-0.5, -0.58, 0, 1, 1.16, 0.1, "paper"],
    [-0.31, -0.32, 0.1, 0.08, 0.08, 0.55, "ink"],
    [-0.4, -0.41, 0.65, 0.26, 0.26, 0.26, "lane"],
    [0.23, -0.02, 0.1, 0.08, 0.08, 0.38, "ink"],
    [0.14, -0.11, 0.48, 0.26, 0.26, 0.26, "lane"],
    [-0.21, 0.3, 0.1, 0.08, 0.08, 0.24, "ink"],
    [-0.3, 0.21, 0.34, 0.26, 0.26, 0.26, "lane"],
  ],
  // One block cut into pieces.
  chunk: [
    [-0.52, -0.52, 0, 0.46, 0.46, 0.46, "lane"],
    [0.06, -0.52, 0, 0.46, 0.46, 0.46, "paper"],
    [-0.52, 0.06, 0, 0.46, 0.46, 0.46, "paper"],
    [0.06, 0.06, 0, 0.46, 0.46, 0.46, "lane"],
    [-0.52, -0.52, 0.54, 0.46, 0.46, 0.46, "paper"],
  ],
  // A stack of drawers.
  index: [
    [-0.5, -0.5, 0, 1, 1, 0.24, "lane"],
    [-0.44, -0.44, 0.24, 0.88, 0.88, 0.06, "ink"],
    [-0.5, -0.5, 0.3, 1, 1, 0.24, "paper"],
    [-0.44, -0.44, 0.54, 0.88, 0.88, 0.06, "ink"],
    [-0.5, -0.5, 0.6, 1, 1, 0.24, "lane"],
    [-0.44, -0.44, 0.84, 0.88, 0.88, 0.06, "ink"],
    [-0.5, -0.5, 0.9, 1, 1, 0.24, "paper"],
  ],
  // Many pieces, three found.
  retrieve: grid.flatMap((x, i) =>
    grid.map((y, j): Block => {
      const hit = (i === 0 && j === 1) || (i === 1 && j === 2) || (i === 2 && j === 0);
      return [x, y, 0, 0.28, 0.28, hit ? 0.78 : 0.2, hit ? "lane" : "paper"];
    }),
  ),
  // Best first.
  rerank: [
    [-0.6, -0.35, 0, 0.27, 0.7, 1, "lane"],
    [-0.29, -0.35, 0, 0.27, 0.7, 0.72, "paper"],
    [0.02, -0.35, 0, 0.27, 0.7, 0.46, "paper"],
    [0.33, -0.35, 0, 0.27, 0.7, 0.22, "paper"],
  ],
  // An open box with the chosen pieces.
  pack: [
    [-0.58, -0.58, 0, 1.16, 0.1, 0.5, "paper"],
    [-0.58, -0.48, 0, 0.1, 0.96, 0.5, "paper"],
    [0.48, -0.48, 0, 0.1, 0.96, 0.5, "paper"],
    [-0.58, 0.48, 0, 1.16, 0.1, 0.5, "paper"],
    [-0.4, -0.4, 0, 0.36, 0.36, 0.72, "lane"],
    [0.04, -0.32, 0, 0.36, 0.36, 0.58, "lane"],
    [-0.24, 0.06, 0, 0.36, 0.36, 0.64, "lane"],
  ],
  // A screen with the answer.
  generate: [
    [-0.34, -0.22, 0, 0.68, 0.44, 0.08, "ink"],
    [-0.07, -0.06, 0.08, 0.14, 0.12, 0.16, "ink"],
    [-0.62, -0.07, 0.24, 1.24, 0.14, 0.86, "paper"],
    [-0.46, 0.07, 0.86, 0.92, 0.04, 0.1, "lane"],
    [-0.46, 0.07, 0.65, 0.92, 0.04, 0.1, "lane"],
    [-0.46, 0.07, 0.44, 0.56, 0.04, 0.1, "lane"],
  ],
  // A board with a check mark.
  validate: [
    [-0.56, -0.08, 0, 1.12, 0.16, 1.1, "paper"],
    [-0.38, 0.08, 0.44, 0.16, 0.08, 0.16, "lane"],
    [-0.22, 0.08, 0.28, 0.16, 0.08, 0.16, "lane"],
    [-0.06, 0.08, 0.44, 0.16, 0.08, 0.16, "lane"],
    [0.1, 0.08, 0.6, 0.16, 0.08, 0.16, "lane"],
    [0.26, 0.08, 0.76, 0.16, 0.08, 0.16, "lane"],
  ],
  // A bar chart.
  evaluate: [
    [-0.56, -0.2, 0, 0.32, 0.4, 0.4, "paper"],
    [-0.16, -0.2, 0, 0.32, 0.4, 0.72, "paper"],
    [0.24, -0.2, 0, 0.32, 0.4, 1.06, "lane"],
  ],
};

export interface Scene {
  stations: Station[];
  platforms: Part[];
  /** Pads and models of the stations. */
  parts: Part[];
  belts: Belt[];
  /** The way back from Evaluate to Retrieve, on the ground in front of the platforms. */
  loop: Vec3[];
}

/** Build the scene. `rtl` mirrors where things stand, so Arabic runs from right to left. */
export function buildScene(rtl: boolean): Scene {
  const m = rtl ? -1 : 1;
  const stations = LAYOUT.map((s) => ({ ...s, x: s.x * m }));
  const parts = stations.flatMap((s): Part[] => [
    {
      x: s.x - PAD / 2,
      y: s.y - PAD / 2,
      z: 0,
      w: PAD,
      d: PAD,
      h: PAD_H,
      tone: "pad",
      lane: s.lane,
      step: s.id,
    },
    ...(MODELS[s.id] ?? []).map(([x, y, z, w, d, h, tone]): Part => ({
      x: s.x + x,
      y: s.y + y,
      z: PAD_H + z,
      w,
      d,
      h,
      tone,
      lane: s.lane,
      step: s.id,
    })),
  ]);

  const platform = (lane: Lane): Part => {
    const own = stations.filter((s) => s.lane === lane);
    const xs = own.map((s) => s.x);
    const edge = PAD / 2 + 0.38;
    const x = Math.min(...xs) - edge;
    const y = (own[0]?.y ?? 0) - edge;
    return {
      x,
      y,
      z: -PLATFORM,
      w: Math.max(...xs) + edge - x,
      d: 2 * edge,
      h: PLATFORM,
      tone: "floor",
      lane,
    };
  };

  const belts = stations.slice(0, -1).flatMap((a, i): Belt[] => {
    const b = stations[i + 1];
    if (!b) return [];
    const alongX = a.y === b.y;
    const dir = Math.sign(alongX ? b.x - a.x : b.y - a.y);
    const length = Math.abs(alongX ? b.x - a.x : b.y - a.y) - PAD;
    const midX = (a.x + b.x) / 2;
    const midY = (a.y + b.y) / 2;
    const wide = 0.5;
    const box: Part = {
      x: midX - (alongX ? length : wide) / 2,
      y: midY - (alongX ? wide : length) / 2,
      z: 0,
      w: alongX ? length : wide,
      d: alongX ? wide : length,
      h: 0.07,
      tone: "belt",
      lane: b.lane,
    };
    const size = 0.26;
    const run = length - size;
    const packet: Part = {
      x: midX - size / 2 - (alongX ? (dir * run) / 2 : 0),
      y: midY - size / 2 - (alongX ? 0 : (dir * run) / 2),
      z: 0.07,
      w: size,
      d: size,
      h: size,
      tone: "lane",
      lane: a.lane,
    };
    return [
      {
        from: a.id,
        to: b.id,
        box,
        packet,
        move: alongX ? [dir * run, 0, 0] : [0, dir * run, 0],
      },
    ];
  });

  const start = stations.find((s) => s.id === "evaluate");
  const end = stations.find((s) => s.id === "retrieve");
  const front = ROW_Y + PAD / 2 + 0.38;
  const loop: Vec3[] =
    start && end
      ? [
          [start.x, front, -PLATFORM],
          [start.x, front + 0.7, -PLATFORM],
          [end.x, front + 0.7, -PLATFORM],
          [end.x, front + 0.08, -PLATFORM],
        ]
      : [];

  return {
    stations,
    platforms: (["files", "ask", "learn"] as const).map(platform),
    parts,
    belts,
    loop,
  };
}
