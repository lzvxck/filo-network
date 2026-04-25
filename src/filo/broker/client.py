from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from uuid import UUID

from websockets.asyncio.client import ClientConnection, connect

from filo.core.schemas import Agent, AgentStep, Task, TrajectoryStatus

_PING_INTERVAL = 30


class BrokerClient:
    def __init__(self, broker_url: str, agent: Agent) -> None:
        self._url = f"{broker_url}/ws/agent/{agent.id}"
        self._agent = agent
        self._ws: ClientConnection | None = None
        self._ping_task: asyncio.Task | None = None  # type: ignore[type-arg]

    async def connect(self) -> None:
        self._ws = await connect(self._url)
        await self._ws.send(json.dumps({"agent": self._agent.model_dump(mode="json")}))
        self._ping_task = asyncio.create_task(self._ping_loop())

    async def _ping_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(_PING_INTERVAL)
                if self._ws is None:
                    break
                await self._ws.send(json.dumps({"type": "ping"}))
        except Exception:
            pass

    async def listen(
        self,
        on_task: Callable[[Task, UUID], Awaitable[None]],
    ) -> None:
        """Read messages from the broker until the connection closes."""
        assert self._ws is not None, "not connected"
        async for raw in self._ws:
            msg = json.loads(raw)
            t = msg.get("type")
            if t == "task.assign":
                task = Task.model_validate(msg["task"])
                traj_id = UUID(msg["trajectory_id"])
                await on_task(task, traj_id)
            elif t in ("pong", "step.observed"):
                pass  # server-sent, no action needed

    async def send_step(self, step: AgentStep) -> None:
        assert self._ws is not None, "not connected"
        await self._ws.send(
            json.dumps({"type": "step", "step": step.model_dump(mode="json")})
        )

    async def complete_trajectory(
        self, traj_id: UUID, status: TrajectoryStatus
    ) -> None:
        assert self._ws is not None, "not connected"
        await self._ws.send(
            json.dumps(
                {
                    "type": "trajectory.complete",
                    "trajectory_id": str(traj_id),
                    "status": status.value,
                }
            )
        )

    async def close(self) -> None:
        if self._ping_task:
            self._ping_task.cancel()
            self._ping_task = None
        if self._ws:
            await self._ws.close()
            self._ws = None
