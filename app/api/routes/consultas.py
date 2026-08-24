"""Endpoints públicos de consulta (fato, dimensões e status do ETL)."""

import unicodedata
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.models import DimCategoria, DimOrgUnit, ExpenseFact
from app.api.deps import PaginationDep
from app.core.db import get_session
from app.schemas.api import (
    CategoriaOut,
    ExpenseOut,
    ExtractionRunOut,
    OrgaoOut,
    Page,
)
from app.scraper.models import ExtractionRun

router = APIRouter(tags=["consultas"])

# Espelha a normalização do classificador (minúsculas sem acento) em SQL,
# sem depender da extensão unaccent.
_TRANSLIT_FROM = "áàâãäéèêëíìîïóòôõöúùûüçÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇ"
_TRANSLIT_TO = "aaaaaeeeeiiiiooooouuuucaaaaaeeeeiiiiooooouuuuc"

STATUS_LIMIT = 20


def _normalize_text(texto: str) -> str:
    """Minúsculas sem acentos — mesmo critério do classificador (NFD lower)."""
    decomposto = unicodedata.normalize("NFD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower()


@router.get("/despesas", response_model=Page[ExpenseOut])
async def list_expenses(
    session: Annotated[AsyncSession, Depends(get_session)],
    pagination: PaginationDep,
    ano: Annotated[int | None, Query(ge=1900, le=2200, description="Exercício")] = None,
    mes: Annotated[int | None, Query(ge=1, le=12, description="Mês (1-12)")] = None,
    ug: Annotated[
        int | None, Query(ge=1, description="Unidade gestora (conhecidas: 1, 4, 5, 6)")
    ] = None,
    categoria: Annotated[str | None, Query(description="Slug da categoria temática")] = None,
    orgao_id: Annotated[int | None, Query(ge=1)] = None,
    valor_minimo: Annotated[
        float | None,
        Query(ge=0, allow_inf_nan=False, description="Filtra vlr_pago >= valor"),
    ] = None,
) -> Page[ExpenseOut]:
    """Consulta paginada do fato analítico com dimensões resolvidas."""
    stmt = (
        select(
            ExpenseFact.unidade_gestora_id,
            ExpenseFact.exercicio,
            ExpenseFact.mes,
            DimOrgUnit.id.label("orgao_id"),
            DimOrgUnit.codigo.label("orgao_codigo"),
            DimOrgUnit.descricao.label("orgao_descricao"),
            DimCategoria.slug.label("categoria_slug"),
            ExpenseFact.vlr_empenhado,
            ExpenseFact.vlr_liquidado,
            ExpenseFact.vlr_pago,
        )
        .join(DimOrgUnit, DimOrgUnit.id == ExpenseFact.orgao_id)
        .join(DimCategoria, DimCategoria.id == ExpenseFact.categoria_id)
    )
    if ano is not None:
        stmt = stmt.where(ExpenseFact.exercicio == ano)
    if mes is not None:
        stmt = stmt.where(ExpenseFact.mes == mes)
    if ug is not None:
        stmt = stmt.where(ExpenseFact.unidade_gestora_id == ug)
    if categoria is not None:
        stmt = stmt.where(DimCategoria.slug == categoria)
    if orgao_id is not None:
        stmt = stmt.where(ExpenseFact.orgao_id == orgao_id)
    if valor_minimo is not None:
        stmt = stmt.where(ExpenseFact.vlr_pago >= valor_minimo)

    # Tie-breaker único (id): paginação determinística mesmo com empates de valor.
    ordering = (
        ExpenseFact.exercicio.desc(),
        ExpenseFact.mes.desc(),
        ExpenseFact.vlr_pago.desc(),
        ExpenseFact.id.desc(),
    )
    substmt = stmt.order_by(*ordering).subquery()
    total = await session.scalar(select(func.count()).select_from(substmt))
    linhas = (
        await session.execute(
            stmt.order_by(*ordering).limit(pagination.limit).offset(pagination.offset)
        )
    ).all()
    itens = [ExpenseOut.model_validate(linha._mapping) for linha in linhas]
    return Page(itens=itens, total=total or 0, limit=pagination.limit, offset=pagination.offset)


@router.get("/categorias", response_model=list[CategoriaOut])
async def list_categories(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[CategoriaOut]:
    """Dimensão completa de categorias temáticas."""
    return list(
        (await session.execute(select(DimCategoria).order_by(DimCategoria.id))).scalars().all()
    )


@router.get("/orgaos", response_model=Page[OrgaoOut])
async def list_org_units(
    session: Annotated[AsyncSession, Depends(get_session)],
    pagination: PaginationDep,
    ug: Annotated[int | None, Query(ge=1, description="Unidade gestora")] = None,
    q: Annotated[str | None, Query(min_length=1, description="Busca textual na descrição")] = None,
) -> Page[OrgaoOut]:
    """Dimensão de órgãos com busca case/acento-insensitive e paginação leve."""
    filtros = []
    if ug is not None:
        filtros.append(DimOrgUnit.unidade_gestora_id == ug)
    if q is not None:
        normalized_description = func.lower(
            func.translate(DimOrgUnit.descricao, _TRANSLIT_FROM, _TRANSLIT_TO)
        )
        filtros.append(normalized_description.contains(_normalize_text(q)))

    base = select(DimOrgUnit).where(*filtros).order_by(DimOrgUnit.id).subquery()
    total = await session.scalar(select(func.count()).select_from(base))
    orgaos = (
        (
            await session.execute(
                select(DimOrgUnit)
                .where(*filtros)
                .order_by(DimOrgUnit.id)
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page(
        itens=list(orgaos), total=total or 0, limit=pagination.limit, offset=pagination.offset
    )


@router.get("/extracoes/status", response_model=list[ExtractionRunOut], tags=["status"])
async def extraction_status(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[ExtractionRunOut]:
    """Últimas execuções do ETL (mais recentes primeiro, máx. 20)."""
    execucoes = (
        (
            await session.execute(
                select(ExtractionRun).order_by(ExtractionRun.id.desc()).limit(STATUS_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    return list(execucoes)
