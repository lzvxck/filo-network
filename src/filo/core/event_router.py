"""Pure event routing logic — no I/O, no side effects."""
from __future__ import annotations

from filo.core.schemas import ChannelEvent, EventSubscription


def pattern_matches(pattern: str, event_name: str) -> bool:
    """
    Wildcard pattern matching for event names (dot-separated segments).

    Rules:
      *   matches exactly one segment (no dots)
      **  matches zero or more segments (anywhere)
      Exact string matches its segment.

    Examples:
      "code.*"           matches "code.review", "code.fix"
      "*.error"          matches "app.error", "broker.error"
      "workflow.*.start" matches "workflow.deploy.start"
      "**"               matches everything
    """
    if pattern == "**":
        return True

    p_parts = pattern.split(".")
    e_parts = event_name.split(".")

    def _match(pp: list[str], ep: list[str]) -> bool:
        if not pp and not ep:
            return True
        if pp and pp[0] == "**":
            # ** eats zero or more segments from ep
            for i in range(len(ep) + 1):
                if _match(pp[1:], ep[i:]):
                    return True
            return False
        if not pp or not ep:
            return False
        if pp[0] == "*" or pp[0] == ep[0]:
            return _match(pp[1:], ep[1:])
        return False

    return _match(p_parts, e_parts)


class EventRouter:
    """In-memory routing table: subscriptions → matched agent_ids."""

    def __init__(self) -> None:
        self._subs: list[EventSubscription] = []

    def add(self, sub: EventSubscription) -> None:
        self._subs.append(sub)

    def remove(self, agent_id: str, pattern: str) -> None:
        self._subs = [
            s for s in self._subs
            if not (s.agent_id == agent_id and s.pattern == pattern)
        ]

    def remove_by_id(self, sub_id: str) -> None:
        self._subs = [s for s in self._subs if str(s.id) != sub_id]

    def remove_agent(self, agent_id: str) -> None:
        self._subs = [s for s in self._subs if s.agent_id != agent_id]

    def route(self, event: ChannelEvent) -> list[str]:
        """Return deduplicated list of agent_ids whose subscription matches this event."""
        matched: list[str] = []
        for sub in self._subs:
            if sub.workspace_id != event.workspace_id:
                continue
            if sub.channel_id is not None and sub.channel_id != event.channel_id:
                continue
            if pattern_matches(sub.pattern, event.event_name):
                if sub.agent_id not in matched:
                    matched.append(sub.agent_id)
        return matched
