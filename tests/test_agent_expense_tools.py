"""Testes herméticos das tools de empenhos individuais (schema isolado + fixture).

Estratégia [INTEGRATION] por depender do Postgres local (5433), mas HERMÉTICA
em dados: cria o schema efêmero ``agent_tools_test`` com a MESMA estrutura da
migration f2b8e6a1d9c4 (coluna gerada elemento_codigo + índices GIN trgm) e
popula com as linhas REAIS da fixture ``despesas_gx_ug1_2025_p1.json``
(150 empenhos UG1 jan/2025). As expectativas são recalculadas em Python a
partir da própria fixture — nenhum dado externo influencia os resultados.
O engine dos testes usa ``search_path=agent_tools_test`` para que as tools
(através do nome não qualificado) leiam somente esse schema.
"""

import asyncio
import json
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.agent.prompts import SCHEMA_HINT, SYSTEM_PROMPT
from app.agent.tools import (
    ToolError,
    execute_tool,
    search_expenses,
    spend_by_creditor,
    spend_by_element,
)
from app.scraper.reports.despesas_detalhe import (
    extract_grid_payload,
    transform_empenho_row,
)

pytestmark = pytest.mark.integration

URL_ESCRITA = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"
SCHEMA_TESTE = "agent_tools_test"
# public no fim: tabela de teste resolve primeiro; operadores (pg_trgm etc.)
# continuam visíveis para DDL como `gin_trgm_ops`.
SEARCH_PATH_TESTE = f"{SCHEMA_TESTE}, public"

FIXTURE = Path(__file__).parent / "fixtures" / "despesas_gx_ug1_2025_p1.json"


def _registros_fixture() -> list[dict]:
    data = json.loads(FIXTURE.read_text())
    linhas = extract_grid_payload(json.dumps(data))["linhas"]
    registros = [
        r
        for r in (
            transform_empenho_row(raw, unidade_gestora_id=1, exercicio=2025, mes=1)
            for raw in linhas
        )
        if r is not None
    ]
    assert len(registros) == 150
    return registros


_DDL_STATEMENTS: tuple[str, ...] = (
    f"CREATE SCHEMA IF NOT EXISTS {SCHEMA_TESTE}",
    f"DROP TABLE IF EXISTS {SCHEMA_TESTE}.despesas_detalhe_staging",
    f"""
    CREATE TABLE {SCHEMA_TESTE}.despesas_detalhe_staging (
        id BIGSERIAL PRIMARY KEY,
        unidade_gestora_id INTEGER NOT NULL,
        exercicio INTEGER NOT NULL,
        mes INTEGER NOT NULL,
        portal_id INTEGER NOT NULL,
        empenho_numero TEXT NOT NULL,
        empenho_ano INTEGER,
        tipo TEXT NOT NULL DEFAULT '',
        data_empenho DATE,
        dotacao TEXT NOT NULL DEFAULT '',
        credor_nome TEXT NOT NULL DEFAULT '',
        vlr_empenhado NUMERIC(18,2) NOT NULL,
        vlr_anulacao_empenho NUMERIC(18,2) NOT NULL,
        vlr_liquidado NUMERIC(18,2) NOT NULL,
        vlr_anulacao_liquidacao NUMERIC(18,2) NOT NULL,
        vlr_pago NUMERIC(18,2) NOT NULL,
        vlr_anulacao_pagamento NUMERIC(18,2) NOT NULL,
        natural_key TEXT NOT NULL UNIQUE,
        atualizado_em TIMESTAMPTZ NOT NULL DEFAULT now(),
        elemento_codigo VARCHAR(2) GENERATED ALWAYS AS (
            CASE WHEN char_length(regexp_replace(dotacao, '[^0-9]', '', 'g')) >= 24
                 THEN substr(right(regexp_replace(dotacao, '[^0-9]', '', 'g'), 10), 5, 2)
            END
        ) STORED
    )
    """,
    f"""CREATE INDEX ix_test_credor_trgm ON {SCHEMA_TESTE}.despesas_detalhe_staging
        USING gin (credor_nome gin_trgm_ops)""",
)


@pytest.fixture(scope="module")
def expense_engine():
    """Engine owner apontando para o schema isolado populado pela fixture."""
    try:
        engine = create_async_engine(
            URL_ESCRITA,
            poolclass=NullPool,
            connect_args={"server_settings": {"search_path": SEARCH_PATH_TESTE}},
        )

        async def _setup() -> None:
            async with engine.begin() as conn:
                for ddl in _DDL_STATEMENTS:
                    await conn.execute(text(ddl))
                registros = _registros_fixture()
                colunas = list(registros[0])
                valores = [[r[c] for c in colunas] for r in registros]
                placeholders = ", ".join(f":{c}" for c in colunas)
                await conn.execute(
                    text(
                        f"INSERT INTO {SCHEMA_TESTE}.despesas_detalhe_staging "
                        f"({', '.join(colunas)}) VALUES ({placeholders})"
                    ),
                    [dict(zip(colunas, linha, strict=True)) for linha in valores],
                )

        asyncio.run(_setup())
    except (SQLAlchemyError, OSError):
        pytest.skip("Postgres 5433 indisponível para as tools de empenhos")
    yield engine
    asyncio.run(engine.dispose())
    _drop_schema()


