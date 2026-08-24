"""pg_trgm no despesas_detalhe_staging: busca contextual + elemento derivado

Revision ID: f2b8e6a1d9c4
Revises: d4f7a1b8c3e6
Create Date: 2026-08-24

Busca contextual (Entrega 1): extensão ``pg_trgm`` + índices GIN trigram nas
colunas textuais de busca do staging de empenhos individuais — ``credor_nome``
(principal), ``empenho_numero`` e ``tipo``. Categorização v2 (Entrega 2):
coluna gerada ``elemento_codigo`` (Lei 4320: dígitos 5-6 do último segmento da
dotação de 28 dígitos, ex. ``...3390300000`` → ``30`` = Material de Consumo)
+ índice btree para os filtros por elemento.

Downgrade reverte TUDO (índices, coluna e extensão).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f2b8e6a1d9c4"
down_revision: str | None = "d4f7a1b8c3e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABELA = "despesas_detalhe_staging"

# Coluna gerada: só extrai quando há dígitos suficientes para o recorte fixo
# (últimos 10 dígitos → posições 5-6; dotação real tem 28). regexp_replace/
# right/substr são IMMUTABLE.
_ELEMENTO_SQL = (
    "CASE WHEN char_length(regexp_replace(dotacao, '[^0-9]', '', 'g')) >= 24 "
    "THEN substr(right(regexp_replace(dotacao, '[^0-9]', '', 'g'), 10), 5, 2) END"
)

_TRGM_INDEXES: tuple[tuple[str, str], ...] = (
    ("ix_desp_detalhe_credor_trgm", "credor_nome"),
    ("ix_desp_detalhe_empenho_trgm", "empenho_numero"),
    ("ix_desp_detalhe_tipo_trgm", "tipo"),
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    for nome, coluna in _TRGM_INDEXES:
        op.create_index(
            nome,
            TABELA,
            [coluna],
            unique=False,
            postgresql_using="gin",
            postgresql_ops={coluna: "gin_trgm_ops"},
        )
    op.execute(
        f"ALTER TABLE {TABELA} ADD COLUMN elemento_codigo VARCHAR(2) "
        f"GENERATED ALWAYS AS ({_ELEMENTO_SQL}) STORED"
    )
    op.create_index(
        "ix_despesas_detalhe_staging_elemento_codigo",
        TABELA,
        ["elemento_codigo"],
    )


def downgrade() -> None:
    op.drop_index("ix_despesas_detalhe_staging_elemento_codigo", table_name=TABELA)
    op.execute(f"ALTER TABLE {TABELA} DROP COLUMN IF EXISTS elemento_codigo")
    for nome, _ in reversed(_TRGM_INDEXES):
        op.drop_index(nome, table_name=TABELA)
    # Nada mais usa pg_trgm no projeto; downgrade limpo remove a extensão.
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
