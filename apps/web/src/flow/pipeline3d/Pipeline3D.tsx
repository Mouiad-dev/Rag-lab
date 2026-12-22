import { Link } from "@tanstack/react-router";
import {
  ArrowLeftIcon,
  ArrowRightIcon,
  PauseIcon,
  PlayIcon,
  LocateFixedIcon,
  RotateCcwIcon,
  RotateCwIcon,
  type LucideIcon,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent,
  type PointerEvent,
} from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { ApiClient } from "../../api/client.ts";
import { FLOW_STEPS } from "../steps.ts";
import { countLines, stepStatus, useFlowCounts } from "../useFlowCounts.ts";
import {
  fitTo,
  floorShadow,
  paintOrder,
  project,
  visibleFaces,
  type Point,
  type Side,
  type Vec3,
  type View,
} from "./geometry.ts";
import {
  buildScene,
  LABEL_Z,
  LIFT,
  type Lane,
  type Part,
  type Scene,
  type Station,
  type Tone,
} from "./scene.ts";
import "./pipeline3d.css";

const DEG = Math.PI / 180;
const WIDE = 900; // room for every step name beside its number
const NARROW = 600; // phones: the rows run away from the viewer
const TURN = 20 * DEG;
const SIDE = 1.3; // from the middle of a station to its number on a phone
const PITCH_MIN = 22 * DEG;
const PITCH_MAX = 68 * DEG;

const SHADE: Record<Side, number> = { top: 0, y: 13, x: 25 };
const TONE_VAR: Record<Exclude<Tone, "lane" | "floor">, string> = {
  paper: "--p3-paper",
  ink: "--p3-ink",
  pad: "--p3-pad",
  belt: "--p3-belt",
};

function paint(tone: Tone, lane: Lane, side: Side): string {
  const base =
    tone === "lane"
      ? `var(--p3-${lane})`
      : tone === "floor"
        ? `color-mix(in oklab, var(--p3-${lane}) 26%, var(--card))`
        : `var(${TONE_VAR[tone]})`;
  return SHADE[side] === 0
    ? base
    : `color-mix(in oklab, ${base}, var(--p3-side) ${String(SHADE[side])}%)`;
}

const homeView = (width: number, rtl: boolean): View => {
  const yaw = width < NARROW ? 72 : 24;
  return { yaw: (rtl ? -yaw : yaw) * DEG, pitch: (width < NARROW ? 44 : 36) * DEG };
};

const heightFor = (width: number) =>
  width < NARROW ? Math.round(width * 1.35) : Math.round(Math.min(560, Math.max(380, width * 0.5)));

const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Points that must stay in the picture at any angle. */
function outline(scene: Scene): Vec3[] {
  const corners = scene.platforms.flatMap((p): Vec3[] =>
    [p.x, p.x + p.w].flatMap((x) => [p.y, p.y + p.d].map((y): Vec3 => [x, y, p.z])),
  );
  return [
    ...corners,
    ...scene.loop,
    ...scene.stations.map((s): Vec3 => [s.x, s.y, LABEL_Z + LIFT]),
  ];
}

function ViewButton({
  label,
  Icon,
  className,
  onClick,
}: {
  label: string;
  Icon: LucideIcon;
  className?: string;
  onClick: () => void;
}) {
  return (
    <Button
      type="button"
      variant="outline"
      aria-label={label}
      title={label}
      onClick={onClick}
      className={cn("size-10 rounded-full", className)}
    >
      <Icon aria-hidden="true" />
    </Button>
  );
}

