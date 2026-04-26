"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import type { Agent, AgentPresence, AgentStep, Channel, Trajectory } from "@/lib/types";

const BASE = process.env.NEXT_PUBLIC_BROKER_URL ?? "http://localhost:8700";
const WS_BASE = BASE.replace("https://", "wss://").replace("http://", "ws://");

// ── Helpers ───────────────────────────────────────────────────────────────

function agentInitial(id: string) {
  return id.replace(/^a2a:/, "").charAt(0).toUpperCase();
}

function agentShortName(id: string) {
  // "a2a:demo-summarizer:1.0" → "demo-summarizer"
  return id.replace(/^a2a:/, "").replace(/:\d+\.\d+$/, "");
}

const PRESENCE_OPACITY: Record<string, number> = { online: 1, busy: 0.5, offline: 0.2 };

function presenceDotColor(agentId: string, presences: AgentPresence[]): string {
  const p = presences.find(x => x.agent_id === agentId);
  const opacity = PRESENCE_OPACITY[p?.status ?? "offline"] ?? 0.2;
  return `rgba(240,240,250,${opacity})`;
}

function statusColor(s: string) {
  if (s === "running") return "#1db86a";
  if (s === "failed") return "var(--error)";
  return "var(--muted)";
}

function Dot({ color }: { color: string }) {
  return <span style={{ width: 6, height: 6, borderRadius: 2, background: color, display: "inline-block", flexShrink: 0 }} />;
}

// Parse @mention from message text → agent id
function parseMention(text: string, agents: Agent[]): string | null {
  const match = text.match(/@([\w][\w\-.:]*)/);
  if (!match) return null;
  const mention = match[1].toLowerCase();
  return agents.find(a =>
    a.id.toLowerCase().includes(mention) ||
    a.name.toLowerCase().includes(mention)
  )?.id ?? null;
}

// Highlight @mentions in rendered text
function renderText(text: string) {
  const parts = text.split(/(@[\w][\w\-.:]*)/g);
  return parts.map((part, i) =>
    part.startsWith("@")
      ? <span key={i} style={{ color: "var(--spectral)", fontWeight: 700 }}>{part}</span>
      : part
  );
}

// Tool call label: "Edit › path" or "Bash › command"
function toolLabel(step: AgentStep): string {
  const p = step.payload;
  const name = String(p.tool_name ?? "tool");
  const args = p.arguments as Record<string, unknown> ?? {};
  const detail =
    args.path ?? args.command ?? args.file ?? args.query ??
    JSON.stringify(args).slice(0, 60);
  return `${name} › ${String(detail)}`;
}

// Group steps into conversation turns:
// each assistant MESSAGE anchors a turn; tool calls / observations / rationale
// that follow are nested under it.  User messages and errors are standalone.
type Turn =
  | { kind: "user"; step: AgentStep }
  | { kind: "agent"; message: AgentStep; actions: AgentStep[] }
  | { kind: "error"; step: AgentStep };

function groupSteps(steps: AgentStep[]): Turn[] {
  const turns: Turn[] = [];
  let current: Extract<Turn, { kind: "agent" }> | null = null;

  for (const step of steps) {
    // Skip evaluator noise entirely
    if (step.agent_id === "evaluator") continue;

    const kind = step.payload.kind;
    const role = step.payload.role;

    if (kind === "message" && (role === "user" || role === "system")) {
      if (current) { turns.push(current); current = null; }
      turns.push({ kind: "user", step });
      continue;
    }

    if (kind === "error") {
      if (current) { turns.push(current); current = null; }
      turns.push({ kind: "error", step });
      continue;
    }

    if (kind === "message") {
      // assistant / agent message → starts a new agent turn
      if (current) turns.push(current);
      current = { kind: "agent", message: step, actions: [] };
      continue;
    }

    // tool_call, observation, rationale → attach to current agent turn or skip
    if (current) {
      current.actions.push(step);
    }
  }

  if (current) turns.push(current);
  return turns;
}

// ── Turn renderers ────────────────────────────────────────────────────────

function UserBubble({ step }: { step: AgentStep }) {
  const text = String(step.payload.text ?? "");
  return (
    <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 20 }}>
      <div style={{
        maxWidth: "65%",
        background: "var(--ghost-bg)",
        border: "1px solid var(--ghost-border)",
        borderRadius: 4,
        padding: "10px 16px",
        fontSize: 13,
        color: "var(--spectral)",
        lineHeight: 1.6,
      }}>
        {renderText(text)}
      </div>
    </div>
  );
}

