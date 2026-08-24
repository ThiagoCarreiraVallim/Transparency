"""Testes [INTEGRATION] das ferramentas do agente contra o Postgres 5433 real.

Usa a role read-only ``agente_ro`` (criada por scripts/criar_role_agente.py);
pula se a conexão não estiver disponível. Dados reais: UG6 / exercício 2024.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.agent.tools import (
    ToolError,
    execute_tool,
    query_sql,
    resume_period,
    search_org_units,
    spend_by_category,
    top_org_units,
)
from app.analytics.categorization import CATEGORY_SEEDS

pytestmark = pytest.mark.integration

URL_AGENTE_RO = "postgresql+asyncpg://agente_ro:agente_ro_local@localhost:5433/transparency"


@pytest.fixture(scope="module")
def agent_engine_ro():
    """Engine read-only do agente (NullPool: um event loop por teste)."""
    try:
        engine = create_async_engine(URL_AGENTE_RO, poolclass=NullPool)
        import asyncio

        asyncio.run(_ping(engine))
    except (SQLAlchemyError, OSError):
        pytest.skip("Postgres 5433 ou role agente_ro indisponível")
    yield engine
    import asyncio

    asyncio.run(engine.dispose())


async def _ping(engine) -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def test_resume_period_2024_has_positive_totals(agent_engine_ro):
    result = await resume_period(2024, engine=agent_engine_ro)

    assert result["linhas"], "esperava meses de 2024 com dados reais"
    assert len(result["linhas"]) >= 1
    assert result["totais"]["total_pago"] > 0
    assert result["totais"]["total_empenhado"] >= result["totais"]["total_pago"]
    # O backfill trouxe UG1 também; o dado histórico garantido aqui é UG6.
    janeiro = next(linha for linha in result["linhas"] if linha["mes"] == 1 and linha["ug"] == 6)
    assert janeiro["ug"] == 6


async def test_resume_period_month_and_ug_filters(agent_engine_ro):
    result = await resume_period(2024, mes=1, ug=6, engine=agent_engine_ro)

    assert len(result["linhas"]) == 1
    assert result["linhas"][0]["mes"] == 1
    assert result["linhas"][0]["total_empenhado"] > 0


async def test_spend_by_category_resolves_slugs(agent_engine_ro):
    result = await spend_by_category(2024, engine=agent_engine_ro)

    slugs = {linha["slug"] for linha in result["categorias"]}
    assert slugs, "esperava categorias com gastos em 2024"
    # Vocabulário dinâmico (v2 inclui marketing) em vez de tupla pinada.
    assert slugs <= {slug for _, slug, _ in CATEGORY_SEEDS}
    values = [linha["total_empenhado"] for linha in result["categorias"]]
    assert values == sorted(values, reverse=True)


async def test_spend_by_category_with_ug_aggregates_fact(agent_engine_ro):
    with_ug = await spend_by_category(2024, ug=6, engine=agent_engine_ro)

    assert with_ug["ug"] == 6

    # Invariante: soma por categoria da UG6 bate com o fato direto
    # (excluindo linhas eh_total — cortes de dimensão sobrepostos).
    from decimal import Decimal

    from sqlalchemy import text as sql_text

    async with agent_engine_ro.connect() as conn:
        expected = Decimal(
            str(
                (
                    await conn.execute(
                        sql_text(
                            "SELECT sum(vlr_empenhado) FROM despesas_fato "
                            "WHERE unidade_gestora_id = 6 AND exercicio = 2024 "
                            "AND NOT eh_total"
                        )
                    )
                ).scalar_one()
            )
        )
    total_com = sum(Decimal(str(linha["total_empenhado"])) for linha in with_ug["categorias"])
    assert abs(total_com - expected) < Decimal("1.0")


async def test_top_org_units_ordered_by_paid(agent_engine_ro):
    result = await top_org_units(2024, mes=1, limite=5, engine=agent_engine_ro)

    assert 0 < len(result["orgaos"]) <= 5
    pagos = [linha["total_pago"] for linha in result["orgaos"]]
    assert pagos == sorted(pagos, reverse=True)
    assert pagos[0] > 0
    primeiro = result["orgaos"][0]
    # Rótulos da API misturam cortes de dimensão; nem todos têm código —
    # garante apenas descrição presente e ordenação decrescente.
    assert bool(primeiro["descricao"])


async def test_search_org_units_case_accent_insensitive(agent_engine_ro):
    result = await search_org_units("camara municipal", engine=agent_engine_ro)

    descricoes = [orgao["descricao"] for orgao in result["orgaos"]]
    # Pós-dedup de acentos, canônico = variante mais frequente (sem acento)
    assert any("CAMARA MUNICIPAL DE SINOP" in d for d in descricoes)


async def test_search_org_units_empty_term_friendly_error(agent_engine_ro):
    with pytest.raises(ToolError):
        await search_org_units("   ", engine=agent_engine_ro)


async def test_query_sql_executes_validated_select(agent_engine_ro):
    result = await query_sql(
        "SELECT count(*) AS fatos FROM despesas_fato WHERE exercicio = 2024",
        engine=agent_engine_ro,
    )

    assert "erro" not in result
    assert result["colunas"] == ["fatos"]
    assert result["linhas"][0][0] > 0


async def test_query_sql_update_friendly_error(agent_engine_ro):
    result = await query_sql(
        "UPDATE despesas_fato SET vlr_pago = 0", engine=agent_engine_ro
    )

    assert "erro" in result
    assert "recusada" in result["erro"]


async def test_query_sql_drop_injection_friendly_error(agent_engine_ro):
    result = await query_sql("SELECT 1; DROP TABLE dim_orgaos", engine=agent_engine_ro)

    assert "erro" in result


async def test_query_sql_timeout_does_not_explode(monkeypatch, agent_engine_ro):
    from app.agent import tools

    monkeypatch.setattr(tools, "SQL_QUERY_TIMEOUT_SECONDS", 0.01)
    result = await tools.query_sql(
        "SELECT 1 FROM dim_orgaos WHERE pg_sleep(0.05) IS NULL",
        engine=agent_engine_ro,
    )
    # pg_sleep é bloqueado antes; se chegasse a rodar, cairia no erro amigável
    assert "erro" in result or result["colunas"]


async def test_execute_tool_dispatch_and_errors(agent_engine_ro):
    ok = await execute_tool("resume_period", '{"ano": 2024, "mes": 1}', engine=agent_engine_ro)
    assert ok["linhas"]

    unknown_result = await execute_tool("dropar_tudo", "{}", engine=agent_engine_ro)
    assert "erro" in unknown_result and "dropar_tudo" in unknown_result["erro"]

    bad_json = await execute_tool("resume_period", "{ano:", engine=agent_engine_ro)
    assert "erro" in bad_json

    bad_argument = await execute_tool(
        "resume_period", '{"ano": "muito"}', engine=agent_engine_ro
    )
    assert "erro" in bad_argument

    out_of_range = await execute_tool(
        "top_org_units", '{"ano": 2024, "limite": 99}', engine=agent_engine_ro
    )
    assert "erro" in out_of_range and "faixa" in out_of_range["erro"]


async def test_tools_schema_parity():
    """Toda tool implementada tem schema enviado ao LLM — e vice-versa."""
    from app.agent.tools import TOOLS, TOOLS_SCHEMA

    assert {t["function"]["name"] for t in TOOLS_SCHEMA} == set(TOOLS)
