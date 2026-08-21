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
    if settings.app_env != "test" and settings.scraper_enabled:
        # Scheduler do scraper: fora de teste E explicitamente habilitado
        # (evita extração acidental em dev/reload; multi-worker exige single-writer).
        from app.scraper.scheduler import start_scheduler

        scheduler = start_scheduler()
    yield
    if scheduler is not None:
        scheduler.shutdown(wait=False)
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

    return app


app = create_app()
