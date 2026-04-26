# Manual Testing Reference

All examples assume the broker is running on `http://localhost:8700` with `FILO_AUTH_DISABLED=true`.

For authenticated requests, add `-H "X-API-Key: filo_sk_..."` to every curl command.

---

## Health

```bash
curl http://localhost:8700/health
# {"status":"ok","auth_disabled":true}

curl http://localhost:8700/.well-known/agent.json
# A2A agent card for the broker itself
```

---

## Workspaces

```bash
# list
curl http://localhost:8700/workspaces

# create
curl -X POST http://localhost:8700/workspaces \
  -H "Content-Type: application/json" \
  -d '{"slug": "myteam", "name": "My Team"}'

# get by slug
curl http://localhost:8700/workspaces/myteam
```

---

## Channels

```bash
# list all (default workspace gets one on startup)
curl http://localhost:8700/channels

# create
curl -X POST http://localhost:8700/channels \
  -H "Content-Type: application/json" \
  -d '{"name": "alerts", "workspace_id": "<ws-id>"}'

# list by workspace
curl "http://localhost:8700/channels?workspace_id=<ws-id>"
```

---

## Events & subscriptions

```bash
# publish
curl -X POST http://localhost:8700/events \
  -H "Content-Type: application/json" \
  -d '{"channel_id": "<ch-id>", "event_name": "code.review", "payload": {"pr": 42}}'

# history
curl "http://localhost:8700/events?channel_id=<ch-id>"

# subscribe (wildcard pattern)
curl -X POST http://localhost:8700/subscriptions \
  -H "Content-Type: application/json" \
  -d '{"agent_id": "my-agent", "pattern": "code.*"}'

# list subscriptions
curl "http://localhost:8700/subscriptions?agent_id=my-agent"

# delete subscription
curl -X DELETE http://localhost:8700/subscriptions/<sub-id>
```

---

## Agents & presence

```bash
# list registered agents
curl http://localhost:8700/agents

# all presence records
curl http://localhost:8700/presence

# single agent presence
curl http://localhost:8700/agents/<agent-id>/presence

# direct message (agent must be connected)
curl -X POST http://localhost:8700/agents/<agent-id>/dm \
  -H "Content-Type: application/json" \
  -d '{"text": "hello", "from_agent_id": "user"}'
```

---

## Tasks & trajectories

```bash
# dispatch a task
curl -X POST http://localhost:8700/tasks \
  -H "Content-Type: application/json" \
  -d '{
    "name": "my-task",
    "input_schema": {"type": "object"},
    "output_schema": {"type": "object"},
    "assigned_agent_id": "my-agent",
    "input": {"question": "hello?"}
  }'

# list trajectories
curl http://localhost:8700/trajectories

# get trajectory
curl http://localhost:8700/trajectories/<id>

# get steps
curl http://localhost:8700/trajectories/<id>/steps

# filter by channel
curl "http://localhost:8700/trajectories?channel_id=<ch-id>"

# parent → child
curl http://localhost:8700/trajectories/<id>/children
```

---

## Multi-agent delegation

```bash
# delegate a sub-task (creates child trajectory)
curl -X POST http://localhost:8700/delegate \
  -H "Content-Type: application/json" \
  -d '{
    "task": {
      "name": "sub-task",
      "input_schema": {"type": "object"},
      "output_schema": {"type": "object"},
      "assigned_agent_id": "executor",
      "input": {"x": 1}
    },
    "parent_trajectory_id": "<parent-id>"
  }'
```

---

## A2A push notifications

```bash
# register webhook
curl -X POST http://localhost:8700/a2a/tasks/<traj-id>/push-notification \
  -H "Content-Type: application/json" \
  -d '{"url": "http://localhost:9999/hook"}'

# get current config
curl http://localhost:8700/a2a/tasks/<traj-id>/push-notification

# delete
curl -X DELETE http://localhost:8700/a2a/tasks/<traj-id>/push-notification
```

---

## Registry (agent marketplace)

```bash
# list (5 built-ins seeded on startup)
curl http://localhost:8700/registry

# filter by tag
curl "http://localhost:8700/registry?tags=code"

# filter by adapter type
curl "http://localhost:8700/registry?adapter_type=python_callable"

# get one
curl http://localhost:8700/registry/claude-code

# publish custom entry
curl -X POST http://localhost:8700/registry \
  -H "Content-Type: application/json" \
  -d '{"id": "my-bot", "name": "My Bot", "adapter_type": "python_callable", "tags": ["demo"]}'
```

---

## Export

```bash
# SFT fine-tuning format (OpenAI)
curl "http://localhost:8700/export?format=sft-jsonl" -o train.jsonl

# DPO pairs
curl "http://localhost:8700/export?format=dpo" -o dpo.jsonl

# HuggingFace Arrow / Parquet
curl "http://localhost:8700/export?format=arrow" -o trajectories.parquet

# Trajectory-Transformer
curl "http://localhost:8700/export?format=trajectory-transformer" -o tt.jsonl

# with filter expression
curl "http://localhost:8700/export?format=sft-jsonl&filter=status:complete" -o train.jsonl
```

---

## Replay

```bash
# replay a trajectory (creates a new fork)
curl -X POST http://localhost:8700/replay \
  -H "Content-Type: application/json" \
  -d '{"trajectory_id": "<id>"}'
# → {"new_trajectory_id": "..."}

# replay from a specific step (divergence point)
curl -X POST http://localhost:8700/replay \
  -H "Content-Type: application/json" \
  -d '{"trajectory_id": "<id>", "divergence_step_id": "<step-id>", "override_input": {"x": 2}}'
```

---

## API keys (auth mode only)

```bash
WS_ID="<workspace-id>"

# bootstrap first key (no auth required when 0 active keys exist)
curl -X POST http://localhost:8700/workspaces/$WS_ID/api-keys \
  -H "Content-Type: application/json" \
  -d '{"name": "prod"}'

# create additional key (owner key required)
curl -X POST http://localhost:8700/workspaces/$WS_ID/api-keys \
  -H "X-API-Key: filo_sk_..." \
  -H "Content-Type: application/json" \
  -d '{"name": "ci", "role": "member"}'

# list keys (hash never returned)
curl -H "X-API-Key: filo_sk_..." \
  http://localhost:8700/workspaces/$WS_ID/api-keys

# revoke
curl -X DELETE -H "X-API-Key: filo_sk_..." \
  http://localhost:8700/workspaces/$WS_ID/api-keys/<key-id>
```

---

## CLI

```bash
python -m filo broker                      # start broker on :8700
python -m filo broker --port 9000 --reload
python -m filo inspect <traj-id>           # print steps
python -m filo inspect <traj-id> --graph
python -m filo inspect <traj-id> --critical-path
python -m filo workspace list
python -m filo workspace use <slug>
python -m filo agent list
python -m filo agent status
python -m filo channel list
python -m filo channel publish general test.event --payload '{"k": "v"}'
```

---

## Studio pages to verify

| URL | What to check |
|---|---|
| `localhost:3000/` | Trajectory list, live updates as tasks complete |
| `localhost:3000/chat` | Presence panel, agent status dots, DM |
| `localhost:3000/trajectories/<id>` | DAG with steps + child trajectories |
| `localhost:3000/dispatch` | Task dispatch form, capability routing |
| `localhost:3000/marketplace` | 5 built-in agents, tag filter |
| `localhost:3000/export` | Export buttons for all formats |
| `localhost:3000/settings` | Dev mode banner or API key management |
