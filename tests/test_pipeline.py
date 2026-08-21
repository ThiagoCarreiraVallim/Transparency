"""Teste [INTEGRATION]: run_extraction real contra postgres local + API real.

Requer: docker compose up (postgres 5433) e acesso à internet.
Se a API externa falhar, o pipeline marca a execução como error e o teste
pula com pytest.skip — nunca falso-verde. Sem postgres local, também pula.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - registra os modelos na metadata
from app.core.db import Base
from app.scraper.pipeline import run_extraction

# Postgres do docker-compose (conftest aponta unit tests p/ 59999 de propósito)
INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

UG_CAMARA = 6  # menor volume
EXERCICIO, MES = 2024, 1


@pytest.fixture
async def integration_factory():
    engine = create_async_engine(INTEGRATION_DB_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # Estado limpo para este cenário (idempotência medida dentro do teste)
            await conn.execute(
                text(
                    "DELETE FROM despesas_staging WHERE unidade_gestora_id = :ug "
                    "AND exercicio = :ano AND mes = :mes"
                ),
                {"ug": UG_CAMARA, "ano": EXERCICIO, "mes": MES},
            )
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível para teste de integração")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.mark.integration
async def test_run_extraction_idempotente(integration_factory):
    factory = integration_factory

    metrics1 = await run_extraction(
        UG_CAMARA, EXERCICIO, MES, session_factory=factory, re_raise=False
    )
    if metrics1["status"] == "error":
        pytest.skip("API externa indisponível neste momento (execução marcada como error)")

    assert metrics1["status"] == "done"
    assert metrics1["registros_recebidos"] > 0
    assert metrics1["inseridos"] > 0
    assert metrics1["atualizados"] == 0

    # Segunda execução: nada novo entra, tudo é atualizado (idempotência)
    metrics2 = await run_extraction(
        UG_CAMARA, EXERCICIO, MES, session_factory=factory, re_raise=False
    )

    assert metrics2["status"] == "done", "2ª execução não deveria falhar após a 1ª passar"
    assert metrics2["registros_recebidos"] == metrics1["registros_recebidos"]
    assert metrics2["inseridos"] == 0
    assert metrics2["atualizados"] == metrics1["registros_recebidos"]
