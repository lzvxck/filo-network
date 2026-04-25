import type { Agent, AgentStep, DispatchTask, Trajectory, TrajectoryDetail } from "./types";

const BASE = process.env.NEXT_PUBLIC_BROKER_URL ?? "http://localhost:8700";

async function get<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE}${path}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`${res.status} ${path}`);
  return res.json();
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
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
  trajectories: (): Promise<Trajectory[]> => get("/trajectories"),
  trajectory: (id: string): Promise<TrajectoryDetail> => get(`/trajectories/${id}`),
  agents: (): Promise<Agent[]> => get("/agents"),
  a2aAgents: (): Promise<Agent[]> => get("/a2a/agents"),
  registerA2A: (url: string): Promise<{ agent_id: string; status: string }> =>
    post("/a2a/register", { url }),
  dispatch: (task: DispatchTask): Promise<{ trajectory_id: string }> =>
    post("/tasks", task),
  replay: (trajectory_id: string): Promise<{ new_trajectory_id: string }> =>
    post("/replay", { trajectory_id }),
  export: (format: string): Promise<Response> =>
    fetch(`${BASE}/export?format=${format}`, { cache: "no-store" }),
};
