import { expect, test } from "vitest";
import {
  fitTo,
  floorShadow,
  isBehind,
  paintOrder,
  project,
  visibleFaces,
  type Box,
} from "./geometry.ts";
import { FLOW_STEPS } from "../steps.ts";
import { buildScene, DRAWERS, EMPTY_SCENE, scaled, type SceneData } from "./scene.ts";

const DEG = Math.PI / 180;

/** Much more of everything than the models can show one by one. */
const FULL: SceneData = {
  files: 5000,
  pages: 900,
  blocks: 40_000,
  pieces: 100_000,
  indexed: 1,
  hits: Array.from({ length: 20 }, (_, i) => ({ score: 1 - i * 0.05, used: i < 5 })),
  found: 20,
  kept: 12,
  written: 9000,
  cited: 9,
  checked: true,
  hitRates: [0.1, 0.4, 0.6, 0.8, 0.9, 1],
};
const SOME: SceneData = {
  ...EMPTY_SCENE,
  files: 3,
  pages: 2,
  blocks: 7,
  pieces: 11,
  indexed: 0.5,
  found: 4,
  kept: 2,
  written: 100,
  cited: 1,
  hitRates: [0.5],
};
const box = (x: number, y: number, z = 0, size = 1): Box => ({
  x,
  y,
  z,
  w: size,
  d: size,
  h: size,
});

test("project: up is up, nearer is lower, and a turn moves the front to the left", () => {
  const view = { yaw: 0, pitch: 30 * DEG };
  expect(project([1, 0, 0], view)[0]).toBeCloseTo(1);
  expect(project([0, 0, 1], view)[1]).toBeLessThan(0);
  expect(project([0, 1, 0], view)[1]).toBeGreaterThan(0);
  expect(project([0, 1, 0], { ...view, yaw: 20 * DEG })[0]).toBeLessThan(0);
});

test("visibleFaces: the top and the two sides that face the camera", () => {
  const turned = visibleFaces(box(0, 0), { yaw: 30 * DEG, pitch: 40 * DEG });
  expect(turned.map((f) => f.side)).toEqual(["x", "y", "top"]);
  const straight = visibleFaces(box(0, 0), { yaw: 0, pitch: 40 * DEG });
  expect(straight.map((f) => f.side)).toEqual(["y", "top"]);

  // The near walls, from the front and from behind.
  for (const [deg, x, y] of [
    [30, 1, 1],
    [210, 0, 0],
    [-30, 0, 1],
  ] as const) {
    const view = { yaw: deg * DEG, pitch: 40 * DEG };
    const faces = visibleFaces(box(0, 0), view);
    const wall = (side: string) => faces.find((f) => f.side === side)?.points[0];
    expect(wall("x")).toEqual(project([x, 0, 0], view));
    expect(wall("y")).toEqual(project([0, y, 0], view));
  }
});

test("paintOrder: far before near, below before above, reversed from behind", () => {
  const [near, far, above] = [0, 1, 2];
  const boxes = [box(0, 2), box(0, 0), box(0, 0, 1)];
  const front = paintOrder(boxes, 10 * DEG);
  expect(front.indexOf(far)).toBeLessThan(front.indexOf(near));
  expect(front.indexOf(far)).toBeLessThan(front.indexOf(above));
  // Side by side along x: the camera is on the +x side at 30 degrees, on the -x side at 210.
  const row = [box(0, 0), box(2, 0)];
  expect(paintOrder(row, 30 * DEG)).toEqual([0, 1]);
  expect(paintOrder([...row].reverse(), 210 * DEG)).toEqual([0, 1]);
  const back = paintOrder(boxes, 190 * DEG);
  expect(back.indexOf(near)).toBeLessThan(back.indexOf(far));
  expect(back.indexOf(far)).toBeLessThan(back.indexOf(above));
});

test.each([false, true])("the whole scene is ordered correctly at every angle (rtl %s)", (rtl) => {
  const scene = buildScene(rtl, FULL);
  const boxes: Box[] = [...scene.parts, ...scene.belts.map((b) => b.box)];
  for (let deg = 7; deg < 360; deg += 30) {
    const yaw = deg * DEG;
    const order = paintOrder(boxes, yaw);
    expect([...order].sort((a, b) => a - b)).toEqual(boxes.map((_, i) => i));
    const rank = new Map(order.map((b, i) => [b, i]));
    const wrong = boxes.flatMap((a, i) =>
      boxes.flatMap((b, j) =>
        i !== j &&
        isBehind(a, b, yaw) &&
        !isBehind(b, a, yaw) &&
        (rank.get(i) ?? 0) > (rank.get(j) ?? 0)
          ? [`${String(i)}>${String(j)} at ${String(deg)}`]
          : [],
      ),
    );
    expect(wrong).toEqual([]);
  }
});

test("platforms: the far one is painted first, seen from each side", () => {
  const { platforms } = buildScene(false);
  const lanes = (deg: number) => paintOrder(platforms, deg * DEG).map((i) => platforms[i]?.lane);
  const rank = (deg: number, lane: string) => lanes(deg).findIndex((l) => l === lane);
  // Learn stands left of ask; files stand behind both.
  expect(rank(60, "learn")).toBeLessThan(rank(60, "ask"));
  expect(rank(-60, "ask")).toBeLessThan(rank(-60, "learn"));
  expect(rank(24, "files")).toBeLessThan(rank(24, "ask"));
  expect(rank(204, "ask")).toBeLessThan(rank(204, "files"));
});

