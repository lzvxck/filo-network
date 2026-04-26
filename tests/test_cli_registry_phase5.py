"""Phase 5 tests: CLI Launcher + Agent Registry."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from typer.testing import CliRunner

from filo.broker.server import _seed_defaults, build_app
from filo.cli import app as cli_app
from filo.core.schemas import AdapterType, RegistryEntry


runner = CliRunner()


@pytest_asyncio.fixture
async def seeded_client(broker):
    await _seed_defaults(broker)
    app = build_app(broker)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# ── Config TOML ───────────────────────────────────────────────────────────────

def test_config_toml_read_write(tmp_path):
    import filo.config as cfg_mod
    # Patch the config dir to tmp_path
    orig_dir = cfg_mod._CONFIG_DIR
    orig_file = cfg_mod._CONFIG_FILE
    cfg_mod._CONFIG_DIR = tmp_path
    cfg_mod._CONFIG_FILE = tmp_path / "config.toml"
    try:
        assert cfg_mod.get_current_workspace() is None
        cfg_mod.set_current_workspace("test-ws", "ws://localhost:8700")
        assert cfg_mod.get_current_workspace() == "test-ws"
        cfg_mod.save_workspace_key("test-ws", "filo_sk_test_abc", "ws://localhost:8700")
        assert cfg_mod.get_api_key("test-ws") == "filo_sk_test_abc"
        assert "test-ws" in cfg_mod.list_workspaces_config()
    finally:
        cfg_mod._CONFIG_DIR = orig_dir
        cfg_mod._CONFIG_FILE = orig_file


# ── Registry schema ───────────────────────────────────────────────────────────

def test_registry_entry_schema():
    entry = RegistryEntry(
        id="my-agent",
        name="My Agent",
        adapter_type=AdapterType.PYTHON_CALLABLE,
        tags=["demo"],
    )
    assert entry.id == "my-agent"
    assert entry.adapter_type == AdapterType.PYTHON_CALLABLE


# ── Registry repo tests ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_registry_upsert_and_get(repo):
    entry = RegistryEntry(
        id="demo-agent",
        name="Demo Agent",
        adapter_type=AdapterType.PYTHON_CALLABLE,
        tags=["demo"],
        author="Test",
    )
    await repo.upsert_registry_entry(entry)
    fetched = await repo.get_registry_entry("demo-agent")
    assert fetched is not None
    assert fetched.name == "Demo Agent"


@pytest.mark.asyncio
async def test_registry_list(repo):
    for i in range(3):
        await repo.upsert_registry_entry(RegistryEntry(
            id=f"agent-{i}", name=f"Agent {i}",
            adapter_type=AdapterType.PYTHON_CALLABLE,
            tags=["chat"] if i < 2 else ["code"],
        ))
    all_entries = await repo.list_registry_entries()
    assert len(all_entries) >= 3


@pytest.mark.asyncio
async def test_registry_filter_by_tags(repo):
    await repo.upsert_registry_entry(RegistryEntry(id="a1", name="A1", adapter_type=AdapterType.PYTHON_CALLABLE, tags=["code"]))
    await repo.upsert_registry_entry(RegistryEntry(id="a2", name="A2", adapter_type=AdapterType.PYTHON_CALLABLE, tags=["chat"]))

    code_entries = await repo.list_registry_entries(tags=["code"])
    ids = [e.id for e in code_entries]
    assert "a1" in ids
    assert "a2" not in ids


@pytest.mark.asyncio
async def test_registry_filter_by_adapter_type(repo):
    await repo.upsert_registry_entry(RegistryEntry(id="cc1", name="CC1", adapter_type=AdapterType.CLAUDE_CODE, tags=[]))
    await repo.upsert_registry_entry(RegistryEntry(id="py1", name="PY1", adapter_type=AdapterType.PYTHON_CALLABLE, tags=[]))

    cc_entries = await repo.list_registry_entries(adapter_type="claude_code")
    ids = [e.id for e in cc_entries]
    assert "cc1" in ids
    assert "py1" not in ids


# ── Registry API endpoints ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_registry_list_endpoint(seeded_client):
    resp = await seeded_client.get("/registry")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


@pytest.mark.asyncio
async def test_builtin_entries_seeded_on_startup(seeded_client):
    resp = await seeded_client.get("/registry")
    ids = [e["id"] for e in resp.json()]
    assert "claude-code" in ids
    assert "summarizer" in ids
    assert "evaluator" in ids


@pytest.mark.asyncio
async def test_registry_get_single_entry(seeded_client):
    resp = await seeded_client.get("/registry/claude-code")
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == "claude-code"
    assert data["adapter_type"] == "claude_code"


@pytest.mark.asyncio
async def test_registry_get_unknown_returns_404(seeded_client):
    resp = await seeded_client.get("/registry/nonexistent")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_registry_publish_entry(seeded_client):
    resp = await seeded_client.post("/registry", json={
        "id": "custom-agent",
        "name": "Custom Agent",
        "adapter_type": "python_callable",
        "tags": ["custom"],
        "author": "Me",
    })
    assert resp.status_code == 200
    assert resp.json()["id"] == "custom-agent"


@pytest.mark.asyncio
async def test_registry_update_entry(seeded_client):
    await seeded_client.post("/registry", json={
        "id": "to-update",
        "name": "Old Name",
        "adapter_type": "python_callable",
        "tags": [],
    })
    resp = await seeded_client.put("/registry/to-update", json={
        "name": "New Name",
        "adapter_type": "python_callable",
        "tags": ["updated"],
    })
    assert resp.status_code == 200
    assert resp.json()["name"] == "New Name"


@pytest.mark.asyncio
async def test_registry_filter_endpoint_by_tags(seeded_client):
    resp = await seeded_client.get("/registry?tags=code")
    assert resp.status_code == 200
    entries = resp.json()
    assert all("code" in e["tags"] for e in entries)


@pytest.mark.asyncio
async def test_registry_filter_endpoint_by_adapter_type(seeded_client):
    resp = await seeded_client.get("/registry?adapter_type=claude_code")
    assert resp.status_code == 200
    entries = resp.json()
    assert all(e["adapter_type"] == "claude_code" for e in entries)


# ── CLI workspace commands ────────────────────────────────────────────────────

def test_workspace_use_writes_config(tmp_path):
    import filo.config as cfg_mod
    orig_dir = cfg_mod._CONFIG_DIR
    orig_file = cfg_mod._CONFIG_FILE
    cfg_mod._CONFIG_DIR = tmp_path
    cfg_mod._CONFIG_FILE = tmp_path / "config.toml"
    try:
        result = runner.invoke(cli_app, ["workspace", "use", "my-team"])
        assert result.exit_code == 0
        assert cfg_mod.get_current_workspace() == "my-team"
    finally:
        cfg_mod._CONFIG_DIR = orig_dir
        cfg_mod._CONFIG_FILE = orig_file


# ── CLI channel publish ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_channel_publish_via_api(seeded_client, broker):
    ch_resp = await seeded_client.get("/channels")
    ch_id = ch_resp.json()[0]["id"]

    resp = await seeded_client.post("/events", json={
        "channel_id": ch_id,
        "event_name": "cli.test",
        "payload": {"source": "cli"},
    })
    assert resp.status_code == 200
    assert resp.json()["event_name"] == "cli.test"
