"""Teste [INTEGRATION]: consolidação staging → dimensional contra postgres local.

Estratégia SEM rede: insere linhas sintéticas em ``despesas_staging`` sob
GHOST_UG=98 / exercício 2098 (limpas antes/depois), roda ``consolidate()``
e valida dims (com/sem código), categories, idempotência, atualização de valor
e somas exatas nas materialized views após ``refresh_views()``.
O exercício 2098 é exclusivo desta UG fantasma, permitindo asserções exatas
inclusive na ``mv_gasto_categoria`` (que não tem coluna de UG).
Sem postgres local (5433), pula — nunca falso-verde.
"""

from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - registra os modelos na metadata
from app.analytics.categorization import classify
from app.analytics.consolidation import consolidate
from app.analytics.models import DimCategoria, DimOrgUnit, ExpenseFact
from app.analytics.views import (
    ensure_views,
    mv_category_spend,
    mv_monthly_spend,
    mv_monthly_totals,
    mv_org_unit_spend,
    refresh_views,
)
from app.core.db import Base
from app.scraper.models import ExpenseStaging
from app.scraper.reports.despesas import transform_expense_row

INTEGRATION_DB_URL = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"

# UG exclusiva deste teste (reais são 1/4/5/6; teste de falha usa 99)
GHOST_UG = 98
FISCAL_YEAR = 2098

RAW_ROWS = [
    # (orgao_descricao, mes, empenhado, liquidado, pago)
    ("05 - HOSPITAL MUNICIPAL E ATENÇÃO BÁSICA", 1, "100.50", "90.00", "80.00"),
    ("05 - HOSPITAL MUNICIPAL E ATENÇÃO BÁSICA", 1, "200.25", "180.10", "170.00"),
    ("14 - ESCOLA E CRECHE MUNICIPAL", 1, "300.00", "300.00", "250.00"),
    ("10 - PAVIMENTAÇÃO ASFÁLTICA E ILUMINAÇÃO PÚBLICA", 1, "400.00", "350.00", "300.00"),
    ("08 - CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL - CRAS", 1, "500.00", "450.00", "400.00"),
    ("06 - GUARDA MUNICIPAL DE TRÂNSITO", 1, "600.00", "600.00", "550.00"),
    ("02 - FESTA DO PADROEIRO E TURISMO", 2, "700.00", "700.00", "650.00"),
    ("04 - GABINETE DO PREFEITO - PRECATÓRIOS", 2, "800.00", "750.00", "700.00"),
    ("0000 - ENCARGOS ESPECIAIS", 2, "900.00", "900.00", "850.00"),
    ("DESPESAS", 2, "1000.00", "1000.00", "950.00"),
    # Colisão pós-parse: mesma descrição, código diferente → MESMA dim (dedup
    # determinística: vence o menor código). Pin da política documentada.
    ("15 - ESCOLA E CRECHE MUNICIPAL", 3, "10.00", "8.00", "5.00"),
    # Colisão de ACENTO: variantes caem na mesma dim (descricao_norm).
    ("18 - CONSELHO DE SAUDE", 3, "40.00", "35.00", "30.00"),
    ("19 - CONSELHO DE SAÚDE", 3, "60.00", "55.00", "50.00"),
]

LIMPEZA_SQL = [
    text("DELETE FROM despesas_fato WHERE unidade_gestora_id = :ug"),
    text("DELETE FROM despesas_staging WHERE unidade_gestora_id = :ug"),
    text("DELETE FROM dim_orgaos WHERE unidade_gestora_id = :ug"),
]


def _parse_label(description: str) -> tuple[str | None, str]:
    """Espelha o parse da consolidação: código antes do primeiro ' - '."""
    if " - " in description:
        bruto, resto = description.split(" - ", 1)
        return bruto.strip(), resto.strip()
    return None, description.strip()


# Órgãos distintos são contados pela key REAL da dim: descrição normalizada.
from app.analytics.textnorm import normalize_description

