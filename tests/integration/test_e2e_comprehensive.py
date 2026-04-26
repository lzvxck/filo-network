"""
Comprehensive end-to-end tests for all Filo broker features.

Uses an in-process uvicorn server (no external broker needed).
Each test group gets its own isolated broker + database instance.

Run with:
    pytest tests/integration/test_e2e_comprehensive.py -v
"""
from __future__ import annotations

import asyncio
import socket
from unittest.mock import AsyncMock

import httpx
import pytest
import uvicorn
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from filo.adapters.python_callable import PythonCallableAdapter
from filo.broker.auth import generate_api_key, hash_api_key
from filo.broker.server import Broker, _seed_defaults, build_app
from filo.core.schemas import (
    AdapterType,
    Agent,
    ApiKey,
    Task,
    Workspace,
    WorkspaceRole,
)
from filo.storage.models import Base
from filo.storage.repo import Repository
from filo.storage.settings import reset_settings
from filo.trajectory.capture import CaptureMiddleware


# ── Fixtures ──────────────────────────────────────────────────────────────────

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
async def live(monkeypatch):
    """Spin up a real in-process broker. Yields (http_url, ws_url, broker, repo)."""
    monkeypatch.setenv("FILO_AUTH_DISABLED", "true")
    reset_settings()

    port = _free_port()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = Repository(sf)
    capture = CaptureMiddleware(repo)
    broker = Broker(repo, capture)
    app = build_app(broker)

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    await asyncio.sleep(0.4)

    http = f"http://127.0.0.1:{port}"
    ws = f"ws://127.0.0.1:{port}"
    yield http, ws, broker, repo

    server.should_exit = True
    await asyncio.sleep(0.15)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await engine.dispose()
    reset_settings()


@pytest.fixture
async def live_auth(monkeypatch):
    """Same as `live` but with auth ENABLED. Yields (http_url, ws_url, broker, repo, owner_key)."""
    monkeypatch.setenv("FILO_AUTH_DISABLED", "false")
    reset_settings()

    port = _free_port()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = Repository(sf)
    capture = CaptureMiddleware(repo)
    broker = Broker(repo, capture)
    await _seed_defaults(broker)
    app = build_app(broker)

    # Pre-seed an owner key for the default workspace
    ws = await repo.get_workspace_by_slug("default")
    raw_key, prefix = generate_api_key("default")
    api_key = ApiKey(
        workspace_id=ws.id,
        key_hash=hash_api_key(raw_key),
        name="test-owner",
        role=WorkspaceRole.owner,
        key_prefix=prefix,
    )
    await repo.create_api_key(api_key)

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    t = asyncio.create_task(server.serve())
    await asyncio.sleep(0.4)

    http = f"http://127.0.0.1:{port}"
    ws_url = f"ws://127.0.0.1:{port}"
    yield http, ws_url, broker, repo, raw_key

    server.should_exit = True
    await asyncio.sleep(0.15)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    await engine.dispose()
    reset_settings()


# ── 1. Health & discovery ─────────────────────────────────────────────────────

