import { api } from "@/lib/api";
import type { Agent } from "@/lib/types";
import A2ARegister from "./A2ARegister";

function adapterLabel(type: string) {
  if (type === "a2a") return <span className="a2a-text" style={{ fontSize: 10, letterSpacing: "1px", textTransform: "uppercase" }}>{type.replace(/_/g, " ")}</span>;
  if (type === "python_callable") return <span style={{ fontSize: 10, letterSpacing: "1px", textTransform: "uppercase", color: "var(--dim)" }}>python callable</span>;
  if (type === "claude_code") return <span style={{ fontSize: 10, letterSpacing: "1px", textTransform: "uppercase", color: "var(--spectral)" }}>claude code</span>;
  return <span style={{ fontSize: 10, letterSpacing: "1px", textTransform: "uppercase", color: "var(--muted)" }}>{type.replace(/_/g, " ")}</span>;
}

function AgentRow({ a }: { a: Agent }) {
  const isA2A = a.adapter_type === "a2a";
  const url = isA2A ? (a.metadata?.url as string | undefined) : undefined;
  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "1fr 160px 1fr",
        gap: 24,
        padding: "20px 0",
        borderBottom: "1px solid var(--border-faint)",
        alignItems: "center",
      }}
    >
      <div>
        <p style={{ fontSize: 13, fontWeight: 700, letterSpacing: "1.17px", textTransform: "uppercase", color: "var(--spectral)", marginBottom: 4 }}>
          {a.name}
        </p>
        <p style={{ fontSize: 10, color: "var(--muted)", letterSpacing: "0.5px", textTransform: "uppercase" }}>{a.id}</p>
        {url && (
          <p style={{ fontSize: 10, color: "var(--faint)", marginTop: 4, letterSpacing: "1px", textTransform: "uppercase" }}>{url}</p>
        )}
      </div>

      {adapterLabel(a.adapter_type)}

      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        {a.capabilities.length === 0 ? (
          <span style={{ fontSize: 10, color: "var(--faint)", letterSpacing: "1px", textTransform: "uppercase" }}>no capabilities</span>
        ) : (
          a.capabilities.map((c) => (
            isA2A ? (
              <span
                key={c}
                className="a2a-border-pill"
                style={{
                  fontSize: 10,
                  letterSpacing: "1px",
                  textTransform: "uppercase",
                  padding: "3px 10px",
                  border: "1px solid",
                  borderRadius: 32,
                }}
              >
                {c}
              </span>
            ) : (
              <span
                key={c}
                style={{
                  fontSize: 10,
                  letterSpacing: "1px",
                  textTransform: "uppercase",
                  padding: "3px 10px",
                  border: "1px solid var(--dim2)",
                  borderRadius: 32,
                  color: "var(--dim)",
                }}
              >
                {c}
              </span>
            )
          ))
        )}
      </div>
    </div>
  );
}

export default async function AgentsPage() {
  let allAgents: Agent[] = [];
  let a2aAgents: Agent[] = [];

  try {
    [allAgents, a2aAgents] = await Promise.all([api.agents(), api.a2aAgents()]);
  } catch {
    // broker offline
  }

  const a2aIds = new Set(a2aAgents.map((a) => a.id));
  const wsAgents = allAgents.filter((a) => !a2aIds.has(a.id));

  return (
    <div style={{ padding: "48px 40px", maxWidth: 960, margin: "0 auto" }}>

      {/* Header */}
      <div style={{ marginBottom: 48, display: "flex", alignItems: "flex-end", justifyContent: "space-between" }}>
        <div>
          <p className="label" style={{ marginBottom: 8 }}>Connected</p>
          <h1 style={{ fontSize: 32, fontWeight: 700, letterSpacing: "0.96px", textTransform: "uppercase", color: "var(--spectral)", lineHeight: 1 }}>
            Agents
          </h1>
        </div>
        <span className="label">{allAgents.length} total</span>
      </div>

      {/* WebSocket agents */}
      <div style={{ marginBottom: 56 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 16, marginBottom: 4 }}>
          <p className="label">WebSocket</p>
          <span style={{ fontSize: 10, color: "var(--faint)", letterSpacing: "1px", textTransform: "uppercase" }}>{wsAgents.length} connected</span>
        </div>
        <div style={{ borderTop: "1px solid var(--border)" }}>
          {wsAgents.length === 0 ? (
            <p className="label" style={{ fontSize: 12, paddingTop: 24, paddingBottom: 24 }}>
              No WebSocket agents connected. Run <code style={{ fontFamily: "monospace", fontSize: 10, color: "var(--dim)", textTransform: "none" }}>python agent_demo.py</code> to connect demo agents.
            </p>
          ) : (
            wsAgents.map((a) => <AgentRow key={a.id} a={a} />)
          )}
        </div>
      </div>

      {/* A2A agents */}
      <div style={{ marginBottom: 56 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 16, marginBottom: 4 }}>
          <p className="label a2a-text-dim">A2A — External</p>
          <span style={{ fontSize: 10, color: "var(--faint)", letterSpacing: "1px", textTransform: "uppercase" }}>{a2aAgents.length} registered</span>
        </div>
        <div className="a2a-section-line" style={{ borderTop: "1px solid", marginBottom: 24 }}>
          {a2aAgents.length === 0 ? (
            <p className="label" style={{ fontSize: 12, paddingTop: 24, paddingBottom: 8 }}>
              No A2A agents registered yet.
            </p>
          ) : (
            a2aAgents.map((a) => <AgentRow key={a.id} a={a} />)
          )}
        </div>

        {/* Register form — client island */}
        <A2ARegister />
      </div>

      {/* Column headers */}
      {allAgents.length > 0 && (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "1fr 160px 1fr",
            gap: 24,
            padding: "8px 0",
            borderTop: "1px solid var(--border-faint)",
          }}
        >
          {["Agent", "Adapter", "Capabilities"].map((h) => (
            <span key={h} className="label">{h}</span>
          ))}
        </div>
      )}
    </div>
  );
}
