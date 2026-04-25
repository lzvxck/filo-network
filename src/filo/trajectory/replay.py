from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol
from uuid import UUID, uuid4

import networkx as nx

from filo.core.schemas import AgentStep, ObservationPayload, StepKind
from filo.storage.repo import Repository
from filo.trajectory.graph import build_dag


class ToolExecutor(Protocol):
    async def invoke(self, tool_name: str, args: dict[str, Any]) -> Any: ...


class LiveToolExecutor:
    """Placeholder executor used during replay when no real tools are wired."""

    async def invoke(self, tool_name: str, args: dict[str, Any]) -> Any:
        return f"[replay: no executor for {tool_name}]"


@dataclass
class ReplayConfig:
    divergence_step_id: UUID | None = None
    override_input: dict[str, Any] | None = None
    allow_side_effect_tools: bool = False


class ReplayEngine:
    def __init__(self, repo: Repository, executor: ToolExecutor) -> None:
        self._repo = repo
        self._executor = executor

    async def replay(self, trajectory_id: UUID, cfg: ReplayConfig) -> UUID:
        steps = await self._repo.load_steps(trajectory_id)
        dag = build_dag(steps)
        new_traj_id = await self._repo.fork_trajectory(trajectory_id)
        diverged = False

        for step in self._topological_order(steps, dag):
            if cfg.divergence_step_id == step.id:
                diverged = True
                fresh = await self._rerun_step(step, cfg.override_input, new_traj_id)
                await self._repo.insert_step(fresh)
                continue

            if not diverged:
                # Preserve content/hashes with a new UUID (IDs are globally unique)
                await self._repo.insert_step(
                    step.model_copy(update={"trajectory_id": new_traj_id, "id": uuid4()})
                )
            else:
                new_step = await self._rerun_with_cache(step, new_traj_id)
                await self._repo.insert_step(new_step)

        return new_traj_id

    def _topological_order(
        self, steps: list[AgentStep], dag: nx.DiGraph
    ) -> list[AgentStep]:
        id_to_step = {s.id: s for s in steps}
        return [id_to_step[n] for n in nx.topological_sort(dag) if n in id_to_step]

    async def _rerun_step(
        self,
        step: AgentStep,
        override: dict[str, Any] | None,
        new_traj_id: UUID,
    ) -> AgentStep:
        if step.step_type == StepKind.TOOL_CALL:
            args = override if override is not None else step.payload.arguments  # type: ignore[union-attr]
            result = await self._executor.invoke(step.payload.tool_name, args)  # type: ignore[union-attr]
            call_step = step.model_copy(update={"trajectory_id": new_traj_id, "id": uuid4()})
            await self._repo.insert_step(call_step)
            return AgentStep(
                trajectory_id=new_traj_id,
                agent_id=step.agent_id,
                parent_step_id=call_step.id,
                step_type=StepKind.OBSERVATION,
                payload=ObservationPayload(
                    call_id=step.payload.call_id,  # type: ignore[union-attr]
                    output=result,
                ),
                timestamp=datetime.now(timezone.utc),
            )
        return step.model_copy(update={"trajectory_id": new_traj_id, "id": uuid4()})

    async def _rerun_with_cache(self, step: AgentStep, new_traj_id: UUID) -> AgentStep:
        if step.step_type == StepKind.TOOL_CALL:
            cached = await self._repo.lookup_tool_cache(step.tool_input_hash)
            if cached is not None:
                return step.model_copy(update={"trajectory_id": new_traj_id, "id": uuid4()})
            result = await self._executor.invoke(
                step.payload.tool_name, step.payload.arguments  # type: ignore[union-attr]
            )
            call_step = step.model_copy(update={"trajectory_id": new_traj_id, "id": uuid4()})
            await self._repo.insert_step(call_step)
            return AgentStep(
                trajectory_id=new_traj_id,
                agent_id=step.agent_id,
                parent_step_id=call_step.id,
                step_type=StepKind.OBSERVATION,
                payload=ObservationPayload(
                    call_id=step.payload.call_id,  # type: ignore[union-attr]
                    output=result,
                ),
                timestamp=datetime.now(timezone.utc),
            )
        return step.model_copy(update={"trajectory_id": new_traj_id, "id": uuid4()})
