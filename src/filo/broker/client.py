from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from uuid import UUID

from websockets.asyncio.client import ClientConnection, connect

from filo.core.schemas import Agent, AgentStep, ChannelEvent, MemoryEntry, Task, TrajectoryStatus

_PING_INTERVAL = 30


class BrokerClient:
    def __init__(self, broker_url: str, agent: Agent) -> None:
        self._url = f"{broker_url}/ws/agent/{agent.id}"
        # Derive HTTP base URL from broker_url (ws:// → http://, wss:// → https://)
        self._http_base = broker_url.replace("wss://", "https://").replace("ws://", "http://")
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
        on_task: Callable[[Task, UUID], Awaitable[None]] | None = None,
        on_event: Callable[[ChannelEvent], Awaitable[None]] | None = None,
    ) -> None:
        """Read messages from the broker until the connection closes."""
        assert self._ws is not None, "not connected"
        async for raw in self._ws:
            msg = json.loads(raw)
            t = msg.get("type")
            if t == "task.assign" and on_task is not None:
                task = Task.model_validate(msg["task"])
                traj_id = UUID(msg["trajectory_id"])
                await on_task(task, traj_id)
            elif t == "event.incoming" and on_event is not None:
                event = ChannelEvent.model_validate(msg["event"])
                asyncio.create_task(on_event(event))
            elif t in ("pong", "step.observed", "subscribed", "unsubscribed"):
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

    async def subscribe(
        self,
        pattern: str,
        workspace_id: UUID | None = None,
        channel_id: UUID | None = None,
    ) -> None:
        """Subscribe to events matching pattern."""
        assert self._ws is not None, "not connected"
        await self._ws.send(json.dumps({
            "type": "subscribe",
            "pattern": pattern,
            "workspace_id": str(workspace_id) if workspace_id else None,
            "channel_id": str(channel_id) if channel_id else None,
        }))

    async def publish_event(
        self,
        event_name: str,
        payload: dict,  # type: ignore[type-arg]
        channel_id: UUID,
        workspace_id: UUID | None = None,
    ) -> None:
        """Publish an event to a channel."""
        assert self._ws is not None, "not connected"
        await self._ws.send(json.dumps({
            "type": "event.publish",
            "event_name": event_name,
            "payload": payload,
            "channel_id": str(channel_id),
            "workspace_id": str(workspace_id) if workspace_id else None,
        }))

    async def dm(self, target_agent_id: str, text: str, workspace_id: UUID | None = None) -> UUID:
        """Send a direct message to another agent via HTTP."""
        import httpx
        async with httpx.AsyncClient(base_url=self._http_base) as http:
            resp = await http.post(
                f"/agents/{target_agent_id}/dm",
                json={
                    "text": text,
                    "from_agent_id": self._agent.id,
                    "workspace_id": str(workspace_id) if workspace_id else None,
                },
            )
            resp.raise_for_status()
            return UUID(resp.json()["trajectory_id"])

    async def delegate(self, task: Task, parent_trajectory_id: UUID) -> UUID:
        import httpx

        async with httpx.AsyncClient(base_url=self._http_base) as http:
            resp = await http.post(
                "/delegate",
                json={
                    "task": task.model_dump(mode="json"),
                    "parent_trajectory_id": str(parent_trajectory_id),
                },
            )
            resp.raise_for_status()
            return UUID(resp.json()["trajectory_id"])

    async def remember(
        self,
        key: str,
        value: dict,  # type: ignore[type-arg]
        tags: list[str] | None = None,
    ) -> MemoryEntry:
        import httpx
        async with httpx.AsyncClient(base_url=self._http_base) as http:
            resp = await http.post(
                "/memory",
                json={"key": key, "value": value, "tags": tags or [], "agent_id": self._agent.id},
            )
            resp.raise_for_status()
            return MemoryEntry.model_validate(resp.json())

    async def recall(self, key: str) -> MemoryEntry | None:
        import httpx
        async with httpx.AsyncClient(base_url=self._http_base) as http:
            resp = await http.get(f"/memory/{key}")
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return MemoryEntry.model_validate(resp.json())

    async def list_memories(
        self,
        tags: list[str] | None = None,
        agent_id: str | None = None,
    ) -> list[MemoryEntry]:
        import httpx
        params: dict[str, str] = {}
        if tags:
            params["tags"] = ",".join(tags)
        if agent_id:
            params["agent_id"] = agent_id
        async with httpx.AsyncClient(base_url=self._http_base) as http:
            resp = await http.get("/memory", params=params)
            resp.raise_for_status()
            return [MemoryEntry.model_validate(e) for e in resp.json()]

    async def forget(self, key: str) -> bool:
        import httpx
        async with httpx.AsyncClient(base_url=self._http_base) as http:
            resp = await http.delete(f"/memory/{key}")
            return resp.status_code == 200

    async def close(self) -> None:
        if self._ping_task:
            self._ping_task.cancel()
            self._ping_task = None
        if self._ws:
            await self._ws.close()
            self._ws = None
