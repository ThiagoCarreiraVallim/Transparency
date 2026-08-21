# Fase 2: dimensional + views (@general subagent)

**Session ID:** ses_fd9d5cb34ffeSLVuyTLFfLciPp
**Directory:** /home/thiago/Documentos/thiago/Transparency
**Created:** 2026-08-21T21:11:35.371000Z
**Updated:** 2026-08-21T21:38:23.774000Z

---

## User

Você é o AGENTE CONSTRUTOR da Fase 2 (Modelo Dimensional + Categorização + Views Materializadas) em /home/thiago/Documentos/thiago/Transparency. IMPLEMENTAÇÃO: escreva código e verifique até passar. NÃO modifique: app/main.py, app/core/*, app/scraper/client.py, app/scraper/pipeline.py (exceto uma única chamada de consolidação ao final, se instruído), tests existentes (pode ADICIONAR).

## Estado atual
- Fase 0/1 aprovadas. ETL de despesas funciona: `app/scraper/{client,pipeline,models,scheduler,cli}.py`, `reports/despesas.py`
- `despesas_staging` populada com dados REAIS no Postgres local (porta host 5433): UG1/2024/01=2400 linhas, UG6/2024/01=42, UG6/2024/02=48. Campos: unidade_gestora_id, exercicio, mes, orgao_descricao (formato real: "CODIGO - DESCRICAO" ou só "DESCRICAO"), vlr_empenhado/vlr_liquidado/vlr_pago (Numeric), natural_key UNIQUE, orgao_codigo (gerada via split_part), atualizado_em
- venv .venv, ruff+pytest configurados (marker integration), alembic async, docker db/redis rodando
- Convenções: docstrings pt-BR, type hints completos, sem comentários desnecessários

## Objetivo da fase
Transformar o staging flat em camada analítica que o agente IA (Fase 4) consultará com segurança e rapidez.

### 1. Modelo dimensional (novos modelos em app/analytics/models.py ou estender app/scraper/models.py — decida a organização melhor; migration Alembic nova obrigatória)
- `dim_orgaos`: id PK serial, codigo TEXT nullable UNIQUE (código extraído antes do " - "), descricao TEXT NOT NULL, unidade_gestora_id INT NOT NULL — UNIQUE(unidade_gestora_id, descricao) (mesma descrição em UGs diferentes = órgãos distintos)
- `dim_categorias`: id PK smallint, slug TEXT UNIQUE, nome TEXT — seed fixo via migration (INSERT ON CONFLICT DO NOTHING): saude, educacao, infraestrutura, assistencia_social, seguranca, cultura_esporte, administracao, outras
- `despesas_fato`: id PK bigserial, staging_key TEXT NOT NULL UNIQUE (referencia natural_key do staging), unidade_gestora_id INT NOT NULL, exercicio INT NOT NULL, mes INT NOT NULL, orgao_id FK→dim_orgaos NOT NULL, categoria_id FK→dim_categorias NOT NULL, vlr_empenhado/vlr_liquidado/vlr_pago Numeric(18,2) NOT NULL, atualizado_em timestamptz. Índices: (exercicio, mes), (categoria_id, exercicio, mes), (orgao_id, exercicio)

### 2. Consolidação staging → dimensional (`app/analytics/consolidation.py`)
- Função async `consolidar(session_factory=None) -> dict` com métricas {orgaos_novos, fatos_inseridos, fatos_atualizados}
- Upsert dim_orgaos a partir dos pares distintos (codigo, descricao) do staging (parse: split em " - " primeira ocorrência; se não tem "-", codigo=NULL)
- Upsert fato por staging_key: INSERT ... ON CONFLICT (staging_key) DO UPDATE (valores podem ser corrigidos); categoria resolvida em Python pelo classificador
- Idempotente: rodar 2x → segunda passada 0 inseridos
- CLI novo subcomando em app/scraper/cli.py: `consolidate` (roda consolidar) e `refresh-views`
- Integração: ao final de run_extraction bem-sucedida (pipeline.py), chamar consolidar() num try/except que loga erro sem falhar a extração (staging é a fonte da verdade; consolidação é derivável)

### 3. Classificador de categorias (`app/analytics/categorization.py`)
- Função pura `classificar(descricao: str) -> str` retornando slug da categoria
- Regras keyword-based case/acento-insensitive sobre a descrição (e ordem de prioridade definida): saude (saude, hospital, farmacia, medicamento, atencao basica), educacao (educacao, escola, ensino, professor, creche, merenda), infraestrutura (obra, pavimentacao, infraestrutura, estrada, iluminacao, asfalto), assistencia_social (social, cras, creas, assistencia), seguranca (seguranca, guarda, transito), cultura_esporte (cultura, esporte, lazer, turismo, festa), administracao (administrativa, gabinete, recursos humanos, servicos administrativos, pagamento, precatorio), default: outras
- Documente limitação: descrições genéricas caem em "outras" — regras são incrementáveis

### 4. Views materializadas (migration + refresh)
- `mv_gasto_mensal`: unidade_gestora_id, exercicio, mes, SUM dos 3 valores — UNIQUE INDEX (ug, exercicio, mes) para REFRESH CONCURRENTLY
- `mv_gasto_categoria`: exercicio, mes, categoria_id, slug?, SUMs — unique index análogo
- `mv_gasto_orgao`: unidade_gestora_id, exercicio, orgao_id, orgao_codigo, orgao_descricao, SUMs — unique index
- Função/módulo `app/analytics/views.py` com `refresh_views(session_factory=None)` executando REFRESH MATERIALIZED VIEW CONCURRENTLY nas três
- Views modeladas como Table read-only para queries ORM futuras (usar `info={"readonly": True}` ou classe simples — escolha limpa)

### 5. Testes novos (tests/)
- test_categorization.py [UNIT]: tabela de casos cobrindo cada categoria + acento/caixa + genérico→outras
- test_consolidation.py [INTEGRATION]: usa Postgres local 5433 (padrão do test_pipeline.py: create_all, skip se indisponível). Estratégia SEM depender de rede: insere linhas sintéticas em despesas_staging com UG_FANTASMA=98/exercicio 2098 (limpa antes/depois), roda consolidar(), afirma: dim_orgaos criados corretamente (com/sem codigo), fatos inseridos, categorias atribuídas conforme classificador; segunda execução → 0 inseridos; views refletindo somas exatas após refresh_views(); atualizar um valor no staging e reconsolidar → fato atualizado

### Verificações finais (todas obrigatórias)
1. alembic upgrade head aplica tudo (incluindo seed de categorias); downgrade -1 + upgrade head ok
2. ruff check . limpo
3. pytest -q completo (antigos 26 continuam verdes + novos)
4. Consolidação REAL dos dados já em staging (UG1 e UG6): reporte métricas (orgaos_novos, fatos, distribuição por categoria das linhas reais)
5. Amostra de consulta às 3 materialized views pós-refresh (top 3 linhas de cada, formatadas)
6. Segunda execução de consolidar() nos dados reais: 0 inseridos (idempotência real)

## Relatório final
Árvore de arquivos, decisões (organização app/analytics vs scraper), resultado de cada verificação com números reais, distribuição real de categorias, desvios e por quê.

---

## Assistant (general · x-preview-f-free · 3.6s)

_Thinking:_

Let me start by exploring the current state of the project to understand the codebase structure, conventions, and existing code.

**Tool: bash** find /home/thiago/Documentos/thiago/Transparency -type f -name "*.py" | head -50 && echo "---" && ls /home/thiago/Documentos/thiago/Transparency

---

## Assistant (general · x-preview-f-free · 3.6s)

**Tool: bash** find /home/thiago/Documentos/thiago/Transparency/app /home/thiago/Documentos/thiago/Transparency/tests /home/thiago/Documentos/thiago/Transparency/alembic -type f | grep -v __pycache__

**Tool: read** pyproject.toml

---

## Assistant (general · x-preview-f-free · 2.7s)

**Tool: read** app/core/config.py

---

## Assistant (general · x-preview-f-free · 2.2s)

**Tool: read** app/scraper/models.py

---

## Assistant (general · x-preview-f-free · 3.1s)

**Tool: read** app/scraper/pipeline.py

---

## Assistant (general · x-preview-f-free · 2.9s)

**Tool: read** app/scraper/cli.py

**Tool: read** app/core/db.py

---

## Assistant (general · x-preview-f-free · 2.8s)

**Tool: read** alembic/env.py

---

## Assistant (general · x-preview-f-free · 2.6s)

**Tool: read** alembic/versions/572226cee469_scraper_etl_tables.py

**Tool: read** app/models/__init__.py

---

## Assistant (general · x-preview-f-free · 3.0s)

**Tool: read** tests/test_pipeline.py

**Tool: read** tests/conftest.py

---

## Assistant (general · x-preview-f-free · 2.3s)

_Thinking:_

Now let me look at reports/despesas.py to understand the natural_key format and transform_despesa.

**Tool: read** app/scraper/reports/despesas.py

---

## Assistant (general · x-preview-f-free · 4.4s)

_Thinking:_

Now let me check the current state of the database, alembic, and the existing tests to understand what's there. Let me check the DB state and run the current test suite quickly.

**Tool: bash** docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null; .venv/bin/alembic current 2>&1 | tail -3

**Tool: read** app/scraper/__init__.py

---

## Assistant (general · x-preview-f-free · 5.0s)

_Thinking:_

Good. DB is running at 5433, alembic is at head (572226cee469). Let me check the staging data to understand the real orgao_descricao formats.

**Tool: bash** docker exec transparency-db-1 psql -U transparency -d transparency -c "SELECT unidade_gestora_id, count(*) FROM despesas_staging GROUP BY 1;" -c "SELECT DISTINCT orgao_descricao FROM despesas_staging ORDER BY 1 LIMIT 30;"

---

## Assistant (general · x-preview-f-free · 4.7s)

**Tool: bash** docker exec transparency-db-1 psql -U transparency -d transparency -c "SELECT DISTINCT orgao_descricao FROM despesas_staging WHERE orgao_descricao NOT LIKE '% - %' ORDER BY 1;" -c "SELECT count(DISTINCT (unidade_gestora_id, orgao_descricao)) AS pares_distintos, count(DISTINCT orgao_descricao) AS descricoes_distintas FROM despesas_staging;"

---

## Assistant (general · x-preview-f-free · 15.9s)

_Thinking:_

Interesting: 1008 distinct pairs (UG, descricao), 994 distinct descriptions. There's a "DESPESAS" description without " - " (UG6 probably).

Now let me check the existing tests to see what passes currently, and look at the other test files quickly.

**Tool: bash** .venv/bin/pytest -q 2>&1 | tail -5

---

## Assistant (general · x-preview-f-free · 202.7s)

_Thinking:_

26 tests pass. Now I have full context. Let me plan the implementation:

## Plan

### Organization decision
Create a new package `app/analytics/` with:
- `__init__.py` — exports
- `models.py` — DimOrgao, DimCategoria, DespesaFato + materialized view Table definitions (read-only)
- `categorization.py` — pure classifier `classificar(descricao) -> str`
- `consolidation.py` — async `consolidar(session_factory=None) -> dict`
- `views.py` — `refresh_views(session_factory=None)`

Register models in `app/models/__init__.py` (this is not in forbidden list; alembic env imports app.models).

### Migration
One new Alembic migration that:
1. Creates `dim_orgaos`, `dim_categorias`, `despesas_fato` with indexes
2. Seeds `dim_categorias` with INSERT ON CONFLICT DO NOTHING
3. Creates 3 materialized views with unique indexes

For downgrade: drop views, drop tables.

Note: dim_categorias id smallint PK. Seed: saude, educacao, infraestrutura, assistencia_social, seguranca, cultura_esporte, administracao, outras → ids 1..8 in this order. Actually let me use explicit ids matching priority order? The spec says "id PK smallint, slug TEXT UNIQUE, nome TEXT — seed fixo via migration". I'll assign ids 1-8 deterministically.

### Models detail

```python
class DimOrgao(Base):
    __tablename__ = "dim_orgaos"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    codigo: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        UniqueConstraint("unidade_gestora_id", "descricao", name="uq_dim_orgaos_ug_descricao"),
    )
```

Wait: codigo TEXT nullable UNIQUE — in Postgres, unique allows multiple NULLs, fine. But careful: two different descriptions could have the same codigo within the same UG? E.g., "0005 - GESTÃO..." in UG1 and UG6 — same codigo across UGs would conflict on global unique(codigo)! Hmm. Spec says "codigo TEXT nullable UNIQUE". But real data: does the same codigo appear in multiple UGs? Let me check: pairs_distintos=1008 vs descricoes_distintas=994 means some descriptions repeat across UGs. Codes likely also repeat across UGs.

The spec explicitly says `codigo TEXT nullable UNIQUE`. Hmm, but if the same code appears in different UGs, upsert on codigo would be wrong. The UNIQUE(unidade_gestora_id, descricao) constraint handles identity. But a global unique on codigo would break for e.g. "0001 - AÇÃO LEGISLATIVA" (UG6 Câmara) vs any UG1 org with code 0001.

Let me check real data for duplicate codes across UGs:

Actually I should check before designing. If codes collide across UGs, a global UNIQUE(codigo) would violate data integrity and consolidation would fail on insert. The spec was written by someone; maybe they didn't realize. I'll check the data first. If there are collisions, I must deviate: use UNIQUE(unidade_gestora_id, codigo) instead, and document the deviation clearly in the report. That's the sensible engineering choice.

Let me query:
```sql
SELECT split_part(orgao_descricao,' - ',1) AS cod, count(DISTINCT unidade_gestora_id) AS nugs
FROM despesas_staging WHERE orgao_descricao LIKE '% - %'
GROUP BY 1 HAVING count(DISTINCT unidade_gestora_id) > 1;
```

### despesas_fato

```python
class DespesaFato(Base):
    __tablename__ = "despesas_fato"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    staging_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    unidade_gestora_id: ...
    exercicio: ...
    mes: ...
    orgao_id: FK -> dim_orgaos.id NOT NULL
    categoria_id: FK -> dim_categorias.id (SmallInteger) NOT NULL
    vlr_empenhado/vlr_liquidado/vlr_pago Numeric(18,2) NOT NULL
    atualizado_em timestamptz server_default now()
    Index("ix_despesas_fato_exercicio_mes", "exercicio", "mes"),
    Index("ix_despesas_fato_categoria_exercicio_mes", "categoria_id", "exercicio", "mes"),
    Index("ix_despesas_fato_orgao_exercicio", "orgao_id", "exercicio"),
```

### Materialized views as read-only Tables

Use `Table(..., info={"is_materialized_view": True...})`. Simplest approach per spec: define them via `Table` with `info={"readonly": True}` and map to lightweight classes or just leave as Core tables usable in ORM select. For ORM queries, you can do `select(MVGastoMensal)` where MVGastoMensal is a class mapped with `__table__`. Simpler: create plain classes with `__table__ = Table(...)`. Actually for ORM usage `select(mv_table)` works with Core tables too in SQLAlchemy 2.0? Yes, SQLAlchemy 2.0 allows selecting from Core tables and returns Row objects. But spec says "Views modeladas como Table read-only para queries ORM futuras (usar info={"readonly": True} ou classe simples — escolha limpa)".

I'll do classes mapped to Table with info={"readonly": True} — clean approach:

```python
class MvGastoMensal(Base):
    __table__ = Table(
        "mv_gasto_mensal",
        Base.metadata,
        Column("unidade_gestora_id", Integer, primary_key=True),
        ...
        info={"readonly": True},
    )
```

Hmm, but Base.metadata.create_all would try to CREATE TABLE these! That's a problem for tests using create_all (test_pipeline.py uses Base.metadata.create_all). Materialized views can't be created by create_all — it would fail or create regular tables.

Options:
1. Don't add MVs to Base.metadata — use a separate MetaData for them. Then alembic autogenerate won't see them either (fine since migration is handwritten).
2. Use `Table(..., metadata=Base.metadata, ...)` and set `info={"readonly": True}` plus mark so create_all skips... There's no built-in flag to exclude from create_all. 

Cleanest: separate MetaData object for analytics MVs, e.g. `views_metadata = MetaData()`, and classes not inheriting from Base but standalone with their own registry, OR simply keep them as Core Table objects in a dedicated module-level metadata. Since these are read-only, ORM mapping isn't strictly needed; queries like `select(mv_gasto_mensal.c...)` work fine.

But wait — alembic env.py sets target_metadata = Base.metadata only. Autogenerate won't consider MVs — good, they're managed manually.

Decision: In `app/analytics/models.py`, dimension/fact models inherit Base (so create_all creates dims+fact for integration tests — needed!). MVs go into a module-level `views_metadata = MetaData()` with Core Table objects marked `info={"readonly": True}`. This keeps create_all safe. I'll document this decision.

Actually wait, one more consideration: test_consolidation will call consolidar() which needs dim tables to exist. With Base.metadata.create_all, dims + fact get created. Good. MVs won't exist after create_all though! The integration test needs views to exist to test refresh_views(). Options: the test runs raw SQL "CREATE MATERIALIZED VIEW IF NOT EXISTS ..." — ugly duplication. Alternative: provide SQL DDL for MVs in views.py as constants used both by migration and tests? That's elegant: define MV_DDL statements in Python, migration executes them, tests execute them too. Hmm, but then the migration isn't declarative op-style. That's fine and actually DRY.

Alternative simpler approach: in the integration test, connect to the REAL local Postgres (5433) which already has migrations applied (alembic upgrade head), so MVs already exist. The test uses its own engine to 5433 like test_pipeline.py, calls create_all (idempotent, adds missing tables), and MVs come from the migration. Since we run `alembic upgrade head` before final verification anyway, MVs will exist in the local DB. But if a fresh DB lacks migrations, refresh_views fails → test skip? The test should handle gracefully: check MV existence, skip view assertions if missing? Better: test creates MVs if not exists via the same DDL helper.

I think the cleanest: put the MV DDL as SQL text constants in `app/analytics/views.py` (or models.py), used by:
- migration (op.execute)
- a helper `criar_views(session)` used by tests if missing

Hmm, but that couples migration to app code — acceptable and pragmatic (alembic env already imports app.models). Let me structure:

`app/analytics/models.py`: 
- DimOrgao, DimCategoria, DespesaFato (Base)
- MV definitions: Core Tables in separate `views_metadata` with `info={"readonly": True}`

Migration: handwritten with op.create_table etc.? Or op.execute of DDL strings? For MVs must use op.execute with raw SQL (alembic has no native MV support). For tables, I can write op.create_table manually (handwritten migration, following style of existing one).

For the test needing MVs: simplest robust approach — in the fixture, after create_all, run `CREATE MATERIALIZED VIEW IF NOT EXISTS` DDL copied from migration. Duplication between migration and test... Alternatively export DDL constants from a shared module. I'll put DDL constants in `app/analytics/views.py`:

```python
MV_GASTO_MENSAL_DDL = """
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_mensal AS ...
"""
```

And migration does `op.execute(MV_GASTO_MENSAL_DDL)` importing from app.analytics.views. Downgrade: DROP MATERIALIZED VIEW IF EXISTS. This gives single source of truth. 

Wait, but there's a subtlety: alembic revision files import app modules — env.py already imports app.models, so it's consistent with project conventions.

REFRESH CONCURRENTLY requires a unique index on the MV. Also REFRESH MATERIALIZED VIEW CONCURRENTLY cannot be run inside a transaction block... wait, actually it CAN'T run in a transaction block? Let me recall: "REFRESH MATERIALIZED VIEW CONCURRENTLY" — PostgreSQL docs: REFRESH MATERIALIZED VIEW cannot be executed inside a transaction block... Actually plain REFRESH MATERIALIZED VIEW CAN run in a transaction. With CONCURRENTLY: "This option is not allowed ... REFRESH MATERIALIZED VIEW CONCURRENTLY ... cannot be used when the materialized view is not populated" and importantly CONCURRENTLY **can** run inside a transaction block? Let me recall precisely.

PostgreSQL docs for REFRESH MATERIALIZED VIEW: "CONCURRENTLY: Refresh the materialized view without locking out concurrent selects... This option may not be used when the materialized view is not already populated. Even with this option only one REFRESH at a time may run against any one materialized view."

Regarding transaction blocks: I believe plain REFRESH MATERIALIZED VIEW works in transactions, and CONCURRENTLY too works in a transaction block (unlike CREATE INDEX CONCURRENTLY which cannot). Let me verify: CREATE INDEX CONCURRENTLY and REINDEX CONCURRENTLY and VACUUM cannot run in txn blocks. REFRESH MATERIALIZED VIEW CONCURRENTLY — checking PG source: PreventInTransactionBlock is called for CREATE INDEX CONCURRENTLY but for REFRESH... ExecRefreshMatView calls PreventInTransactionBlock(is_create ? ... hmm.

From PostgreSQL source code (matview.c):
```c
ObjectAddress ExecRefreshMatView(ParseState *pstate, RefreshMatViewStmt *stmt, ...)
{
	...
	/* Determine strategy to use. */
	if (!stmt->skipData)
	{
		/* REFRESH MATERIALIZED VIEW CONCURRENTLY would fail if MV not populated */
	}
```

Hmm, I remember there's this in matview.c:
```c
	if (stmt->concurrent)
		PreventInTransactionBlock(true, "REFRESH MATERIALIZED VIEW CONCURRENTLY");
```

Yes! From matview.c:
```c
	Oid			matviewOid;
	...
	if (stmt->concurrent)
		PreventInTransactionBlock(pstate->p_sourcetext,
								  "REFRESH MATERIALIZED VIEW CONCURRENTLY");
```

So REFRESH ... CONCURRENTLY CANNOT run inside a transaction block. This matters for asyncpg/SQLAlchemy: each session.execute normally runs in an implicit transaction that gets committed. With SQLAlchemy async engine, executing the statement starts a transaction implicitly. To avoid the transaction block error, I need `connection.execution_options(isolation_level="AUTOCOMMIT")` or use AsyncEngine's `.connect()` with execution_options isolation_level="AUTOCOMMIT".

Approach in refresh_views:
```python
async def refresh_views(session_factory=None) -> list[str]:
    factory = session_factory or SessionFactory
    engine = factory.kw["bind"]  # hacky
```

Hmm, getting engine from session_factory: async_sessionmaker has `.kw["bind"]`? async_sessionmaker stores kwargs in `self.kw`. `factory.kw["bind"]` works for async_sessionmaker created with bind. Cleaner: accept optional engine param? Spec says `refresh_views(session_factory=None)`. I can do:

```python
async def refresh_views(session_factory=None) -> dict[str, float]:
    factory = session_factory or SessionFactory
    engine = factory.sync_engine? 
```

No. async_sessionmaker: attributes include `class_`, `kw`, `sync_session_class`. kw contains {"bind": engine, "expire_on_commit": False}. So `engine = factory.kw["bind"]` is reliable enough given we always construct with bind keyword. Alternatively:

```python
async with factory() as session:
    session.bind  # sync Engine? 
```
For async sessions, `session.bind` is the sync engine facade? AsyncSession wraps sync session whose bind is a sync engine created from async engine... messy.

Simplest clean: 
```python
from app.core.db import SessionFactory, engine as default_engine

async def refresh_views(engine=None) -> ...
```

But signature specified: `refresh_views(session_factory=None)`. I'll implement:

```python
def _engine_from_factory(factory):
    return factory.kw.get("bind")
```

and fall back to default SessionFactory/engine. Then:

```python
async with engine.connect() as conn:
    await conn.execution_options(isolation_level="AUTOCOMMIT")
```

Wait, execution_options on connection: `conn = await conn.execution_options(isolation_level="AUTOCOMMIT")` — in SQLAlchemy 2.0, `AsyncConnection.execution_options()` can be awaited and returns self. Yes: "await connection.execution_options(isolation_level='AUTOCOMMIT')".

Alternatively use `engine.connect(execution_options={"isolation_level": "AUTOCOMMIT"})`? AsyncEngine.connect doesn't take execution_options directly? It might: AsyncEngine.connect(**kwargs)... Not sure. Safer: 

```python
async with engine.connect() as conn:
    await conn.execution_options(isolation_level="AUTOCOMMIT")
    for view in VIEWS:
        await conn.execute(text(f"REFRESH MATERIALIZED VIEW CONCURRENTLY {view}"))
