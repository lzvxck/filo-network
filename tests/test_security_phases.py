"""Security & multi-tenancy phase tests (Phases 1-6)."""
from __future__ import annotations

import pytest
import pytest_asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from filo.broker.auth import (
    WorkspaceContext,
    extract_api_key,
    generate_api_key,
    get_workspace_context,
    hash_api_key,
)
from filo.broker.ratelimit import RateLimiter
from filo.broker.server import Broker, _seed_defaults, build_app
from filo.core.schemas import AdapterType, Agent, ApiKey, Workspace, WorkspaceRole
from filo.storage.models import Base
from filo.storage.repo import Repository
from filo.storage.settings import reset_settings
from filo.trajectory.capture import CaptureMiddleware

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def auth_engine():
    eng = create_async_engine(TEST_DB_URL, echo=False)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await eng.dispose()


@pytest_asyncio.fixture
async def auth_repo(auth_engine):
    sf = async_sessionmaker(auth_engine, expire_on_commit=False)
    return Repository(sf)


@pytest_asyncio.fixture
async def auth_broker(auth_repo):
    capture = CaptureMiddleware(auth_repo)
    b = Broker(auth_repo, capture)
    await _seed_defaults(b)
    return b


@pytest_asyncio.fixture
async def auth_client(auth_broker, monkeypatch):
    """Client with auth ENABLED."""
    monkeypatch.setenv("FILO_AUTH_DISABLED", "false")
    reset_settings()
    app = build_app(auth_broker)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    monkeypatch.setenv("FILO_AUTH_DISABLED", "true")
    reset_settings()


async def _make_workspace_with_key(repo: Repository, slug: str) -> tuple[Workspace, str]:
    """Create a workspace + owner API key, return (workspace, raw_key)."""
    ws = Workspace(slug=slug, name=slug.capitalize())
    await repo.create_workspace(ws)
    raw_key, key_prefix = generate_api_key(slug)
    key = ApiKey(
        workspace_id=ws.id,
        key_hash=hash_api_key(raw_key),
        name="owner-key",
        role=WorkspaceRole.owner,
        key_prefix=key_prefix,
    )
    await repo.create_api_key(key)
    return ws, raw_key


# ── Phase 1: Schema additions ─────────────────────────────────────────────────

def test_workspace_role_enum_values():
    assert WorkspaceRole.owner == "owner"
    assert WorkspaceRole.member == "member"


def test_api_key_schema_has_role_and_prefix():
    raw_key, key_prefix = generate_api_key("test")
    key = ApiKey(
        workspace_id=uuid4(),
        key_hash=hash_api_key(raw_key),
        name="k",
        role=WorkspaceRole.owner,
        key_prefix=key_prefix,
    )
    assert key.role == WorkspaceRole.owner
    assert key.key_prefix == key_prefix


def test_generate_api_key_returns_tuple_with_prefix():
    raw_key, key_prefix = generate_api_key("myws")
    assert raw_key.startswith("filo_sk_myws_")
    assert key_prefix == raw_key[:8]
    assert len(key_prefix) == 8


# ── Phase 2: WorkspaceContext behaviour ───────────────────────────────────────

def test_workspace_context_owner_passes_require_owner():
    ws = Workspace(slug="x", name="X")
    ctx = WorkspaceContext(workspace=ws, role=WorkspaceRole.owner)
    ctx.require_owner()  # should not raise


def test_workspace_context_member_fails_require_owner():
    from fastapi import HTTPException
    ws = Workspace(slug="x", name="X")
    ctx = WorkspaceContext(workspace=ws, role=WorkspaceRole.member)
    with pytest.raises(HTTPException) as exc:
        ctx.require_owner()
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_get_workspace_context_disabled_returns_owner(auth_repo, monkeypatch):
    monkeypatch.setenv("FILO_AUTH_DISABLED", "true")
    reset_settings()
    from unittest.mock import MagicMock
    request = MagicMock()
    request.headers = {}
    request.query_params = {}
    ctx = await get_workspace_context(request, auth_repo)
    assert ctx.role == WorkspaceRole.owner
    assert ctx.dev_mode is True
    monkeypatch.setenv("FILO_AUTH_DISABLED", "false")
    reset_settings()


