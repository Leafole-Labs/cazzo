# Cazzo Server

## Instalação (dev)
```powershell
cd server
python -m venv .venv
.\.venv\Scripts\activate
pip install -e .
cazzo-server --help
```

## Configuração
`server/config/server.example.toml` (sem segredos).
- `[server]`: `host`, `port`, `data_dir`, `db_path` opcional
- `[auth]`: `token_hours`, `login_rate_limit`, `login_rate_window_seconds`

## Comandos
- `cazzo-server version`
- `cazzo-server check --config ...`
- `cazzo-server start --host 127.0.0.1 --port 8080 --data-dir ./server-data --config ...`
- `cazzo-server user create-admin|create|list|disable|enable ...`
- `cazzo-server repo purge-deleted --id <id> --confirm-name <name> --config ... --data-dir ...` (admin local; só repos soft-deleted)

## Endpoints
- `GET /health`
- Auth: `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`
- Repos/Permissões: ver `HOSTED_REPOSITORIES.md` e `PERMISSIONS.md`

## Segurança
- HTTP local não é adequado para produção pública; usar HTTPS/TLS.
- Senhas Argon2id; tokens aleatórios com hash no DB.
- Autorização no servidor; repos privados ocultos (404).

## Limitações
- Sem CRP/1 / sync remota (fetch/push/pull/clone) nesta entrega.
- Sem UI web.