def _drop_schema() -> None:
    async def _run() -> None:
        engine = create_async_engine(URL_ESCRITA, poolclass=NullPool)
        try:
            async with engine.begin() as conn:
                await conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA_TESTE} CASCADE"))
        finally:
            await engine.dispose()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Helpers de expectativa (recalculados da fixture em Decimal exato)
# ---------------------------------------------------------------------------


def _soma(registros: list[dict], campo: str, predicado=lambda r: True) -> Decimal:
    return sum((r[campo] for r in registros if predicado(r)), Decimal(0))


@pytest.fixture
def registros():
    return _registros_fixture()


# ---------------------------------------------------------------------------
# search_expenses
# ---------------------------------------------------------------------------


async def test_search_expenses_por_credor_agrega_e_bate_com_fixture(
    expense_engine, registros
):
    resultado = await search_expenses("comercial de combustiveis", ano=2025, ug=1, engine=expense_engine)

    alvo = "B & M COMERCIAL DE COMBUSTIVEIS E LUBRIFICANTES LTDA"
    esperado_pago = _soma(registros, "vlr_pago", lambda r: r["credor_nome"] == alvo)
    esperado_qtd = sum(1 for r in registros if r["credor_nome"] == alvo)

    grupo_bm = next(g for g in resultado["credores"] if g["credor"] == alvo)
    assert grupo_bm["qtd_empenhos"] == esperado_qtd
    assert Decimal(str(grupo_bm["total_pago"])) == esperado_pago
    assert resultado["totais"]["total_pago"] >= grupo_bm["total_pago"]
    assert resultado["encontrados"] >= 1
    # Match fuzzy tolerante: termo sem '&' e minúsculo achou a razão social.


async def test_search_expenses_word_similarity_plural(expense_engine, registros):
    """Termo no singular acha credor com plural ('combustivel' → COMBUSTIVEIS)."""
    resultado = await search_expenses("combustivel", ano=2025, engine=expense_engine)
    alvo = "B & M COMERCIAL DE COMBUSTIVEIS E LUBRIFICANTES LTDA"
    grupos = {g["credor"]: g for g in resultado["credores"]}
    assert alvo in grupos
    esperado_qtd = sum(1 for r in registros if r["credor_nome"] == alvo)
    assert grupos[alvo]["qtd_empenhos"] == esperado_qtd


async def test_search_expenses_por_elemento_codigo_30(expense_engine, registros):
    resultado = await search_expenses("30", campo="elemento", ano=2025, engine=expense_engine)

    esperados = {r["credor_nome"] for r in registros if r["dotacao"].endswith("3390300000")}
    obtidos = {g["credor"] for g in resultado["credores"]}
    assert obtidos == esperados
    esperado_pago = _soma(registros, "vlr_pago", lambda r: r["dotacao"].endswith("3390300000"))
    assert Decimal(str(resultado["totais"]["total_pago"])) == esperado_pago
    assert {"codigo": "30", "nome": "Material de Consumo"} in resultado["elementos"]


async def test_search_expenses_por_elemento_nome_equivale_ao_codigo(expense_engine):
    por_codigo = await search_expenses("30", campo="elemento", engine=expense_engine)
    por_nome = await search_expenses(
        "Material de Consumo", campo="elemento", engine=expense_engine
    )
    assert por_nome["totais"] == por_codigo["totais"]
    assert por_nome["credores"][0]["credor"] == por_codigo["credores"][0]["credor"]


async def test_search_expenses_validacoes_amigaveis(expense_engine):
    with pytest.raises(ToolError):
        await search_expenses("   ", engine=expense_engine)
    with pytest.raises(ToolError):
        await search_expenses("x", campo="orgao", engine=expense_engine)
    with pytest.raises(ToolError):
        await search_expenses("zzz nada", campo="elemento", engine=expense_engine)


async def test_execute_tool_dispatch_search_expenses(expense_engine):
    ok = await execute_tool(
        "search_expenses",
        '{"termo": "tribunal", "ano": 2025}',
        engine=expense_engine,
    )
    assert ok["credores"]

    bad = await execute_tool("search_expenses", '{"termo": ""}', engine=expense_engine)
    assert "erro" in bad