```

With AUTOCOMMIT isolation level, each statement commits immediately, avoiding "cannot run inside a transaction block".

For the integration test, the fixture creates engine directly — refresh_views(factory) extracts engine from factory.kw["bind"]. Good.

Also note: REFRESH MATERIALIZED VIEW CONCURRENTLY fails if MV not populated (freshly created WITH NO DATA). We create them populated (default WITH DATA) in migration. In test-created case, CREATE MATERIALIZED VIEW IF NOT EXISTS defaults to WITH DATA — populated. Good.

Edge: empty fact table → MVs are empty but populated. Fine.

### Consolidation logic

```python
async def consolidar(session_factory=None) -> dict[str, int]:
```

Steps:
1. Load distinct (unidade_gestora_id, orgao_descricao) pairs from staging.
2. Parse codigo/descricao: split on first " - ". If no " - ", codigo=None, descricao=whole string (stripped). Note staging orgao_codigo generated column uses nullif(split_part(orgao_descricao, ' - ', 1), '') — meaning " - DESCRICAO" (empty code) → NULL code. My parse: split(" - ", 1); if len==2: codigo, descricao = parts; else codigo=None, descricao=s. Should I replicate nullif behavior? If descricao starts with " - ", e.g. " - FOO", split gives ("", "FOO") — codigo="" → treat as None to match generated column semantics. I'll normalize: codigo = part.strip(); if not codigo: codigo=None. And strip whitespace from descricao. Staging descriptions were cleaned with " ".join(str(value).split()) so internal double spaces collapsed already.

Edge: what about "DESCRICAO" containing " - " later, e.g. "0027 - ATENÇÃO AMBULATORIAL E HOSPITALAR ESPECIALIZADA - MAC"? First occurrence split → codigo="0027", descricao="ATENÇÃO AMBULATORIAL E HOSPITALAR ESPECIALIZADA - MAC". Matches generated column split_part(orgao_descricao,' - ',1). Good.

3. Upsert dim_orgaos ON CONFLICT (unidade_gestora_id, descricao) DO UPDATE SET codigo=excluded.codigo (codes could get corrected). Counting new organs: use xmax trick like pipeline, RETURNING (xmax=0).

Wait, but DO UPDATE on every row bumps xmax making inserted=False even when values unchanged — that counts as "updated", fine. Metrics: orgaos_novos = count of inserted flags.

4. Resolve categoria per distinct description in Python: build map descricao→categoria_slug→id. Need dim_categorias loaded (slug→id). Classify each distinct orgao descricao.

5. Upsert fatos: SELECT staging rows joined to resolved dim_orgaos... Efficient approach: single SQL insert-select:

```sql
INSERT INTO despesas_fato (staging_key, unidade_gestora_id, exercicio, mes, orgao_id, categoria_id, vlr_empenhado, vlr_liquidado, vlr_pago, atualizado_em)
SELECT s.natural_key, s.unidade_gestora_id, s.exercicio, s.mes, o.id, c.id, s.vlr_empenhado, s.vlr_liquidado, s.vlr_pago, now()
FROM despesas_staging s
JOIN dim_orgaos o ON o.unidade_gestora_id = s.unidade_gestora_id AND o.descricao = <parsed_descricao>
JOIN dim_categorias c ON c.slug = classificar(s.orgao_descricao)
ON CONFLICT (staging_key) DO UPDATE SET ...
```

Problem: parsed descricao needs expression `rtrim(split_part(s.orgao_descricao, ' - ', 1))`... hmm, my Python parse trims whitespace; SQL equivalent: descricao = btrim(regexp_replace(s.orgao_descricao, '^([^ ]+)? *- .*', ...)) — getting complicated. Simpler: join on computed columns:

o.descricao = CASE WHEN position(' - ' in s.orgao_descricao) > 0 THEN btrim(substr(s.orgao_descricao, position(' - ' in s.orgao_descricao)+3)) ELSE btrim(s.orgao_descricao) END

And codigo = CASE WHEN position(' - ')>0 THEN nullif(btrim(substr(...,1,pos-1)),'') END.

Doable but verbose. Alternative cleaner: compute categoria in Python per distinct pair, and pass explicit VALUES lists for joins. Approach:

- Get distinct pairs (ug, orgao_descricao) → parse in Python → upsert dims.
- Build mapping in Python: {(ug, descricao_raw): (orgao_id)} by re-querying dim_orgaos for affected ugs (or capture RETURNING ids from upsert: RETURNING id, codigo, descricao, unidade_gestora_id — yes! upsert returns all needed).
- Categoria: classify each distinct descricao_raw → slug → id via loaded dim_categorias.
- Fetch staging rows (natural_key, ug, exercicio, mes, orgao_descricao, valores) — 2490 rows now, fine to load fully. Could filter to rows not yet in fato for insert efficiency, but simplicity wins; batch upsert with pg_insert.values(rows) chunked.

Then executar pg_insert(DespesaFato).values(chunk).on_conflict_do_update(...).returning(xmax flag) to count inserted/updated. Chunk size ~1000 to avoid huge statements (2490 rows × ~10 cols fine, but chunk anyway).

Memory-wise loading whole staging is OK for municipal scale (thousands/month; years → tens of thousands — still fine, but let me be a bit smarter: iterate staging in chunks via yield_per / LIMIT-OFFSET keyset on id. I'll do simple batching with `select().where(DespesaStaging.id > last_id).order_by(id).limit(BATCH)` loop. Clean and scalable.)

Metrics: {"orgaos_novos", "fatos_inseridos", "fatos_atualizados"}.

Note spec says metrics keys: orgaos_novos, fatos_inseridos, fatos_atualizados.

Idempotency: second run → fatos_inseridos=0 (all conflicts → update path), orgaos_novos=0.

The xmax trick works with ON CONFLICT DO UPDATE: inserted rows have xmax=0 in RETURNING. Same as pipeline. 

One subtlety: pg_insert .values(rows) where rows contain Decimal — fine.

atualizado_em on fato: set now() on insert and update.

### Categorization

```python
CATEGORIAS: ordered dict of slug -> keywords
def classificar(descricao: str) -> str:
```

Normalization: lowercase + remove accents (unicodedata NFD, strip combining marks). Keyword substring match on normalized description. Priority order as listed: saude, educacao, infraestrutura, assistencia_social, seguranca, cultura_esporte, administracao, else outras.

Keywords (normalized, no accents):
- saude: ["saude", "hospital", "farmacia", "medicamento", "atencao basica"]
- educacao: ["educacao", "escola", "ensino", "professor", "creche", "merenda"]
- infraestrutura: ["obra", "pavimentacao", "infraestrutura", "estrada", "iluminacao", "asfalto"]
- assistencia_social: ["social", "cras", "creas", "assistencia"]
- seguranca: ["seguranca", "guarda", "transito"]
- cultura_esporte: ["cultura", "esporte", "lazer", "turismo", "festa"]
- administracao: ["administrativa", "gabinete", "recursos humanos", "servicos administrativos", "pagamento", "precatorio"]

Order of priority defined by the listing order. Document limitation: generic descriptions fall into "outras"; rules incremental.

Note "assistencia" appears in many health contexts? "ASSISTÊNCIA FARMACÊUTICA" contains "farmacia"? No — "ASSISTENCIA FARMACEUTICA" — "farmacia" is not substring of "farmaceutica" (farmaceutica: f-a-r-m-a-c-e-u...; "farmacia" = f-a-r-m-a-c-i-a; "farmaceutica" contains "farmac" but then "e", so no match). So "ASSISTÊNCIA FARMACÊUTICA" matches "assistencia" → assistencia_social. Priority order puts saude before assistencia_social, but no saude keyword matches, so falls through to assistencia_social. Slightly wrong semantically (pharmaceutical assistance is health), but rules are as specified — follow the spec exactly. The spec explicitly defines keywords; I implement exactly those.

Check real examples against spec keywords:
- "0000 - ENCARGOS ESPECIAIS" → none → outras
- "0001 - AÇÃO LEGISLATIVA" → "acao legislativa" → none → outras
- "0001 - SENTENÇAS JUDICIAIS E PRECATÓRIOS" → "precatorio" → administracao
- "0013 - SINOP EM MOVIMENTO" → outras
- "0015 - DESPORTO E LAZER" → lazer → cultura_esporte
- "0024 - ASSISTÊNCIA FARMACÊUTICA" → assistencia → assistencia_social
- "0025 - VIGILÂNCIA EM SAÚDE" → saude
- "0028 - ATENÇÃO PRIMÁRIA A SAÚDE" → saude (also "atencao basica"? no; but "saude" matches)
- "DESPESAS" → outras
- "0030 - SINOP MAIS VERDE" → outras

Fine.

Implementation detail: word-boundary vs substring matching? Spec says keyword-based; substring is standard here. "saude" substring matches "SAÚDE" normalized "saude" ✓. Careful: substring "obra" matches "OBRAS" ✓, also "REPROVAÇÃO"? unlikely in org names. Substring is fine.

### CLI additions

Subcommands `consolidate` and `refresh-views`. CLI is app/scraper/cli.py — adding subcommands there is allowed ("CLI novo subcomando em app/scraper/cli.py").

```python
sub.add_parser("consolidate", help="Consolida staging → modelo dimensional")
sub.add_parser("refresh-views", help="Refresh das materialized views analíticas")
```

Handlers print metrics.

### Pipeline integration

At end of successful run_extraction, call consolidar() in try/except logging error without failing extraction. Allowed modification: "exceto uma única chamada de consolidação ao final, se instruído". The task instructs: "ao final de run_extraction bem-sucedida (pipeline.py), chamar consolidar() num try/except que loga erro sem falhar a extração".

Where exactly? After checkpoint/update done commit, before return metrics — wrap:

```python
try:
    from app.analytics.consolidation import consolidar
    await consolidar(session_factory=session_factory)
except Exception:
    logger.exception("Consolidação pós-extração falhou (staging permanece fonte da verdade)")
return metrics
```

Import at module top or inline? Top-level import creates coupling scraper→analytics. Circular import risk: analytics.models imports nothing from scraper except maybe DespesaStaging from scraper.models — scraper.pipeline importing analytics.consolidation which imports scraper.models (not pipeline) → no cycle. Top-level import fine. But conftest sets DATABASE_URL before imports... fine.

Hmm wait, one concern: unit tests for pipeline failure (tests/test_pipeline_failure.py) mock client presumably and DB points to 59999 (dead port). run_extraction would fail early → never reach consolidar. Let me check test_pipeline_failure.py to be sure it won't hit consolidar.

Also test_pipeline.py [INTEGRATION] runs real extraction against 5433 → after success it will now trigger consolidar() on real data — harmless (it's the desired behavior) but changes metrics? No—metrics unaffected; consolidation logs separately. But it WILL consolidate synthetic/cleaned UG6 data into real dims. That's acceptable (staging is source of truth; dims derived). Actually wait — it deletes UG6/2024/01 rows first, re-extracts, then consolidates. Fine.

Let me read test_pipeline_failure.py quickly to assess impact.

### Tests

**test_categorization.py** [UNIT]: parametrized cases covering every category + accent/case + generic→outras.

**test_consolidation.py** [INTEGRATION]: mirror test_pipeline pattern:
- INTEGRATION_DB_URL to 5433
- fixture: engine, create_all (creates dims+fatos; MVs assumed present from migration — but for robustness create MVs if missing via DDL from views module), cleanup UG_FANTASMA=98/exercicio 2098 rows from staging AND fato AND dims for ug 98 before/after.
- Insert synthetic staging rows covering: org with codigo, org without codigo ("DESPESAS"), categories across the spectrum (saude, educacao, infraestrutura, assistencia_social, seguranca, cultura_esporte, administracao, outras).
- Run consolidar(factory): assert orgaos_novos == expected, fatos_inseridos == N; check dim rows correct; categoria assignment matches classificar; second run → 0 inseridos; views sums exact after refresh_views(factory); update one staging value → reconsolidar → fato atualizado (fatos_atualizados >= 1 and value reflected).

Cleanup after test: delete fato rows ug=98, staging ug=98, dim_orgaos ug=98. Views refreshed once more at end? Views contain sums over all data including our synthetic — after deleting synthetic rows, refresh again to restore consistency. Do cleanup in finally with another refresh_views. Good citizenship.

MVs in test DB: they exist because migration applied. But what if fact table exists while MV missing (create_all)? For robustness, fixture ensures MVs exist: execute DDL IF NOT EXISTS from app.analytics.views constants. That also validates the DDL constants used in migration. I'll expose `garantir_views(conn)` helper? Keep it simple: views.py exposes MV_DDLS: dict[str,str] and criar_views(conn) coroutine? The migration uses op.execute(op f-string). Test uses raw connection execute. Let me design views.py:

```python
VIEWS: tuple[str, ...] = ("mv_gasto_mensal", "mv_gasto_categoria", "mv_gasto_orgao")

MV_DEFINICOES: dict[str, str] = {
    "mv_gasto_mensal": """
        CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_mensal AS
        SELECT unidade_gestora_id, exercicio, mes,
               SUM(vlr_empenhado) AS total_empenhado, ...
        FROM despesas_fato
        GROUP BY unidade_gestora_id, exercicio, mes
        WITH DATA
    """,
    ...
}

INDICES_UNICOS = {
    "mv_gasto_mensal": "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_mensal_ug_exercicio_mes ON mv_gasto_mensal (unidade_gestora_id, exercicio, mes)",
    ...
}
```

Hmm — putting DDL in app code feels off-convention (migrations own DDL), but it guarantees single source of truth for migration + tests. Alternatively the migration contains everything and the TEST duplicates DDL. Duplication in tests risks drift. I prefer shared constants in views.py. Decision documented in report.

Wait — actually there's another wrinkle: alembic downgrade drops MVs; upgrade recreates. If test fixture runs `CREATE MATERIALIZED VIEW IF NOT EXISTS` it's harmless when exists.

But hold on: if MV exists but stale schema (not our case, fresh feature) — ignore.

Also: unique indexes needed for CONCURRENTLY. Create them right after MV creation.

refresh_views: REFRESH CONCURRENTLY each of the three; return timing dict maybe. Spec: just execute. I'll return list of refreshed names or dict with durations — keep simple: return dict[str, float] seconds? Simpler: return None/list[str]. I'll log and return list of names in order refreshed. Hmm, spec says function executing refreshes; return value unspecified. Return list[str].

Read-only model classes for MVs: in models.py:

```python
views_metadata = MetaData()

mv_gasto_mensal = Table(
    "mv_gasto_mensal",
    views_metadata,
    Column("unidade_gestora_id", Integer, primary_key=True),
    Column("exercicio", Integer, primary_key=True),
    Column("mes", Integer, primary_key=True),
    Column("total_empenhado", Numeric(18, 2)),
    Column("total_liquidado", Numeric(18, 2)),
    Column("total_pago", Numeric(18, 2)),
    info={"readonly": True},
)
```

Spec suggests "usar info={"readonly": True} ou classe simples". I'll ALSO provide thin classes? "classe simples" alternative. Core Tables selectable in ORM select() returning Rows — clean enough and avoids Base.metadata pollution. Decision: Core Tables in separate MetaData with info={"readonly": True}. Queries: select(mv_gasto_mensal).order_by(...).limit(3).

Column naming for sums: total_empenhado, total_liquidado, total_pago.

mv_gasto_categoria: exercicio, mes, categoria_id, slug, SUMs; unique index (exercicio, mes, categoria_id).
mv_gasto_orgao: unidade_gestora_id, exercicio, orgao_id, orgao_codigo, orgao_descricao, SUMs; unique index (unidade_gestora_id, exercicio, orgao_id).

Join dim tables in view definitions for slug/codigo/descricao.

### Migration details

Revision id: generate hex12 e.g. "a7f3c2d94e15". down_revision = "572226cee469".

upgrade():
- create dim_categorias (smallint PK), seed via op.execute INSERT ... ON CONFLICT DO NOTHING (bulk_values syntax: op.get_bind().execute(text(...))) — use sa.table/sa.column constructs or plain SQL string. Plain SQL string with fixed values is clearest:

```python
op.execute(
    sa.text(
        "INSERT INTO dim_categorias (id, slug, nome) VALUES "
        "(1, 'saude', 'Saúde'), ... "
        "ON CONFLICT (slug) DO NOTHING"
    )
)
```

ON CONFLICT target: spec says ON CONFLICT DO NOTHING — target optional; but being explicit on slug is nice. If id conflicts... ids fixed 1..8 fresh table; fine either way. Use ON CONFLICT DO NOTHING without target? Explicit (slug) better documents intent. Hmm—if rerun with different ids for existing slugs, DO NOTHING keeps old. Fine.

- create dim_orgaos with UniqueConstraint(unidade_gestora_id, descricao), codigo unique nullable.
- create despesas_fato with FKs + 3 indexes.
- create MVs + unique indexes via op.execute(shared DDL).

downgrade(): drop indexes/views, tables in reverse dependency order.

FK: orgao_id → dim_orgaos.id ON DELETE? Keep default (NO ACTION) — dims are append-mostly. categoria_id FK RESTRICT-ish default fine.

### Now check duplicate codes across UGs in real data

Need to verify UNIQUE(codigo) globally is viable. Query:

```sql
SELECT split_part(orgao_descricao, ' - ', 1) cod, count(DISTINCT unidade_gestora_id) n
FROM despesas_staging
WHERE orgao_codigo IS NOT NULL
GROUP BY 1 HAVING count(DISTINCT unidade_gestora_id) > 1;
```

If rows appear, global unique breaks. Let me run it.

Also check codes colliding with different descriptions within same UG — shouldn't happen.

Let me also confirm: same (codigo) with DIFFERENT descricao in same UG possible? E.g., "0005 - GESTÃO E APOIO ADMINISTRATIVO" and "0005 - OUTRA COISA" in UG1 → two dim rows with same codigo — allowed under UNIQUE(ug, descricao) but violates global UNIQUE(codigo)! So even intra-UG duplicate codes break global uniqueness. Check that too.

If violations exist → deviation: UNIQUE(unidade_gestora_id, codigo) partial? Postgres unique constraint with multiple NULLs ok. I'd do UniqueConstraint(unidade_gestora_id, codigo). Document deviation with query evidence.

Let me run the checks now.

Context gathered. Before designing, I need to validate a critical assumption in the spec: `dim_orgaos.codigo` with a **global** UNIQUE constraint — real data may reuse codes across UGs (or within one UG), which would make consolidation impossible.

**Tool: bash** docker exec transparency-db-1 psql -U transparency -d transparency -c "
SELECT orgao_codigo, count(DISTINCT unidade_gestora_id) AS n_ugs, string_agg(DISTINCT unidade_gestora_id::text, ',') AS ugs
FROM despesas_staging WHERE orgao_codigo IS NOT NULL
GROUP BY orgao_codigo HAVING count(DISTINCT unidade_gestora_id) > 1 ORDER BY 1 LIMIT 15;" -c "
-- mesmo código com descrições diferentes na MESMA UG?
SELECT unidade_gestora_id, orgao_codigo, count(*) AS n_descricoes
FROM despesas_staging WHERE orgao_codigo IS NOT NULL
GROUP BY 1,2 HAVING count(*) > 1 ORDER BY 3 DESC, 1 LIMIT 10;"

---

## Assistant (general · x-preview-f-free · 12.3s)

_Thinking:_

Critical findings:
1. Codes repeat across UGs (e.g., "0001" in UG1 and UG6) — a GLOBAL UNIQUE(codigo) is impossible with real data.
2. Same code maps to MANY different descriptions within the same UG (code 14 → 542 distinct descriptions in UG1!). So even UNIQUE(ug, codigo) is impossible.

So `codigo` CANNOT be unique at all in reality. The spec's "codigo TEXT nullable UNIQUE" contradicts real data. Deviation required: no UNIQUE on codigo (just an indexed column for lookups). I'll document this clearly with the evidence above.

Wait — let me double check: code "14" with 542 different descriptions. That means orgao_descricao like "14 - <programa/projeto names>"? So the "codigo" here isn't really an organ code but a functional/programmatic code that repeats across many descriptions. Each distinct description = one dim_orgaos row, sharing codigo="14". Yes — no uniqueness possible on codigo beyond nothing. I'll create an INDEX on codigo (non-unique) for lookups and document.

Now, let me also check test_pipeline_failure.py to understand what mocks exist so pipeline change doesn't break it.

Descoberta crítica: o código se repete **entre** UGs (`0001` em UG1 e UG6) e um mesmo código mapeia para centenas de descrições distintas na mesma UG (código `14` → 542 descrições em UG1). Um global `UNIQUE(codigo)` é impossível com dados reais — vou desviar com um índice não único e documentar isso. Agora verificando os testes que tocam o pipeline:

**Tool: read** tests/test_pipeline_failure.py

---

## Assistant (general · x-preview-f-free · 88.6s)

_Thinking:_

Important: `test_erro_registrado_nao_impede_execucao_posterior` — the second part of that test (after line 116?) seems cut off. Let me check if there's more... The file shows 116 lines and ends at line 116 assert. Hmm wait, the test name says "não impede execução posterior" but only asserts the failure metrics? Line 112-116 only runs failing extraction and asserts status error. OK whatever, existing test.

Key insight: this test uses UG_FANTASMA=99 with mocked 503 → run_extraction fails → consolidar never called in failure path. Good. But note: my consolidation hook must NOT break these tests even if called — it's in success path only.

Also important: `test_pipeline.py` integration test WILL now trigger real consolidation against UG6 data after extraction succeeds. It requires internet; if API fails it skips. That's fine.

One more consideration for the pipeline hook: consolidar() with default session_factory=None uses app.core.db.SessionFactory — when called from pipeline I'll pass session_factory=session_factory so tests use the same engine. Good.

Now let me design and write everything:

### Files to create:
1. `app/analytics/__init__.py`
2. `app/analytics/models.py` — DimOrgao, DimCategoria, DespesaFato (Base) + MV core tables
3. `app/analytics/categorization.py`
4. `app/analytics/consolidation.py`
5. `app/analytics/views.py`
6. `alembic/versions/<rev>_analytics_dimensional.py`
7. `tests/test_categorization.py`
8. `tests/test_consolidation.py`

### Files to modify:
1. `app/models/__init__.py` — export analytics models
2. `app/scraper/cli.py` — add consolidate / refresh-views subcommands
3. `app/scraper/pipeline.py` — single consolidation call at end of successful extraction

Let me now write categorization.py first.

```python
"""Classificador keyword-based de despesas em categorias analíticas."""

import unicodedata

Categoria = str

REGRAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("saude", ("saude", "hospital", "farmacia", "medicamento", "atencao basica")),
    ("educacao", ("educacao", "escola", "ensino", "professor", "creche", "merenda")),
    ("infraestrutura", ("obra", "pavimentacao", "infraestrutura", "estrada", "iluminacao", "asfalto")),
    ("assistencia_social", ("social", "cras", "creas", "assistencia")),
    ("seguranca", ("seguranca", "guarda", "transito")),
    ("cultura_esporte", ("cultura", "esporte", "lazer", "turismo", "festa")),
    ("administracao", ("administrativa", "gabinete", "recursos humanos", "servicos administrativos", "pagamento", "precatorio")),
)

CATEGORIA_OUTRAS = "outras"


def _normalizar(texto: str) -> str:
    """Lowercase e remoção de acentos (NFD -> marca de diacrítico removida)."""
    sem_acento = unicodedata.normalize("NFD", texto)
    return "".join(c for c in sem_acento if not unicodedata.combining(c)).lower().strip()


def classificar(descricao: str) -> str:
    """Retorna o slug da categoria para uma descrição de órgão/despesa.
    ...
    Limitação conhecida: descrições genéricas ... caem em 'outras'...
    """
    if not descricao:
        return CATEGORIA_OUTRAS
    normalizado = _normalizar(descricao)
    for slug, palavras in REGRAS:
        if any(palavra in normalizado for palavra in palavras):
            return slug
    return CATEGORIA_OUTRAS
