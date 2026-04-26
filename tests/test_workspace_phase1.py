"""Phase 1 tests: Workspaces + Channels."""
from __future__ import annotations

from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from filo.broker.server import _seed_defaults, build_app
from filo.core.schemas import Channel, Workspace
from tests.factories import make_channel, make_task, make_trajectory, make_workspace


# Fixture that runs _seed_defaults before yielding the HTTP client.
# The default conftest `client` fixture uses ASGITransport which does NOT
# trigger the FastAPI lifespan, so seeding must be done explicitly.
@pytest_asyncio.fixture
async def seeded_client(broker):
    await _seed_defaults(broker)
    app = build_app(broker)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# ── Workspace repo tests ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_workspace(repo):
    ws = make_workspace(slug="acme", name="Acme Corp")
    result = await repo.create_workspace(ws)
    assert result.id == ws.id
    assert result.slug == "acme"

    loaded = await repo.get_workspace(ws.id)
    assert loaded is not None
    assert loaded.slug == "acme"
    assert loaded.name == "Acme Corp"


@pytest.mark.asyncio
async def test_get_workspace_by_slug(repo):
    ws = make_workspace(slug="my-team")
    await repo.create_workspace(ws)

    found = await repo.get_workspace_by_slug("my-team")
    assert found is not None
    assert found.id == ws.id

    missing = await repo.get_workspace_by_slug("does-not-exist")
    assert missing is None


@pytest.mark.asyncio
async def test_create_workspace_duplicate_slug_fails(repo):
    ws = make_workspace(slug="duplicate")
    await repo.create_workspace(ws)

    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        await repo.create_workspace(make_workspace(slug="duplicate", name="Other"))


@pytest.mark.asyncio
async def test_list_workspaces(repo):
    ws1 = make_workspace(slug="ws-alpha", name="Alpha")
    ws2 = make_workspace(slug="ws-beta", name="Beta")
    await repo.create_workspace(ws1)
    await repo.create_workspace(ws2)

    all_ws = await repo.list_workspaces()
    slugs = [w.slug for w in all_ws]
    assert "ws-alpha" in slugs
    assert "ws-beta" in slugs


# ── Channel repo tests ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_channel(repo):
    ws = make_workspace(slug="ch-test")
    await repo.create_workspace(ws)

    ch = Channel(workspace_id=ws.id, name="general")
    result = await repo.create_channel(ch)
    assert result.id == ch.id
    assert result.name == "general"
    assert result.workspace_id == ws.id

    loaded = await repo.get_channel(ch.id)
    assert loaded is not None
    assert loaded.name == "general"


@pytest.mark.asyncio
async def test_create_channel_duplicate_name_in_same_workspace_fails(repo):
    ws = make_workspace(slug="dup-ch-ws")
    await repo.create_workspace(ws)
    await repo.create_channel(Channel(workspace_id=ws.id, name="general"))

    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        await repo.create_channel(Channel(workspace_id=ws.id, name="general"))


@pytest.mark.asyncio
async def test_duplicate_channel_name_allowed_in_different_workspaces(repo):
    ws1 = make_workspace(slug="ws-one")
    ws2 = make_workspace(slug="ws-two")
    await repo.create_workspace(ws1)
    await repo.create_workspace(ws2)

    await repo.create_channel(Channel(workspace_id=ws1.id, name="general"))
    # Must not raise — same name, different workspace
    ch2 = await repo.create_channel(Channel(workspace_id=ws2.id, name="general"))
    assert ch2.workspace_id == ws2.id


@pytest.mark.asyncio
async def test_list_channels(repo):
    ws = make_workspace(slug="list-ch-ws")
    await repo.create_workspace(ws)
    await repo.create_channel(Channel(workspace_id=ws.id, name="general"))
    await repo.create_channel(Channel(workspace_id=ws.id, name="code"))
    await repo.create_channel(Channel(workspace_id=ws.id, name="errors"))

    channels = await repo.list_channels(ws.id)
    names = [c.name for c in channels]
    assert "general" in names
    assert "code" in names
    assert "errors" in names
    assert len(channels) == 3


@pytest.mark.asyncio
async def test_get_or_create_channel_idempotent(repo):
    ws = make_workspace(slug="idempotent-ws")
    await repo.create_workspace(ws)

    ch1 = await repo.get_or_create_channel(ws.id, "general")
    ch2 = await repo.get_or_create_channel(ws.id, "general")
    assert ch1.id == ch2.id

    channels = await repo.list_channels(ws.id)
    assert len(channels) == 1


# ── Trajectory scoping tests ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_trajectory_scoped_to_workspace(repo):
    ws = make_workspace(slug="traj-ws")
    await repo.create_workspace(ws)

    t = make_trajectory(workspace_id=ws.id)
    await repo.create_trajectory(t)

    by_ws = await repo.load_trajectories_by_workspace(ws.id)
    assert any(traj.id == t.id for traj in by_ws)


