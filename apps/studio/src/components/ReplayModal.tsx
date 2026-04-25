"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

interface Props {
  trajectoryId: string;
}

export default function ReplayModal({ trajectoryId }: Props) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const router = useRouter();

  async function handleReplay() {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch("http://localhost:8700/replay", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ trajectory_id: trajectoryId }),
      });
      if (!res.ok) throw new Error(`${res.status}`);
      const data = await res.json();
      setOpen(false);
      router.push(`/trajectories/${data.new_trajectory_id}`);
      router.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Replay failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <button className="btn-ghost" onClick={() => setOpen(true)}>
        Replay
      </button>

      {open && (
        <div
          style={{
            position: "fixed", inset: 0, zIndex: 100,
            background: "var(--overlay)",
            display: "flex", alignItems: "center", justifyContent: "center",
          }}
          onClick={() => setOpen(false)}
        >
          <div
            style={{
              background: "var(--surface)",
              border: "1px solid var(--input-border)",
              padding: "40px 48px",
              maxWidth: 480,
              width: "90%",
            }}
            onClick={(e) => e.stopPropagation()}
          >
            <p className="label" style={{ marginBottom: 12 }}>Trajectory Replay</p>
            <h2 style={{ fontSize: 22, fontWeight: 700, letterSpacing: "0.96px", textTransform: "uppercase", color: "var(--spectral)", marginBottom: 16 }}>
              Fork & Replay
            </h2>
            <p style={{ fontSize: 13, color: "var(--dim)", lineHeight: 1.6, marginBottom: 32, textTransform: "uppercase", letterSpacing: "0.5px" }}>
              A new trajectory will be forked from this one. Tool responses are replayed from cache.
              LLM calls at divergence points re-execute.
            </p>

            <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
              <button className="btn-ghost" onClick={handleReplay} disabled={loading}>
                {loading ? "Launching..." : "Confirm Replay"}
              </button>
              <button
                className="btn-ghost"
                onClick={() => setOpen(false)}
                style={{ opacity: 0.5 }}
              >
                Cancel
              </button>
            </div>

            {error && (
              <p style={{ marginTop: 16, fontSize: 12, color: "#ff6b6b", letterSpacing: "0.5px" }}>
                {error}
              </p>
            )}
          </div>
        </div>
      )}
    </>
  );
}
