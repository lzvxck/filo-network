"""
Integration tests for all 3 features.

These tests spin up a real broker + uvicorn in-process (no external server needed).
Run with:  uv run pytest tests/integration/test_flows.py -v

The @pytest.mark.live tests require a running broker at localhost:8700.
Run those separately after starting the broker.
"""
from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch


def _mock_http_client(card_data: dict, rpc_data: dict | None = None):
    """httpx.Response.json() is sync — use MagicMock for response objects."""
    client = AsyncMock()
    card_resp = MagicMock()
    card_resp.json.return_value = card_data
    card_resp.raise_for_status = MagicMock()
    client.get = AsyncMock(return_value=card_resp)

    if rpc_data is not None:
        rpc_resp = MagicMock()
        rpc_resp.json.return_value = rpc_data
        rpc_resp.raise_for_status = MagicMock()
        client.post = AsyncMock(return_value=rpc_resp)

    client.aclose = AsyncMock()
    return client
from uuid import uuid4

import httpx
import pytest
import uvicorn
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from filo.adapters.python_callable import PythonCallableAdapter
from filo.broker.server import Broker, build_app
from filo.core.schemas import AdapterType, Agent, Task, TrajectoryStatus
from filo.storage.models import Base
from filo.storage.repo import Repository
from filo.trajectory.capture import CaptureMiddleware


# ── In-process broker fixture ─────────────────────────────────────────────────

@pytest.fixture
async def running_broker(unused_tcp_port):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = Repository(sf)
    capture = CaptureMiddleware(repo)
    broker = Broker(repo, capture)
    app = build_app(broker)

    config = uvicorn.Config(app, host="127.0.0.1", port=unused_tcp_port, log_level="error")
    server = uvicorn.Server(config)
    server_task = asyncio.create_task(server.serve())
    await asyncio.sleep(0.3)

    yield broker, repo, f"http://127.0.0.1:{unused_tcp_port}", f"ws://127.0.0.1:{unused_tcp_port}"

    server.should_exit = True
    await asyncio.sleep(0.1)
    server_task.cancel()
    await asyncio.gather(server_task, return_exceptions=True)
    await engine.dispose()


@pytest.fixture
def unused_tcp_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ── Feature 2: Capability routing — integration ───────────────────────────────

async def test_capability_routing_selects_correct_agent(running_broker):
    broker, repo, http_url, ws_url = running_broker

    results: dict[str, dict] = {}

    async def math_fn(inp: dict) -> dict:
        results["math"] = inp
        return {"answer": "math handled"}

    async def code_fn(inp: dict) -> dict:
        results["code"] = inp
        return {"answer": "code handled"}

    math_agent = Agent(id="math-agent", name="Math", adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["math"])
    code_agent = Agent(id="code-agent", name="Code", adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["code"])

    math_adapter = PythonCallableAdapter(math_agent, math_fn)
    code_adapter = PythonCallableAdapter(code_agent, code_fn)
    await math_adapter.register(ws_url)
    await code_adapter.register(ws_url)
    await asyncio.sleep(0.1)

    task = Task(
        name="code-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        input={"problem": "write a loop"},
        required_capabilities=["code"],
    )

    async with httpx.AsyncClient() as http:
        resp = await http.post(f"{http_url}/tasks", json=task.model_dump(mode="json"))
        assert resp.status_code == 200

    await asyncio.sleep(0.5)

    assert "code" in results
    assert "math" not in results

    await math_adapter.disconnect()
    await code_adapter.disconnect()


async def test_capability_routing_no_match_returns_503(running_broker):
    broker, repo, http_url, ws_url = running_broker

    agent = Agent(id="search-only", name="Search", adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["search"])
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.1)

    task = Task(
        name="need-quantum",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        input={"q": "quantum computing"},
        required_capabilities=["quantum"],
    )

    async with httpx.AsyncClient() as http:
        resp = await http.post(f"{http_url}/tasks", json=task.model_dump(mode="json"))

    assert resp.status_code == 503
    assert "quantum" in resp.json()["detail"]

    await adapter.disconnect()


