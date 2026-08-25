"""Testes [UNIT] do pipeline de remuneração: orquestração com browser FAKE.

Roda contra o Postgres local (5433) mas SEM rede — o browser é injetado.
Sem Postgres, pula (padrão test_pipeline_contratos). O payload fake replica a
estrutura real do AJAX do GeneXus (gxProps[*].TB_GRID.Caption).
"""

import json
from pathlib import Path
from typing import ClassVar

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - registra os modelos na metadata
from app.core.db import Base
from app.scraper.pipeline_remuneracao import run_extraction_remuneracao

INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

UG, ANO = 6, 2026
GRID_MARKER = "TB_GRID"


def _fake_ajax_body() -> str:
    return (Path(__file__).parent / "fixtures" / "remuneracao_ug6_2026_p1.json").read_text()


def _corpo_com_pagina(linhas_html: list[str], *, atual: int, paginas: int) -> str:
    """Envelope GX mínimo com grade controlada pelo teste.

    ``linhas_html`` são trechos ``<tr>...</tr>`` crus (sem o thead).
    """
    caption = (
        "<table id=\"example\"><thead><tr><th>Codigo do cargo</th>"
        "<th>Nome do cargo</th><th>Situação do cargo</th><th></th></tr></thead><tbody>"
        + "".join(linhas_html)
        + "</tbody></table>"
    )
    return json.dumps(
        {
            "gxValues": [
                {
                    "AV7pagina_atual": str(atual),
                    "AV13total_registros": str(len(linhas_html)),
                    "AV8qtd_paginas_disponiveis": str(paginas),
                }
            ],
            "gxProps": [{"TB_GRID": {"Caption": caption}}],
        }
    )


def _linha(codigo: int, nome: str, portal_id: int) -> str:
    return (
        f"<tr><td>{codigo}</td><td>{nome}</td><td>Ativo</td><td>"
        f"<a href=\"javascript:window.open('tabela_remuneracao_detalhe_v2?{portal_id}',"
        "'blank','width=650, height=350')\"></i></a></td></tr>"
    )


class FakeBrowserPaginado:
    """Serve corpos em fila: simula resposta de cada ação na ordem dada."""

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
                    "DELETE FROM remuneracao_staging WHERE unidade_gestora_id = :ug"
                ),
                {"ug": UG},
            )
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível para teste de pipeline")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def test_pipeline_fake_insere_e_e_idempotente(integration_factory):
    factory = integration_factory

    metrics1 = await run_extraction_remuneracao(
        UG, ANO,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    assert metrics1["status"] == "done"
    assert metrics1["paginas"] == 1
    assert metrics1["registros_recebidos"] == 42
    assert metrics1["inseridos"] == 42
    assert metrics1["atualizados"] == 0

    # Segunda execução: nada novo entra (idempotência por natural_key)
    metrics2 = await run_extraction_remuneracao(
        UG, ANO,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )
    assert metrics2["status"] == "done"
    assert metrics2["inseridos"] == 0
    assert metrics2["atualizados"] == metrics1["registros_recebidos"]

    # Fluxo do browser respeitado: enter → goto → select qtd → captura → exit
    calls = FakeBrowserSession.calls
    idx_goto = next(i for i, c in enumerate(calls) if c.startswith("goto:"))
    assert calls[idx_goto].endswith(f"tabela_remuneracao_v2?{UG}")
    assert "select:#vQTD_POR_PAGINA=150" in calls
    assert 'click:#BUTTON1' not in calls  # recon: Pesquisar é flaky; fluxo usa select

    # Estado no banco: raw + staging + execução done + checkpoint
    async with factory() as session:
        staging = (
            await session.execute(
                text(
                    "SELECT count(*) FROM remuneracao_staging "
                    "WHERE unidade_gestora_id = :ug"
                ),
                {"ug": UG},
            )
        ).scalar_one()
        assert staging == 42

        runs = (
            await session.execute(
                text(
                    "SELECT status, inseridos, atualizados FROM extracao_execucoes "
                    "WHERE relatorio = 'tabela_remuneracao_v2' AND unidade_gestora_id = :ug "
                    "ORDER BY id DESC LIMIT 2"
                ),
                {"ug": UG},
            )
        ).all()
        assert [r.status for r in runs] == ["done", "done"]
        assert runs[0].inseridos == 0 and runs[0].atualizados == 42

        ckpt = (
            await session.execute(
                text(
                    "SELECT ultimo_mes_ok FROM extracao_checkpoints "
                    "WHERE relatorio = 'tabela_remuneracao_v2' AND unidade_gestora_id = :ug "
                    "AND exercicio = :a"
                ),
                {"ug": UG, "a": ANO},
            )
        ).scalar()
        assert ckpt is None  # relatório sem dimensão de mês


async def test_pipeline_fake_grava_raw_integral(integration_factory):
    factory = integration_factory

    await run_extraction_remuneracao(
        UG, ANO,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    async with factory() as session:
        payload = (
            await session.execute(
                text(
                    "SELECT payload FROM raw_extracoes WHERE relatorio = "
                    "'tabela_remuneracao_v2' AND unidade_gestora_id = :ug "
                    "ORDER BY id DESC LIMIT 1"
                ),
                {"ug": UG},
            )
        ).scalar_one()

    assert GRID_MARKER in json.dumps(payload)
    caption = payload["gxProps"][1]["TB_GRID"]["Caption"]
    assert caption.count("<tr><td>") >= 42


async def test_valores_no_staging_sao_normalizados(integration_factory):
    factory = integration_factory

    await run_extraction_remuneracao(
        UG, ANO,
        browser_factory=FakeBrowserSession, session_factory=factory,
    )

    async with factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT cargo_codigo, cargo_nome, situacao, portal_id "
                    "FROM remuneracao_staging WHERE unidade_gestora_id = :ug "
                    "AND portal_id = 1206"
                ),
                {"ug": UG},
            )
        ).one()

    assert row.cargo_codigo == 38
    assert row.cargo_nome == "ADVOGADO"
    assert row.situacao == "Ativo"
    assert row.portal_id == 1206


