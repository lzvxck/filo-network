"""Tests for evaluator/judge.py — Evaluator and register_builtin_evaluator."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import update

from filo.core.schemas import StepKind
from filo.evaluator.judge import Evaluator, register_builtin_evaluator
from filo.storage.models import TrajectoryRow
from tests.factories import make_agent_step, make_task, make_trajectory


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _seed_trajectory_with_task(repo):
    """Create a trajectory linked to a task, return (traj, task)."""
    task = make_task()
    traj = make_trajectory(task_id=task.id)
    await repo.create_task(task)
    await repo.create_trajectory(traj)
    return traj, task


def _make_litellm_response(scores: dict) -> MagicMock:
    """Build a fake litellm ModelResponse (choices[0].message.content)."""
    message = MagicMock()
    message.content = json.dumps(scores)
    choice = MagicMock()
    choice.message = message
    resp = MagicMock()
    resp.choices = [choice]
    return resp


# Keep old name as alias so the patch-based tests below stay consistent.
_make_llm_response = _make_litellm_response


# ── on_trajectory_complete ────────────────────────────────────────────────────

async def test_evaluator_writes_evaluation_to_trajectory(repo, capture):
    traj, task = await _seed_trajectory_with_task(repo)
    step = make_agent_step(trajectory_id=traj.id, text="done")
    await repo.insert_step(step)

    mock_score = {"correctness": 8, "efficiency": 7, "communication_quality": 9, "notes": "good"}

    ev = Evaluator(repo, capture)
    with patch.object(ev, "_score", new=AsyncMock(return_value=mock_score)):
        await ev.on_trajectory_complete(traj.id)

    loaded = await repo.load_trajectory(traj.id)
    assert loaded.evaluation is not None
    assert loaded.evaluation["correctness"] == 8


async def test_evaluator_emits_eval_step_to_capture(repo, capture):
    traj, task = await _seed_trajectory_with_task(repo)
    step = make_agent_step(trajectory_id=traj.id)
    await repo.insert_step(step)

    mock_score = {"correctness": 6, "efficiency": 6, "communication_quality": 6, "notes": "ok"}
    ev = Evaluator(repo, capture)
    with patch.object(ev, "_score", new=AsyncMock(return_value=mock_score)):
        await ev.on_trajectory_complete(traj.id)

    steps = await repo.load_steps(traj.id)
    eval_steps = [s for s in steps if s.agent_id == "evaluator"]
    assert len(eval_steps) == 1
    assert eval_steps[0].step_type == StepKind.MESSAGE


async def test_evaluator_eval_step_parent_is_last_step(repo, capture):
    traj, task = await _seed_trajectory_with_task(repo)
    step = make_agent_step(trajectory_id=traj.id)
    await repo.insert_step(step)

    mock_score = {"correctness": 5, "efficiency": 5, "communication_quality": 5, "notes": ""}
    ev = Evaluator(repo, capture)
    with patch.object(ev, "_score", new=AsyncMock(return_value=mock_score)):
        await ev.on_trajectory_complete(traj.id)

    steps = await repo.load_steps(traj.id)
    eval_step = next(s for s in steps if s.agent_id == "evaluator")
    assert eval_step.parent_step_id == step.id


async def test_evaluator_handles_exception_from_score_gracefully(repo, capture):
    traj, task = await _seed_trajectory_with_task(repo)
    step = make_agent_step(trajectory_id=traj.id)
    await repo.insert_step(step)

    ev = Evaluator(repo, capture)
    with patch.object(ev, "_score", new=AsyncMock(side_effect=Exception("LLM down"))):
        await ev.on_trajectory_complete(traj.id)  # must not raise

    loaded = await repo.load_trajectory(traj.id)
    assert loaded is not None


async def test_evaluator_does_not_raise_when_no_task_linked(repo, capture):
    """Trajectory with unknown task_id — get_task_for_trajectory raises, caught internally."""
    traj = make_trajectory()
    await repo.create_trajectory(traj)

    ev = Evaluator(repo, capture)
    await ev.on_trajectory_complete(traj.id)  # must not raise


# ── _score ────────────────────────────────────────────────────────────────────

async def test_score_returns_parsed_llm_json(repo, capture):
    scores = {"correctness": 9, "efficiency": 8, "communication_quality": 7, "notes": "fine"}
    ev = Evaluator(repo, capture)

    with patch("litellm.acompletion", new=AsyncMock(return_value=_make_llm_response(scores))):
        task = make_task()
        result = await ev._score(task, [])
    assert result == scores


async def test_score_truncates_to_50_steps(repo, capture):
    """_score must only send first 50 steps in the transcript."""
    traj = make_trajectory()
    steps = [make_agent_step(trajectory_id=traj.id) for _ in range(60)]

    captured_messages: list = []

    async def fake_acompletion(**kwargs):
        captured_messages.append(kwargs["messages"])
        return _make_llm_response({"correctness": 5, "efficiency": 5, "communication_quality": 5, "notes": ""})

    ev = Evaluator(repo, capture)
    with patch("litellm.acompletion", new=fake_acompletion):
        await ev._score(make_task(), steps)

    content = captured_messages[0][1]["content"]  # index 1 = user message
    step_lines = [line for line in content.split("\n") if line.startswith("[")]
    assert len(step_lines) == 50


async def test_score_returns_zero_fallback_on_bad_json(repo, capture):
    bad_choice = MagicMock()
    bad_choice.message.content = "not valid json"
    bad_resp = MagicMock()
    bad_resp.choices = [bad_choice]
    ev = Evaluator(repo, capture)

    with patch("litellm.acompletion", new=AsyncMock(return_value=bad_resp)):
        result = await ev._score(make_task(), [])
    assert result["correctness"] == 0
    assert result["efficiency"] == 0
    assert result["communication_quality"] == 0
    assert "evaluation failed" in result["notes"]


async def test_score_returns_zero_fallback_on_llm_exception(repo, capture):
    ev = Evaluator(repo, capture)

    with patch("litellm.acompletion", new=AsyncMock(side_effect=RuntimeError("network error"))):
        result = await ev._score(make_task(), [])
    assert result["correctness"] == 0
    assert "evaluation failed" in result["notes"]


async def test_score_handles_empty_step_list(repo, capture):
    scores = {"correctness": 3, "efficiency": 3, "communication_quality": 3, "notes": "empty"}
    ev = Evaluator(repo, capture)

    with patch("litellm.acompletion", new=AsyncMock(return_value=_make_llm_response(scores))):
        result = await ev._score(make_task(), [])
    assert result["correctness"] == 3


# ── register_builtin_evaluator ────────────────────────────────────────────────

async def test_register_builtin_evaluator_appends_callback(broker, capture):
    initial = len(capture._on_complete)
    register_builtin_evaluator(broker)
    assert len(capture._on_complete) == initial + 1


async def test_register_builtin_evaluator_callback_is_coroutine_function(broker, capture):
    import asyncio
    register_builtin_evaluator(broker)
    cb = capture._on_complete[-1]
    assert asyncio.iscoroutinefunction(cb)
