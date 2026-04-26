from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import structlog
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.middleware.base import BaseHTTPMiddleware
from jsonschema import Draft202012Validator
from jsonschema import ValidationError as JsonSchemaError

from filo.broker.auth import WorkspaceContext, extract_api_key, generate_api_key, get_workspace_context, get_workspace_from_key, hash_api_key
from filo.broker.ratelimit import RateLimiter
from filo.core.schemas import WorkspaceRole
from filo.core.event_router import EventRouter
from filo.core.schemas import A2APushConfig, A2ATaskResponse, A2ATaskState, AdapterType, Agent, AgentCard, AgentPresence, AgentStatus, AgentStep, A2ASkill, ApiKey, Channel, ChannelEvent, EventSubscription, Network, RegistryEntry, Task, Trajectory, TrajectoryStatus, Workspace
from filo.storage.repo import Repository
from filo.trajectory.capture import CaptureMiddleware

log = structlog.get_logger()


class Broker:
    def __init__(self, repo: Repository, capture: CaptureMiddleware) -> None:
        self._repo = repo
        self._capture = capture
        self._connections: dict[str, WebSocket] = {}
        self._agents: dict[str, Agent] = {}
        self._network: Network = Network(name="default")
        self._active_counts: dict[str, int] = {}
        self._traj_to_agent: dict[UUID, str] = {}
        self._last_seen: dict[str, float] = {}
        self._heartbeat_task: asyncio.Task | None = None  # type: ignore[type-arg]
        self._a2a_clients: dict[str, object] = {}  # agent_id → httpx.AsyncClient
        self._a2a_agents: dict[str, Agent] = {}
        self._sse_queues: dict[UUID, list[asyncio.Queue]] = {}  # type: ignore[type-arg]
        self._grpc_queues: dict[str, asyncio.Queue] = {}  # agent_id → outbound task queue
        self._default_workspace_id: UUID | None = None
        self._default_channel_id: UUID | None = None
        self._event_router: EventRouter = EventRouter()
        self._presence: dict[str, AgentPresence] = {}
        self._push_configs: dict[UUID, A2APushConfig] = {}
        self._rate_limiter: RateLimiter = RateLimiter()

    async def register_agent(self, agent: Agent, ws: WebSocket) -> None:
        self._connections[agent.id] = ws
        self._agents[agent.id] = agent
        self._network.agents.append(agent)
        self._last_seen[agent.id] = time.monotonic()
        await self._repo.upsert_agent(agent)
        await self._update_presence(agent.id, AgentStatus.online)
        log.info("agent.registered", agent_id=agent.id, adapter=agent.adapter_type)

    async def deregister_agent(self, agent_id: str) -> None:
        self._connections.pop(agent_id, None)
        self._agents.pop(agent_id, None)
        self._last_seen.pop(agent_id, None)
        self._network.agents = [a for a in self._network.agents if a.id != agent_id]
        self._event_router.remove_agent(agent_id)
        await self._repo.delete_subscriptions_by_agent(agent_id)
        await self._update_presence(agent_id, AgentStatus.offline)
        log.info("agent.deregistered", agent_id=agent_id)

    async def _reap_stale_agents(self) -> None:
        now = time.monotonic()
        stale = [
            aid for aid, ts in list(self._last_seen.items())
            if now - ts > 90
        ]
        for aid in stale:
            log.warning("agent.timeout", agent_id=aid, last_seen_ago=round(now - self._last_seen.get(aid, now)))
            ws = self._connections.get(aid)
            if ws:
                try:
                    await ws.close(code=1001, reason="heartbeat timeout")
                except Exception:
                    pass
            await self.deregister_agent(aid)

    async def _heartbeat_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(30)
                await self._reap_stale_agents()
        except asyncio.CancelledError:
            pass

    async def dispatch_task(self, task: Task, parent_trajectory_id: UUID | None = None) -> UUID:
        await self._repo.create_task(task)
        traj = Trajectory(
            network_id=self._network.id,
            task_id=task.id,
            parent_trajectory_id=parent_trajectory_id,
            workspace_id=task.workspace_id or self._default_workspace_id,
            channel_id=task.channel_id or self._default_channel_id,
        )
        await self._repo.create_trajectory(traj)

        agent_id = self._select_agent(task)
        self._traj_to_agent[traj.id] = agent_id
        self._active_counts[agent_id] = self._active_counts.get(agent_id, 0) + 1
        await self._update_presence(agent_id, AgentStatus.busy)

        self._push_sse(traj.id, {"type": "task.status", "state": A2ATaskState.SUBMITTED})
        await self._send_task(agent_id, task, traj.id)
        self._push_sse(traj.id, {"type": "task.status", "state": A2ATaskState.WORKING})
        return traj.id

    async def delegate_task(self, task: Task, parent_trajectory_id: UUID) -> UUID:
        return await self.dispatch_task(task, parent_trajectory_id=parent_trajectory_id)

    def _select_agent(self, task: Task) -> str:
        if task.assigned_agent_id is not None:
            if (
                task.assigned_agent_id not in self._connections
                and task.assigned_agent_id not in self._a2a_clients
                and task.assigned_agent_id not in self._grpc_queues
            ):
                raise RuntimeError(f"agent '{task.assigned_agent_id}' not connected")
            return task.assigned_agent_id

        required = set(task.required_capabilities)
        reachable = {
            aid for aid in self._agents
            if aid in self._connections or aid in self._a2a_clients or aid in self._grpc_queues
        }

        if required:
            candidates = [
                aid for aid in reachable
                if required.issubset(set(self._agents[aid].capabilities))
            ]
            if not candidates:
                available = [
                    f"{self._agents[aid].id}({','.join(self._agents[aid].capabilities)})"
                    for aid in reachable
                ]
                raise RuntimeError(
                    f"no agent has capabilities {sorted(required)}; "
                    f"available: {available or ['none']}"
                )
        else:
            candidates = list(reachable)
            if not candidates:
                raise RuntimeError("no agents connected")

        return min(candidates, key=lambda aid: self._active_counts.get(aid, 0))

    async def _send_task(self, agent_id: str, task: Task, traj_id: UUID) -> None:
        payload = {
            "type": "task.assign",
            "task": task.model_dump(mode="json"),
            "trajectory_id": str(traj_id),
        }
        if agent_id in self._a2a_clients:
            asyncio.create_task(self._dispatch_to_a2a(agent_id, task, traj_id))
        elif agent_id in self._grpc_queues:
            asyncio.create_task(self._dispatch_to_grpc(agent_id, task, traj_id))
        else:
            ws = self._connections[agent_id]
            await ws.send_json(payload)

    async def handle_step(self, raw: dict) -> None:  # type: ignore[type-arg]
        step = AgentStep.model_validate(raw)
        await self._capture(step)
        await self._fanout(step)

    async def _fanout(self, step: AgentStep) -> None:
        dead: list[str] = []
        for aid, ws in self._connections.items():
            if aid == step.agent_id:
                continue
            try:
                await ws.send_json(
                    {"type": "step.observed", "step": step.model_dump(mode="json")}
                )
            except Exception:
                dead.append(aid)
        for aid in dead:
            await self.deregister_agent(aid)

    async def complete_trajectory(
        self, traj_id: UUID, status: TrajectoryStatus
    ) -> None:
        await self._repo.update_trajectory_status(traj_id, status)
        await self._capture.on_trajectory_complete(traj_id)
        aid = self._traj_to_agent.pop(traj_id, None)
        if aid is not None:
            self._active_counts[aid] = max(0, self._active_counts.get(aid, 0) - 1)
            if self._active_counts[aid] == 0:
                await self._update_presence(aid, AgentStatus.online)
        state = A2ATaskState(status.value) if status.value in A2ATaskState._value2member_map_ else A2ATaskState.COMPLETED
        self._push_sse(traj_id, {"type": "task.status", "state": state})
        self._push_sse(traj_id, None)  # sentinel → close stream
        cfg = self._push_configs.get(traj_id)
        if cfg:
            asyncio.create_task(self._call_push_webhook(traj_id, status, cfg))

    # ── SSE fan-out ───────────────────────────────────────────────────────────

    def _sse_subscribe(self, traj_id: UUID) -> "asyncio.Queue[dict | None]":
        q: asyncio.Queue[dict | None] = asyncio.Queue()
        self._sse_queues.setdefault(traj_id, []).append(q)
        return q

    def _sse_unsubscribe(self, traj_id: UUID, q: "asyncio.Queue[dict | None]") -> None:
        queues = self._sse_queues.get(traj_id, [])
        try:
            queues.remove(q)
        except ValueError:
            pass
        if not queues:
            self._sse_queues.pop(traj_id, None)

    def _push_sse(self, traj_id: UUID, event: dict | None) -> None:  # type: ignore[type-arg]
        for q in self._sse_queues.get(traj_id, []):
            q.put_nowait(event)

    # ── Presence ──────────────────────────────────────────────────────────────

    async def _update_presence(self, agent_id: str, status: AgentStatus) -> None:
        p = AgentPresence(
            agent_id=agent_id,
            status=status,
            active_trajectories=self._active_counts.get(agent_id, 0),
        )
        self._presence[agent_id] = p
        if hasattr(self._capture, "_studio_ws") and self._capture._studio_ws is not None:
            try:
                await self._capture._studio_ws.send_json({
                    "type": "presence.update",
                    "presence": p.model_dump(mode="json"),
                })
            except Exception:
                pass

    # ── Push webhooks ─────────────────────────────────────────────────────────

    async def _call_push_webhook(
        self, traj_id: UUID, status: TrajectoryStatus, cfg: A2APushConfig
    ) -> None:
        import httpx
        headers: dict[str, str] = {}
        if cfg.token:
            headers["Authorization"] = f"Bearer {cfg.token}"
        try:
            async with httpx.AsyncClient() as client:
                await client.post(
                    cfg.url,
                    json={"trajectory_id": str(traj_id), "status": status.value},
                    headers=headers,
                    timeout=10.0,
                )
        except Exception:
            pass

    # ── A2A ───────────────────────────────────────────────────────────────────

    async def register_a2a_by_url(self, url: str) -> str:
        import httpx

        client = httpx.AsyncClient(base_url=url, timeout=10.0)
        resp = await client.get("/.well-known/agent.json")
        resp.raise_for_status()
        card = AgentCard.model_validate(resp.json())
        agent_id = f"a2a:{card.name}:{card.version}"
        agent = Agent(
            id=agent_id,
            name=card.name,
            adapter_type=AdapterType.A2A,
            capabilities=[s.id for s in card.skills],
            metadata={"url": url, "a2a_version": card.version},
        )
        self._a2a_clients[agent_id] = client
        self._a2a_agents[agent_id] = agent
        self._agents[agent_id] = agent
        self._network.agents.append(agent)
        await self._repo.upsert_agent(agent)
        log.info("a2a.agent.registered", agent_id=agent_id, url=url)
        return agent_id

    async def deregister_a2a_agent(self, agent_id: str) -> None:
        client = self._a2a_clients.pop(agent_id, None)
        if client is not None and hasattr(client, "aclose"):
            await client.aclose()
        self._a2a_agents.pop(agent_id, None)
        self._agents.pop(agent_id, None)
        self._network.agents = [a for a in self._network.agents if a.id != agent_id]
        log.info("a2a.agent.deregistered", agent_id=agent_id)

    async def _dispatch_to_a2a(self, agent_id: str, task: Task, traj_id: UUID) -> None:
        from filo.core.schemas import MessagePayload, StepKind

        client = self._a2a_clients.get(agent_id)
        if client is None:
            return

        payload = {
            "jsonrpc": "2.0",
            "id": str(traj_id),
            "method": "message/send",
            "params": {
                "message": {
                    "role": "user",
                    "parts": [{"type": "text", "text": json.dumps(task.input)}],
                },
                "contextId": str(traj_id),
            },
        }
        try:
            resp = await client.post("/", json=payload)
            resp.raise_for_status()
            result = resp.json().get("result", {})
            state = result.get("status", {}).get("state", "completed")
            artifacts = result.get("artifacts", [])
            text = ""
            if artifacts:
                parts = artifacts[0].get("parts", [])
                text = parts[0].get("text", "") if parts else ""

            step = AgentStep(
                trajectory_id=traj_id,
                agent_id=agent_id,
                step_type=StepKind.MESSAGE,
                payload=MessagePayload(role="assistant", text=text or str(result)),
            )
            await self._capture(step)
            self._push_sse(traj_id, {
                "type": "task.step",
                "agent_id": agent_id,
                "step_type": "message",
                "text": text or str(result),
            })
            if state == "completed":
                status = TrajectoryStatus.COMPLETED
            elif state == "input_required":
                status = TrajectoryStatus.INPUT_REQUIRED
            else:
                status = TrajectoryStatus.FAILED
        except Exception as exc:
            log.error("a2a.dispatch.error", agent_id=agent_id, error=str(exc))
            status = TrajectoryStatus.FAILED

        await self.complete_trajectory(traj_id, status)

    async def _dispatch_to_grpc(self, agent_id: str, task: Task, traj_id: UUID) -> None:
        from filo.proto import broker_pb2

        q = self._grpc_queues.get(agent_id)
        if q is None:
            await self.complete_trajectory(traj_id, TrajectoryStatus.FAILED)
            return
        msg = broker_pb2.BrokerMessage(
            task_assign=broker_pb2.TaskAssign(
                trajectory_id=str(traj_id),
                task_json=json.dumps(task.model_dump(mode="json")),
            )
        )
        await q.put(msg)

    # ── Event system ──────────────────────────────────────────────────────────

    async def subscribe_agent(
        self,
        agent_id: str,
        workspace_id: UUID | None,
        channel_id: UUID | None,
        pattern: str,
    ) -> EventSubscription:
        ws_id = workspace_id or self._default_workspace_id or UUID(int=0)
        sub = EventSubscription(
            agent_id=agent_id,
            workspace_id=ws_id,
            channel_id=channel_id,
            pattern=pattern,
        )
        await self._repo.create_subscription(sub)
        self._event_router.add(sub)
        log.info("event.subscribed", agent_id=agent_id, pattern=pattern)
        return sub

    async def unsubscribe_agent(self, sub_id: UUID) -> None:
        self._event_router.remove_by_id(str(sub_id))
        await self._repo.delete_subscription(sub_id)
        log.info("event.unsubscribed", sub_id=str(sub_id))

    async def publish_event(self, event: ChannelEvent) -> None:
        await self._repo.insert_event(event)
        matched = self._event_router.route(event)
        dead: list[str] = []
        for agent_id in matched:
            ws = self._connections.get(agent_id)
            if ws is None:
                continue
            try:
                await ws.send_json({
                    "type": "event.incoming",
                    "event": event.model_dump(mode="json"),
                })
            except Exception:
                dead.append(agent_id)
        for aid in dead:
            await self.deregister_agent(aid)
        # Broadcast to Studio subscribers
        for ws in list(self._capture._studio_ws if hasattr(self._capture, "_studio_ws") else []):
            try:
                await ws.send_json({
                    "type": "event.published",
                    "event": event.model_dump(mode="json"),
                })
            except Exception:
                pass
        log.info("event.published", event_name=event.event_name, matched=len(matched))

    async def shutdown(self) -> None:
        for ws in list(self._connections.values()):
            try:
                await ws.close(code=1001, reason="Server shutting down")
            except Exception:
                pass
        self._connections.clear()
        for client in list(self._a2a_clients.values()):
            if client is not None and hasattr(client, "aclose"):
                await client.aclose()
        self._a2a_clients.clear()


