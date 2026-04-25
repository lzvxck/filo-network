export type TrajectoryStatus = "running" | "completed" | "failed" | "cancelled";

export interface Trajectory {
  id: string;
  network_id: string;
  task_id: string | null;
  status: TrajectoryStatus;
  created_at: string;
  completed_at: string | null;
  metadata: Record<string, unknown>;
  evaluation: Record<string, unknown> | null;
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
