# RUN

## Rodar local

```bash
cp .env.example .env
docker compose up -d                     # postgres+pgvector (5433) + redis (6380)
pip install -e ".[dev]"                  # Python 3.13+
alembic upgrade head                     # cria tabelas do scraper
uvicorn app.main:app --reload            # http://localhost:8000/docs
```

## Coletar despesas

```bash
python -m app.scraper.cli extract --ug 6 --ano 2024 --mes 1   # uma UG/mês
python -m app.scraper.cli backfill --ug 1 --ano-ini 2024 --ano-fim 2025
python -m app.scraper.cli status                             # execuções
```

UGs: `1` Prefeitura · `4` PREVI · `5` AGER · `6` Câmara.
Scheduler mensal (dia 2, 04:00) só sobe com `SCRAPER_ENABLED=true`.

Testes/lint: `pytest -q` (integration usa Postgres local e a API real) · `ruff check .`

## Envs (.env)

| Variável | Uso |
|---|---|
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | credenciais do container |
| `DATABASE_URL` | conexão asyncpg do backend (porta **5433**) |
| `REDIS_URL` | Redis local (porta **6380**) |
| `APP_ENV` | dev/test/prod (docs do Swagger fecham em prod) |
| `LOG_LEVEL` | DEBUG/INFO/WARNING/ERROR |
| `SCRAPER_ENABLED` | liga scheduler mensal (default false) |
| `PORTAL_API_URL` / `SCRAPER_RATE_LIMIT_SECONDS` / `SCRAPER_TIMEOUT_SECONDS` | opcionais; defaults já corretos |

> Portas do host são 5433/6380 (5432/6379 ocupadas por outros projetos locais).
> Reverter migration (`downgrade`) apaga tabelas de staging/auditoria do ETL.

**Estado:** Fase 1 concluída — ETL de despesas rodando (raw → staging idempotente, auditoria, checkpoints). Próxima: modelo dimensional + views.
