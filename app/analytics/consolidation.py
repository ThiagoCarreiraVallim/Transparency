"""Consolidação do staging flat para o modelo dimensional analítico.

Pipeline: upsert de ``dim_orgaos`` a partir dos pares distintos (UG, descrição)
→ seed defensivo de ``dim_categorias`` → classificação das descrições em
Python → upsert de ``despesas_fato`` por ``staging_key``.

Idempotente por construção: o ``ON CONFLICT DO UPDATE`` só dispara quando
algum valor realmente muda (``WHERE ... IS DISTINCT FROM ...``), então rodar
duas vezes seguidas sem dados novos devolve 0 inseridos e 0 atualizados.
"""

import logging
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import literal_column, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analytics.categorization import SEED_CATEGORIAS, classificar
from app.analytics.models import DespesaFato, DimCategoria, DimOrgao
from app.core.db import SessionFactory
from app.scraper.models import DespesaStaging

logger = logging.getLogger(__name__)

TAMANHO_LOTE = 1000


def _agora() -> datetime:
    return datetime.now(UTC)


def _parsear_orgao(orgao_descricao: str) -> tuple[str | None, str]:
    """Separa ``CODIGO - DESCRICAO`` na primeira ocorrência de `` - ``.

    Sem separador (ou prefixo vazio), o código é ``None`` — espelha a coluna
    gerada ``orgao_codigo`` do staging.
    """
    if " - " in orgao_descricao:
        bruto, descricao = orgao_descricao.split(" - ", 1)
        return (bruto.strip() or None), descricao.strip()
    return None, orgao_descricao.strip()


