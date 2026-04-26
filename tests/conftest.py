from __future__ import annotations

import asyncio
import socket

import pytest
import pytest_asyncio
import uvicorn
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from filo.broker.server import Broker, _seed_defaults, build_app
from filo.storage.models import Base
from filo.storage.repo import Repository
from filo.storage.settings import reset_settings
from filo.trajectory.capture import CaptureMiddleware

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture(autouse=True)
def disable_auth(monkeypatch):
    """Bypass auth for all existing tests. New security tests override this."""
    monkeypatch.setenv("FILO_AUTH_DISABLED", "true")
    reset_settings()
    yield
    reset_settings()


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine(TEST_DB_URL, echo=False)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await eng.dispose()


@pytest_asyncio.fixture
async def repo(engine):
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return Repository(session_factory)


@pytest_asyncio.fixture
async def capture(repo):
    return CaptureMiddleware(repo)


@pytest_asyncio.fixture
async def broker(repo, capture):
    return Broker(repo, capture)


@pytest_asyncio.fixture
async def client(broker):
    app = build_app(broker)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def live_broker(monkeypatch):
    """In-process uvicorn broker on a random port — for adapter integration tests."""
    monkeypatch.setenv("FILO_AUTH_DISABLED", "true")
    reset_settings()

    eng = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    repo = Repository(sf)
    capture = CaptureMiddleware(repo)
    brkr = Broker(repo, capture)
    await _seed_defaults(brkr)
    app = build_app(brkr)

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)

    http_url = f"http://127.0.0.1:{port}"
    ws_url = f"ws://127.0.0.1:{port}"
    yield http_url, ws_url, brkr, repo

    server.should_exit = True
    await task
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await eng.dispose()
    reset_settings()
