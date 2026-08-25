import asyncio
import os

os.environ["DATABASE_URL"] = (
    "postgresql+asyncpg://transparency:transparency@localhost:59999/transparency_test"
)
os.environ["APP_ENV"] = "test"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_session_factory
from app.core.db import get_session
from app.main import create_app

INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"


@pytest.fixture
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def integration_factory():
    """Factory de sessões contra o Postgres local (5433); pula se indisponível.

    ``NullPool`` é obrigatório: o engine sobrevive aos event loops individuais
    dos testes, então conexões não podem ser reutilizadas entre loops.
    """

    async def _create():
        engine = create_async_engine(INTEGRATION_DB_URL, poolclass=NullPool)
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except SQLAlchemyError:
            await engine.dispose()
            return None
        return engine, async_sessionmaker(engine, expire_on_commit=False)

    result = asyncio.run(_create())
    if result is None:
        pytest.skip("Postgres local (5433) indisponível para testes de API")
    engine, factory = result
    yield factory
    asyncio.run(engine.dispose())


@pytest.fixture
def api_integration(integration_factory):
    """TestClient com as dependências de sessão sobrepostas ao Postgres 5433.

    O conftest aponta DATABASE_URL para uma porta morta ANTES dos imports;
    aqui sobrepomos ``get_session``/``get_session_factory`` (padrão canônico
    do FastAPI) para que as rotas falem com o banco de integração real.
    """
    factory = integration_factory

    async def _override_session():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app = create_app()
    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[get_session_factory] = lambda: factory
    return TestClient(app)
