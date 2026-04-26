"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import type { ChildTrajectory } from "@/lib/types";

function statusClass(s: string) {
  if (s === "running") return "status-running";
  if (s === "failed") return "status-failed";
  return "status-completed";
}

export default function ChildrenSection({
  parentId,
  parentStatus,
  initialChildren,
}: {
  parentId: string;
  parentStatus: string;
  initialChildren: ChildTrajectory[];
}) {
  const [children, setChildren] = useState<ChildTrajectory[]>(initialChildren);

  useEffect(() => {
    if (parentStatus !== "running") return;
    const interval = setInterval(async () => {
      try {
        const updated = await api.trajectoryChildren(parentId);
        setChildren(updated);
      } catch {
        // ignore fetch errors during polling
      }
    }, 3000);
    return () => clearInterval(interval);
  }, [parentId, parentStatus]);

  if (children.length === 0) return null;

  return (
    <div style={{ marginTop: 48 }}>
      <p className="label" style={{ marginBottom: 16 }}>
        Sub-tasks — {children.length}
      </p>
      <div style={{ borderTop: "1px solid var(--border)" }}>
        {children.map((child) => (
          <div
            key={child.trajectory_id}
            style={{
              display: "grid",
              gridTemplateColumns: "1fr 120px 180px",
              gap: 16,
              padding: "12px 0",
              borderBottom: "1px solid var(--border-faint)",
              alignItems: "center",
            }}
          >
            <Link
              href={`/trajectories/${child.trajectory_id}`}
              style={{ fontFamily: "monospace", fontSize: 12, color: "var(--spectral)" }}
            >
              {child.trajectory_id.slice(0, 8)}…
            </Link>
            <span className={`label ${statusClass(child.status)}`} style={{ fontWeight: 700 }}>
              {child.status}
            </span>
            <span className="label" style={{ color: "var(--muted)" }}>
              {new Date(child.created_at).toLocaleTimeString()}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
