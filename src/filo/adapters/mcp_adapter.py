from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from uuid import UUID

import structlog
from fastmcp import FastMCP

if TYPE_CHECKING:
    from filo.broker.server import Broker

log = structlog.get_logger()


class MCPAdapter:
    """
    Exposes connected Filo agents as MCP tools.

    Each registered agent capability becomes a callable MCP tool.  Tool calls
    dispatch a Task to the broker and block (via the SSE queue from Phase 1)
    until the trajectory completes, then return the assistant text.

    Usage
    -----
      adapter = MCPAdapter()
      # In build_app, pass adapter to wire it up:
      app = build_app(broker, mcp_adapter=adapter)
      # Mount point: GET/POST /mcp
    """

    def __init__(self, name: str = "filo", timeout: float = 60.0) -> None:
        self._mcp = FastMCP(name)
        self._broker: Broker | None = None
        self._timeout = timeout
        self._register_static_tools()

    @property
    def mcp(self) -> FastMCP:
        return self._mcp

    async def startup(self, broker: "Broker") -> None:
        self._broker = broker
        log.info("mcp_adapter.started")

    # ── Static tools (always available) ──────────────────────────────────────

    def _register_static_tools(self) -> None:
        adapter = self

        @self._mcp.tool
        async def dispatch(capability: str, prompt: str) -> str:
            """Dispatch a task to any Filo agent that has the given capability.
            Blocks until the agent responds and returns the assistant text."""
            if adapter._broker is None:
                return "error: broker not connected"
            return await adapter._dispatch_and_wait(capability, {"prompt": prompt})

        @self._mcp.tool
        async def list_agents() -> list[dict[str, Any]]:
            """Return all connected agents with their IDs and capabilities."""
            if adapter._broker is None:
                return []
            return [
                {"id": aid, "capabilities": list(a.capabilities)}
                for aid, a in adapter._broker._agents.items()
            ]

    # ── Internal dispatch helpers ─────────────────────────────────────────────

    async def _dispatch_and_wait(
        self,
        capability: str,
        input_data: dict[str, Any],
        timeout: float | None = None,
    ) -> str:
        from filo.core.schemas import Task

        assert self._broker is not None

        task = Task(
            name=capability,
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            input=input_data,
            required_capabilities=[capability],
        )

        try:
            traj_id: UUID = await self._broker.dispatch_task(task)
        except RuntimeError as exc:
            return f"error: {exc}"

        q = self._broker._sse_subscribe(traj_id)
        result_text = ""
        deadline = timeout or self._timeout
        try:
            async with asyncio.timeout(deadline):
                while True:
                    event = await q.get()
                    if event is None:
                        break
                    if event.get("type") == "task.step":
                        result_text = event.get("text", result_text)
        except TimeoutError:
            log.warning("mcp_adapter.dispatch.timeout", traj_id=str(traj_id))
            result_text = f"error: timed out after {deadline}s"
        finally:
            self._broker._sse_unsubscribe(traj_id, q)

        return result_text
