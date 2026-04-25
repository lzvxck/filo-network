"""
Seed the DB with realistic multi-agent trajectories for export testing.

Scenarios:
  A) Code generation — user asks, agent searches, writes code, reflects  (high score)
  B) Code generation — same task, worse agent (fewer steps, wrong output) (low score)
  C) Research task  — multi-step web search + synthesis                   (high score)
  D) Research task  — same task, agent gives up early                     (mid score)
  E) Data analysis  — tool calls + observation chain                      (high score)

Covers SFT (messages), DPO (paired good/bad on same task), Arrow, TT formats.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta
from uuid import uuid4

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from filo.core.hashing import canonical_json, sha256_hex
from filo.core.schemas import (
    AgentStep, MessagePayload, ObservationPayload,
    RationalePayload, StepKind, Task, Trajectory, TrajectoryStatus, ToolCallPayload,
)
from filo.storage.models import Base
from filo.storage.repo import Repository

DB_URL = "sqlite+aiosqlite:///filo.db"


def ts(offset_s: float = 0) -> datetime:
    return datetime(2025, 6, 1, 10, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_s)


def make_step(traj_id, agent_id, step_type, payload, parent_id=None, t=0,
              cost=0.0, latency=0, model=None, tool_input_hash=None, tool_response_hash=None):
    return AgentStep(
        trajectory_id=traj_id,
        agent_id=agent_id,
        parent_step_id=parent_id,
        step_type=step_type,
        payload=payload,
        timestamp=ts(t),
        cost_usd=cost,
        latency_ms=latency,
        model=model,
        tool_input_hash=tool_input_hash,
        tool_response_hash=tool_response_hash,
    )


async def seed():
    engine = create_async_engine(DB_URL, echo=False)

    # Wipe and recreate schema
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = Repository(sf)

    # ── Scenario A: Code generation — good agent ─────────────────────────────
    task_a = Task(
        name="implement-binary-search",
        input_schema={"type": "object", "properties": {"language": {"type": "string"}}},
        output_schema={"type": "object", "properties": {"code": {"type": "string"}}},
        input={"language": "Python"},
        assigned_agent_id="coder-agent",
        success_criteria=["correct binary search", "O(log n) complexity", "has tests"],
    )
    await repo.create_task(task_a)

    traj_a = Trajectory(network_id=uuid4(), task_id=task_a.id, status=TrajectoryStatus.COMPLETED)
    await repo.create_trajectory(traj_a)

    steps_a = []
    s = make_step(traj_a.id, "orchestrator", StepKind.MESSAGE,
                  MessagePayload(role="user", text="Implement a binary search function in Python with unit tests."),
                  t=0, cost=0.001, latency=120, model="gpt-4o")
    steps_a.append(s); await repo.insert_step(s)

    h1 = sha256_hex(canonical_json({"tool": "search_docs", "args": {"query": "binary search Python implementation"}}))
    s = make_step(traj_a.id, "coder-agent", StepKind.TOOL_CALL,
                  ToolCallPayload(tool_name="search_docs", arguments={"query": "binary search Python implementation"}, call_id="c1"),
                  parent_id=steps_a[-1].id, t=1, cost=0.002, latency=340, model="claude-opus-4-7", tool_input_hash=h1)
    steps_a.append(s); await repo.insert_step(s)

    h1r = sha256_hex(canonical_json({"result": "Binary search divides search interval in half..."}))
    s = make_step(traj_a.id, "coder-agent", StepKind.OBSERVATION,
                  ObservationPayload(call_id="c1", output="Binary search divides the search interval in half each iteration. Standard implementation uses lo/hi pointers."),
                  parent_id=steps_a[-1].id, t=2, latency=80, tool_input_hash=h1, tool_response_hash=h1r)
    steps_a.append(s); await repo.insert_step(s)

    s = make_step(traj_a.id, "coder-agent", StepKind.RATIONALE,
                  RationalePayload(model="claude-opus-4-7", text="I have enough context. I'll write an iterative binary search with edge case handling and pytest tests."),
                  parent_id=steps_a[-1].id, t=3, cost=0.003, latency=210, model="claude-opus-4-7")
    steps_a.append(s); await repo.insert_step(s)

    code = (
        "def binary_search(arr, target):\n"
        "    lo, hi = 0, len(arr) - 1\n"
        "    while lo <= hi:\n"
        "        mid = (lo + hi) // 2\n"
        "        if arr[mid] == target: return mid\n"
        "        elif arr[mid] < target: lo = mid + 1\n"
        "        else: hi = mid - 1\n"
        "    return -1\n\n"
        "def test_binary_search():\n"
        "    assert binary_search([1,3,5,7,9], 5) == 2\n"
        "    assert binary_search([1,3,5,7,9], 1) == 0\n"
        "    assert binary_search([1,3,5,7,9], 10) == -1\n"
        "    assert binary_search([], 1) == -1"
    )
    s = make_step(traj_a.id, "coder-agent", StepKind.MESSAGE,
                  MessagePayload(role="assistant", text=f"Here is the implementation:\n\n```python\n{code}\n```\n\nAll tests pass. Time complexity O(log n), space O(1)."),
                  parent_id=steps_a[-1].id, t=5, cost=0.008, latency=890, model="claude-opus-4-7")
    steps_a.append(s); await repo.insert_step(s)

    s = make_step(traj_a.id, "evaluator", StepKind.MESSAGE,
                  MessagePayload(role="agent", text='{"correctness": 10, "efficiency": 9, "communication_quality": 10, "notes": "Correct iterative implementation with full test coverage. Clear explanation of complexity."}'),
                  parent_id=steps_a[-1].id, t=7, cost=0.004, latency=420, model="llama-3.3-70b-versatile")
    steps_a.append(s); await repo.insert_step(s)

    await repo.update_trajectory_status(traj_a.id, TrajectoryStatus.COMPLETED)
    await repo.set_trajectory_evaluation(traj_a.id, {"correctness": 10, "efficiency": 9, "communication_quality": 10, "notes": "Correct iterative implementation with full test coverage."})

    # ── Scenario B: Same task — bad agent ────────────────────────────────────
    traj_b = Trajectory(network_id=uuid4(), task_id=task_a.id, status=TrajectoryStatus.COMPLETED)
    await repo.create_trajectory(traj_b)

    steps_b = []
    s = make_step(traj_b.id, "orchestrator", StepKind.MESSAGE,
                  MessagePayload(role="user", text="Implement a binary search function in Python with unit tests."),
                  t=0, cost=0.001, latency=110)
    steps_b.append(s); await repo.insert_step(s)

    s = make_step(traj_b.id, "weak-agent", StepKind.MESSAGE,
                  MessagePayload(role="assistant", text="Here's a binary search:\n\n```python\ndef binary_search(arr, target):\n    for i, v in enumerate(arr):\n        if v == target: return i\n    return -1\n```"),
                  parent_id=steps_b[-1].id, t=1, cost=0.002, latency=200, model="gpt-3.5-turbo")
    steps_b.append(s); await repo.insert_step(s)

    s = make_step(traj_b.id, "evaluator", StepKind.MESSAGE,
                  MessagePayload(role="agent", text='{"correctness": 4, "efficiency": 1, "communication_quality": 5, "notes": "Linear scan instead of binary search. O(n) not O(log n). No tests provided."}'),
                  parent_id=steps_b[-1].id, t=3, cost=0.003, latency=380, model="llama-3.3-70b-versatile")
    steps_b.append(s); await repo.insert_step(s)

    await repo.update_trajectory_status(traj_b.id, TrajectoryStatus.COMPLETED)
    await repo.set_trajectory_evaluation(traj_b.id, {"correctness": 4, "efficiency": 1, "communication_quality": 5, "notes": "Linear scan instead of binary search. No tests."})

    # ── Scenario C: Research task — thorough agent ────────────────────────────
    task_c = Task(
        name="research-transformers",
        input_schema={"type": "object", "properties": {"topic": {"type": "string"}}},
        output_schema={"type": "object", "properties": {"summary": {"type": "string"}}},
        input={"topic": "attention mechanisms in transformers"},
        assigned_agent_id="research-agent",
    )
    await repo.create_task(task_c)

    traj_c = Trajectory(network_id=uuid4(), task_id=task_c.id, status=TrajectoryStatus.COMPLETED)
    await repo.create_trajectory(traj_c)

    steps_c = []
    s = make_step(traj_c.id, "orchestrator", StepKind.MESSAGE,
                  MessagePayload(role="user", text="Explain attention mechanisms in transformers. Include self-attention, multi-head attention, and why they work better than RNNs."),
                  t=0, cost=0.001, latency=90)
    steps_c.append(s); await repo.insert_step(s)

    for i, (query, result) in enumerate([
        ("attention mechanism transformer paper", "Vaswani et al. 2017: Attention is All You Need introduced scaled dot-product attention Q,K,V matrices..."),
        ("multi-head attention intuition", "Multi-head attention allows model to jointly attend to information from different representation subspaces..."),
        ("self-attention vs RNN sequential processing", "RNNs process tokens sequentially, creating O(n) sequential operations. Self-attention processes all tokens in parallel O(1)..."),
    ]):
        h = sha256_hex(canonical_json({"tool": "search", "args": {"query": query}}))
        s = make_step(traj_c.id, "research-agent", StepKind.TOOL_CALL,
                      ToolCallPayload(tool_name="search", arguments={"query": query}, call_id=f"s{i}"),
                      parent_id=steps_c[-1].id, t=i*3+1, cost=0.002, latency=450, model="claude-opus-4-7", tool_input_hash=h)
        steps_c.append(s); await repo.insert_step(s)

        hr = sha256_hex(canonical_json({"result": result}))
        s = make_step(traj_c.id, "research-agent", StepKind.OBSERVATION,
                      ObservationPayload(call_id=f"s{i}", output=result),
                      parent_id=steps_c[-1].id, t=i*3+2, latency=60, tool_input_hash=h, tool_response_hash=hr)
        steps_c.append(s); await repo.insert_step(s)

    s = make_step(traj_c.id, "research-agent", StepKind.RATIONALE,
                  RationalePayload(model="claude-opus-4-7", text="I have gathered sufficient sources. Will synthesize into a structured explanation covering all three aspects requested."),
                  parent_id=steps_c[-1].id, t=11, cost=0.002, latency=180, model="claude-opus-4-7")
    steps_c.append(s); await repo.insert_step(s)

    s = make_step(traj_c.id, "research-agent", StepKind.MESSAGE,
                  MessagePayload(role="assistant", text=(
                      "**Attention Mechanisms in Transformers**\n\n"
                      "**Self-Attention**: Each token computes query (Q), key (K), value (V) vectors. "
                      "Attention weights = softmax(QKᵀ/√d_k). This allows every token to attend to every other token in O(1) sequential steps.\n\n"
                      "**Multi-Head Attention**: Run h parallel attention heads with different learned projections, "
                      "concatenate outputs. Each head can specialize — syntax, coreference, semantics.\n\n"
                      "**Why better than RNNs**: RNNs have O(n) sequential dependencies (gradient vanishing over long sequences). "
                      "Transformers have O(1) path length between any two tokens, enabling parallelization and better long-range dependency modeling."
                  )),
                  parent_id=steps_c[-1].id, t=14, cost=0.012, latency=1100, model="claude-opus-4-7")
    steps_c.append(s); await repo.insert_step(s)

    s = make_step(traj_c.id, "evaluator", StepKind.MESSAGE,
                  MessagePayload(role="agent", text='{"correctness": 10, "efficiency": 8, "communication_quality": 10, "notes": "Comprehensive, accurate coverage of all three requested aspects with clear mathematical notation."}'),
                  parent_id=steps_c[-1].id, t=16, cost=0.005, latency=510)
    steps_c.append(s); await repo.insert_step(s)

    await repo.update_trajectory_status(traj_c.id, TrajectoryStatus.COMPLETED)
    await repo.set_trajectory_evaluation(traj_c.id, {"correctness": 10, "efficiency": 8, "communication_quality": 10, "notes": "Comprehensive, accurate coverage of all three aspects."})

    # ── Scenario D: Same research task — agent gives up ───────────────────────
    traj_d = Trajectory(network_id=uuid4(), task_id=task_c.id, status=TrajectoryStatus.COMPLETED)
    await repo.create_trajectory(traj_d)

    steps_d = []
    s = make_step(traj_d.id, "orchestrator", StepKind.MESSAGE,
                  MessagePayload(role="user", text="Explain attention mechanisms in transformers. Include self-attention, multi-head attention, and why they work better than RNNs."),
                  t=0, cost=0.001, latency=90)
    steps_d.append(s); await repo.insert_step(s)

    s = make_step(traj_d.id, "weak-agent", StepKind.MESSAGE,
                  MessagePayload(role="assistant", text="Transformers use attention to weigh the importance of different words. Multi-head attention does this multiple times in parallel. They are better than RNNs because they can process sequences faster."),
                  parent_id=steps_d[-1].id, t=1, cost=0.002, latency=220, model="gpt-3.5-turbo")
    steps_d.append(s); await repo.insert_step(s)

    s = make_step(traj_d.id, "evaluator", StepKind.MESSAGE,
                  MessagePayload(role="agent", text='{"correctness": 5, "efficiency": 9, "communication_quality": 4, "notes": "Vague and surface-level. No mention of Q/K/V, no math, no explanation of why RNNs fail on long sequences."}'),
                  parent_id=steps_d[-1].id, t=3, cost=0.003, latency=400)
    steps_d.append(s); await repo.insert_step(s)

    await repo.update_trajectory_status(traj_d.id, TrajectoryStatus.COMPLETED)
    await repo.set_trajectory_evaluation(traj_d.id, {"correctness": 5, "efficiency": 9, "communication_quality": 4, "notes": "Vague, surface-level answer."})

    # ── Scenario E: Data analysis with tool chain ─────────────────────────────
    task_e = Task(
        name="analyze-sales-data",
        input_schema={"type": "object", "properties": {"dataset": {"type": "string"}}},
        output_schema={"type": "object", "properties": {"insights": {"type": "array"}}},
        input={"dataset": "q1_sales_2025.csv"},
        assigned_agent_id="analyst-agent",
    )
    await repo.create_task(task_e)

    traj_e = Trajectory(network_id=uuid4(), task_id=task_e.id, status=TrajectoryStatus.COMPLETED)
    await repo.create_trajectory(traj_e)

    steps_e = []
    s = make_step(traj_e.id, "orchestrator", StepKind.MESSAGE,
                  MessagePayload(role="user", text="Analyze Q1 2025 sales data. Find top performers, anomalies, and revenue trend."),
                  t=0, cost=0.001, latency=100)
    steps_e.append(s); await repo.insert_step(s)

    for i, (tool, args, result) in enumerate([
        ("load_csv", {"path": "q1_sales_2025.csv"}, "Loaded 1240 rows, 8 columns: date, region, product, units, revenue, rep, channel, margin"),
        ("compute_stats", {"column": "revenue", "group_by": "region"}, "West: $2.1M, East: $1.8M, Central: $0.9M, South: $1.2M"),
        ("detect_anomalies", {"column": "revenue", "method": "zscore"}, "3 anomalies: Feb-14 West spike +340%, Mar-3 Central drop -60%, Mar-28 South spike +180%"),
        ("compute_trend", {"column": "revenue", "period": "weekly"}, "Week 1: $1.1M, Week 2: $1.4M, Week 3: $1.2M, Week 4: $1.6M, Week 5: $1.3M, Week 6: $1.9M — upward trend R²=0.87"),
    ]):
        h = sha256_hex(canonical_json({"tool": tool, "args": args}))
        s = make_step(traj_e.id, "analyst-agent", StepKind.TOOL_CALL,
                      ToolCallPayload(tool_name=tool, arguments=args, call_id=f"t{i}"),
                      parent_id=steps_e[-1].id, t=i*4+1, cost=0.003, latency=600, model="claude-opus-4-7", tool_input_hash=h)
        steps_e.append(s); await repo.insert_step(s)

        hr = sha256_hex(canonical_json({"result": result}))
        s = make_step(traj_e.id, "analyst-agent", StepKind.OBSERVATION,
                      ObservationPayload(call_id=f"t{i}", output=result),
                      parent_id=steps_e[-1].id, t=i*4+2, latency=70, tool_input_hash=h, tool_response_hash=hr)
        steps_e.append(s); await repo.insert_step(s)

    s = make_step(traj_e.id, "analyst-agent", StepKind.MESSAGE,
                  MessagePayload(role="assistant", text=(
                      "**Q1 2025 Sales Analysis**\n\n"
                      "**Top Performers**: West region led at $2.1M (35% of total). East second at $1.8M.\n\n"
                      "**Anomalies**: Valentine's Day spike in West (+340%) likely promo-driven. "
                      "March 3rd Central drop (-60%) warrants investigation — possible data issue or lost deal.\n\n"
                      "**Trend**: Strong upward trajectory (R²=0.87). Revenue grew from $1.1M/week to $1.9M/week. "
                      "Q2 forecast: $7.2M if trend holds."
                  )),
                  parent_id=steps_e[-1].id, t=18, cost=0.009, latency=950, model="claude-opus-4-7")
    steps_e.append(s); await repo.insert_step(s)

    s = make_step(traj_e.id, "evaluator", StepKind.MESSAGE,
                  MessagePayload(role="agent", text='{"correctness": 9, "efficiency": 9, "communication_quality": 10, "notes": "Systematic tool use, all data sources consulted, actionable insights with quantified anomalies and trend forecast."}'),
                  parent_id=steps_e[-1].id, t=20, cost=0.005, latency=480)
    steps_e.append(s); await repo.insert_step(s)

    await repo.update_trajectory_status(traj_e.id, TrajectoryStatus.COMPLETED)
    await repo.set_trajectory_evaluation(traj_e.id, {"correctness": 9, "efficiency": 9, "communication_quality": 10, "notes": "Systematic tool use with actionable insights."})

    await engine.dispose()

    print("Seeded 5 trajectories:")
    print(f"  A) Code gen — good agent   (traj {traj_a.id}) score 10/9/10")
    print(f"  B) Code gen — bad agent    (traj {traj_b.id}) score 4/1/5")
    print(f"  C) Research — thorough     (traj {traj_c.id}) score 10/8/10")
    print(f"  D) Research — gives up     (traj {traj_d.id}) score 5/9/4")
    print(f"  E) Data analysis — tool chain (traj {traj_e.id}) score 9/9/10")
    print()
    print("Good for: SFT (all), DPO pairs (A vs B, C vs D), Arrow, Trajectory-Transformer")


asyncio.run(seed())
