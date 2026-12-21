# CRP/1 ? Cazzo Remote Protocol (v1)

Status: **implemented (minimal/usable)** in this repository. This document describes the behavior currently implemented by the server and CLI.

## Goals
- Sync Cazzo repositories between CLI and server over HTTP.
- Reuse existing Cazzo object model (SHA-256 content-addressed objects).
- Enforce server-side authentication/permissions.
- Keep repository storage native (`.cazzo/`).

## Transport
- HTTP/1.1 (JSON endpoints + raw object bytes for download).
- Auth: `Authorization: Bearer <token>` (same token model as server auth).
- Protocol identifier: `crp/1` (returned in capabilities/responses).

## Capabilities
### `GET /api/v1/crp/capabilities`
Returns protocol/version/capabilities.
- Auth: none required
- Response includes `protocol: "crp/1"`, hash algorithm, supported transfer modes.

## Repository resolution
### `POST /api/v1/crp/repos/resolve`
Body: `{ "owner": "...", "name": "...", "repo_id"?: "..." }`
- Auth: optional (public repos may resolve for anonymous if visible)
- Returns repository metadata (same visibility rules as normal repo API; private hidden as not found)

## Refs
### `GET /api/v1/crp/repos/{id}/refs`
- Auth: read permission required
- Returns `head`, `branches`, `tags` from hosted native repo storage.

## Fetch negotiation
### `POST /api/v1/crp/repos/{id}/fetch/plan`
Body: `{ "have": { "blobs": [...], "trees": [...], "snapshots": [...] } }`
- Auth: read permission required
- Server returns refs and `want` object IDs per kind (objects server has but client does not report in `have`).
- Current implementation is a simple full-ID plan (not delta/pack negotiation).

## Object download
### `GET /api/v1/crp/repos/{id}/objects/{oid}?kind=blobs|trees|snapshots`
- Auth: read permission required
- Response: raw bytes (`application/octet-stream`)
- Headers: `X-Cazzo-Protocol`, `X-Cazzo-Object-Id`, `X-Cazzo-Object-Kind`
- Client verifies SHA-256 after download.

## Push objects
### `POST /api/v1/crp/repos/{id}/push/objects`
Body: `{ "kind": "blobs|trees|snapshots", "id": "<sha256>", "data_base64": "..." }`
- Auth: write permission required
- Server validates hash (`sha256(data) == id`) before storing.
- Existing objects are accepted as idempotent (no rewrite needed).

## Push refs (atomic)
### `POST /api/v1/crp/repos/{id}/push/refs`
Body: `{ "updates": [{ "branch": "main", "old": "<snap|null>", "new": "<snap|null>" }] }`
- Auth: write permission required
- Server checks target snapshot exists before publishing.
- Compare-and-swap: update succeeds only if current ref matches `old`; otherwise returns conflict.
- On success, server updates branch ref (and HEAD if HEAD points to that branch).

## CLI commands (current)
- `cazzo login <server> [--username ...] [--password ...]`
- `cazzo logout <server>`
- `cazzo whoami <server>`
- `cazzo remote add <name> <url>`
- `cazzo remote remove <name>`
- `cazzo remote rename <old> <new>`
- `cazzo remote list`
- `cazzo remote show <name>`
- `cazzo remote set-url <name> <url>`
- `cazzo clone <url> [path]`
- `cazzo fetch <remote> [branch]`
- `cazzo push <remote> [branch]`
- `cazzo pull <remote> [branch]` (safe fast-forward only)

## Security / consistency notes
- SHA-256 object IDs are verified on server upload and client download.
- Private repos are hidden/denied to unauthorized users.
- Ref updates are atomic compare-and-swap (stale old ref is rejected).
- No Git protocol/objects are used.

## Known limitations
- No streaming/chunked/resumable transfer yet (objects sent as JSON+base64 for push).
- No pack/delta negotiation; plan is by object ID lists.
- `pull` is fast-forward only (no automatic merge for divergent histories).
- CRP E2E automated test covers the happy path; more conflict/permission/network-interruption tests are still needed.


## Extensões compatíveis (implementadas)

### Batch de objetos (opcional, compatível)
- `POST /api/v1/crp/repos/{id}/push/objects/batch`
  - Body: `{ "objects": [{"kind":"blobs|trees|snapshots","id":"...","data_base64":"..."}, ...] }`
  - Resposta: `{ ok, protocol:"crp/1", stored, skipped, results:[...] }`
- `POST /api/v1/crp/repos/{id}/fetch/objects`
  - Body: `{ "objects": [{"kind":"...","id":"..."}, ...] }`
  - Resposta: `{ ok, protocol:"crp/1", objects:[{kind,id,data_base64}, ...], count, total_bytes }`

Clientes novos tentam batch e fazem fallback automático para os endpoints por-objeto (`404/405/501`) para compatibilidade com servidores antigos.

### Refs de tag em push
- `POST /api/v1/crp/repos/{id}/push/refs` aceita updates com `kind:"tag"` (ou campo `tag`) além de `branch`.
- O servidor valida existência/integridade do snapshot referenciado e rejeita mover tag existente para snapshot diferente (sem sobrescrita silenciosa).
- `GET /api/v1/crp/repos/{id}/refs` continua retornando `tags`; clientes novos sincronizam tags no fetch/push/clone (sem sobrescrever tag local divergente).
