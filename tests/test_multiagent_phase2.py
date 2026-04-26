"""Phase 2 — POST /delegate and GET /trajectories/{id}/children endpoints."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import WebSocket

from filo.core.schemas import TrajectoryStatus
from tests.factories import make_agent, make_task, make_trajectory


# ── helpers ──────────────────────────────────────────────────────────────────

async def _register_ws_agent(broker, agent_id="test-agent"):
    ws = AsyncMock(spec=WebSocket)
    ws.send_json = AsyncMock()
    agent = make_agent(id=agent_id)
    await broker.register_agent(agent, ws)
    return ws, agent


# ── delegate_task (broker method) ────────────────────────────────────────────

async def test_delegate_task_creates_child_with_parent_id(broker, repo):
    ws, _ = await _register_ws_agent(broker)
    parent = make_trajectory()
    await repo.create_trajectory(parent)
    task = make_task(assigned_agent_id="test-agent")

    child_id = await broker.delegate_task(task, parent.id)

    child = await repo.load_trajectory(child_id)
    assert child.parent_trajectory_id == parent.id


async def test_delegate_task_dispatches_to_agent(broker, repo):
    ws, _ = await _register_ws_agent(broker)
    parent = make_trajectory()
    await repo.create_trajectory(parent)
    task = make_task(assigned_agent_id="test-agent")

    await broker.delegate_task(task, parent.id)
    await asyncio.sleep(0)

    ws.send_json.assert_called()
    call_args = ws.send_json.call_args[0][0]
    assert call_args["type"] == "task.assign"


async def test_dispatch_task_without_parent_sets_none(broker, repo):
    ws, _ = await _register_ws_agent(broker)
    task = make_task(assigned_agent_id="test-agent")

    traj_id = await broker.dispatch_task(task)

    traj = await repo.load_trajectory(traj_id)
    assert traj.parent_trajectory_id is None


async def test_dispatch_task_with_parent_id_sets_it(broker, repo):
    ws, _ = await _register_ws_agent(broker)
    parent = make_trajectory()
    await repo.create_trajectory(parent)
    task = make_task(assigned_agent_id="test-agent")

    child_id = await broker.dispatch_task(task, parent_trajectory_id=parent.id)

    child = await repo.load_trajectory(child_id)
    assert child.parent_trajectory_id == parent.id


# ── GET /trajectories/{id}/children ──────────────────────────────────────────

async def test_get_children_returns_child_trajectories(client, repo):
    parent = make_trajectory()
    child1 = make_trajectory(parent_trajectory_id=parent.id)
    child2 = make_trajectory(parent_trajectory_id=parent.id)
    for t in (parent, child1, child2):
        await repo.create_trajectory(t)

    resp = await client.get(f"/trajectories/{parent.id}/children")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    ids = {d["trajectory_id"] for d in data}
    assert str(child1.id) in ids
    assert str(child2.id) in ids


async def test_get_children_returns_empty_for_leaf(client, repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)

    resp = await client.get(f"/trajectories/{traj.id}/children")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_get_children_404_for_unknown_parent(client):
    resp = await client.get(f"/trajectories/{uuid4()}/children")
    assert resp.status_code == 404


async def test_get_children_includes_status(client, repo):
    parent = make_trajectory()
    child = make_trajectory(parent_trajectory_id=parent.id)
    await repo.create_trajectory(parent)
    await repo.create_trajectory(child)

    resp = await client.get(f"/trajectories/{parent.id}/children")
    assert resp.status_code == 200
    item = resp.json()[0]
    assert "status" in item
    assert "trajectory_id" in item
    assert "created_at" in item


# ── POST /delegate ────────────────────────────────────────────────────────────

async def test_post_delegate_returns_child_trajectory_id(client, broker, repo):
    ws, _ = await _register_ws_agent(broker)
    parent = make_trajectory()
    await repo.create_trajectory(parent)
    task = make_task(assigned_agent_id="test-agent")

    resp = await client.post("/delegate", json={
        "task": task.model_dump(mode="json"),
        "parent_trajectory_id": str(parent.id),
    })
    assert resp.status_code == 200
    child_id = resp.json()["trajectory_id"]
    assert child_id is not None


async def test_post_delegate_child_has_parent_id(client, broker, repo):
    ws, _ = await _register_ws_agent(broker)
    parent = make_trajectory()
    await repo.create_trajectory(parent)
    task = make_task(assigned_agent_id="test-agent")

    resp = await client.post("/delegate", json={
        "task": task.model_dump(mode="json"),
        "parent_trajectory_id": str(parent.id),
    })
    assert resp.status_code == 200
    from uuid import UUID
    child_id = UUID(resp.json()["trajectory_id"])
    child = await repo.load_trajectory(child_id)
    assert child.parent_trajectory_id == parent.id


async def test_post_delegate_missing_task_returns_400(client, repo):
    parent = make_trajectory()
    await repo.create_trajectory(parent)

    resp = await client.post("/delegate", json={
        "parent_trajectory_id": str(parent.id),
    })
    assert resp.status_code == 400


async def test_post_delegate_missing_parent_id_returns_400(client):
    task = make_task(assigned_agent_id="test-agent")
    resp = await client.post("/delegate", json={"task": task.model_dump(mode="json")})
    assert resp.status_code == 400


async def test_post_delegate_unknown_parent_returns_404(client, broker):
    ws, _ = await _register_ws_agent(broker)
    task = make_task(assigned_agent_id="test-agent")

    resp = await client.post("/delegate", json={
        "task": task.model_dump(mode="json"),
        "parent_trajectory_id": str(uuid4()),
    })
    assert resp.status_code == 404


async def test_post_delegate_no_agent_returns_503(client, repo):
    parent = make_trajectory()
    await repo.create_trajectory(parent)
    task = make_task(assigned_agent_id="ghost-agent")

    resp = await client.post("/delegate", json={
        "task": task.model_dump(mode="json"),
        "parent_trajectory_id": str(parent.id),
    })
    assert resp.status_code == 503


async def test_post_delegate_child_appears_in_children_endpoint(client, broker, repo):
    ws, _ = await _register_ws_agent(broker)
    parent = make_trajectory()
    await repo.create_trajectory(parent)
    task = make_task(assigned_agent_id="test-agent")

    resp = await client.post("/delegate", json={
        "task": task.model_dump(mode="json"),
        "parent_trajectory_id": str(parent.id),
    })
    assert resp.status_code == 200
    child_id = resp.json()["trajectory_id"]

    children_resp = await client.get(f"/trajectories/{parent.id}/children")
    assert children_resp.status_code == 200
    ids = {d["trajectory_id"] for d in children_resp.json()}
    assert child_id in ids
