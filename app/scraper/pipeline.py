"""Pipeline ETL: extrai da API, audita payload bruto e faz upsert no staging."""

import logging
import traceback
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import literal_column, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analytics.consolidation import consolidate
from app.core.db import SessionFactory
from app.scraper.client import CoplanClient
from app.scraper.models import (
    ExpenseStaging,
    ExtractionCheckpoint,
    ExtractionRun,
    RawExtraction,
)
from app.scraper.reports.despesas import REPORT_NAME, extract_expenses, transform_expense_row

logger = logging.getLogger(__name__)

MAX_ERROR_LENGTH = 4000


def _now() -> datetime:
    return datetime.now(UTC)


async def _upsert_page(session: AsyncSession, rows: list[dict[str, Any]]) -> tuple[int, int]:
    """Upsert em lote de uma página; retorna ``(inserted, updated)``.

    Contagem via truque ``xmax`` do PostgreSQL: ``RETURNING (xmax = 0)`` é
    verdadeiro quando a linha foi inserida nesta transação — um UPDATE (como o
    ``DO UPDATE``) grava xmax na tupla. Evita comparar antes/depois em duas
    passadas.
    """
    if not rows:
        return 0, 0

    stmt = pg_insert(ExpenseStaging).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[ExpenseStaging.natural_key],
        set_={
            "orgao_descricao": stmt.excluded.orgao_descricao,
            "vlr_empenhado": stmt.excluded.vlr_empenhado,
            "vlr_liquidado": stmt.excluded.vlr_liquidado,
            "vlr_pago": stmt.excluded.vlr_pago,
            "atualizado_em": _now(),
        },
    )
    inserted_flag = literal_column("(xmax = 0)")
    result = await session.execute(stmt.returning(ExpenseStaging.id, inserted_flag))
    flags = [bool(inserted) for _, inserted in result.all()]
    inserted = sum(flags)
    return inserted, len(flags) - inserted


def _transform_page(
    records: list[dict[str, Any]], *, ug_id: int, exercicio: int, mes: int
) -> list[dict[str, Any]]:
    """Transforma registros crus em linhas de staging.

    ``occurrence`` desambigua linhas duplicadas idênticas dentro da mesma
    resposta (observado na API real), garantindo chaves únicas por lote e
    evitando "ON CONFLICT cannot affect row a second time".
    """
    occurrences: dict[str, int] = defaultdict(int)
    rows = []
    for record in records:
        rows.append(
            transform_expense_row(
                record,
                unidade_gestora_id=ug_id,
                exercicio=exercicio,
                mes=mes,
                occurrence=occurrences[record["orgao_descricao"]],
            )
        )
        occurrences[record["orgao_descricao"]] += 1
    return rows