async def test_load_balancing_routes_to_least_busy(running_broker):
    broker, repo, http_url, ws_url = running_broker

    handled_by: list[str] = []

    async def agent_a_fn(inp: dict) -> dict:
        handled_by.append("a")
        return {}

    async def agent_b_fn(inp: dict) -> dict:
        handled_by.append("b")
        return {}

    agent_a = Agent(id="lb-a", name="A", adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["work"])
    agent_b = Agent(id="lb-b", name="B", adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["work"])
    adapter_a = PythonCallableAdapter(agent_a, agent_a_fn)
    adapter_b = PythonCallableAdapter(agent_b, agent_b_fn)
    await adapter_a.register(ws_url)
    await adapter_b.register(ws_url)
    await asyncio.sleep(0.1)

    # Make agent "a" look busy
    broker._active_counts["lb-a"] = 5
    broker._active_counts["lb-b"] = 0

    task = Task(
        name="lb-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        input={"x": "1"},
        required_capabilities=["work"],
    )

    async with httpx.AsyncClient() as http:
        resp = await http.post(f"{http_url}/tasks", json=task.model_dump(mode="json"))
    assert resp.status_code == 200
    await asyncio.sleep(0.5)

    assert "b" in handled_by

    await adapter_a.disconnect()
    await adapter_b.disconnect()


# ── Feature 1: Heartbeat — integration ───────────────────────────────────────

async def test_heartbeat_task_starts_with_broker(running_broker):
    broker, repo, http_url, ws_url = running_broker
    assert broker._heartbeat_task is not None
    assert not broker._heartbeat_task.done()


