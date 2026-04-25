"""Demo: one agent generates a math word problem; another solves it."""
from __future__ import annotations

import asyncio

import httpx
import uvicorn
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from filo.adapters.python_callable import PythonCallableAdapter
from filo.broker.server import Broker, build_app
from filo.core.schemas import AdapterType, Agent, Task
from filo.storage.models import Base
from filo.storage.repo import Repository
from filo.trajectory.capture import CaptureMiddleware

BROKER_URL = "ws://localhost:8700"
HTTP_URL = "http://localhost:8700"


async def problem_generator(input: dict) -> dict:
    return {"problem": "If Alice has 7 apples and gives 3 to Bob, how many does she have?"}


async def problem_solver(input: dict) -> dict:
    return {"answer": "Alice has 4 apples.", "reasoning": "7 - 3 = 4"}


async def main() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///demo.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = Repository(sf)
    capture = CaptureMiddleware(repo)
    broker = Broker(repo, capture)
    app = build_app(broker)

    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=8700, log_level="info"))
    server_task = asyncio.create_task(server.serve())
    await asyncio.sleep(0.5)

    agent_a = Agent(
        id="problem-generator", name="Generator", adapter_type=AdapterType.PYTHON_CALLABLE
    )
    agent_b = Agent(
        id="problem-solver", name="Solver", adapter_type=AdapterType.PYTHON_CALLABLE
    )

    adapter_a = PythonCallableAdapter(agent_a, problem_generator)
    adapter_b = PythonCallableAdapter(agent_b, problem_solver)
    await adapter_a.register(BROKER_URL)
    await adapter_b.register(BROKER_URL)

    task = Task(
        name="generate-problem",
        input_schema={"type": "object"},
        output_schema={
            "type": "object",
            "properties": {"problem": {"type": "string"}},
        },
        input={},
        assigned_agent_id="problem-generator",
    )

    async with httpx.AsyncClient() as client:
        resp = await client.post(f"{HTTP_URL}/tasks", json=task.model_dump(mode="json"))
        resp.raise_for_status()
        traj_id = resp.json()["trajectory_id"]
        print(f"\nStarted trajectory: {traj_id}")

    await asyncio.sleep(2)

    async with httpx.AsyncClient() as client:
        result = await client.get(f"{HTTP_URL}/trajectories/{traj_id}")
        data = result.json()
        print(f"Steps recorded: {len(data['steps'])}")
        print(f"Trajectory status: {data['trajectory']['status']}")

    await adapter_a.disconnect()
    await adapter_b.disconnect()
    server.should_exit = True
    await asyncio.sleep(0.2)
    server_task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
