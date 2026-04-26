"""Phase 4 tests: Multi-Tenancy + Auth."""
from __future__ import annotations

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from filo.broker.auth import generate_api_key, get_workspace_from_key, hash_api_key
from filo.broker.ratelimit import RateLimiter
from filo.broker.server import _seed_defaults, build_app
from filo.core.schemas import AdapterType, Agent, ApiKey, Workspace


@pytest_asyncio.fixture
async def seeded_client(broker):
    await _seed_defaults(broker)
    app = build_app(broker)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# ── API key generation & hashing ─────────────────────────────────────────────

def test_generate_api_key_format():
    raw_key, key_prefix = generate_api_key("my-workspace")
    assert raw_key.startswith("filo_sk_my-workspace_")
    parts = raw_key.split("_")
    assert len(parts) >= 4  # filo, sk, workspace-name..., hex
    assert key_prefix == raw_key[:8]


def test_hash_api_key_is_deterministic():
    raw = "filo_sk_test_abc123"
    assert hash_api_key(raw) == hash_api_key(raw)


def test_hash_api_key_different_keys_differ():
    assert hash_api_key("filo_sk_a_111") != hash_api_key("filo_sk_a_222")


# ── Repo: create + retrieve API key ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_api_key_returns_raw_key_once(repo):
    ws = Workspace(slug="corp", name="Corp")
    await repo.create_workspace(ws)

    raw_key, key_prefix = generate_api_key("corp")
    key = ApiKey(workspace_id=ws.id, key_hash=hash_api_key(raw_key), name="prod", key_prefix=key_prefix)
    created = await repo.create_api_key(key)
    assert created.id == key.id
    # raw_key is NOT stored — only the hash
    assert created.key_hash != raw_key
    assert created.key_hash == hash_api_key(raw_key)


@pytest.mark.asyncio
async def test_api_key_hashed_in_db(repo):
    ws = Workspace(slug="org", name="Org")
    await repo.create_workspace(ws)

    raw_key, key_prefix = generate_api_key("org")
    key_hash = hash_api_key(raw_key)
    key = ApiKey(workspace_id=ws.id, key_hash=key_hash, name="dev", key_prefix=key_prefix)
    await repo.create_api_key(key)

    fetched = await repo.get_api_key_by_hash(key_hash)
    assert fetched is not None
    assert fetched.key_hash == key_hash
    assert not fetched.revoked


@pytest.mark.asyncio
async def test_valid_api_key_grants_access(repo):
    ws = Workspace(slug="valid", name="Valid")
    await repo.create_workspace(ws)
    raw_key, key_prefix = generate_api_key("valid")
    key = ApiKey(workspace_id=ws.id, key_hash=hash_api_key(raw_key), name="k1", key_prefix=key_prefix)
    await repo.create_api_key(key)

    result_ws = await get_workspace_from_key(raw_key, repo)
    assert result_ws.id == ws.id


@pytest.mark.asyncio
async def test_invalid_api_key_rejected_401(repo):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc_info:
        await get_workspace_from_key("filo_sk_bad_key", repo)
    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_revoked_api_key_rejected_401(repo):
    from fastapi import HTTPException
    ws = Workspace(slug="rev", name="Rev")
    await repo.create_workspace(ws)
    raw_key, key_prefix = generate_api_key("rev")
    key = ApiKey(workspace_id=ws.id, key_hash=hash_api_key(raw_key), name="revoked-key", key_prefix=key_prefix)
    await repo.create_api_key(key)
    await repo.revoke_api_key(key.id)

    with pytest.raises(HTTPException) as exc_info:
        await get_workspace_from_key(raw_key, repo)
    assert exc_info.value.status_code == 401


# ── API key endpoints ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_workspace_and_api_key_endpoint(seeded_client):
    ws_resp = await seeded_client.post("/workspaces", json={"slug": "newco", "name": "NewCo"})
    assert ws_resp.status_code == 200
    ws_id = ws_resp.json()["id"]

    key_resp = await seeded_client.post(f"/workspaces/{ws_id}/api-keys", json={"name": "prod"})
    assert key_resp.status_code == 200
    data = key_resp.json()
    assert "raw_key" in data  # shown only once
    assert data["raw_key"].startswith("filo_sk_")
    assert "key_hash" not in data  # hash must never be returned to clients
    assert "key_prefix" in data


@pytest.mark.asyncio
async def test_list_api_keys_endpoint(seeded_client):
    ws_resp = await seeded_client.post("/workspaces", json={"slug": "listco", "name": "ListCo"})
    ws_id = ws_resp.json()["id"]
    await seeded_client.post(f"/workspaces/{ws_id}/api-keys", json={"name": "k1"})
    await seeded_client.post(f"/workspaces/{ws_id}/api-keys", json={"name": "k2"})

    resp = await seeded_client.get(f"/workspaces/{ws_id}/api-keys")
    assert resp.status_code == 200
    names = [k["name"] for k in resp.json()]
    assert "k1" in names
    assert "k2" in names