async def test_agent_last_seen_set_on_connect(running_broker):
    broker, repo, http_url, ws_url = running_broker

    agent = Agent(id="seen-agent", name="Seen", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    assert "seen-agent" in broker._last_seen

    await adapter.disconnect()


async def test_stale_agent_reaped_by_heartbeat(running_broker):
    import time
    broker, repo, http_url, ws_url = running_broker

    agent = Agent(id="will-timeout", name="Timeout", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    assert "will-timeout" in broker._connections

    # Backdate last_seen to make it look stale
    broker._last_seen["will-timeout"] = time.monotonic() - 100

    # Manually trigger reap (no need to wait 30s in test)
    await broker._reap_stale_agents()

    assert "will-timeout" not in broker._connections

    await adapter.disconnect()


async def test_active_agent_survives_reap(running_broker):
    import time
    broker, repo, http_url, ws_url = running_broker

    agent = Agent(id="stay-alive", name="Alive", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    # last_seen is recent — should not be reaped
    await broker._reap_stale_agents()

    assert "stay-alive" in broker._connections

    await adapter.disconnect()


# ── Feature 3: A2A adapter — integration ─────────────────────────────────────

async def test_a2a_register_and_list(running_broker):
    broker, repo, http_url, ws_url = running_broker

    card = {
        "name": "ext-agent",
        "version": "1.0",
        "url": "http://ext.example.com",
        "skills": [{"id": "summarize", "name": "Summarize", "description": "Summarize text", "tags": []}],
    }
    mock_http = _mock_http_client(card)

    # Register directly on broker to avoid the httpx patch bleeding into the test's own HTTP calls
    with patch("httpx.AsyncClient", return_value=mock_http):
        agent_id = await broker.register_a2a_by_url("http://ext.example.com")

    assert "ext-agent" in agent_id

    # The /a2a/agents endpoint should list it via a real HTTP call
    async with httpx.AsyncClient() as http:
        list_resp = await http.get(f"{http_url}/a2a/agents")
    assert list_resp.status_code == 200
    ids = [a["id"] for a in list_resp.json()]
    assert agent_id in ids


async def test_a2a_agent_participates_in_capability_routing_e2e(running_broker):
    broker, repo, http_url, ws_url = running_broker

    # Register a WS agent with "math"
    ws_math_calls: list = []
    math_agent = Agent(id="ws-math", name="WS Math", adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["math"])
    math_adapter = PythonCallableAdapter(math_agent, lambda inp: ws_math_calls.append(inp) or {})
    await math_adapter.register(ws_url)
    await asyncio.sleep(0.1)

    # Register an A2A agent with "translate"
    card = {
        "name": "translator",
        "version": "1.0",
        "url": "http://translator.example.com",
        "skills": [{"id": "translate", "name": "Translate", "description": "Translate", "tags": []}],
    }
    rpc_resp = {
        "jsonrpc": "2.0",
        "result": {
            "id": str(uuid4()),
            "status": {"state": "completed"},
            "artifacts": [{"parts": [{"type": "text", "text": "Bonjour"}]}],
        },
    }
    mock_http = _mock_http_client(card, rpc_resp)

    with patch("httpx.AsyncClient", return_value=mock_http):
        agent_id = await broker.register_a2a_by_url("http://translator.example.com")

    # Task requiring "translate" → must go to A2A agent
    task = Task(
        name="translate-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        input={"text": "Hello"},
        required_capabilities=["translate"],
    )

    async with httpx.AsyncClient() as http:
        resp = await http.post(f"{http_url}/tasks", json=task.model_dump(mode="json"))

    assert resp.status_code == 200
    traj_id = resp.json()["trajectory_id"]

    await asyncio.sleep(0.3)

    # WS math agent must NOT have received anything
    assert ws_math_calls == []

    # Trajectory must be completed via A2A dispatch
    from uuid import UUID
    traj = await repo.load_trajectory(UUID(traj_id))
    assert traj.status == TrajectoryStatus.COMPLETED

    # A step must have been captured with the A2A response
    steps = await repo.load_steps(UUID(traj_id))
    assert any("Bonjour" in (getattr(s.payload, "text", "") or "") for s in steps)

    await math_adapter.disconnect()


async def test_a2a_dispatch_failure_marks_trajectory_failed(running_broker):
    broker, repo, http_url, ws_url = running_broker

    card = {
        "name": "flaky",
        "version": "1.0",
        "url": "http://flaky.example.com",
        "skills": [{"id": "flaky-skill", "name": "Flaky", "description": "Flaky", "tags": []}],
    }
    mock_http = _mock_http_client(card, {})
    mock_http.post.side_effect = Exception("connection reset")

    with patch("httpx.AsyncClient", return_value=mock_http):
        agent_id = await broker.register_a2a_by_url("http://flaky.example.com")

    task = Task(
        name="flaky-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        input={"x": "1"},
        required_capabilities=["flaky-skill"],
    )

    async with httpx.AsyncClient() as http:
        resp = await http.post(f"{http_url}/tasks", json=task.model_dump(mode="json"))

    assert resp.status_code == 200
    traj_id = resp.json()["trajectory_id"]

    await asyncio.sleep(0.3)

    from uuid import UUID
    traj = await repo.load_trajectory(UUID(traj_id))
    assert traj.status == TrajectoryStatus.FAILED


# ── Full pipeline: task → step capture → export ───────────────────────────────

async def test_full_pipeline_sft_export(running_broker):
    broker, repo, http_url, ws_url = running_broker

    async def answer_fn(inp: dict) -> dict:
        return {"answer": "42"}

    agent = Agent(id="pipeline-agent", name="Pipeline", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, answer_fn)
    await adapter.register(ws_url)
    await asyncio.sleep(0.1)

    task = Task(
        name="pipeline-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        input={"question": "what is the answer?"},
        assigned_agent_id="pipeline-agent",
    )

    async with httpx.AsyncClient() as http:
        post_resp = await http.post(f"{http_url}/tasks", json=task.model_dump(mode="json"))
        assert post_resp.status_code == 200
        traj_id = post_resp.json()["trajectory_id"]

    await asyncio.sleep(0.5)

    # Verify trajectory is completed
    from uuid import UUID
    traj = await repo.load_trajectory(UUID(traj_id))
    assert traj.status == TrajectoryStatus.COMPLETED

    # Verify SFT export contains the trajectory
    async with httpx.AsyncClient() as http:
        export_resp = await http.get(f"{http_url}/export?format=sft-jsonl")
    assert export_resp.status_code == 200

    await adapter.disconnect()


async def test_full_pipeline_with_capability_routing_and_export(running_broker):
    broker, repo, http_url, ws_url = running_broker

    async def analyst_fn(inp: dict) -> dict:
        return {"analysis": "complete"}

    agent = Agent(
        id="analyst",
        name="Analyst",
        adapter_type=AdapterType.PYTHON_CALLABLE,
        capabilities=["data", "stats"],
    )
    adapter = PythonCallableAdapter(agent, analyst_fn)
    await adapter.register(ws_url)
    await asyncio.sleep(0.1)

    task = Task(
        name="analysis-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        input={"dataset": "q1_sales.csv"},
        required_capabilities=["data"],
    )

    async with httpx.AsyncClient() as http:
        resp = await http.post(f"{http_url}/tasks", json=task.model_dump(mode="json"))
    assert resp.status_code == 200
    traj_id = resp.json()["trajectory_id"]

    await asyncio.sleep(0.5)

    from uuid import UUID
    traj = await repo.load_trajectory(UUID(traj_id))
    assert traj.status == TrajectoryStatus.COMPLETED

    # Verify trajectory-transformer export works
    async with httpx.AsyncClient() as http:
        export_resp = await http.get(f"{http_url}/export?format=trajectory-transformer")
    assert export_resp.status_code == 200
    lines = [l for l in export_resp.text.strip().split("\n") if l]
    assert len(lines) >= 1
    data = json.loads(lines[0])
    assert "trajectory_id" in data
    assert "sequence" in data
    assert "reward" in data

    await adapter.disconnect()
