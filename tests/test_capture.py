"""Tests for trajectory/capture.py — CaptureMiddleware."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from filo.core.hashing import canonical_json, sha256_hex
from filo.core.schemas import StepKind
from tests.factories import (
    make_agent_step,
    make_observation_step,
    make_tool_call_step,
    make_trajectory,
)


# ── Hash enrichment ───────────────────────────────────────────────────────────

async def test_capture_enriches_tool_call_input_hash(repo, capture):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_tool_call_step(trajectory_id=traj.id)
    enriched = await capture(step)

    expected = sha256_hex(
        canonical_json({"tool": step.payload.tool_name, "args": step.payload.arguments})
    )
    assert enriched.tool_input_hash == expected


async def test_capture_enriches_observation_response_hash(repo, capture):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_observation_step(trajectory_id=traj.id, output={"key": "value"})
    enriched = await capture(step)

    expected = sha256_hex(canonical_json({"key": "value"}))
    assert enriched.tool_response_hash == expected


async def test_capture_does_not_enrich_message_step(repo, capture):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_agent_step(trajectory_id=traj.id)  # MESSAGE type
    enriched = await capture(step)

    assert enriched.tool_input_hash is None
    assert enriched.tool_response_hash is None


async def test_capture_does_not_overwrite_existing_tool_input_hash(repo, capture):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_tool_call_step(trajectory_id=traj.id)
    step = step.model_copy(update={"tool_input_hash": "preset_hash"})
    enriched = await capture(step)
    assert enriched.tool_input_hash == "preset_hash"


async def test_capture_does_not_overwrite_existing_tool_response_hash(repo, capture):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_observation_step(trajectory_id=traj.id)
    step = step.model_copy(update={"tool_response_hash": "preset_hash"})
    enriched = await capture(step)
    assert enriched.tool_response_hash == "preset_hash"


# ── Persistence ───────────────────────────────────────────────────────────────

async def test_capture_persists_step_to_db(repo, capture):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_tool_call_step(trajectory_id=traj.id)
    await capture(step)
    stored = await repo.load_steps(traj.id)
    assert len(stored) == 1
    assert stored[0].step_type == StepKind.TOOL_CALL


async def test_capture_returns_enriched_step(repo, capture):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_tool_call_step(trajectory_id=traj.id)
    returned = await capture(step)
    # The returned value has the hash, the original did not
    assert returned.tool_input_hash is not None
    assert step.tool_input_hash is None  # original is immutable


# ── Studio pub/sub ────────────────────────────────────────────────────────────

async def test_broadcast_step_sends_to_subscribed_ws(repo, capture):
    mock_ws = AsyncMock()
    capture.subscribe_studio(mock_ws)

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_agent_step(trajectory_id=traj.id)
    await capture(step)

    mock_ws.send_json.assert_called_once()
    call_arg = mock_ws.send_json.call_args[0][0]
    assert call_arg["type"] == "step.observed"


async def test_broadcast_step_does_not_send_to_unsubscribed_ws(repo, capture):
    mock_ws = AsyncMock()
    capture.subscribe_studio(mock_ws)
    capture.unsubscribe_studio(mock_ws)

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_agent_step(trajectory_id=traj.id)
    await capture(step)

    mock_ws.send_json.assert_not_called()


async def test_broadcast_removes_dead_connections(repo, capture):
    dead_ws = AsyncMock()
    dead_ws.send_json.side_effect = RuntimeError("connection closed")
    capture.subscribe_studio(dead_ws)

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_agent_step(trajectory_id=traj.id)
    await capture(step)

    assert dead_ws not in capture._studio_subscriptions


async def test_on_trajectory_complete_notifies_studio(repo, capture):
    mock_ws = AsyncMock()
    capture.subscribe_studio(mock_ws)
    traj = make_trajectory()
    await repo.create_trajectory(traj)

    await capture.on_trajectory_complete(traj.id)

    calls = [c[0][0] for c in mock_ws.send_json.call_args_list]
    assert any(c.get("type") == "trajectory.complete" for c in calls)
    complete_call = next(c for c in calls if c.get("type") == "trajectory.complete")
    assert complete_call["trajectory_id"] == str(traj.id)


async def test_on_trajectory_complete_triggers_all_callbacks(repo, capture):
    traj = make_trajectory()
    await repo.create_trajectory(traj)

    calls: list[str] = []

    async def cb1(tid): calls.append("cb1")
    async def cb2(tid): calls.append("cb2")

    capture._on_complete.extend([cb1, cb2])
    await capture.on_trajectory_complete(traj.id)

    assert calls == ["cb1", "cb2"]


async def test_on_trajectory_complete_handles_dead_studio_ws(repo, capture):
    dead_ws = AsyncMock()
    dead_ws.send_json.side_effect = RuntimeError("gone")
    capture.subscribe_studio(dead_ws)

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    # Should not raise
    await capture.on_trajectory_complete(traj.id)
    assert dead_ws not in capture._studio_subscriptions


async def test_subscribe_and_unsubscribe(capture):
    ws = AsyncMock()
    capture.subscribe_studio(ws)
    assert ws in capture._studio_subscriptions
    capture.unsubscribe_studio(ws)
    assert ws not in capture._studio_subscriptions


async def test_unsubscribe_nonexistent_ws_is_safe(capture):
    ws = AsyncMock()
    capture.unsubscribe_studio(ws)  # Should not raise


async def test_multiple_studio_subscribers_all_receive(repo, capture):
    ws1, ws2 = AsyncMock(), AsyncMock()
    capture.subscribe_studio(ws1)
    capture.subscribe_studio(ws2)

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    step = make_agent_step(trajectory_id=traj.id)
    await capture(step)

    ws1.send_json.assert_called_once()
    ws2.send_json.assert_called_once()
