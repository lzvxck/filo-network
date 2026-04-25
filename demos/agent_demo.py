"""Demo agent — stays connected and handles tasks from the Studio or curl."""
import asyncio
import httpx
from filo.adapters.python_callable import PythonCallableAdapter
from filo.core.schemas import Agent, AdapterType

AGENTS = [
    Agent(id="coder-agent",    name="Coder Agent",    adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["code", "search"]),
    Agent(id="research-agent", name="Research Agent", adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["search", "summarize"]),
    Agent(id="analyst-agent",  name="Analyst Agent",  adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["data", "stats"]),
]

async def handle(inp: dict) -> dict:
    agent_id = inp.get("_agent_id", "unknown")
    print(f"  [{agent_id}] processing: {inp}")
    await asyncio.sleep(0.5)
    return {"result": f"processed by {agent_id}", "input": inp}

async def main():
    adapters = []
    for agent in AGENTS:
        async def fn(inp, _id=agent.id): return await handle({**inp, "_agent_id": _id})
        adapter = PythonCallableAdapter(agent, fn)
        await adapter.register("ws://localhost:8700")
        adapters.append(adapter)
        print(f"Connected: {agent.name} ({agent.id})")

    print("\nAll agents connected — visit http://localhost:3000/agents")
    print("Press Ctrl+C to disconnect.\n")

    try:
        while True:
            await asyncio.sleep(1)
    except asyncio.CancelledError:
        pass
    except KeyboardInterrupt:
        pass
    finally:
        for a in adapters:
            await a.disconnect()
        print("Agents disconnected.")

asyncio.run(main())