export default function Pipeline3D({ client }: { client: ApiClient }) {
  const { t, i18n } = useTranslation();
  const rtl = i18n.dir(i18n.resolvedLanguage) === "rtl";
  const counts = useFlowCounts(client);
  const titleId = useId();
  const boxRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(1100);
  // null means the start view, which depends on the width and the language.
  const [turned, setTurned] = useState<View | null>(null);
  const [selected, setSelected] = useState(FLOW_STEPS[0]?.id ?? "upload");
  const [paused, setPaused] = useState(false);
  const frame = useRef(0);
  const drag = useRef<{ id: number; x: number; y: number; view: View; moved: boolean } | null>(
    null,
  );
  const justDragged = useRef(false);

  useLayoutEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const measure = () => {
      if (el.clientWidth > 0) setWidth(el.clientWidth);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => {
      ro.disconnect();
    };
  }, []);
  useEffect(
    () => () => {
      cancelAnimationFrame(frame.current);
    },
    [],
  );

  const height = heightFor(width);
  const home = homeView(width, rtl);
  const view = turned ?? home;
  const scene = useMemo(() => buildScene(rtl), [rtl]);

  // Everything that stands on the platforms, drawn from back to front.
  const solids = useMemo(
    () => [
      ...scene.parts.map((part) => ({ part, belt: null, box: part as Part })),
      ...scene.belts.flatMap((belt) => {
        const [mx, my] = belt.move;
        const p = belt.packet;
        // The packet's whole path, so its place in the order holds while it moves.
        const path: Part = {
          ...p,
          x: Math.min(p.x, p.x + mx),
          y: Math.min(p.y, p.y + my),
          w: p.w + Math.abs(mx),
          d: p.d + Math.abs(my),
        };
        return [
          { part: belt.box, belt: null, box: belt.box },
          { part: p, belt, box: path },
        ];
      }),
    ],
    [scene],
  );
  // The order changes only when the camera crosses an axis.
  const eastward = Math.sin(view.yaw) > 0;
  const southward = Math.cos(view.yaw) > 0;
  const quadrant = Math.atan2(eastward ? 1 : -1, southward ? 1 : -1);
  const order = useMemo(
    () =>
      paintOrder(
        solids.map((s) => s.box),
        quadrant,
      ),
    [solids, quadrant],
  );
  const platforms = useMemo(
    () => paintOrder(scene.platforms, quadrant).flatMap((i) => scene.platforms[i] ?? []),
    [scene, quadrant],
  );

  const wide = width >= WIDE;
  const narrow = width < NARROW;
  // On a phone the numbers stand beside the rows; above the models they would hide them.
  const labelAt = (s: Station, up: number): Vec3 =>
    narrow ? [s.x, s.y + (s.lane === "files" ? -SIDE : SIDE), 0] : [s.x, s.y, LABEL_Z + up];
  const flat = (v: Vec3) => project(v, view);
  const fit = fitTo(outline(scene).map(flat), width, height, {
    x: wide ? 40 : narrow ? 26 : 16,
    top: 26,
    bottom: 18,
  });
  const place = ([x, y]: Point): Point => [x * fit.scale + fit.dx, y * fit.scale + fit.dy];
  const path = (points: Point[]) =>
    points
      .map(place)
      .map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`)
      .join(" ");

  const faces = (part: Part, key: string) => {
    const lifted = part.step === selected ? { ...part, z: part.z + LIFT } : part;
    return visibleFaces(lifted, view).map((f) => {
      const fill = paint(part.tone, part.lane, f.side);
      return (
        <polygon
          key={`${key}-${f.side}`}
          points={path(f.points)}
          data-step={part.step}
          style={{ fill, stroke: fill }}
          strokeWidth={0.6}
          strokeLinejoin="round"
        />
      );
    });
  };

  const animateTo = useCallback((from: View, to: View, done: View | null) => {
    cancelAnimationFrame(frame.current);
    if (reducedMotion()) {
      setTurned(done);
      return;
    }
    const start = performance.now();
    const tick = (now: number) => {
      const k = Math.min(1, Math.max(0, (now - start) / 320));
      if (k >= 1) {
        setTurned(done);
        return;
      }
      const e = 1 - (1 - k) ** 3;
      setTurned({
        yaw: from.yaw + (to.yaw - from.yaw) * e,
        pitch: from.pitch + (to.pitch - from.pitch) * e,
      });
      frame.current = requestAnimationFrame(tick);
    };
    frame.current = requestAnimationFrame(tick);
  }, []);
  const turn = (by: number) => {
    const to = { ...view, yaw: view.yaw + by };
    animateTo(view, to, to);
  };

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    justDragged.current = false;
    if (e.button !== 0 || !e.isPrimary) return;
    cancelAnimationFrame(frame.current);
    drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY, view, moved: false };
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d || e.pointerId !== d.id) return;
    // The button was released outside before the drag was captured.
    if (e.buttons === 0) {
      drag.current = null;
      return;
    }
    const [mx, my] = [e.clientX - d.x, e.clientY - d.y];
    if (!d.moved) {
      if (Math.hypot(mx, my) < 6) return;
      d.moved = true;
      e.currentTarget.setPointerCapture(e.pointerId);
    }
    setTurned({
      yaw: d.view.yaw - mx * 0.35 * DEG,
      pitch: Math.min(PITCH_MAX, Math.max(PITCH_MIN, d.view.pitch + my * 0.2 * DEG)),
    });
  };
  const onPointerEnd = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerId !== drag.current?.id) return;
    justDragged.current = drag.current?.moved ?? false;
    drag.current = null;
  };
  // A click on a model selects its step. Keyboard users have the step buttons.
  const onSceneClick = (e: MouseEvent<HTMLDivElement>) => {
    if (justDragged.current) return;
    const id = (e.target as Element).closest("[data-step]")?.getAttribute("data-step");
    if (id) setSelected(id);
  };

  const index = Math.max(
    0,
    FLOW_STEPS.findIndex((s) => s.id === selected),
  );
  const step = FLOW_STEPS[index];
  const total = FLOW_STEPS.length;
  const go = (by: number) => {
    const next = FLOW_STEPS[(index + by + total) % total];
    if (next) setSelected(next.id);
  };
  const station = scene.stations.find((s) => s.id === selected);
  const ring: Vec3[] = station
    ? [
        [-0.86, -0.86],
        [0.86, -0.86],
        [0.86, 0.86],
        [-0.86, 0.86],
      ].map(([x = 0, y = 0]): Vec3 => [station.x + x, station.y + y, 0])
    : [];
  const loopEnd = scene.loop.at(-1);
  const lanes = [
    { lane: "files", text: t("flow.how.line1") },
    { lane: "ask", text: t("flow.how.line2") },
    { lane: "learn", text: t("flow.3d.learn") },
  ] as const;
  const lines = step ? countLines(step.id, counts, t) : [];
  const status = step ? stepStatus(step.id, counts) : "untracked";

  return (
    <section
      aria-labelledby={titleId}
      className="overflow-hidden rounded-[20px] bg-card text-card-foreground"
    >
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 px-5 pt-5 sm:px-6">
        <div>
          <h2 id={titleId} className="text-xl font-extrabold">
            {t("flow.3d.title")}
          </h2>
          <p className="text-sm text-muted-foreground">{t("flow.3d.hint")}</p>
        </div>
        <div role="group" aria-label={t("flow.3d.view")} dir="ltr" className="flex gap-1.5">
          <ViewButton
            label={t("flow.3d.turnLeft")}
            Icon={RotateCcwIcon}
            onClick={() => {
              turn(TURN);
            }}
          />
          <ViewButton
            label={t("flow.3d.turnRight")}
            Icon={RotateCwIcon}
            onClick={() => {
              turn(-TURN);
            }}
          />
          <ViewButton
            label={t("flow.3d.reset")}
            Icon={LocateFixedIcon}
            onClick={() => {
              // Take the short way back, however many times the scene was turned.
              const full = 2 * Math.PI;
              const yaw = view.yaw - Math.round((view.yaw - home.yaw) / full) * full;
              animateTo({ ...view, yaw }, home, null);
            }}
          />
          <ViewButton
            label={t(paused ? "flow.3d.play" : "flow.3d.pause")}
            Icon={paused ? PlayIcon : PauseIcon}
            className="motion-reduce:hidden"
            onClick={() => {
              setPaused(!paused);
            }}
          />
        </div>
      </div>

      {/* Turning and picking with the pointer; both also have buttons. Only tilting is drag-only. */}
      <div
        ref={boxRef}
        role="group"
        aria-label={t("flow.page.steps")}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerEnd}
        onPointerCancel={onPointerEnd}
        onClick={onSceneClick}
        className={cn(
          "p3 relative mt-2 cursor-grab touch-pan-y select-none active:cursor-grabbing",
          paused && "p3-paused",
        )}
        style={{ height }}
      >
        <svg
          aria-hidden="true"
          width={width}
          height={height}
          viewBox={`0 0 ${String(width)} ${String(height)}`}
          className="absolute inset-0 size-full"
        >
          <polyline
            points={path(scene.loop.map(flat))}
            fill="none"
            stroke="var(--p3-learn)"
            strokeWidth={2.5}
            strokeDasharray="7 6"
            strokeLinejoin="round"
          />
          {loopEnd ? (
            <polygon
              points={path(
                [
                  loopEnd,
                  [loopEnd[0] - 0.2, loopEnd[1] + 0.34, loopEnd[2]] as const,
                  [loopEnd[0] + 0.2, loopEnd[1] + 0.34, loopEnd[2]] as const,
                ].map(flat),
              )}
              fill="var(--p3-learn)"
            />
          ) : null}
          {platforms.map((p) => faces(p, `floor-${p.lane}`))}
          <g fill="var(--p3-side)" opacity={0.13}>
            {scene.parts.map((p, i) => (
              <polygon key={i} points={path(floorShadow(p, 0).map(flat))} />
            ))}
          </g>
          <polygon
            data-testid="p3-ring"
            points={path(ring.map(flat))}
            fill="none"
            stroke="var(--primary)"
            strokeWidth={3}
            strokeLinejoin="round"
          />
          {order.map((i) => {
            const solid = solids[i];
            if (!solid) return null;
            const { part, belt } = solid;
            if (!belt) return faces(part, String(i));
            const [x0, y0] = flat([0, 0, 0]);
            const [x1, y1] = flat(belt.move);
            const n = scene.belts.indexOf(belt);
            const style = {
              "--p3-dx": `${((x1 - x0) * fit.scale).toFixed(1)}px`,
              "--p3-dy": `${((y1 - y0) * fit.scale).toFixed(1)}px`,
              animationDelay: `${(-2.6 + n * 0.22).toFixed(2)}s`,
            } as CSSProperties;
            return (
              <g key={i} className="p3-packet" style={style}>
                {faces(part, String(i))}
              </g>
            );
          })}
        </svg>
        <ol>
          {scene.stations.map((s, i) => {
            const on = s.id === selected;
            const [x, y] = place(flat(labelAt(s, on ? LIFT : 0)));
            const named = wide || (on && !narrow);
            return (
              <li
                key={s.id}
                className={cn("absolute top-0 left-0", on && "z-10")}
                style={{
                  transform: `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, -50%)`,
                }}
              >
                <button
                  type="button"
                  aria-pressed={on}
                  onClick={() => {
                    setSelected(s.id);
                  }}
                  className={cn(
                    "relative inline-flex h-7 min-w-7 items-center justify-center gap-1.5 rounded-full border-2 bg-card text-[13px] font-bold whitespace-nowrap shadow-sm outline-none hover:bg-secondary ring-offset-card focus-visible:ring-3 focus-visible:ring-ring focus-visible:ring-offset-2",
                    named && "px-2.5",
                    on && "border-primary bg-primary text-primary-foreground hover:bg-primary",
                  )}
                  style={on ? undefined : { borderColor: `var(--p3-${s.lane})` }}
                >
                  <span>{i + 1}</span>
                  <span className={named ? undefined : "sr-only"}>
                    {t(`flow.step.${s.id}.title`)}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      </div>

      <ul className="p3 flex flex-wrap gap-x-5 gap-y-1 px-5 pb-4 text-sm font-semibold sm:px-6">
        {lanes.map(({ lane, text }) => (
          <li key={lane} className="flex items-center gap-2">
            <span
              aria-hidden="true"
              className="size-3 rounded-[4px]"
              style={{ background: `var(--p3-${lane})` }}
            />
            {text}
          </li>
        ))}
      </ul>

      {step ? (
        <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-4 border-t px-5 py-5 sm:px-6">
          <div aria-live="polite" className="min-w-0 flex-1 basis-80">
            <p className="text-sm font-semibold text-muted-foreground">
              {t("flow.step_of", { n: index + 1, total })}
            </p>
            <h3 className="text-xl font-extrabold">{t(`flow.step.${step.id}.title`)}</h3>
            <p className="mt-1 max-w-[70ch]">{t(`flow.step.${step.id}.what`)}</p>
            <ul className="mt-3 flex flex-wrap gap-2 text-sm font-semibold">
              {(lines.length > 0
                ? lines
                : status === "untracked"
                  ? []
                  : [t(`flow.page.status.${status}`)]
              ).map((line) => (
                <li key={line} className="rounded-full bg-secondary px-3 py-1">
                  {line}
                </li>
              ))}
              {step.techniqueIds.length > 0 ? (
                <li className="rounded-full bg-secondary px-3 py-1">
                  {t("flow.3d.techniques", { n: step.techniqueIds.length })}
                </li>
              ) : null}
            </ul>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              className="h-10 rounded-full px-4"
              onClick={() => {
                go(-1);
              }}
            >
              <ArrowLeftIcon aria-hidden="true" className="rtl:-scale-x-100" />
              {t("flow.3d.prev")}
            </Button>
            <Button
              type="button"
              variant="outline"
              className="h-10 rounded-full px-4"
              onClick={() => {
                go(1);
              }}
            >
              {t("flow.3d.next")}
              <ArrowRightIcon aria-hidden="true" className="rtl:-scale-x-100" />
            </Button>
            <Button asChild variant="pill" className="h-10 px-5">
              <Link
                to={step.route}
                aria-label={t("flow.page.open_named", {
                  title: t(`flow.step.${step.id}.title`),
                })}
              >
                {t("flow.page.open")}
              </Link>
            </Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
