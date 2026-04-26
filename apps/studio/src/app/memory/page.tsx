"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { MemoryEntry } from "@/lib/types";

const inputStyle: React.CSSProperties = {
  background: "var(--input-bg)",
  border: "1px solid var(--input-border)",
  padding: "10px 16px",
  fontSize: 11,
  letterSpacing: "1px",
  textTransform: "uppercase" as const,
  color: "var(--spectral)",
  outline: "none",
  fontFamily: "inherit",
  width: "100%",
};

const labelStyle: React.CSSProperties = {
  fontSize: 10,
  letterSpacing: "1px",
  textTransform: "uppercase",
  color: "var(--dim)",
  marginBottom: 6,
  display: "block",
};

function timeAgo(iso: string) {
  const diff = Date.now() - new Date(iso).getTime();
  const m = Math.floor(diff / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

export default function MemoryPage() {
  const [entries, setEntries] = useState<MemoryEntry[]>([]);
  const [tagFilter, setTagFilter] = useState("");
  const [agentFilter, setAgentFilter] = useState("");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);

  // create form
  const [newKey, setNewKey] = useState("");
  const [newValue, setNewValue] = useState("");
  const [newTags, setNewTags] = useState("");
  const [createError, setCreateError] = useState("");
  const [creating, setCreating] = useState(false);

  // edit inline
  const [editing, setEditing] = useState<string | null>(null);
  const [editValue, setEditValue] = useState("");
  const [editError, setEditError] = useState("");

  const fetchEntries = () => {
    setLoading(true);
    api.listMemory(tagFilter || undefined, agentFilter || undefined)
      .then(setEntries)
      .catch(() => setEntries([]))
      .finally(() => setLoading(false));
  };

  useEffect(() => { fetchEntries(); }, [tagFilter, agentFilter]); // eslint-disable-line

  const filtered = entries.filter(e =>
    !search ||
    e.key.toLowerCase().includes(search.toLowerCase()) ||
    JSON.stringify(e.value).toLowerCase().includes(search.toLowerCase())
  );

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setCreateError("");
    if (!newKey.trim()) { setCreateError("Key is required"); return; }
    let parsed: Record<string, unknown>;
    try {
      parsed = newValue.trim() ? JSON.parse(newValue) : {};
    } catch {
      setCreateError("Value must be valid JSON");
      return;
    }
    const tags = newTags.split(",").map(t => t.trim()).filter(Boolean);
    setCreating(true);
    try {
      await api.setMemory(newKey.trim(), parsed, tags);
      setNewKey(""); setNewValue(""); setNewTags("");
      fetchEntries();
    } catch (err: unknown) {
      setCreateError(err instanceof Error ? err.message : "Failed");
    } finally {
      setCreating(false);
    }
  }

  async function handleDelete(key: string) {
    await api.deleteMemory(key).catch(() => {});
    fetchEntries();
  }

  async function handleEditSave(key: string) {
    setEditError("");
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(editValue);
    } catch {
      setEditError("Must be valid JSON");
      return;
    }
    try {
      const existing = entries.find(e => e.key === key);
      await api.setMemory(key, parsed, existing?.tags);
      setEditing(null);
      fetchEntries();
    } catch (err: unknown) {
      setEditError(err instanceof Error ? err.message : "Failed");
    }
  }

  return (
    <div style={{ padding: "48px 40px", maxWidth: 960, margin: "0 auto" }}>

      {/* Header */}
      <div style={{ marginBottom: 40, display: "flex", alignItems: "flex-end", justifyContent: "space-between" }}>
        <div>
          <p className="label" style={{ marginBottom: 8 }}>Workspace</p>
          <h1 style={{ fontSize: 32, fontWeight: 700, letterSpacing: "0.96px", textTransform: "uppercase", color: "var(--spectral)", lineHeight: 1 }}>
            Memory Store
          </h1>
        </div>
        <span className="label">{filtered.length} {filtered.length === 1 ? "entry" : "entries"}</span>
      </div>

      {/* Filters */}
      <div style={{ display: "flex", gap: 16, marginBottom: 32 }}>
        <input
          style={{ ...inputStyle, flex: 1 }}
          placeholder="SEARCH KEY OR VALUE..."
          value={search}
          onChange={e => setSearch(e.target.value)}
        />
        <input
          style={{ ...inputStyle, width: 180 }}
          placeholder="FILTER BY TAG"
          value={tagFilter}
          onChange={e => setTagFilter(e.target.value)}
        />
        <input
          style={{ ...inputStyle, width: 200 }}
          placeholder="FILTER BY AGENT"
          value={agentFilter}
          onChange={e => setAgentFilter(e.target.value)}
        />
      </div>

      {/* Entry list */}
      <div style={{ marginBottom: 48 }}>
        {loading ? (
          <p className="label">Loading...</p>
        ) : filtered.length === 0 ? (
          <p className="label" style={{ padding: "32px 0" }}>No memory entries found.</p>
        ) : (
          filtered.map(entry => (
            <div
              key={entry.key}
              style={{
                borderBottom: "1px solid var(--border)",
                padding: "20px 0",
              }}
            >
              <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 24 }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  {/* Key + meta */}
                  <div style={{ display: "flex", alignItems: "center", gap: 16, marginBottom: 8, flexWrap: "wrap" }}>
                    <span style={{
                      fontFamily: "monospace",
                      fontSize: 13,
                      color: "var(--spectral)",
                      fontWeight: 600,
                      wordBreak: "break-all",
                    }}>
                      {entry.key}
                    </span>
                    {entry.tags.map(t => (
                      <span
                        key={t}
                        onClick={() => setTagFilter(t)}
                        style={{
                          fontSize: 10,
                          letterSpacing: "1px",
                          textTransform: "uppercase",
                          color: "var(--dim)",
                          border: "1px solid var(--border)",
                          padding: "2px 8px",
                          cursor: "pointer",
                        }}
                      >
                        {t}
                      </span>
                    ))}
                    {entry.agent_id && (
                      <span
                        style={{ fontSize: 10, letterSpacing: "1px", textTransform: "uppercase", color: "var(--dim)" }}
                      >
                        by {entry.agent_id}
                      </span>
                    )}
                    <span className="label">{timeAgo(entry.updated_at)}</span>
                  </div>

                  {/* Value — editable */}
                  {editing === entry.key ? (
                    <div>
                      <textarea
                        value={editValue}
                        onChange={e => setEditValue(e.target.value)}
                        rows={4}
                        style={{
                          ...inputStyle,
                          textTransform: "none",
                          fontFamily: "monospace",
                          fontSize: 12,
                          resize: "vertical",
                        }}
                      />
                      {editError && (
                        <p style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>{editError}</p>
                      )}
                      <div style={{ display: "flex", gap: 16, marginTop: 8 }}>
                        <button className="btn-ghost" style={{ fontSize: 11 }} onClick={() => handleEditSave(entry.key)}>
                          Save
                        </button>
                        <button
                          onClick={() => { setEditing(null); setEditError(""); }}
                          style={{ fontSize: 11, letterSpacing: "1px", textTransform: "uppercase", color: "var(--dim)", background: "none", border: "none", cursor: "pointer", fontFamily: "inherit" }}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  ) : (
                    <pre
                      onClick={() => {
                        setEditing(entry.key);
                        setEditValue(JSON.stringify(entry.value, null, 2));
                        setEditError("");
                      }}
                      style={{
                        fontFamily: "monospace",
                        fontSize: 12,
                        color: "var(--muted)",
                        margin: 0,
                        cursor: "text",
                        whiteSpace: "pre-wrap",
                        wordBreak: "break-all",
                      }}
                      title="Click to edit"
                    >
                      {JSON.stringify(entry.value, null, 2)}
                    </pre>
                  )}
                </div>

                {/* Delete */}
                {editing !== entry.key && (
                  <button
                    onClick={() => handleDelete(entry.key)}
                    style={{
                      background: "none",
                      border: "none",
                      color: "var(--dim)",
                      cursor: "pointer",
                      fontSize: 16,
                      lineHeight: 1,
                      padding: "2px 4px",
                      fontFamily: "inherit",
                      flexShrink: 0,
                    }}
                    title="Delete"
                  >
                    ×
                  </button>
                )}
              </div>
            </div>
          ))
        )}
      </div>

      {/* Create form */}
      <div style={{ borderTop: "1px solid var(--border)", paddingTop: 32 }}>
        <p className="label" style={{ marginBottom: 24 }}>New Entry</p>
        <form onSubmit={handleCreate}>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16, marginBottom: 16 }}>
            <div>
              <label style={labelStyle}>Key</label>
              <input
                style={inputStyle}
                placeholder="e.g. team/auth/decision"
                value={newKey}
                onChange={e => setNewKey(e.target.value)}
              />
            </div>
            <div>
              <label style={labelStyle}>Tags (comma-separated)</label>
              <input
                style={inputStyle}
                placeholder="auth, design, infra"
                value={newTags}
                onChange={e => setNewTags(e.target.value)}
              />
            </div>
          </div>
          <div style={{ marginBottom: 16 }}>
            <label style={labelStyle}>Value (JSON)</label>
            <textarea
              rows={4}
              style={{ ...inputStyle, textTransform: "none", fontFamily: "monospace", fontSize: 12, resize: "vertical" }}
              placeholder={'{"note": "use JWT, not sessions"}'}
              value={newValue}
              onChange={e => setNewValue(e.target.value)}
            />
          </div>
          {createError && (
            <p style={{ fontSize: 11, color: "var(--muted)", marginBottom: 12 }}>{createError}</p>
          )}
          <button
            type="submit"
            className="btn-ghost"
            disabled={creating}
            style={{ opacity: creating ? 0.5 : 1 }}
          >
            {creating ? "Saving..." : "Save Entry"}
          </button>
        </form>
      </div>
    </div>
  );
}