async def test_health_ok(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["auth_disabled"] is True


async def test_health_auth_mode_reflects_setting(live_auth):
    http, *_ = live_auth
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/health")
    assert r.json()["auth_disabled"] is False


async def test_well_known_agent_json(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/.well-known/agent.json")
    assert r.status_code == 200
    data = r.json()
    assert "name" in data
    assert "skills" in data


# ── 2. Workspaces ─────────────────────────────────────────────────────────────

async def test_create_and_list_workspaces(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/workspaces", json={"slug": "acme", "name": "Acme Corp"})
        assert r.status_code == 200
        ws = r.json()
        assert ws["slug"] == "acme"
        assert ws["name"] == "Acme Corp"
        assert "id" in ws

        r2 = await c.get(f"{http}/workspaces")
        assert r2.status_code == 200
        slugs = [w["slug"] for w in r2.json()]
        assert "acme" in slugs


async def test_create_workspace_duplicate_slug_returns_409(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/workspaces", json={"slug": "dup", "name": "Dup"})
        r = await c.post(f"{http}/workspaces", json={"slug": "dup", "name": "Dup2"})
    assert r.status_code == 409


async def test_get_workspace_by_slug(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/workspaces", json={"slug": "byslug", "name": "By Slug"})
        r = await c.get(f"{http}/workspaces/byslug")
    assert r.status_code == 200
    assert r.json()["slug"] == "byslug"


async def test_get_workspace_unknown_slug_returns_404(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/workspaces/does-not-exist")
    assert r.status_code == 404


async def test_workspace_missing_fields_returns_400(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/workspaces", json={"slug": ""})
    assert r.status_code == 400


# ── 3. Channels ───────────────────────────────────────────────────────────────

async def test_create_and_list_channels(live):
    http, _, broker, _ = live
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/channels", json={"name": "ops", "description": "Ops channel"})
        assert r.status_code == 200
        assert r.json()["name"] == "ops"

        r2 = await c.get(f"{http}/channels")
        assert r2.status_code == 200
        names = [ch["name"] for ch in r2.json()]
        assert "ops" in names


async def test_create_channel_duplicate_returns_409(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/channels", json={"name": "dupe-ch"})
        r = await c.post(f"{http}/channels", json={"name": "dupe-ch"})
    assert r.status_code == 409


async def test_workspace_channel_list(live):
    http, _, broker, repo = live
    ws = Workspace(slug="ch-ws", name="CH WS")
    await repo.create_workspace(ws)
    async with httpx.AsyncClient() as c:
        r = await c.post(
            f"{http}/workspaces/{ws.id}/channels",
            json={"name": "dev", "description": "Dev"},
        )
        assert r.status_code == 200
        r2 = await c.get(f"{http}/workspaces/{ws.id}/channels")
        assert any(ch["name"] == "dev" for ch in r2.json())


# ── 4. API Keys ───────────────────────────────────────────────────────────────

async def test_bootstrap_creates_owner_key(live):
    http, _, broker, repo = live
    ws = Workspace(slug="boot-e2e", name="Boot")
    await repo.create_workspace(ws)
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/workspaces/{ws.id}/api-keys", json={"name": "first"})
    assert r.status_code == 200
    data = r.json()
    assert data["role"] == "owner"
    assert data["raw_key"].startswith("filo_sk_")
    assert "key_hash" not in data
    assert "key_prefix" in data


async def test_bootstrap_closes_after_first_key(live_auth):
    http, _, broker, repo, _ = live_auth
    ws = Workspace(slug="boot-close-e2e", name="BC")
    await repo.create_workspace(ws)
    async with httpx.AsyncClient() as c:
        r1 = await c.post(f"{http}/workspaces/{ws.id}/api-keys", json={"name": "first"})
        assert r1.status_code == 200
        r2 = await c.post(f"{http}/workspaces/{ws.id}/api-keys", json={"name": "second"})
        assert r2.status_code == 401


async def test_list_api_keys_no_hash_in_response(live_auth):
    http, _, broker, repo, owner_key = live_auth
    ws = await repo.get_workspace_by_slug("default")
    async with httpx.AsyncClient() as c:
        r = await c.get(
            f"{http}/workspaces/{ws.id}/api-keys",
            headers={"X-API-Key": owner_key},
        )
    assert r.status_code == 200
    for k in r.json():
        assert "key_hash" not in k
        assert "key_prefix" in k


async def test_revoke_api_key(live_auth):
    http, _, broker, repo, owner_key = live_auth
    ws = await repo.get_workspace_by_slug("default")
    async with httpx.AsyncClient() as c:
        create_r = await c.post(
            f"{http}/workspaces/{ws.id}/api-keys",
            json={"name": "temp-key"},
            headers={"X-API-Key": owner_key},
        )
        key_id = create_r.json()["id"]
        r = await c.delete(
            f"{http}/workspaces/{ws.id}/api-keys/{key_id}",
            headers={"X-API-Key": owner_key},
        )
    assert r.status_code == 200
    assert r.json()["status"] == "revoked"


async def test_revoked_key_rejected_on_auth(live_auth):
    http, _, broker, repo, owner_key = live_auth
    ws = await repo.get_workspace_by_slug("default")
    async with httpx.AsyncClient() as c:
        cr = await c.post(
            f"{http}/workspaces/{ws.id}/api-keys",
            json={"name": "soon-revoked"},
            headers={"X-API-Key": owner_key},
        )
        new_raw = cr.json()["raw_key"]
        key_id = cr.json()["id"]
        await c.delete(
            f"{http}/workspaces/{ws.id}/api-keys/{key_id}",
            headers={"X-API-Key": owner_key},
        )
        # Revoked key can no longer authenticate
        r = await c.get(f"{http}/trajectories", headers={"X-API-Key": new_raw})
    assert r.status_code == 401


async def test_create_api_key_invalid_role_returns_400(live_auth):
    http, _, broker, repo, owner_key = live_auth
    ws = await repo.get_workspace_by_slug("default")
    async with httpx.AsyncClient() as c:
        r = await c.post(
            f"{http}/workspaces/{ws.id}/api-keys",
            json={"name": "bad", "role": "superadmin"},
            headers={"X-API-Key": owner_key},
        )
    assert r.status_code == 400


# ── 5. Agents ─────────────────────────────────────────────────────────────────

async def test_list_agents_empty_initially(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/agents")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


async def test_agent_registers_and_appears_in_list(live):
    http, ws_url, broker, _ = live
    agent = Agent(id="list-me", name="ListMe", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/agents")
    assert any(a["id"] == "list-me" for a in r.json())
    await adapter.disconnect()


async def test_agent_deregisters_on_disconnect(live):
    http, ws_url, broker, _ = live
    agent = Agent(id="bye-agent", name="Bye", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)
    await adapter.disconnect()
    await asyncio.sleep(0.2)

    assert "bye-agent" not in broker._connections


# ── 6. Presence ───────────────────────────────────────────────────────────────

async def test_presence_online_after_connect(live):
    http, ws_url, broker, _ = live
    agent = Agent(id="present-agent", name="Present", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/presence")
    assert r.status_code == 200
    presences = {p["agent_id"]: p["status"] for p in r.json()}
    assert presences.get("present-agent") == "online"
    await adapter.disconnect()


async def test_presence_offline_after_disconnect(live):
    http, ws_url, broker, _ = live
    agent = Agent(id="gone-agent", name="Gone", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)
    await adapter.disconnect()
    await asyncio.sleep(0.2)

    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/agents/gone-agent/presence")
    assert r.status_code == 200
    assert r.json()["status"] == "offline"


async def test_agent_presence_not_found_returns_404(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/agents/ghost-agent/presence")
    assert r.status_code == 404


# ── 7. Tasks & Trajectories ───────────────────────────────────────────────────

async def test_dispatch_task_and_get_trajectory(live):
    http, ws_url, broker, repo = live
    agent = Agent(id="worker", name="Worker", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={"done": True}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    task = Task(
        name="e2e-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        assigned_agent_id="worker",
        input={"x": "hello"},
    )
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/tasks", json=task.model_dump(mode="json"))
        assert r.status_code == 200
        traj_id = r.json()["trajectory_id"]

        await asyncio.sleep(0.5)

        r2 = await c.get(f"{http}/trajectories/{traj_id}")
        assert r2.status_code == 200
        assert r2.json()["trajectory"]["id"] == traj_id

        r3 = await c.get(f"{http}/trajectories")
        assert any(t["id"] == traj_id for t in r3.json())

    await adapter.disconnect()


async def test_dispatch_no_agent_returns_503(live):
    http, *_ = live
    task = Task(
        name="orphan",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        assigned_agent_id="nobody",
        input={},
    )
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/tasks", json=task.model_dump(mode="json"))
    assert r.status_code == 503


async def test_dispatch_capability_routing(live):
    http, ws_url, *_ = live
    handled: list[str] = []

    async def fn(inp: dict) -> dict:
        handled.append("yes")
        return {}

    agent = Agent(id="cap-agent", name="Cap", adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["summarize"])
    adapter = PythonCallableAdapter(agent, fn)
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    task = Task(
        name="cap-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        input={"text": "long article"},
        required_capabilities=["summarize"],
    )
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/tasks", json=task.model_dump(mode="json"))
    assert r.status_code == 200

    await asyncio.sleep(0.5)
    assert "yes" in handled
    await adapter.disconnect()


async def test_dispatch_capability_no_match_returns_503(live):
    http, ws_url, *_ = live
    agent = Agent(id="sql-agent", name="SQL", adapter_type=AdapterType.PYTHON_CALLABLE, capabilities=["sql"])
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    task = Task(
        name="need-quantum",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        input={},
        required_capabilities=["quantum"],
    )
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/tasks", json=task.model_dump(mode="json"))
    assert r.status_code == 503
    await adapter.disconnect()


async def test_trajectory_404_for_unknown_id(live):
    from uuid import uuid4
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/trajectories/{uuid4()}")
    assert r.status_code == 404


async def test_trajectories_filtered_by_channel(live):
    http, _, broker, repo = live
    ws = await repo.get_workspace_by_slug("default")
    from filo.core.schemas import Channel, Trajectory
    from uuid import uuid4

    ch = Channel(workspace_id=ws.id, name="filter-ch")
    await repo.create_channel(ch)

    traj_in = Trajectory(network_id=uuid4(), task_id=uuid4(), workspace_id=ws.id, channel_id=ch.id)
    traj_out = Trajectory(network_id=uuid4(), task_id=uuid4(), workspace_id=ws.id)
    await repo.create_trajectory(traj_in)
    await repo.create_trajectory(traj_out)

    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/trajectories?channel_id={ch.id}")
    ids = [t["id"] for t in r.json()]
    assert str(traj_in.id) in ids
    assert str(traj_out.id) not in ids


async def test_trajectory_children(live):
    http, ws_url, broker, repo = live
    agent = Agent(id="child-worker", name="CW", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    task = Task(
        name="parent-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        assigned_agent_id="child-worker",
        input={},
    )
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/tasks", json=task.model_dump(mode="json"))
        traj_id = r.json()["trajectory_id"]
        await asyncio.sleep(0.3)
        r2 = await c.get(f"{http}/trajectories/{traj_id}/children")
    assert r2.status_code == 200
    assert isinstance(r2.json(), list)
    await adapter.disconnect()


# ── 8. Direct Message ────────────────────────────────────────────────────────

async def test_direct_message_to_agent(live):
    http, ws_url, *_ = live
    received: list[dict] = []

    async def dm_fn(inp: dict) -> dict:
        received.append(inp)
        return {"ack": True}

    agent = Agent(id="dm-target", name="DM Target", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, dm_fn)
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    async with httpx.AsyncClient() as c:
        r = await c.post(
            f"{http}/agents/dm-target/dm",
            json={"text": "hello agent", "from_agent_id": "user"},
        )
    assert r.status_code == 200
    assert "trajectory_id" in r.json()

    await asyncio.sleep(0.5)
    assert any(inp.get("message") == "hello agent" for inp in received)
    await adapter.disconnect()


async def test_dm_to_missing_agent_returns_503(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.post(
            f"{http}/agents/ghost/dm",
            json={"text": "hello", "from_agent_id": "user"},
        )
    assert r.status_code == 503


# ── 9. Events & Subscriptions ─────────────────────────────────────────────────

async def test_create_subscription_and_list(live):
    http, _, broker, repo = live
    ws = await repo.get_workspace_by_slug("default")
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/subscriptions", json={
            "agent_id": "sub-agent",
            "pattern": "task.*",
            "workspace_id": str(ws.id),
        })
        assert r.status_code == 200
        sub_id = r.json()["id"]

        r2 = await c.get(f"{http}/subscriptions?agent_id=sub-agent")
        assert any(s["id"] == sub_id for s in r2.json())


async def test_delete_subscription(live):
    http, _, broker, repo = live
    ws = await repo.get_workspace_by_slug("default")
    async with httpx.AsyncClient() as c:
        cr = await c.post(f"{http}/subscriptions", json={
            "agent_id": "del-sub-agent",
            "pattern": "event.*",
            "workspace_id": str(ws.id),
        })
        sub_id = cr.json()["id"]
        r = await c.delete(f"{http}/subscriptions/{sub_id}")
        assert r.status_code == 200
        assert r.json()["status"] == "deleted"


async def test_publish_and_list_events(live):
    http, _, broker, repo = live
    ws = await repo.get_workspace_by_slug("default")
    from filo.core.schemas import Channel
    ch = Channel(workspace_id=ws.id, name="evt-ch")
    await repo.create_channel(ch)

    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/events", json={
            "channel_id": str(ch.id),
            "event_name": "agent.started",
            "workspace_id": str(ws.id),
            "payload": {"agent": "foo"},
        })
        assert r.status_code == 200

        r2 = await c.get(f"{http}/events?channel_id={ch.id}")
        assert r2.status_code == 200
        assert any(e["event_name"] == "agent.started" for e in r2.json())


# ── 10. Registry ──────────────────────────────────────────────────────────────

async def test_registry_lists_seeded_entries(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/registry")
    assert r.status_code == 200
    assert len(r.json()) > 0


async def test_registry_entry_by_id(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        entries = (await c.get(f"{http}/registry")).json()
        first_id = entries[0]["id"]
        r = await c.get(f"{http}/registry/{first_id}")
    assert r.status_code == 200
    assert r.json()["id"] == first_id


async def test_registry_entry_not_found(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/registry/does-not-exist")
    assert r.status_code == 404


async def test_registry_filter_by_tag(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/registry?tags=code")
    assert r.status_code == 200
    for entry in r.json():
        assert "code" in entry["tags"]


# ── 11. Export ────────────────────────────────────────────────────────────────

async def test_export_jsonl_empty(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/export?format=sft-jsonl")
    assert r.status_code == 200


async def test_export_jsonl_with_data(live):
    http, ws_url, broker, repo = live
    agent = Agent(id="export-agent", name="EA", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={"answer": 42}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    task = Task(
        name="export-task",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        assigned_agent_id="export-agent",
        input={"q": "test"},
    )
    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/tasks", json=task.model_dump(mode="json"))
        await asyncio.sleep(0.5)
        r = await c.get(f"{http}/export?format=sft-jsonl")
    assert r.status_code == 200
    await adapter.disconnect()


async def test_export_unsupported_format_returns_400(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/export?format=parquet")
    assert r.status_code == 400


# ── 12. Replay ────────────────────────────────────────────────────────────────

async def test_replay_trajectory(live):
    http, ws_url, broker, repo = live
    call_count = {"n": 0}

    async def replay_fn(inp: dict) -> dict:
        call_count["n"] += 1
        return {"replayed": True}

    agent = Agent(id="replay-agent", name="Replay", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, replay_fn)
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    task = Task(
        name="to-replay",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        assigned_agent_id="replay-agent",
        input={"data": "original"},
    )
    async with httpx.AsyncClient() as c:
        r1 = await c.post(f"{http}/tasks", json=task.model_dump(mode="json"))
        traj_id = r1.json()["trajectory_id"]
        await asyncio.sleep(0.5)

        r2 = await c.post(f"{http}/replay", json={"trajectory_id": traj_id})
        assert r2.status_code == 200
        new_traj_id = r2.json()["new_trajectory_id"]
        assert new_traj_id != traj_id

    await adapter.disconnect()


async def test_replay_unknown_trajectory_returns_404(live):
    from uuid import uuid4
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/replay", json={"trajectory_id": str(uuid4())})
    assert r.status_code == 404


# ── 13. Auth enforcement ──────────────────────────────────────────────────────

async def test_auth_required_on_trajectories_when_enabled(live_auth):
    http, *_ = live_auth
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/trajectories")
    assert r.status_code == 401


async def test_auth_required_on_agents_when_enabled(live_auth):
    http, *_ = live_auth
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/agents")
    assert r.status_code == 401


async def test_auth_required_on_tasks_when_enabled(live_auth):
    http, *_ = live_auth
    task = Task(
        name="t", input_schema={"type": "object"},
        output_schema={"type": "object"}, input={},
    )
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/tasks", json=task.model_dump(mode="json"))
    assert r.status_code == 401


async def test_valid_key_grants_access_to_trajectories(live_auth):
    http, _, broker, repo, owner_key = live_auth
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/trajectories", headers={"X-API-Key": owner_key})
    assert r.status_code == 200


async def test_invalid_key_returns_401(live_auth):
    http, *_ = live_auth
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/trajectories", headers={"X-API-Key": "filo_sk_fake_bad"})
    assert r.status_code == 401


async def test_health_always_open_regardless_of_auth(live_auth):
    http, *_ = live_auth
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/health")
    assert r.status_code == 200


async def test_cors_header_on_401_response(live_auth):
    http, *_ = live_auth
    async with httpx.AsyncClient() as c:
        r = await c.get(
            f"{http}/trajectories",
            headers={"origin": "http://localhost:3000"},
        )
    assert r.status_code == 401
    assert "access-control-allow-origin" in r.headers


# ── 14. Trajectory scoping (multi-workspace) ──────────────────────────────────

async def test_trajectories_scoped_per_workspace_via_api(live_auth):
    http, _, broker, repo, owner_key = live_auth
    ws_a = Workspace(slug="scope-a-e2e", name="A")
    ws_b = Workspace(slug="scope-b-e2e", name="B")
    await repo.create_workspace(ws_a)
    await repo.create_workspace(ws_b)

    raw_b, prefix_b = generate_api_key("scope-b-e2e")
    key_b = ApiKey(
        workspace_id=ws_b.id, key_hash=hash_api_key(raw_b),
        name="b-owner", role=WorkspaceRole.owner, key_prefix=prefix_b,
    )
    await repo.create_api_key(key_b)

    from filo.core.schemas import Task as T_, Trajectory
    from uuid import uuid4
    traj = Trajectory(network_id=uuid4(), task_id=uuid4(), workspace_id=ws_a.id)
    await repo.create_trajectory(traj)

    async with httpx.AsyncClient() as c:
        # workspace B key should not see workspace A trajectories
        r = await c.get(f"{http}/trajectories", headers={"X-API-Key": raw_b})
    assert r.status_code == 200
    ids = [t["id"] for t in r.json()]
    assert str(traj.id) not in ids


# ── 15. Heartbeat & stale agent reaping ──────────────────────────────────────

async def test_stale_agent_reaped(live):
    import time
    http, ws_url, broker, _ = live
    agent = Agent(id="stale-e2e", name="Stale", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    broker._last_seen["stale-e2e"] = time.monotonic() - 200
    await broker._reap_stale_agents()

    assert "stale-e2e" not in broker._connections


async def test_active_agent_not_reaped(live):
    http, ws_url, broker, _ = live
    agent = Agent(id="fresh-e2e", name="Fresh", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    await broker._reap_stale_agents()

    assert "fresh-e2e" in broker._connections
    await adapter.disconnect()


# ── 16. Task input validation ──────────────────────────────────────────────────

async def test_task_invalid_input_schema_returns_400(live):
    http, ws_url, *_ = live
    agent = Agent(id="strict-agent", name="Strict", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    task = Task(
        name="strict-task",
        input_schema={"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"]},
        output_schema={"type": "object"},
        assigned_agent_id="strict-agent",
        input={"x": "not-an-int"},
    )
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/tasks", json=task.model_dump(mode="json"))
    assert r.status_code == 400
    await adapter.disconnect()


# ── 17. Delegate endpoint ─────────────────────────────────────────────────────

async def test_delegate_task_to_child_trajectory(live):
    http, ws_url, broker, repo = live
    agent = Agent(id="delegate-agent", name="Del", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, AsyncMock(return_value={}))
    await adapter.register(ws_url)
    await asyncio.sleep(0.2)

    task = Task(
        name="parent",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        assigned_agent_id="delegate-agent",
        input={},
    )
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/tasks", json=task.model_dump(mode="json"))
        parent_traj_id = r.json()["trajectory_id"]
        await asyncio.sleep(0.2)

        child_task = Task(
            name="child",
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            assigned_agent_id="delegate-agent",
            input={},
        )
        r2 = await c.post(f"{http}/delegate", json={
            "task": child_task.model_dump(mode="json"),
            "parent_trajectory_id": parent_traj_id,
        })
    assert r2.status_code == 200
    assert "trajectory_id" in r2.json()
    await adapter.disconnect()


# ── 18. Memory store ──────────────────────────────────────────────────────────

async def test_memory_set_and_get(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/memory", json={"key": "db-driver", "value": {"lib": "asyncpg"}})
        assert r.status_code == 200
        assert r.json()["key"] == "db-driver"

        r2 = await c.get(f"{http}/memory/db-driver")
        assert r2.status_code == 200
        assert r2.json()["value"] == {"lib": "asyncpg"}


async def test_memory_upsert_updates_value(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/memory", json={"key": "version", "value": {"v": 1}})
        await c.post(f"{http}/memory", json={"key": "version", "value": {"v": 2}})
        r = await c.get(f"{http}/memory/version")
    assert r.json()["value"] == {"v": 2}


async def test_memory_get_missing_returns_404(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{http}/memory/no-such-key")
    assert r.status_code == 404


async def test_memory_post_missing_key_returns_400(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{http}/memory", json={"value": {"x": 1}})
    assert r.status_code == 400


async def test_memory_list_all(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/memory", json={"key": "k1", "value": {}})
        await c.post(f"{http}/memory", json={"key": "k2", "value": {}})
        r = await c.get(f"{http}/memory")
    assert r.status_code == 200
    keys = [e["key"] for e in r.json()]
    assert "k1" in keys and "k2" in keys


async def test_memory_list_filter_by_tag(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/memory", json={"key": "auth-cfg", "value": {}, "tags": ["auth"]})
        await c.post(f"{http}/memory", json={"key": "db-cfg", "value": {}, "tags": ["infra"]})
        r = await c.get(f"{http}/memory?tags=auth")
    assert r.status_code == 200
    keys = [e["key"] for e in r.json()]
    assert "auth-cfg" in keys
    assert "db-cfg" not in keys


async def test_memory_delete(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/memory", json={"key": "temp", "value": {}})
        r_del = await c.delete(f"{http}/memory/temp")
        assert r_del.status_code == 200
        assert r_del.json()["status"] == "deleted"
        r_get = await c.get(f"{http}/memory/temp")
    assert r_get.status_code == 404


async def test_memory_delete_nonexistent_returns_404(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        r = await c.delete(f"{http}/memory/ghost-key")
    assert r.status_code == 404


async def test_memory_namespaced_key(live):
    """Keys with slashes act as namespaces."""
    http, *_ = live
    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/memory", json={"key": "team/backend/style", "value": {"fmt": "ruff"}})
        r = await c.get(f"{http}/memory/team/backend/style")
    assert r.status_code == 200
    assert r.json()["value"] == {"fmt": "ruff"}


async def test_memory_scoped_per_workspace(live_auth):
    """Entries written with key A are invisible to workspace B."""
    http, ws_url, broker, repo, owner_key = live_auth

    # create a second workspace + key
    async with httpx.AsyncClient() as c:
        ws_b = (await c.post(f"{http}/workspaces", json={"slug": "mem-ws-b", "name": "B"})).json()
        key_b = (await c.post(
            f"{http}/workspaces/{ws_b['id']}/api-keys",
            json={"name": "k"},
        )).json()["raw_key"]

        # workspace A writes a memory entry
        await c.post(
            f"{http}/memory",
            headers={"X-API-Key": owner_key},
            json={"key": "secret", "value": {"data": "ws-a-only"}},
        )

        # workspace B cannot see it
        r = await c.get(f"{http}/memory/secret", headers={"X-API-Key": key_b})
    assert r.status_code == 404


async def test_memory_agent_context_round_trip(live):
    """Agent writes memory via ctx.remember; a second agent reads it via ctx.recall."""
    from filo.adapters.agent_context import AgentContext

    http, ws_url, broker, repo = live
    shared: dict = {}

    async def writer_fn(inp: dict, ctx: AgentContext) -> dict:
        await ctx.remember("shared-fact", {"answer": 42}, tags=["result"])
        return {}

    async def reader_fn(inp: dict, ctx: AgentContext) -> dict:
        entry = await ctx.recall("shared-fact")
        if entry:
            shared["value"] = entry.value
        return {}

    w_agent = Agent(id="mem-writer", name="W", adapter_type=AdapterType.PYTHON_CALLABLE)
    r_agent = Agent(id="mem-reader", name="R", adapter_type=AdapterType.PYTHON_CALLABLE)
    w_adapter = PythonCallableAdapter(w_agent, writer_fn)
    r_adapter = PythonCallableAdapter(r_agent, reader_fn)
    await w_adapter.register(ws_url)
    await r_adapter.register(ws_url)
    await asyncio.sleep(0.1)

    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/tasks", json={
            "name": "write", "input_schema": {"type": "object"},
            "output_schema": {"type": "object"}, "assigned_agent_id": "mem-writer", "input": {},
        })
        await asyncio.sleep(0.4)
        await c.post(f"{http}/tasks", json={
            "name": "read", "input_schema": {"type": "object"},
            "output_schema": {"type": "object"}, "assigned_agent_id": "mem-reader", "input": {},
        })
        await asyncio.sleep(0.4)

    assert shared.get("value") == {"answer": 42}
    await w_adapter.disconnect()
    await r_adapter.disconnect()


async def test_memory_list_filter_by_agent_id(live):
    http, *_ = live
    async with httpx.AsyncClient() as c:
        await c.post(f"{http}/memory", json={"key": "alice-note", "value": {}, "agent_id": "alice"})
        await c.post(f"{http}/memory", json={"key": "bob-note", "value": {}, "agent_id": "bob"})
        r = await c.get(f"{http}/memory?agent_id=alice")
    assert r.status_code == 200
    keys = [e["key"] for e in r.json()]
    assert "alice-note" in keys
    assert "bob-note" not in keys


async def test_memory_response_never_exposes_workspace_of_other(live_auth):
    """List /memory only returns entries for the authenticated workspace."""
    http, ws_url, broker, repo, owner_key = live_auth

    async with httpx.AsyncClient() as c:
        ws_b = (await c.post(f"{http}/workspaces", json={"slug": "iso-b2", "name": "B2"})).json()
        key_b = (await c.post(
            f"{http}/workspaces/{ws_b['id']}/api-keys",
            json={"name": "k"},
        )).json()["raw_key"]

        await c.post(
            f"{http}/memory",
            headers={"X-API-Key": owner_key},
            json={"key": "ws-a-entry", "value": {}},
        )
        await c.post(
            f"{http}/memory",
            headers={"X-API-Key": key_b},
            json={"key": "ws-b-entry", "value": {}},
        )

        r_a = await c.get(f"{http}/memory", headers={"X-API-Key": owner_key})
        r_b = await c.get(f"{http}/memory", headers={"X-API-Key": key_b})

    a_keys = [e["key"] for e in r_a.json()]
    b_keys = [e["key"] for e in r_b.json()]
    assert "ws-a-entry" in a_keys and "ws-b-entry" not in a_keys
    assert "ws-b-entry" in b_keys and "ws-a-entry" not in b_keys