async def consolidar(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> dict[str, int]:
    """Consolida ``despesas_staging`` nas dimensões e no fato analítico.

    Idempotente (segunda passada sem mudanças → tudo zero). Retorna métricas:
    ``{"orgaos_novos", "fatos_inseridos", "fatos_atualizados"}``.
    """
    session_factory = session_factory or SessionFactory
    metricas = {"orgaos_novos": 0, "fatos_inseridos": 0, "fatos_atualizados": 0}

    async with session_factory() as session:
        pares = (
            (
                await session.execute(
                    select(
                        DespesaStaging.unidade_gestora_id,
                        DespesaStaging.orgao_descricao,
                    ).distinct()
                )
            )
            .all()
        )
        if not pares:
            logger.info("consolidar: staging vazio — nada a fazer")
            return metricas

        await _garantir_seed_categorias(session)
        mapa_categorias = dict(
            (await session.execute(select(DimCategoria.slug, DimCategoria.id))).all()
        )

        metricas["orgaos_novos"] = await _upsert_dim_orgaos(session, pares)
        mapa_orgaos = await _mapear_orgaos(session, pares)

        inseridos, atualizados = await _upsert_fatos(
            session, pares, mapa_orgaos, mapa_categorias
        )
        metricas["fatos_inseridos"] = inseridos
        metricas["fatos_atualizados"] = atualizados

        await session.commit()

    logger.info(
        "consolidação concluída: órgãos novos=%d fatos inseridos=%d atualizados=%d",
        metricas["orgaos_novos"],
        metricas["fatos_inseridos"],
        metricas["fatos_atualizados"],
    )
    return metricas


async def _garantir_seed_categorias(session: AsyncSession) -> None:
    """Seed idempotente das categorias fixas (protege ambientes sem migration)."""
    stmt = pg_insert(DimCategoria).values(
        [{"id": i, "slug": s, "nome": n} for i, s, n in SEED_CATEGORIAS]
    )
    stmt = stmt.on_conflict_do_nothing(index_elements=[DimCategoria.slug])
    await session.execute(stmt)


async def _upsert_dim_orgaos(session: AsyncSession, pares: list[Any]) -> int:
    """Upsert dos órgãos distintos; retorna quantos foram criados agora."""
    vistos: set[tuple[int, str]] = set()
    valores = []
    for ug_id, bruto in pares:
        codigo, descricao = _parsear_orgao(bruto)
        chave = (ug_id, descricao)
        if chave in vistos:
            continue
        vistos.add(chave)
        valores.append(
            {"unidade_gestora_id": ug_id, "codigo": codigo, "descricao": descricao}
        )

    criados = 0
    for inicio in range(0, len(valores), TAMANHO_LOTE):
        lote = valores[inicio : inicio + TAMANHO_LOTE]
        stmt = pg_insert(DimOrgao).values(lote)
        stmt = stmt.on_conflict_do_update(
            index_elements=[DimOrgao.unidade_gestora_id, DimOrgao.descricao],
            set_={"codigo": stmt.excluded.codigo},
            where=DimOrgao.codigo.is_distinct_from(stmt.excluded.codigo),
        )
        resultado = await session.execute(
            stmt.returning(literal_column("(xmax = 0)"))
        )
        criados += sum(bool(novo) for (novo,) in resultado.all())
    return criados


async def _mapear_orgaos(
    session: AsyncSession, pares: list[Any]
) -> dict[tuple[int, str], int]:
    """Mapa ``(ug, orgao_descricao bruta)`` → ``dim_orgaos.id``."""
    alvos: dict[int, set[str]] = defaultdict(set)
    for ug_id, bruto in pares:
        _, descricao = _parsear_orgao(bruto)
        alvos[ug_id].add(descricao)

    mapa: dict[tuple[int, str], int] = {}
    for ug_id, descricoes in alvos.items():
        linhas = (
            (
                await session.execute(
                    select(DimOrgao.id, DimOrgao.descricao).where(
                        DimOrgao.unidade_gestora_id == ug_id,
                        DimOrgao.descricao.in_(descricoes),
                    )
                )
            )
            .all()
        )
        for orgao_id, descricao in linhas:
            mapa[(ug_id, descricao)] = orgao_id
    return mapa


async def _upsert_fatos(
    session: AsyncSession,
    pares: list[Any],
    mapa_orgaos: dict[tuple[int, str], int],
    mapa_categorias: dict[str, int],
) -> tuple[int, int]:
    """Upsert de fatos em lotes; retorna ``(inseridos, atualizados)``."""
    inseridos = atualizados = 0
    ultimo_id = 0
    while True:
        linhas = (
            (
                await session.execute(
                    select(DespesaStaging)
                    .where(DespesaStaging.id > ultimo_id)
                    .order_by(DespesaStaging.id)
                    .limit(TAMANHO_LOTE)
                )
            )
            .scalars()
            .all()
        )
        if not linhas:
            break
        ultimo_id = linhas[-1].id

        valores = []
        for linha in linhas:
            chave_orgao = (linha.unidade_gestora_id, _parsear_orgao(linha.orgao_descricao)[1])
            orgao_id = mapa_orgaos.get(chave_orgao)
            if orgao_id is None:
                msg = f"órgão não resolvido para natural_key={linha.natural_key}"
                raise LookupError(msg)
            slug = classificar(linha.orgao_descricao)
            categoria_id = mapa_categorias.get(slug)
            if categoria_id is None:
                msg = f"categoria '{slug}' ausente em dim_categorias"
                raise LookupError(msg)
            valores.append(
                {
                    "staging_key": linha.natural_key,
                    "unidade_gestora_id": linha.unidade_gestora_id,
                    "exercicio": linha.exercicio,
                    "mes": linha.mes,
                    "orgao_id": orgao_id,
                    "categoria_id": categoria_id,
                    "vlr_empenhado": Decimal(linha.vlr_empenhado),
                    "vlr_liquidado": Decimal(linha.vlr_liquidado),
                    "vlr_pago": Decimal(linha.vlr_pago),
                    "atualizado_em": _agora(),
                }
            )

        lote_inseridos, lote_atualizados = await _upsert_lote_fatos(session, valores)
        inseridos += lote_inseridos
        atualizados += lote_atualizados
    return inseridos, atualizados


async def _upsert_lote_fatos(
    session: AsyncSession, valores: list[dict[str, Any]]
) -> tuple[int, int]:
    """Upsert de um lote; retorna ``(inseridos, atualizados)`` via xmax."""
    if not valores:
        return 0, 0
    stmt = pg_insert(DespesaFato).values(valores)
    mudou = tuple_(
        DespesaFato.orgao_id,
        DespesaFato.categoria_id,
        DespesaFato.vlr_empenhado,
        DespesaFato.vlr_liquidado,
        DespesaFato.vlr_pago,
    ).is_distinct_from(
        tuple_(
            stmt.excluded.orgao_id,
            stmt.excluded.categoria_id,
            stmt.excluded.vlr_empenhado,
            stmt.excluded.vlr_liquidado,
            stmt.excluded.vlr_pago,
        )
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[DespesaFato.staging_key],
        set_={
            "orgao_id": stmt.excluded.orgao_id,
            "categoria_id": stmt.excluded.categoria_id,
            "vlr_empenhado": stmt.excluded.vlr_empenhado,
            "vlr_liquidado": stmt.excluded.vlr_liquidado,
            "vlr_pago": stmt.excluded.vlr_pago,
            "atualizado_em": stmt.excluded.atualizado_em,
        },
        where=mudou,
    )
    resultado = await session.execute(
        stmt.returning(DespesaFato.id, literal_column("(xmax = 0)"))
    )
    flags = [bool(novo) for _, novo in resultado.all()]
    return sum(flags), len(flags) - sum(flags)
