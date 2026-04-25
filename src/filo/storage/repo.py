from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from filo.core.hashing import canonical_json, sha256_hex
from filo.core.schemas import (
    AdapterType,
    Agent,
    AgentStep,
    StepKind,
    Task,
    Trajectory,
    TrajectoryStatus,
)
from filo.storage.models import AgentRow, BlobRow, StepRow, TaskRow, TrajectoryRow

log = structlog.get_logger()


class Repository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    # ── Trajectories ──────────────────────────────────────────────────────────

    async def create_trajectory(self, traj: Trajectory) -> None:
        async with self._sf() as session:
            async with session.begin():
                session.add(
                    TrajectoryRow(
                        id=traj.id,
                        network_id=traj.network_id,
                        task_id=traj.task_id,
                        status=traj.status.value,
                        created_at=traj.created_at,
                        metadata_json=traj.metadata,
                    )
                )

    async def load_trajectory(self, traj_id: UUID) -> Trajectory:
        async with self._sf() as session:
            row = await session.get(TrajectoryRow, traj_id)
            if row is None:
                raise KeyError(f"trajectory {traj_id} not found")
            return self._row_to_trajectory(row)

    async def update_trajectory_status(
        self, traj_id: UUID, status: TrajectoryStatus
    ) -> None:
        completed = (
            datetime.now(timezone.utc) if status != TrajectoryStatus.RUNNING else None
        )
        async with self._sf() as session:
            async with session.begin():
                await session.execute(
                    update(TrajectoryRow)
                    .where(TrajectoryRow.id == traj_id)
                    .values(status=status.value, completed_at=completed)
                )

    async def set_trajectory_evaluation(
        self, traj_id: UUID, scores: dict[str, Any]
    ) -> None:
        async with self._sf() as session:
            async with session.begin():
                await session.execute(
                    update(TrajectoryRow)
                    .where(TrajectoryRow.id == traj_id)
                    .values(evaluation_json=scores)
                )

    async def fork_trajectory(self, original_id: UUID) -> UUID:
        original = await self.load_trajectory(original_id)
        forked = Trajectory(
            network_id=original.network_id,
            task_id=original.task_id,
            metadata={**original.metadata, "forked_from": str(original_id)},
        )
        await self.create_trajectory(forked)
        return forked.id

    async def load_all_trajectories(self, limit: int = 100) -> list[Trajectory]:
        async with self._sf() as session:
            result = await session.execute(
                select(TrajectoryRow)
                .order_by(TrajectoryRow.created_at.desc())
                .limit(limit)
            )
            return [self._row_to_trajectory(r) for r in result.scalars()]

    # ── Steps ─────────────────────────────────────────────────────────────────

    async def insert_step(self, step: AgentStep) -> None:
        async with self._sf() as session:
            async with session.begin():
                session.add(
                    StepRow(
                        id=step.id,
                        trajectory_id=step.trajectory_id,
                        parent_step_id=step.parent_step_id,
                        agent_id=step.agent_id,
                        step_type=step.step_type.value,
                        timestamp=step.timestamp,
                        payload_json=step.payload.model_dump(mode="json"),
                        cost_usd=step.cost_usd,
                        latency_ms=step.latency_ms,
                        model=step.model,
                        prompt_hash=step.prompt_hash,
                        tool_input_hash=step.tool_input_hash,
                        tool_response_hash=step.tool_response_hash,
                        framework_version=step.framework_version,
                        schema_version=step.schema_version,
                    )
                )

    async def load_steps(self, traj_id: UUID) -> list[AgentStep]:
        async with self._sf() as session:
            result = await session.execute(
                select(StepRow)
                .where(StepRow.trajectory_id == traj_id)
                .order_by(StepRow.timestamp)
            )
            return [self._row_to_step(r) for r in result.scalars()]

    async def get_trajectory_with_steps(self, traj_id: UUID) -> dict[str, Any]:
        traj = await self.load_trajectory(traj_id)
        steps = await self.load_steps(traj_id)
        return {
            "trajectory": traj.model_dump(mode="json"),
            "steps": [s.model_dump(mode="json") for s in steps],
        }

    # ── Blob store ────────────────────────────────────────────────────────────

    async def put_blob_if_new(self, step: AgentStep) -> None:
        if step.step_type not in (StepKind.TOOL_CALL, StepKind.OBSERVATION):
            return
        content = canonical_json(step.payload.model_dump(mode="json"))
        h = sha256_hex(content)
        async with self._sf() as session:
            async with session.begin():
                existing = await session.get(BlobRow, h)
                if existing is not None:
                    return
                session.add(
                    BlobRow(hash=h, content=content, content_type=step.step_type.value)
                )

    async def lookup_tool_cache(self, tool_input_hash: str | None) -> AgentStep | None:
        if tool_input_hash is None:
            return None
        async with self._sf() as session:
            result = await session.execute(
                select(StepRow)
                .where(StepRow.tool_input_hash == tool_input_hash)
                .where(StepRow.step_type == StepKind.OBSERVATION.value)
                .order_by(StepRow.timestamp.desc())
                .limit(1)
            )
            row = result.scalar_one_or_none()
            return self._row_to_step(row) if row else None

    # ── Agents ────────────────────────────────────────────────────────────────

    async def upsert_agent(self, agent: Agent) -> None:
        async with self._sf() as session:
            async with session.begin():
                existing = await session.get(AgentRow, agent.id)
                if existing is not None:
                    existing.name = agent.name
                    existing.adapter_type = agent.adapter_type.value
                    existing.capabilities_json = agent.capabilities
                    existing.public_key = agent.public_key
                else:
                    session.add(
                        AgentRow(
                            id=agent.id,
                            name=agent.name,
                            adapter_type=agent.adapter_type.value,
                            capabilities_json=agent.capabilities,
                            public_key=agent.public_key,
                        )
                    )

    async def load_all_agents(self) -> list[Agent]:
        async with self._sf() as session:
            result = await session.execute(select(AgentRow))
            return [self._agent_row_to_schema(r) for r in result.scalars()]

    # ── Tasks ─────────────────────────────────────────────────────────────────

    async def create_task(self, task: Task) -> None:
        async with self._sf() as session:
            async with session.begin():
                session.add(
                    TaskRow(
                        id=task.id,
                        name=task.name,
                        input_schema_json=task.input_schema,
                        output_schema_json=task.output_schema,
                        input_json=task.input,
                        assigned_agent_id=task.assigned_agent_id,
                        required_capabilities_json=task.required_capabilities,
                        created_at=task.created_at,
                        success_criteria_json=task.success_criteria,
                    )
                )

    async def get_task_for_trajectory(self, traj_id: UUID) -> Task:
        traj = await self.load_trajectory(traj_id)
        async with self._sf() as session:
            row = await session.get(TaskRow, traj.task_id)
            if row is None:
                raise KeyError(f"task {traj.task_id} not found")
            return self._task_row_to_schema(row)

    # ── Pub/sub ───────────────────────────────────────────────────────────────

    async def publish_trajectory_event(self, traj_id: UUID, event_type: str) -> None:
        log.info("trajectory.event", traj_id=str(traj_id), event_type=event_type)

    # ── Private helpers ───────────────────────────────────────────────────────

    def _row_to_trajectory(self, row: TrajectoryRow) -> Trajectory:
        return Trajectory(
            id=row.id,
            network_id=row.network_id,
            task_id=row.task_id,
            status=TrajectoryStatus(row.status),
            created_at=row.created_at,
            completed_at=row.completed_at,
            metadata=row.metadata_json or {},
            evaluation=row.evaluation_json,
        )

    def _row_to_step(self, row: StepRow) -> AgentStep:
        return AgentStep(
            id=row.id,
            trajectory_id=row.trajectory_id,
            parent_step_id=row.parent_step_id,
            agent_id=row.agent_id,
            step_type=StepKind(row.step_type),
            timestamp=row.timestamp,
            payload=row.payload_json,
            cost_usd=row.cost_usd,
            latency_ms=row.latency_ms,
            model=row.model,
            prompt_hash=row.prompt_hash,
            tool_input_hash=row.tool_input_hash,
            tool_response_hash=row.tool_response_hash,
            framework_version=row.framework_version,
            schema_version=row.schema_version,
        )

    def _agent_row_to_schema(self, row: AgentRow) -> Agent:
        return Agent(
            id=row.id,
            name=row.name,
            adapter_type=AdapterType(row.adapter_type),
            capabilities=row.capabilities_json or [],
            public_key=row.public_key,
        )

    def _task_row_to_schema(self, row: TaskRow) -> Task:
        return Task(
            id=row.id,
            name=row.name,
            input_schema=row.input_schema_json,
            output_schema=row.output_schema_json,
            input=row.input_json,
            assigned_agent_id=row.assigned_agent_id,
            required_capabilities=row.required_capabilities_json or [],
            created_at=row.created_at,
            success_criteria=row.success_criteria_json or [],
        )
