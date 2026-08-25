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

from sqlalchemy import func, literal_column, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analytics.categorization import CATEGORY_SEEDS, classify
from app.analytics.models import DimCategoria, DimOrgUnit, ExpenseFact
from app.analytics.textnorm import normalize_description
from app.core.db import SessionFactory
from app.scraper.models import ExpenseStaging

logger = logging.getLogger(__name__)

BATCH_SIZE = 1000


def _now() -> datetime:
    return datetime.now(UTC)


def _parse_orgao_label(orgao_descricao: str) -> tuple[str | None, str]:
    """Separa ``CODIGO - DESCRICAO`` na primeira ocorrência de `` - ``.

    Sem separador (ou prefixo vazio), o código é ``None`` — espelha a coluna
    gerada ``orgao_codigo`` do staging.
    """
    if " - " in orgao_descricao:
        bruto, descricao = orgao_descricao.split(" - ", 1)
        return (bruto.strip() or None), descricao.strip()
    return None, orgao_descricao.strip()


async def consolidate(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> dict[str, int]:
    """Consolida ``despesas_staging`` nas dimensões e no fato analítico.

    Idempotente (segunda passada sem mudanças → tudo zero). Retorna métricas:
    ``{"orgaos_novos", "fatos_inseridos", "fatos_atualizados"}``.
    """
    session_factory = session_factory or SessionFactory
    metrics = {"orgaos_novos": 0, "fatos_inseridos": 0, "fatos_atualizados": 0}

    async with session_factory() as session:
        # Snapshot fixo: linhas de staging commitadas DURANTE a consolidação
        # ficam para a próxima passada (idempotente) em vez de abortar o
        # processamento por órgão não resolvido no mapa.
        await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        pairs = (
            await session.execute(
                select(
                    ExpenseStaging.unidade_gestora_id,
                    ExpenseStaging.orgao_descricao,
                    func.count().label("freq"),
                ).group_by(
                    ExpenseStaging.unidade_gestora_id,
                    ExpenseStaging.orgao_descricao,
                )
            )
        ).all()
        if not pairs:
            logger.info("consolidar: staging vazio — nada a fazer")
            return metrics

        await _ensure_category_seed(session)
        category_map = dict((await session.execute(select(DimCategoria.slug, DimCategoria.id))).all())

        metrics["orgaos_novos"] = await _upsert_dim_org_units(session, pairs)
        org_unit_map = await _map_org_units(session, pairs)

        inserted, updated = await _upsert_facts(session, pairs, org_unit_map, category_map)
        metrics["fatos_inseridos"] = inserted
        metrics["fatos_atualizados"] = updated

        await session.commit()

    logger.info(
        "consolidação concluída: órgãos novos=%d fatos inseridos=%d atualizados=%d",
        metrics["orgaos_novos"],
        metrics["fatos_inseridos"],
        metrics["fatos_atualizados"],
    )
    return metrics


async def _ensure_category_seed(session: AsyncSession) -> None:
    """Seed idempotente das categorias fixas (protege ambientes sem migration)."""
    stmt = pg_insert(DimCategoria).values(
        [{"id": i, "slug": s, "nome": n} for i, s, n in CATEGORY_SEEDS]
    )
    stmt = stmt.on_conflict_do_nothing(index_elements=[DimCategoria.slug])
    await session.execute(stmt)


async def _upsert_dim_org_units(session: AsyncSession, pairs: list[Any]) -> int:
    """Upsert dos órgãos distintos; retorna quantos foram criados agora.

    Dedup por chave NORMALIZADA ``(ug, descricao_norm)``: variantes de acento
    ("CAMARA"/"CÂMARA") caem na MESMA dimensão. Forma canônica exibida = raw
    mais frequente no staging (empate → menor bruto, determinístico). Colisões
    pós-parse de brutos distintos ("14 - X"/"15 - X") também fundem na chave —
    o primeiro visto pós-sort vence, sem churn entre execuções.
    """
    groups: dict[tuple[int, str], dict[str, Any]] = {}
    for ug_id, raw, freq in sorted(pairs, key=lambda p: (p[0], p[1])):
        codigo, descricao = _parse_orgao_label(raw)
        key = (ug_id, normalize_description(descricao))
        current = groups.get(key)
        if current is None or freq > current["freq"]:
            groups[key] = {"codigo": codigo, "descricao": descricao, "freq": freq}

    # freq é só critério de escolha da forma canônica — não vai para o insert.
    values = [
        {
            "unidade_gestora_id": ug_id,
            "codigo": data["codigo"],
            "descricao": data["descricao"],
        }
        for (ug_id, _), data in groups.items()
    ]

    created = 0
    for start in range(0, len(values), BATCH_SIZE):
        batch = values[start : start + BATCH_SIZE]
        stmt = pg_insert(DimOrgUnit).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=[DimOrgUnit.unidade_gestora_id, DimOrgUnit.descricao_norm],
            set_={"codigo": stmt.excluded.codigo},
            where=DimOrgUnit.codigo.is_distinct_from(stmt.excluded.codigo),
        )
        result = await session.execute(stmt.returning(literal_column("(xmax = 0)")))
        created += sum(bool(is_new) for (is_new,) in result.all())
    return created


