from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Float, ForeignKey, Index, Integer, JSON, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class WorkspaceRow(Base):
    __tablename__ = "workspaces"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime]


class ChannelRow(Base):
    __tablename__ = "channels"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_channel_workspace_name"),)


class TrajectoryRow(Base):
    __tablename__ = "trajectories"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    network_id: Mapped[UUID]
    task_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(16), default="running")
    created_at: Mapped[datetime]
    completed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    evaluation_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    parent_trajectory_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("trajectories.id"), nullable=True
    )
    workspace_id: Mapped[UUID | None] = mapped_column(ForeignKey("workspaces.id"), nullable=True)
    channel_id: Mapped[UUID | None] = mapped_column(ForeignKey("channels.id"), nullable=True)


class StepRow(Base):
    __tablename__ = "steps"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    trajectory_id: Mapped[UUID] = mapped_column(ForeignKey("trajectories.id"))
    parent_step_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("steps.id"), nullable=True
    )
    agent_id: Mapped[str] = mapped_column(String(128))
    step_type: Mapped[str] = mapped_column(String(16))
    timestamp: Mapped[datetime]
    payload_json: Mapped[dict] = mapped_column(JSON)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_response_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    framework_version: Mapped[str] = mapped_column(String(16), default="0.1.0")
    schema_version: Mapped[str] = mapped_column(String(16), default="1.0")

    __table_args__ = (
        Index("ix_steps_trajectory_id", "trajectory_id"),
        Index("ix_steps_parent_step_id", "parent_step_id"),
        Index("ix_steps_prompt_hash", "prompt_hash"),
        Index("ix_steps_tool_input_hash", "tool_input_hash"),
    )


class BlobRow(Base):
    __tablename__ = "blobs"

    hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    content_type: Mapped[str] = mapped_column(String(32))


class AgentRow(Base):
    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str]
    adapter_type: Mapped[str] = mapped_column(String(32))
    capabilities_json: Mapped[list] = mapped_column(JSON, default=list)
    public_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    workspace_id: Mapped[UUID | None] = mapped_column(ForeignKey("workspaces.id"), nullable=True)


class EventSubscriptionRow(Base):
    __tablename__ = "event_subscriptions"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(128), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    channel_id: Mapped[UUID | None] = mapped_column(ForeignKey("channels.id"), nullable=True)
    pattern: Mapped[str] = mapped_column(String(256), nullable=False)
    created_at: Mapped[datetime]

    __table_args__ = (
        Index("ix_evtsub_agent_id", "agent_id"),
        Index("ix_evtsub_workspace_id", "workspace_id"),
    )


class ChannelEventRow(Base):
    __tablename__ = "channel_events"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    channel_id: Mapped[UUID] = mapped_column(ForeignKey("channels.id"))
    event_name: Mapped[str] = mapped_column(String(256), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    source_agent_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    trajectory_id: Mapped[UUID | None] = mapped_column(ForeignKey("trajectories.id"), nullable=True)
    timestamp: Mapped[datetime]

    __table_args__ = (
        Index("ix_chevt_channel_id", "channel_id"),
        Index("ix_chevt_event_name", "event_name"),
    )


class TaskRow(Base):
    __tablename__ = "tasks"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str]
    input_schema_json: Mapped[dict] = mapped_column(JSON)
    output_schema_json: Mapped[dict] = mapped_column(JSON)
    input_json: Mapped[dict] = mapped_column(JSON)
    assigned_agent_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    required_capabilities_json: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime]
    success_criteria_json: Mapped[list] = mapped_column(JSON, default=list)
    workspace_id: Mapped[UUID | None] = mapped_column(ForeignKey("workspaces.id"), nullable=True)
    channel_id: Mapped[UUID | None] = mapped_column(ForeignKey("channels.id"), nullable=True)


class RegistryEntryRow(Base):
    __tablename__ = "registry_entries"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    adapter_type: Mapped[str] = mapped_column(String(32), nullable=False)
    capabilities_json: Mapped[list] = mapped_column(JSON, default=list)
    tags_json: Mapped[list] = mapped_column(JSON, default=list)
    install_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    config_schema_json: Mapped[dict] = mapped_column(JSON, default=dict)
    author: Mapped[str] = mapped_column(String(255), default="")
    homepage: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime]


class MemoryEntryRow(Base):
    __tablename__ = "memory_entries"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    key: Mapped[str] = mapped_column(String(255), nullable=False)
    value_json: Mapped[dict] = mapped_column(JSON, default=dict)
    agent_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tags_json: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]

    __table_args__ = (
        UniqueConstraint("workspace_id", "key", name="uq_memory_workspace_key"),
        Index("ix_memory_workspace_id", "workspace_id"),
        Index("ix_memory_tags", "tags_json"),
    )


class ApiKeyRow(Base):
    __tablename__ = "api_keys"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(16), default="owner")
    key_prefix: Mapped[str] = mapped_column(String(16), default="")
    created_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None] = mapped_column(nullable=True)
    revoked: Mapped[bool] = mapped_column(default=False)
