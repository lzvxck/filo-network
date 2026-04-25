"""Quick manual smoke test — register an agent, submit a task, print the result."""
import asyncio
import httpx

from filo.adapters.python_callable import PythonCallableAdapter
from filo.core.schemas import Agent, AdapterType


async def my_agent(input: dict) -> dict:
    print(f"  [agent] received input: {input}")
    return {"answer": f"processed: {input}"}


async def main():
    agent = Agent(id="manual-test", name="manual-test", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, my_agent)

    print("Registering agent with broker...")
    await adapter.register("ws://localhost:8700")
    print("Agent registered.")

    # Submit a task via HTTP
    async with httpx.AsyncClient() as http:
        resp = await http.post(
            "http://localhost:8700/tasks",
            json={
                "name": "smoke-test",
                "input_schema": {"type": "object"},
                "output_schema": {"type": "object"},
                "input": {"x": "hello filo"},
                "assigned_agent_id": "manual-test",
            },
        )
        print(f"POST /tasks -> {resp.status_code} {resp.json()}")
        traj_id = resp.json().get("trajectory_id")

    # Give the agent a moment to process
    await asyncio.sleep(1)

    # Fetch the trajectory
    async with httpx.AsyncClient() as http:
        resp = await http.get(f"http://localhost:8700/trajectories/{traj_id}")
        data = resp.json()
        print(f"\nTrajectory status : {data['trajectory']['status']}")
        print(f"Steps recorded    : {len(data['steps'])}")
        for s in data["steps"]:
            print(f"  [{s['step_type']}] {s['payload']}")

    await adapter.disconnect()
    print("\nDone.")


asyncio.run(main())
