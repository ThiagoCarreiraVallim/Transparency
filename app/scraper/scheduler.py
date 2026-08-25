"""Agendamento mensal da sincronização de despesas (APScheduler)."""

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.core.db import SessionFactory
from app.scraper.pipeline import run_extraction
from app.scraper.reports.despesas import MANAGING_UNITS

logger = logging.getLogger(__name__)

SCHEDULER_JOB_ID = "sync-despesas-mensal"
PURGE_JOB_ID = "purge-historico-conversas"
HISTORY_RETENTION_DAYS = 30
TIMEZONE = ZoneInfo("America/Cuiaba")


async def sync_previous_month() -> None:
    """Sincroniza o mês previous para todas as unidades gestoras.

    Erros por UG são registrados e não interrompem as demais nem o scheduler.
    """
    now = datetime.now(TIMEZONE)
    first_day_of_current_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    previous = first_day_of_current_month - timedelta(days=1)
    exercicio, mes = previous.year, previous.month

    logger.info("Job mensal: sincronizando %02d/%d para todas as UGs", mes, exercicio)
    for ug_id in MANAGING_UNITS:
        try:
            metrics = await run_extraction(ug_id, exercicio, mes, re_raise=False)
            logger.info(
                "UG=%d %02d/%d → status=%s inseridos=%d atualizados=%d",
                ug_id,
                mes,
                exercicio,
                metrics["status"],
                metrics["inseridos"],
                metrics["atualizados"],
            )
        except Exception:
            logger.exception("Falha na sincronização UG=%d %02d/%d", ug_id, mes, exercicio)


async def purge_conversation_history() -> int:
    """Expurgo LGPD: apaga mensagens de conversa mais antigas que 30 dias.

    O histórico contém número derivado (chat_id) e conteúdo escrito pelo
    usuário — dado pessoal que não precisa viver para sempre.
    """
    from sqlalchemy import delete

    from app.models.conversa import ConversationMessage

    cutoff = datetime.now(TIMEZONE) - timedelta(days=HISTORY_RETENTION_DAYS)
    async with SessionFactory() as session:
        result = await session.execute(
            delete(ConversationMessage).where(ConversationMessage.criado_em < cutoff)
        )
        await session.commit()
    deleted_count = result.rowcount or 0
    if deleted_count:
        logger.info("Purge LGPD: %d mensagens de conversa expurgadas", deleted_count)
    return deleted_count


def start_scheduler(
    timezone: str = "America/Cuiaba", *, with_scraper: bool = True
) -> AsyncIOScheduler:
    """Cria e inicia o scheduler; job no dia 2 de cada mês às 04:00.

    O purge LGPD do histórico roda SEMPRE (independe de ``with_scraper``) —
    o WhatsApp grava conversas mesmo com o scraper desligado. Usável pelo
    lifespan do uvicorn; chame ``scheduler.shutdown()`` no shutdown.
    ``misfire_grace_time`` de 24h: jobs não podem ser pulados por um deploy
    de segundos na janela de disparo.
    """
    scheduler = AsyncIOScheduler(timezone=timezone)
    if with_scraper:
        scheduler.add_job(
            sync_previous_month,
            trigger=CronTrigger(day=2, hour=4, minute=0, timezone=timezone),
            id=SCHEDULER_JOB_ID,
            replace_existing=True,
            misfire_grace_time=24 * 3600,
            coalesce=True,
        )
    scheduler.add_job(
        purge_conversation_history,
        trigger=CronTrigger(hour=3, minute=30, timezone=timezone),
        id=PURGE_JOB_ID,
        replace_existing=True,
        misfire_grace_time=24 * 3600,
        coalesce=True,
    )
    scheduler.start()
    jobs = [PURGE_JOB_ID] + ([SCHEDULER_JOB_ID] if with_scraper else [])
    logger.info("Scheduler iniciado: %s [%s]", ", ".join(jobs), timezone)
    return scheduler
