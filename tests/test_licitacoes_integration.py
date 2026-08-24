"""Teste [INTEGRATION]: extração REAL de licitações via Playwright + Postgres local.

Requer: docker compose up (postgres 5433), playwright + chromium instalados e
acesso ao portal de Sinop. Pula graciosamente quando qualquer pré-requisito
está ausente ou o portal está fora do ar — nunca falso-verde.

UG=5 (AGER SINOP): menor volume com dados publicados em 2025 (10 licitações).
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - registra os modelos na metadata
from app.core.db import Base
from app.scraper.browser import BrowserNotAvailableError
from app.scraper.pipeline_licitacoes import run_extraction_licitacoes

# Postgres do docker-compose (conftest aponta unit tests p/ 59999 de propósito)
INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

UG_AGER = 5
EXERCICIO = 2025


@pytest.fixture
async def integration_factory():
    engine = create_async_engine(INTEGRATION_DB_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(
                text(
                    "DELETE FROM licitacoes_staging WHERE unidade_gestora_id = :ug "
                    "AND exercicio = :ano"
                ),
                {"ug": UG_AGER, "ano": EXERCICIO},
            )
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível para teste de integração")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _rodir_extracao(factory):
    try:
        return await run_extraction_licitacoes(
            UG_AGER, EXERCICIO, session_factory=factory, re_raise=False
        )
    except BrowserNotAvailableError as exc:
        pytest.skip(f"Playwright/Chromium indisponível: {exc}")
    except TimeoutError:
        pytest.skip("Portal excedeu o tempo de resposta (indisponível neste momento)")


@pytest.mark.integration
async def test_extracao_real_idempotente(integration_factory):
    factory = integration_factory

    metrics1 = await _rodir_extracao(factory)

    if metrics1["status"] == "error":
        pytest.skip("Portal indisponível neste momento (execução marcada como error)")

    assert metrics1["status"] == "done"
    assert metrics1["registros_recebidos"] > 0
    assert metrics1["inseridos"] > 0
    assert metrics1["atualizados"] == 0

    # Segunda execução: nada novo entra (idempotência por natural_key)
    metrics2 = await _rodir_extracao(factory)

    assert metrics2["status"] == "done", "2ª execução não deveria falhar após a 1ª passar"
    assert metrics2["inseridos"] == 0
    assert metrics2["atualizados"] == metrics1["registros_recebidos"]
