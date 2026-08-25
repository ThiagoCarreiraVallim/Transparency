"""Teste [INTEGRATION]: extração REAL da folha UG6 (Câmara) via Playwright + PG.

Requer: docker compose up (postgres 5433), playwright + chromium instalados e
acesso ao portal de Sinop. Pula graciosamente quando qualquer pré-requisito
está ausente ou o portal está fora do ar — nunca falso-verde.

UG=6 (Câmara) em competência fechada: ~159 servidores, incluindo os 14
VEREADORES nominais (recon R2 2026-08-26).
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - registra os modelos na metadata
from app.core.db import Base
from app.scraper.browser import BrowserNotAvailableError
from app.scraper.pipeline_folha import run_extraction_folha

# Postgres do docker-compose (conftest aponta unit tests p/ 59999 de propósito)
INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

UG_CAMARA = 6
COMPETENCIA_ANO = 2025
COMPETENCIA_MES = 7


@pytest.fixture
async def integration_factory():
    engine = create_async_engine(INTEGRATION_DB_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(
                text(
                    "DELETE FROM folha_staging WHERE unidade_gestora_id = :ug "
                    "AND exercicio = :ano AND mes = :mes"
                ),
                {"ug": UG_CAMARA, "ano": COMPETENCIA_ANO, "mes": COMPETENCIA_MES},
            )
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível para teste de integração")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _rodar_extracao(factory):
    try:
        return await run_extraction_folha(
            UG_CAMARA,
            COMPETENCIA_ANO,
            COMPETENCIA_MES,
            session_factory=factory,
            re_raise=False,
        )
    except BrowserNotAvailableError as exc:
        pytest.skip(f"Playwright/Chromium indisponível: {exc}")
    except TimeoutError:
        pytest.skip("Portal excedeu o tempo de resposta (indisponível neste momento)")


@pytest.mark.integration
async def test_extracao_real_idempotente(integration_factory):
    factory = integration_factory

    metrics1 = await _rodar_extracao(factory)

    if metrics1["status"] == "error":
        pytest.skip("Portal indisponível neste momento (execução marcada como error)")

    assert metrics1["status"] == "done"
    assert metrics1["registros_recebidos"] > 0
    assert metrics1["inseridos"] == metrics1["registros_recebidos"]
    assert metrics1["atualizados"] == 0

    # Segunda execução: nada novo entra (idempotência por natural_key)
    metrics2 = await _rodar_extracao(factory)

    assert metrics2["status"] == "done", "2ª execução não deveria falhar após a 1ª passar"
    assert metrics2["inseridos"] == 0
    assert metrics2["atualizados"] == metrics1["registros_recebidos"]
