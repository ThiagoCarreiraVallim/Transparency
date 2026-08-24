"""Testes [UNIT] do pipeline de licitações: orquestração com browser FAKE.

Roda contra o Postgres local (5433) mas SEM rede — o browser é injetado.
Sem Postgres, pula (padrão test_consolidation). O payload fake replica a
estrutura real do AJAX do GeneXus (gxValues[*].AV17sdt_licitacoes).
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
from app.scraper.pipeline_licitacoes import run_extraction_licitacoes

INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

UG, ANO = 6, 2025
SDT_MARKER = "AV17sdt_licitacoes"


def _fake_ajax_body() -> str:
    raw = json.loads(
        (Path(__file__).parent / "fixtures" / "licitacoes_ug1_2025_p1.json").read_text()
    )
    return json.dumps({"gxValues": raw["gxValues"]})


def _corpo_com_pagina(registros: list[dict], *, atual: int, paginas: int) -> str:
    """Envelope GX mínimo com metadados de paginação controlados pelo teste."""
    return json.dumps(
        {
            "gxValues": [
                {
                    "AV14pagina_atual": str(atual),
                    "AV21total_registros": str(len(registros)),
                    "AV15qtd_paginas_disponiveis": str(paginas),
                    "AV17sdt_licitacoes": registros,
                }
            ]
        }
    )


class FakeBrowserPaginado:
    """Serve corpos em fila: simula resposta de cada clique na ordem dada."""

    def __init__(self, corpos: list[str]):
        self._corpos = list(corpos)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def goto(self, url: str) -> None:
        return None

    async def select(self, selector: str, value: str, *, by_label: bool = False) -> None:
        return None

    async def fill(self, selector: str, value: str) -> None:
        return None

    async def click(self, selector: str) -> None:
        return None

    async def capture_json(self, acao, *, contem=None, timeout_s=120.0):
        await acao()
        if not self._corpos:
            raise TimeoutError("fake esgotou as respostas")
        return ("https://fake/ajax", self._corpos.pop(0))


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
        return ("https://fake/ajax", _fake_ajax_body())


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
                {"ug": UG, "ano": ANO},
            )
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível para teste de pipeline")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def test_pipeline_fake_insere_e_e_idempotente(integration_factory):
    factory = integration_factory

    metrics1 = await run_extraction_licitacoes(
        UG, ANO,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    assert metrics1["status"] == "done"
    assert metrics1["paginas"] == 1
    assert metrics1["registros_recebidos"] == 150
    assert metrics1["inseridos"] == 150
    assert metrics1["atualizados"] == 0

    # Segunda execução: nada novo entra (idempotência por natural_key)
    metrics2 = await run_extraction_licitacoes(
        UG, ANO,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )
    assert metrics2["status"] == "done"
    assert metrics2["inseridos"] == 0
    assert metrics2["atualizados"] == metrics1["registros_recebidos"]

    # Fluxo do browser respeitado: enter → goto → fill → select → click → exit
    calls = FakeBrowserSession.calls
    idx_goto = next(i for i, c in enumerate(calls) if c.startswith("goto:"))
    assert calls[idx_goto].endswith(f"licitacoes_v2?{UG}")
    assert "fill:#vEXERCICIO_ANO=2025" in calls
    assert "select:#vQTD_POR_PAGINA=150" in calls
    assert 'click:input[title="Pesquisar"]' in calls

    # Estado no banco: raw + staging + execução done + checkpoint
    async with factory() as session:
        staging = (
            await session.execute(
                text(
                    "SELECT count(*) FROM licitacoes_staging WHERE unidade_gestora_id = :ug "
                    "AND exercicio = :a"
                ),
                {"ug": UG, "a": ANO},
            )
        ).scalar_one()
        assert staging == 150

        runs = (
            await session.execute(
                text(
                    "SELECT status, inseridos, atualizados FROM extracao_execucoes "
                    "WHERE relatorio = 'licitacoes_v2' AND unidade_gestora_id = :ug "
                    "AND exercicio = :a ORDER BY id DESC LIMIT 2"
                ),
                {"ug": UG, "a": ANO},
            )
        ).all()
        assert [r.status for r in runs] == ["done", "done"]
        assert runs[0].inseridos == 0 and runs[0].atualizados == 150

        ckpt = (
            await session.execute(
                text(
                    "SELECT ultimo_mes_ok FROM extracao_checkpoints "
                    "WHERE relatorio = 'licitacoes_v2' AND unidade_gestora_id = :ug "
                    "AND exercicio = :a"
                ),
                {"ug": UG, "a": ANO},
            )
        ).scalar()
        assert ckpt is None  # relatório sem dimensão de mês


async def test_pipeline_fake_grava_raw_integral(integration_factory):
    factory = integration_factory

    await run_extraction_licitacoes(
        UG, ANO,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    async with factory() as session:
        payload = (
            await session.execute(
                text(
                    "SELECT payload FROM raw_extracoes WHERE relatorio = 'licitacoes_v2' "
                    "AND unidade_gestora_id = :ug AND exercicio = :a "
                    "ORDER BY id DESC LIMIT 1"
                ),
                {"ug": UG, "a": ANO},
            )
        ).scalar_one()

    assert SDT_MARKER in json.dumps(payload)
    assert len(payload["gxValues"][0][SDT_MARKER]) == 150


async def test_valores_no_staging_sao_decimal_exatos(integration_factory):
    factory = integration_factory

    await run_extraction_licitacoes(
        UG, ANO,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    async with factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT numero_ano, modalidade, status, vlr_referencia, "
                    "vlr_homologado, publicacao_data FROM licitacoes_staging "
                    "WHERE unidade_gestora_id = :ug AND exercicio = :a "
                    "AND portal_id = 6393"
                ),
                {"ug": UG, "a": ANO},
            )
        ).one()

    assert row.numero_ano == "00000204/2025"
    assert row.modalidade == "Concorrência"
    assert row.status == "Efetuada"
    assert Decimal(row.vlr_referencia) == Decimal("22991510.82")  # da _str em BR
    assert Decimal(row.vlr_homologado) == Decimal("19500000.00")
    assert str(row.publicacao_data) == "2025-12-19"


async def test_paginacao_multi_pagina_e_idempotente(integration_factory):
    """qtd_paginas=2: página 2 vem do clique em Próximo; tudo vira uma linha."""
    factory = integration_factory
    edge = json.loads(
        (Path(__file__).parent / "fixtures" / "licitacoes_sdt_edge.json").read_text()
    )["gxValues"][0]["AV17sdt_licitacoes"]
    p1, p2 = edge[:2], edge[2:]

    browser = FakeBrowserPaginado(
        [
            _corpo_com_pagina(p1, atual=1, paginas=2),
            # primeira resposta do clique repete a página 1 (postback do GX)…
            _corpo_com_pagina(p1, atual=1, paginas=2),
            # …e a próxima traz a página 2
            _corpo_com_pagina(p2, atual=2, paginas=2),
        ]
    )

    metrics = await run_extraction_licitacoes(
        UG, ANO,
        browser_factory=lambda: browser, session_factory=factory,
    )

    assert metrics["status"] == "done"
    assert metrics["paginas"] == 2
    assert metrics["registros_recebidos"] == len(p1) + len(p2)
    assert metrics["inseridos"] == len(p1) + len(p2)

    async with factory() as session:
        total = (
            await session.execute(
                text(
                    "SELECT count(*) FROM licitacoes_staging "
                    "WHERE unidade_gestora_id = :ug AND exercicio = :a"
                ),
                {"ug": UG, "a": ANO},
            )
        ).scalar_one()
    assert total == len(p1) + len(p2)


async def test_paginacao_sem_avanco_encerra_sem_falhar(integration_factory):
    """Postback sempre repetido: pipeline termina done só com a página 1."""
    factory = integration_factory
    edge = json.loads(
        (Path(__file__).parent / "fixtures" / "licitacoes_sdt_edge.json").read_text()
    )["gxValues"][0]["AV17sdt_licitacoes"]

    corpo = _corpo_com_pagina(edge[:2], atual=1, paginas=2)
    browser = FakeBrowserPaginado([corpo, corpo, corpo, corpo])

    metrics = await run_extraction_licitacoes(
        UG, ANO,
        browser_factory=lambda: browser, session_factory=factory,
    )

    assert metrics["status"] == "done"
    assert metrics["paginas"] == 1
    assert metrics["registros_recebidos"] == 2


async def test_browser_real_sem_chromium_nao_derruba_execucao(integration_factory):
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
        await run_extraction_licitacoes(
            UG, ANO,
            browser_factory=BrowserQuebrado, session_factory=integration_factory,
        )


def test_browser_session_type_compat():
    """Fake e real expõem a mesma interface usada pelo extract_licitacoes."""
    for metodo in ("goto", "select", "fill", "click", "capture_json"):
        assert hasattr(BrowserSession, metodo)
        assert hasattr(FakeBrowserSession, metodo)
