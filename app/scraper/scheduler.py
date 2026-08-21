"""Agendamento mensal da sincronização de despesas (APScheduler)."""

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.scraper.pipeline import run_extraction
from app.scraper.reports.despesas import UNIDADES_GESTORAS

logger = logging.getLogger(__name__)

SCHEDULER_JOB_ID = "sync-despesas-mensal"
TIMEZONE = ZoneInfo("America/Cuiaba")


async def sync_mes_anterior() -> None:
    """Sincroniza o mês anterior para todas as unidades gestoras.

    Erros por UG são registrados e não interrompem as demais nem o scheduler.
    """
    agora = datetime.now(TIMEZONE)
    primeiro_dia_mes_atual = agora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    anterior = primeiro_dia_mes_atual - timedelta(days=1)
    exercicio, mes = anterior.year, anterior.month

    logger.info("Job mensal: sincronizando %02d/%d para todas as UGs", mes, exercicio)
    for ug_id in UNIDADES_GESTORAS:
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


def start_scheduler(timezone: str = "America/Cuiaba") -> AsyncIOScheduler:
    """Cria e inicia o scheduler; job no dia 2 de cada mês às 04:00.

    Usável pelo lifespan do uvicorn; chame ``scheduler.shutdown()`` no shutdown.
    ``misfire_grace_time`` de 24h: job mensal não pode ser pulado por um deploy
    de segundos na janela de disparo.
    """
    scheduler = AsyncIOScheduler(timezone=timezone)
    scheduler.add_job(
        sync_mes_anterior,
        trigger=CronTrigger(day=2, hour=4, minute=0, timezone=timezone),
        id=SCHEDULER_JOB_ID,
        replace_existing=True,
        misfire_grace_time=24 * 3600,
        coalesce=True,
    )
    scheduler.start()
    logger.info("Scheduler iniciado: %s (dia 2 às 04:00 %s)", SCHEDULER_JOB_ID, timezone)
    return scheduler