@pytest.mark.asyncio
async def test_get_workspace_context_valid_key_returns_context(auth_repo, monkeypatch):
    monkeypatch.setenv("FILO_AUTH_DISABLED", "false")
    reset_settings()
    ws, raw_key = await _make_workspace_with_key(auth_repo, "ctx-valid")
    from unittest.mock import MagicMock
    request = MagicMock()
    request.headers = {"X-API-Key": raw_key}
    request.query_params = {}
    ctx = await get_workspace_context(request, auth_repo)
    assert ctx.workspace_id == ws.id
    assert ctx.role == WorkspaceRole.owner
    monkeypatch.setenv("FILO_AUTH_DISABLED", "true")
    reset_settings()


@pytest.mark.asyncio
async def test_get_workspace_context_invalid_key_raises_401(auth_repo, monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setenv("FILO_AUTH_DISABLED", "false")
    reset_settings()
    from unittest.mock import MagicMock
    request = MagicMock()
    request.headers = {"X-API-Key": "filo_sk_bad_notakey"}
    request.query_params = {}
    with pytest.raises(HTTPException) as exc:
        await get_workspace_context(request, auth_repo)
    assert exc.value.status_code == 401
    monkeypatch.setenv("FILO_AUTH_DISABLED", "true")
    reset_settings()


@pytest.mark.asyncio
async def test_get_workspace_context_missing_key_raises_401(auth_repo, monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setenv("FILO_AUTH_DISABLED", "false")
    reset_settings()
    from unittest.mock import MagicMock
    request = MagicMock()
    request.headers = {}
    request.query_params = {}
    with pytest.raises(HTTPException) as exc:
        await get_workspace_context(request, auth_repo)
    assert exc.value.status_code == 401
    monkeypatch.setenv("FILO_AUTH_DISABLED", "true")
    reset_settings()


@pytest.mark.asyncio
async def test_get_workspace_context_revoked_key_raises_401(auth_repo, monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setenv("FILO_AUTH_DISABLED", "false")
    reset_settings()
    ws, raw_key = await _make_workspace_with_key(auth_repo, "ctx-revoked")
    key_hash = hash_api_key(raw_key)
    key_obj = await auth_repo.get_api_key_by_hash(key_hash)
    await auth_repo.revoke_api_key(key_obj.id)
    from unittest.mock import MagicMock
    request = MagicMock()
    request.headers = {"X-API-Key": raw_key}
    request.query_params = {}
    with pytest.raises(HTTPException) as exc:
        await get_workspace_context(request, auth_repo)
    assert exc.value.status_code == 401
    monkeypatch.setenv("FILO_AUTH_DISABLED", "true")
    reset_settings()


# ── Phase 3: Endpoint auth + scoped queries ───────────────────────────────────

@pytest.mark.asyncio
async def test_trajectories_require_auth_when_enabled(auth_client):
    resp = await auth_client.get("/trajectories")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_trajectories_scoped_to_workspace_via_http(auth_client, auth_broker, auth_repo):
    ws_a, key_a = await _make_workspace_with_key(auth_repo, "scope-a")
    ws_b, key_b = await _make_workspace_with_key(auth_repo, "scope-b")

    from tests.factories import make_task
    from filo.core.schemas import Task, Trajectory

    task = make_task(assigned_agent_id=None)
    traj = Trajectory(network_id=uuid4(), task_id=task.id, workspace_id=ws_a.id)
    await auth_repo.create_task(task)
    await auth_repo.create_trajectory(traj)

    resp_a = await auth_client.get("/trajectories", headers={"X-API-Key": key_a})
    resp_b = await auth_client.get("/trajectories", headers={"X-API-Key": key_b})
    assert resp_a.status_code == 200
    assert resp_b.status_code == 200
    ids_a = [t["id"] for t in resp_a.json()]
    ids_b = [t["id"] for t in resp_b.json()]
    assert str(traj.id) in ids_a
    assert str(traj.id) not in ids_b


@pytest.mark.asyncio
async def test_agents_require_auth_when_enabled(auth_client):
    resp = await auth_client.get("/agents")
    assert resp.status_code == 401


# ── Phase 4: Rate limiting ────────────────────────────────────────────────────

def test_rate_limit_middleware_bucket_per_key():
    limiter = RateLimiter(requests_per_minute=2)
    limiter.check("bucket-a")
    limiter.check("bucket-a")
    # bucket-b is independent
    limiter.check("bucket-b")


def test_rate_limit_middleware_returns_429_after_limit():
    from fastapi import HTTPException
    limiter = RateLimiter(requests_per_minute=2)
    limiter.check("over-limit")
    limiter.check("over-limit")
    with pytest.raises(HTTPException) as exc:
        limiter.check("over-limit")
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_rate_limit_exempt_for_health_endpoint(auth_client, monkeypatch):
    monkeypatch.setenv("FILO_AUTH_DISABLED", "false")
    reset_settings()
    for _ in range(5):
        resp = await auth_client.get("/health")
        assert resp.status_code == 200
    monkeypatch.setenv("FILO_AUTH_DISABLED", "true")
    reset_settings()


# ── Phase 5: RBAC on management endpoints ────────────────────────────────────

@pytest.mark.asyncio
async def test_owner_can_create_api_key(auth_client, auth_repo):
    ws, raw_key = await _make_workspace_with_key(auth_repo, "rbac-owner")
    resp = await auth_client.post(
        f"/workspaces/{ws.id}/api-keys",
        json={"name": "new-key"},
        headers={"X-API-Key": raw_key},
    )
    assert resp.status_code == 200
    assert "raw_key" in resp.json()


@pytest.mark.asyncio
async def test_member_cannot_create_api_key(auth_client, auth_repo):
    ws = Workspace(slug="rbac-member", name="RBAC Member")
    await auth_repo.create_workspace(ws)
    raw_key, key_prefix = generate_api_key("rbac-member")
    member_key = ApiKey(
        workspace_id=ws.id,
        key_hash=hash_api_key(raw_key),
        name="member",
        role=WorkspaceRole.member,
        key_prefix=key_prefix,
    )
    await auth_repo.create_api_key(member_key)
    resp = await auth_client.post(
        f"/workspaces/{ws.id}/api-keys",
        json={"name": "new-key"},
        headers={"X-API-Key": raw_key},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_owner_can_revoke_api_key(auth_client, auth_repo):
    ws, owner_key = await _make_workspace_with_key(auth_repo, "rbac-revoke-owner")
    raw2, prefix2 = generate_api_key("rbac-revoke-owner")
    to_revoke = ApiKey(
        workspace_id=ws.id,
        key_hash=hash_api_key(raw2),
        name="temp",
        role=WorkspaceRole.member,
        key_prefix=prefix2,
    )
    await auth_repo.create_api_key(to_revoke)
    resp = await auth_client.delete(
        f"/workspaces/{ws.id}/api-keys/{to_revoke.id}",
        headers={"X-API-Key": owner_key},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "revoked"


@pytest.mark.asyncio
async def test_member_cannot_revoke_api_key(auth_client, auth_repo):
    ws = Workspace(slug="rbac-revoke-member", name="RBACRmem")
    await auth_repo.create_workspace(ws)
    raw_member, prefix_m = generate_api_key("rbac-revoke-member")
    member_key = ApiKey(
        workspace_id=ws.id,
        key_hash=hash_api_key(raw_member),
        name="member",
        role=WorkspaceRole.member,
        key_prefix=prefix_m,
    )
    await auth_repo.create_api_key(member_key)
    raw_other, prefix_o = generate_api_key("rbac-revoke-member")
    other_key = ApiKey(
        workspace_id=ws.id,
        key_hash=hash_api_key(raw_other),
        name="other",
        role=WorkspaceRole.member,
        key_prefix=prefix_o,
    )
    await auth_repo.create_api_key(other_key)
    resp = await auth_client.delete(
        f"/workspaces/{ws.id}/api-keys/{other_key.id}",
        headers={"X-API-Key": raw_member},
    )
    assert resp.status_code == 403


# ── Phase 6: Key prefix stored and returned ───────────────────────────────────

@pytest.mark.asyncio
async def test_api_key_prefix_stored_in_db(auth_repo):
    ws, raw_key = await _make_workspace_with_key(auth_repo, "prefix-test")
    key_hash = hash_api_key(raw_key)
    stored = await auth_repo.get_api_key_by_hash(key_hash)
    assert stored is not None
    assert stored.key_prefix == raw_key[:8]


@pytest.mark.asyncio
async def test_list_keys_returns_prefix_not_raw(auth_client, auth_repo):
    ws, raw_key = await _make_workspace_with_key(auth_repo, "prefix-list")
    resp = await auth_client.get(
        f"/workspaces/{ws.id}/api-keys",
        headers={"X-API-Key": raw_key},
    )
    assert resp.status_code == 200
    keys = resp.json()
    assert len(keys) >= 1
    for k in keys:
        assert "key_prefix" in k
        assert "key_hash" not in k  # hash must never be returned to clients


# ── Bootstrap flow ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_bootstrap_creates_owner_key_without_auth(auth_client, auth_repo):
    """First key in a workspace can be created with no credentials."""
    ws = Workspace(slug="bootstrap-test", name="Bootstrap")
    await auth_repo.create_workspace(ws)
    resp = await auth_client.post(
        f"/workspaces/{ws.id}/api-keys",
        json={"name": "first-key"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["role"] == "owner"
    assert "raw_key" in data
    assert data["raw_key"].startswith("filo_sk_")
    assert "key_hash" not in data


@pytest.mark.asyncio
async def test_bootstrap_key_is_owner_regardless_of_requested_role(auth_client, auth_repo):
    ws = Workspace(slug="bootstrap-role", name="BR")
    await auth_repo.create_workspace(ws)
    resp = await auth_client.post(
        f"/workspaces/{ws.id}/api-keys",
        json={"name": "k", "role": "member"},
    )
    assert resp.status_code == 200
    assert resp.json()["role"] == "owner"


@pytest.mark.asyncio
async def test_bootstrap_closes_after_first_key(auth_client, auth_repo):
    """Second key requires auth once the workspace has an active key."""
    ws = Workspace(slug="bootstrap-close", name="BC")
    await auth_repo.create_workspace(ws)
    # First key — no auth needed
    r1 = await auth_client.post(f"/workspaces/{ws.id}/api-keys", json={"name": "first"})
    assert r1.status_code == 200
    # Second key — no auth → 401
    r2 = await auth_client.post(f"/workspaces/{ws.id}/api-keys", json={"name": "second"})
    assert r2.status_code == 401


@pytest.mark.asyncio
async def test_bootstrap_workspace_not_found_returns_404(auth_client):
    resp = await auth_client.post(
        f"/workspaces/{uuid4()}/api-keys",
        json={"name": "k"},
    )
    assert resp.status_code == 404


# ── Input validation ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_api_key_invalid_role_returns_400(auth_client, auth_repo):
    ws, raw_key = await _make_workspace_with_key(auth_repo, "invalid-role")
    resp = await auth_client.post(
        f"/workspaces/{ws.id}/api-keys",
        json={"name": "k", "role": "superadmin"},
        headers={"X-API-Key": raw_key},
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_create_api_key_empty_name_returns_400(auth_client, auth_repo):
    ws, raw_key = await _make_workspace_with_key(auth_repo, "empty-name")
    resp = await auth_client.post(
        f"/workspaces/{ws.id}/api-keys",
        json={"name": "   "},
        headers={"X-API-Key": raw_key},
    )
    assert resp.status_code == 400


# ── Cross-workspace isolation ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_revoke_key_from_different_workspace_returns_404(auth_client, auth_repo):
    """Owner of ws-a cannot revoke a key that belongs to ws-b."""
    ws_a, key_a = await _make_workspace_with_key(auth_repo, "xws-a")
    ws_b, _key_b = await _make_workspace_with_key(auth_repo, "xws-b")
    # Get the id of ws_b's key
    keys_b = await auth_repo.list_api_keys(ws_b.id)
    key_b_id = keys_b[0].id
    resp = await auth_client.delete(
        f"/workspaces/{ws_a.id}/api-keys/{key_b_id}",
        headers={"X-API-Key": key_a},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_list_keys_from_different_workspace_returns_403(auth_client, auth_repo):
    ws_a, key_a = await _make_workspace_with_key(auth_repo, "list-xws-a")
    ws_b, _key_b = await _make_workspace_with_key(auth_repo, "list-xws-b")
    resp = await auth_client.get(
        f"/workspaces/{ws_b.id}/api-keys",
        headers={"X-API-Key": key_a},
    )
    assert resp.status_code == 403


# ── extract_api_key ───────────────────────────────────────────────────────────

def test_extract_api_key_from_x_api_key_header():
    from unittest.mock import MagicMock
    req = MagicMock()
    req.headers = {"X-API-Key": "filo_sk_test_abc"}
    req.query_params = {}
    assert extract_api_key(req) == "filo_sk_test_abc"


def test_extract_api_key_from_bearer_header():
    from unittest.mock import MagicMock
    req = MagicMock()
    req.headers = {"Authorization": "Bearer filo_sk_test_abc"}
    req.query_params = {}
    assert extract_api_key(req) == "filo_sk_test_abc"


def test_extract_api_key_from_query_param():
    from unittest.mock import MagicMock
    req = MagicMock()
    req.headers = {}
    req.query_params = {"api_key": "filo_sk_test_abc"}
    assert extract_api_key(req) == "filo_sk_test_abc"


def test_extract_api_key_x_api_key_takes_priority_over_bearer():
    from unittest.mock import MagicMock
    req = MagicMock()
    req.headers = {"X-API-Key": "key-from-header", "Authorization": "Bearer key-from-bearer"}
    req.query_params = {}
    assert extract_api_key(req) == "key-from-header"


def test_extract_api_key_returns_none_when_absent():
    from unittest.mock import MagicMock
    req = MagicMock()
    req.headers = {}
    req.query_params = {}
    assert extract_api_key(req) is None


# ── Rate limiter sliding window ───────────────────────────────────────────────

def test_rate_limiter_old_requests_evict_from_window():
    import time
    limiter = RateLimiter(requests_per_minute=2)
    # Fill window
    limiter.check("evict-key")
    limiter.check("evict-key")
    # Manually age the entries
    window = limiter._windows["evict-key"]
    window[0] = time.monotonic() - 61
    window[1] = time.monotonic() - 61
    # Now the window is empty — should not raise
    limiter.check("evict-key")


def test_rate_limiter_independent_windows_dont_interfere():
    limiter = RateLimiter(requests_per_minute=1)
    limiter.check("key-x")
    # key-y has its own window
    limiter.check("key-y")
    # key-x should now be over limit
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        limiter.check("key-x")


# ── Health endpoint ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_health_returns_auth_disabled_flag(client):
    """Standard test client has FILO_AUTH_DISABLED=true (autouse fixture)."""
    resp = await client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "auth_disabled" in data
    assert data["auth_disabled"] is True


@pytest.mark.asyncio
async def test_health_auth_disabled_false_when_auth_enabled(auth_client):
    resp = await auth_client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["auth_disabled"] is False


# ── CORS error handler ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_cors_error_response_includes_allow_origin_header(auth_client):
    """401 from an auth-required endpoint must include CORS header for browser clients."""
    resp = await auth_client.get(
        "/trajectories",
        headers={"origin": "http://localhost:3000"},
    )
    assert resp.status_code == 401
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"


@pytest.mark.asyncio
async def test_cors_error_response_no_header_for_unknown_origin(auth_client):
    resp = await auth_client.get(
        "/trajectories",
        headers={"origin": "http://evil.com"},
    )
    assert resp.status_code == 401
    assert "access-control-allow-origin" not in resp.headers


# ── get_api_key_by_id repo method ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_api_key_by_id_returns_correct_key(auth_repo):
    ws, raw_key = await _make_workspace_with_key(auth_repo, "by-id-test")
    key_hash = hash_api_key(raw_key)
    by_hash = await auth_repo.get_api_key_by_hash(key_hash)
    assert by_hash is not None
    by_id = await auth_repo.get_api_key_by_id(by_hash.id)
    assert by_id is not None
    assert by_id.id == by_hash.id
    assert by_id.workspace_id == ws.id


@pytest.mark.asyncio
async def test_get_api_key_by_id_returns_none_for_unknown(auth_repo):
    result = await auth_repo.get_api_key_by_id(uuid4())
    assert result is None
