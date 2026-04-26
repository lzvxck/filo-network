import { notFound } from "next/navigation";
import Link from "next/link";
import { api } from "@/lib/api";
import type { AgentStep } from "@/lib/types";
import ChildrenSection from "@/components/ChildrenSection";
import DAGView from "@/components/DAGView";
import ReplayModal from "@/components/ReplayModal";

function statusClass(s: string) {
  if (s === "running") return "status-running";
  if (s === "failed") return "status-failed";
  return "status-completed";
}

function payloadSummary(step: AgentStep): string {
  const p = step.payload;
  if (p.kind === "message") return `${p.role}: ${String(p.text ?? "").slice(0, 120)}`;
  if (p.kind === "tool_call") return `${p.tool_name}(${JSON.stringify(p.arguments ?? {}).slice(0, 80)})`;
  if (p.kind === "observation") return String(JSON.stringify(p.output ?? "")).slice(0, 120);
  return JSON.stringify(p).slice(0, 120);
}

export default async function TrajectoryPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;

  let data;
  try {
    data = await api.trajectory(id);
  } catch {
    notFound();
  }

  const { trajectory: traj, steps } = data;
  const children = await api.trajectoryChildren(id).catch(() => []);
  const eval_ = traj.evaluation as Record<string, number | string> | null;

  return (
    <div style={{ padding: "40px", maxWidth: 1200, margin: "0 auto" }}>
      {/* Breadcrumb */}
      <p className="label" style={{ marginBottom: 20 }}>
        <Link href="/" style={{ color: "var(--dim)" }}>Trajectories</Link>
        {" / "}
        {id.slice(0, 8)}…
      </p>

      {/* Header row */}
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", marginBottom: 40, gap: 24 }}>
        <div>
          <h1 style={{ fontSize: 28, fontWeight: 700, letterSpacing: "0.96px", textTransform: "uppercase", color: "var(--spectral)", lineHeight: 1, marginBottom: 10 }}>
            Trajectory
          </h1>
          <p style={{ fontSize: 12, fontFamily: "monospace", color: "var(--muted)" }}>{id}</p>
          <p className={`label ${statusClass(traj.status)}`} style={{ marginTop: 8, fontWeight: 700 }}>
            {traj.status}
          </p>
        </div>
        <div style={{ display: "flex", gap: 12, paddingTop: 4 }}>
          <ReplayModal trajectoryId={id} />
        </div>
      </div>

      {/* Evaluation scores */}
      {eval_ && (
        <div style={{ marginBottom: 40 }}>
          <p className="label" style={{ marginBottom: 16 }}>Evaluation</p>
          <div style={{ display: "flex", gap: 32 }}>
            {(["correctness", "efficiency", "communication_quality"] as const).map((key) => (
              <div key={key}>
                <p className="label" style={{ marginBottom: 4 }}>{key.replace("_", " ")}</p>
                <p style={{ fontSize: 28, fontWeight: 700, letterSpacing: "0.96px", color: "var(--spectral)" }}>
                  {eval_[key] ?? "—"}<span style={{ fontSize: 14, color: "var(--muted)" }}>/10</span>
                </p>
              </div>
            ))}
          </div>
          {eval_.notes && (
            <p style={{ marginTop: 16, fontSize: 12, color: "var(--dim)", maxWidth: 600, lineHeight: 1.6 }}>
              {String(eval_.notes)}
            </p>
          )}
        </div>
      )}

      {/* DAG */}
      <p className="label" style={{ marginBottom: 12 }}>Causal DAG — {steps.length} steps</p>
      {steps.length > 0 ? (
        <DAGView steps={steps} />
      ) : (
        <div style={{ height: 120, border: "1px solid var(--border)", display: "flex", alignItems: "center", justifyContent: "center" }}>
          <p className="label">No steps recorded</p>
        </div>
      )}

      {/* Step list */}
      <div style={{ marginTop: 48 }}>
        <p className="label" style={{ marginBottom: 16 }}>Step Log</p>
        <div style={{ borderTop: "1px solid var(--border)" }}>
          {steps.map((s, i) => (
            <div
              key={s.id}
              style={{
                display: "grid",
                gridTemplateColumns: "28px 100px 100px 1fr",
                gap: 16,
                padding: "12px 0",
                borderBottom: "1px solid var(--border-faint)",
                alignItems: "start",
              }}
            >
              <span className="label" style={{ paddingTop: 2 }}>{i + 1}</span>
              <span className="label" style={{ color: "var(--spectral)" }}>{s.step_type.replace("_", " ").toUpperCase()}</span>
              <span className="label">{s.agent_id}</span>
              <span style={{ fontSize: 12, color: "var(--dim)", lineHeight: 1.5, wordBreak: "break-all" }}>
                {payloadSummary(s)}
              </span>
            </div>
          ))}
        </div>
      </div>

      {/* Sub-tasks (child trajectories) */}
      <ChildrenSection
        parentId={id}
        parentStatus={traj.status}
        initialChildren={children}
      />

      {/* Metadata */}
      {traj.metadata && Object.keys(traj.metadata).length > 0 && (
        <div style={{ marginTop: 40 }}>
          <p className="label" style={{ marginBottom: 12 }}>Metadata</p>
          <pre style={{ fontSize: 11, color: "var(--muted)", lineHeight: 1.6 }}>
            {JSON.stringify(traj.metadata, null, 2)}
          </pre>
        </div>
      )}
    </div>
  );
}
