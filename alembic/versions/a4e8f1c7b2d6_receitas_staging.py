"""receitas_staging (piloto R0 de scraping de receitas)

Revision ID: a4e8f1c7b2d6
Revises: i9k4m7n2p5q8
Create Date: 2026-08-22

Tabela flat espelhando o SDT ``AV19sdt_receitas`` do relatório receitas_v2
(GeneXus): árvore orçamentária por (UG, exercício, mês) com código de 14
dígitos, pai e quatro valores. Upsert idempotente por ``natural_key``
(sha256 de ug+exercício+mês+código).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a4e8f1c7b2d6"
down_revision: str | None = "i9k4m7n2p5q8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FAIXA = "BETWEEN -999999999999.99 AND 999999999999.99"


def upgrade() -> None:
    op.create_table(
        "receitas_staging",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("unidade_gestora_id", sa.Integer(), nullable=False),
        sa.Column("exercicio", sa.Integer(), nullable=False),
        sa.Column("mes", sa.Integer(), nullable=False),
        sa.Column("codigo", sa.Text(), nullable=False),
        sa.Column("descricao", sa.Text(), nullable=False),
        sa.Column("nivel", sa.Integer(), nullable=True),
        sa.Column("pai_codigo", sa.Text(), nullable=True),
        sa.Column("vlr_orcado", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_ate_mes", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_no_mes", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_a_arrecadar", sa.Numeric(18, 2), nullable=False),
        sa.Column("natural_key", sa.Text(), nullable=False),
        sa.Column(
            "atualizado_em",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("natural_key"),
    )
    op.create_index(
        "ix_receitas_staging_ug_exercicio",
        "receitas_staging",
        ["unidade_gestora_id", "exercicio"],
    )
    op.create_index(
        "ix_receitas_staging_exercicio_mes",
        "receitas_staging",
        ["exercicio", "mes"],
    )
    for nome, coluna in (
        ("ck_receitas_vlr_orcado", "vlr_orcado"),
        ("ck_receitas_vlr_ate_mes", "vlr_ate_mes"),
        ("ck_receitas_vlr_no_mes", "vlr_no_mes"),
        ("ck_receitas_vlr_a_arrecadar", "vlr_a_arrecadar"),
    ):
        op.create_check_constraint(nome, "receitas_staging", f"{coluna} {FAIXA}")


def downgrade() -> None:
    op.drop_table("receitas_staging")
