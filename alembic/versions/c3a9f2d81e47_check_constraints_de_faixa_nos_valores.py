"""check constraints de faixa nos valores (staging + fato)

Revision ID: c3a9f2d81e47
Revises: 8f3d21c4a9b0
Create Date: 2026-08-21

Defesa em profundidade contra valores invindos de escritores fora do pipeline
(psql manual, loader futuro): faixa plausível de orçamento municipal e rejeição
implícita de NaN (em PostgreSQL, NaN falha em qualquer comparação BETWEEN).
Espelha as CheckConstraint dos modelos DespesaStaging/DespesaFato.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c3a9f2d81e47"
down_revision: str | None = "8f3d21c4a9b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FAIXA = "BETWEEN -999999999999.99 AND 999999999999.99"

CHECKS: tuple[tuple[str, str, str], ...] = (
    ("despesas_staging", "ck_staging_vlr_empenhado", "vlr_empenhado"),
    ("despesas_staging", "ck_staging_vlr_liquidado", "vlr_liquidado"),
    ("despesas_staging", "ck_staging_vlr_pago", "vlr_pago"),
    ("despesas_fato", "ck_fato_vlr_empenhado", "vlr_empenhado"),
    ("despesas_fato", "ck_fato_vlr_liquidado", "vlr_liquidado"),
    ("despesas_fato", "ck_fato_vlr_pago", "vlr_pago"),
)


def upgrade() -> None:
    for tabela, nome, coluna in CHECKS:
        op.create_check_constraint(nome, tabela, f"{coluna} {FAIXA}")


def downgrade() -> None:
    for tabela, nome, _ in reversed(CHECKS):
        op.drop_constraint(nome, tabela, type_="check")
