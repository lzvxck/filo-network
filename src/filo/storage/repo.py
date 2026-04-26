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
    ApiKey,
    Channel,
    ChannelEvent,
    EventSubscription,
    MemoryEntry,
    RegistryEntry,
    StepKind,
    Task,
    Trajectory,
    TrajectoryStatus,
    Workspace,
)
from filo.storage.models import (
    AgentRow,
    ApiKeyRow,
    BlobRow,
    ChannelEventRow,
    ChannelRow,
    EventSubscriptionRow,
    MemoryEntryRow,
    RegistryEntryRow,
    StepRow,
    TaskRow,
    TrajectoryRow,
    WorkspaceRow,
)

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
                        parent_trajectory_id=traj.parent_trajectory_id,
                        workspace_id=traj.workspace_id,
                        channel_id=traj.channel_id,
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

    # ── Workspaces ────────────────────────────────────────────────────────────

    async def create_workspace(self, ws: Workspace) -> Workspace:
        async with self._sf() as session:
            async with session.begin():
                session.add(WorkspaceRow(
                    id=ws.id, slug=ws.slug, name=ws.name, created_at=ws.created_at
                ))
        return ws

    async def get_workspace(self, workspace_id: UUID) -> Workspace | None:
        async with self._sf() as session:
            row = await session.get(WorkspaceRow, workspace_id)
            return self._ws_row_to_schema(row) if row else None

    async def get_workspace_by_slug(self, slug: str) -> Workspace | None:
        async with self._sf() as session:
            result = await session.execute(
                select(WorkspaceRow).where(WorkspaceRow.slug == slug)
            )
            row = result.scalar_one_or_none()
            return self._ws_row_to_schema(row) if row else None

    async def list_workspaces(self) -> list[Workspace]:
        async with self._sf() as session:
            result = await session.execute(
                select(WorkspaceRow).order_by(WorkspaceRow.created_at)
            )
            return [self._ws_row_to_schema(r) for r in result.scalars()]

    # ── Channels ──────────────────────────────────────────────────────────────

    async def create_channel(self, ch: Channel) -> Channel:
        async with self._sf() as session:
            async with session.begin():
                session.add(ChannelRow(
                    id=ch.id,
                    workspace_id=ch.workspace_id,
                    name=ch.name,
                    description=ch.description,
                    created_at=ch.created_at,
                ))
        return ch

    async def get_channel(self, channel_id: UUID) -> Channel | None:
        async with self._sf() as session:
            row = await session.get(ChannelRow, channel_id)
            return self._ch_row_to_schema(row) if row else None

    async def list_channels(self, workspace_id: UUID) -> list[Channel]:
        async with self._sf() as session:
            result = await session.execute(
                select(ChannelRow)
                .where(ChannelRow.workspace_id == workspace_id)
                .order_by(ChannelRow.created_at)
            )
            return [self._ch_row_to_schema(r) for r in result.scalars()]

    async def get_or_create_channel(self, workspace_id: UUID, name: str) -> Channel:
        async with self._sf() as session:
            result = await session.execute(
                select(ChannelRow)
                .where(ChannelRow.workspace_id == workspace_id)
                .where(ChannelRow.name == name)
            )
            row = result.scalar_one_or_none()
            if row is not None:
                return self._ch_row_to_schema(row)
        ch = Channel(workspace_id=workspace_id, name=name)
        return await self.create_channel(ch)

    async def load_trajectories_by_workspace(
        self, workspace_id: UUID, limit: int = 100
    ) -> list[Trajectory]:
        async with self._sf() as session:
            result = await session.execute(
                select(TrajectoryRow)
                .where(TrajectoryRow.workspace_id == workspace_id)
                .order_by(TrajectoryRow.created_at.desc())
                .limit(limit)
            )
            return [self._row_to_trajectory(r) for r in result.scalars()]

    async def load_trajectories_by_channel(
        self, channel_id: UUID, limit: int = 100
    ) -> list[Trajectory]:
        async with self._sf() as session:
            result = await session.execute(
                select(TrajectoryRow)
                .where(TrajectoryRow.channel_id == channel_id)
                .order_by(TrajectoryRow.created_at.desc())
                .limit(limit)
            )
            return [self._row_to_trajectory(r) for r in result.scalars()]

    async def load_children(self, parent_id: UUID) -> list[Trajectory]:
        async with self._sf() as session:
            result = await session.execute(
                select(TrajectoryRow)
                .where(TrajectoryRow.parent_trajectory_id == parent_id)
                .order_by(TrajectoryRow.created_at)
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
                    existing.workspace_id = agent.workspace_id
                else:
                    session.add(
                        AgentRow(
                            id=agent.id,
                            name=agent.name,
                            adapter_type=agent.adapter_type.value,
                            capabilities_json=agent.capabilities,
                            public_key=agent.public_key,
                            workspace_id=agent.workspace_id,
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
                        workspace_id=task.workspace_id,
                        channel_id=task.channel_id,
                    )
                )

    async def get_task_for_trajectory(self, traj_id: UUID) -> Task:
        traj = await self.load_trajectory(traj_id)
        async with self._sf() as session:
            row = await session.get(TaskRow, traj.task_id)
            if row is None:
                raise KeyError(f"task {traj.task_id} not found")
            return self._task_row_to_schema(row)

    async def cancel_trajectory(self, traj_id: UUID) -> bool:
        """Set status to cancelled only if currently running. Returns True if cancelled."""
        async with self._sf() as session:
            async with session.begin():
                row = await session.get(TrajectoryRow, traj_id)
                if row is None:
                    return False
                if row.status != TrajectoryStatus.RUNNING.value:
                    return False
                row.status = TrajectoryStatus.CANCELLED.value
                row.completed_at = datetime.now(timezone.utc)
                return True

    # ── Event Subscriptions ───────────────────────────────────────────────────

    async def create_subscription(self, sub: EventSubscription) -> EventSubscription:
        async with self._sf() as session:
            async with session.begin():
                session.add(EventSubscriptionRow(
                    id=sub.id,
                    agent_id=sub.agent_id,
                    workspace_id=sub.workspace_id,
                    channel_id=sub.channel_id,
                    pattern=sub.pattern,
                    created_at=sub.created_at,
                ))
        return sub

    async def get_subscription(self, sub_id: UUID) -> EventSubscription | None:
        async with self._sf() as session:
            row = await session.get(EventSubscriptionRow, sub_id)
            return self._sub_row_to_schema(row) if row else None

    async def delete_subscription(self, sub_id: UUID) -> None:
        from sqlalchemy import delete as sa_delete
        async with self._sf() as session:
            async with session.begin():
                await session.execute(
                    sa_delete(EventSubscriptionRow).where(EventSubscriptionRow.id == sub_id)
                )

    async def delete_subscriptions_by_agent(self, agent_id: str) -> None:
        from sqlalchemy import delete as sa_delete
        async with self._sf() as session:
            async with session.begin():
                await session.execute(
                    sa_delete(EventSubscriptionRow).where(EventSubscriptionRow.agent_id == agent_id)
                )

    async def list_subscriptions(self, agent_id: str | None = None) -> list[EventSubscription]:
        async with self._sf() as session:
            q = select(EventSubscriptionRow)
            if agent_id is not None:
                q = q.where(EventSubscriptionRow.agent_id == agent_id)
            result = await session.execute(q.order_by(EventSubscriptionRow.created_at))
            return [self._sub_row_to_schema(r) for r in result.scalars()]

    # ── Channel Events ────────────────────────────────────────────────────────

    async def insert_event(self, event: ChannelEvent) -> ChannelEvent:
        async with self._sf() as session:
            async with session.begin():
                session.add(ChannelEventRow(
                    id=event.id,
                    workspace_id=event.workspace_id,
                    channel_id=event.channel_id,
                    event_name=event.event_name,
                    payload_json=event.payload,
                    source_agent_id=event.source_agent_id,
                    trajectory_id=event.trajectory_id,
                    timestamp=event.timestamp,
                ))
        return event

    async def list_events(self, channel_id: UUID, limit: int = 50) -> list[ChannelEvent]:
        async with self._sf() as session:
            result = await session.execute(
                select(ChannelEventRow)
                .where(ChannelEventRow.channel_id == channel_id)
                .order_by(ChannelEventRow.timestamp.desc())
                .limit(limit)
            )
            return [self._evt_row_to_schema(r) for r in result.scalars()]

    # ── API Keys ──────────────────────────────────────────────────────────────

    async def create_api_key(self, key: ApiKey) -> ApiKey:
        async with self._sf() as session:
            async with session.begin():
                session.add(ApiKeyRow(
                    id=key.id,
                    workspace_id=key.workspace_id,
                    key_hash=key.key_hash,
                    name=key.name,
                    role=str(key.role),
                    key_prefix=key.key_prefix,
                    created_at=key.created_at,
                    last_used_at=key.last_used_at,
                    revoked=key.revoked,
                ))
        return key

    async def get_api_key_by_hash(self, key_hash: str) -> ApiKey | None:
        async with self._sf() as session:
            result = await session.execute(
                select(ApiKeyRow).where(ApiKeyRow.key_hash == key_hash)
            )
            row = result.scalar_one_or_none()
            return self._apikey_row_to_schema(row) if row else None

    async def get_api_key_by_id(self, key_id: UUID) -> ApiKey | None:
        async with self._sf() as session:
            row = await session.get(ApiKeyRow, key_id)
            return self._apikey_row_to_schema(row) if row else None

    async def list_api_keys(self, workspace_id: UUID) -> list[ApiKey]:
        async with self._sf() as session:
            result = await session.execute(
                select(ApiKeyRow)
                .where(ApiKeyRow.workspace_id == workspace_id)
                .order_by(ApiKeyRow.created_at)
            )
            return [self._apikey_row_to_schema(r) for r in result.scalars()]

    async def revoke_api_key(self, key_id: UUID) -> bool:
        async with self._sf() as session:
            async with session.begin():
                result = await session.execute(
                    update(ApiKeyRow).where(ApiKeyRow.id == key_id).values(revoked=True)
                )
                return result.rowcount > 0

    async def touch_api_key(self, key_hash: str) -> None:
        from datetime import timezone
        now = datetime.now(timezone.utc)
        async with self._sf() as session:
            async with session.begin():
                await session.execute(
                    update(ApiKeyRow).where(ApiKeyRow.key_hash == key_hash).values(last_used_at=now)
                )

    async def load_agents_by_workspace(self, workspace_id: UUID) -> list[Agent]:
        async with self._sf() as session:
            result = await session.execute(
                select(AgentRow).where(AgentRow.workspace_id == workspace_id)
            )
            return [self._agent_row_to_schema(r) for r in result.scalars()]

    # ── Registry ──────────────────────────────────────────────────────────────

    async def upsert_registry_entry(self, entry: RegistryEntry) -> RegistryEntry:
        async with self._sf() as session:
            async with session.begin():
                existing = await session.get(RegistryEntryRow, entry.id)
                if existing is not None:
                    existing.name = entry.name
                    existing.description = entry.description
                    existing.version = entry.version
                    existing.adapter_type = entry.adapter_type.value
                    existing.capabilities_json = entry.capabilities
                    existing.tags_json = entry.tags
                    existing.install_url = entry.install_url
                    existing.config_schema_json = entry.config_schema
                    existing.author = entry.author
                    existing.homepage = entry.homepage
                    existing.updated_at = entry.updated_at
                else:
                    session.add(RegistryEntryRow(
                        id=entry.id,
                        name=entry.name,
                        description=entry.description,
                        version=entry.version,
                        adapter_type=entry.adapter_type.value,
                        capabilities_json=entry.capabilities,
                        tags_json=entry.tags,
                        install_url=entry.install_url,
                        config_schema_json=entry.config_schema,
                        author=entry.author,
                        homepage=entry.homepage,
                        updated_at=entry.updated_at,
                    ))
        return entry

    async def get_registry_entry(self, entry_id: str) -> RegistryEntry | None:
        async with self._sf() as session:
            row = await session.get(RegistryEntryRow, entry_id)
            return self._registry_row_to_schema(row) if row else None

    async def list_registry_entries(
        self,
        tags: list[str] | None = None,
        adapter_type: str | None = None,
    ) -> list[RegistryEntry]:
        async with self._sf() as session:
            q = select(RegistryEntryRow).order_by(RegistryEntryRow.name)
            if adapter_type:
                q = q.where(RegistryEntryRow.adapter_type == adapter_type)
            result = await session.execute(q)
            entries = [self._registry_row_to_schema(r) for r in result.scalars()]
            if tags:
                tag_set = set(tags)
                entries = [e for e in entries if tag_set & set(e.tags)]
            return entries

    # ── Memory store ──────────────────────────────────────────────────────────

    async def set_memory(self, entry: MemoryEntry) -> MemoryEntry:
        """Upsert a memory entry by (workspace_id, key)."""
        now = datetime.now(timezone.utc)
        async with self._sf() as session:
            async with session.begin():
                result = await session.execute(
                    select(MemoryEntryRow).where(
                        MemoryEntryRow.workspace_id == entry.workspace_id,
                        MemoryEntryRow.key == entry.key,
                    )
                )
                row = result.scalar_one_or_none()
                if row is None:
                    row = MemoryEntryRow(
                        id=entry.id,
                        workspace_id=entry.workspace_id,
                        key=entry.key,
                        value_json=entry.value,
                        agent_id=entry.agent_id,
                        tags_json=entry.tags,
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(row)
                else:
                    row.value_json = entry.value
                    row.agent_id = entry.agent_id
                    row.tags_json = entry.tags
                    row.updated_at = now
                    original_created_at = row.created_at
                    if original_created_at.tzinfo is None:
                        original_created_at = original_created_at.replace(tzinfo=timezone.utc)
                    entry = entry.model_copy(update={"id": row.id, "created_at": original_created_at})
        return entry.model_copy(update={"updated_at": now})

    async def get_memory(self, workspace_id: UUID, key: str) -> MemoryEntry | None:
        async with self._sf() as session:
            result = await session.execute(
                select(MemoryEntryRow).where(
                    MemoryEntryRow.workspace_id == workspace_id,
                    MemoryEntryRow.key == key,
                )
            )
            row = result.scalar_one_or_none()
            return self._memory_row_to_schema(row) if row else None

    async def list_memory(
        self,
        workspace_id: UUID,
        tags: list[str] | None = None,
        agent_id: str | None = None,
    ) -> list[MemoryEntry]:
        async with self._sf() as session:
            q = (
                select(MemoryEntryRow)
                .where(MemoryEntryRow.workspace_id == workspace_id)
                .order_by(MemoryEntryRow.updated_at.desc())
            )
            if agent_id:
                q = q.where(MemoryEntryRow.agent_id == agent_id)
            result = await session.execute(q)
            entries = [self._memory_row_to_schema(r) for r in result.scalars()]
            if tags:
                tag_set = set(tags)
                entries = [e for e in entries if tag_set & set(e.tags)]
            return entries

    async def delete_memory(self, workspace_id: UUID, key: str) -> bool:
        from sqlalchemy import delete as sa_delete
        async with self._sf() as session:
            async with session.begin():
                result = await session.execute(
                    sa_delete(MemoryEntryRow).where(
                        MemoryEntryRow.workspace_id == workspace_id,
                        MemoryEntryRow.key == key,
                    )
                )
                return result.rowcount > 0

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
            parent_trajectory_id=row.parent_trajectory_id,
            workspace_id=row.workspace_id,
            channel_id=row.channel_id,
        )

    def _sub_row_to_schema(self, row: EventSubscriptionRow) -> EventSubscription:
        return EventSubscription(
            id=row.id,
            agent_id=row.agent_id,
            workspace_id=row.workspace_id,
            channel_id=row.channel_id,
            pattern=row.pattern,
            created_at=row.created_at,
        )

    def _evt_row_to_schema(self, row: ChannelEventRow) -> ChannelEvent:
        return ChannelEvent(
            id=row.id,
            workspace_id=row.workspace_id,
            channel_id=row.channel_id,
            event_name=row.event_name,
            payload=row.payload_json or {},
            source_agent_id=row.source_agent_id,
            trajectory_id=row.trajectory_id,
            timestamp=row.timestamp,
        )

    def _ws_row_to_schema(self, row: WorkspaceRow) -> Workspace:
        return Workspace(id=row.id, slug=row.slug, name=row.name, created_at=row.created_at)

    def _ch_row_to_schema(self, row: ChannelRow) -> Channel:
        return Channel(
            id=row.id,
            workspace_id=row.workspace_id,
            name=row.name,
            description=row.description or "",
            created_at=row.created_at,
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
            workspace_id=row.workspace_id,
        )

    def _registry_row_to_schema(self, row: RegistryEntryRow) -> RegistryEntry:
        return RegistryEntry(
            id=row.id,
            name=row.name,
            description=row.description or "",
            version=row.version,
            adapter_type=AdapterType(row.adapter_type),
            capabilities=row.capabilities_json or [],
            tags=row.tags_json or [],
            install_url=row.install_url,
            config_schema=row.config_schema_json or {},
            author=row.author or "",
            homepage=row.homepage,
            updated_at=row.updated_at,
        )

    def _apikey_row_to_schema(self, row: ApiKeyRow) -> ApiKey:
        from filo.core.schemas import WorkspaceRole
        return ApiKey(
            id=row.id,
            workspace_id=row.workspace_id,
            key_hash=row.key_hash,
            name=row.name,
            role=WorkspaceRole(row.role) if row.role else WorkspaceRole.owner,
            key_prefix=row.key_prefix or "",
            created_at=row.created_at,
            last_used_at=row.last_used_at,
            revoked=row.revoked,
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
            workspace_id=row.workspace_id,
            channel_id=row.channel_id,
        )

    def _memory_row_to_schema(self, row: MemoryEntryRow) -> MemoryEntry:
        def _tz(dt: datetime) -> datetime:
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt

        return MemoryEntry(
            id=row.id,
            workspace_id=row.workspace_id,
            key=row.key,
            value=row.value_json or {},
            agent_id=row.agent_id,
            tags=row.tags_json or [],
            created_at=_tz(row.created_at),
            updated_at=_tz(row.updated_at),
        )