# ---------------------------------------------------------------------------
# spend_by_creditor
# ---------------------------------------------------------------------------


async def test_spend_by_creditor_totais_seis_valores_e_ultimos(expense_engine, registros):

    alvo = next(r["credor_nome"] for r in registros if "TRIBUNAL DE JUSTICA" in r["credor_nome"])
    resultado = await spend_by_creditor(alvo, 2025, mes=1, ug=1, engine=expense_engine)

    # Match fuzzy: pode casar credores parecidos; a lista de correspondências
    # define exatamente o conjunto agregado pela tool.
    assert alvo in resultado["correspondencias"]
    casados = set(resultado["correspondencias"])
    do_match = [r for r in registros if r["credor_nome"] in casados]
    assert resultado["encontrados"] == len(casados)
    assert resultado["qtd_empenhos"] == len(do_match)

    pares_esperados = {
        "total_empenhado": "vlr_empenhado",
        "anulacoes_empenho": "vlr_anulacao_empenho",
        "total_liquidado": "vlr_liquidado",
        "anulacoes_liquidacao": "vlr_anulacao_liquidacao",
        "total_pago": "vlr_pago",
        "anulacoes_pagamento": "vlr_anulacao_pagamento",
    }
    for chave, campo in pares_esperados.items():
        assert Decimal(str(resultado["totais"][chave])) == _soma(do_match, campo)

    ultimos = resultado["ultimos_empenhos"]
    assert 0 < len(ultimos) <= 10
    datas = [item["data"] for item in ultimos if item["data"]]
    assert len(datas) == len(ultimos)
    assert datas == sorted(datas, reverse=True)
    # Nome oficial do elemento resolvido a partir do código derivado.
    assert all(item["elemento_codigo"] for item in ultimos)
    esperado_ost = "Outros Serviços de Terceiros – Pessoa Jurídica"
    assert any(item["elemento_nome"] == esperado_ost for item in ultimos)


async def test_spend_by_creditor_sem_resultado_mensagem_amigavel(expense_engine):
    resultado = await spend_by_creditor("EMPRESA INEXISTENTE XYZ LTDA", 1999, engine=expense_engine)
    assert resultado["encontrados"] == 0
    assert "mensagem" in resultado


async def test_spend_by_creditor_validacoes(expense_engine):
    with pytest.raises(ToolError):
        await spend_by_creditor("", 2025, engine=expense_engine)
    erro = await execute_tool("spend_by_creditor", '{"credor": "tj", "ano": "muito"}', engine=expense_engine)
    assert "erro" in erro


# ---------------------------------------------------------------------------
# spend_by_element
# ---------------------------------------------------------------------------


async def test_spend_by_element_obras_bate_com_fixture(expense_engine, registros):
    resultado = await spend_by_element("Obras e Instalações", ano=2025, engine=expense_engine)

    do_elem = [r for r in registros if r["dotacao"].endswith("4490510000")]
    assert resultado["qtd_empenhos"] == len(do_elem)
    assert Decimal(str(resultado["totais"]["total_pago"])) == _soma(do_elem, "vlr_pago")
    elemento_info = next(e for e in resultado["elementos"] if e["codigo"] == "51")
    assert elemento_info["nome"] == "Obras e Instalações"
    assert elemento_info["categoria"] == "infraestrutura"
    credores_top = resultado["top_credores"]
    assert credores_top == sorted(
        credores_top, key=lambda c: c["total_pago"], reverse=True
    )


async def test_spend_by_element_patronais_categoria(expense_engine, registros):
    from app.analytics.elementos import extract_elemento_codigo

    resultado = await spend_by_element("13", ano=2025, engine=expense_engine)
    do_elem = [
        r for r in registros if extract_elemento_codigo(r["dotacao"]) == "13"
    ]
    assert resultado["qtd_empenhos"] == len(do_elem)
    assert Decimal(str(resultado["totais"]["total_pago"])) == _soma(do_elem, "vlr_pago")
    info = resultado["elementos"][0]
    assert info["nome"] == "Obrigações Patronais"
    assert info["categoria"] == "administracao"


async def test_spend_by_element_desconhecido_erro_amigavel(expense_engine):
    with pytest.raises(ToolError) as exc:
        await spend_by_element("elemento fantasma", engine=expense_engine)
    assert "elemento" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# Prompt/schema citam as ferramentas e a tabela nova (guardas baratas)
# ---------------------------------------------------------------------------


def test_prompts_citam_tools_e_tabela_novas():
    for nome in ("search_expenses", "spend_by_creditor", "spend_by_element"):
        assert nome in SYSTEM_PROMPT
    assert "despesas_detalhe_staging" in SCHEMA_HINT
    assert "pg_trgm" in SCHEMA_HINT
