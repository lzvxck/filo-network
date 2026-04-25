from __future__ import annotations

import pytest


@pytest.mark.live
async def test_e2e_two_python_agents():
    """End-to-end: two PythonCallableAdapters exchange a task via a running broker."""
    import asyncio
    import httpx
    import uvicorn

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from filo.broker.server import Broker, build_app
    from filo.core.schemas import AdapterType, Agent, Task, TrajectoryStatus
    from filo.storage.models import Base
    from filo.storage.repo import Repository
    from filo.trajectory.capture import CaptureMiddleware

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = Repository(sf)
    capture = CaptureMiddleware(repo)
    broker = Broker(repo, capture)
    app = build_app(broker)

    config = uvicorn.Config(app, host="127.0.0.1", port=18700, log_level="warning")
    server = uvicorn.Server(config)
    task_started = asyncio.Event()

    async def serve():
        await server.serve()

    server_task = asyncio.create_task(serve())
    await asyncio.sleep(0.5)

    from filo.adapters.python_callable import PythonCallableAdapter

    async def solver_fn(inp: dict) -> dict:
        return {"result": "solved: " + str(inp)}

    agent = Agent(id="solver-e2e", name="Solver", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, solver_fn)
    await adapter.register("ws://127.0.0.1:18700")

    task = Task(
        name="e2e-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        input={"problem": "2+2"},
        assigned_agent_id="solver-e2e",
    )

    async with httpx.AsyncClient() as http:
        resp = await http.post(
            "http://127.0.0.1:18700/tasks", json=task.model_dump(mode="json")
        )
        assert resp.status_code == 200
        traj_id = resp.json()["trajectory_id"]

    await asyncio.sleep(1.5)
    await adapter.disconnect()
    server.should_exit = True
    await asyncio.sleep(0.2)
    server_task.cancel()

    trajs = await repo.load_all_trajectories()
    assert any(str(t.id) == traj_id for t in trajs)
