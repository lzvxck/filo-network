"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { RegistryEntry } from "@/lib/types";

const BROKER = process.env.NEXT_PUBLIC_BROKER_URL ?? "http://localhost:8700";

type InstallState = "idle" | "installing" | "done" | "cli";

export default function MarketplacePage() {
  const [entries, setEntries] = useState<RegistryEntry[]>([]);
  const [search, setSearch] = useState("");
  const [tagFilter, setTagFilter] = useState("");
  const [installStatus, setInstallStatus] = useState<Record<string, InstallState>>({});

  useEffect(() => {
    const params = new URLSearchParams();
    if (tagFilter) params.set("tags", tagFilter);
    fetch(`${BROKER}/registry?${params}`)
      .then((r) => r.json())
      .then(setEntries)
      .catch(() => {});
  }, [tagFilter]);

  const filtered = entries.filter(
    (e) =>
      !search ||
      e.name.toLowerCase().includes(search.toLowerCase()) ||
      e.id.toLowerCase().includes(search.toLowerCase())
  );

  async function install(id: string) {
    setInstallStatus(prev => ({ ...prev, [id]: "installing" }));
    try {
      await api.installAgent(id);
      setInstallStatus(prev => ({ ...prev, [id]: "done" }));
    } catch {
      setInstallStatus(prev => ({ ...prev, [id]: "cli" }));
    }
  }

  return (
    <div style={{ padding: "48px 40px", maxWidth: 960, margin: "0 auto" }}>
      <div style={{ marginBottom: 40, display: "flex", alignItems: "flex-end", justifyContent: "space-between" }}>
        <div>
          <p className="label" style={{ marginBottom: 8 }}>Browse</p>
          <h1 style={{ fontSize: 32, fontWeight: 700, letterSpacing: "0.96px", textTransform: "uppercase", color: "var(--spectral)", lineHeight: 1 }}>
            Marketplace
          </h1>
        </div>
        <span className="label">{filtered.length} agents</span>
      </div>

      <div style={{ display: "flex", gap: 16, marginBottom: 40 }}>
        <input
          type="text"
          placeholder="SEARCH..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          style={{
            flex: 1,
            background: "var(--input-bg)",
            border: "1px solid var(--input-border)",
            padding: "10px 16px",
            fontSize: 11,
            letterSpacing: "1px",
            textTransform: "uppercase",
            color: "var(--spectral)",
            outline: "none",
            fontFamily: "inherit",
          }}
        />
        <input
          type="text"
          placeholder="TAG FILTER"
          value={tagFilter}
          onChange={(e) => setTagFilter(e.target.value)}
          style={{
            width: 180,
            background: "var(--input-bg)",
            border: "1px solid var(--input-border)",
            padding: "10px 16px",
            fontSize: 11,
            letterSpacing: "1px",
            textTransform: "uppercase",
            color: "var(--spectral)",
            outline: "none",
            fontFamily: "inherit",
          }}
        />
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 1, border: "1px solid var(--border)" }}>
        {filtered.map((entry) => (
          <EntryCard
            key={entry.id}
            entry={entry}
            status={installStatus[entry.id] ?? "idle"}
            onInstall={() => install(entry.id)}
          />
        ))}
      </div>
    </div>
  );
}

function EntryCard({
  entry,
  status,
  onInstall,
}: {
  entry: RegistryEntry;
  status: InstallState;
  onInstall: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);

  return (
    <div
      ref={ref}
      onMouseEnter={() => { if (ref.current) ref.current.style.background = "var(--ghost-bg)"; }}
      onMouseLeave={() => { if (ref.current) ref.current.style.background = "transparent"; }}
      style={{ padding: 24, borderBottom: "1px solid var(--border)", transition: "background 0.15s" }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 8 }}>
        <p style={{ fontSize: 13, fontWeight: 700, letterSpacing: "1.17px", textTransform: "uppercase", color: "var(--spectral)" }}>
          {entry.name}
        </p>
        <span className="label">v{entry.version}</span>
      </div>

      <p style={{ fontSize: 11, color: "var(--dim)", letterSpacing: "0.5px", marginBottom: 16, lineHeight: 1.6 }}>
        {entry.description || "—"}
      </p>

      <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 16 }}>
        {entry.tags.map((tag) => (
          <span
            key={tag}
            style={{
              fontSize: 9,
              letterSpacing: "1px",
              textTransform: "uppercase",
              border: "1px solid var(--border)",
              padding: "2px 8px",
              color: "var(--muted)",
            }}
          >
            {tag}
          </span>
        ))}
      </div>

      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
        <span className="label" style={{ fontSize: 9 }}>{entry.adapter_type.replace(/_/g, " ")}</span>
        <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 4 }}>
          <button
            className="btn-ghost"
            style={{ fontSize: 10, padding: "4px 14px" }}
            disabled={status === "installing" || status === "done"}
            onClick={onInstall}
          >
            {status === "installing" ? "..." : status === "done" ? "Installed" : "Install"}
          </button>
          {status === "cli" && (
            <p style={{ fontSize: 9, letterSpacing: "0.5px", color: "var(--muted)", fontFamily: "monospace", textTransform: "none" }}>
              filo agent install {entry.id}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
