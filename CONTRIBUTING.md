# Contribuindo

Obrigado pelo interesse! Este documento cobre setup, convenções e fluxos de trabalho do projeto.

## Setup de desenvolvimento

Pré-requisitos: **Docker** (compose) e **[uv](https://docs.astral.sh/uv/)** (o Python ≥ 3.13 é resolvido pelo próprio uv).

```bash
cp .env.example .env
docker compose up -d          # Postgres :5433, Redis :6380, Evolution API :8081
uv sync --all-groups          # dependências + grupo dev
uv run alembic upgrade head   # aplica migrations
uv run pytest -q -m "not integration"   # confere que está tudo verde
```

Para coletar receitas/contratos/licitações (relatórios GeneXus), instale também o browser:

```bash
uv sync --extra scraping
uv run playwright install chromium
```

## Convenções

- **Código e identificadores em inglês** (nomes de funções, classes, colunas, variáveis).
- **Mensagens ao usuário, docstrings e logs em PT-BR** — o público do sistema fala português.
- **Ruff é obrigatório**: `uv run ruff check` precisa passar limpo antes de qualquer PR (line-length 100).
- Commits curtos e no imperativo; um tema por commit.

## Testes

```bash
# Rápido (unitários, sem rede/banco real) — rode sempre antes do push
uv run pytest -q -m "not integration"

# Completo — inclui testes marcados como integration
uv run pytest -q
```

Os testes `integration` exigem **Postgres local na porta 5433** (suba com `docker compose up -d db`) e **acesso à internet** (batem no portal real). O restante da suíte é hermético (fakes para browser/Redis/LLM).

Marker disponível:

- `integration` — depende de Postgres local + internet; excluído do CI.

## Fluxo de PR

1. Crie branch a partir da `main` (`feat/minha-feature`, `fix/meu-bug`).
2. Faça as mudanças; adicione/ajuste testes cobrindo o comportamento.
3. Verifique localmente:
   ```bash
   uv run ruff check
   uv run pytest -q -m "not integration"
   ```
4. Abra o PR para `main`; a **CI precisa ficar verde** (lint + testes unitários em Python 3.13 com Postgres/Redis reais como services).
5. Merge após review.

## Como adicionar um novo dataset

Referência completa: `app/scraper/pipeline_receitas.py` (+ `app/scraper/reports/receitas.py`). Passo a passo:

1. **Reconheça a tela GeneXus** — abra o relatório no portal com DevTools aberto (aba Network), opere os filtros e identifique as respostas XHR: o token `ajaxSecurityToken` do postback e o JSON com os dados (procurar por `sdt_*` nos corpos).
2. **Congele uma fixture** — salve 1–2 corpos JSON reais em `tests/fixtures/` para os testes de parse rodarem offline.
3. **Parser puro** — crie `app/scraper/reports/<dataset>.py` com extração/normalização do payload (sem I/O): entrada = corpo capturado, saída = linhas tipadas.
4. **Modelo de staging** — tabela `<dataset>_staging` via migration Alembic, com natural key única para upsert idempotente (`ON CONFLICT DO UPDATE`).
5. **Pipeline** — crie `app/scraper/pipeline_<dataset>.py`: execução registrada em `extraction_runs` (`running→done/error`), raw integral em `raw_extractions`, upsert paginado, checkpoint por página. Torne o browser injetável (`browser_factory`) para os testes usarem fake.
6. **CLI** — adicione o subcomando em `app/scraper/cli.py` (ex.: `extract-<dataset>`).
7. **Testes** — parse contra a fixture, pipeline com fake de browser, falha parcial; tudo `-m "not integration"`.
8. **Consolidação analítica (se aplicável)** — estenda `app/analytics/consolidation.py` + views; lembre da semântica de totais (linhas de total não devem dominar rankings — veja `docs/arquitetura.md`).
