import {
  Background,
  Controls,
  Handle,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { useMemo, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import StepCard from "./StepCard.tsx";
import { FLOW_STEPS } from "./steps.ts";
import { countLines, stepStatus, type FlowCounts } from "./useFlowCounts.ts";

const COL = 210;
const ROW = 150;
const INGEST_COUNT = 6; // upload .. index
const QUERY_FIRST = 6; // retrieve

interface StepNodeData extends Record<string, unknown> {
  stepIndex: number;
  selected: boolean;
  counts: FlowCounts;
  onSelect: (id: string) => void;
}

type StepFlowNode = Node<StepNodeData, "step">;

const HANDLE_CLASS = "!size-1 !min-h-0 !min-w-0 !border-0 !bg-transparent opacity-0";
const SIDES: [string, Position][] = [
  ["l", Position.Left],
  ["r", Position.Right],
  ["t", Position.Top],
  ["b", Position.Bottom],
];

function StepNode({ data }: NodeProps<StepFlowNode>) {
  const { t } = useTranslation();
  const step = FLOW_STEPS[data.stepIndex];
  if (!step) return null;
  return (
    <>
      {SIDES.map(([id, position]) => (
        <Handle
          key={`in-${id}`}
          id={`in-${id}`}
          type="target"
          position={position}
          isConnectable={false}
          className={HANDLE_CLASS}
        />
      ))}
      {SIDES.map(([id, position]) => (
        <Handle
          key={`out-${id}`}
          id={`out-${id}`}
          type="source"
          position={position}
          isConnectable={false}
          className={HANDLE_CLASS}
        />
      ))}
      <StepCard
        step={step}
        n={data.stepIndex + 1}
        selected={data.selected}
        status={stepStatus(step.id, data.counts)}
        lines={countLines(step.id, data.counts, t)}
        onSelect={data.onSelect}
      />
    </>
  );
}

const nodeTypes = { step: StepNode };

const REDUCED_QUERY = "(prefers-reduced-motion: reduce)";

function subscribeReduced(cb: () => void): () => void {
  const mq = window.matchMedia(REDUCED_QUERY);
  mq.addEventListener("change", cb);
  return () => {
    mq.removeEventListener("change", cb);
  };
}

function prefersReducedMotion(): boolean {
  return window.matchMedia(REDUCED_QUERY).matches;
}

export interface LaidOutNode {
  id: string;
  stepIndex: number;
  position: { x: number; y: number };
}

/** Pure node layout; in RTL the x positions are mirrored inside the same width. */
export function layoutNodes(rtl: boolean): LaidOutNode[] {
  const width = (INGEST_COUNT - 1) * COL;
  const place = (col: number) => (rtl ? width - col * COL : col * COL);
  return FLOW_STEPS.map((step, i) => {
    let col = i;
    let row = 0;
    if (i >= QUERY_FIRST) {
      col = i - QUERY_FIRST;
      row = 1;
    }
    if (step.id === "evaluate") {
      col = FLOW_STEPS.length - 1 - QUERY_FIRST - 1; // below validate
      row = 2;
    }
    return { id: step.id, stepIndex: i, position: { x: place(col), y: row * ROW } };
  });
}

export interface FlowCanvasProps {
  counts: FlowCounts;
  selectedId: string;
  onSelect: (id: string) => void;
}

export default function FlowCanvas({ counts, selectedId, onSelect }: FlowCanvasProps) {
  const { t, i18n } = useTranslation();
  const rtl = i18n.dir(i18n.resolvedLanguage) === "rtl";
  const reduced = useSyncExternalStore(subscribeReduced, prefersReducedMotion);

  const nodes = useMemo<StepFlowNode[]>(
    () =>
      layoutNodes(rtl).map((n) => ({
        id: n.id,
        type: "step" as const,
        position: n.position,
        draggable: false,
        data: { stepIndex: n.stepIndex, selected: n.id === selectedId, counts, onSelect },
      })),
    [rtl, selectedId, counts, onSelect],
  );

  const edges = useMemo<Edge[]>(() => {
    const out = rtl ? "out-l" : "out-r";
    const into = rtl ? "in-r" : "in-l";
    const list: Edge[] = [];
    for (let i = 0; i < FLOW_STEPS.length - 1; i += 1) {
      const from = FLOW_STEPS[i];
      const to = FLOW_STEPS[i + 1];
      if (!from || !to || to.id === "evaluate") continue;
      const crossLane = from.id === "index";
      list.push({
        id: `${from.id}-${to.id}`,
        source: from.id,
        target: to.id,
        sourceHandle: crossLane ? "out-b" : out,
        targetHandle: crossLane ? "in-t" : into,
        type: "smoothstep",
      });
    }
    list.push({
      id: "validate-evaluate",
      source: "validate",
      target: "evaluate",
      sourceHandle: "out-b",
      targetHandle: "in-t",
      type: "smoothstep",
    });
    list.push({
      id: "evaluate-retrieve",
      source: "evaluate",
      target: "retrieve",
      sourceHandle: rtl ? "out-r" : "out-l",
      targetHandle: "in-b",
      type: "smoothstep",
      label: t("flow.page.feedback"),
      animated: !reduced,
      style: { strokeDasharray: "6 4" },
    });
    return list;
  }, [rtl, reduced, t]);

  return (
    <div
      role="region"
      aria-label={t("flow.page.canvas")}
      className="h-[28rem] w-full rounded-lg border bg-background"
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        nodesDraggable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        nodesConnectable={false}
        fitView
        minZoom={0.3}
        maxZoom={1.5}
        dir={rtl ? "rtl" : "ltr"}
        ariaLabelConfig={{
          "controls.ariaLabel": t("flow.page.controls"),
          "controls.zoomIn.ariaLabel": t("flow.page.zoom_in"),
          "controls.zoomOut.ariaLabel": t("flow.page.zoom_out"),
          "controls.fitView.ariaLabel": t("flow.page.fit"),
          "node.a11yDescription.default": t("flow.page.a11y.node_default"),
          "node.a11yDescription.keyboardDisabled": t("flow.page.a11y.node_keyboard_disabled"),
          "node.a11yDescription.ariaLiveMessage": ({ direction, x, y }) =>
            t("flow.page.a11y.node_moved", { direction, x: Math.round(x), y: Math.round(y) }),
          "edge.a11yDescription.default": t("flow.page.a11y.edge_default"),
          "handle.ariaLabel": t("flow.page.a11y.handle"),
        }}
      >
        <Background />
        <Controls showInteractive={false} fitViewOptions={{ padding: 0.1 }} />
      </ReactFlow>
    </div>
  );
}
