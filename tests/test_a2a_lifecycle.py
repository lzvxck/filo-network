"""Tests for Phase 2 — full A2A task lifecycle."""
from __future__ import annotations

from unittest.mock import patch
from uuid import uuid4

import pytest

from filo.core.schemas import TrajectoryStatus
from tests.factories import make_task, make_trajectory
from tests.test_a2a import make_agent_card, make_jsonrpc_success, _mock_httpx_client


# ── repo.cancel_trajectory ────────────────────────────────────────────────────

async def test_cancel_running_trajectory_returns_true(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    result = await repo.cancel_trajectory(traj.id)
    assert result is True


async def test_cancel_running_trajectory_sets_status_cancelled(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await repo.cancel_trajectory(traj.id)
    stored = await repo.load_trajectory(traj.id)
    assert stored.status == TrajectoryStatus.CANCELLED


async def test_cancel_completed_trajectory_returns_false(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await repo.update_trajectory_status(traj.id, TrajectoryStatus.COMPLETED)
    result = await repo.cancel_trajectory(traj.id)
    assert result is False


async def test_cancel_already_cancelled_trajectory_returns_false(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await repo.cancel_trajectory(traj.id)
    result = await repo.cancel_trajectory(traj.id)
    assert result is False


async def test_cancel_unknown_trajectory_returns_false(repo):
    result = await repo.cancel_trajectory(uuid4())
    assert result is False


async def test_cancel_sets_completed_at(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await repo.cancel_trajectory(traj.id)
    stored = await repo.load_trajectory(traj.id)
    assert stored.completed_at is not None


# ── GET /a2a/tasks ────────────────────────────────────────────────────────────

async def test_list_a2a_tasks_empty(client):
    resp = await client.get("/a2a/tasks")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_list_a2a_tasks_returns_created_trajectories(client, repo):
    traj1 = make_trajectory()
    traj2 = make_trajectory()
    await repo.create_trajectory(traj1)
    await repo.create_trajectory(traj2)
    resp = await client.get("/a2a/tasks")
    assert resp.status_code == 200
    ids = [t["trajectory_id"] for t in resp.json()]
    assert str(traj1.id) in ids
    assert str(traj2.id) in ids


async def test_list_a2a_tasks_includes_status(client, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    resp = await client.get("/a2a/tasks")
    task_data = next(t for t in resp.json() if t["trajectory_id"] == str(traj.id))
    assert task_data["status"] == "running"


# ── GET /a2a/tasks/{id} ───────────────────────────────────────────────────────

async def test_get_a2a_task_returns_running(client, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    resp = await client.get(f"/a2a/tasks/{traj.id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "running"
    assert resp.json()["trajectory_id"] == str(traj.id)


async def test_get_a2a_task_returns_completed(client, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await repo.update_trajectory_status(traj.id, TrajectoryStatus.COMPLETED)
    resp = await client.get(f"/a2a/tasks/{traj.id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"


async def test_get_a2a_task_returns_failed(client, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await repo.update_trajectory_status(traj.id, TrajectoryStatus.FAILED)
    resp = await client.get(f"/a2a/tasks/{traj.id}")
    assert resp.json()["status"] == "failed"


async def test_get_a2a_task_unknown_id_returns_404(client):
    resp = await client.get(f"/a2a/tasks/{uuid4()}")
    assert resp.status_code == 404


async def test_get_a2a_task_completed_at_none_while_running(client, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    resp = await client.get(f"/a2a/tasks/{traj.id}")
    assert resp.json()["completed_at"] is None


# ── POST /a2a/tasks/{id}/cancel ───────────────────────────────────────────────

async def test_cancel_running_task_returns_200(client, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    resp = await client.post(f"/a2a/tasks/{traj.id}/cancel")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"


async def test_cancel_task_persists_cancelled_status(client, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await client.post(f"/a2a/tasks/{traj.id}/cancel")
    stored = await repo.load_trajectory(traj.id)
    assert stored.status == TrajectoryStatus.CANCELLED


async def test_cancel_already_completed_task_returns_409(client, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await repo.update_trajectory_status(traj.id, TrajectoryStatus.COMPLETED)
    resp = await client.post(f"/a2a/tasks/{traj.id}/cancel")
    assert resp.status_code == 409


async def test_cancel_already_cancelled_task_returns_409(client, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await client.post(f"/a2a/tasks/{traj.id}/cancel")
    resp = await client.post(f"/a2a/tasks/{traj.id}/cancel")
    assert resp.status_code == 409


async def test_cancel_unknown_task_returns_404(client):
    resp = await client.post(f"/a2a/tasks/{uuid4()}/cancel")
    assert resp.status_code == 404


async def test_cancel_pushes_sse_cancelled_event(client, broker, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    q = broker._sse_subscribe(traj.id)
    await client.post(f"/a2a/tasks/{traj.id}/cancel")
    event = q.get_nowait()
    sentinel = q.get_nowait()
    assert event["state"] == "cancelled"
    assert sentinel is None


# ── input_required A2A response state ────────────────────────────────────────

async def test_dispatch_to_a2a_input_required_sets_trajectory_status(broker, repo):
    card = make_agent_card(name="inp-req", version="1.0")
    rpc_resp = make_jsonrpc_success("need more info", state="input_required")
    mock_client = _mock_httpx_client(card, rpc_resp)
    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://inp.example.com")

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    task = make_task(assigned_agent_id=None)

    await broker._dispatch_to_a2a(agent_id, task, traj.id)

    stored = await repo.load_trajectory(traj.id)
    assert stored.status == TrajectoryStatus.INPUT_REQUIRED


async def test_dispatch_to_a2a_input_required_sse_event(broker, repo):
    card = make_agent_card(name="inp-sse", version="1.0")
    rpc_resp = make_jsonrpc_success("clarify", state="input_required")
    mock_client = _mock_httpx_client(card, rpc_resp)
    with patch("httpx.AsyncClient", return_value=mock_client):
        agent_id = await broker.register_a2a_by_url("http://inp-sse.example.com")

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    task = make_task(assigned_agent_id=None)

    q = broker._sse_subscribe(traj.id)
    await broker._dispatch_to_a2a(agent_id, task, traj.id)

    events = []
    while not q.empty():
        e = q.get_nowait()
        if e is not None:
            events.append(e)

    status_events = [e for e in events if e.get("type") == "task.status"]
    assert any(e["state"] == "input_required" for e in status_events)
