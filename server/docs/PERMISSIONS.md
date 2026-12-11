# Permissions (Cazzo Server)

## Modelo
- **Admin global**: usuário com `is_admin=true` no servidor. Pode administrar usuários e repositórios (incluindo operações administrativas globais).
- **Proprietário do repositório**: recebe administração implícita sobre seu repositório.
- **Papéis por repositório** (colaboradores):
  - `read`: consultar/baixar metadados e conteúdo permitido (quando endpoints de conteúdo existirem).
  - `write`: enviar/atualizar conteúdo e refs (quando sync existir) + read.
  - `admin`: administrar permissões/metadata do repo + write.

## Regras
- Toda autorização é validada no servidor (o cliente não é confiável).
- Repositórios privados ocultam existência para usuários sem acesso (resposta `404`).
- Usuários comuns não recebem privilégios administrativos globais automaticamente.
- Transferência de propriedade: apenas proprietário atual ou admin global.

## Endpoints (A/B)
- `GET /api/v1/repositories/{id}/permissions` (admin do repo)
- `PUT /api/v1/repositories/{id}/permissions/{user_id}` body `{ "role": "read|write|admin" }`
- `DELETE /api/v1/repositories/{id}/permissions/{user_id}`
- `POST /api/v1/repositories/{id}/transfer` body `{ "new_owner_user_id": "..." }`

## Erros
- `401 unauthorized`: autenticação ausente/inválida quando necessária.
- `403 forbidden`: autenticado sem permissão suficiente.
- `404 not_found`: recurso inexistente ou repo privado oculto.
- `409 conflict`: conflito (ex.: duplicidade).
- `400 bad_request/confirmation_required/invalid_json`: entrada inválida.

## Limitações
- Sem ACL por branch/path (somente repo-level).
- Sem grupos/equipes.
