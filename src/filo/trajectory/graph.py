from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

import networkx as nx

from filo.core.schemas import AgentStep


@dataclass(frozen=True)
class PathMetrics:
    total_cost_usd: float
    total_latency_ms: int
    steps: list[UUID] = field(default_factory=list)


def build_dag(steps: list[AgentStep]) -> nx.DiGraph:
    """Build a causal DAG from parent_step_id references."""
    g = nx.DiGraph()
    for s in steps:
        g.add_node(s.id, step=s, cost=s.cost_usd, latency=s.latency_ms)
    for s in steps:
        if s.parent_step_id is not None and s.parent_step_id in g.nodes:
            g.add_edge(s.parent_step_id, s.id)
    return g


def critical_path(g: nx.DiGraph, weight: str = "cost") -> PathMetrics:
    """Longest path by weight ('cost' or 'latency')."""
    if weight not in ("cost", "latency"):
        raise ValueError(f"weight must be 'cost' or 'latency', got {weight!r}")
    if len(g) == 0:
        return PathMetrics(0.0, 0, [])

    order = list(nx.topological_sort(g))
    best: dict[UUID, tuple[float, list[UUID]]] = {n: (0.0, [n]) for n in order}

    for n in order:
        w_n = g.nodes[n][weight]
        for succ in g.successors(n):
            prev_score, prev_path = best[n]
            new_score = prev_score + w_n
            if new_score > best[succ][0]:
                best[succ] = (new_score, prev_path + [succ])

    # Include the terminal node's own weight when selecting the heaviest path end
    terminal = max(best, key=lambda k: best[k][0] + g.nodes[k][weight])
    _, path = best[terminal]
    path_cost = sum(g.nodes[n]["cost"] for n in path)
    path_latency = sum(g.nodes[n]["latency"] for n in path)
    return PathMetrics(total_cost_usd=path_cost, total_latency_ms=path_latency, steps=path)


def parallel_branches(g: nx.DiGraph) -> list[list[UUID]]:
    """Return branches spawned by fork nodes (out_degree > 1)."""
    topo_order = {n: i for i, n in enumerate(nx.topological_sort(g))}
    branches: list[list[UUID]] = []
    for node in g.nodes:
        succ = list(g.successors(node))
        if len(succ) > 1:
            for child in succ:
                desc_set = nx.descendants(g, child)
                sorted_desc = sorted(desc_set, key=lambda n: topo_order.get(n, 0))
                branches.append([child] + sorted_desc)
    return branches
