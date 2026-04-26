"""Phase 2 tests: Event System + Wildcard Routing."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from filo.broker.server import _seed_defaults, build_app
from filo.core.event_router import EventRouter, pattern_matches
from filo.core.schemas import (
    AdapterType,
    Agent,
    ChannelEvent,
    EventSubscription,
)
from filo.adapters.worker_agent import EventContext, WorkerAgent, on_direct, on_event


@pytest_asyncio.fixture
async def seeded_client(broker):
    await _seed_defaults(broker)
    app = build_app(broker)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# ── Pattern matching — pure unit tests ───────────────────────────────────────

def test_pattern_matches_exact():
    assert pattern_matches("code.review", "code.review") is True
    assert pattern_matches("code.review", "code.fix") is False


def test_pattern_matches_single_wildcard():
    assert pattern_matches("code.*", "code.review") is True
    assert pattern_matches("code.*", "code.fix") is True
    assert pattern_matches("code.*", "code.review.deep") is False  # * = one segment only
    assert pattern_matches("*.error", "app.error") is True
    assert pattern_matches("*.error", "app.warning") is False


def test_pattern_matches_multi_segment_wildcard():
    assert pattern_matches("workflow.*.start", "workflow.deploy.start") is True
    assert pattern_matches("workflow.*.start", "workflow.test.start") is True
    assert pattern_matches("workflow.*.start", "workflow.deploy.stop") is False
    assert pattern_matches("workflow.*.start", "workflow.start") is False


def test_pattern_no_match():
    assert pattern_matches("code.*", "infra.review") is False
    assert pattern_matches("a.b.c", "a.b") is False
    assert pattern_matches("a.b", "a.b.c") is False


def test_pattern_double_star_matches_all():
    assert pattern_matches("**", "code.review") is True
    assert pattern_matches("**", "a") is True
    assert pattern_matches("**", "a.b.c.d.e") is True
    assert pattern_matches("code.**", "code.review.deep") is True
    assert pattern_matches("code.**", "infra.review") is False


# ── EventRouter unit tests ────────────────────────────────────────────────────

def _make_sub(agent_id: str, pattern: str, workspace_id: UUID | None = None) -> EventSubscription:
    return EventSubscription(
        agent_id=agent_id,
        workspace_id=workspace_id or uuid4(),
        pattern=pattern,
    )


def _make_event(event_name: str, workspace_id: UUID | None = None, channel_id: UUID | None = None) -> ChannelEvent:
    ws_id = workspace_id or uuid4()
    return ChannelEvent(
        workspace_id=ws_id,
        channel_id=channel_id or uuid4(),
        event_name=event_name,
    )


def test_event_router_routes_to_matching_subscriber():
    ws_id = uuid4()
    router = EventRouter()
    sub = EventSubscription(agent_id="agent-1", workspace_id=ws_id, pattern="code.*")
    router.add(sub)

    event = _make_event("code.review", workspace_id=ws_id)
    matched = router.route(event)
    assert "agent-1" in matched


def test_event_router_multiple_subscribers_same_pattern():
    ws_id = uuid4()
    router = EventRouter()
    router.add(EventSubscription(agent_id="a1", workspace_id=ws_id, pattern="code.*"))
    router.add(EventSubscription(agent_id="a2", workspace_id=ws_id, pattern="code.*"))

    event = _make_event("code.review", workspace_id=ws_id)
    matched = router.route(event)
    assert set(matched) == {"a1", "a2"}


def test_event_router_no_match_returns_empty():
    ws_id = uuid4()
    router = EventRouter()
    router.add(EventSubscription(agent_id="a1", workspace_id=ws_id, pattern="code.*"))

    event = _make_event("infra.deploy", workspace_id=ws_id)
    assert router.route(event) == []


def test_event_router_workspace_isolation():
    ws1 = uuid4()
    ws2 = uuid4()
    router = EventRouter()
    router.add(EventSubscription(agent_id="a1", workspace_id=ws1, pattern="**"))

    # Event in ws2 must not reach a1 subscribed to ws1
    event = _make_event("anything", workspace_id=ws2)
    assert router.route(event) == []


def test_event_router_remove_agent_clears_all_subs():
    ws_id = uuid4()
    router = EventRouter()
    router.add(EventSubscription(agent_id="a1", workspace_id=ws_id, pattern="code.*"))
    router.add(EventSubscription(agent_id="a1", workspace_id=ws_id, pattern="infra.*"))
    router.add(EventSubscription(agent_id="a2", workspace_id=ws_id, pattern="**"))

    router.remove_agent("a1")

    event = _make_event("code.review", workspace_id=ws_id)
    matched = router.route(event)
    assert "a1" not in matched
    assert "a2" in matched


# ── Repo tests ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_subscribe_persisted_to_db(repo):
    ws_id = uuid4()
    sub = EventSubscription(agent_id="test-agent", workspace_id=ws_id, pattern="code.*")
    created = await repo.create_subscription(sub)
    assert created.id == sub.id

    loaded = await repo.get_subscription(sub.id)
    assert loaded is not None
    assert loaded.agent_id == "test-agent"
    assert loaded.pattern == "code.*"


@pytest.mark.asyncio
async def test_unsubscribe_removes_from_db(repo):
    ws_id = uuid4()
    sub = EventSubscription(agent_id="a1", workspace_id=ws_id, pattern="**")
    await repo.create_subscription(sub)

    await repo.delete_subscription(sub.id)
    loaded = await repo.get_subscription(sub.id)
    assert loaded is None


@pytest.mark.asyncio
async def test_delete_subscriptions_by_agent(repo):
    ws_id = uuid4()
    await repo.create_subscription(EventSubscription(agent_id="a1", workspace_id=ws_id, pattern="code.*"))
    await repo.create_subscription(EventSubscription(agent_id="a1", workspace_id=ws_id, pattern="infra.*"))
    await repo.create_subscription(EventSubscription(agent_id="a2", workspace_id=ws_id, pattern="**"))

    await repo.delete_subscriptions_by_agent("a1")

    all_subs = await repo.list_subscriptions()
    agent_ids = [s.agent_id for s in all_subs]
    assert "a1" not in agent_ids
    assert "a2" in agent_ids


@pytest.mark.asyncio
async def test_publish_event_persisted(repo):
    ws_id = uuid4()
    ch_id = uuid4()
    event = ChannelEvent(
        workspace_id=ws_id,
        channel_id=ch_id,
        event_name="code.review",
        payload={"pr": 42},
    )
    await repo.insert_event(event)

    events = await repo.list_events(ch_id)
    assert len(events) == 1
    assert events[0].event_name == "code.review"
    assert events[0].payload == {"pr": 42}


# ── Broker method tests ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_publish_event_fans_out_to_subscribed_agents(broker):
    ws_id = uuid4()
    ch_id = uuid4()

    mock_ws = AsyncMock()
    agent = Agent(id="listener", name="listener", adapter_type=AdapterType.PYTHON_CALLABLE)
    broker._connections["listener"] = mock_ws
    broker._agents["listener"] = agent

    await broker.subscribe_agent("listener", ws_id, None, "code.*")

    event = ChannelEvent(workspace_id=ws_id, channel_id=ch_id, event_name="code.review")
    await broker.publish_event(event)

    mock_ws.send_json.assert_called_once()
    call = mock_ws.send_json.call_args[0][0]
    assert call["type"] == "event.incoming"
    assert call["event"]["event_name"] == "code.review"


@pytest.mark.asyncio
async def test_publish_event_ignores_unsubscribed_agents(broker):
    ws_id = uuid4()
    ch_id = uuid4()

    mock_ws = AsyncMock()
    agent = Agent(id="bystander", name="bystander", adapter_type=AdapterType.PYTHON_CALLABLE)
    broker._connections["bystander"] = mock_ws
    broker._agents["bystander"] = agent

    # Subscribe to a different pattern — should NOT receive this event
    await broker.subscribe_agent("bystander", ws_id, None, "infra.*")

    event = ChannelEvent(workspace_id=ws_id, channel_id=ch_id, event_name="code.review")
    await broker.publish_event(event)

    mock_ws.send_json.assert_not_called()


# ── API endpoint tests ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_subscribe_endpoint(seeded_client):
    resp = await seeded_client.post("/subscriptions", json={
        "agent_id": "my-agent",
        "pattern": "code.*",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["agent_id"] == "my-agent"
    assert data["pattern"] == "code.*"
    assert "id" in data


@pytest.mark.asyncio
async def test_unsubscribe_endpoint(seeded_client):
    resp = await seeded_client.post("/subscriptions", json={
        "agent_id": "temp-agent",
        "pattern": "**",
    })
    sub_id = resp.json()["id"]

    del_resp = await seeded_client.delete(f"/subscriptions/{sub_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["status"] == "deleted"


@pytest.mark.asyncio
async def test_list_subscriptions_endpoint(seeded_client):
    await seeded_client.post("/subscriptions", json={"agent_id": "ag1", "pattern": "a.*"})
    await seeded_client.post("/subscriptions", json={"agent_id": "ag1", "pattern": "b.*"})
    await seeded_client.post("/subscriptions", json={"agent_id": "ag2", "pattern": "c.*"})

    resp = await seeded_client.get("/subscriptions?agent_id=ag1")
    assert resp.status_code == 200
    patterns = [s["pattern"] for s in resp.json()]
    assert "a.*" in patterns
    assert "b.*" in patterns
    assert "c.*" not in patterns


@pytest.mark.asyncio
async def test_publish_event_endpoint(seeded_client):
    ch_resp = await seeded_client.get("/channels")
    ch_id = ch_resp.json()[0]["id"]

    resp = await seeded_client.post("/events", json={
        "channel_id": ch_id,
        "event_name": "code.review",
        "payload": {"pr": 99},
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["event_name"] == "code.review"
    assert data["payload"]["pr"] == 99


@pytest.mark.asyncio
async def test_event_history_endpoint(seeded_client):
    ch_resp = await seeded_client.get("/channels")
    ch_id = ch_resp.json()[0]["id"]

    await seeded_client.post("/events", json={"channel_id": ch_id, "event_name": "deploy.start"})
    await seeded_client.post("/events", json={"channel_id": ch_id, "event_name": "deploy.end"})

    resp = await seeded_client.get(f"/events?channel_id={ch_id}")
    assert resp.status_code == 200
    names = [e["event_name"] for e in resp.json()]
    assert "deploy.start" in names
    assert "deploy.end" in names


# ── BrokerClient unit tests ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_broker_client_subscribe():
    from filo.broker.client import BrokerClient

    agent = Agent(id="c1", name="c1", adapter_type=AdapterType.PYTHON_CALLABLE)
    client = BrokerClient("ws://localhost:8700", agent)
    mock_ws = AsyncMock()
    client._ws = mock_ws

    ws_id = uuid4()
    await client.subscribe("code.*", workspace_id=ws_id)

    mock_ws.send.assert_called_once()
    sent = json.loads(mock_ws.send.call_args[0][0])
    assert sent["type"] == "subscribe"
    assert sent["pattern"] == "code.*"
    assert sent["workspace_id"] == str(ws_id)


@pytest.mark.asyncio
async def test_broker_client_publish_event():
    from filo.broker.client import BrokerClient

    agent = Agent(id="c2", name="c2", adapter_type=AdapterType.PYTHON_CALLABLE)
    client = BrokerClient("ws://localhost:8700", agent)
    mock_ws = AsyncMock()
    client._ws = mock_ws

    ch_id = uuid4()
    await client.publish_event("code.review", {"pr": 1}, channel_id=ch_id)

    mock_ws.send.assert_called_once()
    sent = json.loads(mock_ws.send.call_args[0][0])
    assert sent["type"] == "event.publish"
    assert sent["event_name"] == "code.review"
    assert sent["channel_id"] == str(ch_id)


# ── WorkerAgent decorator tests ───────────────────────────────────────────────

def test_worker_agent_on_event_decorator_marks_method():
    class MyAgent(WorkerAgent):
        agent_id = "my-agent"

        @on_event("code.*")
        async def handle_code(self, ctx):
            pass

    agent = MyAgent()
    handlers = agent._collect_handlers()
    assert "code.*" in handlers


def test_worker_agent_on_direct_decorator_marks_method():
    class MyAgent(WorkerAgent):
        agent_id = "my-agent"

        @on_direct()
        async def handle_dm(self, ctx):
            pass

    agent = MyAgent()
    handlers = agent._collect_handlers()
    assert "__direct__" in handlers


def test_worker_agent_on_event_decorator_routes_correctly():
    ws_id = uuid4()
    ch_id = uuid4()
    received: list[str] = []

    class MyAgent(WorkerAgent):
        agent_id = "routing-agent"

        @on_event("code.*")
        async def handle_code(self, ctx: EventContext) -> None:
            received.append(ctx.event.event_name)

    agent = MyAgent()
    handlers = agent._collect_handlers()
    # Simulate routing: pattern "code.*" matches "code.review"
    event = ChannelEvent(workspace_id=ws_id, channel_id=ch_id, event_name="code.review")
    matched = [p for p in handlers if pattern_matches(p, event.event_name)]
    assert "code.*" in matched
    # Non-matching
    event2 = ChannelEvent(workspace_id=ws_id, channel_id=ch_id, event_name="infra.deploy")
    matched2 = [p for p in handlers if pattern_matches(p, event2.event_name)]
    assert "code.*" not in matched2
