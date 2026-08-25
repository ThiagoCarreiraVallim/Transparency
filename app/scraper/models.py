"""Modelos ORM do scraper (tabelas de ETL de despesas, receitas, contratos e
licitações)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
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


class RawExtraction(Base):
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


class ExpenseStaging(Base):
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
        # Defesa em profundidade: o saneamento em _to_decimal já limita valores;
        # a constraint cobre escritores fora do pipeline. NaN falha na faixa.
        CheckConstraint(
            "vlr_empenhado BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_staging_vlr_empenhado",
        ),
        CheckConstraint(
            "vlr_liquidado BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_staging_vlr_liquidado",
        ),
        CheckConstraint(
            "vlr_pago BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_staging_vlr_pago",
        ),
        Index("ix_despesas_staging_exercicio_mes", "exercicio", "mes"),
        Index("ix_despesas_staging_ug_exercicio", "unidade_gestora_id", "exercicio"),
    )


class ReceitaStaging(Base):
    """Tabela flat espelhando o SDT ``AV19sdt_receitas`` do relatório receitas_v2.

    Schema REAL (recon 2026-08-22): árvore orçamentária com código de 14
    dígitos, código do pai (zeros = raiz), nível (``grau``) e quatro valores.
    Linhas de fonte de recurso usam ``codigo`` com sufixo ``_<n>``. O portal
    exige mês específico na consulta; extrair "sem filtro" usa o sentinel 0,
    mantendo a chave natural estável entre execuções.
    """

    __tablename__ = "receitas_staging"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int] = mapped_column(Integer, nullable=False)
    codigo: Mapped[str] = mapped_column(Text, nullable=False)
    descricao: Mapped[str] = mapped_column(Text, nullable=False, default="")
    nivel: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pai_codigo: Mapped[str | None] = mapped_column(Text, nullable=True)
    vlr_orcado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_ate_mes: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_no_mes: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_a_arrecadar: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    natural_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "vlr_orcado BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_receitas_vlr_orcado",
        ),
        CheckConstraint(
            "vlr_ate_mes BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_receitas_vlr_ate_mes",
        ),
        CheckConstraint(
            "vlr_no_mes BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_receitas_vlr_no_mes",
        ),
        CheckConstraint(
            "vlr_a_arrecadar BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_receitas_vlr_a_arrecadar",
        ),
        Index("ix_receitas_staging_ug_exercicio", "unidade_gestora_id", "exercicio"),
        Index("ix_receitas_staging_exercicio_mes", "exercicio", "mes"),
    )


class DespesaDetalheStaging(Base):
    """Tabela flat de empenhos individuais da tela GX ``despesas_por_credor_v2``.

    Schema REAL (recon R2 2026-08-24): a grade chega como HTML em
    ``gxProps[*].TB_GRID.Caption``; cada linha é um EMPENHO individual com
    dotação (elemento de despesa), credor, data e seis valores — cortes que a
    API REST ``despesas_v1`` (agregada por órgão) não expõe. Identidade via
    ``portal_id``, extraído do link de detalhamento do empenho.
    """

    __tablename__ = "despesas_detalhe_staging"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int] = mapped_column(Integer, nullable=False)
    portal_id: Mapped[int] = mapped_column(Integer, nullable=False)
    empenho_numero: Mapped[str] = mapped_column(Text, nullable=False)
    empenho_ano: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tipo: Mapped[str] = mapped_column(Text, nullable=False, default="")
    data_empenho: Mapped[date | None] = mapped_column(Date, nullable=True)
    dotacao: Mapped[str] = mapped_column(Text, nullable=False, default="")
    credor_nome: Mapped[str] = mapped_column(Text, nullable=False, default="")
    vlr_empenhado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_anulacao_empenho: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_liquidado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_anulacao_liquidacao: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_pago: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_anulacao_pagamento: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    natural_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "vlr_empenhado BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_desp_detalhe_vlr_empenhado",
        ),
        CheckConstraint(
            "vlr_anulacao_empenho BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_desp_detalhe_vlr_anul_empenho",
        ),
        CheckConstraint(
            "vlr_liquidado BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_desp_detalhe_vlr_liquidado",
        ),
        CheckConstraint(
            "vlr_anulacao_liquidacao BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_desp_detalhe_vlr_anul_liquid",
        ),
        CheckConstraint(
            "vlr_pago BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_desp_detalhe_vlr_pago",
        ),
        CheckConstraint(
            "vlr_anulacao_pagamento BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_desp_detalhe_vlr_anul_pagto",
        ),
        Index("ix_despesas_detalhe_staging_ug_exercicio", "unidade_gestora_id", "exercicio"),
        Index("ix_despesas_detalhe_staging_exercicio_mes", "exercicio", "mes"),
        Index("ix_despesas_detalhe_staging_portal_id", "portal_id"),
    )


class ContratoStaging(Base):
    """Tabela flat espelhando o SDT ``AV32sdt_contratos`` do relatório contratos_v2.

    Schema REAL (recon R1 2026-08-22): contratos por (UG, exercício) com
    fornecedor, objeto, vigências e valor. ``contrato_num_ano`` NÃO é único
    (139 distintos em 140 linhas), então a identidade usa ``portal_id``
    (``contrato_id``). A tela não tem filtro de mês; datas usam a sentinela GX
    ``"0000-00-00"``, normalizada para NULL.
    """

    __tablename__ = "contratos_staging"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    portal_id: Mapped[int] = mapped_column(Integer, nullable=False)
    numero_ano: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fornecedor_nome: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fornecedor_cpf_cnpj: Mapped[str] = mapped_column(Text, nullable=False, default="")
    objeto: Mapped[str] = mapped_column(Text, nullable=False, default="")
    situacao_codigo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    situacao: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tipo_codigo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tipo: Mapped[str] = mapped_column(Text, nullable=False, default="")
    vigencia_inicio: Mapped[date | None] = mapped_column(Date, nullable=True)
    vigencia_fim: Mapped[date | None] = mapped_column(Date, nullable=True)
    nova_vigencia: Mapped[date | None] = mapped_column(Date, nullable=True)
    vlr_contrato: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    natural_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "vlr_contrato BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_contratos_vlr_contrato",
        ),
        Index("ix_contratos_staging_ug_exercicio", "unidade_gestora_id", "exercicio"),
        Index("ix_contratos_staging_portal_id", "portal_id"),
    )


class RemuneracaoStaging(Base):
    """Tabela flat de cargos da grade ``gxProps[*].TB_GRID.Caption`` do
    relatório tabela_remuneracao_v2.

    Schema REAL (recon R2 2026-08-26): a tela é a TABELA SALARIAL da UG — um
    cargo por linha com situação, sem filtro de mês/exercício (snapshot
    vigente). A remuneração individual por servidor está em folha_pagamento_v2.
    Identidade via ``portal_id``, extraído do link do popup de detalhe
    (``tabela_remuneracao_detalhe_v2?<id>``), onde vivem classe/nível/valor.
    """

    __tablename__ = "remuneracao_staging"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    portal_id: Mapped[int] = mapped_column(Integer, nullable=False)
    cargo_codigo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cargo_nome: Mapped[str] = mapped_column(Text, nullable=False, default="")
    situacao: Mapped[str] = mapped_column(Text, nullable=False, default="")
    natural_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        Index("ix_remuneracao_staging_ug", "unidade_gestora_id"),
        Index("ix_remuneracao_staging_portal_id", "portal_id"),
    )


class FolhaStaging(Base):
    """Tabela flat de servidores da grade ``gxProps[*].TB_GRID.Caption`` do
    relatório folha_pagamento_v2.

    Schema REAL (recon R2 2026-08-26): a folha completa da competência chega
    em UMA resposta AJAX (sem paginação); o SDT ``AV21sdt_folha_pagamento_item``
    só traz a primeira linha e a listagem vive no HTML de TB_GRID.Caption —
    nome, cargo, três valores e status; o link de detalhamento fornece
    ``competencia_id``, ``folha_mensal_id`` (identidade do registro),
    ``servidor_id`` e matrícula. Dado público por publicação legal: mantém-se o
    nome; nenhum documento pessoal além do que o portal expõe.
    """

    __tablename__ = "folha_staging"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    mes: Mapped[int] = mapped_column(Integer, nullable=False)
    competencia_portal_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    portal_id: Mapped[int] = mapped_column(Integer, nullable=False)
    servidor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    matricula: Mapped[int | None] = mapped_column(Integer, nullable=True)
    servidor_nome: Mapped[str] = mapped_column(Text, nullable=False, default="")
    cargo: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    vlr_proventos: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_descontos: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_liquido: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    natural_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "vlr_proventos BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_folha_vlr_proventos",
        ),
        CheckConstraint(
            "vlr_descontos BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_folha_vlr_descontos",
        ),
        CheckConstraint(
            "vlr_liquido BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_folha_vlr_liquido",
        ),
        Index("ix_folha_staging_ug_exercicio", "unidade_gestora_id", "exercicio"),
        Index("ix_folha_staging_exercicio_mes", "exercicio", "mes"),
        Index("ix_folha_staging_servidor_id", "servidor_id"),
    )


class LicitacaoStaging(Base):
    """Tabela flat espelhando o SDT ``AV17sdt_licitacoes`` do relatório licitacoes_v2.

    Schema REAL (recon R1 2026-08-22): licitações por (UG, exercício) com
    modalidade, status, processo de compra, datas e valores. O campo numérico
    ``valor_referencia`` chega sempre zerado — o valor real está em
    ``valor_referencia_str`` (formato BR). Datas usam a sentinela GX
    ``"0000-00-00"``, normalizada para NULL.
    """

    __tablename__ = "licitacoes_staging"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, nullable=False)
    exercicio: Mapped[int] = mapped_column(Integer, nullable=False)
    portal_id: Mapped[int] = mapped_column(Integer, nullable=False)
    numero_ano: Mapped[str] = mapped_column(Text, nullable=False, default="")
    objeto: Mapped[str] = mapped_column(Text, nullable=False, default="")
    modalidade_codigo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    modalidade: Mapped[str] = mapped_column(Text, nullable=False, default="")
    modalidade_numero_ano: Mapped[str | None] = mapped_column(Text, nullable=True)
    processo_compra_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    processo_compra_numero_ano: Mapped[str | None] = mapped_column(Text, nullable=True)
    status_codigo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    abertura_data: Mapped[date | None] = mapped_column(Date, nullable=True)
    entrega_data: Mapped[date | None] = mapped_column(Date, nullable=True)
    abertura_proposta_data: Mapped[date | None] = mapped_column(Date, nullable=True)
    abertura_proposta_hora: Mapped[str | None] = mapped_column(Text, nullable=True)
    suspensao_inicio: Mapped[date | None] = mapped_column(Date, nullable=True)
    publicacao_data: Mapped[date | None] = mapped_column(Date, nullable=True)
    vlr_referencia: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    vlr_homologado: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    percent_economicidade: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sigilo_pncp: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    cancela_tipo: Mapped[str] = mapped_column(Text, nullable=False, default="")
    edital_arquivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    natural_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "vlr_referencia BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_licitacoes_vlr_referencia",
        ),
        CheckConstraint(
            "vlr_homologado BETWEEN -999999999999.99 AND 999999999999.99",
            name="ck_licitacoes_vlr_homologado",
        ),
        Index("ix_licitacoes_staging_ug_exercicio", "unidade_gestora_id", "exercicio"),
        Index("ix_licitacoes_staging_portal_id", "portal_id"),
    )


class ExtractionRun(Base):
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


class ExtractionCheckpoint(Base):
    """Último mês processado com sucesso por (relatorio, UG, exercício)."""

    __tablename__ = "extracao_checkpoints"

    relatorio: Mapped[str] = mapped_column(Text, primary_key=True)
    unidade_gestora_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exercicio: Mapped[int] = mapped_column(Integer, primary_key=True)
    ultimo_mes_ok: Mapped[int | None] = mapped_column(Integer, nullable=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
