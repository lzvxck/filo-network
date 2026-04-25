from __future__ import annotations

from abc import ABC, abstractmethod
from uuid import UUID

from filo.core.schemas import Agent, AgentStep, Task


class AgentAdapter(ABC):
    agent: Agent

    @abstractmethod
    async def register(self, broker_url: str) -> None: ...

    @abstractmethod
    async def receive_task(self, task: Task, trajectory_id: UUID) -> None: ...

    @abstractmethod
    async def emit_step(self, step: AgentStep) -> None: ...

    @abstractmethod
    async def disconnect(self) -> None: ...
