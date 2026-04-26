"""
Claude Code agent for Filo.

Connects to the Filo broker as a named agent. When it receives a task,
it runs `claude -p <message>` as a subprocess and streams the output
back as steps, then completes the trajectory.

Usage:
    python examples/claude_code_agent.py
    python examples/claude_code_agent.py --broker ws://localhost:8700 --id claude-code
"""
from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys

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
from uuid import UUID


AGENT_ID = "claude-code"
BROKER_URL = "ws://localhost:8700"


async def handle_task(task: Task, traj_id: UUID, client: BrokerClient) -> None:
    message = task.input.get("message") or task.input.get("text") or task.name
    print(f"\n[claude-code] received task: {message[:80]}", flush=True)

    # Run claude CLI with -p (print mode — non-interactive, returns output)
    try:
        result = subprocess.run(
            ["claude", "-p", message],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=300,
        )
        output = result.stdout.strip() or result.stderr.strip() or "(no output)"
    except FileNotFoundError:
        output = "Error: claude CLI not found. Install Claude Code first."
    except subprocess.TimeoutExpired:
        output = "Error: claude CLI timed out after 5 minutes."
    except Exception as e:
        output = f"Error running claude: {e}"

    print(f"[claude-code] response: {output[:120]}…" if len(output) > 120 else f"[claude-code] response: {output}", flush=True)

    step = AgentStep(
        trajectory_id=traj_id,
        agent_id=AGENT_ID,
        step_type=StepKind.MESSAGE,
        payload=MessagePayload(role="assistant", text=output),
    )
    await client.send_step(step)
    await client.complete_trajectory(traj_id, TrajectoryStatus.COMPLETED)


async def run(broker_url: str, agent_id: str) -> None:
    agent = Agent(
        id=agent_id,
        name=agent_id,
        adapter_type=AdapterType.PYTHON_CALLABLE,
        capabilities=["chat", "code", "claude"],
    )
    client = BrokerClient(broker_url, agent)

    print(f"[claude-code] connecting to {broker_url} as '{agent_id}'…", flush=True)
    await client.connect()
    print(f"[claude-code] connected. waiting for tasks…", flush=True)

    async def on_task(task: Task, traj_id: UUID) -> None:
        await handle_task(task, traj_id, client)

    try:
        await client.listen(on_task)
    except KeyboardInterrupt:
        pass
    finally:
        await client.close()
        print("\n[claude-code] disconnected.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Claude Code agent for Filo")
    parser.add_argument("--broker", default=BROKER_URL, help="Broker WebSocket URL")
    parser.add_argument("--id", default=AGENT_ID, help="Agent ID shown in Studio")
    args = parser.parse_args()

    asyncio.run(run(args.broker, args.id))
