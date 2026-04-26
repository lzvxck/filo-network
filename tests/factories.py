from __future__ import annotations

from uuid import uuid4

from filo.core.schemas import (
    AdapterType,
    Agent,
    AgentStep,
    Channel,
    MessagePayload,
    ObservationPayload,
    StepKind,
    Task,
    ToolCallPayload,
    Trajectory,
    Workspace,
)


def make_agent(
    id: str = "test-agent",
    adapter_type: AdapterType = AdapterType.PYTHON_CALLABLE,
    capabilities: list[str] | None = None,
) -> Agent:
    return Agent(id=id, name=id, adapter_type=adapter_type, capabilities=capabilities or [])


def make_workspace(slug: str = "test-workspace", name: str = "Test Workspace") -> Workspace:
    return Workspace(slug=slug, name=name)


def make_channel(workspace_id=None, name: str = "general") -> Channel:
    return Channel(workspace_id=workspace_id or uuid4(), name=name)


def make_trajectory(
    network_id=None,
    task_id=None,
    parent_trajectory_id=None,
    workspace_id=None,
    channel_id=None,
) -> Trajectory:
    return Trajectory(
        network_id=network_id or uuid4(),
        task_id=task_id or uuid4(),
        parent_trajectory_id=parent_trajectory_id,
        workspace_id=workspace_id,
        channel_id=channel_id,
    )


def make_agent_step(
    trajectory_id=None,
    agent_id: str = "test-agent",
    parent_step_id=None,
    step_type: StepKind = StepKind.MESSAGE,
    text: str = "hello",
) -> AgentStep:
    return AgentStep(
        trajectory_id=trajectory_id or uuid4(),
        agent_id=agent_id,
        parent_step_id=parent_step_id,
        step_type=step_type,
        payload=MessagePayload(role="assistant", text=text),
    )


def make_tool_call_step(
    trajectory_id=None,
    agent_id: str = "test-agent",
    parent_step_id=None,
    tool_name: str = "search",
    arguments: dict = None,
    call_id: str = "call_1",
) -> AgentStep:
    return AgentStep(
        trajectory_id=trajectory_id or uuid4(),
        agent_id=agent_id,
        parent_step_id=parent_step_id,
        step_type=StepKind.TOOL_CALL,
        payload=ToolCallPayload(
            tool_name=tool_name,
            arguments=arguments or {"q": "test"},
            call_id=call_id,
        ),
    )


def make_observation_step(
    trajectory_id=None,
    agent_id: str = "test-agent",
    parent_step_id=None,
    call_id: str = "call_1",
    output: object = "result",
) -> AgentStep:
    return AgentStep(
        trajectory_id=trajectory_id or uuid4(),
        agent_id=agent_id,
        parent_step_id=parent_step_id,
        step_type=StepKind.OBSERVATION,
        payload=ObservationPayload(call_id=call_id, output=output),
    )


def make_task(
    assigned_agent_id: str | None = "test-agent",
    required_capabilities: list[str] | None = None,
) -> Task:
    return Task(
        name="test-task",
        input_schema={"type": "object", "properties": {"x": {"type": "string"}}},
        output_schema={"type": "object", "properties": {"result": {"type": "string"}}},
        input={"x": "test input"},
        assigned_agent_id=assigned_agent_id,
        required_capabilities=required_capabilities or [],
    )