async def run_extraction(
    ug_id: int,
    exercicio: int,
    mes: int | None,
    *,
    client: CoplanClient | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    re_raise: bool = True,
    consolidate_after: bool = True,
) -> dict[str, Any]:
    """Orquestra a extração completa de um mês: raw → transform → upsert.

    Fluxo: execução ``running`` → para cada página (raw + upsert, commit por
    página) → checkpoint → execução ``done`` com métricas. Em exceção marca
    ``error`` com traceback truncado; propaga apenas se ``re_raise`` (CLI),
    pois o scheduler deve seguir rodando.

    ``consolidate_after=False`` pula a consolidação dimensional ao final (backfill
    usa isso e consolida uma única vez no fim, evitando varreduras O(N) por mês).

    Retorna métricas finais (status, páginas, registros, inserted/updated).
    """
    session_factory = session_factory or SessionFactory
    owns_client = client is None
    client = client or CoplanClient()

    # mes=None vira 0 no staging (coluna NOT NULL): extrair sem filtro de mês
    # usa o sentinel 0, mantendo a chave natural estável entre execuções.
    staging_month = mes or 0
    run_id: int | None = None
    metrics: dict[str, Any] = {
        "execucao_id": None,
        "status": "running",
        "paginas": 0,
        "registros_recebidos": 0,
        "inseridos": 0,
        "atualizados": 0,
    }

    def _finish_values(status: str, error_text: str | None = None) -> dict[str, Any]:
        return {
            "status": status,
            "erro": error_text,
            "paginas": metrics["paginas"],
            "registros_recebidos": metrics["registros_recebidos"],
            "inseridos": metrics["inseridos"],
            "atualizados": metrics["atualizados"],
            "finalizado_em": _now(),
        }

    try:
        async with session_factory() as session:
            extraction_run = ExtractionRun(
                relatorio=REPORT_NAME,
                unidade_gestora_id=ug_id,
                exercicio=exercicio,
                mes=mes,
                status="running",
            )
            session.add(extraction_run)
            await session.commit()
            run_id = extraction_run.id
            metrics["execucao_id"] = run_id

            async for page in extract_expenses(client, ug_id, exercicio, mes):
                page_number = page["page"]
                rows = _transform_page(
                    page["records"], ug_id=ug_id, exercicio=exercicio, mes=staging_month
                )

                # Auditoria: payload bruto integral em raw_extracoes
                session.add(
                    RawExtraction(
                        relatorio=REPORT_NAME,
                        unidade_gestora_id=ug_id,
                        exercicio=exercicio,
                        mes=mes,
                        pagina=page_number,
                        payload=page["payload"],
                    )
                )

                inserted, updated = await _upsert_page(session, rows)
                await session.commit()

                metrics["paginas"] += 1
                metrics["registros_recebidos"] += len(rows)
                metrics["inseridos"] += inserted
                metrics["atualizados"] += updated
                logger.info(
                    "UG=%d %d/%s página %d: %d registros (%d inserted, %d updated)",
                    ug_id,
                    exercicio,
                    mes,
                    page_number,
                    len(rows),
                    inserted,
                    updated,
                )

            # Checkpoint: último mês concluído com sucesso
            await session.execute(
                pg_insert(ExtractionCheckpoint)
                .values(
                    relatorio=REPORT_NAME,
                    unidade_gestora_id=ug_id,
                    exercicio=exercicio,
                    ultimo_mes_ok=mes,
                    atualizado_em=_now(),
                )
                .on_conflict_do_update(
                    index_elements=[
                        ExtractionCheckpoint.relatorio,
                        ExtractionCheckpoint.unidade_gestora_id,
                        ExtractionCheckpoint.exercicio,
                    ],
                    set_={"ultimo_mes_ok": mes, "atualizado_em": _now()},
                )
            )

            await session.execute(
                update(ExtractionRun)
                .where(ExtractionRun.id == run_id)
                .values(_finish_values("done"))
            )
            await session.commit()

            metrics["status"] = "done"

            # Consolidação é derivável do staging (fonte da verdade): falha
            # aqui loga e não derruba a extração.
            if consolidate_after:
                try:
                    await consolidate(session_factory=session_factory)
                except Exception:
                    logger.exception(
                        "Consolidação pós-extração falhou; staging permanece a fonte da verdade"
                    )

            logger.info(
                "extração UG=%d %d/%s concluída: %d páginas, %d registros "
                "(%d inserted, %d updated)",
                ug_id,
                exercicio,
                mes,
                metrics["paginas"],
                metrics["registros_recebidos"],
                metrics["inseridos"],
                metrics["atualizados"],
            )
            return metrics

    except Exception as exc:
        logger.exception("Falha na extração UG=%d %d/%s", ug_id, exercicio, mes)
        error_text = "".join(traceback.format_exception(exc))[-MAX_ERROR_LENGTH:]
        try:
            async with session_factory() as session:
                if run_id is not None:
                    await session.execute(
                        update(ExtractionRun)
                        .where(ExtractionRun.id == run_id)
                        .values(_finish_values("error", error_text=error_text))
                    )
                await session.commit()
        except Exception:
            logger.exception("Não foi possível registrar o erro na execução")
        metrics["status"] = "error"
        if re_raise:
            raise
        return metrics
    finally:
        if owns_client:
            await client.aclose()
