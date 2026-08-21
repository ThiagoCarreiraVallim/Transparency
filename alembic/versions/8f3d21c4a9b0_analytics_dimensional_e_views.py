"""analytics: modelo dimensional + seed de categorias + materialized views

Revision ID: 8f3d21c4a9b0
Revises: 572226cee469
Create Date: 2026-08-21

Nota: ``dim_orgaos.codigo`` recebe índice comum (NÃO único) — no dado real o
portal reutiliza códigos entre descrições distintas da mesma UG (ex.: "14"
cobre 542 descrições em UG1) e entre UGs ("0001" existe em UG1 e UG6).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.analytics.categorization import SEED_CATEGORIAS
from app.analytics.views import MV_DDL, MV_UNIQUE_INDEXES, ORDEM_VIEWS

revision: str = "8f3d21c4a9b0"
down_revision: str | None = "572226cee469"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _seed_categorias() -> None:
    valores = ", ".join(
        f"({id_}, '{slug}', '{nome}')" for id_, slug, nome in SEED_CATEGORIAS
    )
    op.execute(
        "INSERT INTO dim_categorias (id, slug, nome) VALUES "
        + valores
        + " ON CONFLICT DO NOTHING"
    )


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
        sa.UniqueConstraint(
            "unidade_gestora_id", "descricao", name="uq_dim_orgaos_ug_descricao"
        ),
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
    op.create_index(
        "ix_despesas_fato_exercicio_mes", "despesas_fato", ["exercicio", "mes"]
    )
    op.create_index(
        "ix_despesas_fato_categoria_exercicio_mes",
        "despesas_fato",
        ["categoria_id", "exercicio", "mes"],
    )
    op.create_index(
        "ix_despesas_fato_orgao_exercicio", "despesas_fato", ["orgao_id", "exercicio"]
    )

    for ddl in MV_DDL.values():
        op.execute(ddl)
    for ddl in MV_UNIQUE_INDEXES.values():
        op.execute(ddl)


def downgrade() -> None:
    for view in reversed(ORDEM_VIEWS):
        op.execute(f"DROP MATERIALIZED VIEW IF EXISTS {view}")
    op.drop_index("ix_despesas_fato_orgao_exercicio", table_name="despesas_fato")
    op.drop_index(
        "ix_despesas_fato_categoria_exercicio_mes", table_name="despesas_fato"
    )
    op.drop_index("ix_despesas_fato_exercicio_mes", table_name="despesas_fato")
    op.drop_table("despesas_fato")
    op.drop_index("ix_dim_orgaos_ug", table_name="dim_orgaos")
    op.drop_index("ix_dim_orgaos_codigo", table_name="dim_orgaos")
    op.drop_table("dim_orgaos")
    op.drop_table("dim_categorias")
