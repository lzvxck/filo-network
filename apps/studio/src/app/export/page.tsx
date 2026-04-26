"use client";

import { useState } from "react";

const FORMATS = [
  { id: "sft-jsonl", label: "OpenAI SFT", desc: "JSONL for supervised fine-tuning" },
  { id: "dpo", label: "DPO Pairs", desc: "Preference pairs for RLHF" },
  { id: "arrow", label: "HuggingFace Arrow", desc: "Parquet/Arrow for HF datasets" },
  { id: "trajectory-transformer", label: "Trajectory Transformer", desc: "Token sequences for offline RL" },
];

export default function ExportPage() {
  const [selected, setSelected] = useState("sft-jsonl");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleExport() {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`http://localhost:8700/export?format=${selected}`);
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body?.detail ?? `${res.status}`);
      }
      const blob = await res.blob();
      const ext = selected === "arrow" ? "parquet" : selected === "sft-jsonl" || selected === "dpo" ? "jsonl" : "json";
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `filo-export.${ext}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Export failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div style={{ padding: "48px 40px", maxWidth: 700, margin: "0 auto" }}>
      <p className="label" style={{ marginBottom: 8 }}>Training Data</p>
      <h1 style={{ fontSize: 32, fontWeight: 700, letterSpacing: "0.96px", textTransform: "uppercase", color: "var(--spectral)", lineHeight: 1, marginBottom: 48 }}>
        Export
      </h1>

      <div style={{ display: "flex", flexDirection: "column", gap: 2, marginBottom: 48 }}>
        {FORMATS.map((f) => {
          const active = selected === f.id;
          return (
            <button
              key={f.id}
              onClick={() => setSelected(f.id)}
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                padding: "18px 24px",
                background: active ? "var(--ghost-bg)" : "transparent",
                border: "1px solid",
                borderColor: active ? "var(--ghost-border)" : "var(--border)",
                cursor: "pointer",
                textAlign: "left",
                transition: "all 0.15s",
              }}
            >
              <div>
                <p style={{ fontSize: 13, fontWeight: 700, letterSpacing: "1.17px", textTransform: "uppercase", color: "var(--spectral)", marginBottom: 4 }}>
                  {f.label}
                </p>
                <p className="label">{f.desc}</p>
              </div>
              <div style={{
                width: 10, height: 10,
                borderRadius: 2,
                border: "1px solid var(--muted)",
                background: active ? "var(--spectral)" : "transparent",
                flexShrink: 0,
              }} />
            </button>
          );
        })}
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 20 }}>
        <button className="btn-ghost" onClick={handleExport} disabled={loading}>
          {loading ? "Exporting..." : "Download"}
        </button>
        {error && (
          <p style={{ fontSize: 12, color: "var(--error)", letterSpacing: "0.5px" }}>{error}</p>
        )}
      </div>
    </div>
  );
}
