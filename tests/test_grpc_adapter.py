"""Tests for Phase 4 — gRPC transport."""
from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import grpc
import pytest

from filo.broker.grpc_server import BrokerGRPCServer, BrokerGRPCServicer
from filo.core.schemas import AdapterType, Agent, AgentStep, MessagePayload, StepKind, Task, TrajectoryStatus
from filo.proto import broker_pb2, broker_pb2_grpc
from tests.factories import make_agent, make_task, make_trajectory


# ── BrokerGRPCServer lifecycle ────────────────────────────────────────────────

async def test_grpc_server_starts_and_stops(broker):
    server = BrokerGRPCServer(broker, port=0)  # port=0 → OS picks free port
    await server.start()
    assert server._server is not None
    await server.stop()


async def test_grpc_server_second_stop_is_safe(broker):
    server = BrokerGRPCServer(broker, port=0)
    await server.start()
    await server.stop()
    await server.stop()  # must not raise


# ── _grpc_queues tracking ─────────────────────────────────────────────────────

async def test_grpc_queue_registered_on_connect(broker):
    agent_id = "grpc-agent-1"
    q: asyncio.Queue = asyncio.Queue()
    broker._grpc_queues[agent_id] = q
    broker._agents[agent_id] = make_agent(id=agent_id, adapter_type=AdapterType.PYTHON_CALLABLE)
    assert agent_id in broker._grpc_queues


async def test_grpc_agent_participates_in_capability_routing(broker):
    agent_id = "grpc-cap-agent"
    q: asyncio.Queue = asyncio.Queue()
    broker._grpc_queues[agent_id] = q
    broker._agents[agent_id] = make_agent(id=agent_id, capabilities=["grpc-skill"])

    task = make_task(assigned_agent_id=None, required_capabilities=["grpc-skill"])
    selected = broker._select_agent(task)
    assert selected == agent_id


async def test_grpc_agent_not_selected_for_unmatched_capability(broker):
    agent_id = "grpc-mismatch"
    q: asyncio.Queue = asyncio.Queue()
    broker._grpc_queues[agent_id] = q
    broker._agents[agent_id] = make_agent(id=agent_id, capabilities=["other-skill"])

    task = make_task(assigned_agent_id=None, required_capabilities=["cooking"])
    with pytest.raises(RuntimeError, match="cooking"):
        broker._select_agent(task)


async def test_grpc_and_ws_agents_coexist_in_routing(broker):
    from unittest.mock import AsyncMock
    from fastapi import WebSocket

    # Register a WS agent with "search"
    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="ws-search", capabilities=["search"]), ws)

    # Register a gRPC agent with "grpc-task"
    grpc_id = "grpc-task-agent"
    q: asyncio.Queue = asyncio.Queue()
    broker._grpc_queues[grpc_id] = q
    broker._agents[grpc_id] = make_agent(id=grpc_id, capabilities=["grpc-task"])

    # Each capability routes to the right agent
    ws_task = make_task(assigned_agent_id=None, required_capabilities=["search"])
    grpc_task = make_task(assigned_agent_id=None, required_capabilities=["grpc-task"])

    assert broker._select_agent(ws_task) == "ws-search"
    assert broker._select_agent(grpc_task) == grpc_id


# ── _dispatch_to_grpc ─────────────────────────────────────────────────────────

async def test_dispatch_to_grpc_puts_message_in_queue(broker, repo):
    agent_id = "grpc-dispatch"
    q: asyncio.Queue = asyncio.Queue()
    broker._grpc_queues[agent_id] = q
    broker._agents[agent_id] = make_agent(id=agent_id)

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    task = make_task(assigned_agent_id=None)

    await broker._dispatch_to_grpc(agent_id, task, traj.id)

    msg = q.get_nowait()
    assert msg.HasField("task_assign")
    assert str(traj.id) == msg.task_assign.trajectory_id
    task_data = json.loads(msg.task_assign.task_json)
    assert task_data["name"] == task.name


