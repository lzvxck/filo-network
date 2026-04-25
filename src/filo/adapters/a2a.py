from __future__ import annotations

import structlog

from filo.core.schemas import A2ASkill, Agent, AgentCard, AdapterType

log = structlog.get_logger()


class A2AAdapter:
    """
    Manages a pool of external A2A-protocol agents.
    Fetches AgentCards on startup and registers them as virtual agents in the broker.
    """

    def __init__(self, urls: list[str]) -> None:
        self._urls = urls

    async def startup(self, broker: object) -> None:  # type: ignore[type-arg]
        for url in self._urls:
            try:
                await broker.register_a2a_by_url(url)  # type: ignore[attr-defined]
            except Exception as exc:
                log.warning("a2a.startup.failed", url=url, error=str(exc))

    async def shutdown(self, broker: object) -> None:  # type: ignore[type-arg]
        import httpx
        for agent_id in list(broker._a2a_clients):  # type: ignore[attr-defined]
            client = broker._a2a_clients.pop(agent_id, None)
            if isinstance(client, httpx.AsyncClient):
                await client.aclose()
