"""Testes [UNIT] do pipeline de receitas: orquestração com browser FAKE.

Roda contra o Postgres local (5433) mas SEM rede — o browser é injetado.
Sem Postgres, pula (padrão test_consolidation). O payload fake replica a
estrutura real do AJAX do GeneXus (gxValues[*].AV19sdt_receitas).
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
from app.scraper.browser import BrowserSession
from app.scraper.pipeline_receitas import run_extraction_receitas
from app.scraper.reports.receitas import MESES_PT

INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

UG, ANO, MES = 6, 2025, 7
SDT_MARKER = "AV19sdt_receitas"


def _fake_ajax_body() -> str:
    edge = json.loads((Path(__file__).parent / "fixtures" / "receitas_sdt_edge.json").read_text())
    sdt = edge["gxValues"][0][SDT_MARKER]
    return json.dumps({"gxValues": [{"CmpContext": "", SDT_MARKER: sdt}]})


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

    async def click(self, selector: str) -> None:
        self.calls.append(f"click:{selector}")

    async def capture_json(self, acao, *, contem=None, timeout_s=120.0):
        await acao()
        return ("https://fake/ajax", _fake_ajax_body())


@pytest.fixture
async def integration_factory():
    engine = create_async_engine(INTEGRATION_DB_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(
                text(
                    "DELETE FROM receitas_staging WHERE unidade_gestora_id = :ug "
                    "AND exercicio = :ano AND mes = :mes"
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

    metrics1 = await run_extraction_receitas(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    assert metrics1["status"] == "done"
    assert metrics1["paginas"] == 1
    assert metrics1["registros_recebidos"] == 4
    assert metrics1["inseridos"] == 4
    assert metrics1["atualizados"] == 0

    # Segunda execução: nada novo entra (idempotência por natural_key)
    metrics2 = await run_extraction_receitas(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )
    assert metrics2["status"] == "done"
    assert metrics2["inseridos"] == 0
    assert metrics2["atualizados"] == metrics1["registros_recebidos"]

    # Fluxo do browser respeitado: enter → goto → selects → click → captura → exit
    calls = FakeBrowserSession.calls
    idx_goto = next(i for i, c in enumerate(calls) if c.startswith("goto:"))
    assert calls[idx_goto].endswith(f"receitas_v2?{UG}")
    assert "select:#vEXERCICIO=2025" in calls
    assert f"select:#vMES={MESES_PT[MES]}" in calls
    assert 'click:input[title="Pesquisar"]' in calls

    # Estado no banco: raw + staging + execução + checkpoint
    async with factory() as session:
        staging = (
            await session.execute(
                text(
                    "SELECT count(*) FROM receitas_staging WHERE unidade_gestora_id = :ug "
                    "AND exercicio = :a AND mes = :m"
                ),
                {"ug": UG, "a": ANO, "m": MES},
            )
        ).scalar_one()
        assert staging == 4

        runs = (
            await session.execute(
                text(
                    "SELECT status, inseridos, atualizados FROM extracao_execucoes "
                    "WHERE relatorio = 'receitas_v2' AND unidade_gestora_id = :ug "
                    "AND exercicio = :a AND mes = :m ORDER BY id DESC LIMIT 2"
                ),
                {"ug": UG, "a": ANO, "m": MES},
            )
        ).all()
        assert [r.status for r in runs] == ["done", "done"]
        assert runs[0].inseridos == 0 and runs[0].atualizados == 4

        ckpt = (
            await session.execute(
                text(
                    "SELECT ultimo_mes_ok FROM extracao_checkpoints "
                    "WHERE relatorio = 'receitas_v2' AND unidade_gestora_id = :ug "
                    "AND exercicio = :a"
                ),
                {"ug": UG, "a": ANO},
            )
        ).scalar()
        assert ckpt == MES


async def test_pipeline_fake_grava_raw_integral(integration_factory):
    factory = integration_factory

    await run_extraction_receitas(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    async with factory() as session:
        payload = (
            await session.execute(
                text(
                    "SELECT payload FROM raw_extracoes WHERE relatorio = 'receitas_v2' "
                    "AND unidade_gestora_id = :ug AND exercicio = :a AND mes = :m "
                    "ORDER BY id DESC LIMIT 1"
                ),
                {"ug": UG, "a": ANO, "m": MES},
            )
        ).scalar_one()

    assert SDT_MARKER in json.dumps(payload)
    assert len(payload["gxValues"][0][SDT_MARKER]) == 4


async def test_valores_no_staging_sao_decimal_exatos(integration_factory):
    factory = integration_factory

    await run_extraction_receitas(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    async with factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT codigo, descricao, vlr_orcado, nivel FROM receitas_staging "
                    "WHERE unidade_gestora_id = :ug AND exercicio = :a AND mes = :m "
                    "AND codigo = '10000000000000'"
                ),
                {"ug": UG, "a": ANO, "m": MES},
            )
        ).one()

    assert row.codigo == "10000000000000"
    assert row.descricao == "RECEITAS CORRENTES"
    assert Decimal(row.vlr_orcado) == Decimal("1027709417.92")
    assert row.nivel == 1


async def test_browser_real_sem_chromium_nao_derruba_execucao(integration_factory, monkeypatch):
    """BrowserNotAvailableError vira execução error + re_raise propaga."""
    from app.scraper.browser import BrowserNotAvailableError

    class BrowserQuebrado:
        def __call__(self, *args, **kwargs):
            return self

        async def __aenter__(self):
            raise BrowserNotAvailableError("instale o chromium")

        async def __aexit__(self, *exc):
            return None

    with pytest.raises(BrowserNotAvailableError):
        await run_extraction_receitas(
            UG, ANO, MES,
            browser_factory=BrowserQuebrado, session_factory=integration_factory,
        )


def test_browser_session_type_compat():
    """Fake e real expõem a mesma interface usada pelo extract_receitas."""
    for metodo in ("goto", "select", "click", "capture_json"):
        assert hasattr(BrowserSession, metodo)
        assert hasattr(FakeBrowserSession, metodo)