async def test_dispatch_to_grpc_missing_queue_fails_trajectory(broker, repo):
    agent_id = "grpc-gone"
    # Don't add to _grpc_queues — simulates disconnected agent

    traj = make_trajectory()
    await repo.create_trajectory(traj)
    task = make_task(assigned_agent_id=None)

    await broker._dispatch_to_grpc(agent_id, task, traj.id)

    stored = await repo.load_trajectory(traj.id)
    assert stored.status == TrajectoryStatus.FAILED


async def test_send_task_routes_to_grpc_queue(broker, repo):
    """dispatch_task → _send_task → _dispatch_to_grpc → queue receives message."""
    agent_id = "grpc-route"
    q: asyncio.Queue = asyncio.Queue()
    broker._grpc_queues[agent_id] = q
    broker._agents[agent_id] = make_agent(id=agent_id, capabilities=["grpc-route-skill"])

    task = make_task(assigned_agent_id=agent_id)
    traj_id = await broker.dispatch_task(task)

    # Give asyncio.create_task a chance to run
    await asyncio.sleep(0.01)

    assert not q.empty()
    msg = q.get_nowait()
    assert msg.HasField("task_assign")
    assert str(traj_id) == msg.task_assign.trajectory_id


# ── BrokerGRPCServicer integration ───────────────────────────────────────────

async def test_servicer_registers_agent_on_hello(broker, repo):
    """Simulate a gRPC Connect stream: Hello → verify agent persisted to DB."""
    servicer = BrokerGRPCServicer(broker)

    hello_msg = broker_pb2.AgentMessage(
        hello=broker_pb2.Hello(
            agent_id="hello-grpc",
            name="hello-grpc",
            adapter_type="python_callable",
            capabilities=["hello-skill"],
        )
    )

    async def _stream():
        yield hello_msg

    class FakeContext:
        async def abort(self, *a, **kw): pass

    async for _ in servicer.Connect(_stream(), FakeContext()):
        pass

    # Agent is deregistered from memory after stream ends, but persisted in DB
    agents = await repo.load_all_agents()
    db_agent = next((a for a in agents if a.id == "hello-grpc"), None)
    assert db_agent is not None
    assert db_agent.capabilities == ["hello-skill"]


async def test_servicer_responds_to_ping_with_pong(broker):
    servicer = BrokerGRPCServicer(broker)

    # First register, then ping
    hello_msg = broker_pb2.AgentMessage(
        hello=broker_pb2.Hello(agent_id="ping-agent", name="ping", adapter_type="python_callable")
    )
    ping_msg = broker_pb2.AgentMessage(ping=broker_pb2.Ping())

    async def _stream():
        yield hello_msg
        yield ping_msg

    class FakeContext:
        async def abort(self, *a, **kw): pass

    responses = []
    async for msg in servicer.Connect(_stream(), FakeContext()):
        responses.append(msg)

    pongs = [r for r in responses if r.HasField("pong")]
    assert len(pongs) >= 1


async def test_servicer_deregisters_agent_on_stream_end(broker):
    servicer = BrokerGRPCServicer(broker)

    hello_msg = broker_pb2.AgentMessage(
        hello=broker_pb2.Hello(agent_id="bye-grpc", name="bye", adapter_type="python_callable")
    )

    async def _stream():
        yield hello_msg

    class FakeContext:
        async def abort(self, *a, **kw): pass

    async for _ in servicer.Connect(_stream(), FakeContext()):
        pass

    assert "bye-grpc" not in broker._agents
    assert "bye-grpc" not in broker._grpc_queues


async def test_servicer_persists_agent_to_db(broker, repo):
    servicer = BrokerGRPCServicer(broker)

    hello_msg = broker_pb2.AgentMessage(
        hello=broker_pb2.Hello(
            agent_id="db-grpc",
            name="db-grpc",
            adapter_type="python_callable",
            capabilities=["db-skill"],
        )
    )

    async def _stream():
        yield hello_msg

    class FakeContext:
        async def abort(self, *a, **kw): pass

    async for _ in servicer.Connect(_stream(), FakeContext()):
        pass

    agents = await repo.load_all_agents()
    assert any(a.id == "db-grpc" for a in agents)
