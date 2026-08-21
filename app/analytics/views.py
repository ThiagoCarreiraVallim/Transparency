"""Materialized views analíticas: DDL compartilhado, modelos e refresh.

O DDL vive aqui como constante única: a migration do Alembic executa
:data:`MV_DDL`/:data:`MV_UNIQUE_INDEXES` e os testes de integração garantem as
views com :func:`criar_views` (idempotente, ``IF NOT EXISTS``).

Os índices únicos são pré-requisito do ``REFRESH MATERIALIZED VIEW
CONCURRENTLY``. O refresh exige conexão em AUTOCOMMIT porque o PostgreSQL não
aceita ``REFRESH ... CONCURRENTLY`` dentro de um bloco transacional.
"""

from typing import Any

from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    Numeric,
    Table,
    Text,
    text,
)
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from app.core.db import SessionFactory

ORDEM_VIEWS: tuple[str, ...] = (
    "mv_gasto_mensal",
    "mv_gasto_categoria",
    "mv_gasto_orgao",
)

MV_DDL: dict[str, str] = {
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
    "mv_gasto_categoria": """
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
    """,
    "mv_gasto_orgao": """
        CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_orgao AS
        SELECT f.unidade_gestora_id,
               f.exercicio,
               f.orgao_id,
               o.codigo    AS orgao_codigo,
               o.descricao AS orgao_descricao,
               SUM(f.vlr_empenhado) AS total_empenhado,
               SUM(f.vlr_liquidado) AS total_liquidado,
               SUM(f.vlr_pago)      AS total_pago
        FROM despesas_fato AS f
        JOIN dim_orgaos AS o ON o.id = f.orgao_id
        GROUP BY f.unidade_gestora_id, f.exercicio, f.orgao_id, o.codigo, o.descricao
        WITH DATA
    """,
}

MV_UNIQUE_INDEXES: dict[str, str] = {
    "mv_gasto_mensal": (
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_mensal "
        "ON mv_gasto_mensal (unidade_gestora_id, exercicio, mes)"
    ),
    "mv_gasto_categoria": (
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_categoria "
        "ON mv_gasto_categoria (exercicio, mes, categoria_id)"
    ),
    "mv_gasto_orgao": (
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_orgao "
        "ON mv_gasto_orgao (unidade_gestora_id, exercicio, orgao_id)"
    ),
}

# MetaData próprio: NÃO entram no Base.metadata.create_all (que criaria
# tabelas comuns) nem no autogenerate do Alembic — views nascem só de DDL.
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

mv_gasto_categoria = Table(
    "mv_gasto_categoria",
    views_metadata,
    Column("exercicio", Integer, primary_key=True),
    Column("mes", Integer, primary_key=True),
    Column("categoria_id", Integer, primary_key=True),
    Column("slug", Text),
    Column("total_empenhado", Numeric(18, 2)),
    Column("total_liquidado", Numeric(18, 2)),
    Column("total_pago", Numeric(18, 2)),
    info={"readonly": True},
)

mv_gasto_orgao = Table(
    "mv_gasto_orgao",
    views_metadata,
    Column("unidade_gestora_id", Integer, primary_key=True),
    Column("exercicio", Integer, primary_key=True),
    Column("orgao_id", Integer, primary_key=True),
    Column("orgao_codigo", Text),
    Column("orgao_descricao", Text),
    Column("total_empenhado", Numeric(18, 2)),
    Column("total_liquidado", Numeric(18, 2)),
    Column("total_pago", Numeric(18, 2)),
    info={"readonly": True},
)


async def criar_views(conn: AsyncConnection) -> None:
    """Cria as matviews e seus índices únicos se ainda não existirem."""
    for ddl in MV_DDL.values():
        await conn.execute(text(ddl))
    for ddl in MV_UNIQUE_INDEXES.values():
        await conn.execute(text(ddl))


async def refresh_views(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> list[str]:
    """Executa REFRESH MATERIALIZED VIEW CONCURRENTLY nas três views.

    Usa conexão AUTOCOMMIT (o PostgreSQL proíbe REFRESH CONCURRENTLY em bloco
    transacional). Retorna os nomes das views atualizadas.
    """
    factory = session_factory or SessionFactory
    engine: Any = factory.kw.get("bind")
    if engine is None:
        msg = "session_factory sem bind; informe uma factory criada com um engine"
        raise ValueError(msg)

    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        for nome in ORDEM_VIEWS:
            await conn.execute(text(f"REFRESH MATERIALIZED VIEW CONCURRENTLY {nome}"))
    return list(ORDEM_VIEWS)
