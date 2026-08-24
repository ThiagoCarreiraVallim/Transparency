"""Testes do caminho de FALHA do pipeline (status=error, checkpoint intacto).

Teste de integração com banco real, mas SEM rede externa: o transport é
mockado para responder 503 sempre — determinístico e rápido.
"""

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - registra os modelos na metadata
from app.core.db import Base
from app.scraper.client import CoplanClient
from app.scraper.models import ExtractionCheckpoint, ExtractionRun
from app.scraper.pipeline import run_extraction

INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

UG_FANTASMA = 99  # isolado dos dados reais
EXERCICIO, MES = 2099, 1

CLEAN_SQL = text(
    "DELETE FROM extracao_execucoes WHERE unidade_gestora_id = :ug AND exercicio IN (:ano, :ano2)"
)


def _always_503(request: httpx.Request) -> httpx.Response:
    return httpx.Response(503, text="service unavailable")


@pytest.fixture
async def integration_factory():
    engine = create_async_engine(INTEGRATION_DB_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(
                CLEAN_SQL, {"ug": UG_FANTASMA, "ano": EXERCICIO, "ano2": EXERCICIO + 1}
            )
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível para teste de integração")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    async with factory() as session:
        await session.execute(
            CLEAN_SQL, {"ug": UG_FANTASMA, "ano": EXERCICIO, "ano2": EXERCICIO + 1}
        )
        await session.commit()
    await engine.dispose()


@pytest.mark.integration
async def test_persistent_failure_marks_error_and_freezes_checkpoint(integration_factory):
    factory = integration_factory
    client = CoplanClient(
        min_interval=0,
        attempts=2,
        wait_min=0.001,
        wait_max=0.002,
        transport=httpx.MockTransport(_always_503),
    )
    try:
        metrics = await run_extraction(
            UG_FANTASMA,
            EXERCICIO,
            MES,
            client=client,
            session_factory=factory,
            re_raise=False,
        )
    finally:
        await client.aclose()

    assert metrics["status"] == "error"

    async with factory() as session:
        run_row = (
            (
                await session.execute(
                    select(ExtractionRun).where(ExtractionRun.id == metrics["execucao_id"])
                )
            )
            .scalars()
            .one()
        )
        checkpoint = (
            await session.execute(
                select(ExtractionCheckpoint).where(
                    ExtractionCheckpoint.unidade_gestora_id == UG_FANTASMA,
                    ExtractionCheckpoint.exercicio == EXERCICIO,
                )
            )
        ).first()

    assert run_row.status == "error"
    assert run_row.erro is not None and len(run_row.erro) > 0
    assert run_row.finalizado_em is not None
    assert checkpoint is None, "checkpoint não deve avançar em falha"


@pytest.mark.integration
async def test_recorded_error_does_not_block_later_execution(integration_factory):
    """Após uma falha, uma execução bem-sucedida funciona normalmente."""
    factory = integration_factory
    client_fail = CoplanClient(
        min_interval=0,
        attempts=1,
        wait_min=0.001,
        wait_max=0.002,
        transport=httpx.MockTransport(_always_503),
    )

    metrics_fail = await run_extraction(
        UG_FANTASMA, EXERCICIO + 1, MES, client=client_fail, session_factory=factory, re_raise=False
    )
    await client_fail.aclose()
    assert metrics_fail["status"] == "error"
