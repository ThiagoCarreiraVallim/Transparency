"""Pipeline ETL de contratos: extrai via browser, audita raw e upsert idempotente.

Mesma disciplina do pipeline de receitas (execução running→done/error, raw
integral, upsert ON CONFLICT, checkpoint), com browser injetável para testes.
O relatório contratos_v2 NÃO tem filtro de mês: o recorte é (UG, exercício) e
o checkpoint registra o exercício concluído com ``ultimo_mes_ok = NULL``.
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
    ContratoStaging,
    ExtractionCheckpoint,
    ExtractionRun,
    RawExtraction,
)
from app.scraper.reports.contratos import REPORT_NAME, extract_contratos

logger = logging.getLogger(__name__)

MAX_ERROR_LENGTH = 4000


def _now() -> datetime:
    return datetime.now(UTC)


async def _upsert_page(session: AsyncSession, rows: list[dict[str, Any]]) -> tuple[int, int]:
    """Upsert em lote; retorna ``(inserted, updated)`` via truque ``xmax``."""
    if not rows:
        return 0, 0

    stmt = pg_insert(ContratoStaging).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[ContratoStaging.natural_key],
        set_={
            "numero_ano": stmt.excluded.numero_ano,
            "fornecedor_nome": stmt.excluded.fornecedor_nome,
            "fornecedor_cpf_cnpj": stmt.excluded.fornecedor_cpf_cnpj,
            "objeto": stmt.excluded.objeto,
            "situacao_codigo": stmt.excluded.situacao_codigo,
            "situacao": stmt.excluded.situacao,
            "tipo_codigo": stmt.excluded.tipo_codigo,
            "tipo": stmt.excluded.tipo,
            "vigencia_inicio": stmt.excluded.vigencia_inicio,
            "vigencia_fim": stmt.excluded.vigencia_fim,
            "nova_vigencia": stmt.excluded.nova_vigencia,
            "vlr_contrato": stmt.excluded.vlr_contrato,
            "atualizado_em": _now(),
        },
    )
    inserted_flag = literal_column("(xmax = 0)")
    result = await session.execute(stmt.returning(ContratoStaging.id, inserted_flag))
    flags = [bool(inserted) for _, inserted in result.all()]
    inserted = sum(flags)
    return inserted, len(flags) - inserted


async def run_extraction_contratos(
    ug_id: int,
    exercicio: int,
    *,
    browser_factory: type[BrowserSession] | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    re_raise: bool = True,
) -> dict[str, Any]:
    """Orquestra a extração de contratos: browser → raw → transform → upsert.

    ``browser_factory`` permite injetar um fake nos testes unitários.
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
                mes=None,
                status="running",
            )
            session.add(extraction_run)
            await session.commit()
            run_id = extraction_run.id
            metrics["execucao_id"] = run_id

            async with browser_factory() as browser:
                async for page in extract_contratos(browser, ug_id, exercicio):
                    rows = page["registros"]

                    # Auditoria: payload bruto integral em raw_extracoes
                    session.add(
                        RawExtraction(
                            relatorio=REPORT_NAME,
                            unidade_gestora_id=ug_id,
                            exercicio=exercicio,
                            mes=None,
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
                        "contratos UG=%d %d página %d: %d registros "
                        "(%d inserted, %d updated)",
                        ug_id,
                        exercicio,
                        page["pagina"],
                        len(rows),
                        inserted,
                        updated,
                    )

            # Checkpoint: marca o exercício concluído (sem dimensão de mês)
            await session.execute(
                pg_insert(ExtractionCheckpoint)
                .values(
                    relatorio=REPORT_NAME,
                    unidade_gestora_id=ug_id,
                    exercicio=exercicio,
                    ultimo_mes_ok=None,
                    atualizado_em=_now(),
                )
                .on_conflict_do_update(
                    index_elements=[
                        ExtractionCheckpoint.relatorio,
                        ExtractionCheckpoint.unidade_gestora_id,
                        ExtractionCheckpoint.exercicio,
                    ],
                    set_={"atualizado_em": _now()},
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
                "extração contratos UG=%d %d concluída: %d páginas, %d registros "
                "(%d inserted, %d updated)",
                ug_id,
                exercicio,
                metrics["paginas"],
                metrics["registros_recebidos"],
                metrics["inseridos"],
                metrics["atualizados"],
            )
            return metrics

    except Exception as exc:
        logger.exception("Falha na extração de contratos UG=%d %d", ug_id, exercicio)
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
