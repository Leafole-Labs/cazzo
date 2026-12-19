# Cazzo

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

Cazzo is an independent, local-first version control system developed by **Leafole Labs**.

It provides a native `.cazzo/` repository format, content-addressed objects (SHA-256), snapshots/branches/tags, and an experimental local server for user management and hosted repositories. Cazzo is **not** Git-compatible and does not execute Git commands.

## About

Cazzo is being built as a standalone version control system with a simple local workflow and a native object model.

- **Local-first storage:** repository data is stored in a `.cazzo/` directory.
- **Content-addressed objects:** blobs, trees, and snapshots are hashed with SHA-256.
- **Independent format:** Cazzo does not use Git repositories, Git objects, or Git network protocols.
- **Client + server architecture:** the `cazzo` CLI manages local repositories; `cazzo-server` provides a separate HTTP server for authentication and hosted repository management.

## Features

### Local version control (implemented)
- Initialize repositories (`cazzo init`)
- Workspace status (`cazzo status`)
- Staging (`cazzo add`) and commits from staged changes (`cazzo commit`)
- Snapshot command (`cazzo snapshot`) for compatibility/workflow
- Diff, log, restore, config

### Branches, tags, history (implemented/partial)
- Branch create/list/switch/delete/rename/show
- Tags (lightweight/annotated metadata)
- Snapshot history (`log`) with graph/search options
- Notes (`note` / `notes`)

### Merge and shelves (implemented/partial)
- Merge workflow (`merge run/status/resolve/abort/continue`) with conflict handling
- Shelves (`shelf save/list/show/apply/pop/delete`)
- **Partial:** merge/conflict workflows exist but are not declared fully complete for every edge case

### Ignore system (implemented, subset)
- Native `.cazzoignore`
- Optional `.gitignore` reading (no Git dependency)
- `check-ignore` diagnostics
- **Partial:** `.gitignore` compatibility is a subset, not full Git semantics

### Integrity and recovery (implemented/partial)
- `fsck` integrity checks
- `recover` for safe cleanup/recovery reporting
- Atomic writes and repository locking in local operations
- Journals/recovery reporting are present but not a complete transactional guarantee for every operation

### Server and hosted repositories (implemented/partial)
- Separate `cazzo-server` entry point
- HTTP server with `/health`
- User accounts, Argon2id password hashing, token auth (`login`/`logout`/`me`)
- Global admin + repository permissions (read/write/admin)
- Hosted repository metadata/storage (native Cazzo layout, isolated per repository)
- Public/private repository visibility (private repos hidden from unauthorized users)
- **Not implemented:** CRP/1 remote protocol and client remote sync (`remote`/`login`/`fetch`/`push`/`pull`/`clone`)

## Installation

### Requirements
- Python 3.11+

