from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from fastapi import WebSocket

from filo.core.hashing import canonical_json, sha256_hex
from filo.core.schemas import AgentStep, StepKind
from filo.storage.repo import Repository


class CaptureMiddleware:
    def __init__(self, repo: Repository) -> None:
        self._repo = repo
        self._on_complete: list[Callable[[UUID], Awaitable[None]]] = []
        self._studio_subscriptions: set[WebSocket] = set()

    async def __call__(self, step: AgentStep) -> AgentStep:
        enriched = self._enrich(step)
        await self._repo.insert_step(enriched)
        await self._repo.put_blob_if_new(enriched)
        await self._broadcast_step(enriched)
        return enriched

    def _enrich(self, step: AgentStep) -> AgentStep:
        update: dict[str, Any] = {}
        if step.step_type == StepKind.TOOL_CALL and step.tool_input_hash is None:
            key = canonical_json(
                {"tool": step.payload.tool_name, "args": step.payload.arguments}  # type: ignore[union-attr]
            )
            update["tool_input_hash"] = sha256_hex(key)
        elif step.step_type == StepKind.OBSERVATION and step.tool_response_hash is None:
            update["tool_response_hash"] = sha256_hex(
                canonical_json(step.payload.output)  # type: ignore[union-attr]
            )
        return step.model_copy(update=update) if update else step

    async def _broadcast_step(self, step: AgentStep) -> None:
        dead: set[WebSocket] = set()
        for ws in self._studio_subscriptions:
            try:
                await ws.send_json(
                    {"type": "step.observed", "step": step.model_dump(mode="json")}
                )
            except Exception:
                dead.add(ws)
        self._studio_subscriptions -= dead

    async def on_trajectory_complete(self, traj_id: UUID) -> None:
        await self._repo.publish_trajectory_event(traj_id, "complete")
        dead: set[WebSocket] = set()
        for ws in self._studio_subscriptions:
            try:
                await ws.send_json(
                    {"type": "trajectory.complete", "trajectory_id": str(traj_id)}
                )
            except Exception:
                dead.add(ws)
        self._studio_subscriptions -= dead
        for callback in self._on_complete:
            await callback(traj_id)

    def subscribe_studio(self, ws: WebSocket) -> None:
        self._studio_subscriptions.add(ws)

    def unsubscribe_studio(self, ws: WebSocket) -> None:
        self._studio_subscriptions.discard(ws)
