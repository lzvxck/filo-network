"""Tests for the workspace memory store."""
from __future__ import annotations

from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from filo.broker.server import _seed_defaults, build_app
from filo.core.schemas import MemoryEntry, Workspace


# ── Schema ────────────────────────────────────────────────────────────────────

def test_memory_entry_defaults():
    ws_id = uuid4()
    entry = MemoryEntry(workspace_id=ws_id, key="test-key", value={"x": 1})
    assert entry.workspace_id == ws_id
    assert entry.key == "test-key"
    assert entry.value == {"x": 1}
    assert entry.agent_id is None
    assert entry.tags == []
    assert entry.created_at is not None
    assert entry.updated_at is not None


def test_memory_entry_with_tags_and_agent():
    entry = MemoryEntry(
        workspace_id=uuid4(),
        key="decision",
        value={"choice": "JWT"},
        agent_id="architect",
        tags=["auth", "design"],
    )
    assert entry.agent_id == "architect"
    assert "auth" in entry.tags


# ── Repo: set + get ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_set_memory_creates_entry(repo):
    ws = Workspace(slug="m1", name="M1")
    await repo.create_workspace(ws)

    entry = MemoryEntry(workspace_id=ws.id, key="k1", value={"v": 1})
    saved = await repo.set_memory(entry)

    assert saved.key == "k1"
    assert saved.value == {"v": 1}
    assert saved.workspace_id == ws.id


@pytest.mark.asyncio
async def test_get_memory_returns_entry(repo):
    ws = Workspace(slug="m2", name="M2")
    await repo.create_workspace(ws)

    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="fact", value={"note": "hello"}))
    fetched = await repo.get_memory(ws.id, "fact")

    assert fetched is not None
    assert fetched.value == {"note": "hello"}


@pytest.mark.asyncio
async def test_get_memory_missing_key_returns_none(repo):
    ws = Workspace(slug="m3", name="M3")
    await repo.create_workspace(ws)

    result = await repo.get_memory(ws.id, "nonexistent")
    assert result is None


# ── Repo: upsert behaviour ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_set_memory_upserts_on_same_key(repo):
    ws = Workspace(slug="m4", name="M4")
    await repo.create_workspace(ws)

    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="cfg", value={"v": 1}))
    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="cfg", value={"v": 2}))

    fetched = await repo.get_memory(ws.id, "cfg")
    assert fetched is not None
    assert fetched.value == {"v": 2}


@pytest.mark.asyncio
async def test_set_memory_upsert_preserves_created_at(repo):
    ws = Workspace(slug="m5", name="M5")
    await repo.create_workspace(ws)

    first = await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="ts", value={"n": 1}))
    second = await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="ts", value={"n": 2}))

    assert second.created_at == first.created_at


@pytest.mark.asyncio
async def test_set_memory_updates_updated_at_on_upsert(repo):
    import asyncio
    ws = Workspace(slug="m6", name="M6")
    await repo.create_workspace(ws)

    first = await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="t", value={"n": 1}))
    await asyncio.sleep(0.01)
    second = await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="t", value={"n": 2}))

    assert second.updated_at >= first.updated_at


# ── Repo: list ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_memory_returns_all_for_workspace(repo):
    ws = Workspace(slug="m7", name="M7")
    await repo.create_workspace(ws)

    for i in range(3):
        await repo.set_memory(MemoryEntry(workspace_id=ws.id, key=f"key-{i}", value={"i": i}))

    entries = await repo.list_memory(ws.id)
    assert len(entries) == 3


@pytest.mark.asyncio
async def test_list_memory_filters_by_tag(repo):
    ws = Workspace(slug="m8", name="M8")
    await repo.create_workspace(ws)

    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="a", value={}, tags=["auth"]))
    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="b", value={}, tags=["db"]))
    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="c", value={}, tags=["auth", "db"]))

    auth_entries = await repo.list_memory(ws.id, tags=["auth"])
    assert len(auth_entries) == 2
    assert all("auth" in e.tags for e in auth_entries)


@pytest.mark.asyncio
async def test_list_memory_filters_by_agent_id(repo):
    ws = Workspace(slug="m9", name="M9")
    await repo.create_workspace(ws)

    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="a1", value={}, agent_id="alice"))
    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="b1", value={}, agent_id="bob"))

    alice_entries = await repo.list_memory(ws.id, agent_id="alice")
    assert len(alice_entries) == 1
    assert alice_entries[0].agent_id == "alice"


