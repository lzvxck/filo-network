"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";

export default function A2ARegister() {
  const [url, setUrl] = useState("");
  const [loading, setLoading] = useState(false);
  const [success, setSuccess] = useState("");
  const [error, setError] = useState("");
  const router = useRouter();

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!url.trim()) return;
    setLoading(true);
    setError("");
    setSuccess("");
    try {
      const res = await api.registerA2A(url.trim());
      setSuccess(res.agent_id);
      setUrl("");
      router.refresh();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Registration failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="a2a-card" style={{ border: "1px solid", borderRadius: 4, padding: "20px 24px" }}>
      <p className="label a2a-text-dim" style={{ marginBottom: 16 }}>Register A2A Agent</p>

      <form onSubmit={handleSubmit} style={{ display: "flex", gap: 12, alignItems: "flex-start", flexWrap: "wrap" }}>
        <input
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://your-agent.example.com"
          style={{
            flex: 1,
            minWidth: 280,
            background: "var(--input-bg)",
            border: "1px solid var(--input-border)",
            borderRadius: 4,
            color: "var(--spectral)",
            fontFamily: '"D-DIN", Arial, sans-serif',
            fontSize: 13,
            padding: "9px 14px",
            outline: "none",
          }}
          required
        />
        <button type="submit" className="btn-ghost a2a-btn" disabled={loading}>
          {loading ? "Connecting…" : "Register"}
        </button>
      </form>

      <p style={{ fontSize: 10, color: "var(--dim2)", marginTop: 10, letterSpacing: "1px", textTransform: "uppercase" }}>
        Agent must expose <code style={{ fontFamily: "monospace", textTransform: "none", letterSpacing: 0 }}>GET /.well-known/agent.json</code> and <code style={{ fontFamily: "monospace", textTransform: "none", letterSpacing: 0 }}>POST /</code> (JSON-RPC 2.0)
      </p>

      {success && (
        <p className="a2a-text" style={{ marginTop: 12, fontSize: 11, letterSpacing: "0.5px" }}>
          ✓ Registered: {success}
        </p>
      )}
      {error && (
        <p style={{ marginTop: 12, fontSize: 11, color: "var(--error)", letterSpacing: "0.3px" }}>
          {error}
        </p>
      )}
    </div>
  );
}
