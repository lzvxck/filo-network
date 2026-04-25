from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import openai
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


class OpenAICompatibleAdapter(AgentAdapter):
    """Works with OpenAI, OpenRouter, local vLLM, or any /v1/chat/completions endpoint."""

    def __init__(
        self,
        agent: Agent,
        model: str,
        tools: list[dict[str, Any]],
        api_key: str = "",
        api_base: str = "https://api.openai.com/v1",
        tool_executor: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
    ) -> None:
        self.agent = agent
        self._model = model
        self._tools = tools
        self._client = openai.AsyncOpenAI(api_key=api_key, base_url=api_base)
        self._tool_executor = tool_executor
        self._ws: ClientConnection | None = None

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
            resp = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,  # type: ignore[arg-type]
                tools=self._tools or openai.NOT_GIVEN,  # type: ignore[arg-type]
            )
            latency = int((time.time() - t0) * 1000)
            choice = resp.choices[0]
            msg = choice.message

            if msg.content:
                step = AgentStep(
                    trajectory_id=trajectory_id,
                    agent_id=self.agent.id,
                    parent_step_id=parent,
                    step_type=StepKind.RATIONALE,
                    payload=RationalePayload(text=msg.content, model=self._model),
                    model=self._model,
                    latency_ms=latency,
                )
                await self.emit_step(step)
                parent = step.id

            if choice.finish_reason == "stop" or not msg.tool_calls:
                break

            tool_results: list[dict[str, Any]] = []
            for tc in msg.tool_calls or []:
                args = json.loads(tc.function.arguments)
                call_step = AgentStep(
                    trajectory_id=trajectory_id,
                    agent_id=self.agent.id,
                    parent_step_id=parent,
                    step_type=StepKind.TOOL_CALL,
                    payload=ToolCallPayload(
                        tool_name=tc.function.name,
                        arguments=args,
                        call_id=tc.id,
                    ),
                )
                await self.emit_step(call_step)
                parent = call_step.id

                result = (
                    await self._tool_executor(tc.function.name, args)
                    if self._tool_executor
                    else "no executor"
                )
                obs = AgentStep(
                    trajectory_id=trajectory_id,
                    agent_id=self.agent.id,
                    parent_step_id=call_step.id,
                    step_type=StepKind.OBSERVATION,
                    payload=ObservationPayload(call_id=tc.id, output=result),
                )
                await self.emit_step(obs)
                parent = obs.id
                tool_results.append(
                    {"role": "tool", "tool_call_id": tc.id, "content": str(result)}
                )

            messages.append(
                {
                    "role": "assistant",
                    "tool_calls": [tc.model_dump() for tc in (msg.tool_calls or [])],
                }
            )
            messages.extend(tool_results)

    async def emit_step(self, step: AgentStep) -> None:
        assert self._ws is not None
        await self._ws.send(
            json.dumps({"type": "step", "step": step.model_dump(mode="json")})
        )

    async def disconnect(self) -> None:
        if self._ws:
            await self._ws.close()
            self._ws = None
