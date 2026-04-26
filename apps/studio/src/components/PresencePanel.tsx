"use client";

import { useEffect, useState } from "react";

interface AgentPresence {
  agent_id: string;
  status: "online" | "busy" | "offline";
  active_trajectories: number;
  last_seen: string;
}

const STATUS_OPACITY: Record<AgentPresence["status"], number> = {
  online: 1,
  busy: 0.5,
  offline: 0.2,
};

export default function PresencePanel() {
  const [presences, setPresences] = useState<AgentPresence[]>([]);

  useEffect(() => {
    const BROKER = process.env.NEXT_PUBLIC_BROKER_URL ?? "http://localhost:8700";
    const load = () =>
      fetch(`${BROKER}/presence`)
        .then((r) => r.json())
        .then(setPresences)
        .catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);

  if (presences.length === 0) return null;

  return (
    <div style={{ borderTop: "1px solid var(--border-faint)", paddingTop: 12, marginTop: 12 }}>
      <p style={{ fontSize: 10, textTransform: "uppercase", letterSpacing: "1.5px", color: "var(--faint)", marginBottom: 8, padding: "0 8px" }}>
        Agents
      </p>
      <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
        {presences.map((p) => (
          <li
            key={p.agent_id}
            style={{ display: "flex", alignItems: "center", gap: 8, padding: "4px 8px" }}
          >
            <span
              style={{
                width: 6,
                height: 6,
                borderRadius: "50%",
                flexShrink: 0,
                background: "var(--spectral)",
                opacity: STATUS_OPACITY[p.status],
              }}
            />
            <span style={{ fontSize: 11, color: "var(--dim)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1, letterSpacing: "0.5px", textTransform: "uppercase" }}>
              {p.agent_id}
            </span>
            {p.active_trajectories > 0 && (
              <span style={{ fontSize: 10, color: "var(--faint)", letterSpacing: "1px" }}>{p.active_trajectories}</span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
