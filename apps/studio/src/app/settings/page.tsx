"use client";

import { useEffect, useRef, useState } from "react";
import type { ApiKeyResponse, Workspace } from "@/lib/types";
import { api } from "@/lib/api";

const BASE = process.env.NEXT_PUBLIC_BROKER_URL ?? "http://localhost:8700";

export default function SettingsPage() {
  const [authDisabled, setAuthDisabled] = useState<boolean | null>(null);
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [apiKeys, setApiKeys] = useState<ApiKeyResponse[]>([]);
  const [newKeyName, setNewKeyName] = useState("");
  const [newKeyRole, setNewKeyRole] = useState<"owner" | "member">("member");
  const [createdKey, setCreatedKey] = useState<string | null>(null);
  const [currentKey, setCurrentKey] = useState("");
  const [keySaved, setKeySaved] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const saved = localStorage.getItem("filo_api_key") ?? "";
    setCurrentKey(saved);
    const wsSlug = localStorage.getItem("filo_workspace") ?? "default";

    fetch(`${BASE}/health`, { cache: "no-store" })
      .then(r => r.json())
      .then((h: { auth_disabled?: boolean }) => {
        const disabled = h.auth_disabled ?? true;
        setAuthDisabled(disabled);
        return api.workspaces().then(wss => {
          const match = wss.find(w => w.slug === wsSlug) ?? wss[0] ?? null;
          setWorkspace(match);
          if (!match || disabled) return;
          return fetch(`${BASE}/workspaces/${match.id}/api-keys`, {
            cache: "no-store",
            headers: saved ? { Authorization: `Bearer ${saved}`, "X-API-Key": saved } : {},
          })
            .then(r => r.ok ? r.json() : [])
            .then((keys: ApiKeyResponse[]) => setApiKeys(keys))
            .catch(() => {});
        });
      })
      .catch(() => setAuthDisabled(true));
  }, []);

  function saveCurrentKey(val?: string) {
    const key = val ?? currentKey;
    localStorage.setItem("filo_api_key", key);
    setCurrentKey(key);
    setKeySaved(true);
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => setKeySaved(false), 2500);
  }

  async function createKey() {
    if (!workspace || !newKeyName.trim()) return;
    setCreating(true);
    setError("");
    const activeKeys = apiKeys.filter(k => !k.revoked);
    const isBootstrap = activeKeys.length === 0;
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (!isBootstrap && currentKey) {
        headers["Authorization"] = `Bearer ${currentKey}`;
        headers["X-API-Key"] = currentKey;
      }
      const res = await fetch(`${BASE}/workspaces/${workspace.id}/api-keys`, {
        method: "POST",
        headers,
        body: JSON.stringify({ name: newKeyName.trim(), role: isBootstrap ? "owner" : newKeyRole }),
        cache: "no-store",
      });
      if (!res.ok) {
        const detail = await res.json().catch(() => ({}));
        throw new Error(detail?.detail ?? `${res.status}`);
      }
      const result: ApiKeyResponse = await res.json();
      setApiKeys(prev => [...prev, result]);
      setCreatedKey(result.raw_key ?? "");
      setNewKeyName("");
      if (isBootstrap && result.raw_key) saveCurrentKey(result.raw_key);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to create key");
    }
    setCreating(false);
  }

  async function revokeKey(keyId: string) {
    if (!workspace) return;
    try {
      await api.revokeApiKey(workspace.id, keyId);
      setApiKeys(prev => prev.map(k => k.id === keyId ? { ...k, revoked: true } : k));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to revoke");
    }
  }

  function relativeTime(iso: string | null): string {
    if (!iso) return "never";
    const diff = Date.now() - new Date(iso).getTime();
    const s = Math.floor(diff / 1000);
    if (s < 60) return `${s}s ago`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m ago`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h}h ago`;
    return `${Math.floor(h / 24)}d ago`;
  }

  const inputStyle: React.CSSProperties = {
    background: "var(--input-bg)",
    border: "1px solid var(--input-border)",
    color: "var(--spectral)",
    fontSize: 11,
    letterSpacing: "1px",
    padding: "10px 14px",
    outline: "none",
    fontFamily: "inherit",
    boxSizing: "border-box",
  };

  const activeKeys = apiKeys.filter(k => !k.revoked);

  return (
    <div style={{ padding: "48px 40px", maxWidth: 800, margin: "0 auto" }}>

      <div style={{ marginBottom: 48 }}>
        <p className="label" style={{ marginBottom: 8 }}>Config</p>
        <h1 style={{ fontSize: 32, fontWeight: 700, letterSpacing: "0.96px", textTransform: "uppercase", color: "var(--spectral)", lineHeight: 1 }}>
          Settings
        </h1>
      </div>

      {/* Workspace */}
      <div style={{ borderTop: "1px solid var(--border)", marginBottom: 40 }}>
        <p className="label" style={{ padding: "20px 0 12px" }}>Workspace</p>
        <p style={{ fontSize: 13, fontWeight: 700, letterSpacing: "1.17px", textTransform: "uppercase", color: "var(--spectral)" }}>
          {workspace?.slug ?? "—"}
        </p>
      </div>

      {/* Auth mode banner */}
      {authDisabled !== null && (
        <div style={{ borderTop: "1px solid var(--border)", marginBottom: 40, paddingTop: 24 }}>
          <p className="label" style={{ marginBottom: 12 }}>Auth Mode</p>
          <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
            <div style={{
              width: 8, height: 8, borderRadius: "50%",
              background: "var(--spectral)",
              opacity: authDisabled ? 0.3 : 1,
            }} />
            <p style={{ fontSize: 11, color: authDisabled ? "var(--muted)" : "var(--spectral)", letterSpacing: "0.5px", textTransform: "uppercase" }}>
              {authDisabled
                ? "Auth disabled — all requests are open (local dev mode)"
                : "Auth enabled — API key required on all requests"}
            </p>
          </div>
          {authDisabled && (
            <p style={{ fontSize: 11, color: "var(--muted)", letterSpacing: "0.5px", textTransform: "uppercase", marginTop: 10, lineHeight: 1.8 }}>
              Set FILO_AUTH_DISABLED=false in .env to enable key-based auth.
            </p>
          )}
        </div>
      )}

      {/* API Keys — only shown when auth is enabled */}
      {authDisabled === false && workspace && (
        <>
          <div style={{ marginBottom: 40 }}>
            <p className="label" style={{ marginBottom: 0 }}>API Keys</p>
            <div style={{ borderTop: "1px solid var(--border)", marginTop: 16 }}>
              {apiKeys.length === 0 ? (
                <p style={{ fontSize: 11, color: "var(--muted)", letterSpacing: "0.5px", textTransform: "uppercase", padding: "18px 0" }}>
                  No keys — create your first key below.
                </p>
              ) : apiKeys.map(k => (
                <div
                  key={k.id}
                  style={{
                    display: "grid",
                    gridTemplateColumns: "110px 1fr 80px 100px auto",
                    alignItems: "center",
                    gap: 20,
                    padding: "14px 0",
                    borderBottom: "1px solid var(--border-faint)",
                    opacity: k.revoked ? 0.3 : 1,
                  }}
                >
                  <span style={{ fontSize: 11, fontFamily: "monospace", color: "var(--dim)", letterSpacing: 0, textTransform: "none" }}>
                    {k.key_prefix}…
                  </span>
                  <span style={{ fontSize: 11, letterSpacing: "1px", textTransform: "uppercase", color: "var(--dim)" }}>
                    {k.name}
                  </span>
                  <span style={{ fontSize: 10, letterSpacing: "1px", textTransform: "uppercase", color: "var(--muted)" }}>
                    {k.role}
                  </span>
                  <span style={{ fontSize: 10, color: "var(--muted)", letterSpacing: "0.5px", textTransform: "uppercase" }}>
                    {relativeTime(k.last_used_at)}
                  </span>
                  {!k.revoked ? (
                    <button
                      onClick={() => revokeKey(k.id)}
                      style={{ background: "none", border: "none", color: "var(--muted)", cursor: "pointer", fontSize: 16, padding: "0 6px", fontFamily: "inherit", lineHeight: 1 }}
                      title="Revoke"
                    >
                      ×
                    </button>
                  ) : (
                    <span style={{ fontSize: 10, color: "var(--muted)", letterSpacing: "0.5px", textTransform: "uppercase" }}>revoked</span>
                  )}
                </div>
              ))}
            </div>
          </div>

          <div style={{ marginBottom: 48 }}>
            <p className="label" style={{ marginBottom: 16 }}>
              {activeKeys.length === 0 ? "Create First Key" : "Create New Key"}
            </p>
            <div style={{ display: "flex", gap: 12, alignItems: "flex-end", flexWrap: "wrap" }}>
              <div style={{ flex: "1 1 200px" }}>
                <p className="label" style={{ marginBottom: 6, color: "var(--muted)" }}>Name</p>
                <input
                  type="text"
                  value={newKeyName}
                  onChange={e => setNewKeyName(e.target.value)}
                  placeholder="MY KEY"
                  style={{ ...inputStyle, width: "100%", textTransform: "uppercase" }}
                  onKeyDown={e => e.key === "Enter" && createKey()}
                />
              </div>
              {activeKeys.length > 0 && (
                <div style={{ flex: "0 0 140px" }}>
                  <p className="label" style={{ marginBottom: 6, color: "var(--muted)" }}>Role</p>
                  <select
                    value={newKeyRole}
                    onChange={e => setNewKeyRole(e.target.value as "owner" | "member")}
                    style={{ ...inputStyle, width: "100%", appearance: "none", WebkitAppearance: "none", cursor: "pointer" }}
                  >
                    <option value="member">Member</option>
                    <option value="owner">Owner</option>
                  </select>
                </div>
              )}
              <button className="btn-ghost" onClick={createKey} disabled={!newKeyName.trim() || creating}>
                {creating ? "…" : activeKeys.length === 0 ? "Bootstrap →" : "Create"}
              </button>
            </div>

            {createdKey && (
              <div style={{ marginTop: 20, padding: "20px", border: "1px solid var(--border)" }}>
                <p className="label" style={{ marginBottom: 10, color: "var(--muted)" }}>
                  {activeKeys.length <= 1 ? "Saved automatically — " : ""}Copy now, shown only once
                </p>
                <p style={{ fontFamily: "monospace", fontSize: 13, color: "var(--spectral)", letterSpacing: 0, wordBreak: "break-all", textTransform: "none" }}>
                  {createdKey}
                </p>
              </div>
            )}

            {error && (
              <p style={{ fontSize: 11, color: "var(--spectral)", letterSpacing: "0.5px", textTransform: "uppercase", marginTop: 16 }}>
                Error: {error}
              </p>
            )}
          </div>

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: 32 }}>
            <p className="label" style={{ marginBottom: 12 }}>Current Key</p>
            <p style={{ fontSize: 11, color: "var(--muted)", letterSpacing: "0.5px", textTransform: "uppercase", marginBottom: 16, lineHeight: 1.8 }}>
              Stored in localStorage. Sent as Authorization + X-API-Key on all requests.
            </p>
            <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
              <input
                type="text"
                value={currentKey}
                onChange={e => setCurrentKey(e.target.value)}
                placeholder="filo_sk_…"
                style={{ flex: 1, ...inputStyle, fontFamily: "monospace", textTransform: "none", letterSpacing: 0 }}
              />
              <button className="btn-ghost" onClick={() => saveCurrentKey()}>
                {keySaved ? "Saved ✓" : "Save"}
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
