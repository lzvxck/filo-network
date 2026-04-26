from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, AsyncIterator
from uuid import UUID

import grpc
import structlog

from filo.core.schemas import Agent, AdapterType, AgentStep, MessagePayload, StepKind, Task, TrajectoryStatus
from filo.proto import broker_pb2, broker_pb2_grpc

if TYPE_CHECKING:
    from filo.broker.server import Broker

log = structlog.get_logger()

GRPC_DEFAULT_PORT = 8600


class BrokerGRPCServicer(broker_pb2_grpc.AgentServiceServicer):
    def __init__(self, broker: "Broker") -> None:
        self._broker = broker

    async def Connect(
        self,
        request_iterator: AsyncIterator[broker_pb2.AgentMessage],
        context: grpc.aio.ServicerContext,
    ) -> AsyncIterator[broker_pb2.BrokerMessage]:
        agent_id: str | None = None
        task_queue: asyncio.Queue[broker_pb2.BrokerMessage] = asyncio.Queue()

        async def _send_task_to_agent(task: Task, traj_id: UUID) -> None:
            msg = broker_pb2.BrokerMessage(
                task_assign=broker_pb2.TaskAssign(
                    trajectory_id=str(traj_id),
                    task_json=json.dumps(task.model_dump(mode="json")),
                )
            )
            await task_queue.put(msg)

        try:
            async for msg in request_iterator:
                kind = msg.WhichOneof("payload")

                if kind == "hello":
                    hello = msg.hello
                    agent_id = hello.agent_id
                    agent = Agent(
                        id=agent_id,
                        name=hello.name,
                        adapter_type=AdapterType(hello.adapter_type) if hello.adapter_type else AdapterType.PYTHON_CALLABLE,
                        capabilities=list(hello.capabilities),
                    )
                    # Register as a grpc agent: use a fake WebSocket-like adapter
                    self._broker._grpc_queues[agent_id] = task_queue
                    self._broker._agents[agent_id] = agent
                    self._broker._network.agents.append(agent)
                    self._broker._last_seen[agent_id] = asyncio.get_event_loop().time()
                    await self._broker._repo.upsert_agent(agent)
                    log.info("grpc.agent.registered", agent_id=agent_id)

                elif kind == "step":
                    step_proto = msg.step
                    payload_data = json.loads(step_proto.payload_json)
                    step = AgentStep(
                        trajectory_id=UUID(step_proto.trajectory_id),
                        agent_id=step_proto.agent_id or agent_id or "unknown",
                        step_type=StepKind(step_proto.step_type),
                        payload=payload_data,
                    )
                    await self._broker.handle_step(step.model_dump(mode="json"))

                elif kind == "done":
                    done = msg.done
                    traj_id = UUID(done.trajectory_id)
                    status = TrajectoryStatus(done.status) if done.status in TrajectoryStatus._value2member_map_ else TrajectoryStatus.COMPLETED
                    await self._broker.complete_trajectory(traj_id, status)

                elif kind == "ping":
                    if agent_id:
                        self._broker._last_seen[agent_id] = asyncio.get_event_loop().time()
                    yield broker_pb2.BrokerMessage(pong=broker_pb2.Pong())
                    continue

                # Drain any outbound messages for this agent
                while not task_queue.empty():
                    yield task_queue.get_nowait()

        finally:
            if agent_id:
                self._broker._grpc_queues.pop(agent_id, None)
                self._broker._agents.pop(agent_id, None)
                self._broker._last_seen.pop(agent_id, None)
                self._broker._network.agents = [
                    a for a in self._broker._network.agents if a.id != agent_id
                ]
                log.info("grpc.agent.disconnected", agent_id=agent_id)


class BrokerGRPCServer:
    def __init__(self, broker: "Broker", port: int = GRPC_DEFAULT_PORT) -> None:
        self._broker = broker
        self._port = port
        self._server: grpc.aio.Server | None = None

    async def start(self) -> None:
        self._server = grpc.aio.server()
        broker_pb2_grpc.add_AgentServiceServicer_to_server(
            BrokerGRPCServicer(self._broker), self._server
        )
        self._server.add_insecure_port(f"[::]:{self._port}")
        await self._server.start()
        log.info("grpc.server.started", port=self._port)

    async def stop(self) -> None:
        if self._server is not None:
            await self._server.stop(grace=5)
            log.info("grpc.server.stopped")
