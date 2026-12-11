# Users & Auth (Cazzo Server)

## Status
Phase 2.9.1 parcial.

## DB
SQLite em `<data_dir>/database/cazzo_server.db` (inicialização automática, migrações versionadas; schema v2).

Tabelas:
- `users`: id, username, display_name, password_hash, created_at, updated_at, is_active, is_admin
- `tokens`: id, user_id, token_hash, created_at, expires_at, revoked_at, last_used_at
- `repositories` / `repository_permissions`: ver `HOSTED_REPOSITORIES.md` e `PERMISSIONS.md`

Senhas e tokens **não** são armazenados em texto puro (senha: Argon2id; token: hash SHA-256).

## CLI
- `cazzo-server user create-admin --config ... --data-dir ... [--username ...]`
- `cazzo-server user create ... [--admin]`
- `cazzo-server user list`
- `cazzo-server user disable <username>`
- `cazzo-server user enable <username>`

## API
- `POST /api/v1/auth/login` `{ "username": "...", "password": "..." }`
- `POST /api/v1/auth/logout` (Bearer token)
- `GET /api/v1/auth/me` (Bearer token)

## Segurança
- Argon2id (argon2-cffi).
- Tokens aleatórios de alta entropia; somente hash no DB.
- Rate limit básico por IP no login.
- Não logar segredos.
- HTTP local não é adequado para produção pública; usar HTTPS/reverse proxy.