@pytest.mark.asyncio
async def test_list_memory_empty_workspace(repo):
    ws = Workspace(slug="m10", name="M10")
    await repo.create_workspace(ws)

    entries = await repo.list_memory(ws.id)
    assert entries == []


# ── Repo: workspace isolation ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_memory_isolated_per_workspace(repo):
    ws_a = Workspace(slug="iso-a", name="A")
    ws_b = Workspace(slug="iso-b", name="B")
    await repo.create_workspace(ws_a)
    await repo.create_workspace(ws_b)

    await repo.set_memory(MemoryEntry(workspace_id=ws_a.id, key="shared-key", value={"who": "A"}))
    await repo.set_memory(MemoryEntry(workspace_id=ws_b.id, key="shared-key", value={"who": "B"}))

    a_entry = await repo.get_memory(ws_a.id, "shared-key")
    b_entry = await repo.get_memory(ws_b.id, "shared-key")

    assert a_entry is not None and a_entry.value == {"who": "A"}
    assert b_entry is not None and b_entry.value == {"who": "B"}


@pytest.mark.asyncio
async def test_list_memory_does_not_cross_workspaces(repo):
    ws_a = Workspace(slug="ls-a", name="A")
    ws_b = Workspace(slug="ls-b", name="B")
    await repo.create_workspace(ws_a)
    await repo.create_workspace(ws_b)

    await repo.set_memory(MemoryEntry(workspace_id=ws_a.id, key="only-a", value={}))

    b_entries = await repo.list_memory(ws_b.id)
    assert b_entries == []


# ── Repo: delete ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_delete_memory_removes_entry(repo):
    ws = Workspace(slug="del1", name="D1")
    await repo.create_workspace(ws)
    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="bye", value={}))

    deleted = await repo.delete_memory(ws.id, "bye")
    assert deleted is True
    assert await repo.get_memory(ws.id, "bye") is None


@pytest.mark.asyncio
async def test_delete_memory_returns_false_for_missing_key(repo):
    ws = Workspace(slug="del2", name="D2")
    await repo.create_workspace(ws)

    deleted = await repo.delete_memory(ws.id, "does-not-exist")
    assert deleted is False


@pytest.mark.asyncio
async def test_delete_memory_does_not_affect_other_keys(repo):
    ws = Workspace(slug="del3", name="D3")
    await repo.create_workspace(ws)
    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="keep", value={"x": 1}))
    await repo.set_memory(MemoryEntry(workspace_id=ws.id, key="remove", value={}))

    await repo.delete_memory(ws.id, "remove")

    assert await repo.get_memory(ws.id, "keep") is not None
    assert await repo.get_memory(ws.id, "remove") is None


# ── API endpoints ─────────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def client(broker):
    await _seed_defaults(broker)
    app = build_app(broker)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
async def test_post_memory_creates_entry(client):
    r = await client.post("/memory", json={"key": "design", "value": {"choice": "JWT"}})
    assert r.status_code == 200
    data = r.json()
    assert data["key"] == "design"
    assert data["value"] == {"choice": "JWT"}


@pytest.mark.asyncio
async def test_post_memory_missing_key_returns_400(client):
    r = await client.post("/memory", json={"value": {"x": 1}})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_get_memory_by_key(client):
    await client.post("/memory", json={"key": "api-version", "value": {"v": "2.0"}})
    r = await client.get("/memory/api-version")
    assert r.status_code == 200
    assert r.json()["value"] == {"v": "2.0"}


@pytest.mark.asyncio
async def test_get_memory_not_found_returns_404(client):
    r = await client.get("/memory/no-such-key")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_list_memory_endpoint(client):
    await client.post("/memory", json={"key": "e1", "value": {}, "tags": ["x"]})
    await client.post("/memory", json={"key": "e2", "value": {}, "tags": ["y"]})

    r = await client.get("/memory")
    assert r.status_code == 200
    keys = [e["key"] for e in r.json()]
    assert "e1" in keys
    assert "e2" in keys


@pytest.mark.asyncio
async def test_list_memory_filter_by_tag(client):
    await client.post("/memory", json={"key": "t1", "value": {}, "tags": ["auth"]})
    await client.post("/memory", json={"key": "t2", "value": {}, "tags": ["db"]})

    r = await client.get("/memory?tags=auth")
    assert r.status_code == 200
    keys = [e["key"] for e in r.json()]
    assert "t1" in keys
    assert "t2" not in keys