TOTAL_DISTINCT_ORG_UNITS = len({normalize_description(_parse_label(row[0])[1]) for row in RAW_ROWS})


def _expected_code(parsed_description: str) -> str | None:
    """Código que a dedup determinística (sorted) escolhe para a descrição."""
    codigos = [
        codigo
        for bruto in {row[0] for row in RAW_ROWS}
        for codigo in [_parse_label(bruto)[0]]
        if _parse_label(bruto)[1] == parsed_description and codigo is not None
    ]
    return min(codigos) if codigos else None


def _sum_paid(indice: int, mes: int) -> Decimal:
    return sum((Decimal(row[indice]) for row in RAW_ROWS if row[1] == mes), Decimal(0))


@pytest.fixture
async def integration_factory():
    engine = create_async_engine(INTEGRATION_DB_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await ensure_views(conn)
            for stmt in LIMPEZA_SQL:
                await conn.execute(stmt, {"ug": GHOST_UG})
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível para teste de integração")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    try:
        async with engine.begin() as conn:
            for stmt in LIMPEZA_SQL:
                await conn.execute(stmt, {"ug": GHOST_UG})
        # Refresh APÓS a limpeza: views não podem reter dado sintético do teste.
        await refresh_views(factory)
    finally:
        await engine.dispose()


async def _insert_staging(factory) -> dict[str, tuple[str, str]]:
    """Insere linhas sintéticas; retorna natural_key → (descrição, slug)."""
    expected: dict[str, tuple[str, str]] = {}
    async with factory() as session:
        for i, (description, mes, emp, liq, pago) in enumerate(RAW_ROWS):
            row = transform_expense_row(
                {
                    "orgao_descricao": description,
                    "vlr_empenhado": emp,
                    "vlr_liquidado": liq,
                    "vlr_pago": pago,
                },
                unidade_gestora_id=GHOST_UG,
                exercicio=FISCAL_YEAR,
                mes=mes,
                occurrence=i,
            )
            session.add(ExpenseStaging(**row))
            expected[row["natural_key"]] = (description, classify(description))
        await session.commit()
    return expected


@pytest.mark.integration
async def test_full_consolidation(integration_factory):
    factory = integration_factory

    expected = await _insert_staging(factory)

    metrics1 = await consolidate(factory)
    # Métricas são GLOBAIS (consolidate processa o staging inteiro): num banco
    # sem dados reais consolidados, elas incluem linhas alheias ao teste.
    # As asserções exatas usam contagens FILTRADAS pela UG fantasma.
    assert metrics1["orgaos_novos"] >= TOTAL_DISTINCT_ORG_UNITS
    assert metrics1["fatos_inseridos"] >= len(RAW_ROWS)

    async with factory() as session:
        org_units = (
            (
                await session.execute(
                    select(DimOrgUnit).where(DimOrgUnit.unidade_gestora_id == GHOST_UG)
                )
            )
            .scalars()
            .all()
        )
        por_descricao = {o.descricao: o for o in org_units}
        assert len(org_units) == TOTAL_DISTINCT_ORG_UNITS

        despesas = por_descricao["DESPESAS"]
        assert despesas.codigo is None  # descrição sem " - "
        cras = por_descricao["CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL - CRAS"]
        assert cras.codigo == "08"  # split na PRIMEIRA ocorrência de " - "
        hospital = por_descricao["HOSPITAL MUNICIPAL E ATENÇÃO BÁSICA"]
        assert hospital.codigo == "05"
        # Colisão pós-parse: dedup determinística escolhe o MENOR código
        escola = por_descricao["ESCOLA E CRECHE MUNICIPAL"]
        assert escola.codigo == "14"

        fatos = (
            (
                await session.execute(
                    select(ExpenseFact).where(ExpenseFact.unidade_gestora_id == GHOST_UG)
                )
            )
            .scalars()
            .all()
        )
        mapa_slug = dict((await session.execute(select(DimCategoria.slug, DimCategoria.id))).all())
        assert len(fatos) == len(expected)
        for fato in fatos:
            slug = expected[fato.staging_key][1]
            assert fato.categoria_id == mapa_slug[slug]

        # Flag eh_total: só a row "DESPESAS" é total oficial do mês.
        total_rows = [f for f in fatos if f.eh_total]
        assert len(total_rows) == 1
        assert expected[total_rows[0].staging_key][0] == "DESPESAS"
        nao_total = next(f for f in fatos if not f.eh_total)
        assert nao_total is not None

    # Idempotência: segunda passada não insere nem atualiza nada
    metrics2 = await consolidate(factory)
    assert metrics2 == {"orgaos_novos": 0, "fatos_inseridos": 0, "fatos_atualizados": 0}

    await refresh_views(factory)
    await _assert_exact_totals(factory)


async def _assert_exact_totals(factory) -> None:
    meses = sorted({row[1] for row in RAW_ROWS})

    async with factory() as session:
        mensal = (
            await session.execute(
                select(mv_monthly_spend)
                .where(
                    mv_monthly_spend.c.unidade_gestora_id == GHOST_UG,
                    mv_monthly_spend.c.exercicio == FISCAL_YEAR,
                )
                .order_by(mv_monthly_spend.c.mes)
            )
        ).all()

    # mv_gasto_mensal: soma exata por mês (duas linhas do mesmo órgão/mês agregam)
    assert len(mensal) == len(meses)
    for linha_mv in mensal:
        mes = linha_mv.mes
        assert linha_mv.total_empenhado == _sum_paid(2, mes)
        assert linha_mv.total_liquidado == _sum_paid(3, mes)
        assert linha_mv.total_pago == _sum_paid(4, mes)

    # mv_gasto_categoria: sem coluna de UG, mas o exercício é exclusivo do teste
    esperados_cat: dict[tuple[int, str], tuple[Decimal, Decimal, Decimal]] = {}
    for description, mes, emp, liq, pago in RAW_ROWS:
        # mv_gasto_categoria EXCLUI linhas eh_total ("DESPESAS" não é categoria).
        if description == "DESPESAS":
            continue
        key = (mes, classify(description))
        emp_acc, liq_acc, pago_acc = esperados_cat.get(key, (Decimal(0),) * 3)
        esperados_cat[key] = (
            emp_acc + Decimal(emp),
            liq_acc + Decimal(liq),
            pago_acc + Decimal(pago),
        )

    async with factory() as session:
        categories = (
            await session.execute(
                select(mv_category_spend).where(mv_category_spend.c.exercicio == FISCAL_YEAR)
            )
        ).all()
    obtidos_cat = {
        (row.mes, row.slug): (
            row.total_empenhado,
            row.total_liquidado,
            row.total_pago,
        )
        for row in categories
    }
    assert obtidos_cat == esperados_cat

    # mv_total_mensal: total OFICIAL por mês — usa a row "DESPESAS" quando
    # existe (mes 2), senão cai para a soma bruta do período (meses 1 e 3).
    totais_esperados: dict[int, tuple[Decimal, Decimal, Decimal]] = {}
    for mes in meses:
        linha_total = next((l for l in RAW_ROWS if l[1] == mes and l[0] == "DESPESAS"), None)
        if linha_total is not None:
            totais_esperados[mes] = (
                Decimal(linha_total[2]),
                Decimal(linha_total[3]),
                Decimal(linha_total[4]),
            )
        else:
            totais_esperados[mes] = (_sum_paid(2, mes), _sum_paid(3, mes), _sum_paid(4, mes))

    async with factory() as session:
        totais_mv = (
            await session.execute(
                select(mv_monthly_totals)
                .where(
                    mv_monthly_totals.c.unidade_gestora_id == GHOST_UG,
                    mv_monthly_totals.c.exercicio == FISCAL_YEAR,
                )
                .order_by(mv_monthly_totals.c.mes)
            )
        ).all()
    assert len(totais_mv) == len(meses)
    for row in totais_mv:
        esperado_mes = totais_esperados[row.mes]
        assert (row.total_empenhado, row.total_liquidado, row.total_pago) == esperado_mes

    # mv_gasto_orgao: agrupa por órgão (código, descrição canônica) e mês.
    # Espelha a consolidação: vencedor GLOBAL por normalized_name = raw mais frequente
    # (empate → menor bruto); colisões de acento/código fundem na mesma dim.
    freqs: dict[str, dict[str, int]] = {}
    for raw_label, *_resto in RAW_ROWS:
        if raw_label == "DESPESAS":
            continue
        n = normalize_description(_parse_label(raw_label)[1])
        freqs.setdefault(n, {})
        freqs[n][raw_label] = freqs[n].get(raw_label, 0) + 1

    vencedor_por_norm = {
        n: min(fm.items(), key=lambda kv: (-kv[1], kv[0]))[0] for n, fm in freqs.items()
    }

    esperados_orgao: dict[tuple, tuple[Decimal, Decimal, Decimal]] = {}
    for raw_label, mes, emp, liq, pago in RAW_ROWS:
        if raw_label == "DESPESAS":  # eh_total não entra em detalhe
            continue
        normalized_name = normalize_description(_parse_label(raw_label)[1])
        codigo, description = _parse_label(vencedor_por_norm[normalized_name])
        key = (codigo, description, mes)
        emp_acc, liq_acc, pago_acc = esperados_orgao.get(key, (Decimal(0),) * 3)
        esperados_orgao[key] = (
            emp_acc + Decimal(emp),
            liq_acc + Decimal(liq),
            pago_acc + Decimal(pago),
        )

    async with factory() as session:
        orgaos_mv = (
            await session.execute(
                select(mv_org_unit_spend).where(
                    mv_org_unit_spend.c.unidade_gestora_id == GHOST_UG,
                    mv_org_unit_spend.c.exercicio == FISCAL_YEAR,
                )
            )
        ).all()
    obtidos_orgao = {
        (row.orgao_codigo, row.orgao_descricao, row.mes): (
            row.total_empenhado,
            row.total_liquidado,
            row.total_pago,
        )
        for row in orgaos_mv
    }
    assert obtidos_orgao == esperados_orgao


@pytest.mark.integration
async def test_value_update_propagates_to_fact_and_views(integration_factory):
    factory = integration_factory
    await _insert_staging(factory)
    await consolidate(factory)

    async with factory() as session:
        target_key = (
            await session.execute(
                select(ExpenseStaging.natural_key).where(
                    ExpenseStaging.unidade_gestora_id == GHOST_UG,
                    ExpenseStaging.vlr_pago == Decimal("80.00"),
                )
            )
        ).scalar_one()
        await session.execute(
            text("UPDATE despesas_staging SET vlr_pago = :novo WHERE natural_key = :key"),
            {"novo": "123.45", "key": target_key},
        )
        await session.commit()

    metrics = await consolidate(factory)
    assert metrics["fatos_inseridos"] == 0
    assert metrics["fatos_atualizados"] == 1

    async with factory() as session:
        valor = (
            await session.execute(
                select(ExpenseFact.vlr_pago).where(ExpenseFact.staging_key == target_key)
            )
        ).scalar_one()
        assert valor == Decimal("123.45")

    await refresh_views(factory)
    async with factory() as session:
        mes1 = (
            await session.execute(
                select(mv_monthly_spend).where(
                    mv_monthly_spend.c.unidade_gestora_id == GHOST_UG,
                    mv_monthly_spend.c.exercicio == FISCAL_YEAR,
                    mv_monthly_spend.c.mes == 1,
                )
            )
        ).one()
        assert mes1.total_pago == _sum_paid(4, 1) - Decimal("80.00") + Decimal("123.45")
