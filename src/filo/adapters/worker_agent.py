"""WorkerAgent — OpenAgents-style decorator-based agent."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Callable
from uuid import UUID

from filo.broker.client import BrokerClient
from filo.core.event_router import pattern_matches
from filo.core.schemas import (
    AdapterType,
    Agent,
    AgentStep,
    ChannelEvent,
    MessagePayload,
    StepKind,
    Task,
    TrajectoryStatus,
)


# ── Decorators ────────────────────────────────────────────────────────────────

def on_event(pattern: str) -> Callable:
    """Mark a WorkerAgent method as an event handler for the given pattern."""
    def decorator(fn: Callable) -> Callable:
        fn._filo_event_pattern = pattern
        return fn
    return decorator


def on_direct() -> Callable:
    """Mark a WorkerAgent method as a handler for direct task messages."""
    def decorator(fn: Callable) -> Callable:
        fn._filo_event_pattern = "__direct__"
        return fn
    return decorator


def on_channel_mention() -> Callable:
    """Mark a WorkerAgent method as a handler for @mentions in channels."""
    def decorator(fn: Callable) -> Callable:
        fn._filo_event_pattern = "__mention__"
        return fn
    return decorator


# ── EventContext ──────────────────────────────────────────────────────────────

@dataclass
class EventContext:
    event: ChannelEvent
    _client: BrokerClient
    _agent_id: str
    trajectory_id: UUID | None = None

    async def reply(self, text: str) -> None:
        """Send a text reply. Requires trajectory_id to be set."""
        if self.trajectory_id is None:
            return
        step = AgentStep(
            trajectory_id=self.trajectory_id,
            agent_id=self._agent_id,
            step_type=StepKind.MESSAGE,
            payload=MessagePayload(role="assistant", text=text),
        )
        await self._client.send_step(step)

    async def publish(self, event_name: str, payload: dict) -> None:  # type: ignore[type-arg]
        """Publish a follow-up event to the same channel."""
        await self._client.publish_event(
            event_name=event_name,
            payload=payload,
            channel_id=self.event.channel_id,
            workspace_id=self.event.workspace_id,
        )


# ── WorkerAgent ───────────────────────────────────────────────────────────────

class WorkerAgent:
    """
    Base class for event-driven agents.

    Usage::

        class MyAgent(WorkerAgent):
            agent_id = "my-agent"
            capabilities = ["chat"]

            @on_event("code.*")
            async def handle_code(self, ctx: EventContext) -> None:
                await ctx.reply(f"Handling {ctx.event.event_name}")

            @on_direct()
            async def handle_task(self, ctx: EventContext) -> None:
                await ctx.reply("Got a direct message")

        asyncio.run(MyAgent().start("ws://localhost:8700"))
    """

    agent_id: str = "worker-agent"
    capabilities: list[str] = []
    adapter_type: AdapterType = AdapterType.PYTHON_CALLABLE

    def _collect_handlers(self) -> dict[str, Any]:
        handlers: dict[str, Any] = {}
        for name in dir(self.__class__):
            method = getattr(self, name, None)
            if callable(method) and hasattr(method, "_filo_event_pattern"):
                handlers[method._filo_event_pattern] = method
        return handlers

    async def start(
        self,
        broker_url: str,
        workspace_id: UUID | None = None,
        channel_id: UUID | None = None,
    ) -> None:
        agent = Agent(
            id=self.agent_id,
            name=self.agent_id,
            adapter_type=self.adapter_type,
            capabilities=self.capabilities,
        )
        client = BrokerClient(broker_url, agent)
        await client.connect()

        handlers = self._collect_handlers()
        direct_handler = handlers.pop("__direct__", None)
        handlers.pop("__mention__", None)  # reserved for Phase 3

        # Subscribe to all event patterns
        for pattern in handlers:
            await client.subscribe(pattern, workspace_id=workspace_id, channel_id=channel_id)

        async def on_task(task: Task, traj_id: UUID) -> None:
            if direct_handler is None:
                return
            dummy_event = ChannelEvent(
                workspace_id=workspace_id or UUID(int=0),
                channel_id=channel_id or UUID(int=0),
                event_name="__direct__",
                payload=task.input,
                source_agent_id="user",
            )
            ctx = EventContext(
                event=dummy_event,
                _client=client,
                _agent_id=self.agent_id,
                trajectory_id=traj_id,
            )
            await direct_handler(ctx)
            await client.complete_trajectory(traj_id, TrajectoryStatus.COMPLETED)

        async def on_event(event: ChannelEvent) -> None:
            for pattern, handler in handlers.items():
                if pattern_matches(pattern, event.event_name):
                    ctx = EventContext(
                        event=event,
                        _client=client,
                        _agent_id=self.agent_id,
                        trajectory_id=None,
                    )
                    await handler(ctx)

        try:
            await client.listen(on_task=on_task, on_event=on_event)
        finally:
            await client.close()
