"""
Anthropic SDK agent for Filo.

Uses the Anthropic API directly (not the CLI subprocess).
Maintains per-trajectory conversation history and streams
tokens as AgentStep messages.

Usage:
    pip install anthropic
    export ANTHROPIC_API_KEY=sk-ant-...
    python examples/anthropic_agent.py
    python examples/anthropic_agent.py --broker ws://localhost:8700 --id anthropic-agent --model claude-sonnet-4-6
"""
from __future__ import annotations

import argparse
import asyncio
import os
from collections import defaultdict
from uuid import UUID

import anthropic

from filo.broker.client import BrokerClient
from filo.core.schemas import (
    AdapterType,
    Agent,
    AgentStep,
    MessagePayload,
    StepKind,
    Task,
    TrajectoryStatus,
)

AGENT_ID = "anthropic-agent"
BROKER_URL = "ws://localhost:8700"
DEFAULT_MODEL = "claude-sonnet-4-6"

# Conversation history keyed by trajectory_id — maintains context across turns
_history: dict[str, list[dict]] = defaultdict(list)


async def handle_task(
    task: Task,
    traj_id: UUID,
    client: BrokerClient,
    model: str,
    aclient: anthropic.AsyncAnthropic,
) -> None:
    message = task.input.get("message") or task.input.get("text") or task.name
    tid = str(traj_id)
    print(f"\n[{AGENT_ID}] task: {message[:80]}", flush=True)

    # Append user turn to this trajectory's history
    _history[tid].append({"role": "user", "content": message})

    # Stream response from Anthropic API
    full_text = ""
    try:
        async with aclient.messages.stream(
            model=model,
            max_tokens=4096,
            messages=_history[tid],
        ) as stream:
            async for chunk in stream.text_stream:
                full_text += chunk
                # Optionally: send partial steps here for live streaming to Studio

        # Send the complete assistant message as a single step
        step = AgentStep(
            trajectory_id=traj_id,
            agent_id=AGENT_ID,
            step_type=StepKind.MESSAGE,
            payload=MessagePayload(role="assistant", text=full_text),
        )
        await client.send_step(step)

        # Persist assistant turn so next message in this thread has context
        _history[tid].append({"role": "assistant", "content": full_text})

        print(f"[{AGENT_ID}] replied ({len(full_text)} chars)", flush=True)
        await client.complete_trajectory(traj_id, TrajectoryStatus.COMPLETED)

    except anthropic.APIError as e:
        error_step = AgentStep(
            trajectory_id=traj_id,
            agent_id=AGENT_ID,
            step_type=StepKind.MESSAGE,
            payload=MessagePayload(role="assistant", text=f"API error: {e}"),
        )
        await client.send_step(error_step)
        await client.complete_trajectory(traj_id, TrajectoryStatus.FAILED)


async def run(broker_url: str, agent_id: str, model: str) -> None:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY not set")

    aclient = anthropic.AsyncAnthropic(api_key=api_key)

    agent = Agent(
        id=agent_id,
        name=agent_id,
        adapter_type=AdapterType.PYTHON_CALLABLE,
        capabilities=["chat", "code", "anthropic"],
    )
    broker = BrokerClient(broker_url, agent)

    print(f"[{agent_id}] connecting to {broker_url} as '{agent_id}' (model={model})…", flush=True)
    await broker.connect()
    print(f"[{agent_id}] connected. waiting for tasks…", flush=True)

    async def on_task(task: Task, traj_id: UUID) -> None:
        await handle_task(task, traj_id, broker, model, aclient)

    try:
        await broker.listen(on_task)
    except KeyboardInterrupt:
        pass
    finally:
        await broker.close()
        print(f"\n[{agent_id}] disconnected.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Anthropic SDK agent for Filo")
    parser.add_argument("--broker", default=BROKER_URL)
    parser.add_argument("--id", default=AGENT_ID)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()

    asyncio.run(run(args.broker, args.id, args.model))
