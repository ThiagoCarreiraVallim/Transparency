"""Dependências FastAPI compartilhadas: paginação e autenticação admin.

A sessão de banco vem de :func:`app.core.db.get_session`; aqui ficam apenas as
dependências específicas da camada HTTP.
"""

import secrets
from typing import Annotated, NamedTuple

from fastapi import Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.db import SessionFactory


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Factory de sessões padrão (substituível via dependency_overrides)."""
    return SessionFactory


SessionFactoryDep = Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)]


class Pagination(NamedTuple):
    """Janela offset/limit já validada pelo FastAPI."""

    limit: int
    offset: int


def pagination(
    limit: int = Query(20, ge=1, le=100, description="Tamanho da página (1-100)"),
    offset: int = Query(0, ge=0, description="Deslocamento inicial"),
) -> Pagination:
    """Dependência de paginação offset/limit com limites duros."""
    return Pagination(limit=limit, offset=offset)


PaginationDep = Annotated[Pagination, Depends(pagination)]


def require_admin(
    x_admin_key: Annotated[
        str | None,
        Header(description="Chave administrativa (ADMIN_API_KEY)"),
    ] = None,
) -> None:
    """Protege rotas administrativas via header ``X-Admin-Key``.

    Sem ``admin_api_key`` configurada o recurso é desativado e responde 404
    (não revela existência). Chave ausente ou incorreta → 403. A comparação
    usa a variante bytes de ``compare_digest``: aceita qualquer byte no header
    (não-ASCII causaria TypeError na variante str).
    """
    key = get_settings().admin_api_key
    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if x_admin_key is None or not secrets.compare_digest(x_admin_key.encode(), key.encode()):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)