```

### models.py

```python
"""Modelos dimensionais analíticos (dim_orgaos, dim_categorias, despesas_fato)."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, DateTime, ForeignKey, Index, Integer, Numeric, SmallInteger, Text, UniqueConstraint, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class DimOrgao(Base):
    """Órgão/unidade orçamentária deduplicado por (UG, descrição)..."""

    __tablename__ = "dim_orgaos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    codigo: Mapped[str | None] = mapped_column(Text, nullable=True)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("unidade_gestora_id", "descricao", name="uq_dim_orgaos_ug_descricao"),
        Index("ix_dim_orgaos_codigo", "codigo"),
        Index("ix_dim_orgaos_ug", "unidade_gestora_id"),
    )
```

Wait about codigo: spec wanted UNIQUE. Real data forbids. Documented deviation: plain index.

DimCategoria:
```python
class DimCategoria(Base):
    __tablename__ = "dim_categorias"
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    nome: Mapped[str | None] = mapped_column(Text, nullable=True)
```

Spec: "id PK smallint, slug TEXT UNIQUE, nome TEXT". nome nullable? Spec doesn't say NOT NULL for nome. Seed provides nome for all. I'll make nome Text NOT NULL actually... spec literal: "slug TEXT UNIQUE, nome TEXT". Keep nullable=True to match literal spec? Hmm, seed always sets it. For safety in ORM typing use `Mapped[str | None]`. Actually cleaner to declare NOT NULL since we always seed names. Spec ambiguity — I'll go NOT NULL (nome always known), document nothing (minor).

Hmm, wait: careful with ON CONFLICT DO NOTHING seed + NOT NULL — fine.

DespesaFato:
```python
class DespesaFato(Base):
    __tablename__ = "despesas_fato"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    staging_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int] = mapped_column(Integer, nullable=False)
    orgao_id: Mapped[int] = mapped_column(ForeignKey("dim_orgaos.id"), nullable=False)
    categoria_id: Mapped[int] = mapped_column(ForeignKey("dim_categorias.id"), nullable=False)
    vlr_empenhado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_liquidado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_pago: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_despesas_fato_exercicio_mes", "exercicio", "mes"),
        Index("ix_despesas_fato_categoria_exercicio_mes", "categoria_id", "exercicio", "mes"),
        Index("ix_despesas_fato_orgao_exercicio", "orgao_id", "exercicio"),
    )
```

FK to dim_categorias.id which is SmallInteger — ForeignKey type resolution works from target column. categoria_id column type inferred SmallInteger via FK? SQLAlchemy infers type from the referenced column when using ForeignKey without explicit type. Yes.

MV tables in views.py (separate MetaData):

```python
views_metadata = MetaData()

mv_gasto_mensal = Table(
    "mv_gasto_mensal",
    views_metadata,
    Column("unidade_gestora_id", Integer, primary_key=True),
    Column("exercicio", Integer, primary_key=True),
    Column("mes", Integer, primary_key=True),
    Column("total_empenhado", Numeric(18, 2)),
    Column("total_liquidado", Numeric(18, 2)),
    Column("total_pago", Numeric(18, 2)),
    info={"readonly": True},
)
```

Should MV classes be in models.py or views.py? Views are analytic read models — put them in views.py together with DDL + refresh. Cohesive module.

DDL constants:

```python
DDL_VIEWS: dict[str, str] = {
    "mv_gasto_mensal": """
        CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_mensal AS
        SELECT f.unidade_gestora_id,
               f.exercicio,
               f.mes,
               SUM(f.vlr_empenhado) AS total_empenhado,
               SUM(f.vlr_liquidado) AS total_liquidado,
               SUM(f.vlr_pago) AS total_pago
        FROM despesas_fato f
        GROUP BY f.unidade_gestora_id, f.exercicio, f.mes
        WITH DATA
    """,
```

Hmm "WITH DATA" is default; including explicitly is clearer. But `IF NOT EXISTS` + WITH DATA fine.

```python
    "mv_gasto_categoria": """
        CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_categoria AS
        SELECT f.exercicio, f.mes, f.categoria_id, c.slug,
               SUM(...) ...
        FROM despesas_fato f JOIN dim_categorias c ON c.id = f.categoria_id
        GROUP BY f.exercicio, f.mes, f.categoria_id, c.slug
    """,
    "mv_gasto_orgao": """
        CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_orgao AS
        SELECT f.unidade_gestora_id, f.exercicio, f.orgao_id, o.codigo AS orgao_codigo, o.descricao AS orgao_descricao, SUMs
        FROM despesas_fato f JOIN dim_orgaos o ON o.id = f.orgao_id
        GROUP BY f.unidade_gestora_id, f.exercicio, f.orgao_id, o.codigo, o.descricao
    """,
}

DDL_INDICES_UNICOS: dict[str, str] = {
    "mv_gasto_mensal": "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_mensal ON mv_gasto_mensal (unidade_gestora_id, exercicio, mes)",
    "mv_gasto_categoria": "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_categoria ON mv_gasto_categoria (exercicio, mes, categoria_id)",
    "mv_gasto_orgao": "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_orgao ON mv_gasto_orgao (unidade_gestora_id, exercicio, orgao_id)",
}
```

criar_views(conn) helper used by migration & tests:

```python
async def criar_views(conn: AsyncConnection) -> None:
    for nome, ddl in DDL_VIEWS.items():
        await conn.execute(text(ddl))
    for nome, ddl in DDL_INDICES_UNICOS.items():
        await conn.execute(text(ddl))
```

Migration calls it via `await conn.run_sync(...)`? Migration env uses run_sync(run_sync_migrations) so inside upgrade() we have sync connection. op.get_bind() is sync. So criar_views should accept sync Connection? Migration context is sync-flavored (run_sync). Simplest: criar_views(bind) where bind can be sync Connection executing text(). In migration: `criar_views(op.get_bind())` — sync execute works. In async tests: need async version. Two functions or param? Make criar_views take a callable-free approach: define DDL dicts public, migration iterates op.execute, test iterates await conn.execute. Skip helper function entirely? A small helper for tests: `criar_views_async(conn)`. Hmm, keep views.py focused:

- DDL_VIEWS / DDL_INDICES_UNICOS constants
- refresh_views(session_factory=None)
- mv_* Table objects

Migration does its own loop over the constants (sync). Test does its own loop (async). Fine, no helper needed.

refresh_views implementation:

```python
async def refresh_views(session_factory=None) -> list[str]:
    factory = session_factory or SessionFactory
    engine = factory.kw["bind"]
    atualizadas = []
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        for view in DDL_VIEWS:  # order
            await conn.execute(text(f"REFRESH MATERIALIZED VIEW CONCURRENTLY {view}"))
            atualizadas.append(view)
    return atualizadas
```

Wait — engine.connect() then execution_options: In SQLAlchemy 2.0 AsyncConnection.execution_options returns Awaitable[Self]? Checking API: AsyncConnection has method `execution_options(*args, **kwargs)` documented as coroutine: "await conn.execution_options(isolation_level='AUTOCOMMIT')". Yes, that's the documented pattern for AUTOCOMMIT with asyncio.

Edge: factory.kw["bind"] — async_sessionmaker(engine, expire_on_commit=False): kw includes bind=engine and expire_on_commit. Confirmed attribute `.kw` exists on sessionmaker (it's `_maker` pattern). Yes: SessionMaker.kw is documented ("a dictionary of parameters which will be passed to the Session constructor"). Good.

But what if someone passes a factory built without bind? Not our case.

REFRESH CONCURRENTLY on non-populated MV errors — our MVs are created WITH DATA. Also empty fact table → MV populated with zero rows; unique index created on empty table fine; REFRESH CONCURRENTLY works (needs unique index, exists). 

Order of refresh irrelevant. Return list.

### consolidation.py

```python
"""Consolidação do staging flat para o modelo dimensional analítico."""

import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import literal_column, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analytics.categorization import classificar
from app.analytics.models import DespesaFato, DimCategoria, DimOrgao
from app.core.db import SessionFactory
from app.scraper.models import DespesaStaging

logger = logging.getLogger(__name__)

TAMANHO_LOTE = 1000


def _parse_orgao(orgao_descricao: str) -> tuple[str | None, str]:
    """Divide 'CODIGO - DESCRICAO' na primeira ocorrência de ' - '."""
    if " - " in orgao_descricao:
        codigo, descricao = orgao_descricao.split(" - ", 1)
        codigo = codigo.strip() or None
    else:
        codigo, descricao = None, orgao_descricao
    return codigo, descricao.strip()
```

Wait: descricao.strip() — staging values already collapsed spaces, strip harmless. But join consistency: dim_orgaos.descricao stores stripped value; the SQL join later must match. Since I do upsert dims from parsed pairs and then fetch ids via RETURNING of the upsert itself, no re-parse needed in SQL. 

Main flow:

```python
async def consolidar(session_factory=None) -> dict[str, int]:
    """Consolida despesas_staging -> dim_orgaos/dim_categorias/despesas_fato.

    Idempotente: ... segunda execução seguida devolve fatos_inseridos=0...
    """
    session_factory = session_factory or SessionFactory
    metricas = {"orgaos_novos": 0, "fatos_inseridos": 0, "fatos_atualizados": 0}

    async with session_factory() as session:
        pares = (await session.execute(
            select(
                DespesaStaging.unidade_gestora_id,
                DespesaStaging.orgao_descricao,
            ).distinct()
        )).all()

        if not pares:
            logger.info("consolidar: staging vazio, nada a fazer")
            return metricas

        mapa_categorias = dict((await session.execute(select(DimCategoria.slug, DimCategoria.id))).all())
        
        # faltando categorias? seed garante, mas defensivo: se slug não está no mapa, erro claro
        orgaos_novos = await _upsert_dim_orgaos(session, pares)
        await session.commit()
        metricas["orgaos_novos"] = orgaos_novos
        
        # resolve ids: consulta dims para os pares afetados
        ...
```

For _upsert_dim_orgaos returning full rows (id, ug, codigo, descricao) to build mapping raw_descricao→orgao_id:

```python
def _upsert_dim_orgaos_stmt(valores):
    stmt = pg_insert(DimOrgao).values(valores)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_dim_orgaos_ug_descricao",
        set_={"codigo": stmt.excluded.codigo},
    )
    inserted_flag = literal_column("(xmax = 0)")
    return stmt.returning(
        DimOrgao.id,
        DimOrgao.unidade_gestora_id,
        DimOrgao.descricao,
        inserted_flag,
    )
```

Note: DO UPDATE always fires (even same values) → xmax set → counted as updated; inserted flag False. Good for counting novos. But it also means every consolidation rewrites all dim rows (dead tuples). Could optimize with WHERE clause: set_ codigo only when different: `set_={"codigo": stmt.excluded.codigo}` add whereclause on conflict: `.on_conflict_do_update(..., where=DimOrgao.codigo.is_distinct_from(stmt.excluded.codigo))` — nice touch avoiding dead tuples when unchanged. pg_insert.on_conflict_do_update supports where (the update's WHERE). Yes parameter name `where`. I'll add it.

Chunking values lists: 1008 pairs now — single statement ok, but chunk at 1000 anyway for safety.

Build mapping: result rows (id, ug, descricao, inserted). Map key (ug, descricao)→orgao_id. Note descricao here is the PARSED description stored in dim. My pares list contains raw orgao_descricao; after parsing I know raw→(codigo, descricao_parsed); combine with returned id → mapa_orgaos[(ug, raw)] = id. Simpler: iterate parse results alongside RETURNING rows by matching (ug, descricao_parsed). Build valores list aligned with pares order; RETURNING preserves insertion order within a single statement (yes, INSERT returns rows in insert

---

## Assistant (general · x-preview-f-free · 233.3s)

_Thinking:_

Good — test_pipeline_failure.py: the second test `test_erro_registrado_nao_impede_execucao_posterior` says "After a failure, a successful execution works normally" but it only runs a failing extraction (title mismatch, whatever — not my problem, can't modify). Both tests only exercise failures → consolidar() never reached. Safe.

test_pipeline.py [INTEGRATION] will trigger consolidar() after success on real UG6 data — fine and desired.

Now let me write all the code. Plan of files:

1. `app/analytics/__init__.py` — exports
2. `app/analytics/categorization.py` — classificar + CATEGORIA keywords
3. `app/analytics/models.py` — DimOrgao, DimCategoria, DespesaFato (Base) + MV Core Tables in separate metadata
4. `app/analytics/views.py` — DDL constants, criar/garantir helper?, refresh_views
5. `app/analytics/consolidation.py` — consolidar
6. `app/models/__init__.py` — register analytics models
7. `alembic/versions/xxxx_fase2_analytics.py` — migration using views.py DDL constants
8. `app/scraper/cli.py` — add consolidate / refresh-views subcommands
9. `app/scraper/pipeline.py` — single consolidation call at end (allowed)
10. `tests/test_categorization.py`
11. `tests/test_consolidation.py`

Details for models.py:

```python
"""Modelos analíticos: dimensões, fato e materialized views read-only."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, ForeignKey, Index, Integer, MetaData, Numeric, SmallInteger, Text, text,
    Column, Table, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class DimCategoria(Base):
    """Categoria temática de despesa (seed fixo via migration)."""

    __tablename__ = "dim_categorias"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    nome: Mapped[str] = mapped_column(Text, nullable=False)


class DimOrgao(Base):
    """Órgão/unidade orçamentária derivado do staging.

    ``codigo`` NÃO é único: o portal reutiliza códigos entre descrições
    distintas e entre UGs (ex.: "14" cobre 542 descrições na UG1; "0001"
    existe na UG1 e na UG6). A identidade é (unidade_gestora_id, descricao).
    """

    __tablename__ = "dim_orgaos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    codigo: Mapped[str | None] = mapped_column(Text, nullable=True)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "unidade_gestora_id", "descricao", name="uq_dim_orgaos_ug_descricao"
        ),
        Index("ix_dim_orgaos_codigo", "codigo"),
        Index("ix_dim_orgaos_ug", "unidade_gestora_id"),
    )


class DespesaFato(Base):
    """Fato analítico de despesa, um por linha de staging."""

    __tablename__ = "despesas_fato"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    staging_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int] = mapped_column(Integer, nullable=False)
    orgao_id: Mapped[int] = mapped_column(
        ForeignKey("dim_orgaos.id"), nullable=False
    )
    categoria_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("dim_categorias.id"), nullable=False
    )
    vlr_empenhado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_liquidado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_pago: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        Index("ix_despesas_fato_exercicio_mes", "exercicio", "mes"),
        Index("ix_despesas_fato_categoria_exercicio_mes", "categoria_id", "exercicio", "mes"),
        Index("ix_despesas_fato_orgao_exercicio", "orgao_id", "exercicio"),
    )
```

MV tables:

```python
views_metadata = MetaData()

def _mv(name, *columns): ...

mv_gasto_mensal = Table(
    "mv_gasto_mensal",
    views_metadata,
    Column("unidade_gestora_id", Integer, primary_key=True),
    Column("exercicio", Integer, primary_key=True),
    Column("mes", Integer, primary_key=True),
    Column("total_empenhado", Numeric(18, 2)),
    Column("total_liquidado", Numeric(18, 2)),
    Column("total_pago", Numeric(18, 2)),
    info={"readonly": True},
)
```

Hmm wait — should MVs be in views_metadata (separate) so Base.metadata.create_all doesn't try to create them as tables? Yes. Document that.

views.py:

```python
"""DDL e refresh das materialized views analíticas."""

import logging
import time

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, async_sessionmaker

from app.core.db import SessionFactory

logger = logging.getLogger(__name__)

VIEWS = ("mv_gasto_mensal", "mv_gasto_categoria", "mv_gasto_orgao")

MV_DDL: tuple[str, ...] = (
    """
    CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_mensal AS
    SELECT unidade_gestora_id,
           exercicio,
           mes,
           SUM(vlr_empenhado) AS total_empenhado,
           SUM(vlr_liquidado) AS total_liquidado,
           SUM(vlr_pago)      AS total_pago
    FROM despesas_fato
    GROUP BY unidade_gestora_id, exercicio, mes
    """,
    ...
)

MV_UNIQUE_INDEXES: tuple[str, ...] = (
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_mensal ON mv_gasto_mensal (unidade_gestora_id, exercicio, mes)",
    ...
)
```

And functions:

```python
async def criar_views(conn: AsyncConnection) -> None:
    """Cria as materialized views e índices únicos se ainda não existirem."""
    for ddl in MV_DDL:
        await conn.execute(text(ddl))
    for ddl in MV_UNIQUE_INDEXES:
        await conn.execute(text(ddl))


async def refresh_views(session_factory=None) -> list[str]:
    factory = session_factory or SessionFactory
    engine = factory.kw["bind"]
    async with engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="AUTOMMIT")
```

wait AUTOCOMMIT. Then loop REFRESH MATERIALIZED VIEW CONCURRENTLY name; measure durations, log, return list.

Hmm — `factory.kw["bind"]`: async_sessionmaker stores init kwargs in `.kw`. SessionFactory = async_sessionmaker(engine, expire_on_commit=False) → kw = {"bind": engine, "expire_on_commit": False}. Test factories likewise created with bind keyword. To be defensive:

```python
engine = factory.kw.get("bind")
if engine is None:
    raise TypeError(...)
```

Alternatively accept engine too. Keep signature per spec: session_factory param only.

Actually cleaner alternative avoiding private-ish attr: `refresh_views(engine=None)`? Spec explicitly wrote `refresh_views(session_factory=None)`. I'll use `factory.kw.get("bind")` with fallback to default engine from app.core.db:

```python
from app.core.db import SessionFactory, engine as default_engine

async def refresh_views(session_factory=None) -> list[str]:
    factory = session_factory or SessionFactory
    engine = factory.kw.get("bind", default_engine)
```

Hmm, if someone passes a factory without bind... raise ValueError. Simple.

REFRESH CONCURRENTLY requires unique index AND cannot run inside transaction block → AUTOCOMMIT connection. Note: asyncpg + SQLAlchemy AUTOCOMMIT works via conn.execution_options.

consolidation.py:

```python
"""Consolidação do staging flat para o modelo dimensional analítico."""

import logging
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import literal_column, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analytics.categorization import CATEGORIAS_ORDEM? 
```

Let me define categorization module first:

```python
"""Classificador temático de despesas por palavras-chave na descrição do órgão.

Limitação conhecida: descrições genéricas ("DESPESAS", "ENCARGOS ESPECIAIS",
"SINOP EM MOVIMENTO") não contêm pistas lexicais e caem em ``outras``.
As regras são incrementáveis: basta estender REGRAS com novos pares
(categoria, palavras-chave).
"""

import unicodedata

ORTRAS = "outras"

REGRAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("saude", ("saude", "hospital", "farmacia", "medicamento", "atencao basica")),
    ("educacao", ("educacao", "escola", "ensino", "professor", "creche", "merenda")),
    ("infraestrutura", ("obra", "pavimentacao", "infraestrutura", "estrada", "iluminacao", "asfalto")),
    ("assistencia_social", ("social", "cras", "creas", "assistencia")),
    ("seguranca", ("seguranca", "guarda", "transito")),
    ("cultura_esporte", ("cultura", "esporte", "lazer", "turismo", "festa")),
    ("administracao", ("administrativa", "gabinete", "recursos humanos", "servicos administrativos", "pagamento", "precatorio")),
)


def _normalizar(texto: str) -> str:
    """Minúsculas sem acentos (NFD remove diacríticos combinantes)."""
    sem_acento = unicodedata.normalize("NFD", texto)
    return "".join(c for c in sem_acento if not unicodedata.combining(c)).lower().strip()


SLUGS: tuple[str, ...] = tuple(slug for slug, _ in REGRAS)


def classificar(descricao: str) -> str:
    """Retorna o slug da categoria para a descrição do órgão (pura)."""
    texto = _normalizar(descricao)
    for slug, palavras in REGRAS:
        if any(palavra in texto for palavra in palavras):
            return slug
    return ORTRAS
```

Note: "atencao basica" etc. multiword keys work since we match substring of normalized full description (spaces preserved).

Edge: description "SECRETARIA MUNICIPAL DE EDUCAÇÃO" → "educacao" ✓. Case-insensitive via lower. Accents removed.

Now consolidation:

```python
BATCH_SIZE = 1000


def _parsear_orgao(orgao_descricao: str) -> tuple[str | None, str]:
    """Divide "CODIGO - DESCRICAO" na primeira ocorrência de " - "."""
    texto = " ".join(orgao_descricao.split())
    if " - " in texto:
        codigo_bruto, descricao = texto.split(" - ", 1)
        codigo = codigo_bruto.strip() or None
        return codigo, descricao.strip()
    return None, texto
```

Wait: should I collapse whitespace again? Staging already cleaned via _clean_str at transform time, but synthetic/legacy rows may differ. Collapsing is harmless & idempotent... BUT: dim join key must be deterministic vs what we store. Since WE control both upsert values and fact resolution (both use same parse), consistency holds regardless. However idempotency across runs: same input → same parse → fine.

Hmm, careful subtlety: collapsing whitespace changes descricao vs raw staging value; that's intended normalization. But two different raw descriptions could normalize to the same dim row — fine (dedup by normalized form).

Main flow:

```python
async def consolidar(session_factory=None) -> dict[str, int]:
    """Consolida staging → dimensões + fato (idempotente).

    Métricas: {"orgaos_novos", "fatos_inseridos", "fatos_atualizados"}.
    """
    session_factory = session_factory or SessionFactory
    metricas = {"orgaos_novos": 0, "fatos_inseridos": 0, "fatos_atualizados": 0}

    async with session_factory() as session:
        pares = (await session.execute(
            select(
                DespesaStaging.unidade_gestora_id,
                DespesaStaging.orgao_descricao,
            ).distinct()
        )).all()

        if not pares:
            return metricas

        # --- dim_categorias em memória
        categorias = {slug: id_ for slug, id_ in (await session.execute(select(DimCategoria.slug, DimCategoria.id))).all()}

        # --- upsert dim_orgaos
        vistos: set[tuple[int, str]] = set()
        orgao_rows = []
        for ug_id, descricao in pares:
            chave = (ug_id, descricao)
            if chave in vistos:
                continue
            vistos.add(chave)
            codigo, desc_norm = _parsear_orgao(descricao)
            orgao_rows.append({"unidade_gestora_id": ug_id, "codigo": codigo, "descricao": desc_norm})

        for chunk in _chunks(orgao_rows, BATCH_SIZE):
            stmt = pg_insert(DimOrgao).values(chunk)
            stmt = stmt.on_conflict_do_update(
                index_elements=["unidade_gestora_id", "descricao"],
                set_={"codigo": stmt.excluded.codigo},
            )
            resultado = await session.execute(stmt.returning(DimOrgao.id, DimOrgao.codigo, DimOrgao.descricao, DimOrgao.unidade_gestora_id, inserted_flag))
```

Wait — conflict target for UniqueConstraint(ug, descricao): index_elements=[DimOrgao.unidade_gestora_id, DimOrgao.descricao] works.

Collect map {(ug, descricao_norm): orgao_id} from RETURNING. Also count inserted flags → orgaos_novos.

Then mapping raw→normalized: parse each distinct pair once, keep dict par_raw→(codigo, desc_norm); after upsert, build lookup {(ug, desc_raw): (orgao_id, categoria_slug)}. Categoria: classify(desc_raw)? or classify(desc_norm)? Same result modulo whitespace/case—classify normalizes anyway. Use raw descricao (classification normalizes internally).

Then iterate staging rows batched by id > last_id order by id limit BATCH:

```python
ultimo_id = 0
while True:
    linhas = (await session.execute(
        select(DespesaStaging).where(DespesaStaging.id > ultimo_id).order_by(DespesaStaging.id).limit(BATCH_SIZE)
    )).scalars().all()
    if not linhas:
        break
    fatos = []
    for s in linhas:
        orgao_id, categoria_id = mapa[(s.unidade_gestora_id, s.orgao_descricao)]
        fatos.append({
            "staging_key": s.natural_key,
            "unidade_gestora_id": s.unidade_gestora_id,
            "exercicio": s.exercicio,
            "mes": s.mes,
            "orgao_id": orgao_id,
            "categoria_id": categoria_id,
            "vlr_empenhado": s.vlr_empenhado,
            "vlr_liquidado": s.vlr_liquidado,
            "vlr_pago": s.vlr_pago,
            "atualizado_em": agora,
        })
        ultimo_id = s.id
    inseridos, atualizados = await _upsert_fatos(session, fatos)
    await session.commit()
    metricas["fatos_inseridos"] += inseridos
    metricas["fatos_atualizados"] += atualizados
