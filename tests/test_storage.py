"""Tests for storage/repo.py — all 15 Repository methods."""
from __future__ import annotations

from uuid import uuid4

import pytest

from filo.core.hashing import canonical_json, sha256_hex
from filo.core.schemas import AdapterType, StepKind, TrajectoryStatus
from tests.factories import (
    make_agent,
    make_agent_step,
    make_observation_step,
    make_task,
    make_tool_call_step,
    make_trajectory,
)


# ── Trajectory CRUD ───────────────────────────────────────────────────────────

async def test_insert_and_load_trajectory(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    loaded = await repo.load_trajectory(traj.id)
    assert loaded.id == traj.id
    assert loaded.network_id == traj.network_id
    assert loaded.task_id == traj.task_id
    assert loaded.status == TrajectoryStatus.RUNNING


async def test_load_trajectory_not_found_raises(repo):
    missing_id = uuid4()
    with pytest.raises(KeyError, match=str(missing_id)):
        await repo.load_trajectory(missing_id)


async def test_update_trajectory_status_to_completed(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await repo.update_trajectory_status(traj.id, TrajectoryStatus.COMPLETED)
    loaded = await repo.load_trajectory(traj.id)
    assert loaded.status == TrajectoryStatus.COMPLETED
    assert loaded.completed_at is not None


async def test_update_trajectory_status_to_failed(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await repo.update_trajectory_status(traj.id, TrajectoryStatus.FAILED)
    loaded = await repo.load_trajectory(traj.id)
    assert loaded.status == TrajectoryStatus.FAILED


async def test_update_trajectory_status_running_leaves_completed_at_none(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    await repo.update_trajectory_status(traj.id, TrajectoryStatus.RUNNING)
    loaded = await repo.load_trajectory(traj.id)
    assert loaded.completed_at is None


async def test_set_trajectory_evaluation(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    scores = {"correctness": 8, "efficiency": 7, "communication_quality": 9, "notes": "ok"}
    await repo.set_trajectory_evaluation(traj.id, scores)
    loaded = await repo.load_trajectory(traj.id)
    assert loaded.evaluation == scores


async def test_fork_trajectory_creates_new_id(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    new_id = await repo.fork_trajectory(traj.id)
    assert new_id != traj.id


async def test_fork_trajectory_preserves_network_and_task(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    new_id = await repo.fork_trajectory(traj.id)
    forked = await repo.load_trajectory(new_id)
    assert forked.network_id == traj.network_id
    assert forked.task_id == traj.task_id


async def test_fork_trajectory_stores_forked_from_in_metadata(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    new_id = await repo.fork_trajectory(traj.id)
    forked = await repo.load_trajectory(new_id)
    assert forked.metadata.get("forked_from") == str(traj.id)


async def test_load_all_trajectories_returns_newest_first(repo):
    for _ in range(3):
        t = make_trajectory()
        await repo.create_trajectory(t)
    trajs = await repo.load_all_trajectories(limit=10)
    assert len(trajs) == 3
    # Verify descending order by created_at
    for i in range(len(trajs) - 1):
        assert trajs[i].created_at >= trajs[i + 1].created_at


async def test_load_all_trajectories_respects_limit(repo):
    for _ in range(5):
        await repo.create_trajectory(make_trajectory())
    trajs = await repo.load_all_trajectories(limit=2)
    assert len(trajs) == 2


async def test_load_all_trajectories_empty(repo):
    assert await repo.load_all_trajectories() == []


# ── Steps ─────────────────────────────────────────────────────────────────────

async def test_insert_and_load_steps_in_parent_chain(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    parent_id = None
    for i in range(5):
        s = make_agent_step(trajectory_id=traj.id, parent_step_id=parent_id, text=f"s{i}")
        await repo.insert_step(s)
        parent_id = s.id
    loaded = await repo.load_steps(traj.id)
    assert len(loaded) == 5
    for i in range(1, 5):
        assert loaded[i].parent_step_id == loaded[i - 1].id


async def test_load_steps_returns_empty_for_unknown_trajectory(repo):
    steps = await repo.load_steps(uuid4())
    assert steps == []


async def test_load_steps_ordered_by_timestamp(repo):
    import asyncio
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    for i in range(3):
        await repo.insert_step(make_agent_step(trajectory_id=traj.id, text=f"s{i}"))
        await asyncio.sleep(0.001)
    steps = await repo.load_steps(traj.id)
    for i in range(len(steps) - 1):
        assert steps[i].timestamp <= steps[i + 1].timestamp


async def test_get_trajectory_with_steps(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    s = make_agent_step(trajectory_id=traj.id)
    await repo.insert_step(s)
    result = await repo.get_trajectory_with_steps(traj.id)
    assert "trajectory" in result
    assert "steps" in result
    assert len(result["steps"]) == 1
    assert result["trajectory"]["id"] == str(traj.id)


async def test_insert_step_preserves_all_fields(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    from tests.factories import make_tool_call_step
    step = make_tool_call_step(trajectory_id=traj.id)
    step = step.model_copy(update={
        "cost_usd": 0.42,
        "latency_ms": 123,
        "model": "claude-opus-4-7",
        "prompt_hash": "a" * 64,
    })
    await repo.insert_step(step)
    [loaded] = await repo.load_steps(traj.id)
    assert loaded.cost_usd == 0.42
    assert loaded.latency_ms == 123
    assert loaded.model == "claude-opus-4-7"
    assert loaded.prompt_hash == "a" * 64


# ── Blob store ────────────────────────────────────────────────────────────────

async def test_blob_deduplication(repo):
    from filo.storage.models import BlobRow
    from sqlalchemy import select

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_tool_call_step(trajectory_id=traj.id)
    await repo.insert_step(step)
    await repo.put_blob_if_new(step)
    await repo.put_blob_if_new(step)  # second call is a no-op

    async with repo._sf() as session:
        result = await session.execute(select(BlobRow))
        blobs = list(result.scalars())
    assert len(blobs) == 1


async def test_put_blob_skips_non_tool_types(repo):
    from filo.storage.models import BlobRow
    from sqlalchemy import select

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_agent_step(trajectory_id=traj.id)  # MESSAGE type
    await repo.insert_step(step)
    await repo.put_blob_if_new(step)

    async with repo._sf() as session:
        result = await session.execute(select(BlobRow))
        blobs = list(result.scalars())
    assert len(blobs) == 0


async def test_tool_cache_lookup_returns_observation(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)

    call = make_tool_call_step(trajectory_id=traj.id, call_id="c1")
    h = sha256_hex(canonical_json({"tool": call.payload.tool_name, "args": call.payload.arguments}))
    call = call.model_copy(update={"tool_input_hash": h})
    await repo.insert_step(call)

    obs = make_observation_step(trajectory_id=traj.id, parent_step_id=call.id, call_id="c1", output="result")
    obs = obs.model_copy(update={"tool_input_hash": h})
    await repo.insert_step(obs)

    cached = await repo.lookup_tool_cache(h)
    assert cached is not None
    assert cached.payload.output == "result"  # type: ignore[union-attr]


async def test_tool_cache_lookup_returns_none_for_unknown_hash(repo):
    result = await repo.lookup_tool_cache("nonexistent" * 4)
    assert result is None


async def test_tool_cache_lookup_returns_none_for_none_hash(repo):
    result = await repo.lookup_tool_cache(None)
    assert result is None


async def test_tool_cache_lookup_returns_most_recent(repo):
    """When multiple observations share the same tool_input_hash, return the newest."""
    import asyncio
    traj = make_trajectory()
    await repo.create_trajectory(traj)

    call = make_tool_call_step(trajectory_id=traj.id)
    h = sha256_hex(canonical_json({"tool": call.payload.tool_name, "args": call.payload.arguments}))

    for output in ["old", "newest"]:
        obs = make_observation_step(trajectory_id=traj.id, output=output)
        obs = obs.model_copy(update={"tool_input_hash": h})
        await repo.insert_step(obs)
        await asyncio.sleep(0.002)

    cached = await repo.lookup_tool_cache(h)
    assert cached is not None
    assert cached.payload.output == "newest"  # type: ignore[union-attr]


# ── Agents ────────────────────────────────────────────────────────────────────

async def test_upsert_agent_insert(repo):
    agent = make_agent(id="agent-1")
    await repo.upsert_agent(agent)
    agents = await repo.load_all_agents()
    assert any(a.id == "agent-1" for a in agents)


async def test_upsert_agent_update_existing(repo):
    agent = make_agent(id="agent-upd")
    await repo.upsert_agent(agent)

    updated = agent.model_copy(update={"name": "Updated Name", "capabilities": ["search"]})
    await repo.upsert_agent(updated)

    agents = await repo.load_all_agents()
    match = next(a for a in agents if a.id == "agent-upd")
    assert match.name == "Updated Name"
    assert "search" in match.capabilities


async def test_load_all_agents_empty(repo):
    assert await repo.load_all_agents() == []


async def test_upsert_agent_preserves_adapter_type(repo):
    agent = make_agent(id="agent-cc", adapter_type=AdapterType.CLAUDE_CODE)
    await repo.upsert_agent(agent)
    [loaded] = await repo.load_all_agents()
    assert loaded.adapter_type == AdapterType.CLAUDE_CODE


# ── Tasks ─────────────────────────────────────────────────────────────────────

async def test_create_and_retrieve_task_for_trajectory(repo):
    task = make_task(assigned_agent_id="solver")
    traj = make_trajectory(task_id=task.id)
    await repo.create_trajectory(traj)
    await repo.create_task(task)

    loaded = await repo.get_task_for_trajectory(traj.id)
    assert loaded.id == task.id
    assert loaded.name == task.name
    assert loaded.assigned_agent_id == "solver"


async def test_get_task_for_trajectory_raises_if_task_missing(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    with pytest.raises(KeyError):
        await repo.get_task_for_trajectory(traj.id)


async def test_task_preserves_schemas_and_criteria(repo):
    task = make_task()
    task = task.model_copy(update={
        "success_criteria": ["output has key 'result'"],
        "input_schema": {"type": "object", "required": ["x"]},
    })
    traj = make_trajectory(task_id=task.id)
    await repo.create_trajectory(traj)
    await repo.create_task(task)

    loaded = await repo.get_task_for_trajectory(traj.id)
    assert loaded.success_criteria == ["output has key 'result'"]
    assert loaded.input_schema.get("required") == ["x"]
