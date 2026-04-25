from __future__ import annotations

import json
from uuid import UUID

import litellm
import structlog

from filo.core.schemas import (
    AdapterType,
    Agent,
    AgentStep,
    MessagePayload,
    StepKind,
    Task,
)

log = structlog.get_logger()

JUDGE_PROMPT = """You are a strict judge of agent trajectories. Score on:
- correctness (0-10): did it solve the task per output_schema and success_criteria?
- efficiency (0-10): minimal steps, no dead-ends, low cost
- communication_quality (0-10): clear rationales, no hallucinated tool outputs
Return ONLY valid JSON: {"correctness": int, "efficiency": int, \
"communication_quality": int, "notes": str}"""

MODEL = "claude-opus-4-6"


class Evaluator:
    def __init__(self, repo: object, capture: object, model: str = MODEL) -> None:
        self._repo = repo
        self._capture = capture
        self._model = model

    async def on_trajectory_complete(self, traj_id: UUID) -> None:
        try:
            steps = await self._repo.load_steps(traj_id)  # type: ignore[attr-defined]
            task = await self._repo.get_task_for_trajectory(traj_id)  # type: ignore[attr-defined]
            score = await self._score(task, steps)
            await self._repo.set_trajectory_evaluation(traj_id, score)  # type: ignore[attr-defined]
            log.info("evaluator.scored", traj_id=str(traj_id), score=score)

            eval_step = AgentStep(
                trajectory_id=traj_id,
                agent_id="evaluator",
                parent_step_id=steps[-1].id if steps else None,
                step_type=StepKind.MESSAGE,
                payload=MessagePayload(role="agent", text=json.dumps(score)),
            )
            await self._capture(eval_step)  # type: ignore[operator]
        except Exception as exc:
            log.error("evaluator.error", traj_id=str(traj_id), error=str(exc))

    async def _score(self, task: Task, steps: list[AgentStep]) -> dict[str, object]:
        transcript = "\n".join(
            f"[{s.step_type.value}] {s.payload}" for s in steps[:50]
        )
        try:
            resp = await litellm.acompletion(
                model=self._model,
                max_tokens=1024,
                messages=[
                    {"role": "system", "content": JUDGE_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            f"TASK:\n{task.model_dump_json()}\n\n"
                            f"TRAJECTORY:\n{transcript}"
                        ),
                    },
                ],
            )
            return json.loads(resp.choices[0].message.content)
        except (json.JSONDecodeError, Exception) as e:
            log.warning("evaluator.parse_failure", error=str(e))
            return {
                "correctness": 0,
                "efficiency": 0,
                "communication_quality": 0,
                "notes": f"evaluation failed: {e}",
            }


def register_builtin_evaluator(broker: object, model: str = MODEL) -> None:
    agent = Agent(
        id="evaluator",
        name="builtin-judge",
        adapter_type=AdapterType.PYTHON_CALLABLE,
        capabilities=["scoring"],
    )
    ev = Evaluator(broker._repo, broker._capture, model=model)  # type: ignore[attr-defined]
    broker._capture._on_complete.append(ev.on_trajectory_complete)  # type: ignore[attr-defined]
    log.info("evaluator.registered", model=model)