```

_upsert_fatos similar xmax trick:

```python
stmt = pg_insert(DespesaFato).values(fatos)
stmt = stmt.on_conflict_do_update(
    index_elements=[DespesaFato.staging_key],
    set_={
        "unidade_gestora_id": stmt.excluded.unidade_gestora_id,
        "exercicio": stmt.excluded.exercicio,
        "mes": stmt.excluded.mes,
        "orgao_id": stmt.excluded.orgao_id,
        "categoria_id": stmt.excluded.categoria_id,
        "vlr_empenhado": stmt.excluded.vlr_empenhado,
        "vlr_liquidado": stmt.excluded.vlr_liquidado,
        "vlr_pago": stmt.excluded.vlr_pago,
        "atualizado_em": stmt.excluded.atualizado_em,
    },
)
resultado = await session.execute(stmt.returning(DespesaFato.id, literal_column("(xmax = 0)")))
...
```

One catch: within one INSERT VALUES batch, duplicate staging_keys would trigger "cannot affect row a second time". natural_key is UNIQUE in staging so rows are distinct — safe.

Another catch: xmax flag reliability — same approach as existing pipeline, consistent.

Also: what about fato rows whose staging line disappeared? Spec doesn't require deletion handling. Skip (documented).

Commit strategy: commit after dim upsert, then per batch. On error mid-way → partial consolidation committed; rerunnable/idempotent anyway.

Migration file: handwritten. Revision "b3e1c8a4d2f7"? Let me generate something plausible: "9c4f2ab71d5e". down_revision="572226cee469".

```python
"""analytics dimensional + categorias seed + materialized views

Revision ID: 9c4f2ab71d5e
Revises: 572226cee469
Create Date: 2026-08-21
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.analytics.views import MV_UNIQUE_INDEXES, MV_DDL

revision: str = "9c4f2ab71d5e"
down_revision: str | None = "572226cee469"


def upgrade() -> None:
    op.create_table(
        "dim_categorias",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("nome", sa.Text(), nullable=False),
        sa.UniqueConstraint("slug", name="uq_dim_categorias_slug"),
    )
    op.execute(SEED SQL)
    op.create_table("dim_orgaos", ...)
    op.create_table("despesas_fato", ..., sa.ForeignKeyConstraint(["orgao_id"], ["dim_orgaos.id"]), ...)
    indexes...
    for ddl in MV_DDL: op.execute(ddl)
    for ddl in MV_UNIQUE_INDEXES: op.execute(ddl)


def downgrade() -> None:
    for view in VIEWS: op.execute(f"DROP MATERIALIZED VIEW IF EXISTS {view}")
    drop fato indexes/table, dim_orgaos, dim_categorias
```

Seed categories ids/slugs/nomes:
1 saude Saúde
2 educacao Educação
3 infraestrutura Infraestrutura
4 assistencia_social Assistência Social
5 seguranca Segurança
6 cultura_esporte Cultura e Esporte
7 administracao Administração
8 outras Outras

ON CONFLICT DO NOTHING — spec literally says "INSERT ON CONFLICT DO NOTHING". Use `op.execute(sa.text(...))`. In migration, `sa.text` available (imported sqlalchemy as sa). 

MV DDL strings — multiline with proper columns:

mv_gasto_mensal:
```sql
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_mensal AS
SELECT f.unidade_gestora_id,
       f.exercicio,
       f.mes,
       SUM(f.vlr_empenhado) AS total_empenhado,
       SUM(f.vlr_liquidado) AS total_liquidado,
       SUM(f.vlr_pago) AS total_pago
FROM despesas_fato f
GROUP BY f.unidade_gestora_id, f.exercicio, f.mes
WITH DATA
```

WITH DATA is default; include explicit? Default is WITH DATA. Skip.

mv_gasto_categoria:
```sql
SELECT f.exercicio, f.mes, f.categoria_id, d.slug,
       SUM(...) ...
FROM despesas_fato f JOIN dim_categorias d ON d.id = f.categoria_id
GROUP BY f.exercicio, f.mes, f.categoria_id, d.slug
```

Unique index: (exercicio, mes, categoria_id). Including slug in GROUP BY is harmless (functional dependency).

mv_gasto_orgao:
```sql
SELECT f.unidade_gestora_id, f.exercicio, f.orgao_id, o.codigo AS orgao_codigo, o.descricao AS orgao_descricao, SUMs
FROM despesas_fato f JOIN dim_orgaos o ON o.id = f.orgao_id
GROUP BY f.unidade_gestora_id, f.exercicio, f.orgao_id, o.codigo, o.descricao
```

Unique index (unidade_gestora_id, exercicio, orgao_id).

Numeric sums: SUM(numeric) returns numeric with scale preserved+ — Numeric column type without precision in model is fine.

CLI additions:

```python
from app.analytics.consolidation import consolidar
from app.analytics.views import refresh_views

sub.add_parser("consolidate", help="Consolida o staging no modelo dimensional")
sub.add_parser("refresh-views", help="Atualiza as materialized views analíticas")

async def _cmd_consolidate(_: argparse.Namespace) -> int:
    metricas = await consolidar()
    print(...)
    return 0

async def _cmd_refresh_views(_: argparse.Namespace) -> int:
    atualizadas = await refresh_views()
    print(...)
    return 0
```

Pipeline change (single call):

after metrics status done, before return:
```python
try:
    await consolidar(session_factory=session_factory)
except Exception:
    logger.exception("Consolidação pós-extração falhou; staging segue como fonte da verdade")
return metrics
```

Import: top-level `from app.analytics.consolidation import consolidar` — check circularity: pipeline imports client, models, reports; analytics.consolidation imports scraper.models (module, not pipeline) → OK, no cycle.

But WAIT: conftest sets DATABASE_URL env BEFORE importing app.main — config reads env at import of app.core.db engine creation (get_settings cached). app.core.db imported when? conftest sets os.environ then imports app.main → chain creates engine with 59999. Unit tests never touch DB. Integration tests create their own engines. Fine.

Also `app/models/__init__.py` add analytics imports so alembic autogen sees them (and create_all in tests creates dims+fato):

```python
from app.analytics.models import DespesaFato, DimCategoria, DimOrgao
```

Careful: importing app.analytics.models pulls app.core.db — fine.

Now the integration test fixture needs MVs present. After `create_all`, dims+fato exist; MVs exist only if migration applied. For robustness: run criar_views(conn) — uses IF NOT EXISTS, safe. But note criar_views executes CREATE INDEX IF NOT EXISTS too. Good.

Test data design (UG_FANTASMA=98, exercicio=2098):

Rows (orgao_descricao → expected categoria):
1. "12 - SECRETARIA MUNICIPAL DE SAÚDE" → saude (also matches nothing earlier) 
2. "14 - SECRETARIA MUNICIPAL DE EDUCAÇÃO" → educacao
3. "10 - SECRETARIA MUNICIPAL DE INFRAESTRUTURA E OBRAS" → infraestrutura... wait priority: saude first — does it contain any saude keyword? No. educacao keywords? "educacao" yes! Description contains "INFRAESTRUTURA" hmm no 'educacao'. But careful: choose descriptions that isolate categories. Let me craft carefully checking against ALL rules in order:

saude kws: saude, hospital, farmacia, medicamento, atencao basica
educacao kws: educacao, escola, ensino, professor, creche, merenda
infra kws: obra, pavimentacao, infraestrutura, estrada, iluminacao, asfalto
social kws: social, cras, creas, assistencia
seguranca kws: seguranca, guarda, transito
cultura kws: cultura, esporte, lazer, turismo, festa
adm kws: administrativa, gabinete, recursos humanos, servicos administrativos, pagamento, precatorio

Test rows:
- "05 - HOSPITAL E ATENÇÃO BÁSICA" → saude ("hospital"). Check earlier rules none before saude. ✓
- "14 - ESCOLA MUNICIPAL CRECHE" → educacao ("escola","creche"); ensure no saude kw. ✓
- "10 - PAVIMENTAÇÃO E ILUMINAÇÃO DE RUAS" → infraestrutura; contains "estrada"? "PAVIMENTACAO E ILUMINACAO DE RUAS" — no "estrada"... wait "ILUMINACAO" contains... iluminacao ✓. But check "obra"? no. ✓ (also ensure no earlier category matched: "pavimentacao e iluminacao de ruas" — social? no. ok)
- "08 - CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL - CRAS" → assistencia_social ("assistencia"/"social"/"cras"). Earlier: saude? no. educacao? no. infra? no ("estrada"? "REFERENCIA" no). ✓ Also has " - " twice → parse splits at FIRST " - ": codigo="08", descricao="CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL - CRAS". Good test of first-occurrence split!
- "06 - GUARDA MUNICIPAL DE TRÂNSITO" → seguranca ("guarda","transito"). Earlier kws? none. ✓
- "02 - FESTA DO MUNICÍPIO E TURISMO" → cultura_esporte ("festa","turismo"). Earlier: "MUNICIPIO" contains... "cultura"? no. ✓ Hmm wait — does "FESTA DO MUNICÍPIO E TURISMO" contain "esporte"? no need, festa matches. ✓
- "04 - GABINETE DO PREFEITO - PRECATÓRIOS" → administracao ("gabinete","precatorio"). Earlier: saude..cultura none. ✓
- "0000 - ENCARGOS ESPECIAIS" → outras (no kw anywhere). Contains "encargos especiais" — check "social"? no. ✓ Also tests codigo "0000".
- "DESPESAS" → outras, codigo NULL (no " - "). ✓
- "9999 - AÇÕES ESTRATÉGICAS DA GUARDA" → hmm this'd be seguranca; skip extra.

Also test same descricao different UGs → distinct organs: add row with same description under a second phantom UG? Spec fixes UG_FANTASMA=98 single UG. The unique(ug,descricao) semantics get covered implicitly. Could add UG 97? Spec says UG_FANTASMA=98. Keep 98 only; cross-UG identity documented via real-data verification instead. Actually — I can still verify cross-UG within test using exercicio difference... no, organ identity keyed by ug. Skip; report covers it with real data (1008 pairs vs 994 descriptions proves cross-UG distinction).

Row counts: make ~12 staging rows total including duplicates of same org (different values) to exercise multiple facts per organ. Each staging row needs UNIQUE natural_key — compute sha256 like reports.despesas.build_natural_key with occurrence counter, or simply uuid4 hex / sequential hash. Use build_natural_key? It takes registro_normalizado + occurrence — reuse for realism: natural_key = build_natural_key(unidade_gestora_id=98, exercicio=2098, mes=1, registro_normalizado={...}, occurrence=i). Simpler: hashlib.sha256(f"teste-{i}".encode()).hexdigest(). Deterministic enough; cleanup deletes by ug/exercicio anyway. I'll use build_natural_key for convention fidelity? It's fine either way; simple sha of index keeps test focused. Use hashlib directly.

Values: Decimal amounts chosen so MV sums verifiable: e.g. rows for saude: 100.50 + 200.25 = 300.75 etc.

Assertions:
1. m1 = consolidar(factory): orgaos_novos == number of distinct parsed organs (count: let me plan exact rows below), fatos_inseridos == N rows, fatos_atualizados == 0.
2. dim_orgaos: for "DESPESAS": codigo is None; for "08 - CENTRO...": codigo=="08"; unique pair constraint respected (two rows same descricao different ug impossible here—but assert count).
3. categoria per fato == classificar(descricao).
4. m2 = consolidar(factory): fatos_inseridos==0, fatos_atualizados==N (all updated), orgaos_novos==0.
5. refresh_views(factory); query mv_gasto_mensal WHERE unidade_gestora_id=98 AND exercicio=2098 → sums equal manual aggregation; mv_gasto_categoria rows match expected slugs/sums; mv_gasto_orgao likewise.
6. UPDATE one staging row value (via UPDATE despesas_staging SET vlr_pago=X WHERE natural_key=k), consolidar again → fatos_atualizados>=1; refresh; MV reflects new sum.
7. Cleanup: delete fato/staging/dims for ug98, refresh views again.

Fixture mirrors test_pipeline style: skip if SQLAlchemyError.

For MV queries in test use the read-only Tables from app.analytics.models (validates they're queryable): select(mv_gasto_mensal).where(...).

Unit test test_categorization.py: parametrize cases:

- ("Hospital Municipal", "saude")
- ("SECRETARIA MUNICIPAL DE SAÚDE", "saude")
- ("Assistência Farmacêutica", ?) — "farmaceutica" doesn't contain "farmacia"... contains "assistencia" → assistencia_social. Interesting case documenting rule behavior; include to pin semantics.
- ("Atenção Básica", "saude")
- ("Escola Creche Merenda", "educacao")
- ("Secretaria de Educação", "educacao")
- ("Obra de Pavimentação e Asfalto", "infraestrutura")
- ("Iluminação Pública", "infraestrutura")
- ("CRAS - Centro de Referência de Assistência Social", "assistencia_social")
- ("Guarda Municipal", "seguranca")
- ("Segurança e Trânsito", "seguranca")
- ("Festa da Cultura e Lazer", "cultura_esporte")  — hmm "festa" ✓
- ("Secretaria de Esporte e Turismo", "cultura_esporte")
- ("Gabinete do Prefeito", "administracao")
- ("Pagamento de Precatórios", "administracao")
- ("Recursos Humanos", "administracao")
- ("Despesas Gerais", "outras")
- ("Sinop Em Movimento", "outras")
- ("Encargos Especiais", "outras")
- ("", "outras")

Check "Despesas Gerais": contains "gabinet..."? no. "servicos administrativos"? no. → outras ✓. Careful hidden substrings! "Despesas Gerais": "pagamento"? no. OK.
"Sinop Em Movimento" — "movimento" contains... nothing. ✓
"Encargos Especiais" — "social"? "ESPECIAIS" contains "ciais" no. ✓ Wait: does "Encargos Especiais" contain "guarda"? no. ✓

Hidden-substring trap check: "Recursos Humanos" contains "recursos humanos" ✓ adm. Also contains... "soa"... irrelevant.

Trap: word "PREFEITURA" contains? no kws. Add case ("Prefeitura Municipal", "outras") — "prefeitura" contains... "eitura"... none. ✓ Actually wait: "Prefeitura" — does it contain "eitura"→"eitura" not a keyword. ✓

Another trap: "Secretaria Municipal de Administração" → contains "administrativa"? NO — "administracao" ≠ "administrativa". Keyword list has "administrativa" and "servicos administrativos" but not plain "administracao"! So "ADMINISTRAÇÃO" → outras?! Per spec keywords exactly: administracao category keywords: administrativa, gabinete, recursos humanos, servicos administrativos, pagamento, precatorio. "Secretaria Municipal de Administração" → no match → outras. That's spec-faithful; include as pinned case? It might look like a bug. The spec is explicit; follow it exactly, mention in report. I'll include ("Secretaria Municipal de Administração", "outras") to pin actual behavior... risky if reviewer expects otherwise? Better include and document in report as spec-literal behavior. Hmm — actually I'll include it; documentation of limitation covers it.

Also "MANUTENÇÃO E GESTÃO DA SASTH" (real UG1) → "sasth"… contains? none → outras. Real distribution will show.

Now real-data expectations for final verification: classify all 1008 pairs mentally? No — script will report. Predict roughly: many "GESTÃO E MANUTENÇÃO..." → outras unless containing keywords; lots of SAÚDE ones → saude; EDUCACAO; OBRAS→infra; etc.

Ordering/priority example real: "0027 - ATENÇÃO AMBULATORIAL E HOSPITALAR ESPECIALIZADA - MAC" → hospital → saude ✓.

Now — pipeline edit. Single allowed modification. Insert after checkpoint commit & before logger.info/return? Place right before `return metrics` inside try block, after metrics["status"]="done":

```python
metrics["status"] = "done"
try:
    await consolidar(session_factory=session_factory)
except Exception:
    logger.exception("Consolidação pós-extração falhou (staging permanece a fonte da verdade)")
logger.info(...)
return metrics
```

Import at top: from app.analytics.consolidation import consolidar.

Ruff concerns: 
- line-length 100
- docstrings pt-BR required by conventions (D rules not enabled presumably; check ruff config: only line-length, target-version, isort known-third-party alembic, per-file-ignores E402. So lint rules default E/F mostly.)
- Avoid unused imports.

Alembic revision naming style: existing uses quotes single '572226cee469' lowercase snake message. Follow similar but with double quotes per newer style? Existing file uses single quotes and `str | None`. Ruff didn't complain (Q rules off). I'll write clean double quotes.

One more thing: alembic env imports app.models — I'm adding analytics models there, so autogenerate would see them; but my migration is handwritten — fine.

Potential pitfall: `pg_insert(DimOrgao).values(chunk)` where codigo None → fine.

RETURNING inserted_flag with pg_insert returning DimOrgao columns + literal — pattern proven in pipeline.

For counting: `result.all()` rows of (id, codigo, descricao, ug, inserted_flag).

Map building from returning: mapa[(ug, descricao)] = id. Plus categoria: slug→id from DimCategoria select. If dim_categorias empty (migration not applied, create_all-only scenario like unit/integration tests!) — PROBLEM: create_all creates empty dim_categorias; consolidar resolves categoria_id from table → KeyError/None → FK violation!

Handle: consolidar ensures seed exists: upsert seed rows (same fixed list) ON CONFLICT (slug) DO NOTHING at start of consolidar. This makes system robust even without migration seed and keeps migration seed (spec requires seed in migration; runtime ensure-seed is defense-in-depth). Cost negligible (8 rows). Implement SEED_CATEGORIAS constant in categorization.py? Or models? Put in categorization.py as `SEED_CATEGORIAS: tuple[tuple[int,str,str],...]` used by both migration and consolidar. Single source of truth again. 

So migration imports from app.analytics.categorization import SEED_CATEGORIAS. Nice.

But wait — migration downgrade drops tables; upgrade recreates & seeds via shared constant. Consistent.

Idempotent seed insert in consolidar:

```python
await session.execute(
    pg_insert(DimCategoria).values([{"id": i, "slug": s, "nome": n} for i, s, n in SEED_CATEGORIAS])
    .on_conflict_do_nothing(index_elements=[DimCategoria.slug])
)
await session.commit()
```

on_conflict_do_nothing with index_elements slug (unique) ✓. If table missing entirely (no migration, no create_all) → OperationalError → caller logs. Acceptable.

Then load slugs→ids fresh after seed.

Now think about "atualizado" counting semantics for facts: every re-run updates all rows (DO UPDATE always fires). Second-run metrics: fatos_atualizados=N. Spec: "rodar 2x → segunda passada 0 inseridos" ✓ (updates counted separately).

Efficiency thought: could skip update when values unchanged via WHERE clause in DO UPDATE (e.g. IS DISTINCT FROM). Nice touch: add `where=` to on_conflict_do_update so unchanged rows don't bump xmax/atualizado_em:

```python
.on_conflict_do_update(..., set_={...}, where=(pg_stmt.excluded.vlr_empenhado != DespesaFato.vlr_empenhado) | ...)
```

Hmm complexity: comparing all value cols. Benefit: true "changed" counting + less bloat. Risk: subtle bugs. The pipeline precedent updates unconditionally. Keep unconditional for consistency & simplicity; metrics mean "rows processed via update path". Report notes this.

Chunk helper:

```python
def _chunks(seq: list[dict], size: int) -> Iterator[list[dict]]: ...
```

Or inline slicing loops. Write tiny local generator.

Now refresh_views engine extraction: `factory.kw.get("bind")` — for async_sessionmaker(engine,...). If None → fall back to default engine import. Implementation:

```python
from app.core.db import SessionFactory
from app.core.db import engine as engine_padrao

async def refresh_views(session_factory=None) -> list[str]:
    factory = session_factory or SessionFactory
    engine = factory.kw.get("bind") or engine_padrao
```

Hmm "or" wrong (engine truthy always, fine). If factory lacks bind → uses default — surprising but acceptable? Better explicit: raise ValueError if missing AND no default? Honestly default fallback is pragmatic. But subtle bug risk in tests: factory built with bind → correct engine. CLI: no factory → default. OK.

Timing: wrap each refresh with time.perf_counter; log INFO duration; return names refreshed.

AUTOCOMMIT: 
```python
async with engine.connect() as conn:
    await conn.execution_options(isolation_level="AUTOCOMMIT")
    for nome in VIEWS:
        inicio = time.perf_counter()
        await conn.execute(text(f"REFRESH MATERIALIZED VIEW CONCURRENTLY {nome}"))
```

f-string SQL with fixed tuple VIEWS — safe (no user input). Ruff S608 off by default anyway.

Views read-only Table definitions — also give them lightweight mapped classes? Spec allows either info={"readonly": True} OR simple class. Core Table + info is cleanest; ORM select(table) yields Rows. Decision made.

Wait, one more consideration on views_metadata separation: refresh_views/criar_views reference despesas_fato etc. by raw SQL names — independent of metadata. Good.

Integration test must also handle: dims/fato tables exist (create_all), MVs ensured (criar_views). Then cleanup BEFORE inserting synthetic rows: delete from despesas_fato/staging where ug=98 exercicio=2098 (fato also by ug+exercicio), delete dim_orgaos where ug=98. After: same cleanup + refresh views (restore MV correctness for real data).

Also delete extracao artifacts? consolidar doesn't write execucoes. Fine.

Natural keys synthetic: sha256(f"synthetic-{i}") — collision-proof vs real keys (different content). Cleanup by ug/exercicio removes them anyway.

Let me now also decide dim_orgaos upsert conflict target via constraint columns: on_conflict_do_update(index_elements=["unidade_gestora_id", "descricao"]) — passing strings works? index_elements accepts column names as strings? In SQLAlchemy dialect postgresql insert: index_elements accepts sequence of strings (column names) or Column objects. Yes, strings supported.

set_={"codigo": stmt.excluded.codigo} — updates code if parse changes. 

Returning includes descricao & ug to rebuild map — plus inserted flag.

Edge: two distinct raw descriptions normalizing to SAME normalized descricao within same UG (whitespace variants): dedupe by normalized key BEFORE upsert (dict keyed by (ug, desc_norm)) keeping FIRST raw's parse — subsequent identical norms skipped. Map raw→norm recorded for every raw variant. 

Implementation:

```python
brutos: dict[tuple[int, str], tuple[str | None, str]] = {}
for ug, desc_raw in pares:
    codigo, desc_norm = _parsear_orgao(descricao)
    chave_dim = (ug, desc_norm)
    brutos.setdefault((ug, desc_raw), (codigo, desc_norm))  # hmm need norm per raw
    if chave_dim not in dim_rows_index:
        dim_rows_index[chave_dim] = {...}
```

Simpler: 
```python
dim_por_chave: dict[tuple[int, str], dict] = {}   # (ug, desc_norm) -> valores
raw_para_dim: dict[tuple[int, str], tuple[int, str]] = {}  # (ug, desc_raw) -> chave_dim
for ug_id, desc_raw in pares:
    codigo, desc_norm = _parsear_orgao(desc_raw)
    chave = (ug_id, desc_norm)
    raw_para_dim[(ug_id, desc_raw)] = chave
    if chave not in dim_por_chave:
        dim_por_chave[chave] = {"unidade_gestora_id": ug_id, "codigo": codigo, "descricao": desc_norm}
```

Upsert rows = list(dim_por_chave.values()). After RETURNING: mapa

---

## Assistant (general · x-preview-f-free · 270.7s)

_Thinking:_

The tool results are in. Let me recap where I am:

1. I've read all the relevant files: pyproject.toml, config.py, scraper/models.py, pipeline.py, cli.py, core/db.py, alembic/env.py, the existing migration, app/models/__init__.py, test_pipeline.py, conftest.py, reports/despesas.py, test_pipeline_failure.py.
2. I ran DB queries that revealed:
   - Codes repeat across UGs (`0001` in UG1 and UG6) — global UNIQUE(codigo) impossible
   - Same code maps to many descriptions within same UG (code `14` → 542 descriptions in UG1) — even UNIQUE(ug, codigo) impossible
   - So deviation: non-unique index on codigo
3. Real data: 1008 distinct (UG, descricao) pairs, 994 distinct descriptions; "DESPESAS" exists without " - " separator.
4. 26 tests currently pass.
5. Alembic is at head 572226cee469.

I was in the middle of writing my implementation plan. Let me now proceed to write all the files:

### Files to create:
1. `app/analytics/__init__.py`
2. `app/analytics/models.py` — DimOrgao, DimCategoria, DespesaFato
3. `app/analytics/categorization.py`
4. `app/analytics/views.py` — MV DDL constants, Core Table definitions, refresh_views
5. `app/analytics/consolidation.py`
6. `alembic/versions/<rev>_analytics_dimensional.py`
7. `tests/test_categorization.py`
8. `tests/test_consolidation.py`

### Files to modify:
1. `app/models/__init__.py` — export analytics models (needed by create_all in tests)
2. `app/scraper/cli.py` — add consolidate / refresh-views subcommands
3. `app/scraper/pipeline.py` — single consolidation call at end of successful extraction

Key design decisions from my analysis:

**Migration**: handwritten revision with down_revision="572226cee469", creates dim_categorias (+seed), dim_orgaos, despesas_fato (+3 indexes), then MVs + unique indexes via op.execute on shared DDL constants imported from app.analytics.views. Downgrade drops everything in reverse order.

Wait — one consideration about importing app.analytics.views in the migration: alembic env.py imports app.models which will import app.analytics.models. The migration file importing app.analytics.views for DDL constants is fine since views.py imports only sqlalchemy + app.core.db. No circularity: views.py doesn't import models.py stuff except... let me keep views.py self-contained: it defines its own MetaData + Table objects, DDL constants, refresh_views. It imports SessionFactory from app.core.db. No import of analytics.models needed. Good, no cycles.

**MV tables**: separate MetaData (`views_metadata`) so Base.metadata.create_all never tries to CREATE TABLE a materialized view. Marked info={"readonly": True}.

**refresh_views**: extract engine via factory.kw["bind"], AUTOCOMMIT isolation (REFRESH CONCURRENTLY can't run inside transaction block).

**consolidar**: 
- select distinct (ug, orgao_descricao) pairs
- parse in Python (split " - " first occurrence; empty code → None)
- upsert dim_orgaos ON CONFLICT (ug, descricao) DO UPDATE SET codigo WHERE distinct from excluded, RETURNING id, ug, descricao, (xmax=0) → count novos, build map raw→orgao_id
- load dim_categorias slug→id map; classify each distinct raw description → categoria_id
- batch-load staging rows (keyset pagination on id, TAMANHO_LOTE=1000), join orgao_id/categoria_id via Python maps, pg_insert DespesaFato ON CONFLICT (staging_key) DO UPDATE values+atualizado_em WHERE changed?, RETURNING (xmax=0) flags → inseridos/atualizados

For the fato upsert WHERE clause: use `.where(...)` on conflict update comparing values to avoid dead tuples when unchanged? But metrics need fatos_atualizados count — if we skip unchanged rows, atualizados counts only real changes. That's semantically nicer ("valores podem ser corrigidos"). Hmm, but spec says second run → 0 inseridos; doesn't specify atualizados. With WHERE-distinct approach: second run atualizados=0 too (cleaner idempotency proof). Without WHERE: segunda run atualizados=all rows. The test asserts "segunda execução → 0 inseridos". I'll go WITH the WHERE clause (only touch changed rows) — better semantics: fatos_atualizados = rows actually corrected. And test can assert segunda passada has 0 inseridos AND 0 atualizados (stronger). 

Comparing numerics in the DO UPDATE WHERE: `WHERE (despesas_fato.vlr_empenhado, despesas_fato.vlr_liquidado, despesas_fato.vlr_pago) IS DISTINCT FROM (excluded..., ..., ...)`. With SQLAlchemy: 

```python
from sqlalchemy import tuple_
.on_conflict_do_update(
    index_elements=[DespesaFato.staging_key],
    set_={...},
    where=tuple_(DespesaFato.vlr_empenhado, DespesaFato.vlr_liquidado, DespesaFato.vlr_pago).is_distinct_from(
        tuple_(stmt.excluded.vlr_empenhado, stmt.excluded.vlr_liquidado, stmt.excluded.vlr_pago)
    ),
)
```

tuple_().is_distinct_from() — supported in SQLAlchemy 2.0. Also should include orgao_id/categoria_id changes? If a description gets reclassified or organ re-dedup'd, fact should follow. Include orgao_id, categoria_id in comparison too:

```python
where=tuple_(DespesaFato.orgao_id, DespesaFato.categoria_id, DespesaFato.vlr_empenhado, DespesaFato.vlr_liquidado, DespesaFato.vlr_pago)
    .is_distinct_from(tuple_(stmt.excluded.orgao_id, ...))
```

Good.

xmax trick caveat: rows matched but skipped by WHERE don't get updated → xmax untouched → they're not counted at all (not inserted, not updated). Correct.

One subtlety on the xmax trick with ON CONFLICT DO UPDATE + RETURNING: verified pattern used in existing pipeline (_upsert_page), so consistent.

Another subtlety: pg_insert(DimOrgao).values(valores) where valores includes codigo=None — fine.

ON CONFLICT constraint reference: use constraint name "uq_dim_orgaos_ug_descricao" via index_elements=[DimOrgao.unidade_gestora_id, DimOrgao.descricao] — either works. index_elements more ORM-idiomatic, matches pipeline style.

**Categorization**: as planned with REGRAS tuple, unicodedata NFD normalization, docstring documenting limitation.

**CLI**: add subparsers consolidate + refresh-views; handlers call consolidar()/refresh_views() printing results.

**Pipeline hook**: after final commit & metrics status done, before return:

```python
try:
    await consolidar(session_factory=session_factory)
except Exception:
    logger.exception(...)
```

Import consolidar at module top (no circularity: consolidation imports scraper.models not pipeline).

Wait — check: does anything in analytics import pipeline? No. OK top-level import fine.

But careful with unit tests: tests/conftest sets DATABASE_URL to port 59999 (dead) BEFORE importing app.main. app.core.db engine is created lazily-ish at import (create_async_engine doesn't connect). Fine.

test_pipeline_failure: extraction fails (503) → consolidar never reached. ✓

test_pipeline [INTEGRATION]: success path → consolidar runs against real staging data (UG6/2024/01 just re-extracted + whatever else in staging). This adds ~seconds runtime, harmless. Metrics assertions unaffected. ✓

Hmm wait, one thing: test_pipeline deletes UG6/2024/01 rows from staging first. If fato already has those staging_keys from earlier real data... after deletion+re-extraction, natural_keys are deterministic (hash of content+occurrence) so same keys return → upsert updates. But if the API returns slightly different values now, some old fato staging_keys may vanish from staging — orphaned facts remain (staging is source of truth; orphans possible if source removes lines). Acceptable: consolidation is additive/upsert; no delete step specified. Fine.

Also: consolidar() called inside test_pipeline's run_extraction uses session_factory passed → same engine → dims created via create_all fixture. MVs might not exist during that test's consolidation? consolidar doesn't touch views. ✓ Only refresh_views does.

**Integration test for consolidation** (tests/test_consolidation.py):

```python
INTEGRATION_DB_URL = "...5433/transparency"
UG_FANTASMA = 98
EXERCICIO = 2098
MES = 7

CLEAN_STAGING = DELETE FROM despesas_staging WHERE unidade_gestora_id=98 AND exercicio=2098
CLEAN_FATO = DELETE FROM despesas_fato WHERE unidade_gestora_id=98 AND exercicio=2098
CLEAN_DIMS = DELETE FROM dim_orgaos WHERE unidade_gestora_id=98
```

Fixture:
- engine create_async_engine(5433)
- try: create_all; ensure MVs exist (loop DDL_VIEWS + indices execute); clean synthetic rows
- except SQLAlchemyError: skip
- yield factory
- finally: cleanup again + refresh_views to restore MVs consistency; dispose

Synthetic rows: build helper making staging rows with unique natural_keys. Cover:
- "0001 - AÇÃO LEGISLATIVA"? wait that classifies outras. Let me design rows per category:
  - saude: "0025 - VIGILÂNCIA EM SAÚDE" (accent+case test embedded)
  - educacao: "0014 - EDUCANDO PARA O FUTURO"? contains "educa"... keyword "educacao" substring of "educando"? e-d-u-c-a-n-d-o vs "educacao" — no. Use "SECRETARIA MUNICIPAL DE EDUCAÇÃO" → "educacao" ✓
  - infraestrutura: "SECRETARIA DE OBRAS E PAVIMENTAÇÃO" → obra ✓
  - assistencia_social: "CRAS - CENTRO DE REFERÊNCIA..." hmm contains "cras" ✓ (also " - " split: codigo="CRAS", descricao rest — good edge case for parse!) Actually "CRAS - CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL" → codigo="CRAS", matches assistencia via cras/social.
  - seguranca: "GUARDA MUNICIPAL" → guarda ✓ (no " - ")
  - cultura_esporte: "DEPARTAMENTO DE CULTURA E ESPORTE" ✓ (no " - ")
  - administracao: "0001 - SENTENÇAS JUDICIAIS E PRECATÓRIOS" → precatorio ✓
  - outras: "DESPESAS" (no " - ", generic) ✓ and maybe "0000 - ENCARGOS ESPECIAIS" → outras ✓

Rows: 10 staging rows across 2 months (mes 7 and 8) so mv sums per month meaningful. Values chosen for exact sum assertions (Decimal).

Assertions:
1. metricas1: orgaos_novos == number of distinct parsed organs; fatos_inseridos == total rows; 
   Distinct organs: each distinct (ug98, descricao): 
   - "0025 - VIGILÂNCIA EM SAÚDE"
   - "SECRETARIA MUNICIPAL DE EDUCAÇÃO"
   - "SECRETARIA DE OBRAS E PAVIMENTAÇÃO"
   - "CRAS - CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL"
   - "GUARDA MUNICIPAL"
   - "DEPARTAMENTO DE CULTURA E ESPORTE"
   - "0001 - SENTENÇAS JUDICIAIS E PRECATÓRIOS"
   - "DESPESAS"
   - "0000 - ENCARGOS ESPECIAIS"
   = 9 organs, 10 fatos (one organ repeats in 2 months).
2. DB checks: dim row with codigo NULL exists for DESPESAS/GUARDA/etc; dim with codigo "0025"; UNIQUE(ug,descricao).
3. Fatos have expected categoria_ids (join dim_categorias by slug per classificar expectation).
4. Second consolidar(): orgaos_novos=0, fatos_inseridos=0, fatos_atualizados=0.
5. refresh_views(factory) → query mv_gasto_mensal for ug=98: exact Decimal sums per month; mv_gasto_categoria rows match expected category sums; mv_gasto_orgao has orgao_codigo/descricao.
6. Update one staging row's vlr_pago (UPDATE ... WHERE natural_key=X), reconsolidar → fatos_atualizados==1, new value in fato, mv refreshed reflects delta.
7. Cleanup (fixture teardown).

MVs exist check in fixture: execute DDL_VIEWS dict + unique indexes (IF NOT EXISTS safe).

Note: refresh_views needs populated MVs — they are (created WITH DATA).

Edge: REFRESH CONCURRENTLY requires unique index — created right after creation. ✓

For querying MVs in test use the Core Table objects from views.py: select(mv_gasto_mensal).where(mv_gasto_mensal.c.unidade_gestora_id == 98). Nice — also validates the readonly table mappings work for future ORM queries.

**Unit test categorization** (tests/test_categorization.py):

```python
@pytest.mark.parametrize("descricao,esperado", [
    ("Secretaria Municipal de Saúde", "saude"),
    ("HOSPITAL E MATERNIDADE", "saude"),
    ("Atenção Básica", "saude"),
    ("ASSISTÊNCIA FARMACÊUTICA", ...)  # hmm this hits assistencia_social per rules
```

Careful: "Assistência Farmacêutica": normalized "assistencia farmaceutica"; saude keywords none match ("farmacia" not substring of "farmaceutica"); assistencia_social "assistencia" matches → assistencia_social. Per spec keywords that's correct behavior. Include as documented quirk? It demonstrates priority/fallthrough. I'll include it as assistencia_social with comment-free parametrize (ids make intent visible). Actually adding a case documenting known limitation is valuable; do it.

Cases:
- saude: "Secretaria Municipal de Saúde", "Hospital de Câncer", "Farmácia Básica", "ATENÇÃO BÁSICA"
- educacao: "Secretaria de Educação", "Escola Municipal", "Creche Comunitária", "Merenda Escolar" (merenda before escola? both educacao anyway), "Professores" (professor substring ✓)
- infraestrutura: "Secretaria de Obras", "Pavimentação Asfáltica" (pavimentacao matches first in rule list order... within-rule any() — order within rule irrelevant), "Iluminação Pública"
- assistencia_social: "CRAS Centro de Referência", "CREAS", "Assistência Social"
- seguranca: "Guarda Municipal", "Segurança Pública", "Trânsito"
- cultura_esporte: "Departamento de Cultura", "Esporte e Lazer", "Turismo", "Festa do Município"
- administracao: "Gabinete do Prefeito", "Recursos Humanos", "Pagamento de Pessoal", "Precatórios", "Serviços Administrativos"
- outras: "Despesas", "Encargos Especiais", "Sinop em Movimento", ""
- accent/case: "SAÚDE", "Educação", "TRÂNSITO" etc.

Priority test: something matching multiple categories, e.g. "Escola de Saúde"? saude checked first → saude. Wait "escola" (educacao) and "saude" (saude) — priority order says saude wins. Test documents priority. Another: "Guarda de Trânsito" → seguranca either way. Use "Posto de Saúde na Escola" → saude (priority over educacao). 

Now **migration file**: 

revision = "b41c9f7e2d30" (random hex12). down_revision = "572226cee469".

upgrade():
```python
op.create_table(
    "dim_categorias",
    sa.Column("id", sa.SmallInteger(), primary_key=True),
    sa.Column("slug", sa.Text(), nullable=False, unique=True)... 
```

Handwritten op.create_table with constraints as objects:

```python
op.create_table(
    "dim_categorias",
    sa.Column("id", sa.SmallInteger(), nullable=False),
    sa.Column("slug", sa.Text(), nullable=False),
    sa.Column("nome", sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("slug", name="uq_dim_categorias_slug"),
)

op.execute(sa.text(INSERT seed))
```

Seed SQL single statement:
```sql
INSERT INTO dim_categorias (id, slug, nome) VALUES
(1,'saude','Saúde'),
(2,'educacao','Educação'),
(3,'infraestrutura','Infraestrutura'),
(4,'assistencia_social','Assistência Social'),
(5,'seguranca','Segurança'),
(6,'cultura_esporte','Cultura e Esporte'),
(7,'administracao','Administração'),
(8,'outras','Outras')
ON CONFLICT DO NOTHING
```

Spec: INSERT ON CONFLICT DO NOTHING ✓.

dim_orgaos:
```python
op.create_table(
    "dim_orgaos",
    sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
    sa.Column("codigo", sa.Text(), nullable=True),
    sa.Column("descricao", sa.Text(), nullable=False),
    sa.Column("unidade_gestora_id", sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("unidade_gestora_id", "descricao", name="uq_dim_orgaos_ug_descricao"),
)
op.create_index("ix_dim_orgaos_codigo", "dim_orgaos", ["codigo"])
```
(deviation: NON-unique index on codigo — documented.)

Should I add unique on codigo anyway per spec? NO — real data violates it (proven above); migration would fail on consolidation insert. Document deviation prominently.

despesas_fato:
```python
op.create_table(
    "despesas_fato",
    sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column("staging_key", sa.Text(), nullable=False),
    sa.Column("unidade_gestora_id", sa.Integer(), nullable=False),
    sa.Column("exercicio", sa.Integer(), nullable=False),
    sa.Column("mes", sa.Integer(), nullable=False),
    sa.Column("orgao_id", sa.Integer(), nullable=False),
    sa.Column("categoria_id", sa.SmallInteger(), nullable=False),
    sa.Column("vlr_empenhado", sa.Numeric(18, 2), nullable=False),
    sa.Column("vlr_liquidado", sa.Numeric(18, 2), nullable=False),
    sa.Column("vlr_pago", sa.Numeric(18, 2), nullable=False),
    sa.Column("atualizado_em", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("staging_key", name="uq_despesas_fato_staging_key"),
    sa.ForeignKeyConstraint(["orgao_id"], ["dim_orgaos.id"], name="fk_despesas_fato_orgao"),
    sa.ForeignKeyConstraint(["categoria_id"], ["dim_categorias.id"], name="fk_despesas_fato_categoria"),
)
op.create_index(...) x3
```

Then MVs:
```python
for ddl in DDL_VIEWS.values():
    op.execute(sa.text(ddl))
for ddl in DDL_INDICES_UNICOS.values():
    op.execute(sa.text(ddl))
```

downgrade():
```python
for view in reversed(list(DDL_VIEWS)): drop index then DROP MATERIALIZED VIEW IF EXISTS
op.drop_table("despesas_fato") etc reverse order
```

DROP MATERIALIZED VIEW IF EXISTS + DROP INDEX IF EXISTS.

**app/models/__init__.py**: add imports of DimOrgao, DimCategoria, DespesaFato + __all__. (create_all then builds dims+fat in integration fixtures.)

**Ordering of work**:
1. categorization.py
2. models.py
3. views.py
4. consolidation.py
5. __init__.py analytics
6. app/models/__init__.py edit
7. migration
8. cli.py edits
9. pipeline.py hook
10. ruff
11. alembic upgrade head; downgrade -1; upgrade head
12. tests write
13. pytest full
14. real-data verification script (consolidar on UG1/UG6, metrics, category distribution, view samples, idempotency)

Let me now write all files. Start with the analytics package files in parallel-ish (separate write calls).

categorization.py — full text:

```python
"""Classificador keyword-based de descrições de órgãos em categorias analíticas.

