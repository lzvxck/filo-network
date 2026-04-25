"use client";

import { useMemo } from "react";
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  type Node,
  type Edge,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { AgentStep } from "@/lib/types";

const KIND_COLOR: Record<string, string> = {
  message: "var(--spectral)",
  tool_call: "#7dffb3",
  observation: "rgba(125,255,179,0.55)",
  rationale: "var(--dim)",
  fork: "#ffda7d",
  join: "#ffda7d",
  handoff: "#bd93f9",
};

function stepLabel(s: AgentStep): string {
  const k = s.step_type;
  if (k === "tool_call") return s.payload.tool_name as string ?? "tool";
  if (k === "message") return `${s.payload.role ?? "msg"}`;
  if (k === "observation") return "obs";
  return k;
}

interface Props {
  steps: AgentStep[];
}

export default function DAGView({ steps }: Props) {
  const { nodes, edges } = useMemo(() => {
    const idSet = new Set(steps.map((s) => s.id));

    const levelMap = new Map<string, number>();
    const roots = steps.filter((s) => !s.parent_step_id || !idSet.has(s.parent_step_id));
    const queue = [...roots.map((s) => ({ id: s.id, lvl: 0 }))];
    const visited = new Set<string>();
    while (queue.length) {
      const { id, lvl } = queue.shift()!;
      if (visited.has(id)) continue;
      visited.add(id);
      levelMap.set(id, lvl);
      steps
        .filter((s) => s.parent_step_id === id)
        .forEach((s) => queue.push({ id: s.id, lvl: lvl + 1 }));
    }

    const colCount = new Map<number, number>();
    const nodes: Node[] = steps.map((s) => {
      const lvl = levelMap.get(s.id) ?? 0;
      const col = colCount.get(lvl) ?? 0;
      colCount.set(lvl, col + 1);
      const kindColor = KIND_COLOR[s.step_type] ?? "var(--spectral)";
      return {
        id: s.id,
        position: { x: col * 200, y: lvl * 110 },
        data: {
          label: (
            <div style={{ textAlign: "center" }}>
              <div style={{ fontSize: 9, letterSpacing: "0.8px", textTransform: "uppercase", color: kindColor, marginBottom: 2 }}>
                {s.step_type.replace("_", " ")}
              </div>
              <div style={{ fontSize: 11, fontWeight: 700, color: "var(--spectral)", letterSpacing: "0.5px" }}>
                {stepLabel(s)}
              </div>
              <div style={{ fontSize: 9, color: "var(--muted)", marginTop: 2 }}>
                {s.agent_id}
              </div>
            </div>
          ),
        },
        style: {
          background: "var(--input-bg)",
          border: `1px solid ${KIND_COLOR[s.step_type] ? KIND_COLOR[s.step_type] + "55" : "var(--input-border)"}`,
          borderRadius: 4,
          padding: "8px 12px",
          minWidth: 120,
          color: "var(--spectral)",
          fontSize: 11,
        },
      };
    });

    const edges: Edge[] = steps
      .filter((s) => s.parent_step_id && idSet.has(s.parent_step_id))
      .map((s) => ({
        id: `${s.parent_step_id}-${s.id}`,
        source: s.parent_step_id!,
        target: s.id,
        style: { stroke: "var(--faint)", strokeWidth: 1 },
        animated: false,
      }));

    return { nodes, edges };
  }, [steps]);

  return (
    <div style={{ width: "100%", height: 480, background: "var(--bg)", border: "1px solid var(--border)" }}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        fitView
        fitViewOptions={{ padding: 0.3 }}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="var(--border-faint)" gap={24} />
        <Controls
          style={{ background: "var(--surface)", border: "1px solid var(--input-border)", borderRadius: 4 }}
        />
        <MiniMap
          style={{ background: "var(--surface)", border: "1px solid var(--border)" }}
          nodeColor={() => "var(--faint)"}
        />
      </ReactFlow>
    </div>
  );
}
