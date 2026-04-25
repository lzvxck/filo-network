from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pyarrow as pa
import pyarrow.parquet as pq

from filo.core.schemas import AgentStep, StepKind, Trajectory


def to_openai_sft_jsonl(
    trajs: Iterable[tuple[Trajectory, list[AgentStep]]],
) -> Iterator[str]:
    """Fold (rationale, tool_call, observation) chains into OpenAI messages format."""
    for traj, steps in trajs:
        messages: list[dict[str, Any]] = []
        for s in sorted(steps, key=lambda x: x.timestamp):
            if s.step_type == StepKind.MESSAGE:
                messages.append({"role": s.payload.role, "content": s.payload.text})  # type: ignore[union-attr]
            elif s.step_type == StepKind.RATIONALE:
                messages.append({"role": "assistant", "content": s.payload.text})  # type: ignore[union-attr]
            elif s.step_type == StepKind.TOOL_CALL:
                messages.append(
                    {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": s.payload.call_id,  # type: ignore[union-attr]
                                "type": "function",
                                "function": {
                                    "name": s.payload.tool_name,  # type: ignore[union-attr]
                                    "arguments": json.dumps(s.payload.arguments),  # type: ignore[union-attr]
                                },
                            }
                        ],
                    }
                )
            elif s.step_type == StepKind.OBSERVATION:
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": s.payload.call_id,  # type: ignore[union-attr]
                        "content": json.dumps(s.payload.output),  # type: ignore[union-attr]
                    }
                )
        if messages:
            yield json.dumps({"messages": messages})


def to_dpo_pairs(
    trajs: list[tuple[Trajectory, list[AgentStep]]],
) -> Iterator[dict[str, Any]]:
    """Mine preference pairs at two levels:

    1. Trajectory-level: group by task_id, rank by evaluation.correctness.
    2. DAG fork-level: steps with the same parent_step_id across trajectories.
    """
    def _traj_score(traj: Trajectory) -> float:
        ev = traj.evaluation or {}
        return float(ev.get("correctness", 0))

    def _messages(steps: list[AgentStep]) -> list[dict[str, Any]]:
        msgs = []
        for s in sorted(steps, key=lambda x: x.timestamp):
            if s.step_type == StepKind.MESSAGE:
                role = s.payload.role  # type: ignore[union-attr]
                if role not in ("user", "assistant"):
                    continue  # drop evaluator / agent / system steps
                msgs.append({"role": role, "content": s.payload.text})  # type: ignore[union-attr]
            elif s.step_type == StepKind.RATIONALE:
                msgs.append({"role": "assistant", "content": s.payload.text})  # type: ignore[union-attr]
        return msgs

    # ── Level 1: trajectory pairs by task_id ─────────────────────────────────
    by_task: dict[UUID | None, list[tuple[Trajectory, list[AgentStep]]]] = {}
    for traj, steps in trajs:
        by_task.setdefault(traj.task_id, []).append((traj, steps))

    for task_id, group in by_task.items():
        if task_id is None or len(group) < 2:
            continue
        ranked = sorted(group, key=lambda x: _traj_score(x[0]), reverse=True)
        chosen_traj, chosen_steps = ranked[0]
        rejected_traj, rejected_steps = ranked[-1]
        if chosen_traj.id == rejected_traj.id:
            continue
        prompt_msgs = [m for m in _messages(chosen_steps) if m["role"] == "user"][:1]
        chosen_msgs = [m for m in _messages(chosen_steps) if m["role"] != "user"]
        rejected_msgs = [m for m in _messages(rejected_steps) if m["role"] != "user"]
        if not prompt_msgs or not chosen_msgs or not rejected_msgs:
            continue
        yield {
            "prompt": prompt_msgs,
            "chosen": chosen_msgs,
            "rejected": rejected_msgs,
            "chosen_score": _traj_score(chosen_traj),
            "rejected_score": _traj_score(rejected_traj),
        }

    # ── Level 2: DAG fork points (shared parent across different trajectories) ─
    by_parent: dict[UUID | None, list[AgentStep]] = {}
    traj_eval: dict[UUID, dict[str, Any]] = {t.id: (t.evaluation or {}) for t, _ in trajs}
    for _, steps in trajs:
        for s in steps:
            by_parent.setdefault(s.parent_step_id, []).append(s)

    for parent, children in by_parent.items():
        if parent is None or len(children) < 2:
            continue
        if len({s.trajectory_id for s in children}) < 2:
            continue

        def _score(s: AgentStep) -> float:
            ev = traj_eval.get(s.trajectory_id, {})
            return float(ev.get("correctness", 0)) if ev else -s.cost_usd

        ranked = sorted(children, key=_score, reverse=True)
        chosen, rejected = ranked[0], ranked[-1]
        if chosen.id == rejected.id:
            continue
        yield {
            "prompt": [{"role": "user", "content": f"step:{parent}"}],
            "chosen": [{"role": "assistant", "content": str(chosen.payload)}],
            "rejected": [{"role": "assistant", "content": str(rejected.payload)}],
        }


