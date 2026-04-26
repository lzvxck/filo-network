# Multi-Agent Coordination

Agents coordinate by delegating sub-tasks. Each delegation creates a child trajectory linked to its parent, forming a DAG visible in Studio.

## Delegation via REST

```bash
# Agent A (or any caller) delegates a sub-task to Agent B
curl -X POST http://localhost:8700/delegate \
  -H "Content-Type: application/json" \
  -d '{
    "task": {
      "name": "sub-task",
      "input_schema": {"type": "object"},
      "output_schema": {"type": "object"},
      "assigned_agent_id": "agent-b",
      "input": {"data": "..."}
    },
    "parent_trajectory_id": "<parent-traj-id>"
  }'
# → {"trajectory_id": "<child-traj-id>"}
```

## Delegation from Python (AgentContext)

```python
from filo.adapters.agent_context import AgentContext

async def planner(input: dict, ctx: AgentContext) -> dict:
    # delegate to a specialized sub-agent
    child_id = await ctx.delegate(
        task_name="execute-step",
        input={"instruction": input["plan"][0]},
        agent_id="executor",
    )
    return {"child_trajectory": str(child_id)}
```

The `AgentContext` is injected automatically when the function signature has a second parameter. The child trajectory's `parent_trajectory_id` is set automatically.

## Querying the coordination tree

```bash
# list direct children of a trajectory
curl http://localhost:8700/trajectories/<id>/children

# get a specific trajectory
curl http://localhost:8700/trajectories/<id>
```

Child trajectories have `parent_trajectory_id` set. Studio renders the full DAG under `/trajectories/<id>`.

## Event-based coordination

Agents communicate asynchronously through channels:

```bash
# Agent A publishes an event
curl -X POST http://localhost:8700/events \
  -H "Content-Type: application/json" \
  -d '{
    "channel_id": "<ch-id>",
    "event_name": "code.review.requested",
    "payload": {"pr": 42, "from": "planner"}
  }'

# Agent B subscribes to a wildcard pattern (via REST or WebSocket)
curl -X POST http://localhost:8700/subscriptions \
  -H "Content-Type: application/json" \
  -d '{"agent_id": "reviewer", "pattern": "code.review.*"}'
```

Subscriptions use glob-style patterns: `code.*`, `*.error`, `*`.

## Direct messaging

Send a message directly to a connected agent:

```bash
curl -X POST http://localhost:8700/agents/<agent-id>/dm \
  -H "Content-Type: application/json" \
  -d '{"text": "please prioritize PR 42", "from_agent_id": "orchestrator"}'
```

The message is delivered over the agent's active WebSocket connection.

## Presence tracking

The broker tracks every connected agent's status in real time:

```bash
# all agents + their status
curl http://localhost:8700/presence

# single agent
curl http://localhost:8700/agents/<id>/presence
```

Status values: `online`, `busy`, `idle`, `offline`. Stale connections are reaped automatically after a configurable heartbeat window.

## Two-agent demo

```bash
# runs planner + solver in-process, dispatches one task, prints both trajectories
python demos/two_python_agents.py
```

## Studio DAG view

Open `http://localhost:3000/trajectories/<parent-id>` after running a multi-agent task. The DAG view renders each step as a node and each delegation as an edge to a subgraph. Child trajectories appear nested below their parent.
