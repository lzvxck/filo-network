"""Tests for core/schemas.py — all Pydantic models."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from filo.core.schemas import (
    AdapterType,
    Agent,
    AgentStep,
    ErrorPayload,
    ForkPayload,
    JoinPayload,
    MessagePayload,
    Network,
    ObservationPayload,
    RationalePayload,
    StepKind,
    Task,
    ToolCallPayload,
    Trajectory,
    TrajectoryStatus,
)
from tests.factories import make_agent, make_agent_step, make_task, make_trajectory


# ── StepKind / TrajectoryStatus / AdapterType ─────────────────────────────────

def test_step_kind_values():
    assert StepKind.MESSAGE == "message"
    assert StepKind.RATIONALE == "rationale"
    assert StepKind.TOOL_CALL == "tool_call"
    assert StepKind.OBSERVATION == "observation"
    assert StepKind.ERROR == "error"
    assert StepKind.FORK == "fork"
    assert StepKind.JOIN == "join"


def test_trajectory_status_values():
    assert TrajectoryStatus.RUNNING == "running"
    assert TrajectoryStatus.COMPLETED == "completed"
    assert TrajectoryStatus.FAILED == "failed"
    assert TrajectoryStatus.CANCELLED == "cancelled"


def test_adapter_type_values():
    assert AdapterType.CLAUDE_CODE == "claude_code"
    assert AdapterType.PYTHON_CALLABLE == "python_callable"
    assert AdapterType.OPENAI_COMPATIBLE == "openai_compatible"


# ── Payload models ────────────────────────────────────────────────────────────

def test_message_payload_kind_literal():
    p = MessagePayload(role="user", text="hello")
    assert p.kind == "message"


def test_message_payload_all_roles():
    for role in ("user", "assistant", "system", "agent"):
        p = MessagePayload(role=role, text="x")
        assert p.role == role


def test_message_payload_invalid_role_raises():
    with pytest.raises(ValidationError):
        MessagePayload(role="bot", text="x")


def test_rationale_payload_kind():
    p = RationalePayload(text="thinking...", model="claude-opus-4-7")
    assert p.kind == "rationale"
    assert p.model == "claude-opus-4-7"


def test_tool_call_payload_kind():
    p = ToolCallPayload(tool_name="search", arguments={"q": "test"}, call_id="c1")
    assert p.kind == "tool_call"
    assert p.arguments == {"q": "test"}


def test_observation_payload_defaults():
    p = ObservationPayload(call_id="c1", output=42)
    assert p.kind == "observation"
    assert p.is_error is False


def test_observation_payload_error_flag():
    p = ObservationPayload(call_id="c1", output="boom", is_error=True)
    assert p.is_error is True


def test_error_payload_kind():
    p = ErrorPayload(error_type="ValueError", message="bad")
    assert p.kind == "error"
    assert p.traceback is None


def test_error_payload_with_traceback():
    p = ErrorPayload(error_type="RuntimeError", message="x", traceback="line 1\nline 2")
    assert "line 1" in p.traceback


def test_fork_payload_kind():
    p = ForkPayload(reason="branching")
    assert p.kind == "fork"


def test_join_payload_kind():
    p = JoinPayload(merged_step_ids=["a", "b"])
    assert p.kind == "join"
    assert len(p.merged_step_ids) == 2


# ── AgentStep ─────────────────────────────────────────────────────────────────

def test_agent_step_frozen():
    step = make_agent_step()
    with pytest.raises((ValidationError, TypeError)):
        step.agent_id = "mutated"  # type: ignore[misc]


def test_agent_step_default_uuid_generated():
    s1 = make_agent_step()
    s2 = make_agent_step()
    assert s1.id != s2.id


def test_agent_step_timestamp_is_utc():
    step = make_agent_step()
    assert step.timestamp.tzinfo is not None


def test_agent_step_default_framework_version():
    step = make_agent_step()
    assert step.framework_version == "0.1.0"
    assert step.schema_version == "1.0"


def test_agent_step_step_type_payload_mismatch_raises():
    with pytest.raises(ValidationError):
        AgentStep(
            trajectory_id=uuid4(),
            agent_id="x",
            step_type=StepKind.TOOL_CALL,
            payload=MessagePayload(role="assistant", text="oops"),
        )


def test_agent_step_all_payload_kinds_valid():
    tid = uuid4()
    pairs = [
        (StepKind.MESSAGE, MessagePayload(role="user", text="hi")),
        (StepKind.RATIONALE, RationalePayload(text="think", model="m")),
        (StepKind.TOOL_CALL, ToolCallPayload(tool_name="t", arguments={}, call_id="c")),
        (StepKind.OBSERVATION, ObservationPayload(call_id="c", output=None)),
        (StepKind.ERROR, ErrorPayload(error_type="E", message="m")),
        (StepKind.FORK, ForkPayload()),
        (StepKind.JOIN, JoinPayload()),
    ]
    for kind, payload in pairs:
        step = AgentStep(trajectory_id=tid, agent_id="a", step_type=kind, payload=payload)
        assert step.step_type == kind


def test_agent_step_discriminated_union_from_dict():
    """Pydantic must deserialize the discriminated union from a plain dict."""
    step = make_agent_step()
    d = step.model_dump(mode="json")
    restored = AgentStep.model_validate(d)
    assert restored.id == step.id
    assert restored.payload.kind == "message"


def test_agent_step_tool_call_round_trips():
    from tests.factories import make_tool_call_step
    step = make_tool_call_step()
    d = step.model_dump(mode="json")
    restored = AgentStep.model_validate(d)
    assert restored.payload.tool_name == step.payload.tool_name  # type: ignore[union-attr]


def test_agent_step_json_serialization_uuid_and_datetime_as_str():
    step = make_agent_step()
    d = step.model_dump(mode="json")
    assert isinstance(d["id"], str)
    assert isinstance(d["trajectory_id"], str)
    assert isinstance(d["timestamp"], str)


def test_agent_step_parent_step_id_none_by_default():
    step = make_agent_step()
    assert step.parent_step_id is None


def test_agent_step_cost_and_latency_defaults():
    step = make_agent_step()
    assert step.cost_usd == 0.0
    assert step.latency_ms == 0


def test_agent_step_hashes_none_by_default():
    step = make_agent_step()
    assert step.prompt_hash is None
    assert step.tool_input_hash is None
    assert step.tool_response_hash is None


# ── Trajectory ────────────────────────────────────────────────────────────────

def test_trajectory_defaults():
    t = make_trajectory()
    assert t.status == TrajectoryStatus.RUNNING
    assert t.evaluation is None
    assert t.completed_at is None
    assert t.metadata == {}


def test_trajectory_unique_ids():
    t1 = make_trajectory()
    t2 = make_trajectory()
    assert t1.id != t2.id


def test_trajectory_model_dump_json():
    t = make_trajectory()
    d = t.model_dump(mode="json")
    assert isinstance(d["id"], str)
    assert isinstance(d["created_at"], str)


# ── Task ─────────────────────────────────────────────────────────────────────

def test_task_defaults():
    t = make_task()
    assert t.assigned_agent_id == "test-agent"
    assert t.success_criteria == []


def test_task_unique_ids():
    t1 = make_task()
    t2 = make_task()
    assert t1.id != t2.id


def test_task_schema_fields():
    t = make_task()
    assert "type" in t.input_schema
    assert "type" in t.output_schema


# ── Agent ─────────────────────────────────────────────────────────────────────

def test_agent_capabilities_default_empty():
    a = make_agent()
    assert a.capabilities == []


def test_agent_public_key_none_by_default():
    a = make_agent()
    assert a.public_key is None


def test_agent_metadata_default_empty():
    a = make_agent()
    assert a.metadata == {}


# ── Network ───────────────────────────────────────────────────────────────────

def test_network_defaults():
    n = Network(name="test")
    assert n.agents == []
    assert n.mods_enabled == []
    assert isinstance(n.id, UUID)
