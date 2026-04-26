"""Phase 1 — parent_trajectory_id schema + DB + repo.load_children."""
from __future__ import annotations

from uuid import uuid4

import pytest

from filo.core.schemas import Trajectory
from filo.storage.models import TrajectoryRow
from tests.factories import make_trajectory


async def test_trajectory_accepts_parent_trajectory_id():
    parent_id = uuid4()
    traj = make_trajectory(parent_trajectory_id=parent_id)
    assert traj.parent_trajectory_id == parent_id


async def test_trajectory_parent_trajectory_id_defaults_to_none():
    traj = make_trajectory()
    assert traj.parent_trajectory_id is None


async def test_trajectory_row_has_parent_trajectory_id_column():
    cols = {c.name for c in TrajectoryRow.__table__.columns}
    assert "parent_trajectory_id" in cols


async def test_parent_trajectory_id_persisted_and_loaded(repo):
    parent = make_trajectory()
    child = make_trajectory(parent_trajectory_id=parent.id)
    await repo.create_trajectory(parent)
    await repo.create_trajectory(child)

    loaded = await repo.load_trajectory(child.id)
    assert loaded.parent_trajectory_id == parent.id


async def test_parent_trajectory_id_none_persisted(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    loaded = await repo.load_trajectory(traj.id)
    assert loaded.parent_trajectory_id is None


async def test_load_children_returns_child_trajectories(repo):
    parent = make_trajectory()
    child1 = make_trajectory(parent_trajectory_id=parent.id)
    child2 = make_trajectory(parent_trajectory_id=parent.id)
    await repo.create_trajectory(parent)
    await repo.create_trajectory(child1)
    await repo.create_trajectory(child2)

    children = await repo.load_children(parent.id)
    assert len(children) == 2
    ids = {c.id for c in children}
    assert child1.id in ids
    assert child2.id in ids


async def test_load_children_returns_empty_for_leaf(repo):
    traj = make_trajectory()
    await repo.create_trajectory(traj)
    children = await repo.load_children(traj.id)
    assert children == []


async def test_load_children_does_not_cross_siblings(repo):
    parent_a = make_trajectory()
    parent_b = make_trajectory()
    child_a = make_trajectory(parent_trajectory_id=parent_a.id)
    child_b = make_trajectory(parent_trajectory_id=parent_b.id)
    for t in (parent_a, parent_b, child_a, child_b):
        await repo.create_trajectory(t)

    assert [c.id for c in await repo.load_children(parent_a.id)] == [child_a.id]
    assert [c.id for c in await repo.load_children(parent_b.id)] == [child_b.id]


async def test_load_children_returns_empty_for_unknown_id(repo):
    children = await repo.load_children(uuid4())
    assert children == []


async def test_child_parent_id_matches_after_roundtrip(repo):
    parent = make_trajectory()
    child = make_trajectory(parent_trajectory_id=parent.id)
    await repo.create_trajectory(parent)
    await repo.create_trajectory(child)

    children = await repo.load_children(parent.id)
    assert children[0].parent_trajectory_id == parent.id