async def _map_org_units(session: AsyncSession, pairs: list[Any]) -> dict[tuple[int, str], int]:
    """Mapa ``(ug, descrição normalizada)`` → ``dim_orgaos.id``."""
    targets: dict[int, set[str]] = defaultdict(set)
    for ug_id, raw, _ in pairs:
        _, descricao = _parse_orgao_label(raw)
        targets[ug_id].add(normalize_description(descricao))

    mapping: dict[tuple[int, str], int] = {}
    for ug_id, normalized_names in targets.items():
        rows = (
            await session.execute(
                select(DimOrgUnit.id, DimOrgUnit.descricao_norm).where(
                    DimOrgUnit.unidade_gestora_id == ug_id,
                    DimOrgUnit.descricao_norm.in_(normalized_names),
                )
            )
        ).all()
        for org_unit_id, normalized_name in rows:
            mapping[(ug_id, normalized_name)] = org_unit_id
    return mapping


async def _upsert_facts(
    session: AsyncSession,
    pairs: list[Any],
    org_unit_map: dict[tuple[int, str], int],
    category_map: dict[str, int],
) -> tuple[int, int]:
    """Upsert de fatos em lotes; retorna ``(inseridos, atualizados)``."""
    inserted = updated = 0
    last_id = 0
    while True:
        rows = (
            (
                await session.execute(
                    select(ExpenseStaging)
                    .where(ExpenseStaging.id > last_id)
                    .order_by(ExpenseStaging.id)
                    .limit(BATCH_SIZE)
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            break
        last_id = rows[-1].id

        values = []
        for row in rows:
            org_key = (
                row.unidade_gestora_id,
                normalize_description(_parse_orgao_label(row.orgao_descricao)[1]),
            )
            org_unit_id = org_unit_map.get(org_key)
            if org_unit_id is None:
                msg = f"órgão não resolvido para natural_key={row.natural_key}"
                raise LookupError(msg)
            slug = classify(row.orgao_descricao)
            categoria_id = category_map.get(slug)
            if categoria_id is None:
                msg = f"categoria '{slug}' ausente em dim_categorias"
                raise LookupError(msg)
            values.append(
                {
                    "staging_key": row.natural_key,
                    "unidade_gestora_id": row.unidade_gestora_id,
                    "exercicio": row.exercicio,
                    "mes": row.mes,
                    "orgao_id": org_unit_id,
                    "categoria_id": categoria_id,
                    "vlr_empenhado": Decimal(row.vlr_empenhado),
                    "vlr_liquidado": Decimal(row.vlr_liquidado),
                    "vlr_pago": Decimal(row.vlr_pago),
                    # A API devolve a linha "DESPESAS" como TOTAL oficial do mês;
                    # as demais são cortes por dimensão que se sobrepõem (~7x).
                    "eh_total": row.orgao_descricao.strip().upper() == "DESPESAS",
                    "atualizado_em": _now(),
                }
            )

        batch_inserted, batch_updated = await _upsert_fact_batch(session, values)
        inserted += batch_inserted
        updated += batch_updated
    return inserted, updated


async def _upsert_fact_batch(session: AsyncSession, values: list[dict[str, Any]]) -> tuple[int, int]:
    """Upsert de um lote; retorna ``(inseridos, atualizados)`` via xmax."""
    if not values:
        return 0, 0
    stmt = pg_insert(ExpenseFact).values(values)
    changed = tuple_(
        ExpenseFact.orgao_id,
        ExpenseFact.categoria_id,
        ExpenseFact.vlr_empenhado,
        ExpenseFact.vlr_liquidado,
        ExpenseFact.vlr_pago,
        ExpenseFact.eh_total,
    ).is_distinct_from(
        tuple_(
            stmt.excluded.orgao_id,
            stmt.excluded.categoria_id,
            stmt.excluded.vlr_empenhado,
            stmt.excluded.vlr_liquidado,
            stmt.excluded.vlr_pago,
            stmt.excluded.eh_total,
        )
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[ExpenseFact.staging_key],
        set_={
            "orgao_id": stmt.excluded.orgao_id,
            "categoria_id": stmt.excluded.categoria_id,
            "vlr_empenhado": stmt.excluded.vlr_empenhado,
            "vlr_liquidado": stmt.excluded.vlr_liquidado,
            "vlr_pago": stmt.excluded.vlr_pago,
            "eh_total": stmt.excluded.eh_total,
            "atualizado_em": stmt.excluded.atualizado_em,
        },
        where=changed,
    )
    result = await session.execute(stmt.returning(ExpenseFact.id, literal_column("(xmax = 0)")))
    flags = [bool(is_new) for _, is_new in result.all()]
    return sum(flags), len(flags) - sum(flags)
