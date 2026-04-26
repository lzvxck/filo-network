"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import type { Agent } from "@/lib/types";

const INPUT = {
  background: "var(--input-bg)",
  border: "1px solid var(--input-border)",
  borderRadius: 4,
  color: "var(--spectral)",
  fontFamily: '"D-DIN", Arial, sans-serif',
  fontSize: 13,
  padding: "10px 14px",
  width: "100%",
  outline: "none",
  transition: "border-color 0.15s",
} as const;

const LABEL_STYLE = {
  fontSize: 10,
  letterSpacing: "1px",
  textTransform: "uppercase" as const,
  color: "var(--dim)",
  marginBottom: 8,
  display: "block",
};

const DEFAULT_INPUT = `{\n  "prompt": "Hello"\n}`;

export default function DispatchPage() {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [taskName, setTaskName] = useState("my-task");
  const [inputJson, setInputJson] = useState(DEFAULT_INPUT);
  const [jsonError, setJsonError] = useState("");
  const [caps, setCaps] = useState<string[]>([]);
  const [capInput, setCapInput] = useState("");
  const [agentId, setAgentId] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<{ trajectory_id: string } | null>(null);
  const [error, setError] = useState("");
  const capRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.agents().then(setAgents).catch(() => {});
  }, []);

  function validateJson(v: string) {
    try {
      JSON.parse(v);
      setJsonError("");
      return true;
    } catch {
      setJsonError("Invalid JSON");
      return false;
    }
  }

  function addCap(raw: string) {
    const c = raw.trim().toLowerCase().replace(/\s+/g, "-");
    if (c && !caps.includes(c)) setCaps((p) => [...p, c]);
    setCapInput("");
  }

  function removeCap(c: string) {
    setCaps((p) => p.filter((x) => x !== c));
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!validateJson(inputJson)) return;
    setError("");
    setResult(null);
    setLoading(true);
    try {
      const res = await api.dispatch({
        name: taskName,
        input_schema: { type: "object" },
        output_schema: { type: "object" },
        input: JSON.parse(inputJson),
        required_capabilities: caps,
        assigned_agent_id: agentId || null,
      });
      setResult(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Dispatch failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div style={{ padding: "48px 40px", maxWidth: 680, margin: "0 auto" }}>
      <p className="label" style={{ marginBottom: 8 }}>Send a task</p>
      <h1 style={{ fontSize: 32, fontWeight: 700, letterSpacing: "0.96px", textTransform: "uppercase", color: "var(--spectral)", lineHeight: 1, marginBottom: 40 }}>
        Dispatch
      </h1>

      <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 28 }}>

        {/* Task name */}
        <div>
          <label style={LABEL_STYLE}>Task name</label>
          <input
            style={INPUT}
            value={taskName}
            onChange={(e) => setTaskName(e.target.value)}
            placeholder="my-task"
            required
          />
        </div>

        {/* JSON input */}
        <div>
          <label style={LABEL_STYLE}>
            Input JSON
            {jsonError && <span style={{ color: "var(--error)", marginLeft: 12, fontSize: 10 }}>{jsonError}</span>}
          </label>
          <textarea
            style={{
              ...INPUT,
              fontFamily: "monospace",
              fontSize: 12,
              minHeight: 140,
              resize: "vertical",
              lineHeight: 1.6,
              borderColor: jsonError ? "var(--error)" : "var(--input-border)",
            }}
            value={inputJson}
            onChange={(e) => {
              setInputJson(e.target.value);
              validateJson(e.target.value);
            }}
            spellCheck={false}
          />
        </div>

        {/* Required capabilities */}
        <div>
          <label style={LABEL_STYLE}>Required capabilities <span style={{ opacity: 0.5 }}>(optional — enables routing)</span></label>
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: 8,
              padding: "8px 10px",
              border: "1px solid var(--input-border)",
              borderRadius: 4,
              background: "var(--input-bg)",
              cursor: "text",
              minHeight: 44,
            }}
            onClick={() => capRef.current?.focus()}
          >
            {caps.map((c) => (
              <span
                key={c}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  fontSize: 10,
                  letterSpacing: "0.8px",
                  textTransform: "uppercase",
                  padding: "3px 10px",
                  border: "1px solid var(--ghost-border)",
                  borderRadius: 32,
                  color: "var(--spectral)",
                  background: "var(--ghost-bg)",
                }}
              >
                {c}
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); removeCap(c); }}
                  style={{ background: "none", border: "none", color: "var(--dim)", cursor: "pointer", fontSize: 12, lineHeight: 1, padding: 0 }}
                >
                  ×
                </button>
              </span>
            ))}
            <input
              ref={capRef}
              value={capInput}
              onChange={(e) => setCapInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === ",") { e.preventDefault(); addCap(capInput); }
                if (e.key === "Backspace" && !capInput && caps.length) removeCap(caps[caps.length - 1]);
              }}
              onBlur={() => { if (capInput.trim()) addCap(capInput); }}
              placeholder={caps.length === 0 ? "Type a capability and press Enter…" : ""}
              style={{
                background: "none",
                border: "none",
                color: "var(--spectral)",
                fontFamily: '"D-DIN", Arial, sans-serif',
                fontSize: 12,
                outline: "none",
                flex: 1,
                minWidth: 140,
                padding: "2px 4px",
              }}
            />
          </div>
          {caps.length > 0 && (
            <p style={{ fontSize: 10, color: "var(--muted)", marginTop: 6, letterSpacing: "1px", textTransform: "uppercase" }}>
              Broker will route to any agent with all {caps.length} {caps.length === 1 ? "capability" : "capabilities"}
            </p>
          )}
        </div>

        {/* Agent selector */}
        <div>
          <label style={LABEL_STYLE}>Assign to agent <span style={{ opacity: 0.5 }}>(optional — overrides routing)</span></label>
          <select
            style={{ ...INPUT, appearance: "none" as const, cursor: "pointer" }}
            value={agentId}
            onChange={(e) => setAgentId(e.target.value)}
          >
            <option value="">— auto-route —</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} ({a.capabilities.join(", ") || "no caps"})
              </option>
            ))}
          </select>
        </div>

        {/* Submit */}
        <div style={{ display: "flex", alignItems: "center", gap: 20, paddingTop: 4 }}>
          <button
            type="submit"
            className="btn-ghost"
            disabled={loading || !!jsonError}
            style={{ fontSize: 12, padding: "10px 28px" }}
          >
            {loading ? "Dispatching…" : "Dispatch Task"}
          </button>
          {error && (
            <p style={{ fontSize: 12, color: "var(--error)", letterSpacing: "0.3px" }}>{error}</p>
          )}
        </div>
      </form>

      {/* Result */}
      {result && (
        <div className="dispatched-box" style={{ marginTop: 40, padding: "24px 28px", borderRadius: 4 }}>
          <p className="label a2a-text" style={{ marginBottom: 12 }}>Dispatched</p>
          <p style={{ fontSize: 12, fontFamily: "monospace", color: "var(--dim)", marginBottom: 16, wordBreak: "break-all" }}>
            {result.trajectory_id}
          </p>
          <Link
            href={`/trajectories/${result.trajectory_id}`}
            className="btn-ghost"
            style={{ fontSize: 11 }}
          >
            View Trajectory →
          </Link>
        </div>
      )}
    </div>
  );
}