_BUILTIN_REGISTRY: list[dict] = [  # type: ignore[type-arg]
    {"id": "claude-code", "name": "Claude Code", "description": "Claude Code agent via subprocess", "adapter_type": "claude_code", "capabilities": ["code", "chat", "python"], "tags": ["code", "chat", "python"], "author": "Anthropic"},
    {"id": "anthropic-chat", "name": "Anthropic Chat", "description": "Chat agent using Anthropic SDK", "adapter_type": "python_callable", "capabilities": ["chat"], "tags": ["chat"], "author": "Anthropic"},
    {"id": "openai-chat", "name": "OpenAI Chat", "description": "Chat agent using OpenAI-compatible API", "adapter_type": "openai_compatible", "capabilities": ["chat"], "tags": ["chat"], "author": "OpenAI"},
    {"id": "summarizer", "name": "Demo Summarizer", "description": "Summarizes text using an LLM", "adapter_type": "python_callable", "capabilities": ["summarize"], "tags": ["demo", "text"], "author": "Filo"},
    {"id": "evaluator", "name": "Evaluator", "description": "Scores agent outputs", "adapter_type": "python_callable", "capabilities": ["eval", "scoring"], "tags": ["eval", "scoring"], "author": "Filo"},
]


async def _seed_defaults(broker: Broker) -> None:
    """Ensure default workspace, #general channel, and built-in registry entries exist."""
    ws = await broker._repo.get_workspace_by_slug("default")
    if ws is None:
        ws = Workspace(slug="default", name="Default")
        await broker._repo.create_workspace(ws)
        log.info("workspace.seeded", slug="default")
    ch = await broker._repo.get_or_create_channel(ws.id, "general")
    broker._default_workspace_id = ws.id
    broker._default_channel_id = ch.id
    log.info("workspace.ready", workspace_id=str(ws.id), channel_id=str(ch.id))
    for entry_data in _BUILTIN_REGISTRY:
        entry = RegistryEntry(**entry_data)
        await broker._repo.upsert_registry_entry(entry)
    log.info("registry.seeded", count=len(_BUILTIN_REGISTRY))