@pytest.mark.asyncio
async def test_trajectory_scoped_to_channel(repo):
    ws = make_workspace(slug="ch-scope-ws")
    await repo.create_workspace(ws)
    ch = await repo.get_or_create_channel(ws.id, "code")

    t = make_trajectory(workspace_id=ws.id, channel_id=ch.id)
    await repo.create_trajectory(t)

    by_ch = await repo.load_trajectories_by_channel(ch.id)
    assert any(traj.id == t.id for traj in by_ch)

    # Trajectory in a different channel must not appear
    other_ch = await repo.get_or_create_channel(ws.id, "general")
    by_other = await repo.load_trajectories_by_channel(other_ch.id)
    assert not any(traj.id == t.id for traj in by_other)


@pytest.mark.asyncio
async def test_trajectory_workspace_channel_persisted_and_loaded(repo):
    ws = make_workspace(slug="persist-ws")
    await repo.create_workspace(ws)
    ch = await repo.get_or_create_channel(ws.id, "general")

    t = make_trajectory(workspace_id=ws.id, channel_id=ch.id)
    await repo.create_trajectory(t)

    loaded = await repo.load_trajectory(t.id)
    assert loaded.workspace_id == ws.id
    assert loaded.channel_id == ch.id


# ── API endpoint tests ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_default_workspace_seeded_on_startup(seeded_client):
    resp = await seeded_client.get("/workspaces/default")
    assert resp.status_code == 200
    data = resp.json()
    assert data["slug"] == "default"
    assert data["name"] == "Default"


@pytest.mark.asyncio
async def test_default_channel_general_seeded_on_startup(seeded_client):
    resp = await seeded_client.get("/channels")
    assert resp.status_code == 200
    channels = resp.json()
    names = [c["name"] for c in channels]
    assert "general" in names


@pytest.mark.asyncio
async def test_create_workspace_api(client):
    resp = await client.post("/workspaces", json={"slug": "api-ws", "name": "API Workspace"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["slug"] == "api-ws"
    assert data["name"] == "API Workspace"
    assert "id" in data


@pytest.mark.asyncio
async def test_create_workspace_duplicate_slug_409(client):
    await client.post("/workspaces", json={"slug": "dup-api", "name": "First"})
    resp = await client.post("/workspaces", json={"slug": "dup-api", "name": "Second"})
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_list_workspaces_api(client):
    await client.post("/workspaces", json={"slug": "list-ws-1", "name": "One"})
    await client.post("/workspaces", json={"slug": "list-ws-2", "name": "Two"})
    resp = await client.get("/workspaces")
    assert resp.status_code == 200
    slugs = [w["slug"] for w in resp.json()]
    assert "list-ws-1" in slugs
    assert "list-ws-2" in slugs


@pytest.mark.asyncio
async def test_create_channel_api(client):
    ws_resp = await client.post("/workspaces", json={"slug": "ch-api-ws", "name": "Ch WS"})
    ws_id = ws_resp.json()["id"]

    resp = await client.post(f"/workspaces/{ws_id}/channels", json={"name": "bugs", "description": "Bug reports"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "bugs"
    assert data["description"] == "Bug reports"
    assert data["workspace_id"] == ws_id


@pytest.mark.asyncio
async def test_create_channel_duplicate_409(client):
    ws_resp = await client.post("/workspaces", json={"slug": "dup-ch-api", "name": "WS"})
    ws_id = ws_resp.json()["id"]

    await client.post(f"/workspaces/{ws_id}/channels", json={"name": "general"})
    resp = await client.post(f"/workspaces/{ws_id}/channels", json={"name": "general"})
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_list_channels_by_workspace_api(client):
    ws_resp = await client.post("/workspaces", json={"slug": "ch-list-ws", "name": "WS"})
    ws_id = ws_resp.json()["id"]

    await client.post(f"/workspaces/{ws_id}/channels", json={"name": "alpha"})
    await client.post(f"/workspaces/{ws_id}/channels", json={"name": "beta"})

    resp = await client.get(f"/workspaces/{ws_id}/channels")
    assert resp.status_code == 200
    names = [c["name"] for c in resp.json()]
    assert "alpha" in names
    assert "beta" in names


@pytest.mark.asyncio
async def test_trajectories_filtered_by_channel_id(seeded_client):
    ch_resp = await seeded_client.get("/channels")
    general = next(c for c in ch_resp.json() if c["name"] == "general")
    channel_id = general["id"]

    resp = await seeded_client.get(f"/trajectories?channel_id={channel_id}")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


@pytest.mark.asyncio
async def test_workspace_trajectories_endpoint(seeded_client):
    ws_resp = await seeded_client.get("/workspaces/default")
    assert ws_resp.status_code == 200
    ws_id = ws_resp.json()["id"]

    resp = await seeded_client.get(f"/workspaces/{ws_id}/trajectories")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)