function AgentBubble({ turn }: { turn: Extract<Turn, { kind: "agent" }> }) {
  const { message, actions } = turn;
  const text = String(message.payload.text ?? "");
  const [expanded, setExpanded] = useState(false);

  const toolActions = actions.filter(s => s.payload.kind === "tool_call");
  const observations = actions.filter(s => s.payload.kind === "observation");
  const rationale = actions.find(s => s.payload.kind === "rationale");

  return (
    <div style={{ display: "flex", alignItems: "flex-start", gap: 10, marginBottom: 22 }}>
      {/* Avatar — 4px sharp per design system */}
      <div style={{
        width: 28, height: 28, borderRadius: 4,
        background: "var(--ghost-bg)",
        border: "1px solid var(--ghost-border)",
        display: "flex", alignItems: "center", justifyContent: "center",
        fontSize: 11, fontWeight: 700, flexShrink: 0, color: "var(--spectral)",
        letterSpacing: "1px", textTransform: "uppercase",
      }}>
        {agentInitial(message.agent_id)}
      </div>

      <div style={{ flex: 1, minWidth: 0 }}>
        {/* Header */}
        <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
          <span style={{ fontSize: 13, fontWeight: 700, letterSpacing: "0.3px", color: "var(--spectral)" }}>
            {agentShortName(message.agent_id)}
          </span>
          <span className="label" style={{ color: "var(--dim)" }}>agent</span>
          <span className="label" style={{ color: "var(--muted)" }}>
            {new Date(message.timestamp).toLocaleTimeString()}
          </span>
        </div>

        {/* Rationale (collapsed by default) */}
        {rationale && (
          <p style={{ fontSize: 11, fontStyle: "italic", color: "var(--muted)", marginBottom: 6, lineHeight: 1.5 }}>
            {String(rationale.payload.text ?? "").slice(0, 200)}
          </p>
        )}

        {/* Message body */}
        <div style={{ fontSize: 13, color: "var(--spectral)", lineHeight: 1.7, whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
          {renderText(text)}
        </div>

        {/* Tool actions */}
        {toolActions.length > 0 && (
          <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 4 }}>
            {toolActions.map((action, i) => {
              const obs = observations[i];
              return (
                <div key={action.id}>
                  <div style={{
                    display: "inline-flex", alignItems: "center", gap: 6,
                    background: "var(--input-bg)",
                    border: "1px solid var(--border)",
                    borderRadius: 4, padding: "3px 10px",
                    fontSize: 11, fontFamily: "monospace",
                    color: "var(--dim)", letterSpacing: 0,
                    cursor: "pointer",
                  }}
                    onClick={() => setExpanded(e => !e)}
                  >
                    {toolLabel(action)}
                  </div>
                  {expanded && obs && (
                    <div style={{ marginTop: 2, paddingLeft: 4, fontSize: 11, fontFamily: "monospace", color: "var(--muted)", wordBreak: "break-all" }}>
                      ↳ {String(JSON.stringify(obs.payload.output ?? "")).slice(0, 200)}
                    </div>
                  )}
                </div>
              );
            })}
            {toolActions.length > 0 && (
              <button
                onClick={() => setExpanded(e => !e)}
                style={{ background: "none", border: "none", color: "var(--muted)", fontSize: 10, letterSpacing: "0.5px", textTransform: "uppercase", cursor: "pointer", textAlign: "left", padding: 0, marginTop: 2 }}
              >
                {expanded ? "▲ hide results" : "▼ show results"}
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function ErrorBubble({ step }: { step: AgentStep }) {
  return (
    <div style={{ marginBottom: 12, padding: "8px 14px", border: "1px solid rgba(224,60,60,0.3)", borderRadius: 4 }}>
      <span style={{ fontSize: 12, color: "var(--error)" }}>
        Error: {String((step.payload as Record<string, unknown>).message ?? JSON.stringify(step.payload))}
      </span>
    </div>
  );
}

// ── ChatWorkspace ─────────────────────────────────────────────────────────

export default function ChatWorkspace({
  initialThreads,
  initialAgents,
  initialChannels,
}: {
  initialThreads: Trajectory[];
  initialAgents: Agent[];
  initialChannels: Channel[];
}) {
  const [threads, setThreads] = useState<Trajectory[]>(initialThreads);
  const [agents, setAgents] = useState<Agent[]>(initialAgents);
  const [channels, setChannels] = useState<Channel[]>(initialChannels);
  const [presences, setPresences] = useState<AgentPresence[]>([]);
  const [selectedChannelId, setSelectedChannelId] = useState<string | null>(
    initialChannels[0]?.id ?? null
  );
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [dmAgentId, setDmAgentId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Record<string, AgentStep[]>>({});
  const [threadTitles, setThreadTitles] = useState<Record<string, string>>({});
  const [loadedIds, setLoadedIds] = useState<Set<string>>(new Set());
  const [input, setInput] = useState("");
  const [agentId, setAgentId] = useState(initialAgents[0]?.id ?? "");
  const [sending, setSending] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  // Derive mention highlight and target from current input
  const mentionedAgent = parseMention(input, agents);

  const loadThread = useCallback(async (id: string) => {
    if (loadedIds.has(id)) return;
    setLoadedIds(prev => new Set(prev).add(id));
    try {
      const res = await fetch(`${BASE}/trajectories/${id}`, { cache: "no-store" });
      const data = await res.json();
      const steps: AgentStep[] = data.steps ?? [];
      const traj = data.trajectory ?? {};

      // Reconstruct user message from task input
      if (traj.task_id) {
        try {
          const taskRes = await fetch(`${BASE}/tasks/${traj.task_id}`, { cache: "no-store" });
          const task = await taskRes.json();
          const userText: string = task?.input?.message ?? task?.input?.text ?? task?.name ?? "";
          if (userText) {
            const userStep: AgentStep = {
              id: `synthetic-user-${id}`,
              trajectory_id: id,
              parent_step_id: null,
              agent_id: "you",
              step_type: "message",
              timestamp: traj.created_at ?? new Date().toISOString(),
              payload: { kind: "message", role: "user", text: userText },
              cost_usd: 0, latency_ms: 0, model: null,
              tool_input_hash: null, tool_response_hash: null,
            };
            setMessages(prev => ({ ...prev, [id]: [userStep, ...steps] }));
            setThreadTitles(prev => prev[id] ? prev : { ...prev, [id]: userText.slice(0, 48) });
            return;
          }
        } catch { /* ignore */ }
      }

      setMessages(prev => ({ ...prev, [id]: steps }));
    } catch { /* ignore */ }
  }, [loadedIds]);

  useEffect(() => {
    if (selectedId) loadThread(selectedId);
  }, [selectedId]); // eslint-disable-line react-hooks/exhaustive-deps

  // WebSocket for live step updates
  useEffect(() => {
    const ws = new WebSocket(`${WS_BASE}/ws/studio`);
    ws.onmessage = (e) => {
      try {
        const msg = JSON.parse(e.data);
        if (msg.type === "step.observed") {
          const step: AgentStep = msg.step;
          const tid: string = step.trajectory_id;
          setMessages(prev => ({ ...prev, [tid]: [...(prev[tid] ?? []), step] }));
          setThreads(prev => {
            if (prev.find(t => t.id === tid)) return prev;
            const stub: Trajectory = {
              id: tid, network_id: "", task_id: null,
              status: "running", created_at: new Date().toISOString(),
              completed_at: null, metadata: {}, evaluation: null,
              workspace_id: null, channel_id: null,
            };
            return [stub, ...prev];
          });
        } else if (msg.type === "trajectory.complete") {
          const tid: string = msg.trajectory_id;
          setThreads(prev => prev.map(t => t.id === tid ? { ...t, status: "completed" } : t));
        }
      } catch { /* ignore */ }
    };
    return () => ws.close();
  }, []);

  // Auto-scroll on new messages
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [selectedId, messages]);

  // Refresh agent list so newly connected agents appear
  useEffect(() => {
    const iv = setInterval(async () => {
      try {
        const res = await fetch(`${BASE}/agents`, { cache: "no-store" });
        const data: Agent[] = await res.json();
        setAgents(data);
        if (!agentId && data.length > 0) setAgentId(data[0].id);
      } catch { /* ignore */ }
    }, 5000);
    return () => clearInterval(iv);
  }, [agentId]);

  // Presence polling — updates agent status dots every 5s
  useEffect(() => {
    const load = () =>
      fetch(`${BASE}/presence`, { cache: "no-store" })
        .then(r => r.json())
        .then(setPresences)
        .catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);

  // Polling fallback for running threads — WebSocket broadcasts may be dropped
  useEffect(() => {
    if (!selectedId) return;
    const isRunning = threads.find(t => t.id === selectedId)?.status === "running";
    if (!isRunning) return;
    const iv = setInterval(async () => {
      try {
        const res = await fetch(`${BASE}/trajectories/${selectedId}`, { cache: "no-store" });
        const data = await res.json();
        const steps: AgentStep[] = data.steps ?? [];
        setMessages(prev => {
          const existing = prev[selectedId] ?? [];
          const existingIds = new Set(existing.map(s => s.id));
          const newSteps = steps.filter(s => !existingIds.has(s.id));
          if (newSteps.length === 0) return prev;
          return { ...prev, [selectedId]: [...existing, ...newSteps] };
        });
        if (data.trajectory?.status && data.trajectory.status !== "running") {
          setThreads(prev => prev.map(t =>
            t.id === selectedId ? { ...t, status: data.trajectory.status } : t
          ));
        }
      } catch { /* ignore */ }
    }, 2000);
    return () => clearInterval(iv);
  }, [selectedId, threads]);

  const send = async () => {
    if (!input.trim() || sending) return;
    const text = input.trim();
    const targetAgent = mentionedAgent ?? agentId;
    if (!targetAgent) return;
    setSending(true);
    setInput("");
    try {
      const title = text.replace(/@[\w][\w\-.:]*/g, "").trim().slice(0, 48) || text.slice(0, 48);
      let tid: string;

      if (dmAgentId) {
        // DM path — POST /agents/{id}/dm
        const data = await api.dm(dmAgentId, text, "user");
        tid = data.trajectory_id;
      } else {
        // Generic task dispatch
        const task = {
          name: title,
          input_schema: { type: "object", properties: { message: { type: "string" } } },
          output_schema: { type: "object" },
          input: { message: text },
          assigned_agent_id: targetAgent,
          required_capabilities: [],
          success_criteria: ["Respond to the user's message in a helpful and relevant way."],
          channel_id: selectedChannelId ?? undefined,
        };
        const res = await fetch(`${BASE}/tasks`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(task),
          cache: "no-store",
        });
        const data = await res.json();
        tid = data.trajectory_id;
      }

      // Seed user message locally
      const userStep: AgentStep = {
        id: `synthetic-user-${tid}`,
        trajectory_id: tid,
        parent_step_id: null,
        agent_id: "you",
        step_type: "message",
        timestamp: new Date().toISOString(),
        payload: { kind: "message", role: "user", text },
        cost_usd: 0, latency_ms: 0, model: null,
        tool_input_hash: null, tool_response_hash: null,
      };
      setMessages(prev => ({ ...prev, [tid]: [userStep] }));
      setThreadTitles(prev => ({ ...prev, [tid]: title }));
      setLoadedIds(prev => new Set(prev).add(tid));
      setThreads(prev => {
        const stub: Trajectory = {
          id: tid, network_id: "", task_id: null,
          status: "running", created_at: new Date().toISOString(),
          completed_at: null, metadata: {}, evaluation: null,
          workspace_id: null, channel_id: selectedChannelId,
        };
        return [stub, ...prev.filter(t => t.id !== tid)];
      });
      setSelectedId(tid);
    } catch { /* ignore */ }
    setSending(false);
  };

  const visibleThreads = selectedChannelId
    ? threads.filter(t => t.channel_id === selectedChannelId)
    : threads;

  const currentSteps = selectedId ? (messages[selectedId] ?? []) : [];
  const turns = groupSteps(currentSteps);
  const selectedThread = threads.find(t => t.id === selectedId);
  const selectedTitle = selectedId ? (threadTitles[selectedId] ?? selectedId.slice(0, 8) + "…") : null;
  const selectedChannel = channels.find(c => c.id === selectedChannelId);

  return (
    <div style={{ display: "flex", height: "calc(100vh - 52px)", overflow: "hidden", background: "var(--bg)" }}>

      {/* ── Left sidebar ──────────────────────────────────────────────── */}
      <div style={{
        width: 224, flexShrink: 0,
        borderRight: "1px solid var(--border)",
        display: "flex", flexDirection: "column",
        overflow: "hidden", background: "var(--bg)",
      }}>
        {/* Workspace header */}
        <div style={{ padding: "18px 16px 14px", borderBottom: "1px solid var(--border)" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <div style={{
              width: 28, height: 28, borderRadius: 4,
              background: "var(--ghost-bg)", border: "1px solid var(--ghost-border)",
              display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 12, fontWeight: 700, color: "var(--spectral)",
            }}>F</div>
            <div>
              <p style={{ fontSize: 13, fontWeight: 700, letterSpacing: "0.5px", color: "var(--spectral)" }}>Filo</p>
              <p className="label" style={{ marginTop: 1 }}>{agents.length} agent{agents.length !== 1 ? "s" : ""} online</p>
            </div>
          </div>
        </div>

        {/* Channels */}
        <div style={{ padding: "12px 0 8px", borderBottom: "1px solid var(--border-faint)" }}>
          <p className="label" style={{ padding: "0 16px 8px" }}>Channels</p>
          {channels.map(ch => {
            const isActive = selectedChannelId === ch.id;
            const chThreadCount = threads.filter(t => t.channel_id === ch.id).length;
            return (
              <div
                key={ch.id}
                onClick={() => { setSelectedChannelId(ch.id); setSelectedId(null); }}
                style={{
                  display: "flex", alignItems: "center", justifyContent: "space-between",
                  padding: "5px 16px", cursor: "pointer",
                  background: isActive ? "var(--ghost-bg)" : "transparent",
                  transition: "background 0.1s",
                }}
              >
                <span style={{
                  fontSize: 12, color: isActive ? "var(--spectral)" : "var(--dim)",
                  fontWeight: isActive ? 700 : 400,
                }}>
                  # {ch.name}
                </span>
                {chThreadCount > 0 && (
                  <span style={{ fontSize: 10, color: "var(--muted)", letterSpacing: "0.5px" }}>
                    {chThreadCount}
                  </span>
                )}
              </div>
            );
          })}
        </div>

        {/* Agents */}
        <div style={{ padding: "12px 0 8px", borderBottom: "1px solid var(--border-faint)" }}>
          <p className="label" style={{ padding: "0 16px 8px" }}>Agents</p>
          {agents.length === 0 ? (
            <p className="label" style={{ padding: "0 16px", color: "var(--muted)" }}>None online</p>
          ) : agents.map(a => {
            const isDm = dmAgentId === a.id;
            return (
              <div
                key={a.id}
                onClick={() => { setAgentId(a.id); setDmAgentId(a.id); }}
                style={{
                  display: "flex", alignItems: "center", gap: 8,
                  padding: "5px 16px", cursor: "pointer",
                  background: isDm ? "var(--ghost-bg)" : "transparent",
                  borderLeft: isDm ? "2px solid var(--spectral)" : "2px solid transparent",
                  transition: "background 0.1s",
                }}
              >
                <Dot color={presenceDotColor(a.id, presences)} />
                <div style={{ minWidth: 0, flex: 1 }}>
                  <p style={{ fontSize: 12, color: "var(--spectral)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {agentShortName(a.id)}
                  </p>
                  <p className="label" style={{ color: "var(--muted)" }}>{a.adapter_type}</p>
                </div>
              </div>
            );
          })}
        </div>

        {/* Threads */}
        <div style={{ flex: 1, overflowY: "auto" }}>
          <p className="label" style={{ padding: "12px 16px 8px" }}>
            {selectedChannel ? `# ${selectedChannel.name}` : "All Threads"}
          </p>
          {visibleThreads.length === 0 && (
            <p className="label" style={{ padding: "0 16px", color: "var(--muted)" }}>No threads yet</p>
          )}
          {visibleThreads.map(t => {
            const title = threadTitles[t.id] ?? t.id.slice(0, 12) + "…";
            const isSelected = selectedId === t.id;
            return (
              <div
                key={t.id}
                onClick={() => { setSelectedId(t.id); loadThread(t.id); }}
                style={{
                  padding: "8px 16px", cursor: "pointer",
                  background: isSelected ? "var(--ghost-bg)" : "transparent",
                  borderLeft: isSelected ? "2px solid var(--spectral)" : "2px solid transparent",
                  transition: "background 0.1s",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 2 }}>
                  <Dot color={statusColor(t.status)} />
                  <span style={{
                    fontSize: 12, color: "var(--spectral)",
                    overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
                    fontWeight: isSelected ? 700 : 400,
                  }}>
                    {title}
                  </span>
                </div>
                <p className="label" style={{ color: "var(--muted)", paddingLeft: 13 }}>
                  {t.status} · {new Date(t.created_at).toLocaleTimeString()}
                </p>
              </div>
            );
          })}
        </div>
      </div>

      {/* ── Center ────────────────────────────────────────────────────── */}
      <div style={{ flex: 1, display: "flex", flexDirection: "column", overflow: "hidden" }}>

        {/* Thread header */}
        <div style={{
          padding: "14px 28px",
          borderBottom: "1px solid var(--border)",
          display: "flex", alignItems: "center", justifyContent: "space-between",
          flexShrink: 0, minHeight: 56,
        }}>
          {selectedThread && selectedTitle ? (
            <>
              <div>
                <p style={{ fontSize: 14, fontWeight: 700, color: "var(--spectral)" }}>
                  {selectedTitle}
                </p>
                <p className="label" style={{ marginTop: 2 }}>
                  <span style={{ color: statusColor(selectedThread.status) }}>{selectedThread.status}</span>
                  {selectedChannel ? ` · # ${selectedChannel.name}` : ""}
                  {agentId ? ` · ${agentShortName(agentId)}` : ""}
                </p>
              </div>
              <Link
                href={`/trajectories/${selectedId}`}
                style={{
                  fontSize: 10, letterSpacing: "1px", textTransform: "uppercase",
                  color: "var(--dim)", border: "1px solid var(--border)",
                  padding: "4px 12px", borderRadius: 4,
                }}
              >
                Detail →
              </Link>
            </>
          ) : (
            <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
              {dmAgentId ? (
                <>
                  <p className="label">DM → {agentShortName(dmAgentId)}</p>
                  <button
                    onClick={() => setDmAgentId(null)}
                    style={{ background: "none", border: "none", color: "var(--muted)", fontSize: 14, cursor: "pointer", padding: 0, lineHeight: 1 }}
                    title="Clear DM mode"
                  >×</button>
                </>
              ) : (
                <p className="label" style={{ color: "var(--muted)" }}>
                  Select a thread or start a conversation below
                </p>
              )}
            </div>
          )}
        </div>

        {/* Messages */}
        <div style={{ flex: 1, overflowY: "auto", padding: "28px 28px 8px" }}>
          {turns.length === 0 && (
            <div style={{ textAlign: "center", paddingTop: 80 }}>
              <p className="label" style={{ color: "var(--muted)" }}>
                {selectedId ? "Waiting for messages…" : "Send a message to start a thread"}
              </p>
            </div>
          )}
          {turns.map((turn, i) => {
            if (turn.kind === "user") return <UserBubble key={turn.step.id} step={turn.step} />;
            if (turn.kind === "agent") return <AgentBubble key={turn.message.id} turn={turn} />;
            if (turn.kind === "error") return <ErrorBubble key={turn.step.id} step={turn.step} />;
          })}
          <div ref={bottomRef} />
        </div>

        {/* Input */}
        <div style={{
          padding: "14px 28px 20px",
          borderTop: "1px solid var(--border)",
          flexShrink: 0,
        }}>
          {/* @mention hint */}
          {mentionedAgent && (
            <p className="label" style={{ marginBottom: 6, color: "var(--spectral)" }}>
              → routing to {agentShortName(mentionedAgent)}
            </p>
          )}
          <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
            {/* Agent selector (hidden when @mention overrides) */}
            {!mentionedAgent && (
              <select
                value={agentId}
                onChange={e => setAgentId(e.target.value)}
                style={{
                  background: "var(--input-bg)",
                  border: "1px solid var(--input-border)",
                  color: "var(--spectral)",
                  fontSize: 11, letterSpacing: "0.5px", textTransform: "uppercase",
                  padding: "9px 10px", borderRadius: 4, cursor: "pointer",
                  flexShrink: 0, fontFamily: "inherit", outline: "none",
                }}
              >
                {agents.length === 0 && <option value="">No agents</option>}
                {agents.map(a => (
                  <option key={a.id} value={a.id}>{agentShortName(a.id)}</option>
                ))}
              </select>
            )}

            <input
              type="text"
              value={input}
              onChange={e => setInput(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
              placeholder="Message agents… (use @ to mention)"
              disabled={agents.length === 0 || sending}
              style={{
                flex: 1,
                background: "var(--input-bg)",
                border: "1px solid var(--input-border)",
                color: "var(--spectral)",
                fontSize: 13,
                padding: "10px 16px",
                borderRadius: 4, outline: "none",
                fontFamily: "inherit",
              }}
            />

            <button
              onClick={send}
              disabled={!input.trim() || sending || agents.length === 0}
              className="btn-ghost"
            >
              {sending ? "…" : "Send"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