@pytest.mark.asyncio
async def test_delete_memory_endpoint(client):
    await client.post("/memory", json={"key": "temp", "value": {}})
    r = await client.delete("/memory/temp")
    assert r.status_code == 200
    assert r.json()["status"] == "deleted"

    r2 = await client.get("/memory/temp")
    assert r2.status_code == 404


@pytest.mark.asyncio
async def test_delete_memory_not_found_returns_404(client):
    r = await client.delete("/memory/phantom-key")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_post_memory_upsert_via_api(client):
    await client.post("/memory", json={"key": "cfg", "value": {"v": 1}})
    await client.post("/memory", json={"key": "cfg", "value": {"v": 2}})

    r = await client.get("/memory/cfg")
    assert r.json()["value"] == {"v": 2}


@pytest.mark.asyncio
async def test_memory_key_with_slashes(client):
    """Keys can contain slash separators for namespacing."""
    await client.post("/memory", json={"key": "team/auth/decision", "value": {"algo": "JWT"}})
    r = await client.get("/memory/team/auth/decision")
    assert r.status_code == 200
    assert r.json()["value"] == {"algo": "JWT"}


# ── AgentContext integration ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_agent_context_remember_and_recall(live_broker):
    """Agent uses ctx.remember/recall during task execution."""
    import asyncio
    from unittest.mock import AsyncMock
    from filo.adapters.python_callable import PythonCallableAdapter
    from filo.core.schemas import Agent, AdapterType, Task
    from filo.adapters.agent_context import AgentContext

    http_url, ws_url, broker, repo = live_broker

    recalled: dict = {}

    async def writer(inp: dict, ctx: AgentContext) -> dict:
        await ctx.remember("code-style", {"lang": "python", "style": "ruff"}, tags=["dev"])
        return {"done": True}

    async def reader(inp: dict, ctx: AgentContext) -> dict:
        entry = await ctx.recall("code-style")
        if entry:
            recalled["value"] = entry.value
        return {"found": entry is not None}

    agent_w = Agent(id="writer", name="W", adapter_type=AdapterType.PYTHON_CALLABLE)
    agent_r = Agent(id="reader", name="R", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter_w = PythonCallableAdapter(agent_w, writer)
    adapter_r = PythonCallableAdapter(agent_r, reader)
    await adapter_w.register(ws_url)
    await adapter_r.register(ws_url)
    await asyncio.sleep(0.1)

    import httpx
    async with httpx.AsyncClient() as c:
        await c.post(f"{http_url}/tasks", json={
            "name": "write", "input_schema": {"type": "object"},
            "output_schema": {"type": "object"}, "assigned_agent_id": "writer", "input": {},
        })
        await asyncio.sleep(0.4)
        await c.post(f"{http_url}/tasks", json={
            "name": "read", "input_schema": {"type": "object"},
            "output_schema": {"type": "object"}, "assigned_agent_id": "reader", "input": {},
        })
        await asyncio.sleep(0.4)

    assert recalled.get("value") == {"lang": "python", "style": "ruff"}
    await adapter_w.disconnect()
    await adapter_r.disconnect()


@pytest.mark.asyncio
async def test_agent_context_forget(live_broker):
    import asyncio
    from filo.adapters.python_callable import PythonCallableAdapter
    from filo.core.schemas import Agent, AdapterType
    from filo.adapters.agent_context import AgentContext

    http_url, ws_url, broker, repo = live_broker
    forgotten: dict = {}

    async def cleanup(inp: dict, ctx: AgentContext) -> dict:
        await ctx.remember("temp-key", {"x": 1})
        await ctx.forget("temp-key")
        entry = await ctx.recall("temp-key")
        forgotten["entry"] = entry
        return {}

    agent = Agent(id="cleanup-agent", name="C", adapter_type=AdapterType.PYTHON_CALLABLE)
    adapter = PythonCallableAdapter(agent, cleanup)
    await adapter.register(ws_url)
    await asyncio.sleep(0.1)

    import httpx
    async with httpx.AsyncClient() as c:
        await c.post(f"{http_url}/tasks", json={
            "name": "clean", "input_schema": {"type": "object"},
            "output_schema": {"type": "object"}, "assigned_agent_id": "cleanup-agent", "input": {},
        })
        await asyncio.sleep(0.4)

    assert forgotten.get("entry") is None
    await adapter.disconnect()
