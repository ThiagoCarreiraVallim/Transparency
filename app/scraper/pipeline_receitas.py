"""Pipeline ETL de receitas: extrai via browser, audita raw e upsert idempotente.

Mesma disciplina do pipeline de despesas (execução running→done/error, raw
integral, upsert ON CONFLICT, checkpoint), com duas diferenças:
o browser é injetável (testes usam fake) e NÃO há consolidação dimensional
ainda — o modelo analítico de receitas fica para a próxima rodada.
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
    ExtractionCheckpoint,
    ExtractionRun,
    RawExtraction,
    ReceitaStaging,
)
from app.scraper.reports.receitas import REPORT_NAME, extract_receitas

logger = logging.getLogger(__name__)

MAX_ERROR_LENGTH = 4000


def _now() -> datetime:
    return datetime.now(UTC)


async def _upsert_page(session: AsyncSession, rows: list[dict[str, Any]]) -> tuple[int, int]:
    """Upsert em lote; retorna ``(inserted, updated)`` via truque ``xmax``."""
    if not rows:
        return 0, 0

    stmt = pg_insert(ReceitaStaging).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[ReceitaStaging.natural_key],
        set_={
            "descricao": stmt.excluded.descricao,
            "nivel": stmt.excluded.nivel,
            "pai_codigo": stmt.excluded.pai_codigo,
            "vlr_orcado": stmt.excluded.vlr_orcado,
            "vlr_ate_mes": stmt.excluded.vlr_ate_mes,
            "vlr_no_mes": stmt.excluded.vlr_no_mes,
            "vlr_a_arrecadar": stmt.excluded.vlr_a_arrecadar,
            "atualizado_em": _now(),
        },
    )
    inserted_flag = literal_column("(xmax = 0)")
    result = await session.execute(stmt.returning(ReceitaStaging.id, inserted_flag))
    flags = [bool(inserted) for _, inserted in result.all()]
    inserted = sum(flags)
    return inserted, len(flags) - inserted


async def run_extraction_receitas(
    ug_id: int,
    exercicio: int,
    mes: int,
    *,
    browser_factory: type[BrowserSession] | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    re_raise: bool = True,
) -> dict[str, Any]:
    """Orquestra a extração de receitas: browser → raw → transform → upsert.

    ``browser_factory`` permite injetar um fake nos testes unitários. O portal
    exige mês específico (a consulta sem mês devolve árvore vazia).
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
                async for page in extract_receitas(browser, ug_id, exercicio, mes):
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
                        "receitas UG=%d %d/%d página %d: %d registros "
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
                "extração receitas UG=%d %d/%d concluída: %d páginas, %d registros "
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
        logger.exception("Falha na extração de receitas UG=%d %d/%d", ug_id, exercicio, mes)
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
