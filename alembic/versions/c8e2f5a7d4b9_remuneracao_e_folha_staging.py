"""remuneracao_staging e folha_staging (etapa R2 de scraping)

Revision ID: c8e2f5a7d4b9
Revises: f2b8e6a1d9c4
Create Date: 2026-08-26

Tabelas flat espelhando as grades HTML ``gxProps[*].TB_GRID.Caption`` dos
relatórios GeneXus tabela_remuneracao_v2 (tabela salarial por cargo — snapshot
vigente, sem filtro de mês) e folha_pagamento_v2 (remuneração individual do
servidor por competência; chega inteira em uma resposta AJAX). Upsert
idempotente por ``natural_key`` = sha256(ug[, exercício, mês], id_do_portal).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8e2f5a7d4b9"
down_revision: str | None = "f2b8e6a1d9c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FAIXA = "BETWEEN -999999999999.99 AND 999999999999.99"


def upgrade() -> None:
    op.create_table(
        "remuneracao_staging",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("unidade_gestora_id", sa.Integer(), nullable=False),
        sa.Column("portal_id", sa.Integer(), nullable=False),
        sa.Column("cargo_codigo", sa.Integer(), nullable=True),
        sa.Column("cargo_nome", sa.Text(), nullable=False),
        sa.Column("situacao", sa.Text(), nullable=False),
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
        "ix_remuneracao_staging_ug",
        "remuneracao_staging",
        ["unidade_gestora_id"],
    )
    op.create_index(
        "ix_remuneracao_staging_portal_id",
        "remuneracao_staging",
        ["portal_id"],
    )

    op.create_table(
        "folha_staging",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("unidade_gestora_id", sa.Integer(), nullable=False),
        sa.Column("exercicio", sa.Integer(), nullable=False),
        sa.Column("mes", sa.Integer(), nullable=False),
        sa.Column("competencia_portal_id", sa.Integer(), nullable=True),
        sa.Column("portal_id", sa.Integer(), nullable=False),
        sa.Column("servidor_id", sa.Integer(), nullable=True),
        sa.Column("matricula", sa.Integer(), nullable=True),
        sa.Column("servidor_nome", sa.Text(), nullable=False),
        sa.Column("cargo", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("vlr_proventos", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_descontos", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_liquido", sa.Numeric(18, 2), nullable=False),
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
        "ix_folha_staging_ug_exercicio",
        "folha_staging",
        ["unidade_gestora_id", "exercicio"],
    )
    op.create_index(
        "ix_folha_staging_exercicio_mes",
        "folha_staging",
        ["exercicio", "mes"],
    )
    op.create_index(
        "ix_folha_staging_servidor_id",
        "folha_staging",
        ["servidor_id"],
    )
    for nome, coluna in (
        ("ck_folha_vlr_proventos", "vlr_proventos"),
        ("ck_folha_vlr_descontos", "vlr_descontos"),
        ("ck_folha_vlr_liquido", "vlr_liquido"),
    ):
        op.create_check_constraint(nome, "folha_staging", f"{coluna} {FAIXA}")


def downgrade() -> None:
    op.drop_table("folha_staging")
    op.drop_table("remuneracao_staging")
