# Cazzo Server

Base do servidor Cazzo (Phase 2.9.1 parcial).

## Comandos
- `cazzo-server version`
- `cazzo-server check --config ...`
- `cazzo-server start --host 127.0.0.1 --port 8080 --data-dir ./server-data --config ...`
- `cazzo-server user create-admin --config ... --data-dir ...`
- `cazzo-server user create --config ... --data-dir ... [--admin]`
- `cazzo-server user list --config ... --data-dir ...`
- `cazzo-server user disable <username> --config ... --data-dir ...`
- `cazzo-server user enable <username> --config ... --data-dir ...`

## Endpoints
- `GET /health`
- `POST /api/v1/auth/login`
- `POST /api/v1/auth/logout` (Bearer)
- `GET /api/v1/auth/me` (Bearer)

## Instalação (dev)
```powershell
cd server
python -m venv .venv
.\.venv\Scripts\activate
pip install -e .
cazzo-server --help
```

## Docs
- `docs/SERVER.md`
- `docs/USERS.md`
- `docs/PERMISSIONS.md`
- `docs/HOSTED_REPOSITORIES.md`

## Notas
- Senhas: Argon2id. Tokens: aleatórios, hash no DB.
- HTTP local não é adequado para exposição pública; use HTTPS/reverse proxy.
- A/B hardening: migrations v2, permissões/repos hospedados, exclusão lógica + purge local seguro.
- Não implementado nesta entrega: CRP/1, negociação/transferência de objetos, atualização remota de refs, remote/login/logout/whoami no cliente, fetch/push/pull/clone, keyring.


## Build (standalone)

Host-native PyInstaller build (no cross-compilation):

```bash
# from repo root
python scripts/build_server.py
```

Output: `dist/server/<target>/cazzo-server(.exe)` (e.g. `windows-x86_64`).

Flags: `--clean`, `--skip-tests`, `--debug`.

The server executable uses external config/data dirs (do not bundle real DB/credentials/tokens). Runtime data stays in configured `data_dir`.