async def test_paginacao_multi_pagina_e_idempotente(integration_factory):
    """qtd_paginas=2: página 2 vem do clique em Próximo."""
    factory = integration_factory
    p1 = [_linha(1, "CARGO A", 101), _linha(2, "CARGO B", 102)]
    p2 = [_linha(3, "CARGO C", 103)]

    browser = FakeBrowserPaginado(
        [
            _corpo_com_pagina(p1, atual=1, paginas=2),
            _corpo_com_pagina(p1, atual=1, paginas=2),  # postback repete página 1
            _corpo_com_pagina(p2, atual=2, paginas=2),
        ]
    )

    metrics = await run_extraction_remuneracao(
        UG, ANO,
        browser_factory=lambda: browser, session_factory=factory,
    )

    assert metrics["status"] == "done"
    assert metrics["paginas"] == 2
    assert metrics["registros_recebidos"] == 3
    assert metrics["inseridos"] == 3

    async with factory() as session:
        total = (
            await session.execute(
                text(
                    "SELECT count(*) FROM remuneracao_staging "
                    "WHERE unidade_gestora_id = :ug"
                ),
                {"ug": UG},
            )
        ).scalar_one()
    assert total == 3


async def test_linha_sem_portal_id_e_descartada_sem_falhar(integration_factory):
    """Drift do portal (link ausente): as demais linhas seguem para o staging."""
    factory = integration_factory
    quebrada = (
        "<tr><td>N/D</td><td>CARGO SEM LINK</td><td>Ativo</td><td></td></tr>"
    )
    boa = _linha(9, "CARGO OK", 909)

    browser = FakeBrowserPaginado([_corpo_com_pagina([quebrada, boa], atual=1, paginas=1)])

    metrics = await run_extraction_remuneracao(
        UG, ANO,
        browser_factory=lambda: browser, session_factory=factory,
    )

    # a linha quebrada é descartada no transform (warning) e nunca entra:
    # nem nas métricas de recebidos, nem no staging
    assert metrics["registros_recebidos"] == 1
    assert metrics["inseridos"] == 1

    async with factory() as session:
        nomes = (
            await session.execute(
                text(
                    "SELECT cargo_nome FROM remuneracao_staging "
                    "WHERE unidade_gestora_id = :ug"
                ),
                {"ug": UG},
            )
        ).scalars().all()
    assert nomes == ["CARGO OK"]
