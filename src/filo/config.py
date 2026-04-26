"""~/.filo/config.toml reader/writer."""
from __future__ import annotations

from pathlib import Path
from typing import Any


_CONFIG_DIR = Path.home() / ".filo"
_CONFIG_FILE = _CONFIG_DIR / "config.toml"


def _load_raw() -> dict[str, Any]:
    if not _CONFIG_FILE.exists():
        return {}
    try:
        import tomllib
        return tomllib.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
    except ModuleNotFoundError:
        import tomli  # type: ignore[import]
        return tomli.loads(_CONFIG_FILE.read_text(encoding="utf-8"))


def _save_raw(data: dict[str, Any]) -> None:
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    import tomli_w  # type: ignore[import]
    content = tomli_w.dumps(data)
    if isinstance(content, bytes):
        _CONFIG_FILE.write_bytes(content)
    else:
        _CONFIG_FILE.write_text(content, encoding="utf-8")


def get_current_workspace() -> str | None:
    return _load_raw().get("current", {}).get("workspace")


def get_broker_url() -> str:
    return _load_raw().get("current", {}).get("broker_url", "ws://localhost:8700")


def get_api_key(workspace_slug: str) -> str | None:
    return _load_raw().get("workspaces", {}).get(workspace_slug, {}).get("api_key")


def set_current_workspace(slug: str, broker_url: str = "ws://localhost:8700") -> None:
    data = _load_raw()
    data.setdefault("current", {})["workspace"] = slug
    data["current"]["broker_url"] = broker_url
    _save_raw(data)


def save_workspace_key(slug: str, api_key: str, broker_url: str = "ws://localhost:8700") -> None:
    data = _load_raw()
    data.setdefault("workspaces", {}).setdefault(slug, {})
    data["workspaces"][slug]["api_key"] = api_key
    data["workspaces"][slug]["broker_url"] = broker_url
    _save_raw(data)


def list_workspaces_config() -> list[str]:
    return list(_load_raw().get("workspaces", {}).keys())
