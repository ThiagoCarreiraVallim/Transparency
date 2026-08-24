"""despesas_detalhe_staging (empenhos individuais da tela GX despesas_por_credor_v2)

Revision ID: d4f7a1b8c3e6
Revises: b8d5e9a3c7f2
Create Date: 2026-08-24

Tabela flat espelhando a grade HTML ``gxProps[*].TB_GRID.Caption`` do
relatório GeneXus despesas_por_credor_v2 (recon R2 2026-08-24): um empenho
individual por linha, com dotação (elemento de despesa), credor, data de
emissão e seis valores. A API REST ``despesas_v1`` só expõe cortes agregados
por órgão. Upsert idempotente por ``natural_key`` (sha256 de ug+portal_id,
sendo portal_id o id do empenho extraído do link de detalhamento).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4f7a1b8c3e6"
down_revision: str | None = "b8d5e9a3c7f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FAIXA = "BETWEEN -999999999999.99 AND 999999999999.99"


def upgrade() -> None:
    op.create_table(
        "despesas_detalhe_staging",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("unidade_gestora_id", sa.Integer(), nullable=False),
        sa.Column("exercicio", sa.Integer(), nullable=False),
        sa.Column("mes", sa.Integer(), nullable=False),
        sa.Column("portal_id", sa.Integer(), nullable=False),
        sa.Column("empenho_numero", sa.Text(), nullable=False),
        sa.Column("empenho_ano", sa.Integer(), nullable=True),
        sa.Column("tipo", sa.Text(), nullable=False),
        sa.Column("data_empenho", sa.Date(), nullable=True),
        sa.Column("dotacao", sa.Text(), nullable=False),
        sa.Column("credor_nome", sa.Text(), nullable=False),
        sa.Column("vlr_empenhado", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_anulacao_empenho", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_liquidado", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_anulacao_liquidacao", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_pago", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_anulacao_pagamento", sa.Numeric(18, 2), nullable=False),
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
        "ix_despesas_detalhe_staging_ug_exercicio",
        "despesas_detalhe_staging",
        ["unidade_gestora_id", "exercicio"],
    )
    op.create_index(
        "ix_despesas_detalhe_staging_exercicio_mes",
        "despesas_detalhe_staging",
        ["exercicio", "mes"],
    )
    op.create_index(
        "ix_despesas_detalhe_staging_portal_id",
        "despesas_detalhe_staging",
        ["portal_id"],
    )
    for nome, coluna in (
        ("ck_desp_detalhe_vlr_empenhado", "vlr_empenhado"),
        ("ck_desp_detalhe_vlr_anul_empenho", "vlr_anulacao_empenho"),
        ("ck_desp_detalhe_vlr_liquidado", "vlr_liquidado"),
        ("ck_desp_detalhe_vlr_anul_liquid", "vlr_anulacao_liquidacao"),
        ("ck_desp_detalhe_vlr_pago", "vlr_pago"),
        ("ck_desp_detalhe_vlr_anul_pagto", "vlr_anulacao_pagamento"),
    ):
        op.create_check_constraint(nome, "despesas_detalhe_staging", f"{coluna} {FAIXA}")


def downgrade() -> None:
    op.drop_table("despesas_detalhe_staging")
