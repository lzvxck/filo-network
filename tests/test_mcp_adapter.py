"""Tests for Phase 3 — MCP adapter."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from filo.adapters.mcp_adapter import MCPAdapter
from filo.core.schemas import TrajectoryStatus
from tests.factories import make_agent, make_task, make_trajectory
from tests.test_a2a import make_agent_card, make_jsonrpc_success, _mock_httpx_client


# ── MCPAdapter construction ───────────────────────────────────────────────────

def test_mcp_adapter_has_fastmcp_instance():
    adapter = MCPAdapter()
    import fastmcp
    assert isinstance(adapter.mcp, fastmcp.FastMCP)


def test_mcp_adapter_default_name():
    adapter = MCPAdapter()
    assert adapter.mcp.name == "filo"


def test_mcp_adapter_custom_name():
    adapter = MCPAdapter(name="my-broker")
    assert adapter.mcp.name == "my-broker"


async def test_mcp_adapter_registers_dispatch_tool():
    adapter = MCPAdapter()
    tools = await adapter.mcp.list_tools()
    names = [t.name for t in tools]
    assert "dispatch" in names


async def test_mcp_adapter_registers_list_agents_tool():
    adapter = MCPAdapter()
    tools = await adapter.mcp.list_tools()
    names = [t.name for t in tools]
    assert "list_agents" in names


# ── startup wires broker ──────────────────────────────────────────────────────

async def test_startup_sets_broker(broker):
    adapter = MCPAdapter()
    await adapter.startup(broker)
    assert adapter._broker is broker


# ── list_agents tool ──────────────────────────────────────────────────────────

async def test_list_agents_returns_empty_before_startup():
    adapter = MCPAdapter()
    result = await adapter.mcp.call_tool("list_agents", {})
    agents = result.structured_content.get("result", [])
    assert agents == []


async def test_list_agents_returns_connected_agents(broker):
    from fastapi import WebSocket
    adapter = MCPAdapter()
    await adapter.startup(broker)

    ws = AsyncMock(spec=WebSocket)
    await broker.register_agent(make_agent(id="agent-1", capabilities=["search"]), ws)

    result = await adapter.mcp.call_tool("list_agents", {})
    agents = result.structured_content.get("result", [])
    assert any(a["id"] == "agent-1" for a in agents)
    assert any("search" in a["capabilities"] for a in agents)


async def test_list_agents_includes_a2a_agents(broker):
    adapter = MCPAdapter()
    await adapter.startup(broker)

    card = make_agent_card(name="mcp-a2a", version="1.0")
    mock_client = _mock_httpx_client(card, make_jsonrpc_success())
    with patch("httpx.AsyncClient", return_value=mock_client):
        await broker.register_a2a_by_url("http://mcp-a2a.example.com")

    result = await adapter.mcp.call_tool("list_agents", {})
    agents = result.structured_content.get("result", [])
    assert any("mcp-a2a" in a["id"] for a in agents)


# ── dispatch tool ─────────────────────────────────────────────────────────────

async def test_dispatch_tool_returns_error_when_no_broker():
    adapter = MCPAdapter()
    result = await adapter.mcp.call_tool("dispatch", {"capability": "search", "prompt": "hello"})
    text = result.content[0].text if result.content else ""
    assert "error" in text.lower()


async def test_dispatch_tool_returns_error_for_unknown_capability(broker):
    adapter = MCPAdapter()
    await adapter.startup(broker)
    result = await adapter.mcp.call_tool("dispatch", {"capability": "unknown", "prompt": "hi"})
    text = result.content[0].text if result.content else ""
    assert "error" in text.lower()


async def test_dispatch_tool_calls_a2a_agent_and_returns_text(broker, repo):
    adapter = MCPAdapter()
    await adapter.startup(broker)

    card = make_agent_card(name="tool-agent", version="1.0", skills=[
        {"id": "summarize", "name": "Summarize", "description": "Summarize text", "tags": []}
    ])
    rpc = make_jsonrpc_success("the summary result")
    mock_client = _mock_httpx_client(card, rpc)
    with patch("httpx.AsyncClient", return_value=mock_client):
        await broker.register_a2a_by_url("http://tool.example.com")

    result = await adapter.mcp.call_tool("dispatch", {"capability": "summarize", "prompt": "summarize this"})
    text = result.content[0].text if result.content else ""
    assert "the summary result" in text


async def test_dispatch_tool_respects_timeout(broker, repo):
    """When no agent responds within timeout, returns error string."""
    adapter = MCPAdapter(timeout=0.1)
    await adapter.startup(broker)

    from fastapi import WebSocket
    ws = AsyncMock(spec=WebSocket)
    ws.send_json = AsyncMock()
    await broker.register_agent(make_agent(id="slow-agent", capabilities=["slow"]), ws)

    result = await adapter.mcp.call_tool("dispatch", {"capability": "slow", "prompt": "ping"})
    text = result.content[0].text if result.content else ""
    assert "error" in text.lower() or "timed out" in text.lower()


# ── _dispatch_and_wait ────────────────────────────────────────────────────────

async def test_dispatch_and_wait_returns_step_text(broker, repo):
    adapter = MCPAdapter()
    await adapter.startup(broker)

    card = make_agent_card(name="wait-agent", version="1.0", skills=[
        {"id": "echo", "name": "Echo", "description": "Echo", "tags": []}
    ])
    rpc = make_jsonrpc_success("echoed!")
    mock_client = _mock_httpx_client(card, rpc)
    with patch("httpx.AsyncClient", return_value=mock_client):
        await broker.register_a2a_by_url("http://wait.example.com")

    text = await adapter._dispatch_and_wait("echo", {"prompt": "hello"})
    assert text == "echoed!"


async def test_dispatch_and_wait_creates_trajectory(broker, repo):
    adapter = MCPAdapter()
    await adapter.startup(broker)

    card = make_agent_card(name="traj-agent", version="1.0", skills=[
        {"id": "trace", "name": "Trace", "description": "Trace", "tags": []}
    ])
    rpc = make_jsonrpc_success("traced")
    mock_client = _mock_httpx_client(card, rpc)
    with patch("httpx.AsyncClient", return_value=mock_client):
        await broker.register_a2a_by_url("http://traj.example.com")

    await adapter._dispatch_and_wait("trace", {"prompt": "trace this"})
    trajs = await repo.load_all_trajectories()
    assert len(trajs) >= 1


# ── build_app MCP mounting ────────────────────────────────────────────────────

async def test_build_app_without_mcp_adapter_has_no_mcp_route(client):
    resp = await client.get("/mcp/")
    assert resp.status_code == 404


def test_build_app_with_mcp_adapter_mounts_mcp(broker):
    """FastMCP stateless_http requires ASGI lifespan — use Starlette TestClient."""
    import json as _json
    from starlette.testclient import TestClient
    from filo.broker.server import build_app

    adapter = MCPAdapter()
    app = build_app(broker, mcp_adapter=adapter)
    # FastMCP streamable-HTTP needs Accept: application/json, text/event-stream
    # and returns SSE-formatted JSON (event: message\ndata: {...})
    with TestClient(app, raise_server_exceptions=True) as c:
        resp = c.post(
            "/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert resp.status_code == 200
        # Parse SSE: find the data: line and decode JSON
        data_line = next(l for l in resp.text.splitlines() if l.startswith("data:"))
        data = _json.loads(data_line[5:].strip())
        tool_names = [t["name"] for t in data.get("result", {}).get("tools", [])]
        assert "dispatch" in tool_names
        assert "list_agents" in tool_names
