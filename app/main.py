"""Aplicação FastAPI."""

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import SessionFactory, engine
from app.core.logging_config import setup_logging

logger = logging.getLogger(__name__)

DB_CHECK_TIMEOUT_SECONDS = 2.0


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    scheduler = None
    settings = get_settings()
    if settings.app_env != "test":
        # Scheduler roda sempre fora de teste: o purge LGPD do histórico é
        # obrigatório mesmo sem scraper; o job de extração só entra com
        # SCRAPER_ENABLED=true (multi-worker exige single-writer).
        from app.scraper.scheduler import start_scheduler

        scheduler = start_scheduler(with_scraper=settings.scraper_enabled)

    from app.agent.tools import close_agent_engine
    from app.whatsapp.evolution_client import close_evolution_client
    from app.whatsapp.worker import close_rate_limiter, start_worker, stop_worker

    await start_worker()
    yield

    await stop_worker()
    await close_evolution_client()
    await close_rate_limiter()
    if scheduler is not None:
        scheduler.shutdown(wait=False)
    await close_agent_engine()
    await engine.dispose()


async def check_database(timeout: float = DB_CHECK_TIMEOUT_SECONDS) -> str:
    """Executa ``SELECT 1`` com timeout curto; retorna "up" ou "down"."""
    try:
        async with asyncio.timeout(timeout):
            async with SessionFactory() as session:
                await session.execute(text("SELECT 1"))
    except Exception:  # health check nunca deve propagar erro
        logger.exception("Health check do banco falhou")
        return "down"
    return "up"


def create_app() -> FastAPI:
    settings = get_settings()
    setup_logging(settings.log_level)

    is_prod = settings.app_env == "prod"
    app = FastAPI(
        title="Transparência Sinop",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Sempre HTTP 200. "status": "ok" (app de pé) ou "degraded" (banco fora); "database": "up"/"down"."""
        database = await check_database()
        status = "ok" if database == "up" else "degraded"
        return {"status": status, "database": database}

    from app.api.routes import api_router
    from app.api.routes.agente import router as router_agente
    from app.api.routes.webhook_evolution import router as router_webhook_evolution

    app.include_router(api_router, prefix="/api")
    app.include_router(router_agente, prefix="/api")
    app.include_router(router_webhook_evolution, prefix="/api")

    return app


app = create_app()
