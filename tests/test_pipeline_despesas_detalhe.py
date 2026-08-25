"""Testes [UNIT] do pipeline de despesas em detalhe: orquestração com browser FAKE.

Roda contra o Postgres local (5433) mas SEM rede — o browser é injetado.
Sem Postgres, pula. O payload fake é o fixture REAL capturado do portal
(despesas_gx_ug1_2025_p1.json) com paginação forçada para 1 página, para que
a execução termine após a primeira captura de forma hermética e determinística.
"""

import json
from decimal import Decimal
from pathlib import Path
from typing import ClassVar

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - registra os modelos na metadata
from app.core.db import Base
from app.scraper.browser import BrowserNotAvailableError
from app.scraper.pipeline_despesas_detalhe import run_extraction_despesas_detalhe

INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

UG, ANO, MES = 1, 2025, 1
GRID_MARKER = "TB_GRID"


def _fake_ajax_body() -> str:
    corpo = json.loads(
        (Path(__file__).parent / "fixtures" / "despesas_gx_ug1_2025_p1.json").read_text()
    )
    for values in corpo.get("gxValues") or []:
        if isinstance(values, dict) and "AV41empenho_qtd_paginas_disponiveis" in values:
            values["AV41empenho_qtd_paginas_disponiveis"] = "1"
    return json.dumps(corpo)


class FakeBrowserSession:
    """Substituto mínimo do BrowserSession: devolve o fixture como resposta."""

    calls: ClassVar[list[str]] = []

    async def __aenter__(self):
        self.calls.append("enter")
        return self

    async def __aexit__(self, *exc):
        self.calls.append("exit")

    async def goto(self, url: str) -> None:
        self.calls.append(f"goto:{url}")

    async def select(self, selector: str, value: str, *, by_label: bool = False) -> None:
        self.calls.append(f"select:{selector}={value}")

    async def fill(self, selector: str, value: str) -> None:
        self.calls.append(f"fill:{selector}={value}")

    async def click(self, selector: str) -> None:
        self.calls.append(f"click:{selector}")

    async def capture_json(self, acao, *, contem=None, timeout_s=120.0):
        await acao()
        assert contem == GRID_MARKER
        return ("https://fake/ajax", _fake_ajax_body())


