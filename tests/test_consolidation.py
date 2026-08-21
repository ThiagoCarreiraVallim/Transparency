"""Teste [INTEGRATION]: consolidação staging → dimensional contra postgres local.

Estratégia SEM rede: insere linhas sintéticas em ``despesas_staging`` sob
UG_FANTASMA=98 / exercício 2098 (limpas antes/depois), roda ``consolidar()``
e valida dims (com/sem código), categorias, idempotência, atualização de valor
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
from app.analytics.categorization import classificar
from app.analytics.consolidation import consolidar
from app.analytics.models import DespesaFato, DimCategoria, DimOrgao
from app.analytics.views import (
    criar_views,
    mv_gasto_categoria,
    mv_gasto_mensal,
    mv_gasto_orgao,
    refresh_views,
)
from app.core.db import Base
from app.scraper.models import DespesaStaging
from app.scraper.reports.despesas import transform_despesa

INTEGRATION_DB_URL = (
    "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"
)

# UG exclusiva deste teste (reais são 1/4/5/6; teste de falha usa 99)
UG_FANTASMA = 98
EXERCICIO = 2098

LINHAS = [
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
]
TOTAL_ORGAOS_DISTINTOS = len({linha[0] for linha in LINHAS})  # 9

LIMPEZA_SQL = [
    text("DELETE FROM despesas_fato WHERE unidade_gestora_id = :ug"),
    text("DELETE FROM despesas_staging WHERE unidade_gestora_id = :ug"),
    text("DELETE FROM dim_orgaos WHERE unidade_gestora_id = :ug"),
]


def _parsear(descricao: str) -> tuple[str | None, str]:
    """Espelha o parse da consolidação: código antes do primeiro ' - '."""
    if " - " in descricao:
        bruto, resto = descricao.split(" - ", 1)
        return bruto.strip(), resto.strip()
    return None, descricao.strip()


def _soma(indice: int, mes: int) -> Decimal:
    return sum(
        (Decimal(linha[indice]) for linha in LINHAS if linha[1] == mes), Decimal(0)
    )


@pytest.fixture
async def integration_factory():
    engine = create_async_engine(INTEGRATION_DB_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await criar_views(conn)
            for stmt in LIMPEZA_SQL:
                await conn.execute(stmt, {"ug": UG_FANTASMA})
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível para teste de integração")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    try:
        await refresh_views(factory)
    finally:
        async with engine.begin() as conn:
            for stmt in LIMPEZA_SQL:
                await conn.execute(stmt, {"ug": UG_FANTASMA})
        await engine.dispose()


async def _inserir_staging(factory) -> dict[str, tuple[str, str]]:
    """Insere linhas sintéticas; retorna natural_key → (descrição, slug)."""
    esperado: dict[str, tuple[str, str]] = {}
    async with factory() as session:
        for i, (descricao, mes, emp, liq, pago) in enumerate(LINHAS):
            row = transform_despesa(
                {
                    "orgao_descricao": descricao,
                    "vlr_empenhado": emp,
                    "vlr_liquidado": liq,
                    "vlr_pago": pago,
                },
                unidade_gestora_id=UG_FANTASMA,
                exercicio=EXERCICIO,
                mes=mes,
                occurrence=i,
            )
            session.add(DespesaStaging(**row))
            esperado[row["natural_key"]] = (descricao, classificar(descricao))
        await session.commit()
    return esperado


@pytest.mark.integration
async def test_consolidacao_completa(integration_factory):
    factory = integration_factory

    esperado = await _inserir_staging(factory)

    metricas1 = await consolidar(factory)
    assert metricas1["orgaos_novos"] == TOTAL_ORGAOS_DISTINTOS
    assert metricas1["fatos_inseridos"] == len(LINHAS)
    assert metricas1["fatos_atualizados"] == 0

    async with factory() as session:
        orgaos = (
            (
                await session.execute(
                    select(DimOrgao).where(DimOrgao.unidade_gestora_id == UG_FANTASMA)
                )
            )
            .scalars()
            .all()
        )
        por_descricao = {o.descricao: o for o in orgaos}
        assert len(orgaos) == TOTAL_ORGAOS_DISTINTOS

        despesas = por_descricao["DESPESAS"]
        assert despesas.codigo is None  # descrição sem " - "
        cras = por_descricao["CENTRO DE REFERÊNCIA DE ASSISTÊNCIA SOCIAL - CRAS"]
        assert cras.codigo == "08"  # split na PRIMEIRA ocorrência de " - "
        hospital = por_descricao["HOSPITAL MUNICIPAL E ATENÇÃO BÁSICA"]
        assert hospital.codigo == "05"

        fatos = (
            (
                await session.execute(
                    select(DespesaFato).where(
                        DespesaFato.unidade_gestora_id == UG_FANTASMA
                    )
                )
            )
            .scalars()
            .all()
        )
        mapa_slug = dict(
            (await session.execute(select(DimCategoria.slug, DimCategoria.id))).all()
        )
        assert len(fatos) == len(esperado)
        for fato in fatos:
            slug = esperado[fato.staging_key][1]
            assert fato.categoria_id == mapa_slug[slug]

    # Idempotência: segunda passada não insere nem atualiza nada
    metricas2 = await consolidar(factory)
    assert metricas2 == {"orgaos_novos": 0, "fatos_inseridos": 0, "fatos_atualizados": 0}

    await refresh_views(factory)
    await _assert_somas_exatas(factory)


async def _assert_somas_exatas(factory) -> None:
    meses = sorted({linha[1] for linha in LINHAS})

    async with factory() as session:
        mensal = (
            (
                await session.execute(
                    select(mv_gasto_mensal)
                    .where(
                        mv_gasto_mensal.c.unidade_gestora_id == UG_FANTASMA,
                        mv_gasto_mensal.c.exercicio == EXERCICIO,
                    )
                    .order_by(mv_gasto_mensal.c.mes)
                )
            ).all()
        )

    # mv_gasto_mensal: soma exata por mês (duas linhas do mesmo órgão/mês agregam)
    assert len(mensal) == len(meses)
    for linha_mv in mensal:
        mes = linha_mv.mes
        assert linha_mv.total_empenhado == _soma(2, mes)
        assert linha_mv.total_liquidado == _soma(3, mes)
        assert linha_mv.total_pago == _soma(4, mes)

    # mv_gasto_categoria: sem coluna de UG, mas o exercício é exclusivo do teste
    esperados_cat: dict[tuple[int, str], tuple[Decimal, Decimal, Decimal]] = {}
    for descricao, mes, emp, liq, pago in LINHAS:
        chave = (mes, classificar(descricao))
        emp_acc, liq_acc, pago_acc = esperados_cat.get(chave, (Decimal(0),) * 3)
        esperados_cat[chave] = (
            emp_acc + Decimal(emp),
            liq_acc + Decimal(liq),
            pago_acc + Decimal(pago),
        )

    async with factory() as session:
        categorias = (
            (
                await session.execute(
                    select(mv_gasto_categoria).where(
                        mv_gasto_categoria.c.exercicio == EXERCICIO
                    )
                )
            ).all()
        )
    obtidos_cat = {
        (linha.mes, linha.slug): (
            linha.total_empenhado,
            linha.total_liquidado,
            linha.total_pago,
        )
        for linha in categorias
    }
    assert obtidos_cat == esperados_cat

    # mv_gasto_orgao: agrupa por órgão (código, descrição) e mês
    esperados_orgao: dict[tuple, tuple[Decimal, Decimal, Decimal]] = {}
    for descricao_bruta, mes, emp, liq, pago in LINHAS:
        codigo, descricao = _parsear(descricao_bruta)
        chave = (codigo, descricao, mes)
        emp_acc, liq_acc, pago_acc = esperados_orgao.get(chave, (Decimal(0),) * 3)
        esperados_orgao[chave] = (
            emp_acc + Decimal(emp),
            liq_acc + Decimal(liq),
            pago_acc + Decimal(pago),
        )

    async with factory() as session:
        orgaos_mv = (
            (
                await session.execute(
                    select(mv_gasto_orgao).where(
                        mv_gasto_orgao.c.unidade_gestora_id == UG_FANTASMA,
                        mv_gasto_orgao.c.exercicio == EXERCICIO,
                    )
                )
            ).all()
        )
    obtidos_orgao = {
        (linha.orgao_codigo, linha.orgao_descricao, linha.mes): (
            linha.total_empenhado,
            linha.total_liquidado,
            linha.total_pago,
        )
        for linha in orgaos_mv
    }
    assert obtidos_orgao == esperados_orgao


@pytest.mark.integration
async def test_atualizacao_de_valor_propaga_para_fato_e_views(integration_factory):
    factory = integration_factory
    await _inserir_staging(factory)
    await consolidar(factory)

    async with factory() as session:
        chave_alvo = (
            (
                await session.execute(
                    select(DespesaStaging.natural_key).where(
                        DespesaStaging.unidade_gestora_id == UG_FANTASMA,
                        DespesaStaging.vlr_pago == Decimal("80.00"),
                    )
                )
            ).scalar_one()
        )
        await session.execute(
            text("UPDATE despesas_staging SET vlr_pago = :novo WHERE natural_key = :chave"),
            {"novo": "123.45", "chave": chave_alvo},
        )
        await session.commit()

    metricas = await consolidar(factory)
    assert metricas["fatos_inseridos"] == 0
    assert metricas["fatos_atualizados"] == 1

    async with factory() as session:
        valor = (
            await session.execute(
                select(DespesaFato.vlr_pago).where(
                    DespesaFato.staging_key == chave_alvo
                )
            )
        ).scalar_one()
        assert valor == Decimal("123.45")

    await refresh_views(factory)
    async with factory() as session:
        mes1 = (
            await session.execute(
                select(mv_gasto_mensal).where(
                    mv_gasto_mensal.c.unidade_gestora_id == UG_FANTASMA,
                    mv_gasto_mensal.c.exercicio == EXERCICIO,
                    mv_gasto_mensal.c.mes == 1,
                )
            )
        ).one()
        assert mes1.total_pago == _soma(4, 1) - Decimal("80.00") + Decimal("123.45")
