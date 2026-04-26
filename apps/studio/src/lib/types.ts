export type TrajectoryStatus = "running" | "completed" | "failed" | "cancelled";

export interface Workspace {
  id: string;
  slug: string;
  name: string;
  created_at: string;
}

export interface Channel {
  id: string;
  workspace_id: string;
  name: string;
  description: string;
  created_at: string;
}

export interface Trajectory {
  id: string;
  network_id: string;
  task_id: string | null;
  status: TrajectoryStatus;
  created_at: string;
  completed_at: string | null;
  metadata: Record<string, unknown>;
  evaluation: Record<string, unknown> | null;
  workspace_id: string | null;
  channel_id: string | null;
}

export interface StepPayload {
  kind: string;
  role?: string;
  text?: string;
  tool_name?: string;
  arguments?: Record<string, unknown>;
  call_id?: string;
  output?: unknown;
  [key: string]: unknown;
}

export interface AgentStep {
  id: string;
  trajectory_id: string;
  parent_step_id: string | null;
  agent_id: string;
  step_type: string;
  timestamp: string;
  payload: StepPayload;
  cost_usd: number;
  latency_ms: number;
  model: string | null;
  tool_input_hash: string | null;
  tool_response_hash: string | null;
}

export interface Agent {
  id: string;
  name: string;
  adapter_type: string;
  capabilities: string[];
  metadata?: Record<string, unknown>;
}

export interface DispatchTask {
  name: string;
  input_schema: Record<string, unknown>;
  output_schema: Record<string, unknown>;
  input: Record<string, unknown>;
  required_capabilities: string[];
  assigned_agent_id: string | null;
}

export interface TrajectoryDetail {
  trajectory: Trajectory;
  steps: AgentStep[];
}

export interface ChildTrajectory {
  trajectory_id: string;
  status: TrajectoryStatus;
  created_at: string;
  completed_at: string | null;
}

export interface AgentPresence {
  agent_id: string;
  status: "online" | "busy" | "offline";
  workspace_id: string | null;
  last_seen: string;
  active_trajectories: number;
  metadata: Record<string, unknown>;
}

export interface ApiKeyResponse {
  id: string;
  workspace_id: string;
  key_prefix: string;
  name: string;
  role: "owner" | "member";
  created_at: string;
  last_used_at: string | null;
  revoked: boolean;
  raw_key?: string;
}

export interface MemoryEntry {
  id: string;
  workspace_id: string;
  key: string;
  value: Record<string, unknown>;
  agent_id: string | null;
  tags: string[];
  created_at: string;
  updated_at: string;
}

export interface RegistryEntry {
  id: string;
  name: string;
  description: string;
  version: string;
  adapter_type: string;
  capabilities: string[];
  tags: string[];
  install_url: string | null;
  config_schema: Record<string, unknown>;
  author: string;
  homepage: string | null;
  updated_at: string;
}
