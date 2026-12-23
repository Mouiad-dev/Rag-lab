// A small orthographic 3D engine for axis-aligned boxes. World axes: x along the flow, y towards
// the viewer, z up. Everything is pure, so it can be tested without a browser.

export interface Box {
  x: number;
  y: number;
  z: number;
  /** Size along x, y and z. */
  w: number;
  d: number;
  h: number;
}

export interface View {
  /** Turn around the vertical axis, in radians. */
  yaw: number;
  /** Camera height angle, in radians: 0 is from the side, PI / 2 from above. */
  pitch: number;
}

export type Vec3 = readonly [number, number, number];
export type Point = readonly [number, number];
export type Side = "top" | "x" | "y";

export interface Face {
  side: Side;
  points: Point[];
}

/** World point to flat coordinates (screen y points down), before scaling. */
export function project([x, y, z]: Vec3, { yaw, pitch }: View): Point {
  const across = x * Math.cos(yaw) - y * Math.sin(yaw);
  const toward = x * Math.sin(yaw) + y * Math.cos(yaw);
  return [across, toward * Math.sin(pitch) - z * Math.cos(pitch)];
}

/** The faces a camera above the floor can see: the top and at most two sides. */
export function visibleFaces(b: Box, view: View): Face[] {
  const [x0, x1, y0, y1, z0, z1] = [b.x, b.x + b.w, b.y, b.y + b.d, b.z, b.z + b.h];
  const face = (side: Side, corners: Vec3[]): Face => ({
    side,
    points: corners.map((c) => project(c, view)),
  });
  const faces: Face[] = [];
  const sin = Math.sin(view.yaw);
  const cos = Math.cos(view.yaw);
  if (Math.abs(sin) > 1e-6) {
    const x = sin > 0 ? x1 : x0;
    faces.push(
      face("x", [
        [x, y0, z0],
        [x, y1, z0],
        [x, y1, z1],
        [x, y0, z1],
      ]),
    );
  }
  if (Math.abs(cos) > 1e-6) {
    const y = cos > 0 ? y1 : y0;
    faces.push(
      face("y", [
        [x0, y, z0],
        [x1, y, z0],
        [x1, y, z1],
        [x0, y, z1],
      ]),
    );
  }
  faces.push(
    face("top", [
      [x0, y0, z1],
      [x1, y0, z1],
      [x1, y1, z1],
      [x0, y1, z1],
    ]),
  );
  return faces;
}

const EPS = 1e-6;

/** True when a plane separates the boxes with `a` on the far side, so `a` can never cover `b`. */
export function isBehind(a: Box, b: Box, yaw: number): boolean {
  const farX = Math.sin(yaw) > 0 ? a.x + a.w <= b.x + EPS : a.x >= b.x + b.w - EPS;
  const farY = Math.cos(yaw) > 0 ? a.y + a.d <= b.y + EPS : a.y >= b.y + b.d - EPS;
  return farX || farY || a.z + a.h <= b.z + EPS;
}

/** Indexes of the boxes from back to front (exact for boxes that do not overlap). */
export function paintOrder(boxes: readonly Box[], yaw: number): number[] {
  const order: number[] = [];
  const seen = new Set<number>();
  const visit = (i: number) => {
    if (seen.has(i)) return;
    seen.add(i);
    const front = boxes[i];
    if (!front) return;
    boxes.forEach((back, j) => {
      if (j !== i && isBehind(back, front, yaw) && !isBehind(front, back, yaw)) visit(j);
    });
    order.push(i);
  };
  boxes.forEach((_, i) => {
    visit(i);
  });
  return order;
}

/** The outline of a box's shadow on the floor (z = `floor`), with light from the back left. */
export function floorShadow(b: Box, floor: number, slope = 0.32): Vec3[] {
  const s = Math.max(0, b.z + b.h - floor) * slope;
  const [x0, x1, y0, y1] = [b.x, b.x + b.w, b.y, b.y + b.d];
  return [
    [x0, y0, floor],
    [x1, y0, floor],
    [x1 + s, y0 + s, floor],
    [x1 + s, y1 + s, floor],
    [x0 + s, y1 + s, floor],
    [x0, y1, floor],
  ];
}

export interface Fit {
  scale: number;
  dx: number;
  dy: number;
}

/** Scale and offset that centre the points in a `width` x `height` area. */
export function fitTo(
  points: readonly Point[],
  width: number,
  height: number,
  pad: { x: number; top: number; bottom: number },
): Fit {
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  const [minX, maxX, minY, maxY] = [
    Math.min(...xs),
    Math.max(...xs),
    Math.min(...ys),
    Math.max(...ys),
  ];
  const roomX = Math.max(1, width - 2 * pad.x);
  const roomY = Math.max(1, height - pad.top - pad.bottom);
  const scale = Math.min(roomX / (maxX - minX || 1), roomY / (maxY - minY || 1));
  return {
    scale,
    dx: width / 2 - (scale * (minX + maxX)) / 2,
    dy: pad.top + roomY / 2 - (scale * (minY + maxY)) / 2,
  };
}
