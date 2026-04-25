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


class Trajectory(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    network_id: UUID
    task_id: UUID
    status: TrajectoryStatus = TrajectoryStatus.RUNNING
    created_at: datetime = Field(default_factory=_utcnow)
    completed_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    evaluation: dict[str, Any] | None = None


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
    skills: list[A2ASkill] = Field(default_factory=list)
