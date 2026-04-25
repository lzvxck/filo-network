from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import structlog
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from jsonschema import Draft202012Validator
from jsonschema import ValidationError as JsonSchemaError

from filo.core.schemas import AdapterType, Agent, AgentCard, AgentStep, Network, Task, Trajectory, TrajectoryStatus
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

    async def register_agent(self, agent: Agent, ws: WebSocket) -> None:
        self._connections[agent.id] = ws
        self._agents[agent.id] = agent
        self._network.agents.append(agent)
        self._last_seen[agent.id] = time.monotonic()
        await self._repo.upsert_agent(agent)
        log.info("agent.registered", agent_id=agent.id, adapter=agent.adapter_type)

    async def deregister_agent(self, agent_id: str) -> None:
        self._connections.pop(agent_id, None)
        self._agents.pop(agent_id, None)
        self._last_seen.pop(agent_id, None)
        self._network.agents = [a for a in self._network.agents if a.id != agent_id]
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

    async def dispatch_task(self, task: Task) -> UUID:
        await self._repo.create_task(task)
        traj = Trajectory(network_id=self._network.id, task_id=task.id)
        await self._repo.create_trajectory(traj)

        agent_id = self._select_agent(task)
        self._traj_to_agent[traj.id] = agent_id
        self._active_counts[agent_id] = self._active_counts.get(agent_id, 0) + 1

        await self._send_task(agent_id, task, traj.id)
        return traj.id

    def _select_agent(self, task: Task) -> str:
        if task.assigned_agent_id is not None:
            if task.assigned_agent_id not in self._connections and task.assigned_agent_id not in self._a2a_clients:
                raise RuntimeError(f"agent '{task.assigned_agent_id}' not connected")
            return task.assigned_agent_id

        required = set(task.required_capabilities)
        reachable = {
            aid for aid in self._agents
            if aid in self._connections or aid in self._a2a_clients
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
            status = TrajectoryStatus.COMPLETED if state == "completed" else TrajectoryStatus.FAILED
        except Exception as exc:
            log.error("a2a.dispatch.error", agent_id=agent_id, error=str(exc))
            status = TrajectoryStatus.FAILED

        await self.complete_trajectory(traj_id, status)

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


def build_app(broker: Broker) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):  # type: ignore[type-arg]
        log.info("broker.start")
        broker._heartbeat_task = asyncio.create_task(broker._heartbeat_loop())
        yield
        log.info("broker.stop")
        if broker._heartbeat_task:
            broker._heartbeat_task.cancel()
            await asyncio.gather(broker._heartbeat_task, return_exceptions=True)
        await broker.shutdown()

    app = FastAPI(title="Filo Broker", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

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

    @app.post("/tasks")
    async def post_task(task: Task) -> dict:  # type: ignore[type-arg]
        try:
            Draft202012Validator(task.input_schema).validate(task.input)
        except JsonSchemaError as e:
            raise HTTPException(status_code=400, detail=f"Invalid task input: {e.message}")
        try:
            traj_id = await broker.dispatch_task(task)
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail=str(e))
        return {"trajectory_id": str(traj_id)}

    @app.get("/trajectories")
    async def list_trajectories(limit: int = 100) -> list[dict]:  # type: ignore[type-arg]
        trajs = await broker._repo.load_all_trajectories(limit=limit)
        return [t.model_dump(mode="json") for t in trajs]

    @app.get("/trajectories/{traj_id}")
    async def get_trajectory(traj_id: UUID) -> dict:  # type: ignore[type-arg]
        try:
            return await broker._repo.get_trajectory_with_steps(traj_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"trajectory {traj_id} not found")

    @app.get("/agents")
    async def list_agents() -> list[dict]:  # type: ignore[type-arg]
        agents = await broker._repo.load_all_agents()
        return [a.model_dump(mode="json") for a in agents]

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
        new_traj_id = await engine.replay(UUID(body["trajectory_id"]), cfg)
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

    return app
