from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from filo.broker.server import Broker, build_app
from filo.storage.models import Base
from filo.storage.repo import Repository
from filo.trajectory.capture import CaptureMiddleware

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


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
