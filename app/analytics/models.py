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


class DimOrgao(Base):
    """Órgão deduplicado por (unidade_gestora_id, descricao).

    Mesma descrição em UGs diferentes = órgãos distintos. ``codigo`` NÃO é
    único no dado real: o portal reutiliza códigos entre descrições distintas
    na mesma UG (ex.: "14" cobre 542 descrições em UG1) e entre UGs ("0001"
    existe na UG1 e na UG6) — por isso recebe apenas índice comum.
    """

    __tablename__ = "dim_orgaos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    codigo: Mapped[str | None] = mapped_column(Text, nullable=True)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "unidade_gestora_id", "descricao", name="uq_dim_orgaos_ug_descricao"
        ),
        Index("ix_dim_orgaos_codigo", "codigo"),
        Index("ix_dim_orgaos_ug", "unidade_gestora_id"),
    )


class DespesaFato(Base):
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
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        Index("ix_despesas_fato_exercicio_mes", "exercicio", "mes"),
        Index(
            "ix_despesas_fato_categoria_exercicio_mes",
            "categoria_id",
            "exercicio",
            "mes",
        ),
        Index("ix_despesas_fato_orgao_exercicio", "orgao_id", "exercicio"),
    )