test.each([
  ["empty", EMPTY_SCENE],
  ["some", SOME],
  ["full", FULL],
])("no two boxes overlap (%s), and every model stays on its pad", (_, data) => {
  const { parts, belts, stations } = buildScene(false, data);
  for (const p of parts) {
    const s = stations.find((x) => x.id === p.step);
    if (!s) throw new Error("no station");
    expect(p.x).toBeGreaterThanOrEqual(s.x - 0.75 - 1e-6);
    expect(p.x + p.w).toBeLessThanOrEqual(s.x + 0.75 + 1e-6);
    expect(p.y + p.d).toBeLessThanOrEqual(s.y + 0.75 + 1e-6);
    expect(p.z + p.h).toBeLessThan(1.6);
  }
  const boxes: Box[] = [...parts, ...belts.map((b) => b.box)];
  const gap = 1e-6;
  const hits = boxes.flatMap((a, i) =>
    boxes
      .slice(i + 1)
      .filter(
        (b) =>
          a.x + a.w > b.x + gap &&
          b.x + b.w > a.x + gap &&
          a.y + a.d > b.y + gap &&
          b.y + b.d > a.y + gap &&
          a.z + a.h > b.z + gap &&
          b.z + b.h > a.z + gap,
      )
      .map((b) => [a, b]),
  );
  expect(hits).toEqual([]);
});

test("the scene has every flow step in order, joined by belts, and mirrors for Arabic", () => {
  const ltr = buildScene(false, SOME);
  const rtl = buildScene(true, SOME);
  const ids = FLOW_STEPS.map((s) => s.id);
  expect(ltr.stations.map((s) => s.id)).toEqual(ids);
  expect(ltr.belts.map((b) => [b.from, b.to])).toEqual(
    ids.slice(0, -1).map((id, i) => [id, ids[i + 1]]),
  );
  expect(rtl.stations.map((s) => s.x + 0)).toEqual(ltr.stations.map((s) => -s.x + 0));
  // Every step has a pad, and a model as soon as it has numbers.
  for (const id of ids) expect(ltr.parts.filter((p) => p.step === id).length).toBeGreaterThan(1);
});

test("fitTo centres the points and floorShadow stays on the floor", () => {
  const fit = fitTo(
    [
      [-1, -1],
      [1, 1],
    ],
    200,
    100,
    { x: 0, top: 0, bottom: 0 },
  );
  expect(fit).toEqual({ scale: 50, dx: 100, dy: 50 });
  expect(floorShadow(box(0, 0), 0).every((p) => p[2] === 0)).toBe(true);
});

test("the models are built from the numbers", () => {
  const lanes = (data: Partial<SceneData>, step: string) =>
    buildScene(false, { ...EMPTY_SCENE, ...data }).parts.filter(
      (p) => p.step === step && p.tone === "lane",
    );
  const count = (data: Partial<SceneData>, step: string) =>
    buildScene(false, { ...EMPTY_SCENE, ...data }).parts.filter((p) => p.step === step).length;

  expect(count({ files: 3 }, "upload") - count({}, "upload")).toBe(3);
  expect(lanes({ indexed: 0 }, "index")).toHaveLength(0);
  expect(lanes({ indexed: 0.5 }, "index")).toHaveLength(DRAWERS / 2);
  expect(lanes({ indexed: 0.99 }, "index")).toHaveLength(DRAWERS - 1); // full only when done
  expect(lanes({ indexed: 1 }, "index")).toHaveLength(DRAWERS);
  expect(lanes({ kept: 4 }, "pack")).toHaveLength(4);
  expect(lanes({ written: 0 }, "generate")).toHaveLength(0);
  expect(lanes({ written: 60 }, "generate").map((p) => p.w)).toEqual([1, 0.5]);
  expect(lanes({ cited: 2 }, "validate")).toHaveLength(2);

  // Bar heights follow the scores; the kept pieces carry the colour.
  const hits = [
    { score: 0.8, used: true },
    { score: 0.4, used: false },
  ];
  const bars = buildScene(false, { ...EMPTY_SCENE, hits }).parts.filter(
    (p) => p.step === "retrieve" && p.tone !== "pad",
  );
  expect(bars.map((b) => b.tone)).toEqual(["lane", "paper"]);
  expect((bars[1]?.h ?? 0) - 0.12).toBeCloseTo(((bars[0]?.h ?? 0) - 0.12) / 2);
  expect(count({ hitRates: [] }, "evaluate")).toBe(1); // only the pad: no test, no bar
});

test("scaled: exact for small counts, slow for large ones, never above the limit", () => {
  expect([0, 1, 4, 5, 8, 16].map((n) => scaled(n, 12))).toEqual([0, 1, 4, 4, 5, 6]);
  expect(scaled(1e9, 12)).toBe(12);
  expect(scaled(NaN, 12)).toBe(0);
});
