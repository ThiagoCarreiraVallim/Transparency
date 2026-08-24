"""Pipeline ETL de despesas em detalhe (empenhos individuais via browser).

Mesma disciplina do pipeline de receitas: execução running→done/error, raw
integral para auditoria, upsert idempotente por ``natural_key`` e checkpoint
por mês. Diferença-chave: o relatório GX é PAGINADO (cliques em "Próximo"),
então o generator do report pode yieldar várias páginas por execução.
"""

import logging
import traceback
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import literal_column, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import SessionFactory
from app.scraper.browser import BrowserSession
from app.scraper.models import (
    DespesaDetalheStaging,
    ExtractionCheckpoint,
    ExtractionRun,
    RawExtraction,
)
from app.scraper.reports.despesas_detalhe import REPORT_NAME, extract_despesas_detalhe

logger = logging.getLogger(__name__)

MAX_ERROR_LENGTH = 4000


def _now() -> datetime:
    return datetime.now(UTC)


async def _upsert_page(session: AsyncSession, rows: list[dict[str, Any]]) -> tuple[int, int]:
    """Upsert em lote; retorna ``(inserted, updated)`` via truque ``xmax``."""
    if not rows:
        return 0, 0

    stmt = pg_insert(DespesaDetalheStaging).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[DespesaDetalheStaging.natural_key],
        set_={
            "empenho_numero": stmt.excluded.empenho_numero,
            "empenho_ano": stmt.excluded.empenho_ano,
            "tipo": stmt.excluded.tipo,
            "data_empenho": stmt.excluded.data_empenho,
            "dotacao": stmt.excluded.dotacao,
            "credor_nome": stmt.excluded.credor_nome,
            "vlr_empenhado": stmt.excluded.vlr_empenhado,
            "vlr_anulacao_empenho": stmt.excluded.vlr_anulacao_empenho,
            "vlr_liquidado": stmt.excluded.vlr_liquidado,
            "vlr_anulacao_liquidacao": stmt.excluded.vlr_anulacao_liquidacao,
            "vlr_pago": stmt.excluded.vlr_pago,
            "vlr_anulacao_pagamento": stmt.excluded.vlr_anulacao_pagamento,
            "atualizado_em": _now(),
        },
    )
    inserted_flag = literal_column("(xmax = 0)")
    result = await session.execute(stmt.returning(DespesaDetalheStaging.id, inserted_flag))
    flags = [bool(inserted) for _, inserted in result.all()]
    inserted = sum(flags)
    return inserted, len(flags) - inserted


async def run_extraction_despesas_detalhe(
    ug_id: int,
    exercicio: int,
    mes: int,
    *,
    browser_factory: type[BrowserSession] | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    re_raise: bool = True,
) -> dict[str, Any]:
    """Orquestra a extração de empenhos: browser → raw → transform → upsert.

    ``browser_factory`` permite injetar um fake nos testes unitários. A janela
    temporal é a DATA DE EMISSÃO do empenho dentro do mês informado.
    """
    session_factory = session_factory or SessionFactory
    browser_factory = browser_factory or BrowserSession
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

            async with browser_factory() as browser:
                async for page in extract_despesas_detalhe(browser, ug_id, exercicio, mes):
                    rows = page["registros"]

                    # Auditoria: payload bruto integral em raw_extracoes
                    session.add(
                        RawExtraction(
                            relatorio=REPORT_NAME,
                            unidade_gestora_id=ug_id,
                            exercicio=exercicio,
                            mes=mes,
                            pagina=page["pagina"],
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
                        "despesas_detalhe UG=%d %d/%d página %d: %d registros "
                        "(%d inserted, %d updated)",
                        ug_id,
                        exercicio,
                        mes,
                        page["pagina"],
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
            logger.info(
                "extração despesas_detalhe UG=%d %d/%d concluída: %d páginas, "
                "%d registros (%d inserted, %d updated)",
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
        logger.exception(
            "Falha na extração de despesas_detalhe UG=%d %d/%d", ug_id, exercicio, mes
        )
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