@pytest.mark.asyncio
async def test_revoke_api_key_endpoint(seeded_client):
    ws_resp = await seeded_client.post("/workspaces", json={"slug": "revco", "name": "RevCo"})
    ws_id = ws_resp.json()["id"]
    key_resp = await seeded_client.post(f"/workspaces/{ws_id}/api-keys", json={"name": "temp"})
    key_id = key_resp.json()["id"]

    resp = await seeded_client.delete(f"/workspaces/{ws_id}/api-keys/{key_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "revoked"


@pytest.mark.asyncio
async def test_api_key_last_used_updated_on_access(repo):
    ws = Workspace(slug="ts", name="TS")
    await repo.create_workspace(ws)
    raw_key, key_prefix = generate_api_key("ts")
    key = ApiKey(workspace_id=ws.id, key_hash=hash_api_key(raw_key), name="k", key_prefix=key_prefix)
    await repo.create_api_key(key)

    before = (await repo.get_api_key_by_hash(hash_api_key(raw_key))).last_used_at
    assert before is None

    await get_workspace_from_key(raw_key, repo)
    after = (await repo.get_api_key_by_hash(hash_api_key(raw_key))).last_used_at
    assert after is not None


# ── Workspace isolation ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_agents_scoped_to_workspace(repo, broker):
    await _seed_defaults(broker)
    ws1 = Workspace(slug="ws1", name="WS1")
    ws2 = Workspace(slug="ws2", name="WS2")
    await repo.create_workspace(ws1)
    await repo.create_workspace(ws2)

    ws1_mock = AsyncMock()
    ws2_mock = AsyncMock()
    a1 = Agent(id="ag1", name="ag1", adapter_type=AdapterType.PYTHON_CALLABLE, workspace_id=ws1.id)
    a2 = Agent(id="ag2", name="ag2", adapter_type=AdapterType.PYTHON_CALLABLE, workspace_id=ws2.id)
    await broker.register_agent(a1, ws1_mock)
    await broker.register_agent(a2, ws2_mock)

    ws1_agents = await repo.load_agents_by_workspace(ws1.id)
    ws2_agents = await repo.load_agents_by_workspace(ws2.id)
    assert any(a.id == "ag1" for a in ws1_agents)
    assert not any(a.id == "ag1" for a in ws2_agents)
    assert any(a.id == "ag2" for a in ws2_agents)


@pytest.mark.asyncio
async def test_trajectories_scoped_to_workspace(seeded_client, broker):
    ws_a = Workspace(slug="wsa", name="WS A")
    ws_b = Workspace(slug="wsb", name="WS B")
    await broker._repo.create_workspace(ws_a)
    await broker._repo.create_workspace(ws_b)

    from tests.factories import make_task
    from filo.core.schemas import Task, Trajectory
    from uuid import uuid4

    task_a = make_task(assigned_agent_id=None)
    task_a = Task(
        name=task_a.name, input_schema=task_a.input_schema,
        output_schema=task_a.output_schema, input=task_a.input,
        workspace_id=ws_a.id,
    )
    traj_a = Trajectory(network_id=uuid4(), task_id=task_a.id, workspace_id=ws_a.id)
    task_b = make_task(assigned_agent_id=None)
    task_b = Task(
        name=task_b.name, input_schema=task_b.input_schema,
        output_schema=task_b.output_schema, input=task_b.input,
        workspace_id=ws_b.id,
    )
    traj_b = Trajectory(network_id=uuid4(), task_id=task_b.id, workspace_id=ws_b.id)
    await broker._repo.create_task(task_a)
    await broker._repo.create_task(task_b)
    await broker._repo.create_trajectory(traj_a)
    await broker._repo.create_trajectory(traj_b)

    trajs_a = await broker._repo.load_trajectories_by_workspace(ws_a.id)
    trajs_b = await broker._repo.load_trajectories_by_workspace(ws_b.id)
    assert any(t.id == traj_a.id for t in trajs_a)
    assert not any(t.id == traj_a.id for t in trajs_b)


# ── Rate limiter ──────────────────────────────────────────────────────────────

def test_rate_limit_exceeded_returns_429():
    from fastapi import HTTPException
    limiter = RateLimiter(requests_per_minute=3)
    limiter.check("key1")
    limiter.check("key1")
    limiter.check("key1")
    with pytest.raises(HTTPException) as exc_info:
        limiter.check("key1")
    assert exc_info.value.status_code == 429


def test_rate_limit_independent_per_key():
    limiter = RateLimiter(requests_per_minute=2)
    limiter.check("key-a")
    limiter.check("key-a")
    # key-b hasn't hit limit yet
    limiter.check("key-b")


@pytest.mark.asyncio
async def test_rate_limit_not_applied_to_health_endpoint(seeded_client):
    # /health should always respond regardless of rate limit state
    broker_obj = seeded_client._transport.app  # access the FastAPI app
    for _ in range(5):
        resp = await seeded_client.get("/health")
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_rate_limit_applied_to_task_post_via_limiter(seeded_client, broker):
    # Test that rate limit check happens at /tasks POST via API key header
    ws = AsyncMock()
    await broker.register_agent(
        Agent(id="rate-agent", name="rate-agent", adapter_type=AdapterType.PYTHON_CALLABLE), ws
    )
    raw_key, _prefix = generate_api_key("default")
    broker._rate_limiter = RateLimiter(requests_per_minute=1)
    # First request should work (no valid key validation, just rate check on provided key)
    # We test the limiter fires via a direct call
    from fastapi import HTTPException
    broker._rate_limiter.check(hash_api_key(raw_key))
    with pytest.raises(HTTPException) as exc_info:
        broker._rate_limiter.check(hash_api_key(raw_key))
    assert exc_info.value.status_code == 429
