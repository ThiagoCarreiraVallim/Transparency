# Datasets

## Fonte × método

| Dataset | Método | Detalhes |
|---|---|---|
| **Despesas** | `api_consulta` (REST) | API oficial do portal via `httpx`; paginação server-side, rate limit e timeout de 180s (meses grandes passam de 90s por chamada). |
| **Receitas** | Playwright + XHR GeneXus | Relatório exige mês específico (sem mês devolve árvore vazia); resposta AJAX traz a árvore hierárquica da receita. |
| **Contratos** | Playwright + XHR GeneXus | Por exercício (sem filtro de mês); JSON paginado em `gxValues[*].AV32sdt_contratos`. |
| **Licitações** | Playwright + XHR GeneXus | Por exercício; JSON paginado em `gxValues[*].AV17sdt_licitacoes`. |

Unidades gestoras (`--ug`): `1` Prefeitura, `4` Previ Sinop, `5` Ager Sinop, `6` Câmara.

## Anatomia de uma extração GeneXus

Os relatórios do portal são apps GeneXus: o servidor renderiza a tela e o dado chega por postbacks AJAX. Uma extração típica (`app/scraper/reports/*.py`):

1. **Navegação** — `BrowserSession.goto()` abre a URL do relatório e espera a rede assentar (`networkidle` com fallback por timeout).
2. **Token de sessão** — o primeiro postback revela o **`ajaxSecurityToken`**, necessário nos postbacks seguintes (filtros, paginação). Ele é capturado das respostas/página antes de operar os filtros.
3. **Filtros** — `select()`/`fill()` disparam os eventos `onchange` do GX; cada um gera um postback intermediário que precisa assentar (~3s de espera embutida).
4. **Disparo da consulta** — clique no botão de pesquisa dentro de `capture_json(acao=…, contem="sdt_…")`: captura a **próxima resposta JSON** cujo corpo contenha o marker do SDT (ignorando postbacks intermediários), com timeout.
5. **Payload** — os dados vêm em `gxValues[*].sdt_<nome>` (ex.: `AV32sdt_contratos`, `AV17sdt_licitacoes`). O parser puro (`extract_sdt_payload`) valida e normaliza para linhas tipadas.
6. **Persistência** — o pipeline registra a execução, guarda o corpo integral em `raw_extractions` e faz upsert idempotente na staging com checkpoint por página.

O browser é injetável (`browser_factory`) — testes unitários usam fakes e fixtures congeladas, sem Chromium nem rede.

## Checklist "novo dataset" (8 passos)

1. **Recon da tela GX** — DevTools/Network abertos; identifique URL, `ajaxSecurityToken`, markers `sdt_*` e comportamento da paginação.
2. **Fixture congelada** — salve 1–2 corpos JSON reais em `tests/fixtures/`.
3. **Parser puro** — `app/scraper/reports/<dataset>.py`: payload → linhas tipadas, sem I/O.
4. **Staging** — migration Alembic criando `<dataset>_staging` com natural key única (upsert idempotente).
5. **Pipeline** — `app/scraper/pipeline_<dataset>.py`: run `running→done/error` em `extraction_runs`, raw integral, upsert com `(xmax = 0)` para métricas insert/update, checkpoint; browser injetável.
6. **CLI** — subcomando `extract-<dataset>` em `app/scraper/cli.py`.
7. **Testes** — parse contra fixture, pipeline com fake, falha parcial; tudo fora do marker `integration`.
8. **Analítica (se aplicável)** — consolidação dimensional + views, cuidando da semântica de totais (ver [arquitetura.md](arquitetura.md)).

Referência de implementação completa: `app/scraper/reports/receitas.py` + `app/scraper/pipeline_receitas.py`.
