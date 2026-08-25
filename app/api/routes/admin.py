"""Rotas administrativas protegidas por ``X-Admin-Key``.

Desativadas por padrão: sem ``ADMIN_API_KEY`` configurada toda rota
responde 404 (o recurso nem é revelado).

Os imports pesados ficam dentro dos handlers: ``app.analytics.consolidation``
e ``app.scraper.pipeline`` formam um ciclo de importação que só resolve com
ordem específica; adiar o import isola as rotas dessa sensibilidade.
"""

from fastapi import APIRouter, Depends

from app.api.deps import SessionFactoryDep, require_admin
from app.schemas.api import ConsolidateOut, RefreshViewsOut

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.post("/consolidar", response_model=ConsolidateOut)
async def post_consolidate(factory: SessionFactoryDep) -> ConsolidateOut:
    """Consolida o staging no modelo dimensional (idempotente)."""
    from app.analytics.consolidation import consolidate

    return ConsolidateOut(**await consolidate(factory))


@router.post("/refresh-views", response_model=RefreshViewsOut)
async def post_refresh_views(factory: SessionFactoryDep) -> RefreshViewsOut:
    """Atualiza as materialized views analíticas (REFRESH CONCURRENTLY)."""
    from app.analytics.views import refresh_views

    return RefreshViewsOut(views_atualizadas=await refresh_views(factory))
