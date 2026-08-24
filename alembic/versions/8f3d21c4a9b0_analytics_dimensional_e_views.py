"""analytics: modelo dimensional + seed de categorias + materialized views

Revision ID: 8f3d21c4a9b0
Revises: 572226cee469
Create Date: 2026-08-21

Nota: ``dim_orgaos.codigo`` recebe índice comum (NÃO único) — no dado real o
portal reutiliza códigos entre descrições distintas da mesma UG (ex.: "14"
cobre 542 descrições em UG1) e entre UGs ("0001" existe em UG1 e UG6).

O DDL das matviews e o seed de categorias estão CONGELADOS aqui (cópias
literais de app.analytics.views/categorization na data da migration): replay
em banco novo deve gerar exatamente este schema, mesmo se os módulos vivos
evoluírem. Mudanças futuras nas matviews exigem NOVA revision.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8f3d21c4a9b0"
down_revision: str | None = "572226cee469"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# ── Cópia congelada de app.analytics.categorization.SEED_CATEGORIAS ──────────
SEED: tuple[tuple[int, str, str], ...] = (
    (1, "saude", "Saúde"),
    (2, "educacao", "Educação"),
    (3, "infraestrutura", "Infraestrutura"),
    (4, "assistencia_social", "Assistência Social"),
    (5, "seguranca", "Segurança"),
    (6, "cultura_esporte", "Cultura e Esporte"),
    (7, "administracao", "Administração"),
    (8, "outras", "Outras"),
)

MV_NOMES: tuple[str, ...] = ("mv_gasto_mensal", "mv_gasto_categoria", "mv_gasto_orgao")

# ── Cópia congelada de app.analytics.views.MV_DDL / MV_UNIQUE_INDEXES ────────
MV_DDL_CONGELADO: dict[str, str] = {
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
    """,
}

MV_INDEXES_CONGELADOS: dict[str, str] = {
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
        "ON mv_gasto_orgao (unidade_gestora_id, exercicio, mes, orgao_id)"
    ),
}


def _seed_categorias() -> None:
    tabela = sa.table(
        "dim_categorias",
        sa.column("id", sa.SmallInteger),
        sa.column("slug", sa.Text),
        sa.column("nome", sa.Text),
    )
    op.bulk_insert(tabela, [{"id": i, "slug": s, "nome": n} for i, s, n in SEED])


def upgrade() -> None:
    op.create_table(
        "dim_categorias",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("nome", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug", name="uq_dim_categorias_slug"),
    )
    _seed_categorias()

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
        sa.Column(
            "atualizado_em",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("staging_key", name="uq_despesas_fato_staging_key"),
        sa.ForeignKeyConstraint(["orgao_id"], ["dim_orgaos.id"]),
        sa.ForeignKeyConstraint(["categoria_id"], ["dim_categorias.id"]),
    )
    op.create_index("ix_despesas_fato_exercicio_mes", "despesas_fato", ["exercicio", "mes"])
    op.create_index(
        "ix_despesas_fato_categoria_exercicio_mes",
        "despesas_fato",
        ["categoria_id", "exercicio", "mes"],
    )
    op.create_index("ix_despesas_fato_orgao_exercicio", "despesas_fato", ["orgao_id", "exercicio"])

    for ddl in MV_DDL_CONGELADO.values():
        op.execute(ddl)
    for ddl in MV_INDEXES_CONGELADOS.values():
        op.execute(ddl)


def downgrade() -> None:
    for view in reversed(MV_NOMES):
        op.execute(f"DROP MATERIALIZED VIEW IF EXISTS {view}")
    op.drop_index("ix_despesas_fato_orgao_exercicio", table_name="despesas_fato")
    op.drop_index("ix_despesas_fato_categoria_exercicio_mes", table_name="despesas_fato")
    op.drop_index("ix_despesas_fato_exercicio_mes", table_name="despesas_fato")
    op.drop_table("despesas_fato")
    op.drop_index("ix_dim_orgaos_ug", table_name="dim_orgaos")
    op.drop_index("ix_dim_orgaos_codigo", table_name="dim_orgaos")
    op.drop_table("dim_orgaos")
    op.drop_table("dim_categorias")
