# Cazzo Server

Cazzo Server is the standalone HTTP server for Cazzo. It provides user authentication, hosted repository management, permissions, and a built-in web interface.

## Install (dev)

```powershell
cd server
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
cazzo-server --help
```

## Run

```powershell
cazzo-server start --host 127.0.0.1 --port 8080 --data-dir ./server-data --config ./config/server.example.toml
```

Then open `http://127.0.0.1:8080/`.

## Initial setup (web)

On a fresh server with no administrator account, the web interface redirects to the setup screen (`/#/setup`).

1. Open the server URL.
2. Enter the first administrator username and password.
3. Optionally configure server name/description and public access options.
4. Submit setup.

The setup endpoint is available only until the first administrator is created. After that, initial setup is disabled.

You can also create an admin from the CLI:

```powershell
cazzo-server user create-admin --config ./config/server.example.toml --data-dir ./server-data
```

## Web interface

The built-in web UI supports:

- Public homepage with server info and public repositories.
- Public repository browsing (when enabled by admin).
- Public users directory and profiles (when enabled by admin).
- User registration (when enabled by admin).
- Login/logout and account settings (profile name, password change).
- Authenticated dashboard for creating and managing repositories.
- Admin dashboard for server settings, user management, and repository overview.

## User registration

Registration is controlled by the administrator (`Admin` -> `Server settings` -> `Enable user registration`).

- When enabled: visitors can create accounts from `/#/register`.
- When disabled: registration endpoint and page are blocked; existing users can still sign in.

## Public/private repositories

- **Public** repositories are visible in public listings (when public browsing is enabled).
- **Private** repositories are hidden from unauthorized users and return not-found for unauthorized access.
- Repository owners/admins can change visibility and metadata from the repository page.

## Administrator settings

Administrators can configure (persisted in server DB):

- Server name and description
- Enable/disable user registration
- Enable/disable public users directory
- Enable/disable public repository browsing

Runtime/process settings (host/port/data dir/token/rate limits) remain file-based (`server/config/server.example.toml`) and require restart.

## CLI commands

- `cazzo-server version`
- `cazzo-server check --config ...`
- `cazzo-server start --host 127.0.0.1 --port 8080 --data-dir ./server-data --config ...`
- `cazzo-server user create-admin --config ... --data-dir ...`
- `cazzo-server user create --config ... --data-dir ... [--admin]`
- `cazzo-server user list --config ... --data-dir ...`
- `cazzo-server user disable <username> --config ... --data-dir ...`
- `cazzo-server user enable <username> --config ... --data-dir ...`
- `cazzo-server repo purge-deleted --id <repo_id> --confirm-name <name>`

## Main API endpoints

- `GET /health`
- `GET /api/v1/server/info`
- `GET /api/v1/setup/status`
- `POST /api/v1/setup` (only before first admin exists)
- `POST /api/v1/auth/login`
- `POST /api/v1/auth/logout` (Bearer)
- `GET /api/v1/auth/me` (Bearer)
- `POST /api/v1/auth/register` (when enabled)
- `POST /api/v1/auth/password` (Bearer)
- `PATCH /api/v1/auth/profile` (Bearer)
- `GET /api/v1/public/server`
- `GET /api/v1/public/repositories`
- `GET /api/v1/public/users`
- `GET /api/v1/public/users/{username}`
- `GET /api/v1/public/users/{username}/repositories`
- `GET/POST /api/v1/repositories`
- `GET/PATCH/DELETE /api/v1/repositories/{id}`
- `GET /api/v1/repositories/{id}/refs|branches|tags|snapshots|objects|storage`
- `GET/PUT/DELETE /api/v1/repositories/{id}/permissions...`
- `GET /api/v1/admin/users` / `POST /api/v1/admin/users` / `PATCH ...` / `DELETE ...`
- `GET/PATCH /api/v1/admin/settings`
- `GET /api/v1/admin/config` (read-only runtime config)
- `GET /api/v1/activity`

## Notes

- Passwords are hashed with Argon2id. Auth tokens are random and stored hashed in SQLite.
- Local HTTP is not suitable for public exposure; use HTTPS/reverse proxy.
- The server keeps existing SQLite WAL mode and DB migration system.
- Not implemented: CRP/1 remote sync protocol, object negotiation/transfer, remote ref updates, client remote auth/sync commands.

## Docs

- `docs/SERVER.md`
- `docs/USERS.md`
- `docs/PERMISSIONS.md`
- `docs/HOSTED_REPOSITORIES.md`
