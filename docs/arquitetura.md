# Arquitetura

Visão geral do fluxo: **portal → ETL → Postgres dimensional → API → agente → WhatsApp**.

```
Portal (REST api_consulta + telas GeneXus)
   → scraper ETL (raw → staging idempotente)
   → consolidação (fato + dimensões) → materialized views
   → FastAPI (/api/*)
   → agente IA (OpenRouter, sql_guard, role read-only)
   → WhatsApp (Evolution API: webhook → worker)
```

## Camadas

### 1. Scraper — captura raw

- **Despesas**: API REST oficial (`api_consulta`) via `httpx`, com rate limit (`SCRAPER_RATE_LIMIT_SECONDS`), timeout alto (`SCRAPER_TIMEOUT_SECONDS=180`) e retries.
- **Receitas/Contratos/Licitações**: Playwright (Chromium headless) operando as telas GeneXus e **interceptando as respostas XHR** da rede — ver `app/scraper/browser.py`. Polidez: intervalo mínimo de 1s entre ações.

Toda execução é registrada em `extraction_runs` (`running → done/error`) com métricas, e o corpo integral das respostas vai para `raw_extractions` — auditoria completa e reprocessamento sem re-bater no portal.

### 2. Staging — idempotente

Cada dataset tem sua tabela `<dataset>_staging` com natural key única. O upsert é `INSERT … ON CONFLICT DO UPDATE`; o truque `(xmax = 0)` no `RETURNING` distingue inserções de atualizações. Checkpoint por página permite retomar extrações longas. Rodar o mesmo mês duas vezes não duplica nada.

### 3. Consolidação — fato + dimensões

`consolidate()` varre o staging e popula `despesas_fato`, `dim_orgaos` e `dim_categorias` de forma idempotente (insert-or-update). A categorização analítica vem de um classificador **keyword-based** sobre a descrição normalizada dos órgãos (`app/analytics/categorization.py` + `textnorm.py`, que resolve acentos/variações).

### 4. Materialized views

`mv_gasto_mensal`, `mv_gasto_categoria`, `mv_gasto_orgao` e `mv_total_mensal` são reconstruídas por `refresh-views()` (ou `POST /api/admin/refresh-views`). São a fonte preferencial do agente e dos agregados da API — consultas prontas, sem varrer o fato.

## O problema dos cortes ~7x e a solução `eh_total` / `mv_total_mensal`

A API do portal devolve cada mês como:

- 1 linha de **total oficial** do mês; e
- N linhas de **cortes por dimensão** (função, programa, órgão, categoria…) que se **sobrepõem ~7x** — cada real gasto aparece várias vezes, uma por corte.

Consequência: somar o mês inteiro infla o total ~7x. A solução implementada na migration `f7a3b9c2d5e1`:

1. Durante a consolidação, a linha de total recebe **`despesas_fato.eh_total = true`** (demais linhas `false`).
2. As views de **detalhe** excluem as linhas `eh_total` (senão "DESPESAS" apareceria como órgão/categoria e dominaria qualquer ranking).
3. A view **`mv_total_mensal`** usa exatamente as linhas `eh_total` para expor os **totais oficiais** por UG/mês.

Regra prática: totais mensais vêm de `mv_total_mensal`; detalhamentos usam views/fato filtrando `NOT eh_total`.

## sql_guard — SQL gerado por LLM sob controle

O agente pode executar SQL via tool `query_sql`, mas toda consulta passa por `validate_select()` (`app/agent/sql_guard.py`, baseado em sqlglot):

- **Whitelist de tabelas** via AST: só `despesas_fato`, `dim_orgaos`, `dim_categorias` e as `mv_*`.
- **Um único SELECT** (set operations entre SELECTs são aceitos); INSERT/UPDATE/DELETE/DDL/`SET`/`COPY`/`LOCK` etc. barrados em qualquer profundidade da árvore, CTEs incluídas.
- **Funções perigosas bloqueadas por nome**: leitura de arquivos, terminação de backend, família `*_to_xml` (executa SQL-em-string), advisory locks, recon de infra (`version()`, `inet_server_addr`…).
- **LIMIT forçado**: ausente → 30; acima de 50 → clamped em 50.
- Mensagem de erro **genérica** ao chamador; o motivo exato fica só no log do servidor (não vira oráculo de enumeração).

Defesa em profundidade: o guard roda **além** do banco — a conexão do agente usa a role dedicada **`agente_ro`**, criada pelo script `scripts/criar_role_agente.py` apenas com `SELECT` nas tabelas permitidas e `statement_timeout = '8s'`. O script tem modo `--verificar`, que conecta como `agente_ro` e prova negativamente que escrita falha. Em produção, `AGENT_DATABASE_URL` é obrigatório (`APP_ENV=prod` faz fail-fast).

## Worker WhatsApp

Fluxo: Evolution API → `POST /api/webhooks/evolution` → fila in-process → agente → resposta.

- **Webhook protegido** por header `webhook-secret`; sem segredo configurado, responde 404 (desativado).
- **Allowlist**: só responde aos números em `WHATSAPP_NUMEROS_PERMITIDOS`; fora da lista é ignorado silenciosamente. Grupos desligados por padrão (`WHATSAPP_GRUPOS=false`).
- **Debounce**: mensagens do mesmo chat dentro de `WHATSAPP_DEBOUNCE_SEGUNDOS` (padrão 3s) são agrupadas e processadas como uma pergunta só.
- **Rate limit em Redis**: 8 msgs/min por chat e 60/min global (`app/whatsapp/rate_limit.py`).
- Histórico de conversa persiste em `conversa`/`mensagens` e é purgado periodicamente pelo scheduler.