Regras simples e incrementáveis: cada categoria tem uma tupla de palavras-chave
avaliadas por substring sobre a descrição normalizada (minúsculas, sem
acentos). A ordem das regras define a prioridade — a primeira categoria com
qualquer palavra-chave presente vence.

Limitação conhecida: descrições genéricas (ex.: ``ENCARGOS ESPECIAIS``,
``DESPESAS``) não contêm pistas lexicais e caem em ``outras``. Novas palavras
ou categorias são adicionadas estendendo :data:`REGRAS`.
"""

import unicodedata


CATEGORIA_OUTRAS = "outras"

REGRAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("saude", ("saude", "hospital", "farmacia", "medicamento", "atencao basica")),
    ("educacao", ("educacao", "escola", "ensino", "professor", "creche", "merenda")),
    (
        "infraestrutura",
        ("obra", "pavimentacao", "infraestrutura", "estrada", "iluminacao", "asfalto"),
    ),
    ("assistencia_social", ("social", "cras", "creas", "assistencia")),
    ("seguranca", ("seguranca", "guarda", "transito")),
    ("cultura_esporte", ("cultura", "esporte", "lazer", "turismo", "festa")),
    (
        "administracao",
        (
            "administrativa",
            "gabinete",
            "recursos humanos",
            "servicos administrativos",
            "pagamento",
            "precatorio",
        ),
    ),
)


def _normalizar(texto: str) -> str:
    """Minúsculas sem acentos (NFD descarta marcas diacríticas)."""
    decomposto = unicodedata.normalize("NFD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower()


def classificar(descricao: str) -> str:
    """Retorna o slug da categoria para a descrição de um órgão/projeto.

    Comparação case/acento-insensitive por substring, respeitando a ordem de
    prioridade de :data:`REGRAS`; sem correspondência, ``outras``.
    """
    normalizado = _normalizar(descricao)
    for slug, palavras_chave in REGRAS:
        if any(palavra in normalizado for palavra in palavras_chave):
            return slug
    return CATEGORIA_OUTRAS
```

models.py:

```python
"""Modelos dimensionais da camada analítica.

Star-schema mínimo consultado pelo agente IA: ``dim_categorias`` (seed fixo),
``dim_orgaos`` (dedup por UG+descrição) e ``despesas_fato`` (1 linha por linha
de staging, referenciada por ``staging_key``).
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class DimCategoria(Base):
    """Categoria analítica fixa (seed via migration; slugs estáveis)."""

    __tablename__ = "dim_categorias"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    nome: Mapped[str] = mapped_column(Text, nullable=False)


class DimOrgao(Base):
    """Órgão deduplicado por (unidade_gestora_id, descricao).

    Mesma descrição em UGs diferentes = órgãos distintos. O código extraído do
    prefixo ``CODIGO - `` NÃO é único na prática (o mesmo código cobre centenas
    de descrições distintas dentro da própria UG — ver relatório da Fase 2),
    por isso recebe apenas índice comum para busca.
    """

    __tablename__ = "dim_orgaos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    codigo: Mapped[str | None] = mapped_column(Text, nullable=True)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "unidade_gestora_id", "descricao", name="uq_dim_orgaos_ug_descricao"
        ),
        Index("ix_dim_orgaos_codigo", "codigo"),
    )


class DespesaFato(Base):
    """Fato analítico derivado do staging (1:1 por ``natural_key``)."""

    __tablename__ = "despesas_fato"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    staging_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int] = mapped_column(Integer, nullable=False)
    orgao_id: Mapped[int] = mapped_column(
        ForeignKey("dim_orgaos.id"), nullable=False
    )
    categoria_id: Mapped[int] = mapped_column(
        ForeignKey("dim_categorias.id"), nullable=False
    )
    vlr_empenhado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_liquidado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_pago: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        Index("ix_despesas_fato_exercicio_mes", "exercicio", "mes"),
        Index("ix_despesas_fato_categoria_exercicio_mes", "categoria_id", "exercicio", "mes"),
        Index("ix_despesas_fato_orgao_exercicio", "orgao_id", "exercicio"),
    )
```

views.py:

```python
"""Materialized views analíticas: definição, modelos read-only e refresh."""