@pytest.fixture
async def integration_factory():
    engine = create_async_engine(INTEGRATION_DB_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(
                text(
                    "DELETE FROM despesas_detalhe_staging WHERE unidade_gestora_id = :ug "
                    "AND exercicio = :ano AND mes = :mes"
                ),
                {"ug": UG, "ano": ANO, "mes": MES},
            )
            await conn.execute(
                text(
                    "DELETE FROM raw_extracoes WHERE relatorio = 'despesas_detalhe_v2' "
                    "AND unidade_gestora_id = :ug AND exercicio = :ano AND mes = :mes"
                ),
                {"ug": UG, "ano": ANO, "mes": MES},
            )
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível para teste de pipeline")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def test_pipeline_fake_insere_e_e_idempotente(integration_factory):
    factory = integration_factory

    metrics1 = await run_extraction_despesas_detalhe(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    assert metrics1["status"] == "done"
    assert metrics1["paginas"] == 1
    assert metrics1["registros_recebidos"] == 150
    assert metrics1["inseridos"] == 150
    assert metrics1["atualizados"] == 0

    # Segunda execução: nada novo entra (idempotência por natural_key)
    metrics2 = await run_extraction_despesas_detalhe(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )
    assert metrics2["status"] == "done"
    assert metrics2["inseridos"] == 0
    assert metrics2["atualizados"] == metrics1["registros_recebidos"]

    # Fluxo do browser respeitado: enter → goto → select qtd → fills → click → exit
    calls = FakeBrowserSession.calls
    idx_goto = next(i for i, c in enumerate(calls) if c.startswith("goto:"))
    assert calls[idx_goto].endswith(f"despesas_por_credor_v2?{UG}")
    assert "select:#vEMPENHO_QTD_POR_PAGINA=150" in calls
    assert "fill:#vEMPENHO_DATA_INICIAL=01/01/2025" in calls
    assert "fill:#vEMPENHO_DATA_FINAL=31/01/2025" in calls
    assert "click:#BUTTON1" in calls
    # Paginação encerrada: nenhum clique em Próximo quando meta diz 1 página
    assert not any("#TB_PROXIMO_ENABLED" in c for c in calls)

    # Estado no banco: staging + execução + checkpoint
    async with factory() as session:
        staging = (
            await session.execute(
                text(
                    "SELECT count(*) FROM despesas_detalhe_staging "
                    "WHERE unidade_gestora_id = :ug AND exercicio = :a AND mes = :m"
                ),
                {"ug": UG, "a": ANO, "m": MES},
            )
        ).scalar_one()
        assert staging == 150

        runs = (
            await session.execute(
                text(
                    "SELECT status, inseridos, atualizados FROM extracao_execucoes "
                    "WHERE relatorio = 'despesas_detalhe_v2' AND unidade_gestora_id = :ug "
                    "AND exercicio = :a AND mes = :m ORDER BY id DESC LIMIT 2"
                ),
                {"ug": UG, "a": ANO, "m": MES},
            )
        ).all()
        assert [r.status for r in runs] == ["done", "done"]
        assert runs[0].inseridos == 0 and runs[0].atualizados == 150

        ckpt = (
            await session.execute(
                text(
                    "SELECT ultimo_mes_ok FROM extracao_checkpoints "
                    "WHERE relatorio = 'despesas_detalhe_v2' AND unidade_gestora_id = :ug "
                    "AND exercicio = :a"
                ),
                {"ug": UG, "a": ANO},
            )
        ).scalar()
        assert ckpt == MES


async def test_pipeline_fake_grava_raw_integral(integration_factory):
    factory = integration_factory

    await run_extraction_despesas_detalhe(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    async with factory() as session:
        payload = (
            await session.execute(
                text(
                    "SELECT payload FROM raw_extracoes WHERE relatorio = 'despesas_detalhe_v2' "
                    "AND unidade_gestora_id = :ug AND exercicio = :a AND mes = :m "
                    "ORDER BY id DESC LIMIT 1"
                ),
                {"ug": UG, "a": ANO, "m": MES},
            )
        ).scalar_one()

    assert GRID_MARKER in json.dumps(payload)
    assert payload["gxValues"][0]["AV44empenho_total_registros"] == "2408"


async def test_valores_no_staging_sao_decimal_exatos(integration_factory):
    factory = integration_factory

    await run_extraction_despesas_detalhe(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    async with factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT empenho_numero, tipo, vlr_empenhado, data_empenho, portal_id "
                    "FROM despesas_detalhe_staging "
                    "WHERE unidade_gestora_id = :ug AND exercicio = :a AND mes = :m "
                    "AND portal_id = 307846"
                ),
                {"ug": UG, "a": ANO, "m": MES},
            )
        ).one()

    assert row.empenho_numero == "2408"
    assert row.tipo == "Estimativo"
    assert Decimal(row.vlr_empenhado) == Decimal("2000.00")
    assert str(row.data_empenho) == "2025-01-31"


async def test_browser_real_sem_chromium_nao_derruba_execucao(integration_factory):
    """BrowserNotAvailableError vira execução error + re_raise propaga."""

    class BrowserQuebrado:
        def __call__(self, *args, **kwargs):
            return self

        async def __aenter__(self):
            raise BrowserNotAvailableError("instale o chromium")

        async def __aexit__(self, *exc):
            return None

    with pytest.raises(BrowserNotAvailableError):
        await run_extraction_despesas_detalhe(
            UG, ANO, MES,
            browser_factory=BrowserQuebrado, session_factory=integration_factory,
        )


def test_browser_session_type_compat():
    """Fake e real expõem a mesma interface usada pelo extract_despesas_detalhe."""
    from app.scraper.browser import BrowserSession

    for metodo in ("goto", "select", "fill", "click", "capture_json"):
        assert hasattr(BrowserSession, metodo)
        assert hasattr(FakeBrowserSession, metodo)
