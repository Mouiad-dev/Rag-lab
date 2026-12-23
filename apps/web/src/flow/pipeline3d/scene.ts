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
export const LABEL_Z = 1.9;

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

/** What the models are built from. Every field is a real number from the system, or empty. */
export interface SceneData {
  files: number;
  /** Files that were read. */
  read: number;
  blocks: number;
  pieces: number;
  /** 0..1: how much of the index is saved; 1 when it is ready, 0 when there is none. */
  indexed: number;
  /** One entry per piece found for the question, best first. */
  hits: { score: number; used: boolean }[];
  /** Pieces found before their scores arrive. */
  found: number;
  kept: number;
  /** Characters of the answer so far. */
  written: number;
  cited: number;
  checked: boolean;
  /** Hit rates (0..1) of the last tests, oldest first. */
  hitRates: number[];
}

export const EMPTY_SCENE: SceneData = {
  files: 0,
  read: 0,
  blocks: 0,
  pieces: 0,
  indexed: 0,
  hits: [],
  found: 0,
  kept: 0,
  written: 0,
  cited: 0,
  checked: false,
  hitRates: [],
};

export const DRAWERS = 8;
export const LINE_CHARS = 40;
const LINES = 6;

/** Small counts are shown one by one; large ones grow slowly, so the model never overflows. */
export function scaled(n: number, max: number): number {
  if (!(n > 0)) return 0;
  const small = Math.min(4, max);
  return Math.min(max, n <= small ? Math.floor(n) : Math.floor(small + Math.log2(n / small)));
}

const times = (n: number, make: (i: number) => Block): Block[] =>
  Array.from({ length: n }, (_, i) => make(i));

