# Hosted Repositories (Cazzo Server)

## Modelo
Cada repositório hospedado possui:
- `id` (UUID interno), `owner_user_id`, `name`, `description`, `visibility` (`public`/`private`)
- `default_branch`, timestamps, `deleted_at` (soft-delete)
- `storage_path` interno (resolvido pelo servidor; cliente nunca controla caminho físico)

## Armazenamento
- Storage Cazzo nativo isolado por repositório em `<data_dir>/repositories/<repo_id>/.cazzo/`.
- Layout compatível com o formato Cazzo (objects/refs/HEAD/config/logs/locks/temporary).
- Sem compartilhamento de objetos entre repositórios.
- SHA-256/formatos nativos preservados.

## Endpoints (A/B)
- `GET /api/v1/repositories` (lista acessíveis)
- `POST /api/v1/repositories` body `{ "name": "repo", "visibility": "private|public", "description": "...", "default_branch": "main" }`
- `GET /api/v1/repositories/{id}`
- `PATCH /api/v1/repositories/{id}` body `{ "name"?, "description"?, "visibility"? }`
- `DELETE /api/v1/repositories/{id}` body `{ "confirm_name": "<nome>" }` (soft-delete; requer admin do repo)
- `GET /api/v1/repositories/{id}/refs`
- `GET /api/v1/repositories/{id}/branches`
- `GET /api/v1/repositories/{id}/tags`

## Visibilidade
- Público: visível na listagem/consulta para qualquer um (read).
- Privado: oculto para não autorizados (`404`).

## Exclusão / ciclo de vida
- `DELETE` marca `deleted_at` (soft-delete) e exige `confirm_name`.
- Limpeza física segura (admin global, local CLI): `cazzo-server repo purge-deleted --id <repo_id> --confirm-name <name> --config ... --data-dir ...`
  - só purga repos soft-deleted
  - valida caminho interno dentro de `<data_dir>/repositories/`
  - não aceita caminho físico do cliente

## Limitações
- Sem endpoints CRP/1 de objetos/negociação/refs update (fase futura).
- Sem GC físico automático; purge é manual/admin.
- Sem paginação.
