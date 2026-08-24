"""descricao_norm em dim_orgaos + merge de variantes de acento

Revision ID: i9k4m7n2p5q8
Revises: f7a3b9c2d5e1
Create Date: 2026-08-22

A API devolve o mesmo órgão com variações de acento ("CAMARA" vs "CÂMARA",
ambos código 01 na UG6); sem normalizar, o mesmo gasto era contado em
dimensões separadas.

- ``dim_orgaos.descricao_norm``: coluna GERADA (minúsculas sem acentos,
  mesma tabela de transliteração de app.analytics.textnorm).
- Unicidade passa a ser ``(unidade_gestora_id, descricao_norm)``.
- Duplicatas existentes: os fatos são re-apontados para o órgão vencedor do
  grupo (mais referências em despesas_fato; empate → menor id) e os
  perdedores removidos. O merge é IRREVERSÍVEL no downgrade (as variantes
  fundidas não retornam).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "i9k4m7n2p5q8"
down_revision: str | None = "f7a3b9c2d5e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NORM = (
    "translate(lower(descricao), "
    "'áàâãäéèêëíìîïóòôõöúùûüç', 'aaaaaeeeeiiiiooooouuuuc')"
)

# Vencedor do grupo (ug, norm): órgão mais referenciado pelo fato; empate → menor id.
MERGE_SQL = f"""
WITH contagens AS (
    SELECT o.id,
           o.unidade_gestora_id AS ug,
           {NORM.replace("descricao", "o.descricao")} AS norm,
           (SELECT count(*) FROM despesas_fato f WHERE f.orgao_id = o.id) AS refs
    FROM dim_orgaos o
),
mapeamento AS (
    SELECT c.id AS id_antigo,
           first_value(c.id) OVER w AS id_novo
    FROM contagens c
    WINDOW w AS (PARTITION BY c.ug, c.norm ORDER BY c.refs DESC, c.id ASC)
)
UPDATE despesas_fato f
SET orgao_id = m.id_novo
FROM mapeamento m
WHERE f.orgao_id = m.id_antigo AND m.id_antigo <> m.id_novo
"""

DELETE_PERDEDORES_SQL = f"""
WITH contagens AS (
    SELECT o.id,
           o.unidade_gestora_id AS ug,
           {NORM.replace("descricao", "o.descricao")} AS norm,
           (SELECT count(*) FROM despesas_fato f WHERE f.orgao_id = o.id) AS refs
    FROM dim_orgaos o
),
mapeamento AS (
    SELECT c.id AS id_antigo,
           first_value(c.id) OVER w AS id_novo
    FROM contagens c
    WINDOW w AS (PARTITION BY c.ug, c.norm ORDER BY c.refs DESC, c.id ASC)
)
DELETE FROM dim_orgaos o
USING mapeamento m
WHERE o.id = m.id_antigo AND m.id_antigo <> m.id_novo
"""


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE dim_orgaos ADD COLUMN descricao_norm TEXT "
        f"GENERATED ALWAYS AS ({NORM}) STORED"
    )
    # Merge ANTES da unicidade nova: senão o constraint falha nas colisões.
    op.execute(MERGE_SQL)
    op.execute(DELETE_PERDEDORES_SQL)
    op.drop_constraint("uq_dim_orgaos_ug_descricao", "dim_orgaos", type_="unique")
    op.create_unique_constraint(
        "uq_dim_orgaos_ug_descricao_norm", "dim_orgaos", ["unidade_gestora_id", "descricao_norm"]
    )


def downgrade() -> None:
    # Merge é permanente: variantes fundidas não voltam (dado derivado —
    # reextração/reconsolidação recria tudo sob a regra nova).
    op.drop_constraint("uq_dim_orgaos_ug_descricao_norm", "dim_orgaos", type_="unique")
    op.create_unique_constraint(
        "uq_dim_orgaos_ug_descricao", "dim_orgaos", ["unidade_gestora_id", "descricao"]
    )
    op.drop_column("dim_orgaos", "descricao_norm")
