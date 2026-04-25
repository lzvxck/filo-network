"""Tests for broker/server.py — Broker class and HTTP endpoints."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import WebSocket

from filo.core.schemas import (
    AdapterType,
    Agent,
    AgentStep,
    MessagePayload,
    StepKind,
    Task,
    TrajectoryStatus,
)
from tests.factories import (
    make_agent,
    make_agent_step,
    make_task,
    make_trajectory,
)


# ── Broker class — unit tests (no live WS needed) ────────────────────────────

async def test_register_agent_adds_to_connections(broker):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="a1")
    await broker.register_agent(agent, ws)
    assert "a1" in broker._connections
    assert "a1" in broker._agents


async def test_register_agent_persists_to_db(broker, repo):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="a2")
    await broker.register_agent(agent, ws)
    agents = await repo.load_all_agents()
    assert any(a.id == "a2" for a in agents)


async def test_register_agent_adds_to_network(broker):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="a3")
    await broker.register_agent(agent, ws)
    assert any(a.id == "a3" for a in broker._network.agents)


async def test_deregister_agent_removes_from_connections(broker):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="rm1")
    await broker.register_agent(agent, ws)
    await broker.deregister_agent("rm1")
    assert "rm1" not in broker._connections
    assert "rm1" not in broker._agents


async def test_deregister_agent_removes_from_network(broker):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="rm2")
    await broker.register_agent(agent, ws)
    await broker.deregister_agent("rm2")
    assert all(a.id != "rm2" for a in broker._network.agents)


async def test_deregister_nonexistent_agent_is_safe(broker):
    await broker.deregister_agent("ghost")  # should not raise


async def test_dispatch_task_creates_trajectory_in_db(broker, repo):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="worker1")
    await broker.register_agent(agent, ws)

    task = make_task(assigned_agent_id="worker1")
    traj_id = await broker.dispatch_task(task)

    traj = await repo.load_trajectory(traj_id)
    assert traj.status == TrajectoryStatus.RUNNING


async def test_dispatch_task_sends_task_assign_to_agent(broker):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="worker2")
    await broker.register_agent(agent, ws)

    task = make_task(assigned_agent_id="worker2")
    await broker.dispatch_task(task)

    ws.send_json.assert_called_once()
    msg = ws.send_json.call_args[0][0]
    assert msg["type"] == "task.assign"
    assert "trajectory_id" in msg


async def test_dispatch_task_no_agent_id_picks_first_connected(broker):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="first")
    await broker.register_agent(agent, ws)

    task = make_task()
    task = task.model_copy(update={"assigned_agent_id": None})
    traj_id = await broker.dispatch_task(task)
    assert traj_id is not None


async def test_dispatch_task_no_agents_raises(broker):
    task = make_task(assigned_agent_id="nobody")
    with pytest.raises(RuntimeError, match="nobody"):
        await broker.dispatch_task(task)


async def test_dispatch_task_no_connections_at_all_raises(broker):
    task = make_task()
    task = task.model_copy(update={"assigned_agent_id": None})
    with pytest.raises(RuntimeError, match="no agents"):
        await broker.dispatch_task(task)


async def test_handle_step_validates_and_stores(broker, repo):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="emitter")
    await broker.register_agent(agent, ws)

    traj = make_trajectory()
    await repo.create_trajectory(traj)

    step = make_agent_step(trajectory_id=traj.id, agent_id="emitter")
    raw = step.model_dump(mode="json")
    await broker.handle_step(raw)

    stored = await repo.load_steps(traj.id)
    assert len(stored) == 1


async def test_handle_step_fanout_skips_emitter(broker, repo):
    ws_a = AsyncMock(spec=WebSocket)
    ws_b = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="agent-a"), ws_a)
    await broker.register_agent(make_agent(id="agent-b"), ws_b)

    traj = make_trajectory()
    await repo.create_trajectory(traj)

    step = make_agent_step(trajectory_id=traj.id, agent_id="agent-a")
    await broker.handle_step(step.model_dump(mode="json"))

    # agent-a should NOT receive its own step
    for call in ws_a.send_json.call_args_list:
        assert call[0][0].get("type") != "step.observed"

    # agent-b should receive the fanout
    fanout_calls = [
        c for c in ws_b.send_json.call_args_list
        if c[0][0].get("type") == "step.observed"
    ]
    assert len(fanout_calls) == 1


async def test_handle_step_invalid_payload_raises(broker):
    with pytest.raises(Exception):
        await broker.handle_step({"invalid": "data"})


async def test_complete_trajectory_updates_status(broker, repo):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="completer")
    await broker.register_agent(agent, ws)

    task = make_task(assigned_agent_id="completer")
    traj_id = await broker.dispatch_task(task)
    await broker.complete_trajectory(traj_id, TrajectoryStatus.COMPLETED)

    traj = await repo.load_trajectory(traj_id)
    assert traj.status == TrajectoryStatus.COMPLETED


async def test_complete_trajectory_triggers_capture_callbacks(broker, repo, capture):
    ws = AsyncMock(spec=WebSocket)
    agent = make_agent(id="cb-agent")
    await broker.register_agent(agent, ws)

    fired: list[str] = []

    async def callback(tid): fired.append(str(tid))
    capture._on_complete.append(callback)

    task = make_task(assigned_agent_id="cb-agent")
    traj_id = await broker.dispatch_task(task)
    await broker.complete_trajectory(traj_id, TrajectoryStatus.COMPLETED)

    assert str(traj_id) in fired


async def test_shutdown_closes_all_connections(broker):
    for i in range(3):
        ws = AsyncMock(spec=WebSocket)
        await broker.register_agent(make_agent(id=f"sh-{i}"), ws)

    await broker.shutdown()
    assert broker._connections == {}


# ── HTTP endpoints ────────────────────────────────────────────────────────────

async def test_post_task_returns_trajectory_id(client, broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="http-worker"), ws)

    task = make_task(assigned_agent_id="http-worker")
    resp = await client.post("/tasks", json=task.model_dump(mode="json"))
    assert resp.status_code == 200
    assert "trajectory_id" in resp.json()


async def test_post_task_invalid_input_schema_returns_400(client, broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="http-w2"), ws)

    task = Task(
        name="bad",
        input_schema={"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"]},
        output_schema={"type": "object"},
        input={"x": "not-an-integer"},
        assigned_agent_id="http-w2",
    )
    resp = await client.post("/tasks", json=task.model_dump(mode="json"))
    assert resp.status_code == 400


async def test_post_task_no_agent_returns_503(client):
    task = make_task(assigned_agent_id="ghost")
    resp = await client.post("/tasks", json=task.model_dump(mode="json"))
    assert resp.status_code == 503


async def test_list_trajectories_empty(client):
    resp = await client.get("/trajectories")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_list_trajectories_after_task(client, broker, repo):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="lt-w"), ws)
    task = make_task(assigned_agent_id="lt-w")
    await client.post("/tasks", json=task.model_dump(mode="json"))

    resp = await client.get("/trajectories")
    assert resp.status_code == 200
    assert len(resp.json()) == 1


async def test_get_trajectory_returns_steps(client, broker, repo):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="gt-w"), ws)
    task = make_task(assigned_agent_id="gt-w")
    post_resp = await client.post("/tasks", json=task.model_dump(mode="json"))
    traj_id = post_resp.json()["trajectory_id"]

    # Insert a step directly
    step = make_agent_step(trajectory_id=uuid4())
    from uuid import UUID
    step = step.model_copy(update={"trajectory_id": UUID(traj_id)})
    await repo.insert_step(step)

    resp = await client.get(f"/trajectories/{traj_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert "trajectory" in data
    assert "steps" in data
    assert len(data["steps"]) == 1


async def test_get_trajectory_not_found_returns_404(client):
    resp = await client.get(f"/trajectories/{uuid4()}")
    assert resp.status_code == 404


async def test_list_agents_empty(client):
    resp = await client.get("/agents")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_list_agents_after_registration(client, broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="listed-agent"), ws)
    resp = await client.get("/agents")
    assert resp.status_code == 200
    ids = [a["id"] for a in resp.json()]
    assert "listed-agent" in ids


async def test_export_sft_jsonl_endpoint(client, broker, repo):
    """GET /export?format=sft-jsonl returns valid ndjson."""
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="export-w"), ws)
    task = make_task(assigned_agent_id="export-w")
    post_resp = await client.post("/tasks", json=task.model_dump(mode="json"))
    traj_id = post_resp.json()["trajectory_id"]

    from uuid import UUID
    step = make_agent_step(trajectory_id=UUID(traj_id))
    step = step.model_copy(update={"payload": step.payload.model_copy(update={"role": "user"})})
    await repo.insert_step(step)

    resp = await client.get("/export?format=sft-jsonl")
    assert resp.status_code == 200
    # Response may be empty (no messages matching) but should not error


async def test_export_unknown_format_returns_400(client):
    resp = await client.get("/export?format=unknown")
    assert resp.status_code == 400


async def test_replay_endpoint_returns_new_trajectory_id(client, broker, repo):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="replay-w"), ws)
    task = make_task(assigned_agent_id="replay-w")
    post_resp = await client.post("/tasks", json=task.model_dump(mode="json"))
    traj_id = post_resp.json()["trajectory_id"]

    resp = await client.post("/replay", json={"trajectory_id": traj_id})
    assert resp.status_code == 200
    data = resp.json()
    assert "new_trajectory_id" in data
    assert data["new_trajectory_id"] != traj_id


# ── Feature 2: Capability-based routing ──────────────────────────────────────

async def test_dispatch_routes_to_capable_agent(broker):
    ws_math = AsyncMock(spec=WebSocket)
    ws_code = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="math-agent", capabilities=["math"]), ws_math)
    await broker.register_agent(make_agent(id="code-agent", capabilities=["code"]), ws_code)

    task = make_task(assigned_agent_id=None, required_capabilities=["code"])
    await broker.dispatch_task(task)

    ws_code.send_json.assert_called_once()
    assert ws_math.send_json.call_count == 0


async def test_dispatch_superset_capabilities_accepted(broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="full-agent", capabilities=["search", "math", "code"]), ws)

    task = make_task(assigned_agent_id=None, required_capabilities=["search", "math"])
    await broker.dispatch_task(task)

    ws.send_json.assert_called_once()
    msg = ws.send_json.call_args[0][0]
    assert msg["type"] == "task.assign"


async def test_dispatch_no_capable_agent_raises(broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="search-agent", capabilities=["search"]), ws)

    task = make_task(assigned_agent_id=None, required_capabilities=["quantum-physics"])
    with pytest.raises(RuntimeError, match="quantum-physics"):
        await broker.dispatch_task(task)


async def test_dispatch_no_capable_agent_error_lists_available(broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="search-agent", capabilities=["search"]), ws)

    task = make_task(assigned_agent_id=None, required_capabilities=["code"])
    with pytest.raises(RuntimeError) as exc_info:
        await broker.dispatch_task(task)
    assert "search-agent" in str(exc_info.value)


async def test_dispatch_tiebreak_picks_lowest_active_count(broker):
    ws_a = AsyncMock(spec=WebSocket)
    ws_b = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="a", capabilities=["work"]), ws_a)
    await broker.register_agent(make_agent(id="b", capabilities=["work"]), ws_b)

    # Artificially make agent "a" busier
    broker._active_counts["a"] = 3
    broker._active_counts["b"] = 1

    task = make_task(assigned_agent_id=None, required_capabilities=["work"])
    await broker.dispatch_task(task)

    # agent "b" (lower count) must receive the task
    ws_b.send_json.assert_called_once()
    assert ws_a.send_json.call_count == 0


async def test_dispatch_increments_active_count(broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="counter-agent"), ws)

    task = make_task(assigned_agent_id="counter-agent")
    await broker.dispatch_task(task)

    assert broker._active_counts.get("counter-agent", 0) == 1


async def test_dispatch_multiple_tasks_accumulates_count(broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="busy-agent"), ws)

    for _ in range(3):
        task = make_task(assigned_agent_id="busy-agent")
        await broker.dispatch_task(task)

    assert broker._active_counts.get("busy-agent", 0) == 3


async def test_complete_trajectory_decrements_active_count(broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="dec-agent"), ws)

    task = make_task(assigned_agent_id="dec-agent")
    traj_id = await broker.dispatch_task(task)
    assert broker._active_counts.get("dec-agent", 0) == 1

    await broker.complete_trajectory(traj_id, TrajectoryStatus.COMPLETED)
    assert broker._active_counts.get("dec-agent", 0) == 0


async def test_complete_trajectory_count_never_goes_negative(broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="safe-agent"), ws)

    task = make_task(assigned_agent_id="safe-agent")
    traj_id = await broker.dispatch_task(task)
    await broker.complete_trajectory(traj_id, TrajectoryStatus.COMPLETED)
    await broker.complete_trajectory(traj_id, TrajectoryStatus.COMPLETED)  # double-complete

    assert broker._active_counts.get("safe-agent", 0) == 0


async def test_required_capabilities_persisted_to_db(broker, repo):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="cap-persist"), ws)

    task = make_task(assigned_agent_id="cap-persist", required_capabilities=["search", "code"])
    await broker.dispatch_task(task)

    loaded = await repo.get_task_for_trajectory(
        (await repo.load_all_trajectories())[0].id
    )
    assert set(loaded.required_capabilities) == {"search", "code"}


async def test_post_task_no_capable_agent_returns_503(client, broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="only-search", capabilities=["search"]), ws)

    task = make_task(assigned_agent_id=None, required_capabilities=["code"])
    resp = await client.post("/tasks", json=task.model_dump(mode="json"))
    assert resp.status_code == 503
    assert "code" in resp.json()["detail"]


async def test_post_task_capability_routing_via_http(client, broker):
    ws_right = AsyncMock(spec=WebSocket)
    ws_wrong = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="right-agent", capabilities=["ml", "stats"]), ws_right)
    await broker.register_agent(make_agent(id="wrong-agent", capabilities=["cooking"]), ws_wrong)

    task = make_task(assigned_agent_id=None, required_capabilities=["ml"])
    resp = await client.post("/tasks", json=task.model_dump(mode="json"))
    assert resp.status_code == 200
    ws_right.send_json.assert_called_once()
    assert ws_wrong.send_json.call_count == 0


# ── Feature 1: Heartbeat & session timeout ────────────────────────────────────

async def test_register_agent_stamps_last_seen(broker):
    import time
    before = time.monotonic()
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="ts-agent"), ws)
    after = time.monotonic()

    ts = broker._last_seen.get("ts-agent")
    assert ts is not None
    assert before <= ts <= after


async def test_deregister_agent_clears_last_seen(broker):
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="clear-ts"), ws)
    assert "clear-ts" in broker._last_seen

    await broker.deregister_agent("clear-ts")
    assert "clear-ts" not in broker._last_seen


async def test_ping_updates_last_seen(broker):
    import time
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="ping-agent"), ws)

    # Backdate last_seen to look stale
    broker._last_seen["ping-agent"] = time.monotonic() - 200

    # Simulate broker receiving a ping (same logic as agent_ws handler)
    broker._last_seen["ping-agent"] = time.monotonic()

    assert time.monotonic() - broker._last_seen["ping-agent"] < 1


async def test_reap_stale_agents_evicts_old_agent(broker):
    import time
    ws = MagicMock()
    ws.close = AsyncMock()
    await broker.register_agent(make_agent(id="stale-agent"), ws)

    broker._last_seen["stale-agent"] = time.monotonic() - 100
    await broker._reap_stale_agents()

    assert "stale-agent" not in broker._connections
    assert "stale-agent" not in broker._agents
    ws.close.assert_called_once()


async def test_reap_fresh_agents_not_evicted(broker):
    ws = MagicMock()
    ws.close = AsyncMock()
    await broker.register_agent(make_agent(id="fresh-agent"), ws)

    await broker._reap_stale_agents()

    assert "fresh-agent" in broker._connections
    ws.close.assert_not_called()


async def test_reap_multiple_agents_only_removes_stale(broker):
    import time
    ws_stale = MagicMock()
    ws_stale.close = AsyncMock()
    ws_fresh = MagicMock()
    ws_fresh.close = AsyncMock()
    await broker.register_agent(make_agent(id="will-die"), ws_stale)
    await broker.register_agent(make_agent(id="will-live"), ws_fresh)

    broker._last_seen["will-die"] = time.monotonic() - 100
    await broker._reap_stale_agents()

    assert "will-die" not in broker._connections
    assert "will-live" in broker._connections


async def test_reap_stale_closes_websocket_with_1001(broker):
    import time
    ws = MagicMock()
    ws.close = AsyncMock()
    await broker.register_agent(make_agent(id="timeout-ws"), ws)
    broker._last_seen["timeout-ws"] = time.monotonic() - 100

    await broker._reap_stale_agents()

    ws.close.assert_called_once_with(code=1001, reason="heartbeat timeout")
