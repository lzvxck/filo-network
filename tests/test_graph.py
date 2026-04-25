"""Tests for trajectory/graph.py — build_dag, critical_path, parallel_branches."""
from __future__ import annotations

import networkx as nx
import pytest

from filo.trajectory.graph import build_dag, critical_path, parallel_branches
from tests.factories import make_agent_step, make_trajectory


# ── Helpers ───────────────────────────────────────────────────────────────────

def _chain(n: int, costs: list[float] | None = None, latencies: list[int] | None = None):
    """Build a linear chain of n steps."""
    traj = make_trajectory()
    steps = []
    parent = None
    for i in range(n):
        s = make_agent_step(trajectory_id=traj.id, parent_step_id=parent, text=f"s{i}")
        updates: dict = {}
        if costs:
            updates["cost_usd"] = costs[i]
        if latencies:
            updates["latency_ms"] = latencies[i]
        if updates:
            s = s.model_copy(update=updates)
        steps.append(s)
        parent = s.id
    return steps


# ── build_dag ─────────────────────────────────────────────────────────────────

def test_build_dag_creates_correct_node_count():
    steps = _chain(5)
    g = build_dag(steps)
    assert len(g.nodes) == 5


def test_build_dag_creates_correct_edge_count():
    steps = _chain(5)
    g = build_dag(steps)
    assert len(g.edges) == 4


def test_build_dag_edges_point_parent_to_child():
    steps = _chain(3)
    g = build_dag(steps)
    assert g.has_edge(steps[0].id, steps[1].id)
    assert g.has_edge(steps[1].id, steps[2].id)


def test_build_dag_handles_out_of_order_input():
    steps = _chain(5)
    shuffled = list(reversed(steps))
    g = build_dag(shuffled)
    assert len(g.edges) == 4


def test_build_dag_root_has_no_predecessors():
    steps = _chain(3)
    g = build_dag(steps)
    assert list(g.predecessors(steps[0].id)) == []


def test_build_dag_leaf_has_no_successors():
    steps = _chain(3)
    g = build_dag(steps)
    assert list(g.successors(steps[-1].id)) == []


def test_build_dag_stores_cost_and_latency_attributes():
    steps = _chain(2, costs=[1.5, 2.5], latencies=[100, 200])
    g = build_dag(steps)
    assert g.nodes[steps[0].id]["cost"] == 1.5
    assert g.nodes[steps[0].id]["latency"] == 100
    assert g.nodes[steps[1].id]["cost"] == 2.5
    assert g.nodes[steps[1].id]["latency"] == 200


def test_build_dag_is_acyclic():
    steps = _chain(5)
    g = build_dag(steps)
    assert nx.is_directed_acyclic_graph(g)


def test_build_dag_single_step_no_edges():
    steps = _chain(1)
    g = build_dag(steps)
    assert len(g.nodes) == 1
    assert len(g.edges) == 0


def test_build_dag_empty_list():
    g = build_dag([])
    assert len(g.nodes) == 0
    assert len(g.edges) == 0


def test_build_dag_ignores_orphan_parent_ref():
    """A step referencing a non-existent parent_step_id should be added as root."""
    from uuid import uuid4
    traj = make_trajectory()
    step = make_agent_step(trajectory_id=traj.id, parent_step_id=uuid4())
    g = build_dag([step])
    assert len(g.nodes) == 1
    assert len(g.edges) == 0


def test_build_dag_fork_node_has_two_successors():
    traj = make_trajectory()
    root = make_agent_step(trajectory_id=traj.id)
    b1 = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    b2 = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    g = build_dag([root, b1, b2])
    assert len(list(g.successors(root.id))) == 2


# ── critical_path ─────────────────────────────────────────────────────────────

def test_critical_path_empty_graph():
    g = build_dag([])
    cp = critical_path(g)
    assert cp.total_cost_usd == 0.0
    assert cp.total_latency_ms == 0
    assert cp.steps == []


