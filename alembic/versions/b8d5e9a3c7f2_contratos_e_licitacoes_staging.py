"""contratos_staging e licitacoes_staging (etapa R1 de scraping)

Revision ID: b8d5e9a3c7f2
Revises: a4e8f1c7b2d6
Create Date: 2026-08-22

Tabelas flat espelhando os SDTs reais dos relatórios GeneXus contratos_v2
(``AV32sdt_contratos``) e licitacoes_v2 (``AV17sdt_licitacoes``), ambos sem
filtro de mês — recorte por (UG, exercício). Upsert idempotente por
``natural_key`` = sha256(ug, exercício, id_do_portal).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8d5e9a3c7f2"
down_revision: str | None = "a4e8f1c7b2d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FAIXA = "BETWEEN -999999999999.99 AND 999999999999.99"


def upgrade() -> None:
    op.create_table(
        "contratos_staging",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("unidade_gestora_id", sa.Integer(), nullable=False),
        sa.Column("exercicio", sa.Integer(), nullable=False),
        sa.Column("portal_id", sa.Integer(), nullable=False),
        sa.Column("numero_ano", sa.Text(), nullable=False),
        sa.Column("fornecedor_nome", sa.Text(), nullable=False),
        sa.Column("fornecedor_cpf_cnpj", sa.Text(), nullable=False),
        sa.Column("objeto", sa.Text(), nullable=False),
        sa.Column("situacao_codigo", sa.Integer(), nullable=True),
        sa.Column("situacao", sa.Text(), nullable=False),
        sa.Column("tipo_codigo", sa.Integer(), nullable=True),
        sa.Column("tipo", sa.Text(), nullable=False),
        sa.Column("vigencia_inicio", sa.Date(), nullable=True),
        sa.Column("vigencia_fim", sa.Date(), nullable=True),
        sa.Column("nova_vigencia", sa.Date(), nullable=True),
        sa.Column("vlr_contrato", sa.Numeric(18, 2), nullable=False),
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
        "ix_contratos_staging_ug_exercicio",
        "contratos_staging",
        ["unidade_gestora_id", "exercicio"],
    )
    op.create_index(
        "ix_contratos_staging_portal_id",
        "contratos_staging",
        ["portal_id"],
    )
    op.create_check_constraint(
        "ck_contratos_vlr_contrato",
        "contratos_staging",
        f"vlr_contrato {FAIXA}",
    )

    op.create_table(
        "licitacoes_staging",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("unidade_gestora_id", sa.Integer(), nullable=False),
        sa.Column("exercicio", sa.Integer(), nullable=False),
        sa.Column("portal_id", sa.Integer(), nullable=False),
        sa.Column("numero_ano", sa.Text(), nullable=False),
        sa.Column("objeto", sa.Text(), nullable=False),
        sa.Column("modalidade_codigo", sa.Integer(), nullable=True),
        sa.Column("modalidade", sa.Text(), nullable=False),
        sa.Column("modalidade_numero_ano", sa.Text(), nullable=True),
        sa.Column("processo_compra_id", sa.Integer(), nullable=True),
        sa.Column("processo_compra_numero_ano", sa.Text(), nullable=True),
        sa.Column("status_codigo", sa.Integer(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("abertura_data", sa.Date(), nullable=True),
        sa.Column("entrega_data", sa.Date(), nullable=True),
        sa.Column("abertura_proposta_data", sa.Date(), nullable=True),
        sa.Column("abertura_proposta_hora", sa.Text(), nullable=True),
        sa.Column("suspensao_inicio", sa.Date(), nullable=True),
        sa.Column("publicacao_data", sa.Date(), nullable=True),
        sa.Column("vlr_referencia", sa.Numeric(18, 2), nullable=False),
        sa.Column("vlr_homologado", sa.Numeric(18, 2), nullable=False),
        sa.Column("percent_economicidade", sa.Integer(), nullable=True),
        sa.Column("sigilo_pncp", sa.Boolean(), nullable=True),
        sa.Column("cancela_tipo", sa.Text(), nullable=False),
        sa.Column("edital_arquivo", sa.Text(), nullable=True),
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
        "ix_licitacoes_staging_ug_exercicio",
        "licitacoes_staging",
        ["unidade_gestora_id", "exercicio"],
    )
    op.create_index(
        "ix_licitacoes_staging_portal_id",
        "licitacoes_staging",
        ["portal_id"],
    )
    for nome, coluna in (
        ("ck_licitacoes_vlr_referencia", "vlr_referencia"),
        ("ck_licitacoes_vlr_homologado", "vlr_homologado"),
    ):
        op.create_check_constraint(nome, "licitacoes_staging", f"{coluna} {FAIXA}")


def downgrade() -> None:
    op.drop_table("licitacoes_staging")
    op.drop_table("contratos_staging")
