# Filo

Trajectory-native multi-agent framework. Every agent action is a typed step in a persistent trajectory — captured, graphed, replayed, and exported for training data.

```
broker (FastAPI + WebSocket hub)
  ├── workspaces + channels   — multi-tenant, pub/sub
  ├── task dispatch            — capability-based routing
  ├── trajectories             — full lifecycle, parent/child DAG
  ├── presence + DM            — real-time agent status
  ├── auth + rate limiting     — API keys, RBAC, sliding window
  ├── registry                 — agent marketplace
  └── exporters                — SFT-JSONL, DPO, HF Arrow, Trajectory-Transformer

studio (Next.js)
  ├── /               — trajectory list + dashboard
  ├── /chat           — live chat with connected agents
  ├── /trajectories/[id]  — DAG view
  ├── /dispatch       — task dispatch form
  ├── /marketplace    — agent registry
  └── /settings       — API key management
```

---

## Quick start

**Requirements:** Python 3.12+, Node 18+

```bash
# install
pip install -e .           # or: uv sync

# start broker (dev mode — no auth required)
python -m filo broker

# studio (separate terminal)
cd apps/studio && npm install && npm run dev
```

Broker runs on `http://localhost:8700`. Studio on `http://localhost:3000`.

The SQLite database (`filo.db`) is created automatically on first run.

---

## Running an agent

```python
import asyncio
from filo.adapters.python_callable import PythonCallableAdapter
from filo.core.schemas import Agent, AdapterType

async def my_fn(input: dict) -> dict:
    return {"answer": input["question"] + " — answered!"}

agent = Agent(id="my-agent", name="My Agent", adapter_type=AdapterType.PYTHON_CALLABLE)
adapter = PythonCallableAdapter(agent, my_fn)

async def main():
    await adapter.register("ws://localhost:8700")
    await asyncio.sleep(3600)   # keep alive

asyncio.run(main())
```

---

## Dispatching a task

```bash
curl -X POST http://localhost:8700/tasks \
  -H "Content-Type: application/json" \
  -d '{
    "name": "my-task",
    "input_schema": {"type": "object"},
    "output_schema": {"type": "object"},
    "assigned_agent_id": "my-agent",
    "input": {"question": "What is 2+2?"}
  }'
```

Returns a `trajectory_id`. Poll `/trajectories/<id>` for status.

---

## Multi-agent delegation

```bash
# agent A delegates to agent B at runtime
curl -X POST http://localhost:8700/delegate \
  -H "Content-Type: application/json" \
  -d '{
    "task": {"name": "sub-task", "input_schema": {"type":"object"},
             "output_schema": {"type":"object"}, "input": {"x": 1}},
    "parent_trajectory_id": "<parent-traj-id>"
  }'

# view parent → child relationship
curl http://localhost:8700/trajectories/<parent-id>/children
```

See [docs/multi-agent.md](docs/multi-agent.md) for coordination patterns.

---

## Export for training

```bash
# SFT (default)
curl "http://localhost:8700/export?format=sft-jsonl" -o train.jsonl

# DPO pairs
curl "http://localhost:8700/export?format=dpo" -o dpo.jsonl

# HuggingFace Arrow / Parquet
curl "http://localhost:8700/export?format=arrow" -o trajectories.parquet

# Trajectory-Transformer format
curl "http://localhost:8700/export?format=trajectory-transformer" -o tt.jsonl
```

---

## Auth (production)

By default auth is disabled (local dev mode — no key required). To enable:

```bash
# .env
FILO_AUTH_DISABLED=false
```

Then bootstrap a key for your workspace:

```bash
# first key — no auth required (bootstrap)
curl -X POST http://localhost:8700/workspaces/<ws-id>/api-keys \
  -H "Content-Type: application/json" \
  -d '{"name": "prod"}'
# → returns raw_key (shown once): filo_sk_<workspace>_<hex>

# subsequent requests
curl -H "X-API-Key: filo_sk_..." http://localhost:8700/trajectories
```

See [docs/security.md](docs/security.md) for full auth and multi-tenancy docs.

---

## CLI

```bash
python -m filo broker                      # start broker
python -m filo broker --port 9000          # custom port
python -m filo inspect <trajectory-id>    # print steps
python -m filo inspect <id> --graph        # ASCII DAG
python -m filo inspect <id> --critical-path
python -m filo workspace list
python -m filo workspace use <slug>
python -m filo agent list
python -m filo channel list
python -m filo channel publish <name> <event> --payload '{"k": "v"}'
```

---

## Adapters

| Adapter | Use case |
|---|---|
| `PythonCallableAdapter` | Any async function — testing, simple agents |
| `ClaudeCodeAdapter` | Claude with tool use |
| `OpenAICompatibleAdapter` | Any OpenAI-API-compatible model |
| `A2AAdapter` | Agent-to-Agent protocol (A2A spec) |
| `MCPAdapter` | FastMCP tool server |
| `WorkerAgentAdapter` | Background worker pattern |

See [docs/adapters.md](docs/adapters.md) for examples.

---

## Testing

```bash
# unit + integration (515 tests)
python -m pytest tests/ --ignore=tests/integration

# e2e (56 tests — in-process broker, no external deps)
python -m pytest tests/integration/test_e2e_comprehensive.py -v
```

---

## Docs

- [Setup](docs/setup.md) — detailed installation and configuration
- [Adapters](docs/adapters.md) — all adapter types with examples
- [Multi-agent coordination](docs/multi-agent.md) — delegation, parent/child, Studio DAG
- [Security & multi-tenancy](docs/security.md) — API keys, RBAC, workspace isolation
- [Manual testing](docs/manual-testing.md) — curl reference for every endpoint
