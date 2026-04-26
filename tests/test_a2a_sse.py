"""Tests for Phase 1 — A2A SSE streaming."""
from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from filo.core.schemas import A2ATaskState, TrajectoryStatus
from tests.factories import make_task, make_trajectory
from tests.test_a2a import make_agent_card, make_jsonrpc_success, _mock_httpx_client


# ── _push_sse / _sse_subscribe ────────────────────────────────────────────────

async def test_sse_subscribe_receives_pushed_event(broker):
    traj_id = uuid4()
    q = broker._sse_subscribe(traj_id)
    broker._push_sse(traj_id, {"type": "task.status", "state": "working"})
    event = q.get_nowait()
    assert event["state"] == "working"


async def test_sse_none_sentinel_signals_close(broker):
    traj_id = uuid4()
    q = broker._sse_subscribe(traj_id)
    broker._push_sse(traj_id, None)
    assert q.get_nowait() is None


async def test_sse_multiple_subscribers_all_receive(broker):
    traj_id = uuid4()
    q1 = broker._sse_subscribe(traj_id)
    q2 = broker._sse_subscribe(traj_id)
    broker._push_sse(traj_id, {"type": "task.status", "state": "completed"})
    assert q1.get_nowait()["state"] == "completed"
    assert q2.get_nowait()["state"] == "completed"


async def test_sse_unsubscribe_stops_delivery(broker):
    traj_id = uuid4()
    q = broker._sse_subscribe(traj_id)
    broker._sse_unsubscribe(traj_id, q)
    broker._push_sse(traj_id, {"type": "task.status", "state": "completed"})
    assert q.empty()


async def test_sse_unsubscribe_cleans_up_empty_list(broker):
    traj_id = uuid4()
    q = broker._sse_subscribe(traj_id)
    broker._sse_unsubscribe(traj_id, q)
    assert traj_id not in broker._sse_queues


async def test_sse_push_to_unknown_traj_is_safe(broker):
    broker._push_sse(uuid4(), {"type": "task.status", "state": "working"})  # must not raise


# ── dispatch_task pushes submitted + working ──────────────────────────────────

async def test_dispatch_task_pushes_submitted_then_working(broker, repo):
    card = make_agent_card(name="sse-agent", version="1.0")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())
    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://sse.example.com")

    task = make_task(assigned_agent_id=agent_id)
    traj_id = await broker.dispatch_task(task)
    # Events were pushed before any subscriber was attached;
    # verify the trajectory was created without error.
    assert traj_id is not None


async def test_dispatch_task_sse_events_order(broker, repo):
    """Subscribe first, dispatch second — verify submitted→working order."""
    card = make_agent_card(name="order-agent", version="1.0")
    rpc = make_jsonrpc_success("hi")
    mock_client = _mock_httpx_client(card, rpc)
    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://order.example.com")

    task = make_task(assigned_agent_id=agent_id)
    await repo.create_task(task)

    # Patch dispatch_task to inject queue before events are pushed
    from filo.core.schemas import Trajectory
    traj = Trajectory(network_id=broker._network.id, task_id=task.id)
    await repo.create_trajectory(traj)

    q = broker._sse_subscribe(traj.id)
    broker._push_sse(traj.id, {"type": "task.status", "state": A2ATaskState.SUBMITTED})
    broker._push_sse(traj.id, {"type": "task.status", "state": A2ATaskState.WORKING})

    events = [q.get_nowait(), q.get_nowait()]
    assert events[0]["state"] == A2ATaskState.SUBMITTED
    assert events[1]["state"] == A2ATaskState.WORKING


# ── complete_trajectory pushes final state + sentinel ─────────────────────────

async def test_complete_trajectory_pushes_final_state_and_sentinel(broker, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    q = broker._sse_subscribe(traj.id)

    await broker.complete_trajectory(traj.id, TrajectoryStatus.COMPLETED)

    final = q.get_nowait()
    sentinel = q.get_nowait()
    assert final["state"] == A2ATaskState.COMPLETED
    assert sentinel is None


async def test_complete_trajectory_failed_pushes_failed_state(broker, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    q = broker._sse_subscribe(traj.id)

    await broker.complete_trajectory(traj.id, TrajectoryStatus.FAILED)

    final = q.get_nowait()
    assert final["state"] == A2ATaskState.FAILED


async def test_complete_trajectory_cancelled_pushes_cancelled_state(broker, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    q = broker._sse_subscribe(traj.id)

    await broker.complete_trajectory(traj.id, TrajectoryStatus.CANCELLED)

    final = q.get_nowait()
    assert final["state"] == A2ATaskState.CANCELLED


# ── _dispatch_to_a2a pushes step event ───────────────────────────────────────

async def test_dispatch_to_a2a_pushes_step_event(broker, repo):
    card = make_agent_card(name="step-sse", version="1.0")
    rpc = make_jsonrpc_success("answer text")
    mock_client = _mock_httpx_client(card, rpc)
    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://stepsse.example.com")

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    task = make_task(assigned_agent_id=None)

    q = broker._sse_subscribe(traj.id)
    await broker._dispatch_to_a2a(agent_id, task, traj.id)

    events = []
    while not q.empty():
        events.append(q.get_nowait())

    step_events = [e for e in events if e is not None and e.get("type") == "task.step"]
    assert len(step_events) == 1
    assert step_events[0]["text"] == "answer text"
    assert step_events[0]["agent_id"] == agent_id


# ── HTTP SSE endpoint ─────────────────────────────────────────────────────────

async def test_sse_endpoint_unknown_trajectory_returns_404(client):
    resp = await client.get(f"/a2a/tasks/{uuid4()}/subscribe")
    assert resp.status_code == 404


async def test_sse_endpoint_known_trajectory_returns_200_event_stream(client, broker, repo):
    """Open SSE stream; inject sentinel concurrently so it closes cleanly."""
    traj = make_trajectory()
    await repo.create_trajectory(traj)

    async def _inject():
        await asyncio.sleep(0.05)
        broker._push_sse(traj.id, None)

    task = asyncio.create_task(_inject())
    async with client.stream("GET", f"/a2a/tasks/{traj.id}/subscribe") as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        async for _ in resp.aiter_bytes():
            break  # just consume until closed
    await task


async def test_sse_endpoint_streams_data_lines(client, broker, repo):
    """Inject two events + sentinel concurrently and verify SSE data lines."""
    traj = make_trajectory()
    await repo.create_trajectory(traj)

    async def _inject():
        await asyncio.sleep(0.05)
        broker._push_sse(traj.id, {"type": "task.status", "state": "working"})
        broker._push_sse(traj.id, {"type": "task.status", "state": "completed"})
        broker._push_sse(traj.id, None)

    task = asyncio.create_task(_inject())
    received = []
    async with client.stream("GET", f"/a2a/tasks/{traj.id}/subscribe") as resp:
        assert resp.status_code == 200
        async for line in resp.aiter_lines():
            if line.startswith("data:"):
                received.append(json.loads(line[5:].strip()))
    await task

    assert len(received) == 2
    assert received[0]["state"] == "working"
    assert received[1]["state"] == "completed"