def to_hf_arrow(
    trajs: list[tuple[Trajectory, list[AgentStep]]], out: Path
) -> None:
    rows: list[dict[str, Any]] = []
    for traj, steps in trajs:
        rows.append(
            {
                "trajectory_id": str(traj.id),
                "status": traj.status.value,
                "steps": [s.model_dump(mode="json") for s in steps],
            }
        )
    table = pa.Table.from_pylist(rows)
    pq.write_table(table, out)


def to_trajectory_transformer(
    trajs: list[tuple[Trajectory, list[AgentStep]]],
) -> Iterator[dict[str, Any]]:
    """Export as (state, action, reward) sequence for trajectory-transformer models."""
    for traj, steps in trajs:
        sequence = [
            {
                "step_id": str(s.id),
                "step_type": s.step_type.value,
                "agent_id": s.agent_id,
                "payload": s.payload.model_dump(mode="json"),
                "cost_usd": s.cost_usd,
                "latency_ms": s.latency_ms,
                "parent_step_id": str(s.parent_step_id) if s.parent_step_id else None,
            }
            for s in sorted(steps, key=lambda x: x.timestamp)
        ]
        reward = (traj.evaluation or {}).get("correctness", 0)
        yield {
            "trajectory_id": str(traj.id),
            "status": traj.status.value,
            "sequence": sequence,
            "reward": reward,
        }


def to_openinference_otel(
    traj: Trajectory, steps: list[AgentStep]
) -> list[dict[str, Any]]:
    """Lossy projection to OpenInference OTel spans (for tooling compatibility)."""
    KIND_MAP = {
        "tool_call": "TOOL",
        "observation": "TOOL",
        "rationale": "LLM",
        "message": "CHAIN",
        "error": "CHAIN",
        "fork": "CHAIN",
        "join": "CHAIN",
    }
    spans = []
    for step in steps:
        spans.append(
            {
                "traceId": str(traj.id).replace("-", ""),
                "spanId": str(step.id)[:16].replace("-", ""),
                "parentSpanId": (
                    str(step.parent_step_id)[:16].replace("-", "")
                    if step.parent_step_id
                    else None
                ),
                "name": step.step_type.value,
                "startTimeUnixNano": int(step.timestamp.timestamp() * 1e9),
                "endTimeUnixNano": int(step.timestamp.timestamp() * 1e9)
                + step.latency_ms * 1_000_000,
                "attributes": {
                    "openinference.span.kind": KIND_MAP.get(step.step_type.value, "CHAIN"),
                    "filo.agent_id": step.agent_id,
                    "filo.cost_usd": step.cost_usd,
                },
            }
        )
    return spans


class FilterExpr:
    """Simple filter DSL: 'success=true AND cost_usd<1.0 AND agent_id=claude-code'"""

    def __init__(self, ast: list[tuple[str, str, Any]]) -> None:
        self._ast = ast

    @classmethod
    def parse(cls, expr: str) -> "FilterExpr":
        clauses = [c.strip() for c in expr.split("AND")]
        ast: list[tuple[str, str, Any]] = []
        for c in clauses:
            for op in ("!=", "<=", ">=", "<", ">", "="):
                if op in c:
                    k, v = c.split(op, 1)
                    val: Any = v.strip().strip("'\"")
                    if val in ("true", "false"):
                        val = val == "true"
                    else:
                        try:
                            val = float(val)
                        except ValueError:
                            pass
                    ast.append((k.strip(), op, val))
                    break
        return cls(ast)

    def matches(self, traj: Trajectory, steps: list[AgentStep]) -> bool:
        ctx: dict[str, Any] = {
            "success": traj.status.value == "completed",
            "cost_usd": sum(s.cost_usd for s in steps),
            "agent_id": steps[0].agent_id if steps else "",
        }
        for k, op, v in self._ast:
            left = ctx.get(k)
            if op == "=" and left != v:
                return False
            if op == "!=" and left == v:
                return False
            if op == "<" and not (left is not None and left < v):
                return False
            if op == ">" and not (left is not None and left > v):
                return False
            if op == "<=" and not (left is not None and left <= v):
                return False
            if op == ">=" and not (left is not None and left >= v):
                return False
        return True
