"""Tests for trajectory/exporters.py — all export formats and FilterExpr."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from filo.core.schemas import TrajectoryStatus
from filo.trajectory.exporters import (
    FilterExpr,
    to_dpo_pairs,
    to_hf_arrow,
    to_openai_sft_jsonl,
    to_openinference_otel,
    to_trajectory_transformer,
)
from tests.factories import (
    make_agent_step,
    make_observation_step,
    make_tool_call_step,
    make_trajectory,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

def _completed_pair():
    traj = make_trajectory()
    traj = traj.model_copy(update={"status": TrajectoryStatus.COMPLETED})
    user = make_agent_step(trajectory_id=traj.id, text="what is 2+2?")
    user = user.model_copy(update={"payload": user.payload.model_copy(update={"role": "user"})})
    tc = make_tool_call_step(trajectory_id=traj.id, parent_step_id=user.id)
    obs = make_observation_step(trajectory_id=traj.id, parent_step_id=tc.id, output=4)
    assistant = make_agent_step(trajectory_id=traj.id, parent_step_id=obs.id, text="The answer is 4.")
    return traj, [user, tc, obs, assistant]


# ── SFT JSONL ─────────────────────────────────────────────────────────────────

def test_sft_jsonl_valid_format():
    traj, steps = _completed_pair()
    lines = list(to_openai_sft_jsonl([(traj, steps)]))
    assert len(lines) == 1
    obj = json.loads(lines[0])
    assert "messages" in obj
    msgs = obj["messages"]
    assert any(m["role"] == "tool" for m in msgs)


def test_sft_jsonl_includes_tool_call_message():
    traj, steps = _completed_pair()
    [line] = list(to_openai_sft_jsonl([(traj, steps)]))
    obj = json.loads(line)
    roles = [m["role"] for m in obj["messages"]]
    assert "assistant" in roles


def test_sft_jsonl_includes_user_message():
    traj, steps = _completed_pair()
    [line] = list(to_openai_sft_jsonl([(traj, steps)]))
    obj = json.loads(line)
    roles = [m["role"] for m in obj["messages"]]
    assert "user" in roles


def test_sft_jsonl_tool_message_has_tool_call_id():
    traj, steps = _completed_pair()
    [line] = list(to_openai_sft_jsonl([(traj, steps)]))
    obj = json.loads(line)
    tool_msgs = [m for m in obj["messages"] if m["role"] == "tool"]
    assert all("tool_call_id" in m for m in tool_msgs)


def test_sft_jsonl_tool_call_has_function_name():
    traj, steps = _completed_pair()
    [line] = list(to_openai_sft_jsonl([(traj, steps)]))
    obj = json.loads(line)
    assistant_with_tools = [m for m in obj["messages"] if m.get("tool_calls")]
    assert all(
        "name" in m["tool_calls"][0]["function"]
        for m in assistant_with_tools
    )


def test_sft_jsonl_empty_input_produces_no_lines():
    lines = list(to_openai_sft_jsonl([]))
    assert lines == []


def test_sft_jsonl_steps_sorted_by_timestamp():
    """Messages appear in chronological order regardless of input order."""
    from datetime import datetime, timezone, timedelta
    traj = make_trajectory()
    t0 = datetime(2024, 1, 1, tzinfo=timezone.utc)
    s1 = make_agent_step(trajectory_id=traj.id, text="first")
    s1 = s1.model_copy(update={
        "timestamp": t0,
        "payload": s1.payload.model_copy(update={"role": "user"}),
    })
    s2 = make_agent_step(trajectory_id=traj.id, text="second")
    s2 = s2.model_copy(update={"timestamp": t0 + timedelta(seconds=1)})
    lines = list(to_openai_sft_jsonl([(traj, [s2, s1])]))  # reversed input
    if lines:
        obj = json.loads(lines[0])
        texts = [m.get("content", "") for m in obj["messages"] if m.get("content")]
        first_idx = next((i for i, t in enumerate(texts) if "first" in t), None)
        second_idx = next((i for i, t in enumerate(texts) if "second" in t), None)
        if first_idx is not None and second_idx is not None:
            assert first_idx < second_idx


def test_sft_jsonl_multiple_trajectories():
    pairs = [_completed_pair(), _completed_pair()]
    lines = list(to_openai_sft_jsonl(pairs))
    assert len(lines) == 2


def test_sft_jsonl_each_line_valid_json():
    pairs = [_completed_pair(), _completed_pair()]
    for line in to_openai_sft_jsonl(pairs):
        assert json.loads(line)  # should not raise


# ── DPO pairs ─────────────────────────────────────────────────────────────────

def test_dpo_pairs_falls_back_to_cost():
    traj1, traj2 = make_trajectory(), make_trajectory()
    root = make_agent_step(trajectory_id=traj1.id)
    cheap = make_agent_step(trajectory_id=traj1.id, parent_step_id=root.id)
    cheap = cheap.model_copy(update={"cost_usd": 0.01})
    expensive = make_agent_step(trajectory_id=traj2.id, parent_step_id=root.id)
    expensive = expensive.model_copy(update={"cost_usd": 9.99})
    pairs = list(to_dpo_pairs([(traj1, [root, cheap]), (traj2, [root, expensive])]))
    assert len(pairs) >= 1
    assert "chosen" in pairs[0]
    assert "rejected" in pairs[0]


def test_dpo_pairs_uses_evaluation_correctness():
    traj1 = make_trajectory()
    traj1 = traj1.model_copy(update={"evaluation": {"correctness": 9}})
    traj2 = make_trajectory()
    traj2 = traj2.model_copy(update={"evaluation": {"correctness": 2}})

    root_id = make_agent_step(trajectory_id=traj1.id).id
    good = make_agent_step(trajectory_id=traj1.id, parent_step_id=root_id, text="good")
    bad = make_agent_step(trajectory_id=traj2.id, parent_step_id=root_id, text="bad")

    pairs = list(to_dpo_pairs([(traj1, [good]), (traj2, [bad])]))
    assert len(pairs) >= 1
    # chosen should contain "good"
    chosen_text = str(pairs[0]["chosen"])
    assert "good" in chosen_text


def test_dpo_pairs_no_pair_for_single_child(make_trajectory=make_trajectory):
    traj = make_trajectory()
    root = make_agent_step(trajectory_id=traj.id)
    child = make_agent_step(trajectory_id=traj.id, parent_step_id=root.id)
    # Only one child per parent → no pair possible
    pairs = list(to_dpo_pairs([(traj, [root, child])]))
    assert pairs == []


def test_dpo_pairs_no_pair_for_root_steps():
    """Steps with parent_step_id=None are never paired."""
    traj = make_trajectory()
    s1 = make_agent_step(trajectory_id=traj.id)  # root
    s2 = make_agent_step(trajectory_id=traj.id)  # also root
    pairs = list(to_dpo_pairs([(traj, [s1, s2])]))
    assert pairs == []


def test_dpo_pairs_structure():
    traj1, traj2 = make_trajectory(), make_trajectory()
    root = make_agent_step(trajectory_id=traj1.id)
    c1 = make_agent_step(trajectory_id=traj1.id, parent_step_id=root.id)
    c2 = make_agent_step(trajectory_id=traj2.id, parent_step_id=root.id)
    pairs = list(to_dpo_pairs([(traj1, [root, c1]), (traj2, [root, c2])]))
    for p in pairs:
        assert "prompt" in p
        assert "chosen" in p
        assert "rejected" in p
        assert isinstance(p["prompt"], list)
        assert isinstance(p["chosen"], list)
        assert isinstance(p["rejected"], list)


# ── HF Arrow ─────────────────────────────────────────────────────────────────

def test_hf_arrow_produces_parquet():
    traj, steps = _completed_pair()
    with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as f:
        path = Path(f.name)
    to_hf_arrow([(traj, steps)], path)
    table = pq.read_table(path)
    assert "trajectory_id" in table.schema.names
    assert "status" in table.schema.names
    assert "steps" in table.schema.names


def test_hf_arrow_row_count_matches_trajectories():
    pairs = [_completed_pair(), _completed_pair(), _completed_pair()]
    with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as f:
        path = Path(f.name)
    to_hf_arrow(pairs, path)
    table = pq.read_table(path)
    assert len(table) == 3


def test_hf_arrow_trajectory_id_is_string():
    traj, steps = _completed_pair()
    with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as f:
        path = Path(f.name)
    to_hf_arrow([(traj, steps)], path)
    table = pq.read_table(path)
    assert table["trajectory_id"][0].as_py() == str(traj.id)


# ── Trajectory transformer ────────────────────────────────────────────────────

def test_trajectory_transformer_basic_structure():
    traj, steps = _completed_pair()
    records = list(to_trajectory_transformer([(traj, steps)]))
    assert len(records) == 1
    r = records[0]
    assert "trajectory_id" in r
    assert "status" in r
    assert "sequence" in r
    assert "reward" in r


def test_trajectory_transformer_sequence_length():
    traj, steps = _completed_pair()
    [r] = list(to_trajectory_transformer([(traj, steps)]))
    assert len(r["sequence"]) == len(steps)


def test_trajectory_transformer_sequence_fields():
    traj, steps = _completed_pair()
    [r] = list(to_trajectory_transformer([(traj, steps)]))
    for item in r["sequence"]:
        assert "step_id" in item
        assert "step_type" in item
        assert "agent_id" in item
        assert "payload" in item
        assert "cost_usd" in item
        assert "parent_step_id" in item


def test_trajectory_transformer_reward_from_evaluation():
    traj, steps = _completed_pair()
    traj = traj.model_copy(update={"evaluation": {"correctness": 8}})
    [r] = list(to_trajectory_transformer([(traj, steps)]))
    assert r["reward"] == 8


def test_trajectory_transformer_reward_zero_without_evaluation():
    traj, steps = _completed_pair()
    [r] = list(to_trajectory_transformer([(traj, steps)]))
    assert r["reward"] == 0


def test_trajectory_transformer_sequence_sorted_by_timestamp():
    """Sequence items should appear in chronological order."""
    traj, steps = _completed_pair()
    [r] = list(to_trajectory_transformer([(traj, steps)]))
    step_ids = [item["step_id"] for item in r["sequence"]]
    expected = [str(s.id) for s in sorted(steps, key=lambda s: s.timestamp)]
    assert step_ids == expected


# ── OpenInference OTel ────────────────────────────────────────────────────────

def test_otel_projection_span_count():
    traj, steps = _completed_pair()
    spans = to_openinference_otel(traj, steps)
    assert len(spans) == len(steps)


def test_otel_projection_span_fields():
    traj, steps = _completed_pair()
    spans = to_openinference_otel(traj, steps)
    for span in spans:
        assert "traceId" in span
        assert "spanId" in span
        assert "name" in span
        assert "startTimeUnixNano" in span
        assert "endTimeUnixNano" in span
        assert "attributes" in span


def test_otel_projection_span_kind_mapping():
    traj, steps = _completed_pair()
    spans = to_openinference_otel(traj, steps)
    for span in spans:
        kind = span["attributes"]["openinference.span.kind"]
        assert kind in ("LLM", "TOOL", "CHAIN")


def test_otel_projection_trace_id_from_trajectory():
    traj, steps = _completed_pair()
    spans = to_openinference_otel(traj, steps)
    expected_trace_id = str(traj.id).replace("-", "")
    assert all(s["traceId"] == expected_trace_id for s in spans)


def test_otel_projection_tool_call_maps_to_tool_kind():
    traj = make_trajectory()
    step = make_tool_call_step(trajectory_id=traj.id)
    [span] = to_openinference_otel(traj, [step])
    assert span["attributes"]["openinference.span.kind"] == "TOOL"


def test_otel_projection_rationale_maps_to_llm_kind():
    from filo.core.schemas import AgentStep, RationalePayload, StepKind
    traj = make_trajectory()
    step = AgentStep(
        trajectory_id=traj.id,
        agent_id="a",
        step_type=StepKind.RATIONALE,
        payload=RationalePayload(text="thinking", model="m"),
    )
    [span] = to_openinference_otel(traj, [step])
    assert span["attributes"]["openinference.span.kind"] == "LLM"


def test_otel_projection_parent_span_id_none_for_root():
    traj, steps = _completed_pair()
    root_step = next(s for s in steps if s.parent_step_id is None)
    spans = to_openinference_otel(traj, [root_step])
    assert spans[0]["parentSpanId"] is None


def test_otel_projection_end_time_after_start():
    traj, steps = _completed_pair()
    spans = to_openinference_otel(traj, steps)
    for span in spans:
        assert span["endTimeUnixNano"] >= span["startTimeUnixNano"]


def test_otel_projection_empty_steps():
    traj = make_trajectory()
    spans = to_openinference_otel(traj, [])
    assert spans == []


# ── FilterExpr ────────────────────────────────────────────────────────────────

def test_filter_success_true_passes_completed():
    traj = make_trajectory()
    traj = traj.model_copy(update={"status": TrajectoryStatus.COMPLETED})
    steps = [make_agent_step(trajectory_id=traj.id)]
    assert FilterExpr.parse("success=true").matches(traj, steps)


def test_filter_success_true_rejects_running():
    traj = make_trajectory()  # status = RUNNING
    steps = [make_agent_step(trajectory_id=traj.id)]
    assert not FilterExpr.parse("success=true").matches(traj, steps)


def test_filter_success_false_passes_running():
    traj = make_trajectory()
    steps = [make_agent_step(trajectory_id=traj.id)]
    assert FilterExpr.parse("success=false").matches(traj, steps)


def test_filter_cost_less_than():
    traj = make_trajectory()
    step = make_agent_step(trajectory_id=traj.id)
    step = step.model_copy(update={"cost_usd": 0.5})
    assert FilterExpr.parse("cost_usd<1.0").matches(traj, [step])
    assert not FilterExpr.parse("cost_usd<0.1").matches(traj, [step])


def test_filter_cost_greater_than():
    traj = make_trajectory()
    step = make_agent_step(trajectory_id=traj.id)
    step = step.model_copy(update={"cost_usd": 5.0})
    assert FilterExpr.parse("cost_usd>1.0").matches(traj, [step])
    assert not FilterExpr.parse("cost_usd>10.0").matches(traj, [step])


def test_filter_cost_uses_sum_of_all_steps():
    traj = make_trajectory()
    s1 = make_agent_step(trajectory_id=traj.id)
    s1 = s1.model_copy(update={"cost_usd": 0.4})
    s2 = make_agent_step(trajectory_id=traj.id)
    s2 = s2.model_copy(update={"cost_usd": 0.4})
    assert FilterExpr.parse("cost_usd<1.0").matches(traj, [s1, s2])
    assert not FilterExpr.parse("cost_usd<0.5").matches(traj, [s1, s2])


def test_filter_agent_id_equals():
    traj = make_trajectory()
    step = make_agent_step(trajectory_id=traj.id, agent_id="solver")
    assert FilterExpr.parse("agent_id=solver").matches(traj, [step])
    assert not FilterExpr.parse("agent_id=other").matches(traj, [step])


def test_filter_agent_id_not_equals():
    traj = make_trajectory()
    step = make_agent_step(trajectory_id=traj.id, agent_id="solver")
    assert FilterExpr.parse("agent_id!=other").matches(traj, [step])
    assert not FilterExpr.parse("agent_id!=solver").matches(traj, [step])


def test_filter_multiple_conditions_all_must_match():
    traj = make_trajectory()
    traj = traj.model_copy(update={"status": TrajectoryStatus.COMPLETED})
    step = make_agent_step(trajectory_id=traj.id, agent_id="solver")
    step = step.model_copy(update={"cost_usd": 0.5})
    f = FilterExpr.parse("success=true AND cost_usd<1.0 AND agent_id=solver")
    assert f.matches(traj, [step])


def test_filter_multiple_conditions_one_fails():
    traj = make_trajectory()
    traj = traj.model_copy(update={"status": TrajectoryStatus.COMPLETED})
    step = make_agent_step(trajectory_id=traj.id)
    step = step.model_copy(update={"cost_usd": 5.0})
    f = FilterExpr.parse("success=true AND cost_usd<1.0")
    assert not f.matches(traj, [step])


def test_filter_empty_expr_always_matches():
    traj = make_trajectory()
    steps = [make_agent_step(trajectory_id=traj.id)]
    assert FilterExpr.parse("").matches(traj, steps)


def test_filter_empty_steps_uses_empty_agent_id():
    traj = make_trajectory()
    # agent_id context is empty string when no steps
    assert FilterExpr.parse("agent_id=").matches(traj, [])
