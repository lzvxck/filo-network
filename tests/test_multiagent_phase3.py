"""Phase 3 — BrokerClient.delegate(), AgentContext, PythonCallableAdapter context passing."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4, UUID

import pytest

from filo.adapters.agent_context import AgentContext
from filo.adapters.python_callable import PythonCallableAdapter
from filo.core.schemas import Agent, AgentStep, AdapterType, MessagePayload, StepKind, Task, TrajectoryStatus
from tests.factories import make_agent, make_task, make_trajectory


# ── BrokerClient.delegate ─────────────────────────────────────────────────────

async def test_broker_client_http_base_derived_from_ws_url():
    from filo.broker.client import BrokerClient
    agent = make_agent()
    c = BrokerClient("ws://localhost:8000", agent)
    assert c._http_base == "http://localhost:8000"


async def test_broker_client_http_base_derived_from_wss_url():
    from filo.broker.client import BrokerClient
    agent = make_agent()
    c = BrokerClient("wss://broker.example.com", agent)
    assert c._http_base == "https://broker.example.com"


async def test_broker_client_delegate_posts_to_delegate_endpoint():
    import httpx
    from filo.broker.client import BrokerClient

    agent = make_agent()
    c = BrokerClient("ws://localhost:8000", agent)
    parent_id = uuid4()
    task = make_task(assigned_agent_id="test-agent")
    child_id = uuid4()

    mock_response = MagicMock()
    mock_response.json.return_value = {"trajectory_id": str(child_id)}
    mock_response.raise_for_status = MagicMock()

    mock_http = AsyncMock()
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=False)
    mock_http.post = AsyncMock(return_value=mock_response)

    with patch("httpx.AsyncClient", return_value=mock_http):
        result = await c.delegate(task, parent_id)

    mock_http.post.assert_called_once()
    call_kwargs = mock_http.post.call_args
    assert call_kwargs[0][0] == "/delegate"
    body = call_kwargs[1]["json"]
    assert body["parent_trajectory_id"] == str(parent_id)
    assert result == child_id


async def test_broker_client_delegate_returns_child_uuid():
    from filo.broker.client import BrokerClient

    agent = make_agent()
    c = BrokerClient("ws://localhost:8000", agent)
    parent_id = uuid4()
    task = make_task(assigned_agent_id="test-agent")
    child_id = uuid4()

    mock_response = MagicMock()
    mock_response.json.return_value = {"trajectory_id": str(child_id)}
    mock_response.raise_for_status = MagicMock()

    mock_http = AsyncMock()
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=False)
    mock_http.post = AsyncMock(return_value=mock_response)

    with patch("httpx.AsyncClient", return_value=mock_http):
        result = await c.delegate(task, parent_id)

    assert isinstance(result, UUID)
    assert result == child_id


# ── AgentContext ──────────────────────────────────────────────────────────────

async def test_agent_context_send_step_calls_client():
    mock_client = AsyncMock()
    traj_id = uuid4()
    ctx = AgentContext(trajectory_id=traj_id, _client=mock_client)
    step = AgentStep(
        trajectory_id=traj_id,
        agent_id="a",
        step_type=StepKind.MESSAGE,
        payload=MessagePayload(role="assistant", text="hi"),
    )
    await ctx.send_step(step)
    mock_client.send_step.assert_called_once_with(step)


async def test_agent_context_complete_calls_client_with_traj_id():
    mock_client = AsyncMock()
    traj_id = uuid4()
    ctx = AgentContext(trajectory_id=traj_id, _client=mock_client)
    await ctx.complete()
    mock_client.complete_trajectory.assert_called_once_with(traj_id, TrajectoryStatus.COMPLETED)


async def test_agent_context_complete_passes_custom_status():
    mock_client = AsyncMock()
    traj_id = uuid4()
    ctx = AgentContext(trajectory_id=traj_id, _client=mock_client)
    await ctx.complete(TrajectoryStatus.FAILED)
    mock_client.complete_trajectory.assert_called_once_with(traj_id, TrajectoryStatus.FAILED)


async def test_agent_context_delegate_calls_client_with_traj_id():
    mock_client = AsyncMock()
    child_id = uuid4()
    mock_client.delegate = AsyncMock(return_value=child_id)
    traj_id = uuid4()
    ctx = AgentContext(trajectory_id=traj_id, _client=mock_client)
    task = make_task()
    result = await ctx.delegate(task)
    mock_client.delegate.assert_called_once_with(task, traj_id)
    assert result == child_id


# ── PythonCallableAdapter context passing ────────────────────────────────────

async def test_python_callable_adapter_passes_context_when_fn_has_two_params():
    received_ctx = []

    async def fn_with_ctx(input_data, ctx):
        received_ctx.append(ctx)
        return {"result": "ok"}

    agent = make_agent()
    adapter = PythonCallableAdapter(agent, fn_with_ctx)
    assert adapter._fn_wants_ctx is True

    mock_client = AsyncMock()
    adapter._broker_client = mock_client

    task = make_task()
    traj_id = uuid4()
    await adapter.receive_task(task, traj_id)

    assert len(received_ctx) == 1
    assert isinstance(received_ctx[0], AgentContext)
    assert received_ctx[0].trajectory_id == traj_id


async def test_python_callable_adapter_no_context_for_single_param_fn():
    call_args = []

    async def fn_no_ctx(input_data):
        call_args.append(input_data)
        return {"result": "ok"}

    agent = make_agent()
    adapter = PythonCallableAdapter(agent, fn_no_ctx)
    assert adapter._fn_wants_ctx is False

    mock_client = AsyncMock()
    adapter._broker_client = mock_client

    task = make_task()
    await adapter.receive_task(task, uuid4())

    assert len(call_args) == 1
    assert call_args[0] == task.input


async def test_python_callable_adapter_fn_wants_ctx_detection():
    async def one_param(x): return {}
    async def two_params(x, ctx): return {}
    async def three_params(x, ctx, extra): return {}

    agent = make_agent()
    assert PythonCallableAdapter(agent, one_param)._fn_wants_ctx is False
    assert PythonCallableAdapter(agent, two_params)._fn_wants_ctx is True
    assert PythonCallableAdapter(agent, three_params)._fn_wants_ctx is True
