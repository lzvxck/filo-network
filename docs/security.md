# Security & Multi-Tenancy

## Auth modes

Filo ships in **dev mode** by default (`FILO_AUTH_DISABLED=true`). No API key is needed — all requests are accepted and scoped to the `default` workspace. This matches the pattern used by Jupyter, Ollama, and ComfyUI: zero configuration for local use.

To enable auth, set `FILO_AUTH_DISABLED=false` in `.env`. All endpoints (except `/health`, `/.well-known/agent.json`, `GET /workspaces`, `POST /workspaces`) require a valid API key.

## Workspaces

A workspace is a tenant boundary. Every resource (trajectory, task, agent, channel, event) belongs to exactly one workspace and is invisible to other workspaces.

```bash
# create a workspace
curl -X POST http://localhost:8700/workspaces \
  -H "Content-Type: application/json" \
  -d '{"slug": "myteam", "name": "My Team"}'
# → {"id": "...", "slug": "myteam", "name": "My Team", "created_at": "..."}

# list workspaces
curl http://localhost:8700/workspaces

# get by slug
curl http://localhost:8700/workspaces/myteam
```

## API keys

Keys are one-way hashed (SHA-256) before storage. The raw key is shown exactly once at creation time.

**Bootstrap** — create the first key with no auth (safe because zero active keys exist):

```bash
WS_ID="<workspace-id>"

curl -X POST http://localhost:8700/workspaces/$WS_ID/api-keys \
  -H "Content-Type: application/json" \
  -d '{"name": "prod", "role": "owner"}'
# → {"id":"...","raw_key":"filo_sk_myteam_abc123...","key_prefix":"filo_sk_","name":"prod","role":"owner",...}
```

Save `raw_key` — it will not be shown again.

**Subsequent keys** require a valid owner key:

```bash
curl -X POST http://localhost:8700/workspaces/$WS_ID/api-keys \
  -H "X-API-Key: filo_sk_myteam_abc123..." \
  -H "Content-Type: application/json" \
  -d '{"name": "ci", "role": "member"}'
```

**List keys** (hash never returned):

```bash
curl -H "X-API-Key: filo_sk_..." http://localhost:8700/workspaces/$WS_ID/api-keys
# → [{"id":"...","key_prefix":"filo_sk_","name":"prod","role":"owner","last_used_at":"...","revoked":false}]
```

**Revoke a key** (owner only):

```bash
curl -X DELETE -H "X-API-Key: filo_sk_..." \
  http://localhost:8700/workspaces/$WS_ID/api-keys/<key-id>
# → {"status": "revoked"}
```

## Authenticating requests

Send the key via either header — the broker accepts both:

```bash
# X-API-Key header (preferred)
curl -H "X-API-Key: filo_sk_..." http://localhost:8700/trajectories

# Authorization: Bearer (standard)
curl -H "Authorization: Bearer filo_sk_..." http://localhost:8700/trajectories

# query param (for WebSocket / legacy clients)
ws://localhost:8700/ws/agent/my-agent?api_key=filo_sk_...
```

## RBAC

| Action | Owner | Member |
|---|---|---|
| Create API key | ✓ | ✗ |
| Revoke API key | ✓ | ✗ |
| Dispatch tasks | ✓ | ✓ |
| Read trajectories | ✓ | ✓ |
| Publish events | ✓ | ✓ |

Attempting an owner-only action with a member key returns `403 Forbidden`.

## Rate limiting

The broker enforces a sliding-window rate limit per API key (default: 120 requests/minute). Exceeding the limit returns `429 Too Many Requests` with a `Retry-After: 60` header.

The `/health` endpoint is always exempt from rate limiting.

## Key format

```
filo_sk_<workspace-slug>_<32-hex-chars>
```

The first 8 characters (`filo_sk_`) are safe to display in UIs and logs (the `key_prefix` field). The full key is the secret.

## Threat model

| Threat | Mitigation |
|---|---|
| Cross-tenant data leak | All queries scoped by `workspace_id` from the verified API key |
| Unauthenticated access | Every endpoint checks key hash before business logic |
| Privilege escalation | `require_owner()` check on management endpoints |
| Resource exhaustion | Per-key sliding window rate limiter |
| Key compromise | Revoke and reissue; `last_used_at` visible for auditing |

Out of scope: DID/federated identity, E2E payload encryption, container isolation.

## Studio — Settings page

`http://localhost:3000/settings`

In dev mode: shows an "Auth disabled" banner — no key management needed.

In auth mode: lists active keys (prefix + name + role + last used), create form, revoke buttons. The current API key is read from and saved to localStorage.
