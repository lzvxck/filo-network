# Adapters

Adapters connect agent logic to the Filo broker over WebSocket. Each adapter handles registration, task receipt, step emission, and graceful disconnect.

## PythonCallableAdapter

Wrap any async function as an agent. The simplest adapter — no LLM required.

```python
from filo.adapters.python_callable import PythonCallableAdapter
from filo.core.schemas import Agent, AdapterType

async def summarize(input: dict) -> dict:
    return {"summary": input["text"][:100]}

agent = Agent(id="summarizer", name="Summarizer", adapter_type=AdapterType.PYTHON_CALLABLE)
adapter = PythonCallableAdapter(agent, summarize)
await adapter.register("ws://localhost:8700")
```

**With AgentContext** (access broker, emit steps, delegate):

```python
from filo.adapters.agent_context import AgentContext

async def planner(input: dict, ctx: AgentContext) -> dict:
    # delegate a sub-task to another agent
    child_traj_id = await ctx.delegate(
        task_name="sub-task",
        input={"data": input["data"]},
        agent_id="executor",
    )
    return {"delegated_to": str(child_traj_id)}
```

The adapter detects the `ctx` parameter automatically via `inspect.signature`.

## ClaudeCodeAdapter

Uses the Anthropic API with tool use. Requires `ANTHROPIC_API_KEY`.

```python
from filo.adapters.claude_code import ClaudeCodeAdapter
from filo.core.schemas import Agent, AdapterType

agent = Agent(
    id="claude-agent",
    name="Claude",
    adapter_type=AdapterType.CLAUDE_CODE,
    capabilities=["code", "analysis"],
)
adapter = ClaudeCodeAdapter(agent, model="claude-opus-4-7")
await adapter.register("ws://localhost:8700")
```

Each tool call is recorded as a `tool_call` step; each tool result as an `observation` step.

## OpenAICompatibleAdapter

Works with any OpenAI-API-compatible endpoint (OpenAI, Together, Groq, local Ollama, etc.).

```python
from filo.adapters.openai_compatible import OpenAICompatibleAdapter
from filo.core.schemas import Agent, AdapterType

agent = Agent(id="gpt-agent", name="GPT", adapter_type=AdapterType.OPENAI_COMPATIBLE)
adapter = OpenAICompatibleAdapter(
    agent,
    base_url="https://api.openai.com/v1",
    api_key="sk-...",
    model="gpt-4o",
)
await adapter.register("ws://localhost:8700")
```

## A2AAdapter

Implements the [Agent-to-Agent (A2A) protocol](https://google.github.io/A2A). Connects to any A2A-compatible external agent.

```python
from filo.adapters.a2a import A2AAdapter
from filo.core.schemas import Agent, AdapterType

agent = Agent(id="a2a-bridge", name="Bridge", adapter_type=AdapterType.A2A)
adapter = A2AAdapter(agent, remote_url="http://other-agent:8080")
await adapter.register("ws://localhost:8700")
```

The broker exposes its own A2A card at `/.well-known/agent.json` — external agents can discover and connect to Filo as an A2A host.

## MCPAdapter

Connects a [FastMCP](https://github.com/jlowin/fastmcp) tool server as an agent.

```python
from filo.adapters.mcp_adapter import MCPAdapter
from fastmcp import FastMCP

mcp = FastMCP("my-tools")

@mcp.tool()
def add(a: int, b: int) -> int:
    return a + b

adapter = MCPAdapter(mcp, agent_id="mcp-tools", broker_url="ws://localhost:8700")
await adapter.start()
```

## WorkerAgentAdapter

Background worker pattern — polls for tasks, processes them offline, reports results.

```python
from filo.adapters.worker_agent import WorkerAgentAdapter

async def heavy_job(input: dict) -> dict:
    # long-running work
    return {"result": "done"}

adapter = WorkerAgentAdapter(
    agent_id="worker",
    fn=heavy_job,
    broker_url="ws://localhost:8700",
    concurrency=4,
)
await adapter.run()
```

## Agent capabilities

Set `capabilities` on an Agent to enable capability-based routing. The broker will route tasks to any agent that declares the required capability:

```python
agent = Agent(
    id="code-agent",
    name="Coder",
    adapter_type=AdapterType.PYTHON_CALLABLE,
    capabilities=["code", "python"],
)

# dispatch to any agent with "code" capability
task = Task(
    name="fix-bug",
    input_schema={"type": "object"},
    output_schema={"type": "object"},
    input={"code": "..."},
    required_capability="code",   # no assigned_agent_id needed
)
```
