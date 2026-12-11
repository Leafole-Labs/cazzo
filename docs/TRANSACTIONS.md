# Transaction Journal (Phase 2.8.4 - base)

## Status
PARCIAL / NÃO CONCLUÍDO.

## O que existe
- Módulo `src/cazzo/core/journal.py` com journal JSON persistente em `.cazzo/journals/`.
- Estados usados: `prepared`, `applying`, `committed`, `recovery_required` (base).
- `fsck` detecta journals inválidos/incompletos/recovery_required.
- `recover` **não adivinha**: reporta journals/transações para análise manual.

## O que NÃO existe ainda
- Integração transacional completa em commit/restore/merge/shelf/patch.
- Rollback/commit automático seguro baseado em evidências.
- Fault injection e testes de multiprocesso da fase.
- Garantias de durabilidade absoluta (dependem do SO/filesystem).

## Regra
Nunca descartar dados do usuário ou journal ambíguo automaticamente.
