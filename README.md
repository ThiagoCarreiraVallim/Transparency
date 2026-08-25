# Transparency

[![CI](https://github.com/ThiagoCarreiraVallim/Transparency/actions/workflows/ci.yml/badge.svg)](https://github.com/ThiagoCarreiraVallim/Transparency/actions/workflows/ci.yml)

Sistema de transparência pública de Sinop-MT: coleta despesas, receitas, contratos e licitações do portal municipal e responde perguntas sobre os dados via WhatsApp com um agente de IA.

## ✨ Features

- **Despesas** — extração pela API REST oficial do portal (`api_consulta`), com rate limit, timeout generoso e upsert idempotente mês a mês.
- **Receitas / Contratos / Licitações** — o portal não expõe API para esses relatórios; a coleta usa **Playwright** (Chromium headless) operando as telas GeneXus e interceptando as respostas XHR (`sdt_*`) direto da rede.
- **Agente IA (OpenRouter)** — responde perguntas em linguagem natural usando tools SQL **read-only**: todo SQL gerado pelo LLM passa pelo `sql_guard` (whitelist de tabelas via AST, funções perigosas bloqueadas, LIMIT forçado) e executa numa role dedicada `agente_ro`.
- **WhatsApp via Evolution API** — webhook com debounce por chat, rate limit em Redis (por número e global), allowlist de números e segredo no header.
- **Modelo analítico dimensional** — staging bruto auditável → fatos + dimensões idempotentes → materialized views prontas para agregação.

## 🏗️ Arquitetura

```
 Portal da Transparência (Sinop-MT)
   │  api_consulta (REST)          telas GeneXus (XHR sdt_*)
   ▼                                     ▼
 ┌─────────────────── scraper ETL ────────────────────┐
 │  raw integral (auditoria) → staging (upsert        │
 │  idempotente) → consolidação (fato + dimensões)    │
 │  → refresh das materialized views                  │
 └───────────────────────┬────────────────────────────┘
                         ▼
              Postgres dimensional
             (despesas_fato, dim_orgaos,
              dim_categorias, mv_*)
                         ▼
                FastAPI (/api/*)
                 │                │
     agregados/consultas      agente IA (OpenRouter)
                              │ sql_guard + role agente_ro
                              ▼
                     WhatsApp (Evolution API)
                    webhook ← worker (debounce,
                       rate limit Redis, allowlist)
```

## 🚀 Quickstart (dev)

Pré-requisitos: Docker (compose) e [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env

# Sobe Postgres (:5433), Redis (:6380) e Evolution API (:8081).
# O compose de DEV não sobe a aplicação — ela roda local.
docker compose up -d

# Dependências + banco
uv sync --all-groups
uv run alembic upgrade head

# (opcional, só p/ extrair receitas/contratos/licitações)
uv sync --extra scraping
uv run playwright install chromium

# API
uv run uvicorn app.main:app --reload --port 8000
```

> O entrypoint do container de produção aplica migrations automaticamente (`docker/entrypoint.sh`); em dev isso é manual (`alembic upgrade head`). Se preferir não instalar nada localmente, dá para rodar comandos num container efêmero construído da imagem de prod: `docker compose -f compose.prod.yml build app && docker compose -f compose.prod.yml run --rm app python -m alembic upgrade head` — mas em dev o caminho com uv é mais simples.

### Variáveis principais (.env)

| Variável | Padrão | Descrição |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://transparency:transparency@localhost:5433/transparency` | Postgres da aplicação |
| `REDIS_URL` | `redis://localhost:6380/0` | Rate limit do WhatsApp |
| `AGENT_DATABASE_URL` | role `agente_ro` | Conexão read-only do agente; sem valor cai em `DATABASE_URL` com WARNING (nunca use em produção) |
| `APP_ENV` | `dev` | `prod` ativa fail-fast de chaves obrigatórias |
| `ADMIN_API_KEY` | — | Protege `/api/admin/*`; sem valor, rotas respondem 404 |
| `OPENROUTER_API_KEY` / `LLM_MODEL` | — | Agente IA |
| `SCRAPER_ENABLED` | `false` | Scheduler mensal; em produção use `true` com **1 réplica apenas** |
| `EVOLUTION_API_URL/_KEY/_INSTANCE` | localhost:8081 | WhatsApp |
| `WHATSAPP_WEBHOOK_SECRET` | — | Header `webhook-secret`; sem valor o webhook fica desativado |
| `WHATSAPP_NUMEROS_PERMITIDOS` | — | Allowlist CSV; vazio = responde a todos |

Lista completa em `.env.example`.

### Comandos CLI do scraper

```bash
uv run python -m app.scraper.cli extract --ug 1 --ano 2024 --mes 1       # despesas (API oficial)
uv run python -m app.scraper.cli extract-receitas --ug 1 --ano 2025 --mes 1
uv run python -m app.scraper.cli extract-contratos --ug 1 --ano 2025
uv run python -m app.scraper.cli extract-licitacoes --ug 1 --ano 2025
uv run python -m app.scraper.cli backfill --ug 1 --ano-ini 2023 --ano-fim 2025
uv run python -m app.scraper.cli status            # últimas execuções
uv run python -m app.scraper.cli consolidate       # staging → fato/dimensões (idempotente)
uv run python -m app.scraper.cli refresh-views     # materialized views
```

UGs disponíveis: `1` Prefeitura, `4` Previ Sinop, `5` Ager Sinop, `6` Câmara.

### Endpoints principais

| Método | Rota | Descrição |
|---|---|---|
| GET | `/health` | Liveness |
| GET | `/api/despesas` | Lista paginada com filtros |
| GET | `/api/categorias`, `/api/orgaos` | Dimensões |
| GET | `/api/agregados/mensal\|categorias\|orgaos` | Agregações analíticas |
| POST | `/api/agent/chat` | Pergunta ao agente IA |
| POST | `/api/webhooks/evolution` | Webhook WhatsApp |
| POST | `/api/admin/consolidar`, `/api/admin/refresh-views` | Admin (`X-Admin-Key`) |

## ⚠️ Semântica dos totais de despesa

A API do portal devolve cada mês como uma linha de **total oficial** mais cortes por dimensão (função, programa, órgão…) que se **sobrepõem ~7x** — somar tudo infla o total. Durante a consolidação, a linha de total recebe `eh_total = true`; as views de detalhe excluem essas linhas e a view `mv_total_mensal` traz os totais oficiais. **Nunca some `mv_total_mensal` com os cortes**, nem trate `despesas_fato` sem filtrar `eh_total` quando quiser valores mensais.

## 🤝 Contribuindo

Leia [CONTRIBUTING.md](CONTRIBUTING.md).

## 📚 Documentação

- [docs/arquitetura.md](docs/arquitetura.md) — camadas ETL, problema dos cortes, categorização, sql_guard, worker WhatsApp
- [docs/datasets.md](docs/datasets.md) — fontes × métodos, anatomia de uma extração GeneXus, checklist de novo dataset
- [docs/deploy-dokploy.md](docs/deploy-dokploy.md) — deploy em VPS com Dokploy passo a passo

## Roadmap

- Busca textual: hoje é `ILIKE`; avaliar `pg_trgm` e, se crescer, Meilisearch.
- Receitas/contratos/licitações: consolidar no modelo dimensional (hoje ficam em staging).
- Novos datasets (Servidores, Folha) — com atenção a LGPD antes de qualquer exposição.

## Licença

[MIT](LICENSE)

## Detalhe de empenhos (elemento/credor)

```bash
uv run python -m app.scraper.cli extract-despesas-detalhe --ug 1 --ano 2025 --mes 1
```
Empenhos individuais (credor, elemento de despesa, data) em `despesas_detalhe_staging`.
O agente responde por credor/elemento/marketing via tools `search_expenses`, `spend_by_creditor` e `spend_by_element`.

