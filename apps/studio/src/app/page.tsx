import Link from "next/link";
import { api } from "@/lib/api";
import type { Trajectory } from "@/lib/types";

function statusClass(s: string) {
  if (s === "running") return "status-running";
  if (s === "failed") return "status-failed";
  return "status-completed";
}

function score(t: Trajectory) {
  if (!t.evaluation) return "—";
  const e = t.evaluation as Record<string, number>;
  const avg = ((e.correctness ?? 0) + (e.efficiency ?? 0) + (e.communication_quality ?? 0)) / 3;
  return avg.toFixed(1);
}

export default async function DashboardPage() {
  let trajectories: Trajectory[] = [];
  try {
    trajectories = await api.trajectories();
  } catch {
    // broker not reachable — show empty state
  }

  return (
    <div style={{ padding: "48px 40px", maxWidth: 1100, margin: "0 auto" }}>
      {/* Header */}
      <div style={{ marginBottom: 40, display: "flex", alignItems: "flex-end", justifyContent: "space-between" }}>
        <div>
          <p className="label" style={{ marginBottom: 8 }}>Mission Control</p>
          <h1 style={{ fontSize: 32, fontWeight: 700, letterSpacing: "0.96px", textTransform: "uppercase", color: "var(--spectral)", lineHeight: 1 }}>
            Trajectories
          </h1>
        </div>
        <span className="label">{trajectories.length} total</span>
      </div>

      {/* Table header */}
      {trajectories.length > 0 && (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "1fr 110px 90px 80px 120px",
            gap: 16,
            padding: "0 0 10px",
            borderBottom: "1px solid var(--border)",
            marginBottom: 4,
          }}
        >
          {["ID", "Status", "Steps", "Score", "Created"].map((h) => (
            <span key={h} className="label">{h}</span>
          ))}
        </div>
      )}

      {/* Rows */}
      {trajectories.length === 0 ? (
        <div style={{ paddingTop: 80, textAlign: "center" }}>
          <p className="label" style={{ fontSize: 13 }}>No trajectories yet — run an agent to get started.</p>
        </div>
      ) : (
        trajectories.map((t) => (
          <Link
            key={t.id}
            href={`/trajectories/${t.id}`}
            style={{
              display: "grid",
              gridTemplateColumns: "1fr 110px 90px 80px 120px",
              gap: 16,
              padding: "14px 0",
              borderBottom: "1px solid var(--border-faint)",
              alignItems: "center",
              transition: "background 0.1s",
            }}
          >
            <span style={{ fontSize: 12, fontFamily: "monospace", color: "var(--dim)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {t.id}
            </span>
            <span className={`label ${statusClass(t.status)}`} style={{ fontSize: 11 }}>
              {t.status.toUpperCase()}
            </span>
            <span className="label">—</span>
            <span className="label">{score(t)}</span>
            <span className="label">{new Date(t.created_at).toLocaleTimeString()}</span>
          </Link>
        ))
      )}
    </div>
  );
}
