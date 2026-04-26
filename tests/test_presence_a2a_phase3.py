"""Phase 3 tests: Persistent Agent Presence + Full A2A."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from filo.broker.server import _seed_defaults, build_app
from filo.core.schemas import (
    AdapterType,
    Agent,
    AgentPresence,
    AgentStatus,
    A2APushConfig,
    ChannelEvent,
    Task,
    TrajectoryStatus,
)
from tests.factories import make_task


@pytest_asyncio.fixture
async def seeded_client(broker):
    await _seed_defaults(broker)
    app = build_app(broker)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# ── Presence unit tests (broker-level) ───────────────────────────────────────

@pytest.mark.asyncio
async def test_agent_online_on_connect(broker):
    ws = AsyncMock()
    agent = Agent(id="a1", name="a1", adapter_type=AdapterType.PYTHON_CALLABLE)
    await broker.register_agent(agent, ws)

    p = broker._presence.get("a1")
    assert p is not None
    assert p.status == AgentStatus.online


@pytest.mark.asyncio
async def test_agent_offline_on_disconnect(broker):
    ws = AsyncMock()
    agent = Agent(id="a1", name="a1", adapter_type=AdapterType.PYTHON_CALLABLE)
    await broker.register_agent(agent, ws)
    await broker.deregister_agent("a1")

    p = broker._presence.get("a1")
    assert p is not None
    assert p.status == AgentStatus.offline


@pytest.mark.asyncio
async def test_agent_busy_when_trajectory_running(broker):
    await _seed_defaults(broker)

    ws = AsyncMock()
    agent = Agent(id="a1", name="a1", adapter_type=AdapterType.PYTHON_CALLABLE)
    await broker.register_agent(agent, ws)

    task = make_task(assigned_agent_id="a1")
    await broker.dispatch_task(task)

    p = broker._presence.get("a1")
    assert p is not None
    assert p.status == AgentStatus.busy
    assert p.active_trajectories >= 1


@pytest.mark.asyncio
async def test_agent_online_when_all_trajectories_complete(broker):
    await _seed_defaults(broker)

    ws = AsyncMock()
    agent = Agent(id="a1", name="a1", adapter_type=AdapterType.PYTHON_CALLABLE)
    await broker.register_agent(agent, ws)

    task = make_task(assigned_agent_id="a1")
    traj_id = await broker.dispatch_task(task)

    await broker.complete_trajectory(traj_id, TrajectoryStatus.COMPLETED)

    p = broker._presence.get("a1")
    assert p is not None
    assert p.status == AgentStatus.online
    assert p.active_trajectories == 0


# ── Presence API endpoints ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_presence_endpoint_returns_all_agents(seeded_client, broker):
    ws1 = AsyncMock()
    ws2 = AsyncMock()
    await broker.register_agent(Agent(id="ag1", name="ag1", adapter_type=AdapterType.PYTHON_CALLABLE), ws1)
    await broker.register_agent(Agent(id="ag2", name="ag2", adapter_type=AdapterType.PYTHON_CALLABLE), ws2)

    resp = await seeded_client.get("/presence")
    assert resp.status_code == 200
    ids = [p["agent_id"] for p in resp.json()]
    assert "ag1" in ids
    assert "ag2" in ids


@pytest.mark.asyncio
async def test_presence_single_agent_endpoint(seeded_client, broker):
    ws = AsyncMock()
    await broker.register_agent(Agent(id="solo", name="solo", adapter_type=AdapterType.PYTHON_CALLABLE), ws)

    resp = await seeded_client.get("/agents/solo/presence")
    assert resp.status_code == 200
    data = resp.json()
    assert data["agent_id"] == "solo"
    assert data["status"] == "online"


@pytest.mark.asyncio
async def test_presence_unknown_agent_returns_404(seeded_client):
    resp = await seeded_client.get("/agents/ghost/presence")
    assert resp.status_code == 404


# ── Direct message ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_direct_message_creates_trajectory(seeded_client, broker):
    ws = AsyncMock()
    await broker.register_agent(Agent(id="target", name="target", adapter_type=AdapterType.PYTHON_CALLABLE), ws)

    resp = await seeded_client.post("/agents/target/dm", json={"text": "hello", "from_agent_id": "planner"})
    assert resp.status_code == 200
    data = resp.json()
    assert "trajectory_id" in data
    UUID(data["trajectory_id"])  # must be valid UUID


@pytest.mark.asyncio
async def test_direct_message_routes_to_target_agent(seeded_client, broker):
    ws = AsyncMock()
    await broker.register_agent(Agent(id="summarizer", name="summarizer", adapter_type=AdapterType.PYTHON_CALLABLE), ws)

    await seeded_client.post("/agents/summarizer/dm", json={"text": "summarize this"})

    ws.send_json.assert_called_once()
    call = ws.send_json.call_args[0][0]
    assert call["type"] == "task.assign"
    assert call["task"]["input"]["message"] == "summarize this"


@pytest.mark.asyncio
async def test_direct_message_unknown_agent_returns_503(seeded_client):
    resp = await seeded_client.post("/agents/nobody/dm", json={"text": "hello"})
    assert resp.status_code == 503


# ── A2A push notifications ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a2a_push_notification_registered(seeded_client, broker):
    ws = AsyncMock()
    await broker.register_agent(Agent(id="w1", name="w1", adapter_type=AdapterType.PYTHON_CALLABLE), ws)
    task = make_task(assigned_agent_id="w1")
    traj_id = await broker.dispatch_task(task)

    resp = await seeded_client.post(
        f"/a2a/tasks/{traj_id}/push-notification",
        json={"url": "http://hook.test/notify"},
    )
    assert resp.status_code == 200
    assert resp.json()["url"] == "http://hook.test/notify"
    assert traj_id in broker._push_configs


@pytest.mark.asyncio
async def test_a2a_push_notification_get(seeded_client, broker):
    ws = AsyncMock()
    await broker.register_agent(Agent(id="w1", name="w1", adapter_type=AdapterType.PYTHON_CALLABLE), ws)
    task = make_task(assigned_agent_id="w1")
    traj_id = await broker.dispatch_task(task)
    broker._push_configs[traj_id] = A2APushConfig(url="http://hook.test/notify")

    resp = await seeded_client.get(f"/a2a/tasks/{traj_id}/push-notification")
    assert resp.status_code == 200
    assert resp.json()["url"] == "http://hook.test/notify"


@pytest.mark.asyncio
async def test_a2a_push_notification_removed(seeded_client, broker):
    ws = AsyncMock()
    await broker.register_agent(Agent(id="w1", name="w1", adapter_type=AdapterType.PYTHON_CALLABLE), ws)
    task = make_task(assigned_agent_id="w1")
    traj_id = await broker.dispatch_task(task)
    broker._push_configs[traj_id] = A2APushConfig(url="http://hook.test/notify")

    resp = await seeded_client.delete(f"/a2a/tasks/{traj_id}/push-notification")
    assert resp.status_code == 200
    assert resp.json()["status"] == "deleted"
    assert traj_id not in broker._push_configs


@pytest.mark.asyncio
async def test_a2a_push_notification_called_on_complete(broker):
    await _seed_defaults(broker)

    ws = AsyncMock()
    await broker.register_agent(Agent(id="w1", name="w1", adapter_type=AdapterType.PYTHON_CALLABLE), ws)
    task = make_task(assigned_agent_id="w1")
    traj_id = await broker.dispatch_task(task)

    called_with: list[dict] = []

    async def fake_webhook(traj_id, status, cfg):
        called_with.append({"traj_id": traj_id, "status": status, "url": cfg.url})

    broker._push_configs[traj_id] = A2APushConfig(url="http://hook.test/notify")

    import asyncio
    with patch.object(broker, "_call_push_webhook", side_effect=fake_webhook):
        await broker.complete_trajectory(traj_id, TrajectoryStatus.COMPLETED)
        await asyncio.sleep(0)  # let the create_task coroutine run

    assert len(called_with) == 1
    assert called_with[0]["url"] == "http://hook.test/notify"
    assert called_with[0]["status"] == TrajectoryStatus.COMPLETED


# ── Agent card ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_agent_card_endpoint(seeded_client):
    resp = await seeded_client.get("/.well-known/agent.json")
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Filo Broker"
    assert data["version"] == "1.0"
    assert "skills" in data


@pytest.mark.asyncio
async def test_well_known_agent_json_capabilities(seeded_client):
    resp = await seeded_client.get("/.well-known/agent.json")
    caps = resp.json()["capabilities"]
    assert caps.get("streaming") is True
    assert caps.get("push_notifications") is True
    assert caps.get("state_transition_history") is True


# ── BrokerClient.dm ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_broker_client_dm():
    from filo.broker.client import BrokerClient
    from unittest.mock import patch, AsyncMock
    import httpx

    agent = Agent(id="planner", name="planner", adapter_type=AdapterType.PYTHON_CALLABLE)
    client = BrokerClient("ws://localhost:8700", agent)

    mock_resp = MagicMock()
    mock_resp.json.return_value = {"trajectory_id": str(uuid4())}
    mock_resp.raise_for_status = MagicMock()

    mock_http = AsyncMock()
    mock_http.post = AsyncMock(return_value=mock_resp)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=False)

    with patch("httpx.AsyncClient", return_value=mock_http):
        traj_id = await client.dm("summarizer", "please summarize", workspace_id=uuid4())

    assert isinstance(traj_id, UUID)
    mock_http.post.assert_called_once()
    call_url = mock_http.post.call_args[0][0]
    assert call_url == "/agents/summarizer/dm"
    body = mock_http.post.call_args[1]["json"]
    assert body["text"] == "please summarize"
    assert body["from_agent_id"] == "planner"