def test_critical_path_single_node():
    steps = _chain(1, costs=[3.0])
    g = build_dag(steps)
    cp = critical_path(g)
    assert cp.total_cost_usd == 3.0
    assert steps[0].id in cp.steps


def test_critical_path_linear_chain_cost():
    steps = _chain(4, costs=[1.0, 2.0, 0.5, 1.5])
    g = build_dag(steps)
    cp = critical_path(g, weight="cost")
    assert abs(cp.total_cost_usd - 5.0) < 1e-9
    assert len(cp.steps) == 4


def test_critical_path_chooses_expensive_branch():
    traj = make_trajectory()
    root = make_agent_step(trajectory_id=traj.id)
    root = root.model_copy(update={"cost_usd": 1.0})
    cheap = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    cheap = cheap.model_copy(update={"cost_usd": 0.5})
    expensive = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    expensive = expensive.model_copy(update={"cost_usd": 5.0})

    g = build_dag([root, cheap, expensive])
    cp = critical_path(g, weight="cost")
    assert expensive.id in cp.steps
    assert cheap.id not in cp.steps
    assert abs(cp.total_cost_usd - 6.0) < 1e-9


def test_critical_path_latency_weight():
    steps = _chain(3, latencies=[100, 200, 50])
    g = build_dag(steps)
    cp = critical_path(g, weight="latency")
    assert cp.total_latency_ms == 350
    assert len(cp.steps) == 3


def test_critical_path_chooses_highest_latency_branch():
    traj = make_trajectory()
    root = make_agent_step(trajectory_id=traj.id)
    root = root.model_copy(update={"latency_ms": 100})
    fast = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    fast = fast.model_copy(update={"latency_ms": 50})
    slow = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    slow = slow.model_copy(update={"latency_ms": 500})

    g = build_dag([root, fast, slow])
    cp = critical_path(g, weight="latency")
    assert slow.id in cp.steps
    assert fast.id not in cp.steps


def test_critical_path_invalid_weight_raises():
    g = build_dag(_chain(2))
    with pytest.raises(ValueError, match="weight must be"):
        critical_path(g, weight="latency_ms")


def test_critical_path_steps_form_valid_path():
    """Every consecutive pair in cp.steps should be connected by an edge."""
    steps = _chain(5, costs=[1.0] * 5)
    g = build_dag(steps)
    cp = critical_path(g)
    for i in range(len(cp.steps) - 1):
        assert g.has_edge(cp.steps[i], cp.steps[i + 1])


# ── parallel_branches ─────────────────────────────────────────────────────────

def test_parallel_branches_empty_for_linear_chain():
    steps = _chain(5)
    g = build_dag(steps)
    assert parallel_branches(g) == []


def test_parallel_branches_detects_fork():
    traj = make_trajectory()
    root = make_agent_step(trajectory_id=traj.id)
    b1 = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    b2 = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    g = build_dag([root, b1, b2])
    branches = parallel_branches(g)
    assert len(branches) == 2


def test_parallel_branches_each_branch_starts_with_direct_child():
    traj = make_trajectory()
    root = make_agent_step(trajectory_id=traj.id)
    b1 = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    b2 = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    g = build_dag([root, b1, b2])
    branches = parallel_branches(g)
    starts = {b[0] for b in branches}
    assert b1.id in starts
    assert b2.id in starts


def test_parallel_branches_deterministic():
    traj = make_trajectory()
    root = make_agent_step(trajectory_id=traj.id)
    b1 = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    b2 = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    g = build_dag([root, b1, b2])
    assert parallel_branches(g) == parallel_branches(g)


def test_parallel_branches_includes_descendants():
    traj = make_trajectory()
    root = make_agent_step(trajectory_id=traj.id)
    b1 = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    b1_child = make_agent_step(trajectory_id=traj.id, parent_step_id=b1.id)
    b2 = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    g = build_dag([root, b1, b1_child, b2])
    branches = parallel_branches(g)
    b1_branch = next(b for b in branches if b[0] == b1.id)
    assert b1_child.id in b1_branch
