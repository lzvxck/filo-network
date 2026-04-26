from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from filo.core.schemas import AgentStep, MemoryEntry, Task, TrajectoryStatus


@dataclass
class AgentContext:
    trajectory_id: UUID
    _client: object  # BrokerClient — avoid circular import

    async def send_step(self, step: AgentStep) -> None:
        await self._client.send_step(step)  # type: ignore[attr-defined]

    async def complete(self, status: TrajectoryStatus = TrajectoryStatus.COMPLETED) -> None:
        await self._client.complete_trajectory(self.trajectory_id, status)  # type: ignore[attr-defined]

    async def delegate(self, task: Task) -> UUID:
        return await self._client.delegate(task, self.trajectory_id)  # type: ignore[attr-defined]

    async def remember(
        self,
        key: str,
        value: dict,  # type: ignore[type-arg]
        tags: list[str] | None = None,
    ) -> MemoryEntry:
        return await self._client.remember(key, value, tags)  # type: ignore[attr-defined]

    async def recall(self, key: str) -> MemoryEntry | None:
        return await self._client.recall(key)  # type: ignore[attr-defined]

    async def list_memories(
        self,
        tags: list[str] | None = None,
        agent_id: str | None = None,
    ) -> list[MemoryEntry]:
        return await self._client.list_memories(tags, agent_id)  # type: ignore[attr-defined]

    async def forget(self, key: str) -> bool:
        return await self._client.forget(key)  # type: ignore[attr-defined]