function models(d: SceneData): Record<string, readonly Block[]> {
  const sheets = scaled(d.files, 12);
  const pins = scaled(d.blocks, 9);
  const cubes = scaled(d.pieces, 12);
  const full = Math.min(DRAWERS, Math.floor(d.indexed * DRAWERS + 1e-9));
  const bars =
    d.hits.length > 0
      ? d.hits.slice(0, 10)
      : Array.from({ length: Math.min(10, d.found) }, () => null);
  const best = Math.max(...d.hits.map((h) => h.score), 0);
  const kept = Math.min(8, d.kept);
  const lines = Math.min(LINES, d.written / LINE_CHARS);
  const cited = Math.min(5, d.cited);
  const rates = d.hitRates.slice(-5);
  return {
    // One sheet per file on a tray.
    upload: [
      [-0.55, -0.5, 0, 1.1, 1, 0.14, "lane"],
      ...times(sheets, (i): Block => [
        -0.42 + (i % 2) * 0.05,
        -0.38 + (i % 3) * 0.03,
        0.16 + i * 0.08,
        0.78,
        0.68,
        0.06,
        "paper",
      ]),
    ],
    // A page under a scanner gate; a thicker pile for more files.
    extract: [
      ...times(Math.max(1, scaled(d.read, 6)), (i): Block => [
        -0.42,
        -0.6,
        i * 0.06,
        0.84,
        1.2,
        0.05,
        "paper",
      ]),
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
    // Pins in a page: more pins for more text blocks.
    anchors: [
      [-0.56, -0.56, 0, 1.12, 1.12, 0.1, "paper"],
      ...Array.from({ length: pins }, (_, i) => i).flatMap((i): Block[] => {
        const x = -0.36 + (i % 3) * 0.36;
        const y = -0.36 + Math.floor(i / 3) * 0.36;
        const h = 0.22 + ((i * 2) % 3) * 0.12;
        return [
          [x - 0.03, y - 0.03, 0.1, 0.06, 0.06, h, "ink"],
          [x - 0.1, y - 0.1, 0.1 + h, 0.2, 0.2, 0.2, "lane"],
        ];
      }),
    ],
    // The pieces the text was cut into.
    chunk: times(cubes, (i): Block => {
      const layer = Math.floor(i / 6);
      const at = i % 6;
      return [
        -0.56 + (at % 3) * 0.39,
        -0.38 + Math.floor(at / 3) * 0.39,
        layer * 0.38,
        0.33,
        0.33,
        0.33,
        (at + layer) % 2 === 0 ? "lane" : "paper",
      ];
    }),
    // Drawers that fill up while the pieces are saved.
    index: Array.from({ length: DRAWERS }, (_, i) => i).flatMap((i): Block[] => [
      [-0.5, -0.5, i * 0.16, 1, 1, 0.13, i < full ? "lane" : "paper"],
      [-0.44, -0.44, i * 0.16 + 0.13, 0.88, 0.88, 0.03, "ink"],
    ]),
    // One bar per piece found; its height is the search score against the best one.
    retrieve: bars.map((hit, i): Block => {
      const share = hit && best > 0 ? Math.max(0, hit.score) / best : 0;
      return [
        -0.62 + (i % 5) * 0.26,
        -0.32 + Math.floor(i / 5) * 0.36,
        0,
        0.2,
        0.28,
        0.12 + share * 0.9,
        hit?.used ? "lane" : "paper",
      ];
    }),
    // Best first. The Ask run does not use this step yet.
    rerank: [
      [-0.6, -0.35, 0, 0.27, 0.7, 1, "lane"],
      [-0.29, -0.35, 0, 0.27, 0.7, 0.72, "paper"],
      [0.02, -0.35, 0, 0.27, 0.7, 0.46, "paper"],
      [0.33, -0.35, 0, 0.27, 0.7, 0.22, "paper"],
    ],
    // An open box with the pieces that were kept.
    pack: [
      [-0.58, -0.58, 0, 1.16, 0.1, 0.42, "paper"],
      [-0.58, -0.48, 0, 0.1, 0.96, 0.42, "paper"],
      [0.48, -0.48, 0, 0.1, 0.96, 0.42, "paper"],
      [-0.58, 0.48, 0, 1.16, 0.1, 0.42, "paper"],
      ...times(kept, (i): Block => [
        -0.4 + (i % 2) * 0.42,
        -0.4 + (Math.floor(i / 2) % 2) * 0.42,
        Math.floor(i / 4) * 0.4,
        0.36,
        0.36,
        0.36,
        "lane",
      ]),
    ],
    // A screen that fills with lines as the answer is written.
    generate: [
      [-0.34, -0.22, 0, 0.68, 0.44, 0.08, "ink"],
      [-0.07, -0.06, 0.08, 0.14, 0.12, 0.16, "ink"],
      [-0.62, -0.07, 0.24, 1.24, 0.14, 0.92, "paper"],
      ...times(Math.ceil(lines), (i): Block => [
        -0.5,
        0.07,
        1.01 - i * 0.14,
        Math.max(0.04, Math.min(1, lines - i)),
        0.04,
        0.08,
        "lane",
      ]),
    ],
    // A board with one mark per checked source, and a check mark when the answer passed.
    validate: [
      [-0.56, -0.08, 0, 1.12, 0.16, 1.1, "paper"],
      ...times(cited, (i): Block => [-0.42 + i * 0.18, 0.08, 0.1, 0.12, 0.06, 0.1, "lane"]),
      ...(d.checked
        ? ([
            [-0.38, 0.08, 0.52, 0.16, 0.08, 0.16, "lane"],
            [-0.22, 0.08, 0.36, 0.16, 0.08, 0.16, "lane"],
            [-0.06, 0.08, 0.52, 0.16, 0.08, 0.16, "lane"],
            [0.1, 0.08, 0.68, 0.16, 0.08, 0.16, "lane"],
            [0.26, 0.08, 0.84, 0.16, 0.08, 0.16, "lane"],
          ] satisfies Block[])
        : []),
    ],
    // The hit rate of the last tests.
    evaluate: rates.map((rate, i): Block => [
      -0.6 + i * 0.25,
      -0.2,
      0,
      0.19,
      0.4,
      0.04 + Math.min(1, Math.max(0, rate)) * 1.1,
      i === rates.length - 1 ? "lane" : "paper",
    ]),
  };
}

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
export function buildScene(rtl: boolean, data: SceneData = EMPTY_SCENE): Scene {
  const m = rtl ? -1 : 1;
  const shapes = models(data);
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
    ...(shapes[s.id] ?? []).map(([x, y, z, w, d, h, tone]): Part => ({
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
