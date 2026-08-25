"""Modelos dimensionais da camada analítica (star-schema mínimo).

``dim_categorias`` (seed fixo), ``dim_orgaos`` (deduplicado por UG+descrição)
e ``despesas_fato`` (1:1 com o staging via ``staging_key``). As materialized
views ficam em :mod:`app.analytics.views` com ``MetaData`` próprio, pois
``Base.metadata.create_all`` não sabe criar matviews.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class DimCategoria(Base):
    """Categoria temática fixa (seed via migration e/ou consolidar)."""

    __tablename__ = "dim_categorias"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    nome: Mapped[str] = mapped_column(Text, nullable=False)


class DimOrgUnit(Base):
    """Órgão deduplicado por (unidade_gestora_id, ``descricao_norm``).

    ``descricao_norm`` = descrição em minúsculas sem acentos (gerada pelo
    banco com a mesma tabela de transliteração de
    :mod:`app.analytics.textnorm`): variantes tipo "CAMARA"/"CÂMARA" caem na
    MESMA dimensão. ``descricao`` mantém a forma canônica exibida.

    Mesma descrição normalizada em UGs diferentes = órgãos distintos.
    ``codigo`` NÃO é único no dado real: o portal reutiliza códigos entre
    descrições distintas na mesma UG e entre UGs — por isso recebe apenas
    índice comum.
    """

    __tablename__ = "dim_orgaos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    codigo: Mapped[str | None] = mapped_column(Text, nullable=True)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    descricao_norm: Mapped[str] = mapped_column(
        Text,
        Computed(
            "translate(lower(descricao), 'áàâãäéèêëíìîïóòôõöúùûüç', 'aaaaaeeeeiiiiooooouuuuc')",
            persisted=True,
        ),
    )
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "unidade_gestora_id", "descricao_norm", name="uq_dim_orgaos_ug_descricao_norm"
        ),
        Index("ix_dim_orgaos_codigo", "codigo"),
        Index("ix_dim_orgaos_ug", "unidade_gestora_id"),
    )


class ExpenseFact(Base):
    """Fato analítico derivado do staging (um por linha de staging)."""

    __tablename__ = "despesas_fato"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    staging_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int] = mapped_column(Integer, nullable=False)
    orgao_id: Mapped[int] = mapped_column(ForeignKey("dim_orgaos.id"), nullable=False)
    categoria_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("dim_categorias.id"), nullable=False
    )
    vlr_empenhado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_liquidado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_pago: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    # True na linha "DESPESAS" que a API devolve como TOTAL oficial do mês.
    # As demais linhas são cortes por dimensão (função/programa/órgão…) que se
    # SOBREPÕEM ~7x — somá-las infla o total; use esta flag p/ totais corretos.
    eh_total: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        # Faixa plausível p/ orçamento municipal; em PostgreSQL, NaN falha em
        # qualquer comparação de faixa — a constraint também o rejeita.
        CheckConstraint(
            "vlr_empenhado BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_fato_vlr_empenhado",
        ),
        CheckConstraint(
            "vlr_liquidado BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_fato_vlr_liquidado",
        ),
        CheckConstraint(
            "vlr_pago BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_fato_vlr_pago",
        ),
        Index("ix_despesas_fato_exercicio_mes", "exercicio", "mes"),
        Index(
            "ix_despesas_fato_categoria_exercicio_mes",
            "categoria_id",
            "exercicio",
            "mes",
        ),
        Index("ix_despesas_fato_orgao_exercicio", "orgao_id", "exercicio"),
    )
