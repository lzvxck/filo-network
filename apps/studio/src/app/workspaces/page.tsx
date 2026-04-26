"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import type { Workspace } from "@/lib/types";

const BASE = process.env.NEXT_PUBLIC_BROKER_URL ?? "http://localhost:8700";

export default function WorkspacesPage() {
  const router = useRouter();
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [active, setActive] = useState<string>("");
  const [apiKey, setApiKey] = useState("");
  const [saved, setSaved] = useState(false);
  const [newSlug, setNewSlug] = useState("");
  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState(false);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    fetch(`${BASE}/workspaces`, { cache: "no-store" })
      .then(r => r.json())
      .then(setWorkspaces)
      .catch(() => {});
    setActive(localStorage.getItem("filo_workspace") ?? "");
    setApiKey(localStorage.getItem("filo_api_key") ?? "");
  }, []);

  function useWorkspace(slug: string) {
    localStorage.setItem("filo_workspace", slug);
    setActive(slug);
    router.push("/chat");
  }

  function saveKey() {
    localStorage.setItem("filo_api_key", apiKey);
    setSaved(true);
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => setSaved(false), 2000);
  }

  async function createWorkspace() {
    if (!newSlug.trim()) return;
    setCreating(true);
    try {
      const res = await fetch(`${BASE}/workspaces`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ slug: newSlug.trim(), name: newName.trim() || newSlug.trim() }),
      });
      const ws: Workspace = await res.json();
      setWorkspaces(prev => [...prev, ws]);
      setNewSlug("");
      setNewName("");
    } catch { /* ignore */ }
    setCreating(false);
  }

  return (
    <div style={{ padding: "48px 40px", maxWidth: 720, margin: "0 auto" }}>

      {/* Header */}
      <div style={{ marginBottom: 48 }}>
        <p className="label" style={{ marginBottom: 8 }}>Config</p>
        <h1 style={{ fontSize: 32, fontWeight: 700, letterSpacing: "0.96px", textTransform: "uppercase", color: "var(--spectral)", lineHeight: 1 }}>
          Workspaces
        </h1>
      </div>

      {/* Workspace list */}
      <div style={{ borderTop: "1px solid var(--border)", marginBottom: 48 }}>
        {workspaces.length === 0 && (
          <p className="label" style={{ padding: "24px 0", color: "var(--muted)" }}>
            No workspaces — broker offline or none created yet.
          </p>
        )}
        {workspaces.map(ws => {
          const isActive = active === ws.slug;
          return (
            <div
              key={ws.id}
              style={{
                display: "grid",
                gridTemplateColumns: "140px 1fr auto",
                alignItems: "center",
                gap: 24,
                padding: "18px 0",
                borderBottom: "1px solid var(--border)",
                borderLeft: isActive ? "2px solid var(--spectral)" : "2px solid transparent",
                paddingLeft: isActive ? 14 : 0,
                transition: "border-color 0.15s",
              }}
            >
              <span style={{ fontSize: 11, letterSpacing: "1px", textTransform: "uppercase", color: "var(--dim)", fontWeight: isActive ? 700 : 400 }}>
                {ws.slug}
              </span>
              <span style={{ fontSize: 13, fontWeight: 700, letterSpacing: "1.17px", textTransform: "uppercase", color: isActive ? "var(--spectral)" : "var(--dim)" }}>
                {ws.name}
              </span>
              <button
                className="btn-ghost"
                style={{ fontSize: 10, padding: "4px 14px" }}
                onClick={() => useWorkspace(ws.slug)}
              >
                {isActive ? "Active" : "Use →"}
              </button>
            </div>
          );
        })}
      </div>

      {/* Create workspace */}
      <div style={{ marginBottom: 56 }}>
        <p className="label" style={{ marginBottom: 16 }}>Create Workspace</p>
        <div style={{ display: "flex", gap: 12, alignItems: "flex-end" }}>
          <div style={{ flex: 1 }}>
            <p className="label" style={{ marginBottom: 6, color: "var(--muted)" }}>Slug</p>
            <input
              type="text"
              value={newSlug}
              onChange={e => setNewSlug(e.target.value)}
              placeholder="MY-TEAM"
              style={{
                width: "100%",
                background: "var(--input-bg)",
                border: "1px solid var(--input-border)",
                color: "var(--spectral)",
                fontSize: 11,
                letterSpacing: "1px",
                textTransform: "uppercase",
                padding: "10px 14px",
                outline: "none",
                fontFamily: "inherit",
                boxSizing: "border-box",
              }}
            />
          </div>
          <div style={{ flex: 1 }}>
            <p className="label" style={{ marginBottom: 6, color: "var(--muted)" }}>Display Name</p>
            <input
              type="text"
              value={newName}
              onChange={e => setNewName(e.target.value)}
              placeholder="MY TEAM"
              style={{
                width: "100%",
                background: "var(--input-bg)",
                border: "1px solid var(--input-border)",
                color: "var(--spectral)",
                fontSize: 11,
                letterSpacing: "1px",
                textTransform: "uppercase",
                padding: "10px 14px",
                outline: "none",
                fontFamily: "inherit",
                boxSizing: "border-box",
              }}
            />
          </div>
          <button
            className="btn-ghost"
            onClick={createWorkspace}
            disabled={!newSlug.trim() || creating}
          >
            {creating ? "..." : "Create"}
          </button>
        </div>
      </div>

      {/* API key */}
      <div>
        <p className="label" style={{ marginBottom: 16 }}>API Key</p>
        <p style={{ fontSize: 11, color: "var(--muted)", letterSpacing: "0.5px", textTransform: "uppercase", marginBottom: 16, lineHeight: 1.7 }}>
          Stored in localStorage. Sent as Authorization: Bearer on all requests.
        </p>
        <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
          <input
            type="text"
            value={apiKey}
            onChange={e => setApiKey(e.target.value)}
            placeholder="FILO_SK_..."
            style={{
              flex: 1,
              background: "var(--input-bg)",
              border: "1px solid var(--input-border)",
              color: "var(--spectral)",
              fontSize: 11,
              letterSpacing: "1px",
              textTransform: "uppercase",
              padding: "10px 14px",
              outline: "none",
              fontFamily: "monospace",
            }}
          />
          <button className="btn-ghost" onClick={saveKey}>
            {saved ? "Saved ✓" : "Save Key"}
          </button>
        </div>
      </div>
    </div>
  );
}
