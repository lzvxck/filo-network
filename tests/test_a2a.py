"""Tests for A2A adapter — Feature 3."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import WebSocket

from filo.core.schemas import AdapterType, AgentCard, A2ASkill, TrajectoryStatus
from tests.factories import make_agent, make_task, make_trajectory


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_agent_card(
    name: str = "translator",
    version: str = "1.0",
    url: str = "http://agent.example.com",
    skills: list[dict] | None = None,
) -> dict:
    return {
        "name": name,
        "version": version,
        "url": url,
        "skills": skills or [
            {"id": "translate", "name": "Translate", "description": "Translate text", "tags": ["nlp"]},
        ],
    }


def make_jsonrpc_success(text: str = "result text", state: str = "completed") -> dict:
    return {
        "jsonrpc": "2.0",
        "result": {
            "id": str(uuid4()),
            "status": {"state": state},
            "artifacts": [{"parts": [{"type": "text", "text": text}]}],
        },
    }


def _mock_httpx_client(card_data: dict, rpc_response: dict):
    """Return a mock httpx.AsyncClient that serves an AgentCard and a JSON-RPC response."""
    client = AsyncMock()

    # httpx.Response.json() is synchronous — use MagicMock for response objects
    card_resp = MagicMock()
    card_resp.json.return_value = card_data
    card_resp.raise_for_status = MagicMock()

    rpc_resp = MagicMock()
    rpc_resp.json.return_value = rpc_response
    rpc_resp.raise_for_status = MagicMock()

    client.get = AsyncMock(return_value=card_resp)
    client.post = AsyncMock(return_value=rpc_resp)
    client.aclose = AsyncMock()
    return client


# ── Schema ────────────────────────────────────────────────────────────────────

def test_agent_card_validates():
    card = AgentCard(**make_agent_card())
    assert card.name == "translator"
    assert card.version == "1.0"
    assert len(card.skills) == 1
    assert card.skills[0].id == "translate"


def test_agent_card_skills_to_capabilities():
    card = AgentCard(**make_agent_card(skills=[
        {"id": "search", "name": "Search", "description": "Web search", "tags": []},
        {"id": "summarize", "name": "Summarize", "description": "Summarize text", "tags": []},
    ]))
    caps = [s.id for s in card.skills]
    assert caps == ["search", "summarize"]


def test_agent_card_empty_skills_ok():
    card = AgentCard(name="empty", version="0.1", url="http://x.com", skills=[])
    assert card.skills == []


# ── register_a2a_by_url ───────────────────────────────────────────────────────

async def test_register_a2a_adds_to_agents(broker):
    card = make_agent_card(name="coder", version="2.0")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://coder.example.com")

    assert agent_id in broker._agents
    assert agent_id in broker._a2a_agents
    assert agent_id in broker._a2a_clients


async def test_register_a2a_maps_skills_to_capabilities(broker):
    card = make_agent_card(skills=[
        {"id": "code", "name": "Code", "description": "Write code", "tags": []},
        {"id": "test", "name": "Test", "description": "Write tests", "tags": []},
    ])
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://x.com")

    agent = broker._agents[agent_id]
    assert set(agent.capabilities) == {"code", "test"}


async def test_register_a2a_sets_adapter_type_a2a(broker):
    card = make_agent_card()
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://x.com")

    assert broker._agents[agent_id].adapter_type == AdapterType.A2A


async def test_register_a2a_agent_id_format(broker):
    card = make_agent_card(name="my-agent", version="3.1")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://x.com")

    assert agent_id == "a2a:my-agent:3.1"


async def test_register_a2a_persists_to_db(broker, repo):
    card = make_agent_card(name="db-agent", version="1.0")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://x.com")

    agents = await repo.load_all_agents()
    assert any(a.id == agent_id for a in agents)


async def test_register_a2a_connection_error_raises(broker):
    import httpx
    mock_client = AsyncMock()
    mock_client.get.side_effect = httpx.ConnectError("refused")

    with patch("httpx.AsyncClient", return_value=mock_client):
        with pytest.raises(Exception):
            await broker.register_a2a_by_url("http://unreachable.example.com")


async def test_register_a2a_bad_card_json_raises(broker):
    mock_client = AsyncMock()
    bad_resp = AsyncMock()
    bad_resp.json.return_value = {"invalid": "no name or version"}
    bad_resp.raise_for_status = MagicMock()
    mock_client.get.return_value = bad_resp

    with patch("httpx.AsyncClient", return_value=mock_client):
        with pytest.raises(Exception):
            await broker.register_a2a_by_url("http://bad-card.example.com")


# ── deregister_a2a_agent ──────────────────────────────────────────────────────

async def test_deregister_a2a_removes_from_all_dicts(broker):
    card = make_agent_card(name="bye", version="1.0")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://bye.example.com")

    await broker.deregister_a2a_agent(agent_id)

    assert agent_id not in broker._agents
    assert agent_id not in broker._a2a_agents
    assert agent_id not in broker._a2a_clients


async def test_deregister_a2a_closes_http_client(broker):
    card = make_agent_card(name="close-me", version="1.0")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://close-me.example.com")

    await broker.deregister_a2a_agent(agent_id)
    mock_client.aclose.assert_called_once()


async def test_deregister_nonexistent_a2a_is_safe(broker):
    await broker.deregister_a2a_agent("a2a:ghost:1.0")  # must not raise


# ── dispatch to A2A ───────────────────────────────────────────────────────────

async def test_dispatch_to_a2a_sends_jsonrpc_post(broker, repo):
    card = make_agent_card(name="rpc-agent", version="1.0")
    rpc_resp = make_jsonrpc_success("done!")
    mock_client = _mock_httpx_client(card, rpc_resp)

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://rpc.example.com")

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    task = make_task(assigned_agent_id=None)

    await broker._dispatch_to_a2a(agent_id, task, traj.id)

    mock_client.post.assert_called_once()
    call_kwargs = mock_client.post.call_args
    body = call_kwargs.kwargs.get("json") or call_kwargs.args[1] if len(call_kwargs.args) > 1 else call_kwargs.kwargs["json"]
    assert body["jsonrpc"] == "2.0"
    assert body["method"] == "message/send"
    assert body["params"]["message"]["role"] == "user"


async def test_dispatch_to_a2a_emits_step_to_capture(broker, repo):
    card = make_agent_card(name="step-agent", version="1.0")
    rpc_resp = make_jsonrpc_success("my answer")
    mock_client = _mock_httpx_client(card, rpc_resp)

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://step.example.com")

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    task = make_task(assigned_agent_id=None)

    await broker._dispatch_to_a2a(agent_id, task, traj.id)

    steps = await repo.load_steps(traj.id)
    assert len(steps) == 1
    assert steps[0].payload.text == "my answer"  # type: ignore[union-attr]


async def test_dispatch_to_a2a_marks_trajectory_completed(broker, repo):
    card = make_agent_card(name="done-agent", version="1.0")
    rpc_resp = make_jsonrpc_success("ok", state="completed")
    mock_client = _mock_httpx_client(card, rpc_resp)

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://done.example.com")

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    task = make_task(assigned_agent_id=None)

    await broker._dispatch_to_a2a(agent_id, task, traj.id)

    stored = await repo.load_trajectory(traj.id)
    assert stored.status == TrajectoryStatus.COMPLETED


async def test_dispatch_to_a2a_marks_trajectory_failed_on_error(broker, repo):
    import httpx
    card = make_agent_card(name="fail-agent", version="1.0")
    mock_client = _mock_httpx_client(card, {})
    mock_client.post.side_effect = httpx.ConnectError("timeout")

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://fail.example.com")

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    task = make_task(assigned_agent_id=None)

    await broker._dispatch_to_a2a(agent_id, task, traj.id)

    stored = await repo.load_trajectory(traj.id)
    assert stored.status == TrajectoryStatus.FAILED


async def test_dispatch_to_a2a_agent_state_failed_marks_trajectory_failed(broker, repo):
    card = make_agent_card(name="agent-fail", version="1.0")
    rpc_resp = make_jsonrpc_success("nothing", state="failed")
    mock_client = _mock_httpx_client(card, rpc_resp)

    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://x.example.com")

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    task = make_task(assigned_agent_id=None)

    await broker._dispatch_to_a2a(agent_id, task, traj.id)

    stored = await repo.load_trajectory(traj.id)
    assert stored.status == TrajectoryStatus.FAILED


# ── A2A + capability routing ──────────────────────────────────────────────────

async def test_a2a_agents_participate_in_capability_routing(broker):
    # Register a WS agent with "search"
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="ws-search", capabilities=["search"]), ws)

    # Register an A2A agent with "translate"
    card = make_agent_card(name="translator", version="1.0", skills=[
        {"id": "translate", "name": "Translate", "description": "Translate text", "tags": []}
    ])
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())
    with patch("httpx.AsyncClient", return_value=mock_client):
        a2a_id = await broker.register_a2a_by_url("http://translator.example.com")

    # Task requiring "translate" must go to A2A agent, not WS agent
    task = make_task(assigned_agent_id=None, required_capabilities=["translate"])
    selected = broker._select_agent(task)

    assert selected == a2a_id
    assert selected != "ws-search"


async def test_a2a_agent_not_selected_for_unmatched_capability(broker):
    card = make_agent_card(name="math-a2a", version="1.0", skills=[
        {"id": "math", "name": "Math", "description": "Math", "tags": []}
    ])
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())
    with patch("httpx.AsyncClient", return_value=mock_client):
        await broker.register_a2a_by_url("http://math.example.com")

    task = make_task(assigned_agent_id=None, required_capabilities=["cooking"])
    with pytest.raises(RuntimeError, match="cooking"):
        broker._select_agent(task)


# ── HTTP endpoints ────────────────────────────────────────────────────────────

async def test_post_a2a_register_returns_agent_id(client, broker):
    card = make_agent_card(name="http-a2a", version="1.0")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        resp = await client.post("/a2a/register", json={"url": "http://http-a2a.example.com"})

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "registered"
    assert "agent_id" in data
    assert "http-a2a" in data["agent_id"]


async def test_post_a2a_register_missing_url_returns_422(client):
    resp = await client.post("/a2a/register", json={})
    assert resp.status_code == 422


async def test_post_a2a_register_connection_error_returns_400(client, broker):
    import httpx
    mock_client = AsyncMock()
    mock_client.get.side_effect = httpx.ConnectError("refused")

    with patch("httpx.AsyncClient", return_value=mock_client):
        resp = await client.post("/a2a/register", json={"url": "http://dead.example.com"})

    assert resp.status_code == 400
    assert "Failed" in resp.json()["detail"]


async def test_get_a2a_agents_empty(client):
    resp = await client.get("/a2a/agents")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_get_a2a_agents_lists_registered(client, broker):
    card = make_agent_card(name="listed-a2a", version="1.0")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        await client.post("/a2a/register", json={"url": "http://listed.example.com"})

    resp = await client.get("/a2a/agents")
    assert resp.status_code == 200
    ids = [a["id"] for a in resp.json()]
    assert any("listed-a2a" in aid for aid in ids)


async def test_get_a2a_agents_not_in_ws_agents_list(client, broker):
    """A2A agents appear in /a2a/agents but also in /agents (unified registry)."""
    card = make_agent_card(name="unified-a2a", version="1.0")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        await client.post("/a2a/register", json={"url": "http://unified.example.com"})

    agents_resp = await client.get("/agents")
    a2a_resp = await client.get("/a2a/agents")

    all_ids = [a["id"] for a in agents_resp.json()]
    a2a_ids = [a["id"] for a in a2a_resp.json()]

    # The A2A agent should appear in both /agents (unified) and /a2a/agents
    for aid in a2a_ids:
        assert aid in all_ids


# ── Shutdown cleans up A2A clients ────────────────────────────────────────────

async def test_shutdown_closes_a2a_clients(broker):
    card = make_agent_card(name="shutdown-a2a", version="1.0")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())

    with patch("httpx.AsyncClient", return_value=mock_client):
        await broker.register_a2a_by_url("http://shutdown.example.com")

    await broker.shutdown()

    mock_client.aclose.assert_called_once()
    assert broker._a2a_clients == {}
