"""Pipeline ETL: extrai da API, audita payload bruto e faz upsert no staging."""

import logging
import traceback
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import literal_column, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analytics.consolidation import consolidar
from app.core.db import SessionFactory
from app.scraper.client import CoplanClient
from app.scraper.models import (
    DespesaStaging,
    ExtracaoCheckpoint,
    ExtracaoExecucao,
    RawExtracao,
)
from app.scraper.reports.despesas import REPORT_NAME, extract_despesas, transform_despesa

logger = logging.getLogger(__name__)

MAX_ERROR_LENGTH = 4000


def _now() -> datetime:
    return datetime.now(UTC)


async def _upsert_page(session: AsyncSession, rows: list[dict[str, Any]]) -> tuple[int, int]:
    """Upsert em lote de uma página; retorna ``(inseridos, atualizados)``.

    Contagem via truque ``xmax`` do PostgreSQL: ``RETURNING (xmax = 0)`` é
    verdadeiro quando a linha foi inserida nesta transação — um UPDATE (como o
    ``DO UPDATE``) grava xmax na tupla. Evita comparar antes/depois em duas
    passadas.
    """
    if not rows:
        return 0, 0

    stmt = pg_insert(DespesaStaging).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[DespesaStaging.natural_key],
        set_={
            "orgao_descricao": stmt.excluded.orgao_descricao,
            "vlr_empenhado": stmt.excluded.vlr_empenhado,
            "vlr_liquidado": stmt.excluded.vlr_liquidado,
            "vlr_pago": stmt.excluded.vlr_pago,
            "atualizado_em": _now(),
        },
    )
    inserted_flag = literal_column("(xmax = 0)")
    result = await session.execute(stmt.returning(DespesaStaging.id, inserted_flag))
    flags = [bool(inserted) for _, inserted in result.all()]
    inseridos = sum(flags)
    return inseridos, len(flags) - inseridos


def _transform_page(
    registros: list[dict[str, Any]], *, ug_id: int, exercicio: int, mes: int
) -> list[dict[str, Any]]:
    """Transforma registros crus em linhas de staging.

    ``occurrence`` desambigua linhas duplicadas idênticas dentro da mesma
    resposta (observado na API real), garantindo chaves únicas por lote e
    evitando "ON CONFLICT cannot affect row a second time".
    """
    occurrences: dict[str, int] = defaultdict(int)
    rows = []
    for registro in registros:
        rows.append(
            transform_despesa(
                registro,
                unidade_gestora_id=ug_id,
                exercicio=exercicio,
                mes=mes,
                occurrence=occurrences[registro["orgao_descricao"]],
            )
        )
        occurrences[registro["orgao_descricao"]] += 1
    return rows


async def run_extraction(
    ug_id: int,
    exercicio: int,
    mes: int | None,
    *,
    client: CoplanClient | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    re_raise: bool = True,
) -> dict[str, Any]:
    """Orquestra a extração completa de um mês: raw → transform → upsert.

    Fluxo: execução ``running`` → para cada página (raw + upsert, commit por
    página) → checkpoint → execução ``done`` com métricas. Em exceção marca
    ``error`` com traceback truncado; propaga apenas se ``re_raise`` (CLI),
    pois o scheduler deve seguir rodando.

    Retorna métricas finais (status, páginas, registros, inseridos/atualizados).
    """
    session_factory = session_factory or SessionFactory
    owns_client = client is None
    client = client or CoplanClient()

    # mes=None vira 0 no staging (coluna NOT NULL): extrair sem filtro de mês
    # usa o sentinel 0, mantendo a chave natural estável entre execuções.
    mes_staging = mes or 0
    execucao_id: int | None = None
    metrics: dict[str, Any] = {
        "execucao_id": None,
        "status": "running",
        "paginas": 0,
        "registros_recebidos": 0,
        "inseridos": 0,
        "atualizados": 0,
    }

    def _finish_values(status: str, erro: str | None = None) -> dict[str, Any]:
        return {
            "status": status,
            "erro": erro,
            "paginas": metrics["paginas"],
            "registros_recebidos": metrics["registros_recebidos"],
            "inseridos": metrics["inseridos"],
            "atualizados": metrics["atualizados"],
            "finalizado_em": _now(),
        }

    try:
        async with session_factory() as session:
            execucao = ExtracaoExecucao(
                relatorio=REPORT_NAME,
                unidade_gestora_id=ug_id,
                exercicio=exercicio,
                mes=mes,
                status="running",
            )
            session.add(execucao)
            await session.commit()
            execucao_id = execucao.id
            metrics["execucao_id"] = execucao_id

            async for page in extract_despesas(client, ug_id, exercicio, mes):
                page_number = page["pagina"]
                rows = _transform_page(
                    page["registros"], ug_id=ug_id, exercicio=exercicio, mes=mes_staging
                )

                # Auditoria: payload bruto integral em raw_extracoes
                session.add(
                    RawExtracao(
                        relatorio=REPORT_NAME,
                        unidade_gestora_id=ug_id,
                        exercicio=exercicio,
                        mes=mes,
                        pagina=page_number,
                        payload=page["payload"],
                    )
                )

                inseridos, atualizados = await _upsert_page(session, rows)
                await session.commit()

                metrics["paginas"] += 1
                metrics["registros_recebidos"] += len(rows)
                metrics["inseridos"] += inseridos
                metrics["atualizados"] += atualizados
                logger.info(
                    "UG=%d %d/%s página %d: %d registros (%d inseridos, %d atualizados)",
                    ug_id,
                    exercicio,
                    mes,
                    page_number,
                    len(rows),
                    inseridos,
                    atualizados,
                )

            # Checkpoint: último mês concluído com sucesso
            await session.execute(
                pg_insert(ExtracaoCheckpoint)
                .values(
                    relatorio=REPORT_NAME,
                    unidade_gestora_id=ug_id,
                    exercicio=exercicio,
                    ultimo_mes_ok=mes,
                    atualizado_em=_now(),
                )
                .on_conflict_do_update(
                    index_elements=[
                        ExtracaoCheckpoint.relatorio,
                        ExtracaoCheckpoint.unidade_gestora_id,
                        ExtracaoCheckpoint.exercicio,
                    ],
                    set_={"ultimo_mes_ok": mes, "atualizado_em": _now()},
                )
            )

            await session.execute(
                update(ExtracaoExecucao)
                .where(ExtracaoExecucao.id == execucao_id)
                .values(_finish_values("done"))
            )
            await session.commit()

            metrics["status"] = "done"

            # Consolidação é derivável do staging (fonte da verdade): falha
            # aqui loga e não derruba a extração.
            try:
                await consolidar(session_factory=session_factory)
            except Exception:
                logger.exception(
                    "Consolidação pós-extração falhou; staging permanece a fonte da verdade"
                )

            logger.info(
                "extração UG=%d %d/%s concluída: %d páginas, %d registros "
                "(%d inseridos, %d atualizados)",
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
                if execucao_id is not None:
                    await session.execute(
                        update(ExtracaoExecucao)
                        .where(ExtracaoExecucao.id == execucao_id)
                        .values(_finish_values("error", erro=error_text))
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
