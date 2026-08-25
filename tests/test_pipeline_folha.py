"""Testes [UNIT] do pipeline de folha: orquestração com browser FAKE.

Roda contra o Postgres local (5433) mas SEM rede — o browser é injetado.
Sem Postgres, pula (padrão test_pipeline_contratos). O payload fake replica a
estrutura real do AJAX do GeneXus: SDT com a primeira linha + grade HTML em
gxProps[*].TB_GRID.Caption (a folha inteira vem em uma resposta).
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
from app.scraper.pipeline_folha import run_extraction_folha

INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

UG, ANO, MES = 6, 2025, 7
SDT_MARKER = "AV21sdt_folha_pagamento_item"


def _fake_ajax_body() -> str:
    return (
        Path(__file__).parent / "fixtures" / "folha_ug6_2025_07_p1.json"
    ).read_text()


def _corpo_com_linhas(linhas_html: list[str]) -> str:
    """Envelope GX mínimo: SDT vazio + grade com as linhas do teste."""
    caption = (
        "<table id=\"example\"><thead><tr><th>Nome</th><th>Cargo</th>"
        "<th>Total Proventos</th><th>Total Descontos</th><th>Valor Líquido</th>"
        "<th>Status</th><th></th></tr></thead><tbody>"
        + "".join(linhas_html)
        + "</tbody></table>"
    )
    return json.dumps(
        {
            "gxValues": [
                {"AV5competencia_id": "926", SDT_MARKER: {}},
            ],
            "gxProps": [{"TB_GRID": {"Caption": caption}}],
        }
    )


def _linha(nome: str, cargo: str, portal_id: int, servidor_id: int) -> str:
    return (
        f"<tr><td>{nome}</td><td>{cargo}</td><td>1.000,00</td><td>100,00</td>"
        f"<td>900,00</td><td>Exercício</td><td><a href=\"javascript:window.open("
        f"'folha_pagamento_detalhe_v2?926,{portal_id},{servidor_id},50',"
        "'blank','width=900, height=350')\"></i></a></td></tr>"
    )


class FakeBrowserSession:
    """Substituto mínimo do BrowserSession; registra a sequência de chamadas."""

    calls: ClassVar[list[str]] = []

    async def __aenter__(self):
        self.calls.append("enter")
        return self

    async def __aexit__(self, *exc):
        self.calls.append("exit")

    async def goto(self, url: str) -> None:
        self.calls.append(f"goto:{url}")

    async def select(self, selector: str, value: str, *, by_label: bool = False) -> None:
        self.calls.append(f"select:{selector}={value}:by_label={by_label}")

    async def fill(self, selector: str, value: str) -> None:
        self.calls.append(f"fill:{selector}={value}")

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
                    "DELETE FROM folha_staging WHERE unidade_gestora_id = :ug "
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

    metrics1 = await run_extraction_folha(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    assert metrics1["status"] == "done"
    assert metrics1["paginas"] == 1  # competência inteira em uma resposta
    assert metrics1["registros_recebidos"] == 159
    assert metrics1["inseridos"] == 159
    assert metrics1["atualizados"] == 0

    # Segunda execução: nada novo entra (idempotência por natural_key)
    metrics2 = await run_extraction_folha(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )
    assert metrics2["status"] == "done"
    assert metrics2["inseridos"] == 0
    assert metrics2["atualizados"] == metrics1["registros_recebidos"]

    # Fluxo do browser respeitado: goto → select competência por label → click
    calls = FakeBrowserSession.calls
    idx_goto = next(i for i, c in enumerate(calls) if c.startswith("goto:"))
    assert calls[idx_goto].endswith(f"folha_pagamento_v2?{UG}")
    assert f"select:#vCOMPETENCIA_ID={MES:02d}/{ANO}:by_label=True" in calls
    assert 'click:#BUTTON1' in calls

    # Estado no banco: raw + staging + execução done + checkpoint do mês
    async with factory() as session:
        staging = (
            await session.execute(
                text(
                    "SELECT count(*) FROM folha_staging WHERE unidade_gestora_id = :ug "
                    "AND exercicio = :ano AND mes = :mes"
                ),
                {"ug": UG, "ano": ANO, "mes": MES},
            )
        ).scalar_one()
        assert staging == 159

        runs = (
            await session.execute(
                text(
                    "SELECT status, inseridos, atualizados, mes FROM extracao_execucoes "
                    "WHERE relatorio = 'folha_pagamento_v2' AND unidade_gestora_id = :ug "
                    "ORDER BY id DESC LIMIT 2"
                ),
                {"ug": UG},
            )
        ).all()
        assert [r.status for r in runs] == ["done", "done"]
        assert runs[0].inseridos == 0 and runs[0].atualizados == 159
        assert runs[0].mes == MES

        ckpt = (
            await session.execute(
                text(
                    "SELECT ultimo_mes_ok FROM extracao_checkpoints "
                    "WHERE relatorio = 'folha_pagamento_v2' AND unidade_gestora_id = :ug "
                    "AND exercicio = :ano"
                ),
                {"ug": UG, "ano": ANO},
            )
        ).scalar()
        assert ckpt == MES


async def test_pipeline_fake_grava_raw_integral(integration_factory):
    factory = integration_factory

    await run_extraction_folha(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    async with factory() as session:
        payload = (
            await session.execute(
                text(
                    "SELECT payload FROM raw_extracoes WHERE relatorio = "
                    "'folha_pagamento_v2' AND unidade_gestora_id = :ug "
                    "AND mes = :mes ORDER BY id DESC LIMIT 1"
                ),
                {"ug": UG, "mes": MES},
            )
        ).scalar_one()

    assert SDT_MARKER in json.dumps(payload)
    caption = next(
        item["TB_GRID"]["Caption"]
        for item in payload["gxProps"]
        if isinstance(item.get("TB_GRID"), dict) and item["TB_GRID"].get("Caption")
    )
    assert caption.count("<tr><td>") >= 159


async def test_valores_no_staging_sao_decimal_exatos(integration_factory):
    factory = integration_factory

    await run_extraction_folha(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    async with factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT servidor_nome, cargo, status, matricula, "
                    "competencia_portal_id, servidor_id, portal_id, "
                    "vlr_proventos, vlr_descontos, vlr_liquido "
                    "FROM folha_staging WHERE unidade_gestora_id = :ug "
                    "AND exercicio = :ano AND mes = :mes AND portal_id = 3354887"
                ),
                {"ug": UG, "ano": ANO, "mes": MES},
            )
        ).one()

    assert row.servidor_nome == "ADEILTON DE SOUZA NOGUEIRA"
    assert row.cargo == "ASSISTENTE PARLAMENTAR I"
    assert row.status == "Exercício"
    assert row.matricula == 1069
    assert row.competencia_portal_id == 926
    assert row.servidor_id == 18335
    assert Decimal(row.vlr_proventos) == Decimal("5907.98")
    assert Decimal(row.vlr_descontos) == Decimal("548.72")
    assert Decimal(row.vlr_liquido) == Decimal("5359.26")


async def test_vereador_da_camara_fica_no_staging(integration_factory):
    """🎯 UG6: as 14 linhas VEREADOR do fixture viram staging com nomes."""
    factory = integration_factory

    metrics = await run_extraction_folha(
        UG, ANO, MES,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )
    assert metrics["status"] == "done"

    async with factory() as session:
        vereadores = (
            await session.execute(
                text(
                    "SELECT servidor_nome, vlr_proventos FROM folha_staging "
                    "WHERE unidade_gestora_id = :ug AND exercicio = :ano "
                    "AND mes = :mes AND cargo = 'VEREADOR' ORDER BY servidor_nome"
                ),
                {"ug": UG, "ano": ANO, "mes": MES},
            )
        ).all()
    assert len(vereadores) == 14
    assert any(v.servidor_nome == "ADEMIR ANTONIO DEBORTOLI" for v in vereadores)


async def test_linha_sem_portal_id_e_descartada_sem_falhar(integration_factory):
    """Drift do portal (link ausente): as demais linhas seguem para o staging."""
    factory = integration_factory
    quebrada = "<tr><td>SEM LINK</td><td>VEREADOR</td><td>10,00</td><td>0,00</td><td>10,00</td><td>Exercício</td><td></td></tr>"
    boa = _linha("SERVIDOR OK", "ASSESSOR", 9000009, 70009)

    corpo = _corpo_com_linhas([quebrada, boa])

    class FakeUnico(FakeBrowserSession):
        async def capture_json(self, acao, *, contem=None, timeout_s=120.0):
            await acao()
            return ("https://fake/ajax", corpo)

    metrics = await run_extraction_folha(
        UG, ANO, MES,
        browser_factory=FakeUnico, session_factory=factory,
    )

    # a linha quebrada é descartada no transform (warning) e nunca entra:
    # nem nas métricas de recebidos, nem no staging
    assert metrics["registros_recebidos"] == 1
    assert metrics["inseridos"] == 1

    async with factory() as session:
        nomes = (
            await session.execute(
                text(
                    "SELECT servidor_nome FROM folha_staging "
                    "WHERE unidade_gestora_id = :ug AND exercicio = :ano AND mes = :mes"
                ),
                {"ug": UG, "ano": ANO, "mes": MES},
            )
        ).scalars().all()
    assert nomes == ["SERVIDOR OK"]


def test_browser_session_type_compat():
    """Fake e real expõem a mesma interface usada pelo extract_folha."""
    for metodo in ("goto", "select", "click", "capture_json"):
        assert hasattr(BrowserSession, metodo)
        assert hasattr(FakeBrowserSession, metodo)