from sqlalchemy import (
    Column, Integer, MetaData, Numeric, Table, Text, text,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import SessionFactory

ORDENACAO_VIEWS: tuple[str, ...] = ("mv_gasto_mensal", "mv_gasto_categoria", "mv_gasto_orgao")

DDL_VIEWS: dict[str, str] = {...}
DDL_INDICES_UNICOS: dict[str, str] = {...}

views_metadata = MetaData()

mv_gasto_mensal = Table(...)
...

async def refresh_views(session_factory: async_sessionmaker[AsyncSession] | None = None) -> list[str]:
    """REFRESH MATERIALIZED VIEW CONCURRENTLY nas três views analíticas."""
    factory = session_factory or SessionFactory
    engine = factory.kw["bind"]
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        for nome in ORDENACAO_VIEWS:
            await conn.execute(text(f"REFRESH MATERIALIZED VIEW CONCURRENTLY {nome}"))
    return list(ORDENACAO_VIEWS)
```

Type of engine: factory.kw["bind"] typed Any — fine.

consolidation.py:

```python
"""Consolidação staging -> modelo dimensional (dims + fatos). Idempotente."""

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import literal_column, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analytics.categorization import classificar
from app.analytics.models import DespesaFato, DimCategoria, DimOrgao
from app.core.db import SessionFactory
from app.scraper.models import DespesaStaging

logger = logging.getLogger(__name__)

TAMANHO_LOTE = 1000


def _parse_orgao(orgao_descricao: str) -> tuple[str | None, str]:
    """Separa ``CODIGO - DESCRICAO`` na primeira ocorrência de `` - ``.

    Sem separador (ou código vazio), o código é ``None`` e a descrição é a
    própria string — espelha a coluna gerada ``orgao_codigo`` do staging.
    """
    if " - " in orgao_descricao:
        bruto, descricao = orgao_descricao.split(" - ", 1)
        return (bruto.strip() or None), descricao.strip()
    return None, orgao_descricao.strip()


def _now() -> datetime:
    return datetime.now(UTC)


async def _resolver_orgaos(session, pares) -> dict[tuple[int, str], int]:
    ...
```

Let me write it linearly instead of over-decomposing:

```python
async def consolidar(session_factory: async_sessionmaker[AsyncSession] | None = None) -> dict[str, int]:
    """Consolida ``despesas_staging`` nas dimensões e no fato analítico.

    Etapas: upsert de ``dim_orgaos`` a partir dos pares distintos
    (UG, descrição) → classificação das descrições em Python → upsert de
    ``despesas_fato`` por ``staging_key`` (valores corrigíveis).

    Idempotente: numa segunda execução sem dados novos nada é inserido nem
    atualizado (o UPDATE só dispara quando algum valor muda).

    Retorna métricas ``{"orgaos_novos", "fatos_inseridos", "fatos_atualizados"}``.
    """
    session_factory = session_factory or SessionFactory
    metricas = {"orgaos_novos": 0, "fatos_inseridos": 0, "fatos_atualizados": 0}

    async with session_factory() as session:
        pares = (
            await session.execute(
                select(DespesaStaging.unidade_gestora_id, DespesaStaging.orgao_descricao).distinct()
            )
        ).all()
        if not pares:
            logger.info("consolidar: staging vazio — nada a fazer")
            return metricas

        mapa_categorias: dict[str, int] = dict(
            (await session.execute(select(DimCategoria.slug, DimCategoria.id))).all()
        )

        metricas["orgaos_novos"] = await _upsert_dim_orgaos(session, pares)
        mapa_orgaos = await _mapear_orgaos(session, pares)

        await session.commit()  # dims visíveis antes do loop de fatos
        metricas["fatos_inseridos"], metricas["fatos_atualizados"] = await _upsert_fatos(
            session, mapa_orgaos, mapa_categorias
        )
        await session.commit()

    logger.info(
        "consolidação concluída: órgãos novos=%d, fatos inseridos=%d, atualizados=%d",
        ...
    )
    return metricas
```

_upsert_dim_orgaos:

```python
async def _upsert_dim_orgaos(session: AsyncSession, pares: Sequence[Row]) -> int:
    """Upsert de órgãos distintos; retorna quantos foram criados agora."""
    valores = [
        {"unidade_gestora_id": ug, "codigo": codigo, "descricao": descricao}
        for ug, bruto in pares
        for codigo, descricao in [_parse_orgao(bruto)]
    ]
    criados = 0
    for inicio in range(0, len(valores), TAMANHO_LOTE):
        lote = valores[inicio : inicio + TAMANHO_LOTE]
        stmt = pg_insert(DimOrgao).values(lote)
        stmt = stmt.on_conflict_do_update(
            index_elements=[DimOrgao.unidade_gestora_id, DimOrgao.descricao],
            set_={"codigo": stmt.excluded.codigo},
            where=DimOrgao.codigo.is_distinct_from(stmt.excluded.codigo),
        )
        resultado = await session.execute(stmt.returning(literal_column("(xmax = 0)")))
        criados += sum(bool(novo) for (novo,) in resultado.all())
    return criados
```

Hmm wait — `set_={"codigo": stmt.excluded.codigo}` referencing stmt inside its own definition: pipeline does exactly this (stmt defined, then set_ references stmt.excluded) — works because stmt variable assigned before .on_conflict_do_update call evaluates set_ dict lazily? In pipeline: `stmt = stmt.on_conflict_do_update(index_elements=[...], set_={...: stmt.excluded...})` — stmt.excluded accessed during construction of set_ dict, stmt still refers to previous value (the plain insert). Same trick here. ✓

List comprehension with inner `for codigo, descricao in [_parse_orgao(bruto)]` — clever but maybe less readable; use explicit loop. Ruff might flag complexity; keep explicit loops for clarity.

_mapear_orgaos: after upsert, fetch ids for parsed pairs:

```python
async def _mapear_orgaos(session, pares) -> dict[tuple[int, str], int]:
    """Mapa (ug, orgao_descricao bruta) -> dim_orgaos.id."""
    alvos: dict[int, set[str]] = defaultdict(set)
    mapa: dict[tuple[int, str], int] = {}
    for ug, bruto in pares:
        _, descricao = _parse_orgao(bruto)
        alvos[ug].add(descricao)
    for ug, descricoes in alvos.items():
        linhas = (
            await session.execute(
                select(DimOrgao.id, DimOrgao.descricao).where(
                    DimOrgao.unidade_gestora_id == ug,
                    DimOrgao.descricao.in_(descricoes),
                )
            )
        ).all()
        for orgao_id, descricao in linhas:
            mapa[(ug, descricao)] = orgao_id
    return mapa
```

Then key lookup: mapa[(ug, _parse_orgao(bruto)[1])].

_upsert_fatos:

```python
async def _upsert_fatos(session, mapa_orgaos, mapa_categorias) -> tuple[int, int]:
    """Upsert de fatos em lotes; retorna (inseridos, atualizados)."""
    inseridos = atualizados = 0
    ultimo_id = 0
    while True:
        linhas = (
            await session.execute(
                select(DespesaStaging)
                .where(DespesaStaging.id > ultimo_id)
                .order_by(DespesaStaging.id)
                .limit(TAMANHO_LOTE)
            )
        ).scalars().all()
        if not linhas:
            break
        ultimo_id = linhas[-1].id
        valores = []
        for s in linhas:
            orgao_id = mapa_orgaos.get((s.unidade_gestora_id, _parse_orgao(s.orgao_descricao)[1]))
            if orgao_id is None:
                raise LookupError(f"órgão não resolvido para staging_key={s.natural_key}")
            slug = classificar(s.orgao_descricao)
            categoria_id = mapa_categorias.get(slug)
            if categoria_id is None:
                raise LookupError(f"categoria '{slug}' ausente em dim_categorias (seed não aplicado?)")
            valores.append({
                "staging_key": s.natural_key,
                "unidade_gestora_id": s.unidade_gestora_id,
                "exercicio": s.exercicio,
                "mes": s.mes,
                "orgao_id": orgao_id,
                "categoria_id": categoria_id,
                "vlr_empenhado": s.vlr_empenhado,
                "vlr_liquidado": s.vlr_liquidado,
                "vlr_pago": s.vlr_pago,
                "atualizado_em": _now(),
            })
        i, a = await _upsert_lote_fatos(session, valores)
        inseridos += i
        atualizados += a
        await session.commit()? 
    return inseridos, atualizados
```

Commit per batch inside consolidar's session? If I commit inside helpers mid-way it complicates transactional story. Simpler: no intermediate commits; single transaction covering dims+fatos; commit once at end (plus one commit after dims? not strictly needed since same txn — FK visibility within txn is fine!). Right: FK checks see uncommitted rows in same transaction. So ONE commit at end. Remove the mid commit. Cleaner.

Actually wait — there IS a reason for the mid-commit: long transactions on big staging. For current scale (~2500 rows), one txn is fine and simpler. Keep single commit.

_upsert_lote_fatos:

```python
async def _upsert_lote_fatos(session: AsyncSession, valores: list[dict[str, Any]]) -> tuple[int, int]:
    if not valores:
        return 0, 0
    stmt = pg_insert(DespesaFato).values(valores)
    alteracao = tuple_(
        DespesaFato.orgao_id,
        DespesaFato.categoria_id,
        DespesaFato.vlr_empenhado,
        DespesaFato.vlr_liquidado,
        DespesaFato.vlr_pago,
    ).is_distinct_from(
        tuple_(
            stmt.excluded.orgao_id,
            stmt.excluded.categoria_id,
            stmt.excluded.vlr_empenhado,
            stmt.excluded.vlr_liquidado,
            stmt.excluded.vlr_pago,
        )
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[DespesaFato.staging_key],
        set_={
            "orgao_id": stmt.excluded.orgao_id,
            "categoria_id": stmt.excluded.categoria_id,
            "vlr_empenhado": stmt.excluded.vlr_empenhado,
            "vlr_liquidado": stmt.excluded.vlr_liquidado,
            "vlr_pago": stmt.excluded.vlr_pago,
            "atualizado_em": stmt.excluded.atualizado_em,
        },
        where=alteracao,
    )
    resultado = await session.execute(
        stmt.returning(DespesaFato.id, literal_column("(xmax = 0)"))
    )
    flags = [bool(novo) for _, novo in resultado.all()]
    return sum(flags), len(flags) - sum(flags)
```

tuple_.is_distinct_from with excluded columns — stmt.excluded attributes are Column proxies, tuple_ accepts them. Should compile to ROW(...) IS DISTINCT FROM ROW(excluded...). ✓

One concern: `tuple_` with is_distinct_from compiles as `(a, b) IS DISTINCT FROM (c, d)` — PostgreSQL supports row-wise IS DISTINCT FROM. ✓ SQLAlchemy supports tuple_().is_distinct_from() since 1.4? It generates "(a, b) IS DISTINCT FROM (c, d)" for postgres. Yes supported.

analytics/__init__.py:

```python
"""Camada analítica: modelo dimensional, categorização e materialized views."""

from app.analytics.categorization import REGRAS, classificar
from app.analytics.consolidation import consolidar
from app.analytics.views import refresh_views

__all__ = ["REGRAS", "classificar", "consolidar", "refresh_views"]
```

Careful: importing consolidation pulls scraper.models — fine.

app/models/__init__.py updated:

```python
"""Reexporta a Base declarativa e os modelos ORM da aplicação."""

from app.analytics.models import DespesaFato, DimCategoria, DimOrgao
from app.core.db import Base
from app.scraper.models import (...)

__all__ = [...sorted...]
```

isort ordering: app.analytics < app.core < app.scraper alphabetical ✓.

cli.py additions:

```python
sub.add_parser("consolidate", help="Consolida o staging no modelo dimensional")
sub.add_parser("refresh-views", help="Atualiza as materialized views analíticas")
```

handlers:

```python
async def _cmd_consolidate(_: argparse.Namespace) -> int:
    from app.analytics.consolidation import consolidar  # top-level import better
    metricas = await consolidar()
    print(
        f"Consolidação concluída: órgãos_novos={metricas['orgaos_novos']} "
        f"fatos_inseridos={metricas['fatos_inseridos']} "
        f"fatos_atualizados={metricas['fatos_atualizados']}"
    )
    return 0


async def _cmd_refresh_views(_: argparse.Namespace) -> int:
    views = await refresh_views()
    print(f"Views atualizadas: {', '.join(views)}")
    return 0
```

Top-level imports in cli.py: `from app.analytics.consolidation import consolidar` and `from app.analytics.views import refresh_views`. isort: app.analytics before app.core ✓.

Docstring usage block in cli.py header: add two lines.

pipeline.py hook — insert before `return metrics` (after logger.info success):

```python
try:
    await consolidar(session_factory=session_factory)
except Exception:
    logger.exception(
        "Consolidação pós-extração falhou (staging permanece a fonte da verdade)"
    )
return metrics
```

Plus import at top: `from app.analytics.consolidation import consolidar`. And adjust docstring mention? Minor: docstring of run_extraction could stay. Add nothing else. This is THE single allowed modification.

Placement: inside the try block after success log, before `return metrics`. If consolidar raises, caught locally → returns metrics normally. ✓ Note: session closed by then? We're still INSIDE `async with session_factory() as session:` block (return happens inside). consolidar opens its OWN session via factory — independent connection. The outer session has committed everything. Fine even nested.

Migration file — name: `2026_08_21_fase2...`? Convention: autogenerated message slug. I'll craft message "analytics dimensional model and mvs". Revision id: pick "c3d84a91fe72".

Full migration code below in write.

DDL_VIEWS strings — careful formatting for readability:

```python
DDL_VIEWS: dict[str, str] = {
    "mv_gasto_mensal": """
        CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_mensal AS
        SELECT f.unidade_gestora_id,
               f.exercicio,
               f.mes,
               SUM(f.vlr_empenhado) AS total_empenhado,
               SUM(f.vlr_liquidado) AS total_liquidado,
               SUM(f.vlr_pago)      AS total_pago
        FROM despesas_fato AS f
        GROUP BY f.unidade_gestora_id, f.exercicio, f.mes
        WITH DATA
    """,
```

Hmm "WITH DATA" placement must come after GROUP BY: syntax CREATE MATERIALIZED VIEW ... AS query WITH DATA ✓ valid.

mv_gasto_categoria:
```sql
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_categoria AS
SELECT f.exercicio,
       f.mes,
       f.categoria_id,
       c.slug,
       SUM(f.vlr_empenhado) AS total_empenhado,
       SUM(f.vlr_liquidado) AS total_liquidado,
       SUM(f.vlr_pago)      AS total_pago
FROM despesas_fato AS f
JOIN dim_categorias AS c ON c.id = f.categoria_id
GROUP BY f.exercicio, f.mes, f.categoria_id, c.slug
WITH DATA
```

mv_gasto_orgao:
```sql
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_orgao AS
SELECT f.unidade_gestora_id,
       f.exercicio,
       f.orgao_id,
       o.codigo  AS orgao_codigo,
       o.descricao AS orgao_descricao,
       SUM(f.vlr_empenhado) AS total_empenhado,
       SUM(f.vlr_liquidado) AS total_liquidado,
       SUM(f.vlr_pago)      AS total_pago
FROM despesas_fato AS f
JOIN dim_orgaos AS o ON o.id = f.orgao_id
GROUP BY f.unidade_gestora_id, f.exercicio, f.orgao_id, o.codigo, o.descricao
WITH DATA
```

Unique indexes:
- ux_mv_gasto_mensal_ug_exercicio_mes ON mv_gasto_mensal (unidade_gestora_id, exercicio, mes)
- ux_mv_gasto_categoria_exercicio_mes_cat ON mv_gasto_categoria (exercicio, mes, categoria_id)
- ux_mv_gasto_orgao_ug_exercicio_orgao ON mv_gasto_orgao (unidade_gestora_id, exercicio, orgao_id)

Table defs:

```python
mv_gasto_mensal = Table(
    "mv_gasto_mensal",
    views_metadata,
    Column("unidade_gestora_id", Integer, primary_key=True),
    Column("exercicio", Integer, primary_key=True),
    Column("mes", Integer, primary_key=True),
    Column("total_empenhado", Numeric(18, 2)),
    Column("total_liquidado", Numeric(18, 2)),
    Column("total_pago", Numeric(18, 2)),
    info={"readonly": True},
)
```

etc.

Tests.

test_categorization.py:

```python
"""Testes [UNIT] do classificador de categorias (regras puras, sem banco)."""

import pytest

from app.analytics.categorization import CATEGORIA_OUTRAS, REGRAS, classificar


@pytest.mark.parametrize(
    ("descricao", "esperado"),
    [
        # saude
        ("Secretaria Municipal de Saúde", "saude"),
        ("SAÚDE", "saude"),
        ("Hospital e Maternidade municipal", "saude"),
        ("FARMÁCIA central", "saude"),
        ("atenção básica", "saude"),
        ("Medicamentos do município", "saude"),
        ("Posto de Saúde na Escola", "saude"),  # prioridade: saúde > educação
        ...
```

Wait: "Posto de Saúde na Escola" — normalized "posto de saude na escola": saude rule first, "saude" present → saude ✓.

educacao cases: "Educação", "ESCOLA municipal", "Creche comunitária", "Merenda escolar", "Professor horista", "Ensino fundamental".
infraestrutura: "Obras e Pavimentação"→infraestrutura, "ILUMINAÇÃO pública", "Asfalto novo", "Pavimentação", "Estrada rural".
assistencia_social: "CRAS região norte", "Creas municipal"→ wait "creche"? "Creas" normalized "creas" ≠ "creche" ok. "Assistência Social", "Ação social".
seguranca: "Segurança institucional", "GUARDA municipal", "Trânsito e transporte"→ wait "transito" matches seguranca ✓.
cultura_esporte: "Cultura", "ESPORTE e lazer", "Turismo regional", "Festa junina", "Lazer".
administracao: "Gabinete do prefeito", "Recursos Humanos", "pagamento de fornecedores", "Precatórios federais", "SERVIÇOS ADMINISTRATIVOS", "Ação legislativa"? no → outras! Careful: "SENTENÇAS JUDICIAIS E PRECATÓRIOS" → precatorio ✓ use that.
outras: "Despesas", "", "Encargos especiais", "Sinop em Movimento", "0000 - ENCARGOS ESPECIAIS".
Known limitation demo: "Assistência Farmacêutica" → assistencia_social (não saude) — document in test name/id.

Also structural test: every REGRAS slug != outras; classificar("") == outras.

test_consolidation.py — detailed:

```python
"""Teste [INTEGRATION]: consolidação staging → dimensional contra postgres local.

Sem depender de rede: insere linhas sintéticas em despesas_staging sob
UG_FANTASMA=98/exercício 2098 (limpas antes/depois) e valida dims, fatos,
categorias, idempotência e somas exatas nas materialized views.
Requer: docker compose up (postgres 5433) com `alembic upgrade head` aplicado.
Sem postgres local, pula — nunca falso-verde.
"""
import pytest
from decimal import Decimal
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.analytics.consolidation import consolidar
from app.analytics.categorization import classificar
from app.analytics.models import DespesaFato, DimCategoria, DimOrgao
from app.analytics.views import DDL_INDICES_UNICOS, DDL_VIEWS, mv_gasto_categoria, mv_gasto_mensal, mv_gasto_orgao, refresh_views
from app.core.db import Base
from app.scraper.models import DespesaStaging

INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

UG_FANTASMA = 98
EXERCICIO, MES_INICIAL = 2098, 7
```

Synthetic data builder:

```python
LINHAS_SINTETICAS = [
    # (mes, orgao_descricao, empenhado, liquidado, pago)
    (7, "0025 - VIGILÂNCIA EM SAÚDE", "100.50", "90.25", "80.10"),
    (7, "SECRETARIA MUNICIPAL DE EDUCAÇÃO", "200.00", "150.00", "120.00"),
    (7, "SECRETARIA DE OBRAS E PAVIMENTAÇÃO", "300.30", "300.30", "0.00"),
    (7, "CRAS - CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL", "40.40", "40.40", "40.40"),
    (7, "GUARDA MUNICIPAL", "55.55", "44.44", "33.33"),
    (7, "DEPARTAMENTO DE CULTURA E ESPORTE", "10.00", "10.00", "10.00"),
    (7, "0001 - SENTENÇAS JUDICIAIS E PRECATÓRIOS", "999.99", "888.88", "777.77"),
    (7, "DESPESAS", "1.01", "1.01", "1.01"),
    (7, "0000 - ENCARGOS ESPECIAIS", "70.70", "60.60", "50.50"),
    (8, "0025 - VIGILÂNCIA EM SAÚDE", "20.20", "15.15", "12.12"),  # órgão repetido, mês diferente
]
```

Distinct organs = 9; fatos = 10.

Expected categories:
- VIGILÂNCIA EM SAÚDE → saude
- EDUCAÇÃO → educacao
- OBRAS E PAVIMENTAÇÃO → infraestrutura
- CRAS ... SOCIAL → assistencia_social
- GUARDA MUNICIPAL → seguranca
- CULTURA E ESPORTE → cultura_esporte
- PRECATÓRIOS → administracao
- DESPESAS → outras
- ENCARGOS ESPECIAIS → outras

Expected dims: 9, of which codigo None for: GUARDA MUNICIPAL, DESPESAS... wait "DESPESAS" has no " - " → None ✓; "GUARDA MUNICIPAL" None ✓; "SECRETARIA MUNICIPAL DE EDUCAÇÃO" None; "SECRETARIA DE OBRAS..." None; "DEPARTAMENTO..." None. With codigo: 0025, CRAS, 0001, 0000 → 4 with code, 5 without.

natural_key builder for tests — reuse build_natural_key from reports.despesas for realism:

```python
def _linha(mes, descricao, emp, liq, pago, occurrence=0):
    normalizado = {"orgao_descricao": descricao, "vlr_empenhado": Decimal(emp), "vlr_liquidado": Decimal(liq), "vlr_pago": Decimal(pago)}
    return {...DespesaStaging fields..., "natural_key": build_natural_key(...)}
```

Simpler inline using transform_despesa? transform_despesa takes registro_raw dict {"orgao_descricao","vlr_empenhado",...} → returns full staging row including natural_key! Perfect: `_transform` equivalent. Just call transform_despesa({"orgao_descricao": d, "vlr_empenhado": emp,...}, unidade_gestora_id=98, exercicio=2098, mes=mes). Reuse real transformation logic. ✓

Insert into staging via session.add_all(DespesaStaging(**row)).

Fixture:

```python
@pytest.fixture
async def integration_factory():
    engine = create_async_engine(INTEGRATION_DB_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            for ddl in DDL_VIEWS.values():
                await conn.execute(text(ddl))
            for ddl in DDL_INDICES_UNICOS.values():
                await conn.execute(text(ddl))
            await _limpar(conn)
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível para teste de integração")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    async with engine.begin() as conn:
        await _limpar(conn)
    await engine.dispose()
```

_limpar deletes fato, staging rows for ug/exercicio and dims ug=98, then refresh? Teardown refresh: after cleanup call refresh_views(factory)? Views would then include stale ug98 aggregates unless refreshed AFTER delete. So teardown: limpar then await refresh_views(factory). But refresh_views needs AUTOCOMMIT separate connection — factory available. Wrap in try/except? If MV missing (skipped scenario) refresh fails — but if MVs missing we already skipped. Keep straightforward: teardown cleans and refreshes.

Helper _limpar(conn) executing three DELETEs.

Main test flow:

```python
@pytest.mark.integration
async def test_consolidacao_completa(integration_factory):
    factory = integration_factory
    async with factory() as session:
        for mes, descricao, emp, liq, pago in LINHAS_SINTETICAS:
            row = transform_despesa({...}, unidade_gestora_id=UG_FANTASMA, exercicio=EXERCICIO, mes=mes)
            session.add(DespesaStaging(**row))
        await session.commit()

    metricas1 = await consolidar(factory)
    assert metricas1["orgaos_novos"] == 9
    assert metricas1["fatos_inseridos"] == len(LINHAS_SINTETICAS)  # 10

    # dims: com/sem código
    async with factory() as session:
        orgaos = (await session.execute(select(DimOrgao).where(DimOrgao.unidade_gestora_id == UG_FANTASMA))).scalars().all()
        assert len(orgaos) == 9
        com_codigo = {o.codigo for o in orgaos if o.codigo}
        assert {"0025", "CRAS", "0001", "0000"} <= com_codigo
        sem_codigo = {o.descricao for o in orgaos if o.codigo is None}
        assert "GUARDA MUNICIPAL" in sem_codigo and "DESPESAS" in sem_codigo

        fatos = {f.staging_key: f for f in (await session.execute(select(DespesaFato).where(DespesaFato.unidade_gestora_id == UG_FANTASMA)))}.scalars... 
        assert len(fatos) == 10
        mapa_slug = dict((await session.execute(select(DimCategoria.slug, DimCategoria.id))).all())
        for f in fatos.values(): assert f.categoria_id == mapa_slug[classificar(<descricao>)]
```

Need descricao per staging_key — track mapping while creating rows: chaves = {} building {natural_key: (descricao, esperado_slug)}.

Idempotência:
```python
    metricas2 = await consolidar(factory)
    assert metricas2 == {"orgaos_novos": 0, "fatos_inseridos": 0, "fatos_atualizados": 0}
```

Views:
```python
    await refresh_views(factory)
    async with factory() as session:
        mensal = (await session.execute(select(mv_gasto_mensal).where(mv_gasto_mensal.c.unidade_gestora_id == UG_FANTASMA).order_by(mv_gasto_mensal.c.mes))).all()
        assert [(r.mes, r.total_pago) for r in mensal] == [(7, Decimal("1124.53")), (8, Decimal("12.12"))]
```

Compute month7 pago sum: 80.10+120.00+0+40.40+33.33+10+777.77+1.01+50.50 = let me compute precisely later in the test as literal Decimals computed from LINHAS — safer: compute expected sums programmatically from LINHAS_SINTETICAS rather than hardcode:

```python
def _soma(col_idx, mes):
    return sum(Decimal(l[col_idx]) for l in LINHAS_SINTETICAS if l[0] == mes)
```

Use for mensal assertions (all three totals), categoria sums, orgao sums. Exact Decimal equality ✓.

categoria view: rows where categoria in our slugs and ug filter? mv_gasto_categoria has no ug column! It aggregates ALL ugs. Real data coexists (2400+ rows consolidated?). At test time, fato contains REAL data too (previous verifications). So filter by categoria_id ∈ our categories AND compare sums ≥ synthetic-only... Problem: real data shares categories (saude exists in real UG1). So can't assert equality on global sums!

Fix: assert equality only for categories guaranteed absent from real data? Not guaranteed. Alternative: compute expected = synthetic contribution + baseline measured BEFORE test: capture mv sums before inserting? MVs reflect state at last refresh — stale. Approach: refresh_views FIRST (baseline), record per-categoria/mensal/orgao baselines filtered appropriately, then after consolidation+refresh assert baseline+delta. Baseline for mv_gasto_mensal ug=98: zero (we cleaned ug98/ex2098 rows from fato; but other exercicios of ug98? none—98 is fantasy). Actually mv_gasto_mensal HAS unidade_gestora_id → filter ug=98 → baseline exactly 0 rows after cleanup+refresh. ✓

mv_gasto_orgao has ug too → filter 98 → baseline empty. ✓

Only mv_gasto_categoria lacks ug. Handle: compute expected categoria sums = baseline(categoria, exercicio=2098) + synthetic. Since EXERCICIO=2098 exclusive to us

---

## Assistant (general · x-preview-f-free · 111.1s)

_Thinking:_

I'm continuing the Phase 2 build. I've gathered all context. Now let me write all the files.

Key decisions so far:
1. `codigo` cannot be globally UNIQUE (real data: code "14" → 542 descriptions in UG1; "0001" in UG1 and UG6) → non-unique index instead, documented deviation.
2. Organization: new `app/analytics/` package with models.py, categorization.py, consolidation.py, views.py.
3. MVs as Core Tables in separate `views_metadata` (so `Base.metadata.create_all` doesn't try to CREATE TABLE them), with `info={"readonly": True}`.
4. DDL constants + SEED_CATEGORIAS shared between migration and tests (single source of truth).
5. consolidar() ensures seed defensively (ON CONFLICT DO NOTHING).

Let me write the files now:

1. app/analytics/__init__.py
2. app/analytics/categorization.py
3. app/analytics/models.py
4. app/analytics/views.py
5. app/analytics/consolidation.py
6. Update app/models/__init__.py
7. Migration alembic/versions/
8. Update app/scraper/cli.py (add consolidate, refresh-views)
9. Update app/scraper/pipeline.py (single consolidar call)
10. tests/test_categorization.py
11. tests/test_consolidation.py

Let me write categorization.py first.

```python
"""Classificador temático de despesas por palavras-chave na descrição do órgão."""

import unicodedata

CATEGORIA_OUTRAS = "outras"

REGRAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("saude", ("saude", "hospital", "farmacia", "medicamento", "atencao basica")),
    ("educacao", ("educacao", "escola", "ensino", "professor", "creche", "merenda")),
    (
        "infraestrutura",
        ("obra", "pavimentacao", "infraestrutura", "estrada", "iluminacao", "asfalto"),
    ),
    ("assistencia_social", ("social", "cras", "creas", "assistencia")),
    ("seguranca", ("seguranca", "guarda", "transito")),
    ("cultura_esporte", ("cultura", "esporte", "lazer", "turismo", "festa")),
    (
        "administracao",
        (
            "administrativa",
            "gabinete",
            "recursos humanos",
            "servicos administrativos",
            "pagamento",
            "precatorio",
        ),
    ),
)

SLUGS: tuple[str, ...] = tuple(slug for slug, _ in REGRAS)

SEED_CATEGORIAS: tuple[tuple[int, str, str], ...] = (
    (1, "saude", "Saúde"),
    (2, "educacao", "Educação"),
    (3, "infraestrutura", "Infraestrutura"),
    (4, "assistencia_social", "Assistência Social"),
    (5, "seguranca", "Segurança"),
    (6, "cultura_esporte", "Cultura e Esporte"),
    (7, "administracao", "Administração"),
    (8, "outras", "Outras"),
)


def _normalizar(texto: str) -> str:
    """Minúsculas sem acentos (NFD remove os diacríticos combinantes)."""
    sem_acento = unicodedata.normalize("NFD", texto)
    return "".join(c for c in sem_acento if not unicodedata.combining(c)).lower().strip()


def classificar(descricao: str) -> str:
    """Retorna o slug da categoria para a descrição do órgão (função pura).

    Regras keyword-based, case/acento-insensitive, avaliadas na ordem de
    prioridade de ``REGRAS``; a primeira categoria com alguma palavra-chave
    presente na descrição vence.

    Limitação conhecida: descrições genéricas ("DESPESAS", "ENCARGOS
    ESPECIAIS", "SINOP EM MOVIMENTO") não têm pistas lexicais e caem em
    ``outras`` — as regras são incrementáveis por design (basta estender
    ``REGRAS``).
    """
    if not descricao:
        return CATEGORIA_OUTRAS
    texto = _normalizar(descricao)
    for slug, palavras in REGRAS:
        if any(palavra in texto for palavra in palavras):
            return slug
    return CATEGORIA_OUTRAS
```

models.py:

```python
"""Modelos analíticos da Fase 2: dimensões, fato e materialized views.

Organização: as tabelas dimensionais/fato herdam de ``Base`` (participam do
``create_all`` dos testes e do autogenerate do Alembic); já as materialized
views ficam num ``MetaData`` próprio e são criadas só via migration/DDL
(``app.analytics.views``), pois ``create_all`` não sabe criar matviews.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class DimCategoria(Base):
    """Categoria temática fixa (seed via migration / consolidar)."""

    __tablename__ = "dim_categorias"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    nome: Mapped[str] = mapped_column(Text, nullable=False)


class DimOrgao(Base):
    """Órgão deduplicado por (unidade_gestora_id, descricao).

    Mesma descrição em UGs diferentes = órgãos distintos. ``codigo`` NÃO é
    único no dado real: o portal reutiliza códigos entre descrições distintas
    na mesma UG (ex.: "14" cobre 542 descrições em UG1) e entre UGs ("0001"
    existe na UG1 e na UG6) — por isso há apenas índice comum em ``codigo``.
    """

    __tablename__ = "dim_orgaos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    codigo: Mapped[str | None] = mapped_column(Text, nullable=True)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "unidade_gestora_id", "descricao", name="uq_dim_orgaos_ug_descricao"
        ),
        Index("ix_dim_orgaos_codigo", "codigo"),
        Index("ix_dim_orgaos_ug", "unidade_gestora_id"),
    )


class DespesaFato(Base):
    """Fato analítico: um por linha de staging (staging_key = natural_key)."""

    __tablename__ = "despesas_fato"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    staging_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int] = mapped_column(Integer, nullable=False)
    orgao_id: Mapped[int] = mapped_column(ForeignKey("dim_orgaos.id"), nullable=False)
    categoria_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("dim_categorias.id"), nullable=False
    )
    vlr_empenhado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_liquidado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_pago: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        Index("ix_despesas_fato_exercicio_mes", "exercicio", "mes"),
        Index(
            "ix_despesas_fato_categoria_exercicio_mes",
            "categoria_id",
            "exercicio",
            "mes",
        ),
        Index("ix_despesas_fato_orgao_exercicio", "orgao_id", "exercicio"),
    )


# Materialized views read-only: MetaData próprio para NÃO entrarem no
# create_all (que criaria tabelas comuns) nem no autogenerate do Alembic.
views_metadata = MetaData()

mv_gasto_mensal = Table(...)
...
```

Wait — BigInteger import missing in my list above; add.

views.py with DDL constants, VIEWS tuple, criar_views(conn) async, refresh_views(session_factory).

For migration use: op.get_bind() is a sync Connection. If criar_views is async-only, migration needs its own loop over constants. That's fine — expose constants MV_DDL/MV_UNIQUE_INDEXES and VIEWS; both migration (sync loop) and tests (async criar_views helper) consume them. Actually simpler: skip the async helper; test fixture loops constants itself? A tiny helper keeps test clean. I'll include `criar_views` async helper in views.py for tests.

consolidation.py as planned.

CLI additions & pipeline hook.

Migration file — handwritten:

```python
"""analytics dimensional + seed de categorias + materialized views

Revision ID: 8f3d21c4a9b0
Revises: 572226cee469
Create Date: 2026-08-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.analytics.categorization import SEED_CATEGORIAS
from app.analytics.views import MV_DDL, MV_UNIQUE_INDEXES, VIEWS

revision: str = "8f3d21c4a9b0"
down_revision: str | None = "572226cee469"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "dim_categorias",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("nome", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug", name="uq_dim_categorias_slug"),
    )
    valores = ", ".join(
        f"({id_}, '{slug}', '{nome}')" for id_, slug, nome in SEED_CATEGORIAS
    )
    op.execute(
        "INSERT INTO dim_categorias (id, slug, nome) VALUES "
        + valores
        + " ON CONFLICT DO NOTHING"
    )
    ...
```

Hmm f-string SQL from constant tuple is safe but ruff might flag S608? Only if S rules enabled — they're not (default E,F). OK.

But wait: ON CONFLICT DO NOTHING without target — fine for seed.

Actually cleaner: use sa.text with bound params:

```python
stmt = sa.text("INSERT INTO dim_categorias (id, slug, nome) VALUES (:id, :slug, :nome) ON CONFLICT DO NOTHING")
for id_, slug, nome in SEED_CATEGORIAS:
    op.execute(stmt, {"id": id_, "slug": slug, "nome": nome})
```

Hmm op.execute accepts params as second arg? op.execute(statement, parameters) — yes supported. Cleaner. But spec said "INSERT ... ON CONFLICT DO NOTHING" singular statement-ish; multi-exec equivalent semantics. Either fine. I'll do single statement with literal values built from constant — deterministic.

dim_orgaos:

```python
op.create_table(
    "dim_orgaos",
    sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
    sa.Column("codigo", sa.Text(), nullable=True),
    sa.Column("descricao", sa.Text(), nullable=False),
    sa.Column("unidade_gestora_id", sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("unidade_gestora_id", "descricao", name="uq_dim_orgaos_ug_descricao"),
)
op.create_index("ix_dim_orgaos_codigo", "dim_orgaos", ["codigo"])
op.create_index("ix_dim_orgaos_ug", "dim_orgaos", ["unidade_gestora_id"])
```

despesas_fato:

```python
op.create_table(
    "despesas_fato",
    sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column("staging_key", sa.Text(), nullable=False),
    sa.Column("unidade_gestora_id", sa.Integer(), nullable=False),
    sa.Column("exercicio", sa.Integer(), nullable=False),
    sa.Column("mes", sa.Integer(), nullable=False),
    sa.Column("orgao_id", sa.Integer(), nullable=False),
    sa.Column("categoria_id", sa.SmallInteger(), nullable=False),
    sa.Column("vlr_empenhado", sa.Numeric(precision=18, scale=2), nullable=False),
    sa.Column("vlr_liquidado", sa.Numeric(precision=18, scale=2), nullable=False),
    sa.Column("vlr_pago", sa.Numeric(precision=18, scale=2), nullable=False),
    sa.Column("atualizado_em", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    sa.PrimaryKeyConstraint("id"),
    sa.ForeignKeyConstraint(["orgao_id"], ["dim_orgaos.id"]),
    sa.ForeignKeyConstraint(["categoria_id"], ["dim_categorias.id"]),
    sa.UniqueConstraint("staging_key"),
)
op.create_index("ix_despesas_fato_exercicio_mes", ...)
...
for ddl in MV_DDL: op.execute(ddl)
for ddl in MV_UNIQUE_INDEXES: op.execute(ddl)
```

downgrade reverse: drop MVs (DROP MATERIALIZED VIEW IF EXISTS each), indexes of fato, drop tables dim_orgaos, dim_categorias.

Now integration test. Careful details:

- fixture creates engine to 5433; create_all; ensure MVs via criar_views(conn) — inside engine.begin() block (sync run_sync not needed; AsyncConnection execute directly).
- cleanup SQL before AND after: delete fato/staging/dim rows ug=98 exercicio=2098 (dims by ug only).
- insert synthetic staging rows via session.add_all(DespesaStaging(...)) or pg_insert values. Need atualizado_em default — model has server_default now(); bulk insert via ORM sets it server-side. Use ORM add_all for clarity.

Rows plan (UG=98, exercicio=2098, mes varies 1..2):

| # | orgao_descricao | mes | empenhado | liquidado | pago |
|---|---|---|---|---|---|
| 1 | "05 - HOSPITAL MUNICIPAL E ATENÇÃO BÁSICA" | 1 | 100.50 | 90.00 | 80.00 |
| 2 | same descricao | 1 | 200.25 | 180.10 | 170.00 |  → same organ, second fact
| 3 | "14 - ESCOLA E CRECHE MUNICIPAL" | 1 | 300.00 | 300.00 | 250.00 |
| 4 | "10 - PAVIMENTAÇÃO ASFÁLTICA E ILUMINAÇÃO PÚBLICA" | 1 | 400.00 | 350.00 | 300.00 |
| 5 | "08 - CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL - CRAS" | 1 | 500.00 | 450.00 | 400.00 | (tests first-" - " split: codigo="08")
| 6 | "06 - GUARDA MUNICIPAL DE TRÂNSITO" | 1 | 600.00 | 600.00 | 550.00 |
| 7 | "02 - FESTA DO PADROEIRO E TURISMO" | 2 | 700.00 | 700.00 | 650.00 |
| 8 | "04 - GABINETE DO PREFEITO - PRECATÓRIOS" | 2 | 800.00 | 750.00 | 700.00 |
| 9 | "0000 - ENCARGOS ESPECIAIS" | 2 | 900.00 | 900.00 | 850.00 | (outras)
| 10 | "DESPESAS" | 2 | 1000.00 | 1000.00 | 950.00 | (outras, codigo NULL)

Distinct organs: 9 (rows 1&2 share organ). Expected orgaos_novos=9, fatos_inseridos=10.

Expected categories: 
1-2 saude (hospital, atencao basica)
3 educacao (escola, creche)
4 infraestrutura (pavimentacao, iluminacao... "ASFALTICA"→ contains "asfalt"... keyword "asfalto"? "ASFALTICA" does NOT contain "asfalto". But "PAVIMENTACAO" ✓ and "ILUMINACAO" ✓ → infraestrutura ✓)
Check row 4 against earlier rules: "PAVIMENTACAO ASFALTICA E ILUMINACAO PUBLICA" — saude? no. educacao? no. ✓
5 assistencia_social (social/cras/assistencia)
Check row 5 earlier rules: "CENTRO DE REFERENCIA DE ASSISTENCIA SOCIAL - CRAS" — saude kws? no. educacao? no. infra? "estrada"? R-E-F-E-R-E-N-C-I-A no. ✓
6 seguranca (guarda, transito)
7 cultura_esporte (festa, turismo)
Check earlier: "FESTA DO PADROEIRO E TURISMO" — hmm "PADROEIRO" contains... "droe"... no kw. ✓
8 administracao (gabinete, precatorio)
Check earlier rules on "GABINETE DO PREFEITO - PRECATORIOS": saude no, educacao no, infra "obra"? no. social? no. seguranca? no. cultura? no. ✓
9 outras ("ENCARGOS ESPECIAIS": check every kw... "social" no, "guarda" no, "festa" no, "pagamento" no ✓)
10 outras ("DESPESAS" ✓)

MV mensal sums for ug98/ex2098: mes1: empenhado 100.50+200.25+300+400+500+600 = 2100.75; pago 80+170+250+300+400+550 = 1750.00; liquidado 90+180.10+300+350+450+600 = 1970.10. mes2: 900+1000+800+700 = 3400 empenhado; liquidado 900+1000+750+700=3350; pago 850+950+700+650=3150.

Test computes expected via Python aggregation from inserted dicts rather than hardcoding — less brittle: build expected dict in test from row definitions. 

Categoria view expected: group by slug.

Orgao view: per organ sums.

Assertions on dims: 
- DimOrgao where codigo is None and ug=98 → exactly "DESPESAS"
- DimOrgao ug=98 count == 9
- "08 - CENTRO..." row: codigo=="08" and descricao=="CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL - CRAS"

Second consolidar: inseridos==0, atualizados==10, orgaos_novos==0.

Update staging value: pick row natural_key of #1, UPDATE vlr_pago 80→123.45 via session.execute(update(DespesaStaging)...). re-consolidar → fatos_atualizados>=1; refresh_views; mv mensal mes1 pago == 1793.45.

Also verify fato value updated: select DespesaFato join staging_key → vlr_pago == Decimal("123.45").

Views query via mv_* Tables.

Cleanup finally: deletes + refresh_views to restore real-data correctness.

One risk: refresh_views CONCURRENTLY requires MV populated & unique index exists — ensured by criar_views in fixture.

Another risk: REFRESH CONCURRENTLY while fact table changed mid-transaction — we commit before refresh. Fine.

Unit test parametrize list — final check of tricky ones:
- ("Atenção Básica", "saude"): normalized "atencao basica" contains "atencao basica" ✓
- ("ASSISTÊNCIA FARMACÊUTICA", "assistencia_social"): "farmaceutica" vs kw "farmacia" no match; "assistencia" ✓. Wait — order: saude checked first: kws saude/hospital/farmacia/medicamento/atencao basica — none in "assistencia farmaceutica". Then educacao no. infra no. assistencia_social "assistencia" ✓.
- ("Secretaria Municipal de Administração", "outras") — pin spec-literal behavior (no plain "administracao" keyword). Hmm, should I really include this? It documents limitation honestly. Yes, include with comment-free clear naming... The test docstring explains. Actually including it might confuse future readers into thinking it's desired forever; but it IS current behavior and pins regressions. Keep.
- ("Pagamentos de Precatórios", "administracao") — "pagamento" ✓ (substring of "pagamentos").
- ("Recursos Humanos e Serviços Administrativos", "administracao")
- ("Creche Municipal Merenda Escolar", "educacao")
- ("Obra de Pavimentação", "infraestrutura")
- ("Estrada Rural e Asfalto", "infraestrutura")
- ("Guarda Civil e Trânsito", "seguranca")
- ("Secretaria de Esporte, Cultura e Lazer", "cultura_esporte")
- ("Hospital e Farmácia Municipal", "saude")
- ("Despesas Gerais do Município", "outras")
- ("Prefeitura de Sinop - Gabinete"?) hmm that'd be administracao via gabinete. Use ("Prefeitura de Sinop", "outras").
- ("", "outras")

Accent/case coverage present throughout.

Now pipeline modification — exact edit:

Add import line: `from app.analytics.consolidation import consolidar` after other imports (isort: app.* group alphabetical: app.analytics... < app.core < app.scraper ✓ place first among app imports).

Then in success path after metrics["status"] = "done":

```python
metrics["status"] = "done"
try:
    await consolidar(session_factory=session_factory)
except Exception:
    logger.exception(
        "Consolidação pós-extração falhou; staging permanece a fonte da verdade"
    )
logger.info(...)
```

Wait — careful about test_pipeline_failure's mocked transport etc. Not affected (failure path). And unit tests hitting run_extraction? test_transform_despesa/test_client_pagination don't call run_extraction. test_health no. Good.

BUT: importing app.analytics.consolidation at module import time pulls app.core.db (already imported by pipeline anyway) — no new side effects. ✓

Circular import check: app.analytics.consolidation imports app.scraper.models — scraper/models.py imports core.db only. No cycle. ✓

CLI: add imports consolidar/refresh_views, two parsers, two handlers, register in handlers dict, update module docstring usage examples.

app/models/__init__.py update with analytics exports.

__init__.py for analytics package: export public API (consolidar, classificar, refresh_views, models). Keep light to avoid heavy imports? It'll import consolidation → scraper.models chain; harmless.

Let me also double-check pg_insert RETURNING with literal "(xmax = 0)" alongside columns — pipeline precedent returns (id, flag). For DimOrgao returning 5 items fine.

Potential issue: `pg_insert(DimOrgao).values(chunk)` chunk includes keys matching model attrs ✓.

Another subtle issue: `on_conflict_do_update(..., index_elements=[DimOrgao.unidade_gestora_id, DimOrgao.descricao])` matches UniqueConstraint(uq_dim_orgaos_ug_descricao) ✓.

DimCategoria upsert in consolidar: `.on_conflict_do_nothing(index_elements=[DimCategoria.slug])`.

After seeding, load map slug→id.

What if DB has extra/renamed categories? Map-driven; fine.

Batch loop for facts uses `select(DespesaStaging)` full entities — need .scalars().

Ordering guarantee: order_by(id) keyset pagination stable since staging immutable during our run (assume single writer; acceptable).

Commit points: after seed commit? seed + dim upsert could be one transaction; keep separate commits for progress

---

## Assistant (general · x-preview-f-free · 18.4s)

_Thinking:_

I have all the context I need. Let me now write the implementation. Recap of my design decisions:

1. **`app/analytics/` package** with models.py, categorization.py, consolidation.py, views.py
2. **Deviation**: `codigo` gets a non-unique INDEX (real data proves codes repeat across UGs and within a single UG across hundreds of descriptions)
3. **MV DDL constants in views.py** — shared between migration and tests (single source of truth)
4. **SEED_CATEGORIAS constant** — shared between migration and consolidar (defense-in-depth)
5. **MV Tables on separate MetaData** so create_all never tries to CREATE TABLE them
6. **refresh_views** uses AUTOCOMMIT isolation (REFRESH CONCURRENTLY can't run in txn block)
7. **xmax trick** for counting inserts (same pattern as existing pipeline)
8. **DO UPDATE ... WHERE IS DISTINCT FROM** so second run = 0 updates when nothing changed
9. Migration handwritten, imports shared constants
10. CLI: consolidate + refresh-views subcommands
11. Pipeline: single consolidation call at end of successful extraction

Let me write all the files now.

First `app/analytics/categorization.py`:

All context gathered. Key finding recap: real data proves `codigo` repeats across UGs (`0001` in UG1+UG6) and within one UG (code `14` → 542 distinct descriptions), so the spec's global `UNIQUE(codigo)` is impossible — I'll use a plain index and document the deviation. Now writing the analytics package:

**Tool: write** app/analytics/categorization.py

---

## Assistant (general · x-preview-f-free · 14.6s)

**Tool: write** app/analytics/models.py

---

## Assistant (general · x-preview-f-free · 27.7s)

Now `views.py` — the DDL constants (single source of truth for migration + tests), read-only Table models on a separate MetaData, and `refresh_views`:

**Tool: write** app/analytics/views.py

---

## Assistant (general · x-preview-f-free · 39.4s)

_Thinking:_

Now consolidation.py — the core module.

Agora, o núcleo `consolidation.py`:

**Tool: write** app/analytics/consolidation.py

---

## Assistant (general · x-preview-f-free · 27.8s)

_Thinking:_

I left a placeholder import in `_garantir_seed_categorias` — I need to fix that. The SEED_CATEGORIAS should live in categorization.py. Let me add it there and fix the import in consolidation.py.

Corrigindo o placeholder — `SEED_CATEGORIAS` pertence a categorization.py (fonte única compartilhada com a migração):

**Tool: edit** app/analytics/categorization.py

---

## Assistant (general · x-preview-f-free · 2.9s)

**Tool: edit** app/analytics/consolidation.py

---

## Assistant (general · x-preview-f-free · 4.6s)

**Tool: edit** app/analytics/consolidation.py

---

## Assistant (general · x-preview-f-free · 5.9s)

Agora o `__init__.py` do pacote, o registro de modelos em `app/models/__init__.py` e a migração:

**Tool: write** app/analytics/__init__.py

---

## Assistant (general · x-preview-f-free · 5.0s)

**Tool: write** app/models/__init__.py

---

## Assistant (general · x-preview-f-free · 19.1s)

**Tool: write** alembic/versions/8f3d21c4a9b0_analytics_dimensional_e_views.py

---

## Assistant (general · x-preview-f-free · 7.9s)

_Thinking:_

Now the CLI additions. I need to add:
- imports: consolidar, refresh_views
- two subparsers
- two handlers
- register in handlers dict
- update docstring usage

Let me edit cli.py.

Agora as adições de subcomando da CLI:

**Tool: edit** app/scraper/cli.py

---

## Assistant (general · x-preview-f-free · 3.9s)

**Tool: edit** app/scraper/cli.py

---

## Assistant (general · x-preview-f-free · 7.8s)

**Tool: edit** app/scraper/cli.py

---

## Assistant (general · x-preview-f-free · 3.2s)

Now the single allowed pipeline modification — the consolidation call at the end of a successful extraction:

**Tool: edit** app/scraper/pipeline.py

---

## Assistant (general · x-preview-f-free · 4.9s)

**Tool: edit** app/scraper/pipeline.py

---

## Assistant (general · x-preview-f-free · 4.0s)

**Tool: bash** .venv/bin/ruff check . && .venv/bin/python -c "import app.models; import app.analytics; from app.scraper.pipeline import run_extraction; print('imports ok')"

---

## Assistant (general · x-preview-f-free · 5.0s)

**Tool: bash** .venv/bin/ruff check --fix . && .venv/bin/python -c "import app.models; import app.analytics; from app.scraper.pipeline import run_extraction; print('imports ok')"

---

## Assistant (general · x-preview-f-free · 46.4s)

_Thinking:_

Circular import! The chain:

1. `app.models` imports `app.analytics.models`
2. Importing `app.analytics.models` first executes `app/analytics/__init__.py` (package init)
3. `app/analytics/__init__.py` imports `app.analytics.consolidation`
4. `consolidation.py` imports `app.scraper.models` → triggers `app/scraper/__init__.py`
5. `app/scraper/__init__.py` imports `app.scraper.pipeline`
6. `pipeline.py` imports `app.analytics.consolidation` — which is partially initialized (still at line 25) → ImportError

Fix options:

**Option A**: Make `pipeline.py` import consolidar lazily inside the function (local import). This keeps the "single call" modification minimal but is a bit less clean.

**Option B**: Make `app/analytics/__init__.py` lazy/lightweight — don't import consolidation there. But then `import app.analytics` doesn't expose consolidar. I could keep __init__ minimal (no imports), and have consumers import from submodules directly.

**Option C**: Make `app/scraper/__init__.py` not import pipeline... can't modify? Actually app/scraper/__init__.py isn't in the forbidden list, but changing it might affect other things; better not.

The cleanest structural fix: **analytics/__init__.py should not eagerly import consolidation**, OR pipeline should import lazily. 

Actually the true root cause: scraper package's __init__ eagerly imports pipeline, and analytics package's __init__ eagerly imports consolidation, and consolidation needs scraper.models while pipeline needs consolidation. Any eager cross-package cycle like this breaks when entry point differs.

Best fix respecting "single call in pipeline": in pipeline.py use a local import inside run_extraction:

```python
try:
    from app.analytics.consolidation import consolidar
    await consolidar(session_factory=session_factory)
except Exception:
    logger.exception(...)
```

Hmm, but import inside try would also swallow ImportError — fine actually (log it). But cleaner to import at top of function outside try? Local import inside the try block is acceptable and robust: if analytics has a problem, extraction still succeeds with logged error.

Alternatively make analytics/__init__ empty-ish. But then `from app.analytics.consolidation import consolidar` in cli works, models import works... The __init__ re-exports are nice-to-have. I could keep __init__ exporting only lightweight things (models, categorization) without consolidation/views? views imports only core.db — light. consolidation pulls scraper.models → scraper.__init__ → pipeline → analytics.consolidation (cycle again even via models? Let me trace: importing app.analytics.models triggers app/analytics/__init__ which imports consolidation → scraper.models → scraper/__init__ → pipeline → from app.analytics.consolidation import consolidar → consolidation module already in sys.modules but PARTIALLY initialized (it was mid-import when it hit scraper.models)... wait no. Let me re-trace with __init__ NOT importing consolidation:

1. `import app.models` → `app/models/__init__.py`
2. → `from app.analytics.models import ...` → loads package `app.analytics` → runs `app/analytics/__init__.py` (light: only categorization + models imports)
3. → `app.analytics.models` imports app.core.db ✓ done
4. back in app.models → `from app.scraper.models import ...` → loads package `app.scraper` → runs `app/scraper/__init__.py`:
   - imports client ✓
   - imports scraper.models ✓ 
   - imports pipeline → pipeline imports `app.analytics.consolidation` → consolidation imports `app.scraper.models` — app.scraper package IS fully initialized? No wait: we're INSIDE app.scraper.__init__ execution (step 4). sys.modules["app.scraper"] exists but partially initialized; however `from app.scraper.models import DespesaStaging` imports the SUBMODULE app.scraper.models directly — Python will find app.scraper in sys.modules (partial ok) then load submodule models (already fully loaded in step 3? no wait, step 3 loaded app.analytics.models; scraper.models gets loaded here for the first time by scraper/__init__ line 3... hmm order).

Let me re-trace carefully with light analytics __init__ (only models+categorization exports):

Entry: `import app.models`.
1. app.models starts.
2. Line 1: `from app.analytics.models import ...`:
   - Loads pkg `app.analytics` → its __init__: `from app.analytics.categorization import ...` ✓ (pure stdlib), `from app.analytics.models import ...` → models imports app.core.db ✓ → analytics pkg done.
   - Then binds names. ✓
3. Line 2: `from app.core.db import Base` ✓ (already loaded).
4. Line 4: `from app.scraper.models import ...`:
   - Loads pkg `app.scraper` → its __init__:
     a. `from app.scraper.client import CoplanClient, PortalApiError` ✓ (imports httpx etc.)
     b. `from app.scraper.models import ...` → models imports app.core.db ✓
     c. `from app.scraper.pipeline import run_extraction` → pipeline:
        - `from app.analytics.consolidation import consolidar`:
          - Loads app.analytics pkg? Already fully in sys.modules ✓
          - Loads app.analytics.consolidation module:
            - `from app.analytics.categorization import SEED_CATEGORIAS, classificar` ✓
            - `from app.analytics.models import ...` ✓ (loaded)
            - `from app.core.db import SessionFactory` ✓
            - `from app.scraper.models import DespesaStaging`: app.scraper pkg is in sys.modules (partially initialized — currently executing step 4c), but this import targets SUBMODULE app.scraper.models which was fully loaded in step 4b and registered as sys.modules["app.scraper.models"] ✓ Python's from-import falls back to sys.modules lookup for the submodule → works.
            - consolidation completes ✓
        - pipeline continues ✓
     d. `from app.scraper.reports.despesas import ...` ✓
   - scraper pkg done ✓
5. app.models done.

So making `app/analytics/__init__.py` NOT export consolidar/refresh_views (or making those exports lazy) fixes the cycle. But losing `from app.analytics import consolidar` ergonomics... acceptable: cli imports from submodules anyway.

Alternative: fix scraper side — `app/scraper/__init__.py` imports pipeline eagerly; that's the aggressive one. But I shouldn't churn existing files beyond necessity. Hmm, actually modifying app/scraper/__init__.py is allowed technically (not forbidden list), but minimal-change principle says touch analytics side instead since analytics is NEW code.

Decision: slim down app/analytics/__init__.py to export models + categorization only (safe, dependency-light), document that consolidar/refresh_views live in their submodules. Actually wait — why did I even include mv_* and refresh_views there... simplest: make __init__ docstring-only pointing to submodules. Cleanest zero-cycle guarantee. Consumers: cli (submodule imports), alembic env (via app.models → analytics.models), tests (submodule imports). Nothing needs package-level consolidar.

Let me rewrite __init__ minimal.

Ciclo de importação: `analytics/__init__` importa ansiosamente a consolidação → `scraper.models` → `scraper/__init__` → pipeline → consolidação (parcial). Correção: manter o `__init__` de análise leve (os consumidores importam de submódulos):

**Tool: write** app/analytics/__init__.py

---

## Assistant (general · x-preview-f-free · 4.8s)

**Tool: bash** .venv/bin/ruff check . && .venv/bin/python -c "
import app.models
from app.analytics.consolidation import consolidar
from app.analytics.views import refresh_views, criar_views, mv_gasto_mensal
from app.scraper.pipeline import run_extraction
from app.analytics.categorization import classificar, SEED_CATEGORIAS
print('imports ok:', classificar('Secretaria de Saúde'), classificar('DESPESAS'))"

---

## Assistant (general · x-preview-f-free · 7.7s)

_Thinking:_

Imports work. Now apply the migration and test upgrade/downgrade cycle:

1. alembic upgrade head
2. Check tables/views exist
3. downgrade -1
4. upgrade head

Imports limpos. Agora a migração — aplicar, verificar, então testar o ciclo downgrade→upgrade:

**Tool: bash** .venv/bin/alembic upgrade head 2>&1 | tail -3 && docker exec transparency-db-1 psql -U transparency -d transparency -c "\dt" -c "SELECT id, slug, nome FROM dim_categorias ORDER BY id;" -c "\dm"

---

## Assistant (general · x-preview-f-free · 7.3s)

_Thinking:_

Migration applied: 3 tables + seed (8 categories) + 3 matviews. Now test downgrade -1 → upgrade head:

Migração aplicada. Testando o ciclo de reversão e nova aplicação (downgrade → upgrade):

**Tool: bash** .venv/bin/alembic downgrade -1 2>&1 | tail -2 && docker exec transparency-db-1 psql -U transparency -d transparency -c "\dt" -c "\dm" && .venv/bin/alembic upgrade head 2>&1 | tail -2

---

## Assistant (general · x-preview-f-free · 108.8s)

_Thinking:_

Downgrade cleanly removed everything, upgrade restored. Now write the tests:

1. tests/test_categorization.py [UNIT]
2. tests/test_consolidation.py [INTEGRATION]

For test_consolidation.py, I need to be careful about the mv_gasto_categoria assertion — it has no unidade_gestora_id column, so real data (if already consolidated) would mix in. My strategy: compute baseline before inserting synthetic rows by refreshing views first and reading baseline sums for exercicio=2098 (which is exclusive to the phantom UG), then assert baseline + synthetic deltas after.

Actually wait — at this point, no consolidation has run on real data yet (I'll do that as final verification AFTER tests). But test_pipeline.py integration test will now trigger consolidar() when it runs! So during `pytest`, if test_pipeline runs before test_consolidation (alphabetical: test_categorization < test_client_pagination < test_consolidation < ... < test_pipeline), test_consolidation runs BEFORE test_pipeline. But real data may still have been consolidated from my earlier manual verification runs... To be safe, use the baseline approach for mv_gasto_categoria.

Plan for test_consolidation:

```python
@pytest.mark.integration
async def test_consolidacao_staging_sintetico(integration_factory):
    factory = integration_factory

    # Baseline das views para o exercício-fantasma (exclusivo deste teste)
    await refresh_views(factory)
    baseline_mensal, baseline_categoria, baseline_orgao = await _snapshot(factory)
    
    # insere staging sintético
    ...
    metricas1 = await consolidar(factory)
    assert orgaos_novos == 9, fatos_inseridos == 10
    
    # dims assertions
    # fato categoria assertions
    metricas2 = await consolidar(factory)  # idempotência
    assert all zero
    
    await refresh_views(factory)
    # view mensal: ug98 ex2098 rows == expected exactly
    # view categoria: for each (mes, slug): baseline + synthetic delta == actual
    # view orgao: ug98 ex2098 exact
    
    # atualização de valor
    UPDATE despesas_staging SET vlr_pago WHERE natural_key=...
    metricas3 = await consolidar(factory)
    assert fatos_atualizados == 1
    fato value check
    await refresh_views(factory)
    mv mensal reflects new sum
```

_snapshot reads the three MVs filtered to exercicio=2098 returning dicts keyed appropriately.

Let me define synthetic rows as tuples and derive everything:

```python
LINHAS = [
    # (orgao_descricao, mes, empenhado, liquidado, pago)
    ("05 - HOSPITAL MUNICIPAL E ATENÇÃO BÁSICA", 1, "100.50", "90.00", "80.00"),
    ("05 - HOSPITAL MUNICIPAL E ATENÇÃO BÁSICA", 1, "200.25", "180.10", "170.00"),
    ("14 - ESCOLA E CRECHE MUNICIPAL", 1, "300.00", "300.00", "250.00"),
    ("10 - PAVIMENTAÇÃO ASFÁLTICA E ILUMINAÇÃO PÚBLICA", 1, "400.00", "350.00", "300.00"),
    ("08 - CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL - CRAS", 1, "500.00", "450.00", "400.00"),
    ("06 - GUARDA MUNICIPAL DE TRÂNSITO", 1, "600.00", "600.00", "550.00"),
    ("02 - FESTA DO PADROEIRO E TURISMO", 2, "700.00", "700.00", "650.00"),
    ("04 - GABINETE DO PREFEITO - PRECATÓRIOS", 2, "800.00", "750.00", "700.00"),
    ("0000 - ENCARGOS ESPECIAIS", 2, "900.00", "900.00", "850.00"),
    ("DESPESAS", 2, "1000.00", "1000.00", "950.00"),
]
```

Wait row 4: "PAVIMENTAÇÃO ASFÁLTICA" — normalized "pavimentacao asfaltica e iluminacao publica": infra keywords: pavimentacao ✓ → infraestrutura. Check earlier rules: saude? no; educacao? no ✓.
Row 5: "08 - CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL - CRAS": parse splits FIRST " - ": codigo="08", descricao="CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL - CRAS". classify full raw string: assistencia_social ✓ (social). Earlier rules: saude no; educacao no; infraestrutura: "estrada"? R-E-F-E-R-E-N-C-I-A — contains "encia"... "estrada" not present ✓.
Row 7: "FESTA DO PADROEIRO E TURISMO": cultura_esporte (festa) ✓. Earlier: seguranca "guarda" no ✓.
Row 8: "GABINETE DO PREFEITO - PRECATÓRIOS" → administracao (gabinete/precatorio) ✓ earlier rules none.
Row 1: "05 - HOSPITAL MUNICIPAL E ATENÇÃO BÁSICA" → saude (hospital, atencao basica) ✓.
Row 3: "14 - ESCOLA E CRECHE MUNICIPAL" → educacao ✓ (escola, creche); saude kws? no.
Row 6: "06 - GUARDA MUNICIPAL DE TRÂNSITO" → seguranca ✓.
Rows 9-10 → outras ✓.

Distinct organs: rows 1&2 same organ → 9 organs total:
- 05/HOSPITAL... codigo="05"
- 14/ESCOLA... codigo="14"
- 10/PAVIMENTAÇÃO... codigo="10"
- 08/CENTRO... codigo="08"
- 06/GUARDA... codigo="06"
- 02/FESTA... codigo="02"
- 04/GABINETE... codigo="04"
- 0000/ENCARGOS... codigo="0000"
- DESPESAS codigo=None

So 8 with code, 1 without. Assert: DimOrgao count ug=98 == 9; DESPESAS row has codigo None; "08" organ descricao preserved including trailing "- CRAS".

Expected categorias per organ (slug): saude x2 facts, educacao, infraestrutura, assistencia_social, seguranca, cultura_esporte, administracao, outras x2.

Mensal expected (ug=98, ex=2098):
- mes 1: empenhado 100.50+200.25+300+400+500+600 = 2100.75; liquidado 90+180.10+300+350+450+600 = 1970.10; pago 80+170+250+300+400+550 = 1750.00
- mes 2: empenhado 700+800+900+1000 = 3400.00; liquidado 700+750+900+1000=3350.00; pago 650+700+850+950=3150.00

I'll compute these programmatically in the test from LINHAS to avoid arithmetic mistakes.

For update test: pick row index 0's natural_key, set vlr_pago 80→123.45, reconsolidar → atualizados==1 (others unchanged thanks to WHERE IS DISTINCT FROM), then refresh & compare mes1 pago total = computed - 80 + 123.45.

natural_key generation: use transform_despesa with occurrence counter per identical description within same mes. Rows 1&2 share descricao AND mes but differ in values → registro_normalizado includes values → keys differ even without occurrence. But to be safe pass occurrence=index.

Actually simpler: build via transform_despesa({...raw}, unidade_gestora_id=UG_FANTASMA, exercicio=EXERCICIO, mes=mes, occurrence=i).

Snapshot helpers:

```python
async def _snapshot(factory):
    async with factory() as session:
        mensal = {
            (r.unidade_gestora_id, r.exercicio, r.mes): (r.total_empenhado, r.total_liquidado, r.total_pago)
            for r in (await session.execute(select(mv_gasto_mensal).where(mv_gasto_mensal.c.exercicio == EXERCICIO))).all()
        }
        categoria = {
            (r.exercicio, r.mes, r.categoria_id): (r.total_empenhado, r.total_liquidado, r.total_pago)
            for r in (await session.execute(select(mv_gasto_categoria).where(mv_gasto_categoria.c.exercicio == EXERCICIO))).all()
        }
        orgao = {
            (r.unidade_gestora_id, r.exercicio, r.orgao_id): (...)
        }
        return mensal, categoria, orgao
```

Then after consolidation+refresh: for each expected entry, actual == baseline.get(key, zeros) + delta. For mensal/orgao (filtered ug=98) baseline should be empty dict anyway.

For categoria: key includes categoria_id which I don't know upfront — map slug→id after consolidar (query dim_categorias). Compute delta per (mes, categoria_id).

Cleanup function:

```python
LIMPEZA = [
    text("DELETE FROM despesas_fato WHERE unidade_gestora_id = :ug"),
    text("DELETE FROM despesas_staging WHERE unidade_gestora_id = :ug"),
    text("DELETE FROM dim_orgaos WHERE unidade_gestora_id = :ug"),
]
```

Filter by exercicio too for extra safety? fato/staging have exercicio col; dims don't. Use ug only — 98 is exclusively ours (real UGs are 1,4,5,6; failure-test uses 99). Safe. I'll include exercicio filter on staging/fato anyway for defense-in-depth... but if a previous partial run left other-exercicio rows for ug98 they'd linger. Keep ug-only delete (phantom UG is ours entirely).

Fixture teardown must also refresh_views so MVs return to consistency for subsequent tests/real data. Wrap in try/except Exception: teardown refresh failing shouldn't mask test result — but pytest fixture teardown exception fails the test... Use best-effort try/except around teardown refresh? If refresh fails post-cleanup, MVs contain phantom sums → could pollute later assertions in OTHER tests? No other test reads MVs. Real-data verification happens separately (I control order). Keep simple: cleanup deletes + refresh_views, no try/except (fail loudly is fine).

Hmm, one more consideration: `_snapshot` before inserting rows requires MVs to exist AND be refreshed — criar_views in fixture guarantees existence; refresh_views(factory) populates. If fact table empty → REFRESH CONCURRENTLY on empty-but-populated MV works fine.

Edge case: what if fact table doesn't exist because create_all created it — yes create_all creates despesas_fato (it's in Base.metadata via app.models import). ✓ And dim tables too ✓.

test file imports:

```python
import app.models  # noqa: F401 - registra os modelos na metadata
from app.analytics.categorization import classificar
from app.analytics.consolidation import consolidar
from app.analytics.models import DespesaFato, DimCategoria, DimOrgao
from app.analytics.views import (
    criar_views,
    mv_gasto_categoria,
    mv_gasto_mensal,
    mv_gasto_orgao,
    refresh_views,
)
from app.core.db import Base
from app.scraper.models import DespesaStaging
from app.scraper.reports.despesas import transform_despesa
```

Now unit test file:

```python
"""Testes [UNIT] do classificador keyword-based de categorias."""

import pytest

from app.analytics.categorization import REGRAS, SEED_CATEGORIAS, classificar


@pytest.mark.parametrize(
    ("descricao", "esperado"),
    [
        # saude (+ acento/caixa)
        ("Secretaria Municipal de Saúde", "saude"),
        ("SAÚDE", "saude"),
        ("Hospital e Maternidade Municipal", "saude"),
        ("Farmácia Básica", "saude"),
        ("Distribuição de Medicamentos", "saude"),
        ("Atenção Básica", "saude"),
        ("Posto de Saúde na Escola", "saude"),  # prioridade saúde > educação
        # educacao
        ("Educação Infantil", "educacao"),
        ("ESCOLA MUNICIPAL", "educacao"),
        ("Ensino Fundamental", "educacao"),
        ("Pagamento de Professores", "educacao"),  # hmm "pagamento" é adm!
```

WAIT: "Pagamento de Professores" — priority order: saude no, educacao YES ("professor") → educacao wins before administracao. Good priority demo. Keep.

```python
        ("Creche Comunitária", "educacao"),
        ("Merenda Escolar", "educacao"),
        # infraestrutura
        ("Obras de Pavimentação", "infraestrutura"),
        ("ILUMINAÇÃO PÚBLICA", "infraestrutura"),
        ("Manutenção de Estradas", "infraestrutura"),
        ("Recapeamento Asfáltico", "infraestrutura"),  # "asfalto" substring of "asfaltico"? NO
```

"Asfáltico" → "asfaltico"; keyword "asfalto" not substring. Remove that or change to "Asfalto novo". Use ("Plano de Asfalto e Drenagem", "infraestrutura").

```python
        # assistencia_social
        ("CRAS da Região Norte", "assistencia_social"),
        ("CREAS Municipal", "assistencia_social"),
        ("Assistência Social", "assistencia_social"),
        ("Ação Social do Município", "assistencia_social"),
        ("Assistência Farmacêutica", "assistencia_social"),  # limitação conhecida: sem kw de saúde em "farmacêutica"
        # seguranca
        ("Segurança Institucional", "seguranca"),
        ("GUARDA MUNICIPAL", "seguranca"),
        ("Fiscalização de Trânsito", "seguranca"),
        # cultura_esporte
        ("Secretaria de Cultura", "cultura_esporte"),
        ("Esporte e Lazer", "cultura_esporte"),
        ("Turismo Regional", "cultura_esporte"),
        ("Festa do Padroeiro", "cultura_esporte"),
        # administracao
        ("Gabinete do Prefeito", "administracao"),
        ("Recursos Humanos", "administracao"),
        ("Serviços Administrativos", "administracao"),
        ("Pagamento de Fornecedores", "administracao"),
        ("Sentenças Judiciais e Precatórios", "administracao"),
        # outras (genérico / sem pista lexical)
        ("Despesas", "outras"),
        ("Encargos Especiais", "outras"),
        ("Sinop em Movimento", "outras"),
        ("Prefeitura de Sinop", "outras"),
        ("", "outras"),
    ],
)
def test_classificar(descricao, esperado):
    assert classificar(descricao) == esperado
```

Check hidden-substring traps carefully:
- "Ação Social do Município": normalized "acao social do municipio". Earlier rules: saude? no. educacao? no. infra? "obra"? no... wait "TRABALHO"? not here. ✓ social ✓.
- "Turismo Regional": "turismo" ✓. Earlier: infra "estrada"? no ✓.
- "Esporte e Lazer" ✓.
- "Fiscalização de Trânsito": "transito" ✓ earlier none ✓.
- "Segurança Institucional": "seguranca" ✓. Hmm "guarda"? irrelevant.
- "Creche Comunitária" ✓ educacao; saude kws? no.
- "Ensino Fundamental" ✓.
- "Educação Infantil" ✓.
- "Distribuição de Medicamentos": "medicamento" ✓.
- "Farmácia Básica": "farmacia" ✓.
- "Atenção Básica" ✓.
- "Manutenção de Estradas": "estrada" ✓ (substring of estradas). Earlier: "manutencao" contains... nothing relevant. ✓
- "Obras de Pavimentação": "obra" ✓ (also pavimentacao).
- "ILUMINAÇÃO PÚBLICA": "iluminacao" ✓.
- "Gabinete do Prefeito" ✓.
- "Recursos Humanos" ✓.
- "Serviços Administrativos" → "servicos administrativos" ✓.
- "Pagamento de Fornecedores" → "pagamento" ✓.
- "Sentenças Judiciais e Precatórios" → "precatorio" ✓.
- "Prefeitura de Sinop": scan all kws: saude no; educacao no; obra?? "prefeitura de sinop"... "obra" not present. social? no. guarda? no. festa? no. pagamento? no. ✓ outras.
- "Encargos Especiais": ✓ outras (verified mentally before).
- "Sinop em Movimento": "movimento"... any kw substring? "vimento" no. ✓ outras.
- "Despesas" ✓ outras.
- "" → guard returns outras ✓.

Also structural checks:

```python
def test_regras_slugs_unicos():
    slugs = [slug for slug, _ in REGRAS]
    assert len(slugs) == len(set(slugs))


def test_seed_cobre_todas_as_categorias():
    slugs_seed = {slug for _, slug, _ in SEED_CATEGORIAS}
    assert slugs_seed == {slug for slug, _ in REGRAS} | {"outras"}
```

Good. Also a priority explicit test maybe covered by "Posto de Saúde na Escola".

Now write both test files.

One more detail in integration test: after inserting staging rows via ORM add_all, atualizado_em server_default fills on INSERT ... RETURNING? ORM inserts include RETURNING for the id; atualizado_em gets DB default since we don't set it. Fine.

Also note: consolidar() opens its own sessions from factory; our inserted staging committed beforehand. ✓

Let me also double-check `tuple_.is_distinct_from` compiles for asyncpg: generates `(a, b, ...) IS DISTINCT FROM (c, d, ...)`. PostgreSQL accepts ROW(...) IS DISTINCT FROM ROW(...). ✓

And pg_insert .returning(DespesaFato.id, literal_column("(xmax = 0)")) — precedent exists. ✓

One risk: `stmt.returning(literal_column("(xmax = 0)"))` for DimOrgao — result rows single column; unpack `(novo,)`. ✓

Another risk in `_upsert_dim_orgaos`: `where=DimOrgao.codigo.is_distinct_from(stmt.excluded.codigo)` — comparing nullable columns with IS DISTINCT FROM handles NULLs correctly. When codigo unchanged (both NULL or equal) → skip update → xmax untouched → not counted. ✓ When changed → update → counted as updated (not in criados count). We don't report orgaos_atualizados — fine per spec metrics.

Now — subtle issue with the xmax trick and ON CONFLICT DO NOTHING (seed): no returning needed. ✓

Potential gotcha: asyncpg + `tuple_().is_distinct_from()` param binding types for numeric comparisons — excluded.vlr_* are untyped columns in DO UPDATE; comparison compiles inline SQL with both sides as column refs (no params) → no binding issues. atualizado_em set uses stmt.excluded.atualizado_em (value bound as datetime param in VALUES clause) ✓.

Writing test files now.

Ciclo de migração limpo. Agora escrevendo os dois arquivos de teste:

**Tool: write** tests/test_categorization.py

---

## Assistant (general · x-preview-f-free · 92.1s)

**Tool: write** tests/test_consolidation.py

---

## Assistant (general · x-preview-f-free · 8.3s)

_Thinking:_

I left broken code in the file — the `_limpar` helper with `NotImplementedError` (leftover from a draft) and a weird dead loop `if False else (None, None)` inside test_consolidacao_completa. Let me clean both up.

Limpeza de dois artefatos de rascunho que deixei para trás (`_limpar` quebrado e um loop inativo):

**Tool: edit** tests/test_consolidation.py

---

## Assistant (general · x-preview-f-free · 5.8s)

**Tool: edit** tests/test_consolidation.py

---

## Assistant (general · x-preview-f-free · 6.3s)

**Tool: edit** tests/test_consolidation.py

---

## Assistant (general · x-preview-f-free · 3.0s)

**Tool: bash** .venv/bin/ruff check . && .venv/bin/pytest -q tests/test_categorization.py tests/test_consolidation.py 2>&1 | tail -15

---

## Assistant (general · x-preview-f-free · 97.0s)

_Thinking:_

Ruff found issues. I should actually USE mv_gasto_categoria and mv_gasto_orgao in the test — the spec requires "views refletindo somas exatas" for all three views, not just mensal! Let me strengthen `_assert_somas_views` to check all three views (categoria via baseline approach since no ug column; orgao filtered by ug=98). That's better than removing the imports.

For mv_gasto_categoria: it aggregates across all UGs, so real data may contribute. Strategy: snapshot baseline for exercicio=2098 before inserting synthetic rows... but wait, the fixture already cleaned ug=98 rows from fato BEFORE any refresh. The baseline snapshot must happen right after refresh at test start (before consolidar). Then expected = baseline + synthetic deltas.

Hmm, but there's a subtlety: baseline snapshot happens AFTER cleanup deletes but BEFORE refresh — MVs still contain stale values until refreshed. So sequence:
1. cleanup (fixture)
2. refresh_views → baseline reflects fato WITHOUT our phantom rows (but WITH real data if consolidated)
3. insert staging
4. consolidar
5. refresh_views → actual
6. assert actual[categoria] == baseline.get(key) + synthetic_delta

For that, _inserir_staging + assertions need baseline captured between 2 and 3.

Let me restructure: helper `_snapshot_categoria(factory)` returns dict {(mes, categoria_id): Decimal triple}. But categoria_id unknown until dims loaded — after consolidar I can map slug→id. Baseline keyed by categoria_id too (ids are stable seed ids anyway).

Simpler alternative honestly: assert on mv_gasto_orgao (has ug filter → exact) and mv_gasto_mensal (exact) and for mv_gasto_categoria use exercicio=2098 filter with baseline-delta approach.

Actually — wait. Even simpler and fully deterministic: since EXERCICIO=2098 is exclusive to this test, filter mv_gasto_categoria by exercicio==2098. Real data has different exercicios (2024 etc.). Could real consolidation ever write exercicio 2098? Only if someone inserts staging rows with exercicio 2098 under another UG — only this test does that, and it cleans up after itself including teardown refresh. The failure-test uses 2099, pipeline-test uses 2024/2026? test_pipeline uses UG6/2024/01. So exercicio=2098 is exclusively ours → direct exact assertion WITHOUT baseline needed, as long as OUR OWN previous rows were cleaned from fato (fixture does that) AND views refreshed after cleanup... but MVs reflect state at last refresh which happened when phantom rows existed (previous test run). So first refresh inside test gives clean baseline = empty for 2098. Then after consolidar+refresh, exact sums.

So: at start of main test: await refresh_views(factory) (post-cleanup state); then proceed. Asserts filter exercicio==EXERCICIO everywhere → exact expected sums, no baseline bookkeeping.

Also fix:
- FURB157: Decimal(0)
- RUF059: use `_descricao` or restructure: `slug = esperado[fato.staging_key][1]`

And remove the stray refresh ordering issue in second test: it calls _inserir_staging + consolidar without initial refresh — fine since its assertions come after its own refresh. But mv_gasto_mensal mes1 assertion compares against _soma(4,1)-80+123.45 — exact for ug98/ex2098 regardless of stale state because we refreshed AFTER consolidar within this test. ✓ But wait: second test runs after first test's teardown cleaned ug=98 rows and refreshed → clean. ✓

One more thing: first test currently doesn't call refresh_views before inserting — the post-cleanup staleness only affects categoria view if a PREVIOUS run left 2098 rows in fato and MV was never refreshed after. Sequence: fixture cleans fato → test starts → ... consolidar inserts facts → refresh → MV now aggregates CURRENT fato (no phantom rows, they were deleted) → exact. Stale-before doesn't matter because final refresh rebuilds entirely from current fato. So NO initial refresh needed at all!

The only reason I considered baseline was mixing real data into categoria sums — solved by exercicio filter.

Now update _assert_somas_views to cover all three views exactly:

```python
async def _assert_somas_views(factory) -> None:
    async with factory() as session:
        mensal = (
            await session.execute(
                select(mv_gasto_mensal)
                .where(
                    mv_gasto_mensal.c.unidade_gestora_id == UG_FANTASMA,
                    mv_gasto_mensal.c.exercicio == EXERCICIO,
                )
                .order_by(mv_gasto_mensal.c.mes)
            )
        ).all()

    meses = sorted({linha[1] for linha in LINHAS})
    assert [(r.mes, r.total_empenhado, r.total_liquidado, r.total_pago) for r in mensal] == [
        (mes, _soma(2, mes), _soma(3, mes), _soma(4, mes)) for mes in meses
    ]

    # categoria (sem coluna de UG): filtramos pelo exercício exclusivo do teste
    async with factory() as session:
        mapa_slug = dict((await session.execute(select(DimCategoria.slug, DimCategoria.id))).all())
        categorias = (
            await session.execute(
                select(mv_gasto_categoria)
                .where(mv_gasto_categoria.c.exercicio == EXERCICIO)
                .order_by(mv_gasto_categoria.c.mes, mv_gasto_categoria.c.slug)
            )
        ).all()

    esperados_cat: dict[tuple[int, str], tuple[Decimal, Decimal, Decimal]] = {}
    for descricao, mes, emp, liq, pago in LINHAS:
        chave = (mes, classificar(descricao))
        acc = esperados_cat.setdefault(chave, (Decimal(0), Decimal(0), Decimal(0)))
        esperados_cat[chave] = (
            acc[0] + Decimal(emp), acc[1] + Decimal(liq), acc[2] + Decimal(pago),
        )
    obtidos_cat = {
        (r.mes, r.slug): (r.total_empenhado, r.total_liquidado, r.total_pago)
        for r in categorias
    }
    assert set(obtidos_cat) == {
        (mes, slug) for (mes, slug) in esperados_cat
    }  # hmm keys comparison: esperados_cat keyed (mes, slug)
    assert obtidos_cat == esperados_cat

    # órgão
    async with factory() as session:
        orgaos_mv = (
            await session.execute(
                select(mv_gasto_orgao)
                .where(
                    mv_gasto_orgao.c.unidade_gestora_id == UG_FANTASMA,
                    mv_gasto_orgao.c.exercicio == EXERCICIO,
                )
                .order_by(mv_gasto_orgao.c.orgao_descricao, mv_gasto_orgao.c.mes)
            )
        ).all()
    esperados_orgao = {}
    for descricao, mes, emp, liq, pago in LINHAS:
        _, desc_parse = _parse? 
```

For orgao view keying: view exposes orgao_codigo/orgao_descricao. Expected grouping: by parsed organ per LINHAS row. Parse inline: split(" - ",1). Key (orgao_codigo, orgao_descricao, mes)? Multiple rows same organ same mes (rows 1&2 both mes1 hospital!) aggregate together. Rows 1&2: same organ, same month → single MV row summing both. Good test of aggregation.

esperados_orgao[(codigo, descricao, mes)] = sums. Compare dicts.

Note Decimal equality: Numeric returns Decimal; sums computed as Decimal addition — exact match guaranteed (Postgres numeric arithmetic exact).

Careful: `assert obtidos_cat == esperados_cat` dict equality with Decimal values works.

Let me rewrite the whole test file cleanly instead of patching pieces.

O Ruff está certo — e o teste deve validar **todas as três** visualizações, não apenas a mensal. Reescrevendo o arquivo de teste de integração com cobertura completa das três visualizações (a `mv_gasto_categoria` é segura para fazer asserts exatamente porque `exercicio=2098` é exclusivo da UG fantasma):

**Tool: write** tests/test_consolidation.py

---

## Assistant (general · x-preview-f-free · 8.0s)

**Tool: bash** .venv/bin/ruff check . && .venv/bin/pytest -q tests/test_categorization.py tests/test_consolidation.py 2>&1 | tail -12

---

## Assistant (general · x-preview-f-free · 32.9s)

_Thinking:_

Interesting failure: `orgaos_novos=655, fatos_inseridos=2500` — the consolidation processed ALL staging data (including the real 2490 rows), not just my synthetic rows. Of course! `consolidar()` consolidates the ENTIRE staging table — including real UG1/UG6 data. My assertion `orgaos_novos == 9` fails because 646 new real organs were also created (655 - 9 synthetic = 646).

This is by design — consolidar is global. The test must account for pre-existing state. Options:

1. Count organs for UG_FANTASMA only after consolidation instead of using metricas. But metrics are global...
2. Assert deltas: capture dim count before, assert after = before + 9. And fatos_inseridos >= 10 with fato count delta == 10.
3. Clean ALL dims/fatos before test? NO — destructive to real data.

Better approach: measure before-state:
- orgaos_antes = count(dim_orgaos)
- fatos_antes = count(despesas_fato)
- run consolidar
- assert dim count delta == 9 (for ug=98; but other ugs unchanged since already consolidated... wait, if real staging rows were never consolidated yet, first test run creates them. Delta for TOTAL would be 9 + however many real organs weren't there yet. But I can filter delta by ug=98!)

Cleanest: assert on filtered counts:
```python
orgaos_ug98_before = count(DimOrgao where ug=98)  # 0 after cleanup
fatos_ug98_before = count(DespesaFato where ug=98)  # 0 after cleanup
metricas1 = await consolidar(...)
assert count(DimOrgao where ug=98) == 9
assert count(DespesaFato where ug=98) == 10
assert metricas1["fatos_inseridos"] >= 10
assert metricas1["orgaos_novos"] >= 9
```

And second-run idempotency: metricas2 all-zero — this holds globally ONLY IF nothing else changed between runs. Real data doesn't change mid-test → second consolidar: all facts exist and values unchanged → 0/0/0 globally. ✓ That assertion stays valid.

Also note the log line shows "fatos inseridos=2500" — that includes 2500? Wait: 2490 real + 10 synthetic = 2500 ✓. And órgãos novos 655 = 646 real + 9 synthetic. Makes sense: 1008 distinct pairs existed in staging at time of earlier query; now 655+... hmm whatever, consistent enough (earlier query said 1008 pairs but that was BEFORE test cleanup deleted some? No wait — 655 created NOW means 353 pairs already existed as dims from a previous partial run? Actually no previous consolidation ran... unless test ran twice: pytest ran once here. Hmm, 1008 pairs from my earlier SQL included duplicates across UG... Let me not overthink: some dims may have been created during an earlier failed test attempt within this same pytest invocation? The failed assertion happened AFTER consolidar completed and committed — dims persist. Also I ran the test file once. But wait — actually earlier I ran alembic downgrade/upgrade which dropped/recreated dim tables empty. Then this pytest run: fixture cleaned ug98, inserted 10 rows, consolidar → 655 novos total (646 real + 9 synthetic). 646 ≠ 1008 because... the distinct-pairs query earlier counted 1008 pairs INCLUDING UG6's 90 rows etc. Hmm 994 distinct descriptions overall; per-UG pairs 1008. Why 646+9=655?

Oh! I see — `_upsert_dim_orgaos` dedups by PARSED (ug, descricao_norm). Multiple raw descriptions like "14 - X" vs "14 - Y" parse differently... no that increases. Fewer than raw pairs means parsed normalization COLLAPSED variants: e.g., trailing-space variants or... Actually more likely: my earlier 1008 count was `count(DISTINCT (unidade_gestora_id, orgao_descricao))` = 1008 pairs. After parse: codigo/descricao split — two different raw strings could map to same parsed descricao? Only if they differ only in whitespace around the separator or prefix spacing. E.g. "05 - SAUDE" vs "05  - SAUDE"? Both → ("05","SAUDE"). Plausible with dirty portal

---

## Assistant (general · x-preview-f-free)

---

