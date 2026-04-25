"""Tests for BrokerClient — heartbeat ping loop and listen behaviour."""
from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from filo.broker.client import BrokerClient, _PING_INTERVAL
from filo.core.schemas import AdapterType, Agent, Task, TrajectoryStatus
from tests.factories import make_agent, make_task


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_client(agent_id: str = "test-agent") -> BrokerClient:
    agent = make_agent(id=agent_id)
    return BrokerClient("ws://localhost:8700", agent)


def _ws_with_messages(*messages: dict):
    """Return a mock WS that yields the given messages when iterated."""
    ws = AsyncMock()

    async def _aiter():
        for msg in messages:
            yield json.dumps(msg)

    ws.__aiter__ = lambda self: _aiter()
    ws.send = AsyncMock()
    ws.close = AsyncMock()
    return ws


# ── connect / close ───────────────────────────────────────────────────────────

async def test_connect_launches_ping_task():
    client = make_client()
    mock_ws = AsyncMock()
    mock_ws.send = AsyncMock()

    # connect() is an awaitable in websockets — patch with AsyncMock
    with patch("filo.broker.client.connect", new_callable=AsyncMock, return_value=mock_ws):
        await client.connect()

    assert client._ping_task is not None
    assert not client._ping_task.done()

    client._ping_task.cancel()
    await asyncio.gather(client._ping_task, return_exceptions=True)


async def test_close_cancels_ping_task():
    client = make_client()
    mock_ws = AsyncMock()
    mock_ws.send = AsyncMock()
    mock_ws.close = AsyncMock()

    with patch("filo.broker.client.connect", new_callable=AsyncMock, return_value=mock_ws):
        await client.connect()

    ping_task = client._ping_task
    await client.close()
    await asyncio.sleep(0)  # let event loop process the cancellation

    assert client._ping_task is None
    assert ping_task.cancelled() or ping_task.done()


async def test_close_when_not_connected_is_safe():
    client = make_client()
    await client.close()  # must not raise


# ── ping loop ─────────────────────────────────────────────────────────────────

async def test_ping_loop_sends_ping_message():
    client = make_client()
    mock_ws = AsyncMock()
    mock_ws.send = AsyncMock()
    client._ws = mock_ws

    # Run the ping loop for just over one interval using a very short sleep mock
    call_count = 0

    async def fast_sleep(n):
        nonlocal call_count
        call_count += 1
        if call_count >= 2:
            raise asyncio.CancelledError

    with patch("asyncio.sleep", side_effect=fast_sleep):
        with pytest.raises(asyncio.CancelledError):
            await client._ping_loop()

    assert mock_ws.send.call_count >= 1
    sent = json.loads(mock_ws.send.call_args_list[0][0][0])
    assert sent == {"type": "ping"}


async def test_ping_loop_stops_when_ws_is_none():
    client = make_client()
    client._ws = None  # simulates disconnected state

    # Should exit immediately without sending anything
    mock_ws = AsyncMock()

    async def fast_sleep(n):
        client._ws = None  # ensure None before first send check

    with patch("asyncio.sleep", side_effect=fast_sleep):
        await client._ping_loop()  # must return, not hang


async def test_ping_loop_survives_send_exception():
    client = make_client()
    mock_ws = AsyncMock()
    mock_ws.send.side_effect = [Exception("connection closed"), asyncio.CancelledError]
    client._ws = mock_ws

    call_count = 0

    async def fast_sleep(n):
        nonlocal call_count
        call_count += 1
        if call_count >= 3:
            raise asyncio.CancelledError

    with patch("asyncio.sleep", side_effect=fast_sleep):
        await client._ping_loop()  # must not propagate the send exception


# ── listen ────────────────────────────────────────────────────────────────────

async def test_listen_dispatches_task_assign():
    client = make_client()
    task = make_task(assigned_agent_id="test-agent")
    traj_id = str(uuid4())

    received: list[tuple] = []

    async def on_task(t: Task, tid):
        received.append((t, tid))

    ws = _ws_with_messages(
        {"type": "task.assign", "task": task.model_dump(mode="json"), "trajectory_id": traj_id}
    )
    client._ws = ws
    await client.listen(on_task)

    assert len(received) == 1
    assert str(received[0][1]) == traj_id


async def test_listen_skips_pong_messages():
    client = make_client()
    received: list = []

    async def on_task(t, tid):
        received.append(t)

    ws = _ws_with_messages({"type": "pong"})
    client._ws = ws
    await client.listen(on_task)

    assert received == []


async def test_listen_skips_step_observed_messages():
    client = make_client()
    received: list = []

    async def on_task(t, tid):
        received.append(t)

    ws = _ws_with_messages({"type": "step.observed", "step": {}})
    client._ws = ws
    await client.listen(on_task)

    assert received == []


async def test_listen_handles_mixed_messages():
    client = make_client()
    task = make_task(assigned_agent_id="test-agent")
    traj_id = str(uuid4())
    received: list = []

    async def on_task(t, tid):
        received.append(t)

    ws = _ws_with_messages(
        {"type": "pong"},
        {"type": "step.observed", "step": {}},
        {"type": "task.assign", "task": task.model_dump(mode="json"), "trajectory_id": traj_id},
        {"type": "pong"},
    )
    client._ws = ws
    await client.listen(on_task)

    assert len(received) == 1


async def test_listen_handles_multiple_tasks():
    client = make_client()
    task = make_task(assigned_agent_id="test-agent")
    received: list = []

    async def on_task(t, tid):
        received.append(t)

    traj_ids = [str(uuid4()), str(uuid4())]
    ws = _ws_with_messages(
        {"type": "task.assign", "task": task.model_dump(mode="json"), "trajectory_id": traj_ids[0]},
        {"type": "task.assign", "task": task.model_dump(mode="json"), "trajectory_id": traj_ids[1]},
    )
    client._ws = ws
    await client.listen(on_task)

    assert len(received) == 2


# ── PING_INTERVAL constant ────────────────────────────────────────────────────

def test_ping_interval_is_30_seconds():
    assert _PING_INTERVAL == 30
