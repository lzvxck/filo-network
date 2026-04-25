from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import anthropic
from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect as ws_connect

from filo.adapters.base import AgentAdapter
from filo.core.schemas import (
    Agent,
    AgentStep,
    ObservationPayload,
    RationalePayload,
    StepKind,
    Task,
    ToolCallPayload,
)

MODEL = "claude-opus-4-7"

_INPUT_COST_PER_TOKEN = 15 / 1_000_000
_OUTPUT_COST_PER_TOKEN = 75 / 1_000_000


class ClaudeCodeAdapter(AgentAdapter):
    def __init__(
        self,
        agent: Agent,
        tools: list[dict[str, Any]],
        tool_executor: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
    ) -> None:
        self.agent = agent
        self._tools = tools
        self._tool_executor = tool_executor or self._default_executor
        self._ws: ClientConnection | None = None
        self._client = anthropic.AsyncAnthropic()

    async def register(self, broker_url: str) -> None:
        self._ws = await ws_connect(f"{broker_url}/ws/agent/{self.agent.id}")
        await self._ws.send(json.dumps({"agent": self.agent.model_dump(mode="json")}))

    async def receive_task(self, task: Task, trajectory_id: UUID) -> None:
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": json.dumps(task.input)}
        ]
        parent: UUID | None = None

        while True:
            t0 = time.time()
            resp = await self._client.messages.create(
                model=MODEL,
                max_tokens=4096,
                tools=self._tools,  # type: ignore[arg-type]
                messages=messages,  # type: ignore[arg-type]
            )
            latency = int((time.time() - t0) * 1000)
            cost = self._estimate_cost(resp.usage)

            tool_calls: list[tuple[AgentStep, dict[str, Any]]] = []

            for block in resp.content:
                if block.type == "text" and block.text.strip():
                    step = AgentStep(
                        trajectory_id=trajectory_id,
                        agent_id=self.agent.id,
                        parent_step_id=parent,
                        step_type=StepKind.RATIONALE,
                        payload=RationalePayload(text=block.text, model=MODEL),
                        model=MODEL,
                        latency_ms=latency,
                        cost_usd=cost,
                    )
                    await self.emit_step(step)
                    parent = step.id
                elif block.type == "tool_use":
                    step = AgentStep(
                        trajectory_id=trajectory_id,
                        agent_id=self.agent.id,
                        parent_step_id=parent,
                        step_type=StepKind.TOOL_CALL,
                        payload=ToolCallPayload(
                            tool_name=block.name,
                            arguments=block.input,  # type: ignore[arg-type]
                            call_id=block.id,
                        ),
                    )
                    await self.emit_step(step)
                    parent = step.id
                    tool_calls.append(
                        (step, {"id": block.id, "name": block.name, "input": block.input})
                    )

            if resp.stop_reason == "end_turn":
                break

            if resp.stop_reason == "tool_use" and tool_calls:
                tool_results: list[dict[str, Any]] = []
                for call_step, call_info in tool_calls:
                    try:
                        result = await self._tool_executor(
                            call_info["name"], call_info["input"]
                        )
                        is_error = False
                    except Exception as exc:
                        result = str(exc)
                        is_error = True

                    obs = AgentStep(
                        trajectory_id=trajectory_id,
                        agent_id=self.agent.id,
                        parent_step_id=call_step.id,
                        step_type=StepKind.OBSERVATION,
                        payload=ObservationPayload(
                            call_id=call_info["id"],
                            output=result,
                            is_error=is_error,
                        ),
                    )
                    await self.emit_step(obs)
                    parent = obs.id
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": call_info["id"],
                            "content": (
                                json.dumps(result)
                                if not isinstance(result, str)
                                else result
                            ),
                        }
                    )

                messages.append({"role": "assistant", "content": resp.content})  # type: ignore[list-item]
                messages.append({"role": "user", "content": tool_results})
            else:
                break

    async def emit_step(self, step: AgentStep) -> None:
        assert self._ws is not None
        await self._ws.send(
            json.dumps({"type": "step", "step": step.model_dump(mode="json")})
        )

    async def disconnect(self) -> None:
        if self._ws:
            await self._ws.close()
            self._ws = None

    @staticmethod
    def _estimate_cost(usage: Any) -> float:
        return (
            usage.input_tokens * _INPUT_COST_PER_TOKEN
            + usage.output_tokens * _OUTPUT_COST_PER_TOKEN
        )

    @staticmethod
    async def _default_executor(tool_name: str, args: dict[str, Any]) -> Any:
        raise NotImplementedError(f"no executor registered for tool {tool_name!r}")
