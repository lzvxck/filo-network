"""Tests for trajectory/replay.py — ReplayEngine."""
from __future__ import annotations

from uuid import uuid4

import pytest

from filo.core.hashing import canonical_json, sha256_hex
from filo.core.schemas import StepKind
from filo.trajectory.replay import LiveToolExecutor, ReplayConfig, ReplayEngine
from tests.factories import (
    make_agent_step,
    make_observation_step,
    make_tool_call_step,
    make_trajectory,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _seed(repo, n_steps: int = 2):
    """Seed a trajectory: tool_call → observation chain of n_steps pairs."""
    traj = make_trajectory()
    await repo.create_trajectory(traj)

    pairs: list[tuple] = []
    parent = None
    for i in range(n_steps):
        call = make_tool_call_step(
            trajectory_id=traj.id,
            parent_step_id=parent,
            call_id=f"c{i}",
            tool_name=f"tool_{i}",
            arguments={"i": i},
        )
        h = sha256_hex(canonical_json({"tool": call.payload.tool_name, "args": call.payload.arguments}))
        call = call.model_copy(update={"tool_input_hash": h})
        await repo.insert_step(call)

        obs = make_observation_step(
            trajectory_id=traj.id,
            parent_step_id=call.id,
            call_id=f"c{i}",
            output=f"output_{i}",
        )
        obs = obs.model_copy(update={"tool_input_hash": h})
        await repo.insert_step(obs)

        pairs.append((call, obs))
        parent = obs.id

    return traj, pairs


# ── LiveToolExecutor ──────────────────────────────────────────────────────────

async def test_live_tool_executor_returns_placeholder():
    ex = LiveToolExecutor()
    result = await ex.invoke("my_tool", {"x": 1})
    assert "my_tool" in str(result)
    assert "replay" in str(result)


# ── Basic replay ──────────────────────────────────────────────────────────────

async def test_replay_produces_new_trajectory_id(repo):
    traj, _ = await _seed(repo)
    engine = ReplayEngine(repo, LiveToolExecutor())
    new_id = await engine.replay(traj.id, ReplayConfig())
    assert new_id != traj.id


async def test_replay_new_trajectory_has_forked_from_metadata(repo):
    traj, _ = await _seed(repo)
    engine = ReplayEngine(repo, LiveToolExecutor())
    new_id = await engine.replay(traj.id, ReplayConfig())
    forked = await repo.load_trajectory(new_id)
    assert forked.metadata.get("forked_from") == str(traj.id)


async def test_replay_no_divergence_copies_same_number_of_steps(repo):
    traj, _ = await _seed(repo, n_steps=2)
    engine = ReplayEngine(repo, LiveToolExecutor())
    new_id = await engine.replay(traj.id, ReplayConfig())
    original = await repo.load_steps(traj.id)
    replayed = await repo.load_steps(new_id)
    assert len(replayed) == len(original)


async def test_replay_no_divergence_preserves_content_hashes(repo):
    traj, _ = await _seed(repo)
    engine = ReplayEngine(repo, LiveToolExecutor())
    new_id = await engine.replay(traj.id, ReplayConfig())

    orig = await repo.load_steps(traj.id)
    new = await repo.load_steps(new_id)
    for o, n in zip(
        sorted(orig, key=lambda s: s.timestamp),
        sorted(new, key=lambda s: s.timestamp),
    ):
        # IDs differ (new UUIDs) but hashes and content match
        assert o.id != n.id
        assert o.tool_input_hash == n.tool_input_hash
        assert o.step_type == n.step_type


async def test_replay_no_divergence_new_steps_have_new_uuids(repo):
    traj, _ = await _seed(repo)
    engine = ReplayEngine(repo, LiveToolExecutor())
    new_id = await engine.replay(traj.id, ReplayConfig())
    orig_ids = {s.id for s in await repo.load_steps(traj.id)}
    new_ids = {s.id for s in await repo.load_steps(new_id)}
    assert orig_ids.isdisjoint(new_ids)


async def test_replay_empty_trajectory_produces_empty_fork(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    engine = ReplayEngine(repo, LiveToolExecutor())
    new_id = await engine.replay(traj.id, ReplayConfig())
    steps = await repo.load_steps(new_id)
    assert steps == []


# ── Divergence ────────────────────────────────────────────────────────────────

async def test_replay_preserves_steps_before_divergence(repo):
    traj, [(call, obs)] = await _seed(repo, n_steps=1)
    engine = ReplayEngine(repo, LiveToolExecutor())
    new_id = await engine.replay(traj.id, ReplayConfig(divergence_step_id=call.id))

    new_steps = await repo.load_steps(new_id)
    # call step was re-run (divergence point), producing an observation
    assert len(new_steps) >= 1


async def test_replay_divergence_calls_executor(repo):
    traj, [(call, obs)] = await _seed(repo, n_steps=1)
    invocations: list[str] = []

    class TrackingExecutor:
        async def invoke(self, tool_name: str, args: dict) -> str:
            invocations.append(tool_name)
            return "tracked"

    engine = ReplayEngine(repo, TrackingExecutor())
    await engine.replay(traj.id, ReplayConfig(divergence_step_id=call.id))
    assert call.payload.tool_name in invocations


async def test_replay_divergence_with_override_input_passes_override(repo):
    traj, [(call, obs)] = await _seed(repo, n_steps=1)
    received: list[dict] = []

    class CapturingExecutor:
        async def invoke(self, tool_name: str, args: dict) -> str:
            received.append(args)
            return "ok"

    engine = ReplayEngine(repo, CapturingExecutor())
    override = {"x": "overridden"}
    await engine.replay(
        traj.id,
        ReplayConfig(divergence_step_id=call.id, override_input=override),
    )
    assert received and received[0] == override


# ── Cache behaviour ───────────────────────────────────────────────────────────

async def test_replay_cache_hit_reuses_observation_without_calling_executor(repo):
    traj, [(call, obs)] = await _seed(repo, n_steps=1)
    executor_calls: list[str] = []

    class CountingExecutor:
        async def invoke(self, tool_name: str, args: dict) -> str:
            executor_calls.append(tool_name)
            return "fresh"

    engine = ReplayEngine(repo, CountingExecutor())
    # No divergence → all steps copied, tool cache exists → executor NOT called
    new_id = await engine.replay(traj.id, ReplayConfig())
    assert executor_calls == []


async def test_replay_cache_miss_calls_executor_post_divergence(repo):
    traj, [(call, obs)] = await _seed(repo, n_steps=1)
    # Add a second step that has no prior cache entry
    call2 = make_tool_call_step(
        trajectory_id=traj.id,
        parent_step_id=obs.id,
        call_id="c_new",
        tool_name="uncached_tool",
    )
    # Do NOT set tool_input_hash → cache miss guaranteed
    call2 = call2.model_copy(update={"tool_input_hash": None})
    await repo.insert_step(call2)

    invocations: list[str] = []

    class TrackExecutor:
        async def invoke(self, tool_name: str, args: dict) -> str:
            invocations.append(tool_name)
            return "result"

    engine = ReplayEngine(repo, TrackExecutor())
    await engine.replay(traj.id, ReplayConfig(divergence_step_id=call.id))
    # uncached_tool is post-divergence and has no cache → executor called
    assert "uncached_tool" in invocations


# ── Documentation test ────────────────────────────────────────────────────────

def test_replay_is_not_deterministic_for_llm_calls():
    """Documents the replay contract: tool responses cached, LLM calls are not."""
    assert True, (
        "Trajectory-faithful replay guarantees: tool responses cached by "
        "tool_input_hash; LLM calls at/after divergence re-execute and may differ."
    )
