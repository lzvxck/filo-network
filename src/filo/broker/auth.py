"""API key authentication and workspace context for the broker."""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, Request

from filo.core.schemas import Workspace, WorkspaceRole
from filo.storage.repo import Repository


def _sha256(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def generate_api_key(workspace_slug: str) -> tuple[str, str]:
    """Return (raw_key, key_prefix). Prefix is the first 8 chars (safe to display)."""
    raw = f"filo_sk_{workspace_slug}_{secrets.token_hex(16)}"
    return raw, raw[:8]


def hash_api_key(raw_key: str) -> str:
    return _sha256(raw_key)


def extract_api_key(request: Request) -> str | None:
    """Extract raw API key from Authorization header, X-API-Key header, or query param."""
    xkey = request.headers.get("X-API-Key", "").strip()
    if xkey:
        return xkey
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return request.query_params.get("api_key")


@dataclass
class WorkspaceContext:
    workspace: Workspace
    role: WorkspaceRole
    dev_mode: bool = False  # True when FILO_AUTH_DISABLED=true — skip workspace scoping

    @property
    def workspace_id(self) -> UUID:
        return self.workspace.id

    def require_owner(self) -> None:
        if self.role != WorkspaceRole.owner:
            raise HTTPException(status_code=403, detail="owner role required")


async def get_workspace_context(request: Request, repo: Repository) -> WorkspaceContext:
    """
    Resolve the WorkspaceContext for an incoming request.
    When FILO_AUTH_DISABLED=true (default in dev/test), injects a permissive owner
    context for the default workspace — no key required.
    """
    from filo.storage.settings import get_settings
    if get_settings().FILO_AUTH_DISABLED:
        ws = await repo.get_workspace_by_slug("default")
        if ws is None:
            ws = Workspace(slug="default", name="Default")
            try:
                await repo.create_workspace(ws)
            except Exception:
                # Another concurrent request already created it; fetch the real one.
                ws = await repo.get_workspace_by_slug("default") or ws
        return WorkspaceContext(workspace=ws, role=WorkspaceRole.owner, dev_mode=True)

    raw_key = extract_api_key(request)
    if raw_key is None:
        raise HTTPException(status_code=401, detail="API key required")

    key_hash = hash_api_key(raw_key)
    api_key = await repo.get_api_key_by_hash(key_hash)
    if api_key is None or api_key.revoked:
        raise HTTPException(status_code=401, detail="Invalid or revoked API key")

    ws = await repo.get_workspace(api_key.workspace_id)
    if ws is None:
        raise HTTPException(status_code=401, detail="Workspace not found")

    await repo.touch_api_key(key_hash)
    return WorkspaceContext(workspace=ws, role=WorkspaceRole(api_key.role))


# Keep backward-compat alias used by existing tests
async def get_workspace_from_key(raw_key: str, repo: Repository) -> Workspace:
    """Validate a raw API key and return its workspace. Raises 401 if invalid."""
    key_hash = hash_api_key(raw_key)
    key = await repo.get_api_key_by_hash(key_hash)
    if key is None or key.revoked:
        raise HTTPException(status_code=401, detail="Invalid or revoked API key")
    ws = await repo.get_workspace(key.workspace_id)
    if ws is None:
        raise HTTPException(status_code=401, detail="Workspace not found")
    await repo.touch_api_key(key_hash)
    return ws
