# Setup

## Requirements

- Python 3.12 or 3.13
- Node 18+ (Studio only)
- SQLite (default) or PostgreSQL

## Install

```bash
git clone <repo>
cd filo

# with pip
pip install -e .

# with uv (recommended)
uv sync
```

## Configuration

Copy `.env.example` to `.env`. The only required setting is `DATABASE_URL`.

```bash
cp .env.example .env
```

**.env defaults:**

```env
DATABASE_URL=sqlite+aiosqlite:///filo.db
FILO_AUTH_DISABLED=true          # disable API key auth (local dev)
LITELLM_MODEL=gpt-4o-mini        # model for the built-in evaluator
```

**PostgreSQL:**

```env
DATABASE_URL=postgresql+asyncpg://user:pass@localhost/filo
```

## Start the broker

```bash
python -m filo broker
# → listening on http://localhost:8700

# custom host/port
python -m filo broker --host 127.0.0.1 --port 9000

# auto-reload (dev)
python -m filo broker --reload
```

The database schema is created automatically on first run — no migration step needed for SQLite.

**Alembic (PostgreSQL):**

```bash
alembic upgrade head
python -m filo broker
```

## Start Studio

```bash
cd apps/studio
npm install
npm run dev
# → http://localhost:3000
```

Studio auto-connects to `http://localhost:8700`. To point at a different broker:

```bash
NEXT_PUBLIC_BROKER_URL=http://my-server:8700 npm run dev
```

## Verify

```bash
curl http://localhost:8700/health
# {"status":"ok","auth_disabled":true}

curl http://localhost:8700/workspaces
# [{"id":"...","slug":"default","name":"Default","created_at":"..."}]
```

## Running demos

```bash
# two Python agents (planner + solver)
python demos/two_python_agents.py

# A2A protocol demo
python demos/a2a_demo.py

# anthropic agent (requires ANTHROPIC_API_KEY)
ANTHROPIC_API_KEY=sk-... python examples/anthropic_agent.py

# Claude Code agent
python examples/claude_code_agent.py
```

## Production deployment

1. Set `FILO_AUTH_DISABLED=false` in `.env`
2. Use PostgreSQL (`DATABASE_URL=postgresql+asyncpg://...`)
3. Start with a process manager (systemd, Docker, etc.)
4. Bootstrap your first API key (see [security.md](security.md))
5. Build Studio: `cd apps/studio && npm run build && npm start`

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `sqlite+aiosqlite:///filo.db` | SQLAlchemy async URL |
| `FILO_AUTH_DISABLED` | `true` | Disable API key auth (local dev) |
| `LITELLM_MODEL` | `gpt-4o-mini` | Model for evaluator |
| `ANTHROPIC_API_KEY` | — | Required for Claude adapters |
| `OPENAI_API_KEY` | — | Required for OpenAI adapter / evaluator |
