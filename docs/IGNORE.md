# Cazzo Ignore (.cazzoignore / .gitignore)

O Cazzo suporta regras de ignore nativas e também lê `.gitignore` (opcional) para evitar versionar acidentalmente arquivos locais/de build.

## Arquivos
- `.cazzoignore` (nativo, sempre considerado se existir)
- `.gitignore` (opcional; lido pelo Cazzo sem executar Git)

O `cazzo init` cria um `.cazzoignore` padrão se ele não existir.
O Cazzo não modifica automaticamente `.cazzoignore` nem `.gitignore`.

## Sintaxe suportada (subconjunto)
- Linhas vazias e comentários `#`
- Caminhos/nomes de arquivos e diretórios
- Wildcards `*` e `?`
- `**` (glob recursivo, suporte básico)
- Diretório com `/` no final (ex.: `dist/`)
- Negação com `!` (ex.: `!.env.example`)
- Padrões ancorados com `/` no início
- Separadores normalizados (`\`/`/`)

## Precedência
1. Proteção estrutural do Cazzo: `.cazzo/` é sempre ignorado/protegido (não pode ser re-incluído por negação).
2. Regras de `.cazzoignore`
3. Regras de `.gitignore`

As regras são avaliadas em ordem; a última regra correspondente prevalece (exceto a proteção estrutural do `.cazzo/`).

## Comando de diagnóstico
```bash
cazzo check-ignore <path>
cazzo check-ignore --verbose <path>
cazzo check-ignore --json <path>
```
Mostra se o caminho está ignorado, origem (arquivo/builtin), regra e se houve negação.

## Arquivos já rastreados
- Ignorar um arquivo já rastreado **não remove** do histórico e **não remove automaticamente** do índice/snapshots existentes.
- O scan do Cazzo preserva arquivos já rastreados mesmo que uma regra de ignore passe a corresponder.
- O ignore não deve causar perda de dados.

## Limitações
- Compatibilidade com `.gitignore` é **parcial** (subconjunto), não 100% da especificação do Git.
- Regras são lidas da raiz do repositório (sem suporte completo a ignore files aninhados por diretório nesta fase).
- Não há integração com comandos Git.
