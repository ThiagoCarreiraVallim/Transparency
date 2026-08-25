"""mensagens_conversa (histórico do agente IA)

Revision ID: b5c8d2e7f1a9
Revises: c3a9f2d81e47
Create Date: 2026-08-21

Contexto multi-turn do agente: cada linha é uma mensagem de usuário ou do
próprio agente, agrupada por chat_id (indexado para carregar as últimas N).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b5c8d2e7f1a9"
down_revision: str | None = "c3a9f2d81e47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mensagens_conversa",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("chat_id", sa.Text(), nullable=False),
        sa.Column("papel", sa.Text(), nullable=False),
        sa.Column("conteudo", sa.Text(), nullable=False),
        sa.Column(
            "criado_em",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("papel IN ('usuario', 'agente')", name="ck_mensagens_conversa_papel"),
    )
    op.create_index("ix_mensagens_conversa_chat_id", "mensagens_conversa", ["chat_id"])


def downgrade() -> None:
    op.drop_index("ix_mensagens_conversa_chat_id", table_name="mensagens_conversa")
    op.drop_table("mensagens_conversa")
