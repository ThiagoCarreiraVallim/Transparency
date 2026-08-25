"""eh_total no fato + mv_total_mensal + detalhes sem linhas de total

Revision ID: f7a3b9c2d5e1
Revises: b5c8d2e7f1a9
Create Date: 2026-08-22

Contexto (auditoria de dados): a API ``despesas_v1`` devolve o mesmo mês
fatiado por ~7 dimensões de classificação numa lista plana — somar tudo
infla os totais ~7x. A linha com rótulo "DESPESAS" é o TOTAL oficial do
período (razão exata 7,0 entre soma bruta e essa linha em todos os meses/UGs).

- ``despesas_fato.eh_total``: marca a linha de total durante a consolidação.
- ``mv_total_mensal``: totais OFICIAIS por mês (usa a linha eh_total; fallback
  para SUM bruta apenas quando não houver linha de total no período).
- ``mv_gasto_categoria``/``mv_gasto_orgao``: recriadas EXCLUINDO as linhas
  eh_total — "DESPESAS" não é órgão nem categoria e dominaria todo ranking.

O DDL das matviews está CONGELADO aqui (cópias literais de app.analytics.views).
Mudanças futuras exigem NOVA revision.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f7a3b9c2d5e1"
down_revision: str | None = "b5c8d2e7f1a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# ── Cópia congelada de app.analytics.views.MV_DDL["mv_total_mensal"] ─────────
MV_TOTAL_DDL = """
    CREATE MATERIALIZED VIEW IF NOT EXISTS mv_total_mensal AS
    SELECT f.unidade_gestora_id,
           f.exercicio,
           f.mes,
           COALESCE(
               MIN(f.vlr_empenhado) FILTER (WHERE f.eh_total),
               SUM(f.vlr_empenhado)
           ) AS total_empenhado,
           COALESCE(
               MIN(f.vlr_liquidado) FILTER (WHERE f.eh_total),
               SUM(f.vlr_liquidado)
           ) AS total_liquidado,
           COALESCE(
               MIN(f.vlr_pago) FILTER (WHERE f.eh_total),
               SUM(f.vlr_pago)
           ) AS total_pago
    FROM despesas_fato AS f
    GROUP BY f.unidade_gestora_id, f.exercicio, f.mes
    WITH DATA
"""

MV_TOTAL_IDX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_total_mensal "
    "ON mv_total_mensal (unidade_gestora_id, exercicio, mes)"
)

# ── Novas definições das views de DETALHE (sem linhas eh_total) ──────────────
MV_CATEGORIA_NOVA = """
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
    WHERE NOT f.eh_total
    GROUP BY f.exercicio, f.mes, f.categoria_id, c.slug
    WITH DATA
"""

MV_ORGAO_NOVA = """
    CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_orgao AS
    SELECT f.unidade_gestora_id,
           f.exercicio,
           f.mes,
           f.orgao_id,
           o.codigo    AS orgao_codigo,
           o.descricao AS orgao_descricao,
           SUM(f.vlr_empenhado) AS total_empenhado,
           SUM(f.vlr_liquidado) AS total_liquidado,
           SUM(f.vlr_pago)      AS total_pago
    FROM despesas_fato AS f
    JOIN dim_orgaos AS o ON o.id = f.orgao_id
    WHERE NOT f.eh_total
    GROUP BY f.unidade_gestora_id, f.exercicio, f.mes, f.orgao_id, o.codigo, o.descricao
    WITH DATA
"""

# ── Definições ORIGINAIS (pré-revision) para o downgrade ─────────────────────
MV_CATEGORIA_ORIGINAL = """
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
"""

MV_ORGAO_ORIGINAL = """
    CREATE MATERIALIZED VIEW IF NOT EXISTS mv_gasto_orgao AS
    SELECT f.unidade_gestora_id,
           f.exercicio,
           f.mes,
           f.orgao_id,
           o.codigo    AS orgao_codigo,
           o.descricao AS orgao_descricao,
           SUM(f.vlr_empenhado) AS total_empenhado,
           SUM(f.vlr_liquidado) AS total_liquidado,
           SUM(f.vlr_pago)      AS total_pago
    FROM despesas_fato AS f
    JOIN dim_orgaos AS o ON o.id = f.orgao_id
    GROUP BY f.unidade_gestora_id, f.exercicio, f.mes, f.orgao_id, o.codigo, o.descricao
    WITH DATA
"""


def upgrade() -> None:
    op.add_column(
        "despesas_fato",
        sa.Column(
            "eh_total", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
    # Views de detalhe mudaram de definição → recriar (dependem da coluna nova).
    # DROP derruba também os índices únicos → recriá-los (exigência do REFRESH
    # MATERIALIZED VIEW CONCURRENTLY).
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_gasto_categoria")
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_gasto_orgao")
    op.execute(MV_CATEGORIA_NOVA)
    op.execute(MV_ORGAO_NOVA)
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_categoria "
        "ON mv_gasto_categoria (exercicio, mes, categoria_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_orgao "
        "ON mv_gasto_orgao (unidade_gestora_id, exercicio, mes, orgao_id)"
    )
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_total_mensal")
    op.execute(MV_TOTAL_DDL)
    op.execute(MV_TOTAL_IDX)


def downgrade() -> None:
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_total_mensal")
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_gasto_categoria")
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_gasto_orgao")
    op.execute(MV_CATEGORIA_ORIGINAL)
    op.execute(MV_ORGAO_ORIGINAL)
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_categoria "
        "ON mv_gasto_categoria (exercicio, mes, categoria_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gasto_orgao "
        "ON mv_gasto_orgao (unidade_gestora_id, exercicio, mes, orgao_id)"
    )
    op.drop_column("despesas_fato", "eh_total")
