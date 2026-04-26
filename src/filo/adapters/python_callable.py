from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from filo.adapters.agent_context import AgentContext
from filo.adapters.base import AgentAdapter
from filo.core.schemas import Agent, AgentStep, MessagePayload, StepKind, Task, TrajectoryStatus


class PythonCallableAdapter(AgentAdapter):
    """Register any async callable as an agent. Useful for evaluators and test fixtures."""

    def __init__(
        self,
        agent: Agent,
        fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    ) -> None:
        self.agent = agent
        self._fn = fn
        self._broker_client = None
        # True when fn signature is fn(input, ctx: AgentContext)
        self._fn_wants_ctx = len(inspect.signature(fn).parameters) >= 2

    async def register(self, broker_url: str) -> None:
        import asyncio
        from filo.broker.client import BrokerClient

        self._broker_client = BrokerClient(broker_url, self.agent)
        await self._broker_client.connect()
        asyncio.ensure_future(self._broker_client.listen(self.receive_task))

    async def receive_task(self, task: Task, trajectory_id: UUID) -> None:
        assert self._broker_client is not None
        ctx = AgentContext(trajectory_id=trajectory_id, _client=self._broker_client)
        if self._fn_wants_ctx:
            result = await self._fn(task.input, ctx)
        else:
            result = await self._fn(task.input)
        step = AgentStep(
            trajectory_id=trajectory_id,
            agent_id=self.agent.id,
            parent_step_id=None,
            step_type=StepKind.MESSAGE,
            payload=MessagePayload(role="assistant", text=str(result)),
        )
        await self.emit_step(step)
        await self._broker_client.complete_trajectory(
            trajectory_id, TrajectoryStatus.COMPLETED
        )

    async def emit_step(self, step: AgentStep) -> None:
        assert self._broker_client is not None
        await self._broker_client.send_step(step)

    async def disconnect(self) -> None:
        if self._broker_client:
            await self._broker_client.close()
