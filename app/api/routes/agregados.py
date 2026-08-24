"""Endpoints públicos de agregados (materialized views analíticas)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.views import (
    mv_category_spend,
    mv_monthly_totals,
    mv_org_unit_spend,
)
from app.core.db import get_session
from app.schemas.api import CategoryAggregateOut, MonthlyAggregateOut, OrgUnitAggregateOut

router = APIRouter(prefix="/agregados", tags=["agregados"])

MONTHLY_HARD_LIMIT = 500
CATEGORIES_DEFAULT_LIMIT = 200
CATEGORIES_HARD_LIMIT = 1000
ORG_UNITS_DEFAULT_LIMIT = 50
ORG_UNITS_HARD_LIMIT = 200


@router.get("/mensal", response_model=list[MonthlyAggregateOut])
async def monthly_aggregate(
    session: Annotated[AsyncSession, Depends(get_session)],
    ano: Annotated[int | None, Query(ge=1900, le=2200)] = None,
    ug: Annotated[int | None, Query(ge=1, description="Unidade gestora")] = None,
) -> list[MonthlyAggregateOut]:
    """Totais OFICIAIS empenhado/liquidado/pago por mês (mv_total_mensal).

    Fonte = linha de total que a própria API do portal devolve; a soma bruta
    dos demais rótulos infla ~7x por cortes de dimensão sobrepostos.
    """
    filters = []
    if ano is not None:
        filters.append(mv_monthly_totals.c.exercicio == ano)
    if ug is not None:
        filters.append(mv_monthly_totals.c.unidade_gestora_id == ug)
    rows = (
        await session.execute(
            select(mv_monthly_totals)
            .where(*filters)
            .order_by(
                mv_monthly_totals.c.exercicio.desc(),
                mv_monthly_totals.c.mes.desc(),
            )
            .limit(MONTHLY_HARD_LIMIT)
        )
    ).all()
    return [MonthlyAggregateOut.model_validate(linha._mapping) for linha in rows]


@router.get("/categorias", response_model=list[CategoryAggregateOut])
async def category_aggregates(
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=CATEGORIES_HARD_LIMIT,
            description=f"Padrão {CATEGORIES_DEFAULT_LIMIT}; teto {CATEGORIES_HARD_LIMIT}",
        ),
    ] = CATEGORIES_DEFAULT_LIMIT,
    ano: Annotated[int | None, Query(ge=1900, le=2200)] = None,
    mes: Annotated[int | None, Query(ge=1, le=12)] = None,
) -> list[CategoryAggregateOut]:
    """Totais por categoria temática e mês (mv_gasto_categoria)."""
    filters = []
    if ano is not None:
        filters.append(mv_category_spend.c.exercicio == ano)
    if mes is not None:
        filters.append(mv_category_spend.c.mes == mes)
    rows = (
        await session.execute(
            select(mv_category_spend)
            .where(*filters)
            .order_by(
                mv_category_spend.c.exercicio.desc(),
                mv_category_spend.c.mes.desc(),
                mv_category_spend.c.slug,
            )
            .limit(limit)
        )
    ).all()
    return [CategoryAggregateOut.model_validate(linha._mapping) for linha in rows]


@router.get("/orgaos", response_model=list[OrgUnitAggregateOut])
async def org_unit_aggregates(
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=ORG_UNITS_HARD_LIMIT,
            description=f"Padrão {ORG_UNITS_DEFAULT_LIMIT}; teto {ORG_UNITS_HARD_LIMIT}",
        ),
    ] = ORG_UNITS_DEFAULT_LIMIT,
    ano: Annotated[int | None, Query(ge=1900, le=2200)] = None,
    mes: Annotated[int | None, Query(ge=1, le=12)] = None,
    ug: Annotated[int | None, Query(ge=1, description="Unidade gestora")] = None,
) -> list[OrgUnitAggregateOut]:
    """Totais por órgão e mês, maiores pagamentos primeiro (mv_gasto_orgao)."""
    filters = []
    if ano is not None:
        filters.append(mv_org_unit_spend.c.exercicio == ano)
    if mes is not None:
        filters.append(mv_org_unit_spend.c.mes == mes)
    if ug is not None:
        filters.append(mv_org_unit_spend.c.unidade_gestora_id == ug)
    rows = (
        await session.execute(
            select(mv_org_unit_spend)
            .where(*filters)
            # Tie-breaker determinístico para corte estável no limite.
            .order_by(
                mv_org_unit_spend.c.total_pago.desc(),
                mv_org_unit_spend.c.unidade_gestora_id,
                mv_org_unit_spend.c.exercicio,
                mv_org_unit_spend.c.mes,
                mv_org_unit_spend.c.orgao_id,
            )
            .limit(limit)
        )
    ).all()
    return [OrgUnitAggregateOut.model_validate(linha._mapping) for linha in rows]
