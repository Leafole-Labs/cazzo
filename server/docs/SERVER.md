# Cazzo Server

## InstalaÃ§Ã£o (dev)
```powershell
cd server
python -m venv .venv
.\.venv\Scripts\activate
pip install -e .
cazzo-server --help
```

## ConfiguraÃ§Ã£o
`server/config/server.example.toml` (sem segredos).
- `[server]`: `host`, `port`, `data_dir`, `db_path` opcional
- `[auth]`: `token_hours`, `login_rate_limit`, `login_rate_window_seconds`

## Comandos
- `cazzo-server version`
- `cazzo-server check --config ...`
- `cazzo-server start --host 127.0.0.1 --port 8080 --data-dir ./server-data --config ...`
- `cazzo-server user create-admin|create|list|disable|enable ...`
- `cazzo-server repo purge-deleted --id <id> --confirm-name <name> --config ... --data-dir ...` (admin local; sÃ³ repos soft-deleted)

## Endpoints
- `GET /health`
- Auth: `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`
- Repos/PermissÃµes: ver `HOSTED_REPOSITORIES.md` e `PERMISSIONS.md`

## SeguranÃ§a
- HTTP local nÃ£o Ã© adequado para produÃ§Ã£o pÃºblica; usar HTTPS/TLS.
- Senhas Argon2id; tokens aleatÃ³rios com hash no DB.
- AutorizaÃ§Ã£o no servidor; repos privados ocultos (404).

## LimitaÃ§Ãµes
- Sem CRP/1 / sync remota (fetch/push/pull/clone) nesta entrega.
- Sem UI web.

