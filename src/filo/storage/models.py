from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Float, ForeignKey, Index, Integer, JSON, LargeBinary, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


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
