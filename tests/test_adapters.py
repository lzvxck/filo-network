"""Tests for adapters/base.py and adapters/python_callable.py."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from filo.adapters.base import AgentAdapter
from filo.adapters.python_callable import PythonCallableAdapter
from filo.core.schemas import Agent, AgentStep, AdapterType, StepKind, Task, TrajectoryStatus
from tests.factories import make_agent, make_task


# ── AgentAdapter (abstract base) ──────────────────────────────────────────────

def test_agent_adapter_is_abstract():
    """AgentAdapter cannot be instantiated directly — all methods are abstract."""
    import inspect
    assert inspect.isabstract(AgentAdapter)


def test_agent_adapter_abstract_methods():
    abstract = AgentAdapter.__abstractmethods__
    assert "register" in abstract
    assert "receive_task" in abstract
    assert "emit_step" in abstract
    assert "disconnect" in abstract


# ── PythonCallableAdapter — construction ──────────────────────────────────────

def test_python_callable_adapter_stores_agent_and_fn():
    agent = make_agent(id="py-agent")
    fn = AsyncMock(return_value={"result": "ok"})
    adapter = PythonCallableAdapter(agent, fn)
    assert adapter.agent is agent
    assert adapter._fn is fn
    assert adapter._broker_client is None


# ── PythonCallableAdapter — receive_task ──────────────────────────────────────

async def test_receive_task_calls_fn_with_task_input():
    agent = make_agent(id="py-recv")
    received: list[dict] = []

    async def fn(inp):
        received.append(inp)
        return {"result": "done"}

    adapter = PythonCallableAdapter(agent, fn)
    mock_client = AsyncMock()
    adapter._broker_client = mock_client

    task = make_task()
    traj_id = uuid4()
    await adapter.receive_task(task, traj_id)

    assert received == [task.input]


async def test_receive_task_emits_message_step():
    agent = make_agent(id="py-emit")
    emitted: list[AgentStep] = []

    async def fn(inp):
        return {"result": "42"}

    adapter = PythonCallableAdapter(agent, fn)
    mock_client = AsyncMock()
    adapter._broker_client = mock_client

    original_emit = adapter.emit_step

    async def capturing_emit(step):
        emitted.append(step)
        await original_emit(step)

    adapter.emit_step = capturing_emit

    task = make_task()
    traj_id = uuid4()
    await adapter.receive_task(task, traj_id)

    assert len(emitted) == 1
    assert emitted[0].step_type == StepKind.MESSAGE
    assert emitted[0].trajectory_id == traj_id
    assert emitted[0].agent_id == agent.id


async def test_receive_task_step_text_contains_fn_result():
    agent = make_agent(id="py-text")

    async def fn(inp):
        return {"answer": "hello"}

    adapter = PythonCallableAdapter(agent, fn)
    mock_client = AsyncMock()
    adapter._broker_client = mock_client

    task = make_task()
    traj_id = uuid4()
    await adapter.receive_task(task, traj_id)

    step_text = mock_client.send_step.call_args[0][0].payload.text
    assert "hello" in step_text


async def test_receive_task_completes_trajectory_with_completed_status():
    agent = make_agent(id="py-complete")

    async def fn(inp):
        return {}

    adapter = PythonCallableAdapter(agent, fn)
    mock_client = AsyncMock()
    adapter._broker_client = mock_client

    task = make_task()
    traj_id = uuid4()
    await adapter.receive_task(task, traj_id)

    mock_client.complete_trajectory.assert_called_once_with(traj_id, TrajectoryStatus.COMPLETED)


# ── PythonCallableAdapter — emit_step ─────────────────────────────────────────

async def test_emit_step_delegates_to_broker_client_send_step():
    agent = make_agent(id="py-es")

    async def fn(inp): return {}

    adapter = PythonCallableAdapter(agent, fn)
    mock_client = AsyncMock()
    adapter._broker_client = mock_client

    from tests.factories import make_agent_step
    step = make_agent_step(agent_id=agent.id)
    await adapter.emit_step(step)

    mock_client.send_step.assert_called_once_with(step)


# ── PythonCallableAdapter — disconnect ────────────────────────────────────────

async def test_disconnect_calls_client_close():
    agent = make_agent(id="py-disc")

    async def fn(inp): return {}

    adapter = PythonCallableAdapter(agent, fn)
    mock_client = AsyncMock()
    adapter._broker_client = mock_client

    await adapter.disconnect()
    mock_client.close.assert_called_once()


async def test_disconnect_when_not_registered_is_safe():
    """disconnect() before register() must not raise."""
    agent = make_agent(id="py-disc-safe")

    async def fn(inp): return {}

    adapter = PythonCallableAdapter(agent, fn)
    await adapter.disconnect()  # _broker_client is None


# ── PythonCallableAdapter — register ─────────────────────────────────────────

async def test_register_creates_broker_client_and_connects():
    """register() imports BrokerClient lazily; patch at source module."""
    agent = make_agent(id="py-reg")

    async def fn(inp): return {}

    adapter = PythonCallableAdapter(agent, fn)
    mock_client = AsyncMock()

    import filo.broker.client as bc_mod
    original = bc_mod.BrokerClient
    bc_mod.BrokerClient = lambda url, ag: mock_client
    try:
        await adapter.register("ws://localhost:8000")
    finally:
        bc_mod.BrokerClient = original

    mock_client.connect.assert_called_once()
    assert adapter._broker_client is mock_client
