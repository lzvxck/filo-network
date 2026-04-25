from __future__ import annotations

import asyncio
import os
from pathlib import Path
from uuid import UUID

import typer
from dotenv import load_dotenv

load_dotenv()

from filo.storage.settings import get_settings

app = typer.Typer(name="filo", help="Filo — trajectory-native multi-agent framework")


def _make_repo():  # type: ignore[return]
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from filo.storage.repo import Repository

    engine = create_async_engine(get_settings().DATABASE_URL)
    return Repository(async_sessionmaker(engine, expire_on_commit=False))


@app.command()
def broker(
    host: str = typer.Option("0.0.0.0", "--host"),
    port: int = typer.Option(8700, "--port"),
    db_url: str = typer.Option("", "--db-url"),
    reload: bool = typer.Option(False, "--reload"),
) -> None:
    """Start the Filo broker."""
    import uvicorn
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from filo.broker.server import Broker, build_app
    from filo.evaluator.judge import register_builtin_evaluator
    from filo.storage.models import Base
    from filo.storage.repo import Repository
    from filo.trajectory.capture import CaptureMiddleware

    url = db_url or get_settings().DATABASE_URL

    async def _setup_and_run() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        repo = Repository(session_factory)
        capture = CaptureMiddleware(repo)
        brkr = Broker(repo, capture)
        register_builtin_evaluator(brkr, model=get_settings().LITELLM_MODEL)
        fastapi_app = build_app(brkr)
        config = uvicorn.Config(fastapi_app, host=host, port=port, reload=reload)
        server = uvicorn.Server(config)
        await server.serve()

    asyncio.run(_setup_and_run())


@app.command()
def inspect(
    trajectory_id: str = typer.Argument(...),
    show_graph: bool = typer.Option(False, "--graph"),
    show_cp: bool = typer.Option(False, "--critical-path"),
) -> None:
    """Inspect a trajectory: steps, optional graph, optional critical path."""
    from filo.trajectory.graph import build_dag, critical_path

    async def _run() -> None:
        repo = _make_repo()
        try:
            steps = await repo.load_steps(UUID(trajectory_id))
        except KeyError:
            typer.echo(f"Trajectory {trajectory_id} not found", err=True)
            raise typer.Exit(1)

        dag = build_dag(steps)
        typer.echo(f"\nTrajectory: {trajectory_id} ({len(steps)} steps)\n")
        for s in steps:
            depth = sum(1 for _ in dag.predecessors(s.id))
            indent = "  " * depth
            typer.echo(
                f"{indent}[{s.step_type.value}] {str(s.id)[:8]}... "
                f"agent={s.agent_id} cost=${s.cost_usd:.4f} latency={s.latency_ms}ms"
            )

        if show_cp:
            cp = critical_path(dag)
            typer.echo(
                f"\nCritical path: {len(cp.steps)} steps, "
                f"${cp.total_cost_usd:.4f}, {cp.total_latency_ms}ms"
            )

    asyncio.run(_run())


@app.command()
def replay(
    trajectory_id: str = typer.Argument(...),
    divergence_step: str = typer.Option("", "--divergence-step"),
    override_arg: list[str] = typer.Option([], "--override-arg", help="key=value pairs"),
) -> None:
    """Replay a trajectory from a divergence point."""
    from filo.trajectory.replay import LiveToolExecutor, ReplayConfig, ReplayEngine

    override_input: dict[str, str] = {}
    for kv in override_arg:
        k, _, v = kv.partition("=")
        override_input[k] = v

    async def _run() -> None:
        repo = _make_repo()
        engine_replay = ReplayEngine(repo, LiveToolExecutor())
        cfg = ReplayConfig(
            divergence_step_id=UUID(divergence_step) if divergence_step else None,
            override_input=override_input if override_input else None,
        )
        new_id = await engine_replay.replay(UUID(trajectory_id), cfg)
        typer.echo(f"New trajectory: {new_id}")

    asyncio.run(_run())


@app.command()
def export(
    format: str = typer.Option("sft-jsonl", "--format"),
    filter: str = typer.Option("", "--filter"),
    out: Path = typer.Option(Path("export.jsonl"), "--out"),
) -> None:
    """Export trajectories as training data."""
    import json as _json

    from filo.trajectory.exporters import (
        FilterExpr,
        to_dpo_pairs,
        to_hf_arrow,
        to_openai_sft_jsonl,
        to_trajectory_transformer,
    )

    async def _run() -> None:
        repo = _make_repo()
        trajs = await repo.load_all_trajectories(limit=100000)
        traj_with_steps = []
        for t in trajs:
            steps = await repo.load_steps(t.id)
            if not filter or FilterExpr.parse(filter).matches(t, steps):
                traj_with_steps.append((t, steps))

        typer.echo(f"Exporting {len(traj_with_steps)} trajectories as {format} → {out}")

        if format == "sft-jsonl":
            lines = list(to_openai_sft_jsonl(traj_with_steps))
            out.write_text("\n".join(lines))
        elif format == "dpo":
            pairs = list(to_dpo_pairs(traj_with_steps))
            out.write_text("\n".join(_json.dumps(p) for p in pairs))
        elif format == "arrow":
            to_hf_arrow(traj_with_steps, out)
        elif format == "trajectory-transformer":
            lines_tt = list(to_trajectory_transformer(traj_with_steps))
            out.write_text("\n".join(_json.dumps(ln) for ln in lines_tt))
        else:
            typer.echo(f"Unknown format: {format}", err=True)
            raise typer.Exit(1)

        typer.echo(f"Done. {out} ({out.stat().st_size} bytes)")

    asyncio.run(_run())