### From source (client)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
cazzo --help
```

### From source (server)
```powershell
cd server
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
cazzo-server --help
```

> No PyPI package or installer is claimed by this README unless published/documented elsewhere.

## Quick Start

```bash
cazzo init
cazzo status
cazzo add .
cazzo commit -m "Initial snapshot"
cazzo log
```

Other common commands:

```bash
cazzo add <path>
cazzo commit -m "message"
cazzo diff
cazzo diff --staged
cazzo restore <snapshot>
cazzo branch list
cazzo tag list
```

## Commands

### Client (`cazzo`)
- `init` — initialize a `.cazzo` repository
- `status` — show pending changes
- `add` — stage files (`-A/--all`, `--dry-run`)
- `commit` — create a commit from staged changes (`-m/--message`)
- `snapshot` — create a snapshot
- `log` — show snapshot history
- `diff` — show differences (working tree vs index; `--staged` for index vs snapshot)
- `restore` — restore working tree to a snapshot
- `fsck` — verify repository integrity
- `recover` — recover interrupted operations / clean safe temporary files
- `config` — read/write local config
- `branch` — manage branches
- `tag` — manage tags
- `shelf` — manage shelves
- `merge` — merge workflow
- `note` / `notes` — snapshot notes
- `patch` — native patch create/inspect/verify/apply
- `check-ignore` — diagnose ignore rules for a path

### Server (`cazzo-server`)
- `start` / `check` / `version`
- `user create-admin|create|list|disable|enable`
- `repo purge-deleted` (local admin cleanup for soft-deleted hosted repos)

## Ignore System

Cazzo supports:
- `.cazzoignore` (native)
- `.gitignore` (optional, read by Cazzo; no Git execution)

Use `cazzo check-ignore <path>` to see whether a path is ignored, which rule matched, and whether it was re-included by negation.

See: [docs/IGNORE.md](docs/IGNORE.md)

## Server

The current server implementation (separate project in `server/`) includes:
- HTTP API server (`/health`)
- User management and authentication (Argon2id passwords, bearer tokens)
- Repository permissions and hosted repository management
- Public/private repository visibility

Limitations:
- No HTTPS termination built in (use HTTPS/reverse proxy for real deployments)
- No CRP/1 remote sync protocol yet
- No client remote authentication/sync commands yet (`push`/`pull`/`fetch`/`clone` not implemented)

Server docs:
- [server/README.md](server/README.md)
- [server/docs/SERVER.md](server/docs/SERVER.md)
- [server/docs/USERS.md](server/docs/USERS.md)
- [server/docs/PERMISSIONS.md](server/docs/PERMISSIONS.md)
- [server/docs/HOSTED_REPOSITORIES.md](server/docs/HOSTED_REPOSITORIES.md)

## Architecture

### Local repository (`.cazzo/`)
Cazzo stores repository data under `.cazzo/`, including:
- content-addressed objects (blobs/trees/snapshots)
- refs (branches/tags)
- index/staging state
- config, logs, locks, temporary/journal areas

Objects are identified by SHA-256 hashes.

### Server
The server stores users/tokens and hosted repository metadata in SQLite and keeps hosted repository storage isolated per repository using a native Cazzo-compatible layout.

## Development

### Run client tests
```powershell
$env:PYTHONPATH='src'
python -m pytest -q tests
```

### Run server tests
```powershell
cd server
$env:PYTHONPATH='src'
python -m pytest -q
```

### Build system (host-native)

Build scripts (PyInstaller, standalone executables):

```bash
# Client (current host)
python scripts/build_client.py

# Server (current host)
python scripts/build_server.py

# Both
python scripts/build_all.py

# Windows legacy wrapper (client)
build.cmd
```

Useful flags: `--clean`, `--skip-tests`, `--debug`.

Outputs (host-built):
- `dist/client/<target>/cazzo(.exe)`
- `dist/server/<target>/cazzo-server(.exe)`

Target naming examples: `windows-x86_64`, `linux-x86_64`, `linux-arm64`, `macos-intel`, `macos-apple-silicon`.

Validation performed by build scripts (on host): executable exists, `--version`/`--help` smoke tests; client also does a temporary `init` smoke test; server runs `version`/`check` smoke tests.

**Cross-compilation is not supported.** Build macOS Intel/Apple Silicon on native macOS runners/machines; build Linux ARM64 on native ARM64. Targets not built on a native host are pending validation.

## Project Status

Implemented (real, but evolving):
- Local Cazzo CLI and `.cazzo/` repository workflow
- Snapshots/branches/tags/merge/shelves (partial in edge-case completeness)
- Ignore system with `.cazzoignore` + `.gitignore` subset support
- Server auth/users/permissions/hosted repositories API (partial)

Not implemented yet:
- CRP/1 remote protocol
- Client remote sync/auth commands (`remote/login/logout/whoami/fetch/push/pull/clone`)
- Git compatibility

## License

This project is licensed under the Leafense V1 License. See [LICENSE](LICENSE) for details.

## Credits

Developed by Leafole Labs.
