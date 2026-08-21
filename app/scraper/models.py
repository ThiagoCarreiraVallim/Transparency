"""Modelos ORM do scraper (tabelas de ETL de despesas)."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Computed,
    DateTime,
    Index,
    Integer,
    Numeric,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class RawExtracao(Base):
    """Payload bruto retornado pela API, página a página (trilha de auditoria)."""

    __tablename__ = "raw_extracoes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    relatorio: Mapped[str] = mapped_column(Text, nullable=False)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pagina: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    payload: Mapped[dict[str, Any] | list[Any]] = mapped_column(JSONB, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        Index(
            "ix_raw_extracoes_relatorio_ug_exercicio_mes",
            "relatorio",
            "unidade_gestora_id",
            "exercicio",
            "mes",
        ),
    )


class DespesaStaging(Base):
    """Tabela flat espelhando os campos reais da API despesas_v1.

    Schema REAL observado (diagnóstico 2026-08-21): cada registro traz apenas
    ``orgao_descricao`` (str) e três valores numéricos como float. A resposta é um
    array JSON sem envelope de paginação.
    """

    __tablename__ = "despesas_staging"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int] = mapped_column(Integer, nullable=False)
    orgao_descricao: Mapped[str] = mapped_column(Text, nullable=False)
    vlr_empenhado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_liquidado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_pago: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    natural_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)

    # Colunas derivadas (geradas pelo banco) para consulta/agrupamento eficiente.
    orgao_codigo: Mapped[str | None] = mapped_column(
        Text,
        Computed("nullif(split_part(orgao_descricao, ' - ', 1), '')", persisted=True),
        nullable=True,
    )
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    __table_args__ = (
        Index("ix_despesas_staging_exercicio_mes", "exercicio", "mes"),
        Index("ix_despesas_staging_ug_exercicio", "unidade_gestora_id", "exercicio"),
    )


class ExtracaoExecucao(Base):
    """Uma execução do pipeline de extração (métricas e status)."""

    __tablename__ = "extracao_execucoes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    relatorio: Mapped[str] = mapped_column(Text, nullable=False)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="running")
    paginas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    registros_recebidos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inseridos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    atualizados: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    erro: Mapped[str | None] = mapped_column(Text, nullable=True)
    iniciado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    finalizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExtracaoCheckpoint(Base):
    """Último mês processado com sucesso por (relatorio, UG, exercício)."""

    __tablename__ = "extracao_checkpoints"

    relatorio: Mapped[str] = mapped_column(Text, primary_key=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exercicio: Mapped[int] = mapped_column(Integer, primary_key=True)
    ultimo_mes_ok: Mapped[int | None] = mapped_column(Integer, nullable=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
