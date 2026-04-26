from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


SCHEMA_VERSION = "1.0"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class StepKind(StrEnum):
    MESSAGE = "message"
    RATIONALE = "rationale"
    TOOL_CALL = "tool_call"
    OBSERVATION = "observation"
    ERROR = "error"
    FORK = "fork"
    JOIN = "join"


class MessagePayload(BaseModel):
    kind: Literal["message"] = "message"
    role: Literal["user", "assistant", "system", "agent"]
    text: str


class RationalePayload(BaseModel):
    kind: Literal["rationale"] = "rationale"
    text: str
    model: str


class ToolCallPayload(BaseModel):
    kind: Literal["tool_call"] = "tool_call"
    tool_name: str
    arguments: dict[str, Any]
    call_id: str


class ObservationPayload(BaseModel):
    kind: Literal["observation"] = "observation"
    call_id: str
    output: Any
    is_error: bool = False


class ErrorPayload(BaseModel):
    kind: Literal["error"] = "error"
    error_type: str
    message: str
    traceback: str | None = None


class ForkPayload(BaseModel):
    kind: Literal["fork"] = "fork"
    reason: str = ""


class JoinPayload(BaseModel):
    kind: Literal["join"] = "join"
    merged_step_ids: list[str] = Field(default_factory=list)


StepPayload = Annotated[
    MessagePayload
    | RationalePayload
    | ToolCallPayload
    | ObservationPayload
    | ErrorPayload
    | ForkPayload
    | JoinPayload,
    Field(discriminator="kind"),
]


class AgentStep(BaseModel):
    """Atomic trajectory event. Immutable once emitted."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=uuid4)
    trajectory_id: UUID
    agent_id: str
    parent_step_id: UUID | None = None
    step_type: StepKind
    timestamp: datetime = Field(default_factory=_utcnow)
    payload: StepPayload

    cost_usd: float = 0.0
    latency_ms: int = 0
    model: str | None = None

    prompt_hash: str | None = None
    tool_input_hash: str | None = None
    tool_response_hash: str | None = None

    framework_version: str = "0.1.0"
    schema_version: str = SCHEMA_VERSION

    @model_validator(mode="after")
    def _validate_kind_matches_payload(self) -> "AgentStep":
        if self.step_type.value != self.payload.kind:
            raise ValueError(
                f"step_type {self.step_type} != payload.kind {self.payload.kind}"
            )
        return self


class TrajectoryStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INPUT_REQUIRED = "input_required"


class A2ATaskState(StrEnum):
    """Fine-grained A2A task states streamed over SSE."""
    SUBMITTED = "submitted"
    WORKING = "working"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INPUT_REQUIRED = "input_required"


class WorkspaceRole(StrEnum):
    owner  = "owner"
    member = "member"


class Workspace(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    slug: str
    name: str
    created_at: datetime = Field(default_factory=_utcnow)


class Channel(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    workspace_id: UUID
    name: str
    description: str = ""
    created_at: datetime = Field(default_factory=_utcnow)


class EventSubscription(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    agent_id: str
    workspace_id: UUID
    channel_id: UUID | None = None
    pattern: str
    created_at: datetime = Field(default_factory=_utcnow)


class ChannelEvent(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    workspace_id: UUID
    channel_id: UUID
    event_name: str
    payload: dict[str, Any] = Field(default_factory=dict)
    source_agent_id: str | None = None
    trajectory_id: UUID | None = None
    timestamp: datetime = Field(default_factory=_utcnow)


class Trajectory(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    network_id: UUID
    task_id: UUID
    status: TrajectoryStatus = TrajectoryStatus.RUNNING
    created_at: datetime = Field(default_factory=_utcnow)
    completed_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    evaluation: dict[str, Any] | None = None
    parent_trajectory_id: UUID | None = None
    workspace_id: UUID | None = None
    channel_id: UUID | None = None


class Task(BaseModel):
    """Typed contract replacing free-form messages between agents."""

    id: UUID = Field(default_factory=uuid4)
    name: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    input: dict[str, Any]
    assigned_agent_id: str | None = None
    required_capabilities: list[str] = Field(default_factory=list)
    success_criteria: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_utcnow)
    workspace_id: UUID | None = None
    channel_id: UUID | None = None


class AdapterType(StrEnum):
    CLAUDE_CODE = "claude_code"
    PYTHON_CALLABLE = "python_callable"
    MCP = "mcp"
    OPENAI_COMPATIBLE = "openai_compatible"
    A2A = "a2a"


class Agent(BaseModel):
    id: str
    name: str
    adapter_type: AdapterType
    capabilities: list[str] = Field(default_factory=list)
    public_key: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    workspace_id: UUID | None = None


class Network(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    name: str
    agents: list[Agent] = Field(default_factory=list)
    mods_enabled: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_utcnow)


class A2ASkill(BaseModel):
    id: str
    name: str
    description: str
    tags: list[str] = Field(default_factory=list)


class AgentCard(BaseModel):
    name: str
    version: str
    url: str
    description: str = ""
    skills: list[A2ASkill] = Field(default_factory=list)
    capabilities: dict[str, bool] = Field(default_factory=dict)
    authentication: dict[str, Any] = Field(default_factory=dict)


class A2ATaskResponse(BaseModel):
    """Summary returned by GET /a2a/tasks/{id}."""
    trajectory_id: UUID
    status: TrajectoryStatus
    created_at: datetime
    completed_at: datetime | None = None


class A2APushConfig(BaseModel):
    url: str
    token: str | None = None


class ApiKey(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    workspace_id: UUID
    key_hash: str
    name: str
    role: WorkspaceRole = WorkspaceRole.owner
    key_prefix: str = ""
    created_at: datetime = Field(default_factory=_utcnow)
    last_used_at: datetime | None = None
    revoked: bool = False


class RegistryEntry(BaseModel):
    id: str
    name: str
    description: str = ""
    version: str = "1.0.0"
    adapter_type: AdapterType
    capabilities: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    install_url: str | None = None
    config_schema: dict[str, Any] = Field(default_factory=dict)
    author: str = ""
    homepage: str | None = None
    updated_at: datetime = Field(default_factory=_utcnow)


class MemoryEntry(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    workspace_id: UUID
    key: str                              # unique per workspace — upserted on write
    value: dict[str, Any] = Field(default_factory=dict)
    agent_id: str | None = None           # who wrote it (optional)
    tags: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)


class AgentStatus(StrEnum):
    online = "online"
    busy = "busy"
    offline = "offline"


class AgentPresence(BaseModel):
    agent_id: str
    status: AgentStatus
    workspace_id: UUID | None = None
    last_seen: datetime = Field(default_factory=_utcnow)
    active_trajectories: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
