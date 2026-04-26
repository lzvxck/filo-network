import type { Agent, AgentPresence, ApiKeyResponse, Channel, ChildTrajectory, DispatchTask, MemoryEntry, RegistryEntry, Trajectory, TrajectoryDetail, Workspace } from "./types";

const BASE = process.env.NEXT_PUBLIC_BROKER_URL ?? "http://localhost:8700";

function getHeaders(extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = { ...extra };
  let key: string | null | undefined;
  if (typeof window !== "undefined") {
    key = localStorage.getItem("filo_api_key") ?? process.env.NEXT_PUBLIC_API_KEY;
  } else {
    key = process.env.NEXT_PUBLIC_API_KEY;
  }
  if (key) {
    headers["Authorization"] = `Bearer ${key}`;
    headers["X-API-Key"] = key;
  }
  return headers;
}

async function del<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    method: "DELETE",
    headers: getHeaders(),
    cache: "no-store",
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail?.detail ?? `${res.status} ${path}`);
  }
  return res.json();
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE}${path}`, { cache: "no-store", headers: getHeaders() });
  if (!res.ok) throw new Error(`${res.status} ${path}`);
  return res.json();
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: getHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
    cache: "no-store",
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail?.detail ?? `${res.status} ${path}`);
  }
  return res.json();
}

export const api = {
  trajectories: (channelId?: string): Promise<Trajectory[]> =>
    get(`/trajectories${channelId ? `?channel_id=${channelId}` : ""}`),
  trajectory: (id: string): Promise<TrajectoryDetail> => get(`/trajectories/${id}`),
  trajectoryChildren: (id: string): Promise<ChildTrajectory[]> => get(`/trajectories/${id}/children`),
  task: (id: string): Promise<Record<string, unknown>> => get(`/tasks/${id}`),
  agents: (): Promise<Agent[]> => get("/agents"),
  a2aAgents: (): Promise<Agent[]> => get("/a2a/agents"),
  registerA2A: (url: string): Promise<{ agent_id: string; status: string }> =>
    post("/a2a/register", { url }),
  dispatch: (task: DispatchTask): Promise<{ trajectory_id: string }> =>
    post("/tasks", task),
  replay: (trajectory_id: string): Promise<{ new_trajectory_id: string }> =>
    post("/replay", { trajectory_id }),
  export: (format: string): Promise<Response> =>
    fetch(`${BASE}/export?format=${format}`, { cache: "no-store", headers: getHeaders() }),
  // Workspaces & Channels
  workspaces: (): Promise<Workspace[]> => get("/workspaces"),
  workspace: (slug: string): Promise<Workspace> => get(`/workspaces/${slug}`),
  channels: (): Promise<Channel[]> => get("/channels"),
  createChannel: (name: string, description?: string): Promise<Channel> =>
    post("/channels", { name, description: description ?? "" }),
  workspaceChannels: (workspaceId: string): Promise<Channel[]> =>
    get(`/workspaces/${workspaceId}/channels`),
  // Registry
  registry: (tags?: string): Promise<RegistryEntry[]> =>
    get(`/registry${tags ? `?tags=${tags}` : ""}`),
  registryEntry: (id: string): Promise<RegistryEntry> => get(`/registry/${id}`),
  installAgent: (id: string): Promise<{ status: string }> =>
    post(`/registry/${id}/install`, {}),
  // API Key management
  listApiKeys: (workspaceId: string): Promise<ApiKeyResponse[]> =>
    get(`/workspaces/${workspaceId}/api-keys`),
  createApiKey: (workspaceId: string, name: string, role?: string): Promise<ApiKeyResponse> =>
    post(`/workspaces/${workspaceId}/api-keys`, { name, role: role ?? "member" }),
  revokeApiKey: (workspaceId: string, keyId: string): Promise<{ status: string }> =>
    del(`/workspaces/${workspaceId}/api-keys/${keyId}`),
  // Memory store
  listMemory: (tags?: string, agentId?: string): Promise<MemoryEntry[]> => {
    const p = new URLSearchParams();
    if (tags) p.set("tags", tags);
    if (agentId) p.set("agent_id", agentId);
    const q = p.toString();
    return get(`/memory${q ? `?${q}` : ""}`);
  },
  getMemory: (key: string): Promise<MemoryEntry> => get(`/memory/${key}`),
  setMemory: (key: string, value: Record<string, unknown>, tags?: string[], agentId?: string): Promise<MemoryEntry> =>
    post("/memory", { key, value, tags: tags ?? [], agent_id: agentId ?? null }),
  deleteMemory: (key: string): Promise<{ status: string; key: string }> => del(`/memory/${key}`),
  // Presence
  presence: (): Promise<AgentPresence[]> => get("/presence"),
  // Direct message
  dm: (targetAgentId: string, text: string, fromAgentId: string): Promise<{ trajectory_id: string }> =>
    post(`/agents/${targetAgentId}/dm`, { text, from_agent_id: fromAgentId }),
};