def build_app(broker: Broker, mcp_adapter: object = None) -> FastAPI:  # type: ignore[type-arg]
    mcp_http_app = None
    if mcp_adapter is not None:
        mcp_http_app = mcp_adapter.mcp.http_app(path="/", stateless_http=True)  # type: ignore[attr-defined]

    @asynccontextmanager
    async def _broker_lifespan(app: FastAPI):  # type: ignore[type-arg]
        log.info("broker.start")
        broker._heartbeat_task = asyncio.create_task(broker._heartbeat_loop())
        await _seed_defaults(broker)
        if mcp_adapter is not None:
            await mcp_adapter.startup(broker)  # type: ignore[attr-defined]
        yield
        log.info("broker.stop")
        if broker._heartbeat_task:
            broker._heartbeat_task.cancel()
            await asyncio.gather(broker._heartbeat_task, return_exceptions=True)
        await broker.shutdown()

    if mcp_http_app is not None:
        _mcp_app = mcp_http_app

        @asynccontextmanager
        async def lifespan(app: FastAPI):  # type: ignore[type-arg]
            async with _mcp_app.lifespan(app):
                async with _broker_lifespan(app):
                    yield
    else:
        lifespan = _broker_lifespan  # type: ignore[assignment]

    app = FastAPI(title="Filo Broker", lifespan=lifespan)

    # ── Rate-limit middleware (runs before auth) ──────────────────────────────
    _RATE_EXEMPT_PATHS = {"/health", "/.well-known/agent.json"}
    _RATE_EXEMPT_PREFIXES = ("/workspaces",)  # bootstrap endpoints

    class _RateLimitMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):  # type: ignore[override]
            from filo.storage.settings import get_settings
            if get_settings().FILO_AUTH_DISABLED:
                return await call_next(request)
            path = request.url.path
            if path in _RATE_EXEMPT_PATHS or any(path.startswith(p) for p in _RATE_EXEMPT_PREFIXES):
                return await call_next(request)
            if request.method in ("GET", "OPTIONS", "HEAD"):
                return await call_next(request)
            raw_key = extract_api_key(request)
            bucket = raw_key[:8] if raw_key else (request.client.host if request.client else "unknown")
            try:
                broker._rate_limiter.check(bucket)
            except HTTPException as exc:
                return JSONResponse(
                    {"detail": exc.detail},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )
            return await call_next(request)

    app.add_middleware(_RateLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000"],
        allow_methods=["*"],
        allow_headers=["*"],
        allow_credentials=False,
        expose_headers=["*"],
    )

    # CORS headers are not added to HTTPException responses by the middleware
    # because FastAPI's exception handler runs outside the CORS context.
    # This handler ensures all error responses carry the allow-origin header.
    @app.exception_handler(HTTPException)
    async def _cors_aware_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        origin = request.headers.get("origin", "")
        headers = {}
        if origin in ("http://localhost:3000",):
            headers["Access-Control-Allow-Origin"] = origin
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=headers,
        )

    # ── WorkspaceCtx dependency (closure over broker) ─────────────────────────
    async def _workspace_ctx(request: Request) -> WorkspaceContext:
        return await get_workspace_context(request, broker._repo)

    _ctx_dep = Depends(_workspace_ctx)

    @app.get("/health")
    async def health() -> dict:  # type: ignore[type-arg]
        from filo.storage.settings import get_settings
        return {"status": "ok", "auth_disabled": get_settings().FILO_AUTH_DISABLED}

    @app.websocket("/ws/agent/{agent_id}")
    async def agent_ws(ws: WebSocket, agent_id: str) -> None:
        await ws.accept()
        try:
            hello = await ws.receive_json()
            agent = Agent.model_validate(hello["agent"])
            if agent.id != agent_id:
                await ws.close(code=1008, reason="agent id mismatch")
                return
            await broker.register_agent(agent, ws)
            while True:
                msg = await ws.receive_json()
                t = msg.get("type")
                if t == "ping":
                    broker._last_seen[agent_id] = time.monotonic()
                    await ws.send_json({"type": "pong"})
                elif t == "step":
                    await broker.handle_step(msg["step"])
                elif t == "trajectory.complete":
                    await broker.complete_trajectory(
                        UUID(msg["trajectory_id"]),
                        TrajectoryStatus(msg["status"]),
                    )
                elif t == "subscribe":
                    ws_id = UUID(msg["workspace_id"]) if msg.get("workspace_id") else None
                    ch_id = UUID(msg["channel_id"]) if msg.get("channel_id") else None
                    sub = await broker.subscribe_agent(agent_id, ws_id, ch_id, msg["pattern"])
                    await ws.send_json({"type": "subscribed", "sub_id": str(sub.id), "pattern": sub.pattern})
                elif t == "unsubscribe":
                    await broker.unsubscribe_agent(UUID(msg["sub_id"]))
                    await ws.send_json({"type": "unsubscribed", "sub_id": msg["sub_id"]})
                elif t == "event.publish":
                    ws_id = UUID(msg["workspace_id"]) if msg.get("workspace_id") else broker._default_workspace_id or UUID(int=0)
                    ch_id = UUID(msg["channel_id"]) if msg.get("channel_id") else broker._default_channel_id or UUID(int=0)
                    event = ChannelEvent(
                        workspace_id=ws_id,
                        channel_id=ch_id,
                        event_name=msg["event_name"],
                        payload=msg.get("payload", {}),
                        source_agent_id=agent_id,
                    )
                    await broker.publish_event(event)
        except WebSocketDisconnect:
            pass
        finally:
            await broker.deregister_agent(agent_id)

    @app.websocket("/ws/studio")
    async def studio_ws(ws: WebSocket) -> None:
        await ws.accept()
        broker._capture.subscribe_studio(ws)
        try:
            while True:
                await asyncio.sleep(30)
        except WebSocketDisconnect:
            pass
        finally:
            broker._capture.unsubscribe_studio(ws)

    @app.get("/tasks/{task_id}")
    async def get_task(task_id: UUID) -> dict:  # type: ignore[type-arg]
        async with broker._repo._sf() as session:
            from filo.storage.models import TaskRow
            row = await session.get(TaskRow, task_id)
            if row is None:
                raise HTTPException(status_code=404, detail=f"task {task_id} not found")
            return broker._repo._task_row_to_schema(row).model_dump(mode="json")

    @app.post("/tasks")
    async def post_task(task: Task, ctx: WorkspaceContext = _ctx_dep) -> dict:  # type: ignore[type-arg]
        try:
            Draft202012Validator(task.input_schema).validate(task.input)
        except JsonSchemaError as e:
            raise HTTPException(status_code=400, detail=f"Invalid task input: {e.message}")
        task = task.model_copy(update={"workspace_id": ctx.workspace_id})
        try:
            traj_id = await broker.dispatch_task(task)
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail=str(e))
        return {"trajectory_id": str(traj_id)}

    # ── Workspaces & Channels ─────────────────────────────────────────────────

    @app.post("/workspaces")
    async def create_workspace(body: dict) -> dict:  # type: ignore[type-arg]
        slug = str(body.get("slug", "")).strip()
        name = str(body.get("name", "")).strip()
        if not slug or not name:
            raise HTTPException(status_code=400, detail="slug and name are required")
        existing = await broker._repo.get_workspace_by_slug(slug)
        if existing is not None:
            raise HTTPException(status_code=409, detail=f"workspace '{slug}' already exists")
        ws = Workspace(slug=slug, name=name)
        await broker._repo.create_workspace(ws)
        return ws.model_dump(mode="json")

    @app.get("/workspaces")
    async def list_workspaces() -> list[dict]:  # type: ignore[type-arg]
        workspaces = await broker._repo.list_workspaces()
        return [ws.model_dump(mode="json") for ws in workspaces]

    @app.get("/workspaces/{slug}")
    async def get_workspace(slug: str) -> dict:  # type: ignore[type-arg]
        ws = await broker._repo.get_workspace_by_slug(slug)
        if ws is None:
            raise HTTPException(status_code=404, detail=f"workspace '{slug}' not found")
        return ws.model_dump(mode="json")

    @app.post("/workspaces/{workspace_id}/channels")
    async def create_channel(workspace_id: UUID, body: dict) -> dict:  # type: ignore[type-arg]
        name = str(body.get("name", "")).strip()
        if not name:
            raise HTTPException(status_code=400, detail="name is required")
        ws = await broker._repo.get_workspace(workspace_id)
        if ws is None:
            raise HTTPException(status_code=404, detail=f"workspace {workspace_id} not found")
        existing_channels = await broker._repo.list_channels(workspace_id)
        if any(c.name == name for c in existing_channels):
            raise HTTPException(status_code=409, detail=f"channel '{name}' already exists in this workspace")
        ch = Channel(
            workspace_id=workspace_id,
            name=name,
            description=str(body.get("description", "")),
        )
        await broker._repo.create_channel(ch)
        return ch.model_dump(mode="json")

    @app.get("/workspaces/{workspace_id}/channels")
    async def list_channels(workspace_id: UUID) -> list[dict]:  # type: ignore[type-arg]
        channels = await broker._repo.list_channels(workspace_id)
        return [ch.model_dump(mode="json") for ch in channels]

    @app.get("/workspaces/{workspace_id}/trajectories")
    async def list_workspace_trajectories(workspace_id: UUID, limit: int = 100) -> list[dict]:  # type: ignore[type-arg]
        trajs = await broker._repo.load_trajectories_by_workspace(workspace_id, limit)
        return [t.model_dump(mode="json") for t in trajs]

    @app.get("/workspaces/{workspace_id}/channels/{channel_name}/trajectories")
    async def list_channel_trajectories(workspace_id: UUID, channel_name: str, limit: int = 100) -> list[dict]:  # type: ignore[type-arg]
        channels = await broker._repo.list_channels(workspace_id)
        ch = next((c for c in channels if c.name == channel_name), None)
        if ch is None:
            raise HTTPException(status_code=404, detail=f"channel '{channel_name}' not found")
        trajs = await broker._repo.load_trajectories_by_channel(ch.id, limit)
        return [t.model_dump(mode="json") for t in trajs]

    @app.post("/workspaces/{workspace_id}/api-keys")
    async def create_api_key(request: Request, workspace_id: UUID, body: dict) -> dict:  # type: ignore[type-arg]
        ws = await broker._repo.get_workspace(workspace_id)
        if ws is None:
            raise HTTPException(status_code=404, detail="workspace not found")

        # Bootstrap: allow unauthenticated creation when workspace has no active keys.
        existing_keys = await broker._repo.list_api_keys(workspace_id)
        active_keys = [k for k in existing_keys if not k.revoked]
        is_bootstrap = len(active_keys) == 0

        if not is_bootstrap:
            # Workspace already has keys — require valid owner auth.
            from filo.storage.settings import get_settings
            if not get_settings().FILO_AUTH_DISABLED:
                ctx = await get_workspace_context(request, broker._repo)
                if ctx.workspace_id != workspace_id:
                    raise HTTPException(status_code=403, detail="cannot manage keys for another workspace")
                ctx.require_owner()

        name = str(body.get("name", "default")).strip()
        if not name:
            raise HTTPException(status_code=400, detail="name is required")
        # First key in a workspace is always owner.
        if is_bootstrap:
            role = WorkspaceRole.owner
        else:
            try:
                role = WorkspaceRole(body.get("role", "member"))
            except ValueError:
                raise HTTPException(status_code=400, detail=f"invalid role; must be one of: {[r.value for r in WorkspaceRole]}")
        raw_key, key_prefix = generate_api_key(ws.slug)
        key = ApiKey(
            workspace_id=workspace_id,
            key_hash=hash_api_key(raw_key),
            name=name,
            role=role,
            key_prefix=key_prefix,
        )
        await broker._repo.create_api_key(key)
        result = key.model_dump(mode="json")
        result.pop("key_hash", None)  # never expose hash to clients
        result["raw_key"] = raw_key  # shown only once
        return result

    @app.get("/workspaces/{workspace_id}/api-keys")
    async def list_api_keys(workspace_id: UUID, ctx: WorkspaceContext = _ctx_dep) -> list[dict]:  # type: ignore[type-arg]
        if not ctx.dev_mode and ctx.workspace_id != workspace_id:
            raise HTTPException(status_code=403, detail="cannot list keys for another workspace")
        keys = await broker._repo.list_api_keys(workspace_id)
        result = []
        for k in keys:
            d = k.model_dump(mode="json")
            d.pop("key_hash", None)  # never expose hash to clients
            result.append(d)
        return result

    @app.delete("/workspaces/{workspace_id}/api-keys/{key_id}")
    async def revoke_api_key(workspace_id: UUID, key_id: UUID, ctx: WorkspaceContext = _ctx_dep) -> dict:  # type: ignore[type-arg]
        if not ctx.dev_mode and ctx.workspace_id != workspace_id:
            raise HTTPException(status_code=403, detail="cannot revoke keys for another workspace")
        if not ctx.dev_mode:
            ctx.require_owner()
        # Verify the key belongs to this workspace before revoking.
        target_key = await broker._repo.get_api_key_by_id(key_id)
        if target_key is None or target_key.workspace_id != workspace_id:
            raise HTTPException(status_code=404, detail="key not found")
        await broker._repo.revoke_api_key(key_id)
        return {"status": "revoked"}

    # shortcut: channels for default workspace (used by Studio)
    @app.get("/channels")
    async def list_default_channels() -> list[dict]:  # type: ignore[type-arg]
        if broker._default_workspace_id is None:
            return []
        channels = await broker._repo.list_channels(broker._default_workspace_id)
        return [ch.model_dump(mode="json") for ch in channels]

    @app.post("/channels")
    async def create_default_channel(body: dict) -> dict:  # type: ignore[type-arg]
        if broker._default_workspace_id is None:
            raise HTTPException(status_code=503, detail="default workspace not ready")
        name = str(body.get("name", "")).strip()
        if not name:
            raise HTTPException(status_code=400, detail="name is required")
        existing_channels = await broker._repo.list_channels(broker._default_workspace_id)
        if any(c.name == name for c in existing_channels):
            raise HTTPException(status_code=409, detail=f"channel '{name}' already exists")
        ch = Channel(
            workspace_id=broker._default_workspace_id,
            name=name,
            description=str(body.get("description", "")),
        )
        await broker._repo.create_channel(ch)
        return ch.model_dump(mode="json")

    # ── Event subscriptions & channel events ─────────────────────────────────

    @app.post("/subscriptions")
    async def create_subscription(body: dict) -> dict:  # type: ignore[type-arg]
        agent_id_val = str(body.get("agent_id", "")).strip()
        pattern = str(body.get("pattern", "")).strip()
        if not agent_id_val or not pattern:
            raise HTTPException(status_code=400, detail="agent_id and pattern are required")
        ws_id = UUID(body["workspace_id"]) if body.get("workspace_id") else broker._default_workspace_id
        ch_id = UUID(body["channel_id"]) if body.get("channel_id") else None
        if ws_id is None:
            raise HTTPException(status_code=503, detail="default workspace not ready")
        sub = await broker.subscribe_agent(agent_id_val, ws_id, ch_id, pattern)
        return sub.model_dump(mode="json")

    @app.delete("/subscriptions/{sub_id}")
    async def delete_subscription(sub_id: UUID) -> dict:  # type: ignore[type-arg]
        sub = await broker._repo.get_subscription(sub_id)
        if sub is None:
            raise HTTPException(status_code=404, detail=f"subscription {sub_id} not found")
        await broker.unsubscribe_agent(sub_id)
        return {"sub_id": str(sub_id), "status": "deleted"}

    @app.get("/subscriptions")
    async def list_subscriptions(agent_id: str | None = None) -> list[dict]:  # type: ignore[type-arg]
        subs = await broker._repo.list_subscriptions(agent_id=agent_id)
        return [s.model_dump(mode="json") for s in subs]

    @app.post("/events")
    async def publish_event(body: dict) -> dict:  # type: ignore[type-arg]
        channel_id_val = body.get("channel_id")
        event_name = str(body.get("event_name", "")).strip()
        if not channel_id_val or not event_name:
            raise HTTPException(status_code=400, detail="channel_id and event_name are required")
        ws_id = UUID(body["workspace_id"]) if body.get("workspace_id") else broker._default_workspace_id or UUID(int=0)
        event = ChannelEvent(
            workspace_id=ws_id,
            channel_id=UUID(str(channel_id_val)),
            event_name=event_name,
            payload=body.get("payload", {}),
            source_agent_id=body.get("source_agent_id"),
        )
        await broker.publish_event(event)
        return event.model_dump(mode="json")

    @app.get("/events")
    async def list_events(channel_id: UUID, limit: int = 50) -> list[dict]:  # type: ignore[type-arg]
        events = await broker._repo.list_events(channel_id, limit)
        return [e.model_dump(mode="json") for e in events]

    # ── Trajectories ──────────────────────────────────────────────────────────

    @app.get("/trajectories")
    async def list_trajectories(
        ctx: WorkspaceContext = _ctx_dep,
        limit: int = 100,
        channel_id: UUID | None = None,
        workspace_id: UUID | None = None,
    ) -> list[dict]:  # type: ignore[type-arg]
        if channel_id is not None:
            trajs = await broker._repo.load_trajectories_by_channel(channel_id, limit)
        elif ctx.dev_mode and workspace_id is None:
            trajs = await broker._repo.load_all_trajectories(limit)
        else:
            ws_id = workspace_id or ctx.workspace_id
            trajs = await broker._repo.load_trajectories_by_workspace(ws_id, limit)
        return [t.model_dump(mode="json") for t in trajs]

    @app.get("/trajectories/{traj_id}")
    async def get_trajectory(traj_id: UUID) -> dict:  # type: ignore[type-arg]
        try:
            return await broker._repo.get_trajectory_with_steps(traj_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"trajectory {traj_id} not found")

    @app.get("/trajectories/{traj_id}/children")
    async def get_trajectory_children(traj_id: UUID) -> list[dict]:  # type: ignore[type-arg]
        try:
            await broker._repo.load_trajectory(traj_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"trajectory {traj_id} not found")
        children = await broker._repo.load_children(traj_id)
        return [
            A2ATaskResponse(
                trajectory_id=c.id,
                status=c.status,
                created_at=c.created_at,
                completed_at=c.completed_at,
            ).model_dump(mode="json")
            for c in children
        ]

    @app.post("/delegate")
    async def delegate_task(body: dict) -> dict:  # type: ignore[type-arg]
        raw_task = body.get("task")
        raw_parent = body.get("parent_trajectory_id")
        if not raw_task or not raw_parent:
            raise HTTPException(status_code=400, detail="task and parent_trajectory_id are required")
        try:
            task = Task.model_validate(raw_task)
            parent_id = UUID(str(raw_parent))
        except Exception as e:
            raise HTTPException(status_code=422, detail=str(e))
        try:
            await broker._repo.load_trajectory(parent_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"parent trajectory {parent_id} not found")
        try:
            child_traj_id = await broker.delegate_task(task, parent_id)
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail=str(e))
        return {"trajectory_id": str(child_traj_id)}

    @app.get("/agents")
    async def list_agents(ctx: WorkspaceContext = _ctx_dep) -> list[dict]:  # type: ignore[type-arg]
        if ctx.dev_mode:
            agents = await broker._repo.load_all_agents()
        else:
            agents = await broker._repo.load_agents_by_workspace(ctx.workspace_id)
        return [a.model_dump(mode="json") for a in agents]

    @app.get("/presence")
    async def list_presence() -> list[dict]:  # type: ignore[type-arg]
        return [p.model_dump(mode="json") for p in broker._presence.values()]

    @app.get("/agents/{agent_id}/presence")
    async def get_agent_presence(agent_id: str) -> dict:  # type: ignore[type-arg]
        p = broker._presence.get(agent_id)
        if p is None:
            raise HTTPException(status_code=404, detail=f"no presence for agent '{agent_id}'")
        return p.model_dump(mode="json")

    @app.post("/agents/{target_agent_id}/dm")
    async def direct_message(target_agent_id: str, body: dict) -> dict:  # type: ignore[type-arg]
        text = body.get("text", "")
        from_agent_id = body.get("from_agent_id", "user")
        ws_id_str = body.get("workspace_id")
        workspace_id = UUID(ws_id_str) if ws_id_str else broker._default_workspace_id
        task = Task(
            name="dm",
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            assigned_agent_id=target_agent_id,
            input={"message": text, "from_agent_id": from_agent_id},
            workspace_id=workspace_id,
        )
        try:
            traj_id = await broker.dispatch_task(task)
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail=str(e))
        return {"trajectory_id": str(traj_id)}

    @app.get("/.well-known/agent.json")
    async def well_known_agent_json() -> dict:  # type: ignore[type-arg]
        return AgentCard(
            name="Filo Broker",
            version="1.0",
            url="http://localhost:8700",
            description="Trajectory-native multi-agent framework broker",
            capabilities={"streaming": True, "push_notifications": True, "state_transition_history": True},
            skills=[
                A2ASkill(id="route", name="Task Routing", description="Route tasks to agents", tags=["routing"]),
            ],
            authentication={"schemes": ["none"]},
        ).model_dump(mode="json")

    @app.post("/replay")
    async def replay_trajectory(body: dict) -> dict:  # type: ignore[type-arg]
        from filo.trajectory.replay import LiveToolExecutor, ReplayConfig, ReplayEngine

        engine = ReplayEngine(broker._repo, LiveToolExecutor())
        cfg = ReplayConfig(
            divergence_step_id=(
                UUID(body["divergence_step_id"])
                if body.get("divergence_step_id")
                else None
            ),
            override_input=body.get("override_input"),
        )
        try:
            new_traj_id = await engine.replay(UUID(body["trajectory_id"]), cfg)
        except KeyError:
            raise HTTPException(status_code=404, detail="trajectory not found")
        return {"new_trajectory_id": str(new_traj_id)}

    @app.get("/export")
    async def export_trajectories(
        format: str = "sft-jsonl", filter: str = ""
    ) -> StreamingResponse:
        import tempfile, os
        from filo.trajectory.exporters import (
            FilterExpr,
            to_dpo_pairs,
            to_hf_arrow,
            to_openai_sft_jsonl,
            to_trajectory_transformer,
        )

        trajs = await broker._repo.load_all_trajectories(limit=10000)
        traj_with_steps = []
        for t in trajs:
            steps = await broker._repo.load_steps(t.id)
            if not filter or FilterExpr.parse(filter).matches(t, steps):
                traj_with_steps.append((t, steps))

        if format == "sft-jsonl":
            lines = list(to_openai_sft_jsonl(traj_with_steps))
            content = "\n".join(lines).encode()
            return StreamingResponse(
                iter([content]),
                media_type="application/x-ndjson",
                headers={"Content-Disposition": "attachment; filename=train.jsonl"},
            )
        elif format == "dpo":
            pairs = list(to_dpo_pairs(traj_with_steps))
            content = "\n".join(json.dumps(p) for p in pairs).encode()
            return StreamingResponse(
                iter([content]),
                media_type="application/x-ndjson",
                headers={"Content-Disposition": "attachment; filename=dpo.jsonl"},
            )
        elif format == "arrow":
            tmp = tempfile.NamedTemporaryFile(suffix=".parquet", delete=False)
            tmp.close()
            try:
                to_hf_arrow(traj_with_steps, Path(tmp.name))
                data = Path(tmp.name).read_bytes()
            finally:
                os.unlink(tmp.name)
            return StreamingResponse(
                iter([data]),
                media_type="application/octet-stream",
                headers={"Content-Disposition": "attachment; filename=trajectories.parquet"},
            )
        elif format == "trajectory-transformer":
            lines = list(to_trajectory_transformer(traj_with_steps))
            content = "\n".join(json.dumps(l) for l in lines).encode()
            return StreamingResponse(
                iter([content]),
                media_type="application/x-ndjson",
                headers={"Content-Disposition": "attachment; filename=trajectory_transformer.jsonl"},
            )
        else:
            raise HTTPException(status_code=400, detail=f"Unknown format: {format}")

    # ── Memory store ─────────────────────────────────────────────────────────

    @app.post("/memory")
    async def set_memory(
        body: dict,  # type: ignore[type-arg]
        ctx: WorkspaceContext = _ctx_dep,
    ) -> dict:  # type: ignore[type-arg]
        from filo.core.schemas import MemoryEntry
        if not body.get("key"):
            raise HTTPException(status_code=400, detail="key is required")
        entry = MemoryEntry(
            workspace_id=ctx.workspace_id,
            key=body["key"],
            value=body.get("value", {}),
            agent_id=body.get("agent_id"),
            tags=body.get("tags", []),
        )
        saved = await broker._repo.set_memory(entry)
        return saved.model_dump(mode="json")

    @app.get("/memory")
    async def list_memory(
        tags: str = "",
        agent_id: str = "",
        ctx: WorkspaceContext = _ctx_dep,
    ) -> list[dict]:  # type: ignore[type-arg]
        tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else None
        entries = await broker._repo.list_memory(
            workspace_id=ctx.workspace_id,
            tags=tag_list,
            agent_id=agent_id or None,
        )
        return [e.model_dump(mode="json") for e in entries]

    @app.get("/memory/{key:path}")
    async def get_memory(key: str, ctx: WorkspaceContext = _ctx_dep) -> dict:  # type: ignore[type-arg]
        entry = await broker._repo.get_memory(ctx.workspace_id, key)
        if entry is None:
            raise HTTPException(status_code=404, detail="memory key not found")
        return entry.model_dump(mode="json")

    @app.delete("/memory/{key:path}")
    async def delete_memory(key: str, ctx: WorkspaceContext = _ctx_dep) -> dict:  # type: ignore[type-arg]
        deleted = await broker._repo.delete_memory(ctx.workspace_id, key)
        if not deleted:
            raise HTTPException(status_code=404, detail="memory key not found")
        return {"status": "deleted", "key": key}

    # ── Registry ─────────────────────────────────────────────────────────────

    @app.get("/registry")
    async def list_registry(
        tags: str = "",
        adapter_type: str = "",
    ) -> list[dict]:  # type: ignore[type-arg]
        tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else None
        entries = await broker._repo.list_registry_entries(
            tags=tag_list,
            adapter_type=adapter_type or None,
        )
        return [e.model_dump(mode="json") for e in entries]

    @app.get("/registry/{entry_id}")
    async def get_registry_entry(entry_id: str) -> dict:  # type: ignore[type-arg]
        entry = await broker._repo.get_registry_entry(entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail=f"registry entry '{entry_id}' not found")
        return entry.model_dump(mode="json")

    @app.post("/registry")
    async def publish_registry_entry(body: dict) -> dict:  # type: ignore[type-arg]
        try:
            entry = RegistryEntry.model_validate(body)
        except Exception as e:
            raise HTTPException(status_code=422, detail=str(e))
        await broker._repo.upsert_registry_entry(entry)
        return entry.model_dump(mode="json")

    @app.put("/registry/{entry_id}")
    async def update_registry_entry(entry_id: str, body: dict) -> dict:  # type: ignore[type-arg]
        existing = await broker._repo.get_registry_entry(entry_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"registry entry '{entry_id}' not found")
        body["id"] = entry_id
        try:
            entry = RegistryEntry.model_validate(body)
        except Exception as e:
            raise HTTPException(status_code=422, detail=str(e))
        await broker._repo.upsert_registry_entry(entry)
        return entry.model_dump(mode="json")

    @app.post("/a2a/register")
    async def register_a2a(body: dict) -> dict:  # type: ignore[type-arg]
        url = body.get("url", "").strip()
        if not url:
            raise HTTPException(status_code=422, detail="url is required")
        try:
            agent_id = await broker.register_a2a_by_url(url)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to register A2A agent: {exc}")
        return {"agent_id": agent_id, "status": "registered"}

    @app.get("/a2a/agents")
    async def list_a2a_agents() -> list[dict]:  # type: ignore[type-arg]
        return [a.model_dump(mode="json") for a in broker._a2a_agents.values()]

    @app.get("/a2a/tasks")
    async def list_a2a_tasks(limit: int = 100) -> list[dict]:  # type: ignore[type-arg]
        trajs = await broker._repo.load_all_trajectories(limit=limit)
        return [
            A2ATaskResponse(
                trajectory_id=t.id,
                status=t.status,
                created_at=t.created_at,
                completed_at=t.completed_at,
            ).model_dump(mode="json")
            for t in trajs
        ]

    @app.get("/a2a/tasks/{trajectory_id}")
    async def get_a2a_task(trajectory_id: UUID) -> dict:  # type: ignore[type-arg]
        try:
            traj = await broker._repo.load_trajectory(trajectory_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"trajectory {trajectory_id} not found")
        return A2ATaskResponse(
            trajectory_id=traj.id,
            status=traj.status,
            created_at=traj.created_at,
            completed_at=traj.completed_at,
        ).model_dump(mode="json")

    @app.post("/a2a/tasks/{trajectory_id}/push-notification")
    async def register_push_notification(trajectory_id: UUID, body: dict) -> dict:  # type: ignore[type-arg]
        try:
            await broker._repo.load_trajectory(trajectory_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"trajectory {trajectory_id} not found")
        cfg = A2APushConfig(url=body["url"], token=body.get("token"))
        broker._push_configs[trajectory_id] = cfg
        return {"trajectory_id": str(trajectory_id), "url": cfg.url}

    @app.get("/a2a/tasks/{trajectory_id}/push-notification")
    async def get_push_notification(trajectory_id: UUID) -> dict:  # type: ignore[type-arg]
        cfg = broker._push_configs.get(trajectory_id)
        if cfg is None:
            raise HTTPException(status_code=404, detail="no push notification configured")
        return {"trajectory_id": str(trajectory_id), "url": cfg.url}

    @app.delete("/a2a/tasks/{trajectory_id}/push-notification")
    async def delete_push_notification(trajectory_id: UUID) -> dict:  # type: ignore[type-arg]
        removed = broker._push_configs.pop(trajectory_id, None)
        if removed is None:
            raise HTTPException(status_code=404, detail="no push notification configured")
        return {"status": "deleted"}

    @app.post("/a2a/tasks/{trajectory_id}/cancel")
    async def cancel_a2a_task(trajectory_id: UUID) -> dict:  # type: ignore[type-arg]
        try:
            await broker._repo.load_trajectory(trajectory_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"trajectory {trajectory_id} not found")
        cancelled = await broker._repo.cancel_trajectory(trajectory_id)
        if not cancelled:
            raise HTTPException(status_code=409, detail="trajectory is not running")
        broker._push_sse(trajectory_id, {"type": "task.status", "state": A2ATaskState.CANCELLED})
        broker._push_sse(trajectory_id, None)
        return {"trajectory_id": str(trajectory_id), "status": "cancelled"}

    if mcp_http_app is not None:
        app.mount("/mcp", mcp_http_app)

    @app.get("/a2a/tasks/{trajectory_id}/subscribe")
    async def subscribe_task(trajectory_id: UUID) -> StreamingResponse:
        try:
            await broker._repo.load_trajectory(trajectory_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"trajectory {trajectory_id} not found")

        async def event_stream():
            q = broker._sse_subscribe(trajectory_id)
            try:
                while True:
                    event = await q.get()
                    if event is None:
                        break
                    yield f"data: {json.dumps(event)}\n\n"
            finally:
                broker._sse_unsubscribe(trajectory_id, q)

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    return app
