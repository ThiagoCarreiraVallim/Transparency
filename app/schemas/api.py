"""Contratos de saída da API REST.

Valores monetários (``Numeric(18, 2)`` no Postgres) são serializados como
``float``: para uma API pública de consulta, a perda é apenas cosmética — os
valores têm 2 casas decimais e cabem com folga na mantissa do double. Quem
precisar de precisão exata (contabilidade) deve consumir o banco diretamente.
"""

from datetime import datetime

from pydantic import BaseModel


class Page[T](BaseModel):
    """Envelope de paginação offset/limit."""

    itens: list[T]
    total: int
    limit: int
    offset: int


class ExpenseOut(BaseModel):
    """Linha do fato analítico com dimensões resolvidas (JOIN)."""

    unidade_gestora_id: int
    exercicio: int
    mes: int
    orgao_id: int
    orgao_codigo: str | None
    orgao_descricao: str
    categoria_slug: str
    vlr_empenhado: float
    vlr_liquidado: float
    vlr_pago: float


class MonthlyAggregateOut(BaseModel):
    """Totais de um (UG, exercício, mês) — linha de mv_gasto_mensal."""

    unidade_gestora_id: int
    exercicio: int
    mes: int
    total_empenhado: float
    total_liquidado: float
    total_pago: float


class CategoryAggregateOut(BaseModel):
    """Totais por categoria/mês — linha de mv_gasto_categoria."""

    exercicio: int
    mes: int
    categoria_id: int
    slug: str
    total_empenhado: float
    total_liquidado: float
    total_pago: float


class OrgUnitAggregateOut(BaseModel):
    """Totais por órgão/mês — linha de mv_gasto_orgao."""

    unidade_gestora_id: int
    exercicio: int
    mes: int
    orgao_id: int
    orgao_codigo: str | None
    orgao_descricao: str
    total_empenhado: float
    total_liquidado: float
    total_pago: float


class CategoriaOut(BaseModel):
    """Categoria temática fixa (dim_categorias)."""

    id: int
    slug: str
    nome: str


class OrgaoOut(BaseModel):
    """Órgão deduplicado por UG+descrição (dim_orgaos)."""

    id: int
    codigo: str | None
    descricao: str
    unidade_gestora_id: int


class ExtractionRunOut(BaseModel):
    """Execução histórica do pipeline de extração (ETL)."""

    id: int
    relatorio: str
    unidade_gestora_id: int
    exercicio: int
    mes: int | None
    status: str
    paginas: int
    registros_recebidos: int
    inseridos: int
    atualizados: int
    iniciado_em: datetime
    finalizado_em: datetime | None


class ConsolidateOut(BaseModel):
    """Métricas retornadas por ``consolidar()``."""

    orgaos_novos: int
    fatos_inseridos: int
    fatos_atualizados: int


class RefreshViewsOut(BaseModel):
    """Views materializadas atualizadas pelo refresh."""

    views_atualizadas: list[str]
